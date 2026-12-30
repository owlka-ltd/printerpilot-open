"""Reading a printer's OWN configuration and macros, so the assistant can explain what the printer actually did.

A recovery print on the SV08 Max homed Z in the middle of the print, and the only way to know why was to read the macros and the
firmware for how a resume really happens. That has to be possible from PrinterPilot.

READ-ONLY, ABSOLUTELY. Nothing here writes a config file, uploads one or sends G-code. The callers use GET requests only.

EVERYTHING THAT LEAVES THIS MODULE HAS BEEN THROUGH ``redact``, unless the customer asked to include secrets. Raw printer
text exists only as a local variable between the fetch and the redaction; it is never logged or put in an error. Only a
credential-named option with a value is hidden, the hiding is always reported by option NAME, and `include_secrets` shows it
anyway: see redact.py.

SELECTION. A printer has dozens of macros (62 on an SV08 Max) and a prompt cannot hold them all. ``select_macros`` picks the
ones that bear on the question and ALWAYS returns why each was picked, so the answer can be checked:
  * named in the question (by name, or with the underscores read as spaces);
  * the pause / resume / cancel / recovery family, when the question is about stopping or restarting a print (or nothing else
    was found, so there is something to reason from);
  * anything the print's own commands or G-code called;
  * and, to depth 2, whatever the selected macros themselves call. "RESUME calls _TOOLHEAD_PARK_PAUSE_CANCEL" is the
    sentence the customer needs, and it is only true to say if that macro was read too.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from .redact import REMOVED, RedactionError, describe_hidden, redact_config, redact_gcode, redact_variable

MAX_FILE_BYTES = 256 * 1024
MAX_MACRO_CHARS = 6000                  # per macro in a prompt; the full body is on the route
MAX_SELECTED = 12
CALL_DEPTH = 2

_OK_SUFFIX = (".cfg", ".conf", ".txt")
_OK_INFIX = (".cfg.", ".conf.")         # backups: Macro.cfg.bak-2026-04-07, .moonraker.conf.bkp


def readable_name(path: str) -> tuple[bool, str]:
    """Is this a file we will read, and if not, why not in plain words. JSON, logs and anything else are refused rather
    than guessed at: only the line-based config format can be checked for secrets line by line."""
    low = path.lower()
    if low.endswith(_OK_SUFFIX) or any(i in low for i in _OK_INFIX):
        return True, ""
    return False, "Only printer configuration files (.cfg, .conf) can be read here."


def safe_path(path: Any) -> str:
    """The path to fetch, or ValueError. No absolute paths, no `..`, no control characters: it is a name inside the config
    folder and nothing else."""
    if not isinstance(path, str) or not path.strip() or len(path) > 200:
        raise ValueError("Say which file to read.")
    if path.startswith("/") or "\\" in path or any(ord(c) < 32 for c in path):
        raise ValueError("That is not a file name inside the printer's config folder.")
    if any(seg in ("", ".", "..") for seg in path.split("/")):
        raise ValueError("That is not a file name inside the printer's config folder.")
    return path


def map_config_files(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        p = r.get("path")
        if not isinstance(p, str) or not p:
            continue
        ok, why = readable_name(p)
        out.append({"path": p, "size": int(r.get("size") or 0), "readable": ok, "why_not": why or None})
    return sorted(out, key=lambda r: (not r["readable"], r["path"].lower()))


def redact_file(raw: bytes, reveal: bool = False) -> dict[str, Any]:
    """Raw bytes of a config file -> {"text", "redacted", "hidden", "note"}. Raises ValueError for what is not readable text,
    and RedactionError when the filter itself failed; in both cases nothing from the file may be sent anywhere."""
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("That file is too large to read here.")
    if b"\x00" in raw:
        raise ValueError("That file is not text.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("That file is not plain text.") from None
    r = redact_config(text, reveal=reveal)
    return {"text": r.text, "redacted": r.removed, "hidden": r.hidden, "note": describe_hidden(r.hidden)}


# ------------------------------------------------------------------------------------------------ macros
def macros_from_settings(settings: dict[str, Any], reveal: bool = False) -> dict[str, Any]:
    """Klipper's `configfile.settings` -> every macro with its body, redacted. Names are as Klipper reports them (lower
    case; macro names are case-insensitive). `renamed_from` is the built-in a macro replaces: `resume` with
    `rename_existing: RESUME_BASE` means the macro runs first and calls RESUME_BASE to do Klipper's own resume."""
    macros: list[dict[str, Any]] = []
    hidden: list[dict[str, str]] = []
    for sect, body in settings.items():
        if not isinstance(sect, str) or not sect.startswith("gcode_macro ") or not isinstance(body, dict):
            continue
        name = sect[len("gcode_macro "):].strip()
        where = f"in macro {name}"
        g = redact_gcode(str(body.get("gcode") or ""), where, reveal)
        hidden += g.hidden
        variables: dict[str, str] = {}
        for k, v in body.items():
            if isinstance(k, str) and k.startswith("variable_"):
                val, h = redact_variable(k, v, where, reveal)
                variables[k[len("variable_"):]] = val
                hidden += h
        desc, dh = redact_variable("description", body.get("description") or "", where, reveal)
        hidden += dh
        macros.append({"name": name, "description": desc if body.get("description") else None, "gcode": g.text,
                       "variables": variables,
                       "renamed_from": (str(body["rename_existing"]) if body.get("rename_existing") else None)})
    macros.sort(key=lambda m: m["name"])
    return {"macros": macros, "count": len(macros), "redacted": len(hidden), "hidden": hidden,
            "note": describe_hidden(hidden)}


