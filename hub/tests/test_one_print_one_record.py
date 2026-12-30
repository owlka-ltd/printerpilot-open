"""A print is ONE record, however many times the hub restarts while it runs.

Measured on a Snapmaker U1: one 6.47 h print of `10x_Owl_Beacon_U1_5h48m.gcode` was held as two jobs, 4.68 h and
1.78 h, because the hub restarted mid-print and opened a fresh record. The second fragment read `success` and reached
layer 172, so it looked like a complete 1.78 h run of the file.

The identity that survives a restart is the PRINTER's, not ours: Moonraker's history job id. These tests
drive the real Recorder, Ledger and RecordingStore through a restart (new objects, same files on disk).
Fakes only: no printer is touched.
"""
import io
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from printerpilot_hub.ledger import Ledger
from printerpilot_hub.recorder import Recorder, RecordingStore
from printerpilot_hub import paths

FILE = "10x_Owl_Beacon_U1_5h48m.gcode"
START = datetime(2025, 8, 10, 8, 15, 57, tzinfo=timezone.utc)      # the printer's own start of job 00019A
KEY = "moonraker:00019A"


def jpeg():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (16, 12), (9, 9, 9)).save(out, "JPEG")
    return out.getvalue()


class Printer:
    """One printer as the hub sees it, plus the printer's own answer to 'what job is this?'."""

    def __init__(self, pid="snapmaker-u1"):
        self.t = START.timestamp()
        self.frames_expected = 0
        self.identity = {"key": KEY, "source": "moonraker", "started_epoch": START.timestamp(),
                         "prev_end_epoch": START.timestamp() - 3600}
        self.p = {"id": pid, "state": "idle", "online": True, "alerts": [], "family": "moonraker",
                  "brand": "Snapmaker", "model": "U1", "job": None, "materials": [],
                  "cameras": [{"id": pid + "-cam", "name": "Cam", "live_url": "x", "snapshot_url": "y"}],
                  "temps": {"nozzles": [], "bed": {"current": 0, "target": 0}, "chamber": None}}

    def printing(self, layer, file=FILE):
        self.p.update(state="printing", job={"file": file, "layer": layer, "total_layers": 172})

    async def sources(self):
        return [self.p]

    async def ask_identity(self, pid):
        return self.identity


class Hub:
    """One run of the hub. `Hub(...)` after `old.crash()` is a restart: same files, brand new objects."""

    def __init__(self, printer, identity=True):
        self.printer = printer
        self.ledger = Ledger()
        self.store = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1,
                                    free_fn=lambda: 10 ** 12)

        async def snap(cid):
            return jpeg()
        kw = {"identity": printer.ask_identity} if identity else {}
        self.rec = Recorder(self.store, printer.sources, snap, clock=lambda: printer.t, ledger=self.ledger, **kw)

    async def up(self):
        await self.rec.startup()
        return self

    async def tick(self, advance=0):
        self.printer.t += advance
        if self.printer.p["state"] in ("printing", "paused", "complete"):
            self.printer.frames_expected += 1             # one frame per tick while the camera is up
        await self.rec.tick()

    def crash(self):
        """The process dies: nothing is finished, nothing is flushed beyond what was already written."""
        self.ledger.close()
        self.store.close()


