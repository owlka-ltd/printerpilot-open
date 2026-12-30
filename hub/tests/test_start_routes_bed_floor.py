"""The other ways a print starts or carries on (bed_floor.py): a resume, the console's ``M23``/``M24``, a start macro told a
cold bed, and quoted bed commands. Each goes through the executor and the real Moonraker driver to a fake printer on
127.0.0.1; what the printer was handed is ``fp.scripts``.

NOT measured: a real Klipper printer's ``M24``, or how a real U1 resumes after its bed has idled off.
"""
from __future__ import annotations

import asyncio

import pytest
from aiohttp import web

from printerpilot_hub import bed_floor, bed_verdicts
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.executor import Executor
from printerpilot_hub.print_queue import QueueStore
from test_bed_floor_50c import BODY, END, START_35, START_65, FakeSV08, driver_for
from test_tower_shape import tower

FILES = {"warm.gcode": START_65 + BODY + END, "cold.gcode": START_35 + BODY + END,
         "My Part.gcode": START_35 + BODY + END}


class Rig:
    def __init__(self, fp, drv, srv):
        self.fp, self.drv, self.srv = fp, drv, srv
        self.executor = Executor(lambda pid: drv, AuditLog())

    def printer_is(self, state: str, *, bed: float = 0.0, file: str = "warm.gcode"):
        self.fp.objects["print_stats"] = {"state": state, "filename": file, "info": {}}
        self.fp.objects["heater_bed"] = {"temperature": 25.0, "target": bed}
        self.drv._state_at = 0

    async def send(self, action: str, args: dict | None = None):
        """As the app does: ask, and confirm the card if one comes back."""
        body = {"action": action, "args": args or {}, "expect_state": await self.drv.current_state()}
        r = await self.executor.execute("sv08-max", body)
        if r.status == 428:
            r = await self.executor.execute("sv08-max", {**body, "confirm_token": r.body["confirm_token"]})
        return r

    async def console(self, line: str):
        return await self.send("gcode", {"line": line})


@pytest.fixture
async def rig(isolated_dirs):
    fp = FakeSV08(FILES)
    drv, srv = await driver_for(fp)
    drv._caps |= {"gcode_console", "resume", "temps"}
    yield Rig(fp, drv, srv)
    await drv.close()
    await srv.close()


def refused(r, rig, words: str):
    assert r.status == 422 and words in r.body["reason"], r.body
    assert rig.fp.scripts == [] and rig.fp.started == [], "nothing may reach the printer"


# ------------------------------------------------------------------------------------------------------- resume
@pytest.mark.parametrize("bed,words", [(0.0, "bed is off"), (45.0, "set to 45°C")])
async def test_a_paused_print_is_not_carried_on_with_a_cold_bed(rig, bed, words):
    rig.printer_is("paused", bed=bed)
    r = await rig.send("resume")
    refused(r, rig, words)
    assert r.body["error"] == "bed_floor" and "Set the bed to 65°C" in r.body["fix"], r.body
    assert "screen" not in r.body["fix"], "Klipper reports its target plainly: no way round is offered"


async def test_with_no_figure_for_the_file_the_resume_refusal_says_fifty(rig):
    rig.printer_is("paused", bed=0.0, file="gone.gcode")
    r = await rig.send("resume")
    refused(r, rig, "bed is off")
    assert "Set the bed to 50°C or more" in r.body["fix"]


@pytest.mark.parametrize("line", ["RESUME", "resume", "RESUME_PRINT", "RESUME_BASE", "M24", "N12 M24 ; go"])
async def test_the_console_cannot_carry_it_on_either(rig, line):
    rig.printer_is("paused", bed=0.0)
    refused(await rig.console(line), rig, "bed is off")


@pytest.mark.parametrize("bed", [50.0, 65.0])
async def test_a_warm_pause_resumes_as_before(rig, bed):
    rig.printer_is("paused", bed=bed)          # a normal pause, a filament change: the bed stays on
    r = await rig.send("resume")
    assert r.status == 200 and rig.fp.scripts == ["RESUME"], r.body


async def test_a_pause_whose_bed_idled_off_is_recovered_with_the_temperature_control(rig):
    rig.printer_is("paused", bed=0.0)
    assert (await rig.send("resume")).status == 422
    r = await rig.send("temp", {"heater": "heater_bed", "target": 65})
    assert r.status == 200 and "65" in rig.fp.scripts[-1], r.body
    rig.printer_is("paused", bed=65.0)
    r = await rig.send("resume")
    assert r.status == 200 and rig.fp.scripts[-1] == "RESUME", r.body


