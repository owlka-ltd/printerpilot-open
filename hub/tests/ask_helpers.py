"""Shared pieces for the ask-for-anything tests: a provider that answers from a script, one answer per call, and a way
to put it behind the real hub. No network, no Claude, no Keychain."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.llm.config import LLMStore
from printerpilot_hub.llm.evals.fake import ScriptedProvider


class SeqProvider(ScriptedProvider):
    """``complete_json`` answers from ``outs`` in order (the last one repeats); ``complete`` answers ``text``.
    ``calls`` records what the hub sent, so a test can assert on the allowed set the model was given."""

    def __init__(self, *outs: dict, text: str = "It stopped at layer 40 because of the recorded reason.",
                 error: Exception | None = None):
        super().__init__(text=text, error=error)
        self.outs = list(outs)

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        self.calls.append(("complete_json", user))
        if self.error:
            raise self.error
        return self.outs.pop(0) if len(self.outs) > 1 else self.outs[0]

    def sent(self, n: int) -> dict[str, Any]:
        return json.loads(self.calls[n][1])


def edits(*items: tuple[str, Any, str], refused: str | None = None, rationale: str = "because",
          confidence: float = 0.9) -> dict:
    return {"edits": [{"key": k, "value": v, "why": w} for k, v, w in items], "rationale": rationale,
            "confidence": confidence, "refused": refused}


def pick(shape: str) -> dict:
    return edits(("shape", shape, "it matches"))


# ------------------------------------------------------------------ the catalogue path is a FALLBACK
# /v1/ask/design asks the GENERATOR first (ask/make.py). A test about the catalogue has to get past the generator, and
# the honest way is to let it fail the way it really fails: a reply with no script in it. These replies cost nothing --
# with no script the sandbox is never started.
NO_SCRIPT = {"title": "No design", "summary": "", "pieces": 1, "script": "", "questions": []}


def catalogue(*outs: dict, attempts: int | None = None, **kw) -> SeqProvider:
    """A provider that cannot design anything, then answers the catalogue's two steps from ``outs``."""
    from printerpilot_hub.ask.make import GEN_ATTEMPTS
    return SeqProvider(*([NO_SCRIPT] * (GEN_ATTEMPTS if attempts is None else attempts)), *outs, **kw)


def generated(script: str, *, title: str = "Generated part", summary: str = "", pieces: int = 1,
              questions: tuple[str, ...] = ()) -> dict:
    """A provider reply for the GENERATOR: the model's script, which the sandbox then really runs."""
    return {"title": title, "summary": summary, "pieces": pieces, "script": script, "questions": list(questions)}


def install(ctx, provider: SeqProvider) -> SeqProvider:
    """Make ``provider`` the hub's default AI, the way a customer's own configuration would."""
    llm = LLMStore(keys=MemoryStore(), provider_factory=lambda **kw: provider)
    llm.put("fake", {"kind": "openai_compatible", "base_url": "http://localhost:1/v1", "model": "m", "default": True})
    ctx.llm = llm
    return provider


# ------------------------------------------------------------------------------------------------ the wire the app reads
WIRE = Path(__file__).resolve().parents[2] / "PrinterPilotTests" / "Fixtures" / "ask-wire"


def shape(v: Any) -> Any:
    """The structure of a JSON value with every value replaced by its type, so ids and timestamps do not matter."""
    if isinstance(v, dict):
        return {k: shape(x) for k, x in sorted(v.items())}
    if isinstance(v, list):
        return [shape(v[0])] if v else []
    return "null" if v is None else type(v).__name__


def _scrub(v: Any) -> Any:
    """No path from the machine that ran the test belongs in a committed fixture."""
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    if isinstance(v, str) and v.startswith(("/private/", "/Users/", "/var/", "/tmp/")):
        return "/hub/" + v.rsplit("/", 1)[-1]
    return v


def wire(name: str, obj: Any) -> None:
    """The phone decodes these exact files in PrinterPilotTests (AskModelsTests), so a hub answer that changes shape fails
    HERE, and a phone decoder that cannot read what the hub sends fails THERE. Run with WRITE_ASK_WIRE=1 to rewrite them.

    WHEN TWO BRANCHES BOTH CHANGED A FIXTURE (adapt-asked.json gained `layout` on one and `needs_confirmation`, `presets` and
    `undo` on the other): resolve the conflict by hand, taking the volatile values (job ids, elapsed seconds) from either side
    and KEEPING EVERY KEY FROM BOTH. Regenerating on top of one side silently drops the other's keys, and the shape check here
    only compares the fixture with itself."""
    path = WIRE / f"{name}.json"
    obj = _scrub(obj)
    if os.environ.get("WRITE_ASK_WIRE") == "1":
        WIRE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")
        return
    assert path.is_file(), f"{path} is missing: run the ask tests with WRITE_ASK_WIRE=1 and commit it"
    assert shape(obj) == shape(json.loads(path.read_text())), (
        f"the hub's {name} answer changed shape: the app's fixture is stale (WRITE_ASK_WIRE=1 rewrites it)")
