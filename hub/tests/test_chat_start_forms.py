"""The hub never SENDS a raw print-START form from a conversation (`forbidden_reason` is the backstop).

Not a ban: a start is steered to `propose_print_start` and confirmed on the app's own start screen. What this file pins
is that no raw start LINE, in any spelling the drivers emit, goes straight to the printer. The routing itself is pinned
in `test_chat_start_proposal.py`.

The forms are DERIVED from the drivers' own output and source, not copied: `script_for`, `build_message`
and `tool_map` are asked what they actually emit, and their source is scanned for identifiers in the known
families. WHAT THIS DOES NOT COVER: a start form whose name is in none of the families in `start_forms.py`
is not found by the source scan. It guards extensions of known families and reuse of them by a new driver.
"""
import re
from pathlib import Path

import pytest

import printerpilot_hub
from printerpilot_hub import start_forms, tool_map
from printerpilot_hub.chat import printer_tools
from printerpilot_hub.chat.runner import allowlist_note
from printerpilot_hub.drivers import bambu, moonraker

PKG = Path(printerpilot_hub.__file__).parent
DRIVER_SOURCES = [PKG / "drivers" / "moonraker.py", PKG / "drivers" / "bambu.py", PKG / "tool_map.py"]

# The families written out literally (NOT read from start_forms), so deleting one there fails here.
EXPECT_PREFIXES = ("SDCARD_PRINT_FILE",)
EXPECT_FRAGMENTS = ("PRINT_START", "START_PRINT", "PROJECT_FILE")
EXPECT_WORDS = {"M23", "M24", "M32"}


def refused(line):
    return printer_tools.forbidden_reason("gcode", {"line": line}) is not None


def test_the_families_are_exactly_these():
    assert start_forms.START_PREFIXES == EXPECT_PREFIXES
    assert start_forms.START_FRAGMENTS == EXPECT_FRAGMENTS
    assert set(start_forms.START_WORDS) == EXPECT_WORDS


@pytest.mark.parametrize("line", [
    "SDCARD_PRINT_FILE FILENAME=a.gcode",
    "sdcard_print_file filename=a.gcode",
    'SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="a.gcode" MAP_TABLE="[[0,1]]"',
    "HTTP_PRINT_START FILE=a.gcode",
    "PRINT_START",
    "START_PRINT",
    "M23 a.gcode", "M24", "M32 a.gcode",
    "m24",
    "G28\nM24",
    "M117 hi; SDCARD_PRINT_FILE FILENAME=a",
    "project_file",
    "BAMBU_PROJECT_FILE FILE=a.3mf AMS=none",
    "SDCARD_PRINT_FILE_SOMETHING_NEW",
])
def test_start_lines_are_refused(line):
    assert refused(line), line


@pytest.mark.parametrize("action", ["print_start", "start_print", "sdcard_print_file", "project_file", "M24"])
def test_actions_named_like_a_start_are_refused(action):
    assert printer_tools.forbidden_reason(action, {}) is not None


@pytest.mark.parametrize("line", ["M117 Starting soon", "M104 S200", "M240", "G1 X1", "M2", "M230", "SET_FAN_SPEED FAN=part SPEED=0.5"])
def test_ordinary_lines_are_not_swept_up(line):
    assert not refused(line), line


def test_every_family_has_its_own_literal_case():
    """Each family refuses on its own, so removing exactly one is visible. MUTATION per family: remove it from start_forms."""
    assert start_forms.is_start_word("SDCARD_PRINT_FILE_X")
    assert start_forms.is_start_word("XPRINT_STARTX")
    assert start_forms.is_start_word("START_PRINTER")
    assert start_forms.is_start_word("MY_PROJECT_FILE")
    for w in EXPECT_WORDS:
        assert start_forms.is_start_word(w)


# ---- derived from the drivers --------------------------------------------------------------------------
def _moonraker_start_line():
    d = moonraker.MoonrakerDriver.__new__(moonraker.MoonrakerDriver)
    return d.script_for("start", {"file": "a.gcode"})[0]


def test_the_line_the_moonraker_driver_builds_for_start_is_refused():
    line = _moonraker_start_line()
    assert line.startswith("HTTP_PRINT_START"), line   # if the driver renames it, this says so
    assert refused(line)


def test_the_line_tool_map_builds_for_a_mapped_start_is_refused():
    src = (PKG / "tool_map.py").read_text()
    m = re.search(r'return f"(SDCARD_PRINT_FILE_WITH_PARAMETERS)', src)
    assert m, "tool_map no longer builds the mapped start line where this test looks"
    assert refused(m.group(1) + ' FILENAME="a.gcode"')
    assert tool_map.start_form('SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="a.gcode"') is not None


def test_the_command_the_bambu_driver_publishes_for_start_is_refused():
    d = bambu.BambuDriver.__new__(bambu.BambuDriver)
    d.snapshot_state = lambda: {}
    kind, payload = d.build_message("start", {"file": "a.3mf"})
    cmd = payload["print"]["command"]
    assert cmd == "project_file"
    assert refused(cmd)
    assert start_forms.start_word_in(d.form_of(payload)) is not None


_IDENT = re.compile(r"\b[A-Za-z0-9_]*(?:SDCARD_PRINT_FILE|PRINT_START|START_PRINT|PROJECT_FILE)[A-Za-z0-9_]*\b", re.I)


@pytest.mark.parametrize("path", DRIVER_SOURCES, ids=lambda p: p.name)
def test_every_identifier_in_a_start_family_the_drivers_mention_is_refused(path):
    """Scans source, so a NEW identifier in a known family (a new suffix, a new driver reusing the name) fails here the day it
    is added. It cannot find a start form with a name outside the families."""
    found = set(_IDENT.findall(path.read_text()))
    assert found, f"{path.name}: nothing matched; the scan is broken or the file changed shape"
    for ident in found:
        assert start_forms.is_start_word(ident), ident
        assert refused(ident), ident


def test_the_scan_really_finds_the_known_forms():
    allfound = set()
    for p in DRIVER_SOURCES:
        allfound |= {i.upper() for i in _IDENT.findall(p.read_text())}
    assert {"HTTP_PRINT_START", "SDCARD_PRINT_FILE_WITH_PARAMETERS", "SDCARD_PRINT_FILE"} <= allfound


def test_the_model_is_told_about_them():
    note = allowlist_note("printing")["gcode_start_forms_i_never_type_myself"]
    assert "M24" in note and "SDCARD_PRINT_FILE*" in note and "*PROJECT_FILE*" in note
