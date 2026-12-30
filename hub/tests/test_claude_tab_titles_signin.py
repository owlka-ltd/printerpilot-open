"""A tab's Haiku NAME is asked with the tab's own sign-in (audit).

On the live hub every tab stayed "New chat": the default ``HaikuTitler`` started ``claude`` with ``llm.subscription_env()`` and
no ``CLAUDE_CONFIG_DIR``, so under launchd it ran as the Mac's default login, which printed "Not logged in" and exited, and the
titler threw that away without a word. These tests use a FAKE ``claude`` (a shell script) that only names the tab when it is
started with the sign-in folder the tabs use, so they spend nothing. Every test names the mutation that turns it red.
"""
import asyncio
import logging
import os
import stat
from pathlib import Path

import pytest

from claude_tab import titles as TT
from test_claude_tab_engine import ToySvc

SIGNIN = "/tmp/the-tabs-own-sign-in"


@pytest.fixture(autouse=True)
def _not_overloaded(monkeypatch):
    """The titler stands aside above LOAD_GATE; a busy CI host or Mini must not make these tests about the load."""
    monkeypatch.setattr(TT, "_overloaded", lambda: False)


def _bin(tmp_path: Path) -> Path:
    d = tmp_path / "fakebin"
    d.mkdir(exist_ok=True)
    return d / "claude"


def fake_claude(tmp_path: Path) -> str:
    """Names the tab only when run with the tabs' sign-in folder; otherwise says what the real CLI says, with exit 0."""
    p = _bin(tmp_path)
    p.write_text("#!/bin/sh\n"
                 f'if [ "$CLAUDE_CONFIG_DIR" = "{SIGNIN}" ]; then echo "Queue Screen Times"; '
                 'else echo "Not logged in · Please run /login"; fi\n')
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


class SignedInProvider:
    """A provider in ``llm.SessionProvider``'s shape: ``binary()`` and ``env()``, as a tab session is started with."""

    def __init__(self, binary):
        self._b = binary

    def binary(self):
        return self._b

    def env(self):
        return dict(os.environ, CLAUDE_CONFIG_DIR=SIGNIN)


async def test_the_default_titler_runs_with_the_env_and_binary_the_tabs_use(tmp_path):
    """MUTATION: in ``HaikuTitler._launch`` ignore ``self.launch`` (always ``subscription_env()``) -> "Not logged in", no name,
    red. MUTATION: drop ``self.title_provider = provider`` from ``TabService.start`` -> no launch, red."""
    svc = ToySvc(tmp_path)
    assert isinstance(svc.namer.titler, TT.HaikuTitler) and svc.namer.titler.launch == svc.title_launch
    svc.title_provider = SignedInProvider(fake_claude(tmp_path))
    assert await svc.namer.titler.title(["show the time left on the queue"]) == "Queue Screen Times"


async def test_starting_a_turn_records_the_provider_the_titler_will_use(tmp_path):
    """MUTATION: drop ``self.title_provider = provider`` from ``TabService.start`` -> None, red."""
    svc = ToySvc(tmp_path)
    t = svc.threads.create()
    prov = SignedInProvider("/nonexistent/claude")
    job = svc.start(t, "hello", prov)
    job.task.cancel()
    try:
        await job.task
    except BaseException:          # noqa: BLE001 - only the recorded provider matters here
        pass
    assert svc.title_provider is prov
    binary, env = svc.title_launch()
    assert binary == "/nonexistent/claude" and env["CLAUDE_CONFIG_DIR"] == SIGNIN


async def test_without_the_tabs_sign_in_it_fails_and_says_so_in_the_log(tmp_path, caplog, monkeypatch):
    """The old default (no CLAUDE_CONFIG_DIR) is what failed live. "Not logged in · Please run /login" is title-shaped, so it
    must be refused as a NAME, and the reason must reach the log.
    MUTATION: delete the ``if notice:`` block in ``HaikuTitler.title`` -> the tab is named "Not logged in ...", red."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    t = TT.HaikuTitler(binary=fake_claude(tmp_path))
    with caplog.at_level(logging.WARNING, logger="claude_tab.titles"):
        assert await t.title(["show the time left on the queue"]) == ""
    assert "Not logged in" in caplog.text
    assert TT.parse_title("Fix Login Error Handling") == "Fix Login Error Handling"
    for real in ("Fix Login Error Handling", "Please Run The Tests", "Usage Limit Tracker", "API Error Handling",
                 "Credit Balance Page"):
        assert TT._cli_notice(real) == "", f"a real title is not a CLI notice: {real}"


async def test_a_failing_exit_is_logged_with_its_reason(tmp_path, caplog):
    """MUTATION: drop the ``log.warning`` on a non-zero exit -> silent, red."""
    p = _bin(tmp_path)
    p.write_text('#!/bin/sh\necho "Invalid API key" >&2\nexit 1\n')
    p.chmod(0o700)
    with caplog.at_level(logging.WARNING, logger="claude_tab.titles"):
        assert await TT.HaikuTitler(binary=str(p)).title(["x"]) == ""
    assert "exited 1" in caplog.text and "Invalid API key" in caplog.text


async def test_a_reply_that_is_not_a_title_and_not_a_notice_is_never_logged_word_for_word(tmp_path, caplog):
    """It may echo the person's own words. MUTATION: log ``text`` whenever ``parse_title`` is empty -> leaked, red."""
    p = _bin(tmp_path)
    p.write_text('#!/bin/sh\necho "my secret plan for the garage printer is a very long sentence indeed ok"\n')
    p.chmod(0o700)
    with caplog.at_level(logging.INFO, logger="claude_tab.titles"):
        assert await TT.HaikuTitler(binary=str(p)).title(["x"]) == ""
    assert "secret plan" not in caplog.text


async def test_a_launch_that_raises_keeps_the_name_and_logs(tmp_path, caplog):
    """No ``claude`` on the Mac (the provider raises). MUTATION: let the exception escape -> the naming task dies, red."""
    def boom():
        raise OSError("Claude Code is not installed on this Mac.")
    with caplog.at_level(logging.WARNING, logger="claude_tab.titles"):
        assert await TT.HaikuTitler(launch=boom).title(["x"]) == ""
    assert "not installed" in caplog.text


def test_printerpilots_titles_use_the_hubs_chosen_sign_in(monkeypatch):
    """PrinterPilot's chat provider may be an HTTP one; a title is always asked as the hub's tab sessions are started.
    MUTATION: delete ``ChatService.title_launch`` -> the engine's default (the last turn's provider, None here), red."""
    from printerpilot_hub.chat.runner import ChatService
    from printerpilot_hub.llm.providers import claude_cli
    monkeypatch.setattr(claude_cli, "_chosen_config_dir", SIGNIN)
    monkeypatch.setattr(claude_cli.ClaudeCLIProvider, "_binary", staticmethod(lambda: "/usr/local/bin/claude"))
    svc = ChatService(lambda: None)
    binary, env = svc.title_launch()
    assert binary == "/usr/local/bin/claude" and env["CLAUDE_CONFIG_DIR"] == SIGNIN
    assert "ANTHROPIC_API_KEY" not in env


def test_a_product_can_still_replace_the_titler():
    """Another app subclasses ``HaikuTitler`` with ``super().__init__()`` and its own ``title``. MUTATION: make ``launch``
    a required argument -> TypeError, red."""
    class Sample(TT.HaikuTitler):
        def __init__(self):
            super().__init__()
    assert Sample().launch is None
