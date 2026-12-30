"""The Bambu finish time from the measured pace (layer_pace.py), checked on a synthetic plate.

The fixture `fixtures/h3c_synthetic_pace/plate_clock_and_timeline.json` is an invented print: a per-layer `M73 R` clock and a
timeline (seconds since start, layer, speed %) running at about 0.775 of it, written by
`hub/scripts/make_synthetic_fixtures.py`.
"""
import json
from datetime import datetime
from pathlib import Path

import pytest

from printerpilot_hub import layer_pace as lp
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.eta_history import EtaHistory
from printerpilot_hub.manager import Manager

from fakes import ManagedFake

FIX = Path(__file__).parent / "fixtures" / "h3c_synthetic_pace" / "plate_clock_and_timeline.json"
T0 = 1_741_078_800.0          # 2025-03-04T09:00:00Z, the print's start


@pytest.fixture(scope="module")
def plate():
    doc = json.loads(FIX.read_text())
    return doc["profile"], doc["timeline"]


def first_seen(timeline, layer):
    return next(t for t, l, _ in timeline if l >= layer)


def replay(profile, timeline, until_layer):
    """A tracker fed the timeline up to the first reading on `until_layer`. Returns (tracker, that reading)."""
    table = lp.clock_table(profile)
    tr = lp.PaceTracker(("f", "s"))
    for t, layer, mag in timeline:
        tr.observe(T0 + t, "printing", layer, mag, table)
        if layer >= until_layer:
            return tr, (t, layer, mag)
    raise AssertionError("layer never reached")


# ---------------- the whole plate ----------------
def test_the_fixture_runs_faster_than_its_file_says(plate):
    profile, timeline = plate
    table = lp.clock_table(profile)
    assert max(table) == 1433 and profile["total_r_min"] == 4980
    assert (table[231] - table[295]) == 295                      # what the file said for 231 -> 295
    took = first_seen(timeline, 295) - first_seen(timeline, 231)
    assert 225 * 60 <= took <= 233 * 60                          # and what it took: about 229 min


def test_pace_predicts_layers_231_to_295_where_the_countdown_is_over_a_quarter_out(plate):
    profile, timeline = plate
    table = lp.clock_table(profile)
    tr, (t, layer, mag) = replay(profile, timeline, 231)
    est = lp.estimate(profile, layer=layer, total_layers=1433, mag_now=mag, intervals=tr.intervals,
                      in_layer_s=tr.in_layer(), elapsed_s=t)
    assert est is not None
    predicted = (table[231] - table[295]) * 60 * est.ratio
    actual = first_seen(timeline, 295) - first_seen(timeline, 231)
    countdown = (table[231] - table[295]) * 60
    assert abs(predicted - actual) / actual < 0.06, (predicted / 60, actual / 60)
    assert (countdown - actual) / actual > 0.25                  # the number the countdown shows
    assert 0.74 < est.ratio < 0.84


def test_on_the_whole_plate_pace_is_within_5_percent_from_a_twentieth_in(plate):
    """Every 30 layers from layer 70 (5% of the file) to 286: time to reach layer 316, pace vs the timeline."""
    profile, timeline = plate
    table = lp.clock_table(profile)
    end = first_seen(timeline, 316)
    for mark in range(70, 300, 30):
        tr, (t, layer, mag) = replay(profile, timeline, mark)
        est = lp.estimate(profile, layer=layer, total_layers=1433, mag_now=mag, intervals=tr.intervals,
                          in_layer_s=tr.in_layer(), elapsed_s=t)
        to_316 = est.remaining_s - table[316] * 60 * est.ratio
        actual = end - t
        assert abs(to_316 - actual) / actual < 0.05, (mark, to_316 / 3600, actual / 3600)


