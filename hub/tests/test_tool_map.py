"""The tool map: a multi-tool file either carries a mapping or does not start.

THE REGRESSION. `10x_Owl_Beacon_U1_5h48m.gcode` was started on a Snapmaker U1 with a bare `POST
/printer/print/start`, which carries a filename and nothing else. A multi-tool G-code file addresses its
colours as `T0`, `T1`, ... -- indices into a MAPPING, not head numbers. With no mapping the printer used the
identity, so the file's `T0` went to head 0, which held black. The file wanted yellow. It printed 2 h 49 m in
the wrong colour.

Every number in `fixtures/u1_tool_map_measured.json` was read from that printer, read-only, while it
was mid-print on the correctly-started run of the same file. No command was sent to it.

`test_a_multi_tool_file_either_carries_a_mapping_or_does_not_start` is the point of the change.
"""
from __future__ import annotations

import pathlib
import re

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub import tool_map
from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.base import BadArgs
from printerpilot_hub.drivers.moonraker import MoonrakerDriver

# ---- the measured file, and a one-colour file sliced from the same printer's own metadata shape ----
TWO_COLOUR_FILE = "10x_Owl_Beacon_U1_5h48m.gcode"
ONE_COLOUR_FILE = "one_colour.gcode"


@pytest.fixture
def measured(fixture):
    return fixture("u1_tool_map_measured.json")


# =====================================================================================
# A real MoonrakerDriver against a fake printer that RECORDS EVERY START IT IS ASKED FOR.
# =====================================================================================
class FakeU1:
    """Four heads, the real `print_task_config`, and the real file metadata. It never starts
    anything: it writes down what it was asked to start, which is what the tests read."""

    def __init__(self, measured, *, objects_list=None, no_metadata=False):
        self.ptc = {k: v for k, v in measured["print_task_config"].items() if not k.startswith("_")}
        self.meta = None if no_metadata else \
            {k: v for k, v in measured["file_metadata"].items() if not k.startswith("_")}
        self.objects_list = objects_list if objects_list is not None else [
            "print_stats", "virtual_sdcard", "toolhead", "heater_bed", "webhooks",
            "extruder", "extruder1", "extruder2", "extruder3", "print_task_config",
            "gcode_macro CANCEL_PRINT", "led cavity_led",
        ]
        self.started: list[str] = []      # filenames POST /printer/print/start was asked for
        self.scripts: list[str] = []      # every G-code line POST /printer/gcode/script received
        self.fail_metadata_once = False   # Moonraker still scanning a freshly uploaded file

    def app(self) -> web.Application:
        a = web.Application()
        r = a.router
        r.add_get("/printer/info", self.info)
        r.add_get("/printer/objects/list", self.objlist)
        r.add_get("/printer/objects/query", self.query)
        r.add_get("/server/webcams/list", self.webcams)
        r.add_get("/server/files/metadata", self.metadata)
        r.add_get("/server/gcode_store", self.gstore)
        r.add_get("/server/files/gcodes/{name:.+}", self.file)
        r.add_post("/printer/print/start", self.start)
        r.add_post("/printer/gcode/script", self.script)
        return a

    async def info(self, req):
        return web.json_response({"result": {"state": "ready"}})

    async def webcams(self, req):
        return web.json_response({"result": {"webcams": []}})

    async def file(self, req):
        """The file's own start: a 65 C bed, so the bed floor (which reads it before any start) has something to read."""
        return web.Response(body=self.SERVED)

    SERVED = b"M140 S65\nM190 S65\nG1 X10 Y10 E1\n"

    async def gstore(self, req):
        return web.json_response({"result": {"gcode_store": []}})

    async def objlist(self, req):
        return web.json_response({"result": {"objects": self.objects_list}})

    async def query(self, req):
        return web.json_response({"result": {"status": {
            "print_stats": {"state": "standby", "filename": "", "info": {}},
            "print_task_config": self.ptc,
            "toolhead": {"extruder": "extruder"},
        }}})

    async def metadata(self, req):
        name = req.query["filename"]
        if self.fail_metadata_once:
            self.fail_metadata_once = False
            return web.json_response({"error": {"message": "metadata not available"}}, status=404)
        if self.meta is None:
            return web.json_response({"error": {"message": "no metadata"}}, status=404)
        if name == ONE_COLOUR_FILE:
            one = dict(self.meta)
            # A genuinely single-tool slice: one entry in every per-tool field. `nozzle_diameter_list`
            # stays four-long, because that is what the real printer reports for ANY file.
            one.update({"filament_colour": "#F8F81C", "filament_type": "PLA",
                        "filament_used_mm": [74218.5], "filament_weight": [224.93],
                        "nozzle_temp": [220.0], "filament_diameter": [1.75],
                        "filament_flow_ratio": [0.98], "filament_max_volumetric_speed": [21.0],
                        "nozzle_diameter_list": [0.4, 0.4, 0.4, 0.4]})
            return web.json_response({"result": {**one, "size": len(self.SERVED)}})      # the size of what is served
        return web.json_response({"result": {**self.meta, "size": len(self.SERVED)}})

    async def start(self, req):
        self.started.append((await req.json())["filename"])
        return web.json_response({"result": "ok"})

    async def script(self, req):
        self.scripts.append((await req.json())["script"])
        return web.json_response({"result": "ok"})


