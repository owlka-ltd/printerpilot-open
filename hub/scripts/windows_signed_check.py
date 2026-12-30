"""The Mac-signed PrinterPilot for Windows installer, checked on a real Windows machine (slice W5, signing). Run by the `signed` CI job.

    python -X utf8 scripts/windows_signed_check.py <setup.exe> --out <folder>

Nothing here signs anything. It reads the signature the Mac mini put on the file (``Get-AuthenticodeSignature``) and prints one
``PASS`` / ``FAIL`` / ``FINDING`` line per fact to ``<out>/verdict-signature.txt``:

  * Status is ``Valid``
  * the signer certificate's Subject has ``CN=Owlka ltd`` (any case) and its issuer is Microsoft's
  * a timestamp is present (TimeStamperCertificate)
  * the file's sha256 (a measurement)
  * a FINDING that SmartScreen reputation is NOT proven by a runner

The judging is ``evaluate`` (pure, unit-tested on the Mac); only ``fetch`` needs Windows. On anything else this refuses and says so (exit 0),
like the other Windows sections.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from windows_orca_smoke import Verdict  # noqa: E402  (the PASS / FAIL / FINDING writer)

WINDOWS = sys.platform == "win32"
SIGNER_CN = re.compile(r"(^|,\s*)CN=Owlka ltd\s*(,|$)", re.I)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ps_script(path: str) -> str:
    """The PowerShell that reads the signature as one line of JSON. The path goes in single-quoted, quotes doubled."""
    q = path.replace("'", "''")
    return ("$s = Get-AuthenticodeSignature -LiteralPath '" + q + "'; "
            "[pscustomobject]@{ Status = [string]$s.Status; StatusMessage = [string]$s.StatusMessage; "
            "Subject = $(if ($s.SignerCertificate) { [string]$s.SignerCertificate.Subject } else { '' }); "
            "Issuer = $(if ($s.SignerCertificate) { [string]$s.SignerCertificate.Issuer } else { '' }); "
            "HasTimestamp = [bool]$s.TimeStamperCertificate; "
            "TimestampSubject = $(if ($s.TimeStamperCertificate) { [string]$s.TimeStamperCertificate.Subject } else { '' }) } "
            "| ConvertTo-Json -Compress")


def evaluate(v: Verdict, info: dict, sha256: str) -> None:
    status = str(info.get("Status", ""))
    v.check(status == "Valid", "signature-status-is-Valid", f"Status={status!r}: {str(info.get('StatusMessage', ''))[:300]}")
    subject, issuer = str(info.get("Subject", "")), str(info.get("Issuer", ""))
    v.check(bool(SIGNER_CN.search(subject)), "signer-is-CN=Owlka-ltd", f"Subject={subject!r}")
    v.check("microsoft" in issuer.lower(), "signer-issuer-is-Microsoft", f"Issuer={issuer!r}")
    v.check(bool(info.get("HasTimestamp")), "a-timestamp-is-present", f"TimestampSubject={str(info.get('TimestampSubject', ''))!r}")
    v.line("FINDING", "sha256", sha256)
    v.line("FINDING", "smartscreen-reputation-not-proven",
           "a runner cannot show SmartScreen reputation; a valid Owlka ltd signature is necessary, not proof the warning is gone for customers")
    v.line("FINDING", "only-the-setup-exe-is-signed",
           "the hub's python.exe and pythonw.exe and the app exe inside the installer are not signed")


def fetch(exe: Path) -> dict:
    from windows_installer_smoke import powershell   # imported late: it is only meaningful on Windows
    code, text = powershell(ps_script(str(exe)))
    text = text.strip()
    if code != 0 or not text.startswith("{"):
        raise RuntimeError(f"Get-AuthenticodeSignature gave exit {code}: {text[:300]!r}")
    return json.loads(text)


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("exe")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    v = Verdict(out / "verdict-signature.txt")
    exe = Path(a.exe)
    if not WINDOWS:
        v.line("FINDING", "signature-check", f"skipped on {sys.platform}: Get-AuthenticodeSignature needs Windows")
        return 0
    if not exe.is_file():
        v.line("FAIL", "the-installer-exists", str(exe))
        return 1
    try:
        evaluate(v, fetch(exe), sha256_file(exe))
    except Exception as e:                                            # noqa: BLE001 -- a crash is a FAIL with its reason
        v.line("FAIL", "signature-check-crashed", f"{type(e).__name__}: {e}")
    return 1 if v.failed else 0


if __name__ == "__main__":
    sys.exit(main())
