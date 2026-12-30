import json
import contextlib
import os
import shutil
import sys
from pathlib import Path

import pytest

import live_data_guard

live_data_guard.install()  # at import: unconditional, before any test or collection-time code can write

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def safety_patch():
    """A MonkeyPatch of its own for everything below that keeps a test away from this machine's real files and accounts.
    Never the test's ``monkeypatch``: that is ONE object per test, so a test calling ``monkeypatch.undo()`` to take back
    its own stub also took back the isolation, and saved a fake download into the real PrinterPilot folder."""
    with pytest.MonkeyPatch.context() as mp:
        yield mp


@pytest.fixture(autouse=True)
def no_live_data_writes():
    """Fail any test the guard had to stop -- even one whose code under test swallowed the exception."""
    live_data_guard.violations.clear()
    yield
    if live_data_guard.violations:
        msgs = list(live_data_guard.violations)
        live_data_guard.violations.clear()
        pytest.fail(msgs[0] + (f" (+{len(msgs) - 1} more)" if len(msgs) > 1 else ""), pytrace=False)


@pytest.fixture(autouse=True)
def camera_backoff_is_forgotten():
    """The hub remembers a camera that failed (camera_backoff.py); one test's dead camera must not answer the next test's ask."""
    from printerpilot_hub import camera_backoff, server
    server._CAMERA_BACKOFF = camera_backoff.CameraBackoff()
    yield


@pytest.fixture(autouse=True)
def process_priority_is_restored():
    """On Windows ``hostos.lower_own_priority`` really lowers the priority class of THE PROCESS IT RUNS IN, and the preview
    children's ``_main`` call it. A test that ran one in-process would leave pytest itself below normal, and every child the
    suite then starts would inherit that. Put the class back after each test."""
    if sys.platform != "win32":
        yield
        return
    import ctypes
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    before = k.GetPriorityClass(k.GetCurrentProcess())
    yield
    if k.GetPriorityClass(k.GetCurrentProcess()) != before:
        k.SetPriorityClass(k.GetCurrentProcess(), before)


def _only_the_tests_own_gate():
    """The gate candidates a test may see: only the one it named in PRINTERPILOT_GATE_BIN, never the bundle's or the
    data folder's real one."""
    import os
    from pathlib import Path
    v = os.environ.get("PRINTERPILOT_GATE_BIN")
    return [Path(v)] if v else []


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, safety_patch):
    """Every test gets its own data/config/claude dirs: nothing here can touch the real kill switch,
    audit log, recordings or Keychain config.

    AND NOTHING MAY REACH THE MACHINE'S OWN CLAUDE. The AI auto-setup probes for a signed-in Claude Code
    and configures it when it finds one, which on a developer's Mac it does -- so three route tests that
    assert "no providers are configured" failed because the suite had quietly configured one underneath
    them. That is a test depending on who is logged in to the machine running it, which is no test at
    all. Switched off for every test; the tests that exercise auto-setup turn it back on for themselves.
    """
    for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"),
                      ("PRINTERPILOT_CLAUDE_DIR", "claude")):
        d = tmp_path / name
        d.mkdir()
        safety_patch.setenv(var, str(d))
    # THE WAY BACK TO ORCASLICER 2.4.2 (slicer/orca_choice.py). `PRINTERPILOT_TEST_ORCA=2.4.2 pytest ...` sets the way-back
    # flag in every test's own config dir, so the real-slicer tests can be run against 2.4.2 as well as 2.5.1.
    if os.environ.get("PRINTERPILOT_TEST_ORCA") == "2.4.2":
        (tmp_path / "config" / "orca_use_2_4_2").write_text("")
    # The customer's PrinterPilot folder is a real folder in their Documents. No test may create files there.
    safety_patch.setenv("PRINTERPILOT_FOLDER_DIR", str(tmp_path / "PrinterPilot"))
    # AND NO TEST MAY REACH THE MACHINE'S OWN TRASH. `folder.delete` moves a file to `~/.Trash` rather than
    # unlinking it, so without this a delete test would quietly fill the developer's Trash with fixtures -- and a
    # name already in there would change which candidate name the move picks, making the assertion depend on who
    # had deleted what. Same reasoning as the data dirs above.
    safety_patch.setenv("PRINTERPILOT_TRASH_DIR", str(tmp_path / "Trash"))
    safety_patch.setenv("PRINTERPILOT_NO_AI_AUTOSETUP", "1")
    # The relay-identity role is process state; no test inherits another's, and the owner flag never leaks in.
    from printerpilot_hub import relay_identity as _ri
    safety_patch.setattr(_ri, "_scratch", None)
    safety_patch.delenv("PRINTERPILOT_RELAY_OWNER", raising=False)
    from printerpilot_hub.cad import kernel_pack
    kernel_pack.forget_cache()
    # No test reaches Bambu's HMS endpoint; the ones about it inject their own fetcher.
    safety_patch.setenv("PRINTERPILOT_NO_HMS_LOOKUP", "1")
    # AND NOT WHICHEVER SIGN-IN THE DEVELOPER'S SHELL IS USING. `CLAUDE_CONFIG_DIR` chooses which
    # Claude Code sign-in the provider inherits, and a shell that exports it (an agent session does)
    # leaked straight into the fake environment -- so "the default config dir" meant one thing in the
    # suite and another on a customer's Mac. Removed, so the default means the default everywhere.
    safety_patch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    # NOR THE MACHINE'S OWN SAFETY-CHECK BINARY. Whether the full-power chat runs depends on finding Owlka's gate
    # (`chat_gate.find_binary`), so an installed one on the developer's Mac would change what a test exercises. Tests
    # that want a gate point `PRINTERPILOT_GATE_BIN` at their own; the readiness cache is cleared like the probe's.
    safety_patch.delenv("PRINTERPILOT_GATE_BIN", raising=False)
    from printerpilot_hub import chat_gate
    safety_patch.setattr(chat_gate, "candidates", _only_the_tests_own_gate)
    chat_gate.clear_cache()
    # The probe caches its answer in a module global, which outlives a test. Cleared here so one test's
    # answer can never be served to the next -- the leak that made this fixture necessary in the first
    # place was exactly that shape.
    from printerpilot_hub.llm import autodetect
    autodetect._reset_cache()
    # SAME SHAPE, SECOND PLACE. Which Claude Code sign-in discovery settled on, and whether the last
    # sweep came back empty, are module globals too -- and the second of those made a call-count
    # assertion pass on a previous test's leaked state while failing on its own. Cleared for the same
    # reason and in the same breath.
    from printerpilot_hub.llm.providers import claude_cli
    claude_cli._reset_discovery()
    return tmp_path


