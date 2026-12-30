"""A prune must never delete a file outside the store's OWN recordings root (incident: a sandbox hub started from a COPY of
the live data dir kept absolute paths into the LIVE recordings folder and deleted 4.1 GB of real frames). THREAT MODEL:
accidents (a copied database), not an adversary."""
import shutil
from datetime import timedelta

from printerpilot_hub.recorder import RecordingStore

from test_recorder import T0, _job_with_frame, make_store


def _copied_db_store(tmp_path, live_store, live_jobs):
    """A second hub: a COPY of the live database, but its own (different, empty) recordings root."""
    live_store.close()
    db_copy = tmp_path / "sandbox" / "recorder.sqlite3"
    db_copy.parent.mkdir()
    shutil.copy(live_store.db_path, db_copy)
    return RecordingStore(tmp_path / "sandbox" / "recordings", db_copy, min_free_bytes=1, free_fn=lambda: 10 ** 12)


def _live_files(root):
    return sorted(p for p in root.rglob("*") if p.is_file())


def test_cap_far_over_never_deletes_files_in_another_recordings_root(isolated_dirs):
    live, _ = make_store(isolated_dirs, 1, 10 ** 9)
    jobs = [_job_with_frame(live, "a", T0 + timedelta(hours=i + 1), 5) for i in range(6)]
    live_root = live.root
    before = _live_files(live_root)
    assert before
    sandbox = _copied_db_store(isolated_dirs, live, jobs)
    sandbox.cap_bytes = 1                                   # the made-up "1 GB" workshop, far over
    r = sandbox.apply_cap(T0 + timedelta(days=30))
    assert _live_files(live_root) == before                 # every live frame survives
    assert r["freed_bytes"] == 0                            # and nothing foreign is counted as freed
    assert sandbox.foreign_skipped > 0


def test_prune_until_and_strip_and_finish_deletes_leave_other_root_alone(isolated_dirs):
    live, _ = make_store(isolated_dirs, 1, 10 ** 9)
    jobs = [_job_with_frame(live, "a", T0 + timedelta(hours=i + 1), 5) for i in range(3)]
    before = _live_files(live.root)
    sandbox = _copied_db_store(isolated_dirs, live, jobs)
    sandbox.prune_until(lambda: False)
    sandbox.strip_to_problems(jobs[0])
    sandbox._db.execute("UPDATE frames SET vidx=0")
    sandbox.finish_compaction_deletes()
    assert _live_files(live.root) == before


def test_a_symlink_pointing_out_of_the_root_is_refused(isolated_dirs, tmp_path):
    store, _ = make_store(isolated_dirs, 1, 10 ** 9)
    outside = tmp_path / "elsewhere" / "precious.jpg"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    link = store.root / "link.jpg"
    link.symlink_to(outside)
    assert store.unlink_own(link) is False
    assert outside.exists()


def test_files_inside_the_own_root_are_still_pruned(isolated_dirs):
    store, _ = make_store(isolated_dirs, 1, 10 ** 9)
    old = [_job_with_frame(store, "a", T0 + timedelta(hours=i + 1), 5) for i in range(6)]
    files = _live_files(store.root)
    store.cap_bytes = 1
    r = store.apply_cap(T0 + timedelta(days=30))
    assert r["deleted_prints"] >= 1 and r["freed_bytes"] > 0
    assert len(_live_files(store.root)) < len(files)
    assert store.foreign_skipped == 0
