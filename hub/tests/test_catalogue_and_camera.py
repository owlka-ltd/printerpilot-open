import asyncio

import pytest

from printerpilot_hub import catalogue
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.discovery import BAMBU_MODELS, bambu_from_ssdp, parse_ssdp
from printerpilot_hub.models import FAMILIES, SHAPES

from fakes import FakeDriver


def test_catalogue_validates():
    cat = catalogue.load()
    assert catalogue.validate(cat) == []


REQUIRED = {
    "bambu": ["a1", "a1-mini", "p1s", "x1-carbon", "h2d", "p2s"],
    "creality": ["k1", "k2", "ender-3-v3", "hi"],
    "elegoo": ["centauri-carbon", "neptune-4"],
    "sovol": ["sv06", "sv07", "sv08", "sv08-max", "m1d"],
    "snapmaker": ["u1", "snapmaker-2-a250", "j1", "artisan"],
    "prusa": ["mk4", "core-one", "mini-plus", "xl"],
    "anycubic": ["kobra-3", "kobra-s1"],
    "qidi": ["q1-pro", "plus4", "q2"],
    "flashforge": ["adventurer-5m", "ad5x"],
    "voron": [], "lightmake": ["l4"], "co-print": ["quadro"], "atomform": ["palette-300"], "axiloop": ["mc8"],
}


def test_catalogue_covers_the_spec_list():
    cat = {b["id"]: {m["id"] for m in b["models"]} for b in catalogue.load()["brands"]}
    for brand, models in REQUIRED.items():
        assert brand in cat, brand
        assert set(models) <= cat[brand], (brand, set(models) - cat[brand])
    assert cat["voron"]


def test_catalogue_every_family_and_shape_is_used_consistently():
    models = [m for b in catalogue.load()["brands"] for m in b["models"]]
    assert {m["family"] for m in models} <= set(FAMILIES)
    assert {m["shape"] for m in models} == set(SHAPES)       # every illustration shape is reachable
    for m in models:
        assert any(s["image_key"] for s in m["pairing_steps"])
        if m["family"] == "bambu":
            assert set(m["fields"]) == {"host", "serial", "access_code"}
            joined = " ".join(s["text"] for s in m["pairing_steps"]).lower()
            assert "lan only" in joined and "watch only" in joined and "password" in joined
        if not m["validated"]:
            assert m["tier_hint"] == "watch"                  # nothing unvalidated promises control


def test_catalogue_validator_catches_breakage():
    bad = {"brands": [{"id": "x", "name": "X", "models": [
        {"id": "m", "name": "M", "family": "nope", "shape": "round", "tier_hint": "god", "validated": True,
         "fields": ["password"], "pairing_steps": [{"text": "", "image_key": ""}]}]}]}
    errs = catalogue.validate(bad)
    assert len(errs) >= 5


def test_bambu_ssdp_parsing():
    data = (b"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nLocation: 10.0.0.5\r\n"
            b"NT: urn:bambulab-com:device:3dprinter:1\r\nUSN: SERIAL123\r\nDevModel.bambu.com: N2S\r\n"
            b"DevName.bambu.com: My A1\r\n\r\n")
    e = bambu_from_ssdp(parse_ssdp(data))
    assert e["family"] == "bambu" and e["host"] == "10.0.0.5" and e["serial"] == "SERIAL123"
    assert e["model"] == "A1" and e["shape"] == "bedslinger" and e["name_hint"] == "My A1"
    assert bambu_from_ssdp(parse_ssdp(b"NOTIFY * HTTP/1.1\r\nLocation: 1.2.3.4\r\n\r\n")) is None
    bambu_ids = {m["id"] for b in catalogue.load()["brands"] if b["id"] == "bambu" for m in b["models"]}
    assert set(BAMBU_MODELS.values()) <= bambu_ids


# ---------------- shared camera upstream ----------------
async def test_three_viewers_share_one_upstream_connection():
    d = FakeDriver("a1")
    hub = CameraHub(lambda cid: d)
    got = [[], [], []]

    async def viewer(i):
        async for frame in hub.subscribe("a1-cam"):
            got[i].append(frame)
            if len(got[i]) >= 3:
                break

    await asyncio.wait_for(asyncio.gather(*(viewer(i) for i in range(3))), 5)
    assert d.stream_connections == 1                           # ONE upstream, three viewers
    assert all(len(g) == 3 for g in got)
    await asyncio.sleep(0.05)
    assert hub.viewer_count("a1-cam") == 0
    assert hub._ups["a1-cam"].task is None                     # upstream torn down with the last viewer
    await hub.close()


