"""What a Bambu printer message actually says, in Bambu's own words. BOTH of Bambu's tables.

Bambu publishes its description tables at a public, unauthenticated endpoint that Bambu Studio itself reads:
`https://e.bambulab.com/query.php?lang=en&d=<first three characters of the printer serial>`. The tables are
per model (the A1 has AMS-lite entries a generic table lacks), so the serial prefix matters.

THERE ARE TWO TABLES AT THAT URL, AND THIS MODULE READ ONLY ONE UNTIL:

  * `device_hms` -- 2,304 rows, 16-character keys. Health messages, from the `hms` array in the printer's
    MQTT report. Always been read.
  * `device_error` -- 545 rows, 8-character keys. The `print_error` field, which is a DIFFERENT field in that
    same report, and was being shown to the customer as a raw hex number because nothing looked it up.

That code is in `device_error` and reads, in full He was printing an abrasive filament through the stainless-steel
nozzle the printer itself reports (`nozzle_type`). Every word needed to tell him that was one HTTP request away and in
the same JSON document we were already downloading. A number is not an explanation.

The two key spaces cannot collide: 8 hex characters versus 16, and measured as zero overlap across the real
A1 tables. They are still looked up SEPARATELY rather than merged into one dictionary, because a merged
dictionary would quietly answer an HMS query from the error table the day Bambu changes a key length.

We FETCH, we do not SHIP: nothing of Bambu's text lives in this repository, only in the customer's own cache
file, and it follows Bambu's updates for free.

THREAT MODEL: a convenience, never a gate. Every failure (offline, slow, malformed, unknown code) returns
None and the caller still raises the alert with the code in it. This module must never delay or drop an
alert, and must never invent a meaning, so it only ever returns a string Bambu published for that exact code.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from typing import Callable, NamedTuple

from .. import paths

log = logging.getLogger("printerpilot.hms")

ENDPOINT = "https://e.bambulab.com/query.php"
FETCH_TIMEOUT_S = 2.0          # one bounded wait the first time a code is seen; see BambuDriver.status
CACHE_TTL_S = 7 * 24 * 3600    # the table changes with firmware releases, not by the hour
RETRY_AFTER_FAILURE_S = 600    # an unreachable endpoint is not asked again every poll
#: Bumped when the cache document gains content, so an older file is known to be incomplete rather than
#: merely old. 1 is "HMS table only"; 2 added `device_error`.
CACHE_VERSION = 2

#: THE SMALLEST `device_hms` TABLE THAT IS BELIEVED WITHOUT A SECOND LOOK. Below this a table is treated as a failure to
#: read, not as an answer, exactly as an empty one always was. Measured: the A1's real table is 2,257 rows (Bambu's
#: whole-catalogue figure is ~2,300); the stub that blinded the user's hub held 1. 100 is about a twentieth of the real
#: size, so no genuine table is anywhere near it, and about a hundred times the stub, so no stub is either; there is
#: nothing to be gained by tuning it closer to either end. It is deliberately NOT a statement that a smaller table is
#: wrong. If some model really publishes under 100 rows the cost is exactly one extra fetch per hub process (see
#: `_short_confirmed`), after which the short table is believed. A floor that was wrong in that direction costs one
#: request; a floor that was missing costs a phone full of raw hex while the words sit on disk.
MIN_PLAUSIBLE_HMS_ROWS = 100
#: Bound on remembered "could not decode" log keys, so a printer cycling through codes cannot grow the set
#: without limit. Past it the log goes quiet for NEW keys; the first 2,000 distinct misses are already a
#: complete picture of a model whose real table is 2,300 rows.
MAX_LOGGED_MISSES = 2000


def ecode(attr: int, code: int) -> str:
    """The 16-character key Bambu's table uses: attr then code, 8 hex digits each."""
    return f"{attr & 0xFFFFFFFF:08X}{code & 0xFFFFFFFF:08X}"


