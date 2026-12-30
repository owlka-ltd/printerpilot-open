"""Signing "PrinterPilot for Windows" (slice W5): the Mac-mini script, the `signed` CI job, the check script and the build script's refusal.

Nothing here signs anything or touches GitHub: the script runs in a SUBPROCESS with a fake `gh`, a fake signer (the env override) and a fake
`uname` first on PATH, and every call they receive is logged and read back.

MUTATION (each must go red): upload before signing; upload when the signer failed; drop --draft or --prerelease; accept two exes or none;
drop the macOS check; drop the signer-missing check; let --dry-run call the signer or the upload; let `signed` run on `all`; drop the
empty-tag failure; make -Sign quietly succeed; accept a subject that is not Owlka ltd or an issuer that is not Microsoft.
"""
from __future__ import annotations

import importlib.util
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parent.parent
ROOT = HUB.parent
WIN = HUB / "installer" / "windows"
SCRIPT = WIN / "sign-installer-on-mini.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-windows.yml"
CHECK = HUB / "scripts" / "windows_signed_check.py"

pytestmark = pytest.mark.skipif(not WORKFLOW.is_file(), reason="needs the repository's .github folder")

EXE = "PrinterPilot-Windows-setup-0.1.0-hub-0.1.0-w5ci.1.exe"


