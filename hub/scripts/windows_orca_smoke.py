"""The real OrcaSlicer, driven the way the hub drives it. Run by the Windows CI job (slice W3), runnable on a Mac too.

    python -X utf8 scripts/windows_orca_smoke.py info --orca <orca-slicer.exe> --out <folder>
    python -X utf8 scripts/windows_orca_smoke.py hub  --orca <orca-slicer.exe> --out <folder> [--expect-version 2.4.2]

``info`` is the version / info call, ON ITS OWN: Orca is started with ``--help`` and ``--info <a cube> --logfile <log>``, and what
came back is recorded raw (exit code, how many bytes arrived on stdout and on stderr, the first line). It does not start the hub. If Orca
cannot even start here (a missing library, no OpenGL), this is the step that shows it, by name.

``hub`` starts a hub of its own on 127.0.0.1 with scratch folders UNDER A USER FOLDER WITH A SPACE AND AN ACCENT
(``Zoë Smith``), asks it for the Orca version, slices the hub's own 20 mm probe cube through ``POST /v1/slicer/slice`` with the
Snapmaker U1 presets Orca ships, and then asks for the G-code preview of the result (``POST /v1/preview/toolpaths``).

Every check is one line, ``PASS``, ``FAIL`` or ``FINDING`` and a name, written to ``<out>/verdict.txt`` and printed. A FAIL makes
the exit code 1. A FINDING is a measurement that is not a failure but that the plan wants written down (for example, whether
Orca printed progress to a pipe at all). Nothing is hidden: the raw output of every Orca call is kept under ``<out>``.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

ACCENT_HOME = "Zoë Smith"
# The presets Orca 2.4.2 ships for the Snapmaker U1, the same ones test_orca_real.py slices with.
VENDOR, MACHINE, PROCESS, FILAMENT = ("Snapmaker", "Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
                                      "Snapmaker PLA @U1")
LOG_VERSION_RE = re.compile(r"Current OrcaSlicer Version (\S+)")


class Verdict:
    def __init__(self, path: Path):
        self.path, self.failed = path, False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    def line(self, kind: str, name: str, detail: str = "") -> None:
        text = f"{kind} {name}" + (f": {detail}" if detail else "")
        text = text.encode("ascii", "backslashreplace").decode("ascii")      # a console that is not UTF-8 must not stop the run
        print(text, flush=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(text + "\n")
        if kind == "FAIL":
            self.failed = True

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        self.line("PASS" if ok else "FAIL", name, detail)
        return ok


def kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def run_raw(argv: list[str], out: Path, tag: str, timeout: float = 120.0, cwd: Path | None = None) -> dict:
    """Start ``argv`` (a LIST: no shell, so spaces and accents travel whole), keep its raw output, say what happened."""
    t0 = time.monotonic()
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=str(cwd) if cwd else None)
    timed_out = False
    try:
        so, se = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        so, se = proc.communicate()
    (out / f"{tag}.stdout.txt").write_bytes(so or b"")
    (out / f"{tag}.stderr.txt").write_bytes(se or b"")
    return {"argv": argv, "exit": proc.returncode, "timed_out": timed_out, "stdout_bytes": len(so or b""),
            "stderr_bytes": len(se or b""), "seconds": round(time.monotonic() - t0, 1),
            "stdout": (so or b"").decode("utf-8", "replace"), "stderr": (se or b"").decode("utf-8", "replace")}


def write_cube(folder: Path) -> Path:
    """The hub's own 20 mm probe cube (runner.probe_cube), copied under the accented user folder."""
    os.environ.setdefault("PRINTERPILOT_DATA_DIR", str(folder.parent / "probe-data"))
    from printerpilot_hub.slicer import runner
    src = runner.probe_cube()
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / "pièce é.stl"
    shutil.copyfile(src, dst)
    return dst