async def test_a_print_started_then_the_hub_restarts_is_ONE_record_with_the_whole_duration(isolated_dirs):
    pr = Printer()
    first = await Hub(pr).up()
    await first.tick()                                    # idle: the hub is watching
    pr.printing(1)
    await first.tick()                                    # the hub sees it START
    for layer in range(2, 110):
        await first.tick(advance=150)                     # 4.5 h of printing, frames at every tick
        pr.printing(layer)
    await first.tick(advance=150)
    first.crash()                                         # the hub restarts mid-print

    pr.t += 60                                            # it is back a minute later
    second = await Hub(pr).up()
    for layer in range(110, 173):
        pr.printing(layer)
        await second.tick(advance=150)
    pr.p.update(state="complete")
    await second.tick(advance=150)                        # the printer reports the end
    end = datetime.fromtimestamp(pr.t, timezone.utc)

    attempts = second.ledger.attempts("snapmaker-u1")
    assert len(attempts) == 1, [(a["started_at"], a["ended_at"], a["outcome"]) for a in attempts]
    [a] = attempts
    assert a["started_at"] == "2025-08-10T08:15:57Z"       # the START of the print, not when the hub came back
    assert a["outcome"] == "success"
    assert a["observed_from"] == "start"                   # the hub did watch this one begin
    assert a["printer_job_id"] == KEY
    assert datetime.fromisoformat(a["ended_at"].replace("Z", "+00:00")) == end.replace(microsecond=0)
    whole = (end - START).total_seconds()
    assert whole > 5 * 3600                                # the whole print, hours, not one fragment's worth

    prints = second.store.list_prints("snapmaker-u1", end)
    assert len(prints) == 1
    assert prints[0]["duration_s"] == round(whole)
    assert len(prints[0]["segments"]) == 1                 # one recording, not two stitched after the fact
    assert prints[0]["frames"] == pr.frames_expected       # frames from BOTH runs, each counted exactly once
    second.crash()


# --------------------------------------------------------------------------------------------------------------
# Identity: which print is this?
# --------------------------------------------------------------------------------------------------------------
async def _printing_hub(pr, *, identity=True, layer=5):
    hub = await Hub(pr, identity=identity).up()
    await hub.tick()                                      # idle first: the hub watches it start
    pr.printing(layer)
    await hub.tick()
    return hub


async def test_two_different_printer_jobs_of_the_same_file_are_never_merged(isolated_dirs):
    """A reprint straight after the first one ends, same file, a minute apart. The printer says they are two jobs."""
    pr = Printer()
    a = await _printing_hub(pr)
    await a.tick(advance=600)
    a.crash()
    pr.t += 60
    pr.identity = {**pr.identity, "key": "moonraker:00019B", "started_epoch": pr.t - 5, "prev_end_epoch": pr.t - 70}
    b = await Hub(pr).up()
    pr.printing(1)
    await b.tick()
    assert len(b.ledger.attempts("snapmaker-u1")) == 2
    assert len(b.store.list_prints("snapmaker-u1", datetime.fromtimestamp(pr.t, timezone.utc))) == 2
    b.crash()


async def test_the_restart_is_survived_any_number_of_times(isolated_dirs):
    pr = Printer()
    hub = await _printing_hub(pr)
    for restart in range(5):
        await hub.tick(advance=900)
        hub.crash()
        pr.t += 40
        hub = await Hub(pr).up()
        pr.printing(10 + restart)
        await hub.tick()
    pr.p.update(state="complete")
    await hub.tick(advance=600)
    [a] = hub.ledger.attempts("snapmaker-u1")
    assert a["started_at"] == "2025-08-10T08:15:57Z" and a["outcome"] == "success" and len(a["fragments"]) == 5
    assert a["observed_from"] == "start"
    assert len(hub.store.list_recordings("snapmaker-u1")) == 1     # the recording was reopened each time
    hub.crash()


async def test_the_recording_is_reopened_not_duplicated_and_says_it_was_resumed(isolated_dirs):
    pr = Printer()
    a = await _printing_hub(pr)
    [job] = [r["job_id"] for r in a.store.list_recordings("snapmaker-u1")]
    a.crash()
    b = await Hub(pr).up()                                 # orphan-closing marks it ended/unknown here
    assert b.store.list_recordings("snapmaker-u1")[0]["outcome"] == "unknown"
    pr.t += 30
    await b.tick()
    [rec] = b.store.list_recordings("snapmaker-u1")
    assert rec["job_id"] == job and rec["outcome"] is None and rec["ended_at"] is None   # open again: ONE job
    assert not any("resumed" in f["text"] or "hub restart" in f["text"] for f in rec["flags"])   # not a print event
    b.crash()


async def test_a_job_the_printer_reports_as_ended_is_not_reopened(isolated_dirs):
    store = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1, free_fn=lambda: 10 ** 12)
    j = store.start_job("p", None, FILE, START, printer_job_id=KEY)
    store.end_job(j, "complete", START + timedelta(hours=1))
    assert store.reopen_job("p", KEY) is None
    assert store.reopen_job("p", "moonraker:other") is None
    store.close()


