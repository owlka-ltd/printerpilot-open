"""The kernel worker process: protocol, isolation and recovery. The version pin and the missing-kernel answer need no
kernel at all; the process tests use the real worker."""
import asyncio
import json
import subprocess
import sys
import textwrap

import pytest

import cad_helpers as H
from printerpilot_hub.cad import schema, worker
from printerpilot_hub.cad.worker import KernelUnavailable, ProcessKernel

from cad_helpers import HUB, TRAY, part


# ------------------------------------------------------------------------------------ no kernel needed
def test_a_missing_kernel_is_a_plain_answer_with_the_fix_not_a_crash(monkeypatch):
    monkeypatch.setitem(sys.modules, "build123d", None)                 # makes `import build123d` raise
    monkeypatch.delitem(sys.modules, "printerpilot_hub.cad.builder", raising=False)
    import printerpilot_hub.cad as cad_pkg
    monkeypatch.delattr(cad_pkg, "builder", raising=False)             # `from . import builder` checks this first
    out = worker.handle({"cmd": "ping"})
    assert out["ok"] is False and out["unavailable"] is True
    assert out["error"]["reason"] == "The design engine is not installed on this hub."
    assert out["error"]["fix"] == f"Install it with: pip install build123d=={schema.KERNEL_PIN}"


async def test_a_python_that_cannot_start_is_a_plain_unavailable_error():
    k = ProcessKernel(python="/nonexistent/python3")
    with pytest.raises(KernelUnavailable) as e:
        await k.run({"cmd": "ping"})
    assert "could not be started" in e.value.reason


# ------------------------------------------------------------------------------------ the pin
def test_a_kernel_of_another_version_is_refused_not_tried(monkeypatch):
    """MUTATION: delete the version comparison. build123d changed its API in nearly every minor release."""
    H.require_inprocess_kernel()
    from printerpilot_hub.cad import builder
    monkeypatch.setattr(builder.bd, "__version__", "0.12.0")
    monkeypatch.delenv("PRINTERPILOT_CAD_ALLOW_UNPINNED", raising=False)
    out = worker.handle({"cmd": "ping"})
    assert out["unavailable"] and "version 0.12.0" in out["error"]["reason"] and "0.13.0 and will not guess" in out["error"]["reason"]
    assert out["error"]["fix"].endswith("pip install build123d==0.13.0")
    monkeypatch.setenv("PRINTERPILOT_CAD_ALLOW_UNPINNED", "1")           # the deliberate override
    assert worker.handle({"cmd": "ping"})["ok"] is True


def test_bad_requests_are_answered_not_raised():
    H.require_inprocess_kernel()
    assert "Unknown worker command" in worker.handle({"cmd": "rm -rf"})["error"]["reason"]
    # An op the schema does not have. This used to be "loft", which became a real step in #377 (f3e05dd6); the guard
    # below keeps the example unknown, so the test cannot go stale the same way again.
    from printerpilot_hub.cad import schema as _schema
    assert "teleport" not in _schema.OPS
    out = worker.handle({"cmd": "build", "part": {"schema": 1, "name": "x", "ops": [{"id": "a", "op": "teleport"}]}})
    assert out["ok"] is False and out["error"]["problems"][0]["path"] == "ops[0].op" and "internal" not in out


def test_a_bug_inside_the_worker_is_marked_internal_and_does_not_look_like_a_design_problem(monkeypatch):
    H.require_inprocess_kernel()
    from printerpilot_hub.cad import builder
    monkeypatch.setattr(builder, "build", lambda *a, **k: 1 / 0)
    out = worker.handle({"cmd": "build", "part": part(TRAY)})
    assert out["internal"] is True and "unexpected problem" in out["error"]["reason"] and "ZeroDivisionError" in out["error"]["detail"]


# ------------------------------------------------------------------------------------ the process
@pytest.fixture
def py():
    H.require_kernel()
    return H._kernel_python()


async def test_the_worker_builds_over_the_pipe_and_returns_plain_data(py, tmp_path):
    k = ProcessKernel(python=py)
    try:
        assert (await k.run({"cmd": "ping"}))["stamp"]["kernel_version"] == "0.13.0"
        out = await k.run({"cmd": "build", "part": part(TRAY), "min_wall": 1.2, "out": {"stl": str(tmp_path / "a.stl")}})
        assert out["ok"] and out["metrics"]["size_mm"] == [120.0, 60.0, 30.0] and (tmp_path / "a.stl").is_file()
        assert out["files"]["stl"]["bytes"] > 500
        assert k.starts == 1                                              # one persistent process, not one per call
        await k.run({"cmd": "ping"})
        assert k.starts == 1
    finally:
        await k.close()


async def test_a_worker_that_dies_between_requests_is_replaced_before_the_next_one(py):
    k = ProcessKernel(python=py)
    try:
        await k.run({"cmd": "ping"})
        k._proc.kill()
        await k._proc.wait()
        assert (await k.run({"cmd": "ping"}))["ok"] and k.starts == 2
    finally:
        await k.close()


