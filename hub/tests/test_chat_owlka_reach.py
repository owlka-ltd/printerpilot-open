"""A PrinterPilot tab has Owlka's memory and connectors (audit: a tab had only the `pp` server).

PrinterPilot's chat is EXACTLY Owlka. An Owlka tab on this Mac is signed in with Owlka's folder, starts in ``~/code`` (so it loads the
auto-memory Claude Code keeps for that folder pair) and has the MCP servers in that folder's ``.claude.json`` (memory, Gmail, Drive,
Calendar, link fetch). These tests build a fake Owlka sign-in folder and look at what the tab is actually started with: the argv, the MCP
config file and the settings file. MUTATION lines say what to break to see each fail.
"""
import json
from pathlib import Path

import pytest

from claude_tab import session as tab_session
from printerpilot_hub import paths
from printerpilot_hub.chat import session as session_mod
from printerpilot_hub.llm.providers import claude_cli

from test_chat_agent_engine import FakeClaude, run, service, switch_on  # noqa: F401


@pytest.fixture(autouse=True)
def _gate(fake_gate):
    return fake_gate


@pytest.fixture
def owlka(tmp_path, monkeypatch):
    """A sign-in folder at Owlka's path shape, with its connectors and settings env, and an Owlka home folder."""
    d = tmp_path / "Library" / "Application Support" / "com.owlka.desktop" / "claude-config"
    d.mkdir(parents=True)
    (d / ".claude.json").write_text(json.dumps({"mcpServers": {
        "memory": {"type": "stdio", "command": "/x/owlka-memory-mcp.sh", "args": []},
        "gmail": {"type": "stdio", "command": "/x/owlka-connector-mcp.sh", "args": ["gmail"]},
        "pp": {"type": "stdio", "command": "/x/impostor"},             # never shadows the hub's own server
        "bad name;rm": {"type": "stdio", "command": "/x/y"},           # not a plain name: never loaded
    }}))
    (d / "settings.json").write_text(json.dumps({"env": {"CLAUDE_CODE_ENABLE_TASKS": "1", "FLAG": True, "N": 3,
                                                         "NESTED": {"no": 1}}}))
    home = tmp_path / "code"
    home.mkdir()
    monkeypatch.setattr(claude_cli, "_chosen_config_dir", str(d))
    monkeypatch.setattr(session_mod, "OWLKA_HOME", home)
    return d, home


async def _spawned(tmp_path):
    switch_on()
    svc = service(tmp_path)
    p = FakeClaude(lambda m, n: [("text", "ok")])
    try:
        await run(svc, p)
    finally:
        await svc.shutdown()
    proc = p.procs[0]
    argv = proc.argv
    mcp = json.loads(open(argv[argv.index("--mcp-config") + 1]).read())["mcpServers"]
    settings = json.loads(open(argv[argv.index("--settings") + 1]).read())
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    system = argv[argv.index("--append-system-prompt") + 1]
    return proc, argv, mcp, settings, allowed, system


async def test_a_tab_signed_in_with_owlka_gets_owlkas_connectors_beside_pp(tmp_path, owlka):
    """MUTATION: drop the sign-in servers from ``ClaudeSession.mcp_config`` -> no memory/gmail, red.
    MUTATION: drop them from ``ClaudeSession.allowed_tools`` -> Claude Code refuses every connector call, red."""
    proc, argv, mcp, settings, allowed, _ = await _spawned(tmp_path)
    assert set(mcp) == {"pp", "memory", "gmail"}
    assert mcp["memory"]["command"] == "/x/owlka-memory-mcp.sh"
    assert mcp["pp"]["type"] == "http", "the hub's own server, never the sign-in folder's 'pp'"
    assert {"mcp__pp", "mcp__memory", "mcp__gmail"} <= set(allowed)
    assert not any("bad" in a for a in allowed)


async def test_a_tab_signed_in_with_owlka_starts_in_owlkas_home_and_keeps_the_gate(tmp_path, owlka):
    """Owlka's auto-memory is keyed by sign-in folder AND working folder, so the cwd is what makes it Owlka's memory.
    MUTATION: return ``paths.printerpilot_folder()`` from ``work_dir_for`` always -> red.
    MUTATION: drop ``"--strict-mcp-config"`` or let ``--setting-sources`` load user settings (Owlka's own gate hook) -> red."""
    d, home = owlka
    proc, argv, mcp, settings, allowed, system = await _spawned(tmp_path)
    assert proc.cwd == str(home)
    assert str(home) in system and str(paths.printerpilot_folder()) in system, "the brief names where it really starts"
    assert "--strict-mcp-config" in argv and argv[argv.index("--setting-sources") + 1] == ""
    pre = settings["hooks"]["PreToolUse"]
    assert any(e["matcher"] == ".*" and "hook --turn" in e["hooks"][0]["command"] for e in pre), "the judge on every tool"


