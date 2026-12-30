"""A fake Bambu Lab A1 on 127.0.0.1 that the hub's REAL `BambuDriver` talks to unmodified: MQTT 3.1.1 over TLS (the
printer's report + request topics), implicit FTPS (its SD card) and the port-6000 JPEG camera.

The driver dials fixed ports (8883, 990, 6000). Those are redirected to this fake's ports by `netguard` inside the
workshop hub's process, so nothing in the driver changes. TLS uses a self-signed certificate made for this run; the driver
does not verify a printer's certificate (real printers carry one no client can check).

The report starts from the hub's recorded A1 fixture (`hub/tests/fixtures/bambu_a1.json`) and keeps a small state machine:
pause -> PAUSE, resume -> RUNNING, stop -> FAILED (Bambu's word for a stopped print), project_file -> RUNNING that file,
`gcode_line` M140/M104 -> the bed / nozzle target, print_speed -> spd_lvl, ledctrl -> the light,
ams_change_filament / unload_filament -> the loaded tray, ams_filament_setting -> that tray's colour (and whatever else the
command carries) in the NEXT report, as the printer does. Every request is written to `commands.jsonl`.
"""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
import ipaddress
import json
import os
import socket
import ssl
import struct
import threading
import time
from pathlib import Path
from typing import Any

from . import world
from .fake_moonraker import HUB_FIXTURES, CommandLog


def make_cert(dirpath: Path) -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "made-up-bambu")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .sign(key, hashes.SHA256()))
    dirpath.mkdir(parents=True, exist_ok=True)
    cp, kp = dirpath / "bambu_cert.pem", dirpath / "bambu_key.pem"
    cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    kp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    os.chmod(kp, 0o600)
    return cp, kp


def server_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    # TLS 1.2, as the printers' vsftpd and broker speak it. Under 1.3 the post-handshake session tickets leave a client
    # that unwraps a short data channel "in init" (SHUTDOWN_WHILE_IN_INIT), which a real printer never causes.
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


# ------------------------------------------------------------------------------------------------- state

