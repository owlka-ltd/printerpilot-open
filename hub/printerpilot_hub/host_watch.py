"""IS THE PRINTER'S OWN COMPUTER HEADING FOR A SHUTDOWN? Watched for printers with an eddy-current bed sensor (SV08 Max).

WHY. A bed scan that FAILS can leave Sovol's Klipper reading the bed sensor for ever: 250 readings a
second, all kept. The next print then runs with a small freeze every few minutes, each longer than the last, until one is
long enough for the main board to switch everything off ("will exceed max_duration", hours into a print). The hub had every sign of it from the first minute and said nothing. This is the hub's own look-out;
it needs nothing installed on the printer.

WHAT IT SAYS, and it only ever SAYS things or refuses a start; it sends nothing to a printer:
  * after a failed bed scan: restart the printer before the next print. Klipper forgets the sensor on a restart. The
    printer's own `eddy_guard` saying "nothing is reading the sensor" is direct proof, and then a start is not refused.
  * during a print: the bed sensor is still running (`TRAFFIC_MINUTES` in a row over `TRAFFIC_B_S`), or the printer's
    computer keeps freezing (`eddy_guard`'s counts since this print began). Once warned, it stands until the print ends.

MEASURED on an SV08 Max toolhead board, from its saved logs (bytes read per second): idle 83-140, healthy prints
247-328, prints with the sensor left on 1,666-1,797. A real scan reads as fast but lasts about 100 seconds.

THREAT MODEL: accidents. Pure bookkeeping: the driver feeds it the objects it already holds.
"""
from __future__ import annotations

import re
from typing import Any

EDDY_PREFIX = "probe_eddy_current"
SENSOR_MCU = "mcu extra_mcu"            # the SV08 Max's toolhead board, which carries the bed sensor
GUARD = "eddy_guard"                    # an optional Klipper module on the printer; absent is fine
TRAFFIC_B_S = 1000.0
TRAFFIC_MINUTES = 5
MINUTE_S = 60.0
GAP_S = 150.0                           # a sample gap longer than this proves nothing about the time between
SLOW_GC_LIMIT = 3                       # freezes over half a second from full memory clean-ups, in one print
LONG_FREEZE_S = 1.0                     # one this long is already near what stops the printer
FREEZE_LIMIT = 5                        # freezes over half a second of any kind, in one print

SCAN_ALERT_ID, SCAN_KIND = "scan-failed", "scan_failed"
STRAIN_PREFIX, STRAIN_KIND = "host-strain", "host_strain"
#: Klipper's words for a scan that lost the sensor ("probe_eddy_current sensor not in valid range").
_SCAN_FAILED = re.compile(r"probe_eddy_current|eddy.*(?:not in valid range|sensor error)", re.I)

SCAN_TEXT = ("The bed scan failed, and the bed sensor may still be running. Restart the printer before the next print: "
             "left running, it can make the printer shut itself down hours into a print.")
START_REASON = "The last bed scan failed, and the bed sensor may still be running. Nothing was sent."
START_FIX = "Restart the printer first, then start the print again."
SENSOR_TEXT = ("The bed sensor is still running during this print. That slows the printer's own computer more every hour, "
               "and it has made this printer shut itself down before. Keep an eye on this print, and restart the printer "
               "when it ends.")
FREEZE_TEXT = ("The printer's own computer keeps freezing for a moment during this print. That has made this printer shut "
               "itself down before. Keep an eye on this print, and restart the printer when it ends.")


def is_scan_failure(text: Any) -> bool:
    return bool(_SCAN_FAILED.search(str(text or "")))


def sensor_stopped(guard: Any) -> bool:
    """The printer itself says nothing is reading the bed sensor. Anything missing or odd is not proof."""
    return isinstance(guard, dict) and guard.get("streaming") is False and guard.get("clients") == 0


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


