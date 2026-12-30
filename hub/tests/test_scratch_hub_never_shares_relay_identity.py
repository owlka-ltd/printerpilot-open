"""A SCRATCH hub must never share the owner's relay identity, and never open the relay.

Observed: a second hub on the user's Mac, every folder redirected and on another port, READ the real hub's identity from the
Keychain (`relay-identity`). Pointed at a real relay, two hubs with one identity knock the owner's phone off.
`installer/verify_app.sh` starts the same kind of hub on a customer's Mac.

The owner's hub is: platform-default data folder AND port 8095 (or PRINTERPILOT_RELAY_OWNER=1). Threat model:
accidents, not a deceiving process.
"""
import asyncio
import logging
import plistlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from printerpilot_hub import hub, paths, relay_identity
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.relay_identity import KEYCHAIN_ACCOUNT, SEED_KEYS, is_owner_hub, load_or_create

HUB_DIR = Path(__file__).resolve().parent.parent
CUSTOMER_PLIST = HUB_DIR / "installer" / "payload" / "com.owlkaltd.printerpilot.hub.plist"
EXAMPLE_PLIST = HUB_DIR / "launchd" / "com.example.printerpilot-hub.plist"
SENTINEL = {"v": 1, "signing_seed_b64": "SENTINEL-SIGN", "box_seed_b64": "SENTINEL-BOX"}


class Recording(MemoryStore):
    """Remembers every account asked for or written, so 'never touched' is an assertion and not a hope."""

    def __init__(self):
        super().__init__()
        self.touched: list[tuple[str, str]] = []

    def get_strict(self, k):
        self.touched.append(("get", k))
        return super().get_strict(k)

    def set(self, k, v):
        self.touched.append(("set", k))
        return super().set(k, v)


def test_the_port_is_one_constant():
    assert hub.DEFAULT_PORT == relay_identity.OWNER_PORT == 8095


def test_default_folder_on_default_port_is_the_owners():
    assert is_owner_hub(8095, {}) is True
    assert is_owner_hub(8095, {"PRINTERPILOT_DATA_DIR": ""}) is True
    assert is_owner_hub(8095, {"PRINTERPILOT_DATA_DIR": str(paths.default_data_dir())}) is True


def test_a_different_folder_or_port_is_not_the_owners(tmp_path):
    assert is_owner_hub(8095, {"PRINTERPILOT_DATA_DIR": str(tmp_path)}) is False
    assert is_owner_hub(8096, {}) is False
    assert is_owner_hub(8096, {"PRINTERPILOT_DATA_DIR": str(tmp_path)}) is False


def test_the_default_comes_from_paths_not_a_literal(tmp_path, monkeypatch):
    # W0 gives paths a Windows default; the comparison must follow it.
    monkeypatch.setattr(paths, "default_data_dir", lambda environ=None: tmp_path / "elsewhere")
    assert is_owner_hub(8095, {}) is True
    assert is_owner_hub(8095, {"PRINTERPILOT_DATA_DIR": str(tmp_path / "elsewhere")}) is True
    assert is_owner_hub(8095, {"PRINTERPILOT_DATA_DIR": str(paths.Path("~/.local/share/printerpilot").expanduser())}) is False


def test_explicit_opt_in_makes_any_hub_the_owners(tmp_path, caplog):
    env = {"PRINTERPILOT_DATA_DIR": str(tmp_path), "PRINTERPILOT_RELAY_OWNER": "1"}
    assert is_owner_hub(9999, env) is True
    assert is_owner_hub(9999, {"PRINTERPILOT_RELAY_OWNER": "0", "PRINTERPILOT_DATA_DIR": str(tmp_path)}) is False
    with caplog.at_level(logging.WARNING, logger="printerpilot.relay.identity"):
        assert relay_identity.declare_hub(9999, env) is True
    assert "PRINTERPILOT_RELAY_OWNER=1" in caplog.text and not relay_identity.is_scratch_hub()


@pytest.mark.parametrize("plist", [CUSTOMER_PLIST, EXAMPLE_PLIST], ids=["customer", "example"])
def test_both_installed_hubs_are_the_owners_hub(plist):
    """Parsed from the real plists, so an installer change that breaks this fails here."""
    p = plistlib.loads(plist.read_bytes().replace(b"@PROGRAM@", b"/x"))
    args = p["ProgramArguments"]
    assert "run" in args and "--port" in args
    port = int(args[args.index("--port") + 1])
    env = dict(p.get("EnvironmentVariables", {}))
    assert "PRINTERPILOT_DATA_DIR" not in env
    assert env.get("PRINTERPILOT_RELAY_URL")
    assert is_owner_hub(port, env) is True


def test_a_scratch_hub_never_reads_or_writes_the_owners_account(tmp_path):
    store = Recording()
    store.data[KEYCHAIN_ACCOUNT] = dict(SENTINEL)
    assert relay_identity.declare_hub(8095, {"PRINTERPILOT_DATA_DIR": str(tmp_path)}) is False
    ident = load_or_create(store=store)
    again = load_or_create(store=store)
    assert ident.routing_pubkey_b64 == again.routing_pubkey_b64          # stable across restarts
    assert all(acct != KEYCHAIN_ACCOUNT for _, acct in store.touched)    # never even asked
    assert store.data[KEYCHAIN_ACCOUNT] == SENTINEL                      # and untouched
    mine = relay_identity.scratch_account()
    assert mine != KEYCHAIN_ACCOUNT and mine in store.data and mine.startswith("relay-identity-scratch-")
    assert len(mine.rsplit("-", 1)[1]) == 12


