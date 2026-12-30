"""OPT-IN. These scenarios start a real ``claude`` and spend the user's subscription, so they never run in the normal suite: every
item here is skipped unless ``PP_E2E=1``. Run them with ``hub/tests/e2e/run.sh`` (see harness.py)."""
import os
import shutil

import pytest

from harness import E2EService, OwlkaLikeAskStore, install_guards

ENABLED = os.environ.get("PP_E2E") == "1"


def pytest_collection_modifyitems(config, items):
    if ENABLED:
        return
    skip = pytest.mark.skip(reason="e2e: real claude, spends subscription; opt in with PP_E2E=1 (tests/e2e/run.sh)")
    here = os.path.dirname(os.path.abspath(__file__))
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(skip)


@pytest.fixture
def ask_store(tmp_path):
    install_guards()
    s = OwlkaLikeAskStore(tmp_path)
    yield s
    s.close()


@pytest.fixture
def product(tmp_path, ask_store):
    if shutil.which("claude") is None and not os.path.exists(os.path.expanduser("~/.local/bin/claude")):
        pytest.fail("PP_E2E=1 but no claude CLI on this Mac")
    svc = E2EService(tmp_path / "product", ask_store)
    yield svc
