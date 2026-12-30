"""Starting a print on the Bambu H3C through the hub's queue.

NOTHING HERE TOUCHES A PRINTER. The driver is the real `BambuDriver` with its two wire calls replaced: `_store_sync`
(the FTPS upload) and `_send_and_hear` (the MQTT publish) record what they were handed. Everything between the HTTP
request and those two calls is the hub's own code.

WHAT IS MEASURED, and kept apart from what is not:
* `fixtures/h3c_real_mapping.json` is a Bambu H3C reporting its own `ams_mapping` for a print it ran: rack `ams_id`
  32, slot 4, mapping `[132]`. That fixes the number the start sends.
* The H3C has no `/cache` folder (`CWD cache` -> 550), so its jobs go to the FTP root.
* NOT measured: that the H3C accepts the `project_file` request. The first supervised start is that proof.
"""
import asyncio
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.drivers import bambu, bambu_mapping
from printerpilot_hub.drivers.base import BadArgs
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

FIX = Path(__file__).parent / "fixtures"
GOLD = FIX / "bambu_studio_h3c"
SIGNED_FUN = "10021FD1BB0F9CB7"       # a Bambu H3C, signature bit set (bambu.MQTT_SIGNATURE_REQUIRED_BIT)
DEV_MODE_FUN = "10021FD19B0F9CB7"     # the same with that bit cleared


# ------------------------------------------------------------------------------------------------ fixtures
def petg_project(dest: Path) -> Path:
    """A Bambu Studio project shaped like a spacer-block plate: ONE filament, PETG #757575, sliced for
    PrintTool 1 (group_id 0), model id N10. Built from the real H3C slice members with the filament rows swapped."""
    g = (GOLD / "plate_1_reduced.gcode").read_bytes()
    info = (GOLD / "slice_info.config").read_text()
    lines = [ln for ln in info.splitlines() if "<filament id=\"2\"" not in ln]
    info = "\n".join(
        '    <filament id="1" tray_info_idx="GFG96" type="PETG" color="#757575" used_m="73.82" used_g="227.28" '
        'group_id="0" nozzle_diameter="0.80" volume_type="High Flow" used_for_object="true" used_for_support="false" '
        'directly_used="true" total_load_time="15.00" total_unload_time="0.00"/>' if '<filament id="1"' in ln else ln
        for ln in lines)
    with zipfile.ZipFile(dest, "w") as z:
        z.writestr("Metadata/slice_info.config", info)
        for m in ("model_settings.config", "plate_1.json"):
            z.writestr(f"Metadata/{m}", (GOLD / m).read_bytes())
        z.writestr("Metadata/plate_1.gcode", g)
        z.writestr("Metadata/plate_1.gcode.md5", hashlib.md5(g).hexdigest().upper())
    return dest


def h3c_state(fun=DEV_MODE_FUN):
    """The user's rack as the printer reports it (ams_id 32, AMS 3H), with PETG #757575 in slot 1 (`slot_id` 0)."""
    trays = [{"id": str(i)} for i in range(9)]
    trays[0] = {"id": "0", "tray_type": "PETG", "tray_color": "757575FF", "tray_info_idx": "GFG96"}
    trays[2] = {"id": "2", "tray_type": "PLA", "tray_color": "000000FF", "tray_info_idx": "GFL99"}
    return {"gcode_state": "FINISH", "print_type": "idle", "fun": fun,
            "ams": {"ams": [{"id": "32", "info": "240002006", "tray": trays}], "tray_now": "255"}}


class H3C(bambu.BambuDriver):
    """The real driver with the two wire calls recorded instead of sent."""

    def __init__(self, fun=DEV_MODE_FUN):
        super().__init__({"id": "bambu-h3c", "name": "Bambu H3C", "family": "bambu", "brand": "Bambu Lab",
                          "model": "H3C"}, "192.0.2.10", {"serial": "31B8BP000000000"})
        self._state = h3c_state(fun)
        self._client, self._connected, self._last_msg = object(), True, time.monotonic()
        self.stored: list[tuple[str, bytes]] = []
        self.published: list[dict] = []

    def _store_sync(self, local, name, size, progress):
        self.stored.append((f"{self._upload_dir()}/{name}", Path(local).read_bytes()))
        if progress:
            progress(size, size)
        return name

    def _list_sync(self):
        """The FTPS listing, answered from what was stored (the queue now looks before it sends: ready means loaded)."""
        return [{"path": p if p.startswith("/") else "/" + p, "name": p.rsplit("/", 1)[-1], "size": len(b),
                 "modified": "2026-11-23T00:00:00Z"} for p, b in self.stored]

    async def _send_and_hear(self, payload):
        self.published.append(payload)
        return {"ok": True}

    def _ftp(self):
        """What the bed check reads back before a start: the files stored above."""
        return StoredFtp(self.stored)


