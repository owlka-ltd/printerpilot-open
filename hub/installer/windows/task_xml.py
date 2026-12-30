"""The Task Scheduler definition for the PrinterPilot hub on Windows (slice W5), as XML text.

Why XML and not `schtasks /Create /SC ONLOGON ...` flags: the flags cannot say "restart if it fails", "run on demand",
"no time limit" or "start even on battery", and they register the task for ANY user's log-on. The XML says all of it, is
what `schtasks /Query /XML` reads back, and is what the runner step compares against.

What the task does: at THIS user's log-on, start the hub with no window (pythonw.exe), as the user, with ordinary
rights (`LeastPrivilege`, schtasks' `/RL LIMITED`). Per-user, because Credential Manager is per-user (the same reason the
Mac hub is a LaunchAgent and not a daemon). If the hub exits with an error, Task Scheduler starts it again a minute later,
up to ``RESTART_COUNT`` times: that is the equivalent of the Mac plist's KeepAlive.

Run by the installer with the BUNDLED python (`python.exe -I task_xml.py --install-dir ... --out ...`), so it needs the
standard library only. The file is written as UTF-16 with a byte-order mark, which is the encoding `schtasks /XML` accepts
without argument. Tested on the Mac in hub/tests/test_windows_installer.py: nothing here needs Windows to run.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import PureWindowsPath
from xml.sax.saxutils import escape

TASK_NAME = "PrinterPilot Hub"
PORT = 8095
RESTART_INTERVAL = "PT1M"      # Task Scheduler's minimum
RESTART_COUNT = 99             # its maximum is 999; a hub that cannot start in 99 minutes needs a person
SCHEMA = "http://schemas.microsoft.com/windows/2004/02/mit/task"


def hub_root(install_dir: str) -> PureWindowsPath:
    """Where the hub payload lives inside the install folder (`<install>\\hub`)."""
    return PureWindowsPath(install_dir) / "hub"


def build_task_xml(*, install_dir: str, user: str, port: int = PORT) -> str:
    """The task definition. ``user`` is ``DOMAIN\\name`` of the account that installs it."""
    if not install_dir or not user:
        raise ValueError("install_dir and user are both required")
    root = hub_root(install_dir)
    command = root / "python" / "pythonw.exe"
    script = root / "bin" / "run_hub.py"
    # -I: ignore PYTHON* variables and the user's site folder, so one customer's PYTHONPATH cannot change the hub.
    # -X utf8: the hub's text files are UTF-8 (a Windows default of cp1252 would corrupt "Zoe with a diaeresis").
    # No -B: the hub may write its bytecode caches (they are not in the manifest). Shipping them would not help, they are stale on arrival.
    args = f'-I -X utf8 "{script}" run --port {int(port)}'
    u = escape(user)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="{SCHEMA}">
  <RegistrationInfo>
    <Author>Owlka Ltd</Author>
    <Description>Runs the PrinterPilot hub (your printers and your phone's link to them) when you sign in to Windows. Installed by PrinterPilot; removed when you uninstall it.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{u}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{u}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>{RESTART_INTERVAL}</Interval>
      <Count>{RESTART_COUNT}</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(command))}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(str(root))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def write_task_xml(path: str, xml: str) -> None:
    """UTF-16 LE with a BOM, which `schtasks /Create /XML` reads without complaint."""
    with open(path, "wb") as f:
        f.write(b"\xff\xfe" + xml.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le"))


def current_user() -> str:
    name = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    domain = os.environ.get("USERDOMAIN") or os.environ.get("COMPUTERNAME") or ""
    return f"{domain}\\{name}" if domain and name else name


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write the PrinterPilot hub's Task Scheduler definition")
    ap.add_argument("--install-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--user", default="", help="DOMAIN\\name; default is the signed-in user")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args(argv)
    user = a.user or current_user()
    if not user:
        print("Cannot tell which Windows account this is (USERNAME is not set).", file=sys.stderr)
        return 2
    write_task_xml(a.out, build_task_xml(install_dir=a.install_dir, user=user, port=a.port))
    print(f"wrote {a.out} for {user}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
