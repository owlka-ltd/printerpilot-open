"""Bambu + Moonraker driver robustness (workstream A). Fakes only: nothing here talks to a printer.

Each test pins one behaviour and was run red against the code it replaces. Ideas adapted from ha-bambulab (MIT)."""
import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.base import DriverError, PrinterOffline
from printerpilot_hub.drivers.bambu import BambuDriver

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
H3C = json.loads((Path(__file__).parent / "fixtures" / "h3c_real_mapping.json").read_text())


class Msg:
    def __init__(self, body=None, raw=None):
        self.payload = raw if raw is not None else json.dumps(body).encode()


class Fake:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos=0):
        self.published.append(json.loads(payload))


def driver(model="A1", state=None):
    d = BambuDriver({"id": "p", "family": "bambu", "brand": "Bambu Lab", "model": model}, "127.0.0.1",
                    {"serial": "X", "access_code": "Y"})
    d._client, d._connected = Fake(), True
    d._code = "Y"
    d._state = state if state is not None else {"gcode_state": "RUNNING"}
    return d


# ---- 1. an emptied tray clears its slot; an unplugged AMS drops out -------------------------------------------------
def _ams_state():
    return {"ams": {"ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": "PLA", "tray_color": "FF0000FF", "tag_uid": "AB12", "remain": 80, "state": 11},
        {"id": "1", "tray_type": "PETG", "tray_color": "00FF00FF", "state": 11}]}]}}


@pytest.mark.parametrize("delta", [{"id": "0"}, {"id": "0", "state": 0}])
def test_a_bare_tray_delta_empties_the_slot(delta):
    st = _ams_state()
    bambu.merge_delta(st, {"ams": {"ams": [{"id": "0", "tray": [delta]}]}})
    t0, t1 = st["ams"]["ams"][0]["tray"]
    assert "tray_type" not in t0 and "tray_color" not in t0
    assert t1["tray_type"] == "PETG"            # its neighbour is untouched
    assert bambu.parse_status({"gcode_state": "IDLE", **st}, printer_id="p", now=NOW)["materials"][0]["type"] == "PETG"


def test_a_state_update_that_still_has_a_spool_keeps_the_filament():
    st = _ams_state()
    bambu.merge_delta(st, {"ams": {"ams": [{"id": "0", "tray": [{"id": "0", "state": 11}]}]}})
    assert st["ams"]["ams"][0]["tray"][0]["tray_type"] == "PLA"


def test_a_bare_ams_unit_delta_is_not_read_as_an_empty_tray():
    st = _ams_state()
    bambu.merge_delta(st, {"ams": {"ams": [{"id": "0"}]}})
    assert len(st["ams"]["ams"][0]["tray"]) == 2


def test_an_unplugged_ams_unit_drops_out():
    st = {"ams": {"ams_exist_bits": "1", "ams": [{"id": "0", "tray": []}, {"id": "1", "tray": [{"id": "0", "tray_type": "PLA"}]}]}}
    bambu.drop_unplugged_ams(st)
    assert [u["id"] for u in st["ams"]["ams"]] == ["0"]


def test_unplug_check_leaves_the_h3c_rack_and_missing_bits_alone():
    h3c = json.loads(json.dumps(H3C["ams"]))
    h3c["ams_exist_bits"] = "0"
    bambu.drop_unplugged_ams({"ams": h3c})
    assert h3c["ams"][0]["id"] == "32"
    st = {"ams": {"ams": [{"id": "1"}]}}
    bambu.drop_unplugged_ams(st)
    assert st["ams"]["ams"]


def test_the_message_path_applies_both():
    d = driver()
    d._on_message(None, None, Msg({"print": {"gcode_state": "IDLE", "ams": {"ams_exist_bits": "1", **_ams_state()["ams"]}}}))
    d._on_message(None, None, Msg({"print": {"ams": {"ams": [{"id": "0", "tray": [{"id": "0"}]}]}}}))
    assert "tray_type" not in d._state["ams"]["ams"][0]["tray"][0]
    d._on_message(None, None, Msg({"print": {"ams": {"ams_exist_bits": "0"}}}))
    assert d._state["ams"]["ams"] == []          # the unit was unplugged


# ---- 2. H3C 2.85 mm reels (virtual slots) ----------------------------------------------------------------------------
def _h3c_state(**extra):
    return {"gcode_state": "IDLE", "ams": json.loads(json.dumps(H3C["ams"])), **extra}


