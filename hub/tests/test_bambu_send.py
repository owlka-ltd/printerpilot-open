"""SENDING A SLICED FILE TO A BAMBU PRINTER, AND STARTING IT.

a Bambu A1 could be watched and not used: of his three printers only the SV08 could be started from the
app, because `drivers/bambu.py` had no `_upload_gcode` at all and never declared `start`. These tests cover
the two halves that fixes -- building the `.gcode.3mf` project the printer prints from, and the
`project_file` request that starts it.

WHERE THE EXPECTED VALUES COME FROM. Not from a wiki. The real A1 was read over FTPS and the artefacts it
answered with are the fixtures here:

  * `tests/fixtures/bambu_a1_benchy_reduced.gcode.3mf` -- `/model/3DBenchy by Creative Tool.gcode.3mf`
    off the printer, a project file it SHIPS and can print, with its 1.4 MB plate G-code swapped for
    twelve lines and every other member byte-identical. It is the template the builder is held to.
  * `tests/fixtures/bambu_a1_task_record.bbl` -- `/cache/1_0.2mm layer, 2 walls, 15% infill.bbl`,
    the record the printer writes for ITSELF when a print starts. It is the only artefact on this
    machine that enumerates the parameters a start carries, which is why the payload test reads its
    field names out of it rather than restating them.

That is the discipline a stub that accepts what the device refuses requires: fourteen tests and
two reviews once passed a U1 payload the firmware rejected, because every one of them agreed with
the same invented shape. A test that restates the code's own constants cannot catch that; one held
against a file the device produced can.

NOTHING HERE TOUCHES A PRINTER. Every driver is built unconnected and the one upload test drives a
fake FTP object. What WAS done against the real machine, and what was not, is recorded on
`bambu.START_FIRED_ON_HARDWARE`.
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from ftplib import error_perm, error_temp
from pathlib import Path

import pytest

from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.base import BadArgs, Driver, DriverError, Unsupported
from printerpilot_hub.drivers import bambu_3mf

FIXTURES = Path(__file__).parent / "fixtures"
REAL_PROJECT = FIXTURES / "bambu_a1_benchy_reduced.gcode.3mf"
REAL_TASK_RECORD = FIXTURES / "bambu_a1_task_record.bbl"

# A plate header in the shape a real PrinterPilot A1 slice writes. Every key below was read off /tmp
# output of an actual OrcaSlicer run for "Bambu Lab A1 0.4 nozzle"; the values are that run's (a 20
# mm cube, 1209 s, 3.68 g).
A1_SLICE_HEADER = """; HEADER_BLOCK_START
; BambuStudio 2.4.2
; model printing time: 13m 54s; total estimated time: 20m 9s
; total layer number: 100
; HEADER_BLOCK_END

