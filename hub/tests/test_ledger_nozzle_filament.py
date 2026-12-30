"""Nozzle and filament identity per print: recorded only when the printer says, null otherwise, never defaulted."""
import asyncio
import sqlite3

import pytest

from printerpilot_hub.drivers import bambu, moonraker
from printerpilot_hub.drivers.base import Driver, PrinterOffline, Unsupported
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.recorder import Recorder

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)


def _rec(sim, lg, isolated_dirs, nozzle):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)

    async def snap(cid):
        return b""
    return Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, nozzle=nozzle), store


async def _one_print(sim, rec):
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
    await rec.tick()


# ---- a driver that reports a nozzle records it ----------------------------------------------------------
async def test_a_reported_nozzle_is_recorded(lg, isolated_dirs):
    sim = Sim()

    async def fn(pid):
        return {"diameter_mm": 0.6, "type": "hardened_steel"}
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        await _one_print(sim, rec)
        a = lg.attempts()[0]
        assert (a["nozzle_diameter"], a["nozzle_type"], a["nozzle_status"]) == (0.6, "hardened_steel", "captured")
    finally:
        store.close()


# ---- a driver that reports none records null, not a default --------------------------------------------
async def test_a_diameter_with_no_type_leaves_the_type_null(lg, isolated_dirs):
    sim = Sim()

    async def fn(pid):
        return {"diameter_mm": 0.4, "type": None}
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        await _one_print(sim, rec)
        a = lg.attempts()[0]
        assert a["nozzle_diameter"] == 0.4 and a["nozzle_type"] is None and a["nozzle_status"] == "captured"
    finally:
        store.close()


@pytest.mark.parametrize("exc,status", [(Unsupported("nozzle", "no"), "unsupported"),
                                        (PrinterOffline("down"), "unreachable"),
                                        (RuntimeError("boom"), "failed")])
async def test_no_report_is_null_with_the_reason_and_the_print_is_still_recorded(lg, isolated_dirs, exc, status):
    sim = Sim()

    async def fn(pid):
        raise exc
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        await _one_print(sim, rec)
        a = lg.attempts()
        assert len(a) == 1                      # a capture failure never stops the print being recorded
        assert a[0]["nozzle_diameter"] is None and a[0]["nozzle_type"] is None
        assert a[0]["nozzle_status"] == status
    finally:
        store.close()


async def test_a_hung_nozzle_read_times_out_and_the_attempt_still_opens(lg, isolated_dirs, monkeypatch):
    import printerpilot_hub.recorder as R
    monkeypatch.setattr(R, "MESH_CAPTURE_TIMEOUT_S", 0.05)
    sim = Sim()

    async def fn(pid):
        await asyncio.sleep(30)
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        await _one_print(sim, rec)
        a = lg.attempts()
        assert len(a) == 1 and a[0]["nozzle_status"] == "unreachable"
    finally:
        store.close()


@pytest.mark.parametrize("bad", [0, -0.4, float("nan"), "wide", True, 99])
def test_a_nonsense_diameter_is_never_stored_as_a_nozzle(lg, bad):
    a = lg.start_attempt("p", nozzle_diameter=bad)
    got = lg.attempt(a)
    assert got["nozzle_diameter"] is None and got["nozzle_status"] == "failed"


def test_captured_cannot_be_claimed_with_nothing_captured(lg):
    got = lg.attempt(lg.start_attempt("p", nozzle_status="captured"))
    assert got["nozzle_diameter"] is None and got["nozzle_status"] == "failed"


def test_the_default_driver_cannot_say():
    with pytest.raises(Unsupported):
        asyncio.run(Driver.nozzle(object()))


# ---- brand and spool ---------------------------------------------------------------------------------------
async def test_brand_and_spool_are_recorded_when_supplied_and_null_otherwise(lg, isolated_dirs):
    sim = Sim()
    sim.p["materials"] = [
        {"slot": 0, "tool": 0, "colour_hex": "#ff0000", "type": "PLA", "name": "x", "remaining_pct": None,
         "active": True, "brand": "Snapmaker", "spool_id": "12345"},
        {"slot": 1, "tool": 1, "colour_hex": "#00ff00", "type": "PETG", "name": "y", "remaining_pct": None,
         "active": True},     # a driver that says nothing about either
    ]
    rec, store = _rec(sim, lg, isolated_dirs, None)
    try:
        await _one_print(sim, rec)
        m = {x["slot"]: x for x in lg.attempt(lg.attempts()[0]["attempt_id"])["materials"]}
        assert (m["0"]["brand"], m["0"]["spool_id"]) == ("Snapmaker", "12345")
        assert (m["1"]["brand"], m["1"]["spool_id"]) == (None, None)
    finally:
        store.close()


def _u1(card_uid, vendor):
    return {"print_task_config": {"filament_color_rgba": ["FF0000FF"], "filament_type": ["PLA"],
                                  "filament_vendor": [vendor], "filament_sub_type": [""], "filament_exist": [True]},
            "filament_detect": {"info": [{"CARD_UID": card_uid}]}, "print_stats": {"state": "standby"}}


def test_moonraker_reports_vendor_and_rfid_uid_and_nothing_for_an_untagged_spool():
    tagged = moonraker.parse_status(_u1(77, "Snapmaker"), printer_id="u1")["materials"][0]
    assert (tagged["brand"], tagged["spool_id"]) == ("Snapmaker", "77")
    bare = moonraker.parse_status(_u1(0, ""), printer_id="u1")["materials"][0]
    assert (bare["brand"], bare["spool_id"]) == (None, None)


