"""Slice W5: PrinterPilot for Windows, the installer and updates (hub/installer/windows/).

Everything that can be proved without Windows is proved here, on the Mac, by RUNNING it: the task definition is generated and read back by
the same checker the Windows run uses; the payload tools build and verify a manifest; the launcher is run as a real subprocess against a
fake hub; the NSIS hooks are COMPILED with makensis when it is installed (a stub installer into a temp folder, never run); the workflow is
read. What only the Windows run can show is listed in hub/scripts/windows_installer_smoke.py ("NOT PROVEN HERE").

THE MAC IS UNCHANGED: the Mac installer's files are pinned by SHA-256 below. If you changed the Mac installer on purpose, update the hash in
the same change and say so in the review; if you did not, something has touched the Mac product.

MUTATIONS (each makes a test here go red; restore after):
  task_xml.py: RunLevel LeastPrivilege -> HighestAvailable; drop the RestartOnFailure block; drop the LogonTrigger's UserId
  payload_tools.py: strip the sys_platform markers; make verify_manifest accept a changed file
  installer-hooks.nsh: delete the stop-hub call from PREINSTALL; make POSTUNINSTALL remove "$INSTDIR" recursively; drop the /NOHUBSTART switch
  windows_installer_smoke.py: make compare_snapshot ignore missing files
  desktop-windows.yml: delete a step, or drop one from the Verdict loop
  any byte of a Mac installer file
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]
ROOT = HUB.parent
WIN = HUB / "installer" / "windows"
SMOKE = HUB / "scripts" / "windows_installer_smoke.py"
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-windows.yml"
HOOKS = WIN / "installer-hooks.nsh"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


task_xml = _load("pp_task_xml", WIN / "task_xml.py")
payload_tools = _load("pp_payload_tools", WIN / "payload_tools.py")
run_hub = _load("pp_run_hub", WIN / "run_hub.py")
sys.path.insert(0, str(HUB / "scripts"))
smoke = _load("pp_installer_smoke", SMOKE)

pytestmark = pytest.mark.skipif(not (ROOT / ".github").is_dir(), reason="needs the repository's .github folder (a copy of hub/ alone has none)")

WINDOWS_CONF_SHA = "4b1638bf031e0e20096fba44d203ea37b7b1a64a375fa5cc74bc743ff67ffd93"
INSTALL_DIR = r"C:\Users\Zoë O'Brien & Sons\AppData\Local\PrinterPilot"
USER = r"DESKTOP-ABC\Zoë O'Brien"


# ================================================================================================================ the Mac is unchanged
MAC_FILES = {
    "hub/installer/app/Info.plist": "b5a3cd9a47569eaab83fb994322402acd60cace9c81ee70bc92cdc56c445e355",
    "hub/installer/app/entitlements.plist": "74a599d72aaab79d749cd0d4132facfc47d86df69172ff3e00468d4fe13a5c13",
    "hub/installer/app/install.sh": "c480297c7118add80fd132f3545bb9c803e4a291cf602bf215f0aae659768e10",
    "hub/installer/app/launcher.c": "992ecb4e7d803a4fa2d08486981307f73b8fa2bb7fecfbd7fa755d9820e1a54c",
    "hub/installer/build_app.sh": "17ecc9bea08b816b0f2404585f262636e90aa78f03cb71482c0c232fdb470f80",
    "hub/installer/payload/bin/printerpilot-hub": "0881df86ac0ec82b915488ae9a08b8d009ef6da617fafa4542b1b66aba7359ad",
    "hub/installer/payload/com.owlkaltd.printerpilot.hub.plist": "cd852ec34178feb5c5488240bb781bba62b3b9fdf86d37510c7ba45c3a6abb4f",
    "hub/installer/payload/uninstall.sh": "e7582896384fe304591d1256fea541988b7db14e7b09b0ee42aebcb09c9a8cf5",
    "hub/launchd/com.example.printerpilot-hub.plist": "f3f266217586a65622f2e78a3a251cc86c6bc2dbff956446aa1d21ee6624086f",
    "desktop/src-tauri/tauri.conf.json": "417c2fcf78036ee6f68c8cd4cbdbf45ce262336c4c5acce31b1f0f2a966b2aa4",
}


@pytest.mark.parametrize("rel", sorted(MAC_FILES))
def test_the_mac_installer_and_mac_app_config_are_byte_for_byte_unchanged(rel):
    got = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
    assert got == MAC_FILES[rel], (f"{rel} changed. W5 adds Windows files only; the Mac installer and the shared tauri.conf.json must stay "
                                   "as they were. If a Mac change is intended, update the hash here in the same change.")


def test_the_windows_installer_lives_in_its_own_folder_and_the_mac_requirements_are_untouched():
    assert sorted(p.name for p in (HUB / "installer").iterdir() if p.is_dir() and p.name == "windows") == ["windows"]
    text = (HUB / "requirements.txt").read_text()
    assert text.count('; sys_platform == "darwin"') == 6          # the six PyObjC pins keep their markers (W0)
    assert "installer/windows" not in (HUB / "installer" / "build_app.sh").read_text()


# ====================================================================================================================== the task XML
def _xml(**kw):
    return task_xml.build_task_xml(install_dir=kw.get("install_dir", INSTALL_DIR), user=kw.get("user", USER))


def test_the_task_xml_passes_the_same_checker_the_windows_run_uses():
    rows = smoke.check_task_xml(_xml(), INSTALL_DIR, USER)
    bad = [r for r in rows if not r[0]]
    assert not bad, bad
    names = {r[1] for r in rows}
    assert "task-runs-with-ordinary-rights (/RL LIMITED)" in names and "task-restarts-on-failure" in names
    assert len(rows) >= 15


def test_least_privilege_logon_trigger_for_one_user_restart_on_failure():
    root = smoke.parse_task_xml(_xml())
    ns = smoke.NS
    assert root.find("t:Principals/t:Principal/t:RunLevel", ns).text == "LeastPrivilege"
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", ns).text == USER          # one user, not "anyone who logs on"
    assert root.find("t:Settings/t:RestartOnFailure/t:Interval", ns).text == "PT1M"
    assert int(root.find("t:Settings/t:RestartOnFailure/t:Count", ns).text) >= 1
    assert root.find("t:Settings/t:ExecutionTimeLimit", ns).text == "PT0S"
    assert root.find("t:Settings/t:MultipleInstancesPolicy", ns).text == "IgnoreNew"


def test_the_task_starts_the_windowless_python_with_the_launcher_and_utf8_with_windows_paths():
    root = smoke.parse_task_xml(_xml())
    ns = smoke.NS
    cmd = root.find("t:Actions/t:Exec/t:Command", ns).text
    assert cmd == INSTALL_DIR + r"\hub\python\pythonw.exe"          # backslashes even when generated on a Mac; accents and & survive escaping
    args = root.find("t:Actions/t:Exec/t:Arguments", ns).text
    assert args == '-I -X utf8 "' + INSTALL_DIR + r'\hub\bin\run_hub.py" run --port 8095'
    assert root.find("t:Actions/t:Exec/t:WorkingDirectory", ns).text == INSTALL_DIR + r"\hub"


def test_the_xml_is_written_as_utf16_with_a_bom_and_reads_back_identically(tmp_path):
    out = tmp_path / "t.xml"
    task_xml.write_task_xml(str(out), _xml())
    raw = out.read_bytes()
    assert raw[:2] == b"\xff\xfe" and b"\r\x00\n\x00" in raw
    back = smoke.decode_console(raw)
    assert back.replace("\r\n", "\n") == _xml()
    assert not [r for r in smoke.check_task_xml(back, INSTALL_DIR, USER) if not r[0]]


def test_the_task_xml_command_line_tool_writes_the_file(tmp_path):
    out = tmp_path / "x.xml"
    r = subprocess.run([sys.executable, "-I", str(WIN / "task_xml.py"), "--install-dir", INSTALL_DIR, "--user", USER, "--out", str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Zoë" in smoke.decode_console(out.read_bytes())


def test_the_task_name_is_the_one_the_installer_and_the_run_use():
    assert task_xml.TASK_NAME == "PrinterPilot Hub" == smoke.TASK_NAME
    assert f'!define PP_TASK "{task_xml.TASK_NAME}"' in HOOKS.read_text()
    assert "PrinterPilot Hub" in (WIN / "stop-hub.ps1").read_text()
    assert task_xml.PORT == smoke.PORT == 8095


@pytest.mark.parametrize("mutate,expect_name", [
    (lambda x: x.replace("LeastPrivilege", "HighestAvailable"), "task-runs-with-ordinary-rights (/RL LIMITED)"),
    (lambda x: re.sub(r"<RestartOnFailure>.*?</RestartOnFailure>", "", x, flags=re.S), "task-restarts-on-failure"),
    (lambda x: re.sub(r"(<LogonTrigger>.*?)<UserId>.*?</UserId>", r"\1", x, flags=re.S), "task-is-for-this-user-only"),
    (lambda x: x.replace("<ExecutionTimeLimit>PT0S", "<ExecutionTimeLimit>PT72H"), "task-has-no-time-limit"),
    (lambda x: x.replace("pythonw.exe", "python.exe"), "task-runs-the-installed-windowless-python"),
    (lambda x: x.replace("<AllowStartOnDemand>true", "<AllowStartOnDemand>false"), "task-can-be-run-on-demand (schtasks /Run)"),
    (lambda x: x.replace("-X utf8", ""), "task-starts-python-in-utf8-mode"),
])
def test_the_checker_bites_each_wrong_task_definition(mutate, expect_name):
    rows = smoke.check_task_xml(mutate(_xml()), INSTALL_DIR, USER)
    failed = {r[1] for r in rows if not r[0]}
    assert expect_name in failed, failed


def test_the_checker_accepts_the_user_as_a_sid_because_the_scheduler_hands_it_back_that_way():
    x = _xml().replace(USER, "S-1-5-21-111-222-333-1001")
    assert not [r for r in smoke.check_task_xml(x, INSTALL_DIR, USER) if not r[0]]


def test_garbage_is_a_failure_not_a_crash():
    assert smoke.check_task_xml("not xml at all", INSTALL_DIR, USER)[0][0] is False


def test_no_user_is_refused():
    with pytest.raises(ValueError):
        task_xml.build_task_xml(install_dir=INSTALL_DIR, user="")


# =================================================================================================================== payload tools
def test_runtime_requirements_drop_the_test_tools_and_keep_every_pin_and_marker():
    real = (HUB / "requirements.txt").read_text()
    runtime = payload_tools.runtime_requirements(real)
    assert "pytest" not in runtime.lower() and "#" not in runtime
    want = [ln for ln in real.splitlines() if ln.strip() and not ln.startswith("#") and not ln.lower().startswith("pytest")]
    assert runtime.splitlines() == want
    assert runtime.count('; sys_platform == "darwin"') == 6 and 'tzdata==2026.5 ; sys_platform == "win32"' in runtime
    assert "aiohttp==3.14.5" in runtime and "zeroconf==" in runtime


def test_stamp_version_changes_the_copy_only_and_refuses_a_bad_version():
    init = (HUB / "printerpilot_hub" / "__init__.py").read_text()
    stamped = payload_tools.stamp_version(init, "0.1.0-w5ci.2")
    assert payload_tools.read_version(stamped) == "0.1.0-w5ci.2" and stamped.count("__version__") == init.count("__version__")
    assert payload_tools.read_version(init) == (HUB / "printerpilot_hub" / "__init__.py").read_text().split('__version__ = "')[1].split('"')[0]
    for bad in ('1"; import os', "", "a b", "../x"):
        with pytest.raises(ValueError):
            payload_tools.stamp_version(init, bad)
    with pytest.raises(ValueError):
        payload_tools.stamp_version("no version here\n", "1.0")


def _tree(root: Path):
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "a.py").write_text("print(1)\n")
    (root / "src").mkdir()
    (root / "src" / "b.txt").write_bytes(b"\x00\x01\x02")
    return root


def test_the_manifest_verifies_a_copy_and_names_a_missing_or_changed_file(tmp_path):
    src = _tree(tmp_path / "p")
    man = payload_tools.build_manifest(src, "9.9")
    (src / payload_tools.MANIFEST_NAME).write_text(json.dumps(man))
    assert man["count"] == 2 and payload_tools.verify_manifest(src) == []
    copy = tmp_path / "copy"
    shutil.copytree(src, copy)
    assert payload_tools.verify_manifest(copy) == []
    (copy / "bin" / "a.py").write_text("print(2)\n")                        # same size, different bytes
    (copy / "src" / "b.txt").unlink()
    problems = payload_tools.verify_manifest(copy)
    assert "differs: bin/a.py" in problems and "missing: src/b.txt" in problems
    (copy / payload_tools.MANIFEST_NAME).unlink()
    assert payload_tools.verify_manifest(copy) == ["MANIFEST.json is missing"]


def test_the_payload_tools_command_line(tmp_path):
    src = _tree(tmp_path / "p")
    py = [sys.executable, "-I", str(WIN / "payload_tools.py")]
    assert subprocess.run(py + ["manifest", "--root", str(src), "--version", "1"], capture_output=True).returncode == 0
    assert subprocess.run(py + ["verify", "--root", str(src)], capture_output=True).returncode == 0
    (src / "bin" / "a.py").write_text("tampered\n")
    r = subprocess.run(py + ["verify", "--root", str(src)], capture_output=True, text=True)
    assert r.returncode == 1 and "differs: bin/a.py" in r.stdout
    out = tmp_path / "req.txt"
    assert subprocess.run(py + ["requirements", "--in", str(HUB / "requirements.txt"), "--out", str(out)]).returncode == 0
    assert "pytest" not in out.read_text()


# ======================================================================================================================== the launcher
def test_env_file_parsing_and_an_already_set_variable_wins():
    d = run_hub.parse_env_file("# c\n\nA=1\nB = two words \nPRINTERPILOT_RELAY_URL=\nbad line\n=x\n")
    assert d == {"A": "1", "B": "two words", "PRINTERPILOT_RELAY_URL": ""}
    env = {"A": "mine", "PRINTERPILOT_RELAY_URL": "https://override"}
    applied = run_hub.apply_env(env, d)
    assert env["A"] == "mine" and env["PRINTERPILOT_RELAY_URL"] == "https://override" and applied == ["B"]
    env2 = {}
    run_hub.apply_env(env2, d)
    assert env2["PRINTERPILOT_RELAY_URL"] == ""                    # an EMPTY relay address is applied: the CI build keeps the relay off


def test_log_directory_and_rotation(tmp_path):
    assert run_hub.log_dir({"LOCALAPPDATA": r"C:\L"}) == Path(r"C:\L") / "PrinterPilot" / "logs"
    assert run_hub.log_dir({"PRINTERPILOT_LOG_DIR": str(tmp_path)}) == tmp_path
    log = tmp_path / "hub.log"
    log.write_bytes(b"x" * 100)
    assert run_hub.rotate_log(log, limit=50) is True and not log.exists() and (tmp_path / "hub.log.1").exists()
    log.write_bytes(b"x")
    assert run_hub.rotate_log(log, limit=50) is False


def test_the_launcher_runs_the_hub_module_applies_env_txt_logs_to_a_file_and_passes_the_exit_code(tmp_path):
    root = tmp_path / "payload"
    (root / "bin").mkdir(parents=True)
    shutil.copy(WIN / "run_hub.py", root / "bin" / "run_hub.py")
    (root / "env.txt").write_text("PRINTERPILOT_RELAY_URL=\nPP_TEST_MARK=from-env-txt\n")
    pkg = root / "src" / "printerpilot_hub"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "__main__.py").write_text("import os, sys\nprint('ARGV', sys.argv[1:], os.environ.get('PP_TEST_MARK'), repr(os.environ.get('PRINTERPILOT_RELAY_URL')),"
                                     " os.environ.get('PYTHONUTF8'))\nprint('to stderr', file=sys.stderr)\nsys.exit(3)\n")
    logs = tmp_path / "logs"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PRINTERPILOT_", "PP_"))}
    env.update(PYTHONPATH=str(root / "src"), PRINTERPILOT_LOG_DIR=str(logs))
    r = subprocess.run([sys.executable, str(root / "bin" / "run_hub.py"), "run", "--port", "8095"], env=env, capture_output=True, text=True)
    assert r.returncode == 3 and r.stdout == "" and r.stderr == ""         # everything went to the log file, as pythonw needs
    text = (logs / "hub.log").read_text()
    assert "ARGV ['run', '--port', '8095'] from-env-txt '' 1" in text and "to stderr" in text
    r2 = subprocess.run([sys.executable, str(root / "bin" / "run_hub.py"), "list"], env=env, capture_output=True, text=True)
    assert r2.returncode == 3 and "ARGV ['list']" in r2.stdout             # only `run` is redirected: a support person's commands print


# ============================================================================================================== payload <-> hooks agree
def test_the_build_script_makes_every_path_the_hooks_and_the_task_use():
    build = (WIN / "build-hub-payload.ps1").read_text()
    nsh = HOOKS.read_text()
    for rel in (r"hub\python\python.exe", r"tools\payload_tools.py", r"tools\task_xml.py", r"tools\stop-hub.ps1", r"bin\run_hub.py", "MANIFEST.json"):
        assert rel in nsh, rel
    for f in ("run_hub.py", "task_xml.py", "payload_tools.py", "stop-hub.ps1"):
        assert (WIN / f).is_file() and f in build
    assert '"bin\\run_hub.py"' in build and '"tools\\$f"' in build
    assert "PYTHONUTF8" in (WIN / "run_hub.py").read_text() and "-X utf8" in (WIN / "task_xml.py").read_text()
    assert "pythonw.exe" in task_xml.build_task_xml(install_dir="C:/x", user="a\\b")


def test_the_fast_model_reader_needs_nothing_the_pc_may_not_have_and_ships_its_notices():
    """MUTATION: drop ``crt-static`` -> the program asks for vcruntime140.dll and does not start on a clean PC."""
    build = (WIN / "build-hub-payload.ps1").read_text()
    flags, cargo = build.index('$env:RUSTFLAGS = "-C target-feature=+crt-static"'), build.index("Run-Native cargo")
    assert flags < cargo and "vcruntime\\d+" in build[cargo:]
    assert "$env:RUSTFLAGS = $rustFlagsBefore" in build[cargo:]
    notices = (ROOT / "hub/mesh/THIRD-PARTY-NOTICES.txt").read_text()
    for text in (build, (ROOT / "hub/installer/build_app.sh").read_text()):
        assert "printerpilot-mesh-NOTICES.txt" in text
    for text in (notices, (ROOT / "hub/mesh/src/collapse.rs").read_text()):
        assert "Sven Forstmann" in text and "Permission is hereby granted, free of charge" in text


def test_the_pth_file_reaches_the_payload_root_from_python_lib_site_packages():
    build = (WIN / "build-hub-payload.ps1").read_text()
    m = re.search(r'"(\.\.\\\.\.\\\.\.\\src)`r`n(\.\.\\\.\.\\\.\.\\site-packages)`r`n"', build)
    assert m, "the .pth lines changed"
    site = Path("/root/python/Lib/site-packages")
    for line in m.groups():
        target = os.path.normpath(os.path.join(site, line.replace("\\", "/")))
        assert target in ("/root/src", "/root/site-packages")


def test_the_hub_is_installed_beside_not_over_his_data():
    """config and data live in %LOCALAPPDATA%\\PrinterPilot\\{config,data}; the hub program goes in ...\\PrinterPilot\\hub and nowhere else."""
    nsh = HOOKS.read_text()
    assert 'SetOutPath "$INSTDIR\\hub"' in nsh and 'File /r "${PP_PAYLOAD}\\*"' in nsh
    for line in nsh.splitlines():
        code = line.split(";")[0]
        if code.strip().startswith(("RMDir /r", "Delete ")):
            assert '"$INSTDIR\\hub"' in code, f"a recursive delete outside the hub folder: {line!r}"
        assert not re.search(r"RMDir\s+/r\s+\"\$INSTDIR\"", code)
        if code.strip().startswith(("RMDir", "Delete ")):
            assert "config" not in code and "data" not in code.replace("$PLUGINSDIR", "")


# ===================================================================================================================== the NSIS hooks
def test_the_four_hooks_exist_and_the_uninstaller_says_what_it_left():
    nsh = HOOKS.read_text()
    for macro in ("NSIS_HOOK_PREINSTALL", "NSIS_HOOK_POSTINSTALL", "NSIS_HOOK_PREUNINSTALL", "NSIS_HOOK_POSTUNINSTALL"):
        assert f"!macro {macro}" in nsh
    post = nsh[nsh.index("!macro NSIS_HOOK_POSTUNINSTALL"):]
    for words in ("were NOT deleted", "%LOCALAPPDATA%\\PrinterPilot", "Documents", "Credential Manager", "delete those folders yourself"):
        assert words in post, words


def test_upgrade_stops_and_waits_before_replacing_and_uninstall_stops_and_unregisters():
    nsh = HOOKS.read_text()
    pre = nsh[nsh.index("!macro NSIS_HOOK_PREINSTALL"):nsh.index("!macro NSIS_HOOK_POSTINSTALL")]
    stop_call = '-File "$PLUGINSDIR\\pp-stop-hub.ps1" -InstallDir "$INSTDIR"'
    assert "PP_RUN stop-hub" in pre and stop_call in pre
    assert pre.index(stop_call) < pre.index('RMDir /r "$INSTDIR\\hub"')
    assert "Abort" in pre                                                            # a hub that will not stop stops the upgrade
    post = nsh[nsh.index("!macro NSIS_HOOK_POSTINSTALL"):nsh.index("!macro NSIS_HOOK_PREUNINSTALL")]
    assert post.index("payload_tools.py") < post.index("schtasks.exe\" /Create") < post.index("schtasks.exe\" /Run")
    assert "/XML" in post and '${GetOptions} $CMDLINE "/NOHUBSTART"' in post and "SetErrorLevel 4" in post
    unins = nsh[nsh.index("!macro NSIS_HOOK_PREUNINSTALL"):nsh.index("!macro NSIS_HOOK_POSTUNINSTALL")]
    assert "-Unregister" in unins and "/Delete" in unins
    ps = (WIN / "stop-hub.ps1").read_text()
    assert "/DISABLE" in ps and "/End" in ps and "Stop-Process" in ps and "exit 3" in ps and "-Unregister" in ps


def test_the_hook_is_added_by_the_hub_installer_build_only_never_to_the_checked_in_tauri_config():
    """desktop/scripts/build-windows.sh builds the desktop-only installer from the checked-in config; it must keep working, so the hook (which
    refuses to build without a hub payload) is merged in by build-installer.ps1 alone."""
    for rel in ("desktop/src-tauri/tauri.windows.conf.json", "desktop/src-tauri/tauri.conf.json"):
        assert "installerHooks" not in (ROOT / rel).read_text(), rel
    assert hashlib.sha256((ROOT / "desktop/src-tauri/tauri.windows.conf.json").read_bytes()).hexdigest() == WINDOWS_CONF_SHA
    win = json.loads((ROOT / "desktop/src-tauri/tauri.windows.conf.json").read_text())
    assert win["bundle"]["windows"]["nsis"]["installMode"] == "currentUser"        # per-user: no administrator
    build = (WIN / "build-installer.ps1").read_text()
    assert 'installerHooks = (Join-Path $here "installer-hooks.nsh")' in build and '"--config", $cfg' in build and "--bundles" in build
    assert HOOKS.is_file()


@pytest.mark.skipif(shutil.which("makensis") is None or sys.platform == "win32", reason="needs makensis (Mac: brew install makensis)")
def test_the_hooks_compile_with_makensis_and_an_unset_payload_is_refused(tmp_path):
    pay = tmp_path / "pay"
    (pay / "tools").mkdir(parents=True)
    (pay / "tools" / "stop-hub.ps1").write_text("x")
    (pay / "MANIFEST.json").write_text("{}")
    stub = tmp_path / "stub.nsi"
    stub.write_text(f"""Unicode true
