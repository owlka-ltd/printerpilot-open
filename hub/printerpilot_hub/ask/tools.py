"""The tool registry: what the assistant can DO, as a small list it can be told about and can call by name.

THE SHAPE OF THE ASSISTANT is a conversation with tools, not a form. The conversation decides which tool to call and
with what; the tool does the work and says what happened. This module is only the socket: it holds no tool's logic, and
it does not run a conversation. Generating a part is the first tool (``generate_tools.py``). Others, such as reading a
printer's macros or searching a model site, are written elsewhere and plug in by calling ``register``.

WHAT A TOOL MUST PROVIDE (the whole contract, so a tool written by someone else drops in):

  name          lower_snake_case, unique. It is what the assistant writes to call the tool.
  summary       one or two plain sentences saying WHEN to use it, written for the assistant, not for the customer.
  input_schema  a JSON-Schema-shaped dict: {"type": "object", "properties": {...}, "required": [...]}. Property types are
                string | integer | number | boolean | array | object. Calls that do not match are refused before the
                tool runs, with a sentence the assistant can act on.
  run           ``async def run(ctx: ToolContext, args: dict) -> ToolResult``. It must not raise for an expected
                failure: return ``ToolResult(ok=False, message=...)``. If it does raise, the registry turns that into a
                failed result, so one broken tool can never end the conversation.
  reaches_screen  True if what the tool returns in ``data`` may be shown to the customer. A tool that returns facts for the
                assistant to read (a macro listing, search results) is False: those are not shown as they are.

TWO RULES THAT DO NOT BELONG TO ANY ONE TOOL AND ARE ENFORCED HERE:

  1. A tool that creates something a customer will see must have checked it first. ``ToolResult.shown`` is only True when
     the tool says the thing PASSED its checks; the registry never sets it for a tool. ``generate_part`` sets it only
     for a part that built and passed every printability check.
  2. No tool may send anything to a printer. The printer-command allowlist is a different layer and is untouched by this
     one; a tool that needed to talk to a printer would go through that layer, not around it. This module has no
     reference to a printer driver, and ``ToolContext`` offers none.

NOT in this contract, deliberately: ordering, retries, or deciding between tools. That is the conversation's job.

``check_args`` IS PUBLIC AND IS SHARED with the chat registry (``chat/tools.py``), which has a different contract --
one of its tools may reach a printer, through the executor's allowlist. Shared rather than copied: two argument
validators would drift, and the one that drifted would be the one nobody was testing. Rule 2 above is unchanged and
still true of every tool registered HERE.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


@dataclass
class ToolContext:
    """What a tool is handed. Everything here is something the hub already holds; a tool gets no more than this."""
    provider: Any                         # the model, for a tool that itself needs to ask one
    cad: Any                              # the CadService: building, checking, storing designs
    printer: dict[str, Any] | None = None  # the printer's entry (for its bed), never a driver
    request: str = ""                     # what the customer said, verbatim
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResult:
    ok: bool
    message: str = ""                     # one plain sentence, safe to show
    data: dict[str, Any] = field(default_factory=dict)
    shown: bool = False                   # True only if ``data`` holds something that passed its checks and may be shown


@dataclass(frozen=True)
class Tool:
    name: str
    summary: str
    input_schema: dict[str, Any]
    run: Callable[[ToolContext, dict[str, Any]], Awaitable[ToolResult]]
    reaches_screen: bool = False


class ToolError(Exception):
    pass


def check_args(schema: dict[str, Any], args: Any) -> str | None:
    """-> a sentence for the assistant naming the first thing wrong, or None. Deliberately shallow: types and required keys."""
    if not isinstance(args, dict):
        return "The arguments must be an object."
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in args:
            return f"The argument {key!r} is required."
    for key, val in args.items():
        spec = props.get(key)
        if spec is None:
            return f"{key!r} is not an argument of this tool. It takes: {', '.join(props) or 'nothing'}."
        want = _TYPES.get(spec.get("type", ""))
        if want is not None and (not isinstance(val, want) or (isinstance(val, bool) and spec["type"] != "boolean")):
            return f"The argument {key!r} must be a {spec['type']}."
    return None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not NAME_RE.match(tool.name):
            raise ToolError(f"{tool.name!r} is not a valid tool name: use lower_snake_case.")
        if tool.name in self._tools:
            raise ToolError(f"A tool called {tool.name!r} is already registered.")
        if tool.input_schema.get("type") != "object":
            raise ToolError(f"{tool.name}: input_schema must describe an object.")
        if not tool.summary.strip():
            raise ToolError(f"{tool.name}: a tool needs a summary saying when to use it.")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def describe(self) -> list[dict[str, Any]]:
        """What the assistant is told about the tools: name, when to use it, and what it takes. Nothing else is revealed."""
        return [{"name": t.name, "use_when": t.summary, "arguments": t.input_schema} for _, t in sorted(self._tools.items())]

    async def call(self, name: str, args: Any, ctx: ToolContext) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(False, f"There is no tool called {name!r}. The tools are: {', '.join(self.names()) or 'none'}.")
        bad = check_args(tool.input_schema, args)
        if bad:
            return ToolResult(False, bad)
        try:
            res = await tool.run(ctx, args)
        except Exception as e:                                  # one broken tool must not end the conversation
            return ToolResult(False, f"The tool {name} failed unexpectedly ({type(e).__name__}).")
        if not isinstance(res, ToolResult):
            return ToolResult(False, f"The tool {name} returned something other than a result.")
        if res.shown and not tool.reaches_screen:
            res.shown = False                                   # a tool that is not allowed to show things cannot
        return res