async def test_a_worker_that_dies_mid_build_costs_that_one_request_and_is_replaced(py):
    """MUTATION: let EOF on the reply pipe go unnoticed. The hub would wait forever, or hand back nothing, when the
    kernel (C++ underneath) crashes inside a boolean."""
    k = ProcessKernel(python=py)
    heavy = part(TRAY, {"id": "pot", "op": "pot", "outer_diameter": 46, "height": 90, "wall": 2.4, "sides": 6, "at": [-40, -40, 0]},
                 {"id": "t", "op": "emboss_text", "text": "Kim", "size": 7, "face": "back"})
    try:
        await k.run({"cmd": "ping"})
        task = asyncio.create_task(k.run({"cmd": "build", "part": heavy, "min_wall": 1.2, "out": {}}))
        await asyncio.sleep(0.02)
        k._proc.kill()
        lost = await task
        assert lost["ok"] is False and lost["internal"] and "stopped unexpectedly" in lost["error"]["reason"]
        assert "Nothing was saved" in lost["error"]["reason"]
        again = await k.run({"cmd": "ping"})
        assert again["ok"] and k.starts == 2
    finally:
        await k.close()


async def test_a_build_that_runs_too_long_is_stopped_and_the_next_one_still_works(py):
    k = ProcessKernel(python=py, timeout_s=0.5)                           # shorter than the import alone
    try:
        slow = await k.run({"cmd": "ping"})
        assert slow["ok"] is False and "longer than 0.5 seconds" in slow["error"]["reason"]
        assert k._proc is None
        k.timeout_s = 120
        assert (await k.run({"cmd": "ping"}))["ok"]
    finally:
        await k.close()


async def test_requests_are_one_at_a_time(py):
    k = ProcessKernel(python=py)
    try:
        a, b = await asyncio.gather(k.run({"cmd": "ping"}), k.run({"cmd": "ping"}))
        assert a["ok"] and b["ok"] and k.starts == 1
    finally:
        await k.close()


def test_what_the_kernel_prints_to_stdout_can_never_be_mistaken_for_an_answer():
    """MUTATION: remove the dup2 in serve(). OCCT writes warnings to C-level stdout, and the first one would corrupt
    the reply stream. The stand-in below does exactly that from inside the request handler."""
    script = textwrap.dedent("""
        import os, sys
        sys.path.insert(0, %r)
        from printerpilot_hub.cad import worker
        def noisy(req):
            os.write(1, b"Font_FontMgr, warning: unable to find font\\n")
            return {"ok": True}
        worker.handle = noisy
        worker.serve()
    """ % str(HUB))
    p = subprocess.run([sys.executable, "-c", script], input='{"id": 7, "cmd": "ping"}\n', capture_output=True, text=True, timeout=60)
    lines = [l for l in p.stdout.splitlines() if l.strip()]
    assert len(lines) == 1 and json.loads(lines[0]) == {"ok": True, "id": 7}
    assert "Font_FontMgr" in p.stderr


def test_an_unreadable_line_gets_an_error_reply_and_the_worker_carries_on():
    script = textwrap.dedent("""
        import sys
        sys.path.insert(0, %r)
        from printerpilot_hub.cad import worker
        worker.handle = lambda req: {"ok": True}
        worker.serve()
    """ % str(HUB))
    p = subprocess.run([sys.executable, "-c", script], input='not json\n{"id": 2, "cmd": "ping"}\n', capture_output=True,
                       text=True, timeout=60)
    out = [json.loads(l) for l in p.stdout.splitlines()]
    assert out[0]["ok"] is False and "Unreadable request" in out[0]["error"]["reason"] and out[1] == {"ok": True, "id": 2}


async def test_shutdown_never_waits_on_a_build_in_flight_and_kills_the_worker(py):
    """MUTATION: call cad.close() directly in hub shutdown. close() waits on the request lock, which a build can hold
    for minutes, and an exception there would skip the rest of the cleanup."""
    import time
    from printerpilot_hub import hub as hubmod
    from printerpilot_hub.cad.service import CadService
    import tempfile
    from pathlib import Path
    k = ProcessKernel(python=py)
    svc = CadService(Path(tempfile.mkdtemp()) / "cad", k)
    await k.run({"cmd": "ping"})
    proc = k._proc
    await k._lock.acquire()                                  # a build "in flight"
    try:
        hubmod.CAD_CLOSE_TIMEOUT_S = 0.2
        t = time.monotonic()
        await hubmod.close_cad(svc)                          # returns, does not raise
        assert time.monotonic() - t < 3
        await asyncio.wait_for(proc.wait(), 5)               # and the worker is really dead
        assert proc.returncode is not None
    finally:
        hubmod.CAD_CLOSE_TIMEOUT_S = 5.0
        k._lock.release()


async def test_a_close_that_raises_is_logged_not_propagated():
    from printerpilot_hub import hub as hubmod

    class Boom:
        kernel = type("K", (), {"killed": False, "kill": lambda self: setattr(self, "killed", True)})()

        async def close(self):
            raise RuntimeError("nope")
    b = Boom()
    await hubmod.close_cad(b)
    assert b.kernel.killed
