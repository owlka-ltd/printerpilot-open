"""The Mac app obeys the same rule as the phone: wherever it shows a print or a file, a picture of it sits beside it.

WHAT THIS IS: a tripwire over `desktop/src/*.tsx`. Each React component (a top-level `function Name(`) that prints a file or
print name in JSX must contain `<Picture`, or be listed in EXEMPT with its reason.

WHAT IT CANNOT SEE, said plainly: it matches the field names this app uses for a file or print name (`row.title`,
`e.name`, `jobTitle`, ...). A component that names its field something else is invisible to it, and it does not know
the picture is beside the right file. The EXEMPT list can only shrink: an entry whose component now has a picture (or no
longer shows a name) FAILS this test, and the ceiling below has to be edited, visibly, to grow it.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "desktop" / "src"

# A JSX expression that prints a file/print name. The names are this app's own for them.
_TOKEN = r"(?:row\.title|detail\.title|e\.name|p\.job_title|d\.jobTitle|r\.name|m\.name|row\.name|\w+\.file(?:Name)?)\b"
# Only a JSX CHILD counts (a line that is just `{expr}`, or `>{expr}<`): a `{...}` block of code that happens to mention
# `row.name` is not something the customer sees.
SHOWS = re.compile(rf"(?:^\s*\{{[^{{}}]*\b{_TOKEN}[^{{}}]*\}}\s*$|>\s*\{{[^{{}}]*\b{_TOKEN}[^{{}}]*\}}\s*<)", re.M)

EXEMPT_CEILING = 4
EXEMPT = {
    "Models.tsx::Models": "A Library model in the list has no path or picture address in what the Rust side hands the screen (ModelChoice is id, name, format, detail), so there is nothing to ask the hub for; adding the address is a change in modelwork.rs.",
    "SlicerSettings.tsx::Row": "Not a print or a model: `row.title` is a slicer SETTING's name (\"Layer height\"), one row of the phone's SlicerSettingsView. The file being sliced is pictured by the sheet the Slice section sits in (the Files file sheet, Make, the 3D viewer); the tripwire matches the field name only (2026-10-23, desktop slice 12b).",
    "Workbench.tsx::VariablesCard": "Not a print or a model: `r.name` is a CAD VARIABLE's name (\"width\", \"wall\"), one row of the design's variables table added in #379 (e11533f7, constrained sketch editor and CAD variables). The design itself is pictured by the workbench around the card; the tripwire matches the field name only.",
    "PrinterSource.tsx::PrinterSource": "Not a print or a model: the names it shows are a Klipper macro (`m.name`) and the maker's firmware repository (`r.name`), the phone's PrinterSourceView. There is no file of a print to picture; the tripwire matches the field names only (2026-10-23, desktop slice 5).",
}


def components(text: str):
    """(name, body) for every top-level `function Name(` ... matching brace."""
    out = []
    for m in re.finditer(r"^(?:export\s+)?(?:default\s+)?function\s+(\w+)\s*\(", text, re.M):
        i = text.index("{", text.index(")", m.end()) if False else m.end())
        # skip a destructured-parameter object: find the body brace after the closing paren of the params
        depth, j = 0, m.end() - 1
        while j < len(text):
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        k = text.index("{", j)
        # a return type like `): JSX.Element {` has no braces; a type with braces would break this, and none here has one
        depth, e = 0, k
        while e < len(text):
            if text[e] == "{":
                depth += 1
            elif text[e] == "}":
                depth -= 1
                if depth == 0:
                    break
            e += 1
        out.append((m.group(1), text[m.start():e + 1]))
    return out


def unpictured(sources: dict[str, str]) -> set[str]:
    found = set()
    for fname, text in sources.items():
        for name, body in components(text):
            if SHOWS.search(body) and "<Picture" not in body:
                found.add(f"{fname}::{name}")
    return found


def real() -> dict[str, str]:
    return {p.name: p.read_text() for p in sorted(SRC.glob("*.tsx"))}


def test_every_component_that_shows_a_file_shows_its_picture_or_is_exempt():
    found = unpictured(real())
    assert not (found - set(EXEMPT)), (
        f"these show a print or file with no <Picture> beside it: {sorted(found - set(EXEMPT))}. "
        "Add <Picture of={...} />; do NOT add an exemption.")
    stale = set(EXEMPT) - found
    assert not stale, f"these exemptions are satisfied now (or the component is gone): DELETE them: {sorted(stale)}"


def test_the_exemption_list_can_only_shrink():
    assert len(EXEMPT) <= EXEMPT_CEILING
    for key, why in EXEMPT.items():
        assert len(why.split()) > 12, f"{key}: an exemption needs an honest reason in words"


def test_the_scanner_flags_a_bare_name_and_passes_a_pictured_one():
    """So a green real-tree result cannot be the scanner finding nothing."""
    bare = "function Row({ row }) {\n  return <div>{row.title}</div>\n}\n"
    good = "function Row({ row }) {\n  return <div><Picture of={{ print: row.printId }} />{row.title}</div>\n}\n"
    two = ("function A({ row }) {\n  return <div><Picture of={{ print: 'x' }} />{row.title}</div>\n}\n"
           "function B({ e }) {\n  return <div>{e.name}</div>\n}\n")
    assert unpictured({"X.tsx": bare}) == {"X.tsx::Row"}
    assert unpictured({"X.tsx": good}) == set()
    assert unpictured({"X.tsx": two}) == {"X.tsx::B"}, "one picture in a file does not excuse its other component"


def test_the_picture_component_asks_only_for_the_hubs_picture_routes():
    """Picture.tsx builds hub picture addresses; the Rust side allowlists them (hub.rs `picture_address_ok`)."""
    text = (SRC / "Picture.tsx").read_text()
    for route in ("/v1/prints/", "/v1/printers/", "/v1/queue/"):
        assert route in text
    # A camera frame is never a row picture any more: it is turned into the neutral placeholder, and there is no camera badge. MUTANT:
    # delete the `source === 'camera'` guard in openFullSize.ts or put the badge back.
    guard = (SRC / "openFullSize.ts").read_text()
    assert "source === 'camera'" in guard, "a camera frame must never be a row picture"
    assert "camera-mark" not in text, "the camera badge is gone: a camera frame is not shown at all"
