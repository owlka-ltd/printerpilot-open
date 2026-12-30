"""Old pairings: a reinstalled phone retires its earlier selves, unused ones expire after 30 days, and a phone in use
is never touched. Each test names the mutation that must turn it red."""
import json
import time

from printerpilot_hub.auth import TokenStore
from printerpilot_hub.pairing_lifecycle import MAX_AGE_S, prune_once
from printerpilot_hub.relay_peers import FALLBACK_QUIET_S, Peer, PeerStore

from test_relay_client import rig, wait_for  # noqa: F401  (the fixture)

DAY = 86400


def peer(n, **kw):
    return Peer(routing=f"R{n:011d}" + "x" * 20, box=f"B{n}", label=kw.pop("label", "iPhone"), **kw)


def token_for(tokens, p):
    return tokens.create_replacing(f"relay-phone-{p.routing[:12]}")


# ---- last_seen ---------------------------------------------------------------------------------
def test_touch_records_last_seen_and_writes_at_most_once_a_minute(isolated_dirs):
    """Mutation: drop the throttle (the file would be rewritten on every frame) or never write."""
    s = PeerStore()
    p = peer(1, last_seen=1.0)
    s.add(p)
    s.touch(p.routing, now=1000.0)
    assert s.get(p.routing).last_seen == 1000.0
    s.touch(p.routing, now=1030.0)
    assert s.get(p.routing).last_seen == 1000.0
    s.touch(p.routing, now=1061.0)
    assert s.get(p.routing).last_seen == 1061.0


def test_touch_does_not_resurrect_an_unpaired_phone(isolated_dirs):
    """Mutation: make touch add a missing row."""
    s = PeerStore()
    s.touch("gone", now=5.0)
    assert s.all() == []


def test_token_verify_records_last_seen_throttled(isolated_dirs):
    """Mutation: remove the touch from verify."""
    t = TokenStore()
    tok = t.create("x")
    rows = json.loads(t.path.read_text())["tokens"]
    rows[0]["last_seen"] = 5.0
    t.path.write_text(json.dumps({"tokens": rows}))
    assert t.verify(tok)
    assert json.loads(t.path.read_text())["tokens"][0]["last_seen"] > 1e9
    assert not t.verify("pp_wrong")


def test_an_old_peer_file_without_the_new_fields_still_loads(isolated_dirs):
    """Mutation: make the new fields required, or pass unknown keys straight to Peer(**row)."""
    s = PeerStore()
    s.path.write_text(json.dumps({"peers": [{"routing": "r", "box": "b", "label": "p", "paired_at": "t",
                                             "from_the_future": 1}]}))
    assert s.all()[0].last_seen == 0.0


# ---- retire on pair ----------------------------------------------------------------------------
def test_same_install_id_retires_the_older_pairing_and_its_token(isolated_dirs):
    """Mutation: skip retire_superseded, or leave the lan token behind."""
    s, t = PeerStore(), TokenStore()
    old, other = peer(1, device_id="inst-A"), peer(2, device_id="inst-B")
    s.add(old), s.add(other)
    old_tok, other_tok = token_for(t, old), token_for(t, other)
    new = peer(3, device_id="inst-A")
    s.add(new)
    gone = s.retire_superseded(new)
    assert [g.routing for g in gone] == [old.routing]
    t.retire_relay_phones([g.routing for g in gone])
    assert {p.routing for p in s.all()} == {other.routing, new.routing}
    assert not t.verify(old_tok) and t.verify(other_tok)


def test_a_phone_that_is_still_active_is_never_retired_by_the_name_fallback(isolated_dirs):
    """The safety one. Two phones both called 'iPhone'; the first re-pairs with an older app that sends no install id.
    Mutation: drop the last-seen test from the fallback and the second phone is cut off."""
    s = PeerStore()
    now = time.time()
    active = peer(1, last_seen=now - 3600)
    never_recorded = peer(2)
    s.add(active)
    s.add(never_recorded)
    # add() stamps last_seen=now when none is given; force "never recorded" as an old file would hold it
    rows = json.loads(s.path.read_text())["peers"]
    rows[1].pop("last_seen")
    s.path.write_text(json.dumps({"peers": rows}))
    new = peer(3)
    s.add(new)
    assert s.retire_superseded(new, now) == []
    assert len(s.all()) == 3


