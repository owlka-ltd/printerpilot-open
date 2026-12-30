"""The Bambu A1 records its firmware and its slicer settings (it recorded neither, on 76 of 76 attempts).

WHY NEITHER WAS EVER WRITTEN, measured on a Bambu A1 (read-only):
* firmware: the `pushall` status carries no version. It is only in the reply to `{"info": {"command":
  "get_version"}}`, which the driver never sent and `_on_message` would have dropped (it kept `print` only).
* settings: the base driver's `fetch_job_tail` raised `Unsupported`. The A1's FTPS cannot seek (REST -> 502) so the END of
  a file is unreachable, but Bambu Studio puts the config block at the START of the extracted plate gcode.

Fixtures are REAL: `bambu_a1_version_report.json` is the printer's own reply (serials removed) and
`bambu_a1_gcode_head.txt` is the first 44 KB of the plate gcode the printer is holding (header + 583-line block).
The 'printer' is a fake FTP object; the real printer was exercised by hand, not by this file.

Interpreter: `hub/.venv/bin/python`. Every test asserts on a VALUE arriving (a ledger row, a status field).
MUTATIONS are named on the tests that pin a rule.
"""
import json
import time
from ftplib import error_perm
from pathlib import Path

import pytest

from printerpilot_hub import gcode_settings as GS
from printerpilot_hub.drivers import bambu as B
from printerpilot_hub.drivers import bambu_config as BC
from printerpilot_hub.ledger import SETTINGS_STATES
from printerpilot_hub.recorder import Recorder

from test_ledger import lg, T0  # noqa: F401  (fixture)

FIX = Path(__file__).parent / "fixtures"
VERSION = json.loads((FIX / "bambu_a1_version_report.json").read_text())
HEAD = (FIX / "bambu_a1_gcode_head.txt").read_text(encoding="utf-8")
JOB = "Original Visors - 90% Scale (Kids).3mf"
PLATE = "/cache/Original Visors - 90% Scale (Kids)_plate_1.gcode"


# ---------------------------------------------------------------------------------------------- fake printer
class FakeConn:
    def __init__(self, data: bytes, log):
        self.data, self.pos, self.log = data, 0, log

    def recv(self, n):
        chunk = self.data[self.pos:self.pos + n]
        self.pos += len(chunk)
        self.log["bytes"] = self.log.get("bytes", 0) + len(chunk)
        return chunk

    def close(self):
        self.log["closed"] = True


class FakeFtp:
    """Only RETR exists. Anything else a test did not expect raises, so a command that changes something cannot
    pass by accident: this fake has no STOR, DELE, RNFR or REST."""

    def __init__(self, files: dict[str, bytes], log):
        self.files, self.log = files, log

    def transfercmd(self, cmd, rest=None):
        assert rest is None, "the A1 answers REST with 502; the driver must never ask"
        verb, _, name = cmd.partition(" ")
        assert verb == "RETR", cmd
        self.log.setdefault("retr", []).append(name)
        if name not in self.files:
            raise error_perm("550 no such file")
        return FakeConn(self.files[name], self.log)

    def quit(self):
        raise EOFError   # what the real printer does after a transfer is abandoned early


def make_driver(monkeypatch, files, *, layers=123, name=JOB):
    log: dict = {}
    d = B.BambuDriver({"id": "bambu-a1", "model": "A1", "brand": "Bambu Lab", "family": "bambu", "name": "Bambu A1"},
                      "192.0.2.1", {"serial": "TESTSERIAL"})
    monkeypatch.setattr(d, "_ftp", lambda: FakeFtp(files, log))
    d._state = {"gcode_state": "RUNNING", "subtask_name": name, "gcode_file": name, "total_layer_num": layers,
                "layer_num": 3, "mc_percent": 2, "mc_remaining_time": 100}
    d._connected, d._last_msg = True, time.monotonic()
    return d, log


