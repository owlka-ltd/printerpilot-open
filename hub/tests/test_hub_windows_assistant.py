"""Slice W6 of the hub on Windows: THE ASSISTANT. Where the Claude CLI is, how it is started, the sign-in trick, and the shape
of the hooks that put Owlka's safety check in front of every step.

Everything here runs on every machine: a Windows layout is laid out under ``tmp_path`` and the Windows branch is asked for
with ``platform="win32"``. The few places that read ``sys.platform`` itself are called with it switched for the length of ONE
call that spawns nothing (``on_windows``). The real thing (a real ``.cmd`` shim, the real ``printerpilot-gate.exe``, the Job
Object) is proved by the Windows run, ``scripts/windows_assistant_smoke.py``.

The Mac must not change: ``test_the_mac_*`` pin the exact argv, hook line and settings a Mac has always got.
Each test says what to break to see it fail."""
import json
import os
import subprocess
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from printerpilot_hub import chat_gate, hostos
from printerpilot_hub.chat import agent_engine, web_tool
from printerpilot_hub.llm import claude_locate
from printerpilot_hub.llm.providers import claude_cli

from platform_marks import WINDOWS

NASTY = 'say "hi" & echo x | more > nul < y ^ 100% %PATH% !HOME! \u00e9\u65e5\n\\'


def on_windows(fn, *a, **kw):
    """Call ``fn`` with ``sys.platform`` reading "win32" for that one call. Nothing is spawned inside the callables used here."""
    old, winapi = sys.platform, getattr(shutil, "_winapi", None)
    sys.platform = "win32"
    if winapi is None:                              # Python 3.14's shutil.which asks _winapi, which a Mac does not have
        shutil._winapi = SimpleNamespace(NeedCurrentDirectoryForExePath=lambda _name: False)
    try:
        return fn(*a, **kw)
    finally:
        sys.platform, shutil._winapi = old, winapi


def npm_install(root: Path, *, node_beside: bool = False, native: bool = False) -> Path:
    """<root>/npm/claude.cmd as ``npm install -g`` writes it, with the package it names."""
    npm = root / "npm"
    pkg = npm / "node_modules" / "@anthropic-ai" / "claude-code"
    (pkg / "bin").mkdir(parents=True)
    target = "bin\\claude.exe" if native else "cli.js"
    (pkg / ("bin/claude.exe" if native else "cli.js")).write_text("x")
    if node_beside:
        (npm / "node.exe").write_text("x")
    line = (f'"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\{target}" %*' if native else
            f'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\@anthropic-ai\\claude-code\\{target}" %*')
    shim = npm / "claude.cmd"
    shim.write_text("@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\nCALL :find_dp0\r\n"
                    'IF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n) ELSE (\r\n  SET "_prog=node"\r\n)\r\n'
                    + line + "\r\n", newline="")
    return shim


# ---- where the CLI is -----------------------------------------------------------------------------------------------

def test_the_native_installer_is_tried_before_npm_and_path_is_last(tmp_path):
    """MUTATION: put `which(COMMAND)` first, or npm's folder before `.local/bin`, in `windows_candidates`."""
    home = tmp_path / "Zo\u00eb Smith"
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "claude.exe").write_text("x")
    shim = npm_install(tmp_path / "roaming")
    env = {"USERPROFILE": str(home), "APPDATA": str(tmp_path / "roaming")}
    got = claude_locate.windows_candidates(env, home, which=lambda n: str(tmp_path / "other" / "claude.exe"))
    assert got == [str(home / ".local" / "bin" / "claude.exe"), str(shim), str(tmp_path / "other" / "claude.exe")]


def test_an_exe_beats_a_cmd_in_the_same_folder_and_a_moved_npm_prefix_is_found(tmp_path):
    """MUTATION: iterate `(".cmd", ".exe")` instead of `(".exe", ".cmd")`; drop `NPM_CONFIG_PREFIX`."""
    home = tmp_path / "h"
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    (prefix / "claude.cmd").write_text("x")
    (prefix / "claude.exe").write_text("x")
    got = claude_locate.windows_candidates({"NPM_CONFIG_PREFIX": str(prefix)}, home, which=lambda n: None)
    assert got == [str(prefix / "claude.exe"), str(prefix / "claude.cmd")]
    assert claude_locate.windows_candidates({}, home, which=lambda n: None) == []


