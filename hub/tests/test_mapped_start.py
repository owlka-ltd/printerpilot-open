"""Starting a multi-colour print FROM THE APP -- the command, and what it refuses to assemble.

THE PRODUCT DEFECT THIS CLOSES. The hub used to refuse every mapless multi-tool start and end the message
"start it from the printer's own screen".

WHAT MAKES THE WRITE PATH SAFE TO SHIP. The line is not invented. Its spellings, order and value
formats are a REAL start, captured verbatim out of the printer's own console store while the
touchscreen issued it (`fixtures/u1_tool_map_measured.json`, `console_store.the_touchscreens_start`),
and `test_the_assembled_line_matches_the_captured_touchscreen_start_argument_for_argument` holds every
file-derived argument to it byte for byte. The firmware's own parser was then read
(`Snapmaker/u1-klipper`, `klippy/extras/print_task_config.py` + `klippy/gcode.py`) and the tests below
pin the four things it told us that the captured line alone could not:

* every argument but `FILENAME` is optional, so the 24-argument line was thoroughness, not a demand;
* `extruder_map_table` is RESET TO THE IDENTITY before the pairs are applied, so a partial map
  re-creates the original defect;
* `extruders_used` is derived from `FILAMENT_USED_G`/`_MM` through the map, so those two cannot be
  dropped from a start we intend to verify;
* Klipper ends an argument list at `#`, `*` or `;` and has no escape for a quote, so some filenames
  cannot be carried at all and must be refused rather than mangled.
"""
from __future__ import annotations

import re

import pytest
from aiohttp.test_utils import TestServer

from printerpilot_hub import tool_map
from printerpilot_hub.drivers.base import BadArgs, Unsupported
from printerpilot_hub.drivers.moonraker import MoonrakerDriver

from test_tool_map import ONE_COLOUR_FILE, TWO_COLOUR_FILE, FakeU1, driver_for


@pytest.fixture
def measured(fixture):
    return fixture("u1_tool_map_measured.json")


def _args(line: str) -> dict[str, str]:
    """Every `KEY="value"` on a command line, as Klipper's own splitter would read it."""
    return dict(re.findall(r'([A-Z_]+)="([^"]*)"', line.split(" ", 1)[1]))


