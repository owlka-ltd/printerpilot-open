"""The subscription route: Claude through the `claude` command, with no API key anywhere.

NOTHING HERE SPAWNS `claude`. Every test drives the pure parts -- the environment the provider would
hand over, and how it reads what came back -- through a fake `create_subprocess_exec`. A test that needed
a signed-in subscription would be a test that only passes on one Mac, and the thing most worth pinning
is the key-stripping, which is observable without running anything at all.
"""
import asyncio
import json

import pytest

from printerpilot_hub.llm import capabilities as caps_mod
from printerpilot_hub.llm.config import DEFAULT_MODEL, LLMStore
from printerpilot_hub.llm.errors import NotConfigured, OutputError, ProviderError
from printerpilot_hub.llm.providers import KINDS, ClaudeCLIProvider
from printerpilot_hub.llm.providers import claude_cli

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}}


def make(model="claude-sonnet-5-5"):
    return ClaudeCLIProvider(provider_id="claude", base_url="", model=model, key=None,
                             capabilities=caps_mod.resolve("claude_cli", model, "", "claude"))


class FakeProc:
    def __init__(self, out=b"", err=b"", code=0):
        self._out, self._err, self.returncode = out, err, code
        self.killed = False

    async def communicate(self):
        return self._out, self._err

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


def spawn_recorder(monkeypatch, proc):
    """Capture the argv and env the provider WOULD have spawned, and run nothing."""
    seen = {}

    async def fake_exec(*argv, env=None, **kw):
        seen["argv"] = list(argv)
        seen["env"] = env
        seen["kw"] = kw
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    # AND SAY THE FAKE BINARY IS A MODERN ONE. `_supports_restricted` runs a REAL `claude --help`,
    # which cannot work on `/fake/claude`, so it answered False and the provider correctly dropped
    # `--restricted` -- turning the flag test red for a reason that exists only in the fake. Stubbed
    # rather than left alone so the flag assertions pin the provider instead of the stub.
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    return seen


def ok(text):
    return FakeProc(out=json.dumps({"type": "result", "subtype": "success", "is_error": False,
                                    "result": text}).encode())


# ---- the rule this provider exists to keep -------------------------------------------------------
@pytest.mark.parametrize("var", claude_cli.STRIP_ENV)
async def test_every_billing_escape_is_removed_from_the_environment(monkeypatch, var):
    """THE POINT OF THE WHOLE FILE. `claude` prefers a key when one is set, which would bill the key instead of the
    subscription -- the one thing the user ruled out. An inherited environment is the normal case on a dev box,
    so this must hold without anyone arranging it.

    PARAMETRISED OVER `STRIP_ENV` ITSELF, not over a hand-written pair. A review caught that: the test
    named only the two API-key variables, so deleting `ANTHROPIC_BASE_URL` -- which diverts the CLI onto
    a metered path with NO KEY AT ALL, and is the whole reason the list grew -- passed everywhere except
    a machine that happens to have Owlka checked out for the drift test. The four endpoint and provider
    overrides were the point of the change and were the part not pinned."""
    monkeypatch.setenv(var, "sk-ant-SHOULD-NEVER-BE-SPENT")
    seen = spawn_recorder(monkeypatch, ok("hi"))
    assert await make().complete("sys", "user") == "hi"
    assert var not in seen["env"]
    assert "sk-ant-SHOULD-NEVER-BE-SPENT" not in json.dumps(seen["env"])


async def test_the_rest_of_the_environment_survives(monkeypatch):
    """Stripping the key must not mean handing over an empty environment: `claude` needs HOME to find
    the signed-in credentials, and PATH to run at all."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    monkeypatch.setenv("HOME", "/Users/someone")
    seen = spawn_recorder(monkeypatch, ok("hi"))
    await make().complete("", "user")
    assert seen["env"]["HOME"] == "/Users/someone" and seen["env"].get("PATH")


def test_the_strip_list_has_not_quietly_shrunk():
    """A count, deliberately, as well as the names. Parametrising over the list means a SHORTER list
    silently runs fewer tests and still goes green -- the one failure mode the parametrize cannot see."""
    assert len(claude_cli.STRIP_ENV) == 10
    assert len(set(claude_cli.STRIP_ENV)) == 10, "duplicates would inflate the count without protecting"
    for name in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL", "CLAUDE_CODE_USE_BEDROCK",
                 "CLAUDE_CODE_USE_VERTEX"):
        assert name in claude_cli.STRIP_ENV, f"{name} diverts to a metered path with no key present"


async def test_no_key_is_required_to_build_the_provider():
    assert KINDS["claude_cli"].needs_key is False
    assert KINDS["claude_cli"].needs_endpoint is False
    assert KINDS["anthropic"].needs_key is True       # the key-billed API is unchanged


# ---- the flags that keep a call lean -------------------------------------------------------------
async def test_project_context_is_excluded_and_the_system_prompt_is_ours(monkeypatch):
    """A bare `claude -p` loaded this repo's CLAUDE.md and MCP servers: 20,771 tokens to answer
    `{"a":1}` against 439 with these flags. Dropping one of them silently restores that cost and makes
    the answer depend on the hub's working directory."""
    seen = spawn_recorder(monkeypatch, ok("hi"))
    await make().complete("BE TERSE", "user")
    argv = seen["argv"]
    for flag in ("-p", "--restricted", "--strict-mcp-config",
                 "--exclude-dynamic-system-prompt-sections"):
        assert flag in argv, flag
    assert argv[argv.index("--system-prompt") + 1] == "BE TERSE"
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    assert argv[-1] == "user"


