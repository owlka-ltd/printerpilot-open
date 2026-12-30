"""SUGGESTING A MIX FROM BAMBU STUDIO'S OWN MEASURED COLOUR RECIPES (the H3C's CMYKW mixing).

WHAT THE TABLE IS. Bambu Studio 02.09 ships ``Contents/Resources/filament_mixing/standard_color_recipes.json``: 806
recipes, each a mode and material (``CMYKW`` / ``PLA Palette``: 290 measured; ``CMYW`` and ``RYBW`` / ``PLA Basic``:
measured plus a few interpolated), its 2 or 3 components (``key`` such as ``Cyan`` and the reel's ``rgb``), the ratio
(percent, 15 to 85, summing to 100) and the colour that ratio PRINTED (``measured_rgb``, ``measured_lab``). Measured
colours of real prints beat the hub's linear-light model (mixing.predict), which ignores that filament is translucent.

IT IS READ FROM THE CUSTOMER'S OWN BAMBU STUDIO, NEVER COPIED INTO PRINTERPILOT. Bambu Studio is AGPL-3.0, so neither the
table nor any part of it is vendored here; the tests use a small table written for them. When the file is missing
(an older Bambu Studio) the hub's own model is used and says so.

MATCHING THE CUSTOMER'S REELS TO THE TABLE. A recipe is for Bambu's own reels; the customer's may be another brand (are Elegoo CMYK
plus his own black). For each mode and material, every recipe colour (``Cyan``, ``Magenta``...) is paired with the loaded filament
nearest to it (CIEDE2000, one filament per colour, closest pairs first), and a reel only stands in for the colour name it is nearest
to among every recipe colour (a pale cyan is never "White"). A pair further apart than ``MAX_PAIR_DE`` (the "same family" band) is
not a match, and a recipe that needs an unmatched colour is not offered. Every suggestion says how far the customer's reels are from
Bambu's, so a wide match reads as approximate.

Threat model: accidents (a missing or older table, a reel nothing like the recipe's). Pure apart from reading the file.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import colour_match
from . import mixing

log = logging.getLogger(__name__)

RELATIVE = Path("Contents") / "Resources" / "filament_mixing" / "standard_color_recipes.json"
MAX_PAIR_DE = colour_match.SAME_FAMILY

BASIS = ("Colours measured by Bambu Lab on real prints of its own reels (Bambu Studio's colour recipe table). Your reels "
         "are matched to Bambu's by colour; where they differ, the printed colour will differ a little too.")

_cache: dict[tuple[str, float], list[dict[str, Any]]] = {}


def table_path(app: Path) -> Path:
    return Path(app) / RELATIVE


def load(app: Path | None) -> list[dict[str, Any]]:
    """The recipes in the installed Bambu Studio ``app``, or [] when there is no table or it cannot be read."""
    if app is None:
        return []
    p = table_path(app)
    try:
        key = (str(p), p.stat().st_mtime)
    except OSError:
        return []
    if key in _cache:
        return _cache[key]
    try:
        entries = json.loads(p.read_text(encoding="utf-8")).get("entries")
    except (OSError, ValueError, AttributeError):
        log.warning("Bambu Studio's colour recipe table at %s could not be read", p)
        return []
    out = []
    for e in entries if isinstance(entries, list) else []:
        try:
            comps = [(str(c["key"]), str(c["rgb"])) for c in e["components"]]
            ratios = [float(r) for r in e["ratios"]]
            rgb = str(e["measured_rgb"])
        except (KeyError, TypeError, ValueError):
            continue
        if len(comps) != len(ratios) or not 2 <= len(comps) <= mixing.MAX_COMPONENTS or colour_match._rgb(rgb) is None:
            continue
        out.append({"mode": str(e.get("mode") or ""), "material": str(e.get("material") or ""), "components": comps,
                    "ratios": ratios, "rgb": rgb, "source": str(e.get("source") or "")})
    _cache.clear()
    _cache[key] = out
    return out


def _material_ok(recipe_material: str, filament_type: str | None) -> bool:
    """A recipe for "PLA Palette" or "PLA Basic" fits a reel of type PLA; a reel whose type is not given is not refused."""
    if not filament_type:
        return True
    return recipe_material.split()[0].upper() == str(filament_type).strip().split()[0].upper()


def nearest_name(colour: str, named: Sequence[tuple[str, str]]) -> str | None:
    """The colour NAME (``Cyan``, ``White``...) of ``named`` [(name, rgb)] nearest to ``colour``."""
    best = None
    for name, rgb in named:
        d = colour_match.delta_e(rgb, colour)
        if d is not None and (best is None or d < best[0]):
            best = (d, name)
    return best[1] if best else None


def pair_reels(recipe_colours: Mapping[str, str], filaments: Sequence[Mapping[str, Any]],
               material: str, every_colour: Sequence[tuple[str, str]] = ()) -> dict[str, tuple[int, float]]:
    """{recipe colour key: (filament slot, colour difference)}: each recipe colour paired with one loaded filament of a
    fitting material, the closest pairs first, none further apart than ``MAX_PAIR_DE``. With ``every_colour`` (every
    named colour of every recipe family) a reel only stands in for the colour NAME it is nearest to: a pale cyan reel is
    never a family's "White" just because that family has no cyan (CIEDE2000 puts them 34 apart, inside the band)."""
    pairs = []
    for key, rgb in recipe_colours.items():
        for f in filaments:
            if not _material_ok(material, f.get("type")):
                continue
            if every_colour and nearest_name(str(f.get("colour") or ""), every_colour) != key:
                continue
            d = colour_match.delta_e(rgb, str(f.get("colour") or ""))
            if d is not None and d <= MAX_PAIR_DE:
                pairs.append((d, key, int(f["slot"])))
    pairs.sort()
    out: dict[str, tuple[int, float]] = {}
    used: set[int] = set()
    for d, key, slot in pairs:
        if key in out or slot in used:
            continue
        out[key] = (slot, d)
        used.add(slot)
    return out