def serial_prefix(serial: str) -> str:
    return (serial or "").strip()[:3].upper()


#: Bambu's two tables, the key length each uses, and whether a model must have it. `device_hms` is required
#: because every Bambu publishes health messages and an empty one means the document is not what we think it
#: is. `device_error` is not: it is smaller, newer, and a model missing it must still get its HMS text.
TABLES = (("device_hms", 16, True), ("device_error", 8, False))


class Tables(NamedTuple):
    """The two description tables for one model. Separate dictionaries on purpose; see the module docstring."""

    hms: dict[str, str]
    errors: dict[str, str]


def _rows_to_table(rows: object, key_len: int) -> dict[str, str]:
    """Bambu's `[{ecode, intro}]` as `{KEY: text}`, keeping only well-formed rows.

    A row is dropped when its key is the wrong length or its description is empty. Bambu ships 9 empty
    `intro`s in the A1's 545-row error table, and an empty string is "we have no words for this", which must
    read as a miss rather than as a blank explanation.
    """
    out: dict[str, str] = {}
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        k, text = str(row.get("ecode", "")).upper(), str(row.get("intro", "")).strip()
        if len(k) == key_len and text:
            out[k] = text
    return out


def http_fetch(prefix: str) -> Tables:
    """Download both English tables for one model. Raises on any problem; callers treat that as 'no tables'."""
    if os.environ.get("PRINTERPILOT_NO_HMS_LOOKUP"):
        raise OSError("HMS lookup disabled")
    url = f"{ENDPOINT}?{urllib.parse.urlencode({'lang': 'en', 'd': prefix})}"
    req = urllib.request.Request(url, headers={"User-Agent": "PrinterPilot-hub"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as r:  # noqa: S310 (fixed https URL)
        body = json.loads(r.read(5_000_000))
    if body.get("result") != 0:
        raise ValueError("the endpoint did not answer with a table")
    data = body.get("data") or {}
    built: dict[str, dict[str, str]] = {}
    for name, key_len, required in TABLES:
        table = _rows_to_table((data.get(name) or {}).get("en"), key_len)
        if required and not table:
            raise ValueError(f"no usable {name} table for this model")
        built[name] = table
    return Tables(hms=built["device_hms"], errors=built["device_error"])


class HmsDescriptions:
    """Per-model table, held in memory and in a cache file. `describe` never touches the network."""

    def __init__(self, fetch: Callable[[str], Tables] = http_fetch,
                 clock: Callable[[], float] = time.time):
        self._fetch, self._clock = fetch, clock
        self._tables: dict[str, tuple[float, Tables]] = {}
        self._failed_at: dict[str, float] = {}
        self._legacy: set[str] = set()      # prefixes whose cache file predates the error table
        #: Prefixes where a SUCCESSFUL fetch returned fewer than MIN_PLAUSIBLE_HMS_ROWS rows. Bambu was asked,
        #: and that is its answer: believed from here on, never re-asked on a short count alone. THIS SET IS
        #: WHAT BOUNDS THE FLOOR. Without it a model with a genuinely small table would be refetched on every
        #: poll for ever, which is hammering Bambu's endpoint for a table it has already told us it has.
        self._short_confirmed: set[str] = set()
        self._logged_misses: set[tuple[str, str, str]] = set()
        self._lock = threading.Lock()

    def _cache_file(self, prefix: str):
        return paths.data_dir() / f"bambu_hms_{prefix}.json"

    def _load_disk(self, prefix: str) -> None:
        """Read the cache file.

        A file written before the error table was read has no `errors` KEY AT ALL, which is a different
        thing from a file saying this model has no error codes -- and the two must not be confused, or one
        of them is wrong. `CACHE_VERSION` separates them: a document without it is legacy and is treated as
        stale by `needs_refresh`, so the error text appears on the next poll rather than whenever the
        seven-day TTL happens to lapse. A current document is believed, EMPTY ERRORS INCLUDED, so a model
        that genuinely has none is not re-fetched on every single poll.
        """
        try:
            doc = json.loads(self._cache_file(prefix).read_text())
            hms = {str(k): str(v) for k, v in doc["entries"].items()}
            errors = {str(k): str(v) for k, v in (doc.get("errors") or {}).items()}
            # VERSION IS PARSED BEFORE ANYTHING IS TRUSTED. Assigning `_tables` first and parsing after means a
            # garbage `version` ("x") raises inside the `try`, is swallowed, and leaves the tables loaded and NOT
            # marked legacy -- a corrupt file read as current, which is a fail-towards-trust path. Raised by the
            # independent reviewer.
            try:
                version = int(doc.get("version", 0))
            except (TypeError, ValueError):
                version = 0          # unreadable version means "older than we can tell", so: refetch
            self._tables[prefix] = (float(doc["fetched_at"]), Tables(hms=hms, errors=errors))
            if version < CACHE_VERSION:
                self._legacy.add(prefix)
            else:
                self._legacy.discard(prefix)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def _held(self, prefix: str) -> Tables | None:
        with self._lock:
            if prefix not in self._tables:
                self._load_disk(prefix)
            held = self._tables.get(prefix)
        return held[1] if held else None

    def describe(self, prefix: str, key: str) -> str | None:
        """Bambu's words for an HMS code (16 hex characters), or None."""
        held = self._held(prefix)
        found = held.hms.get(key.upper()) if held else None
        if found is None:
            self._log_miss("hms", prefix, key.upper(), None if held is None else len(held.hms))
        return found

    def describe_error(self, prefix: str, key: str) -> str | None:
        """Bambu's words for a `print_error` code (8 hex characters), or None.

        A SEPARATE lookup against a SEPARATE table, not a second try against the HMS one. The key spaces
        differ in length so they cannot collide today; keeping the tables apart means they still cannot
        collide if Bambu ever changes that.
        """
        held = self._held(prefix)
        found = held.errors.get(key.upper()) if held else None
        if found is None:
            # The error table is optional and may legitimately be small, so its size is reported but never
            # used to call it unusable. Only a missing HMS table makes an error lookup "could not decode".
            self._log_miss("error", prefix, key.upper(), None if held is None else len(held.hms),
                           rows_in_table=None if held is None else len(held.errors))
        return found

    def _log_miss(self, table: str, prefix: str, key: str, hms_rows: int | None,
                  rows_in_table: int | None = None) -> None:
        """WARN, once per (table, prefix, key), that a code came back undescribed -- and say WHICH kind.

        THE HUB LOGGED NOTHING ABOUT THIS TABLE until then, which is why the day a Bambu A1 reported raw hex the
        cause had to be inferred from files instead of read from a line. The two sentences below have OPPOSITE
        fixes and so must never be confusable:

          * "could not decode": we hold no usable table (none loaded, or one under MIN_PLAUSIBLE_HMS_ROWS
            rows that a fetch has not confirmed). The words may well exist; our copy is the problem.
          * "no description": we hold a plausible table and the code is simply not in it. Bambu has not
            written words for it, and nothing local will change that.

        Once per key because the same fault is re-evaluated on every poll while it lasts.
        """
        usable = (hms_rows is not None
                  and (hms_rows >= MIN_PLAUSIBLE_HMS_ROWS or prefix in self._short_confirmed))
        with self._lock:
            ident = (table, prefix, key)
            if ident in self._logged_misses or len(self._logged_misses) >= MAX_LOGGED_MISSES:
                return
            self._logged_misses.add(ident)
        if usable:
            log.warning("no description for %s code %s: model %s's table has %s rows and this code is not "
                        "in it (Bambu publishes no words for it)", table, key, prefix or "?",
                        rows_in_table if rows_in_table is not None else hms_rows)
        else:
            log.warning("could not decode %s code %s: model %s's HMS table is %s (floor %d rows); the words "
                        "may exist but this hub's copy cannot be trusted", table, key, prefix or "?",
                        "not loaded" if hms_rows is None else f"only {hms_rows} rows", MIN_PLAUSIBLE_HMS_ROWS)

    def needs_refresh(self, prefix: str) -> bool:
        if not prefix:
            return False
        with self._lock:
            if prefix not in self._tables:
                self._load_disk(prefix)
            held = self._tables.get(prefix)
            now = self._clock()
            if now - self._failed_at.get(prefix, -1e12) < RETRY_AFTER_FAILURE_S:
                return False
            # A cache from before the error table was read is fresh by its timestamp and missing half its
            # content, so it is stale regardless of the TTL. An up-to-date document is believed even when
            # its error table is empty -- that is a real answer for a model Bambu publishes none for, and
            # re-fetching it on every poll would hammer Bambu's endpoint for nothing.
            #
            # A TOO-SHORT HMS TABLE IS NEVER A REAL ANSWER, and believing one cost the user a morning. His cache for 039
            # held ONE hms entry and ZERO error entries in 174 bytes, against the 2,257 and 536 the endpoint actually
            # serves. It was version-2 and recent, so every clause above was satisfied and it was never re-fetched -- so
            # `12008006` reached his phone as raw hex while the text for it sat one HTTP call away. `device_hms` is the
            # REQUIRED table (see TABLES); a model with none of it is a model we failed to read, not a model Bambu
            # publishes nothing for. The asymmetry with the error table above is deliberate and is the whole point:
            # empty-and-optional is an answer, empty-and-required is a failure wearing an answer's clothes.
            #
            # CORRECTION, SAME DAY: the guard first written for that incident tested `not held.hms`, i.e.
            # EMPTY, and the table it was written from held ONE row -- so it did not catch its own incident.
            # The floor is now MIN_PLAUSIBLE_HMS_ROWS.
            #
            # IN-MEMORY AND ON-DISK CAN DISAGREE, and the disk can be the right one: a hub that loaded a bad
            # file keeps it for ever (`_held` only reads the disk for a prefix it has never held), even after
            # something else replaces the file with a good one. So before paying for a fetch, look at the
            # disk again. That is the first half of the recovery; the fetch is the second.
            #
            # HOW THIS IS BOUNDED. `_short_confirmed` is filled when a fetch SUCCEEDS and returns a short
            # table, and a prefix in it skips this whole block. So a model with a genuinely small table costs
            # one fetch per process and then stops. While fetches FAIL the existing back-off above returns
            # first, so the cost is the same one attempt per RETRY_AFTER_FAILURE_S that every other failure
            # pays. The re-read is a single small file read inside that same window.
            if (held is not None and len(held[1].hms) < MIN_PLAUSIBLE_HMS_ROWS
                    and prefix not in self._short_confirmed):
                before = len(held[1].hms)
                self._load_disk(prefix)
                held = self._tables.get(prefix)
                if held is not None and len(held[1].hms) >= MIN_PLAUSIBLE_HMS_ROWS:
                    log.warning("model %s: the HMS table held in memory had %d rows but the cache file has "
                                "%d; using the file", prefix, before, len(held[1].hms))
                else:
                    return True
            return (held is None or now - held[0] > CACHE_TTL_S
                    or prefix in self._legacy)

    def refresh(self, prefix: str) -> bool:
        """Blocking: call from a thread. A failure keeps whatever tables are already held (even stale ones)."""
        try:
            tables = self._fetch(prefix)
        except Exception as e:  # noqa: BLE001 -- any failure means "no pretty text", never "no alert"
            with self._lock:
                self._failed_at[prefix] = self._clock()
            log.warning("could not fetch the HMS table for model %s (%s: %s); retrying in %d s",
                        prefix, type(e).__name__, e, RETRY_AFTER_FAILURE_S)
            return False
        now = self._clock()
        short = len(tables.hms) < MIN_PLAUSIBLE_HMS_ROWS
        with self._lock:
            held = self._tables.get(prefix)
            if short and held is not None and len(held[1].hms) > len(tables.hms):
                # Bambu answered with LESS than we already hold, and less than a real table. That is a
                # degraded response, not news; replacing a bigger table with it would be the poisoning
                # this module exists to stop, arriving by the other door.
                self._failed_at[prefix] = now
                log.warning("model %s: the fetched HMS table has %d rows against %d held; keeping what is "
                            "held", prefix, len(tables.hms), len(held[1].hms))
                return False
            self._tables[prefix] = (now, tables)
            self._failed_at.pop(prefix, None)
            self._legacy.discard(prefix)    # it has both tables now, whatever the old file held
            if short:
                self._short_confirmed.add(prefix)
            else:
                self._short_confirmed.discard(prefix)
        if short:
            # BELIEVED IN MEMORY, NEVER WRITTEN TO DISK. A short table on disk is the exact artefact that blinded the
            # user's hub: the next process, or a differently-configured one, would load it as if it were a real
            # answer. The cost of not persisting is one fetch per hub start for a model that genuinely publishes this
            # little, which is the bound described in `needs_refresh`.
            log.warning("model %s: the fetched HMS table has only %d rows (floor %d); using it for this run "
                        "but not saving it", prefix, len(tables.hms), MIN_PLAUSIBLE_HMS_ROWS)
            return True
        try:
            f = self._cache_file(prefix)
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            # `entries` keeps its name so a file written here is still readable by the older code, which
            # looked for exactly that key. `version` is what tells a future read that `errors` was
            # considered -- see `_load_disk`.
            tmp.write_text(json.dumps({"fetched_at": now, "version": CACHE_VERSION,
                                       "entries": tables.hms, "errors": tables.errors}))
            tmp.replace(f)
        except OSError:
            pass                       # cache is best-effort; the in-memory tables still serve
        return True


SEVERITY_LABEL = {1: "Fatal fault", 2: "Serious problem", 3: "Worth knowing", 4: "For information"}


def alert_text(sev: int, hid: str, meaning: str | None) -> str:
    """The sentence the customer reads. Severity leads; Bambu's own words follow; no meaning is ever guessed."""
    label = SEVERITY_LABEL.get(sev, "Printer message")
    if meaning:
        return f"{label}: {meaning}"
    return (f"{label}: the printer reported a health message that PrinterPilot has no description for "
            f"(code {hid}). The printer's screen will say more.")


def error_code(code: int) -> str:
    """A `print_error` integer as the 8-character key Bambu's error table uses.

    The printer reports this field as a plain integer -- 83918935 on a Bambu A1 -- and the table is keyed on its
    hex. That conversion being missing is the whole of why nothing was ever looked up.
    """
    return f"{code & 0xFFFFFFFF:08X}"


def error_message(code: int, meaning: str | None) -> str:
    """The sentence the customer reads for a `print_error`. Never a bare code, with or without a meaning.

    the user does not read code and neither do his customers, so neither branch here hands over a number and
    stops. With Bambu's words, the words ARE the message and the code stays out of the sentence -- it is still on
    the alert's `id` for anyone diagnosing. Without them, the message says the three things we honestly know: that
    the printer reported a problem, what it called it, and that we have no text for it. Saying "we could not look
    it up" is not the same as saying nothing, and it is not the same as pretending to know
    """
    if meaning:
        return f"The printer reported a problem: {meaning}"
    return (f"The printer reported a problem and called it {error_code(code)}. PrinterPilot has no "
            f"description for that code, so the printer's own screen will say more than this can.")


__all__ = ["HmsDescriptions", "Tables", "ecode", "error_code", "error_message", "serial_prefix",
           "alert_text", "http_fetch"]
