"""Old pairings expire. A phone's relay entry and its tokens record when they were last used; anything unused for
30 days is dropped, and what was dropped is logged (no email: it is housekeeping, not news).

THREAT MODEL: accidents. This is hygiene so that every old reinstall does not stay able to reach the hub for ever. It
is built so that a phone in use cannot be caught by it:
  * a pairing or token with no last_seen yet is stamped, not dropped (the clock starts at first sight);
  * the most recently seen phone is never dropped, however old;
  * a phone's home-network token, from `lan/credential` (`relay-phone-<key>`) or from signing in at home
    (`TokenStore.phone_label`), is kept while the phone it belongs to is still paired, and when
    that phone's peer is pruned the token is NOT deleted with it: it goes only if its own last use is also 30+ days
    old. A phone used only on the home Wi-Fi sends no relay frames but keeps using its token;
  * the first pass waits an hour after start, so a hub that was off for a month gives its phones time to
    reconnect and be seen before anything is measured against the clock."""
from __future__ import annotations

import asyncio
import logging

from .relay_peers import PeerStore, PeerStoreError

log = logging.getLogger("printerpilot.hub.pairings")

MAX_AGE_S = 30 * 24 * 3600
FIRST_PASS_DELAY_S = 3600
EVERY_S = 24 * 3600


def prune_once(tokens, peers: PeerStore, now: float | None = None, max_age_s: float = MAX_AGE_S) -> None:
    gone_peers = peers.prune(max_age_s, now)
    for p in gone_peers:
        log.info("pruned a phone unused for %d+ days: %s... (%s, paired %s)", max_age_s // 86400,
                 p.routing[:8], p.label, p.paired_at)
    protect = {label for p in peers.all() for label in (f"relay-phone-{p.routing[:12]}", tokens.phone_label(p.routing))}
    for t in tokens.prune(max_age_s, protect, now):
        log.info("pruned a token unused for %d+ days: %r (created %s)", max_age_s // 86400, t["label"], t["created_at"])


async def run_pruner(tokens, peers: PeerStore, first_delay_s: float = FIRST_PASS_DELAY_S, every_s: float = EVERY_S) -> None:
    await asyncio.sleep(first_delay_s)
    while True:
        try:
            prune_once(tokens, peers)
        except asyncio.CancelledError:
            raise
        except (PeerStoreError, OSError, ValueError):
            log.exception("could not prune old pairings; trying again tomorrow")
        await asyncio.sleep(every_s)