# =====================================================================================
# THE POINT OF THE CHANGE: a multi-colour file starts, with the mapping the customer chose
# =====================================================================================
async def test_a_multi_colour_file_starts_when_the_start_carries_a_mapping(measured):
    """The user's sentence, as a test. The real two-colour file, the real printer shape, a mapping chosen on
    the phone -- and a print that STARTS rather than a paragraph about the touchscreen."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1]})
    finally:
        await drv.close()
        await srv.close()
    assert fp.started == [], "a mapped start must not go through the mapless HTTP endpoint"
    assert len(fp.scripts) == 1
    line = fp.scripts[0]
    assert line.startswith("SDCARD_PRINT_FILE_WITH_PARAMETERS ")
    assert _args(line)["MAP_TABLE"] == "[[0, 3], [1, 1]]"
    assert _args(line)["FILENAME"] == TWO_COLOUR_FILE


async def test_the_assembled_line_matches_the_captured_touchscreen_start_argument_for_argument(measured):
    """THE FIDELITY TEST, and the reason this write path is not a stub.

    A stub that accepts what the device refuses has already cost this project a day. The defence is
    that we do not get to choose the shape: every file-derived argument is compared against the line
    the touchscreen actually issued for this exact file, which the printer accepted.

    The five arguments deliberately NOT sent are the customer's own preferences (`BED_LEVEL`,
    `TIME_LAPSE_CAMERA`, `FLOW_CALIBRATE`, `FLOW_CALIBRATE_EXTRUDERS`, `END_UNLOAD_FILAMENT`). The
    firmware only overwrites a preference it is sent, so omitting them leaves whatever the user last
    chose on his own machine; echoing them back would risk changing a setting on his printer to serve our
    fidelity to a capture.
    """
    meta = {k: v for k, v in measured["file_metadata"].items() if not k.startswith("_")}
    captured = _args(measured["console_store"]["the_touchscreens_start"])
    mine = _args(tool_map.start_with_parameters(meta["filename"], [(0, 3), (1, 1)], meta))

    preferences = {"BED_LEVEL", "TIME_LAPSE_CAMERA", "FLOW_CALIBRATE",
                   "FLOW_CALIBRATE_EXTRUDERS", "END_UNLOAD_FILAMENT"}
    assert set(mine) - set(captured) == set(), "we invented an argument the touchscreen never sent"
    assert set(captured) - set(mine) == preferences
    for key, want in captured.items():
        if key in preferences:
            continue
        assert mine[key] == want, f"{key}: we send {mine[key]!r}, the printer was sent {want!r}"
    assert len(mine) == 19


async def test_the_map_table_is_the_captured_syntax_including_its_spaces(measured):
    """`ast.literal_eval` parses it firmware-side and Klipper's `_split_gcode_params` honours the
    quotes, so the spaces inside the brackets survive -- which is why this can be the captured
    string exactly rather than a compacted lookalike."""
    assert tool_map.map_table_arg([(0, 3), (1, 1)]) == "[[0, 3], [1, 1]]"
    assert tool_map.map_table_arg([(0, 3), (1, 0), (2, 2), (3, 1)]) == \
        "[[0, 3], [1, 0], [2, 2], [3, 1]]"
    # the measured twelve-tool file: the pairs are its REAL tool indices, not 0,1,2
    assert tool_map.map_table_arg([(1, 1), (4, 3), (8, 2)]) == "[[1, 1], [4, 3], [8, 2]]"


async def test_the_four_colour_capture_assembles_its_own_measured_map(measured):
    """The second capture, so the shape is not fitted to one permutation."""
    corr = measured["corroboration"]
    meta = {k: v for k, v in corr["file_metadata"].items() if not k.startswith("_")}
    line = tool_map.start_with_parameters(meta["filename"],
                                         [(0, 3), (1, 0), (2, 2), (3, 1)], meta)
    assert _args(line)["MAP_TABLE"] == "[[0, 3], [1, 0], [2, 2], [3, 1]]"
    assert _args(line)["FILAMENT_USED_MM"] == "[40361.11, 286.5, 12021.73, 641.83]"


# =====================================================================================
# THE PARTIAL MAP: the firmware identity-fills what the map omits, which IS the original defect
# =====================================================================================
async def test_a_mapping_that_misses_a_tool_is_refused_not_padded(measured):
    """MEASURED IN THE FIRMWARE: `cmd_SET_PRINT_TASK_PARAMETERS` resets `extruder_map_table` to
    `DEFAULT_PRINT_TASK_CONFIG`'s `[0, 1, 2, 3, 0, ...]` -- the IDENTITY -- before applying the pairs
    it was given. So a map naming only tool 0 leaves tool 1 on head 1 by default, silently, which is
    exactly how the file's colour reached the wrong head for 2 h 49 m. A short map must never be
    quietly completed."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3]})
    finally:
        await drv.close()
        await srv.close()
    assert fp.scripts == [] and fp.started == []
    assert "1 of the file's 2 colours" in str(e.value)


async def test_an_over_long_mapping_is_refused(measured):
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs):
            await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1, 0]})
    finally:
        await drv.close()
        await srv.close()
    assert fp.scripts == [] and fp.started == []


# =====================================================================================
# HEAD NUMBERS THE FIRMWARE DOES NOT CHECK
# =====================================================================================
def test_a_negative_head_is_refused_here_because_the_firmware_does_not_check_it():
    """MEASURED IN THE FIRMWARE: it checks `head >= PHYSICAL_EXTRUDER_NUM` and nothing else, so
    `-1` passes its validation and then indexes `extruder_map_table[-1]` -- the last of the 32
    padding entries. The refusal has to happen here or nowhere."""
    with pytest.raises(tool_map.MappingProblem):
        tool_map.validate_mapping([-1], tools=[0], head_count=4)


def test_a_head_this_printer_does_not_have_is_refused():
    with pytest.raises(tool_map.MappingProblem) as e:
        tool_map.validate_mapping([4], tools=[0], head_count=4)
    assert "4 heads" in e.value.reason or "head 4" in e.value.reason


def test_a_bool_is_not_a_head_number():
    """`isinstance(True, int)` is True in Python, so a bool slips through an int check -- and the
    firmware's own `isinstance(..., int)` check has exactly that hole. `True` would map a colour to
    head 1 because nobody said otherwise."""
    with pytest.raises(tool_map.MappingProblem):
        tool_map.validate_mapping([True, 1], tools=[0, 1], head_count=4)


