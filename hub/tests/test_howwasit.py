"""Asking how a print went: once, ever, keyed on the printer's own print, and answerable whenever the customer gets to it."""
from __future__ import annotations

import sqlite3

import pytest

from printerpilot_hub import howwasit
from printerpilot_hub.howwasit import AskError, AskStore


def attempt(aid="01AAA", outcome="success", **kw):
    base = {"attempt_id": aid, "printer_id": "sv08-max", "family": "moonraker", "brand": "Sovol",
            "model": "SV08 Max", "outcome": outcome}
    base.update(kw)
    return base


@pytest.fixture()
def store(tmp_path):
    s = AskStore(tmp_path / "howwasit.sqlite")
    yield s
    s.close()


# ------------------------------------------------------------------------------------------------ ask once, ever
def test_the_same_print_is_never_asked_about_twice(store):
    """MUTATION: drop the IntegrityError branch in open_ask (or the PRIMARY KEY) and the second call returns a fresh
    prompt with buttons, which is the nag the user said is worse than no prompt at all."""
    first = store.open_ask(attempt(), "SV08 Max")
    assert first["already"] is False and first["options"]

    second = store.open_ask(attempt(), "SV08 Max")
    assert second["already"] is True
    assert "options" not in second, "a print already asked about must offer no second prompt"
    assert store.get(first["print_key"])["asked_at"] == first["asked_at"], "the original ask was overwritten"


def test_answering_then_asking_again_still_offers_no_second_prompt(store):
    q = store.open_ask(attempt(), "SV08 Max")
    store.answer(q["print_key"], "poor")
    again = store.open_ask(attempt(), "SV08 Max")
    assert again["already"] is True and again["rating"] == "poor" and "options" not in again


def test_a_hub_restart_fragment_does_not_ask_again(store):
    """One physical print, keyed two ways over its life: first under this hub's attempt id (the printer offered no job
    id yet), then under the printer's own id once it became readable.

    MUTATION: make already_asked check only the print_key and this returns None, so the same print is asked about a
    second time under its new key -- exactly the restart-fragmentation nag.
    """
    a = attempt()
    store.open_ask(a, "SV08 Max")
    later = dict(a, printer_job_id="00019A")                 # the same print, now with the printer's own id
    assert howwasit.resolve_print_key(later)[0] != howwasit.resolve_print_key(a)[0]
    assert store.already_asked(later) == "hub:01AAA", "the printer's id must not reopen a print already asked about"


def test_a_second_ledger_attempt_for_one_print_is_recorded_as_covered(store):
    q = store.open_ask(attempt("01AAA"), "SV08 Max")
    assert store.cover(q["print_key"], "01BBB") is True
    assert store.already_asked(attempt("01BBB")) == q["print_key"]
    assert store.get(q["print_key"])["attempts"] == ["01AAA", "01BBB"]


def test_an_unreadable_store_fails_towards_silence_not_a_repeat_prompt(store):
    """MUTATION: return None instead of "unknown" and a store that cannot be read produces a prompt per poll.

    Asking twice is the failure the user named, so being unable to prove we have NOT asked must mean silence.
    """
    class Locked:
        """What a real connection does when the database is locked: it is still a connection, and every statement
        raises sqlite3.Error. Anything else (a TypeError, say) would be a programming bug and should stay loud."""
        def execute(self, *_a, **_k):
            raise sqlite3.OperationalError("database is locked")

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def close(self):
            pass

    store._conn()
    store._db = Locked()                      # type: ignore[assignment]
    assert store.already_asked(attempt()) == "unknown"
    assert store.failed_writes == 1
    assert store.open_ask(attempt(), "SV08 Max") is None, "a failed write must not pretend the ask was recorded"


# ------------------------------------------------------------------------------------------------ dismissing, waiting
def test_dismissing_is_an_answer_and_closes_the_ask(store):
    """MUTATION: leave answered_at NULL for a dismissal and the print returns in pending() for ever."""
    q = store.open_ask(attempt(), "SV08 Max")
    out = store.answer(q["print_key"], howwasit.DISMISSED)
    assert out["answered_at"] and out["rating"] == "dismissed" and out["wants_help"] is False
    assert store.pending() == []


