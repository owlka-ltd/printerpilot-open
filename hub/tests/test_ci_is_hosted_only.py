"""A pull request runs its author's code, so CI may only use GitHub's own machines, with no secrets and a read-only token.
THREAT MODEL: an accidental edit to a workflow. Repository settings (who may run workflows) are the other half."""
import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
HOSTED = re.compile(r"(macos|ubuntu|windows)-(\d+(\.\d+)?|latest)")


def problems(text: str) -> list[str]:
    code = "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in text.splitlines())
    bad = [f"runs-on: {r.strip()}" for r in re.findall(r"runs-on:(.*)", code) if not HOSTED.fullmatch(r.strip())]
    bad += [w for w in ("self-hosted", "pull_request_target", "workflow_run", "secrets.", ": write", "write-all") if w in code]
    if "permissions:" not in code:
        bad.append("no permissions block")
    bad += [f"unpinned action {u}" for u in re.findall(r"uses:\s*(\S+)", code) if not re.search(r"@[0-9a-f]{40}$", u)]
    return bad


def test_every_workflow_is_hosted_read_only_and_pinned():
    files = sorted(WORKFLOWS.glob("*.y*ml"))
    assert files, "no workflow found"
    assert {f.name: problems(f.read_text()) for f in files} == {f.name: [] for f in files}


@pytest.mark.parametrize("old,new", [
    ("runs-on: macos-15", "runs-on: self-hosted"), ("runs-on: macos-15", "runs-on: [self-hosted, macOS]"),
    ("runs-on: macos-15", "runs-on: my-mac-mini"), ("runs-on: macos-15", "runs-on:\n      group: ours"),
    ("  pull_request:", "  pull_request_target:"), ("contents: read", "contents: write"),
    ("@3d3c42e5aac5ba805825da76410c181273ba90b1", "@v7")])
def test_the_check_notices_each_way_of_breaking_it(old, new):
    text = (WORKFLOWS / "ci.yml").read_text()
    assert old in text and problems(text.replace(old, new, 1))
