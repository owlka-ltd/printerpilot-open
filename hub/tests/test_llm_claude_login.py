"""Which Claude sign-in is in use, and signing in from the phone (llm/claude_login.py).

A FAKE `claude` stands in for the real one: a tiny script that reads `CLAUDE_CONFIG_DIR` the way the real
CLI does and answers `auth status --json` / `auth login --claudeai` from a file in that dir. That is the
property the whole feature depends on (which dir decides which account), so the fake models it rather than
returning a canned answer. The real CLI was exercised by hand against this Mac; see the report.
"""
import json
import os
import stat
import sys
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.llm import autodetect, claude_login
from printerpilot_hub.llm.config import LLMStore
from printerpilot_hub.llm.providers import claude_cli
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake
from platform_marks import assert_private

URL = "https://claude.com/cai/oauth/authorize?code=true&state=SECRETSTATE123"
GOOD_CODE = "GOODCODE-SECRET-987#STATE"

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
home = os.environ.get("HOME", "")
d = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
f = os.path.join(d, "signed_in.json")
a = sys.argv[1:]
if a[:2] == ["auth", "status"] and os.path.exists(os.path.join(d, "broken")):
    print("garbage, not json")
    sys.exit(3)
if a[:2] == ["auth", "status"]:
    if os.path.exists(f):
        v = json.load(open(f))
        print(json.dumps({"loggedIn": True, "authMethod": v.get("method", "claude.ai"), "email": v.get("email"),
                          "subscriptionType": v.get("plan"), "configDirectory": d}))
        sys.exit(0)
    print(json.dumps({"loggedIn": False, "authMethod": "none", "configDirectory": d}))
    sys.exit(1)
if a[:2] == ["auth", "login"]:
    print("Opening browser...\x1b]8;;" + os.environ["FAKE_URL"] + "\x07" + os.environ["FAKE_URL"] + "\x1b]8;;\x07", flush=True)
    line = sys.stdin.readline().strip()
    if os.environ.get("FAKE_SLOW"):
        import time; time.sleep(60)
    if line == os.environ["FAKE_CODE"]:
        if os.environ.get("FAKE_BREAK_AFTER"):
            os.makedirs(d, exist_ok=True); open(os.path.join(d, "broken"), "w").write("x")
        os.makedirs(d, exist_ok=True)
        json.dump({"email": "new@example.com", "plan": "pro"}, open(f, "w"))
        sys.exit(0)
    print("bad code " + line, file=sys.stderr)
    sys.exit(1)