async def test_an_empty_system_prompt_still_replaces_claude_codes_own(monkeypatch):
    """The flag is what REPLACES Claude Code's system prompt, so omitting it when the caller passes
    nothing would quietly undo the leanness. A default is passed instead."""
    seen = spawn_recorder(monkeypatch, ok("hi"))
    await make().complete("", "user")
    assert "--system-prompt" in seen["argv"]
    assert seen["argv"][seen["argv"].index("--system-prompt") + 1].strip() != ""


# ---- reading what came back ----------------------------------------------------------------------
async def test_structured_answers_are_parsed(monkeypatch):
    spawn_recorder(monkeypatch, ok('{"a":"1"}'))
    assert await make().complete_json("sys", "user", SCHEMA) == {"a": "1"}


async def test_a_refusal_inside_a_well_formed_envelope_is_a_failure(monkeypatch):
    """Exit 0 and valid JSON is not success. The CLI reports a refusal with `is_error`, and treating
    that envelope as an answer would hand a caller a result that was never given."""
    spawn_recorder(monkeypatch, FakeProc(out=json.dumps(
        {"type": "result", "is_error": True, "result": "refused"}).encode()))
    with pytest.raises(ProviderError):
        await make().complete("sys", "user")


async def test_an_empty_answer_is_a_failure_not_an_empty_string(monkeypatch):
    spawn_recorder(monkeypatch, FakeProc(out=json.dumps(
        {"type": "result", "is_error": False, "result": "   "}).encode()))
    with pytest.raises(OutputError):
        await make().complete("sys", "user")


async def test_output_that_is_not_json_is_an_output_error(monkeypatch):
    spawn_recorder(monkeypatch, FakeProc(out=b"command not found\n"))
    with pytest.raises(OutputError):
        await make().complete("sys", "user")


async def test_not_signed_in_says_so_and_says_what_to_do(monkeypatch):
    """The one failure worth naming, because the customer can fix it and the generic message would
    send them looking in the wrong place."""
    spawn_recorder(monkeypatch, FakeProc(err=b"Error: not authenticated. Run /login\n", code=1))
    with pytest.raises(NotConfigured) as e:
        await make().complete("sys", "user")
    assert "sign" in str(e.value).lower() or "sign" in getattr(e.value, "fix", "").lower()


async def test_another_failure_stays_generic_rather_than_guessing(monkeypatch):
    spawn_recorder(monkeypatch, FakeProc(err=b"segmentation fault\n", code=139))
    with pytest.raises(ProviderError):
        await make().complete("sys", "user")


async def test_a_timeout_kills_and_reaps_the_process(monkeypatch):
    """A hub runs for weeks. A killed call that is never waited on leaves a zombie each time."""
    proc = FakeProc()

    async def hang():
        await asyncio.sleep(3600)

    proc.communicate = hang
    spawn_recorder(monkeypatch, proc)
    monkeypatch.setattr("printerpilot_hub.llm.providers.claude_cli.TIMEOUT_S", 0.01)
    with pytest.raises(ProviderError):
        await make().complete("sys", "user")
    assert proc.killed


# ---- running out of allowance is a WAIT, not a fault ---------------------------------------------
def exhausted():
    return FakeProc(err=b"Claude usage limit reached. Your limit will reset at 3pm.\n", code=1)


