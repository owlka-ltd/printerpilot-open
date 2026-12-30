from __future__ import annotations

from .base import BadArgs, Driver, DriverError, PrinterOffline, Unsupported
from .bambu import BambuDriver
from .moonraker import MoonrakerDriver
from .stubs import (AnycubicDriver, CrealityDriver, ElegooDriver, FlashforgeDriver, OctoPrintDriver,
                    PrusaLinkDriver, Snapmaker2Driver)

DRIVERS: dict[str, type[Driver]] = {
    "moonraker": MoonrakerDriver,
    "bambu": BambuDriver,
    "creality": CrealityDriver,
    "elegoo": ElegooDriver,
    "prusalink": PrusaLinkDriver,
    "flashforge": FlashforgeDriver,
    "anycubic": AnycubicDriver,
    "octoprint": OctoPrintDriver,
    "snapmaker2": Snapmaker2Driver,
}


def driver_for(family: str) -> type[Driver]:
    try:
        return DRIVERS[family]
    except KeyError:
        raise DriverError(f"unknown printer family {family!r}") from None


__all__ = ["DRIVERS", "driver_for", "Driver", "DriverError", "Unsupported", "BadArgs", "PrinterOffline",
           "MoonrakerDriver", "BambuDriver"]