async def driver_for(fp):
    srv = TestServer(fp.app())
    await srv.start_server()
    drv = MoonrakerDriver({"id": "u1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"},
                          f"127.0.0.1:{srv.port}")
    await drv.connect(None)
    # `start` is stripped from the U1's capabilities by `_compute_caps`, so re-adding it here is what
    # lets this suite prove the MAPPING gate holds on its own rather than resting on an unrelated
    # capability check that happens to be blocking everything.
    #
    # THIS SEAM IS NOT EVIDENCE THE FEATURE IS LIVE. It was written when the U1's `start` capability was
    # withheld (on a real U1 `send("start", …)` raised `Unsupported` before any mapping code ran). The
    # capability has since been declared (`MoonrakerDriver._compute_caps` removes only `calibrate`), and the
    # write path ran against a real U1 (docs/HUB-API-EXTENSIONS.md §6). The test this comment used to name,
    # `test_the_u1_start_capability_is_deliberately_withheld`, no longer exists.
    drv._caps.add("start")
    return drv, srv


# =====================================================================================
# THE REGRESSION PIN
# =====================================================================================
async def test_a_multi_tool_file_either_carries_a_mapping_or_does_not_start(measured):
    """The whole change. The real two-colour file, the real printer shape, started through the hub's
    own start path: it must refuse, and NOTHING must reach the printer."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": TWO_COLOUR_FILE})
        assert fp.started == [], "a mapless multi-tool start reached the printer"
        assert fp.scripts == [], "a mapless multi-tool start reached the printer as G-code"
        assert TWO_COLOUR_FILE in e.value.reason
        assert "2 colours" in e.value.reason
        assert "Nothing was sent" in e.value.reason
    finally:
        await drv.close()
        await srv.close()


async def test_a_single_tool_file_still_starts_exactly_as_before(measured):
    """The other half of the rule: one print's mapping problem must not become every print's tax."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        assert await drv.send("start", {"file": ONE_COLOUR_FILE}) == {"ok": True}
        assert fp.started == [ONE_COLOUR_FILE]
    finally:
        await drv.close()
        await srv.close()


async def test_a_one_head_printer_starts_even_when_its_metadata_says_nothing(measured):
    """A single-extruder printer -- the SV08 Max and most of the world -- has no mapping to get wrong,
    so it must be completely untouched, INCLUDING when Moonraker cannot answer for the file at all.
    Refusing here would have broken every printer in the fleet to fix one."""
    fp = FakeU1(measured, objects_list=["print_stats", "extruder", "heater_bed", "webhooks"],
                no_metadata=True)
    drv, srv = await driver_for(fp)
    try:
        assert await drv.send("start", {"file": TWO_COLOUR_FILE}) == {"ok": True}
        assert fp.started == [TWO_COLOUR_FILE]
    finally:
        await drv.close()
        await srv.close()


