"""Exercise the real SDK against an in-memory HTTP transport. No API key required."""

import asyncio
import json

import httpx
import pytest
from openai import AsyncOpenAI

from relay.agent import openai_model
from relay.agent.model import ModelError


def adapter(monkeypatch, handler):
    def client(**kwargs):
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return AsyncOpenAI(**kwargs, http_client=http)

    monkeypatch.setattr(openai_model, "AsyncOpenAI", client)
    return openai_model.OpenAIModel("test-only", "test-model")


def tool_response(name, arguments):
    return httpx.Response(200, json={
        "id": "resp_test", "object": "response", "status": "completed",
        "model": "test-model", "created_at": 1,
        "output": [{
            "type": "function_call", "call_id": "call_test",
            "name": name, "arguments": json.dumps(arguments),
        }],
    })


def test_openai_function_calls_and_submission(monkeypatch):
    def handler(request):
        assert request.url.path == "/v1/responses"
        body = json.loads(request.content)
        assert body["store"] is False
        assert body["parallel_tool_calls"] is False
        assert body["tool_choice"] == "required"
        assert all(t["strict"] for t in body["tools"])
        names = [t["name"] for t in body["tools"]]
        if names == ["submit_finding"]:
            return tool_response("submit_finding", {"decision": "within_term"})
        assert names == ["get_claim", "standard_policy"]
        choices = body["tools"][0]["parameters"]["properties"]["plan"]["items"]["enum"]
        assert choices == openai_model.PLAN_STEPS
        return tool_response("get_claim", {"plan": choices[:2]})

    model = adapter(monkeypatch, handler)
    fields = {"plan": [], "action": ["get_claim", "standard_policy"]}
    initial = asyncio.run(model.generate("role", "question", fields))
    assert initial == {"action": "get_claim", "plan": " → ".join(openai_model.PLAN_STEPS[:2])}
    fields = {"decision": ["within_term", "outside_term"]}
    assert asyncio.run(model.generate("role", "question", fields)) == {"decision": "within_term"}


def test_memory_tool_is_bound_and_does_not_require_a_filing_plan(monkeypatch):
    def handler(request):
        tools = json.loads(request.content)["tools"]
        assert tools[1]["parameters"]["properties"] == {}
        assert tools[0]["parameters"]["required"] == ["plan"]
        return tool_response("get_claim_status", {})

    fields = {"plan": [], "action": ["get_claim", "get_claim_status"]}
    reply = asyncio.run(adapter(monkeypatch, handler).generate("role", "question", fields))
    assert reply["action"] == "get_claim_status"
    bad = adapter(monkeypatch, lambda _: tool_response("get_claim_status", {"claim_id": "C999"}))
    with pytest.raises(ModelError):
        asyncio.run(bad.generate("role", "question", fields))


def test_openai_errors_are_safe_to_display(monkeypatch):
    model = adapter(monkeypatch, lambda _: httpx.Response(401, json={"error": {"message": "sensitive"}}))
    with pytest.raises(ModelError, match="401") as error:
        asyncio.run(model.generate("role", "question", {"action": ["get_claim"]}))
    assert "sensitive" not in str(error.value)


def test_unexpected_function_is_rejected(monkeypatch):
    model = adapter(monkeypatch, lambda _: tool_response("approve", {}))
    with pytest.raises(ModelError, match="unavailable function"):
        asyncio.run(model.generate("role", "question", {"action": ["get_claim"]}))


@pytest.mark.parametrize("plan", ["C101", [openai_model.PLAN_STEPS[0], "Check manufacturing dates"]])
def test_reject_unsupported_plan(monkeypatch, plan):
    model = adapter(monkeypatch, lambda _: tool_response("get_claim", {"plan": plan}))
    with pytest.raises(ModelError, match="plan"):
        asyncio.run(model.generate("role", "question", {"plan": [], "action": ["get_claim"]}))
