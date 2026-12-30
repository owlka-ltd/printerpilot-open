"""Test doubles. No test in this suite ever talks to a real printer."""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

from printerpilot_hub.drivers.base import Driver, DriverError, PrinterOffline
from printerpilot_hub.drivers.moonraker import MoonrakerDriver


SV08_OBJECTS = {"gcode_macro CANCEL_PRINT", "gcode_macro CANCEL_PRINT_CONFIRMED", "gcode_macro mainled_on",
                "gcode_macro mainled_off", "output_pin main_led", "fan_generic fan0", "extruder", "heater_bed", "exclude_object"}
U1_OBJECTS = {"gcode_macro CANCEL_PRINT", "led cavity_led", "fan_generic fan0", "print_task_config",
              "extruder", "heater_bed", "exclude_object"}
PRESETS = {"sv08-max": ("Sovol", "SV08 Max", SV08_OBJECTS), "u1": ("Snapmaker", "U1", U1_OBJECTS)}


class FakeDriver(Driver):
    """A driver whose commands_for() is the REAL Moonraker form builder, so executor tests exercise
    driver + safety profile together. printer ids sv08-max / u1 get those models' profiles."""
    family = "moonraker"
    validated = True

    def __init__(self, pid="sv08-max", state="printing", host="fake.local", caps=None, persistent=False,
                 family="moonraker"):
        brand, model, objs = PRESETS.get(pid, ("Fake", "F1", SV08_OBJECTS))
        super().__init__({"id": pid, "family": family, "name": pid, "brand": brand, "model": model,
                          "shape": "corexy_enclosed", "colour": "#111111"}, host)
        self._forms = MoonrakerDriver({"id": pid, "family": "moonraker"}, host)
        self._forms._objects_list = set(objs)
        self.state = state
        self.sent: list[tuple[str, dict]] = []
        self.fail_send: Exception | None = None
        self._caps = caps or ["status", "camera", "files", "pause", "resume", "stop", "speed", "fans", "temps",
                              "light", "start", "calibrate", "gcode_console", "jog", "extrude"]
        self.persistent_camera = persistent
        self.frames: list[bytes] = [b"\xff\xd8frame0\xff\xd9"]
        self.stream_connections = 0
        self.snapshots = 0
        self.camera_ok = True
        self.bed_target = 60.0

    def commands_for(self, action, args):
        if action == "start":
            return [f"HTTP_PRINT_START FILE={args.get('file')}"]
        return self._forms.script_for(action, args)

    async def connect(self, creds=None):
        return None

    async def close(self):
        return None

    @property
    def capabilities(self):
        return list(self._caps)

    async def current_state(self) -> str:
        return self.state

    async def status(self) -> dict[str, Any]:
        p = self._blank()
        p["online"] = self.state != "offline"
        p["state"] = self.state
        p["cameras"] = self.cameras()
        # A print on a real printer has its bed on; a resume is refused when it is not.
        if self.state in ("printing", "paused"):
            p["temps"]["bed"] = {"current": self.bed_target, "target": self.bed_target}
        # Set `live_alerts` on the instance to have the driver report them, as a real driver does
        # from the printer's current payload. Moved here from `ReadFake` in test_parity_server.py
        # (which kept its own identical override) so any fake can exercise the alert lifecycle.
        p["alerts"] = list(getattr(self, "live_alerts", []))
        return p

    def cameras(self):
        return [self.camera_entry(self.identity["id"] + "-cam", "Cam")]

    async def capability_check(self):
        return {"tier": "full", "capabilities": self.capabilities, "checks": []}

    async def camera_snapshot(self, camera_id: str) -> bytes:
        self.snapshots += 1
        if not self.camera_ok:
            raise DriverError("camera down")
        return self.frames[-1]

    async def camera_stream(self, camera_id: str) -> AsyncIterator[bytes]:  # type: ignore[override]
        self.stream_connections += 1
        i = 0
        while True:
            yield b"\xff\xd8" + str(i).encode() + b"\xff\xd9"
            i += 1
            await asyncio.sleep(0.01)

    async def send(self, action, args):
        if self.fail_send:
            raise self.fail_send
        self.sent.append((action, dict(args)))
        return {"ok": True}


class ManagedFake(FakeDriver):
    """Constructor shape the Manager uses: (identity, host, options)."""

    def __init__(self, identity, host, options=None):
        super().__init__(identity["id"], "idle", host)
        self.identity.update(identity)


class OfflineDriver(FakeDriver):
    async def current_state(self) -> str:
        raise PrinterOffline("down", "plug it in")
