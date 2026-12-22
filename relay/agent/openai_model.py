"""Stateless Responses calls. Each turn receives only this run's observations."""

import json
import os
from pathlib import Path

from dotenv import dotenv_values
from openai import APIStatusError, APITimeoutError, AsyncOpenAI, OpenAIError

from .model import Fields, ModelError

# Model-selected steps describe capabilities, never invented fields or outcomes.
# The menu for each subsequent tool call is narrower and depends on observations.
PLAN_STEPS = [
    "Check the printer, purchase date and filing date",
    "Read the standard warranty terms",
    "Check the registration extension and its cutoff",
    "Look up registration timing if the model qualifies",
    "Compare the original and applicable filing deadlines",
    "Verify the finding against the recorded evidence",
]


def configured_model():
    values = dotenv_values(Path(__file__).resolve().parents[2] / ".env", interpolate=False)
    key = os.getenv("OPENAI_API_KEY") or values.get("OPENAI_API_KEY")
    if not key or not key.strip():
        raise ModelError("Set OPENAI_API_KEY in the project .env or environment.")
    name = os.getenv("OPENAI_MODEL") or values.get("OPENAI_MODEL") or "gpt-5.4"
    return OpenAIModel(key.strip(), name)


def functions(fields: Fields) -> list[dict]:
    properties = {}
    for key, choices in fields.items():
        if key == "plan":
            properties[key] = {
                "type": "array", "items": {"type": "string", "enum": PLAN_STEPS},
                "minItems": 2, "maxItems": 4,
                "description": (
                    "Two to four distinct public steps to investigate this request. "
                    "Select the checks in the order you intend to perform them. "
                    "The server already supplies the case ID."
                ),
            }
        elif key != "action":
            properties[key] = {"type": "string"}
            if choices:
                properties[key]["enum"] = choices
    return [
        # A memory read has no filing plan or model-selected arguments.
        {
            "type": "function", "name": name, "strict": True,
            "description": "Recall the claim's status, decision and closure record without rechecking it.",
            "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        } if name == "get_claim_status" else {
            "type": "function", "name": name, "strict": True,
            "description": (
                "Choose this action from the menu. Its lookup arguments are already bound."
                if "action" in fields else "Submit a proposed finding for verification."
            ),
            "parameters": {
                "type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False,
            },
        }
        for name in fields.get("action", ["submit_finding"])
    ]


class OpenAIModel:
    def __init__(self, key: str, name: str):
        self.name = name
        self._key = key
        self.usage = {"requests": 0, "input_tokens": 0, "output_tokens": 0}

    async def generate(self, instructions: str, prompt: str, fields: Fields) -> dict[str, str]:
        self.usage["requests"] += 1
        try:
            async with AsyncOpenAI(
                api_key=self._key, base_url="https://api.openai.com/v1", max_retries=0
            ) as client:
                response = await client.responses.create(
                    model=self.name, store=False, instructions=instructions, input=prompt,
                    tools=functions(fields), tool_choice="required", parallel_tool_calls=False,
                    max_output_tokens=512,
                )
        except APITimeoutError as exc:
            raise TimeoutError from exc
        except APIStatusError as exc:
            raise ModelError(f"OpenAI returned HTTP {exc.status_code}. Check API access and model.") from exc
        except OpenAIError as exc:
            raise ModelError("OpenAI request failed. Check connectivity and retry.") from exc

        if response.usage:
            for key in ("input_tokens", "output_tokens"):
                self.usage[key] += getattr(response.usage, key)
        calls = [item for item in response.output if item.type == "function_call"]
        if response.status != "completed" or len(calls) != 1:
            raise ModelError("Model did not return a single complete function call.")
        call = calls[0]
        if call.name not in fields.get("action", ["submit_finding"]):
            raise ModelError("Model requested an unavailable function.")
        try:
            args = json.loads(call.arguments)
        except ValueError as exc:
            raise ModelError("Malformed function arguments.") from exc
        if not isinstance(args, dict) or "action" in args:
            raise ModelError("Unexpected function arguments.")
        if call.name == "get_claim_status":
            if args:
                raise ModelError("Memory lookup arguments are bound to the current claim.")
            return {"action": call.name, "plan": "Read the recorded claim status"}
        if "plan" in fields:
            steps = args.get("plan")
            if (
                not isinstance(steps, list) or not 2 <= len(steps) <= 4
                or not all(step in PLAN_STEPS for step in steps)
                or len(set(steps)) != len(steps)
            ):
                raise ModelError("Incomplete investigation plan. Retry.")
            args["plan"] = " → ".join(steps)
        return {"action": call.name, **args} if "action" in fields else args
