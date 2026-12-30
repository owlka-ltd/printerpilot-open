"""Slice W8: the Windows CI `recordings` job has one named step per section of ``scripts/windows_recordings_smoke.py``, each counted in the
verdict, behind a `which` choice that keeps a recordings run from also paying for the desktop and hub jobs; and the script itself works
(it is run here, end to end, on the Mac's own AVFoundation, so a typo in it cannot waste one of the few Windows runs).

MUTATION: delete a ``w8_*`` step, drop it from the Verdict loop, rename a section in the script only, remove `recordings` from the `which`
choice, let the desktop job run on a recordings dispatch, or make the script report PASS for something it did not check.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from printerpilot_hub import video

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-windows.yml"
SCRIPT = ROOT / "hub" / "scripts" / "windows_recordings_smoke.py"

needs_repo = pytest.mark.skipif(not WORKFLOW.is_file(), reason="needs the repository's .github folder (a copy of hub/ alone has none)")

SECTIONS = ["codecs", "compact", "readback", "failures"]


@needs_repo
def test_every_section_has_a_step_that_runs_it_and_is_counted_in_the_verdict():
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text[text.index("\n  recordings:\n"):]
    verdict = job[job.index("name: Verdict"):]
    evidence = job[job.index("recordings-windows-evidence"):job.index("name: Verdict")]
    for sec in SECTIONS:
        step = re.search(rf"id: w8_{sec}\n(.*?)(?=\n      - name:)", job, re.S)
        assert step, f"no step w8_{sec}"
        body = step.group(1)
        assert f"windows_recordings_smoke.py {sec} --out" in body and "continue-on-error: true" in body and "exit $LASTEXITCODE" in body
        gate = next(l for l in verdict.splitlines() if l.strip().startswith("foreach ($o in"))
        assert f"steps.w8_{sec}.outcome" in gate, f"w8_{sec} does not decide the verdict"
        assert f"w8-{sec}" in evidence, "its evidence is kept"
    gate = next(l for l in verdict.splitlines() if l.strip().startswith("foreach ($o in"))
    assert "steps.w8_tests.outcome" in gate and "steps.install.outcome" in gate
    tests = re.search(r"id: w8_tests\n(.*?)(?=\n      - name:)", job, re.S).group(1)
    for f in ("tests/test_video_mf.py", "tests/test_video_mf_marshalling.py", "tests/test_windows_recordings_real.py", "tests/test_compaction.py"):
        assert f in tests, f


@needs_repo
def test_a_missing_encoder_is_a_finding_that_the_verdict_says_out_loud_not_a_silent_green():
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text[text.index("\n  recordings:\n"):]
    assert "NOTHING-WAS-PROVEN" in job and "GITHUB_STEP_SUMMARY" in job
    assert "NOTHING-WAS-PROVEN" in SCRIPT.read_text(encoding="utf-8")


def test_the_script_has_exactly_these_sections():
    text = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"^SECTIONS = \{(.*?)\}$", text, re.M)
    assert m
    assert re.findall(r'"(\w+)":', m.group(1)) == SECTIONS


@needs_repo
def test_which_chooses_the_jobs_and_a_recordings_run_skips_the_other_two():
    text = WORKFLOW.read_text(encoding="utf-8")
    on = text[text.index("\non:\n"):text.index("\npermissions:")]
    assert "workflow_dispatch:" in on and not re.search(r"^\s+(push|pull_request|schedule):", on, re.M)
    opts = re.search(r"options: \[([^\]]*)\]", on)
    assert opts and {"default", "recordings", "all"} <= {o.strip() for o in opts.group(1).split(",")} and "default: default" in on
    jobs = text[text.index("\njobs:\n"):]
    # One vocabulary for every Windows slice: the desktop and hub jobs run on default, all, or no `which` at all.
    default = "inputs.which == 'default' || inputs.which == 'all' || inputs.which == ''"
    assert f"\n  windows:\n    if: ${{{{ {default} }}}}" in jobs
    assert f"\n  hub:\n    if: ${{{{ {default} }}}}" in jobs
    assert re.search(r"\n  recordings:\n    if: \$\{\{ inputs.which == 'recordings' \|\| inputs.which == 'all' \}\}", jobs)


def run_script(section: str, out: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("PRINTERPILOT_"):
            del env[k]                                   # the script points every hub folder at its own scratch place itself
    return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), section, "--out", str(out)], capture_output=True, text=True, timeout=420,
                          env=env, cwd=str(out))


@pytest.mark.skipif(video.unavailable() is not None, reason=f"no video encoder here: {video.unavailable()}")
def test_the_smoke_script_runs_end_to_end_with_every_check_passing(tmp_path):
    """Run on the Mac's own AVFoundation: the same script, the same real Compactor and child process, the same forced failures."""
    r = run_script("all", tmp_path)
    lines = r.stdout.splitlines()
    assert r.returncode == 0, "\n".join(l for l in lines if l.startswith("FAIL")) + r.stderr[-2000:]
    assert not [l for l in lines if l.startswith("FAIL")]
    passes = [l for l in lines if l.startswith("PASS")]
    assert len(passes) >= 60, f"only {len(passes)} checks passed"
    for needle in ("compacted", "originals-deleted-only-after-the-proof", "every-frame-matches-its-source-within-tolerance",
                   "picture-is-upright-and-not-mirrored", "encoder-refuses-every-original-kept-byte-for-byte",
                   "frames-out-of-order-is-a-failure", "file-is-not-a-video-no-video-left-behind", "pictures-unreadable-is-a-failure"):
        assert any(needle in l for l in passes), needle
    for sec in SECTIONS:
        assert (tmp_path / f"verdict-{sec}.txt").is_file()


def test_the_smoke_script_touches_nothing_outside_its_out_folder(tmp_path):
    """Its scratch folders are under --out, whatever the environment says; run with the encoder-less sections only (cheap)."""
    r = run_script("codecs", tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "verdict-codecs.txt").is_file()
    src = SCRIPT.read_text(encoding="utf-8")
    assert "PRINTERPILOT_DATA_DIR" in src and "PRINTERPILOT_CLAUDE_DIR" in src and "PRINTERPILOT_FOLDER_DIR" in src