class StoredFtp:
    def __init__(self, stored):
        self.files = {(p if p.startswith("/") else "/" + p): b for p, b in stored}

    def voidcmd(self, cmd):
        return "213 20261123000000" if cmd.startswith("MDTM ") else "200 ok"

    def size(self, path):
        return len(self.files[path])

    def retrbinary(self, cmd, callback):
        callback(self.files[cmd[len("RETR "):]])

    def quit(self):
        pass


# ------------------------------------------------------------------------------------------------ the numbers
def test_the_real_h3c_numbers_its_own_rack_tray_ams_id_times_4_plus_slot():
    """A Bambu H3C ran a print from rack 32, slot 4 and reported `ams_mapping` [132]. The hub must send the same number for
    the same tray; Bambu Studio's source said `28 + slot` (32 here), which addresses nothing."""
    real = json.loads((FIX / "h3c_real_mapping.json").read_text())
    trays = bambu_mapping.loaded_trays(real)
    (pla,) = trays
    assert (pla["ams_id"], pla["slot_id"], pla["ams_kind"], pla["tool"]) == (32, 4, "AMS 3H", 4)
    out = bambu_mapping.check_and_map([{"id": 1, "type": "PLA", "colour_hex": "#757575", "tool": 4}],
                                      {1: pla["slot"]}, trays)
    assert out["ams_mapping"] == real["ams_mapping"] == [132]
    assert out["ams_mapping2"] == real["ams_mapping2"]


# ------------------------------------------------------------------------------------------------ the gate
def test_start_is_offered_on_the_h3c_and_still_not_on_the_a1():
    assert "start" in H3C().capabilities
    a1 = bambu.BambuDriver({"id": "a1", "name": "A1", "family": "bambu", "model": "A1"}, "h")
    assert "start" not in a1.capabilities and a1.start_withheld() is None


def test_an_h3c_demanding_signed_commands_withholds_start_and_says_which_setting_fixes_it():
    d = H3C(fun=SIGNED_FUN)
    assert "start" not in d.capabilities
    reason, fix = d.start_withheld()
    assert "Bambu's own apps" in reason and "Developer Mode" in fix


# ------------------------------------------------------------------------------------------------ the file
def test_an_h3c_job_goes_to_the_ftp_root_and_the_start_names_the_root(tmp_path):
    """The H3C has no `/cache` (550). The A1 keeps `/cache`, measured on it."""
    d = H3C()
    assert d._upload_dir() == "" and d._url_prefix() == "ftp:///"
    a1 = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h")
    assert a1._upload_dir() == "/cache" and a1._url_prefix() == bambu.UPLOAD_URL_PREFIX == "ftp:///cache/"