# ---- a printer with no id (Bambu on the LAN): the honest fallback --------------------------------------------
async def test_without_an_id_a_restart_within_the_gap_at_the_same_layer_or_later_is_one_record(isolated_dirs):
    pr = Printer("bambu-a1")
    pr.identity = None
    a = await _printing_hub(pr, identity=True, layer=40)
    await a.tick(advance=300)
    a.crash()
    pr.t += 90
    b = await Hub(pr).up()
    pr.printing(41)
    await b.tick()
    [rec] = b.ledger.attempts("bambu-a1")
    assert len(rec["fragments"]) == 1 and rec["printer_job_id"] is None      # merged, and NO id was invented
    b.crash()


@pytest.mark.parametrize("why,advance,layer_after,end_state,file_after", [
    ("a reprint starts back at layer 1", 90, 1, None, FILE),
    ("the gap is longer than a restart", 20 * 60, 41, None, FILE),
    ("the printer REPORTED an end", 90, 41, "complete", FILE),
    ("a different file", 90, 41, None, "other.gcode"),
])
async def test_without_an_id_anything_not_provable_stays_separate(isolated_dirs, why, advance, layer_after,
                                                                    end_state, file_after):
    pr = Printer("bambu-a1")
    pr.identity = None
    a = await _printing_hub(pr, layer=40)
    await a.tick(advance=300)
    if end_state:
        pr.p.update(state=end_state)
        await a.tick(advance=1)
    a.crash()
    pr.t += advance
    b = await Hub(pr).up()
    pr.printing(layer_after, file=file_after)
    await b.tick()
    assert len(b.ledger.attempts("bambu-a1")) == 2, why
    b.crash()


# ---- partial observation is marked, never presented as complete -------------------------------------------------
async def test_a_hub_that_joins_mid_print_marks_the_record_partial(isolated_dirs):
    pr = Printer()
    pr.identity = {**pr.identity, "started_epoch": pr.t - 3 * 3600}        # the printer began it three hours ago
    pr.printing(60)
    hub = await Hub(pr).up()
    await hub.tick()                                       # the very first thing this hub ever sees is a live print
    [a] = hub.ledger.attempts("snapmaker-u1")
    assert a["observed_from"] == "mid_print"
    assert a["printer_started_at"] == "2025-08-10T05:15:57Z"               # the true start is still on the record
    assert hub.store.list_prints("snapmaker-u1", datetime.fromtimestamp(pr.t, timezone.utc))[0]["observed_from"] == "mid_print"
    hub.crash()


async def test_a_hub_that_sees_the_print_begin_marks_it_start_and_so_does_joining_within_moments(isolated_dirs):
    pr = Printer()
    watched = await _printing_hub(pr)
    assert watched.ledger.attempts("snapmaker-u1")[0]["observed_from"] == "start"
    watched.crash()
    pr2 = Printer("snapmaker-u1")
    pr2.t = START.timestamp() + 20                          # joined 20 s after the printer started it
    pr2.printing(1)
    late = await Hub(pr2).up()
    await late.tick()
    assert any(a["observed_from"] == "start" for a in late.ledger.attempts("snapmaker-u1"))
    late.crash()


async def test_a_gap_in_sight_means_a_start_inside_it_was_not_witnessed(isolated_dirs):
    pr = Printer()
    hub = await Hub(pr).up()
    pr.p.update(online=False, state="offline")
    await hub.tick()
    pr.p.update(online=True)
    pr.identity = {**pr.identity, "started_epoch": pr.t - 3600}
    pr.printing(20)
    await hub.tick()
    assert hub.ledger.attempts("snapmaker-u1")[0]["observed_from"] == "mid_print"
    hub.crash()


# ---- the identity is learned late, or not at all ---------------------------------------------------------------
async def test_an_identity_that_could_not_be_read_at_the_start_is_learned_a_few_ticks_later(isolated_dirs):
    pr = Printer()
    calls = []

    async def flaky(pid):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("history not written yet")
        return pr.identity
    pr.ask_identity = flaky
    a = await _printing_hub(pr)
    assert a.ledger.attempts("snapmaker-u1")[0]["printer_job_id"] is None
    await a.tick(advance=20)
    await a.tick(advance=20)
    await a.tick(advance=20)
    assert a.ledger.attempts("snapmaker-u1")[0]["printer_job_id"] == KEY
    assert a.store.list_recordings("snapmaker-u1")[0]["printer_job_id"] == KEY
    a.crash()


