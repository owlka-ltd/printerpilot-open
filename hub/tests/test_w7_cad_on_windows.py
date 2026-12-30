"""Slice W7 around the edges: the CI job that proves it, the smoke script's refusal off Windows, the child programs without ``resource``,
the Job Object registration the sandbox relies on, and the pins that say THE MAC CAD PATH IS UNCHANGED.

The Windows run is rationed (one or two for the whole slice), so a step that was written but never wired into the verdict, or a section
renamed in one place and not the other, would waste it. MUTATION: delete a ``cad_*`` step, drop it from the Verdict, rename a section
in the script only, let a section run on a Mac, make a Mac run reach ``winsandbox``, or take the ``hasattr`` off ``SIGXFSZ``.
"""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from platform_marks import mac_only

ROOT = Path(__file__).resolve().parents[2]
HUB = ROOT / "hub"
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-windows.yml"
SCRIPT = HUB / "scripts" / "windows_cad_smoke.py"
SECTIONS = ["pack", "sandbox", "design", "refusal"]
STEPS = {"pack": "cad_pack", "sandbox": "cad_sandbox", "design": "cad_design", "refusal": "cad_refusal"}

needs_repo = pytest.mark.skipif(not WORKFLOW.is_file(), reason="needs the repository's .github folder (a copy of hub/ alone has none)")


# ------------------------------------------------------------------------------------------------ the workflow
@needs_repo
def test_every_cad_section_has_a_step_that_runs_it_and_is_counted_in_the_verdict():
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text[text.index("\n  cad:\n"):]
    verdict = job[job.index("name: Verdict"):]
    ev = job[job.index("cad-windows-evidence"):job.index("name: Verdict")]
    for sec, step_id in STEPS.items():
        step = re.search(rf"id: {step_id}\n(.*?)(?=\n      - name:|\n      # |\Z)", job, re.S)
        assert step, f"no step {step_id}"
        body = step.group(1)
        assert f"windows_cad_smoke.py {sec} --out" in body and "continue-on-error: true" in body and "exit $LASTEXITCODE" in body
        assert f"steps.{step_id}.outcome" in verdict[verdict.index("foreach"):], f"{step_id} is not in the verdict's gate (the line that fails the job)"
        assert f"w7-{sec}" in ev, "its evidence is kept"
    assert "steps.pack_build.outcome" in verdict[verdict.index("foreach"):] and "cad-pack-build.log" in ev
    build = re.search(r"id: pack_build\n(.*?)(?=\n      - name:)", job, re.S).group(1)
    assert "build_cad_kernel_windows.ps1" in build and "-Index" in build


@needs_repo
def test_the_cad_tests_step_is_informational_and_sets_the_flags_that_make_it_real():
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text[text.index("\n  cad:\n"):]
    step = re.search(r"id: cad_tests\n(.*?)(?=\n      - name:)", job, re.S).group(1)
    assert "REQUIRE_CAD" in step and "PRINTERPILOT_WINDOWS_CAD" in step and "PRINTERPILOT_CAD_PYTHON" in step
    verdict = job[job.index("name: Verdict"):]
    assert "informational" in verdict
    loop = verdict[verdict.index("foreach"):]
    assert "cad_tests" not in loop, "the informational step must not decide the job's verdict"


@needs_repo
def test_which_picks_what_a_dispatch_runs_and_the_old_jobs_still_run_by_default():
    text = WORKFLOW.read_text(encoding="utf-8")
    on = text[text.index("\non:\n"):text.index("\npermissions:")]
    assert "workflow_dispatch:" in on and not re.search(r"^\s+(push|pull_request|schedule):", on, re.M), "still dispatch only"
    opts = re.search(r"which:\n(?:.*\n)*?\s+options: \[([^\]]*)\]\n\s+default: default", on)
    assert opts and {"default", "cad", "all"} <= {o.strip() for o in opts.group(1).split(",")}
    # One vocabulary for every slice: the desktop and hub jobs run on `default` (or no `which` at all, the API's habit) and on
    # `all`; each slice's own job runs only on its own name or on `all`, so a dispatch for one slice never pays for another.
    default = "inputs.which == 'default' || inputs.which == 'all' || inputs.which == ''"
    for job, cond in (("windows", default), ("hub", default),
                      ("cad", "inputs.which == 'cad' || inputs.which == 'all'")):
        m = re.search(rf"\n  {job}:\n    if: \$\{{\{{ (.*?) \}}\}}\n", text)
        assert m and m.group(1) == cond, (job, m and m.group(1))


def test_the_script_has_exactly_these_sections():
    text = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"^SECTIONS = \{(.*?)\}$", text, re.M)
    assert m and re.findall(r'"(\w+)":', m.group(1)) == SECTIONS


