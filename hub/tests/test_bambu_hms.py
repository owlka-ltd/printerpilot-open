"""Health messages say what is wrong, in Bambu's own words, and never guess when they do not know."""
import asyncio
import copy
import json
import time
from datetime import datetime, timezone

import pytest

from printerpilot_hub import paths
from printerpilot_hub.drivers import bambu, bambu_hms

NOW = datetime(2026, 10, 4, 12, 0, 0, tzinfo=timezone.utc)
# A Bambu A1 raised 1200_2300_0003_0001. attr=0x12002300, code=0x00030001.
SAMPLE = {"attr": 0x1200_2300, "code": 0x0003_0001}
KEY = "1200230000030001"
WORDS = "AMS lite Slot 4 filament has run out. Purging the old filament; please wait."


@pytest.fixture(autouse=True)
def _tiny_tables_are_fine_in_this_file(monkeypatch):
    """The tests below were written with one-row tables, which is what a fixture is. The real-world floor on
    how short a table may be is pinned, with real-sized tables and the real floor, in
    `test_bambu_hms_plausible.py`. Here it is lowered to 1 so these tests keep asking the question each was
    written to ask."""
    monkeypatch.setattr(bambu_hms, "MIN_PLAUSIBLE_HMS_ROWS", 1)


def alerts(hms, describe=None):
    return bambu._hms_alerts(hms, NOW, describe)


def test_known_code_says_what_bambu_says():
    [a] = alerts([SAMPLE], {KEY: WORDS}.get)
    assert WORDS in a["text"] and a["id"] == "hms-1200_2300_0003_0001"
    assert "Bambu Studio" not in a["text"]


def test_unknown_code_is_honest_and_never_a_guess():
    [a] = alerts([SAMPLE], {}.get)
    assert "no description" in a["text"] and "1200_2300_0003_0001" in a["text"]
    assert "filament" not in a["text"].lower() and "AMS" not in a["text"]
    [b] = alerts([SAMPLE], None)           # no lookup at all gives the same honest answer
    assert b["text"] == a["text"]


def test_a_neighbouring_code_does_not_borrow_the_meaning():
    # Slot 3 and slot 4 differ by one digit; only an exact key may match.
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table())
    d.refresh("039")
    [a] = alerts([{"attr": 0x1200_2200, "code": 0x0003_0001}], lambda k: d.describe("039", k))
    assert WORDS not in a["text"] and "no description" in a["text"]


@pytest.mark.parametrize("sev,level,label", [(1, "error", "Fatal fault"), (2, "error", "Serious problem"),
                                             (3, "warn", "Worth knowing"), (4, "info", "For information"),
                                             (0, "info", "Printer message")])
def test_severity_mapping_unchanged_and_visible_in_words(sev, level, label):
    for describe in (None, {KEY: WORDS}.get):
        [a] = alerts([{"attr": 0x1200_2300, "code": (sev << 16) | 1}], describe)
        assert a["level"] == level and a["text"].startswith(label + ":")


def test_ecode_and_prefix():
    assert bambu_hms.ecode(0x1200_2300, 0x0003_0001) == KEY
    assert bambu_hms.serial_prefix("039A0123") == "039" and bambu_hms.serial_prefix("") == ""


# A Bambu A1 reported print_error 83918935 while paused at layer 0. It is an 8-character key in Bambu's OTHER
# table, and the app showed the bare number because nothing looked it up.
ERR_INT = 83918935
ERR_KEY = "05008057"
# Bambu's exact text for that code, read off the live endpoint. Quoted in FULL: the first draft of this
# constant stopped at "unstable flow." and the real sentence carries one more clause, which is the sort of
# quiet truncation that makes a fixture disagree with the device it claims to model.
ERR_WORDS = ("The filament hardness selected in the slicer exceeds the current nozzle hardness. Continuing "
             "the print may cause nozzle wear, leading to leakage and unstable flow. Please proceed with "
             "caution.")


# ---- the lookup: fail soft, cache, never block describe ----
def table(errors=None, **kw):
    """Both tables, as `http_fetch` now returns them. `errors` defaults to EMPTY rather than populated, so
    every pre-existing test here keeps asking the question it was written to ask."""
    return bambu_hms.Tables(hms={KEY: WORDS, **kw}, errors=dict(errors or {}))


def test_describe_never_touches_the_network():
    calls = []
    d = bambu_hms.HmsDescriptions(fetch=lambda p: calls.append(p) or table())
    assert d.describe("039", KEY) is None and calls == []


