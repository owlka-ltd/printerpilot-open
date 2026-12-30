"""Every pin in hub/requirements.txt is the version installed in the environment this suite runs in.

Why: installer/build_app.sh ships exactly what requirements.txt pins. Previously, it pinned Pillow 11.1.0 while every test and the
user's hub ran 12.2.0, so a customer's hub would have run a combination nothing had ever tested. When the suite runs in an
environment installed from requirements.txt (CI does), this passes. When the environment has drifted, it fails and names the
package, so the pin is raised (or the environment repaired) on purpose.
"""
from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

REQS = Path(__file__).resolve().parents[1] / "requirements.txt"
LINE = re.compile(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s;]+)\s*(?:;\s*(.+))?$")


def _applies(marker: str | None) -> bool:
    """A requirement with an environment marker (for example `; sys_platform == "win32"`) is checked only where it applies."""
    if not marker:
        return True
    try:
        from packaging.markers import Marker
    except ImportError:
        from pip._vendor.packaging.markers import Marker
    return Marker(marker).evaluate()


def _pins() -> list[tuple[str, str, str | None]]:
    out = []
    for raw in REQS.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = LINE.match(line)
        assert m, f"requirements.txt line is not an exact pin (name==version): {raw!r}"
        out.append((m.group(1), m.group(2), m.group(3)))
    return out


def test_every_pin_is_the_version_this_suite_runs_with():
    wrong = []
    for name, pin, marker in _pins():
        if not _applies(marker):
            continue
        try:
            have = version(name)
        except PackageNotFoundError:
            wrong.append(f"{name}=={pin} is pinned but not installed here")
            continue
        if have != pin:
            wrong.append(f"{name} is pinned to {pin} but the suite runs {have}: the installer would ship an untested version")
    assert not wrong, "\n".join(wrong)