async def test_an_identity_that_never_comes_stops_being_asked(isolated_dirs):
    pr = Printer()
    calls = []

    async def never(pid):
        calls.append(1)
        return None
    pr.ask_identity = never
    a = await _printing_hub(pr)
    for _ in range(40):
        await a.tick(advance=20)
    assert len(calls) <= 8
    a.crash()


# ---- nothing is counted twice ----------------------------------------------------------------------------------
def test_a_continued_record_counts_every_event_once(isolated_dirs):
    lg = Ledger()
    first = lg.start_attempt("p", started_at=START)
    lg.note_print(first, printer_job_id=KEY, observed_from="start")
    lg.record_eta(first, START + timedelta(hours=6), "printer")
    lg.note_intervention(first, "filament")
    lg.record_command(first, "pause", None, None, "printing", "sent")
    lg.finish_attempt(first, "unknown", ended_at=START + timedelta(hours=4))
    second = lg.start_attempt("p", started_at=START + timedelta(hours=4, minutes=1))
    lg.record_eta(second, START + timedelta(hours=6, minutes=5), "printer")
    lg.note_intervention(second, "nozzle")
    lg.note_print(second, printer_job_id=KEY, observed_from="mid_print")
    assert lg.continue_print(second, {"key": KEY}, file=FILE, layer=100, now_epoch=0) == [first]
    lg.finish_attempt(second, "success", ended_at=START + timedelta(hours=6))
    [a] = lg.attempts("p")
    assert a["started_at"] == "2025-08-10T08:15:57Z" and a["ended_at"] == "2025-08-10T14:15:57Z"
    assert a["interventions"] == 2 and len(a["intervention_log"]) == 2
    assert len(a["eta_predictions"]) == 2 and len(a["commands"]) == 1
    assert a["observed_from"] == "start"                    # the record began where the FIRST piece did
    assert lg.metrics("p")["attempts_finished"] == 1        # one print, not two
    assert lg.attempt(first)["outcome"] == "unknown"        # the old row is exactly as it was written
    lg.close()


def test_a_fold_is_reversible_and_the_fragment_comes_back(isolated_dirs):
    lg = Ledger()
    a = lg.start_attempt("p", started_at=START)
    lg.note_print(a, printer_job_id=KEY)
    lg.finish_attempt(a, "unknown")
    b = lg.start_attempt("p", started_at=START + timedelta(hours=1))
    lg.continue_print(b, {"key": KEY}, file=FILE, layer=1, now_epoch=0)
    assert [x["attempt_id"] for x in lg.attempts("p")] == [b]
    assert lg.unfold([a]) == 1
    assert {x["attempt_id"] for x in lg.attempts("p")} == {a, b}
    lg.close()


def test_deleting_a_print_deletes_its_earlier_pieces_too(isolated_dirs):
    lg = Ledger()
    a = lg.start_attempt("p", started_at=START)
    lg.note_print(a, printer_job_id=KEY)
    lg.finish_attempt(a, "unknown")
    b = lg.start_attempt("p", started_at=START + timedelta(hours=1))
    lg.continue_print(b, {"key": KEY}, file=FILE, layer=1, now_epoch=0)
    lg.delete_attempt(b)
    c = lg._conn()
    assert c.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM attempt_folds").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM attempt_print").fetchone()[0] == 0
    lg.close()


def test_a_finished_piece_is_never_folded_even_with_the_same_id(isolated_dirs):
    lg = Ledger()
    a = lg.start_attempt("p", started_at=START)
    lg.note_print(a, printer_job_id=KEY)
    lg.finish_attempt(a, "success")
    b = lg.start_attempt("p", started_at=START + timedelta(hours=1))
    assert lg.continue_print(b, {"key": KEY}, file=FILE, layer=1, now_epoch=0) == []
    assert len(lg.attempts("p")) == 2
    lg.close()