def test_a_switch_to_sport_rescales_old_evidence_then_measures_the_new_speed():
    table = {n: 1000.0 - n for n in range(1, 1001)}              # one file-minute per layer
    profile = {"layers": [{"layer": n, "r_min": r} for n, r in table.items()], "total_r_min": 1000.0,
               "layer_numbers": "m73"}
    ivs = [lp.Interval(n, n + 1, 48.0, 60.0, 100.0, n) for n in range(1, 301)]     # 0.8 at standard
    est = lp.estimate(profile, layer=301, total_layers=1000, mag_now=124, intervals=ivs, in_layer_s=0, elapsed_s=None)
    assert est.ratio == pytest.approx(0.8 * 100 / 124, rel=1e-6)                     # carried across, proportionally
    ivs += [lp.Interval(n, n + 1, 45.0, 60.0, 124.0, n) for n in range(301, 481)]   # sport really runs at 0.75
    est = lp.estimate(profile, layer=481, total_layers=1000, mag_now=124, intervals=ivs, in_layer_s=0, elapsed_s=None)
    assert est.ratio == pytest.approx(0.75, rel=1e-6) and est.recent_weight == 1.0


def test_paused_time_is_not_slowness():
    table = {1: 100.0, 2: 99.0, 3: 98.0}
    tr = lp.PaceTracker(("f", "s"))
    tr.observe(0, "printing", 1, 100, table)
    tr.observe(1, "printing", 2, 100, table)                       # layer 2 begins, watched
    for i in range(2, 30):
        tr.observe(i * 10, "printing", 2, 100, table)
    for i in range(30, 400):                                       # an hour's pause mid-layer, read every 10 s
        tr.observe(i * 10, "paused", 2, 100, table)
    tr.observe(4001, "printing", 2, 100, table)
    tr.observe(4050, "printing", 3, 100, table)
    assert len(tr.intervals) == 1 and tr.intervals[0].wall_s == pytest.approx(338)    # 289 s before + 49 s after


def test_a_layer_whose_start_was_not_seen_is_not_measured():
    table = {5: 100.0, 6: 99.0, 7: 98.0}
    tr = lp.PaceTracker(("f", "s"))
    tr.observe(0, "printing", 5, 100, table)                       # the hub came up mid-layer 5
    tr.observe(30, "printing", 6, 100, table)
    assert tr.intervals == []
    tr.observe(60, "printing", 6, 100, table)
    tr.observe(1000, "printing", 6, 100, table)                    # 940 s without a reading: unmeasured
    tr.observe(1030, "printing", 7, 100, table)
    assert tr.intervals == []


@pytest.mark.parametrize("why,kwargs", [
    ("another file", {"total_layers": 900}),
    ("too early", {"layer": 3, "elapsed_s": 600}),
    ("absurd ratio", {"elapsed_s": 10 * 24 * 3600}),
])
def test_it_says_nothing_rather_than_something_wrong(plate, why, kwargs):
    profile, _ = plate
    args = {"layer": 231, "total_layers": 1433, "mag_now": 100, "intervals": [], "in_layer_s": None,
            "elapsed_s": 16.6 * 3600} | kwargs
    assert lp.estimate(profile, **args) is None, why
    assert lp.estimate(profile, **(args | {"total_layers": 1433, "layer": 231, "elapsed_s": 16.6 * 3600})) is not None


def test_a_file_numbered_by_comments_is_not_used_for_a_bambu_layer_count(plate):
    profile, _ = plate
    assert lp.estimate({**profile, "layer_numbers": "comments"}, layer=231, total_layers=1433, mag_now=100,
                       intervals=[], in_layer_s=None, elapsed_s=16.6 * 3600) is None


# ---------------- the hook the Manager calls ----------------
class Profiles:
    def __init__(self, prof):
        self.prof, self.asked = prof, []

    def get(self, path):
        self.asked.append(path)
        return self.prof if path == "/kept/plate.gcode.3mf" else None


def bambu(t, layer, mag, *, remaining_min=4000, state="printing", method="gcode"):
    return {"state": state, "speed_factor": mag / 100, "online": True,
            "job": {"file": "PLATE_two_trays_83h", "started_at": "2025-03-04T09:00:00Z",
                    "layer": layer, "total_layers": 1433, "progress": 0.25, "elapsed_s": t,
                    "remaining_s": remaining_min * 60, "eta_method": method, "eta_at": "x", "eta_str": "x"}}