def suggest(target: str, filaments: Sequence[Mapping[str, Any]], recipes: Sequence[Mapping[str, Any]], *,
            max_components: int = mixing.MAX_COMPONENTS, fine_layers: bool = True, limit: int = 5) -> dict[str, Any]:
    """The recipes, made with the loaded reels, that print closest to ``target``, nearest first. When no recipe can be
    made with what is loaded, the hub's own prediction (mixing.suggest) is returned with ``basis`` saying so."""
    model = mixing.suggest(target, filaments, max_components=max_components, fine_layers=fine_layers, limit=limit)
    families: dict[tuple[str, str], dict[str, str]] = {}
    for r in recipes:
        fam = families.setdefault((r["mode"], r["material"]), {})
        for key, rgb in r["components"]:
            fam.setdefault(key, rgb)
    every = sorted({(k, rgb) for cols in families.values() for k, rgb in cols.items()})
    paired = {fam: pair_reels(cols, filaments, fam[1], every) for fam, cols in families.items()}
    rows: list[dict[str, Any]] = []
    for r in recipes:
        if len(r["components"]) > max_components:
            continue
        pm = paired[(r["mode"], r["material"])]
        if not all(k in pm for k, _ in r["components"]):
            continue
        d = colour_match.delta_e(target, r["rgb"])
        if d is None:
            continue
        reel_de = [round(pm[k][1], 1) for k, _ in r["components"]]
        ratio, _moved = mixing.clamp_ratio(r["ratios"])
        rows.append({"components": [pm[k][0] for k, _ in r["components"]], "ratio": ratio,
                     "predicted": r["rgb"].upper(), "delta_e": round(d, 2), "source": "bambu_recipe",
                     "recipe": {"mode": r["mode"], "material": r["material"], "colours": [k for k, _ in r["components"]],
                                "measured": r["source"] == "measured"},
                     "reel_difference": reel_de})
    rows.sort(key=lambda x: (x["delta_e"], max(x["reel_difference"])))
    picked: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for x in rows:
        k = (tuple(x["components"]), tuple(x["ratio"]))
        if k not in seen:
            seen.add(k)
            picked.append(x)
        if len(picked) >= limit:
            break
    if not picked:
        model["basis"] = ("No Bambu colour recipe can be made with the reels loaded now (they are not close enough to "
                          "Bambu's cyan, magenta, yellow, black and white, or red, yellow and blue), so the colours are "
                          "PrinterPilot's own prediction.")
        model["source"] = "prediction"
        return model
    for x in picked:
        near = colour_match.nearness(x["delta_e"])
        x["closeness"] = near
        names = " and ".join(f"filament {c}" for c in x["components"])
        widest = max(x["reel_difference"])
        reels = ("your reels match Bambu's" if widest <= colour_match.SAME_SHADE else
                 f"your reels differ from Bambu's by up to {widest:g}, so expect it to print a little differently")
        x["sentence"] = (f"{names} at {':'.join(f'{v:.0f}' for v in x['ratio'])} printed {x['predicted']} in Bambu's own "
                         f"test: {near['phrase']} (colour difference {x['delta_e']:g}); {reels}.")
    out = {"target": model["target"], "fine_layers": fine_layers, "assumption": BASIS, "basis": BASIS,
           "source": "bambu_recipes", "suggestions": picked, "metric": model["metric"]}
    if not fine_layers:
        out["note"] = ("Bambu measured these with fine layers (every layer printed as thin layers of each filament). With "
                       "whole layers the ratio is rounded to a simple fraction, so turn fine layers on to print them as "
                       "measured.")
    return out
