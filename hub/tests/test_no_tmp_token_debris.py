"""A finished test session leaves no fixture tokens behind in /tmp.

The plaintext secret scan reads /private/tmp and flags every tokens.json /
signing.key a test wrote under tmp_path. Pytest keeps those, so conftest.py
removes the session's basetemp. This test runs a probe session in a
subprocess and checks the directory is gone (and kept on request).
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROBE = "tests/test_no_tmp_token_debris.py::test_probe_writes_a_token"


def test_probe_writes_a_token(tmp_path):
    """Only meaningful inside the subprocess below; a no-op otherwise."""
    if not os.environ.get("DEBRIS_PROBE"):
        return
    d = tmp_path / "probe-config"
    d.mkdir(parents=True)
    (d / "tokens.json").write_text("{}")


def _run(basetemp: Path, **env) -> None:
    e = {**os.environ, "DEBRIS_PROBE": "1", **env}
    e.pop("PYTEST_KEEP_BASETEMP", None) if "PYTEST_KEEP_BASETEMP" not in env else None
    r = subprocess.run([sys.executable, "-m", "pytest", PROBE, "-q",
                        f"--basetemp={basetemp}", "-p", "no:cacheprovider"],
                       cwd=ROOT, env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_session_removes_its_basetemp(tmp_path):
    base = tmp_path / "pt-probe"
    _run(base)
    assert not base.exists(), list(base.rglob("*"))


def test_keep_switch_keeps_it(tmp_path):
    base = tmp_path / "pt-probe-keep"
    _run(base, PYTEST_KEEP_BASETEMP="1")
    assert list(base.rglob("tokens.json"))