def test_a_project_the_hub_did_not_slice_maps_from_its_own_slice_info_with_the_tray_given(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_DATA_DIR", str(tmp_path / "data"))
    proj = petg_project(tmp_path / "spacer blocks x2 PETG-HF 0.8.gcode.3mf")
    d = H3C()
    slot1 = 32 * 16 + 0                                   # "AMS 1, slot 1" in the hub's `materials[]` numbering
    assert d.check_local_start(proj, trays={"1": slot1})["ams_mapping"] == [128]
    with pytest.raises(bambu_mapping.MappingProblem) as e:   # no tray recorded in a hand-sliced project: never guessed
        d.check_local_start(proj)
    assert "no tray chosen" in e.value.reason
    with pytest.raises(bambu_mapping.MappingProblem):       # slot 3 holds PLA: a different material is refused
        d.check_local_start(proj, trays={"1": slot1 + 2})

    stored = asyncio.run(d._upload_gcode(proj, proj.name, proj.stat().st_size, None))
    assert d.stored[0][0] == f"/{proj.name}" and d.stored[0][1] == proj.read_bytes(), "sent as it is, to the root"
    _k, payload = d.build_message("start", {"file": stored, "mapping_confirmed": True, "trays": {"1": slot1}})
    p = payload["print"]
    assert p["command"] == "project_file" and p["url"] == f"ftp:///{proj.name}" and p["file"] == proj.name
    assert p["ams_mapping"] == [128] and p["ams_mapping2"] == [{"ams_id": 32, "slot_id": 0}] and p["use_ams"] is True
    assert p["bed_leveling"] is True and p["timelapse"] is False and p["md5"]
    with pytest.raises(BadArgs):
        d.build_message("start", {"file": stored})          # unconfirmed: refused


# ------------------------------------------------------------------------------------------------ through the hub
@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h, c.ctx, c.mgr = {"Authorization": f"Bearer {token}"}, ctx, mgr
    yield c
    if ctx.queue_service:
        await ctx.queue_service.close()
    await ctx.cameras.close()
    await c.close()
    store.close()


def put(hub, drv):
    hub.mgr.entries["bambu-h3c"] = {"id": "bambu-h3c", "name": "Bambu H3C", "colour": "#3D9BFF", "family": "bambu",
                                    "host": "192.0.2.10", "brand": "Bambu Lab", "model": "H3C", "shape": "toolchanger"}
    hub.mgr.drivers["bambu-h3c"] = drv
    hub.mgr.connected.add("bambu-h3c")


async def test_the_queue_starts_the_spacer_block_plate_on_slot_1_end_to_end(hub, tmp_path):
    """The exact requests the first supervised start will make: add by path, start with tray 1 confirmed."""
    drv = H3C()
    put(hub, drv)
    proj = petg_project(tmp_path / "spacer blocks x2 PETG-HF 0.8.gcode.3mf")
    r = await hub.post("/v1/queue", json={"path": str(proj), "prepared_for": "bambu-h3c", "printer": "bambu-h3c"},
                       headers=hub.h)
    assert r.status == 201, await r.text()
    eid = (await r.json())["id"]
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                       json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    t = await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()
    assert t["state"] == "started", t
    (p,) = [x["print"] for x in drv.published]
    assert p["command"] == "project_file" and p["ams_mapping"] == [128] and p["url"].startswith("ftp:///spacer")
    assert drv.stored and drv.stored[0][0].startswith("/spacer")


async def test_the_queue_refuses_before_sending_when_the_tray_is_not_confirmed(hub, tmp_path):
    drv = H3C()
    put(hub, drv)
    proj = petg_project(tmp_path / "plate.gcode.3mf")
    eid = (await (await hub.post("/v1/queue", json={"path": str(proj), "prepared_for": "bambu-h3c"},
                                 headers=hub.h)).json())["id"]
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h, json={"printer": "bambu-h3c"})
    assert r.status == 422 and (await r.json()).get("needs_tray_confirmation") is True
    assert drv.stored == [] and drv.published == []


async def test_the_queue_names_developer_mode_when_the_h3c_demands_signed_commands(hub, tmp_path):
    drv = H3C(fun=SIGNED_FUN)
    put(hub, drv)
    proj = petg_project(tmp_path / "plate.gcode.3mf")
    eid = (await (await hub.post("/v1/queue", json={"path": str(proj), "prepared_for": "bambu-h3c"},
                                 headers=hub.h)).json())["id"]
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                       json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    body = await r.json()
    assert r.status == 422 and "Bambu's own apps" in body["reason"] and "Developer Mode" in body["fix"]
    assert drv.stored == [] and drv.published == []


@pytest.mark.parametrize("cold", [False, True])
async def test_a_queue_upload_whose_printer_copy_is_cold_is_not_started(hub, tmp_path, cold):
    """The queue's own upload route: the start reads what is on the printer. Here the printer's copy differs from what
    was sent (`cold`), and nothing is published."""
    drv = H3C()
    put(hub, drv)
    proj = petg_project(tmp_path / "plate.gcode.3mf")
    if cold:
        real = drv._store_sync

        def store_cold(local, name, size, progress):
            stored = real(local, name, size, progress)
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("Metadata/plate_1.gcode", "M140 S35\nM190 S35\nG1 X1 Y1 E1\n")
            drv.stored[-1] = (drv.stored[-1][0], out.getvalue())
            return stored
        drv._store_sync = store_cold
    eid = (await (await hub.post("/v1/queue", json={"path": str(proj), "prepared_for": "bambu-h3c",
                                                    "printer": "bambu-h3c"}, headers=hub.h)).json())["id"]
    await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                   json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    await hub.ctx.queue_service.wait_idle()
    if cold:
        t = await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()
        assert t["state"] == "failed" and "35°C" in t["reason"] and drv.published == [], t
    else:
        assert len(drv.published) == 1
