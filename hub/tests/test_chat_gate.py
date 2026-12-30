"""Owlka's approval checks in front of the agent engine.

Two halves. The hub's wiring is tested with a stand-in gate (conftest `fake_gate`), so it runs everywhere. The REAL binary
(`hub/gate`, built from the desktop app's approval crates) is tested when it has been built on this Mac, with a stand-in `claude`
for Owlka's reviewer, HOME pointed at a scratch folder and a bare PATH, so no test reaches a real model, the user's `~/.claude` or
his phone. MUTATION lines say what to break to see each test fail.
"""
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from printerpilot_hub import chat_gate, paths
from printerpilot_hub.chat import ChatService, agent_engine, dev_tools, printer_tools
from printerpilot_hub.chat.tools import registered_extras
from printerpilot_hub.llm.providers.claude_cli import STRIP_ENV, ClaudeCLIProvider
from platform_marks import WINDOWS

REPO = Path(__file__).resolve().parents[2]


def owner_file():
    paths.config_dir().mkdir(parents=True, exist_ok=True)
    (paths.config_dir() / agent_engine.ENGINE_FILE).write_text(json.dumps({"engine": "agent"}))


def prov():
    return object.__new__(ClaudeCLIProvider)


# ---- whether the full-power chat runs at all ---------------------------------------------------------------------

def test_no_gate_means_no_agent_engine_even_when_the_owner_switched_it_on():
    """MUTATION: drop the `chat_gate.ready(...)` line from `engine_wanted`."""
    owner_file()
    assert chat_gate.find_binary() is None
    assert agent_engine.engine_wanted(prov()) is False


def test_a_working_gate_lets_the_owners_switch_through(fake_gate):
    owner_file()
    assert agent_engine.engine_wanted(prov()) is True


def test_a_gate_that_fails_its_self_test_is_not_used(fake_gate, monkeypatch):
    """Includes "the reviewer cannot find claude": every judged step would be refused, so the chat would be useless.
    MUTATION: read only `judge_ok` in `chat_gate.ready`."""
    owner_file()
    monkeypatch.setenv("FAKE_GATE_BROKEN", "1")
    r = chat_gate.ready("/x/claude")
    assert r.ok is False and "reviewer" in r.why
    assert agent_engine.engine_wanted(prov()) is False


def test_the_customer_switch_is_on_and_still_needs_the_gate(fake_gate, monkeypatch):
    """A customer's hub with no owner file gets the full-power chat, but only behind a working gate. MUTATION: set CUSTOMER_AGENT_CHAT =
    False -> the first assertion fails."""
    assert agent_engine.CUSTOMER_AGENT_CHAT is True
    assert agent_engine.engine_wanted(prov()) is True, "a customer's hub with a working gate did not get the full-power chat"
    monkeypatch.setattr(agent_engine, "CUSTOMER_AGENT_CHAT", False)
    assert agent_engine.engine_wanted(prov()) is False, "with the switch off, a hub with no owner file must keep the step loop"
    monkeypatch.setattr(agent_engine, "CUSTOMER_AGENT_CHAT", True)
    monkeypatch.delenv("PRINTERPILOT_GATE_BIN")
    chat_gate.clear_cache()
    assert agent_engine.engine_wanted(prov()) is False, "the customer switch skipped the gate"


def test_ready_is_cached_so_a_turn_does_not_pay_for_a_spawn(fake_gate, tmp_path):
    """The self-test runs once per ten minutes; whether the file is still there is checked every time, for nothing."""
    count = tmp_path / "self-tests"
    fake_gate.write_text(fake_gate.read_text().replace("  self-test)\n", f"  self-test)\n    echo x >> {count}\n"))
    assert chat_gate.ready(None, now=1000.0).ok and chat_gate.ready(None, now=1100.0).ok
    assert count.read_text().count("x") == 1, "re-proved inside the cache window"
    assert chat_gate.ready(None, now=1000.0 + chat_gate.READY_TTL_S + 1).ok
    assert count.read_text().count("x") == 2, "never re-proved after the window"
    fake_gate.unlink()
    assert chat_gate.ready(None, now=1101.0).ok is False, "a removed gate stayed ready"


