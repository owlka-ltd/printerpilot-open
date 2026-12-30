"""A deterministic stand-in for the AI, so chat and AI search work in the made-up workshop with no model at all.

It is a real `printerpilot_hub.llm.providers.base.Provider` (the same interface the hub's own `ScriptedProvider` uses), and the
workshop hub's `LLMStore` hands it out for every request. It answers by the SCHEMA it is asked for:

  chat step (chat/runner.py STEP_SCHEMA)   -> an answer that names the workshop's printers and what was asked;
  AI search plan / judge / refine / conclude (ask/agentic.py) -> keyword queries from the request, every listing that shares a
                                            word with the request judged good, and a short overview;
  design from words (ask/generate.py)       -> a small build123d script (a hook-ish bracket) the hub's real CAD kernel builds
                                            and checks; "nothing" in the request answers with no script, so the refusal shows;
  several to choose from (ask/variants.py)  -> three genuinely different small parts (a block, a cylinder, a tray);
  anything else                             -> an object built from the schema (strings get a short sentence).

Every call is appended to `$OUT/llm_calls.jsonl` (kind, schema keys, the first 300 characters of the request) so a test can
prove the reply came from here and not a real model.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any

from printerpilot_hub.llm.capabilities import ModelCapabilities
from printerpilot_hub.llm.providers.base import Provider

STOP = {"a", "an", "the", "for", "my", "me", "i", "want", "with", "and", "of", "to", "please", "some", "that", "is", "in", "on",
        "can", "you", "find", "print", "printable", "3d", "model", "something", "like", "cool", "would", "it"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2]


DESIGN_SCRIPT = """from build123d import *
with BuildPart() as p:
    Box(30, 20, 10)
    Cylinder(3, 10, mode=Mode.SUBTRACT)
