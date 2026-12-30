"""What the hub knows about each Bambu Lab MODEL, as data: its code, its serial prefix, its camera, its tools.

WHERE EVERY VALUE COMES FROM. Bambu Studio's own device definitions, `resources/printers/<model_id>.json` in
https://github.com/bambulab/BambuStudio (read at the v02.09.01.70 release, the first to carry the H3C). Each file
states `model_id` (the code the printer announces over SSDP as `DevModel.bambu.com`, and the code Bambu Studio's
machine profiles carry as `model_id`), `sn_prefix` (the first three characters of every serial of that model) and
`ipcam.liveview` (`local` = the TLS JPEG stream on port 6000; `remote` only = no port-6000 stream, which on X1 / H2 is
the RTSPS feed on port 322 with "LAN Mode Liveview" switched on).

Cross-checks that the table means what it says, made the same day:
* A Bambu A1 has serial `03900A000000042`: prefix `039`, which N2S.json gives as the A1's.
* `model_id` in the machine profiles matches: `Bambu Lab A1.json` says N2S, `H2D` O1D, `P2S` N7, `H3C` N10.
* Bambu's public error-text table answers for prefix `32X` (`e.bambulab.com/query.php?d=32X`, 4,441 messages) and
  every PrintTool message in it is about an H3C ("PrintTool 1".."PrintTool 9"), so `32X` is the H3C's prefix.

UNCERTAIN, and said so: that a shipping H3C announces `N10` over SSDP is inferred from the rule above (every other
model announces its `model_id`); no H3C has been seen on a network yet. A printer that announces something else is
still found by its serial prefix (`model_from_serial`), and failing both is shown as an unknown Bambu, never guessed.
"""
from __future__ import annotations

from typing import Any

#: SSDP `DevModel.bambu.com` / Bambu Studio `model_id` -> catalogue model id. Only codes whose model is in the
#: catalogue: a code with no catalogue entry stays unknown rather than being rounded to a neighbour.
MODEL_CODES: dict[str, str] = {
    "BL-P001": "x1-carbon", "BL-P002": "x1", "C13": "x1e", "C11": "p1p", "C12": "p1s", "N7": "p2s",
    "N2S": "a1", "N1": "a1-mini", "O1D": "h2d", "O1S": "h2s",
    # The H2C has two codes in Bambu Studio's printers folder, O1C and O1C2 (both "Bambu Lab H2C", prefix 31B); the
    # machine profile names O1C2. Previously, only O1C was here, so an O1C2 H2C was found as an unknown Bambu.
    "O1C": "h2c", "O1C2": "h2c",
    "N10": "h3c",
}

#: First three characters of the serial -> catalogue model id (Bambu Studio `sn_prefix`).
SERIAL_PREFIXES: dict[str, str] = {
    "00M": "x1-carbon", "00W": "x1", "03W": "x1e", "01S": "p1p", "01P": "p1s", "22E": "p2s",
    "039": "a1", "030": "a1-mini", "094": "h2d", "093": "h2s", "31B": "h2c", "32X": "h3c",
}

#: How each model's camera is read. `port6000`: the TLS JPEG stream (A1, A1 mini, P1). `rtsps`: H.264 over RTSP in
#: TLS on port 322, user `bblp`, the LAN access code as password, path `/streaming/live/1` (the X1's published LAN
#: liveview, which Bambu Studio's device files give the X1, H2 and H3C alike). A model not listed has no camera
#: the hub reads.
CAMERA_KIND: dict[str, str] = {
    "a1": "port6000", "a1-mini": "port6000", "p1p": "port6000", "p1s": "port6000",
    "h3c": "rtsps",
}
RTSPS_PORT = 322
RTSPS_PATH = "/streaming/live/1"


def model_from_code(code: str | None) -> str | None:
    return MODEL_CODES.get((code or "").strip())


def model_from_serial(serial: str | None) -> str | None:
    return SERIAL_PREFIXES.get((serial or "").strip()[:3].upper())


def catalogue_id(model: str | None) -> str | None:
    """A printer entry's `model` (a catalogue name such as "H3C", or an id such as "h3c") -> catalogue id, or None.
    Exact on the normalised name: "A1" is never "A1 mini"."""
    m = (model or "").strip().lower()
    if m.startswith("bambu lab "):
        m = m[len("bambu lab "):]
    m = m.replace(" ", "-")
    return m if m in set(MODEL_CODES.values()) else None


def camera_kind(model: str | None) -> str | None:
    return CAMERA_KIND.get(catalogue_id(model) or "")


def model_mismatch(model: str | None, serial: str | None) -> str | None:
    """A sentence when the serial says this is a different model from the one it was added as, else None. The serial
    is the printer's own word; the model was chosen by a person from a list."""
    said, serial_says = catalogue_id(model), model_from_serial(serial)
    if not said or not serial_says or said == serial_says:
        return None
    from .. import catalogue
    found = catalogue.find_model("bambu", None, serial_says) or {}
    return (f"This printer was added as a {model}, but its serial number says it is a "
            f"{found.get('name') or serial_says}. Remove it and add it again as the right model.")


# ---- the H3C's tools --------------------------------------------------------------------------------------------
#: The H3C's tools, by index 0-8. Bambu calls them "PrintTool 1".."PrintTool 9" on the screen and in its error texts,
#: so a tool's LABEL is its index plus one. Index 7 ("PrintTool 8") is the 2.85 mm TPU tool: Bambu Studio's
#: `Bambu Lab H3C 0.4 nozzle.json` gives `default_nozzle_volume_type` "TPU285" at position 7 and "Standard" at the
#: other eight, and CNC Kitchen's review (cnckitchen.com/blog/bambu-lab-h3c-review) says "tool number eight ... is
#: the 2.85 mm tool". Two independent sources agree.
H3C_TOOL_COUNT = 9
H3C_TPU_TOOL = 7


def tool_layout(model: str | None) -> list[dict[str, Any]] | None:
    """The tool rows a model is BUILT with, or None for a model with one nozzle (or one we have no layout for)."""
    if catalogue_id(model) != "h3c":
        return None
    return [{"index": i, "label": f"PrintTool {i + 1}",
             "filament_mm": 2.85 if i == H3C_TPU_TOOL else 1.75,
             "purpose": "TPU" if i == H3C_TPU_TOOL else None}
            for i in range(H3C_TOOL_COUNT)]
