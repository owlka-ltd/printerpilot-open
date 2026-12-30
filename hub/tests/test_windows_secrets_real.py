"""Slice W1 against the REAL Windows Credential Manager and the REAL file access lists. Skipped everywhere else.

Nothing here is faked. Each test uses a service name of its own (`printerpilot-hub-test-<random>`), so it never touches the
hub's real credentials, and removes what it wrote.

UNREADABLE (ABSENT VERSUS COULD-NOT-READ) IS NOT TESTED HERE, ON PURPOSE. Credential Manager cannot be made to fail a read for a
reason other than not-found on a CI runner: a too-long target name, and CredReadW with non-zero flags, were both tried on real
Windows and both were answered as an ordinary result (no error), so a test built on either passed for the wrong reason and was
removed. The mapping (1168 is absent; every other code, such as 5, 87, 1004, 1312, is unavailable; an entry that is not our JSON
is unavailable) is proven by the fake-layer tests in test_credman_store.py. The one real-API case kept is the non-JSON entry.

What a runner can and cannot show. It CAN show: create/read/delete, an entry surviving into a second process, the relay
identity being the same key in a second process, and a protected user-only access list on the files the Mac makes 0600. It
CANNOT make Credential Manager fail a read, nor reproduce a locked credential vault or a service logon with no profile (the
two real "cannot ask" cases). The one unreadable case below is a stored entry that is not the JSON we wrote: a real entry
read through the real API, but not the failure a customer will meet.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from platform_marks import WINDOWS, assert_private, windows_acl_principals

pytestmark = pytest.mark.skipif(not WINDOWS, reason="Windows Credential Manager and Windows access lists")

HUB = Path(__file__).resolve().parent.parent


@pytest.fixture
def service():
    from printerpilot_hub.credentials import CredManStore
    svc = "printerpilot-hub-test-" + uuid.uuid4().hex[:12]
    yield svc
    s = CredManStore(svc)
    for acct in ("a1", "relay-identity", "damaged", "big"):
        s.delete(acct)


def _child(code: str, service: str, **env) -> subprocess.CompletedProcess:
    e = {**os.environ, "PYTHONPATH": str(HUB), "PYTHONUTF8": "1", "PP_TEST_SERVICE": service, **env}
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=e, cwd=str(HUB),
                          timeout=60)


def test_create_read_overwrite_delete(service):
    from printerpilot_hub.credentials import CredManStore
    s = CredManStore(service)
    assert s.get_strict("a1") is None                      # absent, truthfully
    s.set("a1", {"value": "p-1", "ü": "unicode ok"})
    assert s.get_strict("a1") == {"value": "p-1", "ü": "unicode ok"}
    s.set("a1", {"value": "p-2"})
    assert s.get("a1") == {"value": "p-2"}
    assert s.delete("a1") is True
    assert s.get_strict("a1") is None
    assert s.delete("a1") is False


def test_the_size_limit_on_the_real_thing(service):
    from printerpilot_hub.credentials import CRED_BLOB_LIMIT, CredManStore
    s = CredManStore(service)
    pad = CRED_BLOB_LIMIT - len('{"k":""}')
    s.set("big", {"k": "x" * pad})                          # exactly at the limit is accepted by Windows itself
    assert len(s.get("big")["k"]) == pad
    with pytest.raises(RuntimeError, match="too large"):
        s.set("big", {"k": "x" * (pad + 1)})


def test_an_entry_that_is_not_our_json_is_unavailable_not_absent(service):
    from printerpilot_hub import credentials
    from printerpilot_hub.credentials import CredManStore, StoreUnavailable
    s = CredManStore(service)
    credentials._real_cred_api().write(f"{service}/damaged", "damaged", b"this is not json")
    with pytest.raises(StoreUnavailable):
        s.get_strict("damaged")


def test_a_value_survives_into_a_new_process(service):
    from printerpilot_hub.credentials import CredManStore
    CredManStore(service).set("a1", {"value": "from-the-parent"})
    r = _child("import os,sys\n"
               "from printerpilot_hub.credentials import CredManStore\n"
               "got = CredManStore(os.environ['PP_TEST_SERVICE']).get_strict('a1')\n"
               "sys.exit(0 if got == {'value': 'from-the-parent'} else 3)", service)
    assert r.returncode == 0, r.stderr[-500:]


def test_the_relay_identity_is_the_same_key_in_a_second_process(service, tmp_path):
    from printerpilot_hub.credentials import CredManStore
    from printerpilot_hub.relay_identity import load_or_create
    where = tmp_path / "relay_identity.json"
    first = load_or_create(path=where, store=CredManStore(service))
    r = _child("import os,sys\n"
               "from pathlib import Path\n"
               "from printerpilot_hub.credentials import CredManStore\n"
               "from printerpilot_hub.relay_identity import load_or_create\n"
               "i = load_or_create(path=Path(os.environ['PP_TEST_PATH']), store=CredManStore(os.environ['PP_TEST_SERVICE']))\n"
               "print(i.routing_pubkey_b64)", service, PP_TEST_PATH=str(where))
    assert r.returncode == 0, r.stderr[-500:]
    assert r.stdout.strip() == first.routing_pubkey_b64, "a restart must not make a new identity"
    assert not where.exists()                               # the keys are not in a file; only the public-key marker is on disk


def test_the_token_file_grants_only_the_signed_in_user():
    from printerpilot_hub import paths
    from printerpilot_hub.auth import TokenStore
    TokenStore().create("app")
    assert_private(paths.tokens_path())


def test_make_private_narrows_a_file_that_inherited_a_wide_list(tmp_path):
    from printerpilot_hub import hostos
    f = tmp_path / "x.json"
    f.write_text("{}")
    with pytest.raises(AssertionError):                     # precondition: it starts with the folder's wider list
        assert_private(f)
    assert len(windows_acl_principals(f)) > 1
    assert hostos.make_private(f) is True
    assert_private(f)
    assert f.read_text() == "{}"                            # and the owner can still read and write it
    f.write_text("{1}")
    assert hostos.make_private(f) is True                   # idempotent
    assert_private(f)


def test_a_private_file_replaced_over_another_stays_private(tmp_path):
    from printerpilot_hub import hostos
    dst = tmp_path / "state.json"
    dst.write_text("old")
    tmp = tmp_path / "state.tmp"
    tmp.write_text("new")
    hostos.make_private(tmp)
    os.replace(tmp, dst)
    assert dst.read_text() == "new"
    assert_private(dst)