def test_scratch_account_is_per_data_folder(tmp_path):
    a = relay_identity.scratch_account({"PRINTERPILOT_DATA_DIR": str(tmp_path / "a")})
    b = relay_identity.scratch_account({"PRINTERPILOT_DATA_DIR": str(tmp_path / "b")})
    assert a != b and a == relay_identity.scratch_account({"PRINTERPILOT_DATA_DIR": str(tmp_path / "a")})


def test_a_scratch_hub_ignores_the_owners_old_identity_file(tmp_path, monkeypatch):
    """Config folder shared with the owner (only the data folder redirected): the owner's old file and marker are
    not this hub's to migrate, and must be left alone."""
    cfg = paths.config_dir()
    old = cfg / "relay_identity.json"
    old.write_text("owner's file, not valid json")
    relay_identity.declare_hub(8095, {"PRINTERPILOT_DATA_DIR": str(tmp_path)})
    store = Recording()
    load_or_create(store=store)
    assert old.read_text() == "owner's file, not valid json"
    assert all(acct != KEYCHAIN_ACCOUNT for _, acct in store.touched)


def test_owner_hub_still_uses_the_owners_account(fake_keychain, monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_DATA_DIR")
    assert relay_identity.declare_hub(8095) is True
    load_or_create()
    assert all(fake_keychain.data[KEYCHAIN_ACCOUNT][k] for k in SEED_KEYS)
    assert not any(a.startswith("relay-identity-scratch") for a in fake_keychain.data)


def _ctx():
    return SimpleNamespace(manager=SimpleNamespace(printers=[]), state=SimpleNamespace(mark_snapshot_surfaced=None),
                           cameras=None, identity=None, owner=None, pair_limiter=None, tokens=None)


def _start(monkeypatch):
    started = []

    class FakeClient:
        def __init__(self, url, ident, *a, **k):
            started.append(("client", url))

        async def run(self):
            pass

    class FakeDir:
        def __init__(self, *a, **k):
            pass

        async def run(self):
            pass

    monkeypatch.setattr(hub, "RelayClient", FakeClient)
    monkeypatch.setattr(hub, "AccountDirectory", FakeDir)
    monkeypatch.setattr(hub, "Tunnel", lambda app: None)

    async def go():
        t = hub.start_relay(_ctx(), None)
        if t:
            await t
        return t

    task = asyncio.run(go())
    return started, task


def test_a_scratch_hub_does_not_start_the_relay_client(monkeypatch, tmp_path):
    monkeypatch.setenv("PRINTERPILOT_RELAY_URL", "https://relay.example")
    relay_identity.declare_hub(8123)
    started, task = _start(monkeypatch)
    assert task is None and started == []


def test_a_scratch_hub_offers_no_relay_pairing(monkeypatch):
    from printerpilot_hub.relay_pairing import configured_relay_url
    monkeypatch.setenv("PRINTERPILOT_RELAY_URL", "https://relay.example")
    relay_identity.declare_hub(8095)             # tests run with a redirected data folder: scratch
    assert configured_relay_url() == ""


def test_the_owners_hub_starts_the_relay_as_before(monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_RELAY_URL", "https://relay.example")
    monkeypatch.delenv("PRINTERPILOT_DATA_DIR")
    assert relay_identity.declare_hub(8095) is True
    started, task = _start(monkeypatch)
    assert task is not None and started == [("client", "https://relay.example")]
    from printerpilot_hub.relay_pairing import configured_relay_url
    assert configured_relay_url() == "https://relay.example"


def test_serve_declares_the_role_before_anything_else(monkeypatch, tmp_path):
    """`serve` is where the decision is taken; if it stopped calling declare_hub every hub would be the owner's."""
    seen = []
    monkeypatch.setattr(relay_identity, "declare_hub", lambda port, environ=None: seen.append(port))

    def boom():
        raise RuntimeError("stop here")

    monkeypatch.setattr(hub, "build_context", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(hub.serve(port=8123))
    assert seen == [8123]


def test_the_scratch_sentence_is_logged(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="printerpilot.relay.identity"):
        relay_identity.declare_hub(8123, {"PRINTERPILOT_DATA_DIR": str(tmp_path)})
    assert "not the owner's hub" in caplog.text and str(tmp_path) in caplog.text and "8123" in caplog.text


def test_cli_pair_relay_on_a_scratch_folder_refuses_and_never_touches_the_owners_account(fake_keychain, capsys):
    """The CLI has no `serve`, so it must declare its role itself. Reverting that makes it the owner's hub."""
    from printerpilot_hub.__main__ import main as cli
    fake_keychain.data[KEYCHAIN_ACCOUNT] = dict(SENTINEL)
    assert cli(["pair-relay", "--relay-url", "http://relay.test"]) == 2
    err = capsys.readouterr().err
    assert "not the owner's hub" in err and "no relay" in err
    assert fake_keychain.data == {KEYCHAIN_ACCOUNT: SENTINEL}      # nothing read into existence, nothing written


def test_cli_pair_relay_as_the_owner_still_works(fake_keychain, monkeypatch, capsys):
    from printerpilot_hub.__main__ import main as cli
    monkeypatch.delenv("PRINTERPILOT_DATA_DIR")
    assert cli(["pair-relay", "--relay-url", "http://relay.test"]) == 0
    assert KEYCHAIN_ACCOUNT in fake_keychain.data