async def test_running_out_of_allowance_falls_to_a_smaller_model(monkeypatch):
    """Without this the cap stops every AI feature in the app until the window resets, and the customer is
    told only that Claude "could not answer" -- true, and useless. The reference app's ladder, reused."""
    procs = [exhausted(), ok("answered by haiku")]
    models = []

    async def fake_exec(*argv, env=None, **kw):
        models.append(argv[argv.index("--model") + 1])
        return procs.pop(0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    assert await make("claude-sonnet-5-5").complete("sys", "user") == "answered by haiku"
    assert models == ["claude-sonnet-5-5", "haiku"]


async def test_an_ordinary_failure_is_not_retried(monkeypatch):
    """Retrying a signed-out Claude three times over turns one clear error into a slow one.

    ONE CONFIG DIR, STATED RATHER THAN ASSUMED. Sign-in discovery sweeps every Claude Code config dir
    on the Mac, and a developer's Mac has several -- so left to the real list this measured the
    machine, not the code. Pinned at one dir, which is what a customer has, and the property is then
    exact: nowhere else to look means not one spawn spent looking.
    """
    calls = []

    async def fake_exec(*argv, env=None, **kw):
        calls.append(argv)
        return FakeProc(err=b"not authenticated. Run /login\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None])
    with pytest.raises(NotConfigured):
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert len(calls) == 1


async def test_an_auth_failure_reported_on_STDOUT_is_still_read_as_not_signed_in(monkeypatch):
    """`claude` reports an expired token as exit 1 with an EMPTY STDERR and the reason inside the
    JSON envelope's `result`. Reading only stderr classified that as the generic "could not answer",
    which loses the one thing the customer can act on -- and stopped the fall-through to a sign-in
    that works. Caught on the live hub by a cold restart, not by any test that existed."""
    envelope = json.dumps({"type": "result", "is_error": True, "subtype": "success",
                           "result": "Failed to authenticate: OAuth session expired and could not "
                                     "be refreshed"}).encode()
    spawn_recorder(monkeypatch, FakeProc(out=envelope, err=b"", code=1))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None])

    with pytest.raises(NotConfigured) as e:
        await make().complete("sys", "user")
    assert "not signed in" in str(e.value).lower()


# ---- which sign-in on this Mac -------------------------------------------------------------------
#
# One Mac can hold SEVERAL Claude Code sign-ins: credentials belong to a config directory, so a
# signed-out `~/.claude` beside a signed-in one is an ordinary state. Measured on the user's Mac
# inside the hub's own launchd session: `~/.claude` answered "Failed to authenticate: OAuth session
# expired and could not be refreshed" (exit 1) while a second config dir answered "OK".

