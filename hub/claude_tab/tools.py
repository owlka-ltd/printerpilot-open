"""A small tool registry in the shape ``mcp.TurnMcp`` serves, for a product that has none of its own.

A tool is a name, a sentence saying when to use it, a JSON schema for its arguments, and an async ``run(ctx, args)`` that
returns a ``ToolResult``. A refusal is TEXT, not an exception: a bad argument, an unknown tool or a tool that raised all come
back as ``ToolResult(ok=False, message=...)`` the model can act on, so one broken tool never ends a conversation.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

log = logging.getLogger("claude_tab.tools")


@dataclass
class ToolResult:
    ok: bool
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    observations: list[Any] = field(default_factory=list)
    proposal: dict[str, Any] | None = None

    def for_model(self) -> dict[str, Any]:
        d: dict[str, Any] = {"ok": self.ok, "message": self.message}
        if self.data:
            d["data"] = self.data
        if self.proposal:
            d["needs_the_customer"] = self.proposal
        return d


@dataclass(frozen=True)
class Tool:
    name: str
    summary: str
    input_schema: dict[str, Any]
    run: Callable[[Any, dict[str, Any]], Awaitable[ToolResult]]
    writes: bool = False


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def check_args(schema: dict[str, Any], args: Any) -> str:
    """Required keys present, known keys of the right JSON type. '' when fine, else what is wrong in plain words."""
    if not isinstance(args, dict):
        return "The arguments must be an object."
    props = schema.get("properties") or {}
    for k in schema.get("required") or []:
        if k not in args:
            return f"{k} is required."
    for k, v in args.items():
        spec = props.get(k)
        if spec is None:
            if schema.get("additionalProperties") is False:
                return f"There is no argument called {k}."
            continue
        want = spec.get("type")
        kinds = want if isinstance(want, list) else [want]
        if want and v is None and "null" in kinds:
            continue
        py = tuple(t for w in kinds if w in _TYPES for t in (_TYPES[w] if isinstance(_TYPES[w], tuple) else (_TYPES[w],)))
        if py and (not isinstance(v, py) or (isinstance(v, bool) and bool not in py)):
            return f"{k} must be {' or '.join(str(x) for x in kinds)}."
        if "enum" in spec and v not in spec["enum"]:
            return f"{k} must be one of: {', '.join(map(str, spec['enum']))}."
    return ""


class Registry:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools: dict[str, Tool] = {}
        for t in tools:
            if t.name in self._tools:
                raise ValueError(f"Two tools are called {t.name!r}.")
            self._tools[t.name] = t

    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [{"name": t.name, "use_when": t.summary, "arguments": t.input_schema, "changes_the_printer": False,
                 "writes": t.writes} for _, t in sorted(self._tools.items())]

    async def call(self, name: Any, args: Any, ctx: Any) -> ToolResult:
        if not isinstance(name, str) or name not in self._tools:
            return ToolResult(False, f"There is no tool called {str(name)[:60]!r}. The tools are: {', '.join(self.names())}.")
        tool = self._tools[name]
        bad = check_args(tool.input_schema, args)
        if bad:
            return ToolResult(False, bad)
        try:
            res = await tool.run(ctx, args)
        except Exception as e:                   # noqa: BLE001 - one broken tool must never end the conversation
            log.warning("tool %s failed: %s", name, type(e).__name__)
            return ToolResult(False, f"The tool {name} failed unexpectedly ({type(e).__name__}): {str(e)[:200]}")
        if not isinstance(res, ToolResult):
            return ToolResult(False, f"The tool {name} returned something other than a result.")
        return res
