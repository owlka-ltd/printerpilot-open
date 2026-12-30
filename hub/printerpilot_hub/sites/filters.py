"""The contract's filter parameters -> each site's own, and the filter schema each site can REALLY apply.

THE RULE (contract, "Model sites, native"): a filter a site cannot do is ABSENT from its schema, never faked. If a client
sends one anyway it is not applied and the answer's `notes` says so in a sentence, so nothing is silently ignored.

"WORKS ON MY PRINTERS" is a name match, never a guess, and only where it is worth having:
  * Printables: NOT OFFERED. Printables' printer filter matches only models carrying a G-code for that exact printer:
    "vase" + SV08 Max gave none. Fit is computed by PrinterPilot instead (`fit.py`, `/fits`), and the filter Printables
    really has is offered as what it is: "Has a ready-made print file" (`ready_file=1` -> `filesType: [GCODE]`). The
    printer ids are still matched (Sovol SV08 Max = 790, Snapmaker U1 = 787, Bambu Lab A1 = 711) for `/v1/sites` and the
    profile matches.
  * MakerWorld: only Bambu Lab printers are in its filter (`devModelNames`, A1 = N2S), matched on the model name inside
    its "Bambu" group. A printer it does not list (an SV08 Max and U1) becomes "has a print profile with his nozzle"
    (`isPrintable=true` + `nozzleDiameters`), and the answer says that in `notes`. If even one chosen printer is not on
    MakerWorld's list, the Bambu codes are dropped too: MakerWorld ANDs its filters, so keeping them would hide every
    model that only has profiles PrinterPilot could adapt for the other printer.

THREAT MODEL: accidents (a typo'd parameter, an empty printer list, a site list that changed). Values outside a
filter's options are dropped with a note, never passed through to the site.
"""
from __future__ import annotations

from typing import Any

from . import makerworld as mw
from .common import licence_code, norm

COLOURS = {"single": "false", "multi": "true"}
MW_TAGS = ["featured", "exclusive", "cb", "ms", "custom", "param"]
MW_LICENCES = ["CC0", "BY", "BY-SA", "BY-ND", "BY-NC", "BY-NC-SA", "BY-NC-ND", "Standard Digital File License"]
MATERIAL_ALIASES = {"tpu": "flex", "tpe": "flex", "petg": "pet", "pctg": "pet"}


def _csv(q: dict[str, Any], key: str) -> list[str]:
    v = q.get(key)
    if v is None:
        return []
    parts = v if isinstance(v, list) else str(v).split(",")
    return [p.strip() for p in parts if str(p).strip()]


def _int(q: dict[str, Any], key: str) -> int | None:
    try:
        v = int(float(str(q.get(key))))
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def match_printables_printer(p: dict[str, Any], site_printers: list[dict[str, str]]) -> dict[str, str] | None:
    want = {norm(f"{p.get('brand', '')} {p.get('model', '')}"), norm(p.get("name"))}
    want.discard("")
    for sp in site_printers:
        if norm(sp.get("name")) in want:
            return sp
    return None


def match_makerworld_printer(p: dict[str, Any], bambu: list[dict[str, str]]) -> dict[str, str] | None:
    if not norm(p.get("brand")).startswith("bambu") and not norm(p.get("name")).startswith("bambu"):
        return None
    model = norm(p.get("model")) or norm(str(p.get("name") or "").lower().replace("bambu lab", "").replace("bambu", ""))
    for b in bambu:
        if norm(b["name"]) == model:
            return b
    return None


