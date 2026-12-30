"""The Orca version guard (slicer/orca_version.py): the hub never slices with a settings list made for another OrcaSlicer.

Every slicing route is driven against a FAKE Orca placed inside a fake app bundle whose Info.plist says which version it is,
so "installed" is read exactly the way the real Mac reads it. The served settings list is the bundled 2.5.1 one unless a
test points PRINTERPILOT_ORCA_SCHEMA somewhere else.
"""
import json
import plistlib

import pytest

from printerpilot_hub import hostos
from printerpilot_hub.slicer import orca_install, orca_version, runner
from printerpilot_hub.slicer.service import RequestError, bundled_schema_path

from slicer_helpers import make_fake_orca
from test_slicer_server import BODY, hub, wait_job  # noqa: F401  (hub is the fixture these tests reuse)

MISMATCH = ("This Mac has OrcaSlicer 2.5.0-beta installed, but PrinterPilot's settings list is for OrcaSlicer 2.5.1. "
            "Slicing with a mismatched list could produce a print nobody has checked, so PrinterPilot won't slice until "
            "they match.")


def bundle(tmp, version, name="OrcaX.app"):
    """A fake Orca inside ``<tmp>/<name>/Contents/MacOS/OrcaSlicer`` whose Info.plist says ``version``."""
    app = tmp / name
    (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
    return make_fake_orca(app / "Contents" / "MacOS" / "OrcaSlicer")


@pytest.fixture
def on_version(hub):
    """Point the hub's slicer at a fake Orca that reports ``version``."""
    def use(version, name="OrcaX.app"):
        hub.svc.orca_path = str(bundle(hub.tmp, version, name))
        return hub.svc.orca_path
    return use


def body(hub, **kw):
    return {**BODY, "model_path": str(hub.model), **kw}


# ------------------------------------------------------------------------------------------- the comparison itself
@pytest.mark.parametrize("a,b,same", [
    ("2.4.2", "v2.4.2", True), ("V2.4.2", "2.4.2", True), ("2.4.2.0", "v2.4.2", True), ("2.5.0-Beta", "v2.5.0-beta", True),
    ("2.5.0", "v2.4.2", False), ("2.4.3", "v2.4.2", False), ("2.5.0-beta", "v2.5.0", False),
    ("2.5.0-beta", "v2.5.0-alpha", False), ("2.4", "v2.4.2", False)])
def test_versions_are_compared_in_full_after_dropping_a_leading_v(a, b, same):
    assert orca_version.compare(a, b).matches is same


def test_unknown_installed_version_is_not_refused_but_says_so():
    vc = orca_version.compare("unknown", "v2.4.2")
    assert vc.matches is None and not vc.refuses
    assert "could not tell which version of OrcaSlicer is installed on this Mac" in vc.message
    assert "OrcaSlicer 2.4.2" in vc.message and orca_install.DOWNLOAD_PAGE in vc.fix


def test_the_refusal_names_both_versions_in_plain_english_mac():
    vc = orca_version.compare("2.5.0-beta", "v2.5.1")
    assert vc.refuses and vc.message == MISMATCH
    assert vc.fix == (f"Install OrcaSlicer 2.5.1 on this Mac: download OrcaSlicer 2.5.1 for macOS from "
                      f"{orca_install.DOWNLOAD_PAGE} and put it in your Applications folder in place of the copy that is "
                      "there now, then slice again. Or keep OrcaSlicer 2.5.0-beta and wait for a PrinterPilot update "
                      "with a settings list for it.")
    assert " it 2.5.1 " not in vc.fix                    # the #364 review: "replacing ... with it 2.5.1 from"
    assert "wait for a PrinterPilot update" in vc.fix


def test_the_refusal_says_pc_and_windows_installer_on_windows(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    vc = orca_version.compare("2.5.0", "v2.4.2")
    assert vc.refuses and vc.message.startswith("This PC has OrcaSlicer 2.5.0 installed")
    assert "Windows installer" in vc.fix and "macOS" not in vc.fix and "this PC" in vc.fix


def test_windows_reads_the_version_through_orca_install(monkeypatch, tmp_path):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    seen = []
    monkeypatch.setattr(orca_install, "installed_version", lambda folder: seen.append(folder) or "2.5.0")
    assert orca_version.installed_version(tmp_path / "OrcaSlicer" / "orca-slicer.exe") == "2.5.0"
    assert seen == [tmp_path / "OrcaSlicer"]


def test_mac_reads_the_bundle_around_the_binary_not_applications(tmp_path):
    exe = bundle(tmp_path, "2.5.0-beta")
    assert orca_version.installed_version(exe) == "2.5.0-beta"
    assert orca_version.installed_version(tmp_path / "loose-orca") is None        # no bundle, no Info.plist: unknown


# ------------------------------------------------------------------------------------------- every slicing route
async def test_matched_version_slices_as_before(hub, on_version):
    on_version("2.5.1")
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", j
    assert not any("OrcaSlicer" in w and "version" in w for w in j.get("warnings", []))


async def test_mismatch_refuses_a_slice_with_409_and_plain_reason(hub, on_version):
    on_version("2.5.0-beta")
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 409
    j = await r.json()
    assert j["reason"] == MISMATCH and orca_install.DOWNLOAD_PAGE in j["fix"]
    assert j["orca_version_check"]["matches"] is False and j["orca_version_check"]["installed"] == "2.5.0-beta"
    assert hub.svc.jobs == {}                                    # no job was made


async def test_mismatch_refuses_a_calibration_print(hub, on_version):
    on_version("2.5.0")
    r = await hub.post("/v1/slicer/calibrations/temperature_tower", json={**BODY, "printer": "sv08-max"}, headers=hub.h)
    assert r.status == 409
    assert (await r.json())["reason"].startswith("This Mac has OrcaSlicer 2.5.0 installed, but PrinterPilot's settings list")


async def test_mismatch_refuses_ask_before_the_ai_is_asked(hub, on_version):
    on_version("2.5.0")

    class Boom:                                                # the AI must never be reached
        def __getattr__(self, name):
            raise AssertionError("the AI was asked")
    with pytest.raises(RequestError) as e:
        await hub.svc.ask(body(hub, request="make it stronger"), None, Boom())
    assert e.value.status == 409 and "OrcaSlicer 2.5.0" in e.value.reason


async def test_mismatch_stops_the_settings_check_run_behind_the_settings_screen(hub, on_version):
    on_version("2.5.0")
    q = "&".join(f"{k}={v}" for k, v in BODY.items() if k != "printer").replace(" ", "%20").replace("@", "%40")
    r = await hub.get(f"/v1/slicer/preset?vendor=Sovol&{q}", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and "defaults" not in j, j
    assert j["defaults_error"].startswith("This Mac has OrcaSlicer 2.5.0 installed")


async def test_runner_refuses_before_orca_starts_for_any_direct_caller(hub, on_version, tmp_path):
    """The lowest point: ``runner.slice`` (also used directly by the size estimate and by scripts) and ``export_3mf``
    (per-object settings, painting, calibration models)."""
    exe = on_version("2.5.0-beta")
    store = hub.svc.profiles()
    m = store.resolve("Sovol", "machine", BODY["machine"])
    p = store.resolve("Sovol", "process", BODY["process"])
    f = store.resolve("Sovol", "filament", BODY["filament"])
    res = await runner.slice(hub.model, m, p, [f], store=store, orca_path=exe, workdir=tmp_path / "w")
    assert not res.ok and res.error.kind == "orca_version_mismatch" and res.error.message.startswith(MISMATCH)
    assert res.command == []                                   # Orca was never started
    ok, why = await runner.export_3mf(hub.model, tmp_path / "out.3mf", m, p, [f], store=store, orca_path=exe)
    assert not ok and why.startswith(MISMATCH) and not (tmp_path / "out.3mf").exists()


async def test_a_job_already_queued_is_still_refused_if_orca_changes_under_it(hub, on_version):
    """The backstop inside the runner covers the gap between the up-front check and Orca starting."""
    on_version("2.5.1")
    hub.gate.clear()                                            # hold the slice
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 202
    on_version("2.5.0")                                         # the customer upgrades Orca while it waits
    hub.gate.set()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "failed" and j["progress"]["message"].startswith("This Mac has OrcaSlicer 2.5.0 installed")


# ------------------------------------------------------------------------------------------- unknown version
async def test_unknown_version_slices_and_carries_the_warning(hub):
    # The shared fixture's fake Orca is a loose script, not an app bundle: its version cannot be read.
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 202
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done"
    assert any("could not tell which version of OrcaSlicer is installed" in w for w in j["warnings"]), j["warnings"]


# ------------------------------------------------------------------------------------------- the report the apps read
async def test_schema_and_version_endpoints_report_the_check(hub, on_version):
    on_version("2.5.0")
    for path in ("/v1/slicer/schema", "/v1/slicer/version"):
        r = await hub.get(path, headers=hub.h)
        assert r.status == 200
        c = (await r.json())["orca_version_check"]
        assert c == {"installed": "2.5.0", "settings_for": "2.5.1", "matches": False,
                     "message": c["message"], "fix": c["fix"]}
        assert c["message"].startswith("This Mac has OrcaSlicer 2.5.0 installed")
    on_version("2.5.1", "Orca251.app")
    c = (await (await hub.get("/v1/slicer/schema", headers=hub.h)).json())["orca_version_check"]
    assert c["matches"] is True and c["installed"] == "2.5.1" and c["fix"] == ""


async def test_report_reports_unknown(hub):
    c = (await (await hub.get("/v1/slicer/schema", headers=hub.h)).json())["orca_version_check"]
    assert c["matches"] is None and c["installed"] is None and c["settings_for"] == "2.5.1"


# ------------------------------------------------------------------------------------------- operator's own list
def _schema_for(tmp, tag):
    doc = json.loads(bundled_schema_path().read_text(encoding="utf-8"))
    doc["orca_tag"] = tag
    p = tmp / f"orca-schema-{tag}.facts.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


async def test_operator_schema_override_is_guarded_and_passes_when_it_matches(hub, on_version, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_ORCA_SCHEMA", str(_schema_for(hub.tmp, "v2.5.0-beta")))
    on_version("2.4.2")                                         # a 2.5 list against a 2.4.2 binary: refused
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 409
    assert (await r.json())["reason"].startswith("This Mac has OrcaSlicer 2.4.2 installed, but PrinterPilot's settings "
                                                 "list is for OrcaSlicer 2.5.0-beta.")
    on_version("2.5.0-beta", "Orca25.app")                       # the 2.5 list against a 2.5 binary: slices
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 202, await r.text()
    assert (await wait_job(hub, (await r.json())["job_id"]))["state"] == "done"