class BambuState:
    def __init__(self, spec: dict[str, Any], sd: Path, log: CommandLog, picture):
        self.spec, self.sd, self.log, self.picture = spec, sd, log, picture
        self.serial = spec["serial"]
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        rep = json.loads((HUB_FIXTURES / "bambu_a1.json").read_text())["print"]
        rep.update({"gcode_state": "FINISH", "mc_percent": 100, "mc_remaining_time": 0, "layer_num": 64,
                    "total_layer_num": 64, "subtask_name": "Dragon_egg_A1", "gcode_file": "/cache/Dragon_egg_A1.gcode.3mf",
                    "bed_temper": 25.0, "bed_target_temper": 0.0, "nozzle_temper": 27.0, "nozzle_target_temper": 0.0,
                    "print_error": 0, "hms": [], "spd_lvl": 2, "wifi_signal": "-41dBm"})
        rep["lights_report"] = [{"node": "chamber_light", "mode": "on"}]
        trays = (rep.get("ams") or {}).get("ams") or []
        colours = ["2E7D32FF", "FFFFFFFF", "C62828FF", "FDD835FF"]
        if trays:
            for i, t in enumerate(trays[0].get("tray") or []):
                t["tray_color"] = colours[i % 4]
                t["cols"] = [colours[i % 4]]
                t["tray_type"] = "PLA"
                t["remain"] = [80, 45, 100, 12][i % 4]
        if self.spec.get("model") == "H3C":
            # THE OPT-IN H3C: idle, its AMS 3H rack reported as the real H3C reports it (`ams_id` 32, `info` low nibble 6,
            # measured, hub tests/test_h3c_finished_job_status.py), with the spec's reels in trays 0..N-1.
            rep.update({"gcode_state": "IDLE", "mc_percent": 0, "layer_num": 0, "total_layer_num": 0, "subtask_name": "",
                        "gcode_file": "", "bed_temper": 25.0, "bed_target_temper": 0.0})
            rep["ams"] = {"tray_now": "255", "ams": [{"id": "32", "info": "10006", "tray": [
                {"id": str(i), "tray_type": kind, "tray_color": f"{hexc}FF", "cols": [f"{hexc}FF"], "tray_info_idx": "GFA00",
                 "tray_sub_brands": "PLA Basic", "remain": 80} for i, (hexc, kind) in enumerate(self.spec.get("reels") or [])]}]}
        self.report = rep
        self.started = time.time()
        # Set by the control endpoint `/__bambu/refuse-unsigned`: refuse every command, as firmware outside developer mode
        # refuses one a Bambu app did not sign.
        self.refuse_unsigned = False

    def start_on_screen(self) -> None:
        """Someone starts the dragon egg on the printer's own screen (the control endpoint `/__bambu/printing`): RUNNING
        at 30%, the bed at 60 and the nozzle at 220, as the A1 reports a print it did not get from PrinterPilot."""
        with self.lock:
            self.report.update({"gcode_state": "RUNNING", "mc_percent": 30, "mc_remaining_time": 70, "layer_num": 19,
                                "total_layer_num": 64, "subtask_name": "Dragon_egg_A1",
                                "gcode_file": "/cache/Dragon_egg_A1.gcode.3mf", "bed_target_temper": 60.0,
                                "nozzle_target_temper": 220.0, "bed_temper": 59.6, "nozzle_temper": 219.4})

    def fail_with_error(self, code: int = 83918935) -> None:
        """The print fails on the printer with an error code (the control endpoint `/__bambu/failed`): `gcode_state` FAILED
        and `print_error` set, as an A1 reports a real fault (83918935 is the code a Bambu A1 once reported)."""
        with self.lock:
            self.report.update({"gcode_state": "FAILED", "print_error": int(code), "mc_percent": 41, "layer_num": 26,
                                "bed_target_temper": 0.0, "nozzle_target_temper": 0.0})

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            self._tick()
            return {"print": copy.deepcopy(self.report)}

    def _tick(self) -> None:
        r = self.report
        for cur, tgt in (("bed_temper", "bed_target_temper"), ("nozzle_temper", "nozzle_target_temper")):
            goal = float(r.get(tgt) or 0) or 25.0
            c = float(r.get(cur) or 25.0)
            r[cur] = round(c + max(-2.0, min(3.0, goal - c)), 1)
        if r.get("gcode_state") == "RUNNING":
            r["mc_percent"] = min(99, int(r.get("mc_percent", 0)) + 1)
            r["mc_remaining_time"] = max(1, int(r.get("mc_remaining_time", 60)) - 1)
            r["layer_num"] = max(1, int(r.get("total_layer_num", 64) * r["mc_percent"] / 100))

    def apply(self, topic: str, msg: dict[str, Any]) -> str:
        with self.lock:
            return self._apply(msg)

    def _apply(self, msg: dict[str, Any]) -> str:
        r = self.report
        if "pushing" in msg:
            return "pushall"
        if "info" in msg:
            return "get_version"
        body = msg.get("print") or msg.get("system") or {}
        cmd = body.get("command")
        state = r.get("gcode_state")
        if cmd == "pause":
            if state == "RUNNING":
                r["gcode_state"] = "PAUSE"
                return "paused"
            return f"ignored ({state})"
        if cmd == "resume":
            if state == "PAUSE":
                r["gcode_state"] = "RUNNING"
                return "printing"
            return f"ignored ({state})"
        if cmd == "stop":
            if state in ("RUNNING", "PAUSE", "PREPARE"):
                r["gcode_state"] = "FAILED"
                r["bed_target_temper"] = 0.0
                r["nozzle_target_temper"] = 0.0
                return "cancelled"
            return f"ignored ({state})"
        if cmd == "project_file":
            url = str(body.get("url") or body.get("param") or "")
            name = url.rsplit("/", 1)[-1]
            r.update({"gcode_state": "RUNNING", "mc_percent": 0, "mc_remaining_time": 95, "layer_num": 0,
                      "total_layer_num": 64, "subtask_name": str(body.get("subtask_name") or name.split(".")[0]),
                      "gcode_file": url.replace("file:///sdcard", "") or name, "bed_target_temper": 60.0,
                      "nozzle_target_temper": 220.0})
            return f"printing {name}"
        if cmd == "gcode_line":
            effects = []
            for line in str(body.get("param", "")).splitlines():
                words = line.split()
                if not words:
                    continue
                val = next((float(w[1:]) for w in words[1:] if w[:1].upper() == "S"), None)
                if words[0] in ("M140", "M190") and val is not None:
                    r["bed_target_temper"] = val
                    effects.append(f"bed target {val:g}")
                elif words[0] in ("M104", "M109") and val is not None:
                    r["nozzle_target_temper"] = val
                    effects.append(f"nozzle target {val:g}")
                else:
                    effects.append("recorded")
            return "; ".join(effects) or "recorded"
        if cmd == "print_speed":
            r["spd_lvl"] = int(body.get("param") or 2)
            return f"speed level {r['spd_lvl']}"
        if cmd == "ledctrl":
            mode = body.get("led_mode", "on")
            r["lights_report"] = [{"node": body.get("led_node", "chamber_light"), "mode": mode}]
            return f"light {mode}"
        if cmd in ("ams_change_filament", "unload_filament"):
            ams = r.setdefault("ams", {})
            tray = body.get("target", 255) if cmd == "ams_change_filament" else 255
            ams["tray_now"] = str(tray)
            return "filament unloaded" if str(tray) == "255" else f"filament loaded from tray {tray}"
        if cmd == "ams_filament_setting":
            return self._set_tray(body)
        return f"recorded {cmd}"

    def _set_tray(self, body: dict[str, Any]) -> str:
        """`ams_filament_setting` (wave 3, spec (a)): the printer writes what the command carries onto that tray and says so in its
        next report. ONLY the fields present are written, so a command that echoes the tray's other fields changes just the
        colour, as the hub's does. ams_id 255 / tray_id 254 is the A1's external spool (`vt_tray`). An unknown tray changes
        nothing, as the real printer ignores a tray it does not have."""
        r = self.report
        try:
            ams_id, tray_id = str(int(body["ams_id"])), str(int(body["tray_id"]))
        except (KeyError, TypeError, ValueError):
            return "ignored ams_filament_setting (no tray named)"
        if ams_id == "255" and tray_id == "254":
            tray = r.setdefault("vt_tray", {"id": "254"})
        else:
            unit = next((u for u in (r.get("ams") or {}).get("ams") or [] if str(u.get("id")) == ams_id), None)
            tray = next((t for t in (unit or {}).get("tray") or [] if str(t.get("id")) == tray_id), None)
        if tray is None:
            return f"ignored ams_filament_setting (no tray {ams_id}/{tray_id})"
        for key in ("tray_color", "tray_type", "tray_info_idx", "nozzle_temp_min", "nozzle_temp_max"):
            if key in body:
                tray[key] = str(body[key])
        if "tray_color" in body:
            tray["cols"] = [str(body["tray_color"])]
        return f"tray {ams_id}/{tray_id} set to {body.get('tray_color', 'its old colour')}"


