"""Ask why: a failed print, a refused check, a slice result, a setting. Answered from what the hub RECORDED.

THE ORDER IS THE SAFETY. The route first resolves the subject to FACTS (the print ledger row, the design's check results,
the slice's plan card, the slicer's own description of a setting). Only then is the model asked, and it is told to use
only those facts and to name the one each statement rests on. The facts are returned alongside the answer, so the
customer can see what it was based on and check it.

NO FACTS, NO MODEL CALL. If nothing is recorded about the subject, ``answer_why`` returns a plain "I have nothing
recorded" and never reaches the provider: a model asked to explain a failure it knows nothing about will produce
general knowledge dressed up as specific advice, which is the failure this exists to prevent.

ONE NARROW EXCEPTION, decided: "what does this SETTING do". The grounding rule exists to stop the AI inventing facts
about THIS customer's printer and prints. "What does ``layer_height`` do" is not about the customer; it is about
OrcaSlicer, a widely documented tool, and the model can answer it. The hub ships no explanation text (Orca's wording is
AGPL and writing 858 sentences is not on offer), so for ``subject.kind == "setting"`` AND a question of that shape, the
model may describe the setting from its own knowledge. Every other subject (print, check, slice) and every other question
about a setting (why is MINE this, what should I set) keeps the recorded-facts-or-nothing rule untouched. The two halves
must not blur: the general half says nothing about the customer's setup, and the "on your setup" half comes only from
recorded facts. The model may say it does not know what a setting is, and is told to rather than guess.

HONEST LIMIT. Prose cannot be proven grounded. The prompt forbids going beyond the facts and the facts are shown, but a
model can still over-read them. That is why this operation changes nothing: it can only be wrong in words.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..llm import Context, explain

MAX_QUESTION = 500
MAX_FACT_CHARS = 6000
MAX_SOURCE_FACT_CHARS = 24000          # a question about the printer's own macros carries macro bodies, which are the facts
NOTHING = ("I have nothing recorded about that, so anything I said would be a guess. "
           "Ask again about a print, a design check, a slice result or a setting I can look up.")

_ATTEMPT_KEYS = ("started_at", "brand", "model", "variant", "firmware_version", "nozzle_diameter", "nozzle_type",
                 "outcome", "failure_class", "failed_at_layer", "usable_objects", "attempted_objects",
                 "interventions", "materials")


@dataclass
class Facts:
    subject: str
    title: str
    items: list[dict[str, Any]] = field(default_factory=list)       # [{"label": plain words, "value": any JSON}]
    reveal: bool = False             # the customer asked to include secrets: the second filter pass is skipped
    source_read: bool = False        # the printer's own macros are among the facts: the answer must cite them (see SOURCE_RULES)

    def add(self, label: str, value: Any) -> None:
        if value not in (None, "", [], {}):
            self.items.append({"label": label, "value": value})

    def to_dict(self) -> dict[str, Any]:
        return {"subject": self.subject, "title": self.title, "facts": self.items}


@dataclass
class WhyAnswer:
    answered: bool
    text: str
    based_on: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"answered": self.answered, "answer": self.text, "based_on": self.based_on, "facts": self.facts}


# ------------------------------------------------------------------------------------------------ gatherers
def facts_from_attempt(a: dict[str, Any], settings: dict[str, Any] | None = None,
                       interesting: set[str] | None = None) -> Facts:
    f = Facts("print", "A print attempt")
    for k in _ATTEMPT_KEYS:
        f.add(k.replace("_", " "), a.get(k))
    if a.get("outcome") is None:
        f.add("outcome", "not recorded (the print may still be running, or nobody said how it went)")
    cmds = a.get("commands") or []
    if cmds:
        f.add("commands sent during the print", [{"action": c.get("action"), "result": c.get("result"),
                                                 "state before": c.get("state_before")} for c in cmds[-15:]])
    if settings:
        keep = {k: v for k, v in settings.items() if not interesting or k in interesting}
        f.add("slicer settings used", dict(list(keep.items())[:60]))
    return f


def facts_from_checks(view: dict[str, Any]) -> Facts:
    f = Facts("check", f"Printability checks for {view.get('name') or 'a design'}")
    f.add("summary", view.get("summary"))
    f.add("size in mm", view.get("dimensions_mm"))
    f.add("checks", [{"check": c.get("check"), "result": c.get("status"), "said": c.get("sentence")}
                     for c in view.get("checks") or []])
    f.add("how it was made", view.get("intent"))
    ai = view.get("ai")
    if ai:
        f.add("what the AI chose", ai.get("changes"))
    return f


def facts_from_plan(job: dict[str, Any], plan: dict[str, Any] | None) -> Facts:
    f = Facts("slice", "A slice result")
    f.add("state", job.get("state"))
    f.add("message", (job.get("progress") or {}).get("message"))
    f.add("warnings", job.get("warnings"))
    f.add("what was asked", {k: v for k, v in (job.get("request") or {}).items() if k in ("overrides", "locks")})
    if plan:
        f.add("summary", plan.get("summary"))
        f.add("settings that changed", [{"setting": c.get("label"), "was": c.get("old"), "now": c.get("new"),
                                         "why": c.get("why")} for c in plan.get("changes") or []])
        f.add("asked for but had no effect", plan.get("not_applied"))
        f.add("locked setting changed", plan.get("lock_violations"))
        f.add("time, filament and layers, before and after", plan.get("deltas"))
        f.add("risks found in the toolpaths", plan.get("risks"))
    res = job.get("result") or {}
    if isinstance(res, dict) and res.get("error"):
        f.add("slicer error", res["error"])
    return f


def facts_from_setting(d: Any, current: Any = None) -> Facts:
    f = Facts("setting", d.label or d.key)
    f.add("name in the slicer", d.key)
    f.add("label", d.label)
    f.add("what the slicer says it does", d.tooltip)
    f.add("category", d.category)
    f.add("unit", d.sidetext)
    if d.min is not None or d.max is not None:
        f.add("allowed range", {"min": d.min, "max": d.max})
    if d.enum_values:
        f.add("choices", dict(zip(d.enum_values, d.enum_labels or d.enum_values)))
    f.add("current value", current)
    return f


def add_printer_source(f: Facts, *, printer: dict[str, Any] | None, macros: list[dict[str, Any]],
                       selected: list[dict[str, Any]], notes: list[str], unreadable: str | None,
                       hidden: str | None = None, vendor_repos: list[dict[str, Any]] | None = None,
                       vendor_files: list[dict[str, Any]] | None = None, reveal: bool = False) -> Facts:
    """The printer's own macros as facts. ``macros`` are already redacted (printer_source.macros_from_settings).

    The list "macros read" names EXACTLY the macros whose bodies follow, so a statement about a macro can be checked
    against it; a selected macro that did not fit is named in "macros selected but not sent". When the macros could not be
    read, that is itself a fact, so the model says so instead of reasoning from how Klipper usually behaves."""
    from .. import printer_source as ps
    f.source_read = True
    f.reveal = reveal
    p = printer or {}
    f.add("printer", {k: p.get(k) for k in ("name", "brand", "model") if p.get(k)})
    if hidden:
        f.add("values hidden from you (named, never shown)", hidden)
    if unreadable:
        f.add("the printer's macros could NOT be read", unreadable)
    by = {m["name"]: m for m in macros}
    sent: list[dict[str, Any]] = []
    left: list[str] = []
    used = 0
    for sel in selected:
        m = by.get(sel["name"])
        if m is None:
            continue
        body = ps.shorten(m["gcode"])
        cost = len(body) + sum(len(str(v)) for v in m["variables"].values()) + 200
        if used + cost > MAX_SOURCE_FACT_CHARS - 4000:
            left.append(m["name"])
            continue
        used += cost
        sent.append({"name": m["name"], "why": sel["why"], "m": m, "body": body})
    if sent:
        f.add("macros read from the printer (these are the ONLY macros you may describe)",
              [{"name": x["name"], "picked because": x["why"]} for x in sent])
        for x in sent:
            f.add(f"macro {x['name']}", {"description": x["m"]["description"], "replaces the built-in": x["m"]["renamed_from"],
                                         "variables and their values": x["m"]["variables"], "G-code": x["body"]})
    if left:
        f.add("macros selected but not sent (too long for this answer)", left)
    f.add("notes", notes)
    for vf in vendor_files or []:
        f.add(f"vendor source {vf['repository']}@{vf['revision'][:7]} {vf['path']}",
              {"repository": vf["repository"], "revision": vf["revision"], "file": vf["path"], "licence": vf["license"],
               "link": vf["url"], "text": ps.shorten(vf["text"])})
    if vendor_repos:
        f.add("firmware source available to download (NOT read unless listed above as 'vendor source')",
              [{"repository": r["name"], "about": r["what"]} for r in vendor_repos])
    else:
        f.add("firmware source", "NOT read, and no open-source firmware is known for this printer.")
    f.add("firmware source rule", "Only the macros stored on the printer, and any 'vendor source' file listed above, were read. "
                                  "Klipper's own code was not read unless it is listed.")
    return f


# ------------------------------------------------------------------------------------------------ the answer
SOURCE_RULES = (" The facts include macros read from the customer's own printer. CITE each one by its exact name, for example "
                "'your RESUME macro calls _TOOLHEAD_PARK_PAUSE_CANCEL'. Describe only macros listed as read, and only what "
                "their G-code says. If a macro calls something that was not read (a built-in Klipper command, or a macro that "
                "was not sent), say it was not read and do not describe what it does from how Klipper usually behaves. If the "
                "macros could not be read, say that and stop. If a full answer needs Klipper's own code or the maker's "
                "firmware (Snapmaker's u1-klipper, Sovol's Klipper fork), say so and name the file or function you would want "
                "to look at; do not guess at it and do not claim you read it. When you would need a file from a repository listed as "
                "available to download, say which repository and which file path you would want, and that the customer can allow "
                "you to download it; nothing is downloaded until they do. Keep the two sources apart in your answer: say 'your "
                "printer's macro NAME' for a macro, and 'file PATH in REPOSITORY at revision REV' for vendor source, using the "
                "exact repository, path and revision given. If values were hidden, say which options by name, and that the "
                "customer can ask to include them. A downloadable repository is a PUBLISHED fork and may not be the revision or even the "
                "fork this customer's printer runs (this is not verified for Sovol's); say so when you rely on it.")

GENERAL_SOURCE = "general knowledge of OrcaSlicer"
IDK = "I do not know what this one does."

# "What does this setting do?" in its plain forms, as an ALLOWLIST. The first version excluded words that sound like the
# customer's own setup (my, should, this printer...), and a named printer, a named material or a bare number slipped
# straight through ("what does this do for the A1", "when it is 0.2"). So now the question must be SHORT and, once the
# shape words, the pointers to the setting ("this", "it", "the setting") and the setting's own key and label are taken
# out, nothing may be left. A word we do not recognise is a reason to stay strict, never to go general.
_SHAPE = {"what", "whats", "what's", "explain", "mean", "means", "meaning", "how"}
_FILLER = {"does", "do", "is", "are", "this", "that", "it", "its", "the", "setting", "settings", "option", "for", "of",
           "work", "works", "a", "an", "please"}
MAX_GENERAL_WORDS = 10


def asks_what_it_does(question: str, key: str | None = None, label: str | None = None) -> bool:
    """True only for a short question about what a setting IS or DOES that mentions nothing but the setting itself."""
    words = re.findall(r"[a-z0-9_.']+", (question or "").lower())
    if not words or len(words) > MAX_GENERAL_WORDS or not any(w in _SHAPE for w in words):
        return False
    own: set[str] = set()
    for name in (key, label):
        if name:
            n = name.lower()
            own.add(n)
            own.update(re.findall(r"[a-z0-9']+", n))
    return all(w in _SHAPE or w in _FILLER or w in own for w in words)


def _setting_key(facts: Facts) -> str | None:
    for i in facts.items:
        if i.get("label") == "name in the slicer" and isinstance(i.get("value"), str):
            return i["value"]
    return None


def _setting_label(facts: Facts) -> str | None:
    for i in facts.items:
        if i.get("label") == "label" and isinstance(i.get("value"), str):
            return i["value"]
    return None


def _general_prompt(key: str, question: str) -> str:
    return ("The customer is asking what an OrcaSlicer setting does. The setting's name in the slicer is " + key + ". "
            "Answer in two short parts, each beginning with its heading on its own line.\n"
            "In general: what this setting does in OrcaSlicer, from your own knowledge of OrcaSlicer. This part is about "
            "the setting itself and NEVER about this customer: do not mention their printer, filament, model, slice or "
            "current value in it, and do not state any number from their setup in it. If you do not know what this "
            "setting does, or its name is an abbreviation you cannot expand with confidence, write exactly '" + IDK + "' "
            "in this part and nothing else there. Do not guess and do not write a plausible sentence.\n"
            "On your setup: use ONLY the facts in risk_findings (its current value, allowed range, choices, category). "
            "Name the fact each statement rests on. If the facts hold none of these, say 'Nothing is recorded about "
            "your setup for this setting.' Do not claim anything about their printer that the facts do not state. "
            "Do not propose changes unless asked. Plain, short sentences. The customer asked: " + question.strip()[:MAX_QUESTION])


def _bounded(facts: Facts) -> dict[str, Any]:
    d = facts.to_dict()
    limit = MAX_SOURCE_FACT_CHARS if facts.source_read else MAX_FACT_CHARS
    while len(json.dumps(d, default=str)) > limit and len(d["facts"]) > 1:
        d["facts"] = d["facts"][:-1]                         # drop from the end: the first facts are the headline ones
    return d


def _scrub(v: Any) -> Any:
    """A SECOND pass of the secret filter over every string a printer-source fact carries, at the last moment before the
    model sees it. The first pass already ran where the text was read; this one exists so that a future gatherer that forgot
    it still cannot put a password in a prompt. It is idempotent: clean text comes back unchanged."""
    from ..redact import redact_gcode
    if isinstance(v, str):
        return redact_gcode(v).text
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    return v


NOT_CHECKED = ("I could not check the printer's configuration for passwords, so I did not use it. Nothing was sent to the AI.")


async def answer_why(provider: Any, question: str, facts: Facts) -> WhyAnswer:
    if not isinstance(question, str) or not question.strip():
        return WhyAnswer(False, "Say what you want to know.")
    if not facts.items:
        return WhyAnswer(False, NOTHING)
    shown = _bounded(facts)
    if facts.source_read and not facts.reveal:
        from ..redact import RedactionError
        try:
            # The maker's published source holds no customer secrets and is full of words like `token`: it is not scrubbed.
            shown = {**shown, "facts": [i if str(i["label"]).startswith("vendor source") else _scrub(i)
                                         for i in shown["facts"]]}
        except RedactionError:
            return WhyAnswer(False, NOT_CHECKED)
    if facts.subject == "printer" and facts.source_read and not any(
            str(i["label"]).startswith("macros read") for i in shown["facts"]):
        # Asked about a printer whose macros could not be read: say so, in the hub's own words. A model given nothing to
        # read would answer from how Klipper usually behaves, which is the failure this exists to prevent.
        why_not = next((i["value"] for i in shown["facts"] if str(i["label"]).startswith("the printer's macros could NOT")),
                       "no macros were found")
        return WhyAnswer(False, f"I could not read this printer's macros, so I cannot say what it did. {why_not}", facts=shown)
    ctx = Context(risk_findings=[{"kind": "hub_facts", **shown}])
    key = _setting_key(facts) if facts.subject == "setting" else None
    general = key is not None and asks_what_it_does(question, key, _setting_label(facts))
    if general:
        q = _general_prompt(key, question)
    else:                                                  # the rule for every other subject and question, unchanged
        q = ("Answer the customer's question using ONLY the facts in risk_findings. Name the specific fact each "
             "statement rests on. If the facts do not explain it, say exactly what is not recorded instead of guessing. "
             "Do not add general 3D-printing advice that the facts do not support, and do not propose changes unless "
             "asked. Keep it to a few short plain sentences." + (SOURCE_RULES if facts.source_read else "")
             + " The customer asked: " + question.strip()[:MAX_QUESTION])
    text = await explain(ctx, q, provider=provider)
    if not text:
        return WhyAnswer(False, "The AI gave no answer, so here is only what is recorded.", facts=shown)
    based = [i["label"] for i in shown["facts"]]
    return WhyAnswer(True, text, based_on=([GENERAL_SOURCE] + based) if general else based, facts=shown)
