"""Chat-completions wire format. One adapter, many providers (OpenAI, DeepSeek, Groq, Together, vLLM,
LM Studio, Ollama), selected purely by `base_url`."""
from __future__ import annotations

from typing import Any

from ..errors import OutputError, RequestRejected
from .base import Provider, image_b64, json_instruction, parse_json_object


class OpenAICompatible(Provider):
    kind = "openai_compatible"

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self._key:
            h["Authorization"] = f"Bearer {self._key}"
        return h

    async def _chat(self, messages: list[dict], max_tokens: int, extra: dict | None = None) -> str:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "max_tokens": max_tokens}
        body.update(extra or {})
        data = await self._send(f"{self.base_url}/chat/completions", self._headers(), body)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise OutputError("The AI provider sent an empty answer.", "Try again.") from None
        if isinstance(content, list):      # some gateways return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if not isinstance(content, str):
            raise OutputError("The AI provider sent an empty answer.", "Try again.")
        return content

    @staticmethod
    def _msgs(system: str, user: Any) -> list[dict]:
        m = [{"role": "system", "content": system}] if system else []
        return m + [{"role": "user", "content": user}]

    async def complete(self, system: str, user: str, *, max_tokens: int = 1024) -> str:
        return await self._chat(self._msgs(system, user), max_tokens)

    async def complete_json(self, system: str, user: str, schema: dict, *, max_tokens: int = 2048) -> dict:
        if self._caps.structured_output and not getattr(self, "_schema_rejected", False):
            rf = {"response_format": {"type": "json_schema",
                                      "json_schema": {"name": "answer", "schema": schema}}}
            try:
                return parse_json_object(await self._chat(self._msgs(system, user), max_tokens, rf))
            except RequestRejected:
                self._schema_rejected = True      # Ollama / older gateways: remember, fall through
        return parse_json_object(await self._chat(
            self._msgs(f"{system}\n\n{json_instruction(schema)}".strip(), user), max_tokens))

    async def describe_image(self, image: bytes, prompt: str, *, system: str = "", max_tokens: int = 1024) -> str:
        mime, b64 = image_b64(image)
        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]
        return await self._chat(self._msgs(system, content), max_tokens)