@pytest.fixture(autouse=True)
def fake_keychain(safety_patch):
    """NO TEST MAY TOUCH THE REAL KEYCHAIN, and the hub's relay private keys now live in it.

    A Keychain item is only readable from a GUI login session, so a test that reached for a real one would
    pass on the Mac's own desktop and fail over SSH and on a build machine -- which is a test that measures
    who is logged in, not the code. `relay_identity._default_store` is the single place the real store is
    constructed, so patching it per test gives every test its own empty in-memory Keychain, with no leakage
    from one test to the next. Tests that want the store itself take this fixture by name.
    """
    from printerpilot_hub import relay_identity
    from printerpilot_hub.credentials import MemoryStore
    store = MemoryStore()
    safety_patch.setattr(relay_identity, "_default_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def file_browser_sees_only_the_places_a_test_gives_it(safety_patch):
    """On Windows a ``FileBrowser`` asks Windows for its drives, OneDrive, Dropbox and real Desktop/Downloads/Documents (slice W4).
    A test that builds a browser over a fake home must not find the developer's, or the CI runner's, real ones. So the browser
    answers "no Windows places" unless the test hands it a stand-in PC (``FileBrowser(windows=WindowsPlaces(...))``). The real
    calls are exercised by ``test_windows_lan_real.py``, which asks for them by name. Does nothing on a Mac."""
    from printerpilot_hub import filebrowse, winshell

    def only_injected(self):
        return self._win if isinstance(self._win, winshell.WindowsPlaces) else None
    safety_patch.setattr(filebrowse.FileBrowser, "_windows", only_injected)


@pytest.fixture
def fixture():
    def load(name: str):
        return json.loads((FIXTURES / name).read_text())
    return load


FAKE_GATE = """#!/bin/sh
# A stand-in for Owlka's gate binary (hub/gate): answers the self-test, and passes or denies every step.
case "$1" in
  self-test)
    if [ -n "$FAKE_GATE_BROKEN" ]; then echo '{"ok": false, "judge_ok": true, "reviewer_cli": null}'; exit 1; fi
    echo '{"ok": true, "judge_ok": true, "reviewer_cli": "/fake/claude", "owlka_rev": "test"}';;
  hook)
    cat > /dev/null
    if [ -n "$FAKE_GATE_DENY" ]; then
      echo '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "no"}}'
    fi;;
esac
"""


@pytest.fixture
def fake_gate(tmp_path, monkeypatch):
    """A working stand-in gate, named through PRINTERPILOT_GATE_BIN. -> its path."""
    if sys.platform == "win32":
        pytest.skip("the stand-in gate is a /bin/sh script; Windows cannot start a file by its #! line "
                    "(the real gate is built as printerpilot-gate.exe in slice W6)")
    p = tmp_path / "fake-gate"
    p.write_text(FAKE_GATE)
    p.chmod(0o755)
    monkeypatch.setenv("PRINTERPILOT_GATE_BIN", str(p))
    from printerpilot_hub import chat_gate
    chat_gate.clear_cache()
    return p


def pytest_runtest_logreport(report):
    """NAME A FAILURE THE MOMENT IT HAPPENS. pytest otherwise prints only an `F` and keeps the name until the summary, so a run
    that is killed or hangs part-way -- as two full runs did that day, 57% in with three `F`s and no names -- tells you
    nothing. The first line of the error comes with it; the full traceback still appears in the summary.
    `faulthandler_timeout` in pytest.ini does the same for a test that hangs."""
    if not report.failed:
        return
    first = next((ln for ln in str(report.longrepr).splitlines() if ln.startswith("E ")), "").strip()
    sys.stderr.write(f"\nFAILED NOW: {report.nodeid} ({report.when}){' -- ' + first[:200] if first else ''}\n")
    sys.stderr.flush()


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    """Remove this session's basetemp so fixture tokens (tokens.json, ...) do not linger in /tmp.

    Pytest keeps the last 3 default basetemps, and a given ``--basetemp`` forever; its retention ini options do not remove a
    passing run's directories. The plaintext secret scan flagged those fixture files as credential files.
    ``PYTEST_KEEP_BASETEMP=1`` keeps it, for inspecting a failure."""
    if os.environ.get("PYTEST_KEEP_BASETEMP"):
        return
    base = getattr(getattr(session.config, "_tmp_path_factory", None), "_basetemp", None)
    if base is not None:
        # ignore_errors does not cover a folder that goes while it is being opened (another run tidying at the same moment)
        with contextlib.suppress(OSError):
            shutil.rmtree(base, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_real_owlka_model(tmp_path_factory, safety_patch):
    """A chat tab starts on Owlka's model, read from Owlka's settings on this Mac. Tests must not depend on what the user's Owlka
    happens to be set to: with no Owlka folder the engine's default (Opus) applies."""
    from claude_tab import llm
    safety_patch.setattr(llm, "OWLKA_CONFIG_DIR", tmp_path_factory.mktemp("no-owlka"))


@pytest.fixture(autouse=True)
def _never_owners_real_account_caps(tmp_path_factory, safety_patch):
    """No test writes the shared Claude account caps file the live hub, another app and the gate read
    (``signin.caps_path``): a cap written there takes one of the user's accounts out of service for an hour."""
    safety_patch.setenv("CLAUDE_TAB_CAPS_PATH", str(tmp_path_factory.mktemp("caps") / "claude_tab_account_caps.json"))


@pytest.fixture(autouse=True)
def _never_owners_real_owlka_cards(tmp_path_factory, safety_patch):
    """Cards go to Owlka's card server (127.0.0.1:8097). No test may ever post to a real
    one: the default address is pointed at a closed port, the token at a file that does not exist, and Owlka's kill switch and
    mode are read from an empty home. A test that wants a card server starts `owlka_fake.FakeOwlka` and points `OWLKA_ASK_URL` at
    it."""
    safety_patch.setenv("OWLKA_ASK_URL", "http://127.0.0.1:9")
    safety_patch.delenv("OWLKA_ASK_TOKEN", raising=False)
    safety_patch.delenv("OWLKA_RUST_ASK_PORT", raising=False)
    safety_patch.setenv("OWLKA_ASK_TOKEN_FILE", str(tmp_path_factory.mktemp("no-owlka-token") / "absent"))


#: Real models other people made. They are not ours to pass on, so they are not in this repository; a test that opens one is
#: skipped. Put your own copy in ``fixtures/`` under the same name to run it.
NOT_INCLUDED = ("gardengnome.3mf", "gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf", "makerworld_h2c_reduced.3mf")


def _skip_if_not_included(outcome):
    e = outcome.excinfo[1] if outcome.excinfo else None
    while e is not None:
        said = f"{getattr(e, 'filename', '') or ''} {e}"
        for name in NOT_INCLUDED:
            if name in said and not (FIXTURES / name).exists() and not (FIXTURES / "cad_import" / name).exists():
                outcome.force_exception(pytest.skip.Exception(f"{name} is not included in this repository"))
                return
        e = e.__cause__ or e.__context__


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    _skip_if_not_included((yield))


@pytest.hookimpl(hookwrapper=True)
def pytest_pyfunc_call(pyfuncitem):
    _skip_if_not_included((yield))