def feed_version(d, payload=VERSION):
    class Msg:
        pass
    m = Msg()
    m.payload = json.dumps(payload).encode()
    d._on_message(None, None, m)


# ---------------------------------------------------------------------------------------------- firmware
def test_the_real_version_reply_gives_the_ota_version_not_a_component():
    """REAL reply. The A1's modules: ota 01.08.01.00, esp32 01.16.33.15, mc 00.01.30.58, th 00.01.07.70."""
    assert B.firmware_from_version_report(VERSION["info"]) == "01.08.01.00"


@pytest.mark.parametrize("bad", [{}, {"result": "fail", "module": VERSION["info"]["module"]},
                                 {"result": "success", "module": [{"name": "mc", "sw_ver": "00.01.30.58"}]},
                                 {"result": "success", "module": [{"name": "ota", "sw_ver": ""}]}, None])
def test_a_reply_without_an_ota_version_is_none_not_a_guess(bad):
    assert B.firmware_from_version_report(bad) is None


async def test_the_firmware_arrives_in_the_status_the_recorder_reads(monkeypatch):
    """MUTATION: delete the `info` branch in `_on_message` (the old behaviour: only `print` is kept); firmware is
    None and this goes red."""
    d, _ = make_driver(monkeypatch, {})
    assert "firmware" not in (await d.status())
    feed_version(d)
    assert (await d.status())["firmware"] == "01.08.01.00"


def test_connecting_asks_for_the_version_and_sends_nothing_that_changes_anything(monkeypatch):
    """The version is only ever in a reply to a request. MUTATION: drop `self._request_version()` from `_on_connect`;
    nothing asks, the A1 never answers, firmware stays empty (the original bug) and this goes red. Also pins that the
    two requests sent are the two READ requests, by command word."""
    d, _ = make_driver(monkeypatch, {})

    class Client:
        sent: list = []

        def subscribe(self, topic):
            pass

        def publish(self, topic, payload):
            self.sent.append((topic, json.loads(payload)))
    d._client = Client()
    d._on_connect(d._client, None, None, 0)
    words = sorted(next(iter(v.values()))["command"] for _, v in d._client.sent)
    assert words == ["get_version", "pushall"]
    assert all(t == "device/TESTSERIAL/request" for t, _ in d._client.sent)


async def test_a_status_report_cannot_overwrite_the_version(monkeypatch):
    d, _ = make_driver(monkeypatch, {})
    feed_version(d)
    class M: payload = json.dumps({"print": {"gcode_state": "RUNNING", "nozzle_temper": 200}}).encode()
    d._on_message(None, None, M())
    assert (await d.status())["firmware"] == "01.08.01.00"


# ---------------------------------------------------------------------------------------------- file names
@pytest.mark.parametrize("job,first", [
    (JOB, PLATE),
    ("0.2mm layer, 2 walls, 15% infill.3mf", "/cache/0_plate_1.gcode"),                  # read off the printer
    ("Borealis FullSize _ 41cm (16.1_) Singlecolor.gcode.3mf", "/cache/Borealis FullSize _ 41cm (16_plate_1.gcode"),
    ("Pegs (12 pcs)", "/cache/Pegs (12 pcs)_plate_1.gcode")])
def test_the_extracted_file_is_named_from_the_job_cut_at_its_first_dot(job, first):
    names = BC.plate_gcode_names(job)
    assert names[0] == first and len(names) == BC.MAX_PLATES


@pytest.mark.parametrize("job", ["", ".3mf", None])
def test_no_name_means_no_guess(job):
    assert BC.plate_gcode_names(job) == []


# ---------------------------------------------------------------------------------------------- the read
async def test_the_config_block_is_read_from_the_START_of_the_file_and_the_rest_is_never_fetched(monkeypatch):
    big = HEAD.encode() + b"G1 X1\n" * 5_000_000          # 30 MB of body after the block
    d, log = make_driver(monkeypatch, {PLATE: big})
    s = GS.parse_config_block(await d.fetch_job_tail(GS.TAIL_BYTES))
    assert s["layer_height"] == "0.16" and s["print_settings_id"] == "0.16mm Optimal @BBL A1"
    assert log["closed"] and log["bytes"] < 200_000, "stops at the end of the block and closes the transfer"