def test_the_provider_uses_the_windows_search_only_on_windows(tmp_path, monkeypatch):
    """The Mac keeps its own list. MUTATION: drop the `sys.platform == "win32"` test in `_candidates`."""
    monkeypatch.setattr(claude_locate, "windows_candidates", lambda *a, **k: ["WINDOWS-LIST"])
    if not WINDOWS:
        assert "WINDOWS-LIST" not in claude_cli.ClaudeCLIProvider._candidates()
    assert on_windows(claude_cli.ClaudeCLIProvider._candidates) == ["WINDOWS-LIST"]


# ---- starting it ------------------------------------------------------------------------------------------------------

def test_a_cmd_shim_is_read_not_run_through_cmd(tmp_path):
    """A prompt with quotes, `%`, `&` and a newline must arrive as ONE argument, which `cmd /c` cannot promise.
    MUTATION: make `launch_argv` always wrap a shim in `cmd /c`."""
    shim = npm_install(tmp_path)
    argv = claude_locate.launch_argv(str(shim), "-p", NASTY, platform="win32", which=lambda n: "C:/node/node.exe")
    assert argv[0] == "C:/node/node.exe" and argv[1].endswith("cli.js") and argv[2:] == ["-p", NASTY]


def test_a_node_exe_beside_the_shim_wins_over_path(tmp_path):
    """npm's own shim prefers it. MUTATION: ask `which("node")` first."""
    shim = npm_install(tmp_path, node_beside=True)
    argv = claude_locate.launch_argv(str(shim), "x", platform="win32", which=lambda n: "C:/other/node.exe")
    assert argv[0] == str(tmp_path / "npm" / "node.exe")


def test_a_native_package_behind_the_shim_is_started_directly(tmp_path):
    shim = npm_install(tmp_path, native=True)
    argv = claude_locate.launch_argv(str(shim), "-p", "hi", platform="win32")
    assert argv[0].endswith("claude.exe") and argv[1:] == ["-p", "hi"]


def test_an_unreadable_shim_is_refused_and_cmd_is_never_used(tmp_path):
    """Quoting for `cmd /c` cannot be made right for a JSON prompt, so there is no such path: every argument, plain or hostile,
    is refused with a sentence. MUTATION: bring any `cmd /c` fallback back into `launch_argv`."""
    odd = tmp_path / "claude.cmd"
    odd.write_text("@echo off\r\necho hi\r\n")
    for args in (("--version",), ("-p", "hello"), ("-p", NASTY), ("auth", "status", "--json")):
        with pytest.raises(claude_locate.LauncherUnsafe) as e:
            claude_locate.launch_argv(str(odd), *args, platform="win32")
        assert isinstance(e.value, OSError), "callers already treat 'could not start Claude' as an OSError"
        assert "Claude" in str(e.value) and "\\" not in str(e.value), "a sentence for the customer, not a path"
    bat = tmp_path / "claude.bat"
    bat.write_text("x")
    with pytest.raises(claude_locate.LauncherUnsafe):
        claude_locate.launch_argv(str(bat), "x", platform="win32")


def test_no_cmd_c_path_exists_anywhere_in_the_assistant_code():
    """A source-level pin that nothing builds a `cmd /c` command line or reads COMSPEC. MUTATION: add `["cmd", "/c", ...]`,
    `"/d", "/s", "/c"` or `COMSPEC` to any of these files."""
    import re
    root = Path(__file__).resolve().parents[1] / "printerpilot_hub"
    for rel in ("llm/claude_locate.py", "llm/providers/claude_cli.py", "llm/claude_login.py", "chat_gate.py", "chat/web_tool.py",
                "chat/agent_engine.py", "chat/session.py"):
        text = (root / rel).read_text(encoding="utf-8")
        code = "\n".join(l.split("#")[0] for l in text.splitlines() if not l.strip().startswith(('"', "'", "``")))
        assert not re.search(r"COMSPEC|\"/c\"|'/c'|cmd\.exe\"|\"cmd\"", code), rel


def test_the_mac_launch_is_unchanged(tmp_path):
    """The whole Mac promise for starting `claude`. MUTATION: apply the shim handling on every platform."""
    shim = tmp_path / "claude.cmd"
    shim.write_text("x")
    assert claude_locate.launch_argv("/Users/c/.local/bin/claude", "-p", NASTY, platform="darwin") == ["/Users/c/.local/bin/claude", "-p", NASTY]
    assert claude_locate.launch_argv(str(shim), "a", platform="linux") == [str(shim), "a"]
    assert claude_locate.launch_argv("C:\\x\\claude.exe", "a", platform="win32") == ["C:\\x\\claude.exe", "a"]


