"""AI that needs no setting up.

His hub had no `llm.json` at all, and the only way to get one in the shipped app was to paste an API key -- the
exact thing he had ruled out. So every AI feature was unreachable by anyone who took him at his word.

These tests pin the behaviour that fixes it, and -- more importantly -- the four things it must never do.
"""
import asyncio
import json

import pytest

from printerpilot_hub.llm import autodetect
from printerpilot_hub.llm.providers import claude_cli
from printerpilot_hub.llm.config import LLMStore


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


def answers(monkeypatch, proc, binary="/fake/claude"):
    autodetect._reset_cache()
    # conftest switches auto-setup off for every test so the suite cannot reach the machine's own
    # Claude. These tests are the ones that exercise it, so they turn it back on for themselves.
    monkeypatch.delenv(autodetect.DISABLE_ENV, raising=False)

    seen: dict = {}

    async def fake_exec(*argv, env=None, **kw):
        seen["env"] = env
        seen["argv"] = list(argv)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(autodetect.ClaudeCLIProvider, "_binary", staticmethod(lambda: binary))
    # `_supports_restricted` runs a REAL `claude --help`, impossible on a fake path. Stubbed so these
    # tests exercise the detection and not the flag-dropping fallback.
    monkeypatch.setattr(autodetect.ClaudeCLIProvider, "_supports_restricted",
                        staticmethod(lambda b: True))
    # ONE SIGN-IN, so these tests measure detection rather than this Mac's config dirs. Discovery
    # sweeps every Claude Code config dir it can find, and on a developer's Mac that is several --
    # which would make the fake answer the same thing two or three times and prove nothing extra.
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None])
    claude_cli.forget_config_dir()
    return seen


def signed_in():
    return FakeProc(out=json.dumps({"type": "result", "is_error": False, "result": "OK"}).encode())


class _NoKeys:
    def get(self, pid):
        return None

    def set(self, pid, value):
        raise AssertionError("auto-setup must never write a key")

    def delete(self, pid):
        return False


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr("printerpilot_hub.paths.llm_config_path", lambda: tmp_path / "llm.json")
    return LLMStore(keys=_NoKeys())


# ---- the thing it is for -------------------------------------------------------------------------
async def test_a_signed_in_claude_is_set_up_with_no_key_and_no_screen(monkeypatch, store):
    """SET UP ON THE SECOND LOOK, NOT THE FIRST, and that is deliberate.

    `ensure_default` used to await the probe, which spawns `claude` -- measured at 12 SECONDS on the
    live hub before the AI screen rendered at all. It now asks the non-blocking probe, so the first
    call returns "checking" and starts the work, and the answer is there moments later on the next
    refresh. The screen is instant and the provider appears by itself.
    """
    answers(monkeypatch, signed_in())
    # RESOLVE THE PROBE FIRST. `ensure_default` deliberately uses `probe_nonblocking`, which answers
    # CHECKING the first time and spawns the real probe in the background -- a settings screen that
    # hung for 9 seconds is what that is for. So the first call never configures anything, by design;
    # it configures on the next refresh. This awaits that refresh instead of asserting the old
    # blocking behaviour, which is what left this test red.
    assert (await autodetect.probe(force=True)).usable is True
    assert await autodetect.ensure_default(store) is True
    cfg = store.list()
    assert cfg["default"] == "claude"
    row = next(p for p in cfg["providers"] if p["id"] == "claude")
    assert row["kind"] == "claude_cli" and row["has_key"] is False and row["needs_key"] is False
    assert row["model"] == "sonnet"


# ---- the four things it must never do ------------------------------------------------------------
async def test_it_never_overwrites_a_provider_the_customer_chose(monkeypatch, store):
    """Someone who pasted their own key keeps it."""
    store.put("gemini", {"kind": "gemini", "model": "gemini-2.5-pro"})
    answers(monkeypatch, signed_in())
    assert await autodetect.ensure_default(store) is False
    assert [p["id"] for p in store.list()["providers"]] == ["gemini"]


async def test_switching_claude_off_stays_off(monkeypatch, store):
    """A disabled entry still counts as configured, so auto-setup must not resurrect it. Re-enabling
    itself on every screen open would be uninvited behaviour the customer cannot switch off."""
    answers(monkeypatch, signed_in())
    await autodetect.ensure_default(store)
    store.put("claude", {"enabled": False})
    assert await autodetect.ensure_default(store) is False
    assert next(p for p in store.list()["providers"] if p["id"] == "claude")["enabled"] is False


