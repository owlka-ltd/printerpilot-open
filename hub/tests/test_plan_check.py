"""The plan card's check of the finished file runs in its own low-priority process: one at a time, never left behind, never
worked out in the hub instead, once per finished file. A check that could not run says so.

THREAT MODEL: accidents. A process that crashes, is killed, hangs or outlives the hub; a hub that quietly does the work itself.
"""
import asyncio
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from printerpilot_hub.slicer import plan as P
from printerpilot_hub.slicer import plan_check as C
from printerpilot_hub.slicer.runner import SliceResult

from slicer_helpers import pillar_gcode

HUB = Path(__file__).resolve().parent.parent
SETTINGS = {"wall_loops": "2"}
ANSWER = "{'flags': [], 'flag_count': 0, 'complete': True, 'not_checked': [], 'layers': 1, 'objects': ['a']}"


@pytest.fixture
def arms(tmp_path):
    return pillar_gcode(tmp_path / "arms.gcode")


@pytest.fixture
def not_in_the_hub(monkeypatch):
    """Any use of the check inside this process is recorded and fails the test."""
    used = []

    def here(*a, **kw):
        used.append(a)
        raise AssertionError("the check ran inside the hub")
    monkeypatch.setattr(P, "analyze_gcode", here)
    monkeypatch.setattr(P, "read_toolpaths", here)
    yield
    assert used == []


def child_runs(monkeypatch, body: str):
    """The real child, with ``analyze(path, cfg)`` replaced by ``body``."""
    code = ("import os, sys, time, json, signal\nfrom printerpilot_hub.slicer import plan_check as c\n"
            "def analyze(path, cfg):\n" + textwrap.indent(textwrap.dedent(body), "    ")
            + "\nc.plan.analyze_gcode = analyze\nsys.exit(c._child_main())\n")
    cmd = [sys.executable, "-c", code]
    monkeypatch.setattr(C, "_child_cmd", lambda: cmd)
    return cmd


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


async def wait_for(test, secs=20.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if test():
            return True
        await asyncio.sleep(0.05)
    return False


# ------------------------------------------------------------------------------------------- 1. its own process
async def test_the_answer_is_the_same_one_and_is_worked_out_outside_the_hub(arms, monkeypatch):
    want = P.analyze_gcode(arms)
    monkeypatch.setattr(P, "analyze_gcode", lambda *a, **k: pytest.fail("the check ran inside the hub"))
    got = await C.PlanChecks().check(arms)
    assert got == json.loads(json.dumps(want)) and got["flag_count"] == 2


@pytest.mark.skipif(sys.platform == "win32", reason="nice() is a Mac and Linux call")
async def test_it_is_a_separate_process_at_low_priority_with_minutes_to_finish_in(arms, monkeypatch, not_in_the_hub):
    child_runs(monkeypatch, """
        return {'flags': [], 'flag_count': 0, 'complete': True, 'not_checked': [], 'layers': 1,
                'objects': [os.getpid(), os.getpriority(os.PRIO_PROCESS, 0), cfg.budget_s]}""")
    pid, nice, stage_s = (await C.PlanChecks().check(arms))["objects"]
    assert pid != os.getpid() and nice >= min(19, os.getpriority(os.PRIO_PROCESS, 0) + 15)
    assert stage_s >= 300 and 2 * stage_s < C.TIMEOUT_S          # minutes to finish in, and time to hand over what it has


async def test_one_at_a_time(tmp_path, monkeypatch, not_in_the_hub):
    log = tmp_path / "log"
    child_runs(monkeypatch, f"""
        open({str(log)!r}, 'a').write('start\\n'); time.sleep(0.4); open({str(log)!r}, 'a').write('end\\n')
        return {ANSWER}""")
    checks = C.PlanChecks()
    files = [pillar_gcode(tmp_path / f"{i}.gcode", height_mm=10.0 + i) for i in range(3)]
    await asyncio.gather(*(checks.check(f) for f in files))
    assert log.read_text().split() == ["start", "end"] * 3


def test_it_is_given_at_least_a_quarter_of_an_hour():
    assert C.TIMEOUT_S >= 900 and C.PlanChecks().timeout_s >= 900


# ------------------------------------------------------------------------------------------- 1. nothing left behind
SLEEPS = "open({0!r}, 'w').write(str(os.getpid())); time.sleep(120)"


def pid_in(f: Path) -> int:
    return int(f.read_text()) if f.is_file() and f.read_text() else 0


async def test_cancelling_the_slice_or_closing_the_hub_ends_it(arms, tmp_path, monkeypatch, not_in_the_hub):
    child_runs(monkeypatch, SLEEPS.format(str(tmp_path / "pid")))
    t = asyncio.create_task(C.PlanChecks().check(arms))
    assert await wait_for(lambda: pid_in(tmp_path / "pid"))
    t.cancel()
    t0 = time.monotonic()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert time.monotonic() - t0 < 30                        # ended, not left to finish its two minutes
    assert not alive(pid_in(tmp_path / "pid"))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends it through the Job Object (test_hostos)")
@pytest.mark.parametrize("sig", ["SIGKILL", "SIGTERM"])
async def test_a_hub_that_is_killed_outright_leaves_nothing_running(arms, tmp_path, monkeypatch, sig):
    """MUTATION: drop the thread that watches the pipe and the child sleeps on after its hub is gone."""
    cmd = child_runs(monkeypatch, SLEEPS.format(str(tmp_path / "pid")))
    code = (f"import asyncio\nfrom printerpilot_hub.slicer import plan_check as c\nc._child_cmd = lambda: {cmd!r}\n"
            f"asyncio.run(c.PlanChecks().check({str(arms)!r}))\n")
    hub = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(HUB)})
    try:
        assert await wait_for(lambda: pid_in(tmp_path / "pid"))
        child = pid_in(tmp_path / "pid")
        assert alive(child)
        hub.send_signal(getattr(signal, sig))
        hub.wait(10)
        gone = await wait_for(lambda: not alive(child), 10)
        if not gone:
            os.kill(child, signal.SIGKILL)
        assert gone, "the check outlived its hub"
    finally:
        if hub.poll() is None:
            hub.kill()
            hub.wait()


