"""The Mac installer (hub/installer/): a customer's front door, a signed per-user app on a DMG.

Pinned here WITHOUT building the DMG (that needs network, a signing identity and Apple's notary): the LaunchAgent template is a
customer's and not the user's; install.sh against a fake sandbox home installs, writes a LaunchAgent that points at the installed
wrapper, replaces on upgrade, offers removal on reopen, and removal keeps customer data; the wrapper stands aside for a hand-made
hub; every script parses.

NOT pinned here, only exercised by `hub/installer/verify_app.sh <dmg>` run by hand against a built, notarised DMG: that the
bundled Python starts, every library imports, the hub answers, the signatures survive the copy. Nothing automated has
exercised launchd actually loading the generated plist at login.
"""
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

if sys.platform == "win32":
    pytest.skip("this tests the Mac installer (a LaunchAgent, a DMG and shell scripts); the Windows installer is slice W5",
                allow_module_level=True)


INSTALLER = Path(__file__).resolve().parents[1] / "installer"
PAYLOAD = INSTALLER / "payload"
APP = INSTALLER / "app"
LABEL = "com.owlkaltd.printerpilot.hub"
EXAMPLE_PLIST = INSTALLER.parent / "launchd" / "com.example.printerpilot-hub.plist"


def _template():
    return (PAYLOAD / f"{LABEL}.plist").read_text()


def test_launch_agent_is_not_owners_and_carries_no_personal_path():
    p = plistlib.loads(_template().encode())
    assert p["Label"] == LABEL and "alex" not in p["Label"]
    text = re.sub(r"<!--.*?-->", "", _template(), flags=re.S)
    assert "/Users/" not in text and ".venv" not in text


def test_launch_agent_runs_the_wrapper_and_uses_pp_relay():
    p = plistlib.loads(_template().encode())
    assert p["ProgramArguments"][0] == "@PROGRAM@/bin/printerpilot-hub"
    assert (PAYLOAD / "bin" / "printerpilot-hub").is_file()
    assert p["ProgramArguments"][1:] == ["run", "--port", "8095"]
    example = plistlib.loads(EXAMPLE_PLIST.read_bytes())
    assert p["EnvironmentVariables"]["PRINTERPILOT_RELAY_URL"] == example["EnvironmentVariables"]["PRINTERPILOT_RELAY_URL"] == "https://relay.example.com"
    assert p["KeepAlive"] == {"SuccessfulExit": False}       # standing aside exits 0 and must not be restarted into a loop


def test_scripts_are_executable_and_parse_and_entitlements_have_no_xml_comment():
    for f in [APP / "install.sh", PAYLOAD / "uninstall.sh", PAYLOAD / "bin" / "printerpilot-hub",
              INSTALLER / "build_app.sh", INSTALLER / "verify_app.sh"]:
        assert os.access(f, os.X_OK), f"{f.name} is not executable"
        assert subprocess.run(["bash", "-n", str(f)]).returncode == 0, f"{f.name} has a syntax error"
    # AMFI's strict parser rejects comments in entitlements (the desktop app learned this the hard way).
    assert "<!--" not in (APP / "entitlements.plist").read_text()
    plistlib.loads((APP / "entitlements.plist").read_bytes())
    assert "@VERSION@" in (APP / "Info.plist").read_text()


def test_build_script_signs_with_owlkas_own_identity_chooser_and_never_ships_pytest():
    b = (INSTALLER / "build_app.sh").read_text()
    assert "devid-identity.sh" in b and "notarytool submit" in b and "stapler staple" in b and "--options runtime" in b
    assert "pytest" in b
    runtime = [ln for ln in (INSTALLER.parent / "requirements.txt").read_text().splitlines()
               if ln.strip() and not ln.startswith("#") and not ln.lower().startswith("pytest")]
    assert any(ln.startswith("aiohttp") for ln in runtime) and not any("pytest" in ln for ln in runtime)