!include FileFunc.nsh
!include LogicLib.nsh
OutFile "{tmp_path / 'stub.exe'}"
InstallDir "$LOCALAPPDATA\\PrinterPilot"
RequestExecutionLevel user
!include "{HOOKS}"
Var PassiveMode
Var UpdateMode
Function .onInit
  StrCpy $PassiveMode 0
  StrCpy $UpdateMode 0
FunctionEnd
Section Install
  !insertmacro NSIS_HOOK_PREINSTALL
  !insertmacro NSIS_HOOK_POSTINSTALL
  WriteUninstaller "$INSTDIR\\u.exe"
SectionEnd
Section Uninstall
  !insertmacro NSIS_HOOK_PREUNINSTALL
  !insertmacro NSIS_HOOK_POSTUNINSTALL
SectionEnd
""")
    env = {**os.environ, "LC_ALL": "en_US.UTF-8", "PP_HUB_PAYLOAD": str(pay)}
    r = subprocess.run(["makensis", "-V2", "-WX", str(stub)], env=env, capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "stub.exe").stat().st_size > 10_000
    env.pop("PP_HUB_PAYLOAD")
    r = subprocess.run(["makensis", "-V2", str(stub)], env=env, capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode != 0 and "PP_HUB_PAYLOAD must name a built hub payload" in r.stdout + r.stderr
    env["PP_HUB_PAYLOAD"] = str(tmp_path / "does-not-exist")
    r = subprocess.run(["makensis", "-V2", str(stub)], env=env, capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode != 0 and "PP_HUB_PAYLOAD must name" in r.stdout + r.stderr


# ====================================================================================================== PowerShell (no pwsh needed)
PS_FILES = ["stop-hub.ps1", "build-hub-payload.ps1", "build-installer.ps1"]


def _ps_skeleton(text: str) -> str:
    """The script with comments, here-strings and the CONTENT of string literals removed, so brackets can be counted. A small scanner, not a
    parser: it knows single and double quoted strings, backtick escapes, # comments, <# #> blocks. A $( ... ) inside a double-quoted string is
    kept, because its brackets are code."""
    text = re.sub(r"<#.*?#>", "", text, flags=re.S)
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif c == "'":
            i += 1
            while i < n and not (text[i] == "'" and text[i + 1:i + 2] != "'"):
                i += 2 if text[i] == "'" else 1
            i += 1
            out.append("''")
        elif c == '"':
            i += 1
            depth = 0
            while i < n:
                if text[i] == "`":
                    i += 2
                    continue
                if text[i] == "$" and text[i + 1:i + 2] == "(":
                    depth += 1
                    out.append("(")
                    i += 2
                    continue
                if depth:
                    if text[i] == "(":
                        depth += 1
                    elif text[i] == ")":
                        depth -= 1
                    if text[i] in "{}[]()":
                        out.append(text[i])
                elif text[i] == '"':
                    break
                i += 1
            i += 1
            out.append('""')
        elif c == "`":
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


@pytest.mark.parametrize("name", PS_FILES)
def test_powershell_files_have_balanced_brackets_and_quotes(name):
    skeleton = _ps_skeleton((WIN / name).read_text(encoding="utf-8"))
    for o, c in ("{}", "()", "[]"):
        assert skeleton.count(o) == skeleton.count(c), f"{name}: unbalanced {o}{c}"
    # a string that never closes swallows the rest of the file, which the scanner would show as a skeleton far shorter than the source
    assert len(skeleton) > 0.4 * len((WIN / name).read_text(encoding="utf-8").split("#>")[-1]) * 0.5


def test_the_bracket_checker_itself_bites():
    assert _ps_skeleton('$a = @{ x = (1 + 2) }').count("(") == 1
    bad = _ps_skeleton('function f { if ($x) { "a" }')
    assert bad.count("{") != bad.count("}")


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh is not installed here")
@pytest.mark.parametrize("name", PS_FILES)
def test_powershell_files_parse_with_the_real_parser(name):
    script = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$t,[ref]$e);"
              "if($e.Count){$e|ForEach-Object{$_.ToString()};exit 1}")
    r = subprocess.run(["pwsh", "-NoProfile", "-Command", script, str(WIN / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_the_signing_block_says_signing_is_not_done_here_refuses_dash_sign_and_holds_no_secret():
    build = (WIN / "build-installer.ps1").read_text()
    assert "AUTHENTICODE SIGNING -- NEVER DONE BY THIS SCRIPT" in build and "function Invoke-AuthenticodeSigning" in build
    assert "UNSIGNED" in build and "NOT SHIPPABLE UNSIGNED" in build
    for forbidden in ("signtool", "Set-AuthenticodeSignature", "AZURE_", "client_secret", "ClientSecret", "TENANT", "password", "pfx"):
        assert forbidden.lower() not in build.lower(), forbidden
    body = build[build.index("function Invoke-AuthenticodeSigning"):build.index("New-Item -ItemType Directory")]
    assert "if (-not $Sign)" in body and "return $false" in body and "throw" in body             # off unless asked, and asking is refused: the Mac mini signs
    assert "signCommand" not in (ROOT / "desktop/src-tauri/tauri.windows.conf.json").read_text()    # no signing configured behind the hook's back
    assert "sign-windows.sh" in build and "sign-installer-on-mini.sh" in build                  # the Mac-mini path is named as the thing to run, not run


def test_no_script_asks_for_administrator():
    for p in [*WIN.glob("*"), SMOKE, *([WORKFLOW] if WORKFLOW.is_file() else [])]:
        if p.suffix in (".ps1", ".py", ".nsh", ".yml"):
            t = p.read_text(encoding="utf-8")
            assert "-Verb RunAs" not in t and "RunAs" not in t.replace("RunAsUser", ""), p.name
    assert "RequestExecutionLevel admin" not in HOOKS.read_text()


# ==================================================================================================== the Windows run's own logic
def test_snapshot_and_compare_find_a_deleted_or_changed_file(tmp_path):
    d = tmp_path / "data"
    (d / "sub").mkdir(parents=True)
    (d / "w5-sentinel-data.txt").write_text("data sentinel\n")
    (d / "sub" / "db.sqlite").write_bytes(b"1")
    (d / "sub" / "db.sqlite-wal").write_bytes(b"1")
    (d / "tokens.json").write_text("{}")
    before = smoke.snapshot_tree(d)
    assert set(before) == {"w5-sentinel-data.txt", "sub/db.sqlite", "sub/db.sqlite-wal", "tokens.json"}
    assert smoke.compare_snapshot(before, smoke.snapshot_tree(d), exact={"w5-sentinel-data.txt"}) == []
    (d / "sub" / "db.sqlite-wal").unlink()                                      # a clean close removes it: not his data going missing
    (d / "sub" / "db.sqlite").write_bytes(b"22")                                # the hub rewrites it: only existence matters
    assert smoke.compare_snapshot(before, smoke.snapshot_tree(d), exact={"w5-sentinel-data.txt"}) == []
    (d / "w5-sentinel-data.txt").write_text("CHANGED\n")
    assert smoke.compare_snapshot(before, smoke.snapshot_tree(d), exact={"w5-sentinel-data.txt"}) == ["changed: w5-sentinel-data.txt"]
    (d / "sub" / "db.sqlite").unlink()
    (d / "tokens.json").unlink()
    assert smoke.compare_snapshot(before, smoke.snapshot_tree(d), ignore=set()) == ["gone: sub/db.sqlite", "gone: tokens.json"]
    assert smoke.snapshot_tree(tmp_path / "nope") == {}


def test_token_labels_reads_the_hubs_token_store_shape():
    text = json.dumps({"tokens": [{"label": "PrinterPilot desktop", "sha256": "aa", "created_at": "x"}, {"label": "w5-ci", "sha256": "bb"}]})
    assert smoke.token_labels(text) == {"PrinterPilot desktop": "aa", "w5-ci": "bb"}
    assert smoke.APP_LABEL == "PrinterPilot desktop"
    assert 'pub const LABEL: &str = "PrinterPilot desktop";' in (ROOT / "desktop/src-tauri/src/enrol.rs").read_text()


def test_the_run_uses_the_apps_real_install_location_and_binary_name():
    assert "printerpilot-desktop.exe" in SMOKE.read_text()
    cargo = (ROOT / "desktop/src-tauri/Cargo.toml").read_text()
    assert re.search(r'name\s*=\s*"printerpilot-desktop"', cargo)
    assert 'installMode": "currentUser"' in (ROOT / "desktop/src-tauri/tauri.windows.conf.json").read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="this is the off-Windows refusal")
@pytest.mark.parametrize("section", ["install", "task", "run", "upgrade", "desktop", "uninstall"])
def test_every_section_refuses_off_windows_without_touching_anything(section, tmp_path):
    """A SUBPROCESS, the real platform: the guard is never flipped so that the installer, a server or %LOCALAPPDATA% could be reached."""
    out = tmp_path / "out"
    r = subprocess.run([sys.executable, str(SMOKE), section, "--out", str(out), "--installer", str(tmp_path / "no.exe")],
                       capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "LOCALAPPDATA"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "skipped: it installs software" in r.stdout
    assert sorted(p.name for p in out.iterdir()) == [f"verdict-{section}.txt"]


# ===================================================================================================================== the workflow
def _workflow():
    if not WORKFLOW.is_file():
        pytest.skip("the hand-started Windows installer workflow (desktop-windows.yml) is not part of this repository")
    return WORKFLOW.read_text(encoding="utf-8")


STEPS = ["install", "task", "run", "upgrade", "desktop", "uninstall"]


def test_the_workflow_is_still_dispatch_only_and_the_installer_job_asks_for_no_elevation():
    text = _workflow()
    on = text[text.index("\non:\n"):text.index("\npermissions:")]
    assert "workflow_dispatch:" in on and not re.search(r"^\s+(push|pull_request|schedule):", on, re.M)
    job = text[text.index("\n  installer:\n"):]
    assert "runs-on: windows-latest" in job and "self-hosted" not in job
    assert "sudo" not in job and "RunAs" not in job.replace("RunAsUser", "")
    assert "options: [" in text and "installer" in text[text.index("options: ["):text.index("options: [") + 80]
    assert "    if: ${{ inputs.which == 'installer' || inputs.which == 'all' }}" in job


def test_every_installer_section_is_a_named_step_counted_in_the_verdict_and_its_evidence_is_kept():
    text = _workflow()
    job = text[text.index("\n  installer:\n"):]
    verdict = job[job.index("name: Verdict"):]
    keep = job[job.index("name: Keep the evidence"):job.index("name: Verdict")]
    for sec in STEPS:
        step = re.search(rf"id: w5_{sec}\n(.*?)(?=\n      - name:)", job, re.S)
        assert step, f"no step w5_{sec}"
        body = step.group(1)
        assert f"windows_installer_smoke.py {sec} --out" in body and "continue-on-error: true" in body and "exit $LASTEXITCODE" in body
        gate = verdict[verdict.index("foreach ($o in"):]
        assert f"steps.w5_{sec}.outcome" in gate, f"w5_{sec} is not in the verdict's pass/fail loop"
    for b in ("w5_build1", "w5_build2"):
        assert f"steps.{b}.outcome" in verdict[verdict.index("foreach ($o in"):]
    assert "w5-evidence" in keep and "if-no-files-found: error" in keep
    assert "NOT SHIPPABLE UNSIGNED" in verdict and "unsigned" in verdict.lower()


def test_the_workflow_sections_equal_the_scripts_sections_and_in_the_order_the_run_needs():
    src = SMOKE.read_text(encoding="utf-8")
    m = re.search(r"^SECTIONS = \{(.*?)\}$", src, re.M)
    assert re.findall(r'"(\w+)":', m.group(1)) == STEPS
    job = _workflow()
    job = job[job.index("\n  installer:\n"):]
    assert [job.index(f"id: w5_{s}") for s in STEPS] == sorted(job.index(f"id: w5_{s}") for s in STEPS)


def test_the_run_builds_with_the_relay_off_two_versions_and_a_bumped_app_version():
    job = _workflow()
    job = job[job.index("\n  installer:\n"):]
    assert job.count('-RelayUrl ""') == 2                     # a test run must never talk to the real relay
    assert 'HUB_V1: "0.1.0-w5ci.1"' in job and 'HUB_V2: "0.1.0-w5ci.2"' in job and '-AppVersion "0.1.1"' in job
    assert "PRINTERPILOT_NO_AI_AUTOSETUP=1" in job and "PRINTERPILOT_NO_HMS_LOOKUP=1" in job
    assert "--installer \"$env:INSTALLER1\"" in job and "--installer \"$env:INSTALLER2\"" in job
    assert "pair-app" not in job                              # the app pairs itself; the run mints a token only through the installed hub's own command


def test_the_run_proves_each_claim_the_brief_lists():
    s = SMOKE.read_text(encoding="utf-8")
    for needle in ("/S", "/NOHUBSTART", "schtasks.exe\", \"/Run\"", "/v1/health", "LeastPrivilege", "RestartOnFailure", "stale-canary",
                   "his-token-still-works-after-the-upgrade", "the-hub-came-back-on-the-new-version", "it-is-a-new-process-the-old-one-is-gone",
                   "the-app-wrote-its-same-machine-token", "his-credential-manager-entry-is-still-there", "sentinel-is-byte-identical",
                   "NOT SHIPPABLE unsigned"):
        assert needle in s, needle


def test_the_hub_payload_script_matches_w0s_requirements_handling_and_the_mac_scripts_python_source():
    build = (WIN / "build-hub-payload.ps1").read_text()
    assert 'Run-Native uv @("python", "install", $PythonSeries)' in build and "--only-binary" in build and '"requirements"' in build
    assert "win-amd64" in build and "robocopy" in build
    mac = (HUB / "installer" / "build_app.sh").read_text()
    assert 'PY_SERIES="3.11"' in mac and '$PythonSeries = "3.11"' in build


# ================================================================================ review fixes: stop log, fallback start, re-enable
def test_stop_hub_truncates_its_log_first_so_a_check_reads_only_this_runs_lines():
    ps = (WIN / "stop-hub.ps1").read_text()
    assert ps.index("Set-Content -Path $logFile -Value $null") < ps.index("function Say") < ps.index("$taskExists = Test-Task")


def test_stop_log_parsing_reads_one_runs_findings():
    live = ("stop-hub: task 'PrinterPilot Hub' registered: True; hub processes running: 2\nstop-hub: task disabled (exit 0)\n"
            "stop-hub: the hub is not running\n")
    got = smoke.parse_stop_log(live)
    assert got == {"saw_running": 2, "clean": True, "failed": False, "runs": 1}
    idle = smoke.parse_stop_log("stop-hub: task 'x' registered: False; hub processes running: 0\nstop-hub: the hub is not running\n")
    assert idle["saw_running"] == 0                                   # an earlier install's "nothing to stop" cannot pass the upgrade check
    two = smoke.parse_stop_log(live + live)
    assert two["runs"] == 2                                           # a log that was NOT truncated is recognised and refused
    assert smoke.parse_stop_log("stop-hub: FAILED, still running: 5")["failed"] is True
    src = SMOKE.read_text()
    assert 'parsed["runs"] == 1' in src and '(parsed["saw_running"] or 0) >= 1' in src


def test_the_fallback_launcher_is_exactly_the_tasks_own_command_line():
    cmd = smoke.launcher_command(INSTALL_DIR)
    root = smoke.parse_task_xml(_xml())
    ns = smoke.NS
    assert cmd[0] == root.find("t:Actions/t:Exec/t:Command", ns).text
    assert " ".join(cmd[1:]).replace('"', "") == root.find("t:Actions/t:Exec/t:Arguments", ns).text.replace('"', "")


def test_the_run_falls_back_to_the_launcher_in_both_steps_says_so_and_never_for_the_customer():
    src = SMOKE.read_text()
    assert len(re.findall(r'^\s+start_hub_directly\(v, "', src, re.M)) == 2                 # after /Run in `run`, and after the installer's /Run in `upgrade`
    assert "task-did-not-start-the-hub-so-the-launcher-was-started-directly" in src and "Customers get the task, not this." in src
    assert 'v.line("FINDING", "task-did-not-start' in src
    for p in (WIN / "installer-hooks.nsh", WIN / "task_xml.py", WIN / "run_hub.py"):
        assert "start_hub_directly" not in p.read_text()           # the product has no such path
    assert "Popen" not in (WIN / "installer-hooks.nsh").read_text()


def test_every_failure_after_the_task_was_disabled_turns_it_back_on():
    nsh = HOOKS.read_text()
    macro = nsh[nsh.index("!macro PP_REENABLE_TASK"):nsh.index("!macroend", nsh.index("!macro PP_REENABLE_TASK"))]
    assert '/Change /TN "${PP_TASK}" /ENABLE' in macro
    pre = nsh[nsh.index("!macro NSIS_HOOK_PREINSTALL"):nsh.index("!macro NSIS_HOOK_POSTINSTALL")]
    post = nsh[nsh.index("!macro NSIS_HOOK_POSTINSTALL"):nsh.index("!macro NSIS_HOOK_PREUNINSTALL")]
    assert pre.index("PP_REENABLE_TASK") < pre.index("Abort")                           # the stop failed: enable, then abort
    assert post.index("SetErrorLevel 2") < post.index("PP_REENABLE_TASK") < post.index('Abort "The PrinterPilot hub files')
    assert post.index("SetErrorLevel 4") < post.index("PP_REENABLE_TASK", post.index("SetErrorLevel 4")) < post.index("MessageBox")
    assert nsh.count("!insertmacro PP_REENABLE_TASK") == 3


# ================================================= runner-run fixes: PSModulePath, and an installer that says why it stopped
def _nsh_commands():
    return [ln for ln in HOOKS.read_text().splitlines() if "${PP_PS}\"" in ln and "-File" in ln]


def test_every_powershell_the_hooks_start_gets_a_clean_module_path_no_profile_and_no_prompt():
    nsh = HOOKS.read_text()
    cmds = _nsh_commands()
    assert len(cmds) == 3                                             # stop on install, stop and remove on uninstall: a fourth must be covered here
    for ln in cmds:
        assert "-NoProfile" in ln and "-NonInteractive" in ln and "-ExecutionPolicy Bypass" in ln, ln
    assert nsh.count("!insertmacro PP_POWERSHELL_SETUP") == 3
    setup = nsh[nsh.index("!macro PP_POWERSHELL_SETUP"):nsh.index("!macroend", nsh.index("!macro PP_POWERSHELL_SETUP"))]
    assert "SetEnvironmentVariable(t \"PSModulePath\"" in setup and "Session Manager\\Environment" in setup and "sysnative" in setup
    for use in re.finditer(r"PP_RUN (stop-hub|remove-hub)", nsh):       # the setup comes first in the same macro
        before = nsh[:use.start()]
        assert before.rindex("PP_POWERSHELL_SETUP") > before.rindex("!macro NSIS_HOOK_")
    ps = (WIN / "stop-hub.ps1").read_text()
    reset = ps.index("$env:PSModulePath = $machineModules")
    assert "GetEnvironmentVariable('PSModulePath', 'Machine')" in ps
    assert reset < ps.index("Set-Content") < ps.index("Get-CimInstance")  # before any cmdlet is resolved


def test_the_smoke_scripts_every_powershell_goes_through_one_clean_helper():
    src = SMOKE.read_text()
    assert len(re.findall(r'"powershell\.exe"', src)) == 1             # only inside powershell_argv
    argv = smoke.powershell_argv("Get-Date")
    assert argv[:6] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command"]
    assert argv[6].startswith("$m = [Environment]::GetEnvironmentVariable('PSModulePath','Machine')") and argv[6].endswith("Get-Date")
    env = smoke.clean_env({"PSModulePath": "C:\\pwsh7\\Modules", "psmodulepath": "x", "PATH": "p"})
    assert env == {"PATH": "p"}
    assert "env=clean_env(os.environ)" in src
    assert "Get-AuthenticodeSignature" in src and "powershell(SIGN_STATUS_PS.replace(" in src       # the signature FINDING uses the helper too


def test_every_abort_and_failure_in_the_hooks_is_logged_first_with_its_cause():
    nsh = HOOKS.read_text()
    lines = nsh.splitlines()
    aborts = [i for i, ln in enumerate(lines) if ln.strip().startswith("Abort ")]
    assert len(aborts) == 2
    for i in aborts:
        window = "\n".join(lines[max(0, i - 6):i])
        assert "PP_LOG `ABORT:" in window, lines[i]
    for i, ln in enumerate(lines):
        if ln.strip().startswith("SetErrorLevel"):
            assert "PP_LOG `" in "\n".join(lines[i:i + 2]) and ("ABORT:" in lines[i + 1] or "FAILED:" in lines[i + 1]), ln
    log_macro = nsh[nsh.index("!macro PP_LOG"):nsh.index("!macroend", nsh.index("!macro PP_LOG"))]
    assert "FileWrite" in log_macro and "DetailPrint" in log_macro and "install.log" in nsh


def test_every_command_the_hooks_run_is_logged_with_its_exit_code_and_output():
    nsh = HOOKS.read_text()
    assert "nsExec::ExecToLog" not in nsh                              # ExecToLog shows nothing in a silent install; ExecToStack is captured
    run_macro = nsh[nsh.index("!macro PP_RUN"):nsh.index("!macroend", nsh.index("!macro PP_RUN"))]
    assert "ExecToStack" in run_macro and "exit code: $0" in run_macro and "output: $1" in run_macro and "run (${_label})" in run_macro
    assert nsh.count("nsExec::") == 2                                  # PP_RUN, and the quiet "is there a task to re-enable" query
    for label in ("stop-hub", "verify", "task-xml", "task-create", "task-run", "task-end", "task-delete", "reenable"):
        assert f"PP_RUN {label} " in nsh, label


def test_the_failing_step_is_named_from_a_hook_log():
    log = ("==== PrinterPilot for Windows install ====\nrun (stop-hub): \"powershell.exe\" -File x.ps1\n  exit code: 0\n  output: stop-hub: ok\n"
           "run (verify): python payload_tools.py verify\n  exit code: 1\n  output: differs: bin/a.py\nABORT: the copied hub files did not verify (code 1).\n")
    got = smoke.failing_step(log)
    assert "run (verify)" in got and "exit code 1" in got and "ABORT: the copied hub files" in got
    assert "no failing command" in smoke.failing_step("run (a): x\n  exit code: 0\n")


def test_the_smoke_surfaces_the_hook_log_on_failure_and_the_workflow_keeps_it():
    src = SMOKE.read_text()
    assert "surface_install_log(v, out, tag, failed=not ok)" in src and "hook_log.unlink(missing_ok=True)" in src
    body = src[src.index("def surface_install_log"):src.index("def failing_step")]
    assert '"FINDING", f"{tag}-install.log"' in body and "install-hook.log.txt" in body and "copy_stop_log" in body and "verify" in body
    wf = _workflow()
    keep = wf[wf.index("name: Keep the evidence", wf.index("\n  installer:\n")):]
    gather = wf[wf.index("name: Gather the evidence into one folder"):wf.index("name: Keep the evidence", wf.index("name: Gather the evidence"))]
    assert "PrinterPilot\\logs" in gather and "printerpilot-stop-hub.log" in gather and "$w5 -File" in gather and "w5-evidence" in keep


# ================================================= run 40290359034: Python rewrote the shipped .pyc files before they were hashed
RUN_40290359034 = r"""==== PrinterPilot for Windows install: C:\Users\runneradmin\AppData\Local\PrinterPilot ====
PrinterPilot hub: stopping a running hub before its files are replaced...
powershell: C:\Windows\sysnative\WindowsPowerShell\v1.0\powershell.exe; PSModulePath reset to the machine value: C:\Modules\az_15.6.1
run (stop-hub): "C:\Windows\sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "x\pp-stop-hub.ps1" -InstallDir "C:\Users\runneradmin\AppData\Local\PrinterPilot"
  exit code: 0
  output: stop-hub: task 'PrinterPilot Hub' registered: False; hub processes running: 0