async def test_a_multi_head_printer_refuses_when_the_tool_count_cannot_be_read(measured):
    """Fails CLOSED. An unreadable file is not a single-tool file, and the cost of guessing wrong in
    the permissive direction is the three hours this change exists for."""
    fp = FakeU1(measured, no_metadata=True)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": "mystery.gcode"})
        assert fp.started == []
        assert "unknown number of colours" in e.value.reason
    finally:
        await drv.close()
        await srv.close()


async def test_a_metadata_read_that_fails_once_is_retried_not_remembered(measured):
    """The queue uploads a file and starts it in the same breath, and Moonraker scans a 13 MB file
    asynchronously -- so the metadata call straight after an upload can legitimately error. Caching that
    failure turned the gate's correct fail-closed refusal into a PERMANENT one for a perfectly good
    single-colour file. Found in review."""
    fp = FakeU1(measured)
    fp.fail_metadata_once = True
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs):                       # the first attempt cannot read the file
            await drv.send("start", {"file": ONE_COLOUR_FILE})
        assert fp.started == []
        assert await drv.send("start", {"file": ONE_COLOUR_FILE}) == {"ok": True}   # the retry works
        assert fp.started == [ONE_COLOUR_FILE]
    finally:
        await drv.close()
        await srv.close()


async def test_the_gcode_console_is_held_to_the_same_rule(measured):
    """The SECOND door. A bare `SDCARD_PRINT_FILE` typed into the console starts a print with no
    mapping just as the HTTP endpoint did, and never touches the `start` capability check."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("gcode", {"line": f'SDCARD_PRINT_FILE FILENAME="{TWO_COLOUR_FILE}"'})
        assert fp.scripts == [] and fp.started == []
        assert TWO_COLOUR_FILE in e.value.reason    # the refusal names the file the line named
    finally:
        await drv.close()
        await srv.close()


async def test_a_start_that_carries_its_map_table_is_allowed_through(measured):
    """The rule is "carries a mapping or does not start", NOT "never starts from the console". This
    exact line is the one the printer's own touchscreen issued for this file, read back out of the
    printer's console store -- so it is the route that works today."""
    fp = FakeU1(measured)
    drv, srv = await driver_for(fp)
    line = measured["console_store"]["the_touchscreens_start"]
    try:
        await drv.send("gcode", {"line": line})
        assert fp.scripts == [line]
    finally:
        await drv.close()
        await srv.close()


# =====================================================================================
# The pure decisions, against the measured values
# =====================================================================================
def test_the_measured_two_colour_file_counts_as_two_tools(measured):
    meta = measured["file_metadata"]
    assert tool_map.file_tool_count(meta) == 2
    assert tool_map.file_tool_colours(meta) == ["#FCEF01", "#012BF2"]


def test_the_four_head_nozzle_list_does_not_inflate_the_tool_count(measured):
    """MEASURED TRAP: `nozzle_diameter_list` is `[0.4, 0.4, 0.4, 0.4]` on this two-tool file because it
    is per PHYSICAL HEAD. Counting tools with it would call every U1 file four-tool, which would refuse
    every single-colour print on the printer."""
    meta = measured["file_metadata"]
    assert meta["nozzle_diameter_list"] == [0.4, 0.4, 0.4, 0.4] and len(meta["filament_used_mm"]) == 2
    assert tool_map.file_tool_count(meta) == 2


def test_a_file_whose_metadata_says_nothing_about_tools_is_unknown_not_one():
    assert tool_map.file_tool_count({"layer_count": 172, "estimated_time": 1}) is None
    assert tool_map.file_tool_count({}) is None
    assert tool_map.needs_a_map(multi_head_printer=True, tool_count=None) is True
    assert tool_map.needs_a_map(multi_head_printer=True, tool_count=1) is False
    assert tool_map.needs_a_map(multi_head_printer=False, tool_count=None) is False


def test_the_tool_count_is_the_maximum_across_the_per_tool_fields():
    """Not the minimum. A short or missing field must not be able to talk a four-colour file down."""
    assert tool_map.file_tool_count({"filament_colour": "#1;#2;#3;#4", "filament_used_mm": [1.0]}) == 4


