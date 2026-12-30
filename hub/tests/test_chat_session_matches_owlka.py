"""A PrinterPilot chat tab must not drift from an Owlka tab (plan printerpilot-chat-owlka-parity).

Owlka is Rust and the hub is Python, so "reuse" is a copy pinned by a test that fails the moment the copy drifts, the same
pattern as `test_llm_claude_cli_matches_owlka.py`. Pinned: the headless session's flags (`HeadlessLaunch::argv`) and the
two standing conventions every gated Owlka session is given (`RATIONALE_NUDGE`, `TODO_NUDGE`).

IF OWLKA IS NOT CHECKED OUT, these SKIP: a PrinterPilot checkout with no Owlka beside it cannot compare, and a red build
nobody can fix is how a check gets deleted.
"""
import re
from pathlib import Path

import pytest

from printerpilot_hub.chat import session
from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider

OWLKA = Path.home() / "code/owlka-desktop/src-tauri/src"


def _rust(rel: str) -> str:
    p = OWLKA / rel
    if not p.is_file():
        pytest.skip(f"Owlka is not checked out at {p}; nothing to compare against")
    return p.read_text(encoding="utf-8", errors="replace")


def _const(src: str, name: str) -> str:
    m = re.search(r"pub const " + name + r': &str = "(.*?)";', src, re.S)
    assert m, name
    return re.sub(r"\\\n\s*", "", m.group(1))


@pytest.mark.parametrize("name", ["RATIONALE_NUDGE", "TODO_NUDGE"])
def test_the_standing_conventions_are_owlkas_word_for_word(name):
    """MUTATION: reword either constant in chat/session.py."""
    assert getattr(session, name) == _const(_rust("gate_provision.rs"), name)


def test_the_session_flags_are_owlkas_headless_launch():
    """Every flag Owlka's tab launch passes, in the hub's session flags; plus only --replay-user-messages, which is how the
    hub knows a follow-up was taken in. MUTATION: drop --include-partial-messages from SESSION_FLAGS."""
    src = _rust("rpc_engine/agent/launch.rs")
    body = src[src.index("pub fn argv(&self)"):]
    body = body[:body.index("--append-system-prompt")]
    owlka = set(re.findall(r'"(--[a-z-]+|-p)"', body))
    ours = {f for f in ClaudeCLIProvider.SESSION_FLAGS if f.startswith("-")}
    assert owlka <= ours, owlka - ours
    assert ours - owlka == {"--replay-user-messages"}
    assert "--restricted" not in ours