def test_refresh_then_describe_and_cache_survives_restart():
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table())
    assert d.refresh("039") and d.describe("039", KEY) == WORDS
    assert d.describe("039", KEY.lower()) == WORDS
    fresh = bambu_hms.HmsDescriptions(fetch=lambda p: pytest.fail("must come from the cache file"))
    assert fresh.describe("039", KEY) == WORDS and not fresh.needs_refresh("039")


def test_unreachable_lookup_still_raises_the_alert():
    def boom(p):
        raise OSError("offline")
    d = bambu_hms.HmsDescriptions(fetch=boom)
    assert d.refresh("039") is False
    [a] = alerts([SAMPLE], lambda k: d.describe("039", k))
    assert a["level"] == "warn" and "no description" in a["text"]


def test_failure_is_not_retried_every_poll_and_stale_table_survives():
    now = [1000.0]
    ok = [True]

    def fetch(p):
        if not ok[0]:
            raise OSError("offline")
        return table()
    d = bambu_hms.HmsDescriptions(fetch=fetch, clock=lambda: now[0])
    d.refresh("039")
    now[0] += bambu_hms.CACHE_TTL_S + 1
    assert d.needs_refresh("039")
    ok[0] = False
    assert d.refresh("039") is False
    assert not d.needs_refresh("039")                    # backing off
    assert d.describe("039", KEY) == WORDS               # stale words beat no words
    now[0] += bambu_hms.RETRY_AFTER_FAILURE_S + 1
    assert d.needs_refresh("039")


def test_corrupt_cache_file_is_ignored():
    (paths.data_dir() / "bambu_hms_039.json").write_text("{not json")
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table())
    assert d.describe("039", KEY) is None and d.needs_refresh("039")


def test_http_fetch_is_off_in_tests_and_parses_bambus_shape(monkeypatch):
    with pytest.raises(OSError):
        bambu_hms.http_fetch("039")
    monkeypatch.delenv("PRINTERPILOT_NO_HMS_LOOKUP")
    # BOTH tables, in the shape the real endpoint answers with: `device_hms` on 16-character keys and
    # `device_error` on 8. The wrong-length rows in each are the ones that must be dropped, because that is
    # the only thing stopping one table's key from being answered out of the other.
    body = {"result": 0, "data": {
        "device_hms": {"en": [{"ecode": KEY, "intro": WORDS},
                              {"ecode": "0500060000020045", "intro": ""},
                              {"ecode": ERR_KEY, "intro": "too short to be an HMS code"}]},
        "device_error": {"en": [{"ecode": ERR_KEY, "intro": ERR_WORDS},
                                {"ecode": "18048012", "intro": ""},
                                {"ecode": KEY, "intro": "too long to be an error code"}]}}}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n): return json.dumps(body).encode()
    seen = []
    monkeypatch.setattr(bambu_hms.urllib.request, "urlopen", lambda req, timeout: seen.append(req.full_url) or R())
    got = bambu_hms.http_fetch("039")
    assert got.hms == {KEY: WORDS}       # empty descriptions are unknown, not blank text
    assert got.errors == {ERR_KEY: ERR_WORDS}
    assert "d=039" in seen[0] and "lang=en" in seen[0]
    body.clear(); body.update({"result": 201, "msg": ""})
    with pytest.raises(ValueError):
        bambu_hms.http_fetch("N2S")


def test_a_model_with_no_error_table_still_gets_its_hms_text(monkeypatch):
    """`device_error` is OPTIONAL and `device_hms` is not. A model Bambu publishes no error table for must
    not lose its health messages too, and the absent table must not read as a fetch failure."""
    monkeypatch.delenv("PRINTERPILOT_NO_HMS_LOOKUP")
    body = {"result": 0, "data": {"device_hms": {"en": [{"ecode": KEY, "intro": WORDS}]}}}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n): return json.dumps(body).encode()
    monkeypatch.setattr(bambu_hms.urllib.request, "urlopen", lambda req, timeout: R())
    got = bambu_hms.http_fetch("039")
    assert got.hms == {KEY: WORDS} and got.errors == {}

    # And the reverse: no HMS table at all is a document we do not understand, so it raises.
    body["data"] = {"device_error": {"en": [{"ecode": ERR_KEY, "intro": ERR_WORDS}]}}
    with pytest.raises(ValueError):
        bambu_hms.http_fetch("039")