def test_a_2_85_reel_reported_as_a_virtual_slot_shows_on_its_rack_slot_and_is_marked_unverified():
    st = _h3c_state(vir_slot=[{"id": "252", "tray_type": "TPU", "tray_color": "FF8800FF", "tray_info_idx": "GFU01",
                               "tray_diameter": "2.85"}])
    mats = bambu.parse_status(st, printer_id="h3c", now=NOW, tool_layout=bambu_models_layout())["materials"]
    tpu = [m for m in mats if m["type"] == "TPU"]
    assert len(tpu) == 1 and tpu[0]["ams_tray"] == 3 and tpu[0]["tool"] == 3
    assert tpu[0]["unverified"] is True and tpu[0]["colour_hex"] == "#FF8800"


def test_an_emptied_or_external_virtual_slot_shows_nothing():
    for vir in ([{"id": "252", "state": 0}], [{"id": "254", "tray_type": "TPU", "tray_info_idx": "GFU01"}],
                [{"id": "252", "tray_type": "Empty"}]):
        mats = bambu.parse_status(_h3c_state(vir_slot=vir), printer_id="h3c", now=NOW,
                                  tool_layout=bambu_models_layout())["materials"]
        assert [m["type"] for m in mats] == ["PLA"]


def test_a_classic_ams_ignores_virtual_slots():
    st = {**_ams_state(), "gcode_state": "IDLE", "vir_slot": [{"id": "252", "tray_type": "TPU", "tray_info_idx": "X"}]}
    st["ams"]["ams"][0]["info"] = "1"
    assert len(bambu.parse_status(st, printer_id="p", now=NOW)["materials"]) == 2


def bambu_models_layout():
    from printerpilot_hub.drivers import bambu_models
    return bambu_models.tool_layout("H3C")


# ---- 3. one bad message never ends the network thread; a dead thread is restarted -----------------------------------
def test_a_message_that_raises_is_swallowed_and_counted(monkeypatch):
    d = driver()
    monkeypatch.setattr(bambu, "merge_delta", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    d._on_message(None, None, Msg({"print": {"gcode_state": "RUNNING"}}))     # must not raise
    assert d._bad_messages == 1
    monkeypatch.undo()
    d._on_message(None, None, Msg({"print": {"gcode_state": "PAUSE"}}))        # and the next one still works
    assert d._state["gcode_state"] == "PAUSE"


def test_a_payload_that_is_not_an_object_is_ignored():
    d = driver()
    d._on_message(None, None, Msg(raw=b"[1, 2]"))
    d._on_message(None, None, Msg(raw=b"\xff\xfe nonsense"))
    assert d._bad_messages == 0


class DeadThread:
    def is_alive(self):
        return False


class PahoLike(Fake):
    def __init__(self):
        super().__init__()
        self._thread = DeadThread()
        self.calls = []

    def loop_stop(self):
        self.calls.append("stop")
        self._thread = None

    def reconnect(self):
        self.calls.append("reconnect")

    def loop_start(self):
        self.calls.append("start")


async def test_a_dead_mqtt_thread_is_restarted():
    d = driver()
    d._client = PahoLike()
    assert await d._revive_if_dead() is True
    assert d._client.calls == ["stop", "reconnect", "start"]


async def test_the_mqtt_link_is_restarted_while_the_default_pool_is_stuck():
    """the default pool stopped running work. Reconnecting a printer must not be waiting on it."""
    loop = asyncio.get_running_loop()
    release = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)
    loop.set_default_executor(pool)
    loop.run_in_executor(None, release.wait)
    try:
        d = driver()
        d._client = c = PahoLike()
        assert await asyncio.wait_for(d._revive_if_dead(), 5) is True
        await asyncio.wait_for(d.close(), 5)
        assert c.calls == ["stop", "reconnect", "start", "stop"]
    finally:
        release.set()


async def test_a_live_mqtt_thread_is_left_alone():
    d = driver()
    d._client = PahoLike()
    d._client._thread = type("T", (), {"is_alive": lambda self: True})()
    assert await d._revive_if_dead() is False and d._client.calls == []


# ---- 4. refused access code ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rc", [4, 5, 134, 135])
def test_credential_refusals_are_recognised(rc):
    assert bambu.is_credential_refusal(rc)


def test_other_refusals_are_not():
    assert not bambu.is_credential_refusal(3) and not bambu.is_credential_refusal("Server unavailable")