def test_a_clean_mapping_comes_back_as_plain_ints():
    assert tool_map.validate_mapping([3, 1], tools=[0, 1], head_count=4) == [(0, 3), (1, 1)]


def test_an_empty_or_missing_mapping_is_refused():
    for bad in (None, [], "3,1", {}, 3):
        with pytest.raises(tool_map.MappingProblem):
            tool_map.validate_mapping(bad, tools=[0, 1], head_count=4)


# =====================================================================================
# FILENAMES KLIPPER'S COMMAND LINE CANNOT CARRY
# =====================================================================================
def test_a_filename_the_command_line_cannot_carry_is_refused_rather_than_mangled():
    """MEASURED IN KLIPPER: the extended-command regex takes arguments as `[^#*;]*?`, so `#`, `*` and
    `;` TERMINATE the argument list, and `_split_gcode_params` has no escape for a quote inside a
    quoted value. A filename carrying one of these does not produce a bad print -- it produces a
    DIFFERENT, truncated command. There is nothing to escape it to, so the only honest answer is to
    refuse to assemble the line.

    NOT PARAMETRISED DELIBERATELY: `_revert_check.py` names tests by id, and a parametrised test has
    no bare id for a mutation to point at -- so the guard would be unpinnable.
    """
    for name in ("a;b.gcode", "a#b.gcode", "a*b.gcode", 'a"b.gcode', "a'b.gcode", "a\nb.gcode"):
        with pytest.raises(tool_map.MappingProblem) as e:
            tool_map.start_with_parameters(name, [(0, 0)], {"filament_colour": "#FFFFFF"})
        assert "cannot carry" in e.value.reason, name


def test_an_ordinary_filename_with_spaces_is_fine():
    """Quotes ARE honoured for spaces, so a normal name with a space must not be caught by the rule above --
    refusing a file the user can plainly see in the list would be its own 'computer says no'."""
    line = tool_map.start_with_parameters("my plate v2.gcode", [(0, 0)], {})
    assert _args(line)["FILENAME"] == "my plate v2.gcode"


# =====================================================================================
# WHAT THE FIRMWARE DERIVES, AND SO WHAT WE CANNOT DROP
# =====================================================================================
def test_the_two_filament_usage_arguments_are_always_sent_when_the_file_states_them(measured):
    """MEASURED IN THE FIRMWARE: `extruders_used` is not an argument. It is derived by walking
    `FILAMENT_USED_G`/`FILAMENT_USED_MM` and setting `extruders_used[map_table[i]] = True` for every
    non-zero entry. Omit both and `extruders_used` comes back all-false -- which is precisely the
    field the hardware proof reads back to confirm the mapping took."""
    meta = {k: v for k, v in measured["file_metadata"].items() if not k.startswith("_")}
    args = _args(tool_map.start_with_parameters(meta["filename"], [(0, 3), (1, 1)], meta))
    assert args["FILAMENT_USED_G"] == "[224.93, 11.79]"
    assert args["FILAMENT_USED_MM"] == "[74218.5, 3890.88]"


def test_a_field_the_file_does_not_state_is_left_out_rather_than_defaulted():
    """The firmware applies an argument only `if ... is not None`, so an absent argument means "do
    not change it". Inventing a value would be us deciding something about their printer."""
    line = tool_map.start_with_parameters("x.gcode", [(0, 0)], {"line_width": 0.42})
    args = _args(line)
    assert args["LINE_WIDTH"] == "0.42"
    for absent in ("NOZZLE_TEMP", "FILAMENT_TYPE", "SLICER", "FILAMENT_USED_G", "LAYER_HEIGHT"):
        assert absent not in args


def test_a_half_readable_per_tool_list_is_dropped_whole():
    """A list with a hole in it would shift every later tool's figure onto the wrong colour, which is
    the same class of mistake as a wrong mapping."""
    args = _args(tool_map.start_with_parameters(
        "x.gcode", [(0, 0)], {"nozzle_temp": [220.0, None], "filament_diameter": [1.75, 1.75]}))
    assert "NOZZLE_TEMP" not in args
    assert args["FILAMENT_DIAMETER"] == "[1.75, 1.75]"