async def test_a_signed_out_default_falls_through_to_a_sign_in_that_works(monkeypatch):
    """The whole defect. Without this the hub reports "not signed in" on a Mac that plainly is."""
    seen = []

    async def fake_exec(*argv, env=None, **kw):
        seen.append((env or {}).get("CLAUDE_CONFIG_DIR"))
        if (env or {}).get("CLAUDE_CONFIG_DIR") == "/elsewhere":
            return ok("hi")
        return FakeProc(err=b"Failed to authenticate: OAuth session expired\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, "/elsewhere"])

    assert await make().complete("sys", "user") == "hi"
    # The default was tried FIRST, and the one that works is remembered for next time.
    assert seen[0] is None
    assert claude_cli.chosen_config_dir() == "/elsewhere"


async def test_a_working_default_never_probes_anywhere_else(monkeypatch):
    """The cost property. Virtually every customer's default config dir works, and they must pay
    nothing at all for a search that exists for the minority whose does not."""
    seen = []

    async def fake_exec(*argv, env=None, **kw):
        seen.append((env or {}).get("CLAUDE_CONFIG_DIR"))
        return ok("hi")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setattr(claude_cli, "config_dir_candidates",
                        lambda: [None, "/never", "/also-never"])

    assert await make().complete("sys", "user") == "hi"
    assert seen == [None], "a working default must cost exactly one spawn"


async def test_no_sign_in_anywhere_still_says_sign_in(monkeypatch):
    """Sweeping and finding nothing must not change the ANSWER -- only the thoroughness of the look.
    The customer is still told the one useful thing, and it is still about their own config dir."""
    async def fake_exec(*argv, env=None, **kw):
        return FakeProc(err=b"Error: not authenticated. Run /login\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, "/elsewhere"])

    with pytest.raises(NotConfigured) as e:
        await make().complete("sys", "user")
    # The MESSAGE, not just the exception type: the docstring promises the customer is told the one
    # useful thing, and only asserting the type would let that promise rot silently.
    assert "not signed in" in str(e.value).lower()
    # And nothing is remembered, so the next call looks again at whatever they just signed into.
    assert claude_cli.chosen_config_dir() is claude_cli._UNSET


async def test_an_empty_sweep_is_not_repeated_on_every_request(monkeypatch):
    """A sweep costs one spawn per config dir. Without the hold, a Mac with several signed-out dirs
    would re-sweep on EVERY request -- turning one clear error into a slow one at scale."""
    calls = []

    async def fake_exec(*argv, env=None, **kw):
        calls.append(argv)
        return FakeProc(err=b"Error: not authenticated. Run /login\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, "/a", "/b"])

    with pytest.raises(NotConfigured):
        await make().complete("sys", "user")
    after_first = len(calls)
    assert after_first > 1, "the first failure must sweep, or there is nothing to hold"

    with pytest.raises(NotConfigured):
        await make().complete("sys", "user")
    # The second request spends ONE spawn (its own attempt) and no sweep at all.
    assert len(calls) == after_first + 1


async def test_a_losing_sweep_cannot_wipe_a_winning_one(monkeypatch):
    """Two requests can sweep at once, and the one that started EARLIER can finish LAST. Clearing
    unconditionally would delete the good sign-in the other had just found, then hold "nothing
    works" for the full 15 s."""
    async def fake_exec(*argv, env=None, **kw):
        return FakeProc(err=b"Error: not authenticated. Run /login\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, "/a"])

    # Stand in for "another request found a working sign-in while this sweep was running".
    async def winner_lands_midway(*a, **k):
        claude_cli.remember_config_dir("/won")
        return FakeProc(err=b"Error: not authenticated. Run /login\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", winner_lands_midway)
    ok, _, _ = await ClaudeCLIProvider.discover_config_dir("p", 1.0)
    assert ok is False
    assert claude_cli.chosen_config_dir() == "/won", "a losing sweep must not undo a winning one"


async def test_a_remembered_sign_in_that_dies_is_re_opened(monkeypatch):
    """A token expires eventually. A hub that has run for weeks must not hold a dead choice until
    someone restarts it."""
    claude_cli.remember_config_dir("/stale")

    async def fake_exec(*argv, env=None, **kw):
        return FakeProc(err=b"Error: not authenticated. Run /login\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, "/elsewhere"])

    with pytest.raises(NotConfigured):
        await make().complete("sys", "user")
    assert claude_cli.chosen_config_dir() is claude_cli._UNSET


def test_the_default_config_dir_is_always_considered_first():
    """`None` first is the entire safety property: it means "leave the environment alone", which for
    virtually every customer is `~/.claude`, and it stops the search before it starts."""
    assert claude_cli.config_dir_candidates()[0] is None


def test_a_second_sign_in_on_the_mac_is_actually_FOUND(monkeypatch, tmp_path):
    """The discovery itself, against a SYNTHETIC home rather than this machine's.

    WHY NOT THE REAL HOME. The tests above all stub `config_dir_candidates`, which pins what the
    provider does with a list but not that the list is ever non-empty -- replacing the body with
    `return [None]` kept every one of them green. Asserting against the real home instead would make
    the test measure whoever is logged in, which conftest exists to prevent. A fake home does both:
    machine-independent, and red the moment discovery stops discovering.
    """
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".claude.json").write_text("{}")
    hosted = tmp_path / "Library/Application Support/com.example.someapp/claude-config"
    hosted.mkdir(parents=True)
    (hosted / ".claude.json").write_text("{}")
    # A directory with no Claude Code state in it is not a sign-in and must not cost a spawn.
    (tmp_path / "Library/Application Support/com.example.other/claude-config").mkdir(parents=True)

    monkeypatch.setattr(claude_cli.Path, "home", staticmethod(lambda: tmp_path))
    cands = claude_cli.config_dir_candidates()

    assert cands[0] is None, "the default is always first"
    assert str(hosted) in cands, "a sign-in hosted by another app must be found"
    assert str(tmp_path / ".claude") not in cands, "that is what None already means"
    assert not any("com.example.other" in str(c) for c in cands if c), \
        "a directory with no Claude Code state is not a sign-in"


def test_discovery_never_offers_the_same_directory_twice():
    """The dir `None` already resolves to must not also appear by name, or every customer pays a
    duplicate spawn for the one sign-in they have."""
    cands = claude_cli.config_dir_candidates()
    assert len(cands) == len(set(cands))
    import os as _os
    from pathlib import Path as _Path
    default = _os.environ.get("CLAUDE_CONFIG_DIR") or str(_Path.home() / ".claude")
    assert default not in cands


async def test_every_rung_exhausted_says_it_is_a_wait(monkeypatch):
    """The message must not read as a breakage. Nothing is wrong; the allowance is spent."""
    async def fake_exec(*argv, env=None, **kw):
        return exhausted()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    with pytest.raises(ProviderError) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert "allowance" in str(e.value).lower()


async def test_the_ladder_never_climbs(monkeypatch):
    """An exhausted Opus must fall to Sonnet, never the reverse: running out must not cost MORE."""
    procs = [exhausted(), ok("ok")]
    models = []

    async def fake_exec(*argv, env=None, **kw):
        models.append(argv[argv.index("--model") + 1])
        return procs.pop(0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    await make("claude-opus-5-5").complete("sys", "user")
    assert models == ["claude-opus-5-5", "sonnet"]


# ---- vision ---------------------------------------------------------------------------------------
async def test_an_image_is_scoped_to_one_directory_that_is_then_removed(monkeypatch):
    seen = spawn_recorder(monkeypatch, ok("Red"))
    assert await make().describe_image(PNG, "what colour?") == "Red"
    argv = seen["argv"]
    assert argv[argv.index("--allowed-tools") + 1] == "Read"
    scoped = argv[argv.index("--add-dir") + 1]
    assert scoped in argv[-1]                       # the prompt points inside the allowed directory
    import os
    assert not os.path.exists(scoped)               # and it is gone once the call returns


async def test_bytes_that_are_not_a_picture_are_refused_before_anything_is_spawned(monkeypatch):
    seen = spawn_recorder(monkeypatch, ok("x"))
    with pytest.raises(OutputError):
        await make().describe_image(b"not an image at all", "what colour?")
    assert "argv" not in seen


# ---- the default model, and that it is only a default --------------------------------------------
def test_the_default_model_is_the_best_sonnet(tmp_path, monkeypatch):
    """So a provider added with no model named gets Sonnet, and naming one overrides it."""
    monkeypatch.setattr("printerpilot_hub.paths.llm_config_path", lambda: tmp_path / "llm.json")
    store = LLMStore(keys=_NoKeys())
    assert DEFAULT_MODEL["claude_cli"] == "sonnet"
    assert store.put("claude", {"kind": "claude_cli"})["model"] == "sonnet"
    assert store.put("claude", {"model": "claude-opus-5-5"})["model"] == "claude-opus-5-5"


def test_the_subscription_route_stores_no_endpoint(tmp_path, monkeypatch):
    """Not a plausible-looking URL nothing ever fetches: a field a later reader would believe."""
    monkeypatch.setattr("printerpilot_hub.paths.llm_config_path", lambda: tmp_path / "llm.json")
    s = LLMStore(keys=_NoKeys()).put("claude", {"kind": "claude_cli"})
    assert s["base_url"] == "" and s["needs_key"] is False and s["needs_endpoint"] is False


def test_a_provider_is_built_with_no_key_saved(tmp_path, monkeypatch):
    """The whole journey: configure it, ask for it, get it -- never having typed a key. Before
    `needs_key` this raised NotConfigured, because the key check only forgave a loopback address."""
    monkeypatch.setattr("printerpilot_hub.paths.llm_config_path", lambda: tmp_path / "llm.json")
    store = LLMStore(keys=_NoKeys())
    store.put("claude", {"kind": "claude_cli"})
    p = store.provider("claude")
    assert isinstance(p, ClaudeCLIProvider) and p.model == "sonnet"


def test_the_key_billed_api_still_demands_a_key(tmp_path, monkeypatch):
    """The forgiveness must be the ROUTE's, not a hole. `anthropic` is the same vendor over HTTP and
    must still refuse without a key, or this change would have quietly disabled that check."""
    monkeypatch.setattr("printerpilot_hub.paths.llm_config_path", lambda: tmp_path / "llm.json")
    store = LLMStore(keys=_NoKeys())
    store.put("anthropic", {"kind": "anthropic"})
    with pytest.raises(NotConfigured):
        store.provider("anthropic")


def test_the_model_menu_offers_models_rather_than_prefixes():
    """`known_models` used to return _TABLE's keys, so the picker offered "claude-" -- not a model,
    and it would not answer."""
    models = caps_mod.known_models("claude_cli")
    assert models[0] == "sonnet"          # best first, not alphabetical
    assert all(not m.endswith("-") for m in models)
    assert "haiku" in models


def test_the_subscription_route_declares_vision_and_costs_nothing():
    c = caps_mod.resolve("claude_cli", "sonnet", "", "claude")
    assert c.vision and c.structured_output and c.tool_calls
    assert c.cost_per_mtok_in == 0.0 and c.cost_per_mtok_out == 0.0
    assert c.local is False                          # it is not a local model; it is a paid-for account


class _NoKeys:
    """A credential store with nothing in it. Deliberately not a mock that returns a key: the point of
    these tests is the no-key path."""

    def get(self, pid):
        return None

    def set(self, pid, value):
        raise AssertionError("the subscription route must never save a key")

    def delete(self, pid):
        return False


async def test_an_older_claude_loses_only_the_flags_it_cannot_take(monkeypatch):
    """A 2.1.233 build rejects `--restricted` outright with "unknown option", which killed AI entirely on the
    user's Mac. The flags it does not know are dropped rather than the feature being refused: the call then
    loads project context and costs more tokens, which is worse but working.

    Would fail if: the unsupported flags are sent anyway, or the provider refuses an older binary.
    """
    seen = spawn_recorder(monkeypatch, ok("hi"))
    monkeypatch.setattr(claude_cli.ClaudeCLIProvider, "_supports_restricted",
                        staticmethod(lambda _b: False))
    assert await make().complete("sys", "user") == "hi"
    argv = seen["argv"]
    assert "--restricted" not in argv
    assert "--exclude-dynamic-system-prompt-sections" not in argv
    # The flags that every build understands must survive, or the answer shape changes too.
    assert "-p" in argv and "--output-format" in argv and "json" in argv


# ---- the choice of sign-in is said in the log, once ------------------------------------------------------
OK_ENVELOPE = json.dumps({"is_error": False, "result": "OK"}).encode()
OWLKA_DIR = "/Users/x/Library/Application Support/com.owlka.desktop/claude-config"


def _answers_only_in(monkeypatch, good_dir):
    async def fake_exec(*argv, env=None, **kw):
        if (env or {}).get("CLAUDE_CONFIG_DIR") == good_dir:
            return FakeProc(out=OK_ENVELOPE)
        return FakeProc(err=b"Failed to authenticate: OAuth session expired\n", code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))


async def test_using_another_apps_sign_in_is_logged_with_whose_it_is_and_how_many(monkeypatch, caplog):
    """The log said nothing about a count and named only a path. REDDENS ON: announce_choice dropping the
    owner, the directory or the candidate count."""
    claude_cli._reset_discovery()
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, "/b", OWLKA_DIR])
    _answers_only_in(monkeypatch, OWLKA_DIR)
    caplog.set_level("INFO")
    ok, _, _ = await ClaudeCLIProvider.discover_config_dir("p", 1.0)
    assert ok
    recs = [r for r in caplog.records if r.name == claude_cli.log.name and "sign-in in use" in r.getMessage()]
    assert len(recs) == 1 and recs[0].levelname == "WARNING", "a foreign sign-in is a WARNING, which is read"
    msg = recs[0].getMessage()
    assert "kept by Owlka" in msg and OWLKA_DIR in msg and "3 candidate" in msg and "NOT this Mac's own" in msg
    claude_cli._reset_discovery()


async def test_the_same_choice_is_not_logged_twice(monkeypatch, caplog):
    claude_cli._reset_discovery()
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, OWLKA_DIR])
    _answers_only_in(monkeypatch, OWLKA_DIR)
    caplog.set_level("INFO")
    for _ in range(3):
        await ClaudeCLIProvider.discover_config_dir("p", 1.0)
    assert sum("sign-in in use" in r.getMessage() for r in caplog.records) == 1
    claude_cli._reset_discovery()


