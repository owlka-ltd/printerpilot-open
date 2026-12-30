"""The H3C's printer page after "SV08Max_duct_parts_ABS" finished: tray rows read "Slot 516 PLA" and "Slot 517 ABS", and
"Elapsed 9h 9m" kept counting on a print that ran 21:44 to 00:18.

The tray shape is MEASURED on the real H3C (hub `GET /v1/printers/bambu-h3c/trays`): an AMS 3H reported as `ams_id` 32,
trays 4 and 5, which the hub keys as slots 516 and 517. (The FTPS half of that morning's fix is pinned in
test_bambu_send.py.) Each docstring names the MUTATION that turns it red.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from printerpilot_hub.drivers import bambu, bambu_mapping

NOW = datetime(2025, 11, 1, 9, 3, tzinfo=timezone.utc)


def measured_h3c_state() -> dict:
    return {"gcode_state": "FINISH", "subtask_name": "SV08Max_duct_parts_ABS", "mc_percent": 100,
            "layer_num": 102, "total_layer_num": 102,
            "ams": {"tray_now": "255", "ams": [{"id": "32", "info": "10006", "tray": [
                {"id": "4", "tray_type": "PLA", "tray_color": "757575FF", "tray_info_idx": "GFL99", "remain": 72},
                {"id": "5", "tray_type": "ABS", "tray_color": "87909AFF", "tray_info_idx": "GFB00", "remain": 74},
            ]}]}}


# ---------------------------------------------------------------- 2. tray names people can read
def test_the_h3c_rack_is_ams_1_not_slot_516_or_ams_33():
    """MUTANT: label with `ams_id + 1` (gives "AMS 33, slot 5"), or drop `label` from `parse_status`'s materials."""
    mats = bambu.parse_status(measured_h3c_state(), printer_id="bambu-h3c", now=NOW)["materials"]
    assert [(m["slot"], m["label"]) for m in mats] == [(516, "AMS 1, slot 5"), (517, "AMS 1, slot 6")]


def test_the_tray_list_carries_the_same_label():
    """MUTANT: drop `label` from `loaded_trays`. The picker and the status rows must call a tray the same thing."""
    trays = bambu_mapping.loaded_trays(measured_h3c_state())
    assert [(t["slot"], t["ams_id"], t["slot_id"], t["label"]) for t in trays] == [
        (516, 32, 4, "AMS 1, slot 5"), (517, 32, 5, "AMS 1, slot 6")]


def test_units_are_numbered_in_the_printers_own_order():
    """MUTANT: number units in report order instead of by id, or start at 0. A classic set of AMS units (ids 0-3) still
    reads AMS 1..4 by id, so an A1 or X1 keeps the numbers its own screen uses."""
    st = {"ams": {"ams": [{"id": "1", "tray": []}, {"id": "0", "tray": []}, {"id": "128", "tray": []}]}}
    assert bambu_mapping.unit_numbers(st) == {0: 1, 1: 2, 128: 3}
    assert bambu_mapping.place_label({0: 1}, 0, 2) == "AMS 1, slot 3"


def test_the_external_spool_is_named_too():
    """MUTANT: drop `label` from the external-spool material."""
    st = measured_h3c_state()
    st["vt_tray"] = {"tray_type": "PETG", "tray_color": "FFFFFFFF"}
    ext = [m for m in bambu.parse_status(st, printer_id="bambu-h3c", now=NOW)["materials"] if m["slot"] == 254]
    assert ext and ext[0]["label"] == "External spool"


async def test_filament_rows_carry_the_printers_label(isolated_dirs):
    """MUTANT: drop `label` from `Filament.printer_view`'s slots. This is the row that read "Slot 516 PLA"."""
    from printerpilot_hub.filament import FilamentService, FilamentStore
    live = bambu.parse_status(measured_h3c_state(), printer_id="bambu-h3c", now=NOW)
    svc = FilamentService(FilamentStore(isolated_dirs / "filament.json"), lambda pid: None)
    got = await svc.printer_view("bambu-h3c", live)
    assert [(s["slot"], s["label"]) for s in got["slots"]] == [(516, "AMS 1, slot 5"), (517, "AMS 1, slot 6")]