# ------------------------------------------------------------------------------------------------------------ info
def cmd_info(a: argparse.Namespace) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    v = Verdict(out / "verdict-info.txt")
    orca = a.orca
    v.check(os.path.isfile(orca), "orca-exe-present", orca)
    if v.failed:
        return 1
    cube = write_cube(out / ACCENT_HOME / "My Models")
    h = run_raw([orca, "--help"], out, "help", cwd=out)
    first = (h["stdout"].splitlines() or [""])[0]
    v.line("FINDING", "help-call", f"exit {h['exit']}, {h['stdout_bytes']} bytes on stdout, {h['stderr_bytes']} on stderr, "
           f"{h['seconds']} s, timed out: {h['timed_out']}, first line: {first!r}. (Measured on 2.4.2 Windows: the Mesa/OpenGL "
           "start-up lines only, no help text, so --help is not a version source there.)")
    v.check(not h["timed_out"], "orca-starts-and-answers-help (no hang, e.g. on a window or OpenGL)")
    logf = out / "info.orca.log"
    if logf.exists():
        logf.unlink()
    i = run_raw([orca, "--info", str(cube), "--logfile", str(logf), "--debug", "3"], out, "info", cwd=out)
    v.line("FINDING", "info-call", f"exit {i['exit']}, {i['stdout_bytes']} bytes on stdout, {i['stderr_bytes']} on stderr, "
           f"{i['seconds']} s, timed out: {i['timed_out']}")
    ok = i["exit"] == 0 and "size_x = 20" in i["stdout"]
    v.check(ok, "info-reads-the-cube-from-an-accented-spaced-path", f"exit {i['exit']}; stdout starts {i['stdout'][:60]!r}")
    text = logf.read_text(encoding="utf-8", errors="replace") if logf.exists() else ""
    m = LOG_VERSION_RE.search(text[:4096])
    v.check(m is not None, "version-is-on-the-first-line-of-orcas-own-log", f"read {m.group(1) if m else None!r}; the log "
            + ("exists" if logf.exists() else "was not written (--logfile ignored?)"))
    if m:
        v.check(a.expect_version is None or m.group(1) == a.expect_version, "version-is-the-pinned-one",
                f"read {m.group(1)}, pinned {a.expect_version}")
    (out / "info.json").write_text(json.dumps({"help": {k: h[k] for k in h if k not in ("stdout", "stderr")},
                                               "info": {k: i[k] for k in i if k not in ("stdout", "stderr")}},
                                              indent=1, ensure_ascii=True), encoding="utf-8")
    return 1 if v.failed else 0


# ------------------------------------------------------------------------------------------------------------- hub
def http(method: str, url: str, token: str | None, body: dict | None = None, timeout: float = 60.0) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"raw": raw.decode("utf-8", "replace")[:500]}