class HostWatch:
    def __init__(self) -> None:
        self.scan_failed = False
        self._old_state = False          # the failure in the held print_stats is over (a restart, or proof) and not a new one
        self._bytes: int | None = None   # the board's byte counter when last seen: it only falls when Klipper restarts
        self._print: tuple[str, float] | None = None      # (file, print clock when last seen)
        self._base: dict[str, int] = {}
        self._minute: tuple[float, int] | None = None     # the last once-a-minute sample
        self._busy = 0                   # minutes in a row over TRAFFIC_B_S
        self._warned: str | None = None

    # ---- what happened ----------------------------------------------------------------------------
    def console(self, line: Any) -> None:
        """A line the printer said. "!!" is Klipper's mark for an error; a scan run by hand reports nowhere else."""
        if str(line or "").startswith("!!") and is_scan_failure(line):
            self.scan_failed = True

    def restarted(self) -> None:
        self.scan_failed, self._old_state = False, True
        self._bytes = None
        self._new_print(None)

    def _new_print(self, key: tuple[str, float] | None) -> None:
        self._print, self._base, self._minute, self._busy, self._warned = key, {}, None, 0, None

    def observe(self, objects: dict[str, Any], now: float) -> None:
        """One status read. `now` is a monotonic clock."""
        read = _int(((objects.get(SENSOR_MCU) or {}).get("last_stats") or {}).get("bytes_read"))
        if read is not None:
            if self._bytes is not None and read < self._bytes:
                self.restarted()         # a restart whose notice the hub missed
            self._bytes = read
        ps = objects.get("print_stats") or {}
        failed = ps.get("state") == "error" and is_scan_failure(ps.get("message"))
        if not failed:
            self._old_state = False
        elif not self._old_state:
            self.scan_failed = True
        if self.scan_failed and sensor_stopped(objects.get(GUARD)):
            self.scan_failed, self._old_state = False, failed     # proven stopped: this failure is over
        if ps.get("state") not in ("printing", "paused"):
            self._new_print(None)
            return
        clock = ps.get("total_duration")
        clock = float(clock) if isinstance(clock, (int, float)) else 0.0
        name = str(ps.get("filename") or "")
        if self._print is None or self._print[0] != name or clock + 5 < self._print[1]:
            self._new_print((name, clock))
        self._print = (name, clock)
        self._traffic(read, now)
        self._freezes(objects.get(GUARD))

    def _traffic(self, read: int | None, now: float) -> None:
        if read is None:
            return
        if self._minute is None or now - self._minute[0] > GAP_S:
            self._minute, self._busy = (now, read), 0
            return
        at, was = self._minute
        if now - at < MINUTE_S:
            return
        self._busy = self._busy + 1 if (read - was) / (now - at) > TRAFFIC_B_S else 0
        self._minute = (now, read)
        if self._busy >= TRAFFIC_MINUTES:
            self._warned = SENSOR_TEXT

    def _freezes(self, guard: Any) -> None:
        if not isinstance(guard, dict):
            return
        slow, any_ = _int(guard.get("slow_gc_count")), _int(guard.get("freeze_count"))
        if slow is None or any_ is None:
            return
        if not self._base:
            self._base = {"slow": slow, "any": any_}
            return
        d_slow, d_any = slow - self._base["slow"], any_ - self._base["any"]
        last = guard.get("full_gc_last")
        long_one = d_slow > 0 and isinstance(last, (int, float)) and last >= LONG_FREEZE_S
        if d_slow >= SLOW_GC_LIMIT or long_one or d_any >= FREEZE_LIMIT:
            self._warned = self._warned or FREEZE_TEXT

    # ---- what to say --------------------------------------------------------------------------------
    def alerts(self, objects: dict[str, Any], at: str) -> list[dict[str, Any]]:
        out = []
        if self.scan_failed:
            out.append({"id": SCAN_ALERT_ID, "at": at, "level": "error", "kind": SCAN_KIND, "text": SCAN_TEXT})
        if self._warned:
            out.append({"id": STRAIN_PREFIX, "at": at, "level": "warn", "kind": STRAIN_KIND, "text": self._warned})
        return out
