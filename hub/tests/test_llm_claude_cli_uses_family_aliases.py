"""The subscription route (`claude_cli`) takes a family alias, never a version id.

the user's policy: every Claude spawn passes sonnet/opus/haiku/fable and the installed CLI resolves it to the
newest. A pinned version id in the defaults or the picker goes stale. The key-billed `anthropic` kind is exempt
(the API needs concrete ids), and typed version ids still work (saved rows may hold them).
"""
import re

from printerpilot_hub.llm import capabilities as caps_mod
from printerpilot_hub.llm.config import DEFAULT_MODEL

VERSIONED = re.compile(r"claude-(opus|sonnet|haiku|fable)-\d")


def test_claude_cli_defaults_and_menu_carry_no_version_id():
    offered = [DEFAULT_MODEL["claude_cli"], *caps_mod.known_models("claude_cli")]
    assert offered and not [m for m in offered if VERSIONED.search(m)], offered


def test_aliases_resolve_and_old_saved_ids_still_do():
    for m in ("sonnet", "opus", "haiku", "claude-sonnet-5-5"):
        assert caps_mod.resolve("claude_cli", m, "", "claude").vision, m
