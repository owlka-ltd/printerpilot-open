"""Backfilling the model title of old history rows. Each docstring names the MUTATION that must turn it red."""
import sqlite3

import pytest

from printerpilot_hub import backfill_names as bf
from printerpilot_hub import recorder

SETTINGS = "0.2mm layer, 2 walls, 15% infill.3mf"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "rec.sqlite"
    c = sqlite3.connect(path)
    c.executescript(recorder.SCHEMA)
    c.execute("ALTER TABLE jobs ADD COLUMN printer_job_id TEXT")      # a migration in the real store
    c.execute("ALTER TABLE jobs ADD COLUMN observed_from TEXT")
    c.commit()
    c.close()
    return path


def add(path, job, printer="a1", file=SETTINGS, title=None, pjob=None):
    c = sqlite3.connect(path)
    c.execute("INSERT INTO jobs(job_id,printer_id,file,started_at,printer_job_id) VALUES(?,?,?,?,?)",
              (job, printer, file, "2026-10-18T10:00:00Z", pjob))
    if title is not None:
        c.execute("INSERT INTO print_titles(job_id,title,tries) VALUES(?,?,1)", (job, title))
    c.commit()
    c.close()


def titles(path):
    c = sqlite3.connect(path)
    try:
        return dict(c.execute("SELECT job_id,title FROM print_titles"))
    finally:
        c.close()


def rec(title, file=SETTINGS, printer="a1", state="kept"):
    return {"printer_id": printer, "file": file, "state": state, "title": title}


def test_fills_only_the_unambiguous_case(db):
    """One recording, one kept record with one real title: filled. MUTANT: skip the `len(titles) == 1` test."""
    add(db, "j1")
    todo = bf.run(db, [rec("Bun Buns")], dry_run=False)
    assert todo == [("j1", "a1", SETTINGS, "Bun Buns")] and titles(db) == {"j1": "Bun Buns"}
    assert bf.run(db, [rec("Bun Buns")], dry_run=False) == []            # idempotent


def test_dry_run_changes_nothing(db):
    """MUTANT: write in the dry-run branch."""
    add(db, "j1")
    assert len(bf.run(db, [rec("Bun Buns")], dry_run=True)) == 1 and titles(db) == {}


def test_never_overwrites_an_existing_title(db):
    """MUTANT: drop the `t.title IS NULL` filter in `plan` and the `WHERE print_titles.title IS NULL` in the upsert."""
    add(db, "j1", title="Already Named")
    assert bf.run(db, [rec("Bun Buns")], dry_run=False) == [] and titles(db) == {"j1": "Already Named"}


def test_never_guesses_between_two_titles(db):
    """MUTANT: take the first candidate when there are several."""
    add(db, "j1")
    assert bf.run(db, [rec("Bun Buns"), rec("Narwhal")], dry_run=False) == [] and titles(db) == {}
    assert bf.run(db, [rec("Bun Buns"), rec("Bun Buns")], dry_run=True)[0][3] == "Bun Buns"    # the same title twice is one


def test_a_name_shared_by_several_prints_gets_nothing(db):
    """A settings-style name belongs to many unrelated prints; a title for the NAME is no title for any of them.
    MUTANT: delete the `len(groups) != 1` guard."""
    add(db, "j1"); add(db, "j2")
    assert bf.run(db, [rec("Bun Buns")], dry_run=False) == []


def test_ignores_gone_records_other_printers_other_names_and_filename_derived_titles(db):
    """MUTANT: stop checking `state == 'kept'`, the printer, the exact file name, or `_real_record_title`."""
    add(db, "j1")
    for r in (rec("Bun Buns", state="gone"), rec("Bun Buns", printer="u1"), rec("Bun Buns", file="Other.3mf"),
              rec("Unnamed model"), rec("0.2mm layer, 2 walls, 15% infill"), rec(None)):
        assert bf.run(db, [r], dry_run=True) == [], r


def test_a_kept_3mfs_own_title_counts_and_ordinary_file_names_are_left_alone(db):
    """MUTANT: ignore the `kept_title` callable, or drop the `looks_like_settings` test on the recording's file."""
    add(db, "j1"); add(db, "j2", file="Macaroon_fidget.3mf")
    r = rec(None)
    todo = bf.run(db, [r, rec(None, file="Macaroon_fidget.3mf")], dry_run=True, kept_title=lambda _r: "From The 3MF")
    assert todo == [("j1", "a1", SETTINGS, "From The 3MF")]


def test_the_limit_bounds_a_run(db):
    """MUTANT: remove the `limit` check."""
    for i in range(3):
        add(db, f"j{i}", printer=f"p{i}")
    todo = bf.run(db, [rec("T", printer=f"p{i}") for i in range(3)], dry_run=True, limit=2)
    assert len(todo) == 2
