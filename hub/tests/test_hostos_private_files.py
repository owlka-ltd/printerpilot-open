"""``hostos.make_private`` (slice W1): 0600 on a Mac, a user-only access list on Windows -- run on any machine.

The Windows branch is driven through a fake of the advapi32 layer (`hostos._acl_api`), so what is pinned here is WHEN the
access list is set (on every file the Mac makes 0600, before it is moved into place) and that a failure never stops a save.
That the real ctypes call produces a user-only list is shown by `test_windows_secrets_real.py` on the Windows runner.
"""
from __future__ import annotations

import ast
import logging
import os
import stat
from pathlib import Path

import pytest

from printerpilot_hub import hostos, paths
from platform_marks import no_file_modes

HUB = Path(hostos.__file__).parent


class FakeAcl:
    def __init__(self, error: Exception | None = None) -> None:
        self.paths: list[str] = []
        self.error = error

    def restrict(self, path: str) -> None:
        if self.error:
            raise self.error
        self.paths.append(path)


@pytest.fixture
def windows(monkeypatch):
    fake = FakeAcl()
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos, "_acl_api", lambda: fake)
    return fake


# ---- the Mac is unchanged --------------------------------------------------------------------------------
@no_file_modes
def test_on_a_mac_it_is_chmod_0600(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    os.chmod(f, 0o666)
    assert hostos.make_private(f) is True
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_on_a_mac_a_file_created_private_is_not_touched_again(tmp_path, monkeypatch):
    f = tmp_path / "f"
    f.write_text("x")
    calls = []
    monkeypatch.setattr(os, "chmod", lambda *a, **k: calls.append(a))
    assert hostos.make_private(f, created_private=True) is True
    assert calls == []


# ---- Windows ---------------------------------------------------------------------------------------------
def test_on_windows_it_sets_the_access_list_and_does_not_chmod(tmp_path, windows, monkeypatch):
    f = tmp_path / "tokens.tmp"
    f.write_text("x")
    monkeypatch.setattr(os, "chmod", lambda *a, **k: pytest.fail("chmod on Windows"))
    assert hostos.make_private(f) is True
    assert windows.paths == [str(f)]
    assert hostos.make_private(f, created_private=True) is True          # the mode argument means nothing there
    assert windows.paths == [str(f), str(f)]


def test_a_failure_to_tighten_is_logged_by_type_and_never_raises(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos, "_acl_api", lambda: FakeAcl(OSError("secret-in-message")))
    caplog.set_level(logging.WARNING)
    assert hostos.make_private(tmp_path / "f") is False
    assert "OSError" in caplog.text and "secret-in-message" not in caplog.text


# ---- the call sites ---------------------------------------------------------------------------------------
def test_the_token_file_is_restricted_before_it_is_moved_into_place(windows):
    from printerpilot_hub.auth import TokenStore
    TokenStore().create("app")
    assert [Path(p).name for p in windows.paths] == [paths.tokens_path().with_suffix(".tmp").name]
    assert not Path(windows.paths[0]).exists(), "it was the temp file, restricted before the replace"
    assert paths.tokens_path().exists()


def test_a_hub_state_save_restricts_its_file(windows):
    from printerpilot_hub.state import HubState
    HubState().register_device("ab" * 32, "com.example.printerpilot")
    assert any(Path(p).name.startswith("hub_state") for p in windows.paths)


def test_the_relay_identity_file_and_marker_are_restricted(windows):
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.relay_identity import load_or_create
    load_or_create(store=MemoryStore(fail_set=True))                      # the file fallback
    names = sorted(Path(p).name for p in windows.paths)
    assert "relay_identity.json" in names


def test_loading_a_relay_identity_file_on_windows_restricts_it_and_does_not_read_mode_bits(windows, monkeypatch):
    from relay_identity_helpers import legacy_file
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.relay_identity import load_or_create
    p, _ = legacy_file()
    os.chmod(p, 0o644)
    monkeypatch.setattr(os, "chmod", lambda *a, **k: pytest.fail("chmod on Windows"))
    load_or_create(store=MemoryStore(fail_set=True))
    assert str(p) in windows.paths


# ---- no new 0600 can go unmatched --------------------------------------------------------------------------
def _functions_with_0600_and_no_make_private() -> list[str]:
    bad = []
    for f in sorted(HUB.rglob("*.py")):
        if f.name == "hostos.py":
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            own = [n for n in ast.walk(fn)]
            has_600 = any(isinstance(n, ast.Constant) and n.value == 0o600 for n in own)
            has_priv = any(isinstance(n, ast.Attribute) and n.attr == "make_private" for n in own)
            if has_600 and not has_priv:
                bad.append(f"{f.relative_to(HUB)}::{fn.name}")
    return bad


def test_every_function_that_makes_a_file_0600_also_makes_it_private_on_windows():
    """MUTATION: add an `os.open(..., 0o600)` (or a chmod 0o600) with no `hostos.make_private` -> red. The Mac's 0600 is
    invisible on Windows, so a new one would quietly leave a secret with only the folder's default list."""
    assert _functions_with_0600_and_no_make_private() == []


# ---- review nits: error level, sqlite sidecars, platform-neutral words -------------------------------------
def test_a_failure_to_restrict_the_relay_identity_file_is_logged_at_error(monkeypatch, caplog):
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.relay_identity import load_or_create
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos, "_acl_api", lambda: FakeAcl(OSError("no")))
    caplog.set_level(logging.WARNING)
    load_or_create(store=MemoryStore(fail_set=True))                      # writes the identity FILE
    mine = [r for r in caplog.records if "could not restrict" in r.getMessage()]
    assert any(r.levelno == logging.ERROR and "relay_identity.json" in r.getMessage() for r in mine)