def test_the_filament_type_list_is_the_touchscreens_own_spelling():
    """`"PLA;PLA"` in the metadata becomes `"['PLA', 'PLA']"` on the wire -- the captured line's
    syntax, which `ast.literal_eval` reads."""
    args = _args(tool_map.start_with_parameters("x.gcode", [(0, 0)],
                                                {"filament_type": "PLA;PETG"}))
    assert args["FILAMENT_TYPE"] == "['PLA', 'PETG']"


# =====================================================================================
# THE PATHS THAT MUST NOT HAVE CHANGED
# =====================================================================================
async def test_a_single_tool_file_still_starts_with_no_mapping_and_no_new_command(measured):
    """A single-colour print must not pay for any of this: same endpoint, same shape, no G-code."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": ONE_COLOUR_FILE})
    finally:
        await drv.close()
        await srv.close()
    assert fp.started == [ONE_COLOUR_FILE]
    assert fp.scripts == []


async def test_a_one_head_printer_still_starts_with_no_mapping_and_no_new_command(measured):
    """And every one-head Klipper printer -- an SV08 Max among them -- is untouched."""
    fp = FakeU1(measured, objects_list=["print_stats", "virtual_sdcard", "toolhead", "extruder",
                                        "webhooks", "heater_bed"])
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": TWO_COLOUR_FILE})
    finally:
        await drv.close()
        await srv.close()
    assert fp.started == [TWO_COLOUR_FILE]
    assert fp.scripts == []


async def test_a_mapless_multi_tool_start_is_still_refused(measured):
    """The regression pin, unweakened. The app no longer sends such a start, but the HTTP door is still
    open and must still never become the identity mapping."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs):
            await drv.send("start", {"file": TWO_COLOUR_FILE})
    finally:
        await drv.close()
        await srv.close()
    assert fp.started == [] and fp.scripts == []


async def test_the_refusal_no_longer_sends_the_customer_to_the_touchscreen(measured):
    """THE USER'S ACTUAL COMPLAINT, as a test. The refusal that remains must name the in-app route, not the
    printer's own screen -- that sentence is the "computer says no" he overruled."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": TWO_COLOUR_FILE})
    finally:
        await drv.close()
        await srv.close()
    text = f"{e.value} {getattr(e.value, 'fix', '')}"
    assert "printer's own screen" not in text
    assert "touchscreen" not in text.lower()
    assert "Choose which head prints which colour" in text


async def test_a_file_whose_tool_count_cannot_be_read_is_not_mapped_on_trust(measured):
    """An unknown tool count fails CLOSED on a mapped start too: `validate_mapping` can only prove a
    map covers every tool when it knows how many there are, and the firmware identity-fills the
    rest."""
    fp = FakeU1(measured, no_metadata=True)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1]})
    finally:
        await drv.close()
        await srv.close()
    assert fp.scripts == [] and fp.started == []
    assert "how many colours" in str(e.value)


# =====================================================================================
# THE PRE-START READ the mapping screen runs on
# =====================================================================================
async def test_the_pre_start_read_answers_before_anything_is_committed(measured):
    """`job.tools` only exists once a job is LOADED, which is after the customer has committed hours
    to a plate. This asks the same question in time to answer it, and sends the printer nothing."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools(TWO_COLOUR_FILE)
    finally:
        await drv.close()
        await srv.close()
    assert fp.started == [] and fp.scripts == []
    assert out["needs_mapping"] is True
    assert out["tool_count"] == 2
    assert [t["suggested_head"] for t in out["tools"]] == [3, 1]   # the printer's own mapping
    assert out["tools"][0]["suggestion_match"]["band"] == "same_shade"
    assert [h["head"] for h in out["heads"]] == [0, 1, 2, 3]