def test_the_map_table_is_cut_to_the_tools_the_file_actually_has(measured):
    """The printer sends 32 entries, 30 of them a padding zero. Handed over raw, the app would render
    thirty phantom tools all claiming head 0."""
    ptc = measured["print_task_config"]
    assert len(ptc["extruder_map_table"]) == 32
    tm = tool_map.printer_tool_map(ptc, tool_map.file_tool_count(measured["file_metadata"]))
    assert tm == {"file_tool_to_head": [3, 1], "heads_used": [1, 3]}


def test_the_printers_own_colours_come_back_per_head(measured):
    assert tool_map.head_colours(measured["print_task_config"]) == \
        ["#000000", "#1E88E5", "#E72F1D", "#F8F81C"]
    assert tool_map.head_colours({}) == []


def test_a_printer_with_no_tool_map_gets_no_tool_map_block():
    assert tool_map.printer_tool_map({}) is None
    assert tool_map.printer_tool_map({"filament_color_rgba": ["000000FF"]}) is None
    # A table with nothing to size it by: no tool count, no `extruders_used`, no colours. There is no
    # honest length to cut it to, so there is no block rather than 32 phantom tools on head 0.
    assert tool_map.printer_tool_map({"extruder_map_table": [3, 1] + [0] * 30}) is None


def test_an_unreadable_entry_becomes_a_gap_in_place_and_never_slides_the_rest():
    """POSITION IS THE MEANING. Dropping a bad entry would move the file's T2 into T1's slot and hand
    the app a mapping that is WRONG rather than incomplete -- which is the same three hours again."""
    tm = tool_map.printer_tool_map({"extruder_map_table": ["x", 1, 2], "extruders_used": [1, 1, 1]},
                                   3)
    assert tm["file_tool_to_head"] == [None, 1, 2]


def test_the_refusal_names_both_sets_of_colours_and_the_route_that_works(measured):
    """"It is their printer -- never say computer says no." The refusal has to be worth reading: what
    the file asks for, what the heads are holding, that nothing was sent, and how to start it.

    THE ROUTE CHANGED, AND THAT WAS THE WHOLE COMPLAINT. This test used to assert the fix read
    "printer's own screen", which the user overruled the same day Sending a customer to the touchscreen
    is the "computer says no" the rule forbids, so the route this names is now the app's own head
    picker. See `test_mapped_start.py` for the start it leads to.
    """
    meta, ptc = measured["file_metadata"], measured["print_task_config"]
    reason, fix = tool_map.refusal(TWO_COLOUR_FILE, tool_count=2,
                                   wanted=tool_map.file_tool_colours(meta),
                                   loaded=tool_map.head_colours(ptc))
    assert "#FCEF01" in fix and "#012BF2" in fix          # what the file wants
    assert "#000000" in fix and "#F8F81C" in fix          # what the heads hold
    assert "Choose which head prints which colour" in fix
    assert "printer's own screen" not in fix and "touchscreen" not in fix.lower()
    assert "Nothing was sent" in reason


def test_a_start_form_is_recognised_with_and_without_a_map(measured):
    bad = measured["console_store"]["the_bad_start"]
    good = measured["console_store"]["the_touchscreens_start"]
    assert tool_map.start_form(bad) == {"carries_map": False}
    assert tool_map.start_form(good) == {"carries_map": True}
    assert tool_map.start_filename(bad) == TWO_COLOUR_FILE
    assert tool_map.start_filename(good) == TWO_COLOUR_FILE
    assert tool_map.start_form("G28") is None
    assert tool_map.start_form("M117 SDCARD_PRINT_FILE") is None   # only the command, not a mention


