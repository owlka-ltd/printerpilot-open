"""The bundled schema must actually REACH a customer's hub, not merely exist in a developer's source tree.

How the hub is deployed, found by looking: there is NO wheel, sdist, PyInstaller spec or setup file. The hub is a source
tree run in place (`python -m printerpilot_hub run`, see hub/launchd/*.plist), so a data file travels exactly when git
carries it. `intent_map.json`, `catalogue.json` and `safety_profiles.json` are loaded the same way, by `Path(__file__)`.
These tests pin the only two ways the bundled schema can fail to arrive:

* git does not carry it (never added, or a .gitignore rule swallows it), and
* the code finds it only because of the directory the test happens to run from.

If a packaging step is ever added, `test_if_a_packaging_config_appears_it_must_name_the_schema_data` fails until that
config says it ships `slicer/data/*.json`, because tests that run from the source tree cannot see that omission.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from printerpilot_hub.slicer import service as svc

HUB = Path(svc.__file__).resolve().parents[2]            # .../hub
FACTS = Path(svc.__file__).with_name("data") / "orca-schema-v2.5.1.facts.json"
FACTS_242 = Path(svc.__file__).with_name("data") / "orca-schema-v2.4.2.facts.json"     # the 2.4.2 way back


def _git(*args):
    return subprocess.run(["git", "-C", str(HUB), *args], capture_output=True, text=True)


def _in_git():
    return _git("rev-parse", "--is-inside-work-tree").stdout.strip() == "true"


def test_git_carries_the_bundled_schema():
    if not _in_git():
        pytest.skip("not a git checkout")
    for f in (FACTS, FACTS_242):
        r = _git("ls-files", "--error-unmatch", str(f))
        assert r.returncode == 0, "the bundled schema is not tracked by git, so a fresh checkout has no schema: " + r.stderr


def test_no_ignore_rule_swallows_the_bundled_schema():
    if not _in_git():
        pytest.skip("not a git checkout")
    for f in (FACTS, FACTS_242):
        r = _git("check-ignore", "--no-index", "-v", str(f))
        assert r.returncode == 1, "a .gitignore rule matches the bundled schema: " + r.stdout


def test_the_bundled_schema_is_found_from_any_working_directory(tmp_path):
    code = ("from printerpilot_hub.slicer.service import bundled_schema_path; from printerpilot_hub.slicer.schema import load_schema;"
            "p = bundled_schema_path(); print(p.name if p else None, len(load_schema(p).keys) if p else 0)")
    r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True,
                       env={"PYTHONPATH": str(HUB), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
                            # Windows cannot even start its networking without SYSTEMROOT; the Mac has no such variable
                            **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if "SYSTEMROOT" in os.environ else {})})
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["orca-schema-v2.5.1.facts.json", "1000"]


def test_if_a_packaging_config_appears_it_must_name_the_schema_data():
    configs = [p for p in [HUB / n for n in ("pyproject.toml", "setup.py", "setup.cfg", "MANIFEST.in")] + 
               [HUB.parent / n for n in ("pyproject.toml", "setup.py", "setup.cfg", "MANIFEST.in")] if p.is_file()]
    for c in configs:
        t = c.read_text(encoding="utf-8")
        assert "slicer/data" in t or "orca-schema" in t, (
            f"{c} defines a package but does not ship slicer/data/*.json; every customer would get a 404 and "
            "the source-tree tests would still pass")
