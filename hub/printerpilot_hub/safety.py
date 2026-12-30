"""Mid-print safety profiles: the allowlist as DATA (safety_profiles.json), checked here.

Rule: while a printer is printing or paused, a command form passes unconfirmed ONLY if it matches an
entry that is in that printer's effective profile (model entries first, then family entries) AND carries a
`verified` note. Everything else, including unverified entries and every unknown printer, needs a
confirm card. This module only answers "is this form pre-approved?"; it never refuses anything itself.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import catalogue
from .models import FAMILIES, slugify

PROFILES_PATH = Path(__file__).with_name("safety_profiles.json")
CONSTRAINT_KEYS = {"equals", "enum", "min", "max", "pattern", "optional"}
MATCH_KEYS = {"cmd", "params", "free_text", "at_least_one_of"}
ENTRY_KEYS = {"action", "match", "verified", "card_always", "note"}


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    return json.loads(PROFILES_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- schema -------------------------
def validate(doc: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    universal = doc.get("universal_actions")
    if not isinstance(universal, dict) or not universal:
        return ["universal_actions missing"]

    def check_entries(where: str, forms: Any) -> None:
        if not isinstance(forms, list):
            errs.append(f"{where}: forms must be a list")
            return
        for i, e in enumerate(forms):
            tag = f"{where}[{i}]"
            if not isinstance(e, dict) or set(e) - ENTRY_KEYS:
                errs.append(f"{tag}: unexpected keys {sorted(set(e) - ENTRY_KEYS) if isinstance(e, dict) else e}")
                continue
            if e.get("action") not in universal:
                errs.append(f"{tag}: action {e.get('action')!r} is not a universal action")
            v = e.get("verified", None)
            if "verified" not in e or not (v is False or (isinstance(v, str) and v.strip())):
                errs.append(f"{tag}: needs `verified`: a note saying what was checked and when, or false")
            if isinstance(v, str) and len(v.strip()) < 20:
                errs.append(f"{tag}: verified note should say what was checked")
            if e.get("card_always") is not None and not isinstance(e["card_always"], bool):
                errs.append(f"{tag}: card_always must be a bool")
            m = e.get("match")
            if not isinstance(m, dict) or set(m) - MATCH_KEYS or not str(m.get("cmd", "")).strip():
                errs.append(f"{tag}: match needs cmd and only {sorted(MATCH_KEYS)}")
                continue
            if "params" not in m and not m.get("free_text"):
                errs.append(f"{tag}: match needs params (use {{}} for none) or free_text")
            for k, c in (m.get("params") or {}).items():
                if k != k.upper():
                    errs.append(f"{tag}: param name {k!r} must be upper case")
                if not isinstance(c, dict) or set(c) - CONSTRAINT_KEYS:
                    errs.append(f"{tag}: bad constraint for {k}")
                    continue
                if "pattern" in c:
                    try:
                        re.compile(c["pattern"])
                    except re.error:
                        errs.append(f"{tag}: bad pattern for {k}")
                if {"min", "max"} & set(c) and not all(isinstance(c[x], (int, float)) for x in ("min", "max") if x in c):
                    errs.append(f"{tag}: min/max must be numbers for {k}")
            for k in m.get("at_least_one_of", []):
                if k not in (m.get("params") or {}):
                    errs.append(f"{tag}: at_least_one_of names unknown param {k}")

    for name, fam in (doc.get("families") or {}).items():
        if name not in FAMILIES:
            errs.append(f"family {name!r} is not a contract family")
        if not str(fam.get("note", "")).strip():
            errs.append(f"family {name}: needs a note")
        check_entries(f"families.{name}", fam.get("forms"))
    for fam in FAMILIES:
        if fam not in (doc.get("families") or {}):
            errs.append(f"family {fam} has no profile entry (even a stub needs `forms: []`)")
    for key, mod in (doc.get("models") or {}).items():
        brand, _, model = key.partition("/")
        if not find_catalogue_model(brand, model):
            errs.append(f"model {key!r} is not in the catalogue")
        check_entries(f"models.{key}", mod.get("forms"))
    return errs


def find_catalogue_model(brand_id: str, model_id: str) -> dict[str, Any] | None:
    for b in catalogue.load()["brands"]:
        if b["id"] == brand_id:
            for m in b["models"]:
                if m["id"] == model_id:
                    return m
    return None


def model_key(identity: dict[str, Any]) -> str | None:
    """`brand_id/model_id` for a printer, resolved through the catalogue (names or ids), else a slug."""
    brand, model = str(identity.get("brand") or ""), str(identity.get("model") or "")
    if not brand or not model:
        return None
    for b in catalogue.load()["brands"]:
        if brand in (b["id"], b["name"]) or slugify(brand) == b["id"]:
            for m in b["models"]:
                if model in (m["id"], m["name"]) or slugify(model) == m["id"]:
                    return f"{b['id']}/{m['id']}"
    return f"{slugify(brand)}/{slugify(model)}"


# ---------------------------------------------------------------- matching -----------------------
def parse_form(form: str) -> tuple[str, dict[str, str]] | None:
    """Split a command form into (COMMAND, {PARAM: value}). None if it is not a single clean line."""
    if ";" in form or "\n" in form.strip() or "\r" in form:
        return None
    words = form.strip().split()
    if not words:
        return None
    params: dict[str, str] = {}
    for tok in words[1:]:
        if "=" in tok:
            k, _, v = tok.partition("=")
            params[k.upper()] = v
        else:
            params[tok[0].upper()] = tok[1:]       # letter params such as M220 S100
    return words[0].upper(), params


def _num(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _same(a: Any, b: Any) -> bool:
    fa, fb = _num(a), _num(b)
    if fa is not None and fb is not None:
        return fa == fb
    return str(a) == str(b)


def _constraint_ok(c: dict[str, Any], v: str) -> bool:
    if "equals" in c and not _same(v, c["equals"]):
        return False
    if "enum" in c and not any(_same(v, x) for x in c["enum"]):
        return False
    if "min" in c or "max" in c:
        n = _num(v)
        if n is None or ("min" in c and n < c["min"]) or ("max" in c and n > c["max"]):
            return False
    if "pattern" in c and not re.fullmatch(c["pattern"], v):
        return False
    return True


def match_form(match: dict[str, Any], form: str) -> bool:
    parsed = parse_form(form)
    if parsed is None:
        return False
    cmd, params = parsed
    if cmd != match["cmd"].upper():
        return False
    if match.get("free_text"):
        return True
    spec = match.get("params", {})
    if set(params) - set(spec):
        return False                                   # a parameter we did not pre-approve
    for k, c in spec.items():
        if k not in params:
            if c.get("optional"):
                continue
            return False
        if not _constraint_ok(c, params[k]):
            return False
    group = match.get("at_least_one_of")
    return not group or bool(set(params) & set(group))


# ---------------------------------------------------------------- decisions ----------------------
@dataclass
class Decision:
    allowed: bool                 # may pass unconfirmed mid-print
    reason: str                   # ok | unknown_printer | not_in_profile | unverified
    card_always: bool = False     # needs a card in EVERY state (e.g. U1 stop via its own macro)
    detail: str = ""


@dataclass
class Profile:
    family: str
    model: str | None
    known: bool
    entries: list[dict[str, Any]] = field(default_factory=list)

    def check(self, action: str | None, forms: list[str]) -> Decision:
        """`action` is the typed universal action ('pause', 'light', ...) or None for raw G-code lines."""
        if not forms:
            return Decision(False, "not_in_profile")
        card_always = False
        worst: Decision | None = None
        for form in forms:
            hit = next((e for e in self.entries
                        if (action is None or e["action"] == action) and match_form(e["match"], form)), None)
            if hit is None:
                worst = worst or Decision(False, "unknown_printer" if not self.known else "not_in_profile",
                                          detail=form)
                continue
            card_always = card_always or bool(hit.get("card_always"))
            if not hit.get("verified"):
                worst = worst or Decision(False, "unverified", detail=hit.get("note", form))
        if worst:
            worst.card_always = card_always
            return worst
        return Decision(True, "ok", card_always)


class Profiles:
    def __init__(self, doc: dict[str, Any] | None = None):
        self.doc = doc if doc is not None else load()

    @property
    def universal(self) -> dict[str, Any]:
        return self.doc["universal_actions"]

    def for_printer(self, identity: dict[str, Any]) -> Profile:
        fam = self.doc["families"].get(identity.get("family", ""))
        key = model_key(identity)
        mod = self.doc.get("models", {}).get(key) if key else None
        if mod is not None:   # a model's entries only apply when the driver family is that model's family
            cat = find_catalogue_model(*key.split("/", 1))
            if not cat or cat["family"] != identity.get("family"):
                mod = None
        entries = list((mod or {}).get("forms", [])) + list((fam or {}).get("forms", []))
        return Profile(identity.get("family", ""), key if mod else None, fam is not None, entries)
