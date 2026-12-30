"""The design bundle: immutable revisions, one-rename publishing, head moves last, damage is contained.
No kernel: the geometry files are stand-in bytes."""
import hashlib
import json
import os
import threading
import time

import pytest

from printerpilot_hub.cad import store as S
from printerpilot_hub.cad.store import DesignStore, StoreError


def staged_with(st, did, tag="a"):
    d = st.staging(did)
    for f in S.GEOMETRY_FILES:
        (d / f).write_bytes(f"{tag}:{f}".encode())
    return d


def commit(st, did, parent=None, tag="a", features=None):
    return st.commit(did, parent=parent, features=features or {"schema": 1, "name": "x", "ops": [], "future": {"k": 1}},
                     record={"name": "x", "source": "customer", "intent": tag}, checks={"metrics": {}},
                     stamp={"kernel": "t"}, staged=staged_with(st, did, tag))


@pytest.fixture
def st(tmp_path):
    return DesignStore(tmp_path / "designs")


def test_ulids_sort_by_time_and_are_26_chars():
    a = S.ulid()
    time.sleep(0.003)
    b = S.ulid()
    assert len(a) == 26 and a < b


def test_a_revision_chain_keeps_every_revision_byte_for_byte(st):
    did = st.create("Desk tidy")
    r1 = commit(st, did, tag="one")
    before = {f: (st.dir(did) / "revisions" / r1["id"] / f).read_bytes()
              for f in os.listdir(st.dir(did) / "revisions" / r1["id"])}
    r2 = commit(st, did, parent=r1["id"], tag="two")
    r3 = commit(st, did, parent=r2["id"], tag="three")
    assert [r["seq"] for r in st.revisions(did)] == [1, 2, 3]
    assert (r2["parent"], r3["parent"]) == (r1["id"], r2["id"])
    after = {f: (st.dir(did) / "revisions" / r1["id"] / f).read_bytes()
             for f in os.listdir(st.dir(did) / "revisions" / r1["id"])}
    assert before == after                                  # the first revision is exactly as it was written
    assert st.head(did) == (r3["id"], None)


def test_published_files_are_read_only(st):
    did = st.create("x")
    r = commit(st, did)
    f = st.dir(did) / "revisions" / r["id"] / "features.json"
    assert not os.access(f, os.W_OK) or os.stat(f).st_mode & 0o222 == 0


def test_unknown_keys_in_features_are_stored_verbatim(st):
    did = st.create("x")
    r = commit(st, did)
    assert st.revision(did, r["id"])["features"]["future"] == {"k": 1}


def test_head_moves_only_after_the_revision_is_in_place(st, monkeypatch):
    """MUTATION: write `head` before the rename. A crash between them would point head at a revision that is not there."""
    did = st.create("x")
    r1 = commit(st, did)
    real = os.rename

    def boom(a, b):
        if "revisions" in str(b):
            raise OSError("disk full")
        return real(a, b)
    monkeypatch.setattr(os, "rename", boom)
    with pytest.raises(OSError):
        commit(st, did, parent=r1["id"], tag="two")
    monkeypatch.setattr(os, "rename", real)
    assert st.head(did) == (r1["id"], None)                 # head did not move
    assert [r["id"] for r in st.revisions(did)] == [r1["id"]]     # and no half revision is listed
    assert not [p for p in (st.dir(did) / "revisions").iterdir() if not p.name.startswith(".")][1:]


def test_a_commit_needs_every_geometry_file_and_a_real_parent(st):
    did = st.create("x")
    d = st.staging(did)
    (d / "geometry.step").write_bytes(b"x")
    with pytest.raises(StoreError, match="not all written"):
        st.commit(did, parent=None, features={}, record={}, checks={}, stamp={}, staged=d)
    with pytest.raises(StoreError, match="does not exist"):
        st.commit(did, parent="0" * 26, features={}, record={}, checks={}, stamp={}, staged=staged_with(st, did))
    assert st.revisions(did) == []