# ---- through parse_status and the driver ----
def test_cache_does_not_resurrect_a_cleared_alert(fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["hms"] = [SAMPLE]
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table())
    d.refresh("039")
    describe = lambda k: d.describe("039", k)  # noqa: E731
    assert len(bambu.parse_status(st, printer_id="a1", now=NOW, describe=describe)["alerts"]) == 1
    st["hms"] = []                                   # the printer stops reporting it
    assert bambu.parse_status(st, printer_id="a1", now=NOW, describe=describe)["alerts"] == []


def drv(monkeypatch, fetch, serial="039ABC"):
    monkeypatch.setattr(bambu, "HMS", bambu_hms.HmsDescriptions(fetch=fetch))
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": serial})
    return d


def online(d, fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["hms"] = [SAMPLE]
    d._state, d._connected, d._last_msg = st, True, time.monotonic()
    return d


async def test_driver_status_carries_the_meaning_on_first_sight(monkeypatch, fixture):
    d = online(drv(monkeypatch, lambda p: table()), fixture)
    p = await d.status()
    assert any(WORDS in a["text"] for a in p["alerts"])


async def test_driver_status_still_alerts_when_lookup_fails(monkeypatch, fixture):
    def boom(p):
        raise OSError("offline")
    d = online(drv(monkeypatch, boom), fixture)
    p = await d.status()
    [a] = [a for a in p["alerts"] if a["id"].startswith("hms-")]
    assert "no description" in a["text"]


async def test_driver_status_is_not_held_up_by_a_hung_lookup(monkeypatch, fixture):
    monkeypatch.setattr(bambu_hms, "FETCH_TIMEOUT_S", 0.05)
    d = online(drv(monkeypatch, lambda p: time.sleep(1.5) or table()), fixture)
    t0 = time.monotonic()
    p = await d.status()
    assert time.monotonic() - t0 < 1.0
    assert any(a["id"].startswith("hms-") for a in p["alerts"])


# ---- print_error: the SECOND table, and the number the user could not read -----------------------------
# The code was in a table the hub was already downloading, in the same JSON document, under a key nobody read.
def test_the_error_code_is_the_key_bambus_table_uses():
    """The printer reports `print_error` as a plain integer and the table is keyed on its hex. That one
    missing conversion is the whole reason nothing was ever looked up."""
    assert bambu_hms.error_code(ERR_INT) == ERR_KEY
    assert bambu_hms.error_code(0x0300400C) == "0300400C"      # "The task was canceled."
    assert bambu_hms.error_code(0) == "00000000"
    assert bambu_hms.error_code(-1) == "FFFFFFFF", "a negative must not produce a '-' in a lookup key"


def test_a_known_error_reads_as_bambus_sentence_and_not_as_a_number():
    msg = bambu_hms.error_message(ERR_INT, ERR_WORDS)
    assert ERR_WORDS in msg
    assert ERR_KEY not in msg, "with words available the code belongs on the alert id, not in the sentence"


def test_an_unknown_error_says_all_three_things_it_honestly_knows():
    """A miss must not become a bare code, and must not become silence either. It says: the printer
    reported a problem, what it called it, and that we have no text for it."""
    msg = bambu_hms.error_message(ERR_INT, None)
    assert "reported a problem" in msg
    assert ERR_KEY in msg
    assert "no description" in msg and "screen" in msg
    assert msg.strip() != ERR_KEY and len(msg) > 60, "a code is not a message"
    assert "hardness" not in msg, "a miss must never carry a meaning it does not have"


def test_the_two_tables_are_looked_up_separately_and_never_answer_each_other():
    """THE REASON THEY ARE TWO DICTIONARIES. The key spaces differ in length today (8 against 16, measured
    as zero overlap on the real A1 tables), so a merge would work today and silently answer the wrong
    question the day Bambu changes a length."""
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table(errors={ERR_KEY: ERR_WORDS}))
    assert d.refresh("039")
    assert d.describe("039", KEY) == WORDS
    assert d.describe_error("039", ERR_KEY) == ERR_WORDS
    # Each key asked of the other table must miss.
    assert d.describe("039", ERR_KEY) is None
    assert d.describe_error("039", KEY) is None
    assert d.describe_error("039", ERR_KEY.lower()) == ERR_WORDS, "lookup is case-insensitive like describe"


