"""`revoke-app`: revoke ONE hand-made app token by its exact label, so verification runs stop hand-editing tokens.json.
Ambiguous labels are refused; account (sign-in) tokens are never touched."""
from __future__ import annotations

import json

import pytest

from printerpilot_hub import __main__ as cli
from printerpilot_hub.auth import TokenStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "tokens.json"
    monkeypatch.setattr("printerpilot_hub.paths.tokens_path", lambda: path)
    return TokenStore(path)


def test_revokes_exactly_the_labelled_token_and_it_stops_verifying(store):
    keep = store.create("the user's iPhone")
    gone = store.create("sites-verify (simulator)")
    assert store.revoke_label("sites-verify (simulator)") == 1
    assert not store.verify(gone)
    assert store.verify(keep)


def test_a_label_matching_two_tokens_is_refused_unless_asked(store):
    a, b = store.create("app"), store.create("app")
    with pytest.raises(ValueError):
        store.revoke_label("app")
    assert store.verify(a) and store.verify(b)
    assert store.revoke_label("app", all_matching=True) == 2
    assert not store.verify(a) and not store.verify(b)


def test_account_tokens_are_never_revoked_by_label(store):
    acct = store.create("verify", account="alex@example.com")
    assert store.revoke_label("verify") == 0
    assert store.verify(acct)


def test_label_match_is_exact_not_a_prefix(store):
    t = store.create("sites-verify (simulator, 2026-10-21)")
    assert store.revoke_label("sites-verify") == 0
    assert store.verify(t)


def test_cli_exit_codes_and_list_never_prints_a_hash(store, capsys):
    store.create("a")
    store.create("dup")
    store.create("dup")
    assert cli.main(["revoke-app", "--list"]) == 0
    out = capsys.readouterr().out
    assert "a" in out and "dup" in out
    assert all(t["sha256"] not in out for t in json.loads(store.path.read_text())["tokens"])
    assert cli.main(["revoke-app", "--label", "nope"]) == 1
    assert cli.main(["revoke-app", "--label", "dup"]) == 2
    assert cli.main(["revoke-app"]) == 2
    assert cli.main(["revoke-app", "--label", "a"]) == 0
    assert [t["label"] for t in store.hand_made()] == ["dup", "dup"]