# Run the script with every way of reaching the network or starting a program REPLACED by a stub that raises, so that if the guard ever
# regresses the test itself cannot make a container, start a program, bind a socket or start a hub on a developer's machine.
WRAPPER = r"""
import runpy, socket, subprocess, sys
class NoRun(OSError):
    pass
def boom(*a, **k):
    raise NoRun("NoRun: the test stubbed the network and process start")
class StubSocket(socket.socket):
    def __init__(self, *a, **k):
        raise NoRun("NoRun: socket stubbed")
socket.socket = StubSocket
socket.create_connection = boom
socket.getaddrinfo = boom
subprocess.Popen = boom
subprocess.run = boom
sys.path[:0] = [sys.argv[1], sys.argv[2]]
script, section, out = sys.argv[3:6]
sys.argv = [script, section, "--out", out, "--data", out + "-data", "--pack", out + "-pack"]
runpy.run_path(script, run_name="__main__")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the refusal is for machines that are not Windows")
@pytest.mark.parametrize("section", SECTIONS)
def test_no_section_runs_off_windows(tmp_path, section):
    """MUTATION: remove the `if not WINDOWS` skip in main(). The stubs would then make the section fail loudly instead of reaching
    anything real, and this test reads that as the guard having gone."""
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", WRAPPER, str(HUB), str(HUB / "scripts"), str(SCRIPT), section, str(tmp_path / "o")],
                       capture_output=True, text=True, timeout=60, cwd=str(HUB))
    assert r.returncode == 0, r.stdout + r.stderr
    verdict = (tmp_path / "o" / f"verdict-{section}.txt").read_text(encoding="utf-8")
    assert "skipped" in verdict and "FAIL" not in verdict and "NoRun" not in r.stdout + r.stderr
    assert not (tmp_path / "o-data").exists(), "nothing was installed"


# ------------------------------------------------------------------------------------------------ the child programs on Windows
CHILDREN = ["sandbox_child.py", "mesh_child.py", "model_child.py", "step_child.py"]


@pytest.mark.parametrize("name", CHILDREN)
def test_a_child_program_loads_where_there_is_no_resource_module_and_applies_its_limits_by_job(name):
    """Windows has no ``resource``. MUTATION: put `import resource` back at the top of a child: ImportError, and the design engine dies
    before it can say anything."""
    code = (
        "import sys, importlib.util\n"
        "sys.modules['resource'] = None            # import resource -> ImportError, as on Windows\n"
        f"spec = importlib.util.spec_from_file_location('child', {str(HUB / 'printerpilot_hub' / 'cad' / name)!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "assert m.resource is None\n"
        "assert m._limit(5, 5) is None            # nothing to set here: the Job Object around the process applies the limits\n"
        "print('ok')\n")
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="a Mac keeps its limits")
@pytest.mark.parametrize("name", CHILDREN)
def test_on_a_mac_the_limits_are_still_set_and_checked(name):
    """The Mac child must still REFUSE when a limit did not take. MUTATION: make `_limit` return early whenever."""
    code = (
        "import importlib.util, resource\n"
        f"spec = importlib.util.spec_from_file_location('child', {str(HUB / 'printerpilot_hub' / 'cad' / name)!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "assert m.resource is resource\n"
        "orig = resource.getrlimit\n"
        "resource.getrlimit = lambda which: (0, 0)          # the OS 'accepted' the limit and did not apply it\n"
        "try:\n"
        "    m._limit(5, 5)\n"
        "except RuntimeError as e:\n"
        "    print('refused', 'did not apply' in str(e))\n"
        "else:\n"
        "    print('SILENT')\n")
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "refused True", (r.stdout, r.stderr)


def test_the_file_size_signal_is_only_asked_for_where_it_exists():
    for name in ("sandbox_child.py", "mesh_child.py"):
        src = (HUB / "printerpilot_hub" / "cad" / name).read_text(encoding="utf-8")
        i = src.index("signal.signal(signal.SIGXFSZ")
        assert 'hasattr(signal, "SIGXFSZ")' in src[max(0, i - 120):i], name


# ------------------------------------------------------------------------------------------------ the job registration
def test_a_job_registered_by_the_sandbox_is_ended_and_closed_like_any_other(monkeypatch):
    from printerpilot_hub import hostos

    class FakeJobs:
        def __init__(self):
            self.terminated, self.closed = [], []

        def terminate(self, job):
            self.terminated.append(job)

        def close(self, job):
            self.closed.append(job)
    fake = FakeJobs()
    monkeypatch.setattr(hostos, "_use_jobs", lambda: True)
    monkeypatch.setattr(hostos, "_jobs_api", lambda: fake)
    hostos.register_job(77, 1001)
    hostos.kill_process_tree(77, hostos.SIGKILL, None)
    assert fake.terminated == [1001] and fake.closed == [1001], "ending the tree terminates the job it was registered with"
    hostos.register_job(78, 1002)
    hostos.release(78)
    assert fake.closed == [1001, 1002] and 78 not in hostos._jobs
    hostos.release(78)                                              # twice is safe
    assert fake.closed == [1001, 1002]


# ------------------------------------------------------------------------------------------------ THE MAC PATH IS UNCHANGED
class Tripped(AssertionError):
    pass


@mac_only
@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac profile")
def test_on_a_mac_the_sandbox_is_still_sandbox_exec_and_the_windows_layer_is_never_touched(tmp_path, monkeypatch):
    """MUTATION: make `_windows()` return True on a Mac, or call `open_windows_box` unconditionally in run_script: the tripwire fires."""
    from printerpilot_hub import hostos
    from printerpilot_hub.cad import mesh_sandbox as MS, sandbox as S, winsandbox as W
    if not os.access(S.SANDBOX_EXEC, os.X_OK):
        pytest.skip("this Mac has no sandbox-exec")
    ok, why = S.available()
    assert ok, f"a Mac with sandbox-exec must report the sandbox available (it said: {why})"     # (a skip here would hide a Mac path gone wrong)
    assert S._windows() is False

    def trip(*a, **k):
        raise Tripped("the Windows sandbox was reached on a Mac")
    for name in ("open_box", "get_api"):
        monkeypatch.setattr(W, name, trip)
    seen = {}

    def capture(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        raise RuntimeError("stop here: nothing is started")
    monkeypatch.setattr(hostos, "popen", capture)
    r = S.run_script("from build123d import *\nresult = Box(1, 1, 1)\n", python=sys.executable, work_root=tmp_path / "g")
    assert r.kind == "crash", (r.kind, r.reason)                       # the stub's RuntimeError, reported as a setup crash
    argv = seen["argv"]
    assert argv[0] == S.SANDBOX_EXEC and "-p" in argv and argv[argv.index("-p") + 1] == S.PROFILE
    i = argv.index(sys.executable)
    assert argv[i + 1:i + 3] == ["-I", "-B"] and "-X" not in argv, "no Windows-only flag on a Mac"
    assert seen["kw"]["env"]["PATH"] == "/usr/bin:/bin" and "USERPROFILE" not in seen["kw"]["env"]
    assert seen["kw"]["stdin"] == subprocess.DEVNULL

    src = tmp_path / "m.stl"
    src.write_text("solid x\nendsolid x\n")
    seen.clear()
    r = MS.run_mesh_job({"op": "info"}, {"base": src}, work_root=tmp_path / "m", python=sys.executable, needs_kernel=False)
    assert r.kind == "crash" and seen["argv"][0] == S.SANDBOX_EXEC
    assert not (tmp_path / "g").exists() or list((tmp_path / "g").iterdir()) == []


def test_the_mac_refusal_text_and_the_profile_are_what_they_were(monkeypatch):
    """The words a Mac customer reads, and the profile, are pinned byte for byte. MUTATION: reword either."""
    from printerpilot_hub.cad import sandbox as S
    monkeypatch.setattr(S, "_windows", lambda: False)
    monkeypatch.setattr(S.sys, "platform", "linux")
    ok, why = S.available()
    assert ok is False and why == ("Designs the AI writes need the macOS sandbox, which is not available on this machine, so they "
                                   "are not run at all.")
    assert S.PROFILE.startswith("(version 1)\n(deny default)\n") and "(deny file-read* (subpath \"/Users\")" in S.PROFILE
    assert S.PROFILE.count("(allow file-write*") == 1 and '(subpath (param "WORK"))' in S.PROFILE


def test_the_cad_files_that_run_on_a_mac_changed_only_where_windows_needed_it():
    """A source pin on the SHAPE of the change: the Mac branch of run_script is the code that was there. MUTATION: edit the Mac env or
    the profile line in sandbox.py and this and the byte-for-byte test above both notice."""
    src = (HUB / "printerpilot_hub" / "cad" / "sandbox.py").read_text(encoding="utf-8")
    assert 'env = {"PATH": "/usr/bin:/bin", "HOME": work, "TMPDIR": work, "XDG_CACHE_HOME": work,' in src
    assert 'argv = sandboxed_argv(python, work, inner)' in src
    assert "proc = hostos.popen(argv, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)" in src


# ------------------------------------------------------------------------------------------------ the smoke script's own judgements
def _smoke():
    spec = importlib.util.spec_from_file_location("windows_cad_smoke_under_test", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.path[:0] = [str(HUB), str(HUB / "scripts")]
    try:
        spec.loader.exec_module(m)
    finally:
        del sys.path[:2]
    return m


def test_a_process_probe_that_started_nothing_is_never_a_pass():
    """The first Windows run passed 'live-process-count-is-capped' on 0 started of 0. MUTATION: drop the `not started` branch."""
    j = _smoke().judge_process_cap
    assert j({"started": 0, "alive": 0, "attempted": 20}, 8)[0] == "FAIL"
    assert j({"attempted": 20, "errors": []}, 8)[0] == "FAIL"
    kind, name, detail = j({"started": 0, "alive": 0, "attempted": 20, "errors": [{"mode": "devnull", "error": "PermissionError"}]}, 8)
    assert (kind, name) == ("FINDING", "children-cannot-be-started-in-the-box") and "PermissionError" in detail


def test_a_process_probe_passes_only_when_it_really_tried_more_than_the_cap_and_the_cap_held():
    j = _smoke().judge_process_cap
    assert j({"started": 20, "alive": 20, "attempted": 20}, 8)[0] == "FAIL", "no cap at all"
    assert j({"started": 8, "alive": 8, "attempted": 20}, 8)[0] == "PASS"
    assert j({"started": 20, "alive": 8, "attempted": 20}, 8)[0] == "PASS"
    assert j({"started": 3, "alive": 3, "attempted": 20}, 8)[0] == "FINDING", "too few started to show a cap"
    assert j({"started": 5, "alive": 5, "attempted": 5}, 8)[0] == "FINDING", "never tried more than the cap"


def test_the_tree_check_is_not_run_on_a_box_that_cannot_start_a_grandchild():
    jt = _smoke().judge_tree
    assert jt({"error": "the child never reported"})[0] == "FINDING"
    assert jt({"grandchild": 1, "child_alive_before": True, "grandchild_alive_before": True})[0] == "FAIL", "still alive after: a failure"
    assert jt({"grandchild": 1, "child_alive_before": True, "grandchild_alive_before": True,
               "child_alive_after": False, "grandchild_alive_after": False})[0] == "PASS"


def test_the_fake_printer_gives_the_hubs_own_bed_lookup_an_answer_without_orca(tmp_path):
    """The design section's scratch hub had no printer, so every design came back 'unfinished'. MUTATION: delete the printable_area."""
    from printerpilot_hub.cad.service import CadService
    from printerpilot_hub.slicer.profiles import ProfileStore
    m = _smoke()
    m.write_fake_profiles(tmp_path)

    class Slicer:
        def profiles(self):
            return ProfileStore(tmp_path)
    svc = CadService.__new__(CadService)
    svc._slicer = lambda: Slicer()
    bed, why = CadService._default_bed(svc, {"id": "boxy", "name": "Boxy", "family": "moonraker", "brand": "Acme", "model": "Box"})
    assert why is None and (bed.width_mm, bed.depth_mm, bed.height_mm) == (300.0, 300.0, 300.0)


