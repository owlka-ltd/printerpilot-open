"""Slice W4: the Windows CI job has one named step per section of ``scripts/windows_lan_smoke.py``, each counted in the verdict, and
the script's own refusal to probe a developer's real network from a Mac works.

The Windows run is rationed (one or two for the whole slice), so a step that was written but never wired into the verdict, or a section
renamed in one place and not the other, would waste it. MUTATION: delete a ``w4_*`` step, drop it from the Verdict loop, rename a
section in the script only, or let ``lan`` run on a Mac.
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-windows.yml"
SCRIPT = ROOT / "hub" / "scripts" / "windows_lan_smoke.py"

pytestmark = pytest.mark.skipif(not WORKFLOW.is_file(), reason="needs the repository's .github folder (a copy of hub/ alone has none)")

SECTIONS = ["lan", "firewall", "awake", "recycle", "places", "hub"]


def test_every_section_has_a_step_that_runs_it_and_is_counted_in_the_verdict():
    text = WORKFLOW.read_text(encoding="utf-8")
    verdict = text[text.index("name: Verdict", text.index("hub-windows-evidence")):]
    for sec in SECTIONS:
        step = re.search(rf"id: w4_{sec}\n(.*?)(?=\n      - name:)", text, re.S)
        assert step, f"no step w4_{sec}"
        body = step.group(1)
        assert f"windows_lan_smoke.py {sec} --out" in body and "continue-on-error: true" in body and "exit $LASTEXITCODE" in body
        assert f"steps.w4_{sec}.outcome" in verdict, f"w4_{sec} is not in the verdict"
        assert f"w4-{sec}" in text[text.index("hub-windows-evidence"):text.index("name: Verdict", text.index("hub-windows-evidence"))], "its evidence is kept"


def test_the_script_has_exactly_these_sections():
    text = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"^SECTIONS = \{(.*?)\}$", text, re.M)
    assert m
    assert re.findall(r'"(\w+)":', m.group(1)) == SECTIONS


def test_the_workflow_is_still_dispatch_only():
    text = WORKFLOW.read_text(encoding="utf-8")
    on = text[text.index("\non:\n"):text.index("\npermissions:")]
    assert "workflow_dispatch:" in on and not re.search(r"^\s+(push|pull_request|schedule):", on, re.M)


# Run the script with every way of reaching the network or starting a program REPLACED by a stub that raises, so that if the guard ever
# regresses the test itself cannot announce, broadcast, sweep or start a hub on a developer's real network.
WRAPPER = r"""
import runpy, socket, subprocess, sys
class NoNetwork(OSError):
    pass
def boom(*a, **k):
    raise NoNetwork("NoNetwork: the test stubbed the network and process start")
class StubSocket(socket.socket):
    def __init__(self, *a, **k):
        raise NoNetwork("NoNetwork: socket stubbed")
socket.socket = StubSocket
socket.create_connection = boom
socket.getaddrinfo = boom
subprocess.Popen = boom
subprocess.run = boom
sys.path[:0] = [sys.argv[1], sys.argv[2]]
script, section, out = sys.argv[3:6]
sys.argv = [script, section, "--out", out]
runpy.run_path(script, run_name="__main__")
"""


def run_guarded(script: Path, section: str, out: Path):
    return subprocess.run([sys.executable, "-X", "utf8", "-c", WRAPPER, str(ROOT / "hub"), str(ROOT / "hub" / "scripts"),
                           str(script), section, str(out)], capture_output=True, text=True, timeout=60, cwd=str(ROOT / "hub"))


@pytest.mark.skipif(sys.platform == "win32", reason="the refusal is for machines that are not Windows")
@pytest.mark.parametrize("section", ["lan", "hub"])
def test_the_network_sections_refuse_to_probe_a_developers_real_lan(tmp_path, section):
    """The script runs with sockets and process start stubbed to raise, so a regression cannot reach the network."""
    out = run_guarded(SCRIPT, section, tmp_path)
    assert out.returncode == 0 and "skipped" in out.stdout and "real LAN" in out.stdout, out.stdout + out.stderr
    assert "PASS" not in out.stdout and "adapter" not in out.stdout and "token" not in out.stdout, "nothing was probed or started"
    assert "NoNetwork" not in out.stdout + out.stderr, "the guard stopped it before any network or process call was even attempted"


@pytest.mark.skipif(sys.platform == "win32", reason="the refusal is for machines that are not Windows")
@pytest.mark.parametrize("section", ["lan", "hub"])
def test_the_guard_test_bites_on_a_copy_with_the_guard_removed_and_no_traffic(tmp_path, section):
    """MUTATION, done on a COPY in a tmp folder (never the real script): remove the guard. Sockets and process start are stubbed, so no
    packet leaves; the stub is hit and the assertions of the test above fail."""
    text = SCRIPT.read_text(encoding="utf-8")
    guard = 'if name in ("lan", "hub") and not WINDOWS and not a.allow_lan_probes:'
    assert text.count(guard) == 1
    copy = tmp_path / "copy" / "windows_lan_smoke.py"
    copy.parent.mkdir()
    copy.write_text(text.replace(guard, "if False:"), encoding="utf-8")
    out = run_guarded(copy, section, tmp_path / "out")
    assert "skipped" not in out.stdout, "the section ran: the guard is what stopped it"
    assert "NoNetwork" in out.stdout + out.stderr, "and it reached for the network (stubbed), which the real test would have flagged"


@pytest.mark.skipif(sys.platform == "win32", reason="the sections skip themselves on Windows' absence")
def test_the_windows_only_sections_say_so_and_pass_on_a_mac(tmp_path):
    for sec in ("firewall", "awake", "recycle", "places"):
        out = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), sec, "--out", str(tmp_path)], capture_output=True, text=True,
                             timeout=60, cwd=str(ROOT / "hub"))
        assert out.returncode == 0 and "not Windows" in out.stdout, out.stdout + out.stderr
