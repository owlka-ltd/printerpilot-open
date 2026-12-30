"""The hub's identity on the relay: one ed25519 key (routing, signs the relay's challenge) and one
Curve25519 key (box, the end-to-end encryption).

THESE KEYS LIVE IN THE MACOS KEYCHAIN (service `printerpilot-hub`, account `relay-identity`), not in a
file. They used to live in `~/.config/printerpilot/relay_identity.json` at 0600, which is the only
plaintext secret the hub had left on disk -- printer credentials, LLM keys and the APNs key were already
in the Keychain. A hub installed before this move brings its file across automatically at the next start
(`_migrate`): nobody has to run anything, because the customer never opens a terminal.

A missing identity is created. An identity that exists and cannot be used is a LOUD failure and is never
replaced: a regenerated identity is a different hub as far as every paired phone is concerned, so quietly
"healing" a damaged one would unpair the customer with no message anywhere. That rule is why the Keychain
is read with `get_strict`: a Keychain that could not be READ must never be mistaken for a Keychain holding
nothing, or the hub would answer an SSH session's failed lookup by minting a new identity and unpairing
every phone. On an unreadable Keychain with no file to fall back to, this module refuses and says why.

The private halves never appear in a repr, a log line or an exception message. Failures are logged by
exception TYPE rather than message for the same reason -- a subprocess error can quote what it was asked.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import stat
import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

from . import hostos, paths
from .credentials import CredentialStore, StoreUnavailable, default_store

log = logging.getLogger("printerpilot.relay.identity")

#: The port the owner's hub listens on. `hub.DEFAULT_PORT` is defined AS this (hub imports this module, not the
#: reverse), so the two cannot drift.
OWNER_PORT = 8095

#: Set to "1" to make any hub the owner's hub. For a developer who really wants a second hub on the relay.
OWNER_ENV = "PRINTERPILOT_RELAY_OWNER"

#: The Keychain account the two seeds are filed under (service is `credentials.SERVICE`).
KEYCHAIN_ACCOUNT = "relay-identity"

SEED_KEYS = ("signing_seed_b64", "box_seed_b64")

IN_KEYCHAIN = "entry in the Keychain"


def _resolved(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:
        return p.absolute()


def is_owner_hub(port: int, environ=None) -> bool:
    """THE ONE DECISION: is this hub the owner's hub, the one entitled to the `relay-identity` Keychain account
    and to the relay?

    Yes when BOTH hold: its data folder is the platform default (no PRINTERPILOT_DATA_DIR, or one that resolves to the
    default) AND its port is `OWNER_PORT`. Or when PRINTERPILOT_RELAY_OWNER=1 says so explicitly. the user's hub
    (`com.example.printerpilot-hub.plist`) and a customer's (`com.owlkaltd.printerpilot.hub.plist`) are both `run --port
    8095` with no data folder override, so both are the owner's hub.

    Why: a second hub started for a test or by the installer's check, with its folders redirected, used to READ
    the real hub's identity from the Keychain. Two hubs on one identity knock the owner's phone off the relay.

    The threat model is accidents, not a deceiving process."""
    env = os.environ if environ is None else environ
    if (env.get(OWNER_ENV) or "").strip() == "1":
        return True
    return port == OWNER_PORT and _resolved(paths.data_dir(env)) == _resolved(paths.default_data_dir(env))


def scratch_account(environ=None) -> str:
    """The Keychain account a scratch hub uses: its own, derived from its data folder, never `relay-identity`."""
    d = str(_resolved(paths.data_dir(environ)))
    return "relay-identity-scratch-" + hashlib.sha256(d.encode()).hexdigest()[:12]


#: None until `declare_hub` runs (a CLI command, a test): then the owner's behaviour, exactly as before.
#: The hub declares itself in `hub.serve` before anything asks for an identity or starts the relay.
_scratch: bool | None = None


def declare_hub(port: int, environ=None) -> bool:
    """Decide once, at start, and remember it for the identity lookup and the relay start. Returns is_owner."""
    global _scratch
    env = os.environ if environ is None else environ
    owner = is_owner_hub(port, env)
    _scratch = not owner
    if (env.get(OWNER_ENV) or "").strip() == "1":
        log.warning("%s=1: this hub is treated as the owner's hub and will use the owner's relay identity and "
                    "connect to the relay. If another hub already holds that identity, one of them will be "
                    "knocked off the relay.", OWNER_ENV)
    elif not owner:
        log.warning("This hub is not the owner's hub (data folder %s, port %s), so it uses its own identity and "
                    "does not connect to the relay.", paths.data_dir(env), port)
    return owner


def is_scratch_hub() -> bool:
    return bool(_scratch)


def _default_store() -> CredentialStore:
    """Where the keys live when no store is passed. Patched to a `MemoryStore` for the whole test suite
    (`tests/conftest.py`), because no test may depend on a real Keychain item."""
    return default_store()


def marker_path(path: Path) -> Path:
    """A NON-SECRET note, beside where the identity file used to be, saying the keys are in the Keychain.
    It holds the routing PUBLIC key and nothing else.

    It exists for one failure, and that failure is the expensive one. Once the keys are in the Keychain there is no
    identity file left, so `security` answering "there is no such item" from a context that cannot see the user's
    login keychain -- run as root, a LaunchDaemon, an empty keychain search list -- looks exactly like a brand-new
    hub. Without this marker the hub would answer that by generating a new identity, and a new identity unpairs every
    phone the customer owns, silently. With it, the hub knows it HAD one and refuses instead.

    Deleting this file is the deliberate way to let the hub make a new identity, which is the right bar
    for an act that makes every phone pair again.
    """
    return path.with_name(path.stem + "_in_keychain.json")


def _note_in_keychain(path: Path, ident: HubIdentity) -> None:
    """Best effort: failing to write the marker loses a guard, never the key (which is in the Keychain)."""
    m = marker_path(path)
    try:
        m.parent.mkdir(parents=True, exist_ok=True)
        tmp = m.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            # The ROUTING PUBLIC KEY only. Every phone already knows it; it is what the relay routes by.
            fh.write(json.dumps({"v": 1, "routing_pubkey_b64": ident.routing_pubkey_b64}))
        hostos.make_private(tmp, created_private=True)
        os.replace(tmp, m)
    except OSError as e:
        log.warning("could not write %s (%s); the hub is working normally, but it has one less guard against "
                    "making a new identity if the Keychain is ever unreadable.", m, e.strerror)


def _t(text: str) -> str:
    """The store is the Keychain on a Mac and Credential Manager on Windows; the words follow the platform. On a Mac this
    returns the text untouched."""
    if hostos.platform_name() != "win32":
        return text
    for a, b in (("this Mac's Keychain", "this computer's Credential Manager"), ("This Mac's Keychain", "This computer's Credential Manager"),
                 ("the Mac's own desktop session", "your own desktop session"), ("this Mac's own desktop session", "your own desktop session"),
                 ("a Keychain item cannot be read over SSH", "a Credential Manager item cannot be read from a remote session or a service"),
                 ("over SSH, as root, or as a system service", "from a remote session or as a service"),
                 ("reset your Keychain", "cleared your saved Windows credentials"), ("a different Mac", "a different computer"),
                 ("Keychain", "Credential Manager")):
        text = text.replace(a, b)
    return text


class IdentityError(Exception):
    """The identity file exists and cannot be used. `fix` says what the operator does about it."""

    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def _raw_private(k) -> bytes:
    return k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())


def _raw_public(k) -> bytes:
    return k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


@dataclass(frozen=True)
class HubIdentity:
    signing: Ed25519PrivateKey = field(repr=False)
    box: X25519PrivateKey = field(repr=False)

    @property
    def routing_pubkey_b64(self) -> str:
        return b64(_raw_public(self.signing))

    @property
    def box_pubkey_b64(self) -> str:
        return b64(_raw_public(self.box))

    def sign_challenge(self, challenge: str) -> str:
        """The relay verifies a signature over the challenge STRING's bytes (auth.rs `verify_hello`)."""
        return b64(self.signing.sign(challenge.encode()))

    def __repr__(self) -> str:
        return f"HubIdentity(routing={self.routing_pubkey_b64[:8]}...)"


#: `where` names the place without ever naming a value: "file (/path/to/it)" or `IN_KEYCHAIN`.
_DAMAGED_FIX = "Restore it from a backup. Do NOT delete it: a new identity unpairs every phone."


def _decode_seed(doc: dict, key: str, where: str) -> bytes:
    try:
        raw = base64.b64decode(doc[key], validate=True)
    except (KeyError, TypeError, binascii.Error):
        raise IdentityError(f"The hub's relay identity {where} is damaged: '{key}' is missing or not valid.",
                            _DAMAGED_FIX) from None
    if len(raw) != 32:
        raise IdentityError(f"The hub's relay identity {where} is damaged: '{key}' is the wrong length.",
                            _DAMAGED_FIX)
    return raw


def _identity_from(doc: dict, where: str) -> HubIdentity:
    """Build the identity from a stored document, raising loudly if either seed is unusable."""
    return HubIdentity(Ed25519PrivateKey.from_private_bytes(_decode_seed(doc, "signing_seed_b64", where)),
                       X25519PrivateKey.from_private_bytes(_decode_seed(doc, "box_seed_b64", where)))


def _document(signing: Ed25519PrivateKey, box: X25519PrivateKey) -> dict:
    return {"v": 1, "signing_seed_b64": b64(_raw_private(signing)), "box_seed_b64": b64(_raw_private(box))}


def _load(path: Path) -> HubIdentity:
    try:
        text = path.read_text()
    except OSError as e:
        raise IdentityError(f"The hub's relay identity file ({path}) cannot be read: {e.strerror}.",
                            "Fix the file's permissions or restore it from a backup.") from None
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        raise IdentityError(f"The hub's relay identity file ({path}) is not valid JSON.",
                            "Restore it from a backup. Do NOT delete it: a new identity unpairs every phone.")
    if hostos.platform_name() == "win32":
        # No mode bits to read: set the user-only access list every time it is loaded (cheap, and a restored backup
        # arrives with whatever list its folder gave it).
        hostos.make_private(path, failure_level=logging.ERROR)
    else:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            log.warning("relay identity file %s was mode %o; tightening to 0600", path, mode)
            os.chmod(path, 0o600)
    return _identity_from(doc, f"file ({path})")


def _write_file(path: Path, doc: dict) -> HubIdentity | None:
    """Persist to the 0600 file. Returns the identity that was already there if another process won the
    race, as the pre-Keychain code did, or None when this call wrote it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # O_EXCL + mode at creation: never readable by anyone else even for an instant, and a second
        # process that raced us fails here instead of overwriting the winner's key.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _load(path)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(doc))
    hostos.make_private(path, created_private=True, failure_level=logging.ERROR)
    return None


def _stored(store: CredentialStore, doc: dict, account: str = KEYCHAIN_ACCOUNT) -> dict | None:
    """Put the seeds in the store and READ THEM BACK, returning what the store holds afterwards, so nothing
    is deleted on the strength of a write that only looked like it worked. None means the store does not
    hold them and the file must stay. What comes back is not assumed to be what went in: another process
    storing its own identity in the same instant is the one every phone will pair against.

    NO PRE-CHANGE BACKUP IS WRITTEN, deliberately. A backup of a private key would have to go under /tmp
    (never beside the live file -- a refresh token sat untracked in a project folder for twelve hours once),
    and /tmp is shared and never reliably cleaned, so it would leave a second plaintext copy of this key
    on the disk for good. Reading the value back out of the Keychain proves the destination HAS the key,
    which is what a backup was hedging against, without making a second copy of it.
    """
    try:
        store.set(account, doc)
        back = store.get_strict(account)
    except (StoreUnavailable, RuntimeError, OSError) as e:
        # The TYPE only. A subprocess failure can quote the command it ran, and this command's argument
        # list contains the key.
        log.warning("the hub's relay identity could not be stored in the Keychain (%s)", type(e).__name__)
        return None
    if not (isinstance(back, dict) and all(back.get(k) for k in SEED_KEYS)):
        log.warning("the Keychain did not return the hub's relay identity after storing it")
        return None
    return back


def _unlink(path: Path, ident: HubIdentity) -> None:
    try:
        path.unlink()
        log.info("the hub's relay identity %s is in the Keychain; removed %s",
                 ident.routing_pubkey_b64[:8], path)
    except OSError as e:
        log.warning("the hub's relay identity is in the Keychain but %s could not be removed (%s); it is still "
                    "on disk. The hub is working normally.", path, e.strerror)


def _migrate(store: CredentialStore, path: Path, ident: HubIdentity) -> None:
    """Move an existing hub's keys off the disk and into the Keychain, then take them out of the file.

    Automatic, because the customer never opens a terminal. If the Keychain write fails the FILE STAYS and
    the hub carries on working with it, retrying at the next start: a key sitting in a 0600 file for one
    more run is a far smaller harm than a pairing that cannot be recovered at all. The file goes only once
    the Keychain has been read back and holds THESE seeds.
    """
    doc = _document(ident.signing, ident.box)
    back = _stored(store, doc)
    if back is None or any(back.get(k) != doc[k] for k in SEED_KEYS):
        log.warning("the hub's relay identity stays in %s for now; the hub is working normally", path)
        return
    _note_in_keychain(path, ident)      # BEFORE the file goes, so the guard is never briefly absent
    _unlink(path, ident)


def _remove_superseded(path: Path, ident: HubIdentity) -> None:
    """Delete the file now the Keychain holds the SAME identity. A file holding a different one is left
    alone and reported: that is someone's restored backup, and deleting it would destroy the only copy."""
    try:
        doc = json.loads(path.read_text())
        same = isinstance(doc, dict) and doc.get("signing_seed_b64") == b64(_raw_private(ident.signing))
    except (OSError, ValueError):
        same = False
    if not same:
        log.warning("%s holds a DIFFERENT relay identity from the Keychain's (%s is in use); the file was left "
                    "alone. Remove it by hand once you know which one you want.", path, ident.routing_pubkey_b64[:8])
        return
    _unlink(path, ident)


def _create(store: CredentialStore, path: Path, account: str = KEYCHAIN_ACCOUNT) -> HubIdentity:
    signing, box = Ed25519PrivateKey.generate(), X25519PrivateKey.generate()
    doc = _document(signing, box)
    back = _stored(store, doc, account)
    if back is not None:
        if any(back.get(k) != doc[k] for k in SEED_KEYS):
            # Another process created one in the same instant. Theirs is the one in the Keychain, so it is
            # the one every phone will pair against; use it rather than returning a key nothing stored.
            log.info("another process stored a relay identity first; using the Keychain's")
            theirs = _identity_from(back, IN_KEYCHAIN)
            _note_in_keychain(path, theirs)
            return theirs
        ident = HubIdentity(signing, box)
        _note_in_keychain(path, ident)
        log.info("created the hub's relay identity %s in the Keychain", ident.routing_pubkey_b64[:8])
        return ident
    # The Keychain refused. Write the file instead, LOUDLY: a hub that forgets a key it just generated
    # makes a different identity at the next start, and that unpairs every phone. The file is migrated
    # whenever the Keychain becomes writable again.
    log.error("the hub's new relay identity could not be stored in the Keychain, so it was written to %s "
              "instead. The hub works; it will move the key into the Keychain at a later start.", path)
    raced = _write_file(path, doc)
    if raced is not None:
        return raced
    return HubIdentity(signing, box)


def load_or_create(path: Path | None = None, store: CredentialStore | None = None) -> HubIdentity:
    """The hub's relay identity, from the Keychain, migrating an older hub's file into it on the way.

    Never returns a NEW identity for a hub that already had one -- see the module docstring.
    """
    st = store if store is not None else _default_store()
    if _scratch:
        return _load_or_create_scratch(path, st)
    p = path or paths.relay_identity_path()

    try:
        row = st.get_strict(KEYCHAIN_ACCOUNT)
    except StoreUnavailable as e:
        # We could not ASK. That is not "there is no identity", and it must never lead to a new one.
        if p.exists():
            log.warning("the Keychain could not be read (%s); using the relay identity in %s and leaving it "
                        "there.", type(e).__name__, p)
            return _load(p)
        raise IdentityError(_t("The hub's relay identity is in this Mac's Keychain, and the Keychain could not be read."),
            _t("Start the hub from the Mac's own desktop session: a Keychain item cannot be read over SSH. "
            "No new identity was made, so nothing has been unpaired.")) from None

    if row is not None:
        ident = _identity_from(row, IN_KEYCHAIN)
        if not marker_path(p).exists():
            _note_in_keychain(p, ident)         # self-heals a marker that was lost or never written
        if p.exists():
            _remove_superseded(p, ident)        # a migration that was interrupted before the file went
        return ident

    if p.exists():
        ident = _load(p)                        # a hub installed before the keys moved
        _migrate(st, p, ident)
        return ident

    if marker_path(p).exists():
        # The Keychain was READ and holds nothing, yet this hub is on record as having put its identity there.
        # The likely cause is the wrong login session, not a lost key: `security` reports "no such item" rather
        # than an error when it cannot see the user's keychain at all. Generating here is what would unpair every
        # phone, so refuse and say which way out is which.
        raise IdentityError(_t("This Mac's Keychain holds no relay identity for the hub, but the hub has one on record there."),
            _t("There are two reasons for this and they want opposite answers. EITHER the hub is running "
            "somewhere that cannot see your Keychain -- over SSH, as root, or as a system service -- in "
            "which case your keys are safe and starting the hub from this Mac's own desktop session, as "
            "yourself, fixes it and you should change nothing else. OR the Keychain item really is gone: "
            "you deleted it, or reset your Keychain, or restored this folder onto a different Mac. Then "
            "the keys cannot be recovered and the hub needs a new identity, which means every phone pairs "
            f"again -- delete {marker_path(p)} to allow that. Nothing has been unpaired yet: no new "
            "identity was made, because making one is the step that cannot be undone."))

    return _create(st, p)


def _load_or_create_scratch(path: Path | None, st: CredentialStore) -> HubIdentity:
    """A scratch hub's identity: its OWN Keychain account, never `relay-identity`. No old-file migration (that is
    the owner's hub only) and the marker lives in this hub's data folder, so a scratch hub that shares the owner's
    CONFIG folder never sees the owner's file or marker. A scratch identity is never used on the relay, so it
    can never knock anyone off; it exists only so the LAN routes and Bonjour have a key to answer with."""
    account = scratch_account()
    assert account != KEYCHAIN_ACCOUNT
    p = path or (paths.data_dir() / "relay_identity_scratch.json")
    try:
        row = st.get_strict(account)
    except StoreUnavailable:
        raise IdentityError(_t("This scratch hub's own identity is in this Mac's Keychain, and the Keychain could not be read."),
            _t("Start the hub from the Mac's own desktop session.")) from None
    if row is not None:
        ident = _identity_from(row, IN_KEYCHAIN)
        if not marker_path(p).exists():
            _note_in_keychain(p, ident)
        return ident
    if marker_path(p).exists():
        raise IdentityError(_t("This Mac's Keychain holds no identity for this scratch hub, but it has one on record."),
            f"Delete {marker_path(p)} to let it make a new one.")
    return _create(st, p, account)
