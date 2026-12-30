"""PRINT ON A DIFFERENT PRINTER: the hub's one answer to "where else can this print go?".

So "Print again" stays one tap on the printer it was made for, and this is the SECOND door: a list of the other printers, each saying
whether it can take the model and why not, with the colours it reports loaded, so the choice is made with the facts on screen.
Choosing one opens the model page on that printer ("Optimise for this printer"), which re-slices the MODEL for it, checks the colours
against the heads that printer reports, and starts nothing until he presses Print there. A finished G-code is never sent to a printer
it was not made for: without a model to re-slice, every row says so and none can be chosen.

READ-ONLY. Nothing is sliced, written or sent: the printers' state is the manager's last reading, the model is found in the
hub's own records (`print_files`, then the Library by name), and whether it fits is the adapt engine's `inspect` (geometry
and profiles, no slicer run).

Both apps draw this answer as it is (the redesign's "the hub answers once for both apps").

THREAT MODEL: accidents. A model picked by a loose name match is the risk; the match is the same strict one the iPhone has used
(the model's words, then nothing but printer words, a layer height or a print time).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

MODEL_SUFFIXES = (".3mf", ".stl", ".step", ".stp")
# States in which a printer takes a new print now; printing or paused ones take it into their queue.
NOW_STATES = {"idle", "standby", "complete", "completed", "cancelled", "ready"}
QUEUE_STATES = {"printing", "paused", "busy", "preparing"}

NO_MODEL = ("The hub has only the printed file for this print, which was made for {printer}. A file made for one printer "
            "can damage another, so it can only be printed again there. Open the model in Make to prepare it for another "
            "printer.")
OFFLINE = "Offline, so it can't take a print just now."
NEEDS_YOU = "Needs you first: it reports a problem."
BUSY = "Printing now. It waits in its queue until this printer is free."
PAUSED = "Paused now. It waits in its queue until this printer is free."
FEWER_COLOURS = "Has {have} colour{s} loaded and this model uses {need}: you choose which part prints in which colour."


def _norm(s: str) -> list[str]:
    t = s.lower()
    for ext in (".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl", ".step", ".stp"):
        if t.endswith(ext):
            t = t[: -len(ext)]
            break
    t = t.replace("_", " ").replace("-", " ")
    return [w for w in t.split() if w]


def printer_words(printers: Iterable[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for p in printers:
        for text in (p.get("name"), p.get("brand"), p.get("model")):
            words = _norm(str(text or "").replace("(", " ").replace(")", " "))
            out.update(words)
            out.add("".join(words))
    out.discard("")
    return out


_FILLER = re.compile(r"^(\d+(\.\d+)?mm|\d+h(\d+m)?|\d+m|v\d+(\.\d+)*)$")


def name_matches(file: str, model_name: str, words: set[str]) -> bool:
    """The model's words, then nothing but printer words, a layer height ("0.2mm") or a print time ("6h12m"). "Dragon wing"
    is not "Dragon", and "Dragon" is not "Dragon wing"."""
    a, b = _norm(file), _norm(model_name)
    if not b or len(a) < len(b) or a[: len(b)] != b:
        return False
    return all(w in words or _FILLER.match(w) for w in a[len(b):])


def find_model(file: str, linked: dict[str, Any] | None, library: list[dict[str, Any]],
               printers: list[dict[str, Any]]) -> dict[str, str] | None:
    """The model to re-slice: the one the hub linked to this print, else the one Library model whose name is this print's
    (two equally good matches is no match: never guess). ``library`` rows are ``{"path", "name"}`` of files that exist."""
    if linked and linked.get("path") and str(linked["path"]).lower().endswith(MODEL_SUFFIXES):
        return {"path": str(linked["path"]), "name": _title(str(linked.get("name") or Path(str(linked["path"])).name))}
    words = printer_words(printers)
    hits = [m for m in library if str(m.get("path") or "").lower().endswith(MODEL_SUFFIXES)
            and name_matches(file, str(m.get("name") or Path(str(m["path"])).name), words)]
    if not hits:
        return None
    best = max(len(_norm(str(m.get("name") or ""))) for m in hits)
    top = [m for m in hits if len(_norm(str(m.get("name") or ""))) == best]
    if len(top) != 1:
        return None
    m = top[0]
    return {"path": str(m["path"]), "name": _title(str(m.get("name") or Path(str(m["path"])).name))}


def _title(name: str) -> str:
    stem = re.sub(r"\.(3mf|stl|step|stp)$", "", name, flags=re.I)
    return stem.replace("_", " ").strip()


def _hex(m: dict[str, Any]) -> str | None:
    for k in ("colour_hex", "color_hex", "colour", "color"):
        v = m.get(k)
        if isinstance(v, str) and re.fullmatch(r"#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", v.strip()):
            v = v.strip().lstrip("#")[:6].upper()
            return f"#{v}"
    return None


def colours(p: dict[str, Any], name_of: Any = None) -> list[dict[str, Any]]:
    """What the printer REPORTS loaded, head by head (the report is the truth: printer-safety rules). Empty when offline."""
    if not p.get("online"):
        return []
    out = []
    for n, m in enumerate(x for x in (p.get("materials") or []) if isinstance(x, dict)):
        hx = _hex(m)
        tool = m.get("tool", m.get("slot", n))
        material = str(m.get("type") or "").strip() or None
        cname = name_of(hx) if (name_of and hx) else None
        out.append({"tool": tool if isinstance(tool, int) else n, "hex": hx, "name": cname, "material": material})
    return out


def colours_text(cs: list[dict[str, Any]]) -> str:
    if not cs:
        return "Nothing reported loaded"
    parts = []
    for c in cs:
        what = " ".join(x for x in ((c.get("name") or "").capitalize() or None, c.get("material")) if x)
        parts.append(what or "Unknown colour")
    return ", ".join(parts)


def row(p: dict[str, Any], *, model: dict[str, str] | None, fit: dict[str, Any] | None, need: int | None,
        name_of: Any = None) -> dict[str, Any]:
    state = str(p.get("state") or "").lower()
    cs = colours(p, name_of)
    out: dict[str, Any] = {"id": p["id"], "name": p.get("name") or p["id"], "state": state,
                           "online": bool(p.get("online")), "can": False, "when": None, "why": None, "note": None,
                           "colours": cs, "colours_text": colours_text(cs) if p.get("online") else ""}
    if not p.get("online"):
        out["why"] = OFFLINE
    elif state in ("error", "shutdown", "disconnected"):
        out["why"] = NEEDS_YOU
    elif model is None:
        out["why"] = "No model to prepare for this printer."
    elif fit is not None and fit.get("status") == "cannot":
        out["why"] = str(fit.get("reason") or "It can't print this model as it is.")
    elif state in QUEUE_STATES:
        out.update(can=True, when="queue", note=PAUSED if state == "paused" else BUSY)
    else:
        out.update(can=True, when="now")
    # Only when it REPORTS some colours: a printer that reports none is "nothing reported", not "0 colours".
    if out["can"] and need and need > 1 and 0 < len(cs) < need:
        extra = FEWER_COLOURS.format(have=len(cs), s="" if len(cs) == 1 else "s", need=need)
        out["note"] = f"{out['note']} {extra}" if out["note"] else extra
    return out


def answer(printed_on: str, printers: list[dict[str, Any]], *, model: dict[str, str] | None,
           fits: dict[str, dict[str, Any]] | None, need: int | None, name_of: Any = None) -> dict[str, Any]:
    """The whole answer. ``printers`` are the manager's printer dicts (with ``id``); ``fits`` the adapt engine's inspect
    rows by printer id, or None when it could not be asked (then a printer is not refused for size here: the model page
    checks again before it slices)."""
    on = next((p for p in printers if p.get("id") == printed_on), None)
    on_name = (on or {}).get("name") or printed_on
    rows = [row(p, model=model, fit=(fits or {}).get(p["id"]), need=need, name_of=name_of)
            for p in printers if p.get("id") != printed_on]
    rank = {"now": 0, "queue": 1, None: 2}
    rows.sort(key=lambda r: (rank[r["when"]], 0 if r["online"] else 1))
    return {"printed_on": {"id": printed_on, "name": on_name},
            "model": model,
            "no_model": None if model else NO_MODEL.format(printer=on_name),
            "colours_needed": need,
            "printers": rows,
            "any": any(r["can"] for r in rows)}