async def test_a_file_from_an_earlier_job_with_the_same_stem_is_not_read(monkeypatch):
    """The layer count ties the file to the print. MUTATION: drop the `have != layers` check; a stale file's settings
    are recorded as this print's and this goes red."""
    d, _ = make_driver(monkeypatch, {PLATE: HEAD.encode()}, layers=124)
    with pytest.raises(GS.SettingsError) as e:
        await d.fetch_job_tail(GS.TAIL_BYTES)
    assert e.value.status == "ambiguous" and "123" in e.value.detail and "124" in e.value.detail


@pytest.mark.parametrize("layers", [0, None, ""])
async def test_an_unverifiable_print_records_no_settings_and_reads_nothing(lg, isolated_dirs, monkeypatch, layers):
    """FAIL CLOSED. The printer has not reported `total_layer_num`, so the file cannot be tied to the print: the row
    says `pending` (not read YET), nothing is opened, and when the wait runs out it says `ambiguous`, never a value.
    MUTATION: restore the old `if layers and have != layers` (accept the first file that exists) and drop the
    `running` gate in `fetch_job_tail`; the row carries settings_status 'captured' and this goes red."""
    d, log = make_driver(monkeypatch, {PLATE: HEAD.encode()})
    if layers is None:
        d._state.pop("total_layer_num")
    else:
        d._state["total_layer_num"] = layers
    t = [T0.timestamp()]
    rec, store = _recorder(isolated_dirs, lg, d, clock=lambda: t[0])
    try:
        await rec.tick()
        [a] = lg.attempts()
        assert a["settings_status"] == "pending" and a["settings_sha256"] is None
        for _ in range(5):
            t[0] += 10
            await rec.tick()
        assert "retr" not in log, "must not even open the file"
        t[0] += 3600
        await rec.tick()
        [a] = lg.attempts()
        assert a["settings_status"] == "ambiguous" and a["settings_sha256"] is None, "the wait ends, with a reason"
    finally:
        store.close()


async def test_a_second_plate_is_found_when_the_first_belongs_to_another_plate(monkeypatch):
    other = HEAD.replace("; total layer number: 123", "; total layer number: 50").replace("0.16", "0.99")
    d, log = make_driver(monkeypatch, {PLATE: other.encode(),
                                       PLATE.replace("_plate_1", "_plate_2"): HEAD.encode()})
    assert GS.parse_config_block(await d.fetch_job_tail(1))["layer_height"] == "0.16"
    assert len(log["retr"]) == 2


async def test_no_extracted_file_is_ambiguous(monkeypatch):
    d, _ = make_driver(monkeypatch, {})
    with pytest.raises(GS.SettingsError) as e:
        await d.fetch_job_tail(1)
    assert e.value.status == "ambiguous"


async def test_a_file_that_keeps_its_block_at_the_end_says_so(monkeypatch):
    """The hub's own Orca slices for a Bambu: right file, block unreachable. Not `no_block`, which would claim the
    file has no config."""
    body = ("; HEADER_BLOCK_START\n; total layer number: 123\n; HEADER_BLOCK_END\n" + "G1 X1\n" * 100_000)
    d, _ = make_driver(monkeypatch, {PLATE: body.encode()})
    with pytest.raises(GS.SettingsError) as e:
        await d.fetch_job_tail(1)
    assert e.value.status == "tail_only"


async def test_the_driver_only_ever_issues_retr(monkeypatch):
    """FakeFtp has no other verb and asserts on `rest`: the A1 is read, never written to."""
    d, log = make_driver(monkeypatch, {PLATE: HEAD.encode()})
    await d.fetch_job_tail(1)
    assert set(log) <= {"retr", "closed", "bytes"}


