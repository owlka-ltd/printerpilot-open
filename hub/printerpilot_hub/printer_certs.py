"""Which certificate each Bambu printer shows, remembered from the first connection (trust on first use).

A Bambu printer's certificate is signed by nobody the hub could check, so the hub accepts any. What it CAN do is remember
the one it met first and say so when a different one answers. Remembered per serial number and per service (status, files,
camera), because nothing promises that a printer shows the same one on every port.

IT TELLS, IT DOES NOT BLOCK, deliberately. A changed certificate is normally a firmware update, a reset or a replaced
board, and losing sight of a running print is worse than the thing being guarded against. So a change is logged, shown as
a note on the printer's page, and nothing is refused. The note goes when the printer shows the old certificate again,
when its access code is entered again (`forget`), or `SETTLE_S` after the new one appeared, whether or not the printer has
connected again by then.
Nothing here ever raises into a printer connection.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger("printerpilot.printercerts")

SETTLE_S = 7 * 24 * 3600
NOTE_ID = "printer-certificate-changed"
NOTE_TEXT = ("This printer's security certificate has changed since PrinterPilot first connected to it. That is normal after "
             "a firmware update, a factory reset or a repair, and you need do nothing: this note goes away by itself after "
             "a week. If none of those happened, check that the address in this printer's settings is really your printer, "
             "then enter its access code again.")


class PrinterCerts:
    def __init__(self, path: Path | None = None, clock=time.time):
        self._path, self._clock = path, clock
        self._lock = threading.Lock()              # the MQTT thread, the file threads and the event loop all come here
        self._doc: dict[str, Any] | None = None

    @property
    def path(self) -> Path:
        return self._path or paths.printer_certs_path()

    def _load(self) -> dict[str, Any]:
        if self._doc is None:
            try:
                doc = json.loads(self.path.read_text())
                self._doc = doc if isinstance(doc, dict) else {}
            except FileNotFoundError:
                self._doc = {}
            except (OSError, ValueError) as e:
                log.error("%s cannot be read (%s): every printer's certificate is learned afresh", self.path, type(e).__name__)
                self._doc = {}
        return self._doc

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._doc, indent=1, sort_keys=True))
        os.replace(tmp, self.path)

    def note(self, serial: str, service: str, sock: Any) -> None:
        """A TLS connection to this printer has just been made; `sock` is anything with `getpeercert`."""
        try:
            der = sock.getpeercert(binary_form=True)
            if serial and der:
                self._note(serial, service, hashlib.sha256(der).hexdigest())
        except Exception as e:                       # noqa: BLE001 -- see the module docstring: never into a connection
            log.warning("could not check the certificate of %s (%s): %s", serial, service, type(e).__name__)

    def _note(self, serial: str, service: str, seen: str) -> None:
        now = self._clock()
        with self._lock:
            mine = self._load().setdefault(serial, {})
            pin = mine.get(service)
            if not isinstance(pin, dict) or not pin.get("sha256"):
                mine[service] = {"sha256": seen, "since": now}
                log.info("%s: remembered its %s certificate %s", serial, service, seen[:16])
            elif seen == pin["sha256"]:
                if pin.pop("changed", None) is None:
                    return
                log.warning("%s: its original %s certificate is back", serial, service)
            else:
                changed = pin.get("changed")
                if not changed or changed.get("sha256") != seen:
                    pin["changed"] = {"sha256": seen, "at": now}
                    log.error("%s: its %s certificate CHANGED from %s to %s. Still connected; the printer's page says so",
                              serial, service, pin["sha256"][:16], seen[:16])
                elif now - changed["at"] >= SETTLE_S:
                    mine[service] = {"sha256": seen, "since": now}
                    log.warning("%s: its new %s certificate has settled and is now the remembered one", serial, service)
                else:
                    return
            self._save()

    def changed(self, serial: str) -> bool:
        now = self._clock()
        with self._lock:
            mine = self._load().get(serial)
            return isinstance(mine, dict) and any(isinstance(p, dict) and p.get("changed") and now - p["changed"]["at"] < SETTLE_S
                                                  for p in mine.values())

    def forget(self, serial: str) -> None:
        """The customer has entered this printer's access code again: whatever answers next is the printer they mean."""
        with self._lock:
            if self._load().pop(serial, None) is None:
                return
            try:
                self._save()
            except OSError as e:
                log.error("could not save %s (%s)", self.path, type(e).__name__)


_STORES: dict[Path, PrinterCerts] = {}


def store() -> PrinterCerts:
    """The one store for this data folder (a test that moves the folder gets its own)."""
    return _STORES.setdefault(paths.printer_certs_path(), PrinterCerts(paths.printer_certs_path()))
