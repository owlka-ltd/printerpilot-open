"""A scripted provider: lets the eval harness and the tests run with no network at all."""
from __future__ import annotations

from typing import Any

from ..capabilities import ModelCapabilities
from ..providers.base import Provider


class ScriptedProvider(Provider):
    kind = "fake"
    scripted = True

    def __init__(self, *, capabilities: ModelCapabilities | None = None, text: str = "ok",
                 json_out: dict | None = None, image_out: str = "{}", error: Exception | None = None):
        super().__init__(provider_id="fake", base_url="http://localhost", model="fake-model", key=None,
                         capabilities=capabilities or ModelCapabilities(True, True, True, 8000, 0.0, 0.0, True,
                                                                         "fake", "fake-model"))
        self.text, self.json_out, self.image_out, self.error = text, json_out or {}, image_out, error
        self.calls: list[tuple[str, Any]] = []

    def prime(self, case: dict) -> None:
        self.json_out = case.get("fake", {})

    async def complete(self, system, user, *, max_tokens=1024):
        self.calls.append(("complete", user))
        if self.error:
            raise self.error
        return self.text

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        self.calls.append(("complete_json", user))
        if self.error:
            raise self.error
        return self.json_out

    async def describe_image(self, image, prompt, *, system="", max_tokens=1024):
        self.calls.append(("describe_image", prompt))
        if self.error:
            raise self.error
        return self.image_out