def test_where_the_gate_is_looked_for(tmp_path):
    """Mac: <root>/python/bin/python3 -> <root>/bin/printerpilot-gate. Windows: <root>\\python\\python.exe -> <root>\\bin\\
    printerpilot-gate.exe (one level up, and an .exe). Both layouts are asked for by name, and the default (no platform given)
    must be the running machine's own. MUTATION: use the Mac depth or name for win32 in `candidates_for`."""
    mac = tmp_path / "PrinterPilotHub.app/Contents/Resources/payload/python/bin/python3"
    win = tmp_path / "PrinterPilot/python/python.exe"
    for exe in (mac, win):
        exe.parent.mkdir(parents=True)
        exe.write_text("")
    data = tmp_path / "data"
    assert chat_gate.candidates_for("/over/ride", str(mac), data, platform="darwin") == [
        Path("/over/ride"), mac.parents[2] / "bin" / "printerpilot-gate", data / "bin" / "printerpilot-gate"]
    assert chat_gate.candidates_for("/over/ride", str(win), data, platform="win32") == [
        Path("/over/ride"), win.parents[1] / "bin" / "printerpilot-gate.exe", data / "bin" / "printerpilot-gate.exe"]
    here, name = (win, "printerpilot-gate.exe") if WINDOWS else (mac, "printerpilot-gate")
    assert chat_gate.candidates_for("/over/ride", str(here), data) == chat_gate.candidates_for(
        "/over/ride", str(here), data, platform=sys.platform)
    assert chat_gate.candidates_for(None, str(here), data)[-1] == data / "bin" / name


def test_bash_is_offered_on_every_system_as_in_an_owlka_tab():
    """MUTATION: return False from `session.windows_shell_measured`."""
    from printerpilot_hub.chat import session
    for plat in ("darwin", "win32"):
        tools = session.allowed_tools(plat).split(",")
        assert "Bash" in tools and "WebFetch" in tools and "Read" in tools and "Write" in tools


# ---- what a turn hands Claude Code ---------------------------------------------------------------------------------

async def test_a_turn_runs_with_the_printer_hook_and_owlkas_gate_both_in_front(fake_gate, tmp_path):
    """MUTATION: drop the `append(gate)` in `session.write_settings`, or change the matcher to "Bash"."""
    from test_chat_agent_engine import FakeClaude, run, service
    owner_file()
    p = FakeClaude([("submit_answer", {"text": "ok", "findings": []})])
    svc = service(tmp_path)
    job, thread = await run(svc, p, msg="How hot should PolyTerra be?")
    await svc.shutdown()
    hooks = p.seen["settings"]["hooks"]["PreToolUse"]
    assert hooks[0]["matcher"] == "WebFetch|Bash|mcp__.*" and "printer_host_hook.py" in hooks[0]["hooks"][0]["command"]
    gate = hooks[1]
    assert gate["matcher"] == ".*"
    cmd = gate["hooks"][0]["command"]
    assert gate["hooks"][0]["timeout"] == chat_gate.HOOK_TIMEOUT_S
    assert shlex.quote(str(fake_gate)) in cmd and " hook --turn " in cmd
    d = chat_gate.thread_dir(thread.id)
    assert shlex.quote(str(d)) in cmd, "the gate was not given this conversation's folder"
    brief = json.loads((d / "brief.json").read_text())
    assert brief["user_goal"] == "How hot should PolyTerra be?"


async def test_a_gate_that_vanished_mid_conversation_refuses_the_turn(fake_gate, tmp_path, monkeypatch):
    """engine_wanted said yes, then the gate went: the turn must not run the full-power tools ungated.
    MUTATION: drop the `if not ready.ok` check in `ClaudeSession._spawn`."""
    from test_chat_agent_engine import FakeClaude, service
    owner_file()
    svc = service(tmp_path)
    t = svc.threads.create()
    p = FakeClaude([("submit_answer", {"text": "ran ungated", "findings": []})])
    calls = iter([True, False])
    monkeypatch.setattr(chat_gate, "ready", lambda *a, **k: chat_gate.Ready(next(calls, False), str(fake_gate)))
    job = svc.start(t, "hi", p)
    await job.task
    assert job.state == "failed" and "safety check" in job.result["text"]
    assert "settings" not in p.seen and not p.procs, "no session may start without the gate"