; CONFIG_BLOCK_START
; curr_bed_type = Cool Plate
; filament_colour = #F2754E
; filament_type = PLA
; nozzle_diameter = 0.4
; printer_model = Bambu Lab A1
; CONFIG_BLOCK_END
M190 S35
M109 S220
G1 X10 Y10 Z0.2 F3000
G1 X20 E1 F1200
M104 S0
; filament used [mm] = 1212.78
; filament used [cm3] = 2.92
; filament used [g] = 3.68
; total layers count = 100
"""


def write_slice(tmp_path: Path, header: str = A1_SLICE_HEADER, name: str = "cube.gcode") -> Path:
    p = tmp_path / name
    p.write_text(header)
    return p


# ---------------------------------------------------------------- the package the printer prints from
def test_the_package_is_a_subset_of_a_project_file_the_printer_itself_ships():
    """THE ANCHOR TEST. Every member the builder writes must be one the A1's own project file has.

    This is the direction that matters. A member we invent is a member no Bambu firmware has ever
    been asked to read, and inventing one is precisely how a payload gets fourteen passing tests and
    a refusal from the machine. The reverse direction is deliberately NOT asserted -- the real file
    carries eight members more than this builder writes (Bambu Studio's 41 KB preset dump, two
    renders, a pick mask) and `bambu_3mf`'s docstring says of each why it is left out.
    """
    with zipfile.ZipFile(REAL_PROJECT) as z:
        real = set(z.namelist())
    # Built from the constants rather than from a wrap, so this holds even if `wrap` changes.
    written = {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model",
               "Metadata/model_settings.config", "Metadata/_rels/model_settings.config.rels",
               "Metadata/plate_1.json", "Metadata/slice_info.config",
               bambu_3mf.PLATE_GCODE, bambu_3mf.PLATE_GCODE + ".md5"}
    assert written <= real, (
        f"{sorted(written - real)} are members no project file off the real printer has. A member "
        "this builder invented is one no firmware has been asked to read.")


def test_the_three_copied_members_are_byte_identical_to_the_printers_own():
    """`[Content_Types].xml` and the G-code relationship are COPIES, and this proves they still are.

    They are copied rather than composed because a typo in `text/x.gcode` or in the
    `schemas.bambulab.com/package/2021/gcode` URI is not something any test of ours would otherwise
    notice -- both are Bambu's own vendor strings, neither is registered anywhere, and the only
    authority for them is the file the printer gave us.
    """
    with zipfile.ZipFile(REAL_PROJECT) as z:
        assert bambu_3mf.CONTENT_TYPES == z.read("[Content_Types].xml")
        assert bambu_3mf.MODEL_SETTINGS_RELS == z.read("Metadata/_rels/model_settings.config.rels")


def test_the_model_part_carries_no_geometry_exactly_as_the_printers_own_does():
    """The finding that makes wrapping a plate possible at all: a Bambu project file has an EMPTY
    `<resources/>` and `<build/>`. If that ever stopped being true of the real file, this builder
    would be shipping a project with no model to a firmware that wants one, and the fixture is the
    only place that would show it."""
    with zipfile.ZipFile(REAL_PROJECT) as z:
        real = z.read("3D/3dmodel.model").decode()
    assert "<resources>\n </resources>" in real and "<build/>" in real, (
        "the real project file grew geometry; this builder writes none")
    mine = bambu_3mf.MODEL_PART.decode()
    assert "<resources>\n </resources>" in mine and "<build/>" in mine


def test_every_relationship_and_pointer_names_a_member_that_is_in_the_archive(tmp_path):
    """A package that points at a member it does not contain is internally inconsistent, and a
    printer is entitled to refuse over it. This is the test that caught the thumbnail branch: the
    builder wrote `plate_1.png` into three relationships and the picture was never there to write,
    because a Bambu-flavoured G-code embeds none."""
    import re
    dest = tmp_path / "out.gcode.3mf"
    bambu_3mf.wrap(write_slice(tmp_path), dest)
    with zipfile.ZipFile(dest) as z:
        members = set(z.namelist())
        pointed: set[str] = set()
        for name in ("_rels/.rels", "Metadata/_rels/model_settings.config.rels"):
            pointed |= {t.lstrip("/") for t in re.findall(r'Target="([^"]+)"', z.read(name).decode())}
        for m in re.findall(r'value="(Metadata/[^"]+)"', z.read("Metadata/model_settings.config").decode()):
            pointed.add(m)
        for m in re.findall(r">(/Metadata/[^<]+)<", z.read("3D/3dmodel.model").decode()):
            pointed.add(m.lstrip("/"))
    assert pointed, "nothing in the package points at anything; the test is not reading it"
    assert pointed <= members, f"{sorted(pointed - members)} are pointed at and not in the archive"


def test_the_plate_gcode_is_the_sliced_file_byte_for_byte_and_the_md5_is_its_own(tmp_path):
    """The one thing that must never be wrong: the G-code the printer runs is the G-code that was
    sliced. The checksum member is Bambu's own, so it is checked against the bytes rather than
    against a second call to the same helper."""
    src = write_slice(tmp_path)
    dest = tmp_path / "out.gcode.3mf"
    bambu_3mf.wrap(src, dest)
    with zipfile.ZipFile(dest) as z:
        inside = z.read(bambu_3mf.PLATE_GCODE)
        claimed = z.read(bambu_3mf.PLATE_GCODE + ".md5").decode()
    assert inside == src.read_bytes()
    assert claimed == hashlib.md5(inside).hexdigest().upper()
    assert claimed == claimed.upper() and len(claimed) == 32, (
        "the A1's own md5 member is 32 UPPERCASE hex characters")


def test_the_facts_come_out_of_a_real_a1_slices_own_header(tmp_path):
    """The header keys are the ones a real A1 slice writes, and the bed name is mapped to Bambu's
    token rather than passed through."""
    facts = bambu_3mf.read_plate_facts(write_slice(tmp_path))
    assert facts.nozzle_diameter == 0.4
    assert facts.bed_type == "cool_plate", "Orca writes 'Cool Plate'; Bambu's token is 'cool_plate'"
    assert facts.filament_colours == ["#F2754E"]
    assert facts.filament_types == ["PLA"]
    assert facts.predicted_time_s == 1209, "20m 9s, from the Bambu-flavoured HEADER (there is no footer time)"
    assert facts.filament_g == 3.68
    assert facts.filament_count == 1


def test_the_verified_bed_name_maps_the_way_the_printers_own_pair_of_files_says():
    """THE ONE MAPPING THAT IS PROVEN END TO END. The A1's own Benchy project pairs
    `curr_bed_type = Textured PEI Plate` in its G-code with `"bed_type":"textured_plate"` in its
    `plate_1.json`. Both halves are read from the fixture here, so the table cannot drift away from
    the only example of it anyone has measured."""
    with zipfile.ZipFile(REAL_PROJECT) as z:
        gcode_head = z.read(bambu_3mf.PLATE_GCODE).decode()
        real_plate = json.loads(z.read("Metadata/plate_1.json"))
    # The reduced fixture's G-code is a stub, so the bed name comes from the member that kept it.
    assert real_plate["bed_type"] == "textured_plate"
    assert bambu_3mf.BED_TYPES["textured pei plate"] == real_plate["bed_type"]
    assert gcode_head, "the fixture's plate G-code is empty"


def test_a_bed_name_with_no_known_token_is_left_out_rather_than_guessed(tmp_path):
    """`Textured Cool Plate` and `Supertack Plate` are in Orca's enum and nothing on this machine
    says what Bambu calls them. An absent key is a thing the reader can see it was not told; a
    wrong one is a thing it believes."""
    src = write_slice(tmp_path, A1_SLICE_HEADER.replace("Cool Plate", "Supertack Plate"))
    facts = bambu_3mf.read_plate_facts(src)
    assert facts.bed_type is None
    assert "bed_type" not in json.loads(bambu_3mf.plate_json(facts))


def test_the_plate_json_keys_are_the_ones_the_printers_own_plate_json_uses():
    """Read out of the fixture, not restated: every key the builder writes must be a key the real
    file has, or it is a key this code invented."""
    with zipfile.ZipFile(REAL_PROJECT) as z:
        real = set(json.loads(z.read("Metadata/plate_1.json")))
    facts = bambu_3mf.PlateFacts(nozzle_diameter=0.4, bed_type="cool_plate",
                                 filament_colours=["#FFF"], filament_types=["PLA"],
                                 filament_mm=[100.0])
    mine = set(json.loads(bambu_3mf.plate_json(facts)))
    assert mine <= real, f"{sorted(mine - real)} are not keys the real plate_1.json has"
    assert {"filament_colors", "filament_ids", "first_extruder", "version"} <= mine


def test_the_filament_count_comes_from_the_lengths_and_not_from_the_colour_list(tmp_path):
    """THE TRAP, and it is in the A1's own file: its one-colour Benchy G-code declares
    `filament_colour = #FFFFFF;#7A7A7A;#000000`, because that header lists every slot in the profile
    and not the ones in play. Counting colours would make a one-colour plate look like three, which
    `wrap` would then refuse to send at all."""
    three = A1_SLICE_HEADER.replace("; filament_colour = #F2754E",
                                    "; filament_colour = #FFFFFF;#7A7A7A;#000000")
    facts = bambu_3mf.read_plate_facts(write_slice(tmp_path, three))
    assert len(facts.filament_colours) == 3
    assert facts.filament_count == 1, "three colours declared, one length used: it is a one-colour plate"


def test_a_plate_that_really_uses_two_filaments_is_refused_and_says_what_to_do(tmp_path):
    """Refusing is the point: the builder will not GUESS which spool each colour comes from, because
    getting that wrong prints the whole plate in the wrong colour for hours. The refusal names the route
    that works today rather than saying the printer cannot do it -- an A1 with an AMS prints four
    colours and the user's does."""
    two = A1_SLICE_HEADER.replace("; filament used [mm] = 1212.78",
                                  "; filament used [mm] = 1212.78, 300.00")
    src = write_slice(tmp_path, two)
    assert bambu_3mf.read_plate_facts(src).filament_count == 2
    with pytest.raises(bambu_3mf.PackageError) as e:
        bambu_3mf.wrap(src, tmp_path / "out.gcode.3mf")
    assert "2 filaments" in e.value.reason
    assert "Bambu Studio" in e.value.fix or "Handy" in e.value.fix
    assert "cannot" not in e.value.reason.lower() or "PrinterPilot" in e.value.reason