def test_the_mac_environment_is_unchanged(monkeypatch):
    """No Windows folders and no OWLKA_EXTRA_BIN_DIRS on a Mac. MUTATION: drop the `sys.platform == "win32"` test in `_env`."""
    monkeypatch.delenv("OWLKA_EXTRA_BIN_DIRS", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    if not WINDOWS:
        env = claude_cli.ClaudeCLIProvider._env(None)
        assert "OWLKA_EXTRA_BIN_DIRS" not in env
        assert env["PATH"] == os.pathsep.join(["/usr/bin", "/bin", str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])


def test_the_windows_environment_adds_the_cli_folders_and_the_reviewers_search_path(tmp_path, monkeypatch):
    """The hook inherits Claude's environment, so this is how the gate's reviewer finds the SAME claude (a shell prefix cannot be
    used). MUTATION: drop the `OWLKA_EXTRA_BIN_DIRS` line."""
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "claude.exe").write_text("x")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.delenv("OWLKA_EXTRA_BIN_DIRS", raising=False)
    env = on_windows(claude_cli.ClaudeCLIProvider._env, None)
    assert str(home / ".local" / "bin") in env["OWLKA_EXTRA_BIN_DIRS"]
    assert str(tmp_path / "AppData" / "Roaming" / "npm") in env["PATH"].split(os.pathsep)


# ---- the sign-in's browser trick --------------------------------------------------------------------------------------

def test_the_signin_cli_is_started_with_a_browser_that_opens_nothing(tmp_path, monkeypatch):
    """The Mac sets BROWSER=/usr/bin/true so the PC's own browser never opens; Windows points it at a System32 program that does
    nothing with the link. MUTATION: drop the win32 branch of `_login_env`."""
    from printerpilot_hub.llm import claude_login
    root = tmp_path / "Win"
    (root / "System32").mkdir(parents=True)
    (root / "System32" / "whoami.exe").write_text("x")
    monkeypatch.setenv("SystemRoot", str(root))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "a"))
    env = on_windows(claude_login._login_env, None)
    assert env["BROWSER"] == str(root / "System32" / "whoami.exe")
    assert "DISPLAY" not in env or env["DISPLAY"] != ""
    assert claude_locate.browser_stand_in({"SystemRoot": str(tmp_path / "nowhere")}) is None
    assert claude_locate.browser_stand_in({}) is None


def test_the_mac_signin_browser_trick_is_unchanged():
    from printerpilot_hub.llm import claude_login
    if not WINDOWS:
        env = claude_login._login_env(None)
        assert env["BROWSER"] == "/usr/bin/true" and env["DISPLAY"] == ""


# ---- the gate's place and the hook line --------------------------------------------------------------------------------

def test_the_gate_is_an_exe_on_windows_in_the_payload_bin_folder():
    """W5's payload is <root>\\python\\python.exe with <root>\\bin beside it. MUTATION: keep the Mac's `parents[2]` for Windows."""
    win = chat_gate.candidates_for(None, "/pay/PrinterPilot/python/python.exe", Path("/data"), platform="win32")
    assert win[0] == Path("/pay/PrinterPilot/python/python.exe").resolve().parents[1] / "bin" / "printerpilot-gate.exe"
    assert win[-1] == Path("/data") / "bin" / "printerpilot-gate.exe"
    mac = chat_gate.candidates_for(None, "/app/python/bin/python3", Path("/data"), platform="darwin")
    assert mac[0] == Path("/app/python/bin/python3").resolve().parents[2] / "bin" / "printerpilot-gate"
    assert chat_gate.binary_name("darwin") == "printerpilot-gate" and chat_gate.binary_name("win32") == "printerpilot-gate.exe"


POSIX_SYNTAX = ("sh -c", "&&", "||", "$", "/dev/null", "'", "/bin/sh", "2>&1", "exit 2", ";", "{ ", "echo ")


def test_the_windows_hook_is_a_program_and_arguments_with_no_shell_syntax(tmp_path):
    """No string is right for cmd, PowerShell and bash at once, so there is no string. Folders with spaces and an accent need no
    quoting. MUTATION: return `hook_command(...)` for Windows too."""
    binary = "C:\\Users\\Zo\u00eb Smith\\AppData\\Local\\PrinterPilot\\bin\\printerpilot-gate.exe"
    turn = Path("C:\\Users\\Zo\u00eb Smith\\AppData\\Local\\PrinterPilot\\data\\chat_gate\\t 1")
    e = chat_gate.hook_entry(binary, turn, "C:\\Users\\Zo\u00eb Smith\\.local\\bin\\claude.exe", platform="win32")
    h = e["hooks"][0]
    assert e["matcher"] == ".*" and h["type"] == "command"
    assert h["command"] == binary and h["args"] == ["hook", "--turn", str(turn)]
    assert h["onFailure"] == "block", "a gate that cannot run must BLOCK the step: a failing hook otherwise lets it run"
    assert h["timeout"] == chat_gate.HOOK_TIMEOUT_S
    for s in (h["command"], *h["args"]):
        assert not [b for b in POSIX_SYNTAX if b in s], s
    json.dumps(e)


