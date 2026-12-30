"""One print is ONE recording, even when the printer drops off the network for a minute.

MEASURED ON A REAL RECORDING STORE. One Bambu A1 print (paused part way) was
stored as SIX recordings, five of them ending `unknown`. The cuts fell at :16 past 00, 06, 12 and 18 UTC, because a
six-hourly job on the same Mac (`com.example.owlka-snapshot`, 01:15/07:15/13:15/19:15 local) is followed by about 80 s
in which the A1 and the U1 both stop answering. The hub serves `online: False` / `state: "offline"` for as long as that
lasts, `active` is `state in ACTIVE_STATES and online`, and the recorder's close branch read `not active` as "the print
is over". The LEDGER was taught earlier that this is not evidence (test_a_print_record_survives_losing_sight);
the RECORDING, a separate branch of the same function, was not.

These drive the real Recorder and RecordingStore with fakes only. They assert which recordings exist and what
they say, never a duration.
"""
import io

from PIL import Image

from printerpilot_hub import paths
from printerpilot_hub.recorder import Recorder, RecordingStore

PID = "bambu-a1"
FILE = "Mini Round Penguin Keychain.3mf"


def _jpeg():
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 120, 200)).save(out, "JPEG")
    return out.getvalue()


class World:
    def __init__(self):
        self.t = 5_000_000.0
        self.online, self.state, self.file = True, "paused", FILE
        self.cams = [{"id": "bambu-a1-cam", "name": "cam"}]

    def printer(self):
        if not self.online:        # what models.blank_printer serves while a driver reconnects
            return {"id": PID, "state": "offline", "online": False, "alerts": [], "cameras": self.cams, "job": None}
        job = {"file": self.file, "layer": 40} if self.state != "idle" else None
        return {"id": PID, "state": self.state, "online": True, "alerts": [], "cameras": self.cams, "job": job}


def _make():
    store = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1, free_fn=lambda: 10 ** 12)
    w = World()

    async def sources():
        return [w.printer()]

    async def snap(cid):
        return _jpeg()
    return Recorder(store, sources, snap, persistent=lambda cid: True, clock=lambda: w.t), store, w


async def _run(rec, w, seconds):
    for _ in range(int(seconds)):
        w.t += 1.0
        await rec.tick()


async def _blip_then(rec, w, back):
    await _run(rec, w, 20)
    w.online = False
    await _run(rec, w, 90)                  # the outage seen at :15-:16 every six hours
    back()
    await _run(rec, w, 20)


async def test_a_minute_of_offline_does_not_end_the_recording(isolated_dirs):
    rec, store, w = _make()
    await _blip_then(rec, w, lambda: setattr(w, "online", True))
    rows = store.list_recordings(PID)
    assert len(rows) == 1, [(r["job_id"], r["outcome"]) for r in rows]
    assert rows[0]["ended_at"] is None and rows[0]["outcome"] is None      # still the one print, still going
    assert rows[0]["frames"] > 20
    texts = [f["text"] for f in rows[0]["flags"]]
    # The hub losing sight of a printer is not a print event: no flag (25 of them on one SV08 job).
    assert not any("offline" in t for t in texts), texts


async def test_if_it_comes_back_idle_the_end_is_recorded_honestly_as_unknown(isolated_dirs):
    rec, store, w = _make()
    await _blip_then(rec, w, lambda: setattr(w, "state", "idle") or setattr(w, "online", True))
    rows = store.list_recordings(PID)
    assert len(rows) == 1 and rows[0]["outcome"] == "unknown" and rows[0]["ended_at"]
    assert not any(f["text"].startswith("print ended") for f in rows[0]["flags"])   # the printer never said it ended


async def test_if_it_comes_back_having_finished_the_printers_word_is_the_outcome(isolated_dirs):
    rec, store, w = _make()
    await _blip_then(rec, w, lambda: setattr(w, "state", "complete") or setattr(w, "online", True))
    rows = store.list_recordings(PID)
    assert len(rows) == 1 and rows[0]["outcome"] == "complete"


async def test_if_a_different_print_is_running_when_it_returns_that_is_a_second_recording(isolated_dirs):
    rec, store, w = _make()
    await _blip_then(rec, w, lambda: (setattr(w, "file", "other.3mf"), setattr(w, "state", "printing"),
                                      setattr(w, "online", True)))
    rows = sorted(store.list_recordings(PID), key=lambda r: r["started_at"])
    assert len(rows) == 2 and rows[0]["outcome"] == "unknown" and rows[1]["ended_at"] is None