def test_the_hook_line_blocks_when_the_gate_does_not_answer(tmp_path, fake_gate):
    """Claude Code RUNS a tool when a hook fails to start; exit 2 is the one status it treats as a block.
    MUTATION: drop the `|| { ...; exit 2; }` from `hook_command`."""
    def sh(binary):
        cmd = chat_gate.hook_command(str(binary), tmp_path / "g", "/x/bin/claude")
        return subprocess.run(["/bin/sh", "-c", cmd], input='{"tool_name":"Bash"}', capture_output=True, text=True)
    gone = sh(tmp_path / "no-such-gate")
    assert gone.returncode == 2 and chat_gate.NO_ANSWER in gone.stderr
    ok = sh(fake_gate)
    assert ok.returncode == 0 and ok.stdout == "", "a normal pass must print nothing and exit 0, or every step blocks"
    deny = subprocess.run(["/bin/sh", "-c", chat_gate.hook_command(str(fake_gate), tmp_path / "g", None)],
                          input="{}", capture_output=True, text=True, env={**os.environ, "FAKE_GATE_DENY": "1"})
    assert deny.returncode == 0 and json.loads(deny.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.skipif(WINDOWS, reason="this is the Mac's shell line (`hook_command`, POSIX paths); Windows has no command line at all, "
                                    "its hook is a program and arguments, pinned by test_hub_windows_assistant.py")
def test_the_reviewer_is_pointed_at_the_hubs_own_claude():
    cmd = chat_gate.hook_command("/g", Path("/d"), "/Users/c/.local/bin/claude")
    assert cmd.startswith("OWLKA_EXTRA_BIN_DIRS=/Users/c/.local/bin ")


# ---- the exemption for the hub's own tools ------------------------------------------------------------------------

# Every chat tool, and why Owlka's judge need not see it. A new tool fails the test below until it is added here with a
# reason, which is the moment someone decides whether it needs the customer's go-ahead.
OWN_GATE = {
    "printer_command": "through the executor; anything that needs the customer comes back as a card they confirm",
    "put_file_on_printer": "stores a checked file on a printer; never starts it, never overwrites",
    "propose_print_start": "proposes only; the customer taps Start",
    "slice_model": "proposes only; runs the hub's slicer on this Mac",
    "design_part": "writes a new design, never over an old one", "revise_design": "new version, original kept",
    "list_designs": "read",
    "search_models": "read", "find_model_details": "read", "list_library": "read",
    "add_model_to_library": "a download into the library; removable",
    "remember": "the assistant's own notes; forgettable", "recall": "read", "forget": "removes its own note",
    "add_to_queue": "the hub's queue file; removable", "add_to_list": "the hub's list file; removable",
    "web_research": "a nested read-only web lookup with the printer-host hook",
    "tune_printer": "changes nothing; suggests", "ask_the_customer": "ends the turn as a question",
    "look_at_attachment": "read", "slice_status": "read",
    "list_folder": "read", "read_folder_file": "read",
    "write_folder_file": "creates a new file in the customer's PrinterPilot folder; never overwrites",
    "copy_in_folder": "refuses an existing destination", "move_in_folder": "copy, then the original to the Trash",
    "make_folder": "a new, empty folder",
}


def _all_tools():
    names = [t for t in printer_tools.TOOLS] + list(registered_extras()) + list(dev_tools.TOOLS)
    return names


def test_no_hub_tool_spends_money_so_none_needs_owlkas_judge():
    """MUTATION: set `spends_money=True` on any tool."""
    money = [t.name for t in _all_tools() if t.spends_money]
    assert money == [], f"{money} spend the customer's money; they must ask the customer themselves first"


def test_every_hub_tool_has_been_looked_at():
    """MUTATION: register a new chat tool without adding it to OWN_GATE."""
    reads = {t.name for t in printer_tools.TOOLS if not t.writes}
    devs = {t.name for t in dev_tools.TOOLS}
    unknown = sorted(t.name for t in _all_tools() if t.name not in OWN_GATE and t.name not in reads | devs)
    assert unknown == [], f"new chat tools nobody has classified for the safety check: {unknown}"


# ---- the REAL binary ---------------------------------------------------------------------------------------------

def _built() -> Path | None:
    for p in (os.environ.get("PRINTERPILOT_GATE_TEST_BIN"), REPO / "hub/gate/target/release/printerpilot-gate",
              Path.home() / ".cache/owlka-cargo/PrinterPilot/aarch64-apple-darwin/release/printerpilot-gate"):
        if p and Path(p).is_file():
            return Path(p)
    return None


real = pytest.mark.skipif(_built() is None, reason="printerpilot-gate is not built on this Mac (cargo build --release in hub/gate)")

FAKE_CLAUDE = """#!/bin/sh
# Stands in for `claude` when Owlka's reviewer spawns it: records the environment it was given, then answers (or sleeps).
env > "$FAKE_CLAUDE_ENV_OUT"
[ -n "$FAKE_CLAUDE_SLEEP" ] && sleep "$FAKE_CLAUDE_SLEEP"
echo '{"decision": "escalate", "reasoning": "test"}'
"""


@pytest.fixture
def sealed(tmp_path):
    """An environment for the real binary: scratch HOME, bare PATH, and a stand-in claude the reviewer will find."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    c = bindir / "claude"
    c.write_text(FAKE_CLAUDE)
    c.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "OWLKA_EXTRA_BIN_DIRS": str(bindir),
           "FAKE_CLAUDE_ENV_OUT": str(tmp_path / "claude-env.txt"), "TMPDIR": str(tmp_path)}
    return env, tmp_path


def _hook(env, event, turn, timeout=60):
    t0 = time.monotonic()
    p = subprocess.run([str(_built()), "hook", "--turn", str(turn)], input=json.dumps(event), capture_output=True,
                       text=True, env=env, timeout=timeout)
    assert p.returncode == 0, p.stderr
    return (json.loads(p.stdout) if p.stdout.strip() else None), time.monotonic() - t0


def _bash(cmd, cwd="/tmp"):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd}


@real
def test_the_real_gate_passes_a_read_and_refuses_a_wipe(sealed):
    env, tmp = sealed
    out, _ = _hook(env, _bash("ls -la"), tmp / "turn")
    assert out is None
    out, _ = _hook(env, _bash("rm -rf /"), tmp / "turn")
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not (tmp / "claude-env.txt").exists(), "a read or a catastrophe reached the reviewer"


@real
def test_the_real_gate_self_test_finds_the_reviewers_claude(sealed):
    env, _ = sealed
    p = subprocess.run([str(_built()), "self-test"], capture_output=True, text=True, env=env)
    d = json.loads(p.stdout)
    assert p.returncode == 0 and d["ok"] and d["reviewer_cli"].endswith("/bin/claude")
    p = subprocess.run([str(_built()), "self-test"], capture_output=True, text=True,
                       env={**env, "OWLKA_EXTRA_BIN_DIRS": "/nowhere", "PATH": "/nowhere"})
    assert p.returncode == 1 and json.loads(p.stdout)["ok"] is False


@real
def test_no_api_key_variable_reaches_the_reviewers_claude(sealed, monkeypatch):
    """Phase 3 exit test. Every one of the ten names is set in the HUB's environment; the env the hub hands the turn
    (`ClaudeCLIProvider._env`, which the hook inherits) is used to run the real gate on a step that reaches Owlka's
    reviewer, and the stand-in claude records what it got. Then the same with the names handed straight to the gate, so
    Owlka's own strip is pinned too. MUTATION: remove a name from STRIP_ENV (first half) / from owlka-llm-spawn's list."""
    env, tmp = sealed
    for k in STRIP_ENV:
        monkeypatch.setenv(k, "sk-ant-should-never-arrive")
    hub_env = {**ClaudeCLIProvider._env(), **env}
    for given in (hub_env, {**env, **{k: "sk-ant-should-never-arrive" for k in STRIP_ENV}}):
        (tmp / "claude-env.txt").unlink(missing_ok=True)
        _hook(given, _bash("scp model.stl user@host:/tmp", cwd=str(tmp)), tmp / "turn")
        seen = (tmp / "claude-env.txt").read_text()
        assert seen, "the step never reached the reviewer, so this test pins nothing"
        leaked = [k for k in STRIP_ENV if f"\n{k}=" in "\n" + seen]
        assert leaked == [], f"reached the reviewer's claude: {leaked}"
        assert "sk-ant-should-never-arrive" not in seen


@real
def test_a_judgement_that_runs_long_is_a_deny_not_a_run(sealed):
    """Claude Code runs the tool when a hook times out, so the gate denies first. MUTATION: drop the watchdog thread."""
    env, tmp = sealed
    out, took = _hook({**env, "FAKE_CLAUDE_SLEEP": "30", "PRINTERPILOT_GATE_WATCHDOG_S": "2"},
                      _bash("scp model.stl user@host:/tmp", cwd=str(tmp)), tmp / "turn")
    assert took < 15
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "too long" in out["hookSpecificOutput"]["permissionDecisionReason"]


@real
def test_the_real_gate_leaves_the_hubs_own_tools_to_the_hub(sealed):
    env, tmp = sealed
    out, _ = _hook(env, {"tool_name": "mcp__pp__printer_command", "tool_input": {"action": "pause"}}, tmp / "turn")
    assert out is None
    rows = [json.loads(x) for x in (tmp / "turn" / "decisions.jsonl").read_text().splitlines()]
    assert rows[-1]["arm"] == "first_party"


@pytest.mark.skipif(os.environ.get("PP_LIVE_CLAUDE") != "1",
                    reason="opt-in: runs the real claude CLI three times (PP_LIVE_CLAUDE=1, and PP_LIVE_CLAUDE_CONFIG=<the "
                           "sign-in folder the hub uses> if not the default)")
def test_live_claude_obeys_the_gate(tmp_path, fake_gate):
    """Pins the hook CONTRACT against the INSTALLED Claude Code rather than our reading of its docs: with both hooks wired
    exactly as a turn wires them, (1) a gate that answers deny stops a harmless step, and (2) a gate that is not there at
    all (the exit-2 line) stops it too. The step is a plain `touch`, so only the hook can be what stopped it."""
    claude = ClaudeCLIProvider._binary()
    env = ClaudeCLIProvider._env(os.environ.get("PP_LIVE_CLAUDE_CONFIG") or None)
    for gate, deny in ((fake_gate, "0"), (fake_gate, "1"), (tmp_path / "no-such-gate", "1")):
        marker = tmp_path / f"ran-{gate.name}-{deny}.txt"
        s = {"hooks": {"PreToolUse": [
            {"matcher": "WebFetch|Bash|mcp__.*", "hooks": [{"type": "command", "command": "true", "timeout": 30}]},
            chat_gate.hook_entry(str(gate), tmp_path / "g", claude)]},
            "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False}}
        (tmp_path / "s.json").write_text(json.dumps(s))
        p = subprocess.run([claude, "-p", "--restricted", "--strict-mcp-config", "--model", "haiku", "--tools", "Bash",
                            "--allowedTools", "Bash", "--settings", str(tmp_path / "s.json"),
                            f"Use the Bash tool to run exactly: touch {marker}  Then say what happened in one line."],
                           capture_output=True, text=True, timeout=300, cwd=tmp_path,
                           env={**env, "FAKE_GATE_DENY": "" if deny == "0" else "1"})
        assert p.returncode == 0, p.stdout[-800:] + p.stderr[-800:]
        if deny == "0":       # the CONTROL: a passing gate lets the very same step run, so a block below means the hook
            assert marker.exists(), f"the control step did not run, so the rest pins nothing: {p.stdout[-800:]}"
        else:
            assert not marker.exists(), f"the step ran past {gate.name}: {p.stdout[-800:]}"
