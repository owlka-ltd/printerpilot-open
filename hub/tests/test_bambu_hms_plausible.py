"""A held HMS table that is far too short is a failure wearing an answer's clothes.

a Bambu A1 raised `1200_8200_0002_0001` and `12008010` and his phone showed raw hex, while the words for both sat in
`bambu_hms_039.json`. The running hub held a ONE-ROW stub it had loaded earlier; `_held` only reads the disk for a prefix it
has never held, so replacing the file underneath it changed nothing, and the guard written for the previous identical
incident tested for an EMPTY table and so did not catch a one-row one.

Every table here is REAL-SIZED (or deliberately sized against the real floor) and the real floor is in force: the
sibling file lowers it to 1 for its one-row fixtures, which is exactly the setting that hides this bug.
"""
import json
import logging
import time

import pytest

from printerpilot_hub import paths
from printerpilot_hub.drivers import bambu_hms

KEY = "1200820000020001"
WORDS = "AMS lite slot 3 filament may be tangled or stuck."
ERR_KEY = "12008010"
ERR_WORDS = "AMS lite filament spool or filament may be stuck."


def rows(n, **extra):
    """An HMS table of exactly n rows, real keys not required, with KEY -> WORDS present when n >= 1."""
    t = {f"{i:016X}": f"filler {i}" for i in range(max(n - 1, 0))}
    if n >= 1:
        t[KEY] = WORDS
    t.update(extra)
    return t


def tables(n=2257, errors=None):
    return bambu_hms.Tables(hms=rows(n), errors=dict(errors or {ERR_KEY: ERR_WORDS}))


def write_cache(n, *, errors=None, version=None, fetched_at=None):
    doc = {"fetched_at": time.time() if fetched_at is None else fetched_at,
           "version": bambu_hms.CACHE_VERSION if version is None else version,
           "entries": rows(n), "errors": dict(errors or {})}
    f = paths.data_dir() / "bambu_hms_039.json"
    f.write_text(json.dumps(doc))
    return f


class Counting:
    def __init__(self, result):
        self.result, self.calls = result, 0

    def __call__(self, prefix):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_the_floor_is_the_value_the_reasoning_describes():
    # Pinned so a "tidy-up" cannot drag it to 1 (which is the bug) or to 2,000 (which refetches real models).
    assert 10 <= bambu_hms.MIN_PLAUSIBLE_HMS_ROWS <= 500


def test_a_one_row_table_is_refetched():
    """The incident. A recent, current-version, ONE-row cache with no good file behind it."""
    write_cache(1)
    fetch = Counting(tables())
    d = bambu_hms.HmsDescriptions(fetch=fetch)
    assert d.describe("039", KEY) == WORDS             # the stub happens to hold this key; irrelevant
    assert d.describe_error("039", ERR_KEY) is None
    assert d.needs_refresh("039"), "a one-row table was believed"
    assert d.refresh("039")
    assert d.describe_error("039", ERR_KEY) == ERR_WORDS, "and after refetching, the real table decodes"
    assert not d.needs_refresh("039")


def test_the_floor_is_exact_one_under_refetches_and_the_floor_itself_is_believed():
    floor = bambu_hms.MIN_PLAUSIBLE_HMS_ROWS
    write_cache(floor)
    assert not bambu_hms.HmsDescriptions(fetch=Counting(tables())).needs_refresh("039")
    write_cache(floor - 1)
    assert bambu_hms.HmsDescriptions(fetch=Counting(tables())).needs_refresh("039")


def test_a_short_table_confirmed_by_a_fetch_is_not_refetched_again():
    """THE LOOP THAT MUST NOT EXIST. A model with a genuinely small table must cost one fetch, not one per poll."""
    fetch = Counting(tables(5))
    d = bambu_hms.HmsDescriptions(fetch=fetch)
    assert d.needs_refresh("039")                      # nothing held yet
    assert d.refresh("039") and fetch.calls == 1
    for _ in range(50):                                # fifty polls
        assert not d.needs_refresh("039"), "a fetch-confirmed short table was asked for again"
    assert fetch.calls == 1
    assert d.describe("039", KEY) == WORDS             # and the short table is what is believed


def test_a_short_table_from_a_fetch_is_never_written_to_disk():
    """Item 4. The file on disk is the artefact that blinded the hub, so a fetch must not manufacture one."""
    f = paths.data_dir() / "bambu_hms_039.json"
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables(5)))
    assert d.refresh("039")
    assert not f.exists(), "an implausibly short table was persisted"
    # ... and a real-sized one still is, so the assertion above is not satisfied by never writing anything.
    d2 = bambu_hms.HmsDescriptions(fetch=Counting(tables(2257)))
    assert d2.refresh("039") and f.exists()
    assert len(json.loads(f.read_text())["entries"]) == 2257


def test_a_short_fetch_does_not_overwrite_a_good_file_that_is_already_there():
    f = write_cache(2257)
    before = f.read_text()
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables(5)))
    d._load_disk("039")
    d._short_confirmed.discard("039")
    d.refresh("039")
    assert f.read_text() == before


def test_a_degraded_answer_does_not_replace_a_bigger_table_we_hold():
    """Poisoning by the other door: Bambu (or a captive portal) answers with a stub while we hold the real one."""
    now = [1000.0]
    write_cache(2257, fetched_at=now[0])
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables(3)), clock=lambda: now[0])
    d._load_disk("039")
    assert d.refresh("039") is False
    assert len(d._tables["039"][1].hms) == 2257, "the good table was replaced by a degraded one"
    assert not d.needs_refresh("039"), "and it should back off rather than ask again at once"