def test_bambu_spool_id_is_the_tray_uuid_and_all_zeros_is_none():
    assert bambu._tray_uuid({"tray_uuid": "A1B2C3"}) == "A1B2C3"
    assert bambu._tray_uuid({"tray_uuid": "0" * 32}) is None
    assert bambu._tray_uuid({}) is None
    st = {"gcode_state": "IDLE", "ams": {"tray_now": "0", "ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": "PLA", "tray_color": "FF0000FF", "tray_uuid": "ABCD" * 8}]}]}}
    m = bambu.parse_status(st, printer_id="a1")["materials"][0]
    assert m["spool_id"] == "ABCD" * 8 and m["brand"] is None


# ---- drivers: what each can actually say -----------------------------------------------------------------------
def test_klipper_config_gives_diameter_and_never_a_type():
    assert moonraker.nozzle_from_config({"extruder": {"nozzle_diameter": 0.6}}) == {"diameter_mm": 0.6, "type": None}
    four = {k: {"nozzle_diameter": 0.4} for k in ("extruder", "extruder1", "extruder2", "extruder3")}
    assert moonraker.nozzle_from_config(four)["diameter_mm"] == 0.4


def test_klipper_with_mixed_nozzles_names_none_and_with_none_configured_is_unsupported():
    mixed = {"extruder": {"nozzle_diameter": 0.4}, "extruder1": {"nozzle_diameter": 0.6}}
    assert moonraker.nozzle_from_config(mixed)["diameter_mm"] is None
    for empty in ({}, {"extruder": {}}, {"extruder": {"nozzle_diameter": 0}}):
        with pytest.raises(Unsupported):
            moonraker.nozzle_from_config(empty)


def test_bambu_reports_what_mqtt_says_and_unsupported_when_silent():
    assert bambu.nozzle_from_state({"nozzle_diameter": "0.4", "nozzle_type": "stainless_steel"}) == \
        {"diameter_mm": 0.4, "type": "stainless_steel"}
    assert bambu.nozzle_from_state({"nozzle_diameter": "0.2"}) == {"diameter_mm": 0.2, "type": None}
    with pytest.raises(Unsupported):
        bambu.nozzle_from_state({"gcode_state": "IDLE"})


# ---- old attempts ---------------------------------------------------------------------------------------------
def test_an_attempt_from_before_this_change_reads_as_never_recorded(tmp_path):
    db = tmp_path / "old.sqlite"
    c = sqlite3.connect(db)      # a ledger as the previous build left it: no nozzle_status column
    c.executescript("""CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, supersedes TEXT, created_at TEXT NOT NULL,
      started_at TEXT NOT NULL, project_revision TEXT, source TEXT, model_ref TEXT, gcode_sha256 TEXT,
      settings_sha256 TEXT, orca_version TEXT, profiles_version TEXT, schema_version TEXT, intent_map_version TEXT,
      cad_engine TEXT, printer_id TEXT NOT NULL, family TEXT, brand TEXT, model TEXT, variant TEXT,
      firmware_version TEXT, nozzle_diameter REAL, nozzle_type TEXT, chamber_temp_at_start REAL, ambient_if_known REAL);
      INSERT INTO attempts(attempt_id,created_at,started_at,printer_id) VALUES('OLD','t','2026-01-01T00:00:00Z','p');""")
    c.commit()
    c.close()
    led = Ledger(db)
    try:
        a = led.attempt("OLD")
        assert a["nozzle_status"] == "not_recorded"
        assert a["nozzle_diameter"] is None and a["nozzle_type"] is None      # null, not 0 and not ""
        assert led.start_attempt("p", nozzle_diameter=0.4)                    # migrated ledger still takes new prints
    finally:
        led.close()


def test_a_print_with_no_capture_attempted_reads_as_not_recorded(lg):
    a = lg.attempt(lg.start_attempt("p"))
    assert a["nozzle_status"] == "not_recorded" and a["nozzle_diameter"] is None


def test_supersede_keeps_the_nozzle(lg):
    a = lg.start_attempt("p", nozzle_diameter=0.6, nozzle_type="hardened_steel")
    lg.finish_attempt(a, "success", ended_at=T0)
    new = lg.attempt(lg.set_usable_objects(a, 1, 1))
    assert (new["nozzle_diameter"], new["nozzle_type"], new["nozzle_status"]) == (0.6, "hardened_steel", "captured")


async def test_a_type_with_no_diameter_leaves_the_diameter_null_not_a_default(lg, isolated_dirs):
    sim = Sim()

    async def fn(pid):
        return {"diameter_mm": None, "type": "hardened_steel"}
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        await _one_print(sim, rec)
        a = lg.attempts()[0]
        assert a["nozzle_diameter"] is None and a["nozzle_type"] == "hardened_steel"
    finally:
        store.close()


async def test_a_mixed_nozzle_answer_through_the_recorder_reads_ambiguous_not_never_recorded(lg, isolated_dirs):
    sim = Sim()
    mixed = moonraker.nozzle_from_config({"extruder": {"nozzle_diameter": 0.4},
                                          "extruder1": {"nozzle_diameter": 0.6}})

    async def fn(pid):
        return mixed
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        await _one_print(sim, rec)
        a = lg.attempts()
        assert len(a) == 1
        assert a[0]["nozzle_diameter"] is None and a[0]["nozzle_type"] is None
        assert a[0]["nozzle_status"] == "ambiguous"
    finally:
        store.close()