def test_a_file_that_is_already_a_bambu_project_is_recognised_by_its_contents():
    """The user can drop a Bambu Studio export straight in the queue. Wrapping an archive in an archive would
    hand the printer a project whose `plate_1.gcode` is a zip. The question is asked of the CONTENTS,
    never of the name, because a name is what the customer typed."""
    assert bambu_3mf.looks_like_a_bambu_project(REAL_PROJECT)


def test_plain_gcode_and_rubbish_are_both_not_projects(tmp_path):
    """A file that is not a readable zip is an answer, not an error: `wrap` treats it as plain
    G-code and the printer judges it."""
    assert not bambu_3mf.looks_like_a_bambu_project(write_slice(tmp_path))
    rubbish = tmp_path / "x.3mf"
    rubbish.write_bytes(b"PK\x03\x04 not really a zip")
    assert not bambu_3mf.looks_like_a_bambu_project(rubbish)
    zip_without_a_plate = tmp_path / "y.3mf"
    with zipfile.ZipFile(zip_without_a_plate, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
    assert not bambu_3mf.looks_like_a_bambu_project(zip_without_a_plate), (
        "a 3mf with a model and no plate G-code is a MODEL, not something to print")


# ---------------------------------------------------------------- which spool, read off the printer
def real_a1_state() -> dict:
    """A Bambu A1's own MQTT report, from the full-state capture already in the fixtures. Its AMS holds
    four loaded PLA trays, which is what this machine really has."""
    return json.loads((FIXTURES / "bambu_a1.json").read_text())["print"]


def test_the_four_loaded_slots_are_read_off_the_real_printers_report():
    assert bambu.ams_slots(real_a1_state()) == [0, 1, 2, 3]


def test_the_spool_is_the_one_already_at_the_hotend():
    """The choice that needs no filament change. Asserted against the fixture's OWN `tray_now` rather than
    a literal, and then again with it moved, so this pins the rule ("follow the hotend") and not a
    coincidence of when the capture was taken. On the live machine that value was 2 and the driver chose
    slot 2."""
    state = real_a1_state()
    at_hotend = int(state["ams"]["tray_now"])
    assert bambu.ams_choice(state) == (True, [at_hotend])

    moved = real_a1_state()
    moved["ams"]["tray_now"] = "2"
    assert bambu.ams_choice(moved) == (True, [2]), "the mapping must follow tray_now"
    assert at_hotend != 2, "the fixture happens to agree with the literal; the test proves nothing"


def test_the_lowest_loaded_slot_is_used_when_nothing_is_at_the_hotend():
    state = real_a1_state()
    state["ams"]["tray_now"] = "255"            # the printer's way of saying "none"
    assert bambu.ams_choice(state) == (True, [0])


def test_no_ams_means_the_external_spool_and_is_not_defaulted():
    """`(False, [])` is Bambu's "use the external spool". It is read from the machine and never assumed: on
    a Bambu A1 the AMS holds four reels and `vt_tray` is EMPTY, so a hardcoded `use_ams: False` would
    have sent his print to an empty spool holder."""
    assert bambu.ams_choice({}) == (False, [])
    assert bambu.ams_choice({"ams": {"ams": []}}) == (False, [])
    empty_trays = {"ams": {"ams": [{"id": "0", "tray": [{"id": "0"}, {"id": "1", "tray_type": ""}]}],
                           "tray_now": "255"}}
    assert bambu.ams_choice(empty_trays) == (False, []), "a tray with no tray_type is an empty slot"


# ---------------------------------------------------------------- the request that starts the print
def test_the_start_payload_carries_the_fields_the_printer_records_for_itself():
    """THE FIELD SET IS READ OUT OF THE PRINTER'S OWN TASK RECORD, not restated here.

    `1_0.2mm layer, 2 walls, 15% infill.bbl` is what the A1 wrote when one of the user's own prints
    started. Its keys are the parameters a start carries; the printer spells them with spaces and the
    MQTT request uses underscores, which is the only transformation this test allows.

    The point is that the SET is not ours. If `project_file_payload` ever grows a flag the printer
    has no record of, or drops one it does, this fails and names it.
    """
    record = json.loads(REAL_TASK_RECORD.read_text())
    # The record's own keys, minus the four that describe the stored file rather than the request.
    expected = {k.replace(" ", "_") for k in record} - {"file_path", "subtask_id", "file_size", "md5"}
    payload = bambu.project_file_payload("job.gcode.3mf", use_ams=True, ams_mapping=[2])["print"]
    missing = expected - set(payload)
    assert not missing, f"the printer records {sorted(missing)} for a start and the payload omits it"
    # And nothing invented: every flag in the payload is either in the record or a transport field.
    transport = {"sequence_id", "command", "param", "url", "project_id", "profile_id", "task_id",
                 "subtask_id"}
    invented = set(payload) - expected - transport
    assert not invented, f"{sorted(invented)} appear in no record the printer wrote"


def test_the_start_payload_values_are_the_ones_the_printers_record_shows():
    """Not just the field names -- the CALIBRATION CHOICES. A print started from the hub should calibrate the
    way the user's prints already do, and the only statement of how they do is the record the printer wrote.
    Picking these by taste is how a hub print behaves differently from a Studio print for reasons nobody can
    later explain."""
    record = json.loads(REAL_TASK_RECORD.read_text())
    payload = bambu.project_file_payload("job.gcode.3mf", use_ams=True, ams_mapping=[2])["print"]
    # None of these is spelled with a space in the record, so no key mapping is needed here.
    for key in ("timelapse", "bed_leveling", "flow_cali", "vibration_cali", "layer_inspect",
                "xy_mech_mode_sweep", "auto_recovery", "manual_color_change"):
        assert payload[key] == record[key], (
            f"{key}: the printer's own record of the user's print says {record[key]!r}")


def test_the_start_payload_points_at_the_plate_gcode_and_the_uploaded_file():
    payload = bambu.project_file_payload("My Cube.gcode.3mf", use_ams=False, ams_mapping=[])["print"]
    assert payload["command"] == "project_file"
    assert payload["param"] == bambu_3mf.PLATE_GCODE == "Metadata/plate_1.gcode"
    assert payload["url"] == "ftp:///cache/My Cube.gcode.3mf"
    assert payload["subtask_name"] == "My Cube", "the suffix is stripped, as the printer's records read"
    assert payload["use_ams"] is False and payload["ams_mapping"] == []
    assert payload["task_id"] == "0", "a LAN start carries no cloud task, and bambu_identity reads 0 as none"


def test_the_upload_directory_is_the_one_the_printers_own_record_resolves_to():
    """`UPLOAD_DIR` is measured, not chosen: the printer's record says the file it printed was at
    `/sdcard/cache/...`, and the FTP root the hub logs into is that `/sdcard`."""
    record = json.loads(REAL_TASK_RECORD.read_text())
    assert record["file path"].startswith("/sdcard" + bambu.UPLOAD_DIR + "/")
    assert bambu.UPLOAD_URL_PREFIX.endswith(bambu.UPLOAD_DIR + "/")


# ---------------------------------------------------------------- the capability, and its one switch
def driver(state: dict | None = None) -> bambu.BambuDriver:
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"},
                          "127.0.0.1", {"serial": "X", "access_code": "0"})
    d._state = state or {}
    return d