stop-hub: the hub is not running
PrinterPilot hub: installing the hub into C:\Users\runneradmin\AppData\Local\PrinterPilot\hub ...
run (verify): "C:\Users\runneradmin\AppData\Local\PrinterPilot\hub\python\python.exe" -I "C:\Users\runneradmin\AppData\Local\PrinterPilot\hub\tools\payload_tools.py" verify --root "C:\Users\runneradmin\AppData\Local\PrinterPilot\hub"
  exit code: 1
  output: differs: python/Lib/__pycache__/__future__.cpython-311.pyc
differs: python/Lib/urllib/__pycache__/parse.cpython-311.pyc
verify: FAILED, 11 problem(s)
ABORT: the copied hub files did not verify against MANIFEST.json (code 1). The task is being turned back on.
run (reenable): "C:\Windows\system32\schtasks.exe" /Change /TN "PrinterPilot Hub" /ENABLE
  exit code: 1
  output: ERROR: The specified task name "PrinterPilot Hub" does not exist in the system.
"""


def test_the_manifest_leaves_out_python_caches_and_verify_ignores_them(tmp_path):
    src = _tree(tmp_path / "p")
    (src / "python" / "Lib" / "__pycache__").mkdir(parents=True)
    (src / "python" / "Lib" / "__pycache__" / "types.cpython-311.pyc").write_bytes(b"stale")
    (src / "src" / "x.pyc").write_bytes(b"c")
    man = payload_tools.build_manifest(src)
    assert sorted(man["files"]) == ["bin/a.py", "src/b.txt"]
    (src / payload_tools.MANIFEST_NAME).write_text(json.dumps(man))
    (src / "python" / "Lib" / "__pycache__" / "types.cpython-311.pyc").write_bytes(b"REWRITTEN BY PYTHON")      # what happened on the runner
    assert payload_tools.verify_manifest(src) == []
    old = {"files": {**man["files"], "python/Lib/__pycache__/gone.pyc": {"sha256": "0", "size": 1}}}          # an older manifest that listed caches
    (src / payload_tools.MANIFEST_NAME).write_text(json.dumps(old))
    assert payload_tools.verify_manifest(src) == []
    (src / "bin" / "a.py").write_text("tampered\n")                                                          # real content is still checked
    assert payload_tools.verify_manifest(src) == ["differs: bin/a.py"]
    assert payload_tools.is_cache("a/__pycache__/b.py") and payload_tools.is_cache("x.pyc") and not payload_tools.is_cache("a/pycache.py")


def test_children_the_installer_starts_do_not_write_into_the_verified_folder_and_the_hub_may():
    nsh = HOOKS.read_text()
    for line in nsh.splitlines():
        if "python.exe" in line and "PP_RUN" in line:
            assert '-I -B "' in line, line                         # verify, task-xml
    smoke_src = SMOKE.read_text()
    for line in smoke_src.splitlines():
        if "hub_python()" in line and "run([" in line and "pair-app" not in line:
            assert '"-B"' in line, line
    # decision: the running hub MAY write its caches (not shipped, not in the manifest, removed with the folder); startup is faster after the first
    assert "-B" not in task_xml.build_task_xml(install_dir=INSTALL_DIR, user=USER).split("<Arguments>")[1].split("</Arguments>")[0].split()
    assert "PYTHONDONTWRITEBYTECODE" not in (WIN / "run_hub.py").read_text().split("ALWAYS =")[1].split("\n")[0]
    build = (WIN / "build-hub-payload.ps1").read_text()
    assert "compileall" not in build.replace("No bytecode is shipped", "")
    assert build.index('-Filter "__pycache__" $OutDir') < build.index('"manifest"')   # the caches are removed before the manifest is taken


def test_the_failing_step_on_this_runs_exact_log_is_verify_not_the_cleanup():
    got = smoke.failing_step(RUN_40290359034)
    assert "run (verify)" in got and "exit code 1" in got and "ABORT: the copied hub files did not verify" in got
    assert "reenable" not in got and "schtasks" not in got
    two = RUN_40290359034.replace("  exit code: 1\n  output: differs", "  exit code: 7\n  output: differs", 1)
    assert "exit code 7" in smoke.failing_step(two)                # the FIRST non-zero step, not the last
    assert "run (stop-hub)" in smoke.failing_step(RUN_40290359034.replace("  exit code: 0\n  output: stop-hub", "  exit code: 3\n  output: stop-hub", 1))


def test_reenable_on_a_first_install_says_there_is_no_task_instead_of_logging_an_error():
    nsh = HOOKS.read_text()
    macro = nsh[nsh.index("!macro PP_REENABLE_TASK"):nsh.index("!macroend", nsh.index("!macro PP_REENABLE_TASK"))]
    assert "/Query /TN" in macro and "no task to re-enable yet" in macro
    assert macro.index("/Query") < macro.index("PP_RUN reenable") < macro.index("no task to re-enable yet")


def test_a_failure_after_the_abort_is_a_consequence_not_the_cause():
    log = "run (a): x\n  exit code: 0\nABORT: something else failed.\nrun (reenable): y\n  exit code: 1\n"
    got = smoke.failing_step(log)
    assert got == "ABORT: something else failed." and "reenable" not in got


def test_reenable_runs_only_when_the_query_found_a_task():
    nsh = HOOKS.read_text()
    macro = nsh[nsh.index("!macro PP_REENABLE_TASK"):nsh.index("!macroend", nsh.index("!macro PP_REENABLE_TASK"))]
    assert "${If} $R9 == 0\n    !insertmacro PP_RUN reenable" in macro and "${Else}\n    !insertmacro PP_LOG `no task to re-enable yet" in macro


# ================================================= run 40354909511: five FAILs, two of them the check's fault, three the product's
def test_an_export_that_omits_default_valued_elements_is_read_as_the_defaults():
    """Run 40354909511: `schtasks /Query /XML` returned no RunLevel and no AllowStartOnDemand for a task registered with LeastPrivilege / true.
    Task Scheduler leaves out what has its default value; the schema defaults are LeastPrivilege and true."""
    exported = re.sub(r"\s*<RunLevel>.*?</RunLevel>", "", _xml())
    exported = re.sub(r"\s*<AllowStartOnDemand>.*?</AllowStartOnDemand>", "", exported)
    exported = re.sub(r"\s*<Enabled>.*?</Enabled>", "", exported)
    rows = smoke.check_task_xml(exported, INSTALL_DIR, USER)
    assert not [r for r in rows if not r[0]], [r for r in rows if not r[0]]
    by = {r[1]: r[2] for r in rows}
    assert "absent in the export" in by["task-runs-with-ordinary-rights (/RL LIMITED)"] and "absent in the export" in by["task-can-be-run-on-demand (schtasks /Run)"]


def test_an_absent_default_does_not_hide_a_real_elevation_or_a_real_off_switch():
    for bad, name in ((_xml().replace("LeastPrivilege", "HighestAvailable"), "task-runs-with-ordinary-rights (/RL LIMITED)"),
                      (_xml().replace("<AllowStartOnDemand>true", "<AllowStartOnDemand>false"), "task-can-be-run-on-demand (schtasks /Run)")):
        assert name in {r[1] for r in smoke.check_task_xml(bad, INSTALL_DIR, USER) if not r[0]}
    assert "task-does-not-ask-for-elevation" in {r[1] for r in smoke.check_task_xml(_xml().replace("LeastPrivilege", "HighestAvailable"), INSTALL_DIR, USER) if not r[0]}


def test_stop_hub_counts_processes_as_arrays_so_a_single_hub_process_is_seen_and_waited_for():
    """Run 40354909511: the stop log had no process count ('saw_running': None). A single CIM object returned from a function is not an array and
    its .Count is empty, so the wait loop and the force-stop both believed nothing was running. Every use is now wrapped in @()."""
    ps = (WIN / "stop-hub.ps1").read_text()
    code = "\n".join(ln for ln in ps.splitlines() if not ln.strip().startswith("#"))
    assert "(Get-HubProcesses).Count" not in code.replace("@(Get-HubProcesses).Count", "")
    assert not re.search(r"=\s*Get-HubProcesses", code)
    assert code.count("@(Get-HubProcesses)") >= 5
    assert "hub processes running: $($before.Count)$desc" in ps and "ForEach-Object { $_.Name + \" \" + $_.ProcessId }" in ps


def test_the_stop_log_parser_reads_the_new_line_with_process_names_and_pids():
    line = "stop-hub: task 'PrinterPilot Hub' registered: True; hub processes running: 2 (pythonw.exe 7420, python.exe 7611)\nstop-hub: the hub is not running\n"
    assert smoke.parse_stop_log(line) == {"saw_running": 2, "clean": True, "failed": False, "runs": 1}
    run_line = "stop-hub: task 'PrinterPilot Hub' registered: True; hub processes running: \nstop-hub: the hub is not running\n"   # what run 40354909511 logged
    assert smoke.parse_stop_log(run_line)["saw_running"] is None


def test_uninstall_removes_the_hub_folder_with_a_long_path_safe_delete_from_a_copy_of_the_script():
    nsh = HOOKS.read_text()
    pre = nsh[nsh.index("!macro NSIS_HOOK_PREUNINSTALL"):nsh.index("!macro NSIS_HOOK_POSTUNINSTALL")]
    post = nsh[nsh.index("!macro NSIS_HOOK_POSTUNINSTALL"):]
    assert 'CopyFiles /SILENT "$INSTDIR\\hub\\tools\\stop-hub.ps1" "$PLUGINSDIR\\pp-stop-hub.ps1"' in pre
    assert '-File "$PLUGINSDIR\\pp-stop-hub.ps1"' in pre and "-Unregister" in pre
    assert "PP_RUN remove-hub" in post and "-RemoveHub" in post and post.index("PP_RUN remove-hub") < post.index('RMDir /r "$INSTDIR') < post.rindex('RMDir "$INSTDIR"')
    assert 'PP_LOG `FAILED: the hub folder could not be removed`' in post
    ps = (WIN / "stop-hub.ps1").read_text()
    assert "[switch]$RemoveHub" in ps and 'rd /s /q "\\\\?\\$hubDir"' in ps and "exit 4" in ps
    assert "MANIFEST.json" in ps[ps.index("if ($RemoveHub)"):]             # only a PrinterPilot hub folder is ever deleted
    for line in post.splitlines():
        if line.strip().startswith("RMDir /r"):
            assert '"$INSTDIR\\hub"' in line


def test_the_smoke_waits_for_the_real_uninstall_process_and_shows_what_was_left():
    src = SMOKE.read_text()
    body = src[src.index("def sec_uninstall"):]
    assert "uninstaller_processes()" in body and "the-real-uninstall-process-ended" in body
    assert "wait_for(lambda: not task_exists() and not (idir" not in body             # no blind wait on the very conditions under test
    assert "list_tree(idir / \"hub\"" in body and 'surface_install_log(v, out, "uninstall"' in body
    assert smoke.long_path(r"C:\a\b", windows=True) == "\\\\?\\C:\\a\\b" and smoke.long_path("\\\\?\\C:\\a", windows=True) == "\\\\?\\C:\\a"
    assert smoke.long_path("/tmp/x", windows=False) == "/tmp/x"


def test_list_tree_names_what_is_left(tmp_path):
    d = tmp_path / "hub" / "x" / "y"
    d.mkdir(parents=True)
    (d / "f.txt").write_text("1")
    got = smoke.list_tree(tmp_path / "hub", 10)
    assert any(g.endswith("f.txt") for g in got) and len(got) == 3
    assert smoke.list_tree(tmp_path / "none") == []
    assert len(smoke.list_tree(tmp_path / "hub", 2)) == 2


def test_the_evidence_is_gathered_under_one_root_inside_the_workspace_before_upload():
    wf = _workflow()
    job = wf[wf.index("\n  installer:\n"):]
    gather, keep = job.index("name: Gather the evidence into one folder"), job.index("name: Keep the evidence")
    assert gather < keep < job.index("name: Verdict")
    upload = job[keep:job.index("name: Verdict")]
    assert upload.count("path:") == 1 and "${{ github.workspace }}/w5-evidence" in upload     # ONE path: no least-common-ancestor problem
    assert "~/" not in upload and "runner.temp" not in upload
    assert "if: always()" in job[gather:keep]


def test_the_uninstaller_wait_cannot_match_its_own_query():
    """Review of adb8fad4: the PowerShell query's own command line contained the pattern it searched for, so it always found itself and the wait
    never ended. The choice is now made on the program path alone, in Python, over a plain list of processes."""
    own_query = {"ProcessId": 4242, "Name": "powershell.exe", "ExecutablePath": r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                 "CommandLine": "powershell.exe -Command Get-CimInstance ... -like '*_?=*PrinterPilot*' ... '*\\~nsu*'"}
    real = {"ProcessId": 77, "Name": "Un_A.exe", "ExecutablePath": r"C:\Users\runneradmin\AppData\Local\Temp\~nsuA.tmp\Un_A.exe"}
    other = {"ProcessId": 5, "Name": "pythonw.exe", "ExecutablePath": r"C:\Users\runneradmin\AppData\Local\PrinterPilot\hub\python\pythonw.exe"}
    procs = [own_query, other, real]
    assert [p["ProcessId"] for p in procs if smoke.is_uninstaller(p, 4242)] == [77]
    assert [p["ProcessId"] for p in procs if smoke.is_uninstaller(p)] == [77]            # even without excluding itself
    assert not smoke.is_uninstaller({"ProcessId": 1, "ExecutablePath": None}) and not smoke.is_uninstaller({"ProcessId": 4242, "ExecutablePath": real["ExecutablePath"]}, 4242)
    src = SMOKE.read_text()
    body = src[src.index("def uninstaller_processes"):src.index("def task_exists")]
    assert "CommandLine" not in body and "_?=" not in body and "-like" not in body        # no pattern in the query text for it to match
    assert "if is_uninstaller(p, os.getpid())" in body                                    # and the list really is filtered by the path rule