# ------------------------------------------------------------------------------------------- 2. it says so when it cannot run
BROKEN = {"crashes": "raise ValueError('boom')", "is killed": "os.kill(os.getpid(), signal.SIGTERM); time.sleep(60)",
          "talks nonsense": "print('hello'); return {}", "answers the wrong shape": "return {'flags': []}",
          "hangs": "time.sleep(60)"}


@pytest.mark.parametrize("how", [*BROKEN, "cannot start", "file is gone"])
async def test_a_check_that_could_not_run_says_so_and_never_that_the_file_is_fine(how, arms, monkeypatch, not_in_the_hub):
    checks = C.PlanChecks(timeout_s=3.0 if how == "hangs" else 60.0)
    if how in BROKEN:
        child_runs(monkeypatch, BROKEN[how])
    elif how == "cannot start":
        monkeypatch.setattr(C, "_child_cmd", lambda: ["/nowhere/python"])
    else:
        arms.unlink()
    got = await checks.check(arms)
    assert [f["message"] for f in got["flags"]] == [C.COULD_NOT_RUN]          # the list every app already shows
    assert got["flag_count"] is None and got["complete"] is False and got["error"]
    same = SliceResult(ok=True, gcode_path=str(arms), resolved_settings=SETTINGS)
    said = P.build_plan_card(same, same, risks=got)["summary"]
    assert "could not run" in said and "risk flag" not in said


async def test_a_check_that_stopped_part_way_says_how_far_and_is_not_kept(arms, monkeypatch, not_in_the_hub):
    child_runs(monkeypatch, """
        return {'flags': [], 'flag_count': 0, 'complete': False, 'layers': 200, 'objects': ['a'],
                'not_checked': ['overhangs on a were looked for only below layer 20 of 200']}""")
    checks = C.PlanChecks()
    got = await checks.check(arms)
    (said,) = [f["message"] for f in got["flags"]]
    assert "only got part way" in said and "below layer 20 of 200" in said
    same = SliceResult(ok=True, gcode_path=str(arms), resolved_settings=SETTINGS)
    summary = P.build_plan_card(same, same, risks=got)["summary"]
    assert "only got part way" in summary and "risk flag" not in summary       # "0 risk flags" would read as nothing wrong
    again = await checks.check(arms)
    assert checks.ran == 2 and len(again["flags"]) == 1