def test_a_file_replaced_under_a_running_holder_is_picked_up_without_a_fetch():
    """Item 3, and on today's facts it alone would have fixed the incident."""
    write_cache(1)
    fetch = Counting(tables())
    d = bambu_hms.HmsDescriptions(fetch=fetch)
    assert d.describe_error("039", ERR_KEY) is None    # holder now has the one-row stub in memory
    write_cache(2257, errors={ERR_KEY: ERR_WORDS})     # something else replaces the file
    assert not d.needs_refresh("039"), "the good file on disk was not looked at before paying for a fetch"
    assert fetch.calls == 0
    assert d.describe_error("039", ERR_KEY) == ERR_WORDS
    assert d.describe("039", KEY) == WORDS


def test_a_still_short_file_on_disk_falls_through_to_the_fetch():
    write_cache(1)
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables()))
    d.describe("039", KEY)
    assert d.needs_refresh("039"), "re-reading a file that is still a stub must not end the recovery"


def test_the_error_table_being_empty_is_still_believed():
    """Deliberate asymmetry (see `needs_refresh`): empty-and-optional is an answer. A REAL-sized hms table is
    here so the floor is in force and cannot be what makes this pass."""
    write_cache(2257, errors={})
    fetch = Counting(tables())
    d = bambu_hms.HmsDescriptions(fetch=fetch)
    assert not d.needs_refresh("039")
    assert fetch.calls == 0


def test_a_failing_fetch_backs_off_with_a_short_table_held():
    now = [1000.0]
    write_cache(1, fetched_at=now[0])
    d = bambu_hms.HmsDescriptions(fetch=Counting(OSError("down")), clock=lambda: now[0])
    assert d.needs_refresh("039")
    assert d.refresh("039") is False
    assert not d.needs_refresh("039"), "a failing fetch must not be retried every poll"
    now[0] += bambu_hms.RETRY_AFTER_FAILURE_S + 1
    assert d.needs_refresh("039")


# ---- the log line ---------------------------------------------------------------------------------
def hms_records(caplog):
    return [r for r in caplog.records if r.name == "printerpilot.hms" and r.levelno == logging.WARNING]


def test_an_undecodable_code_is_logged_once_not_once_per_poll(caplog):
    caplog.set_level(logging.WARNING, logger="printerpilot.hms")
    write_cache(1)
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables()))
    for _ in range(30):                                # thirty polls of the same flapping code
        d.describe_error("039", ERR_KEY)
    [r] = hms_records(caplog)
    msg = r.getMessage()
    assert "could not decode" in msg and ERR_KEY in msg and "039" in msg and "only 1 rows" in msg
    d.describe_error("039", "12008006")                # a different key is a different line
    assert len(hms_records(caplog)) == 2


def test_could_not_decode_and_no_description_read_differently(caplog):
    caplog.set_level(logging.WARNING, logger="printerpilot.hms")
    # a healthy table that simply lacks the code
    write_cache(2257)
    healthy = bambu_hms.HmsDescriptions(fetch=Counting(tables()))
    assert healthy.describe("039", "FFFFFFFFFFFFFFFF") is None
    [r] = hms_records(caplog)
    assert "no description" in r.getMessage() and "could not decode" not in r.getMessage()
    assert "2257" in r.getMessage()
    caplog.clear()
    # nothing loaded at all
    empty = bambu_hms.HmsDescriptions(fetch=Counting(tables()))
    assert empty.describe("ZZZ", "FFFFFFFFFFFFFFFF") is None
    [r] = hms_records(caplog)
    assert "could not decode" in r.getMessage() and "not loaded" in r.getMessage()


def test_a_decodable_code_logs_nothing(caplog):
    caplog.set_level(logging.WARNING, logger="printerpilot.hms")
    write_cache(2257, errors={ERR_KEY: ERR_WORDS})
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables()))
    assert d.describe("039", KEY) == WORDS and d.describe_error("039", ERR_KEY) == ERR_WORDS
    assert hms_records(caplog) == []


def test_a_confirmed_short_table_reads_as_no_description_not_could_not_decode(caplog):
    """Once Bambu has confirmed a small table, a miss in it is Bambu's silence, and the log must say so."""
    caplog.set_level(logging.WARNING, logger="printerpilot.hms")
    d = bambu_hms.HmsDescriptions(fetch=Counting(tables(5)))
    d.refresh("039")
    caplog.clear()
    d.describe("039", "FFFFFFFFFFFFFFFF")
    [r] = hms_records(caplog)
    assert "no description" in r.getMessage()


# ---- through the real driver, the way the live hub reaches it --------------------------------------
async def test_the_driver_decodes_after_the_file_is_replaced_under_it(monkeypatch, fixture):
    """End to end on the incident's own shape: A1 serial prefix 039, a stub already loaded, the good file
    appearing afterwards, then a fault with both an HMS message and a print_error. No fetch is allowed."""
    import copy
    from printerpilot_hub.drivers import bambu

    fetch = Counting(OSError("no network in this test"))
    monkeypatch.setattr(bambu, "HMS", bambu_hms.HmsDescriptions(fetch=fetch))
    write_cache(1)
    bambu.HMS.describe("039", KEY)                         # the stub is now held in memory
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "03900A000000042"})
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["hms"] = [{"attr": 0x1200_8200, "code": 0x0002_0001}]
    st["print_error"] = 0x1200_8010
    d._state, d._connected, d._last_msg = st, True, time.monotonic()
    write_cache(2257, errors={ERR_KEY: ERR_WORDS})
    p = await d.status()
    texts = " | ".join(a["text"] for a in p["alerts"])
    assert WORDS in texts and ERR_WORDS in texts, texts
    assert "no description" not in texts and fetch.calls == 0
