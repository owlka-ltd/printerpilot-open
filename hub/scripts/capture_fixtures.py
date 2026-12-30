#!/usr/bin/env python3
"""Capture READ-ONLY status fixtures from real printers and scrub serials / IPs / hostnames.

Moonraker: HTTP GET only. Bambu: MQTT subscribe + the single `pushall` request on connect.
No command, G-code, upload or deletion is ever sent.

  PP_SV08_HOST=...  PP_U1_HOST=...  python scripts/capture_fixtures.py [sv08|u1|a1 ...]

Bambu host/serial are read from $PP_CREDENTIALS_FILE (a small Python file of your own) at runtime and the access code from the macOS
Keychain (service printer-credentials). Nothing secret is written: output is scrubbed before it is saved.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from printerpilot_hub.drivers.bambu import BambuDriver  # noqa: E402
from printerpilot_hub.drivers.moonraker import WANTED_OBJECTS  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
# NO FIXTURE THIS SCRIPT WRITES CAN EXERCISE THE PRINT-IDENTITY PATH, and that is a consequence of this list.
# `task_id`, `subtask_id`, `project_id` and `profile_id` are zeroed below -- each value becomes a string of zeros
# of the same length -- so a real nine-digit Bambu cloud task id is saved as "000000000", which
# `print_identity.bambu_identity` correctly reads as NO id. A Bambu fixture is therefore always on the
# no-identity path however the printer was printing when it was captured. Do not "fix" that by faking an id into
# a fixture: it would make the fixture lie about the machine. Pass an inline dict for the strong path instead.
# Pinned by `test_the_a1_fixture_is_deliberately_the_no_identity_case`, which explains it in full.
SENSITIVE_KEYS = {"sn", "tray_uuid", "tag_uid", "uuid", "project_id", "task_id", "subtask_id", "profile_id",
                  "ssid", "dev_id", "device_id", "mac", "wifi_ssid", "hostname", "ip", "user_id", "chip_id"}


def scrub(obj, extra: dict[str, str]):
    """Recursively replace secrets. `extra` maps literal strings (serial, hostnames) to placeholders."""
    if isinstance(obj, dict):
        return {k: ("0" * len(str(v)) if k in SENSITIVE_KEYS and isinstance(v, (str, int)) and v not in ("", 0) else scrub(v, extra))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v, extra) for v in obj]
    if isinstance(obj, str):
        for lit, rep in extra.items():
            if lit:
                obj = obj.replace(lit, rep).replace(lit.lower(), rep).replace(lit.upper(), rep)
        obj = re.sub(r"/home/[A-Za-z0-9_]+/", "/home/user/", obj)
        return IP_RE.sub("0.0.0.0", obj)
    return obj


async def capture_moonraker(name: str, host: str) -> None:
    base = f"http://{host}:7125"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
        async def get(path):
            async with s.get(base + path) as r:
                return (await r.json())["result"]
        info = await get("/printer/info")
        lst = await get("/printer/objects/list")
        names = [o for o in WANTED_OBJECTS if o in lst["objects"]]
        q = "&".join(quote(o) for o in names)
        status = (await get(f"/printer/objects/query?{q}"))["status"]
        fname = (status.get("print_stats") or {}).get("filename") or ""
        meta = {}
        if fname:
            try:
                meta = await get(f"/server/files/metadata?filename={quote(fname)}")
            except Exception:
                pass
        try:
            cams = await get("/server/webcams/list")
        except Exception:
            cams = {"webcams": []}
    extra = {host: "printer.local", info.get("hostname", ""): "printer-host"}
    macros = [o for o in lst["objects"] if o.startswith("gcode_macro")]
    doc = {"info": info, "objects": [o for o in lst["objects"] if not o.startswith("gcode_macro") and not o.startswith("tmc")],
           "macros": macros, "status": status, "metadata": {k: meta.get(k) for k in ("layer_count", "thumbnails", "estimated_time", "filament_weight_total") if k in meta},
           "webcams": cams}
    path = OUT / f"moonraker_{name}.json"
    path.write_text(json.dumps(scrub(doc, extra), indent=1, sort_keys=True))
    print("wrote", path)


def _creds() -> tuple[str, str, str]:
    spec = importlib.util.spec_from_file_location("pp_credentials", Path(os.environ.get("PP_CREDENTIALS_FILE", "credentials.py")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    code = subprocess.run(["security", "find-generic-password", "-s", "printer-credentials", "-a",
                           "BAMBU_ACCESS_CODE", "-w"], capture_output=True, text=True).stdout.strip()
    return mod.BAMBU_IP, mod.BAMBU_SERIAL, code


async def capture_bambu() -> None:
    host, serial, code = _creds()
    d = BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, host, {"serial": serial})
    await d.connect({"access_code": code, "serial": serial})
    await asyncio.sleep(3)  # let a few deltas arrive
    state = d.snapshot_state()
    await d.close()
    doc = scrub({"print": state}, {serial: "SERIAL000000000", host: "printer.local"})
    path = OUT / "bambu_a1.json"
    path.write_text(json.dumps(doc, indent=1, sort_keys=True))
    print("wrote", path)


async def main(which: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if "sv08" in which:
        await capture_moonraker("sv08", os.environ["PP_SV08_HOST"])
    if "u1" in which:
        await capture_moonraker("u1", os.environ["PP_U1_HOST"])
    if "a1" in which:
        await capture_bambu()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or ["sv08", "u1", "a1"]))
