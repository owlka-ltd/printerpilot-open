"""Printer catalogue: brands -> models with shape, family, plain-English pairing steps."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .models import FAMILIES, SHAPES, TIERS

CATALOGUE_PATH = Path(__file__).with_name("catalogue.json")
FIELD_NAMES = ("host", "serial", "access_code", "api_key")


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    return json.loads(CATALOGUE_PATH.read_text(encoding="utf-8"))


def validate(cat: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if not isinstance(cat.get("brands"), list) or not cat["brands"]:
        return ["no brands"]
    seen_brands: set[str] = set()
    for b in cat["brands"]:
        if not {"id", "name", "models"} <= set(b):
            errs.append(f"brand malformed: {b.get('id')}")
            continue
        if b["id"] in seen_brands:
            errs.append(f"duplicate brand {b['id']}")
        seen_brands.add(b["id"])
        seen: set[str] = set()
        for m in b["models"]:
            tag = f"{b['id']}/{m.get('id')}"
            for k in ("id", "name", "family", "shape", "tier_hint", "validated", "fields", "pairing_steps"):
                if k not in m:
                    errs.append(f"{tag}: missing {k}")
            if m.get("id") in seen:
                errs.append(f"{tag}: duplicate model id")
            seen.add(m.get("id"))
            if m.get("family") not in FAMILIES:
                errs.append(f"{tag}: bad family")
            if m.get("shape") not in SHAPES:
                errs.append(f"{tag}: bad shape")
            if m.get("tier_hint") not in TIERS:
                errs.append(f"{tag}: bad tier_hint")
            if not m.get("fields") or any(f not in FIELD_NAMES for f in m.get("fields", [])):
                errs.append(f"{tag}: bad fields")
            bed = m.get("bed_mm")
            if bed is not None and not (isinstance(bed, list) and len(bed) == 2 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and 50 <= v <= 2000 for v in bed)):
                errs.append(f"{tag}: bad bed_mm")
            if bed is not None and not str(m.get("bed_source", "")).strip():
                errs.append(f"{tag}: bed_mm without bed_source (a bed size must say where it came from)")
            steps = m.get("pairing_steps") or []
            if not steps:
                errs.append(f"{tag}: no pairing steps")
            for s in steps:
                if not str(s.get("text", "")).strip() or not str(s.get("image_key", "")).strip():
                    errs.append(f"{tag}: step needs text and image_key")
    return errs


def find_model(family: str, brand: str | None = None, model: str | None = None) -> dict[str, Any] | None:
    for b in load()["brands"]:
        for m in b["models"]:
            if m["family"] == family and (model is None or m["id"] == model or m["name"] == model) \
                    and (brand is None or b["id"] == brand or b["name"] == brand):
                return {**m, "brand": b["name"], "brand_id": b["id"]}
    return None


def bed_mm(family: str, brand: str | None = None, model: str | None = None) -> tuple[float, float] | None:
    """The manufacturer's published bed (width, depth) in mm for a catalogue model, or None when the catalogue
    does not record one. None is the honest answer for a model nobody has entered: the app then says the size
    is unknown instead of drawing a plate it made up."""
    if not model:        # find_model(model=None) means "any model of this family": that is a guess, not a bed
        return None
    m = find_model(family, brand, model)
    b = (m or {}).get("bed_mm")
    return (float(b[0]), float(b[1])) if isinstance(b, list) and len(b) == 2 else None


def wire_shape() -> dict[str, Any]:
    """What GET /v1/catalogue serves: exactly the shape the app decodes (docs/HUB-API-EXTENSIONS.md),
    `{"brands":[{id, name, models:[{id, name, family, shape, fields[], pairing_steps:[{text, image_key}]}]}]}`.
    Internal bookkeeping in catalogue.json (version, tier_hint, validated) stays on the hub."""
    return {"brands": [
        {"id": b["id"], "name": b["name"],
         "models": [{"id": m["id"], "name": m["name"], "family": m["family"], "shape": m["shape"],
                     "fields": list(m["fields"]),
                     "pairing_steps": [{"text": s["text"], "image_key": s["image_key"]} for s in m["pairing_steps"]]}
                    for m in b["models"]]}
        for b in load()["brands"]]}
