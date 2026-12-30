"""The user's Printers screen, build 40: (1) the Snapmaker U1's nine-macaroon plate showed ONE macaroon; (2) a print that FINISHED, on a
printer Klipper has since shut down, read "Layer 279/279. Finishing. Rough guess" with an Error badge.

(1) was the plate step deciding "the model already holds every copy": the macaroon is ONE object of twelve coloured PARTS, and
the object counter counted names, parts included, so 13 >= 9. (2) was the raw Klipper JSON being the card's only words.
Every test names the MUTATION that turns it red.
"""
from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

from printerpilot_hub import plate_layout as pl
from printerpilot_hub import print_files as pf
from printerpilot_hub import shutdown_incident as si
from printerpilot_hub.drivers.moonraker import parse_status

from test_plate_layout import box_3mf, gcode_with


def parted_3mf(path: Path, parts: int = 12) -> Path:
    """The real macaroon's shape: ONE object whose model_settings.config names the object and then each coloured part."""
    box_3mf(path, names=("Bun",))
    cfg = ('<config><object id="14"><metadata key="name" value="Bun"/>'
           + "".join(f'<part id="{i}" subtype="normal_part"><metadata key="name" value="Part{i}.stl"/></part>'
                     for i in range(1, parts + 1))
           + "</object></config>")
    with zipfile.ZipFile(path) as z:
        keep = {n: z.read(n) for n in z.namelist() if n != "Metadata/model_settings.config"}
    with zipfile.ZipFile(path, "w") as z:
        for n, b in keep.items():
            z.writestr(n, b)
        z.writestr("Metadata/model_settings.config", cfg)
    return path


def test_parts_of_one_object_are_not_objects(tmp_path):
    """MUTANT: make `model_object_count` count `<metadata key="name">` again."""
    src = parted_3mf(tmp_path / "Macaroon.3mf")
    assert pf.model_object_count(src) == 1
    assert pl.source_object_count(src) == 1


def test_nine_copies_of_a_one_object_model_with_many_parts_is_a_plate(tmp_path):
    """The U1 case. MUTANT: revert `source_object_count` to `len(print_files.model_objects(source))`."""
    src = parted_3mf(tmp_path / "Macaroon.3mf")
    g = gcode_with(tmp_path / "Macaroon-9up.gcode", [(50 + 30 * i, 40, 10, 5) for i in range(9)])
    res = pl.layout(g, src)
    assert res.get("available") is True and len(res["instances"]) == 9


def test_a_model_that_really_holds_every_copy_is_still_left_alone(tmp_path):
    src = box_3mf(tmp_path / "Plate.3mf", names=("Owl", "Owl2", "Owl3"))
    assert pf.model_object_count(src) == 3


# ------------------------------------------------------------------------------------------------ the finished print
U1_TEXT = ('{"coded": "0003-0522-0005-0008", "oneshot": 0, "msg":"Lost communication with MCU \'e3\'"}\n'
           'Once the underlying issue is corrected, use the\n"FIRMWARE_RESTART" command to reset the firmware, reload the\n'
           'config, and restart the host software.\nPrinter is shutdown\n')


def status(print_state: str):
    return parse_status({"print_stats": {"state": print_state, "filename": "Macaroon_fidget-U1-9up.gcode",
                                         "info": {"current_layer": 279, "total_layer": 279}},
                         "webhooks": {"state": "shutdown", "state_message": U1_TEXT}}, printer_id="snapmaker-u1")


def test_e_numbers_are_toolheads_counted_from_one():
    """MUTANT: drop the `+ 1`, or `toolhead_lost` in `plain_cause`."""
    assert si.toolhead_lost(U1_TEXT) == 4
    assert si.toolhead_lost("Lost communication with MCU 'e0'") == 1
    assert si.toolhead_lost("Lost communication with MCU 'mcu'") is None
    assert "controller board" in si.plain_cause("Lost communication with MCU 'mcu'")


def test_a_finished_print_on_a_shut_down_printer_is_an_error_now_but_says_the_print_was_fine():
    """Error (it cannot print), no job card, and words that say the print itself finished.
    MUTANT: put the `ps.get("state") == "complete"` wording branch back to the generic one."""
    out = status("complete")
    assert out["state"] == "error" and out["job"] is None
    assert [(a["level"], a["text"]) for a in out["alerts"]] == [("error",
        "Print finished. The printer has since stopped: it lost contact with toolhead 4. "
        "It needs a restart before the next print.")]


def test_a_shutdown_mid_print_is_an_error_in_plain_words_and_keeps_klippers_text_as_detail():
    for st in ("printing", "paused"):
        out = status(st)
        a = out["alerts"][0]
        assert out["state"] == "error" and a["level"] == "error"
        assert a["text"] == "Shut down: it lost contact with toolhead 4." and a["detail"] == U1_TEXT


def test_no_incident_and_so_no_push_for_a_finished_print_but_the_urgent_path_stays_for_mid_print():
    """MUTANT: open an incident when the previous state was not a print (a finished print would push)."""
    async def run(print_state, prev):
        inc = si.ShutdownIncidents(root=Path("/nonexistent-incident-root"))
        p = {"id": "snapmaker-u1", "name": "Snapmaker U1", "family": "moonraker", "online": True, **status(print_state)}
        return await inc.observe(p, prev)
    assert asyncio.run(run("complete", "complete")) is None
    assert asyncio.run(run("printing", "printing")) is not None


def test_a_stopped_printer_is_not_offered_a_start():
    """MUTANT: drop the `stopped` term in `print_queue.free_to_start`."""
    from printerpilot_hub import print_queue as q
    ok = {"online": True, "state": "idle", "capabilities": ["start"], "alerts": []}
    assert q.free_to_start(ok)
    assert not q.free_to_start({**ok, "alerts": [{"id": "klippy-shutdown", "level": "warn", "text": "x"}]})