async def test_the_pre_start_read_says_no_mapping_is_needed_for_a_single_tool_file(measured):
    """The flag the app branches on. False here is what keeps a single-colour print at zero extra
    taps."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools(ONE_COLOUR_FILE)
    finally:
        await drv.close()
        await srv.close()
    assert out["needs_mapping"] is False


async def test_the_pre_start_read_lists_every_head_including_an_empty_one(measured):
    """`materials` SKIPS a head whose `filament_exist` is false, which is right for a materials list
    and exactly wrong here: "head 2 is empty" has to be visible while choosing, and a head missing
    from a list reads as a head that does not exist."""
    fp = FakeU1(measured)
    fp.ptc = {**fp.ptc, "filament_exist": [True, True, False, True]}
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools(TWO_COLOUR_FILE)
    finally:
        await drv.close()
        await srv.close()
    assert [h["empty"] for h in out["heads"]] == [False, False, True, False]
    assert all(t["suggested_head"] != 2 for t in out["tools"]), "an empty head was suggested"
    note = next(o["note"] for o in out["tools"][0]["heads"] if o["head"] == 2)
    assert "empty" in note.lower()


async def test_an_empty_head_is_not_suggested_even_when_it_holds_the_perfect_colour(measured):
    """THE CASE THAT ACTUALLY TESTS THE RULE. Emptying a head nobody wants proves nothing -- the
    assignment would avoid it anyway. Here head 3 holds the exact yellow the file asks for AND is
    empty, so a suggestion that ignores `filament_exist` would confidently send the customer's
    yellow to a head with no filament in it."""
    fp = FakeU1(measured)
    fp.ptc = {**fp.ptc, "filament_exist": [True, True, True, False]}   # the yellow head is empty
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools(TWO_COLOUR_FILE)
    finally:
        await drv.close()
        await srv.close()
    yellow = out["tools"][0]
    assert yellow["needs_colour_hex"] == "#FCEF01"
    assert yellow["suggested_head"] != 3, "an empty head was suggested because its colour matched"
    assert yellow["suggested_head"] is not None, "a usable head was available and none was offered"
    # the comparison for head 3 is still SHOWN, with its note -- it is their printer
    option = next(o for o in yellow["heads"] if o["head"] == 3)
    assert option["match"]["band"] == "same_shade" and option["empty"] is True
    assert "empty" in option["note"].lower()


async def test_the_pre_start_read_offers_a_comparison_for_every_head_not_only_the_suggestion(measured):
    """The picker has to say how near the option the customer is CONSIDERING is, not only how near
    the one we guessed was."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools(TWO_COLOUR_FILE)
    finally:
        await drv.close()
        await srv.close()
    for tool in out["tools"]:
        assert [o["head"] for o in tool["heads"]] == [0, 1, 2, 3]
        assert all(o["match"]["phrase"] for o in tool["heads"])


# =====================================================================================
# THE CAPABILITY GATE: this whole feature is switched OFF on the only printer it is for
# =====================================================================================
async def test_the_u1_can_start_a_mapped_print_and_calibrate_did_not_ride_along(measured):
    """THE U1 DECLARES `start`, SO THE COLOUR SCREEN IS REACHABLE ON A REAL PRINTER.

    This test was the opposite until then. `_compute_caps` removed `start` from any printer reporting
    `print_task_config` -- exactly what identifies the U1 -- and `send()` checks the capability as its FIRST
    statement, so `send("start", …)` raised `Unsupported` before `_mapped_start` was reached. The whole
    2,209-line feature was dead on the one printer it was written for, and the test here was a receipt
    explaining why.

    WHAT CHANGED, and it was a judgement rather than a discovery. The rule against declaring a capability you
    cannot serve exists to stop shipping something that will fail in a customer's hands. Here the customer is
    the person who owns the printer, is asking for it, and is the only available authority on whether the
    firmware accepts the line -- the firmware refuses the setup command while printing or paused, so no
    unattended test could ever have answered it.

    WHAT IS STILL UNPROVEN, stated so nobody reads this test as the proof: the write path has never
    executed against the real firmware. A fake proves less here than anywhere else in this codebase
    -- fourteen tests and two reviews once passed a U1 payload the firmware rejected.

    WHAT THIS TEST DOES PIN: that the capability is declared (so the feature is reachable at all),
    that `calibrate` did not ride along on the same line, and that a full mapping leaves the hub as
    the touchstreen's own `SDCARD_PRINT_FILE_WITH_PARAMETERS` carrying a `MAP_TABLE`. A partial map
    is refused elsewhere in this file, which is the protection that matters most: the firmware
    resets the map to the identity before applying pairs, and that is what printed 2h49m of black.
    """
    fp = FakeU1(measured)
    srv = TestServer(fp.app())
    await srv.start_server()
    drv = MoonrakerDriver({"id": "u1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"},
                          f"127.0.0.1:{srv.port}")
    await drv.connect(None)      # nothing added by hand -- this is what a real U1 gets
    try:
        assert "print_task_config" in drv._objects_list, "fixture no longer looks like a U1"

        # DECLARED. Withholding it shipped a feature unreachable on the one printer it was written for, which
        # is worse than shipping it watched: he owns the printer and the proof happens by him using it.
        assert "start" in drv._caps, (
            "`start` is withheld for the U1 again, so the whole colour-mapping feature is dead on "
            "the only printer it serves -- `send()` checks capability as its first statement. If "
            "that is deliberate, the colour screen must stop being offered in the same change.")

        # `calibrate` must NOT have ridden along. It is withheld for its own unrelated reason: the
        # U1's calibration macros are vendor-specific and nobody has established which are safe.
        assert "calibrate" not in drv._caps, (
            "`calibrate` came back when `start` was declared. They shared a line once; they are "
            "separate questions and only one of them has been answered.")

        # The feature is reachable end to end: a full mapping reaches the printer as the
        # touchscreen's own form, carrying the map.
        await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1]})
        sent = " ".join(fp.scripts) + " ".join(str(s) for s in fp.started)
        assert "SDCARD_PRINT_FILE_WITH_PARAMETERS" in sent, (
            f"the mapped start did not reach the printer in the firmware's own form: {sent[:200]}")
        assert "MAP_TABLE" in sent, "the start carried no map, which is the original defect"

        # The READ half, unchanged, and the refusal that matters most: a PARTIAL map is refused,
        # because the firmware resets `extruder_map_table` to the identity before applying pairs.
        assert (await drv.file_tools(TWO_COLOUR_FILE))["needs_mapping"] is True
    finally:
        await drv.close()
        await srv.close()


