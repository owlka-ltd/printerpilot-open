"""Which account owns this hub. That record IS the pairing: the customer never sees a token, address or code.

One hub, one account. The first signed-in phone to ask while the hub is unclaimed becomes its owner (the HomePod
model); after that only the same account gets in, and the hub cannot be claimed again until someone deliberately
resets it on the Mac (`python -m printerpilot_hub reset-owner`) or the owner chooses "Forget this Mac" on their phone (`release`).

The record is shaped for what comes next, so that nothing needs migrating:
  {"owner": {"account_id": null, "identities": [{"provider": "apple", "sub": "..."}], "claimed_at": "..."}}
`identities` is a list because one person can sign in more than one way; `account_id` is empty until the hub can ask
Owlka's account service which person an identity belongs to (then Apple and Google on one person match). A request is
the owner's if ANY listed identity matches, or its `account_id` does.

WHO MAY CLAIM AN UNCLAIMED HUB. It used to be whoever asked first, for ever. Now one of these must hold:
  * the caller is already trusted: it holds a working token, or it proves it is a phone already paired with this hub;
  * the hub is OPEN for setup: for `OPEN_FOR_S` after it starts with no phones yet, after its owner forgets it, or after
    someone at the computer runs `reset-owner` / `allow-claim`. The opening is a file, so the CLI can make one.
A hub that already has phones never opens by itself.

A DAMAGED RECORD IS NOT "UNCLAIMED". Every claim keeps a second copy (`owner.json.bak`). When the record is missing or
unusable the copy answers for it, and `heal` puts it back; when both are unusable the hub is claimed by someone it cannot
name, so it refuses new owners until `reset-owner` is run on the computer. Phones already connected are not affected:
they are let in by their own token or key, never by this file.

THREAT MODEL. Someone else on the same network, and accidents to the file. Not someone who can already run commands or
edit files on this computer.
"""
from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Iterator

from . import filelock, hostos, paths
from .identity import Identity
from .models import now_iso


log = logging.getLogger("printerpilot.ownership")


class Claim(Enum):
    CLAIMED = "claimed"            # it was free and is now yours
    YOURS = "yours"                # it was already yours
    TAKEN = "taken"                # someone else's
    CLOSED = "closed"              # nobody's, but this hub is not open for setup right now
    DAMAGED = "damaged"            # somebody's, but the record of whose cannot be read


OPEN_FOR_S = 2 * 3600
#: (reason, fix) for a customer whose hub cannot read who owns it. One wording for the home and relay doors.
OWNER_DAMAGED = ("This Mac can't read its record of who owns it, so it won't accept a sign-in.",
                 "Phones already connected keep working. To set it up again, run this on the Mac: "
                 "python -m printerpilot_hub reset-owner")