def test_the_error_table_survives_a_restart_from_the_cache_file():
    """FOUND BY THE REVERT-CHECK: every other test here read the error table back out of MEMORY, so
    deleting the cache WRITE broke nothing and the suite stayed green. A hub that refetched both tables on
    every restart would work and would ask Bambu for 2,800 rows every time it started.

    So this asserts what the others could not: a SECOND `HmsDescriptions` whose fetch would fail the test
    if called still answers an error lookup."""
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table(errors={ERR_KEY: ERR_WORDS}))
    assert d.refresh("039")
    fresh = bambu_hms.HmsDescriptions(fetch=lambda p: pytest.fail("must come from the cache file"))
    assert fresh.describe_error("039", ERR_KEY) == ERR_WORDS
    assert fresh.describe("039", KEY) == WORDS, "and the HMS half still comes back too"
    assert not fresh.needs_refresh("039")


def test_describe_error_never_touches_the_network():
    calls = []
    d = bambu_hms.HmsDescriptions(fetch=lambda p: calls.append(p) or table())
    assert d.describe_error("039", ERR_KEY) is None and calls == []


def test_a_cache_written_before_the_error_table_is_refetched_at_once():
    """THE UPGRADE PATH. A file written by the older code has no `errors` key and is fresh by its
    timestamp, so a TTL check alone would leave the customer reading raw hex for up to seven days for no
    reason they could see. The cache version is what distinguishes that from a model which genuinely has
    no error codes."""
    legacy = paths.data_dir() / "bambu_hms_039.json"
    legacy.write_text(json.dumps({"fetched_at": time.time(), "entries": {KEY: WORDS}}))
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table(errors={ERR_KEY: ERR_WORDS}))
    assert d.describe("039", KEY) == WORDS, "the HMS half of an old cache is still used"
    assert d.describe_error("039", ERR_KEY) is None
    assert d.needs_refresh("039"), "an old cache must be refetched rather than waiting out its TTL"
    assert d.refresh("039")
    assert d.describe_error("039", ERR_KEY) == ERR_WORDS
    assert not d.needs_refresh("039"), "and once refetched it settles"


def test_a_model_with_genuinely_no_error_codes_is_not_refetched_every_poll():
    """The other side of the test above, and the reason it needs a version rather than an emptiness check.
    An empty error table from a CURRENT fetch is a real answer. Treating it as staleness would send a
    request to Bambu on every status poll, for ever."""
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table(errors={}))
    assert d.refresh("039")
    assert not d.needs_refresh("039")
    fresh = bambu_hms.HmsDescriptions(fetch=lambda p: pytest.fail("must come from the cache file"))
    assert fresh.describe("039", KEY) == WORDS and not fresh.needs_refresh("039")


def test_the_alert_carries_the_meaning_through_parse_status(fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["print_error"] = ERR_INT
    st["hms"] = []
    p = bambu.parse_status(st, printer_id="a1", now=NOW,
                           describe_error={ERR_KEY: ERR_WORDS}.get)
    [a] = [x for x in p["alerts"] if x["id"].startswith("print-error-")]
    assert a["id"] == f"print-error-{ERR_KEY}", "the code stays machine-readable on the id"
    assert ERR_WORDS in a["text"] and a["level"] == "error"


def test_the_alert_is_still_raised_with_no_lookup_at_all(fixture):
    """A missing description must never cost the alert. This is the fail-soft contract the whole module
    is built on, asserted for the new path as well as the old."""
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["print_error"] = ERR_INT
    st["hms"] = []
    for describe_error in (None, {}.get):
        p = bambu.parse_status(st, printer_id="a1", now=NOW, describe_error=describe_error)
        [a] = [x for x in p["alerts"] if x["id"].startswith("print-error-")]
        assert ERR_KEY in a["text"] and "no description" in a["text"]
        assert a["level"] == "error"


def test_no_error_means_no_error_alert(fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["print_error"] = 0
    st["hms"] = []
    p = bambu.parse_status(st, printer_id="a1", now=NOW, describe_error={ERR_KEY: ERR_WORDS}.get)
    assert not [x for x in p["alerts"] if x["id"].startswith("print-error-")]


async def test_a_print_error_ALONE_triggers_the_fetch(monkeypatch, fixture):
    """THE DEFECT THAT WOULD HAVE MADE THE WHOLE CHANGE POINTLESS. `status()` only fetched the tables when `hms` was
    non-empty. A Bambu A1 that night reported `hms: []` and `print_error: 83918935` -- so decoding the error table
    would have changed nothing, because the thing that downloads it never ran."""
    calls = []

    def fetch(p):
        calls.append(p)
        return table(errors={ERR_KEY: ERR_WORDS})

    monkeypatch.setattr(bambu, "HMS", bambu_hms.HmsDescriptions(fetch=fetch))
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "039ABC"})
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["hms"] = []                       # no health message at all
    st["print_error"] = ERR_INT
    d._state, d._connected, d._last_msg = st, True, time.monotonic()
    p = await d.status()
    assert calls == ["039"], "a print_error with no HMS must still fetch the tables"
    [a] = [x for x in p["alerts"] if x["id"].startswith("print-error-")]
    assert ERR_WORDS in a["text"]