@pytest.mark.skipif(WINDOWS, reason="the Mac's shell line with POSIX paths; Windows writes the exec form pinned above")
def test_the_mac_hook_line_is_unchanged_to_the_byte(tmp_path):
    """MUTATION: change `hook_command`, or take the exec form on a Mac."""
    d = Path("/Users/c/.local/share/printerpilot/chat_gate/t1")
    e = chat_gate.hook_entry("/App/bin/printerpilot-gate", d, "/Users/c/.local/bin/claude", platform="darwin")
    assert e == {"matcher": ".*", "hooks": [{"type": "command", "timeout": 300, "command":
                 "OWLKA_EXTRA_BIN_DIRS=/Users/c/.local/bin /App/bin/printerpilot-gate hook --turn /Users/c/.local/share/printerpilot/chat_gate/t1 "
                 "|| { echo 'The PrinterPilot safety check did not answer, so this step was not run.' >&2; exit 2; }"}]}
    plain = chat_gate.hook_entry("/g", Path("/d"), None, platform="linux")
    assert plain["hooks"][0]["command"] == "/g hook --turn /d || { echo 'The PrinterPilot safety check did not answer, so this step was not run.' >&2; exit 2; }"
    assert "args" not in plain["hooks"][0] and "onFailure" not in plain["hooks"][0]


@pytest.mark.skipif(WINDOWS, reason="runs the Mac stand-in gate, a #! script; the real gate.exe is run by scripts/windows_assistant_smoke.py")
def test_the_exec_form_runs_a_gate_with_no_shell_and_a_deny_comes_back(fake_gate, tmp_path):
    """The entry's command + args, started as Claude Code starts an exec-form hook (argument list, no shell), from a folder
    with a space and an accent. MUTATION: make the args list wrong (`--turn` before `hook`)."""
    turn = tmp_path / "t\u00e9 1"
    e = chat_gate.hook_entry(str(fake_gate), turn, None, platform="win32")["hooks"][0]
    ok = subprocess.run([e["command"], *e["args"]], input="{}", capture_output=True, text=True)
    assert ok.returncode == 0 and ok.stdout == ""
    deny = subprocess.run([e["command"], *e["args"]], input="{}", capture_output=True, text=True, env={**os.environ, "FAKE_GATE_DENY": "1"})
    assert json.loads(deny.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_the_printer_host_hook_is_a_program_and_arguments_on_windows_and_unchanged_on_a_mac(tmp_path):
    """MUTATION: drop the Windows branch of `hook_settings` (then a PowerShell hook starts no program and the step runs)."""
    blocked = tmp_path / "Zo\u00eb Smith" / "b.json"
    w = web_tool.hook_settings(blocked, platform="win32")["hooks"]["PreToolUse"][0]
    h = w["hooks"][0]
    assert w["matcher"] == "WebFetch|Bash|mcp__.*" and h["onFailure"] == "block" and h["timeout"] == 30
    assert h["args"] == [str(web_tool.HOOK_PATH), str(blocked)] and "'" not in h["command"] + "".join(h["args"])
    m = web_tool.hook_settings(blocked, platform="darwin")["hooks"]["PreToolUse"][0]["hooks"][0]
    assert m == {"type": "command", "timeout": 30,
                 "command": " ".join(__import__("shlex").quote(str(x)) for x in (sys.executable, web_tool.HOOK_PATH, blocked))}


def test_the_windows_hook_uses_the_console_python_not_pythonw(tmp_path):
    """The hub runs under pythonw.exe, which has no stdout, and a hook that cannot print cannot deny. MUTATION: return the input."""
    (tmp_path / "python.exe").write_text("x")
    (tmp_path / "pythonw.exe").write_text("x")
    assert web_tool._hook_python(str(tmp_path / "pythonw.exe")) == str(tmp_path / "python.exe")
    assert web_tool._hook_python(str(tmp_path / "python.exe")) == str(tmp_path / "python.exe")
    lone = tmp_path / "x" / "pythonw.exe"
    lone.parent.mkdir()
    lone.write_text("x")
    assert web_tool._hook_python(str(lone)) == str(lone), "no console python beside it: use what there is"
    assert web_tool._hook_python("/usr/bin/python3") == "/usr/bin/python3"


def test_a_tabs_settings_have_no_sandbox_and_block_when_the_gate_cannot_run_on_windows(tmp_path):
    """A chat tab is an Owlka tab: no sandbox on any system. On Windows the gate is a program and arguments that blocks when
    it cannot start. MUTATION: add a `sandbox` block in `session.write_settings`, or drop the gate entry."""
    from printerpilot_hub.chat import session
    (tmp_path / "win").mkdir()
    entry = chat_gate.hook_entry("/g", tmp_path, None, platform="win32")
    win = json.loads(on_windows(session.write_settings, tmp_path / "win", [], entry, []).read_text())
    assert "sandbox" not in win
    assert win["hooks"]["PreToolUse"][1]["hooks"][0]["onFailure"] == "block"
    assert len(win["hooks"]["PreToolUse"]) == 2, "the printer-host hook AND the gate"


# ---- the full-power chat needs a Claude Code that can run that hook --------------------------------------------------

@pytest.mark.parametrize("text,ok", [("2.1.310 (Claude Code)", True), ("2.1.308 (Claude Code)", True), ("2.1.307 (Claude Code)", False),
                                     ("2.0.99", False), ("3.0.0", True), ("garbage", False), ("", False)])
def test_which_claude_versions_can_run_the_exec_form_hook(text, ok):
    """MUTATION: lower or drop `MIN_EXEC_HOOK_VERSION`, or treat an unreadable version as fine."""
    assert claude_locate.reads_exec_hooks(text) is ok


def test_too_old_a_claude_keeps_the_full_power_chat_off_on_windows_and_a_mac_is_never_asked(monkeypatch):
    """A build that did not know `args` would ignore them and never judge a step: so it gets the step-by-step assistant.
    MUTATION: drop the `windows_claude_too_old` call in `ready`."""
    asked = []

    def fake_run(argv, **kw):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0, "2.0.1 (Claude Code)\n", "")

    monkeypatch.setattr(hostos, "run", fake_run)
    assert "too old" in chat_gate.windows_claude_too_old("C:/c/claude.exe", platform="win32")
    assert asked and asked[0][-1] == "--version"
    asked.clear()
    assert chat_gate.windows_claude_too_old("/Users/c/.local/bin/claude", platform="darwin") == ""
    assert chat_gate.windows_claude_too_old(None, platform="win32") == ""
    assert not asked, "a Mac is never asked for a version"
    monkeypatch.setattr(hostos, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "2.1.310 (Claude Code)", ""))
    assert chat_gate.windows_claude_too_old("C:/c/claude.exe", platform="win32") == ""

    def boom(argv, **kw):
        raise FileNotFoundError("nope")

    monkeypatch.setattr(hostos, "run", boom)
    assert "version" in chat_gate.windows_claude_too_old("C:/c/claude.exe", platform="win32"), "unknown is not fine"