class OwnerStore:
    def __init__(self, path: Path | None = None):
        self._path = path

    @property
    def path(self) -> Path:
        return self._path or paths.owner_path()

    @contextmanager
    def _locked(self) -> Iterator[None]:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p.with_suffix(".lock"), "a") as lk:
            filelock.lock(lk)
            try:
                yield
            finally:
                filelock.unlock(lk)

    @property
    def backup_path(self) -> Path:
        return self.path.with_name(self.path.name + ".bak")

    @property
    def opening_path(self) -> Path:
        return self.path.with_name("claim_open.json")

    @staticmethod
    def _parse(path: Path) -> tuple[dict | None, str]:
        """(the owner, "") when the file names one; (None, "") when there is no file; (None, what is wrong) otherwise."""
        try:
            text = path.read_text()
        except FileNotFoundError:
            return None, ""
        except (OSError, ValueError) as e:
            return None, f"could not be read ({type(e).__name__})"
        try:
            owner = json.loads(text).get("owner")
        except (ValueError, AttributeError):
            return None, "is not valid"
        if isinstance(owner, dict) and isinstance(owner.get("identities"), list) and owner["identities"] \
                and all(isinstance(i, dict) for i in owner["identities"]):
            return owner, ""
        return None, "has no owner in it"

    def _look(self) -> tuple[dict | None, bool]:
        """(owner, damaged). `damaged` means there IS a record and nothing usable can be read from it or its copy."""
        owner, wrong = self._parse(self.path)
        if owner is not None:
            return owner, False
        copy, copy_wrong = self._parse(self.backup_path)
        if copy is not None:
            log.error("owner record %s %s: using the copy kept beside it", self.path, wrong or "is missing")
            return copy, False
        if wrong or copy_wrong:
            log.error("owner record %s %s and there is no usable copy: this hub will not accept a new owner until "
                      "`python -m printerpilot_hub reset-owner` is run on this computer. Phones already connected "
                      "keep working.", self.path, wrong or "is missing")
            return None, True
        return None, False

    def _put(self, path: Path, rec: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)      # private from the first byte
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(rec, indent=1))
            f.flush()
            os.fsync(f.fileno())                    # a power cut must not leave an empty file where the record was
        hostos.make_private(tmp, created_private=True)
        os.replace(tmp, path)

    def heal(self) -> None:
        """At start: give a hub claimed before copies existed its copy, and put a lost or damaged record back from it.
        Never raises: a hub that cannot write here must still start."""
        try:
            with self._locked():
                owner, wrong = self._parse(self.path)
                copy, _ = self._parse(self.backup_path)
                if owner is not None:
                    if copy != owner:
                        self._put(self.backup_path, {"owner": owner})
                elif copy is not None:
                    if wrong:
                        self._set_aside()
                    self._put(self.path, {"owner": copy})
                    log.warning("put the owner record %s back from its copy", self.path)
        except OSError as e:
            log.error("could not check the owner record's copy (%s)", type(e).__name__)

    def _set_aside(self) -> None:
        """Move an unusable record out of the way rather than write over it: it may be all that says who owned this."""
        aside = self.path.with_name(f"{self.path.name}.unusable-{int(time.time())}")
        try:
            os.replace(self.path, aside)
            log.error("kept the unusable owner record as %s", aside)
        except FileNotFoundError:
            pass
        except OSError as e:
            log.error("could not move the unusable owner record %s aside (%s)", self.path, e)

    # ---- being open for setup
    def open_for_setup(self, why: str) -> None:
        self._put(self.opening_path, {"until": time.time() + OPEN_FOR_S, "why": why})
        log.info("open for setup for %d minutes (%s)", OPEN_FOR_S // 60, why)

    def is_open(self) -> bool:
        try:
            until = float(json.loads(self.opening_path.read_text())["until"])
        except FileNotFoundError:
            return False
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("%s cannot be read: not open for setup", self.opening_path)
            return False
        return 0 < until - time.time() <= OPEN_FOR_S      # the upper bound: a clock set back must not hold it open

    def owner(self) -> dict | None:
        return self._look()[0]

    def is_claimed(self) -> bool:
        """Spoken for, even when the record of by whom is damaged."""
        owner, damaged = self._look()
        return owner is not None or damaged

    def is_damaged(self) -> bool:
        return self._look()[1]

    @staticmethod
    def _matches(owner: dict, who: Identity) -> bool:
        return any(i.get("provider") == who.provider and i.get("sub") == who.sub for i in owner["identities"])

    def owns(self, who: Identity) -> bool:
        """Read-only: is this the owner? An unclaimed hub is owned by nobody, so this is False for everyone. It is
        what the RELAY pairing path uses, and it cannot take the hub: claiming over the relay would let anyone who
        holds the hub's public keys take it, so that path is given no way to write the record."""
        owner = self.owner()
        return owner is not None and self._matches(owner, who)

    def claim(self, who: Identity, *, trusted: bool = False) -> Claim:
        """Take an unclaimed hub, or recognise its owner. The check and the write happen under one lock, so two
        phones asking in the same instant cannot both win. `trusted`: the caller has already proved it is a phone (or
        token holder) this hub knows, so it need not wait for the hub to be open."""
        with self._locked():
            owner, damaged = self._look()
            if owner is not None:
                return Claim.YOURS if self._matches(owner, who) else Claim.TAKEN
            if damaged:
                return Claim.DAMAGED
            if not trusted and not self.is_open():
                return Claim.CLOSED
            rec = {"owner": {"account_id": None, "identities": [{"provider": who.provider, "sub": who.sub}],
                             "claimed_at": now_iso()}}
            self._put(self.path, rec)
            self._put(self.backup_path, rec)
            self.opening_path.unlink(missing_ok=True)
            return Claim.CLAIMED

    def _forget(self) -> None:
        """The copy goes FIRST: stopping half way then leaves the hub still owned, never owned by a leftover copy."""
        self.backup_path.unlink(missing_ok=True)
        self.path.unlink(missing_ok=True)

    def release(self, who: Identity) -> bool:
        """Free the hub, but ONLY for its current owner. The check and the delete happen under the same lock as
        `claim`, so a release cannot slip in between someone else's claim and the file being written. Returns
        whether it released. A non-owner, or an unclaimed hub, changes nothing."""
        with self._locked():
            owner = self.owner()
            if owner is None or not self._matches(owner, who):
                return False
            self._forget()
            self.open_for_setup("its owner forgot it")
            return True

    def reset(self) -> bool:
        with self._locked():
            had = self.path.exists() or self.backup_path.exists()
            if self._parse(self.path)[1]:
                self._set_aside()
            self._forget()
            self.open_for_setup("reset on this computer")
            return had
