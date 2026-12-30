"""Slice W4: a dress rehearsal, on any machine, of the parts of ``scripts/windows_lan_smoke.py`` that can run without Windows.

The Windows run is rationed, so the script's own logic must already have run once. Here: the reader of the Recycle Bin's own
``$I`` records (version 2 and version 1 layouts, other users' folders, names with accents), the time-out wrapper, and the whole ``awake``
section against a stand-in kernel that answers like Windows (SetThreadExecutionState returns the PREVIOUS state), including a
stand-in that is wrong, to prove the section would say FAIL.

MUTATION: break the ``$I`` parse (read the path at the wrong offset), or make the stand-in kernel forget its previous state.
"""
import struct
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import windows_lan_smoke as smoke  # noqa: E402

from printerpilot_hub import awake  # noqa: E402


def i_record_v2(original: str, size: int = 10) -> bytes:
    path = (original + "\0").encode("utf-16-le")
    return struct.pack("<QQQI", 2, size, 133_000_000_000_000_000, len(original) + 1) + path


def i_record_v1(original: str, size: int = 10) -> bytes:
    return struct.pack("<QQQ", 1, size, 133_000_000_000_000_000) + original.encode("utf-16-le").ljust(520, b"\0")


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    root = tmp_path / "$Recycle.Bin"
    (root / "S-1-5-21-1").mkdir(parents=True)
    (root / "S-1-5-21-2").mkdir()
    monkeypatch.setattr(smoke, "recycle_bin_root", lambda original: root)
    return root


def test_the_reader_finds_a_version_2_record_and_the_data_file_beside_it(fake_bin):
    original = r"C:\Users\runneradmin\AppData\Local\Temp\pp-w4-abc123-pièce é.stl"
    (fake_bin / "S-1-5-21-1" / "$IXYZ123.stl").write_bytes(i_record_v2(original))
    (fake_bin / "S-1-5-21-1" / "$RXYZ123.stl").write_bytes(b"data")
    (fake_bin / "S-1-5-21-1" / "$IOTHER1.stl").write_bytes(i_record_v2(r"C:\x\other.stl"))
    hits = smoke.in_recycle_bin(original)
    assert [(a.name, b.name) for a, b in hits] == [("$IXYZ123.stl", "$RXYZ123.stl")]


def test_the_reader_reads_the_older_layout_and_another_users_folder(fake_bin):
    original = r"C:\Temp\pp-w4-0001.stl"
    (fake_bin / "S-1-5-21-2" / "$IAAAAAA.stl").write_bytes(i_record_v1(original))
    hits = smoke.in_recycle_bin(original)
    assert len(hits) == 1 and hits[0][0].parent.name == "S-1-5-21-2" and hits[0][1].name == "$RAAAAAA.stl"


def test_the_reader_matches_on_the_unique_file_name_so_a_short_path_spelling_still_finds_it(fake_bin):
    (fake_bin / "S-1-5-21-1" / "$IQQQQQQ.stl").write_bytes(i_record_v2(r"C:\Users\runneradmin\AppData\Local\Temp\pp-w4-zzz.stl"))
    assert len(smoke.in_recycle_bin(r"C:\Users\RUNNER~1\AppData\Local\Temp\pp-w4-zzz.stl")) == 1


def test_the_reader_finds_nothing_when_there_is_no_bin_or_the_record_is_not_ours(tmp_path, monkeypatch, fake_bin):
    (fake_bin / "S-1-5-21-1" / "$IQQQQQQ.stl").write_bytes(i_record_v2(r"C:\x\someone-elses.stl"))
    assert smoke.in_recycle_bin(r"C:\x\pp-w4-mine.stl") == []
    (fake_bin / "S-1-5-21-1" / "$Ibroken.stl").write_bytes(b"\x02")
    assert smoke.in_recycle_bin(r"C:\x\pp-w4-mine.stl") == []
    monkeypatch.setattr(smoke, "recycle_bin_root", lambda original: tmp_path / "no-such-bin")
    assert smoke.in_recycle_bin(r"C:\x\pp-w4-mine.stl") == []


def test_the_time_out_wrapper_reports_a_call_that_never_returns_and_a_failure_and_a_result():
    assert smoke.with_timeout(lambda: 5, 5) == (5, None)
    res, err = smoke.with_timeout(lambda: (_ for _ in ()).throw(OSError("denied")), 5)
    assert res is None and "OSError: denied" in err
    res, err = smoke.with_timeout(lambda: time.sleep(5), 0.2)
    assert res is None and "did not return" in err and "dialog" in err


# ---- the awake section against a stand-in kernel -------------------------------------------------------------------------
class WindowsLikeKernel:
    """Answers like SetThreadExecutionState: the PREVIOUS state of the calling thread (a thread starts as ES_CONTINUOUS)."""
    def __init__(self, forget=False):
        self.state_by_thread = {}
        self.forget = forget

    def set_state(self, flags):
        import threading
        t = threading.get_ident()
        prev = self.state_by_thread.get(t, awake.ES_CONTINUOUS)
        self.state_by_thread[t] = awake.ES_CONTINUOUS if self.forget else flags
        return prev


def run_awake(monkeypatch, tmp_path, kernel):
    monkeypatch.setattr(smoke, "WINDOWS", True)
    monkeypatch.setattr(awake, "_Kernel", lambda: kernel)
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="SYSTEM: None.", stderr="", returncode=0))
    v = smoke.Verdict(tmp_path / "v.txt")
    smoke.sec_awake(v, tmp_path)
    return v, (tmp_path / "v.txt").read_text(encoding="utf-8").splitlines()


def test_the_awake_section_passes_against_a_kernel_that_behaves_like_windows(monkeypatch, tmp_path):
    v, lines = run_awake(monkeypatch, tmp_path, WindowsLikeKernel())
    assert not v.failed, "\n".join(l for l in lines if l.startswith("FAIL"))
    names = " ".join(lines)
    for expect in ("stay-awake-request-accepted-by-windows", "windows-says-the-request-was-in-force-when-it-was-withdrawn",
                   "every-call-came-from-the-one-keeper-thread", "closing-the-hub-gives-the-request-back"):
        assert f"PASS {expect}" in names, expect


def test_the_awake_section_would_say_fail_if_windows_did_not_report_the_request_in_force(monkeypatch, tmp_path):
    """A kernel that forgets what it was told: the release no longer reports the hold as the previous state."""
    v, lines = run_awake(monkeypatch, tmp_path, WindowsLikeKernel(forget=True))
    assert v.failed and any(l.startswith("FAIL windows-says-the-request-was-in-force") for l in lines)