def my_printers(entries: list[dict[str, Any]], *, printables_printers: list[dict[str, str]] | None,
                bambu: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    """His printers, each with the id the site uses for it (None when the site does not list it)."""
    bambu = bambu if bambu is not None else mw.bambu_printers()
    out = []
    for e in entries:
        m = match_makerworld_printer(e, bambu)
        pr = match_printables_printer(e, printables_printers or []) if printables_printers is not None else None
        out.append({"id": e["id"], "name": e.get("name") or e["id"], "brand": e.get("brand") or "", "model": e.get("model") or "",
                    "nozzle_mm": e.get("nozzle_mm"), "makerworld": m["code"] if m else None,
                    "makerworld_name": m["name"] if m else None,
                    "printables": pr["id"] if pr else None, "printables_name": pr["name"] if pr else None})
    return out


def public_printer(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in ("id", "name", "nozzle_mm", "makerworld", "printables")}


# ---------------------------------------------------------------------------------------------- schemas
def _range(fid: str, title: str, unit: str, lo: int, hi: int) -> dict[str, Any]:
    return {"id": fid, "title": title, "kind": "range", "options": [], "min": lo, "max": hi, "unit": unit}


def schema(site: str, *, printers: list[dict[str, Any]], licences: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    mine = [{"id": p["id"], "title": p["name"]} for p in printers]
    if site in ("thingiverse", "myminifactory"):
        # These two searches filter by none of his printer, nozzle, time or weight (their models are mostly bare STLs with no
        # sliced file), so only what their APIs really apply is offered: featured models.
        return [{"id": "tag", "title": "Model tag", "kind": "chips", "options": [{"id": "featured", "title": "Featured"}]}]
    if site == "makerworld":
        return [
            {"id": "printers", "title": "Works on my printers", "kind": "printers", "options": mine},
            {"id": "nozzle", "title": "Nozzle", "kind": "chips", "options": [{"id": n, "title": f"{n} mm"} for n in ("0.2", "0.4", "0.6", "0.8")]},
            {"id": "colour", "title": "Colour", "kind": "single", "options": [{"id": "single", "title": "Single colour"}, {"id": "multi", "title": "Multi-colour"}]},
            _range("time", "Print time", "min", 0, 4320),
            _range("weight", "Weight", "g", 0, 2000),
            {"id": "licence", "title": "Licence", "kind": "chips",
             "options": [{"id": c, "title": "Public domain" if c == "CC0" else c} for c in MW_LICENCES]},
            {"id": "tag", "title": "Model tag", "kind": "chips",
             "options": [{"id": t, "title": n} for t, n in zip(MW_TAGS, ("Featured", "Exclusive", "CyberBrick", "Maker's Supply", "Customizable", "Parametric"))]},
        ]
    lic_opts, seen = [], set()
    for lic in licences or []:
        if lic.get("code") and lic["code"] not in seen:
            seen.add(lic["code"])
            lic_opts.append({"id": lic["code"], "title": "Public domain" if lic["code"] == "CC0" else lic["code"]})
    out = [
        {"id": "ready_file", "title": "Has a ready-made print file", "kind": "toggle", "options": []},   # sent as ready_file=1
        {"id": "nozzle", "title": "Nozzle", "kind": "chips", "options": [{"id": n, "title": f"{n} mm"} for n in ("0.25", "0.4", "0.6", "0.8")]},
        _range("time", "Print time", "min", 0, 4320),
        _range("weight", "Weight", "g", 0, 2000),
        {"id": "my_filament", "title": "Uses my filament", "kind": "filament", "options": [{"id": "material", "title": "Filament type"}]},
        {"id": "tag", "title": "Model tag", "kind": "chips", "options": [{"id": "featured", "title": "Featured"}]},
        {"id": "free", "title": "Free only", "kind": "single", "options": [{"id": "1", "title": "Hide paid and Club models"}]},
    ]
    if lic_opts:
        out.insert(4, {"id": "licence", "title": "Licence", "kind": "chips", "options": lic_opts})
    return out


# ---------------------------------------------------------------------------------------------- translation
def makerworld_params(q: dict[str, Any], printers: list[dict[str, Any]]) -> tuple[dict[str, str], list[str]]:
    """Contract query -> `design2` query parameters, plus notes for anything not applied or approximated."""
    out: dict[str, str] = {}
    notes: list[str] = []
    nozzles = [n for n in _csv(q, "nozzle") if n in ("0.2", "0.4", "0.6", "0.8")]
    chosen = _csv(q, "printers")
    if chosen:
        byid = {p["id"]: p for p in printers}
        unknown = [c for c in chosen if c not in byid]
        if unknown:
            notes.append(f"Not one of your printers, so not applied: {', '.join(unknown)}.")
        sel = [byid[c] for c in chosen if c in byid]
        off = [p for p in sel if not p.get("makerworld")]
        if sel and not off:
            out["devModelNames"] = ",".join(p["makerworld"] for p in sel)
        elif off:
            out["isPrintable"] = "true"
            for p in off:
                nz = p.get("nozzle_mm")
                if isinstance(nz, (int, float)) and f"{float(nz):g}" in ("0.2", "0.4", "0.6", "0.8") and f"{float(nz):g}" not in nozzles:
                    nozzles.append(f"{float(nz):g}")
            names = " or ".join(p["name"] for p in off)
            notes.append(f"MakerWorld has no {names} profiles; showing models with a print profile PrinterPilot can adapt.")
    if nozzles:
        out["nozzleDiameters"] = ",".join(nozzles)
    colour = str(q.get("colour") or "")
    if colour in COLOURS:
        out["multiColor"] = COLOURS[colour]
    tmin, tmax = _int(q, "time_min"), _int(q, "time_max")
    if tmin is not None or tmax is not None:
        out["print_duration"] = f"{tmin if tmin is not None else '-'},{tmax if tmax is not None else '-'}"
    wmin, wmax = _int(q, "weight_min"), _int(q, "weight_max")
    if wmin is not None or wmax is not None:
        out["total_weight"] = f"{wmin if wmin is not None else '-'},{wmax if wmax is not None else '-'}"
    lics = []
    for c in _csv(q, "licence"):
        code = "Standard Digital File License" if licence_code(c) == "SDFL" else (licence_code(c) or c)
        if code in MW_LICENCES:
            lics.append(code)
        else:
            notes.append(f"MakerWorld has no licence filter for {c}, so it was not applied.")
    if lics:
        out["licenses"] = ",".join(dict.fromkeys(lics))
    tags = [t for t in _csv(q, "tag") if t in MW_TAGS]
    if tags:
        out["model_tag"] = ",".join(tags)
    if q.get("my_filament"):
        notes.append("MakerWorld filters by your filament only through its own My Filaments, which needs your MakerWorld sign-in, so it was not applied.")
    if str(q.get("free") or "") in ("1", "true"):
        notes.append("MakerWorld has no free-only filter, so it was not applied.")
    return out, notes


def printables_vars(q: dict[str, Any], printers: list[dict[str, Any]], *, licences: list[dict[str, Any]] | None,
                    materials: list[dict[str, str]] | None, my_filaments: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """Contract query -> GraphQL variables for `searchPrints3` / `morePrints`, plus notes."""
    v: dict[str, Any] = {}
    notes: list[str] = []
    gcode_only = str(q.get("ready_file") or "") in ("1", "true")
    if _csv(q, "printers"):
        notes.append("Printables cannot filter by your printers; each model's page shows whether it fits them.")
    nz = []
    for n in _csv(q, "nozzle"):
        try:
            nz.append(float(n))
        except ValueError:
            pass
    if nz:
        v["nozzleDiameters"] = nz
        gcode_only = True
    tmin, tmax = _int(q, "time_min"), _int(q, "time_max")
    if tmin is not None or tmax is not None:
        v["printDuration"] = {"intervalFrom": round(tmin / 60, 2) if tmin is not None else None,
                              "intervalTo": round(tmax / 60, 2) if tmax is not None else None}
        gcode_only = True
    wmin, wmax = _int(q, "weight_min"), _int(q, "weight_max")
    if wmin is not None or wmax is not None:
        v["weight"] = {"intervalFrom": wmin, "intervalTo": wmax}
        gcode_only = True
    if gcode_only:
        v["filesType"] = ["GCODE"]                 # what the site itself sends with these: they are G-code properties
    want = _csv(q, "licence")
    if want:
        codes = {("SDFL" if licence_code(c) == "SDFL" else (licence_code(c) or c)) for c in want}
        codes = {"Standard Digital File License" if c == "SDFL" else c for c in codes}
        ids = [lic["site_id"] for lic in licences or [] if lic.get("code") in codes]
        if ids:
            v["licenses"] = ids
        else:
            notes.append("None of those licences is one Printables offers, so the licence filter was not applied.")
    tags = _csv(q, "tag")
    if "featured" in tags:
        v["featured"] = True
    if [t for t in tags if t != "featured"]:
        notes.append("Printables has only a Featured tag filter; the other tags were not applied.")
    if str(q.get("free") or "") in ("1", "true"):
        v["paid"] = "free"
    if q.get("colour"):
        notes.append("Printables has no single/multi-colour filter, so it was not applied.")
    mf = str(q.get("my_filament") or "")
    if mf:
        site = {norm(m["name"]): m["id"] for m in materials or []}
        ids = []
        for f in my_filaments:
            key = norm(f.get("material"))
            key = MATERIAL_ALIASES.get(key, key)
            hit = site.get(key) or next((sid for name, sid in site.items() if name and key.startswith(name)), None)
            if hit and int(hit) not in ids:
                ids.append(int(hit))
        if ids:
            v["materialIds"] = ids
        else:
            notes.append("None of your loaded filament types is on Printables' material list, so that filter was not applied.")
        if mf in ("colour", "both"):
            notes.append("Printables cannot filter by colour; only the filament type was used.")
    return v, notes