async def test_a_file_too_big_to_hold_says_only_its_first_layers_were_read_and_never_no_risks_found(tmp_path, monkeypatch):
    """The real check, run in its own process, with only the line cap made small. MUTATION: remove the cap and this fails."""
    f = pillar_gcode(tmp_path / "wide.gcode", wide=True)                      # nothing wrong with it, so nothing to list
    code = ("from printerpilot_hub.slicer import plan_check as c\nc.plan.MAX_LINES = 200\nc._child_main()\n")
    monkeypatch.setattr(C, "_child_cmd", lambda: [sys.executable, "-c", code])
    whole = P.analyze_gcode(f)
    assert whole["complete"] is True and whole["flags"] == []
    checks = C.PlanChecks()
    got = await checks.check(f)
    assert got["complete"] is False and 0 < got["layers"] < whole["layers"]
    (said,) = [x["message"] for x in got["flags"]]
    assert "only got part way" in said and f"only the first {got['layers']} layers of the file were read" in said
    same = SliceResult(ok=True, gcode_path=str(f), resolved_settings=SETTINGS)
    summary = P.build_plan_card(same, same, risks=got)["summary"]
    assert "only got part way" in summary and "risk flag" not in summary       # "0 risk flags" would read as nothing wrong
    assert not checks._kept


def test_the_line_cap_keeps_the_check_under_two_gigabytes():
    """About 160 bytes a line, measured on a 308 MB file. Raise the cap only with a new measurement."""
    assert P.MAX_LINES * 160 < 2_000_000_000 and not hasattr(P.Seg("", 0, 0, 0, 0, 0), "__dict__")


async def test_a_file_in_which_no_object_can_be_made_out_is_not_a_file_with_nothing_wrong(tmp_path, not_in_the_hub):
    """The objects and wall types are read from the slicer's own comments. A file without them has nothing to look at."""
    f = tmp_path / "other.gcode"
    f.write_text(";LAYER:0\n;TYPE:WALL-OUTER\nG1 X10 Y0 E1\n")
    got = await C.PlanChecks().check(f)
    assert got["flag_count"] is None and [x["message"] for x in got["flags"]] == [C.COULD_NOT_RUN]


# ------------------------------------------------------------------------------------------- 3. once per finished file
async def test_a_file_is_checked_once_and_again_when_it_changes(arms, not_in_the_hub):
    checks = C.PlanChecks()
    first = await checks.check(arms)
    again = await asyncio.gather(checks.check(arms), checks.check(str(arms)))
    assert checks.ran == 1 and again == [first, first]
    pillar_gcode(arms, wide=True)
    changed = await checks.check(arms)
    assert checks.ran == 2 and first["flag_count"] == 2 and changed["flag_count"] == 0


async def test_a_copy_is_the_same_file_and_a_changed_byte_is_not(arms, tmp_path, not_in_the_hub):
    """The queue keeps its own copy of what was sliced. Size and time alone would miss an edit that kept both."""
    checks = C.PlanChecks()
    copy = tmp_path / "queued.gcode"
    copy.write_bytes(arms.read_bytes())
    assert await checks.check(arms) == await checks.check(copy) and checks.ran == 1
    st = arms.stat()
    arms.write_bytes(arms.read_bytes()[:-1] + b" ")
    os.utime(arms, ns=(st.st_atime_ns, st.st_mtime_ns))
    await checks.check(arms)
    assert arms.stat().st_size == st.st_size and checks.ran == 2


async def test_a_check_that_could_not_run_is_tried_again(arms, monkeypatch, not_in_the_hub):
    checks, real = C.PlanChecks(), C._child_cmd
    child_runs(monkeypatch, "sys.exit(1)")
    assert (await checks.check(arms))["error"]
    monkeypatch.setattr(C, "_child_cmd", real)
    assert (await checks.check(arms))["flag_count"] == 2


async def test_a_file_that_changes_during_the_check_is_not_answered_for(arms, monkeypatch, not_in_the_hub):
    child_runs(monkeypatch, f"open(path, 'a').write('; more\\n'); return {ANSWER}")
    checks = C.PlanChecks()
    assert "changed" in (await checks.check(arms))["error"] and not checks._kept


# ------------------------------------------------------------------------------------------- 4. the check before a send
def slow(pid: Path, secs) -> str:
    return f"open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep({secs}); return {ANSWER}"


async def shape(path, **kw):
    from printerpilot_hub import preflight
    return [(f.severity, f.sentence) for f in await preflight.check_geometry(path, **kw)]


