"""`python -m printerpilot_hub <command>`: run | backfill-names | pair-app | revoke-app | reset-owner | add | list | crashes."""
from __future__ import annotations

import argparse
from typing import Any
import asyncio
import getpass
import json
import logging
import os
import sys

from . import hostos
from .auth import TokenStore


def _pair_relay(relay_url: str) -> int:
    from . import relay_identity
    from .relay_identity import IdentityError
    from .relay_pairing import build_payload
    # Decide the role BEFORE the identity is touched, from the real environment. The CLI has no --port, so it is
    # judged as the default port: a CLI run with a redirected data folder is a scratch hub, not the owner's.
    if not relay_identity.declare_hub(relay_identity.OWNER_PORT):
        print("This is not the owner's hub (its data folder is not the default one), so it has no relay and "
              "nothing to pair through. Run this from the owner's hub, or set PRINTERPILOT_RELAY_OWNER=1 if you "
              "really mean this one.", file=sys.stderr)
        return 2
    if not relay_url:
        print("Set --relay-url or PRINTERPILOT_RELAY_URL first.", file=sys.stderr)
        return 2
    try:
        payload = build_payload(relay_url)
    except IdentityError as e:
        print(f"{e.reason} {e.fix}", file=sys.stderr)
        return 2
    print("Pairing payload (shown once, valid 15 minutes, works for one phone):")
    print(json.dumps(payload))
    return 0


def _unpair_relay(args) -> int:
    from .relay_peers import PeerStore
    store = PeerStore()
    if args.list:
        for p in store.all():
            print(f"{p.routing}  {p.label}  paired {p.paired_at}")
        return 0
    if not args.all and not args.phone:
        print("Say which: --phone <routing key>, or --all. (--list shows them.)", file=sys.stderr)
        return 2
    n = store.remove(None if args.all else args.phone)
    print(f"Unpaired {n} phone(s). They can no longer reach this hub through the relay.")
    return 0 if n else 1


def _revoke_app(args) -> int:
    """`revoke-app --label X`: 0 revoked, 1 no such label, 2 ambiguous or nothing asked. Takes effect at once: the hub
    reads tokens.json on every request, so no restart is needed."""
    store = TokenStore()
    if args.list:
        for t in store.hand_made():
            print(f"{t['created_at']}  {t['label']}")
        return 0
    if not args.label:
        print("Say which: --label <exact label>. (--list shows them.)", file=sys.stderr)
        return 2
    try:
        n = store.revoke_label(args.label, all_matching=args.all_matching)
    except ValueError as e:
        print(f"Not revoked: {e}. Add --all-matching to revoke all of them.", file=sys.stderr)
        return 2
    if not n:
        print(f"No app token is labelled {args.label!r}. (--list shows them.)", file=sys.stderr)
        return 1
    print(f"Revoked {n} app token(s) labelled {args.label!r}. Anything using it is signed out now.")
    return 0


def _crashes(args) -> int:
    """Read the crash reports off this Mac, with no token and no running hub.

    THIS IS THE ANSWER TO "where can I read one". The HTTP routes need the phone's bearer token and a hub
    that is up; the whole point of the feature is to explain a crash, and "the hub was down" is a normal
    thing to be explaining. This reads the SQLite file directly, so it works when nothing else does.
    """
    from .crashes import CrashStore
    store = CrashStore()
    try:
        if args.id:
            row = store.get(args.id)
            if row is None:
                print(f"No crash report with id {args.id}.", file=sys.stderr)
                return 1
            print(json.dumps(row, indent=1))
            return 0
        rows = store.recent(limit=args.limit, kind=args.kind)
        if not rows:
            print("No crash reports. (The app sends them on launch; a phone that has not crashed sends none.)")
            return 0
        for r in rows:
            print(f"{r['received_at']}  {r['kind']:<22} {r['summary']}")
            print(f"    {r['id']}   {r.get('device') or '?'} iOS {r.get('os_version') or '?'}")
        print(f"\n{len(rows)} report(s). Full detail: python -m printerpilot_hub crashes --id <id>")
        return 0
    finally:
        store.close()