def _load():
    sys.path.insert(0, str(HUB / "scripts"))
    spec = importlib.util.spec_from_file_location("pp_signed_check", CHECK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check = _load()


# ------------------------------------------------------------------------------------------------ the Mac script, with fakes
@pytest.fixture
def box(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "calls.log"
    (bin_ / "gh").write_text(r'''#!/bin/bash
echo "gh $*" >> "$FAKE_LOG"
if [ "$1 $2" = "run download" ]; then
  while [ $# -gt 0 ]; do [ "$1" = "--dir" ] && dir="$2"; shift; done
  for n in ${FAKE_EXES-PrinterPilot-Windows-setup-0.1.0-hub-0.1.0-w5ci.1.exe}; do head -c 2000 /dev/zero > "$dir/$n"; done
  exit "${FAKE_DOWNLOAD_RC:-0}"
fi
if [ "$1 $2" = "release view" ]; then exit "${FAKE_VIEW_RC:-1}"; fi
exit 0
''')
    (bin_ / "uname").write_text('#!/bin/bash\necho "${FAKE_UNAME:-Darwin}"\n')
    signer = tmp_path / "fake-sign.sh"
    signer.write_text(r'''#!/bin/bash
echo "signer $1" >> "$FAKE_LOG"
[ -f "$1" ] || exit 9
[ "${FAKE_SIGNER_RC:-0}" = 0 ] && printf SIGNED >> "$1"
exit "${FAKE_SIGNER_RC:-0}"
''')
    for p in (bin_ / "gh", bin_ / "uname", signer):
        p.chmod(0o755)

    def run(*args, **extra):
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path / "home"), "FAKE_LOG": str(log), "OWLKA_SIGN_WINDOWS": str(signer),
               "TMPDIR": str(tmp_path)}
        env.update(extra)
        r = subprocess.run(["/bin/bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60)
        calls = log.read_text().splitlines() if log.exists() else []
        return r, calls

    return run


def _kinds(calls):
    out = []
    for c in calls:
        if c.startswith("signer "):
            out.append("signer")
        elif c.startswith("gh run download"):
            out.append("download")
        elif c.startswith("gh release create"):
            out.append("create")
        elif c.startswith("gh release upload"):
            out.append("upload")
        elif c.startswith("gh release view"):
            out.append("view")
    return out


def test_happy_path_downloads_signs_then_uploads_to_a_draft_prerelease_and_prints_the_tag(box):
    r, calls = box("123456")
    assert r.returncode == 0, r.stderr + r.stdout
    assert _kinds(calls) == ["download", "signer", "view", "create", "upload"]
    create = next(c for c in calls if c.startswith("gh release create"))
    assert "windows-installer-signed-123456" in create and "--draft" in create and "--prerelease" in create
    assert "--repo example-org/PrinterPilot" in create
    dl = next(c for c in calls if c.startswith("gh run download"))
    assert "123456" in dl and "printerpilot-windows-installer-unsigned" in dl
    up = next(c for c in calls if c.startswith("gh release upload"))
    assert "windows-installer-signed-123456" in up and EXE in up and "--clobber" in up
    assert re.search(r"signed sha256: [0-9a-f]{64}", r.stdout)
    assert "RELEASE_TAG=windows-installer-signed-123456" in r.stdout


def test_what_is_uploaded_is_the_signed_file_not_the_download(box, tmp_path):
    """The fake signer appends SIGNED to the file it is given; the file handed to the upload must be that same path, after the signer ran."""
    r, calls = box("77")
    signer_path = next(c for c in calls if c.startswith("signer ")).split(" ", 1)[1]
    upload_path = next(c for c in calls if c.startswith("gh release upload")).split()[4]
    assert signer_path == upload_path
    assert _kinds(calls).index("signer") < _kinds(calls).index("upload")


def test_an_existing_release_is_not_recreated_but_the_asset_is_replaced(box):
    r, calls = box("5", FAKE_VIEW_RC="0")
    assert r.returncode == 0
    assert _kinds(calls) == ["download", "signer", "view", "upload"]
    assert "--clobber" in calls[-1]


@pytest.mark.parametrize("exes", ["", "a.txt", f"{EXE} PrinterPilot-Windows-setup-9.9.9-hub-x.exe"])
def test_zero_or_two_installers_are_refused_before_the_signer_runs(box, exes):
    names = exes if exes != "a.txt" else "a.txt"
    r, calls = box("1", FAKE_EXES=names)
    assert r.returncode != 0 and "exactly one" in r.stderr
    assert "signer" not in _kinds(calls) and "upload" not in _kinds(calls)


def test_a_failing_signer_means_no_release_and_no_upload(box):
    r, calls = box("1", FAKE_SIGNER_RC="1")
    assert r.returncode != 0 and "nothing was uploaded" in r.stderr
    assert _kinds(calls) == ["download", "signer"]


def test_a_failed_download_stops_everything(box):
    r, calls = box("1", FAKE_DOWNLOAD_RC="1")
    assert r.returncode != 0
    assert _kinds(calls) == ["download"]


@pytest.mark.parametrize("osname", ["Linux", "MINGW64_NT-10.0", "Windows_NT"])
def test_anything_but_macos_is_refused_with_no_calls(box, osname):
    r, calls = box("1", FAKE_UNAME=osname)
    assert r.returncode != 0 and "macOS" in r.stderr and calls == []


def test_a_missing_signer_is_refused_before_anything_is_downloaded(box, tmp_path):
    r, calls = box("1", OWLKA_SIGN_WINDOWS=str(tmp_path / "nope.sh"))
    assert r.returncode != 0 and "signer is missing" in r.stderr and calls == []


def test_the_default_signer_path_is_owlka_desktops(box, tmp_path):
    r, calls = box("1", OWLKA_SIGN_WINDOWS="")           # empty means unset for ${VAR:-default}; HOME is empty, so the default is absent
    assert r.returncode != 0 and "the desktop app's `sign-windows.sh`" in r.stderr


def test_the_pp_sign_windows_name_the_desktop_build_uses_also_works(box, tmp_path):
    r, calls = box("1", OWLKA_SIGN_WINDOWS="", PP_SIGN_WINDOWS=str(tmp_path / "fake-sign.sh"))
    assert r.returncode == 0 and "signer" in _kinds(calls)


def test_dry_run_downloads_but_calls_neither_the_signer_nor_the_upload_and_says_so(box):
    r, calls = box("--dry-run", "9")
    assert r.returncode == 0, r.stderr
    assert _kinds(calls) == ["download"]
    assert "DRY RUN" in r.stdout and "NOT called" in r.stdout and "windows-installer-signed-9" in r.stdout


@pytest.mark.parametrize("bad", ["", "12a", "../x", "1 2"])
def test_a_bad_run_id_is_refused(box, bad):
    r, calls = box(*([bad] if bad else []))
    assert r.returncode != 0 and calls == []


def test_the_script_is_strict_executable_and_prints_no_secret():
    t = SCRIPT.read_text()
    assert "set -euo pipefail" in t and os.access(SCRIPT, os.X_OK)
    assert t.startswith("#!/usr/bin/env bash")
    for word in ("security find", "AZURE_", "client_secret", "password", "echo \"$AZ", "printenv", "\nenv\n"):
        assert word.lower() not in t.lower(), word


# ------------------------------------------------------------------------------------------------ the workflow
def _wf():
    return WORKFLOW.read_text(encoding="utf-8")


def _job(name):
    t = _wf()
    i = t.index(f"\n  {name}:\n")
    m = re.search(r"\n  [a-z_]+:\n", t[i + 3:])
    return t[i:i + 3 + m.start()] if m else t[i:]


def test_signed_is_a_which_option_a_string_tag_input_and_runs_on_its_own_name_only_not_on_all():
    t = _wf()
    on = t[t.index("\non:\n"):t.index("\npermissions:")]
    opts = re.search(r"options: \[([^\]]*)\]", on)
    # `tab` joined in #403 (4fcd3e02, the Windows chat-tab proof). Like `signed`, it runs on its own name only.
    assert [o.strip() for o in opts.group(1).split(",")] == ["default", "installer", "assistant", "cad", "recordings", "signed", "tab", "all"]
    assert re.search(r"release_tag:\n(?:\s+.*\n)*?\s+type: string\n\s+default: \"\"", on)
    assert "\n  signed:\n    if: ${{ inputs.which == 'signed' }}\n" in t           # exactly: NOT 'all', it needs a tag
    assert "signed" in t[:t.index("\non:\n")].split("`which` chooses")[1]           # the header table names it
    assert "\n  tab:\n    if: ${{ inputs.which == 'tab' }}\n" in t                     # exactly: NOT 'all', it spends subscription
    assert "\n#   tab " in t[:t.index("\non:\n")].split("`which` chooses")[1]          # the header table names it too
    default = "inputs.which == 'default' || inputs.which == 'all' || inputs.which == ''"
    for j in ("windows", "hub"):
        assert f"\n  {j}:\n    if: ${{{{ {default} }}}}" in t
    for j, w in (("installer", "installer"), ("assistant", "assistant"), ("cad", "cad"), ("recordings", "recordings")):
        assert f"\n  {j}:\n    if: ${{{{ inputs.which == '{w}' || inputs.which == 'all' }}}}\n" in t


def test_the_installer_job_uploads_build_one_exe_alone_and_keeps_the_evidence_upload():
    job = _job("installer")
    i = job.index("name: Keep the unsigned installer for the Mac mini to sign")
    step = job[i:job.index("      # upload-artifact needs every path")]
    assert "name: printerpilot-windows-installer-unsigned" in step and "path: ${{ env.INSTALLER1 }}" in step
    assert "INSTALLER2" not in step and "if-no-files-found: error" in step
    assert "name: installer-windows-evidence" in job


def test_the_signed_job_fails_in_words_without_a_tag_and_downloads_with_the_default_token():
    job = _job("signed")
    step = job[job.index("name: A release tag is required"):job.index("- uses: actions/checkout")]
    assert "release_tag input, and it is empty" in step and "sign-installer-on-mini.sh" in step
    assert re.search(r"if \(-not \$env:RELEASE_TAG\) \{\n\s+\"FAIL:[^\n]*\n\s+exit 1\n\s+\}", step)       # the empty tag really exits 1
    assert "GH_TOKEN: ${{ github.token }}" in job and "gh release download $env:RELEASE_TAG" in job
    assert "runs-on: windows-latest" in job and "RunAs" not in job.replace("RunAsUser", "") and "sudo" not in job
    assert "contents: write" in job            # a draft release is only listed for a token that can push; see the comment above the job


def test_the_signed_job_checks_the_signature_installs_and_counts_both_in_the_verdict():
    job = _job("signed")
    assert "windows_signed_check.py" in job and "windows_installer_smoke.py install" in job
    for sid in ("signed_tag", "signed_download", "signed_signature", "signed_install"):
        assert f"steps.{sid}.outcome" in job[job.index("foreach ($o in"):], sid
    assert "continue-on-error: true" in job and "exit $LASTEXITCODE" in job
    assert "name: signed-windows-evidence" in job and "SmartScreen" in job[job.index("name: Verdict"):]
    assert "--expect-hub-version $env:SIGNED_HUB_VERSION" in job


def test_the_signed_job_never_signs():
    job = _job("signed")
    for w in ("sign-windows.sh", "jsign", "osslsigncode", "az login", "Set-AuthenticodeSignature"):
        assert w not in job, w


# ------------------------------------------------------------------------------------------------ the check script
GOOD = {"Status": "Valid", "StatusMessage": "Signature verified.", "Subject": "CN=Owlka ltd, O=Owlka ltd, L=Monmouth, C=GB",
        "Issuer": "CN=Microsoft ID Verified CS AOC CA 02, O=Microsoft Corporation, C=US", "HasTimestamp": True,
        "TimestampSubject": "CN=Microsoft Public RSA Time Stamping Authority"}


def _verdict(tmp_path, info):
    v = check.Verdict(tmp_path / "v.txt")
    check.evaluate(v, info, "ab" * 32)
    return v, (tmp_path / "v.txt").read_text()


def test_a_good_signature_passes_and_prints_the_sha_and_the_smartscreen_finding(tmp_path):
    v, text = _verdict(tmp_path, GOOD)
    assert not v.failed and "FAIL" not in text
    assert "FINDING sha256: " + "ab" * 32 in text and "FINDING smartscreen-reputation-not-proven" in text and "not signed" in text


@pytest.mark.parametrize("change,name", [
    ({"Status": "NotSigned"}, "signature-status-is-Valid"),
    ({"Status": "HashMismatch"}, "signature-status-is-Valid"),
    ({"Subject": "CN=Someone Else, O=Owlka ltd"}, "signer-is-CN=Owlka-ltd"),
    ({"Subject": "CN=Owlka ltd Imposters"}, "signer-is-CN=Owlka-ltd"),
    ({"Subject": ""}, "signer-is-CN=Owlka-ltd"),
    ({"Issuer": "CN=Some Other CA"}, "signer-issuer-is-Microsoft"),
    ({"HasTimestamp": False}, "a-timestamp-is-present"),
])
def test_each_way_a_signature_can_be_wrong_is_a_fail_naming_it(tmp_path, change, name):
    v, text = _verdict(tmp_path, {**GOOD, **change})
    assert v.failed and f"FAIL {name}" in text


def test_subject_match_is_case_insensitive(tmp_path):
    v, _ = _verdict(tmp_path, {**GOOD, "Subject": "cn=OWLKA LTD, o=x"})
    assert not v.failed


def test_off_windows_the_check_refuses_and_says_so_without_running_powershell(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "WINDOWS", False)
    monkeypatch.setattr(check, "fetch", lambda *_: pytest.fail("ran PowerShell off Windows"))
    assert check.main([str(tmp_path / "x.exe"), "--out", str(tmp_path / "o")]) == 0
    assert "skipped" in (tmp_path / "o" / "verdict-signature.txt").read_text()


def test_the_powershell_reads_the_signature_and_quotes_the_path():
    s = check.ps_script("C:\\a'b\\x.exe")
    assert "Get-AuthenticodeSignature -LiteralPath 'C:\\a''b\\x.exe'" in s and "TimeStamperCertificate" in s


# ------------------------------------------------------------------------------------------------ the build script
def test_build_installer_never_signs_refuses_dash_sign_early_and_says_where_signing_happens():
    t = (WIN / "build-installer.ps1").read_text()
    body = t[t.index("function Invoke-AuthenticodeSigning"):t.index("New-Item -ItemType Directory")]
    assert "sign-installer-on-mini.sh" in body and "throw" in body and "Nothing was signed" in body
    assert "if ($Sign) { [void](Invoke-AuthenticodeSigning" in body           # refused BEFORE the long build, not after it
    assert "MAC MINI" in t and "printerpilot-windows-installer-unsigned" in t and "which = signed" in t
    assert "UNSIGNED" in t and "NOT SHIPPABLE UNSIGNED" in t
    assert "return $true" not in body and "signCommand" not in (ROOT / "desktop/src-tauri/tauri.windows.conf.json").read_text()


def test_the_signed_job_does_not_leave_its_write_token_in_the_checkout():
    """The `signed` job's token has contents: write (to read a draft release); the checkout must not persist it."""
    wf = (Path(__file__).resolve().parents[2] / ".github/workflows/desktop-windows.yml").read_text()
    job = wf[wf.index("\n  signed:\n"):]
    step = job[job.index("actions/checkout@v4"):job.index("actions/checkout@v4") + 200]
    assert "persist-credentials: false" in step


# ------------------------------------------------------------------------------------------------ the smoke script's signature wording
def _smoke():
    spec = importlib.util.spec_from_file_location("pp_smoke_for_signing", HUB / "scripts" / "windows_installer_smoke.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


smoke = _smoke()


def test_a_valid_signature_is_called_signed_with_the_signer_and_never_unsigned():
    signed, text = smoke.signature_note("Valid", "CN=Owlka ltd, O=Owlka ltd")
    assert signed and "SIGNED" in text and "CN=Owlka ltd" in text
    assert "UNSIGNED" not in text and "NOT SHIPPABLE" not in text


@pytest.mark.parametrize("status", ["NotSigned", "HashMismatch", "UnknownError", "NotTrusted", ""])
def test_anything_but_valid_keeps_the_unsigned_wording(status):
    signed, text = smoke.signature_note(status, "CN=Owlka ltd")
    assert not signed and "UNSIGNED" in text and "NOT SHIPPABLE unsigned" in text


class _V:
    def __init__(self):
        self.lines = []
        self.failed = False

    def line(self, kind, name, detail=""):
        self.lines.append((kind, name, detail))

    def check(self, ok, name, detail=""):
        self.line("PASS" if ok else "FAIL", name, detail)
        return ok


@pytest.mark.parametrize("ps_out,expect_signed", [("Valid|CN=Owlka ltd, O=Owlka ltd", True), ("NotSigned|", False)])
def test_run_installer_and_the_install_section_print_the_wording_for_the_file_they_were_given(tmp_path, monkeypatch, ps_out, expect_signed):
    """Fake PowerShell output; the installer itself is never run (run_installer stops after the signature line when the exe is stubbed out)."""
    exe = tmp_path / "x.exe"
    exe.write_bytes(b"0" * 10)
    monkeypatch.setattr(smoke, "powershell", lambda script, timeout=120.0: (0, ps_out))
    monkeypatch.setattr(smoke, "run", lambda *a, **k: (1, "stubbed: not run"))
    monkeypatch.setattr(smoke, "install_hook_log", lambda: tmp_path / "hook.log")
    monkeypatch.setattr(smoke, "surface_install_log", lambda *a, **k: None)
    monkeypatch.setenv("TEMP", str(tmp_path))
    v = _V()
    smoke.run_installer(v, tmp_path, "first", exe, [])
    sig = next(d for k, n, d in v.lines if n == "first-installer-signature")
    assert ("UNSIGNED" not in sig) is expect_signed and (("SIGNED" in sig) if expect_signed else ("NOT SHIPPABLE" in sig))
    v2 = _V()
    monkeypatch.setattr(smoke, "load_state", lambda out: {})
    monkeypatch.setattr(smoke, "install_dir", lambda: tmp_path / "nowhere")
    monkeypatch.setattr(smoke, "run_installer", lambda *a, **k: False)
    smoke.sec_install(v2, tmp_path, type("A", (), {"installer": str(exe), "expect_hub_version": "x"})())
    names = [n for k, n, d in v2.lines]
    assert ("signed" in names) is expect_signed and ("unsigned" in names) is (not expect_signed)


def test_an_unreadable_signature_read_keeps_the_unsigned_wording(tmp_path, monkeypatch):
    monkeypatch.setattr(smoke, "powershell", lambda script, timeout=120.0: (1, "Valid|CN=Owlka ltd"))   # a failed read is not a Valid signature
    signed, text = smoke.installer_signature_note(tmp_path / "x.exe")
    assert not signed and "UNSIGNED" in text


def test_nothing_the_signed_job_prints_calls_a_signed_file_unsigned():
    job = _job("signed")
    assert "UNSIGNED" not in job and "NOT SHIPPABLE" not in job and "is unsigned" not in job
