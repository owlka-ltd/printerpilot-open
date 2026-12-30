"""One payload, one finish time: eta_at, eta_str and remaining_s must describe the same instant, and
`eta_method` / `eta_confidence` may only claim the daemon when the daemon's numbers are the ones in the payload.

Regression: the live hub sent eta_str "Thu 05:15" (the daemon's) beside eta_at 02:10 and remaining_s 4.88 h (the
hub's own pace), labelled method "daemon"."""
from datetime import datetime, timezone

import pytest

from printerpilot_hub import analytics
from printerpilot_hub.models import fmt_eta, iso

NOW = 1_790_970_000.0
FILE = "75x_Owl_Nightlight_fast_SV08Max.gcode"
HUB_REMAINING_S = 17585                       # the hub's own pace: 4.88 h
DAEMON_REMAINING_S = 7 * 3600 + 42 * 60       # the daemon's: "7h 42m", a different instant on purpose
DAEMON_FINISH = NOW + DAEMON_REMAINING_S
# `eta_blend`'s own sentence about the hub's number. It is the thing the phone shows under the finish time,
# so it is subject to the same rule as `eta_method`: it may only describe the number actually in the payload.
HUB_BASIS = "Based on how the print is actually going. The layer count (the last 20 layers) agrees with it."


def hub_printer():
    when = datetime.fromtimestamp(NOW + HUB_REMAINING_S, timezone.utc)
    return {"state": "printing", "job": {"file": FILE, "progress": 0.8, "elapsed_s": 70000, "remaining_s": HUB_REMAINING_S,
                                        "eta_at": iso(when), "eta_str": fmt_eta(when), "eta_confidence": 0.3,
                                        "eta_method": "pace", "eta_basis": HUB_BASIS, "eta_sources": ["pace"]}}


def silent_hub_printer(**job_over):
    """A print the hub could NOT estimate (no slicer figure, no history), 80% through: the one case in which a
    finish time from the speed daemon is still taken, because it is the only one there is.

    The hub's own estimate always outranks the daemon's (`test_the_hubs_own_estimate_stands_...`), so every test
    below that is about the DAEMON'S number being the one in the payload must start here. The stale `eta_basis` is
    deliberate: it is what a half-built job could still be carrying, and the overlay must not let it outlive the
    number it does not describe."""
    job = {"file": FILE, "progress": 0.8, "elapsed_s": 70000, "print_duration_s": 68000.0, "remaining_s": None,
           "eta_at": None, "eta_str": None, "eta_confidence": 0.0, "eta_method": None,
           "eta_basis": HUB_BASIS, "eta_sources": ["pace"], **job_over}
    return {"state": "printing", "job": job}


BASE = {"filename": FILE, "eta_str": "Thu 12 Jun 05:15", "eta_confidence": "high",
        "eta_method": "profile(cal,layers=189,α=0.40)"}
# an entry 20 minutes old: its remaining_h is stale against its finish_ts, the case that exposed drift
STALE_ENTRY = {"elapsed_h": 19.0, "finish_str": "x", "finish_ts": DAEMON_FINISH, "progress": 79.0,
               "remaining_h": (DAEMON_REMAINING_S + 1200) / 3600}

SCENARIOS = {
    "daemon_with_history": ({**BASE, "eta_history": [STALE_ENTRY], "remaining_str": "7h 42m"}, True),
    "daemon_history_remaining_only": ({**BASE, "eta_history": [{"elapsed_h": 19.0, "remaining_h": DAEMON_REMAINING_S / 3600}]}, True),
    "daemon_without_history": ({**BASE, "remaining_str": "7h 42m"}, True),
    "daemon_unparseable": ({**BASE, "remaining_str": "soon"}, False),
    "daemon_no_remaining": ({**BASE}, False),
    "no_daemon": (None, False),
}


def run(name):
    block, uses_daemon = SCENARIOS[name]
    p = silent_hub_printer() if uses_daemon else hub_printer()
    analytics.overlay(p, block, now=NOW)
    return p["job"], uses_daemon


