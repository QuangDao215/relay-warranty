"""Model boundary. The model selects actions, but never executes them."""

import asyncio
import json
from pathlib import Path
from typing import Protocol

type Fields = dict[str, list[str]]  # Empty list = free text. Otherwise one allowed value.


class ModelError(Exception):
    pass


class InvalidSelection(ModelError):
    """A structurally valid provider response failed the local field constraints."""


class Model(Protocol):
    name: str

    async def generate(self, instructions: str, prompt: str, fields: Fields) -> dict[str, str]:
        ...


class AppleModel:
    name = "Apple Foundation Models (on-device)"

    async def generate(self, instructions: str, prompt: str, fields: Fields) -> dict[str, str]:
        request = {
            "instructions": instructions,
            "prompt": prompt,
            "fields": [{"name": k, "choices": v} for k, v in fields.items()],
        }
        try:
            process = await asyncio.create_subprocess_exec(
                "swift", str(Path(__file__).with_name("apple.swift")),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as exc:
            raise ModelError("Local inference needs Swift and macOS 26+ with Apple Intelligence.") from exc
        try:
            output, _ = await process.communicate(json.dumps(request).encode())
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode:
            raise ModelError("Local model unavailable. Check Apple Intelligence and Swift, then retry.")
        try:
            return json.loads(output)
        except (ValueError, UnicodeError) as exc:
            raise ModelError("Invalid model response. Retry the investigation.") from exc
