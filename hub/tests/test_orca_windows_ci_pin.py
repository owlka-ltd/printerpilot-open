"""Slice W3: the Windows CI job slices with ONE pinned OrcaSlicer build, checked by SHA-256. These tests keep the pin honest on a
Mac, where the job cannot run: the pin names a real-looking release asset, the workflow reads the hash from the committed file
(never a copy of it that could drift), refuses a different file, and stays dispatch-only."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PIN = ROOT / "hub" / "orca_windows_pin.json"
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-windows.yml"

pytestmark = pytest.mark.skipif(not WORKFLOW.is_file(), reason="needs the repository's .github folder (a copy of hub/ alone has none)")


def pin() -> dict:
    return json.loads(PIN.read_text(encoding="utf-8"))


def test_the_pin_names_the_official_2_5_1_windows_portable_asset():
    p = pin()
    assert p["version"] == "2.5.1"
    assert re.fullmatch(r"[0-9a-f]{64}", p["sha256"])
    assert p["url"] == f"https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v{p['version']}/{p['asset']}"
    assert p["asset"] == "OrcaSlicer_Windows_V2.5.1_x64_portable.zip" and p["exe_inside_zip"] == "orca-slicer.exe"
    assert isinstance(p["size_bytes"], int) and p["size_bytes"] > 100_000_000


def test_the_workflow_checks_the_hash_in_the_committed_pin_and_stops_on_a_difference():
    """MUTATION: compare against a literal in the YAML (it drifts from the file), drop the comparison, or let a mismatch go on."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert pin()["sha256"] not in text, "the hash must live in hub/orca_windows_pin.json only"
    assert "Get-Content -Raw orca_windows_pin.json" in text and "Get-FileHash -Algorithm SHA256" in text
    block = text[text.index("id: orca_dl"):text.index("id: orca_info")]
    assert re.search(r"if \(\$got -ne \$pin\.sha256\.ToLower\(\)\)[^}]*exit 1", block, re.S)
    assert block.index("Get-FileHash") < block.index("Expand-Archive"), "the file is checked BEFORE it is unpacked"


def test_the_orca_steps_are_separate_named_steps_and_all_count_in_the_verdict():
    text = WORKFLOW.read_text(encoding="utf-8")
    for step_id in ("orca_dl", "orca_info", "orca_tests", "orca_slice", "orca_gpu"):
        assert f"id: {step_id}" in text
    verdict = text[text.index("name: Verdict", text.index("hub-windows-evidence")):]
    for step_id in ("orca_dl", "orca_info", "orca_tests", "orca_slice"):
        assert f"steps.{step_id}.outcome" in verdict
    assert "GPU / OpenGL finding" in text


def test_the_workflow_is_still_dispatch_only():
    text = WORKFLOW.read_text(encoding="utf-8")
    on = text[text.index("\non:\n"):text.index("\npermissions:")]
    assert "workflow_dispatch:" in on and not re.search(r"^\s+(push|pull_request|schedule):", on, re.M)