async def test_the_check_before_a_send_uses_the_same_process_and_the_saved_answer(arms, tmp_path, not_in_the_hub):
    """MUTATION: read the file in the hub, or key the answer by path, and this fails."""
    from fakes import FakeDriver
    from printerpilot_hub import preflight
    card = await C.shared().check(arms)
    copy = tmp_path / "queued.gcode"
    copy.write_bytes(arms.read_bytes())
    r = await preflight.run(copy, FakeDriver("p"), {"id": "p", "name": "P"})
    assert [f.sentence for f in r.findings if f.check.startswith("geometry")] == [f["message"] for f in card["flags"]]
    assert all(f.severity == preflight.LOOK for f in r.findings if f.check.startswith("geometry"))
    assert C.shared().ran == 1


async def test_a_long_check_is_not_waited_for_and_its_answer_is_there_next_time(arms, tmp_path, monkeypatch, not_in_the_hub):
    child_runs(monkeypatch, slow(tmp_path / "pid", 1.5))
    t0 = time.monotonic()
    ((sev, said),) = await shape(arms, wait_s=0.3)
    assert time.monotonic() - t0 < 1.2 and sev == "skipped" and "did not finish" in said
    assert await wait_for(lambda: C.shared()._kept)
    assert await shape(arms, wait_s=0.3) == [("fine", "Nothing about this shape looks risky.")] and C.shared().ran == 1


async def test_a_check_nobody_waits_for_gives_way_to_another_file(arms, tmp_path, monkeypatch, not_in_the_hub):
    child_runs(monkeypatch, slow(tmp_path / "pid", "60 if path.name == 'arms.gcode' else 0"))
    await shape(arms, wait_s=0.1)
    assert await wait_for(lambda: pid_in(tmp_path / "pid"))
    old = pid_in(tmp_path / "pid")
    other = pillar_gcode(tmp_path / "other.gcode", wide=True)
    assert (await asyncio.wait_for(C.shared().check(other), 20))["complete"] is True
    assert not alive(old)


async def test_one_waiter_leaving_does_not_end_the_check_for_the_other(arms, monkeypatch, tmp_path, not_in_the_hub):
    child_runs(monkeypatch, slow(tmp_path / "pid", 1))
    checks = C.PlanChecks()
    leaves, stays = (asyncio.create_task(checks.check(arms)) for _ in range(2))
    assert await wait_for(lambda: pid_in(tmp_path / "pid"))
    leaves.cancel()
    assert (await stays)["complete"] is True and checks.ran == 1


@pytest.mark.parametrize("body, want", [
    ("raise ValueError('boom')", [("skipped", "did not check")]),
    ("return {'flags': [], 'flag_count': 0, 'complete': False, 'layers': 9, 'objects': ['a'], 'not_checked': ['x']}",
     [("skipped", "did not finish")]),
    ("return {'flags': [{'kind': 'long_bridge', 'message': 'a long bridge'}], 'flag_count': 1, 'complete': False, 'layers': 9,"
     " 'objects': ['a'], 'not_checked': ['x']}", [("look", "a long bridge"), ("skipped", "did not finish")])])
async def test_a_check_that_failed_or_stopped_part_way_is_skipped_never_fine_and_never_a_stop(arms, monkeypatch, not_in_the_hub,
                                                                                              body, want):
    child_runs(monkeypatch, body)
    got = await shape(arms)
    assert [s for s, _ in got] == [s for s, _ in want] and all(w in g for (_, g), (_, w) in zip(got, want))


@pytest.mark.parametrize("name, text", [
    ("in another slicer's words", ";LAYER:0\n;TYPE:WALL-OUTER\nG1 X10 Y0 E1\n"),
    ("with no labels at all", "G1 X10 Y0 E1\n")])
async def test_the_check_before_sending_never_calls_a_file_it_could_not_read_fine(tmp_path, name, text):
    """It said "Nothing about this shape looks risky" about files in which it had recognised no part at all."""
    from printerpilot_hub import preflight
    f = tmp_path / "other.gcode"
    f.write_text(text)
    (one,) = await preflight.check_geometry(f)
    assert one.severity == preflight.SKIPPED and "did not check" in one.sentence
    good = pillar_gcode(tmp_path / "wide.gcode", wide=True)
    assert [x.severity for x in await preflight.check_geometry(good)] == [preflight.FINE]