def cmd_hub(a: argparse.Namespace) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    v = Verdict(out / "verdict-hub.txt")
    orca = a.orca
    home = out / ACCENT_HOME
    scratch = {n: home / n for n in ("data", "config", "claude", "folder")}
    for d in scratch.values():
        d.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PRINTERPILOT_DATA_DIR": str(scratch["data"]), "PRINTERPILOT_CONFIG_DIR": str(scratch["config"]),
           "PRINTERPILOT_CLAUDE_DIR": str(scratch["claude"]), "PRINTERPILOT_FOLDER_DIR": str(scratch["folder"]),
           "PRINTERPILOT_NO_AI_AUTOSETUP": "1", "PRINTERPILOT_NO_HMS_LOOKUP": "1", "PRINTERPILOT_ORCA_BIN": orca}
    for k in ("PRINTERPILOT_RELAY_URL", "PRINTERPILOT_ORCA_PROFILES", "PRINTERPILOT_ORCA_CALIB", "PYTHONUTF8"):
        env.pop(k, None)
    # Where the hub looks for its profiles and calibration models, derived from the exe alone (no variable set for them).
    from printerpilot_hub.slicer import orca_install
    os.environ["PRINTERPILOT_ORCA_BIN"] = orca
    res_dir = Path(orca).resolve().parent / "resources" if sys.platform == "win32" else None
    if res_dir is not None:
        v.check((orca_install.profiles_root(orca) / "Snapmaker.json").is_file(), "profiles-found-beside-the-exe",
                str(orca_install.profiles_root(orca)))
        v.check(any(orca_install.calib_root(orca).glob("*")), "calibration-models-found-beside-the-exe",
                str(orca_install.calib_root(orca)))
    tok_run = subprocess.run([sys.executable, "-X", "utf8", "-m", "printerpilot_hub", "pair-app", "--label", "ci", "--scratch"],
                             env=env, capture_output=True, text=True, encoding="utf-8", cwd=str(HERE.parent))
    token = (tok_run.stdout.strip().splitlines() or [""])[-1].strip()
    if not v.check(tok_run.returncode == 0 and bool(token), "scratch-token-minted", tok_run.stderr.strip()[:200]):
        return 1
    port = a.port
    base = f"http://127.0.0.1:{port}"
    hub_out, hub_err = (out / "hub.out.txt").open("wb"), (out / "hub.err.txt").open("wb")
    hub = subprocess.Popen([sys.executable, "-m", "printerpilot_hub", "run", "--host", "127.0.0.1", "--port", str(port)],
                           env=env, stdout=hub_out, stderr=hub_err, cwd=str(HERE.parent), stdin=subprocess.DEVNULL)
    try:
        up = False
        for _ in range(90):
            time.sleep(1)
            if hub.poll() is not None:
                break
            try:
                if http("GET", f"{base}/v1/health", token, timeout=5)[0] == 200:
                    up = True
                    break
            except OSError:
                continue
        if not v.check(up, "hub-started-and-answers-health"):
            return 1

        code, ver = http("GET", f"{base}/v1/slicer/version", token)
        got = ((ver.get("current") or {}).get("orca_version") if code == 200 else None)
        v.line("FINDING", "hub-reported-orca-version", f"HTTP {code}, orca_version {got!r}")
        v.check(code == 200 and got == a.expect_version, "version-as-the-hub-reports-it", f"{got!r}, pinned {a.expect_version!r}")

        cube = write_cube(home / "My Models")
        body = {"model_path": str(cube), "vendor": VENDOR, "machine": MACHINE, "process": PROCESS, "filament": FILAMENT}
        code, job = http("POST", f"{base}/v1/slicer/slice", token, body)
        if not v.check(code == 202 and "job_id" in job, "slice-route-accepts-the-job", f"HTTP {code} {json.dumps(job)[:300]}"):
            return 1
        jid, seen, deadline = job["job_id"], [], time.monotonic() + a.slice_timeout
        final: dict = job
        while time.monotonic() < deadline:
            time.sleep(0.5)
            code, final = http("GET", f"{base}/v1/slicer/jobs/{jid}", token)
            p = final.get("progress") or {}
            seen.append((p.get("stage"), p.get("percent"), p.get("message")))
            if final.get("state") in ("done", "done_with_violations", "failed"):
                break
        res = final.get("result") or {}
        err = res.get("error") or {}
        v.check(final.get("state") in ("done", "done_with_violations") and res.get("ok") is True, "slice-through-the-hub-route",
                f"state {final.get('state')}, exit {res.get('exit_code')}, error {err.get('kind')}: {str(err.get('message'))[:300]}")
        for logf in sorted((scratch["data"] / "slicer" / "jobs").glob("*/orca.log")):
            shutil.copyfile(logf, out / f"orca-job-{logf.parent.name}.log")
        if res.get("ok") is not True:
            (out / "slice-failure.json").write_text(json.dumps(final, indent=1, ensure_ascii=True), encoding="utf-8")
            return 1
        gcode = Path(res["gcode_path"])
        v.check(gcode.is_file() and gcode.stat().st_size > 1000 and ACCENT_HOME in str(gcode), "gcode-written-under-the-accented-folder",
                f"{gcode.stat().st_size} bytes" if gcode.is_file() else "missing")
        v.check(bool(res.get("predicted_time_s")) and bool(res.get("layer_count")), "gcode-totals-read",
                f"{res.get('layer_count')} layers, {res.get('predicted_time_s')} s")
        pcts = sorted({p for _s, p, m in seen if p is not None and (m or "") not in ("", "slicing", "starting OrcaSlicer",
                                                                                     "checking inputs", "reading the result", "finished")})
        v.line("FINDING", "progress-from-orca-on-a-pipe", f"percentages Orca itself printed: {pcts}; "
               f"polled {len(seen)} times, distinct stages {sorted({str(s) for s, _p, _m in seen})}"
               + ("" if pcts else "; Orca printed no progress percentage to stdout, so the app saw only the hub's heartbeats"))

        code, tp = http("POST", f"{base}/v1/preview/toolpaths", token, {"job": jid}, timeout=120)
        v.check(code == 200 and (tp.get("layer_count") or 0) > 1, "gcode-preview-of-the-result",
                f"HTTP {code}, {tp.get('layer_count')} layers, bed {tp.get('bed')}" if code == 200 else f"HTTP {code} {json.dumps(tp)[:300]}")
        return 1 if v.failed else 0
    finally:
        kill_tree(hub)
        hub_out.close()
        hub_err.close()


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("info", "hub"):
        p = sub.add_parser(name)
        p.add_argument("--orca", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--expect-version", default=None)
    sub.choices["hub"].add_argument("--port", type=int, default=8096)
    sub.choices["hub"].add_argument("--slice-timeout", type=float, default=600.0)
    a = ap.parse_args()
    return cmd_info(a) if a.cmd == "info" else cmd_hub(a)


if __name__ == "__main__":
    sys.exit(main())
