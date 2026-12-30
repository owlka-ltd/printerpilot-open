#!/usr/bin/env python3
"""Re-measure `schema._MEASURED_SCOPES` against the OrcaSlicer installed on THIS Mac.

WHY THIS EXISTS. `scope` says which of the three preset files holds a setting, and the hub's runner needs it to
write a customer's change anywhere. The schema takes it from upstream's own option lists in `Preset.cpp` --
but 27 settings are real filament-printer print settings by upstream's own declaration (`init_fff_params`, no
`nocli`) and appear in none of those lists. `brim_ears`, `filament_colour`, `curr_bed_type` and both
wipe-tower positions are among them, and the runner refused the whole slice for every one.

So the answer is MEASURED instead of assumed: write the setting into a preset file, slice a 20 mm cube, and
read Orca's own `--export-settings` back. If Orca carries the value, that placement works; if it drops or
recalculates it, nothing does and the setting stays honestly unchangeable.

ON LICENCING (`docs/POLICY-LICENCES.md`). This GENERATES from the customer's own OrcaSlicer rather than
vendoring a table copied out of upstream's source, which is the direction that document asks for. The output
is a map of our own key names to one of three preset-file names -- a measurement of behaviour, carrying none
of Orca's wording. It stays on the HUB; nothing derived from Orca goes into the iPhone app.

    python3 hub/scripts/probe_unscoped_settings.py                 # probe and print the table
    python3 hub/scripts/probe_unscoped_settings.py --json out.json # and the full per-key evidence

Needs the real OrcaSlicer app and its bundled profiles. Takes a few seconds per setting.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HUB))

from printerpilot_hub.slicer import runner                      # noqa: E402
from printerpilot_hub.slicer.profiles import ProfileStore, default_root  # noqa: E402
from printerpilot_hub.slicer.service import bundled_schema_path  # noqa: E402

# The presets probed against. Any complete machine+process+filament trio answers the question, because `scope`
# is a property of Orca's configuration system rather than of one printer; this trio is the one the result in
# `schema._MEASURED_SCOPES` was measured with.
VENDOR = "Snapmaker"
PRESETS = {"machine": "Snapmaker U1 (0.4 nozzle)",
           "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
           "filament": "Snapmaker PLA @U1"}
ORDER = ("process", "filament", "machine")


def cube_stl(path: Path, side: float = 20.0) -> Path:
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
            (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for i in t:
                f.write(struct.pack("<3f", *[c * side for c in v[i]]))
            f.write(b"\0\0")
    return path


def sample_value(key: str, schema: dict, resolved: dict):
    """A value of the right SHAPE for the key's declared type, taken from the schema's own facts -- its type,
    its minimum, its choices. Never a literal chosen here: a value upstream would reject would make a settable
    setting look unsettable. Returns None when the schema cannot say (an enum with no choices).

    TWO WAYS THIS PROBE CAN LIE, and both have happened:

    1. THE WRONG SHAPE. `flush_volumes_matrix` holds one number per filament pair -- 16 on a four-tool U1 --
       and a probe that sent a 1-element list got a 16-element one back, which read as "Orca ignored me" when
       Orca had simply normalised a malformed value. So the WIDTH comes from what Orca actually reports.
    2. A VALUE ORCA WOULD HAVE CHOSEN ANYWAY. If the sample happens to equal the current value, an echo
       proves nothing: a setting Orca ignores echoes it just the same. So the sample is forced to DIFFER from
       the resolved value (`_distinct_from`), and an echo is then real evidence.
    """
    d = schema[key]
    t, lo, hi = d["type"], d.get("min"), d.get("max")
    cur = resolved.get(key)
    width = len(cur) if isinstance(cur, list) and cur else 1
    if t == "coBool":
        return "1"
    if t == "coBools":
        return ["1"] * width
    if t in ("coEnum", "coEnums"):
        ev = d.get("enum_values") or []
        if not ev:
            return None
        return ev[-1] if t == "coEnum" else [ev[-1]] * width
    if t in ("coFloat", "coPercent", "coFloatOrPercent"):
        base = lo if lo is not None else 1.0
        return str(min(base, hi) if hi is not None else base)
    if t in ("coFloats", "coPercents"):
        return [str(lo if lo is not None else 1.0)] * width
    if t == "coInt":
        return str(int(lo) if lo is not None else 1)
    if t == "coInts":
        return [str(int(lo) if lo is not None else 1)] * width
    if t == "coString":
        return "x"
    if t == "coStrings":
        return ["x"] * width
    if t == "coPoint":
        return "10,10"
    if t == "coPoints":
        return ["10x10", "20x20"]
    return None


def _distinct_from(value, current, schema_def):
    """Nudge a numeric sample so it cannot equal what Orca already has. Returns `value` unchanged when it
    already differs, or when the type has no room to move (a bool with the other state taken is still a valid
    probe because there are only two). None means no usable sample."""
    if current is None or not same(value, current):
        return value
    lo, hi = schema_def.get("min"), schema_def.get("max")
    numeric = ("coFloat", "coFloats", "coInt", "coInts", "coPercent", "coPercents", "coFloatOrPercent")
    if schema_def["type"] == "coBool":
        return "0" if str(current) in ("1", "true") else "1"
    if schema_def["type"] == "coBools":
        flip = "0" if str(current[0]) in ("1", "true") else "1"
        return [flip] * len(current)
    if schema_def["type"] in numeric:
        def bump(x: str) -> str:
            try:
                n = float(str(x).rstrip("%")) + 1
            except ValueError:
                return x
            if hi is not None and n > hi:
                n = (lo if lo is not None else 0)
            return str(int(n) if n == int(n) else n)
        return [bump(x) for x in current] if isinstance(current, list) else bump(current)
    if schema_def["type"] in ("coEnum", "coEnums"):
        ev = schema_def.get("enum_values") or []
        other = [e for e in ev if not same(e, current if not isinstance(current, list) else current[0])]
        if not other:
            return value
        return other[0] if schema_def["type"] == "coEnum" else [other[0]] * len(current)
    if schema_def["type"] in ("coString", "coStrings"):
        mark = "probe"
        return [mark] * len(current) if isinstance(current, list) else mark
    return value


def same(a, b) -> bool:
    def one(x, y) -> bool:
        try:
            return float(str(x).rstrip("%")) == float(str(y).rstrip("%"))
        except ValueError:
            return str(x) == str(y)
    la = a if isinstance(a, list) else [a]
    lb = b if isinstance(b, list) else [b]
    return len(la) == len(lb) and all(one(x, y) for x, y in zip(la, lb))


def slice_with(tmp: Path, store: ProfileStore, orca: str, into: str | None, inject: dict, tag: str):
    """One real slice with `inject` written into the `into` preset file. -> (exit code, resolved settings|None)"""
    files = {}
    for kind, name in PRESETS.items():
        p = store.resolve(VENDOR, kind, name)
        d = dict(p.settings)
        d.update({"from": "system", "type": kind, "name": p.name})
        if kind == into:
            d.update(inject)
        files[kind] = tmp / f"{tag}-{kind}.json"
        files[kind].write_text(json.dumps(d))
    exported = tmp / f"{tag}-exported.json"
    cmd = [orca, "--datadir", str(tmp / "orca-data"),
           "--load-settings", f"{files['machine']};{files['process']}",
           "--load-filaments", str(files["filament"]),
           "--slice", "0", "--export-settings", str(exported),
           "--outputdir", str(tmp / f"out-{tag}"), "--logfile", str(tmp / f"{tag}.log"),
           str(tmp / "cube.stl")]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return p.returncode, (json.loads(exported.read_text()) if exported.is_file() else None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", type=Path, default=None, help="write the full per-key evidence here")
    ap.add_argument("--include-measured", action="store_true",
                    help="also re-probe the keys that already carry a measured scope, so the whole of "
                         "`_MEASURED_SCOPES` is reproduced rather than only what is still unplaced")
    a = ap.parse_args(argv)

    orca = runner.orca_binary()
    if not (os.path.isfile(orca) and os.access(orca, os.X_OK)):
        print(f"error: OrcaSlicer is not at {orca}", file=sys.stderr)
        return 2
    if not (default_root() / f"{VENDOR}.json").is_file():
        print(f"error: {VENDOR}'s bundled profiles are not under {default_root()}", file=sys.stderr)
        return 2

    schema = json.load(open(bundled_schema_path()))["keys"]
    tmp = Path(tempfile.mkdtemp(prefix="pp-probe-"))
    cube_stl(tmp / "cube.stl")
    store = ProfileStore()

    # The baseline answers two things at once: that this trio slices at all, and which settings Orca already
    # reports a value for (so a list-typed sample is the right length).
    rc, resolved = slice_with(tmp, store, orca, None, {}, "base")
    if resolved is None:
        print(f"error: the baseline slice did not produce a settings dump (exit {rc})", file=sys.stderr)
        return 1
    preset_held = set()
    for kind, name in PRESETS.items():
        preset_held |= set(store.resolve(VENDOR, kind, name).settings)

    # Exactly the set the hub cannot place: a print setting by upstream's declaration, held by no preset file,
    # and given no scope by upstream's own option lists. With --include-measured, the keys this table has
    # already placed are put back in, so the run reproduces the whole table instead of only its gaps -- and a
    # key whose verdict has CHANGED since it was measured shows up as such.
    from printerpilot_hub.slicer.schema import _MEASURED_SCOPES
    already = set(_MEASURED_SCOPES) if a.include_measured else set()
    targets = sorted(k for k, d in schema.items()
                     if d.get("editable") and d.get("settable", True) and k not in preset_held
                     and (not d.get("scope") or (k in already and d.get("scope_source") == "measured")))
    print(f"probing {len(targets)} settable settings"
          f"{' (including the ones already measured)' if a.include_measured else ' that upstream files under no preset'}\n",
          flush=True)

    out: dict[str, dict] = {}
    for key in targets:
        value = sample_value(key, schema, resolved)
        if value is not None:
            # Must differ from what Orca already has, or an echo proves nothing. See `sample_value`.
            value = _distinct_from(value, resolved.get(key), schema[key])
        if value is None:
            out[key] = {"verdict": "no_sample_value",
                        "note": "the schema has no readable choices for this enum, so nothing can be sent"}
            print(f"  {key:42s} -> no_sample_value", flush=True)
            continue
        record: dict = {"verdict": "no_placement_works", "value": value, "tried": {}}
        order = ("filament",) + ORDER if key.startswith("filament_") else ORDER
        for kind in dict.fromkeys(order):
            code, got = slice_with(tmp, store, orca, kind, {key: value}, "probe")
            if got is None:
                record["tried"][kind] = f"orca_refused_exit_{code}"
                continue
            here = got.get(key)
            if here is not None and same(here, resolved.get(key)) and not same(value, here):
                # Orca gave back exactly what it had before, having been sent something else: it ignored us.
                record["tried"][kind] = "ignored_kept_its_own_value"
                continue
            if here is not None and same(value, here):
                record["tried"][kind] = "applied"
                record["verdict"] = "settable"
                record["scope"] = kind
                break
            record["tried"][kind] = "dropped" if here is None else f"changed_to_{here!r}"
        out[key] = record
        print(f"  {key:42s} -> {record['verdict']:20s} scope={record.get('scope')}", flush=True)

    good = {k: v["scope"] for k, v in out.items() if v["verdict"] == "settable"}
    print("\n" + "=" * 78)
    for verdict, n in collections.Counter(v["verdict"] for v in out.values()).most_common():
        print(f"{n:5d}  {verdict}")
    print("\nPaste into `_MEASURED_SCOPES` in printerpilot_hub/slicer/schema.py:\n")
    print("_MEASURED_SCOPES = {")
    for k in sorted(good):
        print(f'    "{k}": "{good[k]}",')
    print("}")
    # A key the table already places but that this run cannot: the loudest possible output, because it means
    # the committed table is now claiming something this Orca does not do.
    changed = [(k, _MEASURED_SCOPES[k], out[k].get("scope"))
               for k in sorted(already & set(out))
               if out[k].get("scope") != _MEASURED_SCOPES[k]]
    if changed:
        print("\n*** THE COMMITTED TABLE DISAGREES WITH THIS ORCA ***")
        for k, was, now in changed:
            print(f"    {k}: _MEASURED_SCOPES says {was!r}, this run says {now!r}")
        print("    Trust this run, not the table, and correct `_MEASURED_SCOPES`.")
    unsettable = sorted(k for k, v in out.items() if v["verdict"] != "settable")
    if unsettable:
        print(f"\nNOT settable anywhere, so deliberately absent above ({len(unsettable)}):")
        for k in unsettable:
            print(f"    {k}: {out[k]['tried'] if 'tried' in out[k] else out[k].get('note')}")
    if a.json:
        a.json.write_text(json.dumps(out, indent=1, sort_keys=True))
        print(f"\nfull evidence -> {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
