"""A fake Klipper + Moonraker printer the hub's REAL `MoonrakerDriver` talks to unmodified, on 127.0.0.1.

Built from the hub's own recorded fixtures (`hub/tests/fixtures/moonraker_sv08.json`, `moonraker_u1.json`, the U1's measured
`print_task_config`), so the objects, field names and shapes are the real printers'. On top of that it keeps a small state
machine so the app's buttons visibly do something:

  PAUSE -> paused; RESUME -> printing; CANCEL_PRINT / CANCEL_PRINT_CONFIRMED -> cancelled (and a history row);
  SDCARD_PRINT_FILE / POST /printer/print/start / upload with print=true -> printing that file from 0 %;
  SET_HEATER_TEMPERATURE / M104 / M140 / M109 / M190 -> the target moves, the temperature follows it;
  M220 / M221 -> speed / flow factor; SET_GCODE_OFFSET -> Z offset; SET_FAN_SPEED -> fan; lights -> the light's value;
  LOAD_FILAMENT / UNLOAD_FILAMENT (and the U1's per-head variants) -> the filament sensor and the head's `filament_exist`.

Every request that changes anything (and every G-code line) is appended to `commands.jsonl` as one JSON object:
`{"ts", "printer", "kind": "http"|"gcode"|"rpc", "path", "line"|"body", "effect"}`. A UI test reads that file to prove a
button reached the printer.
"""
from __future__ import annotations

import asyncio
import os
import copy
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from aiohttp import web

HUB_FIXTURES = Path(__file__).resolve().parents[2] / "hub" / "tests" / "fixtures"


def _fixture(name: str) -> dict:
    return json.loads((HUB_FIXTURES / name).read_text())


class CommandLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, **row) -> None:
        row = {"ts": round(time.time(), 3), **row}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")