def test_other_files_still_log_a_failure_at_warning(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos, "_acl_api", lambda: FakeAcl(OSError("no")))
    caplog.set_level(logging.WARNING)
    hostos.make_private(tmp_path / "f")
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


def test_the_assistant_memory_database_and_its_sidecars_are_restricted_on_windows(windows):
    from printerpilot_hub.chat.memory import AssistantMemory
    m = AssistantMemory()
    m.remember("Anything.")
    for suffix in ("-wal", "-shm"):          # not -journal: SQLite deletes a stray journal when it opens the database
        Path(str(m.path) + suffix).write_text("x")
    windows.paths.clear()
    m.count()
    names = sorted(Path(p).name for p in windows.paths)
    assert names == sorted(m.path.name + s for s in ('-wal', '-shm'))
    assert hostos.SQLITE_SIDECARS == ('-wal', '-shm', '-journal')


def test_on_a_mac_the_sidecar_helper_does_nothing(tmp_path, monkeypatch):
    (tmp_path / "x.db-wal").write_text("x")
    monkeypatch.setattr(os, "chmod", lambda *a, **k: pytest.fail("chmod"))
    hostos.make_private_sqlite_sidecars(tmp_path / "x.db")


def test_the_identity_errors_say_credential_manager_on_windows_and_keep_the_keychain_words_on_a_mac(monkeypatch):
    from printerpilot_hub.relay_identity import IdentityError, _t, load_or_create
    from printerpilot_hub.credentials import MemoryStore
    mac = "This Mac's Keychain holds no relay identity; the Mac's own desktop session"
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")       # the SAME signal _t reads, set explicitly
    assert _t(mac) == mac                                    # untouched on a Mac
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    assert "Credential Manager" in _t(mac) and "Keychain" not in _t(mac)
    with pytest.raises(IdentityError) as e:
        load_or_create(store=MemoryStore(fail_get=True))
    words = e.value.reason + " " + e.value.fix
    assert "Mac" not in words and "Keychain" not in words and "SSH" not in words and "Credential Manager" in words
