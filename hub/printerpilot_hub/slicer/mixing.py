"""COLOUR MIXING: two or three loaded filaments printed as thin alternating layers that read as an in-between colour.

WHAT IT IS (OrcaSlicer 2.5, ``src/libslic3r/FilamentMixer.*`` and ``GCode/ToolOrdering.cpp`` at ``v2.5.0-beta``). Not a
mixing hotend and not dithering. A mixed colour is an extra, VIRTUAL filament slot that is never loaded into a head: at
slicing time every layer of a part assigned to it is printed by one of its physical components (whole layers), or by
every component in turn as thinner sub-layers ("fine layers", ``enable_mixed_color_sublayer``). Gradients need fine
layers. Ratios are kept between 10% and 90% so both heads keep flowing.

ONLY IN THE ORCASLICER PREVIEW. Mixing exists in 2.5 only, and the hub does not switch to 2.5 for normal slicing
(orca_preview.py). So a mixing slice is a preview slice, and with the preview switched off it is refused in plain English.

HOW THE HUB DRIVES IT. Measured on a Mac with a real four-colour U1 model:

* The mixed slot is one more ``--load-filaments`` file: a copy of its FIRST component's preset carrying the per-filament
  mixing values (``filament_is_mixed: ["1"]``, ``filament_mixed_components: ["1,2"]``, ``filament_mixed_sublayer_ratios:
  ["0.6000,0.4000"]``). Every physical filament file carries the "not mixed" values, so each array covers every slot (the
  CLI refuses one that does not: "array size 5 does not match filament slot count").
* The object or part points at the mixed slot by number, exactly like an ordinary filament: ``<metadata key="extruder"
  value="5"/>`` in ``Metadata/model_settings.config``.
* THE PROJECT MUST HOLD AS MANY FILAMENTS AS ARE LOADED. Loading five filaments for a 3MF whose project holds four crashes
  Orca (2.4.2 and 2.5; SIGTRAP when slicing, SIGSEGV when exporting -- both measured), and so does re-exporting that project
  with five loaded. What works, measured: extend the project's own per-filament lists to the new count (each new slot copies
  its first component's entry) and grow ``flush_volumes_matrix`` to N x N; without the matrix Orca stops with "Flush volumes
  matrix do not match to the correct size!" (exit 156). See ``extend_project``.

THE COLOUR MODEL IS AN APPROXIMATION, AND SAYS SO. The perceived colour of thin alternating layers is modelled as the
ratio-weighted average of the components in LINEAR-light sRGB (``predict``). Real filament is translucent and layers are
seen edge-on, so a printed blend can differ; Orca's own preview swatch uses a different (pigment) model. Every reply that
carries a predicted colour carries ``ASSUMPTION`` too.

THE TOOL-CHANGE ESTIMATE IS THE SLICER'S OWN ARITHMETIC, SIMULATED. Whole layers: ToolOrdering's deficit round-robin
(ratios first snapped to a fraction with a denominator of 10 or less, then per layer every component's account grows by
its share of the layer height and the largest account prints the layer). Fine layers: every component prints in every
layer, lowest filament number first. The seconds per tool change are MEASURED on the Snapmaker U1 (``U1_SECONDS``).

Threat model: accidents (a ratio outside the band, a component that is not loaded, a mixed slot pointing at nothing, a
project whose filament count would crash Orca), not a hostile caller.
"""
from __future__ import annotations

import dataclasses
import itertools
import json
import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .. import colour_match

# -------------------------------------------------------------------------------------------------- constants
MIN_PCT, MAX_PCT = 10, 90            # Orca's kGradientMinRatio / kGradientMaxRatio, applied to every ratio here
MAX_COMPONENTS = 3                   # FilamentMixer allows 2 or more; three is what the phone offers
MAX_MIXES = 4                        # mixed colours in one slice
SNAP_DENOMINATOR = 10                # ToolOrdering.cpp snap_to_simple_fraction(r, max_denom = 10)

#: The keys a mixed slot's filament file carries. They have no preset scope in OrcaSlicer (project settings), so the hub
#: writes them into each filament file itself and refuses them as ordinary overrides (``refuse_override_keys``).
MIX_KEYS = ("filament_is_mixed", "filament_mixed_components", "filament_mixed_sublayer_ratios",
            "filament_mixed_gradient", "filament_mixed_gradient_range", "filament_mixed_gradient_curve",
            "filament_mixed_gradient_per_part")
SUBLAYER_KEY = "enable_mixed_color_sublayer"            # a PROCESS setting: fine layers are all-or-nothing per plate

ASSUMPTION = ("The colour shown is a prediction: the colours are averaged in proportion to the ratio, in linear light "
              "(how the eye adds thin layers of light). Real filament is slightly see-through and the layers are seen "
              "from the side, so the printed colour can differ a little.")

NEEDS_PREVIEW = ("Colour mixing needs OrcaSlicer 2.5, which PrinterPilot only uses in preview for now, so nothing was "
                 "sliced. Normal slicing is not affected.")