def test_the_design_section_names_the_fake_printer_and_points_the_hub_at_the_fake_profiles():
    src = SCRIPT.read_text(encoding="utf-8")
    assert src.count('"printer": "boxy"') == 3 and "PRINTERPILOT_ORCA_PROFILES" in src and '"host": "127.0.0.1:9"' in src


@needs_repo
def test_the_in_process_cad_modules_run_under_the_packs_python_and_the_list_is_complete():
    """Run 40462772920: ask_generate, ask_variants, cad_builder, shapes_build and options_build failed at COLLECTION because they need
    build123d importable in the interpreter that runs pytest. The workflow's list must be exactly the modules that ask for that, and
    that list must run under the pack's interpreter. MUTATION: add require_inprocess_kernel to a new module (or drop one from the list)."""
    want = sorted(p.stem for p in (HUB / "tests").glob("test_*.py") if p.name != Path(__file__).name and "require_inprocess_kernel(" in p.read_text(encoding="utf-8"))
    text = WORKFLOW.read_text(encoding="utf-8")
    step = re.search(r"id: cad_tests\n(.*?)(?=\n      - name:)", text, re.S).group(1)
    inproc = re.search(r"\$inproc = @\((.*?)\)\n", step, re.S).group(1)
    got = sorted(re.findall(r"tests/(test_\w+)\.py", inproc))
    assert got == want, (got, want)
    rest = step.replace(inproc, "")
    assert not [m for m in want if m in rest], "an in-process module is also run by the runner's own python"
    assert "& $env:PRINTERPILOT_CAD_PYTHON -X utf8 -m pytest" in step and "@inproc" in step and "--target $deps" in step
    assert "$env:PYTHONPATH = $deps" in step and "-r requirements.txt" in step
