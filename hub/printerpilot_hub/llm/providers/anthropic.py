"""Anthropic Messages API."""
from __future__ import annotations

from typing import Any

from ..errors import OutputError
from .base import Provider, image_b64, parse_json_object

API_VERSION = "2023-06-01"


class AnthropicProvider(Provider):
    kind = "anthropic"

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "x-api-key": self._key, "anthropic-version": API_VERSION}

    async def _messages(self, system: str, content: Any, max_tokens: int, extra: dict | None = None) -> dict:
        body: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens,
                                "messages": [{"role": "user", "content": content}]}
        if system:
            body["system"] = system
        body.update(extra or {})
        return await self._send(f"{self.base_url}/v1/messages", self._headers(), body)

    @staticmethod
    def _text(data: dict) -> str:
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError, AttributeError):
            raise OutputError("The AI provider sent an empty answer.", "Try again.") from None

    async def complete(self, system: str, user: str, *, max_tokens: int = 1024) -> str:
        return self._text(await self._messages(system, user, max_tokens))

    async def complete_json(self, system: str, user: str, schema: dict, *, max_tokens: int = 2048) -> dict:
        # A forced tool call is the reliable way to get an object back from this API.
        extra = {"tools": [{"name": "answer", "description": "Return the answer.", "input_schema": schema}],
                 "tool_choice": {"type": "tool", "name": "answer"}}
        data = await self._messages(system, user, max_tokens, extra)
        for b in data.get("content", []) if isinstance(data, dict) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                return b["input"]
        return parse_json_object(self._text(data))

    async def describe_image(self, image: bytes, prompt: str, *, system: str = "", max_tokens: int = 1024) -> str:
        mime, b64 = image_b64(image)
        content = [{"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
                   {"type": "text", "text": prompt}]
        return self._text(await self._messages(system, content, max_tokens))