# SECONDS PER EXTRA TOOL CHANGE ON THE SNAPMAKER U1, MEASURED (a real sign, red + blue,
# OrcaSlicer 2.5.0-beta's own estimate, compare.measure counts):
#   body on one plain filament   5 tool changes   20m 38s (1238 s)
#   body 2:1 mix, whole layers  13 tool changes   24m 47s (1487 s)
#   body 50/50, whole layers    19 tool changes   27m  9s (1629 s)
#   body 50/50, fine layers     37 tool changes   39m 27s (2367 s)
# Least-squares slope over the three whole-layer rows: 28.1 s per change. Fine layers: (2367 - 1238) / (37 - 5) = 35.3 s,
# which also carries the cost of printing each layer as two thinner ones. Orca's estimate, not a stopwatch.
U1_SECONDS = {"whole": 28.0, "fine": 35.0}
# SECONDS PER EXTRA TOOL CHANGE ON THE BAMBU LAB H3C, from Bambu Studio 02.09.01.70's own estimate (bambu_cli.py module
# note, 20 mm cube, 0.20 mm Standard, magenta + yellow at 50:50):
#   one filament, no change      0 tool changes   21m 37s (1297 s)
#   whole layers                99 tool changes   32m 35s (1955 s)   -> 6.6 s per change
#   fine layers                197 tool changes   46m 52s (2812 s)   -> 7.7 s, with each layer printed as two thinner ones
# The printer's own figure is about 6 s a swap. Bambu Studio's estimate, not a stopwatch.
H3C_SECONDS = {"whole": 6.6, "fine": 7.7}

ESTIMATE_BASIS = ("Counted for the mixed part on its own, over its full height, with OrcaSlicer's own rule for which "
                  "filament prints each layer. Where other colours already change tool in the same layers some of these "
                  "changes come free, so the real number can be lower. The time per tool change is measured from the "
                  "slicer's own print-time estimate: OrcaSlicer 2.5's on the Snapmaker U1, Bambu Studio's on the "
                  "Bambu Lab H3C.")


class MixError(Exception):
    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