async def test_the_default_working_is_logged_quietly_not_as_a_warning(monkeypatch, caplog):
    claude_cli._reset_discovery()
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, OWLKA_DIR])
    _answers_only_in(monkeypatch, None)
    caplog.set_level("INFO")
    await ClaudeCLIProvider.discover_config_dir("p", 1.0)
    recs = [r for r in caplog.records if "sign-in in use" in r.getMessage()]
    assert len(recs) == 1 and recs[0].levelname == "INFO" and "this Mac's own" in recs[0].getMessage()
    claude_cli._reset_discovery()


def test_owning_app_is_named_for_people_and_unknown_apps_keep_their_id():
    assert claude_cli.owning_app(OWLKA_DIR) == "Owlka"
    assert claude_cli.owning_app("/h/Library/Application Support/com.example.app/claude-config") == "com.example.app"
    assert claude_cli.owning_app("/h/.claude") is None and claude_cli.owning_app(None) is None


# ---- WHEN the allowance comes back: read from the CLI's own words, or not said at all -------------
# Real wording, recorded from sessions on this Mac -- see the comment above `_RESET_RE`.
from datetime import datetime, timedelta  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

LON, NYC = ZoneInfo("Europe/London"), ZoneInfo("America/New_York")
NOW_LON = datetime(2026, 10, 17, 13, 43, tzinfo=LON)


