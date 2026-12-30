#!/usr/bin/env python3
"""Write data/orca-object-keys-<tag>.json from upstream OrcaSlicer ``src/libslic3r/PrintConfig.hpp``.

Key NAMES only (facts): the ``PrintObjectConfig`` and ``PrintRegionConfig`` blocks of the
``PRINT_CONFIG_CLASS_DEFINE`` macros, which are Orca's own split of "one object may carry this" and "one object or
one height range may carry this". Run against v2.4.2 it reproduces the bundled 2.4.2 file byte for byte.

KNOWN QUIRK, kept on purpose so both versions are made the same way: a commented-out line inside a block is counted.
In both v2.4.2 and v2.5.1 that adds exactly two object keys upstream has commented out of PrintObjectConfig,
``adaptive_layer_height`` and ``independent_support_layer_height``.

    python hub/scripts/orca_object_keys_gen.py PrintConfig.hpp v2.5.1 \\
        hub/printerpilot_hub/slicer/data/orca-object-keys-v2.5.1.json
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

NOTE = ("Key NAMES only (facts). object = PrintObjectConfig: a setting one object can carry. region = "
        "PrintRegionConfig: a setting one object or one height range can carry. Anything else is a whole-plate "
        "setting that Orca reads from the print preset only.")


def block_keys(src: str, cls: str) -> list[str]:
    m = re.search(r"PRINT_CONFIG_CLASS_DEFINE\(\s*" + cls + r"\s*,(.*?)\n\)", src, re.S)
    if not m:
        raise SystemExit(f"no PRINT_CONFIG_CLASS_DEFINE({cls}) block found")
    body = m.group(1)   # commented-out lines are kept: the 2.4.2 file was made that way (see module doc)
    return sorted(set(re.findall(r"\(\(\s*ConfigOption\w+(?:<[^>]*>)?\s*,\s*(\w+)\s*\)\)", body)))


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    hpp, tag, out = Path(argv[0]), argv[1], Path(argv[2])
    raw = hpp.read_bytes()
    src = raw.decode("utf-8", "replace")
    doc = {
        "orca_tag": tag,
        "source": f"OrcaSlicer src/libslic3r/PrintConfig.hpp at tag {tag} (PRINT_CONFIG_CLASS_DEFINE blocks)",
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "note": NOTE,
        "object": block_keys(src, "PrintObjectConfig"),
        "region": block_keys(src, "PrintRegionConfig"),
    }
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"object {len(doc['object'])}, region {len(doc['region'])} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
