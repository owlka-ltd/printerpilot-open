"""Provider adapters against a recording fake transport. No network."""
import json

import pytest

from printerpilot_hub.llm import capabilities as caps_mod
from printerpilot_hub.llm.errors import OutputError, ProviderAuthError, ProviderError, RequestRejected
from printerpilot_hub.llm.providers import AnthropicProvider, GeminiProvider, OpenAICompatible

KEY = "sk-SECRETKEY-1234567890"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}}


class Transport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, body))
        return self.responses.pop(0)


def oa_reply(text):
    return 200, {"choices": [{"message": {"content": text}}]}


def make(cls, tr, kind, model="m", base="https://x.example/v1", key=KEY, **ov):
    return cls(provider_id="p", base_url=base, model=model, key=key, post=tr,
               capabilities=caps_mod.resolve(kind, model, base, "p", ov or None))


async def test_openai_sends_json_schema_when_supported():
    tr = Transport(oa_reply('{"a":"1"}'))
    p = make(OpenAICompatible, tr, "openai_compatible", structured_output=True)
    assert await p.complete_json("sys", "user", SCHEMA) == {"a": "1"}
    url, headers, body = tr.calls[0]
    assert url == "https://x.example/v1/chat/completions" and headers["Authorization"] == f"Bearer {KEY}"
    assert body["response_format"]["type"] == "json_schema" and body["response_format"]["json_schema"]["schema"] == SCHEMA


async def test_openai_falls_back_to_prompt_json_when_response_format_rejected():
    tr = Transport((400, {"error": {"message": "response_format not supported"}}), oa_reply('{"a":"2"}'),
                   oa_reply('{"a":"3"}'))
    p = make(OpenAICompatible, tr, "openai_compatible", structured_output=True)
    assert await p.complete_json("sys", "user", SCHEMA) == {"a": "2"}
    assert "response_format" in tr.calls[0][2] and "response_format" not in tr.calls[1][2]
    assert json.dumps(SCHEMA, separators=(",", ":")) in tr.calls[1][2]["messages"][0]["content"]
    assert await p.complete_json("sys", "user", SCHEMA) == {"a": "3"}
    assert len(tr.calls) == 3 and "response_format" not in tr.calls[2][2]      # rejection remembered


async def test_fallback_is_not_triggered_by_a_401():
    tr = Transport((401, {}), oa_reply("{}"))
    p = make(OpenAICompatible, tr, "openai_compatible", structured_output=True)
    with pytest.raises(ProviderAuthError):
        await p.complete_json("s", "u", SCHEMA)
    assert len(tr.calls) == 1


async def test_prompt_json_used_directly_when_structured_output_not_declared():
    tr = Transport(oa_reply('Sure: {"a":"4"} done'))
    p = make(OpenAICompatible, tr, "openai_compatible")      # unknown model: nothing declared
    assert await p.complete_json("s", "u", SCHEMA) == {"a": "4"}
    assert "response_format" not in tr.calls[0][2]


async def test_unparseable_json_is_output_error():
    p = make(OpenAICompatible, Transport(oa_reply("no json here")), "openai_compatible")
    with pytest.raises(OutputError):
        await p.complete_json("s", "u", SCHEMA)


async def test_local_provider_needs_no_key_and_sends_no_auth_header():
    tr = Transport(oa_reply("hi"))
    p = make(OpenAICompatible, tr, "openai_compatible", model="llava:7b", base="http://localhost:11434/v1", key=None)
    assert p.capabilities.local and p.capabilities.vision and p.capabilities.cost_per_mtok_in == 0.0
    assert await p.complete("s", "u") == "hi"
    assert "Authorization" not in tr.calls[0][1] and tr.calls[0][0].startswith("http://localhost:11434/")


@pytest.mark.parametrize("cls,kind,reply", [
    (OpenAICompatible, "openai_compatible", None), (AnthropicProvider, "anthropic", None), (GeminiProvider, "gemini", None)])