result = p.part
"""


class WorkshopProvider(Provider):
    kind = "fake"
    scripted = True
    needs_key = False

    def __init__(self, **_ignored: Any):
        super().__init__(provider_id="workshop", base_url="http://127.0.0.1:9", model="made-up-model", key=None,
                         capabilities=ModelCapabilities(True, True, True, 8000, 0.0, 0.0, True, "fake", "made-up-model"))
        self.log_path = os.environ.get("PP_WORKSHOP_LLM_LOG")

    def _log(self, kind: str, user: str, schema: dict | None) -> None:
        if not self.log_path:
            return
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "kind": kind, "schema": sorted((schema or {}).get("properties", {}))
                                , "user": str(user)[:300]}) + "\n")

    async def complete(self, system, user, *, max_tokens=1024):
        self._log("complete", user, None)
        why = self._slice_why(user)
        if why:
            return why
        if "title" in str(system).lower():
            return "Workshop chat"
        return "This is the made-up workshop's stand-in AI. Everything here is invented; no real model was asked."

    async def describe_image(self, image, prompt, *, system="", max_tokens=1024):
        self._log("describe_image", prompt, None)
        return json.dumps({"description": "A made-up camera picture of a print on the bed. It looks fine."})

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        self._log("complete_json", user, schema)
        if "slowly" in str(user).lower():
            # A request containing "slowly" takes 20 s, in small steps, so a test can press Cancel mid-search (and the hub's
            # own cancellation reaches this sleep at once).
            for _ in range(40):
                await asyncio.sleep(0.5)
        props = set((schema or {}).get("properties", {}))
        try:
            u = json.loads(user)
        except (TypeError, ValueError):
            u = {}
        if not isinstance(u, dict):
            u = {}
        # A SLOW ANSWER, asked for in words: "take your time" anywhere in the request makes this one call wait
        # PP_WORKSHOP_LLM_SLOW_S seconds (default 45) before it answers, as a real model working on a long job does. Only the
        # first step of a chat turn waits. Used to prove the apps never give up on a long request (user.chat.no-short-timeout).
        convo = u.get("conversation") if isinstance(u, dict) and isinstance(u.get("conversation"), list) else None
        said = (next((str(m.get("text") or "") for m in reversed(convo)
                      if isinstance(m, dict) and m.get("role") in ("customer", "user")), "") if convo is not None else user)
        if "take your time" in said.lower() and not self._tool_ran_since_ask(u):
            await asyncio.sleep(float(os.environ.get("PP_WORKSHOP_LLM_SLOW_S", "45")))
        if {"tool_calls", "answer"} <= props:
            return self._chat_step(u)
        if props == {"queries"} or (props == {"queries", "why"} and "results" not in u):
            req = str(u.get("request") or "")
            ws = _words(req) or ["dragon"]
            if "why" in props:
                return {"queries": [], "why": "The first searches found enough."}
            qs = [" ".join(ws[:3]), " ".join(ws[:1] + ["articulated"]), ws[0]]
            return {"queries": list(dict.fromkeys(q for q in qs if q))[:4]}
        if "good" in props:
            want = set(_words(str(u.get("request") or "")))
            good = []
            for r in u.get("results") or []:
                title = str(r.get("title") or "")
                if want & set(_words(title)) or not want:
                    good.append({"id": str(r.get("id")), "score": 5 if len(want & set(_words(title))) > 1 else 4,
                                 "reason": f"{title} matches what you asked for (made-up workshop judge)."})
            return {"good": good}
        if {"edits", "rationale", "confidence", "refused"} <= props:
            # "Ask for a change" on a slice (llm/seam.py PROPOSE_SCHEMA): one plain, allowed edit.
            if "end script" in str(u.get("goal", "")).lower():
                # A printer script: the hub HOLDS this for the customer's yes (ask/reach.py gate "printer_commands").
                return {"edits": [{"key": "machine_end_gcode", "value": "M117 sweep done", "why": "Shows a message at the end (made-up workshop)."}],
                        "rationale": "A message at the end.", "confidence": 0.9, "refused": None}
            return {"edits": [{"key": "wall_loops", "value": 4, "why": "More walls make the part stronger (made-up workshop)."}],
                    "rationale": "Stronger means more walls.", "confidence": 0.9, "refused": None}
        if {"questions", "approaches"} <= props:
            # "Design options" (ask/variants.py): three real alternatives that differ in form and piece count.
            return {"questions": [], "approaches": [
                {"title": "Box with a hole", "approach": "One solid block with a round hole through it.", "pieces": 1,
                 "script": DESIGN_SCRIPT},
                {"title": "Tall peg", "approach": "A slim upright peg that stands on its flat end.", "pieces": 1,
                 "script": "from build123d import *\nresult = Cylinder(8, 50)\n"},
                {"title": "Pair of blocks", "approach": "Two separate low blocks side by side.", "pieces": 2,
                 "script": "from build123d import *\nresult = [Pos(-15, 0, 0) * Box(20, 20, 8), Pos(15, 0, 0) * Box(20, 20, 8)]\n"}]}
        if {"picks", "overview"} <= props and "nothing_good" not in props and "candidates" in u:
            # AI search stage two, "More like this": the first few candidates the hub found near the chosen model.
            cands = u.get("candidates") or []
            return {"overview": f"Found {min(len(cands), 3)} close to it (made-up workshop).",
                    "picks": [{"id": str(c.get("id")), "reason": "Close to the one you chose (made-up workshop)."}
                              for c in cands[:3]]}
        if {"title", "summary", "pieces", "script", "questions"} <= props and "nothing" not in str(user).lower():
            # ("nothing" in the request is left to the stand-in below, which answers with no script, so the refusal shows.)
            # "Describe a design" (ask/generate.py RESPONSE_SCHEMA): a small REAL build123d script, which the hub runs through
            # its CAD kernel, so a design ask builds for real. A box with a round hole through it, flat on the bed.
            return {"title": "Box with a hole", "summary": "A small box with a round hole through the middle.", "pieces": 1,
                    "script": DESIGN_SCRIPT, "questions": []}
        if {"picks", "overview", "nothing_good"} <= props:
            finds = u.get("finds") or []
            return {"overview": f"Found {len(finds)} made-up models that fit. The first one is the closest match.",
                    "nothing_good": not finds,
                    "picks": [{"id": str(f.get("id")), "reason": "A good match (made-up workshop)."} for f in finds[:6]]}
        if {"edits", "rationale", "refused"} <= props:
            return _slice_edits(schema, u)
        # The index-based AI search the Mac uses (ask/shortlist.py): search terms, then a spread, then "more like this".
        if props == {"terms"}:
            return {"terms": list(dict.fromkeys(_words(str(u.get("request") or ""))))[:4] or ["dragon"]}
        if "picks" in props and "candidates" in u:
            cands = [c for c in u.get("candidates") or [] if isinstance(c, dict)]
            if "chosen" in u:
                chosen = str((u.get("chosen") or {}).get("id"))
                cands = [c for c in cands if str(c.get("id")) != chosen]
            want = set(_words(str(u.get("description") or "")))
            near = [c for c in cands if want & set(_words(str(c.get("title") or "")))] or cands
            picks = [{"id": str(c.get("id")), "reason": "A good match (made-up workshop).", "direction": "closest"}
                     for c in near[:4]]
            return {"overview": f"{len(picks)} made-up models picked by the workshop's stand-in AI.", "question": "",
                    "picks": picks}
        if {"script", "pieces", "title", "questions"} <= props:
            return _design(str(user))
        if "approaches" in props:
            return _approaches(str(user))
        return _fill(schema or {"type": "object"})

    @staticmethod
    def _tool_ran_since_ask(u: dict[str, Any]) -> bool:
        convo = u.get("conversation") if isinstance(u.get("conversation"), list) else []
        for m in reversed(convo):
            if not isinstance(m, dict):
                continue
            if m.get("role") == "tool":
                return True
            if m.get("role") in ("customer", "user"):
                return False
        return False

    def _chat_step(self, u: dict[str, Any]) -> dict[str, Any]:
        """One step of the hub's chat loop. "stop the dragon" asks for the SV08 Max's print to be stopped, the way a real
        model does: `printer_command stop`, which the hub never sends and turns into a proposal (Do it / Not now); after
        the tool has run, the answer says so. Everything else is answered at once."""
        convo = u.get("conversation") if isinstance(u.get("conversation"), list) else []
        asked = next((str(m.get("text") or "") for m in reversed(convo)
                      if isinstance(m, dict) and m.get("role") in ("customer", "user")), "")
        if "stop the dragon" in asked.lower() and not self._tool_ran_since_ask(u):
            return {"note": "Asking to stop the SV08 Max.", "answer": None, "question": None,
                    "tool_calls": [{"tool": "printer_command",
                                    "args": {"printer_id": "sv08-max", "action": "stop", "args": {}}}]}
        if "stop the dragon" in asked.lower():
            return {"note": "", "tool_calls": [], "question": None, "answer": {"findings": [], "text": (
                "Stopping the dragon cannot be undone, so I have not sent it. If you want it stopped, press Do it on the "
                "card below. (This is the made-up workshop's stand-in AI, not a real model.)")}}
        return {"note": "", "tool_calls": [], "question": None, "answer": {"text": self._chat_answer(u), "findings": []}}

    @staticmethod
    def _slice_why(user: Any) -> str | None:
        """"Ask why" about a slice result (ask/why.py): a sentence that NAMES the cause and the setting that fixes it, taken from the
        recorded "settings that changed" fact, so the workshop proves the answer is built from what the hub recorded."""
        try:
            u = json.loads(user)
        except (TypeError, ValueError):
            return None

        def walk(x: Any):
            if isinstance(x, dict):
                if x.get("label") == "settings that changed":
                    yield x.get("value")
                for v in x.values():
                    yield from walk(v)
            elif isinstance(x, list):
                for v in x:
                    yield from walk(v)
        for v in walk(u):
            if isinstance(v, list) and v and isinstance(v[0], dict) and v[0].get("setting"):
                c = v[0]
                return (f"The cause: {c['setting']} was changed from {c.get('was')} to {c.get('now')} for this printer. "
                        f"The setting that fixes it: {c['setting']}. Change it back there if you want the old result. "
                        "(made-up workshop AI)")
        return None

    @staticmethod
    def _chat_answer(u: dict[str, Any]) -> str:
        convo = u.get("conversation") or []
        asked = ""
        for m in reversed(convo if isinstance(convo, list) else []):
            if isinstance(m, dict) and m.get("role") in ("customer", "user"):
                asked = str(m.get("text") or m.get("content") or "")
                break
        if not asked and isinstance(convo, str):
            asked = convo[-300:]
        low = asked.lower()
        if "dragon" in low:
            body = "The SV08 Max is printing the Borealis dragon; it is a bit under half way and looks fine on the camera."
        elif "newt" in low:
            body = ("The spring newt printed on the SV08 Max a week ago and finished well. The four-colour newt is "
                    "printing on the Snapmaker U1 now.")
        elif "filament" in low or "garage" in low:
            body = "The SV08 in the garage has paused because its reel ran out. Load more filament, then press Resume."
        else:
            body = ("Five printers are set up: two are printing, one is paused for filament, one is ready, one needs you "
                    "and one is offline.")
        return f"{body} (This is the made-up workshop's stand-in AI, not a real model.)"


# Design from words. The scripts are real build123d, run by the hub's own sandbox and checked by its own printability checks:
# nothing about the result is faked except who wrote the script.
_HOOK = '''from build123d import *
with BuildPart() as p:
    Box(40, 12, 4)
    with Locations((18, 0, 10)):
        Box(4, 12, 20)
    with Locations((10, 0, 18)):
        Box(12, 12, 4)
result = p.part
'''
_BLOCK = "from build123d import *\nresult = Box(30, 20, 10)\n"
_ROUND = "from build123d import *\nresult = Cylinder(12, 16)\n"
_TRAY = '''from build123d import *
with BuildPart() as p:
    Box(40, 30, 10)
    with Locations((0, 0, 2)):
        Box(36, 26, 10, mode=Mode.SUBTRACT)
result = p.part
'''


def _design(user: str) -> dict[str, Any]:
    if "nothing" in user.lower():
        return {"title": "", "summary": "", "pieces": 1, "script": "",
                "questions": ["What should it be? (the made-up workshop's stand-in AI was asked for nothing)"]}
    return {"title": "Made-up hook", "summary": "A small wall hook from the made-up workshop's stand-in AI.", "pieces": 1,
            "script": _HOOK, "questions": []}


def _approaches(user: str) -> dict[str, Any]:
    return {"questions": [], "approaches": [
        {"title": "Solid block", "approach": "One solid block, the simplest to print.", "pieces": 1, "script": _BLOCK},
        {"title": "Round post", "approach": "A round post, stood upright.", "pieces": 1, "script": _ROUND},
        {"title": "Open tray", "approach": "A shallow tray with thin walls.", "pieces": 1, "script": _TRAY}]}


# Ask the AI to change slicer settings (hub ask/slice.py): a few plain requests answered the way the real model would,
# with a key the schema allows; anything else is declined in words. Values are the stand-in's, not tuned advice.
_SLICE_ASKS = (
    (("stronger", "strong", "sturdier"), "wall_loops", 4, "More walls make the part stronger."),
    (("faster", "quicker", "quick"), "layer_height", 0.28, "Thicker layers print faster."),
    (("less", "cheaper", "lighter"), "sparse_infill_density", "10%", "Less infill uses less filament."),
)


def _allowed_keys(schema: dict[str, Any]) -> set[str] | None:
    try:
        key = schema["properties"]["edits"]["items"]["properties"]["key"]
    except (KeyError, TypeError):
        return None
    return set(key.get("enum") or []) or None


def _slice_edits(schema: dict[str, Any], u: dict[str, Any]) -> dict[str, Any]:
    # The hub's seam (llm/seam.py `propose`) sends {"goal": <instructions ending in his request>, "context": {...,
    # "allowed": {key: spec}}}; an older caller sends {"request": ...}.
    ctx = u.get("context") if isinstance(u.get("context"), dict) else {}
    words = set(_words(" ".join(str(x) for x in (u.get("request"), ctx.get("request"), u.get("goal")) if x)))
    allowed = set(ctx["allowed"]) if isinstance(ctx.get("allowed"), dict) else _allowed_keys(schema)
    for triggers, key, value, why in _SLICE_ASKS:
        if words & set(triggers) and (allowed is None or key in allowed):
            return {"edits": [{"key": key, "value": value, "why": why}], "rationale": why, "confidence": 0.8, "refused": None}
    return {"edits": [], "rationale": "", "confidence": 0.5,
            "refused": "The made-up workshop's assistant only knows stronger, faster and less filament."}


def _fill(schema: dict[str, Any]) -> Any:
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object" or "properties" in schema:
        return {k: _fill(v) for k, v in (schema.get("properties") or {}).items()}
    if t == "array":
        return []
    if t == "string":
        return "Made-up workshop answer."
    if t == "integer":
        return 0
    if t == "number":
        return 0.0
    if t == "boolean":
        return False
    return None
