"""The one entry point the log-on task starts (slice W5): `pythonw.exe -I -X utf8 run_hub.py run --port 8095`.

The Windows counterpart of hub/installer/payload/bin/printerpilot-hub (the Mac wrapper). It exists because Task Scheduler cannot
set environment variables and pythonw.exe has no console, so something has to (1) set the environment, (2) give stdout and
stderr a file to write to (pythonw's are None, and the first print would crash the hub), and (3) run the hub.

* environment: ``PYTHONUTF8``/``PYTHONUNBUFFERED`` always; then every ``KEY=VALUE`` line of the
  payload's ``env.txt`` (written at build time: the relay address, and for the CI build the switches that keep it off the network).
  A variable that is ALREADY set wins over the file, so support can override anything from outside.
* log: ``%LOCALAPPDATA%\\PrinterPilot\\logs\\hub.log`` (``PRINTERPILOT_LOG_DIR`` redirects it); the previous log is kept as
  ``hub.log.1`` once this one passes 20 MB. ``PP_NO_LOGFILE=1`` skips redirection (a developer at a console).
* children: the hub starts helper programs with ``sys.executable``. That is pythonw.exe here; they are started with no window
  already, so the console python.exe next to it is the better program for them (reliable standard streams).
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

LOG_LIMIT_BYTES = 20 * 1024 * 1024
ALWAYS = {"PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}      # bytecode caches ARE written (not in the manifest; removed with the folder)


def parse_env_file(text: str) -> dict[str, str]:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


def apply_env(environ, defaults: dict[str, str]) -> list[str]:
    """Set each default that is not already set (an EMPTY value that is set counts as set). Returns the names it set."""
    applied = []
    for k, v in defaults.items():
        if k not in environ:
            environ[k] = v
            applied.append(k)
    return applied


def log_dir(environ=None) -> Path:
    env = os.environ if environ is None else environ
    if env.get("PRINTERPILOT_LOG_DIR"):
        return Path(env["PRINTERPILOT_LOG_DIR"])
    base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "PrinterPilot" / "logs"


def rotate_log(path: Path, limit: int = LOG_LIMIT_BYTES) -> bool:
    try:
        if path.is_file() and path.stat().st_size > limit:
            os.replace(path, path.with_name(path.name + ".1"))
            return True
    except OSError:
        pass
    return False


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(__file__).resolve().parent.parent
    env_file = root / "env.txt"
    defaults = dict(ALWAYS)
    if env_file.is_file():
        defaults.update(parse_env_file(env_file.read_text(encoding="utf-8")))
    apply_env(os.environ, defaults)
    if argv[:1] == ["run"] and not os.environ.get("PP_NO_LOGFILE"):
        d = log_dir()
        d.mkdir(parents=True, exist_ok=True)
        lp = d / "hub.log"
        rotate_log(lp)
        f = open(lp, "a", buffering=1, encoding="utf-8", errors="replace")
        sys.stdout = sys.stderr = f
    here = Path(sys.executable)
    console = here.with_name("python.exe")
    if here.name.lower() == "pythonw.exe" and console.is_file():
        sys.executable = str(console)
    sys.argv = ["printerpilot_hub", *argv]
    try:
        runpy.run_module("printerpilot_hub", run_name="__main__", alter_sys=True)
    except SystemExit as e:
        code = e.code
        return code if isinstance(code, int) else (0 if code is None else 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