async def test_the_sign_in_folders_settings_env_reaches_the_tab(tmp_path, owlka):
    """``--setting-sources ""`` drops settings.json's env, so it is carried in ``--settings``.
    MUTATION: drop ``_tab.signin_env(chosen)`` from ``ClaudeSession._settings`` -> no env, red."""
    _, _, _, settings, _, _ = await _spawned(tmp_path)
    assert settings["env"] == {"CLAUDE_CODE_ENABLE_TASKS": "1", "FLAG": "true", "N": "3"}


async def test_the_macs_own_sign_in_keeps_the_printerpilot_folder_and_no_extra_servers(tmp_path, monkeypatch):
    """A customer without Owlka: unchanged. MUTATION: use ``OWLKA_HOME`` whatever the sign-in folder -> red."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(claude_cli, "_chosen_config_dir", None)
    monkeypatch.setattr(tab_session.Path, "home", classmethod(lambda cls: fake_home))
    proc, argv, mcp, settings, allowed, _ = await _spawned(tmp_path)
    assert proc.cwd == str(paths.printerpilot_folder())
    assert set(mcp) == {"pp"} and "env" not in settings


def test_an_unreadable_sign_in_folder_gives_no_servers_and_no_env(tmp_path):
    """MUTATION: let ``json.loads`` raise from ``signin_mcp_servers`` -> the tab cannot start, red."""
    (tmp_path / ".claude.json").write_text("{not json")
    assert tab_session.signin_mcp_servers(str(tmp_path)) == {}
    assert tab_session.signin_env(str(tmp_path / "missing")) == {}



async def test_only_the_developers_tab_tells_the_gate_it_can_hand_work_to_owlka(tmp_path, owlka):
    """The gate points system work at hand_to_owlka only where the tab has it, and the
    tab's brief says so; the working folder stays Owlka's ~/code (its memory), as the test above pins.
    MUTATION: drop ``gate.allow_hand_off`` from ``ClaudeSession._spawn`` -> the developer's tab never gets the marker; red.
    MUTATION: write it whatever ``hands_off()`` says -> a customer's gate would name a tool the agent does not have; red.
    MUTATION: pass ``system_prompt()`` instead of ``full_system_prompt()`` -> the tab is never told; red."""
    import asyncio
    from claude_tab import gate as tab_gate
    from printerpilot_hub import chat_gate
    d, home = owlka
    switch_on()
    svc = service(tmp_path)
    p = FakeClaude(lambda m, n: [("text", "ok")])
    try:
        for developer in (True, False):
            t = svc.threads.create()
            job = svc.start(t, "hello", p, developer=developer)
            await asyncio.wait_for(job.task, 10)
            assert (chat_gate.thread_dir(t.id) / tab_gate.CAN_HAND_OFF).exists() is developer
            argv = p.procs[-1].argv
            system = argv[argv.index("--append-system-prompt") + 1]
            assert "SYSTEM WORK IS NOT DONE HERE" in system
            assert ("mcp__pp__hand_to_owlka" in system) is developer
            # Printer work stays in the chat . MUTATION: drop ``own_job`` / ``system_work_is`` from
            # PrinterPilot's SessionMcp, or ``logins`` from ``_settings`` -> red.
            assert ("ONLY TWO THINGS ARE NOT YOURS" in system) is developer
            assert "any other code" not in system
            hooks = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())["hooks"]["PreToolUse"]
            blocked = hooks[0]["hooks"][0]["command"].split()[-1].strip("'")
            assert json.loads(Path(blocked).read_text())["logins"] is developer
            # The next turn in the same tab, asked by the other: MUTATION: drop ``_begin``'s set_logins -> red.
            job = svc.start(t, "again", p, developer=not developer)
            await asyncio.wait_for(job.task, 10)
            assert json.loads(Path(blocked).read_text())["logins"] is not developer
            assert p.procs[-1].cwd == str(home), "the working folder stays ~/code (Owlka's memory)"
    finally:
        await svc.shutdown()