def _said(raw, now=NOW_LON):
    at = claude_cli.parse_reset(raw, now)
    return None if at is None else claude_cli.describe_reset(at, now)


def test_reset_tomorrow_is_named_tomorrow():
    assert _said("You've hit your weekly limit · resets Oct 18 at 2am (Europe/London)") == "tomorrow at 2am"


def test_reset_later_today_says_only_the_time():
    assert _said("You've hit your session limit · resets 6:30pm (Europe/London)") == "at 6:30pm"


def test_a_bare_time_already_past_today_means_tomorrow():
    assert _said("You've hit your session limit · resets 1:10pm (Europe/London)") == "tomorrow at 1:10pm"


def test_reset_is_said_in_the_macs_zone_not_the_zone_the_cli_named():
    """The Mac is in New York at 18:00 on the 17th; 2am London on the 18th is 9pm on the 17th THERE."""
    now = datetime(2026, 10, 17, 18, 0, tzinfo=NYC)
    assert _said("hit your weekly limit · resets Oct 18 at 2am (Europe/London)", now) == "at 9pm"


def test_a_zoneless_reset_is_read_in_the_macs_own_zone():
    assert _said("hit your session limit · resets 12:50am", NOW_LON) == "tomorrow at 12:50am"


def test_a_far_off_reset_is_never_called_tomorrow():
    out = _said("hit your weekly limit · resets Oct 30 at 2am (Europe/London)")
    assert out == "Friday 30 Oct at 2am"
    assert "tomorrow" not in out