# ------------------------------------------------------------------------------------------------ SD starts
@pytest.mark.parametrize("line,words", [("M23 cold.gcode", "35°C"), ("M23 /cold.gcode", "35°C"),
                                        ("M23 My Part.gcode ; the new one", "35°C"),
                                        ("M23 gone.gcode", "could not read gone.gcode")])
async def test_an_sd_start_of_a_cold_or_unread_file_is_not_sent(rig, line, words):
    rig.printer_is("standby", file="")
    refused(await rig.console(line), rig, words)


async def test_an_m24_on_its_own_is_judged_by_the_file_already_picked(rig):
    rig.printer_is("standby", file="cold.gcode")
    refused(await rig.console("M24"), rig, "35°C")
    rig.printer_is("standby", file="")
    refused(await rig.console("M24"), rig, "cannot tell which file")


async def test_a_warm_sd_start_is_sent(rig):
    rig.printer_is("standby", file="warm.gcode")
    for line in ("M23 warm.gcode", "M24"):
        r = await rig.console(line)
        assert r.status == 200, r.body
    assert rig.fp.scripts == ["M23 warm.gcode", "M24"]


# ------------------------------------------------------------------------------- start macros and quoted forms
@pytest.mark.parametrize("state", ["standby", "printing", "paused"])
@pytest.mark.parametrize("line", ["PRINT_START BED=40", 'START_PRINT BED_TEMP="40" EXTRUDER=220', "PRINT_START BED=0"])
async def test_a_start_macro_told_a_cold_bed_is_refused_not_carded(rig, state, line):
    rig.printer_is(state, bed=65.0)
    r = await rig.executor.execute("sv08-max", {"action": "gcode", "args": {"line": line},
                                                "expect_state": await rig.drv.current_state()})
    refused(r, rig, "°C")
    assert r.body["error"] == "bed_floor"


@pytest.mark.parametrize("line", ['SET_HEATER_TEMPERATURE HEATER="heater_bed" TARGET=45',
                                  "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET='45'",
                                  "SET_HEATER_TEMPERATURE HEATER='heater_bed' TARGET=\"45\""])
@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_a_quoted_bed_command_is_refused_like_the_plain_one(rig, state, line):
    rig.printer_is(state, bed=65.0)
    r = await rig.executor.execute("sv08-max", {"action": "gcode", "args": {"line": line},
                                                "expect_state": await rig.drv.current_state()})
    refused(r, rig, "45°C")


async def test_a_warm_start_macro_and_an_idle_cool_down_are_not_touched(rig):
    rig.printer_is("standby", file="")
    for line in ("PRINT_START BED=60", "M140 S40"):
        r = await rig.console(line)
        assert r.status == 200, r.body
    assert rig.fp.scripts == ["PRINT_START BED=60", "M140 S40"]


# --------------------------------------------------------------------------------------- the whole file, once
LONG = "M140 S65\nM190 S65\nG1 X10 Y10 E1\n" + "; filler\n" * 600_000        # past the 4 MiB the head read takes
LATE = {"off.gcode": LONG + "M140 S0\nG1 X20 Y10 E1\n",
        "low.gcode": LONG + "M140 S40\ng1 x.5 y10 e.4\n",
        "cooled.gcode": LONG + "M140 S40\nG1 E-2\nM140 S0\nG1 X0 Y200\n",
        "fine.gcode": LONG + "G1 E-0.8\nM140 S0\nG91\nG1 Z10\n"}