sys.exit(2)
'''


@pytest.fixture
def world(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("the stand-in `claude` is a #! script; Windows cannot start a file by its #! line "
                    "(the sign-in flow on Windows is slice W6)")
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    other = home / "Library/Application Support/com.example.app/claude-config"
    other.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    binary = tmp_path / "fakebin-claude"
    binary.write_text(FAKE)
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_URL", URL)
    monkeypatch.setenv("FAKE_CODE", GOOD_CODE)
    monkeypatch.setattr(claude_cli.ClaudeCLIProvider, "_binary", staticmethod(lambda: str(binary)))
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, str(other)])
    monkeypatch.setattr(claude_login, "config_dir_candidates", lambda: [None, str(other)])
    claude_cli._reset_discovery()
    claude_login._pending = None
    claude_login._lock = None

    def sign_in(d, email, plan="max", method="claude.ai"):
        d.mkdir(parents=True, exist_ok=True)
        (d / "signed_in.json").write_text(json.dumps({"email": email, "plan": plan, "method": method}))

    yield type("W", (), {"home": home, "std": home / ".claude", "other": other, "sign_in": staticmethod(sign_in)})
    claude_cli._reset_discovery()
    claude_login._pending = None


@pytest.fixture
async def hub(isolated_dirs, world):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=store, tokens=TokenStore(),
                  started=time.time(), llm=LLMStore(keys=MemoryStore()))
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


async def accounts(hub):
    r = await hub.get("/v1/llm/claude/accounts", headers=hub.h)
    assert r.status == 200
    return await r.json()


# ---- pure parsing ----------------------------------------------------------
def test_parse_logged_in_and_out_and_garbage():
    a = claude_login.parse_status_json(
        '{"loggedIn":true,"authMethod":"claude.ai","email":"a@b.com","subscriptionType":"max"}')
    assert a.logged_in and a.email == "a@b.com" and a.plan == "max" and a.auth_method == "claude.ai"
    b = claude_login.parse_status_json('{"loggedIn":false}')
    assert not b.logged_in and b.email is None
    # GARBAGE IS UNKNOWN, NEVER "SIGNED OUT" (Owlka #839). REDDENS ON: returning a default account.
    for bad in ("not json", "", "{", "[1]"):
        assert claude_login.parse_status_json(bad) is None
    with pytest.raises(ValueError):
        claude_login.account_result_from_stdout(b"nope", "test")


def test_extract_url_stops_at_the_osc8_escape():
    line = "visit: \x1b]8;;" + URL + "\x07" + URL + "\x1b]8;;\x07"
    assert claude_login.extract_url(line) == URL
    assert claude_login.extract_url("no link here") is None


# ---- showing which sign-in is in use ------------------------------------------------------------------------
async def test_the_account_is_named_by_email_and_plan(hub, world):
    world.sign_in(world.std, "alex@example.org", "max")
    body = await accounts(hub)
    assert body["headline"] == "Signed in as alex@example.org (Max plan)"
    assert body["notice"] is None, "the standard sign-in is in use, so there is nothing to be surprised by"
    assert body["in_use"] == "default"


async def test_a_non_default_sign_in_is_called_out_plainly(hub, world):
    """The whole complaint: the user was surprised that the hub was on a different sign-in. REDDENS ON: the
    notice being dropped, or in_use pointing at the standard one."""
    world.sign_in(world.other, "alex@example.org", "max")          # the standard one is signed out
    body = await accounts(hub)
    assert body["in_use"] == str(world.other)
    assert "alex@example.org" in body["headline"]
    assert "different sign-in" in body["notice"] and "standard Claude" in body["notice"]
    assert "standard Claude sign-in is signed out" in body["notice"]
    assert "com.example.app" in body["notice"]
    by = {s["id"]: s for s in body["sign_ins"]}
    assert by["default"]["signed_in"] is False and by["default"]["label"] == "Signed out"
    assert by["default"]["email"] is None, "a signed-out dir must not show an account"
    assert by[str(world.other)]["in_use"] is True and by[str(world.other)]["is_standard"] is False


async def test_nothing_signed_in_says_so_and_names_no_account(hub, world):
    body = await accounts(hub)
    assert body["in_use"] is None and body["headline"] == "Not signed in to Claude"
    assert "Sign in" in body["notice"]
    assert all(not s["signed_in"] and s["email"] is None for s in body["sign_ins"])


async def test_an_account_with_no_email_is_not_given_an_invented_one(hub, world):
    world.sign_in(world.std, None, "free", method="console")
    body = await accounts(hub)
    assert "Anthropic Console account (it reports no email)" in body["headline"]
    assert "@" not in body["headline"]


async def test_the_standard_dir_is_recognised_even_when_the_env_points_elsewhere(hub, world, monkeypatch):
    """Candidate None means "the environment's own dir"; whether that is the STANDARD one is read from
    the CLI's own `configDirectory`, not assumed."""
    world.sign_in(world.other, "x@y.com")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(world.other))
    body = await accounts(hub)
    default = next(s for s in body["sign_ins"] if s["id"] == "default")
    assert default["is_standard"] is False and default["signed_in"] is True


async def test_not_installed_is_reported_not_crashed(hub, monkeypatch):
    from printerpilot_hub.llm.errors import NotConfigured

    def boom():
        raise NotConfigured("Claude Code is not installed on this Mac.", "x")
    monkeypatch.setattr(claude_cli.ClaudeCLIProvider, "_binary", staticmethod(boom))
    body = await accounts(hub)
    assert body["installed"] is False and body["sign_ins"] == []


# ---- switching ----------------------------------------------------------------------------------------------
async def test_switching_moves_the_hub_and_the_provider_environment(hub, world):
    world.sign_in(world.std, "a@x.com")
    world.sign_in(world.other, "b@x.com")
    r = await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    assert r.status == 200
    body = await r.json()
    assert body["in_use"] == str(world.other) and "b@x.com" in body["headline"]
    # And the thing that actually matters: the NEXT `claude` the hub spawns reads that dir.
    assert claude_cli.ClaudeCLIProvider._env()["CLAUDE_CONFIG_DIR"] == str(world.other)
    r = await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": "default"})
    assert (await r.json())["in_use"] == "default"


async def test_switching_to_a_signed_out_or_unknown_sign_in_is_refused(hub, world):
    world.sign_in(world.std, "a@x.com")
    r = await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    assert r.status == 409 and "signed out" in (await r.json())["reason"]
    for bad in ("/etc", "../../x", 5, None):
        r = await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": bad})
        assert r.status == 422, bad


# ---- signing in from the phone ------------------------------------------------------------------------------
async def test_phone_sign_in_end_to_end(hub, world, caplog):
    caplog.set_level("DEBUG")
    r = await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={"sign_in": "default"})
    assert r.status == 200
    body = await r.json()
    assert body == {"status": "started", "url": URL}, "the link, and only the link, goes to the phone"
    assert (await accounts(hub))["sign_in_pending"] is True

    r = await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": GOOD_CODE})
    assert r.status == 200
    done = await r.json()
    assert done["ok"] is True and done["account"]["email"] == "new@example.com"
    assert done["in_use"] == "default" and "new@example.com" in done["headline"]
    assert done["sign_in_pending"] is False
    # The dir that was signed in is the one the hub now uses.
    assert (world.std / "signed_in.json").exists()
    # NO SECRET IN ANY LOG RECORD: not the code, not the link, not its state.
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    for secret in (GOOD_CODE, "GOODCODE", "SECRETSTATE123", "oauth/authorize"):
        assert secret not in text, secret


async def test_sign_in_to_the_other_dir_signs_in_that_dir_and_uses_it(hub, world):
    r = await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={"sign_in": str(world.other)})
    assert (await r.json())["status"] == "started"
    r = await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": GOOD_CODE})
    assert r.status == 200
    assert (world.other / "signed_in.json").exists() and not (world.std / "signed_in.json").exists()
    assert (await r.json())["in_use"] == str(world.other)


async def test_a_wrong_code_fails_in_plain_words_and_leaks_nothing(hub, world, caplog):
    caplog.set_level("DEBUG")
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    r = await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": "WRONGCODE-ABC"})
    assert r.status == 422
    raw = await r.text()
    assert "did not complete" in raw
    assert "WRONGCODE" not in raw and "SECRETSTATE" not in raw, "the code is never echoed back"
    assert "WRONGCODE" not in "\n".join(rec.getMessage() for rec in caplog.records)
    # and it did not sign anything in
    assert not (world.std / "signed_in.json").exists()


async def test_complete_without_start_is_a_safe_error(hub):
    r = await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": "abcd-1234"})
    assert r.status == 422 and "No Claude sign-in is in progress" in (await r.json())["error"]


async def test_a_code_cannot_smuggle_a_second_line_to_the_child(hub, world):
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    r = await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": "abcd\nGOODCODE"})
    assert r.status == 422 and "does not look like" in (await r.json())["error"]
    assert claude_login.pending_login_active(), "a malformed code must not burn the parked sign-in"


async def test_already_signed_in_is_reported_not_restarted(hub, world):
    world.sign_in(world.std, "a@x.com")
    r = await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={"sign_in": "default"})
    body = await r.json()
    assert body["status"] == "already_signed_in" and body["account"]["email"] == "a@x.com"
    assert "url" not in body and not claude_login.pending_login_active()


async def test_a_fresh_start_supersedes_and_kills_the_stale_one(hub, world):
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    first = claude_login._pending.proc
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    assert claude_login._pending.proc is not first
    await first.wait()
    assert first.returncode is not None, "the superseded child must not be left running"
    claude_login._pending and await claude_login._kill(claude_login._pending)


async def test_start_refuses_an_unknown_sign_in(hub):
    r = await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={"sign_in": "/tmp"})
    assert r.status == 422


async def test_every_new_route_requires_auth(hub):
    for method, path in (("get", "/v1/llm/claude/accounts"), ("post", "/v1/llm/claude/login/start"),
                         ("post", "/v1/llm/claude/login/complete"), ("post", "/v1/llm/claude/use")):
        assert (await getattr(hub, method)(path)).status == 401, path


# ---- THE CHOICE STICKS ---------------------------------------------------------------------------------------
def _restart():
    """What a hub restart does to this module's memory. The saved file is the only thing that survives."""
    claude_cli._reset_discovery()
    claude_login._pending = None


async def test_the_choice_survives_a_restart(hub, world):
    """REDDENS ON: `use_sign_in` not saving, or `_env` not restoring."""
    world.sign_in(world.std, "a@x.com")                 # discovery on its own would pick this one
    world.sign_in(world.other, "b@x.com")
    r = await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    assert r.status == 200
    _restart()
    # Before anything asks the hub who is in use: the very next `claude` it spawns must read the chosen dir.
    assert claude_cli.ClaudeCLIProvider._env()["CLAUDE_CONFIG_DIR"] == str(world.other)
    _restart()
    body = await accounts(hub)
    assert body["in_use"] == str(world.other) and "b@x.com" in body["headline"]
    assert "You chose" not in (body["notice"] or "")


async def test_choosing_the_standard_one_survives_a_restart_too(hub, world):
    world.sign_in(world.std, "a@x.com")
    world.sign_in(world.other, "b@x.com")
    await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": "default"})
    _restart()
    assert "CLAUDE_CONFIG_DIR" not in claude_cli.ClaudeCLIProvider._env()
    assert (await accounts(hub))["in_use"] == "default"


async def test_a_phone_sign_in_is_remembered_as_the_choice(hub, world):
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={"sign_in": str(world.other)})
    await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": GOOD_CODE})
    world.sign_in(world.std, "a@x.com")
    _restart()
    assert (await accounts(hub))["in_use"] == str(world.other)


async def test_the_chosen_account_signed_out_falls_back_and_says_so(hub, world):
    world.sign_in(world.std, "a@x.com")
    world.sign_in(world.other, "b@x.com")
    await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    (world.other / "signed_in.json").unlink()           # the token expired
    _restart()
    body = await accounts(hub)
    assert body["in_use"] == "default" and "a@x.com" in body["headline"], "it must not be left with nothing"
    assert "You chose b@x.com, but that sign-in is signed out." in body["notice"]
    # And the choice was NOT overwritten by the fallback: signing back in returns the hub to it.
    world.sign_in(world.other, "b@x.com")
    _restart()
    body = await accounts(hub)
    assert body["in_use"] == str(world.other) and "You chose" not in (body["notice"] or "")


async def test_the_chosen_account_disappeared_falls_back_and_says_so(hub, world, monkeypatch):
    import shutil
    world.sign_in(world.std, "a@x.com")
    world.sign_in(world.other, "b@x.com")
    await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    shutil.rmtree(world.other)                          # the other app was uninstalled
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None])
    monkeypatch.setattr(claude_login, "config_dir_candidates", lambda: [None])
    _restart()
    body = await accounts(hub)
    assert body["in_use"] == "default"
    assert "You chose b@x.com, but that sign-in is no longer on this Mac." in body["notice"]


async def test_the_same_account_moved_to_another_folder_is_still_found(hub, world, monkeypatch):
    """The choice is an ACCOUNT. If b@x.com now lives somewhere else, that is still the one chosen."""
    world.sign_in(world.std, "a@x.com")
    world.sign_in(world.other, "b@x.com")
    await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    moved = world.home / "Library/Application Support/com.moved.app/claude-config"
    world.sign_in(moved, "b@x.com")
    import shutil
    shutil.rmtree(world.other)
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, str(moved)])
    monkeypatch.setattr(claude_login, "config_dir_candidates", lambda: [None, str(moved)])
    _restart()
    body = await accounts(hub)
    assert body["in_use"] == str(moved) and "b@x.com" in body["headline"]
    assert "You chose" not in (body["notice"] or "")


async def test_no_saved_choice_changes_nothing(hub, world):
    world.sign_in(world.std, "a@x.com")
    assert (await accounts(hub))["notice"] is None


# ---- review fixes: no leaked child, parked sign-ins are reaped, honest words when unreadable -----------------
async def test_a_dropped_request_does_not_leak_the_child(hub, world, monkeypatch):
    """The phone drops the connection while the hub waits on the child. REDDENS ON: removing the
    kill-on-cancel in `complete_phone_login`."""
    import asyncio
    monkeypatch.setenv("FAKE_SLOW", "1")
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    proc = claude_login._pending.proc
    task = asyncio.ensure_future(claude_login.complete_phone_login(GOOD_CODE))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(proc.wait(), timeout=5)
    assert proc.returncode is not None and claude_login._pending is None


async def test_a_parked_sign_in_nobody_finishes_is_reaped(hub, world, monkeypatch):
    """REDDENS ON: removing the `call_later` reaper in `start_phone_login`."""
    import asyncio
    monkeypatch.setattr(claude_login, "LOGIN_TIMEOUT_S", 0.3)
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    proc = claude_login._pending.proc
    await asyncio.sleep(1.0)
    assert claude_login._pending is None
    await asyncio.wait_for(proc.wait(), timeout=5)
    assert proc.returncode is not None


async def test_a_finished_exchange_that_cannot_be_read_is_not_called_a_failed_code(hub, world, monkeypatch):
    monkeypatch.setenv("FAKE_BREAK_AFTER", "1")
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={"sign_in": "default"})
    r = await hub.post("/v1/llm/claude/login/complete", headers=hub.h, json={"code": GOOD_CODE})
    assert r.status == 422
    err = (await r.json())["error"]
    assert "could not confirm" in err and "did not complete" not in err and "refresh" in err


async def test_an_unreadable_standard_sign_in_is_not_called_signed_out(hub, world):
    """The one place that decides between "signed out" and "could not be checked" about the Mac's default.
    REDDENS ON: treating an unreadable standard sign-in as signed out."""
    world.sign_in(world.other, "b@x.com")
    world.std.mkdir(parents=True, exist_ok=True)
    (world.std / "broken").write_text("x")
    body = await accounts(hub)
    assert "standard Claude sign-in could not be checked." in body["notice"]
    assert "signed out" not in body["notice"]
    default = next(s for s in body["sign_ins"] if s["id"] == "default")
    assert default["readable"] is False and default["label"] == "Could not be checked"


async def test_a_chosen_folder_now_holding_another_account_is_not_called_signed_out(hub, world):
    """The saved email is gone but its folder holds a DIFFERENT, signed-in account. REDDENS ON: reverting the
    `logged_in` branch in `preference_problem`, which said "is signed out" here."""
    world.sign_in(world.std, "a@x.com")
    world.sign_in(world.other, "b@x.com")
    await hub.post("/v1/llm/claude/use", headers=hub.h, json={"sign_in": str(world.other)})
    world.sign_in(world.other, "someone-else@x.com")    # the folder now belongs to another account
    _restart()
    body = await accounts(hub)
    assert "You chose b@x.com, but that sign-in is no longer in that place." in body["notice"]
    assert "signed out" not in body["notice"].split("PrinterPilot is using")[0]


def test_the_saved_choice_file_is_private_even_over_a_loose_stale_tmp(isolated_dirs):
    from printerpilot_hub import paths
    p = paths.claude_signin_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.with_suffix(".tmp").write_text("old")
    os.chmod(p.with_suffix(".tmp"), 0o644)
    claude_cli.save_preference("a@x.com", "/x")
    assert_private(p)


async def test_the_reaper_task_is_held_until_it_finishes(hub, world, monkeypatch):
    import asyncio
    monkeypatch.setattr(claude_login, "LOGIN_TIMEOUT_S", 0.2)
    await hub.post("/v1/llm/claude/login/start", headers=hub.h, json={})
    await asyncio.sleep(0.25)
    assert claude_login._reapers or claude_login._pending is None
    await asyncio.sleep(0.5)
    assert not claude_login._reapers, "finished reapers are discarded, so the set cannot grow"


async def test_another_apps_sign_in_is_named_by_app_and_says_whose_subscription(hub, world, monkeypatch):
    """The notice named a bundle id ("com.owlka.desktop"), which is not an answer to "whose account is
    this". REDDENS ON: the app name reverting to the id, or the subscription sentence being dropped."""
    owlka = world.home / "Library/Application Support/com.owlka.desktop/claude-config"
    owlka.mkdir(parents=True)
    monkeypatch.setattr(claude_cli, "config_dir_candidates", lambda: [None, str(owlka)])
    monkeypatch.setattr(claude_login, "config_dir_candidates", lambda: [None, str(owlka)])
    world.sign_in(owlka, "alex@example.org", "max")                # the standard one is signed out
    body = await accounts(hub)
    assert body["in_use"] == str(owlka)
    assert "kept by another app (Owlka)" in body["notice"]
    assert "com.owlka.desktop" not in body["notice"]
    assert "counts against that account's subscription" in body["notice"]
    assert "sign in to your own" in body["notice"]