def test_a_reset_within_the_week_names_the_weekday():
    assert _said("hit your weekly limit · resets Oct 21 at 5pm (Europe/London)") == "Wednesday at 5pm"


def test_a_date_without_a_year_never_lands_in_the_past():
    now = datetime(2026, 12, 30, 9, 0, tzinfo=LON)
    at = claude_cli.parse_reset("hit your weekly limit · resets Jan 2 at 2am (Europe/London)", now)
    assert at.year == 2027 and at > now


def test_midnight_and_noon_are_read_correctly():
    assert claude_cli.parse_reset("resets 12am (Europe/London)", NOW_LON).hour == 0
    assert claude_cli.parse_reset("resets 12pm (Europe/London)", NOW_LON).hour == 12


@pytest.mark.parametrize("raw", [
    "", "Your limit will reset at 3pm.", "resets soon", "resets 25pm (Europe/London)",
    "resets 2am (Mars/Olympus)", "resets Feb 30 at 2am (Europe/London)", "resets Smarch 3 at 2am",
    "resets 2:99am (Europe/London)", "resets 0am (Europe/London)",
])
def test_anything_unreadable_parses_to_nothing(raw):
    assert claude_cli.parse_reset(raw, NOW_LON) is None


def test_the_real_cli_wording_counts_as_exhaustion():
    """It did not before: 'hit your weekly limit' matched none of the original markers, so the real
    message would have been reported as an ordinary failure with no ladder and no wait message."""
    assert claude_cli.is_exhausted("You've hit your weekly limit · resets 2am (Europe/London)")
    assert not claude_cli.is_exhausted("Failed to authenticate")


UNCHANGED_REASON = "Claude has used up this Mac's allowance for now."
UNCHANGED_FIX = "It will work again when the allowance resets. Tried claude-sonnet-5-5, haiku."