class Served(FakeSV08):
    """Moonraker's own size and date in the metadata, every GET of a file counted, and a whole read that can be slow."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.whole_reads, self.when, self.slow = [], 100.0, 0.0

    async def metadata(self, req):
        name = req.query["filename"]
        if name not in self.files:
            return web.json_response({"error": {"message": "no such file"}}, status=404)
        return web.json_response({"result": {"filename": name, "size": len(self.files[name]), "modified": self.when,
                                             "gcode_start_byte": 0}})

    async def file(self, req):
        if "Range" not in req.headers:
            self.whole_reads.append(req.match_info["name"])
            await asyncio.sleep(self.slow)
        return await super().file(req)


@pytest.fixture
async def served(isolated_dirs):
    fp = Served({**LATE, "cold.gcode": START_35 + BODY + END})
    drv, srv = await driver_for(fp)
    drv._caps |= {"gcode_console"}
    r = Rig(fp, drv, srv)
    r.printer_is("standby", file="")
    yield r
    await drv.close()
    await srv.close()


@pytest.mark.parametrize("name,words", [("off.gcode", "switches the bed off"), ("low.gcode", "lowers the bed to 40°C")])
async def test_a_bed_turned_down_past_the_head_is_found(served, name, words):
    refused(await served.send("start", {"file": name}), served, words)


@pytest.mark.parametrize("name", ["cooled.gcode", "fine.gcode"])
async def test_a_cool_down_after_the_last_plastic_still_starts_and_is_read_once(served, name):
    for _ in range(2):
        r = await served.send("start", {"file": name})
        assert r.status == 200 and "response" not in r.body, r.body
        served.printer_is("standby", file="")
    assert served.fp.started == [name, name] and served.fp.whole_reads == [name]
    served.fp.when += 1                              # the same name and size, but written again
    await served.send("start", {"file": name})
    assert served.fp.whole_reads == [name, name]


async def test_what_the_hub_sent_is_judged_from_its_own_copy_and_never_read_back(served, tmp_path):
    local = tmp_path / "sent.gcode"
    local.write_text(LATE["off.gcode"])
    served.drv._keep_upload_verdict(local, "off.gcode", {"modified": served.fp.when}, len(served.fp.files["off.gcode"]), {})
    refused(await served.send("start", {"file": "off.gcode"}), served, "switches the bed off")
    assert served.fp.whole_reads == []


async def test_past_the_time_limit_the_head_decides_and_the_answer_says_so(served, monkeypatch):
    monkeypatch.setattr(served.drv, "BED_CHECK_LIMIT_S", 0.1)
    served.fp.slow = 1.0
    r = await served.send("start", {"file": "fine.gcode"})
    assert r.status == 200 and "Only the start" in r.body["response"], r.body
    assert served.fp.started == ["fine.gcode"]
    served.printer_is("standby", file="")
    r = await served.send("start", {"file": "cold.gcode"})
    assert r.status == 422 and "35°C" in r.body["reason"], r.body
    assert served.fp.started == ["fine.gcode"]


async def test_no_whole_file_is_read_while_the_printer_prints(served):
    served.printer_is("printing", bed=65.0)
    await served.drv.send("gcode", {"line": "M23 fine.gcode"})
    assert served.fp.whole_reads == []


async def test_a_printer_that_started_printing_during_the_check_is_not_started(served, monkeypatch):
    async def judged(filename, meta):
        served.printer_is("printing", bed=65.0)
        return None, None
    monkeypatch.setattr(served.drv, "_judge_whole", judged)
    r = await served.send("start", {"file": "fine.gcode"})
    assert r.status == 502 and "became busy" in r.body["reason"], r.body
    assert served.fp.started == []


@pytest.mark.parametrize("line", ["M23 fine.gcode", "SDCARD_PRINT_FILE FILENAME=fine.gcode"])
async def test_a_console_start_is_not_sent_to_a_printer_that_started_printing_during_the_check(served, monkeypatch, line):
    async def judged(filename, meta):
        served.printer_is("printing", bed=65.0)
        return None, None
    monkeypatch.setattr(served.drv, "_judge_whole", judged)
    served.drv._caps.add("start")
    r = await served.console(line)
    assert r.status == 502 and "became busy" in r.body["reason"], r.body
    assert served.fp.scripts == []


# ------------------------------------------------------------------------------------- a prime tower too thin
@pytest.mark.parametrize("console", [False, True])
async def test_a_file_with_a_tower_too_thin_is_asked_about_once_then_starts(served, monkeypatch, console):
    monkeypatch.setattr(bed_verdicts, "_told", {})
    served.drv._caps.add("start")
    served.fp.files["thin.gcode"] = START_65.encode() + tower(12, 36, 218, kind="TPU")
    served.printer_is("standby", file="")

    async def go():
        return await (served.console("SDCARD_PRINT_FILE FILENAME=thin.gcode") if console
                      else served.send("start", {"file": "thin.gcode"}))
    r = await go()
    assert r.status == 422 and "218 mm tall but only 12 mm thick" in r.body["reason"] and "Nothing was started" in r.body["reason"]
    assert "start it again within 15 minutes" in r.body["fix"]
    assert served.fp.started == [] and served.fp.scripts == []
    assert (await go()).status == 200
    assert served.fp.scripts if console else served.fp.started == ["thin.gcode"]


# ----------------------------------------------------------------------- a slicer's "off" before its own start macro
#: The stock Creality start block in OrcaSlicer: heaters off, then the macro that heats them.
CREALITY = "M140 S0\nM104 S0\nSTART_PRINT EXTRUDER_TEMP=220 BED_TEMP=60\n"
#: The same trap set by a settings comment at the top of the file, before anything has heated.
COMMENTED = "; bed_temperature_initial_layer_single = 60\nM140 S0\nPRINT_START\n" + BODY + "M190 S60\n"


@pytest.mark.parametrize("start", [CREALITY, COMMENTED])
def test_an_off_before_anything_has_heated_is_not_a_bed_switched_off(start, tmp_path):
    p = tmp_path / "a.gcode"
    p.write_text(start + BODY + END)
    assert bed_floor.refusal(bed_floor.read_file(p)) is None
    assert bed_floor.check_every_plate(p, "a.gcode", must_set=False) is None
    q = QueueStore(tmp_path / "q.json", tmp_path / "files")
    assert q.add(p, name=None, prepared_for=None)["file_name"] == "a.gcode"


@pytest.mark.parametrize("start", [CREALITY, COMMENTED])
async def test_an_off_before_anything_has_heated_still_starts(rig, start):
    rig.fp.files["a.gcode"] = (start + BODY + END).encode()
    rig.printer_is("standby", file="")
    r = await rig.send("start", {"file": "a.gcode"})
    assert r.status == 200 and rig.fp.started == ["a.gcode"], r.body


@pytest.mark.parametrize("tail,words", [("M140 S40\n" + BODY, "lowers the bed to 40°C"),
                                        ("M140 S0\n" + BODY, "switches the bed off")])
def test_a_bed_heated_only_by_a_macro_is_still_held_to_the_floor(tail, words, tmp_path):
    p = tmp_path / "a.gcode"
    p.write_text(CREALITY + BODY + tail)
    why = bed_floor.check_every_plate(p, "a.gcode", must_set=False)
    assert why is not None and words in why[0], why


@pytest.mark.parametrize("again", ["M190 S65\n", "PRINT_START BED=65\n"])
def test_a_bed_switched_off_and_heated_again_before_more_plastic_is_fine(again):
    assert bed_floor.refusal(bed_floor.read_text(START_65 + BODY + "M140 S0\n" + again + BODY + END)) is None


async def test_a_printer_that_reports_no_bed_target_is_not_refused_a_resume(rig):
    rig.printer_is("paused")
    rig.fp.objects["heater_bed"] = {"temperature": 25.0}
    rig.drv._state_at = 0
    r = await rig.send("resume")
    assert r.status == 200 and rig.fp.scripts == ["RESUME"], r.body


class Uploads(Served):
    def app(self):
        a = super().app()

        async def upload(req):
            async for part in await req.multipart():
                if part.name == "file":
                    self.files[part.filename] = bytes(await part.read())
                    return web.json_response({"item": {"path": part.filename, "size": len(self.files[part.filename]),
                                                       "modified": self.when}}, status=201)
            return web.Response(status=400)
        a.router.add_post("/server/files/upload", upload)

        async def listing(_req):
            return web.json_response({"result": []})
        a.router.add_get("/server/files/list", listing)
        return a

    async def metadata(self, req):
        r = await super().metadata(req)
        if r.status != 200:
            return r
        import json
        m = json.loads(r.text)["result"]
        return web.json_response({"result": {**m, "first_layer_bed_temp": 60}})


async def test_an_upload_is_judged_with_the_printers_bed_figure_as_a_start_is(isolated_dirs, tmp_path):
    fp = Uploads({})
    drv, srv = await driver_for(fp)
    try:
        local = tmp_path / "off.gcode"
        local.write_text("M140 S0\n" + BODY)            # heats to nothing: the printer's figure stands in
        await drv._upload_gcode(local, "off.gcode", local.stat().st_size, None)
        known, why = bed_verdicts.get("sv08-max", "off.gcode", local.stat().st_size, fp.when)
        assert known and why is None, why
    finally:
        await drv.close()
        await srv.close()