def test_the_argument_count_claimed_for_the_start_command_is_the_measured_one(measured):
    """`tool_map.py` and `HUB-API-EXTENSIONS.md` §6 both say the touchscreen's start command carries 24
    arguments, and that figure is the whole reason the hub refuses rather than assembling it. Two
    reviewers read two DIFFERENT wrong numbers there (20 and 23) before this test existed, so the
    claim is now counted from the captured line instead of being written out by hand."""
    line = measured["console_store"]["the_touchscreens_start"]
    assert len(re.findall(r'\b([A-Z_]+)="', line)) == 24
    doc = (pathlib.Path(__file__).resolve().parents[2] / "docs" / "HUB-API-EXTENSIONS.md").read_text()
    assert "24-argument `SDCARD_PRINT_FILE_WITH_PARAMETERS`" in doc
    assert "24-argument start command" in pathlib.Path(tool_map.__file__).read_text()


def test_the_with_parameters_form_still_needs_an_actual_map_table():
    """The NEAR MISS. `SDCARD_PRINT_FILE_WITH_PARAMETERS` carrying every setting EXCEPT `MAP_TABLE` is
    exactly as dangerous as the bare form, and looks exactly as safe. The gate reads the argument, not
    the command name."""
    line = ('SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="a.gcode" BED_LEVEL="1" '
            'NOZZLE_TEMP="[220.0, 220.0]" SLICER="OrcaSlicer"')
    assert tool_map.start_form(line) == {"carries_map": False}


# =====================================================================================
# What the printer already knows about colour, exposed
# =====================================================================================
def _status(measured, **over):
    objects = {"print_stats": {"state": "printing", "filename": TWO_COLOUR_FILE,
                               "total_duration": 2884.4, "print_duration": 2757.4,
                               "filament_used": 3003.4, "info": {"total_layer": 172, "current_layer": 60}},
               "virtual_sdcard": {"progress": 0.35},
               "print_task_config": {k: v for k, v in measured["print_task_config"].items()
                                     if not k.startswith("_")},
               "toolhead": {"extruder": "extruder3"}}
    objects.update(over)
    meta = {k: v for k, v in measured["file_metadata"].items() if not k.startswith("_")}
    return moonraker.parse_status(objects, printer_id="u1", meta=meta)


def test_the_payload_carries_the_live_tool_map(measured):
    assert _status(measured)["tool_map"] == {"file_tool_to_head": [3, 1], "heads_used": [1, 3]}


def test_each_file_tool_carries_the_colour_it_wants_and_the_colour_it_will_get(measured):
    tools = _status(measured)["job"]["tools"]
    assert tools == [
        {"tool": 0, "needs_colour_hex": "#FCEF01", "needs_type": "PLA", "head": 3,
         "head_colour_hex": "#F8F81C"},
        {"tool": 1, "needs_colour_hex": "#012BF2", "needs_type": "PLA", "head": 1,
         "head_colour_hex": "#1E88E5"},
    ]


def test_no_wrong_colour_verdict_is_computed_from_the_two_hex_values(measured):
    """MEASURED: the slicer's nominal yellow is `#FCEF01`, the reel serving it is `#F8F81C`, and the
    mapping is CORRECT. An equality check here would badge every correctly-mapped tool as wrong, which
    is how a customer learns to ignore the badge that matters. The hub hands over both and judges
    neither."""
    for row in _status(measured)["job"]["tools"]:
        assert "mismatch" not in row and "wrong_colour" not in row
    assert _status(measured)["job"]["tools"][0]["needs_colour_hex"] != \
        _status(measured)["job"]["tools"][0]["head_colour_hex"]


def test_tools_used_stays_physical_heads(measured):
    """`job.tools_used` has always meant physical heads and must keep meaning that. The file's own
    tool indices are 0 and 1; the heads are 1 and 3."""
    assert _status(measured)["job"]["tools_used"] == [1, 3]


def test_the_slot_identity_the_printer_already_holds_is_exposed(measured):
    """MEASURED: slot 2 holds an official Snapmaker SnapSpeed reel (`sku 900002`, `official true`); the
    other three are hand-entered and report `sku 0`, which is "not said" and must not ship as a SKU."""
    by_slot = {m["slot"]: m for m in _status(measured)["materials"]}
    assert by_slot[2]["sku"] == "900002" and by_slot[2]["official"] is True
    assert "sku" not in by_slot[0] and by_slot[0]["official"] is False
    # Measured: a plain reel reports `{"nums": 1, "colors": ["F8F81C"]}`, which adds nothing.
    assert all("colours_hex" not in m for m in by_slot.values())


