"""A one-turn MCP server for the chat's agent engine (``chat/agent_engine.py``): the chat's tools, over loopback.

It lives OUTSIDE ``chat/`` on purpose. ``test_chat_full_claude`` bans the HTTP library from every ``chat/`` module so a
conversation can reach a model only through the provider seam. This module is a SERVER, not a route to a model.

THE SERVER ITSELF IS THE SHARED TAB ENGINE'S (``hub/claude_tab/mcp.py``), so another app's chat serves its tools exactly as
PrinterPilot's does. What is PrinterPilot's own is only its words, its server name (``pp``) and its ask tool.

Every tool call goes through ``ChatToolRegistry.call`` and is recorded exactly as ``runner._do_calls`` records a step, so the
executor's allowlist, proposal cards and the measured/inferred record are the same objects in both engines. ``submit_answer`` and
``ask_the_customer`` end the turn. ``ask_in_owlka`` (offered only when the turn has a gate folder) sends one step that Owlka's safety
check refused to the user as an Owlka card, the card the gate built for that refusal; the app shows no card of its own.
"""
from __future__ import annotations

from claude_tab import mcp as _tab
from claude_tab.mcp import ASK_IN_OWLKA, ASK_IN_OWLKA_SCHEMA, ASK_SCHEMA, MAX_TOOL_CALLS, PROTOCOL, SUBMIT, SUBMIT_SCHEMA  # noqa: F401

from .chat import printer_tools

SERVER = "pp"


class TurnMcp(_tab.TurnMcp):
    """PrinterPilot's words on the shared server: tools/list and tools/call over the chat's registry."""

    server_name = SERVER
    server_info_name = "printerpilot"
    product = "PrinterPilot"
    person = "the customer"
    ask_tool = printer_tools.ASK_TOOL