# ---------------------------------------------------------------------------------------------- the ledger row
def _recorder(isolated_dirs, lg, driver, clock=None):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    clock = clock or (lambda: T0.timestamp())

    async def snap(cid):
        return b""

    async def sources():
        return [await driver.status()]
    return Recorder(store, sources, snap, clock=clock, ledger=lg,
                    file_tail=driver.fetch_job_tail), store


async def test_an_a1_attempt_row_carries_the_firmware_and_the_slicer_settings(lg, isolated_dirs, monkeypatch):
    """THE TEST OF THE BUG, through the real driver and the real recorder into the real ledger.
    MUTATIONS (each makes it red): delete the `info` branch in `_on_message` (firmware_version None); delete the
    `fetch_job_tail` override in BambuDriver (settings_status 'unsupported', the old behaviour)."""
    d, _ = make_driver(monkeypatch, {PLATE: HEAD.encode()})
    feed_version(d)
    rec, store = _recorder(isolated_dirs, lg, d)
    try:
        await rec.tick()
        [a] = lg.attempts()
        assert a["printer_id"] == "bambu-a1" and a["firmware_version"] == "01.08.01.00"
        assert a["settings_status"] == "captured" and a["settings_sha256"]
        blob = lg.settings_blob(a["settings_sha256"])
        assert blob["layer_height"] == "0.16" and blob["wall_loops"] == "2" and blob["sparse_infill_density"] == "15%"
    finally:
        store.close()


async def test_a_stale_file_is_read_a_bounded_number_of_times_then_the_row_says_ambiguous(lg, isolated_dirs,
                                                                                            monkeypatch):
    """The printer is on layer 3 of 999 and the file says 123: a real mismatch. Each real read opens up to four
    plate names; the total is capped, then the reason stands. Firmware is unaffected."""
    from printerpilot_hub.recorder import SETTINGS_MAX_READS, SETTINGS_RETRY_GAP_S
    d, log = make_driver(monkeypatch, {PLATE: HEAD.encode()}, layers=999)
    feed_version(d)
    t = [T0.timestamp()]
    rec, store = _recorder(isolated_dirs, lg, d, clock=lambda: t[0])
    try:
        for _ in range(40):
            await rec.tick()
            t[0] += SETTINGS_RETRY_GAP_S + 1
        [a] = lg.attempts()
        assert a["settings_status"] == "ambiguous" and a["settings_sha256"] is None
        assert a["firmware_version"] == "01.08.01.00", "one part failing must not cost the other"
        assert len(log["retr"]) == 4 * (1 + SETTINGS_MAX_READS), "bounded: the open-time read plus the cap, no more"
    finally:
        store.close()


def test_the_new_reasons_are_ones_the_ledger_accepts():
    assert {"ambiguous", "tail_only"} <= set(SETTINGS_STATES)


# ---------------------------------------------------------------------------------------------- the lifecycle
def msg(d, print_delta):
    class M:
        payload = json.dumps({"print": print_delta}).encode()
    d._on_message(None, None, M())