@pytest.mark.parametrize("name", SCENARIOS)
def test_eta_at_eta_str_and_remaining_s_describe_the_same_instant(name):
    j, _ = run(name)
    eta = datetime.fromisoformat(j["eta_at"].replace("Z", "+00:00"))
    assert abs((eta.timestamp() - NOW) - j["remaining_s"]) <= 60
    assert j["eta_str"] == fmt_eta(eta)


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_daemon_is_only_credited_when_its_numbers_are_in_the_payload(name):
    j, uses_daemon = run(name)
    eta = datetime.fromisoformat(j["eta_at"].replace("Z", "+00:00")).timestamp()
    if uses_daemon:
        assert j["eta_method"] == "daemon" and j["eta_confidence"] == "high"
        assert abs(eta - DAEMON_FINISH) <= 1 and abs(j["remaining_s"] - DAEMON_REMAINING_S) <= 1
    else:
        orig = hub_printer()["job"]
        assert j["eta_method"] == orig["eta_method"] and j["eta_confidence"] == orig["eta_confidence"]
        assert (j["eta_at"], j["eta_str"], j["remaining_s"]) == (orig["eta_at"], orig["eta_str"], orig["remaining_s"])


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_basis_sentence_never_outlives_the_number_it_describes(name):
    """ASSERTION: `eta_basis` / `eta_sources` survive the overlay only when the overlay left the hub's own
    number in place. When the daemon's finish time replaces it, both are GONE from the payload.

    This is the drift the file is about, one field further on. `eta_basis` is the hub's account of its OWN
    arithmetic -- "Based on your last 3 runs of this file (82%) and how the print is actually going (18%)",
    plus the weights, the corroborating layer count and the "running at 300% speed" caveat. The overlay
    replaces eta_at / eta_str / remaining_s with the daemon's and relabels the method, and until then left the
    sentence untouched -- so the phone would have printed a paragraph of `eta_blend` weights underneath a
    finish time `eta_blend` did not produce. Exactly the error `eta_note` is already rewritten to avoid two
    lines further down in `overlay`.

    Deleted rather than reworded: the daemon's own computation is not described anywhere the hub can read, and
    inventing a sentence for it here would make this the SECOND author of the basis. The app falls back to its
    sentence for `daemon`, which is the only honest thing available.
    """
    j, uses_daemon = run(name)
    if uses_daemon:
        assert "eta_basis" not in j and "eta_sources" not in j
        assert j["eta_method"] == "daemon"
    else:
        assert j["eta_basis"] == HUB_BASIS and j["eta_sources"] == ["pace"]
        assert j["remaining_s"] == HUB_REMAINING_S, "the sentence stayed because the number did"


def test_an_unusable_daemon_eta_is_reported_not_silently_dropped(caplog):
    analytics._last_unreadable = None
    with caplog.at_level("WARNING", logger="printerpilot.analytics"):
        # A SILENT hub: with an estimate of its own the overlay returns before it ever reads the daemon's.
        for _ in range(2):                             # same case again: one line, not one per second
            analytics.overlay(silent_hub_printer(), SCENARIOS["daemon_unparseable"][0], now=NOW)
    assert len(caplog.records) == 1 and "soon" in caplog.records[0].getMessage()


# --------------------------------------------------------------------------- confidence near the end

def test_a_finish_time_minutes_away_is_not_reported_as_merely_fairly_sure():
    """Looking at a Bambu A1 on layer 70 of 78, due at 23:57, at 23:52 read "Fairly sure".

    The app's bands are >= 0.75 "Reliable", >= 0.4 "Fairly sure". The Bambu driver reported a FLAT 0.7 for any
    print with an ETA at all, so every Bambu print read "Fairly sure" from the first layer to the last -- the
    number had nothing to do with the print and never moved.
    """
    from printerpilot_hub.models import eta_confidence

    five_minutes = 5 * 60
    assert eta_confidence(progress=0.9, remaining_s=five_minutes, base=0.7) >= 0.75, (
        "five minutes from the end must read Reliable, not Fairly sure")

    # The same flat base, early in the print, must NOT be raised: nothing has been learned yet.
    assert eta_confidence(progress=0.05, remaining_s=9 * 3600, base=0.7) == 0.7


def test_time_left_outranks_progress_because_the_error_is_what_matters():
    from printerpilot_hub.models import eta_confidence

    # 30% through, but only eight minutes left -- a very short print. Near-certain despite the low fraction.
    assert eta_confidence(progress=0.3, remaining_s=8 * 60, base=0.5) >= 0.95
    # 83% through a twelve-hour print: two hours of possible error, so progress's own answer stands.
    assert eta_confidence(progress=0.83, remaining_s=2 * 3600, base=0.6) == 0.6


def test_it_only_ever_raises_the_drivers_own_figure():
    """A driver that knows more than the clock keeps its answer. This adds what the clock knows; it never
    overrules a driver that was more confident, and never talks one down."""
    from printerpilot_hub.models import eta_confidence

    assert eta_confidence(progress=0.99, remaining_s=60, base=0.98) == 0.98, "a higher base survives"
    assert eta_confidence(progress=0.5, remaining_s=None, base=0.42) == 0.42, "no clock, no change"
    assert eta_confidence(progress=0.5, remaining_s=-1, base=0.42) == 0.42, "a nonsense clock changes nothing"
    assert 0.0 <= eta_confidence(progress=0.5, remaining_s=60, base=5.0) <= 1.0, "stays in range"


def test_the_bambu_driver_no_longer_reports_a_constant():
    """The defect in its original form: `0.7 if eta_at else 0.0`, identical at 1% and at 99%."""
    import inspect

    from printerpilot_hub.drivers import bambu

    src = inspect.getsource(bambu)
    assert '"eta_confidence": 0.7 if eta_at else 0.0' not in src
    assert "eta_confidence(" in src, "it must go through the shared rule"


# ---- a finish time that has already passed -------------------------------------------------------------------

