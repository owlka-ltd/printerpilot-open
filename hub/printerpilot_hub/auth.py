"""Bearer-token auth. `hub pair-app` prints a token once; only its SHA-256 is stored."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from . import hostos, paths
from .kept_text import KeptText
from .models import now_iso


LAST_SEEN_EVERY_S = 60       # a token's last_seen is written at most this often


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


SCRATCH_PREFIX = "scratch-"     # `pair-app --scratch`: a test caller whose conversations nobody else sees


DESKTOP_LABEL = "PrinterPilot desktop"      # `enrol.rs` LABEL: the Mac app enrolling itself with the hub beside it


class TokenStore:
    def __init__(self, path: Path | None = None):
        self._path = path
        self._text = KeptText()
        self._touched: dict[str, float] = {}

    @property
    def path(self) -> Path:
        return self._path or paths.tokens_path()

    def _load(self) -> list[dict]:
        try:
            text = self._text.read(self.path)
        except FileNotFoundError:
            return []
        return json.loads(text).get("tokens", [])

    def _save(self, tokens: list[dict]) -> None:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tokens": tokens}, indent=1))
        hostos.make_private(tmp)
        os.replace(tmp, p)

    def create(self, label: str = "app", account: str | None = None) -> str:
        """Mint a token. This is the ONLY time its plaintext exists. A token minted by signing in carries the
        account it was minted for; tokens from `pair-app` carry none and keep working exactly as before."""
        token = "pp_" + secrets.token_urlsafe(32)
        toks = self._load()
        row = {"label": label, "sha256": _hash(token), "created_at": now_iso(), "last_seen": time.time()}
        if account:
            row["account"] = account
        toks.append(row)
        self._save(toks)
        return token

    def create_replacing(self, label: str) -> str:
        """Mint a token for `label` and drop any earlier one with the same label, so a phone that asks again (a new
        install, a lost Keychain) does not leave a pile of live credentials behind. Plaintext exists only here."""
        token = "pp_" + secrets.token_urlsafe(32)
        toks = [t for t in self._load() if t.get("label") != label or t.get("account")]
        toks.append({"label": label, "sha256": _hash(token), "created_at": now_iso(), "last_seen": time.time()})
        self._save(toks)
        return token

    @staticmethod
    def phone_label(routing: str) -> str:
        """The label of the tokens a phone gets by signing in at home (`create_for_phone`)."""
        return f"phone-{hashlib.sha256(routing.encode()).hexdigest()[:12]}"

    def create_for_phone(self, routing: str, account: str) -> str:
        """Mint a signed-in phone's token, tied by label to that phone. Its earlier tokens go, except the newest one: if
        this answer never arrives, the phone still holds one that works."""
        token = "pp_" + secrets.token_urlsafe(32)
        label = self.phone_label(routing)
        toks = self._load()
        mine = [t for t in toks if t.get("label") == label and t.get("account") == account]
        toks = [t for t in toks if not any(t is m for m in mine[:-1])]
        toks.append({"label": label, "sha256": _hash(token), "created_at": now_iso(), "last_seen": time.time(),
                     "account": account})
        self._save(toks)
        return token

    def has_phones(self) -> bool:
        """Any token that is not the Mac app's own or a test's: a hub that has one is not waiting to be set up."""
        return any(t.get("label") != DESKTOP_LABEL and not str(t.get("label") or "").startswith(SCRATCH_PREFIX)
                   for t in self._load())

    def label_of(self, token: str) -> str | None:
        """The label of a valid token, or None. Used only to tell a scratch caller (``SCRATCH_PREFIX``) apart."""
        h = _hash(token)
        return next((str(t.get("label") or "") for t in self._load() if hmac.compare_digest(h, t["sha256"])), None)

    def verify(self, token: str) -> bool:
        h = _hash(token)
        ok = any(hmac.compare_digest(h, t["sha256"]) for t in self._load())
        if ok:
            self._touch(h)
        return ok

    def _touch(self, h: str, now: float | None = None) -> None:
        """Record that this token was just used, at most once a minute. Bookkeeping only: a failure here must never
        turn a good token into a refused request."""
        now = time.time() if now is None else now
        last = self._touched.get(h)
        if last is not None and now - last < LAST_SEEN_EVERY_S:
            return
        self._touched[h] = now
        try:
            toks = self._load()
            hit = next((t for t in toks if hmac.compare_digest(h, t["sha256"])), None)
            if hit is not None:
                hit["last_seen"] = now
                self._save(toks)
        except (OSError, ValueError):
            pass

    def retire_relay_phones(self, routings: list[str]) -> int:
        """Drop the `lan/credential` tokens of phones that have been unpaired from the relay. Returns how many."""
        labels = {f"relay-phone-{str(r)[:12]}" for r in routings}
        toks = self._load()
        keep = [t for t in toks if t.get("account") or t.get("label") not in labels]
        if len(keep) != len(toks):
            self._save(keep)
        return len(toks) - len(keep)

    def prune(self, max_age_s: float, protect_labels: set[str] = frozenset(), now: float | None = None) -> list[dict]:
        """Drop tokens unused for `max_age_s`; returns `{label, created_at, last_seen}` for each. A token with no
        last_seen yet is stamped `now` rather than dropped (the clock starts when we first look), and a label in
        `protect_labels` (a phone that is still active on the relay) is never dropped."""
        now = time.time() if now is None else now
        toks = self._load()
        stamped = False
        for t in toks:
            if not t.get("last_seen"):
                t["last_seen"] = now
                stamped = True
        gone = [t for t in toks if now - t["last_seen"] > max_age_s and t.get("label") not in protect_labels]
        if gone or stamped:
            self._save([t for t in toks if not any(t is g for g in gone)])
        return [{"label": t.get("label", ""), "created_at": t.get("created_at", ""), "last_seen": t["last_seen"]}
                for t in gone]

    def account_of(self, token: str) -> str | None:
        """The account a token was minted for, or None. None means a hand-made (`pair-app`) token, which belongs to
        nobody, or a token that does not exist."""
        h = _hash(token)
        for t in self._load():
            if hmac.compare_digest(h, t["sha256"]):
                return t.get("account") or None
        return None

    def count(self) -> int:
        return len(self._load())

    def hand_made(self) -> list[dict]:
        """The `pair-app` tokens (no account), as `{label, created_at}`: what `revoke-app --list` shows. Never a hash."""
        return [{"label": t.get("label", ""), "created_at": t.get("created_at", "")}
                for t in self._load() if not t.get("account")]

    def revoke_label(self, label: str, *, all_matching: bool = False) -> int:
        """Drop the hand-made (`pair-app`) token whose label is EXACTLY `label`; returns how many were dropped.

        Why this exists: every verification run mints a token with `pair-app --label ...` and, until then, removed
        it again by hand-editing tokens.json. THREAT MODEL: accidents. Labels are not unique (`pair-app` defaults
        to "app", and a real phone may carry it), so more than one match is REFUSED with ValueError unless
        `all_matching` is set, rather than signing out a phone nobody meant to touch. Account (sign-in) tokens are
        never touched here; `reset-owner` is their door."""
        toks = self._load()
        hits = [t for t in toks if not t.get("account") and t.get("label") == label]
        if len(hits) > 1 and not all_matching:
            raise ValueError(f"{len(hits)} app tokens are labelled {label!r}")
        if hits:
            self._save([t for t in toks if not any(t is h for h in hits)])
        return len(hits)

    def revoke_accounts(self) -> int:
        """Drop every token that was minted by an account sign-in (used when the hub is reset to unclaimed).
        Tokens without an account, i.e. every one that existed before accounts, are left alone."""
        toks = self._load()
        keep = [t for t in toks if not t.get("account")]
        if len(keep) != len(toks):
            self._save(keep)
        return len(toks) - len(keep)