def test_ready_refuses_on_windows_when_claude_is_too_old(tmp_path, monkeypatch):
    """The wiring, not just the helper. MUTATION: call the helper and ignore its answer."""
    gate = tmp_path / "printerpilot-gate"
    gate.write_text("x")
    gate.chmod(0o755)
    monkeypatch.setenv("PRINTERPILOT_GATE_BIN", str(gate))
    chat_gate.clear_cache()
    monkeypatch.setattr(chat_gate, "windows_claude_too_old", lambda c, **k: chat_gate.TOO_OLD)
    spawned = []
    monkeypatch.setattr(hostos, "run", lambda *a, **k: spawned.append(a) or None)
    r = chat_gate.ready("C:/c/claude.exe")
    assert r.ok is False and "too old" in r.why and not spawned, "the gate must not even be started"
    chat_gate.clear_cache()


def test_every_claude_child_is_started_through_the_one_spawn_helper():
    """The guard in test_hub_windows_process_control lists claude_cli.py as the one file allowed a bare spawn (the Mac branch of
    `spawn`). This pins that it is exactly one, and that the sign-in module has none: a second bare call would be a Claude child
    in no Job Object on Windows. MUTATION: put `asyncio.create_subprocess_exec(` back in `_run_once` or `claude_login`."""
    pkg = Path(__file__).resolve().parents[1] / "printerpilot_hub" / "llm"
    cli = (pkg / "providers" / "claude_cli.py").read_text(encoding="utf-8")
    login = (pkg / "claude_login.py").read_text(encoding="utf-8")
    assert cli.count("asyncio.create_subprocess_exec(") == 1 and "return await asyncio.create_subprocess_exec(*argv, **kw)" in cli
    assert "create_subprocess_exec" not in login and login.count("claude_cli.spawn(") == 2
    assert cli.count("await spawn(") == 2
