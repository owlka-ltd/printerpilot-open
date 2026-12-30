"""Provider ABC. Providers speak HTTP only (aiohttp, no vendor SDKs) through an injectable `post`."""
from __future__ import annotations

import abc
import asyncio
import base64
import json
import re
from typing import Any, Awaitable, Callable

import aiohttp

from ..capabilities import ModelCapabilities
from ..errors import OutputError, ProviderAuthError, ProviderError, RequestRejected

# post(url, headers, body, timeout_s) -> (http_status, parsed_json_or_{"_raw": text})
Poster = Callable[[str, dict, dict, float], Awaitable[tuple[int, Any]]]
TIMEOUT_S = 300.0   # local models can be slow


async def aiohttp_post(url: str, headers: dict, body: dict, timeout: float) -> tuple[int, Any]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
            async with s.post(url, headers=headers, json=body) as r:
                text = await r.text()
                try:
                    return r.status, json.loads(text)
                except ValueError:
                    return r.status, {"_raw": text[:500]}
    except (aiohttp.ClientError, asyncio.TimeoutError):
        # Deliberately no exception text: it can contain the URL and headers.
        raise ProviderError("Could not reach the AI provider.", "Check the base address and your network.") from None


_IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))
MAX_IMAGE_BYTES = 8 * 1024 * 1024


def image_mime(image: bytes) -> str:
    for magic, mime in _IMAGE_MAGIC:
        if image.startswith(magic):
            return mime
    if image[:4] == b"RIFF" and image[8:12] == b"WEBP":
        return "image/webp"
    raise OutputError("That is not a picture type the AI can read.", "Use a PNG, JPEG, GIF or WebP image.")


def image_b64(image: bytes) -> tuple[str, str]:
    if len(image) > MAX_IMAGE_BYTES:
        raise OutputError("The picture is too large to send.", "Use a smaller picture.")
    return image_mime(image), base64.b64encode(image).decode()


def parse_json_object(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        v = json.loads(t)
    except ValueError:
        i, j = t.find("{"), t.rfind("}")
        try:
            v = json.loads(t[i:j + 1]) if 0 <= i < j else None
        except ValueError:
            v = None
    if not isinstance(v, dict):
        raise OutputError("The AI did not answer in the expected format.", "Try again, or pick a different model.")
    return v


def json_instruction(schema: dict) -> str:
    return ("Reply with ONLY one JSON object, no prose and no code fences, matching this JSON Schema:\n"
            + json.dumps(schema, separators=(",", ":")))


class Provider(abc.ABC):
    kind = ""
    # Does this route need an API key before it can be used at all? True for every HTTP provider here.
    # Set False only by a route that authenticates some other way -- the Claude CLI uses the customer's
    # own signed-in subscription. Stated as a property of the provider rather than inferred from a
    # loopback base address, because "runs locally" and "needs no key" are different facts and a route
    # that conflated them would ask for a key it cannot use.
    needs_key = True
    # And does it have a web address at all? The CLI route has no endpoint to point at, so demanding
    # one would mean inventing a URL that is never fetched -- a field the customer must fill in with a
    # fiction, and a value a later reader would believe.
    needs_endpoint = True

    def __init__(self, *, provider_id: str, base_url: str, model: str, key: str | None,
                 capabilities: ModelCapabilities, post: Poster | None = None):
        self.provider_id = provider_id
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._key = key or ""
        self._caps = capabilities
        self._post = post or aiohttp_post

    def __repr__(self) -> str:        # never show the key
        return f"<{type(self).__name__} {self.provider_id} model={self.model}>"

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._caps

    # ---- the three things a provider can do ---------------------------------------------------
    @abc.abstractmethod
    async def complete(self, system: str, user: str, *, max_tokens: int = 1024) -> str: ...

    @abc.abstractmethod
    async def complete_json(self, system: str, user: str, schema: dict, *, max_tokens: int = 2048) -> dict: ...

    @abc.abstractmethod
    async def describe_image(self, image: bytes, prompt: str, *, system: str = "", max_tokens: int = 1024) -> str: ...

    # ---- shared plumbing -------------------------------------------------------------------------
    def scrub(self, text: str) -> str:
        return text.replace(self._key, "[key]") if self._key else text

    async def _send(self, url: str, headers: dict, body: dict) -> Any:
        status, data = await self._post(url, headers, body, TIMEOUT_S)
        if 200 <= status < 300:
            return data
        if status in (401, 403):     # the body is NOT quoted: providers echo partial keys here
            raise ProviderAuthError("The AI provider rejected the API key.",
                                    "Check the key in the AI settings, and paste it again if it was rotated.")
        if status == 404:
            raise ProviderError("The AI provider does not recognise that model or address.",
                                "Check the model name and base address in the AI settings.")
        if status == 429:
            raise ProviderError("The AI provider says you are over its rate or spending limit.",
                                "Wait a little, or check your plan with the provider.")
        msg = self.scrub(self._error_message(data))[:200]
        if status in (400, 422):
            raise RequestRejected(f"The AI provider refused the request{': ' + msg if msg else '.'}",
                                  "Try a different model.")
        raise ProviderError(f"The AI provider had a problem (HTTP {status}).", "Try again shortly.")

    @staticmethod
    def _error_message(data: Any) -> str:
        if isinstance(data, dict):
            e = data.get("error")
            if isinstance(e, dict) and isinstance(e.get("message"), str):
                return e["message"]
            if isinstance(e, str):
                return e
        return ""
