"""/v1/llm/* routes and BYO-key storage. No network, no real Keychain."""
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.llm.config import LLMStore
from printerpilot_hub.llm.errors import ProviderAuthError
from printerpilot_hub.llm.providers import OpenAICompatible
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

KEY = "sk-ROUTEKEY-abcdef123456"


class Transport:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    async def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, body))
        return self.responses.pop(0)


async def nothing_configured(hub) -> bool:
    """No AI is set up.

    Asserted on the two fields that mean that, rather than on the whole payload. The payload also
    carries `claude_on_this_mac` -- whether this Mac has a Claude that could be set up WITHOUT a key --
    and that is a different question with a different answer, so an exact-equality check here would fail
    every time the response honestly grew.
    """
    body = await (await hub.get("/v1/llm/providers", headers=hub.h)).json()
    return body["default"] is None and body["providers"] == []


@pytest.fixture
async def hub(isolated_dirs):
    keys = MemoryStore()
    transport = Transport()
    llm = LLMStore(keys=keys, post=transport)
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), llm=llm)
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.keys, client.transport, client.ctx = keys, transport, ctx
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


async def test_every_llm_route_requires_auth(hub):
    for method, path in (("get", "/v1/llm/providers"), ("put", "/v1/llm/providers/openai"),
                         ("delete", "/v1/llm/providers/openai"), ("post", "/v1/llm/probe/openai")):
        r = await getattr(hub, method)(path)
        assert r.status == 401, path
        r = await getattr(hub, method)(path, headers={"Authorization": "Bearer wrong"})
        assert r.status == 401, path


async def test_empty_list_and_health(hub):
    assert await nothing_configured(hub)
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert h["llm"] == {"default": None, "providers_configured": 0}


async def test_put_stores_key_in_keychain_only_and_never_echoes_it(hub):
    r = await hub.put("/v1/llm/providers/openai", headers=hub.h,
                      json={"model": "gpt-4o", "key": KEY, "enabled": True})
    assert r.status == 200
    body = await r.json()
    assert body["has_key"] is True and body["is_default"] is True and body["base_url"] == "https://api.openai.com/v1"
    assert body["capabilities"]["vision"] is True and KEY not in json.dumps(body)
    assert hub.keys.get("openai") == {"key": KEY}                     # went to the key store
    assert KEY not in paths.llm_config_path().read_text()             # never in the config file
    for path in ("/v1/llm/providers", "/v1/health"):
        assert KEY not in await (await hub.get(path, headers=hub.h)).text()
    lst = await (await hub.get("/v1/llm/providers", headers=hub.h)).json()
    assert lst["default"] == "openai" and lst["providers"][0]["has_key"] is True
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert h["llm"] == {"default": "openai", "providers_configured": 1}


async def test_put_without_key_keeps_the_existing_key(hub):
    await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o", "key": KEY})
    r = await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o-mini", "enabled": False})
    body = await r.json()
    assert body["model"] == "gpt-4o-mini" and body["enabled"] is False and body["has_key"] is True
    assert hub.keys.get("openai") == {"key": KEY}


async def test_put_validation(hub):
    bad = [("openai", {"enabled": True}),                                   # no model
           ("Bad Id!", {"model": "m", "base_url": "https://x"}),            # bad id
           ("mine", {"model": "m"}),                                        # unknown id, no base url
           ("mine", {"model": "m", "base_url": "http://api.example.com/v1"}),   # plain http to the internet
           ("mine", {"model": "m", "base_url": "ftp://x"}),
           ("openai", {"model": "m", "key": ""}),
           ("openai", {"model": "m", "enabled": "yes"}),
           ("openai", {"model": "m", "capabilities": {"vision": "yes"}})]
    for pid, body in bad:
        r = await hub.put(f"/v1/llm/providers/{pid.replace(' ', '%20')}", headers=hub.h, json=body)
        assert r.status == 422, (pid, body)
        assert (await r.json())["reason"]
    r = await hub.put("/v1/llm/providers/openai", headers=hub.h, data="nope")
    assert r.status == 400
    assert await nothing_configured(hub)


async def test_local_ollama_needs_no_key_and_lan_http_is_allowed(hub):
    r = await hub.put("/v1/llm/providers/ollama", headers=hub.h, json={"model": "llava:7b"})
    body = await r.json()
    assert r.status == 200 and body["capabilities"]["local"] and body["has_key"] is False
    r = await hub.put("/v1/llm/providers/lan", headers=hub.h,
                      json={"model": "m", "base_url": "http://192.168.50.50:8000/v1"})
    assert r.status == 200


async def test_explicit_default_switch(hub):
    await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o", "key": KEY})
    await hub.put("/v1/llm/providers/ollama", headers=hub.h, json={"model": "llava", "default": True})
    assert (await (await hub.get("/v1/llm/providers", headers=hub.h)).json())["default"] == "ollama"


async def test_delete_removes_config_and_key(hub):
    await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o", "key": KEY})
    r = await hub.delete("/v1/llm/providers/openai", headers=hub.h)
    assert r.status == 200 and hub.keys.get("openai") is None
    assert await nothing_configured(hub)
    assert (await hub.delete("/v1/llm/providers/openai", headers=hub.h)).status == 404


async def test_probe_ok(hub):
    await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o", "key": KEY})
    hub.transport.responses.append((200, {"choices": [{"message": {"content": "OK"}}]}))
    r = await hub.post("/v1/llm/probe/openai", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and body["ok"] is True and body["model"] == "gpt-4o" and body["latency_ms"] >= 0
    assert "error" not in body and len(hub.transport.calls) == 1


async def test_probe_bad_key_reports_plainly_without_the_key(hub):
    await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o", "key": KEY})
    hub.transport.responses.append((401, {"error": {"message": f"Incorrect API key {KEY}"}}))
    r = await hub.post("/v1/llm/probe/openai", headers=hub.h)
    text = await r.text()
    body = json.loads(text)
    assert body["ok"] is False and "rejected the API key" in body["error"] and KEY not in text


async def test_probe_without_a_key_makes_no_call(hub):
    await hub.put("/v1/llm/providers/openai", headers=hub.h, json={"model": "gpt-4o"})
    body = await (await hub.post("/v1/llm/probe/openai", headers=hub.h)).json()
    assert body["ok"] is False and "No API key" in body["error"] and hub.transport.calls == []


async def test_probe_unknown_provider_404(hub):
    assert (await hub.post("/v1/llm/probe/nope", headers=hub.h)).status == 404


def test_store_builds_the_right_provider_and_refuses_keyless_remote(isolated_dirs):
    from printerpilot_hub.llm.errors import NotConfigured
    s = LLMStore(keys=MemoryStore())
    s.put("openai", {"model": "gpt-4o"})
    with pytest.raises(NotConfigured):
        s.provider("openai")
    s.keys.set("openai", {"key": KEY})
    p = s.default_provider()
    assert isinstance(p, OpenAICompatible) and KEY not in repr(p)
    s.put("anthropic", {"model": "claude-sonnet-4-5", "key": KEY})
    assert s.provider("anthropic").kind == "anthropic"


def test_keychain_store_uses_the_llm_service():
    from printerpilot_hub.credentials import KeychainStore, SERVICE
    from printerpilot_hub.llm.config import KEY_SERVICE
    assert KEY_SERVICE == "printerpilot-llm" and KeychainStore().service == SERVICE
    assert KeychainStore(KEY_SERVICE).service == "printerpilot-llm"