def test_start_is_declared_exactly_when_it_has_been_fired_at_a_real_printer():
    """THE COUPLING, held in both directions, because a half-done flip is the dangerous state.

    `start` is implemented -- the upload is proven against a Bambu A1 and the payload is built from
    the printer's own records -- and the real `project_file` has never been published. So the capability is
    withheld, which keeps the row off the screen exactly as it is today.

    This test does not judge whether withholding is right; it makes the constant and the capability
    list say the SAME thing. Declaring a capability the machine has never served is how a row gets
    on the screen that opens and refuses, which is the fault
    `test_capabilities_are_servable.py` exists to prevent.
    """
    caps = set(driver().capabilities)
    if bambu.START_FIRED_ON_HARDWARE:
        assert "start" in caps, "the start has been fired on hardware; declare the capability"
        assert driver().commands_for("start", {"file": "a.gcode.3mf"}), (
            "declared and then unable to build a command form")
    else:
        assert "start" not in caps, (
            "START_FIRED_ON_HARDWARE is False, so `start` must not be offered: the file would be "
            "sent and the print refused, which is a broken row on the user's printer screen")


def test_no_print_has_been_started_on_a_bambu_from_this_hub():
    """THE FACT, pinned separately from the coupling above, because the coupling cannot catch a flip.

    `test_start_is_declared_exactly_when_it_has_been_fired_at_a_real_printer` reads the constant and
    the capability list and checks they agree -- so flipping the constant moves BOTH sides and that
    test keeps passing. Proven by the revert-check, which scored it NOT PINNED. A test that passes
    with the change reverted pins nothing, and the change here is precisely the decision not to
    declare `start` yet.

    So this asserts the state of knowledge directly: no `project_file` request has ever been published
    to a Bambu printer by this code. The upload half IS proven -- a real slice wrapped, stored in the
    user's A1's `/cache`, read back byte-identical -- and the start is not.

    WHEN A REAL START SUCCEEDS, delete this test in the same change that flips the constant, and say in
    the commit message which printer it ran on and what it printed. That is the whole purpose of the
    test: it makes the flip a deliberate, recorded act rather than a one-character edit that quietly
    puts a row on the user's printer screen.
    """
    assert bambu.START_FIRED_ON_HARDWARE is False, (
        "START_FIRED_ON_HARDWARE is True. If a print really has been started on a Bambu from this "
        "hub, delete this test and record which printer and which file in the commit message. If it "
        "has not, set it back to False: declaring `start` sends the user's file and then fails to start "
        "it, and he meets a broken feature he was told worked."
    )