def test_a_refused_code_is_said_plainly_and_backs_off():
    d = driver()
    d._connected = False
    d._on_connect(d._client, None, {}, 5)
    assert d.last_error == bambu.REFUSED_CODE_TEXT and d._refusals == 1
    first_wait = d._refused_until - time.monotonic()
    d._on_connect(d._client, None, {}, 5)
    assert d._refused_until - time.monotonic() > first_wait          # each refusal waits longer


async def test_connect_does_not_knock_again_during_the_backoff_but_a_new_code_is_tried():
    d = driver()
    d._on_connect(d._client, None, {}, 5)
    with pytest.raises(DriverError) as e:
        await d.connect({"access_code": "Y", "serial": "X"})
    assert "refused the access code" in e.value.reason
    d._client = None
    with pytest.raises(Exception) as e2:      # a different code gets past the hold (and then fails on the fake network)
        await d.connect({"access_code": "NEW", "serial": "X"})
    assert "refused the access code" not in str(e2.value)


async def test_the_offline_alert_names_the_refusal():
    d = driver()
    d._connected = False
    d._on_connect(d._client, None, {}, 5)
    p = await d.status()
    assert "refused the access code" in p["alerts"][0]["text"]


# ---- 5. non-UTF-8 payloads -------------------------------------------------------------------------------------------
def test_a_latin1_payload_still_parses():
    raw = '{"print": {"subtask_name": "café"}}'.encode("latin-1")
    assert bambu.decode_payload(raw)["print"]["subtask_name"] == "café"
    d = driver()
    d._on_message(None, None, Msg(raw=raw))
    assert d._state["subtask_name"] == "café"


# ---- 6. stage text and the pause kind it implies ---------------------------------------------------------------------
def test_the_stage_becomes_words_and_a_runout_pause_says_so():
    j = bambu.parse_status({"gcode_state": "PAUSE", "subtask_name": "x", "stg_cur": 6}, printer_id="p", now=NOW)["job"]
    assert j["stage"] == "Paused: filament ran out" and j["stage_pause_kind"] == "runout"
    j = bambu.parse_status({"gcode_state": "PAUSE", "subtask_name": "x", "stg_cur": 17}, printer_id="p", now=NOW)["job"]
    assert j["stage_pause_kind"] == "door"
    j = bambu.parse_status({"gcode_state": "PAUSE", "subtask_name": "x", "stg_cur": 16}, printer_id="p", now=NOW)["job"]
    assert j["stage_pause_kind"] == "user"


def test_a_printing_stage_has_text_but_no_pause_kind_and_plain_printing_has_neither():
    j = bambu.parse_status({"gcode_state": "RUNNING", "subtask_name": "x", "stg_cur": 2}, printer_id="p", now=NOW)["job"]
    assert j["stage"] == "Heating the bed" and j["stage_pause_kind"] is None
    j = bambu.parse_status({"gcode_state": "RUNNING", "subtask_name": "x", "stg_cur": 0}, printer_id="p", now=NOW)["job"]
    assert j["stage"] is None
    j = bambu.parse_status({"gcode_state": "RUNNING", "subtask_name": "x", "stg_cur": 6}, printer_id="p", now=NOW)["job"]
    assert j["stage"] is None            # a leftover "paused" stage on a printing report is not shown


# ---- 7. silence: ask for the whole state before calling it offline --------------------------------------------------
async def test_a_minute_of_silence_asks_for_the_whole_state():
    d = driver(state={"gcode_state": "RUNNING", "subtask_name": "x"})
    d._last_msg = time.monotonic() - 70
    await d.status()
    assert {"pushing": {"sequence_id": "1", "command": "pushall"}} in d._client.published


async def test_a_chatty_printer_is_not_pestered():
    d = driver(state={"gcode_state": "RUNNING", "subtask_name": "x"})
    d._last_msg = time.monotonic() - 5
    await d.status()
    assert d._client.published == []


# ---- 8. job fields ---------------------------------------------------------------------------------------------------
def test_elapsed_is_filled_while_the_print_is_live_and_not_after():
    started = datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc)
    j = bambu.parse_status({"gcode_state": "RUNNING", "subtask_name": "x"}, printer_id="p", now=NOW, job_started_at=started)["job"]
    assert j["elapsed_s"] == 3 * 3600
    j = bambu.parse_status({"gcode_state": "FINISH", "subtask_name": "x"}, printer_id="p", now=NOW, job_started_at=started)["job"]
    assert j["elapsed_s"] is None


def test_a_reprint_of_the_same_file_gets_a_new_start():
    d = driver(state={"gcode_state": "FINISH", "subtask_name": "x"})
    d._job_started["x"] = datetime(2026, 12, 1, tzinfo=timezone.utc)
    d._on_message(None, None, Msg({"print": {"gcode_state": "RUNNING"}}))
    assert d._job_started == {}