# =====================================================================================
# THE ROWS ANSWERED ABOUT MUST STILL BE THE ROWS THE FILE HAS
# =====================================================================================
async def test_a_file_replaced_under_the_same_name_is_refused_not_mapped_from_stale_answers(measured):
    """RAISED IN REVIEW, and it is an ordinary-use race rather than a contrived one: the print queue
    uploads files, so the same name can gain different content between the colour screen opening and
    the customer pressing start. The `mapping` contract is POSITIONAL, so pairing the old answers
    against the new rows sends every colour to a head nobody chose -- the original defect, through
    the fix.

    A DIFFERENT COUNT was already caught by `validate_mapping`'s length check. This is the case that
    slipped through it: the SAME number of used tools at DIFFERENT indices.
    """
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        # What the screen was shown: a two-colour file using tools 0 and 1.
        shown = await drv.file_tools(TWO_COLOUR_FILE)
        assert [t["tool"] for t in shown["tools"]] == [0, 1]

        # The file is replaced under the same name: still two colours, now tools 1 and 2.
        fp.meta = {**fp.meta,
                   "filament_colour": "#000000;#FCEF01;#012BF2",
                   "filament_type": "PLA;PLA;PLA",
                   "filament_used_mm": [0.0, 74218.5, 3890.88],
                   "filament_weight": [0.0, 224.93, 11.79]}
        drv._meta_cache = {}          # the cache holds one file; any other read evicts it

        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1],
                                     "tools": [t["tool"] for t in shown["tools"]]})
    finally:
        await drv.close()
        await srv.close()
    assert fp.scripts == [] and fp.started == []
    assert "not the ones you were shown" in str(e.value)


def test_a_claim_nobody_can_read_is_a_mismatch_rather_than_something_to_tidy_up():
    """RAISED IN REVIEW. Filtering the unreadable entries out before comparing would let
    `[0, "x", 1]` match rows `[0, 1]` -- a claim nobody can read passing the check that exists to
    catch a claim that does not fit."""
    tool_map.check_tools_match([0, 1], [0, 1])          # the good case still passes
    tool_map.check_tools_match(None, [0, 1])            # absent is not an error
    for bad in ([0, "x", 1], [0, True], "01", [0, None], [1, 0], [0]):
        with pytest.raises(tool_map.MappingProblem):
            tool_map.check_tools_match(bad, [0, 1])


