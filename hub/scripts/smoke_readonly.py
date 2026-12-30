#!/usr/bin/env python3
"""Live READ-ONLY smoke test against the three real printers.

Sends nothing that changes a printer: Moonraker GET + websocket subscribe, Bambu MQTT subscribe plus the
single `pushall` request on connect, and camera snapshots. `send()` is never called.

  PP_SV08_HOST=<host> PP_U1_HOST=<host> hub/.venv/bin/python hub/scripts/smoke_readonly.py

Moonraker hosts come from the environment (no LAN addresses live in the repo). The Bambu host and
serial come from $PP_CREDENTIALS_FILE (a small Python file of your own) and the access code from the Keychain (service printer-credentials),
all read at runtime. Secrets, serials and addresses are masked in the output.
"""
from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from printerpilot_hub import analytics as analytics_mod  # noqa: E402
from printerpilot_hub.drivers.bambu import BambuDriver  # noqa: E402
from printerpilot_hub.drivers.base import DriverError  # noqa: E402
from printerpilot_hub.drivers.moonraker import MoonrakerDriver  # noqa: E402
from printerpilot_hub.models import validate_printer  # noqa: E402
from printerpilot_hub.safety import Profiles  # noqa: E402

IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def mask(s: str, *secrets: str) -> str:
    for x in secrets:
        if x:
            s = s.replace(x, "<redacted>")
    return IP_RE.sub("<ip>", s)