def test_the_printer_ids_of_two_sources_cannot_collide():
    from printerpilot_hub.print_identity import bambu_identity, moonraker_identity
    m = moonraker_identity([{"status": "in_progress", "job_id": "123", "filename": "a.gcode", "start_time": 5.0}], "a.gcode")
    b = bambu_identity({"task_id": "123", "subtask_id": "0"})
    assert m["key"] != b["key"] and m["key"].startswith("moonraker:") and b["key"].startswith("bambu:")


# ---- reading the printer's own answer ---------------------------------------------------------------------------
ROWS = [
    {"job_id": "00019B", "status": "in_progress", "filename": "10x_Owl_Beacon_U1_5h48m.gcode", "start_time": 1714660549.13},
    {"job_id": "00019A", "status": "completed", "filename": "10x_Owl_Beacon_U1_5h48m.gcode", "start_time": 1714642561.90,
     "end_time": 1714660364.0},
]


def test_moonraker_identity_is_the_in_progress_row_for_this_file():
    from printerpilot_hub.print_identity import moonraker_identity
    i = moonraker_identity(ROWS, "10x_Owl_Beacon_U1_5h48m.gcode")
    assert i["key"] == "moonraker:00019B" and i["started_epoch"] == 1714660549.13
    assert i["prev_end_epoch"] == 1714660364.0
    assert moonraker_identity(ROWS, "gcodes/10x_Owl_Beacon_U1_5h48m.gcode")["key"] == "moonraker:00019B"


@pytest.mark.parametrize("rows,file", [
    ([], "a.gcode"),
    (ROWS[1:], "10x_Owl_Beacon_U1_5h48m.gcode"),                                   # nothing in progress yet
    (ROWS, "some_other.gcode"),                                                    # a different file is running
    (ROWS + [{**ROWS[0], "job_id": "00A0FC"}], "10x_Owl_Beacon_U1_5h48m.gcode"),   # two candidates: cannot tell
    ([{**ROWS[0], "start_time": None}], "10x_Owl_Beacon_U1_5h48m.gcode"),
])
def test_moonraker_identity_says_none_rather_than_guess(rows, file):
    from printerpilot_hub.print_identity import moonraker_identity
    assert moonraker_identity(rows, file) is None


@pytest.mark.parametrize("state,expect", [({"task_id": "0", "subtask_id": "0"}, None), ({}, None),
                                          ({"task_id": "", "subtask_id": None}, None),
                                          ({"task_id": "1234", "subtask_id": "0"}, "bambu:1234:-"),
                                          ({"task_id": "1234", "subtask_id": "5678"}, "bambu:1234:5678")])
def test_bambu_lan_prints_have_no_id_and_cloud_prints_have_one(state, expect):
    from printerpilot_hub.print_identity import bambu_identity
    got = bambu_identity(state)
    assert (got["key"] if got else None) == expect


def test_the_a1_fixture_is_deliberately_the_no_identity_case(fixture):
    """READ THIS BEFORE WRITING A BAMBU IDENTITY TEST AGAINST `bambu_a1.json`. That fixture CANNOT exercise the
    strong-identity path, and this test is here so you find that out from a failure rather than from a test that
    quietly passed without testing anything.

    Two separate reasons, and both hold:

    1. It is a LAN print, and that is accurate. `print_type` is `local`, and a LAN-started A1 genuinely reports
       `task_id` / `subtask_id` of "0" -- measured live on a Bambu A1 mid-print, unscrubbed. So "no identity" is what
       the real machine says, not an artefact.
    2. Even if it had been a cloud print, the fixture still could not show it. `scripts/capture_fixtures.py`
       lists `task_id`, `subtask_id`, `project_id` and `profile_id` in `SENSITIVE_KEYS` and replaces each value
       with a string of zeros of the same length, so a real nine-digit cloud id is saved as "000000000" --
       which `bambu_identity` correctly reads as no id at all. ANY fixture this script writes is therefore on
       the no-identity path, whatever the printer reported when it was captured.

    The fixture is right and must not be "fixed": faking a non-empty id into it would make it lie about the
    machine. A test that wants the strong path passes an INLINE dict, as the parametrised test above does."""
    from printerpilot_hub.print_identity import bambu_identity
    state = fixture("bambu_a1.json")["print"]
    assert state["print_type"] == "local"
    assert bambu_identity(state) is None, "the A1 fixture returned an identity: see this test's docstring"
    # and reason 2 holds on its own: a cloud id, once scrubbed, still reads as no id
    cloud = {**state, "task_id": "000000000", "subtask_id": "000000000"}
    assert bambu_identity(cloud) is None, "a scrubbed cloud id must still read as no id"