async def test_a_quiet_printer_fetches_nothing(monkeypatch, fixture):
    """The flip side: no health message and no error means no request to Bambu on every poll."""
    calls = []
    monkeypatch.setattr(bambu, "HMS",
                        bambu_hms.HmsDescriptions(fetch=lambda p: calls.append(p) or table()))
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "039ABC"})
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["hms"], st["print_error"] = [], 0
    d._state, d._connected, d._last_msg = st, True, time.monotonic()
    await d.status()
    assert calls == []


# ---- through the PERSISTED alert list, which is where the fix nearly died -------------------------
# Found by the independent reviewer of this change: `parse_status` producing the right words is not enough,
# because `HubState.merge_alerts` used to keep the FIRST text an id was ever raised with. A Bambu A1 had been
# raising `print-error-05008057` for hours, so he would have gone on reading the hex.
def persisted_alert(tmp_path, first_text, then_text, aid=f"print-error-{ERR_KEY}"):
    from printerpilot_hub.state import HubState
    st = HubState(path=tmp_path / "hub_state.json")
    first = {"id": aid, "at": "2026-10-11T20:00:00Z", "level": "error", "text": first_text}
    st.merge_alerts("bambu-a1", [first])
    again = {"id": aid, "at": "2026-10-11T21:00:00Z", "level": "error", "text": then_text}
    return st, st.merge_alerts("bambu-a1", [again])


def test_a_decoded_error_replaces_the_bare_hex_already_on_owners_phone(tmp_path):
    """THE ONE THAT MATTERS. The alert id does not change when the words improve, so without this the
    customer the fix was written for is the one customer who never sees it."""
    old = "The printer reported error code 05008057."
    new = bambu_hms.error_message(ERR_INT, ERR_WORDS)
    _, shown = persisted_alert(tmp_path, old, new)
    [a] = [x for x in shown if x["id"] == f"print-error-{ERR_KEY}"]
    assert a["text"] == new, "the stale hex text survived; the user would still be reading a number"
    assert ERR_WORDS in a["text"]
    assert a["at"] == "2026-10-11T20:00:00Z", "`at` still means FIRST seen, which is what the list sorts by"


def test_the_text_also_catches_up_when_the_lookup_was_merely_offline(tmp_path):
    """The same staleness with no code change involved: an alert first raised while Bambu's endpoint was
    unreachable would otherwise keep its "no description" wording for ever."""
    offline = bambu_hms.error_message(ERR_INT, None)
    later = bambu_hms.error_message(ERR_INT, ERR_WORDS)
    assert "no description" in offline
    _, shown = persisted_alert(tmp_path, offline, later)
    [a] = [x for x in shown if x["id"] == f"print-error-{ERR_KEY}"]
    assert a["text"] == later and "no description" not in a["text"]


def test_an_unchanged_alert_is_left_completely_alone(tmp_path):
    """The refresh must not rewrite the state file on every poll of a standing condition, and must not
    disturb a stored alert whose words have not moved."""
    same = bambu_hms.error_message(ERR_INT, ERR_WORDS)
    st, shown = persisted_alert(tmp_path, same, same)
    [a] = [x for x in shown if x["id"] == f"print-error-{ERR_KEY}"]
    assert a["text"] == same and a["at"] == "2026-10-11T20:00:00Z"
    before = (tmp_path / "hub_state.json").stat().st_mtime_ns
    st.merge_alerts("bambu-a1", [{"id": f"print-error-{ERR_KEY}", "at": "2026-10-11T22:00:00Z",
                                  "level": "error", "text": same}])
    assert (tmp_path / "hub_state.json").stat().st_mtime_ns == before, "the file was rewritten for nothing"