def test_a_daemon_finish_in_the_past_is_refused_and_the_hubs_own_answer_stands():
    """A U1 finish time was shown that had already passed.

    The hub's own pace estimate had correctly refused (it needs progress above 1%), so there was no honest
    answer to show. This overlay then supplied a finish instant that had already passed and the screen printed
    it. `remaining_s` was clamped with `max(0, ...)` so it read zero, while `eta_at` and `eta_str` were clamped
    by nothing -- which is how one payload carried a finish time and a "no time left" that disagreed.

    Refusing is right and CLAMPING WOULD BE WORSE: moving the time to "now" would say "finishing about now" of
    a print with six hours left, which is a confident wrong answer rather than an obvious one.

    MUTATION: delete the `if finish <= now_ts` guard in `analytics.overlay`. This test fails.
    """
    p = hub_printer()
    # The job the hub could NOT estimate: too early to say anything honest.
    p["job"] = {"file": FILE, "progress": 0.005, "elapsed_s": 574,
                "eta_at": None, "eta_str": None, "remaining_s": None,
                "eta_confidence": 0.0, "eta_method": None}
    past = {**BASE, "eta_history": [{"elapsed_h": 0.16, "finish_ts": NOW - 660, "remaining_h": 0.0}],
            "remaining_str": "0h 0m"}

    analytics.overlay(p, past, now=NOW)

    j = p["job"]
    assert j["eta_at"] is None, f"a finish time already past must not be shown, got {j['eta_at']}"
    assert j["eta_str"] is None
    assert j["remaining_s"] is None
    assert j["eta_method"] is None, "and the daemon must not be credited for an answer that was refused"


def test_a_daemon_finish_in_the_future_is_still_taken():
    """The guard must refuse only the PAST. A normal daemon answer still wins, or the fix would have removed
    the feature instead of the bug.
    MUTATION: change the guard to `>=` with a wide margin, or refuse everything. This test fails.
    """
    p = silent_hub_printer()
    analytics.overlay(p, {**BASE, "remaining_str": "7h 42m"}, now=NOW)
    j = p["job"]
    assert j["eta_method"] == "daemon"
    eta = datetime.fromisoformat(j["eta_at"].replace("Z", "+00:00")).timestamp()
    assert abs(eta - DAEMON_FINISH) <= 1


# ---- WHOSE FINISH TIME WINS --------------------------------------------------------------------------

DAEMON_OK = {**BASE, "remaining_str": "7h 42m"}


def test_the_hubs_own_estimate_stands_whatever_the_daemon_says():
    """THE WIRING GAP. `eta_blend` was built, backtested and connected to the driver, and `overlay` then threw its
    answer away whenever the speed daemon had one -- 3,769 of the ~4,000 finish times the hub published were the
    daemon's, and the daemon was the worse of the two in every band both could be scored (see
    `scripts/eta_backtest.py --part published`).

    MUTATION: delete the `if job.get("eta_at"): return` in `analytics.overlay`. This test fails."""
    p = hub_printer()
    before = dict(p["job"])
    analytics.overlay(p, DAEMON_OK, now=NOW)
    assert p["job"] == before, "the daemon replaced a number the hub had already worked out"


def test_the_daemon_alpha_still_comes_through_when_its_finish_time_does_not():
    p = hub_printer()
    analytics.overlay(p, {**DAEMON_OK, "alpha": 0.42}, now=NOW)
    assert p["alpha"] == 0.42 and p["job"]["eta_method"] == "pace"


def test_a_daemon_finish_in_the_first_five_percent_is_refused():
    """The U1's daemon was off by a median 71% and up to 397% there. The hub's own rule is "nothing under 5% with
    no baseline"; a foreign number gets no privilege the hub's own is denied.
    MUTATION: drop the `PACE_ONLY_FLOOR` test in `_daemon_finish_is_sane`. This test fails."""
    p = silent_hub_printer(progress=0.02, print_duration_s=900.0, elapsed_s=1000)
    analytics.overlay(p, DAEMON_OK, now=NOW)
    assert p["job"]["eta_at"] is None and p["job"]["eta_method"] is None


def test_a_daemon_finish_wildly_outside_the_files_own_claim_is_refused():
    """A 28 h 35 m file, 20% through, daemon says 130 more hours. 20 000 s of printing + 130 h is 4.6x the file's
    own claim. Refused: "estimating" is better than a confident five-day answer.
    MUTATION: drop the `within_the_files_claim` call in `_daemon_finish_is_sane`. This test fails."""
    p = silent_hub_printer(progress=0.2, print_duration_s=20000.0, elapsed_s=21000, slicer_estimate_s=28.58 * 3600)
    analytics.overlay(p, {**BASE, "remaining_str": "130h 0m"}, now=NOW)
    assert p["job"]["eta_at"] is None and p["job"]["eta_method"] is None


def test_a_daemon_finish_that_agrees_with_the_file_is_still_taken_as_a_fallback():
    """The fence must refuse only the absurd. 20 000 s + 22 h = 1.1x the file's claim: taken."""
    p = silent_hub_printer(progress=0.2, print_duration_s=20000.0, elapsed_s=21000, slicer_estimate_s=28.58 * 3600)
    analytics.overlay(p, {**BASE, "remaining_str": "22h 0m"}, now=NOW)
    assert p["job"]["eta_method"] == "daemon"