# ------------------------------------------------------------------------------------------------- MQTT

def _rl(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


async def _read_packet(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    h = (await reader.readexactly(1))[0]
    mult, n = 1, 0
    while True:
        b = (await reader.readexactly(1))[0]
        n += (b & 0x7F) * mult
        mult *= 128
        if not b & 0x80:
            break
    return h, await reader.readexactly(n)


def _publish(topic: str, payload: bytes) -> bytes:
    t = topic.encode()
    body = struct.pack(">H", len(t)) + t + payload
    return bytes([0x30]) + _rl(len(body)) + body


class MqttBroker:
    def __init__(self, st: BambuState):
        self.st = st
        self.clients: set[asyncio.StreamWriter] = set()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        report_topic = f"device/{self.st.serial}/report"
        subscribed = False
        pusher = None
        try:
            h, body = await _read_packet(reader)
            if h >> 4 != 1:
                return
            i = 2 + struct.unpack(">H", body[:2])[0]
            flags = body[i + 1]
            i += 4
            def s():
                nonlocal i
                n = struct.unpack(">H", body[i:i + 2])[0]
                v = body[i + 2:i + 2 + n]
                i += 2 + n
                return v
            s()                                    # client id
            if flags & 0x04:
                s(); s()                           # will topic, will message
            user = s().decode() if flags & 0x80 else ""
            pw = s().decode() if flags & 0x40 else ""
            ok = user == "bblp" and pw == self.st.spec["access_code"]
            self.st.log.write(printer=self.st.spec["id"], kind="mqtt", path="CONNECT", effect="accepted" if ok else "refused")
            writer.write(bytes([0x20, 2, 0, 0 if ok else 5]))
            await writer.drain()
            if not ok:
                return

            async def push():
                while True:
                    await asyncio.sleep(2.0)
                    if subscribed:
                        writer.write(_publish(report_topic, json.dumps(self.st.snapshot()).encode()))
                        await writer.drain()
            pusher = asyncio.create_task(push())
            while True:
                h, body = await _read_packet(reader)
                kind = h >> 4
                if kind == 8:                      # SUBSCRIBE
                    pid = body[:2]
                    j, qos = 2, []
                    while j < len(body):
                        n = struct.unpack(">H", body[j:j + 2])[0]
                        j += 2 + n
                        qos.append(min(body[j], 0))
                        j += 1
                    subscribed = True
                    writer.write(bytes([0x90]) + _rl(2 + len(qos)) + pid + bytes(qos))
                elif kind == 3:                    # PUBLISH (request)
                    q = (h >> 1) & 3
                    n = struct.unpack(">H", body[:2])[0]
                    topic = body[2:2 + n].decode()
                    j = 2 + n
                    if q:
                        writer.write(bytes([0x40, 2]) + body[j:j + 2])
                        j += 2
                    try:
                        msg = json.loads(body[j:])
                    except ValueError:
                        msg = {}
                    body_ = msg.get("print") or msg.get("system") or {}
                    cmd = body_.get("command") if isinstance(body_, dict) else None
                    if self.st.refuse_unsigned and isinstance(cmd, str) and cmd not in ("push_status", "get_version"):
                        # The firmware's own refusal of an unsigned command: nothing changes on the printer.
                        effect = f"refused {cmd}: not signed"
                        self.st.log.write(printer=self.st.spec["id"], kind="mqtt", path=topic, body=msg, effect=effect)
                        where = "system" if "system" in msg else "print"
                        writer.write(_publish(report_topic, json.dumps({where: {
                            "command": cmd, "result": "fail", "reason": "verify failed", "err_code": "84033543",
                            "sequence_id": body_.get("sequence_id")}}).encode()))
                        await writer.drain()
                        continue
                    effect = self.st.apply(topic, msg)
                    self.st.log.write(printer=self.st.spec["id"], kind="mqtt", path=topic, body=msg, effect=effect)
                    writer.write(_publish(report_topic, json.dumps(self.st.snapshot()).encode()))
                    if "info" in msg:
                        writer.write(_publish(report_topic, json.dumps({"info": {"command": "get_version", "module": [
                            {"name": "ota", "sw_ver": "01.04.00.00", "hw_ver": "OTA", "sn": self.st.serial}]}}).encode()))
                elif kind == 12:                   # PINGREQ
                    writer.write(bytes([0xD0, 0]))
                elif kind == 14:                   # DISCONNECT
                    return
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            return
        finally:
            if pusher:
                pusher.cancel()
            writer.close()


# ------------------------------------------------------------------------------------------------- camera

class Camera:
    def __init__(self, st: BambuState):
        self.st = st

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            auth = await asyncio.wait_for(reader.readexactly(80), 10)
            code = auth[48:80].rstrip(b"\x00").decode(errors="replace")
            if code != self.st.spec["access_code"]:
                return
            for _ in range(600):
                status = {"print_stats": {"state": {"RUNNING": "printing", "PAUSE": "paused"}.get(
                    self.st.report.get("gcode_state"), "standby")}}
                jpg = self.st.picture(self.st.spec, status)
                writer.write(struct.pack("<IIII", len(jpg), 0, 1, 0) + jpg)
                await writer.drain()
                await asyncio.sleep(1.0)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ssl.SSLError):
            pass
        finally:
            writer.close()


# ------------------------------------------------------------------------------------------------- implicit FTPS

def _finish(d: ssl.SSLSocket) -> None:
    """End a download the way the printer does: a TLS close_notify, then close (the client's `unwrap` waits for it)."""
    try:
        d.unwrap().close()
    except (ssl.SSLError, OSError, ValueError):
        try:
            d.close()
        except OSError:
            pass


class FtpsServer(threading.Thread):
    """Just enough of vsftpd for the driver: implicit TLS on the control channel, PASV data channels wrapped in TLS."""

    def __init__(self, st: BambuState, port: int, pasv: tuple[int, int], ctx: ssl.SSLContext):
        super().__init__(daemon=True, name="fake-bambu-ftps")
        self.st, self.port, self.pasv, self.ctx = st, port, pasv, ctx
        self.sock = socket.create_server(("127.0.0.1", port), reuse_port=False)
        self._next = pasv[0]
        self._lock = threading.Lock()

    def run(self) -> None:
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._session, args=(c,), daemon=True).start()

    def close(self) -> None:
        self.sock.close()

    def _pasv_listener(self) -> socket.socket:
        with self._lock:
            for _ in range(self.pasv[1] - self.pasv[0] + 1):
                p = self._next
                self._next = self.pasv[0] if p >= self.pasv[1] else p + 1
                try:
                    return socket.create_server(("127.0.0.1", p))
                except OSError:
                    continue
        raise OSError("no passive port free")

    def _path(self, cwd: str, arg: str) -> Path:
        p = arg if arg.startswith("/") else f"{cwd.rstrip('/')}/{arg}"
        parts = [x for x in p.split("/") if x not in ("", ".", "..")]
        return self.st.sd.joinpath(*parts) if parts else self.st.sd

    def _session(self, raw: socket.socket) -> None:
        try:
            c = self.ctx.wrap_socket(raw, server_side=True)
        except (ssl.SSLError, OSError):
            raw.close()
            return
        f = c.makefile("rb")
        cwd, data_l, rest, authed, user = "/", None, 0, False, ""

        def say(line: str) -> None:
            c.sendall((line + "\r\n").encode())

        def data_conn() -> ssl.SSLSocket:
            nonlocal data_l
            assert data_l is not None
            data_l.settimeout(10)
            d, _ = data_l.accept()
            data_l.close()
            data_l = None
            return self.ctx.wrap_socket(d, server_side=True)

        say("220 Made-up workshop A1 FTP ready")
        try:
            while True:
                line = f.readline()
                if not line:
                    return
                text = line.decode(errors="replace").strip()
                verb, _, arg = text.partition(" ")
                verb = verb.upper()
                if verb == "USER":
                    user = arg
                    say("331 Password required")
                elif verb == "PASS":
                    authed = user == "bblp" and arg == self.st.spec["access_code"]
                    say("230 Logged in" if authed else "530 Login incorrect")
                elif not authed and verb not in ("QUIT", "FEAT", "SYST"):
                    say("530 Please login")
                elif verb in ("PBSZ",):
                    say("200 PBSZ=0")
                elif verb == "PROT":
                    say("200 PROT now Private")
                elif verb == "TYPE":
                    say("200 Type set")
                elif verb in ("SYST",):
                    say("215 UNIX Type: L8")
                elif verb == "FEAT":
                    say("211-Features:\r\n PASV\r\n SIZE\r\n REST STREAM\r\n211 End")
                elif verb in ("NOOP", "OPTS", "MODE", "STRU"):
                    say("200 OK")
                elif verb == "PWD":
                    say(f'257 "{cwd}"')
                elif verb == "CWD":
                    p = self._path(cwd, arg)
                    if p.is_dir():
                        cwd = "/" + p.relative_to(self.st.sd).as_posix() if p != self.st.sd else "/"
                        say("250 OK")
                    else:
                        say("550 No such directory")
                elif verb == "PASV":
                    data_l = self._pasv_listener()
                    port = data_l.getsockname()[1]
                    say(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
                elif verb == "EPSV":
                    data_l = self._pasv_listener()
                    say(f"229 Entering Extended Passive Mode (|||{data_l.getsockname()[1]}|)")
                elif verb == "REST":
                    rest = int(arg or 0)
                    say(f"350 Restarting at {rest}")
                elif verb in ("LIST", "NLST"):
                    p = self._path(cwd, arg.split()[-1] if arg and not arg.startswith("-") else "")
                    say("150 Here comes the listing")
                    d = data_conn()
                    rows = []
                    for e in sorted(p.iterdir()) if p.is_dir() else []:
                        if verb == "NLST":
                            rows.append(e.name)
                            continue
                        stt = e.stat()
                        when = time.strftime("%b %d %H:%M", time.localtime(stt.st_mtime))
                        rows.append(f"{'d' if e.is_dir() else '-'}rw-rw-rw-    1 root     root  {stt.st_size:>10} {when} {e.name}")
                    d.sendall(("\r\n".join(rows) + ("\r\n" if rows else "")).encode())
                    _finish(d)
                    say("226 Directory send OK")
                elif verb == "SIZE":
                    p = self._path(cwd, arg)
                    say(f"213 {p.stat().st_size}" if p.is_file() else "550 Could not get file size")
                elif verb == "MDTM":
                    p = self._path(cwd, arg)
                    say("213 " + time.strftime("%Y%m%d%H%M%S", time.gmtime(p.stat().st_mtime)) if p.is_file() else "550 No")
                elif verb == "RETR":
                    p = self._path(cwd, arg)
                    if not p.is_file():
                        say("550 Failed to open file")
                        continue
                    say("150 Opening BINARY mode data connection")
                    d = data_conn()
                    try:
                        with p.open("rb") as fh:
                            fh.seek(rest)
                            while chunk := fh.read(1 << 16):
                                d.sendall(chunk)
                        _finish(d)
                    except (ssl.SSLError, OSError):
                        pass
                    rest = 0
                    self.st.log.write(printer=self.st.spec["id"], kind="ftps", path=f"RETR {arg}", effect="read")
                    say("226 Transfer complete")
                elif verb == "STOR":
                    p = self._path(cwd, arg)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    say("150 Ok to send data")
                    d = data_conn()
                    with p.open("wb") as fh:
                        while True:
                            try:
                                chunk = d.recv(1 << 16)
                            except (ssl.SSLError, OSError):
                                break
                            if not chunk:
                                break
                            fh.write(chunk)
                    try:
                        d.close()
                    except OSError:
                        pass
                    self.st.log.write(printer=self.st.spec["id"], kind="ftps", path=f"STOR {arg}",
                                      effect=f"stored {p.stat().st_size} bytes")
                    say("226 Transfer complete")
                elif verb == "DELE":
                    p = self._path(cwd, arg)
                    ok = p.is_file()
                    if ok:
                        p.unlink()
                    self.st.log.write(printer=self.st.spec["id"], kind="ftps", path=f"DELE {arg}",
                                      effect="deleted" if ok else "no such file")
                    say("250 Delete operation successful" if ok else "550 Delete operation failed")
                elif verb == "QUIT":
                    say("221 Goodbye")
                    return
                else:
                    say("502 Command not implemented")
        except (ssl.SSLError, OSError, ConnectionError):
            return
        finally:
            try:
                c.close()
            except OSError:
                pass


def _print_file(fixture: Path, f: dict[str, Any]) -> bytes:
    """A Bambu print file as the A1 keeps one: the recorded A1 archive (its settings and pictures), with the plate G-code
    replaced by a whole print of this file (every layer, like the Klipper fakes'), so its layers can really be shown. The
    recorded fixture's plate G-code is a 12-line stub, which read as a one-layer print."""
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(fixture) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename != "Metadata/plate_1.gcode":
                zout.writestr(item, zin.read(item.filename))
        zout.writestr("Metadata/plate_1.gcode", world.gcode_text(f, "Bambu Lab A1"))
    return out.getvalue()


def _recoloured(data: bytes, colour: str) -> bytes:
    """The fixture's .gcode.3mf with its one filament colour changed (the md5 inside covers the G-code, which is untouched)."""
    import io
    import re
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename in ("Metadata/slice_info.config", "Metadata/plate_1.json"):
                raw = raw.decode("utf-8").replace("#FFFFFF", colour).encode("utf-8")
            elif item.filename == "Metadata/project_settings.config":
                raw = re.sub(r'("filament_colour": \[\s*")#[0-9A-Fa-f]{6}', lambda m: m.group(1) + colour, raw.decode("utf-8"), count=1).encode("utf-8")
            zout.writestr(item, raw)
    return out.getvalue()


async def start(spec: dict[str, Any], out: Path, log: CommandLog, picture) -> tuple[BambuState, list]:
    """Start the MQTT broker and camera (on the running loop) and the FTPS server (a thread). Returns (state, closers)."""
    sd = out / "printers" / spec["id"] / "sdcard"
    (sd / "cache").mkdir(parents=True, exist_ok=True)
    src = HUB_FIXTURES / "bambu_a1_benchy_reduced.gcode.3mf"
    a1_files = (("Dragon_egg_A1.gcode.3mf", world.EGG_A1), ("Benchy_A1.gcode.3mf", world.BENCHY_A1))
    for name, f in (a1_files if spec.get("model") == "A1" else ()):
        if not (sd / "cache" / name).exists() or name.startswith("Benchy"):
            data = _print_file(src, f)
            if name.startswith("Benchy"):
                # Benchy_A1 is sliced in PURPLE, which none of the A1's four reels is (green, white, red, yellow): the
                # colour-mismatch file. Dragon_egg_A1 keeps the fixture's white, which a reel matches.
                data = _recoloured(data, "#6A1B9A")
            (sd / "cache" / name).write_bytes(data)
    cert, key = make_cert(out / "tls")
    ctx = server_context(cert, key)
    st = BambuState(spec, sd, log, picture)
    mqtt = await asyncio.start_server(MqttBroker(st).handle, "127.0.0.1", spec["mqtt_port"], ssl=ctx)
    cam = await asyncio.start_server(Camera(st).handle, "127.0.0.1", spec["camera_port"], ssl=ctx)
    ftps = FtpsServer(st, spec["ftps_port"], spec["pasv_ports"], ctx)
    ftps.start()
    return st, [mqtt.close, cam.close, ftps.close]