async def test_401_error_never_contains_the_key(cls, kind, reply):
    body = {"error": {"message": f"Incorrect API key provided: {KEY}"}}
    p = make(cls, Transport((401, body), (403, body), (500, body), (400, body)), kind)
    for _ in range(4):
        with pytest.raises(ProviderError) as ei:
            await p.complete("s", "u")
        e = ei.value
        for text in (str(e), repr(e), e.reason, e.fix, str(e.args)):
            assert KEY not in text and "SECRETKEY" not in text
    assert KEY not in repr(p)


async def test_key_echoed_in_a_400_message_is_scrubbed():
    p = make(OpenAICompatible, Transport((400, {"error": {"message": f"bad {KEY} here"}})), "openai_compatible")
    with pytest.raises(RequestRejected) as ei:
        await p.complete("s", "u")
    assert KEY not in str(ei.value) and "[key]" in str(ei.value)


async def test_error_mapping():
    p = make(OpenAICompatible, Transport((404, {}), (429, {}), (503, {})), "openai_compatible")
    for want in ("model or address", "rate or spending", "HTTP 503"):
        with pytest.raises(ProviderError, match=want):
            await p.complete("s", "u")


async def test_openai_image_message_shape():
    tr = Transport(oa_reply("a warped corner"))
    p = make(OpenAICompatible, tr, "openai_compatible", model="gpt-4o")
    assert await p.describe_image(PNG, "what?") == "a warped corner"
    part = tr.calls[0][2]["messages"][-1]["content"][1]
    assert part["image_url"]["url"].startswith("data:image/png;base64,")


async def test_non_image_bytes_refused_before_any_call():
    tr = Transport()
    p = make(OpenAICompatible, tr, "openai_compatible", model="gpt-4o")
    with pytest.raises(OutputError):
        await p.describe_image(b"G28\nG1 X0", "what?")
    assert tr.calls == []


async def test_anthropic_wire_format():
    tr = Transport((200, {"content": [{"type": "tool_use", "name": "answer", "input": {"a": "5"}}]}),
                   (200, {"content": [{"type": "text", "text": "hello"}]}))
    p = make(AnthropicProvider, tr, "anthropic", model="claude-sonnet-4-5", base="https://api.anthropic.com")
    assert await p.complete_json("s", "u", SCHEMA) == {"a": "5"}
    url, headers, body = tr.calls[0]
    assert url == "https://api.anthropic.com/v1/messages" and headers["x-api-key"] == KEY
    assert headers["anthropic-version"] and body["tool_choice"]["name"] == "answer" and body["system"] == "s"
    assert await p.describe_image(PNG, "q") == "hello"
    img = tr.calls[1][2]["messages"][0]["content"][0]
    assert img["type"] == "image" and img["source"]["media_type"] == "image/png"


async def test_gemini_wire_format_key_in_header_not_url():
    tr = Transport((200, {"candidates": [{"content": {"parts": [{"text": '{"a":"6"}'}]}}]}),
                   (200, {"candidates": [{"content": {"parts": [{"text": "seen"}]}}]}))
    p = make(GeminiProvider, tr, "gemini", model="gemini-2.5-flash", base="https://generativelanguage.googleapis.com")
    assert await p.complete_json("s", "u", SCHEMA) == {"a": "6"}
    url, headers, body = tr.calls[0]
    assert url.endswith("/v1beta/models/gemini-2.5-flash:generateContent") and KEY not in url
    assert headers["x-goog-api-key"] == KEY and body["generationConfig"]["responseMimeType"] == "application/json"
    assert await p.describe_image(PNG, "q") == "seen"
    assert tr.calls[1][2]["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "image/png"


def test_capability_matrix_resolution():
    c = caps_mod.resolve("openai_compatible", "deepseek-chat", "https://api.deepseek.com/v1")
    assert not c.vision and c.structured_output and not c.local
    assert caps_mod.resolve("openai_compatible", "gpt-4o-mini", "https://x").cost_per_mtok_in == 0.15   # longest prefix
    assert caps_mod.resolve("anthropic", "claude-opus-4", "https://x").cost_per_mtok_out == 75.0
    u = caps_mod.resolve("openai_compatible", "some-new-model", "http://127.0.0.1:1234/v1")
    assert not u.vision and not u.structured_output and u.local            # unknown = conservative
    assert caps_mod.resolve("openai_compatible", "x", "https://a", overrides={"vision": True}).vision