class FakeKlipper:
    """One printer. `spec` comes from `world.py`."""

    def __init__(self, spec: dict[str, Any], files_dir: Path, log: CommandLog, picture):
        self.spec = spec
        self.pid = spec["id"]
        self.kind = spec["kind"]                      # "sv08" | "u1"
        self.files_dir = files_dir
        self.log = log
        self.picture = picture                        # callable(printer spec, state) -> JPEG bytes (camera still)
        self.ws_clients: set[web.WebSocketResponse] = set()
        self.reset()

    # ---------------------------------------------------------------- state
    def reset(self) -> None:
        self.offline = False
        spec = self.spec
        self.second_camera_on = True                 # the opt-in scenes' second camera (h_nozzle_*) starts working
        fx = _fixture("moonraker_sv08.json" if self.kind == "sv08" else "moonraker_u1.json")
        self.info = dict(fx["info"])
        self.info.update({"hostname": spec["hostname"], "state": "ready", "state_message": "Printer is ready"})
        self.objects = list(fx["objects"])
        if self.kind == "sv08":
            ex = _fixture("moonraker_sv08_extras.json")
            for o in ex.get("objects_list") or []:
                if o not in self.objects:
                    self.objects.append(o)
            for o in ("gcode_macro CANCEL_PRINT_CONFIRMED", "gcode_macro CANCEL_PRINT", "gcode_macro PAUSE",
                      "gcode_macro RESUME", "gcode_macro LOAD_FILAMENT", "gcode_macro UNLOAD_FILAMENT",
                      "gcode_macro mainled_on", "gcode_macro mainled_off"):
                if o not in self.objects:
                    self.objects.append(o)
        else:
            ex = _fixture("moonraker_u1_extras.json")
            for o in ex.get("objects_list") or []:
                if o not in self.objects:
                    self.objects.append(o)
            for o in ("gcode_macro CANCEL_PRINT", "gcode_macro PAUSE", "gcode_macro RESUME", "led cavity_led",
                      "print_task_config", "exclude_object", "bed_mesh"):
                if o not in self.objects:
                    self.objects.append(o)
        self.extras = ex
        self.status: dict[str, Any] = copy.deepcopy(fx["status"])
        st = self.status
        if self.kind == "u1":
            ptc = {k: v for k, v in _fixture("u1_tool_map_measured.json")["print_task_config"].items()
                   if not k.startswith("_")}
            heads = spec.get("heads")
            if heads:
                ptc["filament_color_rgba"] = [h["rgba"] for h in heads]
                ptc["filament_type"] = [h["type"] for h in heads]
                ptc["filament_vendor"] = [h.get("vendor", "Generic") for h in heads]
                ptc["filament_sub_type"] = [h.get("sub_type", "") for h in heads]
                ptc["filament_exist"] = [h.get("exist", True) for h in heads]
                ptc["filament_color"] = [int(h["rgba"], 16) for h in heads]
                ptc["filament_color_multi"] = [{"nums": 1, "alpha": 255, "mode": 0, "colors": [h["rgba"][:6]]}
                                               for h in heads]
            if spec.get("no_reel_records"):
                # A U1 whose report carries no per-head reel record (`filament_official`): the hub then cannot treat a white
                # head as a white reel (adapt/materials.colour_reported), so the heads say nothing (scenarios.blank_heads).
                ptc.pop("filament_official", None)
            st["print_task_config"] = ptc
            st.setdefault("led cavity_led", {"color_data": [[0.0, 0.0, 0.0, 1.0]]})
        else:
            st.setdefault("output_pin main_led", {"value": 1.0})
            st.setdefault("filament_switch_sensor filament_sensor", {"enabled": True, "filament_detected": True})
            st.setdefault("fan", {"speed": 1.0, "rpm": None})
            for f in ("fan_generic fan0", "fan_generic fan1", "fan_generic fan2", "fan_generic fan3"):
                st.setdefault(f, {"speed": 0.0, "rpm": None})
        st.setdefault("pause_resume", {"is_paused": False})
        st.setdefault("idle_timeout", {"state": "Idle", "printing_time": 0.0})
        st["webhooks"] = {"state": "ready", "state_message": "Printer is ready"}
        st["heater_bed"].update({"temperature": 24.0, "target": 0.0, "power": 0.0})
        for e in [k for k in st if k == "extruder" or re.fullmatch(r"extruder\d", k)]:
            st[e].update({"temperature": 26.0, "target": 0.0, "power": 0.0})
        self.gcode_store: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = [dict(j) for j in spec.get("history", [])]
        self.light_on = True
        self.deaf = False
        self.z_offset = 0.0
        self.started_at = time.time()
        mode = spec["state"]
        job = spec.get("job")
        if job and mode in ("printing", "paused"):
            self._begin(job["file"], progress=job.get("progress", 0.3), record=False)
            # Real Moonraker lists the running print in its history as `in_progress`, with its real start time, so a hub
            # joining part way through knows when it began (it used to be listed only in a scene, and history then said
            # "Printing now · <1m" for a print two hours in; real-maker check). A scene keeps its own job id so the hub
            # carries on the recording the scene wrote for it.
            if spec.get("scenario"):
                from .scenarios import JOB_ID
            else:
                JOB_ID = f"{len(self.history) + 1:06X}"
            self.history.insert(0, {"job_id": JOB_ID, "user": "PrinterPilot", "filename": job["file"],
                                    "status": "in_progress", "start_time": self.job_started, "end_time": None,
                                    "print_duration": 0.0, "total_duration": 0.0, "filament_used": 0.0,
                                    "metadata": {}, "exists": True})
            if mode == "paused":
                self._set_print_state("paused")
                if job.get("pause") == "runout":
                    # What a real SV08 prints: the runout, then its PAUSE macro's own "Pause Print!" (the hub's pause anchor).
                    self._say("// Filament Runout detected: filament_sensor")
                    self._say("// Pause Print!")
                    st["filament_switch_sensor filament_sensor"] = {"enabled": True, "filament_detected": False}
        else:
            self._set_idle()
            last = spec.get("last_finished")
            if last:
                ps = st["print_stats"]
                ps.update({"filename": last, "state": "complete", "print_duration": 4 * 3600.0,
                           "total_duration": 4 * 3600.0 + 120})
        if mode == "error":
            self.info.update({"state": "shutdown", "state_message": spec.get("error_text", "MCU 'mcu' shutdown: Timer too close")})
            st["webhooks"] = {"state": "shutdown", "state_message": self.info["state_message"]}
            st["print_stats"].update({"state": "error", "message": self.info["state_message"]})
            # A real Klipper that shut down MID-PRINT keeps that print's file in print_stats until the next print or reset, which
            # is how the hub tells a print that died (a part left on the plate) from an idle printer that faulted (nothing on it).
            last = self.history[0] if self.history else None   # newest first (see insert(0, ...) above)
            if last and last.get("status") in ("klippy_shutdown", "error"):
                st["print_stats"]["filename"] = last.get("filename") or ""
        if "bed_mesh" in self.objects and self.kind == "sv08":
            # A measured bed (a slight bowl with a tilt) and two saved profiles, the "default" one loaded.
            def bowl(lift: float) -> list[list[float]]:
                return [[round(lift + 0.012 * (x - 2) ** 2 + 0.01 * (y - 2) ** 2 + 0.006 * x - 0.03, 4)
                         for x in range(5)] for y in range(5)]
            st["bed_mesh"] = {"profile_name": "default", "mesh_min": [20.0, 20.0], "mesh_max": [330.0, 330.0],
                              "probed_matrix": bowl(0.0), "mesh_matrix": bowl(0.0),
                              "profiles": {"default": {"points": bowl(0.0), "mesh_params": {}},
                                           "hot_100": {"points": bowl(0.02), "mesh_params": {}}}}
        if "exclude_object" in self.objects:
            # Klipper's exclude_object, held in the live status so EXCLUDE_OBJECT can mark a skip as the real one does.
            eo = copy.deepcopy((ex.get("exclude_query") or {}).get("exclude_object")
                               or {"objects": [], "excluded_objects": [], "current_object": None})
            for i in range(max(0, int(spec.get("plate_objects", 0)) - len(eo["objects"]))):
                x, y = 40 + (i % 7) * 60, 160 + (i // 7) * 60
                eo["objects"].append({"name": f"BOREALIS_FIDGET_ID_{i}_COPY_0", "center": [x + 20, y + 20],
                                      "polygon": [[x, y], [x + 40, y], [x + 40, y + 40], [x, y + 40], [x, y]]})
            eo["excluded_objects"] = []
            st["exclude_object"] = eo
        self._tick_at = time.time()

    def _set_idle(self) -> None:
        st = self.status
        st["print_stats"] = {"filename": "", "state": "standby", "message": "", "print_duration": 0.0,
                             "total_duration": 0.0, "filament_used": 0.0, "info": {"current_layer": None, "total_layer": None}}
        st["virtual_sdcard"] = {"file_path": None, "file_position": 0, "file_size": 0, "is_active": False, "progress": 0.0}
        st["display_status"] = {"message": None, "progress": 0.0}
        st["idle_timeout"] = {"state": "Idle", "printing_time": 0.0}
        st["pause_resume"] = {"is_paused": False}

    def _file_spec(self, name: str) -> dict[str, Any]:
        for f in self.spec["files"]:
            if f["name"] == name:
                return f
        return {"name": name, "estimated_time": 3600, "layers": 50, "bed": 60, "nozzle": 220}

    def _begin(self, name: str, progress: float = 0.0, record: bool = True) -> None:
        f = self._file_spec(name)
        st = self.status
        path = self.files_dir / name
        size = path.stat().st_size if path.exists() else 1_000_000
        est = float(f.get("estimated_time", 3600))
        layers = int(f.get("layers", 50))
        st["print_stats"] = {"filename": name, "state": "printing", "message": "", "print_duration": est * progress,
                             "total_duration": est * progress + 90, "filament_used": 1000.0 * progress,
                             "info": {"current_layer": max(1, int(layers * progress)), "total_layer": layers}}
        st["virtual_sdcard"] = {"file_path": f"/home/user/printer_data/gcodes/{name}", "file_position": int(size * progress),
                                "file_size": size, "is_active": True, "progress": progress}
        st["display_status"] = {"message": None, "progress": progress}
        st["idle_timeout"] = {"state": "Printing", "printing_time": est * progress}
        st["pause_resume"] = {"is_paused": False}
        st["heater_bed"].update({"target": float(f.get("bed", 60)), "temperature": float(f.get("bed", 60)) - 0.3})
        st["extruder"].update({"target": float(f.get("nozzle", 220)), "temperature": float(f.get("nozzle", 220)) - 0.8})
        if self.kind == "u1":
            used = f.get("tools_used") or [0]
            for i in range(4):
                ex = "extruder" if i == 0 else f"extruder{i}"
                if ex in st:
                    hot = i in used
                    st[ex].update({"target": float(f.get("nozzle", 220)) if hot else 0.0,
                                   "temperature": float(f.get("nozzle", 220)) - 0.5 if hot else 31.0})
            ptc = st.get("print_task_config") or {}
            ptc["extruders_used"] = [i in used for i in range(4)]
        self.job_started = time.time() - est * progress
        if record:
            self.history.insert(0, {"job_id": f"{len(self.history) + 1:06X}", "user": "PrinterPilot", "filename": name,
                                    "status": "in_progress", "start_time": self.job_started, "end_time": None,
                                    "print_duration": 0.0, "total_duration": 0.0, "filament_used": 0.0,
                                    "metadata": {"estimated_time": est, "layer_count": layers}, "exists": True})

    def _set_print_state(self, state: str) -> None:
        st = self.status
        st["print_stats"]["state"] = state
        st["pause_resume"] = {"is_paused": state == "paused"}
        st["idle_timeout"]["state"] = "Printing" if state in ("printing", "paused") else "Idle"
        if state in ("cancelled", "complete"):
            st["virtual_sdcard"]["is_active"] = False
            name = st["print_stats"].get("filename")
            for j in self.history:
                if j.get("filename") == name and j.get("status") == "in_progress":
                    j.update({"status": "cancelled" if state == "cancelled" else "completed", "end_time": time.time(),
                              "print_duration": st["print_stats"].get("print_duration", 0.0)})
                    break
            else:
                self.history.insert(0, {"job_id": f"{len(self.history) + 1:06X}", "user": "PrinterPilot", "filename": name,
                                        "status": "cancelled" if state == "cancelled" else "completed",
                                        "start_time": time.time() - st["print_stats"].get("total_duration", 0.0),
                                        "end_time": time.time(), "print_duration": st["print_stats"].get("print_duration", 0.0),
                                        "total_duration": st["print_stats"].get("total_duration", 0.0), "filament_used": 0.0,
                                        "metadata": {}, "exists": True})
            st["heater_bed"]["target"] = 0.0
            for k in list(st):
                if k == "extruder" or re.fullmatch(r"extruder\d", k):
                    st[k]["target"] = 0.0

    def shut_down(self, message: str = "MCU 'mcu' shutdown: Timer too close") -> str:
        """Klipper shuts down by itself (the control endpoint `/__shutdown/<pid>`), mid-print or idle, as a real MCU fault
        does: Klipper reports `shutdown`, and a running print ends in `error`. FIRMWARE_RESTART brings it back."""
        was = self.status["print_stats"].get("state")
        self.info.update({"state": "shutdown", "state_message": message})
        self.status["webhooks"] = {"state": "shutdown", "state_message": message}
        self.status["print_stats"].update({"state": "error", "message": message})
        self.status["virtual_sdcard"]["is_active"] = False
        self._say(f"!! {message}")
        return was

    def _builtin_help(self) -> dict[str, str]:
        """Klipper's own commands for the modules this printer loads (`help` lists them beside the macros)."""
        out: dict[str, str] = {}
        if any(o == "probe" or o.startswith("probe ") for o in self.objects):
            out["Z_OFFSET_APPLY_PROBE"] = "Adjust the probe's z_offset"
        if "bed_mesh" in self.objects:
            out.update({"BED_MESH_CALIBRATE": "Perform Mesh Bed Leveling", "BED_MESH_PROFILE": "Bed Mesh Persistent Storage"})
        if "exclude_object" in self.objects:
            out["EXCLUDE_OBJECT"] = "Cancel moves inside a specified objects"
        return out

    def run_out(self) -> bool:
        """The filament runs out mid-print, as Klipper's runout sensor reports it: the sensor goes empty and the print
        pauses (the control endpoint `/__runout/<pid>`). False when nothing is printing."""
        if self.status["print_stats"].get("state") != "printing":
            return False
        self._set_print_state("paused")
        self._say("// Filament Runout detected: filament_sensor")
        self._say("// Pause Print!")
        self.status["filament_switch_sensor filament_sensor"] = {"enabled": True, "filament_detected": False}
        return True

    def refill(self) -> None:
        """Fresh filament reaches the sensor (what a Load does on the printer): the control endpoint `/__refill/<pid>`."""
        sensor = self.status.get("filament_switch_sensor filament_sensor")
        if sensor is not None:
            sensor["filament_detected"] = True

    def tick(self) -> None:
        """Advance time: a printing job creeps forward, temperatures move towards their targets."""
        now = time.time()
        dt, self._tick_at = now - self._tick_at, now
        st = self.status
        ps = st["print_stats"]
        if ps.get("state") == "printing":
            f = self._file_spec(ps.get("filename") or "")
            est = float(f.get("estimated_time", 3600))
            layers = int(f.get("layers", 50))
            vs = st["virtual_sdcard"]
            prog = min(0.995, vs.get("progress", 0.0) + dt / est)      # never finishes on its own: the sweep needs it running
            vs["progress"] = prog
            vs["file_position"] = int(vs.get("file_size", 0) * prog)
            st["display_status"]["progress"] = prog
            ps["print_duration"] = ps.get("print_duration", 0.0) + dt
            ps["total_duration"] = ps.get("total_duration", 0.0) + dt
            ps["filament_used"] = ps.get("filament_used", 0.0) + dt * 0.4
            ps["info"] = {"current_layer": max(1, int(layers * prog)), "total_layer": layers}
            st["idle_timeout"]["printing_time"] = ps["print_duration"]
            tool = st.get("toolhead") or {}
            if isinstance(tool.get("position"), list):
                z = round(0.2 * ps["info"]["current_layer"], 3)
                tool["position"] = [150.0 + 40 * ((now * 0.3) % 1), 150.0, z, tool["position"][3] if len(tool["position"]) > 3 else 0.0]
        elif ps.get("state") == "paused":
            # Real Klipper's `total_duration` keeps counting through a pause (only `print_duration` stops). Frozen here, the
            # hub's `started_at` (now - total_duration) crept forward a second a second, so after 2 minutes a paused
            # printer's alerts read as a NEW print (`alert_state.JOB_DRIFT_S`) and a cleared pause reason came back.
            ps["total_duration"] = ps.get("total_duration", 0.0) + dt
        for k in list(st):
            if k == "heater_bed" or k == "extruder" or re.fullmatch(r"extruder\d", k):
                h = st[k]
                tgt = float(h.get("target") or 0.0)
                room = 24.0
                goal = tgt if tgt > 0 else room
                cur = float(h.get("temperature") or room)
                step = (3.0 if k != "heater_bed" else 1.2) * dt
                cur = min(goal, cur + step) if cur < goal else max(goal, cur - step * 0.5)
                h["temperature"] = round(cur, 2)
                h["power"] = 0.5 if tgt and cur < tgt else (0.1 if tgt else 0.0)

    def _say(self, message: str, kind: str = "response") -> None:
        self.gcode_store.append({"message": message, "time": time.time(), "type": kind})
        del self.gcode_store[:-500]

    # ---------------------------------------------------------------- G-code
    def run_script(self, script: str) -> list[str]:
        effects = []
        for raw in script.splitlines():
            line = raw.strip()
            if not line:
                continue
            self._say(line, "command")
            # A printer that takes the line and then does nothing with it (`/__deaf/<pid>`): a hung macro, a busy MCU.
            effect = "taken, nothing happened (deaf)" if self.deaf else self._apply(line)
            self.log.write(printer=self.pid, kind="gcode", path="/printer/gcode/script", line=line, effect=effect)
            effects.append(effect)
        return effects

    def _apply(self, line: str) -> str:
        st = self.status
        word = line.split()[0].upper()
        params = {m.group(1).upper(): m.group(2) for m in re.finditer(r"(\w+)=(\S+)", line)}
        short = {m.group(1).upper(): m.group(2) for m in re.finditer(r"\b([SPTZ])(-?[\d.]+)\b", line)}
        state = st["print_stats"].get("state")
        if word == "M112":
            # As Klipper: M112 as a G-code line is an emergency stop, the same as /printer/emergency_stop.
            self.info.update({"state": "shutdown", "state_message": "Shutdown due to M112 command"})
            st["webhooks"] = {"state": "shutdown", "state_message": "Shutdown due to M112 command"}
            if state in ("printing", "paused"):
                st["print_stats"].update({"state": "error", "message": "Shutdown due to M112 command"})
                st["virtual_sdcard"]["is_active"] = False
            self._say("!! Shutdown due to M112 command")
            return "emergency stop"
        if self.info["state"] != "ready" and word not in ("FIRMWARE_RESTART", "RESTART"):
            self._say("!! Printer is not ready")
            return "refused: klipper not ready"
        if word == "PAUSE":
            if state == "printing":
                self._set_print_state("paused")
                self._say("// Print paused")
                return "paused"
            return f"ignored (state {state})"
        if word == "RESUME":
            if state == "paused":
                sensor = st.get("filament_switch_sensor filament_sensor")
                if sensor and sensor.get("filament_detected") is False:
                    self._say("!! Filament not detected: load filament before resuming")
                    return "refused: no filament"
                self._set_print_state("printing")
                self._say("// Print resumed")
                return "printing"
            return f"ignored (state {state})"
        if word in ("CANCEL_PRINT", "CANCEL_PRINT_CONFIRMED"):
            if state in ("printing", "paused"):
                self._set_print_state("cancelled")
                self._say("// Print cancelled")
                return "cancelled"
            return f"ignored (state {state})"
        if word in ("SDCARD_PRINT_FILE", "SDCARD_PRINT_FILE_WITH_PARAMETERS"):
            name = params.get("FILENAME", "").strip('"')
            return self.start(name)
        if word == "SET_HEATER_TEMPERATURE":
            heater = params.get("HEATER", "")
            obj = heater if heater in st else ("heater_bed" if heater == "heater_bed" else None)
            if obj and obj in st:
                st[obj]["target"] = float(params.get("TARGET", 0))
                return f"{obj} target {st[obj]['target']:g}"
            return f"unknown heater {heater}"
        if word in ("M104", "M109", "M140", "M190"):
            obj = "heater_bed" if word in ("M140", "M190") else "extruder"
            if word in ("M104", "M109") and "T" in short and short["T"] != "0":
                obj = f"extruder{short['T']}"
            if obj in st:
                st[obj]["target"] = float(short.get("S", 0))
                return f"{obj} target {st[obj]['target']:g}"
            return "no such heater"
        if word == "M220":
            st["gcode_move"]["speed_factor"] = float(short.get("S", 100)) / 100
            return f"speed {short.get('S')}%"
        if word == "M221":
            st["gcode_move"]["extrude_factor"] = float(short.get("S", 100)) / 100
            return f"flow {short.get('S')}%"
        if word == "SET_GCODE_OFFSET":
            if "Z_ADJUST" in params:
                self.z_offset += float(params["Z_ADJUST"])
            elif "Z" in params:
                self.z_offset = float(params["Z"])
            st["gcode_move"]["homing_origin"] = [0.0, 0.0, round(self.z_offset, 4), 0.0]
            return f"z offset {self.z_offset:+.3f}"
        if word == "SET_FAN_SPEED":
            name = f"fan_generic {params.get('FAN', '')}"
            if name in st:
                st[name]["speed"] = float(params.get("SPEED", 0))
                return f"{name} {st[name]['speed']:g}"
            return "unknown fan"
        if word in ("MAINLED_ON", "MAINLED_OFF") or (word == "SET_PIN" and params.get("PIN") == "main_led"):
            on = word == "MAINLED_ON" or (word == "SET_PIN" and float(params.get("VALUE", 0)) > 0)
            st.setdefault("output_pin main_led", {})["value"] = 1.0 if on else 0.0
            return "light on" if on else "light off"
        if word == "SET_LED":
            w = float(params.get("WHITE", 0))
            st["led cavity_led"] = {"color_data": [[0.0, 0.0, 0.0, w]]}
            return "light on" if w else "light off"
        if word == "EXCLUDE_OBJECT" and "NAME" in params:
            eo = st.get("exclude_object")
            name = params["NAME"].strip('"').upper()
            if not eo or name not in [o["name"].upper() for o in eo["objects"]]:
                self._say(f"!! Unknown object {name}")
                return f"refused: no object {name}"
            if name not in eo["excluded_objects"]:
                eo["excluded_objects"].append(name)
            self._say(f"// Excluding object {name}")
            return f"excluded {name}"
        if word == "BED_MESH_PROFILE" and "LOAD" in params and isinstance(st.get("bed_mesh"), dict):
            name = params["LOAD"]
            prof = (st["bed_mesh"].get("profiles") or {}).get(name)
            if prof is None:
                self._say(f"!! Unknown profile [{name}] for BED_MESH_PROFILE")
                return f"refused: no profile {name}"
            st["bed_mesh"].update({"profile_name": name, "mesh_matrix": prof["points"], "probed_matrix": prof["points"]})
            return f"mesh profile {name} loaded"
        if word in ("LOAD_FILAMENT", "UNLOAD_FILAMENT", "AUTO_FEEDING") or word.startswith(("LOAD_", "UNLOAD_")):
            load = not word.startswith("UNLOAD")
            sensor = st.get("filament_switch_sensor filament_sensor")
            if sensor is not None:
                sensor["filament_detected"] = load
            ptc = st.get("print_task_config")
            if ptc and "filament_exist" in ptc:
                t = params.get("TOOL") or params.get("EXTRUDER") or short.get("T") or "0"
                try:
                    i = int(re.sub(r"\D", "", str(t)) or 0)
                    ptc["filament_exist"][i] = load
                except (ValueError, IndexError):
                    pass
            self._say(f"// {'Filament loaded' if load else 'Filament unloaded'}")
            return "filament loaded" if load else "filament unloaded"
        if word == "M112":
            # An emergency stop: Klipper shuts down at once, as it does for M112 and /printer/emergency_stop.
            self.shut_down("Shutdown due to M112 command")
            return "emergency stop"
        if word in ("Z_OFFSET_APPLY_PROBE", "Z_OFFSET_APPLY_ENDSTOP") and os.environ.get("PP_WORKSHOP_FOR") == "iphone":
            # iPhone sweep only (hub_runner.IPHONE): the Mac sweep's Keep offset then goes straight on to the nozzle.
            # As Klipper: the offset becomes a PENDING config change, which SAVE_CONFIG writes (and restarts).
            st.setdefault("configfile", {"settings": self.extras.get("configfile_settings") or self._configfile()})
            st["configfile"]["save_config_pending"] = True
            self._say("// The SAVE_CONFIG command will update the printer config file and restart the printer.")
            return "offset pending"
        if word == "SAVE_CONFIG" and os.environ.get("PP_WORKSHOP_FOR") == "iphone":
            cf = st.get("configfile")
            if isinstance(cf, dict):
                cf["save_config_pending"] = False
            self._say("// Saved; restarting")
            return "config saved"
        if word in ("FIRMWARE_RESTART", "RESTART"):
            self.info.update({"state": "ready", "state_message": "Printer is ready"})
            st["webhooks"] = {"state": "ready", "state_message": "Printer is ready"}
            # A firmware restart ends any print, as on real Klipper: the job is gone and the printer is idle.
            if state in ("error", "printing", "paused"):
                self._set_idle()
            # Klipper starts again with every heater off, as a real restart does: a bed that is warm afterwards was SET.
            for k in list(st):
                if k == "heater_bed" or k == "extruder" or re.fullmatch(r"extruder\d", k):
                    st[k]["target"] = 0.0
            return "restarted"
        if word in ("G28", "BED_MESH_CALIBRATE", "QUAD_GANTRY_LEVEL", "Z_TILT_ADJUST"):
            return "calibration recorded"
        return "recorded"

    def start(self, name: str) -> str:
        if not (self.files_dir / name).exists():
            self._say(f"!! File {name} not found")
            return f"refused: no file {name}"
        if self.status["print_stats"].get("state") in ("printing", "paused"):
            return "refused: already printing"
        self._begin(name, 0.0)
        self._say(f"// Started {name}")
        return f"printing {name}"

    # ---------------------------------------------------------------- HTTP
    def _objects_now(self) -> dict[str, Any]:
        out = dict(self.status)
        ex = self.extras
        out.setdefault("configfile", {"settings": ex.get("configfile_settings") or self._configfile(),
                                      "save_config_pending": False})
        if "exclude_object" in self.objects:
            out.setdefault("exclude_object", (ex.get("exclude_query") or {}).get("exclude_object")
                           or {"objects": [], "excluded_objects": [], "current_object": None})
        return out

    def _configfile(self) -> dict[str, Any]:
        heaters = {"heater_bed": {"min_temp": 0, "max_temp": 120}, "extruder": {"min_temp": 0, "max_temp": 300,
                                                                               "nozzle_diameter": 0.4,
                                                                               "filament_diameter": 1.75}}
        if self.kind == "u1":
            for i in (1, 2, 3):
                heaters[f"extruder{i}"] = {"min_temp": 0, "max_temp": 300, "nozzle_diameter": 0.4, "filament_diameter": 1.75}
        # Every macro's own section, as Klipper's configfile.settings carries them (lower-cased names), so "Macros and
        # settings" has bodies to show. One holds a key-like variable, which the hub must hide until it is asked to.
        macros: dict[str, Any] = {}
        for o in self.objects:
            if o.startswith("gcode_macro "):
                name = o.split(" ", 1)[1]
                macros[f"gcode_macro {name.lower()}"] = {
                    "description": f"{name} (made-up workshop macro)",
                    "gcode": f"\nRESPOND MSG=\"{name} on {self.spec['name']}\"\nM400",
                }
        if "gcode_macro variables" in macros:
            macros["gcode_macro variables"]["variable_api_key"] = "'made-up-key-0042'"
        return {**heaters, **macros, "printer": {"max_velocity": 700, "max_accel": 20000, "kinematics": "corexy"}}

    def ok(self, result: Any) -> web.Response:
        return web.json_response({"result": result})

    # ---------------------------------------------------------------- staged fault (POST /__stage/<pid>/offline)
    def stage_offline(self, on: bool = True) -> None:
        """The printer stops answering (its connection is cut on every request), as a printer that lost power does. Its
        open websockets are dropped too: a printer that lost power takes the hub's live connection with it, and a socket
        left open would let the hub believe it is still there, so it would never say the printer was lost."""
        self.offline = on
        if on:
            for ws in list(self.ws_clients):
                asyncio.ensure_future(ws.close())

    @web.middleware
    async def _offline_gate(self, req: web.Request, handler):
        if getattr(self, "offline", False):
            if req.transport is not None:
                req.transport.close()
            raise web.HTTPServiceUnavailable()
        return await handler(req)

    def app(self) -> web.Application:
        a = web.Application(client_max_size=256 * 1024 * 1024, middlewares=[self._offline_gate])
        r = a.router
        r.add_get("/printer/info", lambda q: self.ok(self.info))
        r.add_get("/printer/objects/list", lambda q: self.ok({"objects": self.objects}))
        r.add_get("/printer/objects/query", self.h_query)
        r.add_post("/printer/objects/query", self.h_query)
        r.add_post("/printer/gcode/script", self.h_script)
        r.add_post("/printer/print/start", self.h_print_start)
        r.add_post("/printer/print/pause", lambda q: self._macro(q, "PAUSE"))
        r.add_post("/printer/print/resume", lambda q: self._macro(q, "RESUME"))
        r.add_post("/printer/print/cancel", lambda q: self._macro(q, "CANCEL_PRINT"))
        r.add_post("/printer/firmware_restart", lambda q: self._macro(q, "FIRMWARE_RESTART"))
        r.add_post("/printer/emergency_stop", self.h_estop)
        r.add_get("/printer/gcode/help", lambda q: self.ok({m.split(" ", 1)[1].upper(): "macro"
                                                           for m in self.objects if m.startswith("gcode_macro ")}
                                                          | {"SET_HEATER_TEMPERATURE": "Sets a heater temperature",
                                                             "SET_GCODE_OFFSET": "Set a virtual offset", "M117": "msg"}
                                                          | self._builtin_help()))
        r.add_get("/printer/query_endstops/status", lambda q: self.ok({"x": "open", "y": "open", "z": "open"}))
        r.add_get("/server/info", lambda q: self.ok({"klippy_connected": True, "klippy_state": self.info["state"],
                                                     "components": ["file_manager", "history", "webcam"],
                                                     "moonraker_version": "v0.9.3-fake"}))
        r.add_get("/server/gcode_store", self.h_store)
        r.add_get("/server/temperature_store", self.h_temp_store)
        r.add_get("/server/history/list", self.h_history)
        r.add_get("/server/history/totals", lambda q: self.ok({"job_totals": {"total_jobs": len(self.history) + 120,
                                                                            "total_time": 1.9e6, "total_print_time": 1.7e6,
                                                                            "total_filament_used": 9.1e6,
                                                                            "longest_job": 90000, "longest_print": 88000}}))
        r.add_get("/server/files/list", self.h_files_list)
        r.add_get("/server/files/directory", self.h_directory)
        r.add_get("/server/files/metadata", self.h_metadata)
        r.add_post("/server/files/metascan", self.h_metadata)
        r.add_post("/server/files/upload", self.h_upload)
        r.add_get("/server/files/gcodes/{path:.+}", self.h_file)
        r.add_delete("/server/files/gcodes/{path:.+}", self.h_delete)
        r.add_get("/server/files/camera/monitor.jpg", self.h_snapshot)
        r.add_get("/server/files/config/{path:.+}", self.h_config_file)
        r.add_get("/server/files/logs/{path:.+}", lambda q: web.Response(text="klippy.log (made-up workshop)\n"))
        r.add_get("/server/webcams/list", self.h_webcams)
        r.add_get("/webcam/", self.h_snapshot)
        r.add_get("/snapshot", self.h_snapshot)
        r.add_get("/stream", self.h_stream)
        r.add_get("/webcam/stream", self.h_stream)
        r.add_get("/nozzle/snapshot", self.h_nozzle_snapshot)
        r.add_get("/nozzle/stream", self.h_nozzle_stream)
        r.add_get("/machine/system_info", lambda q: self.ok({"system_info": {"cpu_info": {"cpu_count": 4},
                                                                             "distribution": {"name": "Made-up OS"}}}))
        r.add_get("/machine/proc_stats", lambda q: self.ok({"moonraker_stats": [], "throttled_state": {"bits": 0, "flags": []},
                                                            "cpu_temp": 48.0, "system_uptime": 86400.0}))
        r.add_get("/machine/update/status", lambda q: self.ok({"busy": False, "version_info": {}}))
        r.add_get("/machine/device_power/devices", lambda q: self.ok({"devices": []}))
        r.add_get("/server/spoolman/status", lambda q: self.ok({"spoolman_connected": False, "pending_reports": [],
                                                                "spool_id": None}))
        r.add_get("/websocket", self.h_ws)
        r.add_get("/__state", lambda q: web.json_response(self.status))
        return a

    async def h_query(self, req: web.Request) -> web.Response:
        names = list(req.query.keys())
        if req.method == "POST":
            try:
                names = list(((await req.json()).get("objects") or {}).keys())
            except Exception:  # noqa: BLE001
                names = []
        objs = self._objects_now()
        status = {n: copy.deepcopy(objs.get(n, {})) for n in names}
        return self.ok({"eventtime": time.monotonic(), "status": status})

    async def _macro(self, req: web.Request, line: str) -> web.Response:
        self.log.write(printer=self.pid, kind="http", path=req.path, body=None, effect=None)
        self.run_script(line)
        return self.ok("ok")

    async def h_estop(self, req: web.Request) -> web.Response:
        self.log.write(printer=self.pid, kind="http", path=req.path, effect="emergency stop")
        self.info.update({"state": "shutdown", "state_message": "Shutdown due to M112 command"})
        self.status["webhooks"] = {"state": "shutdown", "state_message": "Shutdown due to M112 command"}
        return self.ok("ok")

    async def h_script(self, req: web.Request) -> web.Response:
        body = await req.json()
        script = str(body.get("script", ""))
        effects = self.run_script(script)
        if any(e.startswith("refused") for e in effects):
            return web.json_response({"error": {"code": 400, "message": effects[-1]}}, status=400)
        return self.ok("ok")

    async def h_print_start(self, req: web.Request) -> web.Response:
        try:
            body = await req.json()
        except Exception:  # noqa: BLE001
            body = dict(req.query)
        name = str(body.get("filename", ""))
        effect = self.start(name)
        self.log.write(printer=self.pid, kind="http", path=req.path, body=body, effect=effect)
        if effect.startswith("refused"):
            return web.json_response({"error": {"code": 400, "message": effect}}, status=400)
        return self.ok("ok")

    async def h_store(self, req: web.Request) -> web.Response:
        n = int(req.query.get("count", 100))
        return self.ok({"gcode_store": self.gcode_store[-n:]})

    async def h_temp_store(self, req: web.Request) -> web.Response:
        out = {}
        for k, v in self.status.items():
            if k == "heater_bed" or k.startswith("extruder"):
                t, tg = float(v.get("temperature", 0)), float(v.get("target", 0))
                out[k] = {"temperatures": [t] * 120, "targets": [tg] * 120, "powers": [0.3] * 120}
        return self.ok(out)

    async def h_history(self, req: web.Request) -> web.Response:
        n = int(req.query.get("limit", 50))
        return self.ok({"count": len(self.history), "jobs": self.history[:n]})

    def _file_rows(self) -> list[dict[str, Any]]:
        rows = []
        for p in sorted(self.files_dir.glob("*.gcode"), key=lambda p: -p.stat().st_mtime):
            s = p.stat()
            rows.append({"path": p.name, "modified": s.st_mtime, "size": s.st_size, "permissions": "rw"})
        return rows

    async def h_files_list(self, req: web.Request) -> web.Response:
        if req.query.get("root", "gcodes") == "config":
            return self.ok([{"path": "printer.cfg", "modified": self.started_at, "size": 2048, "permissions": "r"},
                            {"path": "macros.cfg", "modified": self.started_at, "size": 1024, "permissions": "r"}])
        return self.ok(self._file_rows())

    async def h_directory(self, req: web.Request) -> web.Response:
        files = [{"filename": r["path"], "modified": r["modified"], "size": r["size"], "permissions": "rw"}
                 for r in self._file_rows()]
        return self.ok({"dirs": [], "files": files, "disk_usage": {"total": 30e9, "used": 4e9, "free": 26e9},
                        "root_info": {"name": "gcodes", "permissions": "rw"}})

    async def h_metadata(self, req: web.Request) -> web.Response:
        name = req.query.get("filename", "")
        meta = self.spec.get("_meta", {}).get(name)
        if meta is None:
            return web.json_response({"error": {"code": 404, "message": f"Metadata not available for <{name}>"}}, status=404)
        p = self.files_dir / name
        if p.exists():
            meta = {**meta, "size": p.stat().st_size, "modified": p.stat().st_mtime}
        return self.ok(meta)

    async def h_file(self, req: web.Request) -> web.StreamResponse:
        rel = req.match_info["path"]
        p = (self.files_dir / rel).resolve()
        if not str(p).startswith(str(self.files_dir.resolve())) or not p.is_file():
            return web.json_response({"error": {"code": 404, "message": "not found"}}, status=404)
        return web.FileResponse(p)

    async def h_delete(self, req: web.Request) -> web.Response:
        rel = req.match_info["path"]
        p = self.files_dir / rel
        effect = "deleted" if p.exists() else "no such file"
        if p.exists() and self.status["print_stats"].get("filename") == rel and \
                self.status["print_stats"].get("state") in ("printing", "paused"):
            effect = "refused: printing"
        elif p.exists():
            p.unlink()
        self.log.write(printer=self.pid, kind="http", path=req.path, effect=effect)
        if effect != "deleted":
            return web.json_response({"error": {"code": 404 if effect == "no such file" else 400, "message": effect}},
                                     status=404 if effect == "no such file" else 400)
        return self.ok({"item": {"path": rel, "root": "gcodes"}, "action": "delete_file"})

    async def h_upload(self, req: web.Request) -> web.Response:
        reader = await req.multipart()
        fields: dict[str, str] = {}
        saved = None
        async for part in reader:
            if part.name == "file":
                name = Path(part.filename or "upload.gcode").name
                dest = self.files_dir / name
                with dest.open("wb") as f:
                    while True:
                        chunk = await part.read_chunk(1 << 16)
                        if not chunk:
                            break
                        f.write(chunk)
                saved = name
            else:
                fields[part.name or ""] = (await part.text())
        effect = f"uploaded {saved}"
        if saved:
            self.spec.setdefault("_meta", {}).setdefault(saved, _scan_meta(self.files_dir / saved))
        if saved and fields.get("print", "").lower() == "true":
            effect += "; " + self.start(saved)
        self.log.write(printer=self.pid, kind="http", path=req.path, body=fields, effect=effect)
        return web.json_response({"result": {"item": {"path": saved, "root": "gcodes"}, "print_started":
                                             fields.get("print", "").lower() == "true", "action": "create_file"}},
                                 status=201)

    async def h_config_file(self, req: web.Request) -> web.Response:
        name = req.match_info["path"]
        if name == "gcode_profile.json":
            return web.json_response({"error": {"code": 404, "message": "not found"}}, status=404)
        return web.Response(text=f"# {name} for {self.spec['name']} (made-up workshop)\n[printer]\nkinematics: corexy\n")

    async def h_webcams(self, req: web.Request) -> web.Response:
        base = f"http://127.0.0.1:{self.spec['port']}"
        return self.ok({"webcams": [{"name": f"{self.spec['name']} camera", "enabled": True, "service": "mjpegstreamer",
                                     "snapshot_url": f"{base}/snapshot", "stream_url": f"{base}/stream",
                                     "uid": f"cam-{self.pid}", "rotation": 0, "flip_horizontal": False,
                                     "flip_vertical": False, "aspect_ratio": "4:3", "target_fps": 15}]
                          + [{"name": f"{self.spec['name']} {extra}", "enabled": True, "service": "mjpegstreamer",
                              "snapshot_url": f"{base}/snapshot?cam={i + 2}", "stream_url": f"{base}/stream?cam={i + 2}",
                              "uid": f"cam-{self.pid}-{i + 2}", "rotation": 0, "flip_horizontal": False,
                              "flip_vertical": False, "aspect_ratio": "16:9", "target_fps": 15}
                             for i, extra in enumerate(self.spec.get("extra_cameras") or [])]
                       + ([{"name": "Nozzle camera", "enabled": True, "service": "mjpegstreamer",
                            "snapshot_url": f"{base}/nozzle/snapshot", "stream_url": f"{base}/nozzle/stream",
                            "uid": f"cam2-{self.pid}", "rotation": 0, "flip_horizontal": False, "flip_vertical": False,
                            "aspect_ratio": "4:3", "target_fps": 15}] if self.spec.get("scenario") else [])})

    # A SECOND CAMERA in the opt-in scenes (`scenarios.py`): Moonraker lists two webcams, as on a printer with a nozzle
    # camera. `second_camera_on` is switched by the workshop's control (`POST /__camera/<pid>`) to fake it dying and
    # coming back: off, it answers 503 as a crashed mjpg-streamer does.
    def _nozzle_still(self) -> bytes:
        from PIL import Image, ImageDraw
        import io
        img = Image.new("RGB", (640, 480), (24, 20, 52))
        d = ImageDraw.Draw(img)
        d.polygon([(270, 120), (370, 120), (345, 300), (295, 300)], fill=(190, 160, 60))
        d.ellipse([300, 300, 340, 340], fill=(250, 120, 40))
        d.rectangle([0, 0, 640, 34], fill=(0, 0, 0))
        d.text((10, 10), f"{self.spec['name']} NOZZLE CAMERA  |  {time.strftime('%H:%M:%S')}  (made-up workshop)", fill=(255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        return buf.getvalue()

    async def h_nozzle_snapshot(self, req: web.Request) -> web.Response:
        if not getattr(self, "second_camera_on", True):
            return web.Response(status=503, text="mjpg-streamer is not running")
        return web.Response(body=self._nozzle_still(), content_type="image/jpeg")

    async def h_nozzle_stream(self, req: web.Request) -> web.StreamResponse:
        if not getattr(self, "second_camera_on", True):
            return web.Response(status=503, text="mjpg-streamer is not running")
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame"})
        await resp.prepare(req)
        try:
            for _ in range(600):
                if not getattr(self, "second_camera_on", True):
                    break
                jpg = self._nozzle_still()
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode()
                                 + b"\r\n\r\n" + jpg + b"\r\n")
                await asyncio.sleep(1.0)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp

    def _still(self) -> bytes:
        """The camera picture now. In the "plate-empty" scene (`scenarios.py`) the part has come off the bed: the camera
        shows a bare plate while the printer still says printing."""
        if self.spec.get("scenario") == "plate-empty" and (self.status.get("print_stats") or {}).get("state") == "printing":
            return self.picture(self.spec, {**self.status, "print_stats": {**self.status["print_stats"], "filename": ""}})
        if self.spec.get("scenario") == "recording" and (self.status.get("print_stats") or {}).get("state") in ("printing", "paused"):
            # The same camera that took the scene's recorded pictures, so the hub's plate watch sees no change.
            from .scenarios import busy_still
            return busy_still(self.spec, time.time(), 1.0, self.status["print_stats"]["state"])
        return self.picture(self.spec, self.status)

    async def h_snapshot(self, req: web.Request) -> web.Response:
        return web.Response(body=self._still(), content_type="image/jpeg",
                            headers={"Last-Modified": time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())})

    async def h_stream(self, req: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame"})
        await resp.prepare(req)
        try:
            for _ in range(600):
                jpg = self._still()
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode()
                                 + b"\r\n\r\n" + jpg + b"\r\n")
                await asyncio.sleep(1.0)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp

    async def h_ws(self, req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(req)
        subscribed: list[str] = []
        self.ws_clients.add(ws)

        async def push():
            while not ws.closed:
                await asyncio.sleep(1.0)
                if subscribed:
                    objs = self._objects_now()
                    await ws.send_json({"jsonrpc": "2.0", "method": "notify_status_update",
                                        "params": [{n: copy.deepcopy(objs.get(n, {})) for n in subscribed}, time.monotonic()]})
        pusher = asyncio.create_task(push())
        try:
            async for msg in ws:
                if msg.type.name != "TEXT":
                    continue
                data = json.loads(msg.data)
                method, rid, params = data.get("method"), data.get("id"), data.get("params") or {}
                if method == "printer.objects.subscribe":
                    subscribed = list((params.get("objects") or {}).keys())
                    objs = self._objects_now()
                    await ws.send_json({"jsonrpc": "2.0", "id": rid, "result": {
                        "eventtime": time.monotonic(),
                        "status": {n: copy.deepcopy(objs.get(n, {})) for n in subscribed}}})
                    continue
                self.log.write(printer=self.pid, kind="rpc", path=method, body=params, effect="ok")
                if method == "printer.gcode.script":
                    self.run_script(str(params.get("script", "")))
                await ws.send_json({"jsonrpc": "2.0", "id": rid, "result": {"state": "success"} if
                                    method == "camera.start_monitor" else "ok"})
        finally:
            pusher.cancel()
            self.ws_clients.discard(ws)
        return ws


def _scan_meta(path: Path) -> dict[str, Any]:
    """Metadata for an uploaded file, read from its own header the way Moonraker's metascan does (the fields we write)."""
    meta: dict[str, Any] = {"slicer": "OrcaSlicer", "slicer_version": "2.4.2"}
    try:
        head = path.read_text(errors="replace")[:200_000]
    except OSError:
        return meta
    for key, rx, conv in (("estimated_time", r"; estimated_seconds = (\d+)", int),
                          ("layer_count", r"; total layers count = (\d+)", int),
                          ("first_layer_bed_temp", r"M190 S(\d+)", float),
                          ("first_layer_extr_temp", r"M109 S(\d+)", float),
                          ("layer_height", r"; layer_height = ([\d.]+)", float)):
        m = re.search(rx, head)
        if m:
            meta[key] = conv(m.group(1))
    m = re.search(r"; filament_colour = (.+)", head)
    if m:
        meta["filament_colour"] = m.group(1).strip()
    return meta


def copy_into(src: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest_dir / src.name)