async def test_recorder_hold_keeps_upstream_open_and_snapshot_uses_it():
    d = FakeDriver("a1", persistent=True)
    hub = CameraHub(lambda cid: d)
    hub.acquire("a1-cam")
    await asyncio.sleep(0.1)
    assert d.stream_connections == 1
    snap = await hub.snapshot("a1-cam")
    assert snap.startswith(b"\xff\xd8") and d.snapshots == 0   # served from the shared stream, no 2nd connection
    async for _ in hub.subscribe("a1-cam"):                    # a viewer joins and leaves
        break
    await asyncio.sleep(0.05)
    assert d.stream_connections == 1
    hub.release("a1-cam")
    await asyncio.sleep(0.1)
    t = hub._ups["a1-cam"].task
    assert t is None or t.done()                               # upstream closed when nobody wants it
    await hub.close()


async def test_snapshot_without_upstream_falls_back_to_driver():
    d = FakeDriver("sv08-max")
    hub = CameraHub(lambda cid: d)
    assert (await hub.snapshot("sv08-max-cam")).startswith(b"\xff\xd8") and d.snapshots == 1
    d.camera_ok = False
    with pytest.raises(Exception):
        await hub.snapshot("sv08-max-cam")


# --- what a camera failure SAYS -------------------------------------------------------------
#
# `DriverError.reason` is shown to the customer verbatim. It used to read "camera returned HTTP 502",
# which is the hub telling someone looking at their phone a fact about a protocol they have never heard
# of.
#
# These assert the RULE rather than the sentences, so rewording stays free and regressing to a
# status code does not.
#
# The first cut of this scraped the source with a regex that required a bare `"` after the `=`,
# so it could not see an f-string -- which is the exact shape the old defect had. A reviewer
# mutated the code back to `problem = f"camera returned HTTP {502}"` and all eleven tests still
# passed. My own revert check had "passed" for the wrong reason: restoring the old line removed
# a branch, the scrape found fewer sentences, and the COUNT guard fired while the banned-word
# assertion never ran. So this now walks the AST, which sees an f-string's literal parts too.

import ast
import inspect
import re

import pytest

from printerpilot_hub.drivers.moonraker import MoonrakerDriver

# Exact, not a floor. If you add or remove a failure sentence, change this deliberately and say
# why -- a ">=" guard passes after a sentence is deleted, which is the direction that matters.
EXPECTED_CAMERA_FAILURE_SENTENCES = 5


def _camera_failure_reasons() -> list[str]:
    """Every string literal assigned to `problem` in the snapshot path, f-strings included."""
    src = inspect.getsource(MoonrakerDriver.camera_snapshot)
    tree = ast.parse(textwrap.dedent(src))
    out: list[str] = []

    def literals(node: ast.AST) -> list[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.JoinedStr):          # an f-string: keep its literal parts
            return ["".join(v.value for v in node.values
                            if isinstance(v, ast.Constant) and isinstance(v.value, str))]
        if isinstance(node, ast.IfExp):              # a ternary: both arms reach the screen
            return literals(node.body) + literals(node.orelse)
        return []

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "problem" for t in node.targets
        ):
            out.extend(literals(node.value))
    return [r for r in out if r]


import textwrap  # noqa: E402 - used by _camera_failure_reasons above


def test_the_scrape_actually_finds_the_failure_sentences():
    # Without this the three tests below are vacuous, which is how the first version of them
    # missed the very regression they exist for.
    reasons = _camera_failure_reasons()
    assert len(reasons) == EXPECTED_CAMERA_FAILURE_SENTENCES, (
        f"expected {EXPECTED_CAMERA_FAILURE_SENTENCES} failure sentences, found "
        f"{len(reasons)}: {reasons}. If you changed them on purpose, update the constant."
    )


def test_a_camera_failure_never_shows_a_status_code_or_protocol_word():
    for r in _camera_failure_reasons():
        assert not re.search(r"\bHTTP\b|\b[1-5]\d\d\b", r), f"protocol detail on screen: {r!r}"
        assert not re.search(r"\bJPEG\b|\bURL\b|\btimeout\b", r, re.I), f"jargon on screen: {r!r}"


def test_a_camera_failure_reads_as_a_sentence():
    for r in _camera_failure_reasons():
        assert r[0].isupper(), f"not a sentence: {r!r}"
        assert r.endswith("."), f"not a sentence: {r!r}"


def test_the_fix_line_tells_the_customer_what_to_do():
    src = inspect.getsource(MoonrakerDriver.camera_snapshot)
    fix = re.search(r'DriverError\(problem,\s*"([^"]+)"', src)
    assert fix, "the snapshot failure must carry a fix line"
    assert "camera" in fix.group(1).lower()