async def test_a_full_print_lifecycle_ends_with_the_settings_captured_and_never_the_previous_prints(
        lg, isolated_dirs, monkeypatch):
    """THE POINT OF THE CHANGE, through the real driver, recorder and ledger.

    A reprint of the SAME FILE: the previous print left total_layer_num 123 in the driver and a stale extracted
    file (layer_height 0.99, also 123 layers -- the worst case, where the guard alone would be fooled) on the card.
    PREPARE with no count -> the count arrives -> the printer is on layer 1 and has extracted the new file -> RUNNING.
    The row must end `captured` with the NEW file's 0.16, the stale file must never have been opened, and after the
    capture nothing is read again.

    MUTATIONS (each red): remove `_settings_followup`'s call in the recorder (stays 'pending'/'ambiguous');
    remove the PRINT_SCOPED_KEYS clear in `_on_message` (the stale 123 passes the gate with the stale file open);
    remove the `running` gate in `fetch_job_tail` (reads the stale file during PREPARE)."""
    stale = HEAD.replace("0.16", "0.99")
    files = {PLATE: stale.encode()}
    d, log = make_driver(monkeypatch, files)
    d._state.update(gcode_state="FINISH", layer_num=123, total_layer_num=123, mc_percent=100)
    feed_version(d)
    t = [T0.timestamp()]
    rec, store = _recorder(isolated_dirs, lg, d, clock=lambda: t[0])
    try:
        async def tick(dt=5):
            t[0] += dt
            await rec.tick()
        await tick()                                          # FINISH: nothing to record
        assert lg.attempts() == []
        msg(d, {"gcode_state": "PREPARE", "layer_num": 0})    # the new print begins: no count in this message
        assert "total_layer_num" not in d.snapshot_state(), "the previous print's count must not survive"
        await tick()
        [a] = lg.attempts()
        assert a["settings_status"] == "pending" and a["settings_sha256"] is None
        msg(d, {"total_layer_num": 123})                      # the count arrives; still preparing
        await tick(); await tick()
        assert "retr" not in log, "PREPARE: the stale extracted file must not be opened"
        files[PLATE] = HEAD.encode()                          # the printer finishes extracting the new plate
        msg(d, {"gcode_state": "RUNNING", "layer_num": 1})
        await tick()
        [a] = lg.attempts()
        assert a["settings_status"] == "captured" and a["settings_sha256"]
        blob = lg.settings_blob(a["settings_sha256"])
        assert blob["layer_height"] == "0.16", "the NEW file's settings, not the stale 0.99"
        reads = len(log["retr"])
        for _ in range(5):
            msg(d, {"layer_num": 2})
            await tick()
        assert len(log["retr"]) == reads, "one successful capture per attempt, then never again"
        assert lg.attempts()[0]["firmware_version"] == "01.08.01.00"
    finally:
        store.close()


def test_only_a_change_into_a_print_from_a_resting_state_clears_the_counts():
    assert B.begins_a_print("FINISH", "PREPARE") and B.begins_a_print("IDLE", "RUNNING")
    assert not B.begins_a_print(None, "RUNNING"), "first report after (re)connect, possibly mid-print"
    assert not B.begins_a_print("PREPARE", "RUNNING") and not B.begins_a_print("RUNNING", "PAUSE")
    assert not B.begins_a_print("RUNNING", "FINISH") and not B.begins_a_print("FINISH", None)


# ---------------------------------------------------------------------------------------------- the ledger side
def test_a_late_read_lands_on_the_row_and_a_finished_attempt_never_reads_pending(lg):
    a = lg.start_attempt("bambu-a1", settings_status="pending")
    assert lg.attempt(a)["settings_status"] == "pending"
    assert lg.note_settings(a, settings={"layer_height": "0.16"})
    row = lg.attempt(a)
    assert row["settings_status"] == "captured" and lg.settings_blob(row["settings_sha256"]) == {"layer_height": "0.16"}
    b = lg.start_attempt("bambu-a1", settings_status="pending")
    lg.finish_attempt(b, "success")
    assert lg.attempt(b)["settings_status"] == "ambiguous", "ended without the read ever happening"


def test_a_late_read_never_overwrites_a_capture_made_at_open(lg):
    a = lg.start_attempt("bambu-a1", settings={"layer_height": "0.2"})
    assert not lg.note_settings(a, settings={"layer_height": "0.99"})
    assert lg.settings_blob(lg.attempt(a)["settings_sha256"]) == {"layer_height": "0.2"}


def test_deleting_an_attempt_removes_its_late_settings_too(lg):
    a = lg.start_attempt("bambu-a1", settings_status="pending")
    lg.note_settings(a, settings={"layer_height": "0.16"})
    sha = lg.attempt(a)["settings_sha256"]
    lg.delete_attempt(a)
    assert lg.settings_blob(sha) is None and lg.attempt(a) is None