def test_the_hook_replaces_the_countdown_on_the_synthetic_print_and_keeps_it_honest(plate, tmp_path):
    profile, timeline = plate
    now = {"t": T0}
    kept = []
    hook = lp.LayerPaceEta(lambda pid, f, s: kept.append((pid, f, s)) or "/kept/plate.gcode.3mf", Profiles(profile),
                           clock=lambda: now["t"], state_dir=tmp_path)
    p = None
    for t, layer, mag in timeline:
        now["t"] = T0 + t
        p = bambu(t, layer, mag)
        hook("bambu-h3c", p)
        if layer >= 295:
            break
    job = p["job"]
    assert job["eta_method"] == "pace" and job["eta_sources"] == ["pace"]
    assert job["printer_remaining_s"] == 4000 * 60                 # the printer's own figure is kept beside it
    eta = datetime.fromisoformat(job["eta_at"].replace("Z", "+00:00")).timestamp()
    assert eta == pytest.approx(now["t"] + job["remaining_s"], abs=1)
    r295 = lp.clock_table(profile)[295]
    assert 0.74 * r295 * 60 < job["remaining_s"] < 0.84 * r295 * 60
    assert "really gone" in job["eta_basis"]
    assert kept[0] == ("bambu-h3c", "PLATE_two_trays_83h", "2025-03-04T09:00:00Z")
    assert len(kept) == 1                                          # looked up once, not on every reading
    # a restart keeps the measured stretches
    again = lp.LayerPaceEta(lambda *a: "/kept/plate.gcode.3mf", Profiles(profile), clock=lambda: now["t"],
                            state_dir=tmp_path)
    assert again._tracker("bambu-h3c", ("PLATE_two_trays_83h", "2025-03-04T09:00:00Z")).intervals


@pytest.mark.parametrize("change", [{"method": "blend"}, {"state": "idle"}])
def test_the_hook_leaves_every_other_estimate_alone(plate, tmp_path, change):
    profile, _ = plate
    hook = lp.LayerPaceEta(lambda *a: "/kept/plate.gcode.3mf", Profiles(profile), state_dir=tmp_path)
    p = bambu(16.6 * 3600, 231, 100, **change)
    before = json.dumps(p, sort_keys=True)
    hook("bambu-h3c", p)
    assert json.dumps(p, sort_keys=True) == before


def test_no_kept_file_or_no_profile_yet_keeps_the_countdown(plate, tmp_path):
    profile, _ = plate
    for kept in (None, "/kept/other.3mf"):
        hook = lp.LayerPaceEta(lambda *a, k=kept: k, Profiles(profile), state_dir=tmp_path)
        p = bambu(16.6 * 3600, 231, 100)
        hook("bambu-h3c", p)
        assert p["job"]["eta_method"] == "gcode" and p["job"]["remaining_s"] == 4000 * 60


def test_a_broken_hook_never_hides_the_printer(tmp_path):
    def boom(*a):
        raise RuntimeError("index unreadable")
    p = bambu(100, 5, 100)
    lp.LayerPaceEta(boom, Profiles(None), state_dir=tmp_path)("bambu-h3c", p)
    assert p["job"]["eta_method"] == "gcode"


async def test_the_manager_records_the_pace_estimate_in_the_eta_history(plate, tmp_path):
    """The ETA history chart and the lock screen read what the Manager serves: the pace estimate, method `pace`."""
    profile, _ = plate
    hist = EtaHistory(tmp_path / "eta.sqlite")
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake, eta_history=hist)
    drv = ManagedFake({"id": "bambu-h3c", "family": "bambu"}, "x")
    drv.state = "printing"
    orig = drv.status

    async def with_job():
        st = await orig()
        st.update(bambu(16.6 * 3600, 231, 100))
        return st
    drv.status = with_job
    mgr.entries["bambu-h3c"] = {"id": "bambu-h3c", "name": "H3C", "colour": "#fff", "family": "bambu", "host": "h"}
    mgr.drivers["bambu-h3c"] = drv
    mgr.connected.add("bambu-h3c")
    mgr.layer_eta = lp.LayerPaceEta(lambda *a: "/kept/plate.gcode.3mf", Profiles(profile), state_dir=tmp_path)
    p = await mgr.printer("bambu-h3c")
    assert p["job"]["eta_method"] == "pace"
    row = hist._db.execute("select method, remaining_s from eta_samples").fetchone()
    assert row[0] == "pace" and row[1] == pytest.approx(p["job"]["remaining_s"], abs=2)
    hist.close()