def test_the_name_fallback_retires_a_long_quiet_pairing_with_the_same_name_and_account(isolated_dirs):
    """Mutation: remove the fallback (older builds would never be cleaned up) or ignore the account."""
    s = PeerStore()
    now = time.time()
    quiet = peer(1, account="a@x", last_seen=now - FALLBACK_QUIET_S - DAY)
    other_account = peer(2, account="b@x", last_seen=now - FALLBACK_QUIET_S - DAY)
    other_name = peer(4, label="the user's iPad", account="a@x", last_seen=now - FALLBACK_QUIET_S - DAY)
    for p in (quiet, other_account, other_name):
        s.add(p)
    rows = json.loads(s.path.read_text())["peers"]
    for r, p in zip(rows, (quiet, other_account, other_name)):
        r["last_seen"] = p.last_seen
    s.path.write_text(json.dumps({"peers": rows}))
    new = peer(3, account="a@x")
    s.add(new)
    assert [g.routing for g in s.retire_superseded(new, now)] == [quiet.routing]


def test_retire_never_removes_the_phone_that_just_paired(isolated_dirs):
    """Mutation: drop the `routing != new.routing` guard."""
    s = PeerStore()
    p = peer(1, device_id="same")
    s.add(p)
    assert s.retire_superseded(p) == []
    assert s.get(p.routing)


async def test_pairing_over_the_relay_with_an_install_id_retires_the_old_install(rig):  # noqa: F811
    """End to end through the hub's real pairing path. Mutation: stop reading install_id from the pair message."""
    a = await rig.new_phone(paired=False)
    assert (await a.pair(extra={"install_id": "inst-1", "label": "iPhone"})) == {"k": "pair-ok"}
    tok = (await a.request("POST", "/v1/lan/credential"))["body"]["token"]
    assert rig.http.ctx.tokens.verify(tok)
    b = await rig.new_phone(paired=False)
    assert (await b.pair(extra={"install_id": "inst-1", "label": "iPhone"})) == {"k": "pair-ok"}
    await wait_for(lambda: rig.peers.get(a.routing) is None)
    assert rig.peers.get(b.routing).device_id == "inst-1"
    assert not rig.http.ctx.tokens.verify(tok)


async def test_an_older_app_build_that_sends_no_install_id_still_pairs(rig):  # noqa: F811
    """Mutation: require install_id."""
    a = await rig.new_phone(paired=False)
    assert (await a.pair()) == {"k": "pair-ok"}
    assert rig.peers.get(a.routing).device_id == ""


async def test_a_message_from_a_paired_phone_updates_its_last_seen(rig):  # noqa: F811
    """Mutation: remove _note_seen from the receive path."""
    a = await rig.new_phone()
    rows = json.loads(rig.peers.path.read_text())["peers"]
    rows[0]["last_seen"] = 5.0
    rig.peers.path.write_text(json.dumps({"peers": rows}))
    await a.request("GET", "/v1/printers")
    assert rig.peers.get(a.routing).last_seen > 1e9


# ---- the 30-day prune --------------------------------------------------------------------------
def _setup_old(s, t, now):
    stale, active, newest = peer(1), peer(2), peer(3)
    for p in (stale, active, newest):
        s.add(p)
    rows = json.loads(s.path.read_text())["peers"]
    rows[0]["last_seen"], rows[1]["last_seen"], rows[2]["last_seen"] = now - 40 * DAY, now - 2 * DAY, now - 1 * DAY
    s.path.write_text(json.dumps({"peers": rows}))
    return stale, active, newest