def _site_key(args: argparse.Namespace, stdin: Any = None) -> int:
    """The OWNER's API key for a site (sites/keys.py), into the Keychain. Read from standard input, never an argument, so it
    is not in the shell's history or the process list. The running hub picks it up within a minute; nothing restarts."""
    from .sites.keys import SiteKeys
    keys = SiteKeys()
    if args.status:
        print(f"{args.site}: {'a key is set' if keys.get(args.site) else 'no key is set'}")
        return 0
    if args.clear:
        print(f"{args.site}: key {'removed' if keys.clear(args.site) else 'was not set'}")
        return 0
    stream = stdin or sys.stdin
    if stream.isatty():
        print(f"Paste PrinterPilot's {args.site} key, then press Return:", file=sys.stderr)
    key = (stream.readline() or "").strip()
    if not key or any(c.isspace() for c in key) or len(key) > 512:
        print("That does not look like a key (empty, too long, or has spaces). Nothing was saved.", file=sys.stderr)
        return 2
    try:
        keys.put(args.site, key)
    except RuntimeError:
        print("The Keychain refused the key. Unlock this Mac's login Keychain and try again.", file=sys.stderr)
        return 1
    print(f"{args.site}: key saved to the Keychain. The hub uses it within a minute.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hub", description="PrinterPilot hub")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the hub")
    r.add_argument("--host", default="0.0.0.0")
    r.add_argument("--port", type=int, default=8095)
    pa = sub.add_parser("pair-app", help="print a new app token ONCE and store only its hash")
    pa.add_argument("--label", default="app")
    pa.add_argument("--scratch", action="store_true",
                    help="a TEST token (a live proof, an eval): its conversations never appear in the owner's chat")
    ra = sub.add_parser("revoke-app", help="revoke one app token (made by pair-app) by its exact label")
    ra.add_argument("--label", help="the exact label given to pair-app")
    ra.add_argument("--all-matching", action="store_true", help="revoke every app token with that label, not just one")
    ra.add_argument("--list", action="store_true", help="list app token labels and change nothing")
    sub.add_parser("reset-owner", help="make this hub unclaimed again: the account that owns it is forgotten and its phones are signed out")
    sub.add_parser("allow-claim", help="let the next account that signs in on this network become the owner, for two hours")
    lp = sub.add_parser("lan-policy", help="show, or change, what older apps may still do on the home network")
    lp.add_argument("--require-tied-sign-in", choices=["on", "off"],
                    help="on: refuse a sign-in from an app too old to tie it to one phone")
    lp.add_argument("--require-encryption", choices=["on", "off"],
                    help="on: refuse an app too old to encrypt its home connection")
    pr = sub.add_parser("pair-relay", help="print a one-time pairing payload for the phone (relay transport)")
    pr.add_argument("--relay-url", default=os.environ.get("PRINTERPILOT_RELAY_URL", ""))
    ur = sub.add_parser("unpair-relay", help="revoke a paired phone (or every phone) on the relay transport")
    ur.add_argument("--phone", help="the phone's routing key, as shown by --list")
    ur.add_argument("--all", action="store_true")
    ur.add_argument("--list", action="store_true", help="list paired phones and change nothing")
    ad = sub.add_parser("add", help="add a printer from the command line")
    ad.add_argument("--family", required=True)
    ad.add_argument("--host", required=True)
    ad.add_argument("--name")
    ad.add_argument("--brand")
    ad.add_argument("--model")
    ad.add_argument("--serial", help="Bambu serial")
    ad.add_argument("--access-code-prompt", action="store_true", help="prompt for the Bambu access code")
    sub.add_parser("list", help="list configured printers")
    cr = sub.add_parser("crashes", help="show the crash reports the phone has sent")
    cr.add_argument("--id", help="show one report in full, including its call stack")
    cr.add_argument("--kind", help="only this kind (crash, hang, launch_hang, cpu_exception, "
                                   "disk_write_exception, exit_counts)")
    cr.add_argument("--limit", type=int, default=20)
    bn = sub.add_parser("backfill-names", help="fill the model title of old history rows from files already on this Mac")
    bn.add_argument("--dry-run", action="store_true", help="print what would change and change nothing")
    bn.add_argument("--db", help="recorder database to use (default: the hub's own)")
    sk = sub.add_parser("site-key", help="set PrinterPilot's OWN key for a model site's API (read from standard input)")
    sk.add_argument("site", choices=["thingiverse", "myminifactory"])
    sk.add_argument("--clear", action="store_true", help="forget the key")
    sk.add_argument("--status", action="store_true", help="say whether a key is set, and change nothing")
    args = ap.parse_args(argv)
    if argv is None:                                   # started from the command line, not driven by a test
        relaunch = hostos.utf8_relaunch_command(sys.argv[1:])
        if relaunch:                                   # Windows without UTF-8 mode: run again with it on
            import subprocess
            return subprocess.call(relaunch)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    if args.cmd == "pair-app":
        from .auth import SCRATCH_PREFIX
        token = TokenStore().create(SCRATCH_PREFIX + args.label if args.scratch else args.label)
        print("App token (shown once, store it in the phone's Keychain):")
        print(token)
        return 0
    if args.cmd == "revoke-app":
        return _revoke_app(args)
    if args.cmd == "reset-owner":
        from .ownership import OwnerStore
        had = OwnerStore().reset()
        out = TokenStore().revoke_accounts()
        # "sign-in(s)", not "phone(s)". `revoke_accounts` returns a count of TOKENS, and every sign-in mints a
        # new one with nothing capping or de-duplicating them, so one phone that has signed in three times is
        # three. Printing that as "3 phones signed out" invites someone to go looking for two phones that do
        # not exist -- and on a shared household hub, to conclude a family member has been signed out when
        # they have not.
        print(f"This hub is unclaimed again ({'owner removed' if had else 'it had no owner'}; "
              f"{out} sign-in(s) revoked, so every phone signed in with that account is signed out).")
        print("Phones paired with a hand-made token (pair-app) are untouched.")
        return 0
    if args.cmd == "allow-claim":
        from .ownership import OPEN_FOR_S, OwnerStore
        store = OwnerStore()
        if store.is_claimed():
            print("This hub already has an owner. To replace them, run reset-owner.", file=sys.stderr)
            return 1
        store.open_for_setup("allowed on this computer")
        print(f"The next account to sign in on this network will own this hub. This lasts {OPEN_FOR_S // 3600} hours.")
        return 0
    if args.cmd == "lan-policy":
        from .lan_signin import LanPolicy, home_network_status
        asked = {k: v == "on" for k, v in (("require_tied_sign_in", args.require_tied_sign_in),
                                           ("require_encryption", args.require_encryption)) if v}
        if asked:
            LanPolicy().update(**asked)
        print(json.dumps(home_network_status(), indent=1))
        return 0
    if args.cmd == "site-key":
        return _site_key(args)
    if args.cmd == "crashes":
        return _crashes(args)
    if args.cmd == "backfill-names":
        from pathlib import Path
        from .backfill_names import main as backfill
        return backfill(args.dry_run, Path(args.db) if args.db else None)
    if args.cmd == "pair-relay":
        return _pair_relay(args.relay_url)
    if args.cmd == "unpair-relay":
        return _unpair_relay(args)
    if args.cmd == "run":
        from .hub import PortTaken, serve
        try:
            asyncio.run(serve(args.host, args.port))
        except PortTaken as e:
            print(str(e), file=sys.stderr)
            return 3
        return 0
    if args.cmd in ("add", "list"):
        from .credentials import default_store
        from .manager import Manager, PairingError
        mgr = Manager(default_store())

        async def go() -> int:
            await mgr.start()
            try:
                if args.cmd == "list":
                    print(json.dumps(list(mgr.entries.values()), indent=1))
                    return 0
                creds: dict = {}
                if args.serial:
                    creds["serial"] = args.serial
                if args.access_code_prompt:
                    creds["access_code"] = getpass.getpass("Access code: ")
                try:
                    p = await mgr.add({"family": args.family, "host": args.host, "name": args.name,
                                       "brand": args.brand, "model": args.model, "credentials": creds})
                except PairingError as e:
                    print(f"Could not add: {e.reason} {e.fix}", file=sys.stderr)
                    return 2
                print(f"Added {p['id']}: tier={p['tier']} state={p['state']}")
                return 0
            finally:
                await mgr.stop()
        return asyncio.run(go())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