def test_the_start_machinery_is_all_there_whatever_the_capability_says():
    """The capability gates the ROW; it must not be the only thing holding the code up. The U1's
    multicolour feature was 2,209 lines of working code nobody could reach because `send()` checks
    the capability first. Here the pieces are reachable and tested on their own merits, so flipping the constant
    is a declaration and not an implementation."""
    state = real_a1_state()
    d = driver(state)
    at_hotend = int(state["ams"]["tray_now"])
    kind, payload = d.build_message("start", {"file": "job.gcode.3mf"})
    assert kind == "print"
    assert payload["print"]["command"] == "project_file"
    assert payload["print"]["ams_mapping"] == [at_hotend], (
        "the mapping must come from the live AMS report, not from a default")
    assert d.form_of(payload) == f"BAMBU_PROJECT_FILE FILE=job AMS={at_hotend}"
    assert bambu.BambuDriver._upload_gcode is not Driver._upload_gcode, (
        "the driver still inherits the base class's refusal to send a file")


def test_the_command_form_names_the_spool_so_the_audit_record_can_be_read_later():
    """A start whose mapping is wrong prints the whole plate in the wrong colour for hours. The
    audit line is what makes that answerable afterwards instead of a mystery."""
    d = driver()
    assert d.form_of(bambu.project_file_payload("x.gcode.3mf", use_ams=False, ams_mapping=[])) == \
        "BAMBU_PROJECT_FILE FILE=x AMS=none"
    assert d.form_of(bambu.project_file_payload("x.gcode.3mf", use_ams=True, ams_mapping=[0, 3])) == \
        "BAMBU_PROJECT_FILE FILE=x AMS=0,3"


@pytest.mark.parametrize("name", ["", "/etc/passwd", "../x.3mf", "sub/dir.3mf", ".", "..",
                                  "notajob.txt", "model.stl"])
def test_a_name_that_is_not_a_plain_job_file_is_refused(name):
    """`BadArgs`, not `Unsupported`: the action is recognised and the argument is wrong. The
    executor turns the two into different answers, and `test_capabilities_are_servable` reads the
    distinction as "does this driver do this at all"."""
    with pytest.raises(BadArgs):
        driver().build_message("start", {"file": name})


def test_the_start_is_not_on_the_mid_print_allowlist():
    """A start is never a pre-approved mid-print command. Nothing in the Bambu safety profile names
    `BAMBU_PROJECT_FILE`, so mid-print it can only ever reach a card, and the queue refuses before
    that anyway because the printer is not in a free state."""
    import json as _json
    from pathlib import Path as _Path
    profiles = _json.loads(
        (_Path(__file__).parent.parent / "printerpilot_hub" / "safety_profiles.json").read_text())
    forms = _json.dumps(profiles["families"]["bambu"]["forms"])
    assert "PROJECT_FILE" not in forms and "project_file" not in forms


# ---------------------------------------------------------------- the upload, against a fake FTP
class FakeFTP:
    """Stands in for the printer's FTP service. Built from what the REAL A1 answered: a Unix-style `LIST`
    of `/cache`, a `STOR` that stores the bytes, and a `SIZE` that answers with the length it stored.
    The one behaviour that is NOT modelled is the one that broke the real upload -- the missing TLS
    `close_notify` -- because that lives in `ImplicitFTPS.storbinary` and is a socket fact a fake cannot
    have; it is recorded in that method's docstring instead."""

    def __init__(self, existing: dict[str, int] | None = None, size_fails: bool = False,
                 store_short: bool = False, list_fails: bool = False):
        self.files = dict(existing or {})
        self.size_fails, self.store_short, self.list_fails = size_fails, store_short, list_fails
        self.stored: dict[str, bytes] = {}
        self.quit_called = False

    def retrlines(self, cmd, callback):
        assert cmd == f"LIST {bambu.UPLOAD_DIR}"
        if self.list_fails:
            raise error_perm("550 cannot read that")
        for name, size in self.files.items():
            callback(f"-rw-rw-rw-   1 root  root  {size} Oct 11 21:14 {name}")

    def storbinary(self, cmd, fp, blocksize=8192, callback=None, rest=None):
        prefix = f"STOR {bambu.UPLOAD_DIR}/"
        assert cmd.startswith(prefix), cmd
        name = cmd[len(prefix):]
        data = b""
        while chunk := fp.read(blocksize):
            data += chunk
            if callback:
                callback(chunk)
        self.stored[name] = data
        self.files[name] = len(data) - 1 if self.store_short else len(data)

    def size(self, path):
        if self.size_fails:
            raise OSError("this firmware does not answer SIZE")
        return self.files[path.rsplit("/", 1)[-1]]

    def quit(self):
        self.quit_called = True


def driver_with_ftp(ftp: FakeFTP, state: dict | None = None) -> bambu.BambuDriver:
    d = driver(state)
    d._ftp = lambda: ftp          # type: ignore[method-assign]
    return d