# ------------------------------------------------------------------------------------------------ selecting
_FAMILY_TRIGGER = re.compile(r"\b(paus\w*|resum\w*|cancel\w*|recover\w*|restart\w*|stop\w*|park\w*|hom(?:e|ed|ing)\w*|"
                             r"interrupt\w*|power ?loss|plr|continu\w*|abort\w*)\b", re.IGNORECASE)
_FAMILY_NAME = re.compile(r"(pause|resume|cancel|recover|restart|park|interrupt|plr|abort)", re.IGNORECASE)
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def _words(text: str) -> set[str]:
    return {w.lower() for w in _IDENT.findall(text or "")}


def called_names(gcode: str, known: set[str]) -> list[str]:
    """Macro names a body (or a print's G-code) calls: a known macro name as the first word of a line, or as a word
    after `{% ... %}`-free text such as `RUN_SHELL_COMMAND`'s argument. First-word is how Klipper calls a macro."""
    out: list[str] = []
    for line in (gcode or "").splitlines():
        s = line.strip()
        if not s or s[0] in "#;{":
            continue
        first = re.split(r"[\s;]", s, maxsplit=1)[0].lower()
        if first in known and first not in out:
            out.append(first)
    return out


def question_points_at_macros(question: str) -> bool:
    """Is this question about stopping, resuming, parking or recovering a print (where macros decide what happened)?"""
    return bool(_FAMILY_TRIGGER.search(question or ""))


def select_macros(macros: list[dict[str, Any]], question: str, *, called: Iterable[str] = (),
                  gcode: str = "", fallback_family: bool = True) -> list[dict[str, Any]]:
    """[{"name", "why": [...]}] in the order they matter, at most MAX_SELECTED. ``called`` is names a print's recorded
    commands used; ``gcode`` is text whose first-word calls count the same way."""
    by = {m["name"].lower(): m for m in macros}
    known = set(by)
    picked: dict[str, list[str]] = {}

    def add(n: str, why: str) -> None:
        if n in by:
            lst = picked.setdefault(n, [])
            if why not in lst:
                lst.append(why)

    q = (question or "")
    qw = _words(q)
    ql = q.lower()
    for n in sorted(known):
        if n in qw or (len(n) > 4 and n.replace("_", " ").strip() in ql) or (len(n) > 4 and n.strip("_") in qw):
            add(n, "named in your question")
    for n in called:
        if str(n).lower() in by:
            add(str(n).lower(), "called during the print")
    for n in called_names(gcode, known):
        add(n, "called by the print's G-code")
    if _FAMILY_TRIGGER.search(q) or (fallback_family and not picked):
        for n in sorted(known):
            if _FAMILY_NAME.search(n):
                add(n, "part of the pause / resume / cancel family")
    # what the picked ones call, to depth CALL_DEPTH
    frontier = list(picked)
    for _ in range(CALL_DEPTH):
        nxt: list[str] = []
        for n in frontier:
            m = by[n]
            targets = called_names(m["gcode"], known)
            for t in targets:
                if t not in picked and t != n:
                    add(t, f"called by {n}")
                    nxt.append(t)
        frontier = nxt
    order = sorted(picked, key=lambda n: (0 if "named in your question" in picked[n] else
                                          1 if any(w.startswith("called during") or w.startswith("called by the") for w in picked[n]) else
                                          2 if any("family" in w for w in picked[n]) else 3, n))
    return [{"name": by[n]["name"], "why": picked[n]} for n in order[:MAX_SELECTED]]


def renamed_notes(macros: list[dict[str, Any]], selected: list[dict[str, Any]]) -> list[str]:
    """For a selected macro that replaces a Klipper built-in, say what the built-in is and that its source was NOT read."""
    names = {s["name"] for s in selected}
    out = []
    for m in macros:
        if m["name"] in names and m.get("renamed_from"):
            out.append(f"{m['name']} replaces the built-in {m['renamed_from']}; the macro runs instead, and calls "
                       f"{m['renamed_from']} only if its body says so. {m['renamed_from']} itself is Klipper's own code "
                       f"and was not read.")
    return out


def shorten(body: str) -> str:
    if len(body) <= MAX_MACRO_CHARS:
        return body
    return body[:MAX_MACRO_CHARS] + "\n[... cut: the rest of this macro was not sent]"


# Re-exported so callers import one module and the redaction can never be skipped by importing the raw helpers.
__all__ = ["RedactionError", "REMOVED", "map_config_files", "macros_from_settings", "redact_file", "safe_path",
           "select_macros", "question_points_at_macros", "renamed_notes", "shorten", "readable_name", "called_names"]
