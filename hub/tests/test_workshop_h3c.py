"""THE OPT-IN MADE-UP H3C (`PP_WORKSHOP_H3C=1`, tools/workshop/world.py `h3c_printer`): a Bambu Lab H3C with CMYKW reels on its
AMS 3H rack, served by the workshop's fake Bambu and read by the hub's REAL Bambu driver, so "Mix a colour" can be reached for
the printer Bambu Studio mixes for. And the workshop NEVER runs a real Bambu Studio: the hub's attempt is refused and logged.

MUTATION: drop the host redirect from netguard -> the H3C never connects and its trays never arrive; drop `is_bambu_studio`
from hub_runner.py's `_refused` -> a Bambu Studio run is ALLOWED in spawned.jsonl and the last test fails.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from workshop import netguard, world  # noqa: E402

CMYKW = ["#00AEEF", "#EC008C", "#FFF200", "#000000", "#FFFFFF"]


class _Sock:
    family = 2          # AF_INET


def test_the_second_bambu_address_is_sent_to_its_own_fake():
    saved = (dict(netguard._HOST_REDIRECT), set(netguard._HOST_ALIAS), dict(netguard._REDIRECT))
    try:
        netguard.add_redirects({"8883": 1001, "127.0.0.2:8883": 2001})
        assert netguard._check_address(_Sock(), ("127.0.0.1", 8883), "connect") == ("127.0.0.1", 1001)
        assert netguard._check_address(_Sock(), ("127.0.0.2", 8883), "connect") == ("127.0.0.1", 2001)
        # Another port of the second address (a passive FTPS data port): the same port, on 127.0.0.1.
        assert netguard._check_address(_Sock(), ("127.0.0.2", 18555), "connect") == ("127.0.0.1", 18555)
        with pytest.raises(netguard.BlockedByWorkshop):
            netguard._check_address(_Sock(), ("192.168.50.50", 8883), "connect")
    finally:
        netguard._HOST_REDIRECT.clear()
        netguard._HOST_REDIRECT.update(saved[0])
        netguard._HOST_ALIAS.clear()
        netguard._HOST_ALIAS.update(saved[1])
        netguard._REDIRECT.clear()
        netguard._REDIRECT.update(saved[2])


def test_bambu_studio_is_recognised_however_it_is_started():
    app = "/Users/x/Applications/BambuStudio-2.09.app/Contents/MacOS/BambuStudio"
    assert world.is_bambu_studio([app, "0"])
    assert world.is_bambu_studio(["/usr/bin/taskpolicy", "-b", app])
    assert not world.is_bambu_studio(["/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer", "0"])
    assert not world.is_bambu_studio(["grep", "BambuStudio-2.09.app"])


@pytest.fixture(scope="module")
def ws_h3c(tmp_path_factory):
    pytest.importorskip("psutil")          # as test_madeup_workshop.py, whose Workshop this uses
    from test_madeup_workshop import Workshop, _pick_offset
    out = tmp_path_factory.mktemp("workshop-h3c") / "out"
    old = os.environ.get("PP_WORKSHOP_H3C")
    os.environ["PP_WORKSHOP_H3C"] = "1"
    w = Workshop(out, _pick_offset())
    try:
        w.start()
        yield w
    finally:
        w.stop()
        if old is None:
            os.environ.pop("PP_WORKSHOP_H3C", None)
        else:
            os.environ["PP_WORKSHOP_H3C"] = old


def test_the_made_up_h3c_reports_cmykw_trays_through_the_real_driver(ws_h3c):
    def trays():
        st, j = ws_h3c.call("GET", "/v1/printers/bambu-h3c/trays")
        return j["trays"] if st == 200 and len(j.get("trays") or []) == 5 else None
    got = ws_h3c.until(trays, "the H3C's five trays", budget=40)
    assert [t["colour_hex"] for t in got] == CMYKW
    assert all(t["tool"] is not None and t["ams_kind"] == "AMS 3H" for t in got)
    assert got[0]["label"] == "AMS 1, slot 1"


def test_the_h3c_mixes_with_bambu_studio_and_says_why_when_it_cannot(ws_h3c):
    st, v = ws_h3c.call("GET", "/v1/slicer/version?printer=bambu-h3c")
    assert st == 200 and v["mix_engine"] == "bambu_studio" and v["mix_printer"] == "bambu-h3c"
    if not v["can_mix"]:
        assert v["can_mix_reason"].startswith("Colour mixing on this printer needs Bambu Studio")
    st, s = ws_h3c.call("POST", "/v1/slicer/mix/suggest", {
        "target": "#8E7CC3", "printer": "bambu-h3c",
        "filaments": [{"slot": i + 1, "colour": c} for i, c in enumerate(CMYKW)]})
    assert st == 200 and s["suggestions"]
    if v["can_mix"]:
        assert s["source"] == "bambu_recipes" and s["basis"]


def test_a_mixed_h3c_slice_is_taken_but_bambu_studio_is_never_run(ws_h3c, tmp_path):
    _, v = ws_h3c.call("GET", "/v1/slicer/version?printer=bambu-h3c")
    if not v["can_mix"]:
        pytest.skip("Bambu Studio 02.09 is not installed here, so the hub refuses the mix before any slice")
    model = tmp_path / "cube.stl"
    model.write_text("solid c\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 10 0\nendloop\n"
                     "endfacet\nendsolid c\n")
    _, trays = ws_h3c.call("GET", "/v1/printers/bambu-h3c/trays")
    slots = [t["slot"] for t in trays["trays"]]
    _, presets = ws_h3c.call("GET", "/v1/slicer/presets?printer=bambu-h3c")
    machine = next(m["name"] for m in presets["machine"] if m["name"].endswith("0.4 nozzle"))
    process = next(p["name"] for p in presets["process"] if "0.20mm" in p["name"])
    st, job = ws_h3c.call("POST", "/v1/slicer/slice", {
        "model_path": str(model), "printer": "bambu-h3c", "trays": slots, "machine": machine, "process": process,
        "mix": [{"components": [1, 2], "ratio": [50, 50], "apply_to": "model"}], "mix_compare": False})
    assert st in (200, 202), job
    jid = job.get("id") or job.get("job_id")

    def finished():
        _, j = ws_h3c.call("GET", f"/v1/slicer/jobs/{jid}")
        return j if j.get("state") in ("done", "failed", "cancelled") else None
    j = ws_h3c.until(finished, "the job to end", budget=90)
    assert j["state"] == "failed", "the workshop must never slice with Bambu Studio"
    t = j["request"]["trays"]                     # the job keeps them as {"<filament>": slot}
    assert [t[str(i + 1)] for i in range(len(slots))] == slots
    assert j["request"]["mix"][0]["components"] == [1, 2]
    spawned = [json.loads(x) for x in (ws_h3c.out / "spawned.jsonl").read_text().splitlines()]
    runs = [s for s in spawned if world.is_bambu_studio(s["argv"])]
    assert runs and not any(s["allowed"] for s in runs), runs