async def test_a_sliced_plate_is_wrapped_and_stored_under_a_gcode_3mf_name(tmp_path):
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    src = write_slice(tmp_path)
    stored = await d.upload_gcode(src, "cube.gcode")
    assert stored == "cube.gcode.3mf", "the printer prints a project, so that is what it is sent"
    assert ftp.quit_called, "the control connection is always closed"
    with zipfile.ZipFile(tmp_path / "check.3mf", "w"):
        pass
    (tmp_path / "got.3mf").write_bytes(ftp.stored[stored])
    with zipfile.ZipFile(tmp_path / "got.3mf") as z:
        assert z.read(bambu_3mf.PLATE_GCODE) == src.read_bytes(), (
            "the G-code the printer would run is not the G-code that was sliced")


async def test_an_existing_bambu_project_is_sent_as_it_is(tmp_path):
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    stored = await d.upload_gcode(REAL_PROJECT, "benchy.gcode.3mf")
    assert stored == "benchy.gcode.3mf"
    assert ftp.stored[stored] == REAL_PROJECT.read_bytes(), "it was re-wrapped instead of forwarded"


async def test_an_upload_never_overwrites_a_file_the_customer_already_has(tmp_path):
    """And the number lands BEFORE the file type, not inside it. `.gcode.3mf` is two extensions, so
    splitting at the last dot gives `cube.gcode (2).3mf` -- a working name that reads as damaged on
    the printer's own screen. `unused_name`'s `suffix` is what keeps it whole."""
    ftp = FakeFTP(existing={"cube.gcode.3mf": 10})
    d = driver_with_ftp(ftp)
    stored = await d.upload_gcode(write_slice(tmp_path), "cube.gcode")
    assert stored == "cube (2).gcode.3mf"
    assert ftp.files["cube.gcode.3mf"] == 10, "the customer's file was modified"

    ftp2 = FakeFTP(existing={"cube.gcode.3mf": 10, "cube (2).gcode.3mf": 10})
    assert await driver_with_ftp(ftp2).upload_gcode(write_slice(tmp_path), "cube.gcode") == \
        "cube (3).gcode.3mf"


async def test_a_short_store_is_refused_rather_than_started(tmp_path):
    """A truncated G-code is the one failure here that costs a whole print rather than a retry, so
    the driver refuses and says where the bad copy is."""
    ftp = FakeFTP(store_short=True)
    d = driver_with_ftp(ftp)
    with pytest.raises(DriverError) as e:
        await d.upload_gcode(write_slice(tmp_path), "cube.gcode")
    assert "incomplete" in e.value.fix
    assert "bytes of a" in e.value.reason


async def test_an_unreadable_listing_fails_the_send_rather_than_risking_an_overwrite(tmp_path):
    """RAISED IN REVIEW. This used to fall through with an empty listing, so that a failed `LIST` could not
    stop a send. That is the wrong trade: with nothing known to be on the printer, `unused_name` has no
    collision to avoid and `STOR` overwrites whatever shares the name. "Never overwrite something the
    customer already has there" is the whole reason that call exists, and a 149 MB job sits in this very
    directory on the real machine. A failed send costs a retry."""
    ftp = FakeFTP(existing={"cube.gcode.3mf": 999}, list_fails=True)
    d = driver_with_ftp(ftp)
    with pytest.raises(DriverError) as e:
        await d.upload_gcode(write_slice(tmp_path), "cube.gcode")
    assert not ftp.stored, "bytes were sent without knowing what was already there"
    assert ftp.files["cube.gcode.3mf"] == 999, "the customer's file was overwritten"
    assert "Nothing was sent" in e.value.fix


async def test_an_error_from_the_printers_file_server_is_said_in_plain_words(tmp_path):
    """A send the printer really did stop taking (the row read "something unexpected went wrong"). The
    after-the-last-byte case, where the file is whole, is an earlier change's; this is the send that genuinely failed.
    MUTATION: drop the `except FTPError` in `_upload_gcode` -> `error_temp` escapes as an unexpected error -> red."""
    class Stops(FakeFTP):
        def storbinary(self, *a, **k):
            raise error_temp("426 Failure reading network stream.")
    with pytest.raises(DriverError) as e:
        await driver_with_ftp(Stops()).upload_gcode(REAL_PROJECT, "benchy.gcode.3mf")
    assert e.value.reason == "the printer stopped receiving it partway through", e.value.reason


@pytest.mark.parametrize("given,expected", [
    ("cube.gcode", "cube.gcode.3mf"),
    ("cube", "cube.gcode.3mf"),
    ("cube.3mf", "cube.gcode.3mf"),
    # The one review found: a G-code file the customer named `x.gcode.3mf`. Stripping one suffix of
    # each kind left `cube.gcode` and produced `cube.gcode.gcode.3mf`.
    ("cube.gcode.3mf", "cube.gcode.3mf"),
    ("cube.3mf.gcode", "cube.gcode.3mf"),
    (".gcode", ".gcode.gcode.3mf"),     # a name that is ONLY a suffix keeps it; it is all it has
])
async def test_the_stored_name_carries_exactly_one_project_suffix(tmp_path, given, expected):
    ftp = FakeFTP()
    stored = await driver_with_ftp(ftp).upload_gcode(write_slice(tmp_path), given)
    assert stored == expected
    assert stored.count(".gcode.3mf") == 1 or given == ".gcode"