def test_an_unanswered_ask_waits_and_is_not_expired(store):
    store.open_ask(attempt("01AAA"), "SV08 Max")
    store.open_ask(attempt("01BBB"), "SV08 Max")
    store.answer("hub:01AAA", "great")
    assert [p["print_key"] for p in store.pending()] == ["hub:01BBB"]


def test_pending_is_oldest_first_so_the_longest_wait_is_answered_first(store):
    for aid in ("01AAA", "01BBB", "01CCC"):
        store.open_ask(attempt(aid), "SV08 Max")
    assert [p["print_key"] for p in store.pending()] == ["hub:01AAA", "hub:01BBB", "hub:01CCC"]


def test_the_customer_may_correct_their_own_verdict(store):
    q = store.open_ask(attempt(), "SV08 Max")
    store.answer(q["print_key"], "poor")
    assert store.answer(q["print_key"], "ok", note="cleaned up fine")["rating"] == "ok"
    assert store.get(q["print_key"])["note"] == "cleaned up fine"


def test_an_answer_outside_the_vocabulary_is_refused(store):
    q = store.open_ask(attempt(), "SV08 Max")
    with pytest.raises(ValueError):
        store.answer(q["print_key"], "terrible")
    with pytest.raises(KeyError):
        store.answer("hub:nosuchprint", "great")


# ------------------------------------------------------------------------------------------------ which question
def test_a_print_the_printer_reported_as_failed_is_not_asked_how_it_went():
    """Do not ask "how was it?" about a print the printer itself reported as failed -- you already know.

    MUTATION: return the "finished" shape for every outcome and the app asks how a print went that it has on record
    as having stopped at layer 47.
    """
    q = howwasit.question_for("failed", "SV08 Max", layer=47)
    assert q["shape"] == "stopped"
    assert q["title"] == "SV08 Max stopped this print at layer 47."
    assert "How did it come out" not in q["title"] + q["body"]
    assert [o["id"] for o in q["options"]] == ["failed", "dismissed"]
    assert "Great" not in [o["label"] for o in q["options"]]


def test_a_print_the_printer_reported_as_finished_is_asked_how_it_went():
    q = howwasit.question_for("success", "SV08 Max")
    assert q["shape"] == "finished" and q["title"] == "How did it come out?"
    assert [o["id"] for o in q["options"]] == ["great", "ok", "poor", "failed"]
    assert len(q["options"]) <= 4, "the user asked for three or four choices"
    assert all(o["label"] for o in q["options"]), "no option may be a bare yes/no with no words"


def test_a_print_the_customer_cancelled_is_offered_help_not_sympathy():
    q = howwasit.question_for("cancelled_by_user", "SV08 Max", layer=12)
    assert q["shape"] == "stopped" and q["title"] == "You cancelled this print at layer 12."
    assert "work out why" in q["body"] or "why" in q["body"]


def test_an_outcome_the_printer_never_gave_is_still_asked_about():
    q = howwasit.question_for(None, "SV08 Max")
    assert q["shape"] == "finished" and q["printer_outcome"] is None


def test_a_layer_the_printer_did_not_report_is_not_invented():
    """MUTATION: default layer to 0 or "?" and the prompt states a layer number the printer never gave."""
    assert howwasit.question_for("failed", "SV08 Max")["title"] == "SV08 Max stopped this print."
    assert howwasit.question_for("failed", "SV08 Max", layer=None)["title"] == "SV08 Max stopped this print."
    assert howwasit.question_for("failed", "SV08 Max", layer="47")["title"] == "SV08 Max stopped this print."