# -------------------------------------------------------------------------------------------------- colour maths
def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _srgb(c: float) -> float:
    c = min(1.0, max(0.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _hex(rgb: Sequence[float]) -> str:
    return "#" + "".join(f"{int(round(_srgb(c) * 255)):02X}" for c in rgb)


def predict(colours: Sequence[str], ratio: Sequence[float]) -> str | None:
    """The predicted colour of ``colours`` printed in ``ratio`` (any positive weights): the weighted average in LINEAR
    light, back to sRGB hex. None when a colour is unreadable. See ``ASSUMPTION``."""
    rgbs = [colour_match._rgb(c) for c in colours]
    if not rgbs or any(c is None for c in rgbs) or len(rgbs) != len(ratio):
        return None
    total = float(sum(ratio))
    if total <= 0:
        return None
    acc = [0.0, 0.0, 0.0]
    for rgb, w in zip(rgbs, ratio):
        for i in range(3):
            acc[i] += _lin(rgb[i] / 255.0) * (w / total)
    return _hex(acc)


def snap(r: float, max_denom: int = SNAP_DENOMINATOR) -> float:
    """ToolOrdering.cpp ``snap_to_simple_fraction``: the nearest p/q with q <= 10 (first q wins a tie)."""
    best_r, best_err = r, 1.0
    for q in range(1, max_denom + 1):
        p = min(q, max(0, round(r * q)))
        err = abs(p / q - r)
        if err < best_err:
            best_err, best_r = err, p / q
    return best_r


def printed_ratio(ratio_pct: Sequence[float], fine_layers: bool) -> list[float]:
    """The ratio (percent) Orca actually prints: as asked with fine layers; snapped to simple fractions and renormalised
    with whole layers (ToolOrdering.cpp ``resolve_mixed_filaments``)."""
    total = float(sum(ratio_pct))
    fr = [r / total for r in ratio_pct]
    if not fine_layers:
        fr = [snap(r) for r in fr]
        s = sum(fr)
        fr = [r / s for r in fr] if s > 0 else fr
    return [round(r * 100, 2) for r in fr]


# -------------------------------------------------------------------------------------------------- the request
@dataclass
class Mix:
    components: list[int]                     # 1-based physical filament numbers
    ratio: list[float]                        # percent, sums to 100, each within 10-90
    gradient: tuple[float, float] | None      # first component's percent at the bottom, at the top
    fine_layers: bool
    apply_to: Any                             # "model" or [{"object": id, "part"?: id}]
    asked_ratio: list[float] = field(default_factory=list)
    slot: int = 0                             # 1-based slot number of the virtual filament, set by ``plan``

    def ratio_text(self) -> str:
        """Orca's own form (FilamentMixer ``format_mixed_ratios``): fractions to four decimals."""
        return ",".join(f"{r / 100:.4f}" for r in self.ratio)

    def to_dict(self) -> dict[str, Any]:
        return {"slot": self.slot, "components": list(self.components), "ratio": list(self.ratio),
                "asked_ratio": list(self.asked_ratio), "gradient": None if self.gradient is None else
                {"from": [self.gradient[0], round(100 - self.gradient[0], 2)],
                 "to": [self.gradient[1], round(100 - self.gradient[1], 2)]},
                "fine_layers": self.fine_layers, "apply_to": self.apply_to,
                "printed_ratio": printed_ratio(self.ratio, self.fine_layers)}


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise MixError(422, f"{what} must be a number.")
    return float(v)


def clamp_ratio(ratio: Sequence[float]) -> tuple[list[float], bool]:
    """Percentages -> (normalised to 100 with every share between 10 and 90, whether anything had to move)."""
    total = sum(ratio)
    if total <= 0:
        raise MixError(422, "A mix ratio must have a positive share for every filament.", 'For example "ratio": [60, 40].')
    r = [x * 100.0 / total for x in ratio]
    moved = False
    for _ in range(20):                       # clamping one share moves the others; a few passes settle it
        c = [min(MAX_PCT, max(MIN_PCT, x)) for x in r]
        if all(abs(a - b) < 1e-9 for a, b in zip(c, r)):
            break
        moved = True
        free = [i for i, x in enumerate(c) if MIN_PCT < x < MAX_PCT]
        fixed = sum(c[i] for i in range(len(c)) if i not in free)
        rest = sum(c[i] for i in free)
        if free and rest > 0:
            c = [c[i] if i not in free else c[i] * (100.0 - fixed) / rest for i in range(len(c))]
        r = c
    r = [round(x, 2) for x in r]
    r[-1] = round(100.0 - sum(r[:-1]), 2)
    return r, moved


def _clamp_pct(v: float) -> float:
    return round(min(MAX_PCT, max(MIN_PCT, v)), 2)


def check_request(raw: Any, n_physical: int) -> tuple[list[Mix], list[str]]:
    """``mix`` from a slice request -> (mixes, plain-English notes). Raises ``MixError`` naming what is wrong."""
    if not isinstance(raw, list) or not raw:
        raise MixError(422, "mix must be a list of mixed colours.",
                       'For example "mix": [{"components": [1, 2], "ratio": [50, 50]}].')
    if len(raw) > MAX_MIXES:
        raise MixError(422, f"One slice can carry at most {MAX_MIXES} mixed colours; this asked for {len(raw)}.")
    mixes: list[Mix] = []
    notes: list[str] = []
    for n, m in enumerate(raw, 1):
        if not isinstance(m, dict):
            raise MixError(422, f"Mixed colour {n} must be an object.")
        comps = m.get("components")
        if (not isinstance(comps, list) or not all(isinstance(c, int) and not isinstance(c, bool) for c in comps)):
            raise MixError(422, f"Mixed colour {n} needs components: the filament numbers to mix, like [1, 2].")
        if not 2 <= len(comps) <= MAX_COMPONENTS:
            raise MixError(422, f"Mixed colour {n} mixes {len(comps)} filament{'s' if len(comps) != 1 else ''}; "
                           f"a mix needs 2 or {MAX_COMPONENTS}.")
        if len(set(comps)) != len(comps):
            raise MixError(422, f"Mixed colour {n} names the same filament twice.")
        bad = [c for c in comps if not 1 <= c <= n_physical]
        if bad:
            raise MixError(422, f"Mixed colour {n} names filament {bad[0]}, but this slice has "
                           f"{n_physical} filament{'s' if n_physical != 1 else ''} (1 to {n_physical}).",
                           "Mix only filaments loaded in this slice.")
        ratio_raw = m.get("ratio")
        if ratio_raw is None:
            ratio_raw = [100.0 / len(comps)] * len(comps)
        if not isinstance(ratio_raw, list) or len(ratio_raw) != len(comps):
            raise MixError(422, f"Mixed colour {n} needs one ratio share per filament ({len(comps)}).",
                           'For example "ratio": [60, 40].')
        asked = [_num(x, f"Mixed colour {n}'s ratio") for x in ratio_raw]
        if any(x <= 0 for x in asked):
            raise MixError(422, f"Every share of mixed colour {n}'s ratio must be above zero.")
        ratio, moved = clamp_ratio(asked)
        if moved:
            notes.append(f"Mixed colour {n}: each filament must make up between {MIN_PCT}% and {MAX_PCT}% of a mix, so "
                         f"the ratio {':'.join(f'{x:g}' for x in asked)} was changed to "
                         f"{':'.join(f'{x:g}' for x in ratio)}.")
        fine = m.get("fine_layers", False)
        if not isinstance(fine, bool):
            raise MixError(422, f"Mixed colour {n}'s fine_layers must be true or false.")
        grad = None
        g = m.get("gradient")
        if g is not None:
            if len(comps) != 2:
                raise MixError(422, f"Mixed colour {n}: a gradient blends exactly two filaments, not {len(comps)}.")
            if not isinstance(g, dict) or not isinstance(g.get("from"), list) or not isinstance(g.get("to"), list) \
                    or len(g["from"]) != 2 or len(g["to"]) != 2:
                raise MixError(422, f"Mixed colour {n}'s gradient needs from and to, each a ratio like [90, 10].",
                               'For example "gradient": {"from": [90, 10], "to": [10, 90]} (bottom, then top).')
            def first_pct(pair: list[Any], which: str) -> float:
                a, b = (_num(x, f"Mixed colour {n}'s gradient {which}") for x in pair)
                if a < 0 or b < 0 or a + b <= 0:
                    raise MixError(422, f"Mixed colour {n}'s gradient {which} must have positive shares.")
                return a * 100.0 / (a + b)
            lo, hi = first_pct(g["from"], "from"), first_pct(g["to"], "to")
            grad = (_clamp_pct(lo), _clamp_pct(hi))
            if (round(lo, 2), round(hi, 2)) != grad:
                notes.append(f"Mixed colour {n}: a gradient runs between {MIN_PCT}% and {MAX_PCT}% of each filament, so "
                             f"it now runs from {grad[0]:g}:{100 - grad[0]:g} to {grad[1]:g}:{100 - grad[1]:g}.")
            if not fine:
                fine = True
                notes.append(f"Mixed colour {n}: a gradient needs fine layers (every layer printed as thin layers of "
                             "both filaments), so fine layers were switched on for it. Without them OrcaSlicer ignores "
                             "the gradient and prints a plain mix.")
        apply_to = m.get("apply_to", "model")
        if apply_to != "model":
            if not isinstance(apply_to, list) or not apply_to or not all(
                    isinstance(t, dict) and "object" in t and set(t) <= {"object", "part"} for t in apply_to):
                raise MixError(422, f"Mixed colour {n}'s apply_to must be \"model\" or a list of "
                               '{"object": id} / {"object": id, "part": id}.',
                               "Use the object and part ids from POST /v1/slicer/objects.")
        mixes.append(Mix(list(comps), ratio, grad, bool(fine), apply_to, asked_ratio=asked))
    if sum(1 for x in mixes if x.apply_to == "model") > 1 or (
            any(x.apply_to == "model" for x in mixes) and len(mixes) > 1):
        raise MixError(422, "Only one mixed colour can cover the whole model. Give the others apply_to with the objects "
                       "or parts they colour.")
    seen: set[tuple[str, str | None]] = set()
    for x in mixes:
        if x.apply_to == "model":
            continue
        for t in x.apply_to:
            k = (str(t["object"]), None if t.get("part") is None else str(t["part"]))
            if k in seen:
                raise MixError(422, f"Object {t['object']}{' part ' + str(t['part']) if t.get('part') is not None else ''} "
                               "is given two mixed colours. Give each object or part one.")
            seen.add(k)
    if any(x.fine_layers for x in mixes) and not all(x.fine_layers for x in mixes):
        notes.append("Fine layers are one setting for the whole plate in OrcaSlicer, so every mixed colour in this slice "
                     "is printed with fine layers.")
        for x in mixes:
            x.fine_layers = True
    return mixes, notes


def refuse_override_keys(overrides: Mapping[str, Any]) -> None:
    bad = [k for k in overrides if k in MIX_KEYS]
    if bad:
        raise MixError(422, f"{bad[0]} is set by a mixed colour, not as a setting.",
                       'Describe the mix with "mix": [{"components": [1, 2], "ratio": [50, 50]}] instead.')


def check_types(mixes: Sequence[Mix], filament_types: Sequence[str]) -> None:
    """Orca refuses a mix of different materials (FilamentMixer ``check_mixed_filament_type_consistency``)."""
    for n, m in enumerate(mixes, 1):
        types = {(filament_types[c - 1] or "").strip().upper() for c in m.components}
        if len(types) > 1:
            names = ", ".join(f"filament {c} is {filament_types[c - 1] or 'unknown'}" for c in m.components)
            raise MixError(422, f"Mixed colour {n} mixes different materials ({names}). OrcaSlicer only mixes filaments "
                           "of the same material.", "Pick filaments of the same material, for example two PLAs.")


# -------------------------------------------------------------------------------------------------- the presets
def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def slot_values(mixes: Sequence[Mix], n_physical: int) -> list[dict[str, list[str]]]:
    """The mixing values each filament FILE carries, one dict per slot (physical first, then each mix in order)."""
    gradient = any(m.gradient is not None for m in mixes)
    plain = {"filament_is_mixed": ["0"], "filament_mixed_components": [""], "filament_mixed_sublayer_ratios": [""]}
    if gradient:
        plain |= {"filament_mixed_gradient": ["0"], "filament_mixed_gradient_range": [""]}
    out = [dict(plain) for _ in range(n_physical)]
    for m in mixes:
        d = {"filament_is_mixed": ["1"], "filament_mixed_components": [",".join(str(c) for c in m.components)],
             "filament_mixed_sublayer_ratios": [m.ratio_text()]}
        if gradient:
            d["filament_mixed_gradient"] = ["1" if m.gradient else "0"]
            d["filament_mixed_gradient_range"] = [f"{m.gradient[0] / 100:.2f},{m.gradient[1] / 100:.2f}"
                                                  if m.gradient else ""]
        out.append(d)
    return out


def with_slots(fils: Sequence[Any], mixes: Sequence[Mix], colours: Sequence[str | None] | None = None) -> list[Any]:
    """The slice's filament presets with the mixed slots added: each physical one carries the "not mixed" values, and each
    mixed slot is a copy of its first component's preset carrying its mix (and its predicted colour, so the preview draws
    it in that colour). ``fils`` are ``ResolvedPreset``s; nothing in them is changed."""
    n = len(fils)
    vals = slot_values(mixes, n)
    out = [dataclasses.replace(f, settings={**f.settings, **vals[i]}) for i, f in enumerate(fils)]
    for k, m in enumerate(mixes):
        m.slot = n + k + 1
        src = fils[m.components[0] - 1]
        s = {**src.settings, **vals[n + k]}
        if colours:
            pc = predict([colours[c - 1] or "" for c in m.components], m.ratio)
            if pc:
                s["filament_colour"] = [pc]
        out.append(dataclasses.replace(src, settings=s, notes=[]))
    return out


# -------------------------------------------------------------------------------------------------- the project
PROJECT = "Metadata/project_settings.config"
SETTINGS = "Metadata/model_settings.config"
_OBJ_RE = re.compile(r'(<object\s+id="([^"]+)"[^>]*>)(.*?)(</object>)', re.S)
_PART_RE = re.compile(r'(<part\s+id="([^"]+)"[^>]*>)(.*?)(</part>)', re.S)
_EXTRUDER_RE = re.compile(r'[ \t]*<metadata\s+key="extruder"\s+value="[^"]*"\s*/>[ \t]*\r?\n?')


def _is_filament_list_key(key: str, filament_keys: Iterable[str]) -> bool:
    return key in filament_keys or key.startswith("filament_")


def extend_project_settings(cfg: dict[str, Any], n_old: int, sources: Sequence[int],
                            filament_keys: Iterable[str]) -> list[str]:
    """Grow a project's per-filament lists from ``n_old`` slots to ``n_old + len(sources)``: new slot ``i`` copies the
    entry of 0-based slot ``sources[i]``. -> the keys grown. Changes ``cfg`` in place.

    Per-filament means: a FILAMENT setting (``filament_keys``, from the settings list) or a ``filament_*`` key, holding
    exactly ``n_old`` values. A per-EXTRUDER list (``extruder_colour`` on a four-head U1 is also four long) is not one and
    is left alone. ``flush_volumes_matrix`` grows to N x N (a new slot flushes like its source; nothing flushes into
    itself) and ``flush_volumes_vector`` by its source's pair: without the matrix Orca refuses the project ("Flush volumes
    matrix do not match to the correct size!", exit 156, measured on 2.5.0-beta)."""
    fk = set(filament_keys)
    src = list(range(n_old)) + list(sources)
    k_new = len(src)
    grown: list[str] = []
    for key, v in list(cfg.items()):
        if isinstance(v, list) and len(v) == n_old and _is_filament_list_key(key, fk):
            cfg[key] = [v[s] for s in src]
            grown.append(key)
    mtx = cfg.get("flush_volumes_matrix")
    if isinstance(mtx, list) and mtx and len(mtx) % (n_old * n_old) == 0:
        per = len(mtx) // (n_old * n_old)                 # one N x N block per extruder group when Orca writes several
        new: list[Any] = []
        for b in range(per):
            blk = mtx[b * n_old * n_old:(b + 1) * n_old * n_old]
            new += ["0" if i == j else blk[src[i] * n_old + src[j]] for i in range(k_new) for j in range(k_new)]
        cfg["flush_volumes_matrix"] = new
        grown.append("flush_volumes_matrix")
    vec = cfg.get("flush_volumes_vector")
    if isinstance(vec, list) and len(vec) == 2 * n_old:
        cfg["flush_volumes_vector"] = [vec[2 * s + j] for s in src for j in (0, 1)]
        grown.append("flush_volumes_vector")
    return grown


def project_filament_count(path: Path) -> int | None:
    """How many filaments an Orca project holds (its ``filament_colour`` list), or None when it says nothing."""
    try:
        with zipfile.ZipFile(path) as z:
            cfg = json.loads(z.read(PROJECT))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    for k in ("filament_settings_id", "filament_colour"):
        v = cfg.get(k)
        if isinstance(v, list) and v:
            return len(v)
    return None


def _set_extruder(block_head: str, slot: int) -> str:
    """Set the extruder line in an object's own metadata (or a part's), after its name line."""
    head = _EXTRUDER_RE.sub("", block_head)
    line = f'    <metadata key="extruder" value="{slot}"/>\n'
    m = re.search(r'<metadata\s+key="name"[^>]*/>[ \t]*\r?\n', head)
    pos = m.end() if m else len(head) - len(head.lstrip("\r\n"))
    return head[:pos] + line + head[pos:]


def assign(xml: str, targets: Mapping[tuple[str, str | None], int], whole_model: int | None) -> tuple[str, dict[str, Any]]:
    """Point objects/parts at mixed slots in ``model_settings.config``. ``targets``: {(object id, part id or None): slot};
    ``whole_model``: a slot for every object AND every part (a part's own filament would otherwise win over the
    object's). -> (new xml, {"assigned": [...], "kept_parts": [...]}). Raises ``MixError`` for an id not in the file."""
    found: set[tuple[str, str | None]] = set()
    assigned: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []

    def obj(m: re.Match[str]) -> str:
        oid, body = m.group(2), m.group(3)
        slot = whole_model if whole_model is not None else targets.get((oid, None))
        cut = body.find("<part")
        head, tail = (body, "") if cut < 0 else (body[:cut], body[cut:])
        if slot is not None:
            head = _set_extruder(head, slot)
            found.add((oid, None))
            assigned.append({"object": oid, "part": None, "slot": slot})

        def part(pm: re.Match[str]) -> str:
            pid, pbody = pm.group(2), pm.group(3)
            pslot = whole_model if whole_model is not None else targets.get((oid, pid))
            if pslot is not None:
                found.add((oid, pid))
                if whole_model is None or 'key="extruder"' in pbody:
                    assigned.append({"object": oid, "part": pid, "slot": pslot})
                return pm.group(1) + _set_extruder(pbody, pslot) + pm.group(4)
            if slot is not None and 'key="extruder"' in pbody:
                kept.append({"object": oid, "part": pid})
            return pm.group(0)
        tail = _PART_RE.sub(part, tail)
        return m.group(1) + head + tail + m.group(4)
    out = _OBJ_RE.sub(obj, xml)
    missing = [k for k in targets if k not in found]
    if whole_model is None and missing:
        oid, pid = missing[0]
        raise MixError(422, f"The model has no object {oid}{' part ' + pid if pid else ''}, so a mixed colour cannot be "
                       "given to it. Nothing was sliced.", "Use the object and part ids from POST /v1/slicer/objects.")
    if whole_model is not None and not found:
        raise MixError(422, "The model has no objects to colour, so nothing was sliced.")
    return out, {"assigned": assigned, "kept_parts": kept}


def write_project(src: Path, dst: Path, mixes: Sequence[Mix], n_physical: int, filament_keys: Iterable[str],
                  id_map: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Copy the Orca project ``src`` to ``dst`` with its filament lists grown by one slot per mix and the mixed objects or
    parts pointed at their slots. ``id_map`` maps a requested object id to the project's (an STL's object is renumbered
    when Orca saves it). -> a summary. The customer's file is only ever read."""
    whole = next((m.slot for m in mixes if m.apply_to == "model"), None)
    targets: dict[tuple[str, str | None], int] = {}
    for m in mixes:
        if m.apply_to == "model":
            continue
        for t in m.apply_to:
            oid = str(t["object"])
            oid = (id_map or {}).get(oid, oid)
            targets[(oid, None if t.get("part") is None else str(t["part"]))] = m.slot
    have = project_filament_count(src)
    if have is None:
        raise MixError(422, f"{src.name} does not say which filaments it holds, so a mixed colour cannot be added to it.",
                       "Open it in OrcaSlicer, save it as a project, and use that file.")
    if have != n_physical:
        raise MixError(422, f"This project holds {have} filament{'s' if have != 1 else ''} but the slice loads "
                       f"{n_physical}. OrcaSlicer crashes when they differ and a mixed colour is added, so nothing was "
                       "sliced.", f"Slice it with {have} filament{'s' if have != 1 else ''}.")
    sources = [m.components[0] - 1 for m in mixes]
    tmp = dst.with_name(dst.name + ".tmp")
    summary: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            names = zin.namelist()
            if SETTINGS not in names:
                raise MixError(422, f"{src.name} is not an OrcaSlicer project, so a mixed colour cannot be added to it.")
            for info in zin.infolist():
                data = zin.read(info)
                if info.filename == PROJECT:
                    cfg = json.loads(data)
                    summary["grown"] = extend_project_settings(cfg, n_physical, sources, filament_keys)
                    data = json.dumps(cfg, indent=4, ensure_ascii=False).encode("utf-8")
                elif info.filename == SETTINGS:
                    xml, done = assign(data.decode("utf-8"), targets, whole)
                    summary.update(done)
                    data = xml.encode("utf-8")
                zout.writestr(info, data)
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)
    summary["filaments"] = n_physical + len(mixes)
    return summary


# -------------------------------------------------------------------------------------------------- tool changes
def object_heights(path: str | Path) -> dict[str, float]:
    """{object id: its height in mm, as the build places it} for a 3MF; {} when it cannot be read (the caller then uses
    the whole model's height). Read-only. A part target is measured as its whole object (an over-estimate, said so)."""
    from ..adapt import source
    out: dict[str, float] = {}
    p = Path(path)
    if p.suffix.lower() != ".3mf":
        return out
    try:
        with zipfile.ZipFile(p) as z:
            parsed = source._parse_models(z)
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return out
    if not parsed:
        return out
    objs, items = parsed
    for fname, oid, m in items:
        pts = source._collect(objs, fname, oid, m)
        if pts:
            zs = [q[2] for q in pts]
            out[str(oid)] = max(out.get(str(oid), 0.0), max(zs) - min(zs))
    return out


def mix_height(m: Mix, model_height: float | None, heights: Mapping[str, float]) -> float | None:
    """How tall the part of the print in this mixed colour is: its tallest target object, else the whole model."""
    if m.apply_to != "model":
        hs = [heights.get(str(t["object"])) for t in m.apply_to]
        if hs and all(h is not None for h in hs):
            return max(hs)
    return model_height


def layer_heights(height_mm: float, layer_height: float, first_layer_height: float | None = None) -> list[float]:
    """The layers a part ``height_mm`` tall is printed in: the first layer, then ordinary ones (the last may be thinner)."""
    first = first_layer_height or layer_height
    if height_mm <= 0 or layer_height <= 0:
        return []
    out = [min(first, height_mm)]
    z = out[0]
    while z < height_mm - 1e-6:
        lh = min(layer_height, height_mm - z)
        if lh < 1e-4:
            break
        out.append(lh)
        z += lh
    return out


def whole_layer_sequence(ratio_pct: Sequence[float], heights: Sequence[float]) -> list[int]:
    """Which component (0-based) prints each layer, by ToolOrdering.cpp's deficit round-robin on the snapped ratio."""
    total = float(sum(ratio_pct))
    fr = [snap(r / total) for r in ratio_pct]
    s = sum(fr)
    fr = [r / s for r in fr]
    acc = [0] * len(fr)
    seq: list[int] = []
    for lh in heights:
        lh_i = round(lh * 1e6)
        for k, r in enumerate(fr):
            acc[k] += round(r * lh_i)
        sel = 0
        for k in range(1, len(acc)):
            if acc[k] > acc[sel]:
                sel = k
        acc[sel] -= lh_i
        seq.append(sel)
    return seq


def tool_changes(m: Mix, heights: Sequence[float]) -> int:
    """Tool changes the mixed part adds on its own: switches between consecutive layers (whole layers), or every
    component in every layer, lowest number first (fine layers)."""
    if not heights:
        return 0
    if m.fine_layers:
        return len(m.components) * len(heights) - 1
    seq = whole_layer_sequence(m.ratio, heights)
    return sum(1 for a, b in zip(seq, seq[1:]) if a != b)


def seconds_per_change(machine: Mapping[str, Any] | None, machine_name: str | None = None) -> dict[str, float] | None:
    """Measured seconds per extra tool change for this printer, or None when it has not been measured."""
    model = str(_first((machine or {}).get("printer_model")) or "") + " " + str(machine_name or "")
    if "snapmaker u1" in model.lower():
        return dict(U1_SECONDS)
    if re.search(r"\bh3c\b", model.lower()):
        return dict(H3C_SECONDS)
    return None


def _about(n: int) -> str:
    if n < 20:
        return str(n)
    mag = 10 ** max(0, int(math.log10(n)) - 1)
    return str(int(round(n / mag) * mag))


def _minutes(s: float) -> str:
    mins = round(s / 60)
    if mins < 1:
        return "under a minute more"
    if mins < 90:
        return f"roughly {mins} more minute{'s' if mins != 1 else ''}"
    return f"roughly {mins / 60:.1f} more hours"


def estimate(m: Mix, height_mm: float, layer_height: float, first_layer_height: float | None,
             secs: dict[str, float] | None) -> dict[str, Any]:
    """Extra tool changes and time for one mix, for whole layers AND for fine layers, before anything is sliced."""
    heights = layer_heights(height_mm, layer_height, first_layer_height)
    out: dict[str, Any] = {"layers": len(heights), "height_mm": round(height_mm, 2), "layer_height_mm": layer_height}
    for mode, fine in (("whole_layers", False), ("fine_layers", True)):
        if mode == "whole_layers" and m.gradient is not None:
            out[mode] = None                    # a gradient is fine layers only
            continue
        mm = dataclasses.replace(m, fine_layers=fine)
        n = tool_changes(mm, heights)
        t = None if secs is None else round(n * secs["fine" if fine else "whole"])
        sentence = f"about {_about(n)} extra tool changes"
        sentence += f", {_minutes(t)}" if t is not None else (
            ". How long they take on this printer has not been measured, so no time is given")
        out[mode] = {"tool_changes": n, "extra_time_s": t, "sentence": sentence[0].upper() + sentence[1:] + "."}
    out["chosen"] = "fine_layers" if m.fine_layers else "whole_layers"
    return out


# -------------------------------------------------------------------------------------------------- suggestions
def _candidates(n: int, fine: bool) -> list[tuple[float, ...]]:
    """Ratios (percent) worth trying for ``n`` components, each 10-90%: 5% steps with fine layers, otherwise the simple
    fractions whole layers can actually print (denominator 10 or less)."""
    if n == 2:
        if fine:
            return [(a, 100.0 - a) for a in range(MIN_PCT, MAX_PCT + 1, 5)]
        fr = sorted({round(p / q, 6) for q in range(2, SNAP_DENOMINATOR + 1) for p in range(1, q)
                     if MIN_PCT / 100 - 1e-9 <= p / q <= MAX_PCT / 100 + 1e-9})
        return [(round(f * 100, 2), round(100 - f * 100, 2)) for f in fr]
    step = 5 if fine else 10
    out = []
    for a in range(MIN_PCT, 100, step):
        for b in range(MIN_PCT, 100 - a, step):
            c = 100 - a - b
            if MIN_PCT <= c <= MAX_PCT and a <= MAX_PCT and b <= MAX_PCT:
                out.append((float(a), float(b), float(c)))
    return out


def _sentence(target: str, pred: str, near: dict[str, Any] | None, comps: Sequence[int], ratio: Sequence[float]) -> str:
    mix = " and ".join(f"filament {c}" for c in comps)
    r = ":".join(f"{x:.0f}" for x in ratio)
    if near is None:
        return f"{mix} at {r} would print about {pred}."
    return f"{mix} at {r} would print about {pred}: {near['phrase']} (colour difference {near['delta_e']:g})."


def suggest(target: str, filaments: Sequence[Mapping[str, Any]], *, max_components: int = MAX_COMPONENTS,
            fine_layers: bool = False, limit: int = 5) -> dict[str, Any]:
    """The mixes of ``filaments`` ([{slot, colour}]) that come closest to ``target``, nearest first, judged by CIEDE2000
    (colour_match.delta_e) in CIE Lab. Always includes the best two-filament mix and, when allowed, the best
    three-filament one. Pure."""
    if colour_match._rgb(target) is None:
        raise MixError(422, f"{target!r} is not a colour.", 'Send the target as "#RRGGBB".')
    fil = []
    for f in filaments:
        slot, col = f.get("slot"), f.get("colour")
        if not isinstance(slot, int) or isinstance(slot, bool) or colour_match._rgb(col) is None:
            raise MixError(422, "Each filament needs a slot number and a colour like \"#FF0000\".")
        fil.append((slot, str(col)))
    if len({s for s, _ in fil}) != len(fil):
        raise MixError(422, "Two filaments have the same slot number.")
    if len(fil) < 2:
        raise MixError(422, "A mix needs at least two filaments to choose from.")
    best_by_size: dict[int, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for k in range(2, min(max_components, MAX_COMPONENTS, len(fil)) + 1):
        for combo in itertools.combinations(fil, k):
            cols = [c for _, c in combo]
            for ratio in _candidates(k, fine_layers):
                pred = predict(cols, ratio)
                d = colour_match.delta_e(target, pred)
                if d is None:
                    continue
                row = {"components": [s for s, _ in combo], "ratio": list(ratio), "predicted": pred,
                       "delta_e": round(d, 2)}
                rows.append(row)
                if k not in best_by_size or d < best_by_size[k]["delta_e"]:
                    best_by_size[k] = row
    rows.sort(key=lambda r: r["delta_e"])
    picked: list[dict[str, Any]] = []
    for r in [*rows[:limit], *best_by_size.values()]:
        if r not in picked:
            picked.append(r)
    picked.sort(key=lambda r: r["delta_e"])
    for r in picked:
        near = colour_match.nearness(r["delta_e"])
        r["closeness"] = near
        r["sentence"] = _sentence(target, r["predicted"], near, r["components"], r["ratio"])
    target_hex = "#" + "".join(f"{x:02X}" for x in colour_match._rgb(target))
    return {"target": target_hex, "fine_layers": fine_layers, "assumption": ASSUMPTION, "suggestions": picked,
            "metric": "CIEDE2000 colour difference in CIE Lab (D65): under 2 the same to the eye, under 10 the same "
                      "colour to the eye, over 50 a different colour."}


def preview_colour(colours: Sequence[str], ratio: Sequence[float], *, fine_layers: bool = False,
                   target: str | None = None) -> dict[str, Any]:
    """The predicted colour of a mix the customer picked, at the ratio OrcaSlicer will actually print."""
    if len(colours) != len(ratio) or not 2 <= len(colours) <= MAX_COMPONENTS:
        raise MixError(422, "A preview needs 2 or 3 colours and one ratio share for each.")
    clamped, moved = clamp_ratio([_num(x, "ratio") for x in ratio])
    printed = printed_ratio(clamped, fine_layers)
    pred = predict(colours, printed)
    if pred is None:
        raise MixError(422, "Every colour must look like \"#RRGGBB\".")
    out: dict[str, Any] = {"ratio": clamped, "printed_ratio": printed, "predicted": pred, "assumption": ASSUMPTION}
    if moved:
        out["note"] = (f"Each filament must make up between {MIN_PCT}% and {MAX_PCT}% of a mix, so the ratio was changed "
                       f"to {':'.join(f'{x:g}' for x in clamped)}.")
    if printed != clamped and not fine_layers:
        out["note_printed"] = (f"With whole layers OrcaSlicer prints the nearest simple ratio, "
                               f"{':'.join(f'{x:g}' for x in printed)}; fine layers print it exactly.")
    if target:
        out["closeness"] = colour_match.nearness(colour_match.delta_e(target, pred))
    return out


# -------------------------------------------------------------------------------------------------- the finished file
_LAYER = re.compile(r"^;\s*(?:LAYER_CHANGE|CHANGE_LAYER)\b")
_T = re.compile(r"^T(\d+)\b")


def layer_tools(gcode: str | Path, max_tool: int = 15) -> list[list[int]]:
    """The tools selected in each layer of a finished file, in order (the tool already active is not repeated)."""
    layers: list[list[int]] = []
    cur: list[int] | None = None
    started = False
    with Path(gcode).open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not started:
                if line.startswith("; EXECUTABLE_BLOCK_START") or not line.startswith(";"):
                    started = True
                else:
                    continue
            if _LAYER.match(line):
                cur = []
                layers.append(cur)
                continue
            t = _T.match(line)
            if t and cur is not None and int(t.group(1)) <= max_tool:
                cur.append(int(t.group(1)))
    return layers


def pattern(layers: Sequence[Sequence[int]], first: int = 12) -> str:
    """"T0 | T1 | T0,T1 ..." for the first layers: what each layer selected."""
    shown = ["-" if not l else ",".join(f"T{t}" for t in l) for l in layers[:first]]
    return " | ".join(shown) + (" ..." if len(layers) > first else "")


def actual(mixed: Mapping[str, Any], unmixed: Mapping[str, Any] | None, est: Mapping[str, Any] | None,
           layers: Sequence[Sequence[int]] | None = None) -> dict[str, Any]:
    """What the finished slice really carries, and (with the unmixed slice) what mixing added, beside the estimate.
    ``mixed`` / ``unmixed`` are ``compare.measure`` results."""
    out: dict[str, Any] = {"tool_changes": mixed.get("tool_changes"), "time_s": mixed.get("time_s"),
                           "layers": mixed.get("layers"), "tools_used": mixed.get("tools_used"),
                           "bed_first_layer_c": mixed.get("bed_first_layer_c"),
                           "bed_other_layers_c": mixed.get("bed_other_layers_c")}
    if layers is not None:
        out["layer_pattern"] = pattern(layers)
    sent = [f"The mixed slice has {mixed.get('tool_changes')} tool changes"
            + (f" and takes {_fmt(mixed.get('time_s'))}." if mixed.get("time_s") is not None else ".")]
    if unmixed is not None and mixed.get("tool_changes") is not None and unmixed.get("tool_changes") is not None:
        extra = mixed["tool_changes"] - unmixed["tool_changes"]
        out["unmixed"] = {"tool_changes": unmixed["tool_changes"], "time_s": unmixed.get("time_s")}
        out["extra_tool_changes"] = extra
        if mixed.get("time_s") is not None and unmixed.get("time_s") is not None:
            out["extra_time_s"] = mixed["time_s"] - unmixed["time_s"]
        sent.append(f"Without mixing it has {unmixed['tool_changes']} and takes {_fmt(unmixed.get('time_s'))}, so mixing "
                    f"added {extra} tool changes" + (f" and {_fmt(out['extra_time_s'])}." if "extra_time_s" in out else "."))
        if est:
            out["estimate_error"] = {"tool_changes": extra - est["tool_changes"]}
            if est.get("extra_time_s") is not None and "extra_time_s" in out:
                out["estimate_error"]["time_s"] = out["extra_time_s"] - est["extra_time_s"]
    out["sentences"] = sent
    return out


def _fmt(s: Any) -> str:
    if s is None:
        return "an unknown time"
    s = int(s)
    h, rem = divmod(abs(s), 3600)
    m, sec = divmod(rem, 60)
    sign = "-" if s < 0 else ""
    return f"{sign}{h}h {m}m" if h else f"{sign}{m}m {sec}s"