async def test_a_printer_that_cannot_answer_size_is_not_treated_as_a_failure(tmp_path):
    """The bytes did go. Refusing on a missing confirmation would mean never being able to send to a
    printer whose firmware is quieter than this one's."""
    ftp = FakeFTP(size_fails=True)
    d = driver_with_ftp(ftp)
    assert await d.upload_gcode(write_slice(tmp_path), "cube.gcode") == "cube.gcode.3mf"


async def test_progress_counts_the_bytes_that_actually_go_over_the_wire(tmp_path):
    """The archive is smaller than the G-code inside it, so a progress bar fed the G-code's size
    would stop short of the end and never arrive."""
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    seen: list[tuple[int, int]] = []
    stored = await d.upload_gcode(write_slice(tmp_path), "cube.gcode", lambda s, t: seen.append((s, t)))
    assert seen, "no progress was reported at all"
    sent, total = seen[-1]
    assert sent == total == len(ftp.stored[stored])
    assert all(s <= t for s, t in seen), "progress went past the end"


async def test_a_multi_filament_plate_is_refused_before_a_byte_is_sent(tmp_path):
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    two = A1_SLICE_HEADER.replace("; filament used [mm] = 1212.78",
                                  "; filament used [mm] = 1212.78, 300.00")
    with pytest.raises(DriverError) as e:
        await d.upload_gcode(write_slice(tmp_path, two), "two.gcode")
    assert not ftp.stored, "the file was sent and then refused"
    assert "2 filaments" in e.value.reason


@pytest.mark.parametrize("name", ["../escape.gcode", "sub/dir.gcode", "", "."])
async def test_an_upload_name_that_is_not_a_plain_file_name_is_refused(tmp_path, name):
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    with pytest.raises(BadArgs):
        await d.upload_gcode(write_slice(tmp_path), name)
    assert not ftp.stored


def test_the_storbinary_override_does_not_wait_for_a_tls_shutdown():
    """THE BUG THAT ONLY THE REAL PRINTER COULD SHOW, pinned here so it cannot come back.

    `FTP_TLS.storbinary` ends by calling `conn.unwrap()`, which sends a TLS `close_notify` and blocks for the
    peer's. The A1 never sends one. Measured on the live machine: the transfer itself SUCCEEDED -- a
    51,802-byte file arrived as 51,802 bytes and the control channel reported `226` -- and then the client sat
    for the full socket timeout and raised `TimeoutError`. So a good upload was reported to the user as a lost
    connection, with his file sitting on the printer. That is worse than a plain failure, because the hub's
    story and the printer's disagree.

    No fake can reproduce the missing `close_notify` -- it is a socket fact. What this test CAN do
    is hold the fix in place: the override must not reach for `unwrap` at all, must close the data
    connection, and must still read the server's final response.
    """
    class FakeConn:
        def __init__(self):
            self.sent, self.closed, self.unwrapped = b"", False, False

        def sendall(self, data):
            self.sent += data

        def close(self):
            self.closed = True

        def unwrap(self):
            self.unwrapped = True
            raise AssertionError(
                "storbinary called conn.unwrap(); the A1 never answers it and a successful upload "
                "is then reported as a lost connection")

    conn = FakeConn()
    ftp = bambu.ImplicitFTPS.__new__(bambu.ImplicitFTPS)
    calls: list[str] = []
    ftp.voidcmd = lambda cmd: calls.append(cmd)            # type: ignore[method-assign]
    ftp.transfercmd = lambda cmd, rest=None: conn          # type: ignore[method-assign]
    ftp.voidresp = lambda: calls.append("voidresp") or "226"  # type: ignore[method-assign]

    import io
    out = ftp.storbinary("STOR /cache/x.gcode.3mf", io.BytesIO(b"abcdefgh"), blocksize=3)

    assert conn.sent == b"abcdefgh", "the bytes did not all go"
    assert conn.closed, "the data connection was left open"
    assert not conn.unwrapped
    assert "TYPE I" in calls, "binary mode was not set"
    assert "voidresp" in calls, "the server's final response was never read, so a refusal would be missed"
    assert out == "226"


def test_the_download_direction_is_left_alone():
    """`retrbinary` is NOT overridden and must not be: on a download the server finishes first and
    does send `close_notify` -- which is what ends the read loop -- so its `unwrap` returns at once.
    Overriding both would be cargo-culting a fix for an asymmetry that only exists one way, and the
    job-file fetch this driver has always had works today."""
    from ftplib import FTP_TLS
    assert "storbinary" in vars(bambu.ImplicitFTPS), "the upload override is the point of the class"
    assert "retrbinary" not in vars(bambu.ImplicitFTPS)
    assert bambu.ImplicitFTPS.retrbinary is FTP_TLS.retrbinary


async def test_the_base_class_refusal_is_gone_for_bambu(tmp_path):
    """Before this change `upload_gcode` on a Bambu reached `Driver._upload_gcode` and raised
    `Unsupported`, so nothing the hub sliced could ever reach the A1."""
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    try:
        await d.upload_gcode(write_slice(tmp_path), "cube.gcode")
    except Unsupported:  # pragma: no cover
        pytest.fail("the Bambu driver still inherits the base class's refusal to send a file")