async def test_nothing_is_configured_when_claude_is_absent(monkeypatch, store):
    """Claiming an AI that is not there is worse than having none: every feature would fail at the
    moment of use instead of saying plainly that nothing is set up."""
    autodetect._reset_cache()
    monkeypatch.delenv(autodetect.DISABLE_ENV, raising=False)
    monkeypatch.setattr(autodetect.ClaudeCLIProvider, "_binary",
                        staticmethod(lambda: (_ for _ in ()).throw(RuntimeError("absent"))))
    assert await autodetect.ensure_default(store) is False
    assert store.configured_count() == 0


async def test_nothing_is_configured_when_claude_is_signed_out(monkeypatch, store):
    answers(monkeypatch, FakeProc(err=b"Error: not authenticated. Run /login\n", code=1))
    assert await autodetect.ensure_default(store) is False
    assert store.configured_count() == 0


# ---- what it tells the customer -------------------------------------------------------------------
async def test_installed_but_signed_out_is_told_apart_from_not_installed(monkeypatch, store):
    """Different words because the fix is different, and one of them takes a minute."""
    answers(monkeypatch, FakeProc(err=b"Error: not authenticated. Run /login\n", code=1))
    signed_out = await autodetect.probe(force=True)

    autodetect._reset_cache()
    monkeypatch.delenv(autodetect.DISABLE_ENV, raising=False)
    monkeypatch.setattr(autodetect.ClaudeCLIProvider, "_binary",
                        staticmethod(lambda: (_ for _ in ()).throw(RuntimeError("absent"))))
    absent = await autodetect.probe(force=True)

    assert not signed_out.usable and not absent.usable
    assert signed_out.reason != absent.reason
    assert "sign in" in signed_out.fix.lower()
    assert "install" in absent.fix.lower()


async def test_the_probe_strips_the_billing_escapes_too(monkeypatch):
    """THE PROBE IS A SECOND SPAWN SITE. It shares `_env()` today, so it is correct -- but nothing said
    so, and a refactor that gave the probe its own environment would quietly start billing a key on the
    one call that runs before anything is configured. A review asked for this and it was not there."""
    for var in claude_cli.STRIP_ENV:
        monkeypatch.setenv(var, "set-and-must-not-survive")
    seen = answers(monkeypatch, signed_in())
    assert (await autodetect.probe(force=True)).usable
    for var in claude_cli.STRIP_ENV:
        assert var not in seen["env"], f"the probe left {var} in place"


async def test_a_usable_claude_reports_no_complaint(monkeypatch):
    answers(monkeypatch, signed_in())
    a = await autodetect.probe(force=True)
    assert a.usable and a.reason == "" and a.to_dict()["usable"] is True


# ---- it must not be expensive ---------------------------------------------------------------------
async def test_the_probe_is_cached_so_a_screen_refresh_spawns_nothing(monkeypatch):
    """`llm_list` calls this on every open of the AI screen. Spawning a subprocess each time would be
    its own bug."""
    autodetect._reset_cache()
    monkeypatch.delenv(autodetect.DISABLE_ENV, raising=False)
    spawns = []

    async def fake_exec(*argv, env=None, **kw):
        spawns.append(argv)
        return signed_in()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(autodetect.ClaudeCLIProvider, "_binary", staticmethod(lambda: "/fake/claude"))
    for _ in range(5):
        await autodetect.probe()
    assert len(spawns) == 1


async def test_a_hanging_claude_is_killed_and_reaped(monkeypatch):
    autodetect._reset_cache()
    proc = FakeProc()

    async def hang():
        await asyncio.sleep(3600)

    proc.communicate = hang
    answers(monkeypatch, proc)
    monkeypatch.setattr(autodetect, "_PROBE_TIMEOUT_S", 0.01)
    a = await autodetect.probe(force=True)
    assert not a.usable and proc.killed


async def test_auto_setup_never_takes_the_hub_down(monkeypatch, store):
    """A convenience that fails must stay a convenience. Raising here would turn a missing nicety into
    an outage on a screen the customer opened to look at something else."""
    answers(monkeypatch, signed_in())
    monkeypatch.setattr(store, "put", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    assert await autodetect.ensure_default(store) is False


@pytest.fixture(autouse=True)
def _no_job_objects_for_a_fake_process(monkeypatch):
    """These tests hand `asyncio.create_subprocess_exec` a stand-in process. On Windows the provider starts Claude through
    `hostos.spawn`, which puts the child in a Job Object by its pid, and a stand-in has none. Switched off here, as
    `hostos._use_jobs` documents for a test; the Job Object path is proved by the Windows run (windows_assistant_smoke.py)."""
    from printerpilot_hub import hostos
    monkeypatch.setattr(hostos, "_use_jobs", lambda: False)