@pytest.fixture
def sandbox(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    payload = tmp_path / "payload"          # a fake payload: the real files minus the 100 MB of Python
    subprocess.run(["cp", "-R", str(PAYLOAD), str(payload)], check=True)
    env = {**os.environ, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1", "PP_NO_DIALOG": "1", "PP_PAYLOAD": str(payload)}
    for k in ("PRINTERPILOT_DATA_DIR", "PRINTERPILOT_CONFIG_DIR", "PRINTERPILOT_FOLDER_DIR", "PP_ANSWER", "PP_PROGRAM_DIR", "PP_AGENT_DIR"):
        env.pop(k, None)

    def run(version="1.0", **extra):
        (payload / "VERSION").write_text(version)
        return subprocess.run(["bash", str(APP / "install.sh")], env={**env, **extra}, capture_output=True, text=True)
    program = home / "Library" / "Application Support" / "PrinterPilot"
    agent = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    return home, program, agent, run


def test_install_writes_an_agent_pointing_at_the_installed_wrapper(sandbox):
    home, program, agent, run = sandbox
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    p = plistlib.loads(agent.read_bytes())
    assert p["Label"] == LABEL and "@PROGRAM@" not in agent.read_text()
    wrapper = Path(p["ProgramArguments"][0])
    assert wrapper == program / "bin" / "printerpilot-hub" and os.access(wrapper, os.X_OK)
    assert os.access(program / "uninstall.sh", os.X_OK) and (program / "VERSION").read_text() == "1.0"
    assert "open PrinterPilot on your iPhone" in r.stdout


def test_reopening_the_same_version_offers_removal_and_keep_changes_nothing(sandbox):
    home, program, agent, run = sandbox
    run()
    r = run(PP_ANSWER="keep")
    assert r.returncode == 0 and (program / "bin" / "printerpilot-hub").exists() and agent.exists()


def test_upgrade_replaces_the_program_and_keeps_customer_data(sandbox):
    home, program, agent, run = sandbox
    run("1.0")
    (program / "left-over-from-v1").write_text("x")
    data = home / ".local" / "share" / "printerpilot" / "ledger.sqlite"
    folder = home / "Documents" / "PrinterPilot" / "benchy.3mf"
    for f in (data, folder):
        f.parent.mkdir(parents=True)
        f.write_text("mine")
    assert run("2.0").returncode == 0
    assert (program / "VERSION").read_text() == "2.0" and not (program / "left-over-from-v1").exists()
    assert data.read_text() == folder.read_text() == "mine"


def test_remove_deletes_the_program_and_keeps_data_and_says_where(sandbox):
    home, program, agent, run = sandbox
    run()
    data = home / ".local" / "share" / "printerpilot" / "ledger.sqlite"
    data.parent.mkdir(parents=True)
    data.write_text("history")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PRINTERPILOT_")}   # the suite's conftest redirects these
    env = {**clean, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1"}
    dry = subprocess.run([str(program / "uninstall.sh"), "--dry-run"], env=env, capture_output=True, text=True)
    assert dry.returncode == 0 and program.exists(), "a dry run must change nothing"
    r = run(PP_ANSWER="remove")
    assert not program.exists() and not agent.exists() and data.read_text() == "history"
    out = subprocess.run([str(PAYLOAD / "uninstall.sh"), "--dry-run"], env=env, capture_output=True, text=True).stdout
    assert str(data.parent) in out, "the customer must be told where their data stays"


def test_remove_takes_the_design_tools_it_installed_but_never_a_hand_made_environment(sandbox, tmp_path):
    home, program, agent, run = sandbox
    run()
    data = tmp_path / "data"
    ours, hand = data / "cad-venv", tmp_path / "handdata" / "cad-venv"
    (ours / ".pack").mkdir(parents=True)
    (ours / ".pack" / "receipt.json").write_text("{}")
    (ours / "big.bin").write_text("700MB")
    (data / "ledger.sqlite").write_text("history")
    (hand / "bin").mkdir(parents=True)
    (hand / "mine.txt").write_text("alex's")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PRINTERPILOT_")}
    uninstall = [str(PAYLOAD / "uninstall.sh")]

    def env(d):
        return {**clean, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1", "PRINTERPILOT_DATA_DIR": str(d)}
    # a hand-made one in the data dir: left alone, and said to be
    r = subprocess.run(uninstall, env=env(hand.parent), capture_output=True, text=True)      # a REAL run, not a dry one
    assert "set up by hand, left alone" in r.stdout and "installed design tools" not in r.stdout
    assert (hand / "mine.txt").read_text() == "alex's" and (hand / "bin").is_dir()
    # one carrying our receipt: a dry run changes nothing and says so; the real run removes it
    dry = subprocess.run(uninstall + ["--dry-run"], env=env(data), capture_output=True, text=True)
    assert "and the installed design tools" in dry.stdout and (ours / "big.bin").exists(), "a dry run must change nothing"
    r = subprocess.run(uninstall, env=env(data), capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    assert not ours.exists()
    assert (data / "ledger.sqlite").read_text() == "history"                 # the customer's history stays
    assert (hand / "mine.txt").read_text() == "alex's"


def test_uninstall_removes_a_part_finished_install_when_cad_venv_itself_never_arrived(sandbox, tmp_path):
    """An install killed mid-copy leaves `cad-venv.installing` and NO `cad-venv`. Ownership used to be read from
    `cad-venv/.pack` alone, so uninstall called it "absent", exited 0, and stranded up to ~793 MB for ever. The
    trigger is ordinary: a force quit, a restart or a power cut during the copy, and then a removal."""
    home, program, agent, run = sandbox
    run()
    data = tmp_path / "data"
    stray, replaced = data / "cad-venv.installing", data / "cad-venv.replaced"
    (stray / "lib").mkdir(parents=True)
    (stray / "big.bin").write_text("790MB of OCCT")
    replaced.mkdir(parents=True)
    (replaced / "old.bin").write_text("the previous kernel")
    (data / "ledger.sqlite").write_text("history")
    assert not (data / "cad-venv").exists(), "the premise: the install never produced cad-venv"
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PRINTERPILOT_")}
    env = {**clean, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1", "PRINTERPILOT_DATA_DIR": str(data)}

    dry = subprocess.run([str(PAYLOAD / "uninstall.sh"), "--dry-run"], env=env, capture_output=True, text=True)
    assert (stray / "big.bin").exists(), "a dry run must change nothing"

    # BEHAVIOUR FIRST, WORDING LAST, deliberately. A wording assertion placed first stops the test before the real
    # pins ever run, so an innocent rewording would look identical to the stranding bug coming back.
    r = subprocess.run([str(PAYLOAD / "uninstall.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    assert not stray.exists() and not replaced.exists(), f"stranded: {r.stdout}"
    assert (data / "ledger.sqlite").read_text() == "history"      # the customer's history is still never touched
    assert "part-finished install" in dry.stdout, dry.stdout      # and it SAID so, rather than reporting "absent"


def test_uninstall_leaves_a_hand_made_cad_venv_even_when_a_crashed_install_sits_beside_it(sandbox, tmp_path):
    """The two questions are separate: whether `cad-venv` is ours (only its `.pack` says so) and whether a
    part-finished install is beside it (the sibling names are ours by construction). Sharing one flag made a
    leftover sibling confer ownership of the customer's OWN folder, which uninstall then deleted while calling it
    "installed by PrinterPilot". Reachable without anything exotic: a crashed install, then the customer builds
    their own design engine in that place, then they remove PrinterPilot."""
    home, program, agent, run = sandbox
    run()
    data = tmp_path / "data"
    hand, stray = data / "cad-venv", data / "cad-venv.installing"
    hand.mkdir(parents=True)
    (hand / "mine.txt").write_text("alex's own build")           # NO .pack: this folder is not ours
    stray.mkdir(parents=True)
    (stray / "big.bin").write_text("790MB of a crashed install")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PRINTERPILOT_")}
    env = {**clean, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1", "PRINTERPILOT_DATA_DIR": str(data)}

    r = subprocess.run([str(PAYLOAD / "uninstall.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    assert (hand / "mine.txt").read_text() == "alex's own build", f"deleted the customer's own folder: {r.stdout}"
    assert not stray.exists(), f"left the crashed install behind: {r.stdout}"
    assert "set up by hand, left alone" in r.stdout, r.stdout    # and it must not claim we installed it


def test_uninstall_refuses_to_delete_a_folder_that_is_not_ours(sandbox, tmp_path):
    home, program, agent, run = sandbox
    not_ours = tmp_path / "Precious"
    not_ours.mkdir()
    (not_ours / "thesis.docx").write_text("x")
    subprocess.run([str(PAYLOAD / "uninstall.sh")], env={**os.environ, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1",
                                                          "PP_PROGRAM_DIR": str(not_ours)}, capture_output=True, text=True)
    assert (not_ours / "thesis.docx").exists()


def test_a_hand_made_hub_means_installed_but_idle_and_the_wrapper_stands_aside(sandbox):
    home, program, agent, run = sandbox
    legacy = home / "Library" / "LaunchAgents" / "com.example.printerpilot-hub.plist"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("x")
    r = run()
    assert "stay idle" in r.stdout and legacy.read_text() == "x"      # never touched
    w = subprocess.run([str(program / "bin" / "printerpilot-hub"), "run"], env={**os.environ, "HOME": str(home)},
                       capture_output=True, text=True)
    assert w.returncode == 0 and "standing aside" in w.stderr


def test_bonjour_can_be_switched_off_for_a_test_hub(monkeypatch):
    import asyncio
    from printerpilot_hub import advertise
    monkeypatch.setenv("PRINTERPILOT_NO_BONJOUR", "1")
    assert asyncio.run(advertise.start(8095)) is None


# ------------------------------------------------------------------------------------------------ the bundled design kernel
@pytest.fixture
def kernel_sandbox(sandbox, tmp_path, monkeypatch):
    """install.sh with a tiny bundled kernel next to it, installed by the REAL `kernel_pack install` into a throwaway data dir."""
    import sys
    from printerpilot_hub.cad import kernel_pack as K
    if not K.platform_ok():
        pytest.skip("the design kernel is Apple-silicon only")
    from test_cad_kernel_pack import make_pack_tree
    home, program, agent, run = sandbox
    src = tmp_path / "cad-kernel"
    make_pack_tree(src)
    K.write_index(src)
    data = tmp_path / "data"
    hub_dir = str(INSTALLER.parent)

    def go(version="1.0", **extra):
        env = {"PP_KERNEL_SRC": str(src), "PP_PYTHON": sys.executable, "PP_PYTHONPATH": hub_dir, "PRINTERPILOT_DATA_DIR": str(data), **extra}
        return run(version, **env)
    return go, src, data, program, agent


def test_install_places_the_kernel_where_the_hub_looks_and_starts_nothing_without_it(kernel_sandbox):
    go, src, data, program, agent = kernel_sandbox
    r = go()
    assert r.returncode == 0, r.stdout + r.stderr
    venv = data / "cad-venv"
    assert (venv / ".pack" / "receipt.json").is_file() and os.access(venv / "bin" / "python3", os.X_OK)
    assert (venv / "lib" / "current").is_symlink()
    assert "The design tools are ready too." in r.stdout and "open PrinterPilot on your iPhone" in r.stdout
    assert not (program / "cad-kernel").exists(), "the kernel must not be copied into the program folder as well"


def test_an_upgrade_that_did_not_change_the_kernel_copies_nothing(kernel_sandbox):
    go, src, data, program, agent = kernel_sandbox
    go("1.0")
    receipt = data / "cad-venv" / ".pack" / "receipt.json"
    before = (receipt.read_text(), receipt.stat().st_ino)
    (data / "cad-venv" / "marker-proves-no-recopy").write_text("x")
    assert go("2.0").returncode == 0
    assert (receipt.read_text(), receipt.stat().st_ino) == before
    assert (data / "cad-venv" / "marker-proves-no-recopy").exists(), "the kernel was copied again: a fresh copy would not have the marker"
    assert (program / "VERSION").read_text() == "2.0"


def test_a_kernel_that_cannot_be_installed_does_not_stop_the_hub_installing(kernel_sandbox):
    go, src, data, program, agent = kernel_sandbox
    (src / ".pack" / "files.json").unlink()                      # a damaged installer
    r = go()
    assert r.returncode == 0 and agent.exists() and (program / "bin" / "printerpilot-hub").exists()
    assert "design tools could not be set up" in r.stdout and "incomplete" in r.stdout
    assert not (data / "cad-venv").exists()


def test_opening_the_app_again_puts_back_design_tools_that_went_missing(kernel_sandbox):
    go, src, data, program, agent = kernel_sandbox
    go()
    import shutil
    shutil.rmtree(data / "cad-venv")
    r = go(PP_ANSWER="keep")
    assert r.returncode == 0 and "design tools are set up again" in r.stdout
    assert (data / "cad-venv" / ".pack" / "receipt.json").is_file()
    r = go(PP_ANSWER="keep")                                     # whole this time: the ordinary Remove/Keep question
    assert r.returncode == 0 and "design tools" not in r.stdout


def test_a_hand_made_engine_is_left_alone_and_the_install_still_succeeds(kernel_sandbox):
    go, src, data, program, agent = kernel_sandbox
    mine = data / "cad-venv" / "bin"
    mine.mkdir(parents=True)
    (mine / "python").write_text("#!/bin/sh\n"); (mine / "python").chmod(0o755)
    (data / "cad-venv" / "precious.txt").write_text("alex's")
    r = go()
    assert r.returncode == 0 and agent.exists()
    assert (data / "cad-venv" / "precious.txt").read_text() == "alex's" and not (data / "cad-venv" / ".pack").exists()
    assert "design tools" not in r.stdout                        # nothing to report: his own engine stands


def test_a_failed_repair_on_reopening_still_offers_remove(kernel_sandbox):
    go, src, data, program, agent = kernel_sandbox
    go()
    import shutil
    shutil.rmtree(data / "cad-venv")
    (src / ".pack" / "files.json").unlink()                      # the repair cannot succeed now
    r = go(PP_ANSWER="remove")
    assert "could not" in r.stdout.lower() or "incomplete" in r.stdout
    assert not program.exists() and not agent.exists(), "Remove must still be reachable when the repair fails"


def test_remove_also_takes_our_kernel_whose_receipt_was_lost_but_not_a_hand_made_one(sandbox, tmp_path):
    home, program, agent, run = sandbox
    run()
    data, hand = tmp_path / "data", tmp_path / "hand"
    (data / "cad-venv" / ".pack").mkdir(parents=True)             # ours: the pack folder is there, the receipt is gone
    (data / "cad-venv" / "big.bin").write_text("700MB")
    (hand / "cad-venv" / "bin").mkdir(parents=True)
    (hand / "cad-venv" / "mine.txt").write_text("alex's")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PRINTERPILOT_")}
    for d in (data, hand):
        subprocess.run([str(PAYLOAD / "uninstall.sh")], env={**clean, "HOME": str(home), "PP_SKIP_LAUNCHCTL": "1", "PRINTERPILOT_DATA_DIR": str(d)},
                       capture_output=True, text=True)
    assert not (data / "cad-venv").exists()
    assert (hand / "cad-venv" / "mine.txt").read_text() == "alex's"


def test_an_intel_mac_is_told_plainly_and_nothing_is_installed(sandbox):
    home, program, agent, run = sandbox
    r = run("1.0", PP_ARCH="x86_64")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "Intel processor" in r.stdout and "Apple silicon" in r.stdout and "Nothing was installed" in r.stdout
    assert not program.exists() and not agent.exists(), "an Intel Mac must not be left with a half install"


def test_an_apple_silicon_mac_is_not_turned_away(sandbox):
    home, program, agent, run = sandbox
    assert run("1.0", PP_ARCH="arm64").returncode == 0 and (program / "VERSION").exists()
