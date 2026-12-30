"""Where the big test fixtures live, and why it is not ``/tmp``.

A TEST QUIETLY STOPPED TESTING ANYTHING. `test_adapt_source.py` pinned that a real MakerWorld 3MF
reads as measured -- 89 objects, a Sovol SV08 MAX, 0.4 nozzle, a 500 x 500 bed. It found the file at
``/tmp/elfhp/L35.3mf``. A disk sweep that night reclaimed 115 GB from ``/tmp``, the sample went with
it, and the test began skipping. It reports a reason, so nothing was red and nobody noticed; the
file is not recoverable from anywhere on this machine.

A fixture under ``/tmp`` is a fixture with an expiry date nobody set. macOS prunes it, a reboot
clears it, and any cleanup takes it. The test that depends on it does not fail -- it SKIPS, which
is worse, because a skip reads as "not applicable here" rather than "this coverage is gone".

So fixtures too large or too licence-encumbered to commit live under
``~/.local/share/printerpilot/test-fixtures/`` instead: outside the repo, outside ``/tmp``, and on
the never-delete list in every agent's instructions. The env var still wins, for CI.
"""
from __future__ import annotations

import os
from pathlib import Path

FIXTURES = Path(os.environ.get("PRINTERPILOT_TEST_FIXTURES",
                               Path.home() / ".local/share/printerpilot/test-fixtures"))


def fixture(name: str, env: str | None = None) -> Path:
    """The path to a large fixture. `env` is an older per-file override, honoured first."""
    if env and os.environ.get(env):
        return Path(os.environ[env])
    return FIXTURES / name


def missing_reason(path: Path, what: str) -> str:
    """A skip reason that says how to put the fixture back, rather than only that it is absent."""
    return (f"{what} is not on this machine ({path}). Put it there to restore this coverage; "
            f"it lives outside the repo because it is too large or licence-encumbered to commit, "
            f"and outside /tmp because a sweep removed the last one.")