def bambu_creds() -> tuple[str, str, str]:
    spec = importlib.util.spec_from_file_location("pp_credentials", Path(os.environ.get("PP_CREDENTIALS_FILE", "credentials.py")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    code = subprocess.run(["security", "find-generic-password", "-s", "printer-credentials", "-a",
                           "BAMBU_ACCESS_CODE", "-w"], capture_output=True, text=True).stdout.strip()
    return mod.BAMBU_IP, mod.BAMBU_SERIAL, code


async def summarise(drv, hidden: tuple[str, ...]) -> dict:
    p = await drv.status()
    cam = "no camera listed"
    if p["cameras"]:
        try:
            jpeg = await drv.camera_snapshot(p["cameras"][0]["id"])
            is_jpeg = jpeg[:2] == b"\xff\xd8"
            cam = f"frame fetched: {len(jpeg)} bytes, JPEG={is_jpeg}"
        except DriverError as e:
            cam = f"NO frame ({mask(e.reason, *hidden)})"
        except Exception as e:  # smoke must report, not crash
            cam = f"NO frame ({type(e).__name__})"
    j = p["job"]
    print(f"--- {p['id']} ({p['brand']} {p['model']}, family={p['family']}, shape={p['shape']})")
    print(f"    online={p['online']} state={p['state']} tier={p['tier']}")
    print(f"    capabilities: {', '.join(p['capabilities'])}")
    if j:
        print(f"    job: {mask(j['file'], *hidden)}  progress={j['progress']:.1%}  layer {j['layer']}/{j['total_layers']}"
              f"  eta={j['eta_at']}  tools={j['tools_used']}  plastic_g={j['plastic_g']}")
    else:
        print("    job: none")
    t = p["temps"]
    print("    temps: nozzles " + ", ".join(f"{n['id']}={n['current']}/{n['target']}" for n in t["nozzles"])
          + f"; bed {t['bed']['current']}/{t['bed']['target']}; chamber {t['chamber']}")
    if p["materials"]:
        print("    materials: " + ", ".join(
            f"[slot {m['slot']} {m['colour_hex']} {m['type']}{' *' if m['active'] else ''}"
            f" rem={m['remaining_pct']}]" for m in p["materials"]))
    for a in p["alerts"]:
        print(f"    alert[{a['level']}]: {a['text']}")
    print(f"    camera: {cam}")
    extras = {k: p[k] for k in ("speed_factor", "live_velocity", "mcu_temp", "host_temp", "speed_level") if k in p}
    print(f"    extras: {extras or 'none'}; fans: " + ", ".join(
        f"{f['name']}={f['pct']}%{'' if f['controllable'] else ' (ro)'}" for f in p.get("fans", [])))
    if j:
        print(f"    eta fields: method={j.get('eta_method')} elapsed_s={j.get('elapsed_s')} "
              f"remaining_s={j.get('remaining_s')} eta_str={j.get('eta_str')} confidence={j['eta_confidence']}")
    # Which universal actions would pass unconfirmed mid-print? (pure: commands_for builds forms, sends nothing)
    prof = Profiles().for_printer(drv.identity)
    ok, carded = [], []
    for act, a in (("pause", {}), ("resume", {}), ("stop", {}), ("speed", {"pct": 100}), ("flow", {"pct": 100}),
                   ("fan", {"name": "part" if p["family"] == "bambu" else "fan0", "pct": 50}),
                   ("light", {"on": True})):
        try:
            (ok if prof.check(act, drv.commands_for(act, a)).allowed else carded).append(act)
        except Exception:
            pass   # not supported by this driver
    print(f"    safety profile: model={prof.model or 'family only'}; unconfirmed mid-print: {ok}; card: {carded}")
    # Parity actions: every one must be a card mid-print (pure, nothing sent).
    from printerpilot_hub.executor import classify
    carded = []
    for act, a in (("jog", {"axis": "X", "distance": 5}), ("home", {"axes": "ALL"}), ("extrude", {"length": 5, "speed": 5}),
                   ("exclude_object", {"names": ["A"]})):
        try:
            forms = drv.commands_for(act, a)
        except Exception:
            continue
        carded.append(f"{act}:{'card' if classify(prof, act, a, forms, 'printing').needs_token else 'PASSES'}")
    print(f"    parity actions mid-print: {carded or 'not supported by this driver'}")
    errs = validate_printer(p)
    print(f"    contract check: {'OK' if not errs else errs}")
    return p


async def parity_reads(drv, hidden: tuple[str, ...]) -> None:
    """Read-only parity endpoints against a Moonraker printer: GET only."""
    try:
        objs = await drv.print_objects()
        print(f"    objects: bed {objs['bed']['width']}x{objs['bed']['height']}, {len(objs['objects'])} objects, "
              f"current={objs['current_object']}, excluded={len(objs['excluded'])}")
        files = await drv.list_files()
        print(f"    files: {len(files)} listed; newest {mask(files[0]['name'], *hidden) if files else '-'}")
        if files:
            m = await drv.file_metadata(files[0]["path"])
            print(f"    metadata: estimated_time_s={m['estimated_time_s']} weight_g={m['filament_weight_g']} "
                  f"layer_height={m['layer_height']} slicer={m['slicer']} thumbnail={'yes' if m['thumbnail_url'] else 'no'}")
        hist = await drv.job_history(20)
        print(f"    jobs: {len(hist)} finished; statuses {sorted({h['status'] for h in hist})}")
    except Exception as e:
        print(f"    parity reads FAILED: {type(e).__name__}: {mask(str(e), *hidden)}")


async def daemon_overlay(p: dict, ident: dict) -> None:
    src = analytics_mod.DaemonSource()
    block = await src.for_printer(ident)
    a = await src.analytics(ident)
    analytics_mod.overlay(p, block)
    j = p.get("job") or {}
    print(f"    daemon: {'found' if block else 'no data'}; eta_history={len(a['eta_history'])} "
          f"speed_graph={len(a['speed_graph'])}; job eta_method={j.get('eta_method')} eta_str={j.get('eta_str')} "
          f"alpha={p.get('alpha')}")


async def main() -> int:
    failures = 0
    jobs = []
    if os.environ.get("PP_SV08_HOST"):
        jobs.append(("sv08-max", "moonraker", "Sovol", "SV08 Max", "corexy_enclosed", os.environ["PP_SV08_HOST"], None))
    if os.environ.get("PP_U1_HOST"):
        jobs.append(("u1", "moonraker", "Snapmaker", "U1", "toolchanger", os.environ["PP_U1_HOST"], None))
    for pid, fam, brand, model, shape, host, _ in jobs:
        drv = MoonrakerDriver({"id": pid, "family": fam, "brand": brand, "model": model, "shape": shape,
                               "name": model}, host)
        try:
            await drv.connect(None)
            for _ in range(50):  # give the websocket subscription up to 5 s to come up
                if drv._ws_ok:
                    break
                await asyncio.sleep(0.1)
            pr = await summarise(drv, (host,))
            await parity_reads(drv, (host,))
            await daemon_overlay(pr, drv.identity)
            await asyncio.sleep(2.5)  # prove live deltas keep arriving over the socket
            print(f"    transport: {'websocket subscribe (live deltas)' if drv._ws_ok else 'HTTP poll fallback'}"
                  f"{'; last error: ' + drv.last_error if drv.last_error else ''}")
        except Exception as e:
            failures += 1
            print(f"--- {pid}: FAILED {type(e).__name__}: {mask(str(e), host)}")
        finally:
            await drv.close()
    try:
        host, serial, code = bambu_creds()
        drv = BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1",
                           "shape": "bedslinger", "name": "A1"}, host, {"serial": serial})
        try:
            await drv.connect({"access_code": code, "serial": serial})
            pr = await summarise(drv, (host, serial, code))
            await daemon_overlay(pr, drv.identity)
            if os.environ.get("PP_SMOKE_FTPS"):   # off by default: a login to a printing printer's file service
                files = await drv.list_files()
                print(f"    files (FTPS): {len(files)} job files listed")
        except Exception as e:
            failures += 1
            print(f"--- a1: FAILED {type(e).__name__}: {mask(str(e), host, serial, code)}")
        finally:
            await drv.close()
    except Exception as e:
        failures += 1
        print(f"--- a1: could not load credentials ({type(e).__name__})")
    print("SMOKE DONE, failures:", failures)
    return failures


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()) and 1)
