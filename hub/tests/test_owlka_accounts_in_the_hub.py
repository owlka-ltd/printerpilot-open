"""PrinterPilot's hub runs `claude` on Owlka's ACCOUNTS when its sign-in is Owlka's folder (decision 5).

Why: Owlka's folder can be signed out (its keychain item removed) while the accounts Owlka manages still work, so a bare
folder login is a login that can lapse and need Terminal. Subscription only: a token is added, an API key never.
Nothing here spawns `claude`; the fake process records the environment it would have been given. Each test names its mutation.
"""
import asyncio
import json

import pytest

from claude_tab import signin
from printerpilot_hub.llm import capabilities as caps_mod
from printerpilot_hub.llm.errors import NotConfigured, ProviderExhausted
from printerpilot_hub.llm.providers import ClaudeCLIProvider, claude_cli

OWLKA = "/Users/x/Library/Application Support/com.owlka.desktop/claude-config"
LAPSED = json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}).encode()
CAPPED = json.dumps({"is_error": True, "result": "You've hit your weekly limit · resets 5pm (Europe/London)"}).encode()
OKAY = json.dumps({"is_error": False, "result": "ok"}).encode()


def make():
    return ClaudeCLIProvider(provider_id="claude", base_url="", model="claude-sonnet-5-5", key=None,
                             capabilities=caps_mod.resolve("claude_cli", "claude-sonnet-5-5", "", "claude"))