def test_h3c_tools_used_come_from_the_jobs_tray_map():
    st = _h3c_state(gcode_state="RUNNING", subtask_name="x", mapping=[(32 << 8) | 4, (32 << 8) | 5])
    st["ams"]["ams"][0]["info"] = "240002006"
    st["ams"]["ams"][0]["tray"][5].update(tray_type="PETG", tray_color="00FF00FF")
    j = bambu.parse_status(st, printer_id="h3c", now=NOW, tool_layout=bambu_models_layout())["job"]
    assert j["tools_used"] == [4, 5]


def test_h3c_tools_used_falls_back_to_the_hot_tool_then_to_zero():
    st = _h3c_state(gcode_state="RUNNING", subtask_name="x")
    j = bambu.parse_status(st, printer_id="h3c", now=NOW, tool_layout=bambu_models_layout())["job"]
    assert j["tools_used"] == [0]
    st["device"] = {"nozzle": {"exist": 1, "info": [{"id": 2, "addr_id": 2, "temp": (220 << 16) | 200}]}}
    j = bambu.parse_status(st, printer_id="h3c", now=NOW, tool_layout=bambu_models_layout())["job"]
    assert j["tools_used"] == [2]


def test_a_one_nozzle_printer_is_still_tool_zero():
    assert bambu.parse_status({"gcode_state": "RUNNING", "subtask_name": "x"}, printer_id="a1", now=NOW)["job"]["tools_used"] == [0]


def test_percent_is_known_only_for_a_reel_the_printer_read():
    st = {"gcode_state": "IDLE", "ams": {"ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": "PLA", "tag_uid": "A1B2C3D4E5F60718", "remain": 70},
        {"id": "1", "tray_type": "PLA", "tag_uid": "0000000000000000", "remain": 100}]}]},
        "vt_tray": {"tray_type": "PLA"}}
    m = bambu.parse_status(st, printer_id="p", now=NOW)["materials"]
    assert [x["remaining_known"] for x in m] == [True, False, False]


async def test_skip_says_why_in_a_bambus_own_words():
    d = driver(state={"gcode_state": "RUNNING", "subtask_name": "x"})
    d._last_msg = time.monotonic()
    p = await d.status()
    assert p["job"]["skip"] == {"available": True, "reason": None}
    d._state = {"gcode_state": "RUNNING", "subtask_name": "x", "fun": "20000000"}   # printer demands signatures
    d._last_msg = time.monotonic()
    p = await d.status()
    assert p["job"]["skip"]["available"] is False
    why = p["job"]["skip"]["reason"]
    assert "Bambu Handy" in why and "Klipper" not in why and "exclude" not in why.lower()
    d._state = {"gcode_state": "FINISH", "subtask_name": "x"}
    d._last_msg = time.monotonic()
    assert (await d.status())["job"]["skip"]["available"] is False


# ---- 9. Moonraker ----------------------------------------------------------------------------------------------------
class _Resp:
    def __init__(self, data):
        self._d = data

    async def json(self):
        return self._d

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    def __init__(self, data):
        self._d = data

    def get(self, url):
        return _Resp(self._d)


def moon():
    from printerpilot_hub.drivers.moonraker import MoonrakerDriver
    d = MoonrakerDriver({"id": "m", "family": "moonraker", "brand": "Sovol", "model": "SV08"}, "127.0.0.1", {})
    return d


@pytest.mark.parametrize("reply", [{"error": {"code": 503, "message": "Klippy Host not connected"}}, {}, {"result": {}},
                                   {"result": {"status": None}}, [1]])
async def test_moonraker_with_no_result_is_not_ready_never_a_keyerror(reply):
    d = moon()
    d._session = _Session(reply)
    with pytest.raises(PrinterOffline):
        await d.refresh()


async def test_moonraker_good_reply_still_refreshes():
    d = moon()
    d._session = _Session({"result": {"status": {"print_stats": {"state": "standby"}}}})
    await d.refresh()
    assert d._state == {"print_stats": {"state": "standby"}}


async def test_an_upload_of_a_cleared_file_is_a_plain_error_not_a_traceback(tmp_path):
    d = moon()
    d._session = object()

    async def none(*a, **k):
        return []
    d.list_files = none
    with pytest.raises(DriverError) as e:
        await d._upload_gcode(tmp_path / "gone.gcode", "gone.gcode", 10, None)
    assert "no longer on the hub" in e.value.reason