async def test_a_start_whose_rows_still_match_goes_through(measured):
    """The corroboration must not refuse the ordinary case it exists to protect."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1], "tools": [0, 1]})
    finally:
        await drv.close()
        await srv.close()
    assert len(fp.scripts) == 1
    assert _args(fp.scripts[0])["MAP_TABLE"] == "[[0, 3], [1, 1]]"


async def test_an_app_that_does_not_name_its_rows_is_still_served(measured):
    """`tools` is CORROBORATION WHEN OFFERED, not a new requirement. An older app that does not send
    it must not be refused -- the positional contract still holds for the common case, and breaking
    every older client to close a narrow race would be the worse trade."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1]})
    finally:
        await drv.close()
        await srv.close()
    assert len(fp.scripts) == 1


def test_two_colours_on_one_head_is_allowed_deliberately():
    """RAISED IN REVIEW as a nice-to-have pin. A customer may genuinely want two of a file's colours
    from one reel, and a file with more colours than the printer has heads has no other option. The
    screen says so (`suggestion_exact` false, surfaced as `sharesAHead`); the hub does not refuse it.
    Pinned so it stays a decision rather than drifting into a bug report."""
    assert tool_map.validate_mapping([2, 2], tools=[0, 1], head_count=4) == [(0, 2), (1, 2)]


# =====================================================================================
# DECLARED TOOLS ARE NOT USED TOOLS -- the twelve-tool file
# =====================================================================================
def test_only_the_tools_that_put_plastic_down_are_asked_about(measured):
    """Measured off a live print: twelve declared tools, three that extrude. Twelve rows would ask the user
    to assign twelve heads for a three-colour print."""
    meta = measured["third_capture"]["file_metadata"]
    assert tool_map.file_tool_count(meta) == 12
    assert tool_map.file_tools_in_use(meta) == [1, 4, 8]


def test_the_map_table_names_the_real_tool_indices_not_the_row_positions(measured):
    """THE BUG THIS CONTRACT EXISTS TO PREVENT. The customer answers three questions; those three
    answers belong to tools 1, 4 and 8. Reading them as tools 0, 1 and 2 would send every colour to
    a head the customer did not choose -- the original defect, re-created by the fix."""
    cap = measured["third_capture"]
    meta = cap["file_metadata"]
    used = tool_map.file_tools_in_use(meta)
    truth = {int(k): v for k, v in cap["the_printers_own_mapping_for_the_used_tools"].items()}
    pairs = tool_map.validate_mapping([truth[t] for t in used], tools=used, head_count=4)
    assert pairs == [(1, 1), (4, 3), (8, 2)]
    line = tool_map.start_with_parameters(meta["filename"], pairs, meta)
    assert _args(line)["MAP_TABLE"] == "[[1, 1], [4, 3], [8, 2]]"


def test_a_file_that_states_no_usage_figures_falls_back_to_every_declared_tool():
    """"It said nothing" is not evidence of zero. A tool that might extrude has to be mapped."""
    assert tool_map.file_tools_in_use({"filament_colour": "#FF0000;#00FF00"}) == [0, 1]
    # ... and all-zero figures are a file whose numbers say nothing useful, not an empty print
    assert tool_map.file_tools_in_use(
        {"filament_colour": "#FF0000;#00FF00", "filament_used_mm": [0.0, 0.0]}) == [0, 1]


def test_the_usage_threshold_is_the_firmwares_own():
    """`> 0.0001`, copied rather than rounded, so a tool this calls unused is a tool the printer also
    treats as unused when it derives `extruders_used`."""
    meta = {"filament_colour": "#A;#B;#C", "filament_used_mm": [0.0, 0.00005, 0.001]}
    assert tool_map.file_tools_in_use(meta) == [2]


def test_a_usage_figure_in_grams_alone_still_counts_a_tool():
    """The firmware tests EITHER figure, so a file stating only weights must not lose its tools."""
    meta = {"filament_colour": "#A;#B", "filament_weight": [0.0, 12.5]}
    assert tool_map.file_tools_in_use(meta) == [1]