async def test_the_moonraker_driver_reads_history_with_a_get_and_nothing_else():
    from fakes import FakeDriver
    from printerpilot_hub.drivers.moonraker import MoonrakerDriver

    class Resp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"result": {"jobs": ROWS}}

    class Session:
        calls = []

        def get(self, url, params=None):
            Session.calls.append(("GET", url, params))
            return Resp()

        def post(self, *a, **k):
            raise AssertionError("a POST reached the printer")
    d = MoonrakerDriver({"id": "u1", "family": "moonraker"}, "h")
    d._session = Session()
    d._state = {"print_stats": {"filename": "10x_Owl_Beacon_U1_5h48m.gcode", "state": "printing"}}
    i = await d.print_identity()
    assert i["key"] == "moonraker:00019B"
    assert [c[0] for c in Session.calls] == ["GET"] and "/server/history/list" in Session.calls[0][1]
    d._state = {"print_stats": {"filename": "x", "state": "standby"}}
    assert await d.print_identity() is None                # not printing: no request needed
    assert len(Session.calls) == 1


# ---- reading recordings: the printer's id beats the gap and the state rules --------------------------------------
def _seg(job, file, start, end, outcome, key=None):
    return {"job_id": job, "file": file, "started_at": start, "ended_at": end, "outcome": outcome, "frames": 1,
            "has_video": False, "flags": [], "printer_job_id": key, "observed_from": None}


def test_group_prints_trusts_the_printers_id_over_gap_and_state():
    from printerpilot_hub.recorder import group_prints
    now = START + timedelta(days=2)
    same = [_seg("a", FILE, "2025-08-10T08:00:00Z", "2025-08-10T09:00:00Z", "unknown", KEY),
            _seg("b", FILE, "2025-08-10T13:00:00Z", None, None, KEY)]          # four hours apart: still one print
    assert len(group_prints(same, now)) == 1
    other = [_seg("a", FILE, "2025-08-10T08:00:00Z", "2025-08-10T09:00:00Z", "unknown", KEY),
             _seg("b", FILE, "2025-08-10T09:00:05Z", None, None, "moonraker:00019B")]   # five seconds apart: two prints
    assert len(group_prints(other, now)) == 2
    legacy = [_seg("a", FILE, "2025-08-10T08:00:00Z", "2025-08-10T09:00:00Z", "unknown"),
              _seg("b", FILE, "2025-08-10T09:00:05Z", None, None)]               # no ids: the old rules, unchanged
    assert len(group_prints(legacy, now)) == 1


# ---- the deploy handoff: a print that began BEFORE this feature existed -------------------------------------------
async def test_a_print_already_split_by_the_old_hub_is_continued_not_split_again(isolated_dirs):
    """The live hub is running the OLD code when the print starts; it is restarted onto the new code mid-print."""
    pr = Printer()
    old = await Hub(pr, identity=False).up()               # the old hub: no identity seam at all
    await old.tick()
    pr.printing(3)
    await old.tick(advance=1)
    old.crash()
    pr.t += 3600
    pr.printing(60)
    new = await Hub(pr).up()                               # the new code, mid-print, the printer knows its job
    await new.tick()
    pr.p.update(state="complete")
    await new.tick(advance=600)
    [a] = new.ledger.attempts("snapmaker-u1")
    assert a["started_at"] == "2025-08-10T08:15:58Z" and a["outcome"] == "success" and len(a["fragments"]) == 1
    assert a["observed_from"] == "start"                    # the old piece began within moments of the printer's start
    assert len(new.store.list_prints("snapmaker-u1", datetime.fromtimestamp(pr.t, timezone.utc))) == 1
    new.crash()