async def _run_all_exhausted(monkeypatch, err):
    async def fake_exec(*argv, env=None, **kw):
        return FakeProc(err=err, code=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    with pytest.raises(ProviderError) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    return e.value


async def test_an_unreadable_reset_leaves_the_old_message_word_for_word(monkeypatch):
    for err in (b"Claude usage limit reached. Your limit will reset at 3pm.\n",
                b"You've hit your weekly limit, try later\n"):
        e = await _run_all_exhausted(monkeypatch, err)
        assert (e.reason, e.fix) == (UNCHANGED_REASON, UNCHANGED_FIX)


def _machine_clock_is_london(monkeypatch):
    """These tests say "resets 5pm (Europe/London)" and expect "5pm", which is only true on a machine whose own clock is
    London's: the message is in the MACHINE's time, as it should be. A runner on UTC (or Windows) printed 4pm. Pins the
    clock the code reads to London's, so the test no longer depends on where it runs."""
    from printerpilot_hub.llm.providers import claude_cli as cc
    real_parse, real_describe = cc.parse_reset, cc.describe_reset
    monkeypatch.setattr(cc, "parse_reset", lambda raw, now=None: real_parse(raw, now or datetime.now(LON)))
    monkeypatch.setattr(cc, "describe_reset", lambda at, now=None: real_describe(at, now or datetime.now(LON)))


async def test_a_readable_reset_reaches_the_customer_message(monkeypatch):
    _machine_clock_is_london(monkeypatch)
    e = await _run_all_exhausted(
        monkeypatch, b"You've hit your weekly limit \xc2\xb7 resets 5pm (Europe/London)\n")
    assert e.reason == UNCHANGED_REASON
    assert e.fix.startswith("It will work again ") and "5pm" in e.fix
    assert "when the allowance resets" not in e.fix
    assert "None" not in e.fix and e.fix.endswith("Tried claude-sonnet-5-5, haiku.")


async def test_the_message_gives_the_earliest_reset_across_rungs(monkeypatch):
    now = datetime.now().astimezone()
    soon, late = now + timedelta(hours=30), now + timedelta(days=5)
    seq = [soon, late]

    async def fake_once(self, *a, **kw):
        raise claude_cli.ProviderExhausted("x", "y", reset_at=seq.pop(0))

    monkeypatch.setattr(ClaudeCLIProvider, "_run_once", fake_once)
    with pytest.raises(ProviderError) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert claude_cli.describe_reset(soon, now) in e.value.fix
    assert claude_cli.describe_reset(late, now) not in e.value.fix


# ---- review follow-ups: exit 0 with an error envelope; a parenthetical that is not a zone ----------
def _limit_envelope(result="You've hit your weekly limit \u00b7 resets 5pm (Europe/London)"):
    return FakeProc(out=json.dumps({"is_error": True, "result": result, "subtype": "success"}).encode(),
                    code=0)


async def test_a_limit_reported_in_an_exit_zero_envelope_still_reaches_the_ladder(monkeypatch):
    procs = [_limit_envelope(), ok("answered by haiku")]
    models = []

    async def fake_exec(*argv, env=None, **kw):
        models.append(argv[argv.index("--model") + 1])
        return procs.pop(0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    assert await make("claude-sonnet-5-5").complete("sys", "user") == "answered by haiku"
    assert len(models) == 2 and "haiku" in models[1]


async def test_an_exit_zero_envelope_limit_names_the_reset_when_every_rung_is_spent(monkeypatch):
    _machine_clock_is_london(monkeypatch)
    async def fake_exec(*argv, env=None, **kw):
        return _limit_envelope()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    with pytest.raises(ProviderError) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert "5pm" in e.value.fix and "when the allowance resets" not in e.value.fix


async def test_an_exit_zero_error_envelope_that_is_not_a_limit_is_still_a_plain_refusal(monkeypatch):
    async def fake_exec(*argv, env=None, **kw):
        return _limit_envelope("I can't help with that")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    with pytest.raises(ProviderError) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert e.value.reason == "Claude declined to answer that."


def test_a_bare_utc_zone_is_resolved_not_skipped():
    now = datetime(2026, 10, 17, 18, 0, tzinfo=NYC)           # 22:00 UTC
    assert _said("resets 1am (UTC)", now) == "at 9pm"          # 01:00 UTC on the 18th = 21:00 NYC


@pytest.mark.parametrize("raw", ["resets 5pm (BST)", "resets 5pm (soon)", "resets 5pm ()",
                                 "resets 5pm (../etc/passwd)", "resets Oct 18 at 2am (local time)"])
def test_a_parenthetical_that_is_not_a_zone_means_no_time_at_all(raw):
    assert claude_cli.parse_reset(raw, NOW_LON) is None


async def test_every_rung_exhausted_raises_the_exhausted_type_carrying_the_earliest_reset(monkeypatch):
    """What escapes the ladder must be tellable from an ordinary failure BY TYPE (the AI search depends on it).
    MUTATION: raise ProviderError instead of ProviderExhausted at the end of `_ladder`."""
    now = datetime.now().astimezone()
    soon, late = now + timedelta(hours=30), now + timedelta(days=5)
    seq = [soon, late]

    async def fake_once(self, *a, **kw):
        raise claude_cli.ProviderExhausted("x", "y", reset_at=seq.pop(0))

    monkeypatch.setattr(ClaudeCLIProvider, "_run_once", fake_once)
    with pytest.raises(claude_cli.ProviderExhausted) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert e.value.reset_at == soon and isinstance(e.value, ProviderError)


async def test_an_ordinary_failure_is_not_the_exhausted_type(monkeypatch):
    async def fake_once(self, *a, **kw):
        raise ProviderError("Claude could not answer.", "")

    monkeypatch.setattr(ClaudeCLIProvider, "_run_once", fake_once)
    with pytest.raises(ProviderError) as e:
        await make("claude-sonnet-5-5").complete("sys", "user")
    assert not isinstance(e.value, claude_cli.ProviderExhausted)


@pytest.fixture(autouse=True)
def _no_job_objects_for_a_fake_process(monkeypatch):
    """These tests hand `asyncio.create_subprocess_exec` a stand-in process. On Windows the provider starts Claude through
    `hostos.spawn`, which puts the child in a Job Object by its pid, and a stand-in has none. Switched off here, as
    `hostos._use_jobs` documents for a test; the Job Object path is proved by the Windows run (windows_assistant_smoke.py)."""
    from printerpilot_hub import hostos
    monkeypatch.setattr(hostos, "_use_jobs", lambda: False)