def test_a_genuinely_multi_colour_reel_reports_its_colours(measured):
    ptc = {k: v for k, v in measured["print_task_config"].items() if not k.startswith("_")}
    ptc = dict(ptc)
    ptc["filament_color_multi"] = list(ptc["filament_color_multi"])
    ptc["filament_color_multi"][0] = {"nums": 2, "alpha": 255, "mode": 1,
                                      "colors": ["FF0000", "00FF00"]}
    by_slot = {m["slot"]: m for m in _status(measured, print_task_config=ptc)["materials"]}
    assert by_slot[0]["colours_hex"] == ["#FF0000", "#00FF00"]


# =====================================================================================
# A SECOND, INDEPENDENT MEASUREMENT -- six days later, a different four-colour file
# =====================================================================================
def test_the_map_is_a_permutation_on_a_second_file_too_not_a_coincidence(measured):
    """One permutation could be a fluke of one slice. Two, measured six days apart on different
    files, is the normal case -- which is the whole argument for this gate existing.

    MEASURED: `extruder_map_table = [3, 0, 2, 1, ...]`. Three of the four tools map to a head other than
    their own index, so a bare start puts three of four colours on the wrong head.
    """
    c = measured["corroboration"]
    meta, ptc = c["file_metadata"], c["print_task_config"]
    assert tool_map.file_tool_count(meta) == 4
    tm = tool_map.printer_tool_map(ptc, 4)
    table = tm["file_tool_to_head"]
    assert table == [3, 0, 2, 1]
    wrong_if_started_bare = [t for t in range(4) if table[t] != t]
    assert wrong_if_started_bare == [0, 1, 3], "three of four tools would land on the wrong head"


def test_every_tool_of_the_second_file_lands_on_the_colour_it_asked_for(measured):
    """The mapping is CORRECT, and that is the point: the printer knows the answer and the hub's bare
    start was throwing it away. Light purple -> the purple head, near-black -> the black head,
    yellow -> the yellow head, white -> the white head."""
    c = measured["corroboration"]
    rows = moonraker._job_tools(c["file_metadata"], c["print_task_config"])
    assert [(r["needs_colour_hex"], r["head"], r["head_colour_hex"]) for r in rows] == [
        ("#D4B1DD", 3, "#8E24AA"),      # light purple  -> head 3, purple
        ("#161616", 0, "#000000"),      # near black    -> head 0, black
        ("#FFF144", 2, "#F8F81C"),      # yellow        -> head 2, yellow
        ("#FFFFFF", 1, "#FFFFFF"),      # white         -> head 1, white
    ]
    # THE SECOND DATASET THAT KILLS AN EQUALITY CHECK: three of these four correct pairs have
    # different hex values, because the slicer's nominal colour is not the reel's measured colour.
    differ = [r for r in rows if r["needs_colour_hex"] != r["head_colour_hex"]]
    assert len(differ) == 3, "an equality check would badge three of four CORRECT tools as wrong"


def test_a_run_where_no_reel_is_official_reports_no_sku_at_all(measured):
    """MEASURED: every `filament_sku` is 0 and every `filament_official` false, where six days earlier one
    slot held an official reel at sku 900002. So zero really does mean "not said" and really does vary
    run to run -- which is why it is omitted rather than shipped as "0"."""
    ptc = measured["corroboration"]["print_task_config"]
    assert ptc["filament_sku"] == [0, 0, 0, 0]
    for i in range(4):
        ident = moonraker._slot_identity(ptc, i)
        assert "sku" not in ident and ident["official"] is False


def test_a_printer_with_no_task_config_gains_no_new_keys(measured):
    """The SV08 Max answers `print_task_config` with `{}` (measured). It must gain nothing here, not an
    empty block."""
    p = moonraker.parse_status({"print_stats": {"state": "standby", "filename": "", "info": {}}},
                               printer_id="sv08-max", meta={})
    assert "tool_map" not in p and p["job"] is None and p["materials"] == []