async def test_a_legacy_piece_from_the_previous_job_is_not_swallowed(isolated_dirs):
    pr = Printer()
    old = await Hub(pr, identity=False).up()
    await old.tick()
    pr.printing(3)
    await old.tick(advance=1)                               # the OLD hub recorded print 1 ...
    old.crash()
    pr.t += 7200
    # ... which the printer says ENDED an hour ago; this is a different job that began 10 minutes ago.
    pr.identity = {**pr.identity, "key": "moonraker:00019B", "started_epoch": pr.t - 600, "prev_end_epoch": pr.t - 3600}
    pr.printing(2)
    new = await Hub(pr).up()
    await new.tick()
    assert len(new.ledger.attempts("snapmaker-u1")) == 2
    new.crash()


# --------------------------------------------------------------------------------------------------------------
# A PRINT BOUNDARY THE PRINTER SOURCED. Everything above needs to have seen an INACTIVE tick between two prints to
# know they are two. Nothing guarantees it sees one: a poll missed across the boundary (a blip, a restart landing
# in the gap) and the hub carries the finished print's identity onto the new one. The printer's own print clock
# going backwards is the hard signal, because the printer resets it when a new print loads and it never falls
# inside one print. See print_identity.PRINT_CLOCK_JITTER_S for how that was measured on a Snapmaker U1.
# --------------------------------------------------------------------------------------------------------------
def klipper(pr, *, layer, pdur, tdur=None, state="printing", file=FILE):
    """The printer as Klipper reports it: print_duration excludes pauses, total_duration does not."""
    pr.p.update(state=state, job={"file": file, "layer": layer, "total_layers": 172,
                                  "print_duration_s": pdur, "total_duration_s": tdur if tdur is not None else pdur})


async def _twenty_minutes_in(pr, hub):
    """Twenty minutes of a real print, with the printer's clocks moving as Klipper moves them."""
    await hub.tick()                                        # idle: the hub is watching
    klipper(pr, layer=1, pdur=1)
    await hub.tick()
    for i in range(1, 21):
        klipper(pr, layer=1 + i, pdur=60 * i)
        await hub.tick(advance=60)
    return hub


async def test_a_print_that_restarts_with_no_idle_tick_does_not_take_the_old_records_printing_time(isolated_dirs):
    """FINDING 1. The old attempt is finished on the tick that already belongs to the NEW print, so the clocks in
    hand are the new print's and are tiny. `note_time` OVERWRITES print_s, so writing them understates the
    finished print's printing time by its whole duration -- twenty minutes recorded as four seconds."""
    pr = Printer()
    hub = await _twenty_minutes_in(pr, await Hub(pr).up())
    # cancelled and the same file started again between two polls: the hub never sees an inactive tick, and the
    # printer's clock is back to four seconds
    pr.identity = {**pr.identity, "key": "moonraker:00A0FC", "started_epoch": pr.t + 6, "prev_end_epoch": pr.t + 1}
    klipper(pr, layer=1, pdur=4)
    await hub.tick(advance=10)

    old = [a for a in hub.ledger.attempts("snapmaker-u1") if a["printer_job_id"] == KEY]
    assert len(old) == 1, [a["printer_job_id"] for a in hub.ledger.attempts("snapmaker-u1")]
    assert old[0]["printing_s"] == 1200, "the finished print kept the new print's clock, not its own twenty minutes"
    assert old[0]["printing_s_source"] == "printer"
    hub.crash()


async def test_the_same_file_started_again_with_no_idle_tick_is_two_records_not_one(isolated_dirs):
    """FINDING 2. Same file, no inactive tick: there was no signal at all that a new print had begun, so the old
    identity was reused and TWO PRINTS BECAME ONE RECORD. A merge is worse than a split: the record stops being
    incomplete and starts being false."""
    pr = Printer()
    hub = await _twenty_minutes_in(pr, await Hub(pr).up())
    pr.identity = {**pr.identity, "key": "moonraker:00A0FC", "started_epoch": pr.t + 6, "prev_end_epoch": pr.t + 1}
    klipper(pr, layer=1, pdur=4)
    await hub.tick(advance=10)

    attempts = hub.ledger.attempts("snapmaker-u1")
    assert len(attempts) == 2, "two prints were held as one record"
    assert {a["printer_job_id"] for a in attempts} == {KEY, "moonraker:00A0FC"}
    assert all(not a["fragments"] for a in attempts), "neither print was folded into the other"
    # and the recording splits with it, so the new print's frames are not filed under the old print
    assert len(hub.store.list_recordings("snapmaker-u1")) == 2
    hub.crash()