def test_a_damaged_revision_does_not_hide_the_others_and_head_falls_back(st):
    """SPEC-PROJECT-DOCUMENT section 4, test 6: corrupt one revision directory and the design still opens."""
    did = st.create("x")
    r1 = commit(st, did, tag="one")
    r2 = commit(st, did, parent=r1["id"], tag="two")
    bad = st.dir(did) / "revisions" / r2["id"] / "features.json"
    os.chmod(bad, 0o644)
    bad.write_text("{not json")
    revs = st.revisions(did)
    assert [r["ok"] for r in revs] == [True, False] or [r["ok"] for r in revs] == [False, True]
    assert any("damaged" in r.get("problem", "") for r in revs)
    head, note = st.head(did)
    assert head == r1["id"] and "could not read" in note
    assert st.revision(did, r1["id"])["record"]["intent"] == "one"
    with pytest.raises(StoreError, match="damaged"):
        st.revision(did, r2["id"])
    with pytest.raises(StoreError):
        commit(st, did, parent=r2["id"])                    # cannot build on a damaged one


def test_originals_are_content_addressed_stored_once_and_never_rewritten(st):
    did = st.create("x")
    data = b"\x89PNG\r\n\x1a\nfake"
    sha = st.put_asset(did, data)
    assert sha == hashlib.sha256(data).hexdigest()
    p = st.assets_dir(did) / sha
    assert p.read_bytes() == data
    mtime = p.stat().st_mtime_ns
    assert st.put_asset(did, data) == sha and p.stat().st_mtime_ns == mtime
    p.chmod(0o644)
    p.write_bytes(b"tampered")                             # a stored original that no longer matches its name
    with pytest.raises(StoreError, match="no longer matches"):
        st.put_asset(did, data)
    assert p.read_bytes() == b"tampered"                   # refused, and not "repaired" by overwriting
    with pytest.raises(StoreError, match="empty"):
        st.put_asset(did, b"")
    with pytest.raises(StoreError, match="over 1 MB"):
        st.put_asset(did, b"x" * 1_000_001)


def test_ids_cannot_escape_the_store(st):
    for bad in ("../x", "a/b", "", "A", ".hidden"):
        with pytest.raises(StoreError):
            st.dir(bad)
    did = st.create("x")
    r = commit(st, did)
    for bad in ("../../etc", "nope", ""):
        with pytest.raises(StoreError):
            st.revision(did, bad)
    with pytest.raises(StoreError, match="cannot export"):
        st.file(did, r["id"], "exe")


def test_single_writer_a_second_writer_waits_then_is_told(st, monkeypatch):
    did = st.create("x")
    monkeypatch.setattr(S, "LOCK_WAIT_S", 0.3)
    got = threading.Event()
    release = threading.Event()

    def hold():
        with st._writer(st.dir(did)):
            got.set()
            release.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    got.wait(5)
    with pytest.raises(StoreError, match="still being saved"):
        commit(st, did)
    lock = json.loads((st.dir(did) / ".lock").read_text())
    assert lock["pid"] == os.getpid() and lock["at"].endswith("Z")       # the lock says who holds it
    release.set()
    t.join()
    commit(st, did)                                         # free again


def test_summaries_and_listing(st):
    assert st.summaries() == [] and st.count() == 0
    a, b = st.create("Desk tidy"), st.create("Desk tidy")
    assert a != b and a.startswith("desk-tidy-")
    commit(st, a)
    s = {x["id"]: x for x in st.summaries()}
    assert s[a]["revisions"] == 1 and s[b]["revisions"] == 0 and st.count() == 2


def test_non_text_ids_are_not_found_rather_than_a_crash(st):
    did = st.create("x")
    for bad in (7, ["a"], None, {"a": 1}):
        with pytest.raises(StoreError):
            st.revision(did, bad)
        with pytest.raises(StoreError):
            st.dir(bad)
