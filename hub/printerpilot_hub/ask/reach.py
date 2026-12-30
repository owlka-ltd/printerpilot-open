"""What the assistant can reach: every setting the settings screen can reach, read from the SAME schema.

WHY THIS FILE EXISTS. Previously, the assistant could change only the 32 settings in ``slicer/intent_map.json``, while
the "All settings" screen reached all 637 print settings of Orca's schema. The assistant then told the customer it
"cannot change a setting outside the allowed list", which was a limit someone had written and not a limit that existed.
Everything you can do in Orca you can do in the app.

THE RULE IS ONE PREDICATE, NOT A COPY OF A LIST. A setting is reachable by the assistant when the schema says it is
``settable`` (upstream's own answer: a slice can carry it), ``editable`` and not ``readonly`` (what the screen reads to
draw a control), and the chosen presets either hold it or the schema knows which preset file it belongs to
(``scope``): the same three questions ``SettingsCatalog.availability`` asks in the app. Nothing here names a setting
to include. A new Orca release is a new schema file, and the assistant follows it with no edit to this module.

THE SCHEMA ALSO GIVES THE TYPE AND THE HARD LIMITS (``min``/``max``, ``enum_values``), so a value is checked against
what Orca itself declares. A value outside it is REFUSED, never clamped.

WHAT THE ASSISTANT STILL CANNOT WRITE, and why it is a property of the VALUE and not a list of settings:
  * a setting whose value is a set of coordinates (a bed outline, an exclusion zone): the seam carries one number, one
    switch, one choice or one piece of text, and a coordinate list is none of those. They stay on the settings screen.

THE SAFETY GATES (``gate``), which are confirmations and not limits. A gated change is shown to the customer and held
until they say yes; it is never refused for being gated. The short list, and why each is on it, is ``GATES`` below.
There is no gate on bed temperature, chamber temperature, speeds, accelerations or machine dimensions, and the reason
is written next to ``GATES`` too, because "why is X not gated" is the question a reviewer will ask.

THREAT MODEL: an assistant that is merely wrong (rewrites a start
script and drops the homing). Not a defence against someone who edits the hub's files.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from ..adapt.ai import _scalar
from ..llm import AllowedSpec
from ..slicer import intent as intent_mod
from ..slicer import plan as plan_mod
from ..slicer.schema import _is_connection_key

# Types whose value is a position or a list of positions. See the module docstring.
_COORDINATE_TYPES = frozenset({"coPoint", "coPoints", "coPointsGroups"})
_BOOL_TYPES = frozenset({"coBool", "coBools"})
_ENUM_TYPES = frozenset({"coEnum", "coEnums"})
_INT_TYPES = frozenset({"coInt", "coInts"})
_PERCENT_TYPES = frozenset({"coPercent", "coPercents"})
_PERCENT_OR_FLOAT_TYPES = frozenset({"coFloatOrPercent", "coFloatsOrPercents"})
_FLOAT_TYPES = frozenset({"coFloat", "coFloats"})
_TEXT_TYPES = frozenset({"coString", "coStrings"})

MAX_TEXT_CHARS = 6000           # one script; longer than this and the customer cannot be shown it in full
MAX_PERCENT = 10000.0           # a sanity ceiling for "N%" where Orca declares none


# ------------------------------------------------------------------------------------------------ the gates
# EVERY GATE IS A CONFIRMATION, AND A CARD NEEDS TWO THINGS TRUE AT ONCE: the step cannot be taken back, and it is plausibly a
# mistake (the card bar). A change here is only a CANDIDATE slice: starting a print stays the user's, through its own
# approval. So the gates are the changes whose harm lands BEFORE that, at slice time or in what the customer is then asked to
# trust, and that no other check sees:
#
#  1. PRINTER COMMANDS: the 16 G-code scripts (any text setting with ``gcode`` in its key). They run on the printer, and
#     nothing the hub checks about SETTINGS sees what a script does. The finished file is scanned for temperatures and Z
#     moves (``limits.check_gcode``), which catches two things a script can do and none of the rest. The card lists the
#     exact lines added and removed.
#  2. COMMANDS ON THE COMPUTER: ``post_process``, a program Orca runs on the Mac when it slices. That one acts the moment
#     the slice runs, before anyone looks at the result.
#
# CUT ON, and why: a NOZZLE TEMPERATURE above the loaded filament's own range was the third gate. It fails the bar. Past the
# printer's heater ceiling the hub already refuses (``limits.py``) and the firmware's own max_temp stops it; between the filament's
# range and that ceiling the harm is a burnt filament or a jammed nozzle, which is undone by changing the filament and cleaning the
# nozzle. That is reversible and is a spoiled print, not damage. Overcarding is worse than undercarding, and a card that cannot
# name a thing that cannot be undone has no business existing. The setting is still VISIBLE (the change list shows 210 to 245 in
# words) and still undoable.
#
# NOT GATED, with the reason (checked against the schema):
#  * Bed, chamber and nozzle temperature: the hub refuses a heater above the printer's ceiling (``limits.py``) and the
#    firmware's max_temp stops it; above that the failure is a spoiled print.
#  * Speeds, accelerations, jerk, flow: too fast is skipped steps and a ruined print, not damage.
#  * Machine dimensions and limits (``printable_area``, ``machine_max_*``, ``nozzle_diameter``): a wrong figure makes a
#    file the machine refuses ("move out of range") rather than a crash, on the printers measured in
#    ``printer_limits.json``. That is the CLASS of failure this was checked against; the claim is NOT verified for every
#    firmware (Bambu's is closed), and it is the first place to look if it proves wrong.
#  * Choosing a different printer, process or filament PRESET: the choices are restricted to the presets Orca lists for
#    that printer's model, so the file is still written for the machine it is going to.
HOST_COMMAND_KEYS = frozenset({"post_process"})


@dataclass(frozen=True)
class Gate:
    kind: str            # printer_commands | host_commands
    reason: str          # plain English, and it says that this is a safety confirmation and not a limit

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "reason": self.reason}


def _as_text(v: Any) -> str:
    return str(v[0] if isinstance(v, (list, tuple)) and v else v if v is not None else "")


class Reach:
    """The assistant's view of the settings schema. Built from the same ``Schema`` the ``/v1/slicer/schema`` route
    serves, so the two cannot disagree about which settings exist."""

    def __init__(self, schema: Any, intent: intent_mod.IntentMap | None = None):
        self.schema = schema
        self.intent = intent
        self._authority = self._settable_authority(schema)

    @staticmethod
    def _settable_authority(schema: Any) -> Any:
        """The schema whose ``settable`` answers can be trusted. A schema written by an older generator (before this
        change) has no ``owner`` on any key, and ``settable`` then reads True for all 858, including the print-host
        address, user and PASSWORD. That is the file on the live hub today, and it outranks the bundled one. The
        assistant must not be offered those, nor have their values sent to a model, so for such a file the bundled
        schema decides which keys are print settings. A key the bundled schema does not know is not offered."""
        keys = getattr(schema, "keys", None)
        if not keys or any(getattr(d, "owner", None) for d in keys.values()):
            return schema
        try:
            from ..slicer.schema import load_schema
            from ..slicer.service import bundled_schema_path
            return load_schema(bundled_schema_path())
        except Exception:               # no usable bundled file: the safe reading is that nothing is a print setting
            return None

    @property
    def ready(self) -> bool:
        return self.schema is not None and bool(getattr(self.schema, "keys", None))

    # -- which settings
    def _def(self, key: str) -> Any:
        return self.schema.keys.get(key) if self.ready else None

    def why_not(self, key: str, *, current: Mapping[str, Any] | None = None) -> str | None:
        """None if the assistant may change ``key``; otherwise one plain sentence saying why not. ``current`` is the
        merged values of the chosen presets: with it, a setting nothing can hold is refused here rather than at the
        slicer (the same last step the screen takes)."""
        d = self._def(key)
        if d is None:
            return f"{key} is not a setting this version of the slicer has."
        label = d.label or key
        auth = self._authority.keys.get(key) if self._authority is not None else None
        if _is_connection_key(key) or auth is None or not auth.settable or not d.settable:
            return f"{label} is not a print setting: OrcaSlicer works it out itself or uses it for something else."
        if d.readonly or not d.editable:
            return f"{label} is a setting OrcaSlicer marks as read-only, so it can be seen and not changed."
        if d.type in _COORDINATE_TYPES:
            return (f"{label} is a set of positions, which the assistant cannot write. "
                    "Change it on the All settings screen.")
        if current is not None and key not in current and d.scope is None:
            return f"This printer's profile has no {label.lower()} setting to change."
        return None

    def reachable_keys(self, current: Mapping[str, Any] | None = None) -> list[str]:
        if not self.ready:
            return []
        return [k for k in self.schema.keys if self.why_not(k, current=current) is None]

    # -- what a value may be
    def spec(self, key: str) -> AllowedSpec | None:
        d = self._def(key)
        if d is None or self.why_not(key) is not None:
            return None
        t = d.type
        if t in _BOOL_TYPES:
            return AllowedSpec("bool")
        if t in _ENUM_TYPES:
            return AllowedSpec("choice", choices=tuple(d.enum_values)) if d.enum_values else None
        if t in _INT_TYPES:
            return AllowedSpec("int", d.min, d.max)
        if t in _PERCENT_TYPES or t in _FLOAT_TYPES:
            return AllowedSpec("number", d.min, d.max)
        if t in _PERCENT_OR_FLOAT_TYPES:
            return AllowedSpec("number_or_percent", d.min, d.max)
        if t in _TEXT_TYPES:
            return AllowedSpec("text", maximum=MAX_TEXT_CHARS)
        return None

    def specs(self, keys: Iterable[str]) -> dict[str, AllowedSpec]:
        out: dict[str, AllowedSpec] = {}
        for k in keys:
            s = self.spec(k)
            if s is not None:
                out[k] = s
        return out

    def check(self, key: str, value: Any, *, clamp: bool = False) -> intent_mod.Verdict:
        """Validate one value against the schema's own type and limits. -> a Verdict whose ``value`` is in Orca's
        string form. The same return type as ``IntentMap.check`` so the callers do not care which they hold."""
        d = self._def(key)
        if d is None:
            return intent_mod.Verdict(False, key, reason=f"{key} is not a setting this version of the slicer has.")
        why = self.why_not(key)
        if why:
            return intent_mod.Verdict(False, key, reason=why)
        label = d.label or key
        raw = value[0] if isinstance(value, (list, tuple)) and len(value) == 1 else value
        t = d.type
        if t in _BOOL_TYPES:
            s = str(raw).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return intent_mod.Verdict(True, key, "1")
            if s in ("0", "false", "no", "off"):
                return intent_mod.Verdict(True, key, "0")
            return intent_mod.Verdict(False, key, reason=f"{label} must be on or off, not {raw!r}.")
        if t in _ENUM_TYPES:
            s = str(raw).strip()
            if d.enum_values and s in d.enum_values:
                return intent_mod.Verdict(True, key, s)
            return intent_mod.Verdict(False, key, reason=f"{s!r} is not a choice for {label}; choose one of "
                                      f"{', '.join(d.enum_values or [])}.")
        if t in _TEXT_TYPES:
            s = raw if isinstance(raw, str) else None
            if s is None:
                return intent_mod.Verdict(False, key, reason=f"{label} takes text, not {raw!r}.")
            s = s.replace("\r\n", "\n")
            if len(s) > MAX_TEXT_CHARS:
                return intent_mod.Verdict(False, key, reason=f"The text for {label} is longer than {MAX_TEXT_CHARS} "
                                          "characters, which is more than can be shown for you to check.")
            if any(ord(c) < 32 and c not in "\n\t" for c in s) or "\x7f" in s:
                return intent_mod.Verdict(False, key, reason=f"The text for {label} has characters that are not text.")
            return intent_mod.Verdict(True, key, s)
        text = str(raw).strip()
        import re
        m = None if isinstance(raw, bool) else re.fullmatch(r"(-?\d+(?:\.\d+)?)(%?)", text)
        if not m:
            return intent_mod.Verdict(False, key, reason=f"{raw!r} is not a number for {label}.")
        pct = bool(m.group(2))
        if pct and t not in _PERCENT_OR_FLOAT_TYPES and t not in _PERCENT_TYPES:
            return intent_mod.Verdict(False, key, reason=f"{label} takes a plain number, not a percentage.")
        n = float(m.group(1))
        if t in _INT_TYPES and not n.is_integer():
            return intent_mod.Verdict(False, key, reason=f"{label} must be a whole number, not {raw!r}.")
        lo, hi = d.min, d.max
        if pct and t in _PERCENT_OR_FLOAT_TYPES:
            lo, hi = 0.0, MAX_PERCENT                    # "150%" is a share of something else, not mm/s²
        if lo is not None and n < lo or hi is not None and n > hi:
            if not clamp:
                span = f"{_fmt(lo) if lo is not None else 'any'} to {_fmt(hi) if hi is not None else 'any'}"
                return intent_mod.Verdict(False, key, reason=f"{_fmt(n)} is outside the slicer's own limits for "
                                          f"{label} ({span}).")
            n = min(max(n, lo if lo is not None else n), hi if hi is not None else n)
        out = _fmt(n) + ("%" if pct or t in _PERCENT_TYPES else "")
        return intent_mod.Verdict(True, key, out)

    # -- the gates
    def gate(self, key: str, value: Any, current: Mapping[str, Any]) -> Gate | None:
        """-> the confirmation this change needs, or None. ``value`` is the normalised value (``check``'s output)."""
        d = self._def(key)
        if d is None:
            return None
        if key in HOST_COMMAND_KEYS:
            return Gate("host_commands",
                        "This is a safety check, not a limit: this is a program that OrcaSlicer would run on your "
                        "computer each time it slices. Say yes only if you know what it does.")
        if d.type in _TEXT_TYPES and "gcode" in key.split("_"):
            return Gate("printer_commands",
                        "This is a safety check, not a limit: this is a script of commands your printer runs, and "
                        "the settings checks cannot see what it does. The lines it adds and removes are listed; "
                        "say yes only if they are what you meant.")
        return None

    # -- a yes is bound to the VALUE the customer saw
    def normalise_confirmations(self, raw: Any) -> set[tuple[str, str]]:
        """``confirmed`` is a list of ``{key, value}``. A yes covers that key at THAT value and no other: a bare key would
        also clear whatever a later ask proposes for it, a value the customer never saw. Entries that are not pairs are
        ignored here (the slicing door refuses them out loud)."""
        out: set[tuple[str, str]] = set()
        for e in raw or []:
            if isinstance(e, dict) and isinstance(e.get("key"), str) and "value" in e:
                out.add((e["key"], self._norm_value(e["key"], e["value"])))
        return out

    def _norm_value(self, key: str, value: Any) -> str:
        v = self.check(key, value)
        return str(v.value) if v.ok else str(value)

    def is_confirmed(self, confirmed: set[tuple[str, str]] | None, key: str, value: Any) -> bool:
        return bool(confirmed) and (key, self._norm_value(key, value)) in confirmed

    # -- proposals (the same split ``plan.check_proposals`` makes, driven by the schema instead of the intent map)
    def check_proposals(self, proposals: Iterable[plan_mod.Proposal], locks: Iterable[str] = (), *,
                        labels: Mapping[str, str] | None = None, clamp: bool = False, require_why: bool = True,
                        current: Mapping[str, Any] | None = None
                        ) -> tuple[list[plan_mod.Proposal], list[plan_mod.Rejection]]:
        locks = set(locks)
        labels = labels or {}
        accepted: list[plan_mod.Proposal] = []
        rejected: list[plan_mod.Rejection] = []
        for p in proposals:
            name = labels.get(p.key) or p.key
            if p.key in locks:
                rejected.append(plan_mod.Rejection(p.key, f"{name} is locked, so it cannot be changed. Unlock it "
                                                   "first if you want it to change.", "locked"))
                continue
            if require_why and not (p.why or "").strip():
                rejected.append(plan_mod.Rejection(p.key, f"No reason was given for changing {name}; every change "
                                                   "needs one.", "no_reason"))
                continue
            why = self.why_not(p.key, current=current)
            if why:
                rejected.append(plan_mod.Rejection(p.key, why, "not_allowed"))
                continue
            v = self.check(p.key, p.value, clamp=clamp)
            if not v.ok:
                rejected.append(plan_mod.Rejection(p.key, v.reason, "out_of_range"))
                continue
            accepted.append(plan_mod.Proposal(p.key, v.value, p.why))
        return accepted, rejected


def explained(why: str | None) -> bool:
    """A reason the customer could read: at least two words and eight characters. Not a test of how good it is. A
    setting the assistant cannot explain is worse than one it leaves alone, so an edit whose reason is blank or a
    stand-in ("x", "ok") is refused rather than shown to the customer with nothing said."""
    t = (why or "").strip()
    return len(t.split()) >= 2 and len(t) >= 8


def _fmt(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else repr(round(float(n), 6))
