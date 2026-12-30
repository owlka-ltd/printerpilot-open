"""REQUIRE_CAD=1 must turn every lost-kernel skip into a failure, in every CAD test module.

The flag exists so a CI that silently lost the kernel cannot report green. A guard that only claims to catch that is
worse than none, so this runs the real CAD test modules in a subprocess with the kernel hidden and the flag set, and
asserts that nothing was skipped and that the kernel-dependent tests failed instead."""
import os
import re
import subprocess
import sys

from cad_helpers import HUB

MODULES = ["tests/test_cad_builder.py", "tests/test_cad_service.py", "tests/test_cad_server.py", "tests/test_cad_worker.py",
           "tests/test_cad_shapes_build.py"]


def run(require: bool, tmp_path):
    # Shadow the real package with one that cannot be imported, so an importorskip("build123d") that crept back into a
    # module really does skip here (the HIDE hook alone only reaches code that asks cad_helpers).
    shadow = tmp_path / "shadow" / "build123d"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("raise ImportError('hidden for the REQUIRE_CAD test')\n")
    env = dict(os.environ, PRINTERPILOT_CAD_HIDE_KERNEL="1", PYTHONPATH=str(tmp_path / "shadow"))
    env.pop("REQUIRE_CAD", None)
    env.pop("PRINTERPILOT_CAD_PYTHON", None)
    if require:
        env["REQUIRE_CAD"] = "1"
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", *MODULES],
                          cwd=HUB, env=env, capture_output=True, text=True, timeout=300)


def test_with_the_flag_and_no_kernel_nothing_is_skipped_and_the_run_fails(tmp_path):
    """MUTATION: put an importorskip back in any CAD module, or drop the flag check in cad_helpers."""
    p = run(True, tmp_path)
    out = p.stdout + p.stderr
    assert p.returncode != 0, out[-1500:]
    assert not re.search(r"\b\d+ skipped\b", out) and "SKIPPED" not in out, out[-2500:]
    assert "REQUIRE_CAD=1" in out


def test_without_the_flag_the_same_run_skips_instead_of_failing(tmp_path):
    """The control: proves the hidden kernel really does make the modules skip, so the test above is not vacuous."""
    p = run(False, tmp_path)
    out = p.stdout + p.stderr
    assert re.search(r"\b\d+ skipped\b", out), out[-2500:]