def test_prune_drops_the_stale_peer_and_its_token_and_keeps_the_active_ones(isolated_dirs, caplog):
    """Mutation: flip the comparison, or forget to drop the lan token of a pruned phone."""
    s, t, now = PeerStore(), TokenStore(), time.time()
    stale, active, newest = _setup_old(s, t, now)
    toks = {p.routing: token_for(t, p) for p in (stale, active, newest)}
    rows = json.loads(t.path.read_text())["tokens"]
    for r in rows:
        r["last_seen"] = now - 90 * DAY            # the tokens themselves look old: they ride on their phone
    t.path.write_text(json.dumps({"tokens": rows}))
    with caplog.at_level("INFO", logger="printerpilot.hub.pairings"):
        prune_once(t, s, now)
    assert {p.routing for p in s.all()} == {active.routing, newest.routing}
    assert not t.verify(toks[stale.routing])
    assert t.verify(toks[active.routing]) and t.verify(toks[newest.routing])
    assert "pruned a phone" in caplog.text


def test_anything_without_a_last_seen_is_stamped_not_pruned(isolated_dirs):
    """The deploy-day guarantee: nothing is cut on the strength of data that never existed. Mutation: treat a missing
    last_seen as 0."""
    s, t, now = PeerStore(), TokenStore(), time.time()
    p = peer(1)
    s.add(p)
    tok = t.create("old")
    for f, top in ((s.path, "peers"), (t.path, "tokens")):
        rows = json.loads(f.read_text())[top]
        for r in rows:
            r.pop("last_seen")
        f.write_text(json.dumps({top: rows}))
    prune_once(t, s, now)
    assert s.get(p.routing).last_seen == now and t.verify(tok)
    prune_once(t, s, now + 29 * DAY)
    assert s.get(p.routing) and t.verify(tok)
    prune_once(t, s, now + 31 * DAY + 100)           # a month of silence after the clock started
    assert not t.verify(tok)


def test_the_most_recently_seen_phone_is_never_pruned(isolated_dirs):
    """A hub that was switched off for months must not wake up and sign everyone out. Mutation: remove the `newest`
    exemption."""
    s, t, now = PeerStore(), TokenStore(), time.time()
    p = peer(1)
    s.add(p)
    rows = json.loads(s.path.read_text())["peers"]
    rows[0]["last_seen"] = now - 400 * DAY
    s.path.write_text(json.dumps({"peers": rows}))
    prune_once(t, s, now)
    assert s.get(p.routing)


def test_max_age_is_thirty_days():
    assert MAX_AGE_S == 30 * DAY


def test_a_pruned_peer_does_not_take_a_recently_used_lan_token_with_it(isolated_dirs):
    """A phone used only at home sends no relay frames but keeps using its lan token. Mutation: delete the pruned
    peer's token unconditionally (retire_relay_phones in prune_once)."""
    s, t, now = PeerStore(), TokenStore(), time.time()
    stale, _, _ = _setup_old(s, t, now)
    tok = token_for(t, stale)                          # created now, so used just now
    prune_once(t, s, now)
    assert s.get(stale.routing) is None
    assert t.verify(tok)


def test_a_phone_active_through_the_relay_keeps_the_token_it_got_by_signing_in_at_home(isolated_dirs):
    """Away from the home Wi-Fi for months, using the relay: it must still get in when it comes home. Mutation: protect
    only the `relay-phone-` labels."""
    s, t, now = PeerStore(), TokenStore(), time.time()
    stale, active, _ = _setup_old(s, t, now)
    stale_tok, active_tok = (t.create_for_phone(p.routing, "a@x") for p in (stale, active))
    rows = json.loads(t.path.read_text())["tokens"]
    for r in rows:
        r["last_seen"] = now - 90 * DAY
    t.path.write_text(json.dumps({"tokens": rows}))
    prune_once(t, s, now)
    assert t.verify(active_tok)
    assert not t.verify(stale_tok), "a phone unused everywhere is still cleaned up"
