"""Google Gemini generateContent. The key goes in a header, never the URL, so it cannot leak via a URL."""
from __future__ import annotations

from typing import Any

from ..errors import OutputError
from .base import Provider, image_b64, json_instruction, parse_json_object


class GeminiProvider(Provider):
    kind = "gemini"

    async def _generate(self, system: str, parts: list[dict], max_tokens: int, json_mode: bool = False) -> str:
        gen: dict[str, Any] = {"maxOutputTokens": max_tokens}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        body: dict[str, Any] = {"contents": [{"role": "user", "parts": parts}], "generationConfig": gen}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        data = await self._send(f"{self.base_url}/v1beta/models/{self.model}:generateContent",
                                {"Content-Type": "application/json", "x-goog-api-key": self._key}, body)
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError, AttributeError):
            raise OutputError("The AI provider sent an empty answer.", "Try again.") from None

    async def complete(self, system: str, user: str, *, max_tokens: int = 1024) -> str:
        return await self._generate(system, [{"text": user}], max_tokens)

    async def complete_json(self, system: str, user: str, schema: dict, *, max_tokens: int = 2048) -> dict:
        text = await self._generate(f"{system}\n\n{json_instruction(schema)}".strip(), [{"text": user}],
                                    max_tokens, json_mode=True)
        return parse_json_object(text)

    async def describe_image(self, image: bytes, prompt: str, *, system: str = "", max_tokens: int = 1024) -> str:
        mime, b64 = image_b64(image)
        return await self._generate(system, [{"text": prompt}, {"inlineData": {"mimeType": mime, "data": b64}}],
                                    max_tokens)