def test_every_data_connection_resumes_the_control_connections_tls_session(monkeypatch):
    """THE H3C REFUSES A DATA CONNECTION THAT DOES NOT RESUME THE CONTROL SESSION (measured, vsFTPd 3.0.5: ``522 SSL
    connection failed: session reuse required``). Every LIST, NLST and RETR failed, so no H3C job file was ever
    read: no picture, no title, no copy of the print.

    The data socket must be wrapped exactly ONCE, and that one wrap must carry the control connection's session. The
    old code let ``FTP_TLS.ntransfercmd`` wrap it first with no session, so its own session-carrying wrap never ran."""
    import ftplib
    import socket
    import types

    raw, other = socket.socketpair()
    try:
        monkeypatch.setattr(ftplib.FTP, "ntransfercmd", lambda self, cmd, rest=None: (raw, None))
        wraps: list[dict] = []

        class Ctx:
            def wrap_socket(self, sock, **kw):
                wraps.append(kw)
                return ("wrapped", sock)

        ftp = bambu.ImplicitFTPS.__new__(bambu.ImplicitFTPS)
        ftp.context = Ctx()
        ftp._prot_p = True
        ftp._sock = types.SimpleNamespace(session="CONTROL-SESSION")
        ftp.host = "192.168.50.15"

        conn, _ = ftp.ntransfercmd("NLST /")

        assert len(wraps) == 1, f"the data socket was wrapped {len(wraps)} times; only the first wrap's session counts"
        assert wraps[0].get("session") == "CONTROL-SESSION", "the data connection did not resume the control session"
        assert conn == ("wrapped", raw)

        # PROT C (never used by this driver, but the switch must still mean plain): no wrap at all.
        wraps.clear()
        ftp._prot_p = False
        conn, _ = ftp.ntransfercmd("NLST /")
        assert wraps == [] and conn is raw
    finally:
        raw.close()
        other.close()


# ------------------------------------------------------------------ the project's model id (H3C)
def _with_model_id(src, dest, value):
    """A copy of `src` whose slice_info names `value` as printer_model_id (None: the key removed)."""
    import re as _re
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "Metadata/slice_info.config":
                data = _re.sub(rb'\s*<metadata key="printer_model_id" value="[^"]*"/>', b"", data)
                if value is not None:
                    data = data.replace(b'<metadata key="index"',
                                        f'<metadata key="printer_model_id" value="{value}"/>\n    <metadata key="index"'
                                        .encode(), 1)
            zout.writestr(item, data)
    return dest


@pytest.mark.parametrize("value,sent", [("", False), ("N10", False), ("N2S", True), (None, True)])
async def test_a_project_naming_no_model_or_another_printers_is_refused_before_sending(tmp_path, value, sent):
    """Tonight's file said printer_model_id "" and the H3C refused it at the start (0502-4014). On this A1 driver a
    blank id or the H3C's N10 is refused with words and NOTHING is stored; A1's own N2S, or no key at all (the hub's
    own wrapper), goes. MUTANT: delete the `model_id_problem` check in `_upload_gcode`."""
    ftp = FakeFTP()
    d = driver_with_ftp(ftp)
    proj = _with_model_id(REAL_PROJECT, tmp_path / "p.gcode.3mf", value)
    assert bambu_3mf.printer_model_id(proj) == value
    if sent:
        assert await d.upload_gcode(proj, "p.gcode.3mf") == "p.gcode.3mf"
    else:
        with pytest.raises(BadArgs) as e:
            await d.upload_gcode(proj, "p.gcode.3mf")
        assert "Nothing was sent" in e.value.fix and "printer" in e.value.reason
        assert ftp.stored == {}, "a file the printer would refuse reached it"



class Err426AfterFullSend(FakeFTP):
    """The H3C: every byte stored, then "426 Failure reading network stream"."""

    def __init__(self, *a, short=False, **k):
        super().__init__(*a, **k)
        self.short = short

    def storbinary(self, cmd, fp, blocksize=8192, callback=None):
        super().storbinary(cmd, fp, blocksize, callback)
        if self.short:
            stored_name = cmd.rsplit("/", 1)[-1]
            self.files[stored_name] -= 1          # the printer kept one byte fewer than was sent
        from ftplib import error_temp
        raise error_temp("426 Failure reading network stream.")


async def test_an_error_after_the_last_byte_is_a_good_upload_when_the_printer_holds_it_whole(tmp_path):
    """MUTATION: re-raise every storbinary error -> the H3C's good 85 MB send is reported as failed."""
    ftp = Err426AfterFullSend()
    stored = await driver_with_ftp(ftp).upload_gcode(REAL_PROJECT, "benchy.gcode.3mf")
    assert stored == "benchy.gcode.3mf" and ftp.stored[stored] == REAL_PROJECT.read_bytes()


async def test_an_error_after_a_short_store_still_fails(tmp_path):
    """The printer holds fewer bytes than were sent: that is a failed upload, said as one."""
    from ftplib import error_temp
    import pytest
    ftp = Err426AfterFullSend(short=True)
    d = driver_with_ftp(ftp)
    d.SETTLE_EVERY_S = 0
    with pytest.raises((error_temp, bambu.DriverError)):
        await d.upload_gcode(REAL_PROJECT, "benchy.gcode.3mf")


async def test_a_printer_still_writing_after_the_last_byte_is_waited_for(tmp_path):
    """The A1: 29.6 of 36.6 MB on the card when the last byte had gone, sign-ins refused for a moment, and
    whole a minute later. MUTATION: look only once in `_stored_whole` -> a good upload is reported as lost, red."""
    whole = REAL_PROJECT.stat().st_size

    class StillWriting(FakeFTP):
        looks = iter([whole // 2, None, whole * 3 // 4, None, None, whole])

        def storbinary(self, *a, **k):
            super().storbinary(*a, **k)
            raise TimeoutError("timed out")

        def size(self, path):
            n = next(self.looks)
            if n is None:
                raise EOFError
            return n
    d = driver_with_ftp(StillWriting())
    d.SETTLE_EVERY_S = 0
    assert await d.upload_gcode(REAL_PROJECT, "benchy.gcode.3mf") == "benchy.gcode.3mf"