@pytest.fixture(autouse=True)
def accounts(tmp_path, monkeypatch):
    f = tmp_path / "accts.json"
    f.write_text(json.dumps({"accounts": [{"id": "a1"}, {"id": "a2"}], "active_id": "a1"}))
    monkeypatch.setattr(signin, "STATE_PATH", str(f))
    monkeypatch.setattr(signin, "read_token", lambda i: f"tok-{i}")
    monkeypatch.setattr(ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    monkeypatch.setattr(ClaudeCLIProvider, "_supports_restricted", staticmethod(lambda b: True))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-NEVER")
    signin.reset()
    claude_cli._reset_discovery()
    claude_cli.remember_config_dir(OWLKA)
    claude_cli._restored = True
    yield
    signin.reset()
    claude_cli._reset_discovery()


class Proc:
    def __init__(self, out, code):
        self.out, self.returncode = out, code

    async def communicate(self):
        return self.out, b""

    async def wait(self):
        return self.returncode


def fake_exec(monkeypatch, script):
    """script: token -> (stdout, exit code). Records the token each spawn ran with."""
    seen = []

    async def go(*argv, env=None, **kw):
        tok = env.get("CLAUDE_CODE_OAUTH_TOKEN")
        seen.append((tok, env.get("CLAUDE_CONFIG_DIR"), "ANTHROPIC_API_KEY" in env))
        return Proc(*script(tok))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", go)
    return seen


async def test_owlka_folder_runs_as_the_active_account_with_no_api_key(monkeypatch):
    """MUTATION: drop the token in _env -> the call runs as the bare (signed-out) folder, token None, red."""
    seen = fake_exec(monkeypatch, lambda t: (OKAY, 0))
    assert await make().complete("s", "u") == "ok"
    assert seen == [("tok-a1", OWLKA, False)]


async def test_a_lapsed_login_moves_to_the_next_account(monkeypatch):
    """MUTATION: remove the account loop in _run_once_on_accounts -> NotConfigured escapes after one try, red."""
    seen = fake_exec(monkeypatch, lambda t: (LAPSED, 1) if t == "tok-a1" else (OKAY, 0))
    assert await make().complete("s", "u") == "ok"
    assert [s[0] for s in seen] == ["tok-a1", "tok-a2"]


async def test_a_usage_limit_moves_to_the_next_account_before_the_model_steps_down(monkeypatch):
    """Account BEFORE model, as Owlka does. MUTATION: put the loop outside the model ladder -> a smaller model first, red."""
    models = []

    async def go(*argv, env=None, **kw):
        models.append((env.get("CLAUDE_CODE_OAUTH_TOKEN"), argv[argv.index("--model") + 1]))
        return Proc(*((CAPPED, 1) if env.get("CLAUDE_CODE_OAUTH_TOKEN") == "tok-a1" else (OKAY, 0)))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", go)
    assert await make().complete("s", "u") == "ok"
    assert models == [("tok-a1", "claude-sonnet-5-5"), ("tok-a2", "claude-sonnet-5-5")]


async def test_every_account_lapsed_is_still_a_clear_signed_out_error(monkeypatch):
    fake_exec(monkeypatch, lambda t: (LAPSED, 1))
    with pytest.raises(NotConfigured):
        await make()._run_once_on_accounts("u", "s", model="claude-sonnet-5-5")


async def test_every_account_capped_is_an_allowance_error_so_the_ladder_still_runs(monkeypatch):
    fake_exec(monkeypatch, lambda t: (CAPPED, 1))
    with pytest.raises(ProviderExhausted):
        await make()._run_once_on_accounts("u", "s", model="claude-sonnet-5-5")


async def test_another_sign_in_never_gets_an_owlka_token(monkeypatch):
    """The customer path: a Mac with no Owlka folder is untouched. MUTATION: drop the owning_app check -> a token, red."""
    claude_cli.remember_config_dir("/Users/x/other/claude-config")
    seen = fake_exec(monkeypatch, lambda t: (OKAY, 0))
    assert await make().complete("s", "u") == "ok"
    assert seen[0][0] is None
    claude_cli.remember_config_dir(None)
    seen.clear()
    await make().complete("s", "u")
    assert seen[0][0] is None


async def test_discovery_finds_the_owlka_folder_through_its_accounts(monkeypatch):
    """The folder login is gone but an account works: the sweep must still answer. MUTATION: plain _ask_account -> red."""
    seen = fake_exec(monkeypatch, lambda t: (OKAY, 0) if t else (LAPSED, 1))
    code, out, _ = await ClaudeCLIProvider._ask_once("/fake/claude", OWLKA, "Reply OK", 5)
    assert code == 0 and ClaudeCLIProvider._answered(code, out)
    assert seen[0][0] == "tok-a1"


def test_an_explicit_folder_probe_stays_the_bare_folder():
    """Sign-in screen probes ask about the FOLDER's login: no token. MUTATION: add the token there -> red."""
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in ClaudeCLIProvider._env(OWLKA)


def test_a_tab_is_started_as_its_account(monkeypatch):
    seen = {}

    async def spawn(*argv, env=None, **kw):
        seen["tok"] = env.get("CLAUDE_CODE_OAUTH_TOKEN")
        return object()

    monkeypatch.setattr(claude_cli.hostos, "spawn", spawn)
    asyncio.run(make().open_session(model="m", extra=(), cwd="/tmp", account="a2"))
    assert seen["tok"] == "tok-a2"
    asyncio.run(make().open_session(model="m", extra=(), cwd="/tmp"))
    assert seen["tok"] == "tok-a1"


def _tab_session():
    from printerpilot_hub.chat.session import ClaudeSession
    s = ClaudeSession.__new__(ClaudeSession)
    s.account = None
    return s


async def test_a_tab_switches_account_on_a_limit_and_a_lapse_but_not_forever():
    """MUTATION: is_exhausted without the lapse clause -> 'Not logged in' steps the model down instead, red."""
    s = _tab_session()
    assert s.is_exhausted("Not logged in · Please run /login")
    assert s.is_exhausted("You've hit your weekly limit")
    s.account = "a1"
    assert await s.next_account() and s.account == "a2"
    assert await s.next_account() and s.account == "default"     # the folder's own login is the last resort
    assert not await s.next_account()                             # then nothing is left: no endless switching


async def test_without_owlka_accounts_a_logged_out_tab_is_not_called_exhausted():
    claude_cli.remember_config_dir(None)
    s = _tab_session()
    assert not s.is_exhausted("Not logged in · Please run /login")
    assert not await s.next_account()


async def test_open_process_starts_the_tab_as_its_account_through_any_provider(monkeypatch):
    """MUTATION: drop the context variable in open_process -> the tab runs as the first account whatever it switched to."""
    seen = {}

    async def spawn(*argv, env=None, **kw):
        seen["tok"] = env.get("CLAUDE_CODE_OAUTH_TOKEN")
        return object()

    monkeypatch.setattr(claude_cli.hostos, "spawn", spawn)
    s = _tab_session()
    s.provider, s.model = make(), "m"
    s.account = "a2"
    await s.open_process((), "/tmp")
    assert seen["tok"] == "tok-a2"


def test_a_token_the_cli_refuses_counts_as_a_lapsed_login():
    """Measured with a bad token. MUTATION: drop the new markers from signin.LIMIT_MARKERS -> red."""
    assert signin.is_usage_limit("Failed to authenticate. API Error: 401 OAuth access token is invalid")
    assert signin.is_usage_limit("Failed to authenticate: OAuth session expired and could not be refreshed")
    assert not signin.is_usage_limit("All done, the tests pass.")


async def test_the_smaller_model_is_still_tried_on_the_accounts_after_every_account_hit_its_limit(monkeypatch):
    """Review of #435. Rung one caps every account; rung two must still run AS THE ACCOUNTS (a model-specific cap), not fall
    to the signed-out folder. MUTATION: read account_order() per rung again -> rung two has no token, red."""
    seen = []

    async def go(*argv, env=None, **kw):
        seen.append((env.get("CLAUDE_CODE_OAUTH_TOKEN"), argv[argv.index("--model") + 1]))
        return Proc(CAPPED, 1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", go)
    with pytest.raises(ProviderExhausted):
        await make().complete("s", "u")
    rungs = []
    for _, m in seen:
        if m not in rungs:
            rungs.append(m)
    assert len(rungs) >= 2
    for m in rungs:       # EVERY rung, the second and later included, runs as both accounts (the folder's own login last)
        assert [t for t, mm in seen if mm == m] == ["tok-a1", "tok-a2", None]


async def test_when_every_account_is_already_capped_they_are_all_tried_again(monkeypatch):
    signin.mark_capped("a1")
    signin.mark_capped("a2")
    seen = fake_exec(monkeypatch, lambda t: (OKAY, 0))
    assert await make().complete("s", "u") == "ok"
    assert seen[0][0] == "tok-a1"