# ------------------------------------------------------------------------------------------------ the identity
def test_the_printers_own_job_id_is_the_key_and_a_hub_key_says_so():
    """MUTATION: report "printer" for both and a hub-side fallback key is later read as the printer's own word."""
    assert howwasit.resolve_print_key(attempt(printer_job_id="00019A")) == ("moonraker:00019A", "printer")
    assert howwasit.resolve_print_key(attempt()) == ("hub:01AAA", "hub")


def test_a_key_already_qualified_by_the_one_record_branch_is_kept_byte_for_byte():
    """`ledger/one-print-one-record` writes `moonraker:00019A` / `bambu:<task>:<sub>`; re-prefixing would make two
    keys for one print the day that branch lands."""
    for native in ("moonraker:00019A", "bambu:12345:1"):
        assert howwasit.resolve_print_key(attempt(printer_job_id=native)) == (native, "printer")


def test_a_bambu_job_id_is_keyed_under_its_own_family():
    assert howwasit.resolve_print_key(attempt(family="bambu", printer_job_id="99"))[0] == "bambu:99"


def test_a_print_with_no_identity_at_all_is_refused_rather_than_keyed_on_a_guess():
    """MUTATION: fall back to a file name plus a timestamp and two prints of one file minutes apart collide, which
    silently suppresses the second print's prompt -- us causing the "never asked" failure, not the customer."""
    with pytest.raises(AskError):
        howwasit.resolve_print_key({"printer_id": "sv08-max"})
    with pytest.raises(AskError):
        howwasit.resolve_print_key({"attempt_id": "  ", "printer_id": "sv08-max"})


def test_the_key_source_is_stored_beside_the_key(store):
    q = store.open_ask(attempt(printer_job_id="00019A"), "SV08 Max")
    assert q["print_key"] == "moonraker:00019A" and q["key_source"] == "printer"
    assert store.open_ask(attempt("01ZZZ"), "SV08 Max")["key_source"] == "hub"


# ------------------------------------------------------------------------------------------------ what it is worth
def test_a_rating_is_worth_something_on_its_own(store):
    """Even with no photo, "this went badly" against a print record answers a question nobody else collects."""
    for aid, rating in (("01A", "great"), ("01B", "great"), ("01C", "poor"), ("01D", howwasit.DISMISSED)):
        q = store.open_ask(attempt(aid), "SV08 Max")
        store.answer(q["print_key"], rating)
    out = store.success_rate()["printers"]["sv08-max"]
    assert out["counts"] == {"great": 2, "poor": 1} and out["rated"] == 3
    assert out["dismissed"] == 1, "a dismissal is an instruction, not an opinion of the print"
    assert out["good_rate"] == 0.667


def test_an_unanswered_ask_is_not_counted_as_a_good_print(store):
    """MUTATION: count unanswered asks in the denominator (or as successes) and the rate is invented from silence."""
    store.open_ask(attempt("01A"), "SV08 Max")
    q = store.open_ask(attempt("01B"), "SV08 Max")
    store.answer(q["print_key"], "poor")
    rate = store.success_rate()
    assert rate["asked"] == 2, "the number asked is reported beside the rate, so nobody reads 1 reply as 100"
    assert rate["printers"]["sv08-max"]["rated"] == 1 and rate["printers"]["sv08-max"]["good_rate"] == 0.0


def test_the_rate_can_be_read_per_printer(store):
    store.answer(store.open_ask(attempt("01A", printer_id="sv08-max"), "SV08")["print_key"], "great")
    store.answer(store.open_ask(attempt("01B", printer_id="snapmaker-u1"), "U1")["print_key"], "poor")
    assert set(store.success_rate()["printers"]) == {"sv08-max", "snapmaker-u1"}
    assert set(store.success_rate("sv08-max")["printers"]) == {"sv08-max"}


def test_poor_and_failed_are_the_ratings_that_offer_help(store):
    for rating, wants in (("great", False), ("ok", False), ("poor", True), ("failed", True)):
        q = store.open_ask(attempt(f"01{rating}"), "SV08 Max")
        assert store.answer(q["print_key"], rating)["wants_help"] is wants