def test_a_cleared_alert_is_not_resurrected_by_the_refresh(tmp_path):
    """Clearing must still win. A suppressed id is skipped before the text is looked at, so better words
    are not a reason to put something back on the screen the customer dismissed."""
    from printerpilot_hub.state import HubState
    aid = f"print-error-{ERR_KEY}"
    st = HubState(path=tmp_path / "hub_state.json")
    st.merge_alerts("bambu-a1", [{"id": aid, "at": "2026-10-11T20:00:00Z", "level": "error", "text": "old"}])
    st.clear_alerts("bambu-a1", live=[{"id": aid}])   # cleared while still being reported
    shown = st.merge_alerts("bambu-a1", [{"id": aid, "at": "2026-10-11T21:00:00Z", "level": "error",
                                          "text": bambu_hms.error_message(ERR_INT, ERR_WORDS)}])
    assert [x for x in shown if x["id"] == aid] == [], "a cleared alert came back wearing new words"


def test_an_empty_live_text_never_erases_a_stored_explanation(tmp_path):
    """A driver that somehow reports a blank text must not blank out words the customer could read."""
    good = bambu_hms.error_message(ERR_INT, ERR_WORDS)
    _, shown = persisted_alert(tmp_path, good, "")
    [a] = [x for x in shown if x["id"] == f"print-error-{ERR_KEY}"]
    assert a["text"] == good


def test_a_garbage_cache_version_is_treated_as_too_old():
    """Raised in review: the version was parsed AFTER the tables were assigned, so a `version` of `"x"`
    raised inside the try, was swallowed, and left a corrupt file loaded and NOT marked legacy -- read as
    current. Unreadable must mean "older than we can tell", which refetches."""
    (paths.data_dir() / "bambu_hms_039.json").write_text(json.dumps(
        {"fetched_at": time.time(), "version": "x", "entries": {KEY: WORDS}, "errors": {}}))
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table(errors={ERR_KEY: ERR_WORDS}))
    assert d.needs_refresh("039"), "a file with an unreadable version was trusted as current"
    assert d.describe("039", KEY) == WORDS, "and its readable half is still used meanwhile"


def test_an_empty_hms_table_is_refetched_even_when_the_cache_looks_current():
    """FOUND LIVE on the user's Mac. His cache for 039 held ONE hms entry and ZERO error entries in 174
    bytes, against the 2,257 and 536 the endpoint really serves. It carried the current version and a
    recent timestamp, so every staleness clause passed and it was never refetched -- and `12008006`
    reached his phone as raw hex while its text sat one HTTP call away.

    `device_hms` is the REQUIRED table. Empty means we failed to read it, never that Bambu
    publishes none. The asymmetry with the error table below is the whole point."""
    (paths.data_dir() / "bambu_hms_039.json").write_text(json.dumps(
        {"fetched_at": time.time(), "version": bambu_hms.CACHE_VERSION, "entries": {}, "errors": {}}))
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table(errors={ERR_KEY: ERR_WORDS}))
    assert d.needs_refresh("039"), "a current-looking cache with no hms table was believed"
    d.refresh("039")
    assert d.describe_error("039", ERR_KEY) == ERR_WORDS, "and after refetching it must decode"


def test_an_empty_ERROR_table_is_still_believed():
    """The other half, pinned deliberately so the fix above cannot be widened into refetching on
    every poll. A model Bambu publishes no error codes for is a real answer, and hammering the
    endpoint for it would be the wrong correction."""
    (paths.data_dir() / "bambu_hms_039.json").write_text(json.dumps(
        {"fetched_at": time.time(), "version": bambu_hms.CACHE_VERSION,
         "entries": {KEY: WORDS}, "errors": {}}))
    d = bambu_hms.HmsDescriptions(fetch=lambda p: table())
    assert not d.needs_refresh("039"), "an empty error table is an answer, not a failure"


def test_a_failed_fetch_backs_off_even_with_an_empty_hms_table():
    """Raised in review: the empty-hms guard above is only safe because the RETRY_AFTER_FAILURE_S
    clause sits ABOVE it and returns False first. That ordering was read off the code, not tested,
    so a later edit could reorder the two and start hammering Bambu's endpoint on every poll."""
    now = [1000.0]
    (paths.data_dir() / "bambu_hms_039.json").write_text(json.dumps(
        {"fetched_at": now[0], "version": bambu_hms.CACHE_VERSION, "entries": {}, "errors": {}}))

    def boom(prefix):
        raise OSError("endpoint down")

    d = bambu_hms.HmsDescriptions(fetch=boom, clock=lambda: now[0])
    assert d.needs_refresh("039"), "an empty hms table must want refreshing to begin with"
    d.refresh("039")
    assert not d.needs_refresh("039"), "after a failure it must back off, not retry every poll"
    now[0] += bambu_hms.RETRY_AFTER_FAILURE_S + 1
    assert d.needs_refresh("039"), "and it must try again once the back-off has elapsed"