async def test_a_twelve_tool_file_asks_three_questions_and_calls_them_one_to_one(measured):
    """End to end through the driver: the pre-start read offers three rows carrying their real tool
    indices, and does not claim a head has to serve two colours."""
    cap = measured["third_capture"]
    fp = FakeU1(measured)
    fp.meta = {k: v for k, v in cap["file_metadata"].items() if not k.startswith("_")}
    fp.ptc = {k: v for k, v in cap["print_task_config"].items() if not k.startswith("_")}
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools(cap["file_metadata"]["filename"])
    finally:
        await drv.close()
        await srv.close()
    assert out["needs_mapping"] is True
    assert out["tool_count"] == 12
    assert [t["tool"] for t in out["tools"]] == [1, 4, 8]
    assert [t["suggested_head"] for t in out["tools"]] == [1, 3, 2]   # the printer's own mapping
    assert all(t["suggestion_exact"] for t in out["tools"])


async def test_one_used_tool_at_tool_zero_needs_no_mapping_and_no_screen(measured):
    """A one-colour print must not pay for any of this, even when the slicer wrote a palette of
    twelve into the file. This is the hard requirement: no new screen, no extra tap."""
    fp = FakeU1(measured)
    fp.meta = {**fp.meta,
               "filament_colour": "#FF0000;#00FF00;#0000FF",
               "filament_type": "PLA;PLA;PLA",
               "filament_used_mm": [1234.5, 0.0, 0.0],
               "filament_weight": [12.3, 0.0, 0.0]}
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools("palette.gcode")
        await drv.send("start", {"file": "palette.gcode"})
    finally:
        await drv.close()
        await srv.close()
    assert out["needs_mapping"] is False
    assert fp.started == ["palette.gcode"], "a one-colour print was not started plainly"
    assert fp.scripts == []


async def test_one_used_tool_that_is_not_tool_zero_still_asks(measured):
    """Measured: the default table is `[0, 1, 2, 3, 0, ...]`, so a lone `T2` identity-maps to head 2
    -- a head the customer never chose. One row is strictly less obstructive than the outright
    refusal this case used to get, and no less safe."""
    fp = FakeU1(measured)
    fp.meta = {**fp.meta,
               "filament_colour": "#FF0000;#00FF00;#0000FF",
               "filament_type": "PLA;PLA;PLA",
               "filament_used_mm": [0.0, 0.0, 1234.5],
               "filament_weight": [0.0, 0.0, 12.3]}
    drv, srv = await driver_for(fp)
    try:
        out = await drv.file_tools("lone_t2.gcode")
        with pytest.raises(BadArgs):
            await drv.send("start", {"file": "lone_t2.gcode"})
    finally:
        await drv.close()
        await srv.close()
    assert out["needs_mapping"] is True
    assert [t["tool"] for t in out["tools"]] == [2]
    assert fp.started == [] and fp.scripts == []


# =====================================================================================
# THE APPROVAL CARD
# =====================================================================================
def test_the_card_says_which_head_prints_which_colour():
    """A card says what it DOES. A mapped start does not just start a file, it commits each colour to
    a named head -- the one detail worth reading before approving hours of filament."""
    from printerpilot_hub import executor
    card = executor.describe_card("u1", "start", {"file": "x.gcode", "mapping": [3, 1]},
                                  "standby", "it starts a print")
    text = " ".join(str(v) for v in card.values())
    assert "colour 1 from head 4" in text and "colour 2 from head 2" in text


async def test_the_audit_form_distinguishes_a_mapped_start_from_a_bare_one(measured):
    """The difference between these two starts is the entire subject of this feature. An audit line
    that recorded them identically would make the 2 h 49 m wrong-colour print indistinguishable from
    a correct one after the fact."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        bare = drv.commands_for("start", {"file": TWO_COLOUR_FILE})
        mapped = drv.commands_for("start", {"file": TWO_COLOUR_FILE, "mapping": [3, 1]})
    finally:
        await drv.close()
        await srv.close()
    assert bare == [f"HTTP_PRINT_START FILE={TWO_COLOUR_FILE}"]
    assert mapped == [f"HTTP_PRINT_START FILE={TWO_COLOUR_FILE} MAPPING=3,1"]


def test_the_card_for_an_ordinary_start_is_unchanged():
    from printerpilot_hub import executor
    card = executor.describe_card("u1", "start", {"file": "x.gcode"}, "standby",
                                  "it starts a print")
    text = " ".join(str(v) for v in card.values())
    assert "head" not in text