# ------------------------------------------------------------------------------------------------ photos
def test_several_photos_are_allowed_because_one_angle_rarely_shows_a_failure(store):
    q = store.open_ask(attempt(), "SV08 Max")
    for n in range(3):
        assert store.add_photo(q["print_key"], f"/photos/{n}.jpg", 1000 + n) is True
    assert len(store.photos(q["print_key"])) == 3
    assert store.get(q["print_key"])["photo_count"] == 3


def test_the_same_photo_sent_twice_is_stored_once(store):
    q = store.open_ask(attempt(), "SV08 Max")
    store.add_photo(q["print_key"], "/photos/a.jpg", 10)
    store.add_photo(q["print_key"], "/photos/a.jpg", 10)
    assert len(store.photos(q["print_key"])) == 1


def test_a_photo_is_never_required(store):
    """The diagnosis must still run on the file and the machine alone, so an ask with no photo is a complete ask."""
    q = store.open_ask(attempt(), "SV08 Max")
    out = store.answer(q["print_key"], "poor")
    assert out["wants_help"] is True and out["photo_count"] == 0


# ------------------------------------------------------------------------------------------------ persistence
def test_the_ask_survives_a_restart_of_the_hub(tmp_path):
    """MUTATION: hold asks in memory and every hub restart re-asks about every print it has ever seen."""
    path = tmp_path / "howwasit.sqlite"
    s1 = AskStore(path)
    q = s1.open_ask(attempt(), "SV08 Max")
    s1.close()
    s2 = AskStore(path)
    try:
        assert s2.already_asked(attempt()) == q["print_key"]
        assert s2.open_ask(attempt(), "SV08 Max")["already"] is True
    finally:
        s2.close()


def test_health_counts_what_is_waiting(store):
    store.open_ask(attempt("01A"), "SV08 Max")
    store.answer(store.open_ask(attempt("01B"), "SV08 Max")["print_key"], "great")
    assert store.health() == {"asked": 2, "answered": 1, "pending": 1, "failed_writes": 0}


# ------------------------------------------------------------------------------------------------ the printer's word
def test_the_printers_own_end_state_outranks_an_unattributable_outcome():
    """A cancel the ledger cannot attribute has `outcome = "unknown"`, which reads as "finished" on its own.

    MUTATION: ignore end_state in question_for and a print the customer abandoned at the panel is asked "how did it
    come out?" -- the app failing to read its own records.
    """
    q = howwasit.question_for("unknown", "SV08 Max", layer=12, end_state="cancelled")
    assert q["shape"] == "stopped" and "How did it come out" not in q["title"]
    assert q["title"] == "You cancelled this print at layer 12."

    q = howwasit.question_for("unknown", "SV08 Max", end_state="error")
    assert q["shape"] == "stopped" and q["title"] == "SV08 Max stopped this print."


def test_a_completed_print_is_still_asked_how_it_went():
    q = howwasit.question_for("success", "SV08 Max", end_state="complete")
    assert q["shape"] == "finished" and q["title"] == "How did it come out?"


def test_an_end_state_never_downgrades_a_verdict_the_ledger_did_attribute():
    """`cancelled_by_printer` is worse news than `cancelled_by_user`, so the printer's generic word must not
    overwrite the more specific one the ledger worked out."""
    q = howwasit.question_for("cancelled_by_printer", "SV08 Max", end_state="cancelled")
    assert q["printer_outcome"] == "cancelled_by_printer"
    assert q["title"] == "SV08 Max stopped this print."           # not "You cancelled this print"
    q = howwasit.question_for("failed", "SV08 Max", end_state="cancelled")
    assert q["printer_outcome"] == "failed"


def test_an_ask_records_the_end_state_shape_it_was_opened_with(store):
    a = attempt(outcome="unknown")
    q = store.open_ask(a, "SV08 Max", end_state="cancelled")
    assert q["shape"] == "stopped" and q["printer_outcome"] == "cancelled_by_user"
    assert store.get(q["print_key"])["shape"] == "stopped", "the shape survives for the route to re-render"