# ---------------------------------------------------------------- 3. elapsed stops at the end
def ended_manager(state: str, job: dict, last: dict | None):
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.manager import Manager
    from fakes import FakeDriver, ManagedFake

    class Ended(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = dict(job)
            return p

    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    mgr.entries["bambu-h3c"] = {"id": "bambu-h3c", "name": "H3C", "colour": "#fff", "family": "bambu", "host": "x",
                                "brand": "Bambu Lab", "model": "H3C", "shape": "toolchanger"}
    mgr.drivers["bambu-h3c"] = Ended("bambu-h3c", state)
    mgr.connected.add("bambu-h3c")
    mgr.last_print = lambda pid: last
    return mgr


JOB = {"file": "SV08Max_duct_parts_ABS", "started_at": "2025-10-31T21:44:31Z", "progress": 1.0, "layer": 102,
       "total_layers": 102, "eta_at": None, "eta_confidence": 0.0, "thumbnail_url": None, "plastic_g": None,
       "tools_used": [0], "elapsed_s": None, "remaining_s": None}
LAST = {"outcome": "complete", "started_at": "2025-10-31T21:44:31Z", "ended_at": "2025-11-01T00:18:48Z",
        "file": "SV08Max_duct_parts_ABS", "display_name": "SV08Max duct parts ABS"}


async def test_a_finished_jobs_elapsed_is_its_run_time_not_time_since_it_started(isolated_dirs):
    """MUTANT: delete `_stop_elapsed_at_end`, or compute it from now. 21:44:31 -> 00:18:48 is 2 h 34 m 17 s."""
    p = await ended_manager("complete", JOB, LAST).printer("bambu-h3c")
    assert p["job"]["elapsed_s"] == 2 * 3600 + 34 * 60 + 17
    assert p["job"]["ended_at"] == "2025-11-01T00:18:48Z"


async def test_after_a_hub_restart_the_start_comes_from_the_recording(isolated_dirs):
    """MUTANT: use only the driver's `started_at`. After a restart a Bambu driver has none for a finished job."""
    p = await ended_manager("complete", {**JOB, "started_at": None}, LAST).printer("bambu-h3c")
    assert p["job"]["elapsed_s"] == 9257 and p["job"]["started_at"] == "2025-10-31T21:44:31Z"


async def test_left_alone_when_the_answer_is_not_known_or_not_needed(isolated_dirs):
    """MUTANT: drop the file match, the state check, or the `elapsed_s is None` check."""
    other = {**LAST, "file": "something_else"}
    assert (await ended_manager("complete", JOB, other).printer("bambu-h3c"))["job"]["elapsed_s"] is None
    assert (await ended_manager("complete", JOB, None).printer("bambu-h3c"))["job"]["elapsed_s"] is None
    printing = await ended_manager("printing", JOB, LAST).printer("bambu-h3c")
    # A running job's elapsed time is now filled from its start (truth.fill_elapsed); only an ENDED job's is the recorder's business.
    assert printing["job"]["elapsed_s"] is not None and "ended_at" not in printing["job"]
    own = await ended_manager("complete", {**JOB, "elapsed_s": 1234}, LAST).printer("bambu-h3c")
    assert own["job"]["elapsed_s"] == 1234                       # a printer that reports its own is never touched
    later = {**JOB, "started_at": (datetime(2025, 11, 1, 1, 0, tzinfo=timezone.utc)).isoformat()}
    assert (await ended_manager("complete", later, LAST).printer("bambu-h3c"))["job"]["elapsed_s"] is None


def test_last_end_carries_the_recordings_start(isolated_dirs):
    """MUTANT: drop `started_at` from `RecordingStore.last_end`'s SELECT or its answer."""
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    try:
        t = datetime(2025, 10, 31, 21, 44, 31, tzinfo=timezone.utc)
        j = store.start_job("bambu-h3c", None, "SV08Max_duct_parts_ABS", t)
        store.end_job(j, "complete", t + timedelta(hours=2, minutes=34, seconds=17))
        got = store.last_end("bambu-h3c")
        assert got["started_at"].startswith("2025-10-31T21:44:31") and got["ended_at"].startswith("2025-11-01T00:18:48")
    finally:
        store.close()