async def test_a_resume_after_a_pause_is_never_read_as_a_new_print(isolated_dirs):
    """The false boundary this signal could introduce, and the likeliest one: a pause. Klipper holds
    print_duration FLAT while paused and carries on from where it stopped, so a resume is never a fall."""
    pr = Printer()
    hub = await _twenty_minutes_in(pr, await Hub(pr).up())
    for i in range(5):                                      # five minutes paused: print_duration does not move
        klipper(pr, layer=21, pdur=1200, tdur=1200 + 60 * i, state="paused")
        await hub.tick(advance=60)
    for i in range(1, 6):                                   # and then it resumes from exactly where it stopped
        klipper(pr, layer=21 + i, pdur=1200 + 60 * i, tdur=1500 + 60 * i)
        await hub.tick(advance=60)
    pr.p.update(state="complete")
    await hub.tick(advance=60)

    [a] = hub.ledger.attempts("snapmaker-u1")               # ONE record, not split in two by the pause
    assert a["outcome"] == "success" and a["printer_job_id"] == KEY
    assert a["pauses"] == 1 and a["paused_s"] == 300
    assert a["printing_s"] == 1500                          # the pause is not counted as printing
    hub.crash()


async def test_a_print_cancelled_while_the_hub_was_down_does_not_swallow_the_restart(isolated_dirs):
    """FINDING 3, and the reviewer's question 5: cancel, then an immediate restart of the same file, with the hub
    DOWN across the boundary so the printer never reported an end to it. This is the no-identity fallback (a
    Moonraker whose history read failed), and it is the only path where two prints could still merge.

    An EARLY cancel is the hole: it leaves a last layer so low that a fresh print clears it in minutes. Asking
    for a bigger clock than the cancelled stub's does not help -- a low layer and a low clock arrive together.
    What settles it is that a print started during the hub's absence cannot have a clock longer than the absence.
    """
    pr = Printer()
    pr.identity = None                                      # the printer's id could not be read: the fallback decides
    hub = await Hub(pr).up()
    await hub.tick()
    klipper(pr, layer=1, pdur=1)
    await hub.tick()
    for i in range(1, 4):                                   # three minutes in, cancelled EARLY at layer 4
        klipper(pr, layer=1 + i, pdur=60 * i)
        await hub.tick(advance=60)
    hub.crash()

    pr.t += 12 * 60                                         # down twelve minutes: inside PRINT_GAP_S, so the
    back = await Hub(pr).up()                               # gap rule alone would allow the fold
    klipper(pr, layer=10, pdur=11 * 60)                     # a FRESH print, eleven minutes in, past layer 4
    await back.tick()

    attempts = back.ledger.attempts("snapmaker-u1")
    assert len(attempts) == 2, "the restart was folded into the print that was cancelled while the hub was down"
    assert all(not a["fragments"] for a in attempts)
    back.crash()


async def test_a_genuine_continuation_over_the_same_absence_is_still_one_record(isolated_dirs):
    """The other half of FINDING 3, and the one that proves the guard did not just switch folding off: the same
    absence, the same file, no identity -- but the printer really did keep printing throughout, so its clock is
    longer than the hub was away. That is printing the hub did not witness, which no fresh print could have."""
    pr = Printer()
    pr.identity = None
    hub = await Hub(pr).up()
    await hub.tick()
    klipper(pr, layer=1, pdur=1)
    await hub.tick()
    for i in range(1, 4):
        klipper(pr, layer=1 + i, pdur=60 * i)
        await hub.tick(advance=60)
    hub.crash()

    pr.t += 12 * 60
    back = await Hub(pr).up()
    klipper(pr, layer=16, pdur=3 * 60 + 12 * 60)            # it printed right through the hub's absence
    await back.tick()

    [a] = back.ledger.attempts("snapmaker-u1")
    assert len(a["fragments"]) == 1 and a["printer_job_id"] is None    # merged, and NO id was invented
    assert a["restarts"] == 1                                          # the absence is visible, not hidden
    back.crash()
