"""Objects excluded mid-print (Klipper `exclude_object`) must shorten the finish time, say so in words, and lower
confidence; a printer without it must be untouched.

Fixture is the real shape: 75 nightlight on an SV08 Max, 7 excluded, about 80% through. The live
`exclude_object` reply: {objects:[{name, center, polygon}], excluded_objects:[names], current_object:name}."""
import asyncio
from datetime import datetime, timezone

from printerpilot_hub import analytics
from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.moonraker import MoonrakerDriver, parse_status, summarise_exclusion
from printerpilot_hub.models import apportion_skipped, skip_confidence

NOW = datetime(2026, 10, 3, 12, 0, 0, tzinfo=timezone.utc)
PROGRESS = 0.80
PDUR = 70000.0
BASE_REMAINING = PDUR * (1 - PROGRESS) / PROGRESS   # 17500 s, the pace estimate with no exclusions


def names(n):
    return [f"OWL_NIGHTLIGHT_SQUARE.STL_ID_{i}_COPY_0" for i in range(n)]


def excl_status(total=75, skipped=7):
    ns = names(total)
    return {"objects": [{"name": n, "center": [1, 1], "polygon": [[0, 0], [1, 0], [1, 1]]} for n in ns],
            "excluded_objects": ns[:skipped], "current_object": ns[-1]}


def status(with_exclude=True, total=75, skipped=7):
    s = {"print_stats": {"state": "printing", "filename": "75x.gcode", "print_duration": PDUR,
                         "total_duration": PDUR + 60, "info": {"current_layer": 188, "total_layer": 235}},
         "virtual_sdcard": {"progress": PROGRESS}}
    if with_exclude:
        s["exclude_object"] = excl_status(total, skipped)
    return s


def parse(raw, **kw):
    ex = summarise_exclusion(raw) if "exclude_object" in raw else None
    return parse_status(raw, printer_id="sv08", now=NOW, exclusion=ex, **kw)["job"]


def test_no_exclusions_gives_todays_number_exactly():
    today = parse_status(status(with_exclude=False), printer_id="sv08", now=NOW)["job"]
    none_skipped = parse(status(skipped=0))
    assert today["remaining_s"] == round(BASE_REMAINING)
    for k in ("remaining_s", "eta_at", "eta_str", "eta_confidence", "eta_method"):
        assert none_skipped[k] == today[k]
    assert "eta_note" not in none_skipped          # nothing was skipped, so nothing to say


def test_excluding_7_of_75_shortens_the_estimate():
    j = parse(status())
    assert j["remaining_s"] == round(BASE_REMAINING * 68 / 75)
    assert j["remaining_s"] < round(BASE_REMAINING)
    # eta_at is the same instant as remaining_s
    assert j["eta_at"] == (NOW.replace() + __import__("datetime").timedelta(seconds=BASE_REMAINING * 68 / 75)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_six_of_75_also_shortens():
    assert parse(status(skipped=6))["remaining_s"] < round(BASE_REMAINING)
    assert parse(status(skipped=6))["remaining_s"] > parse(status(skipped=7))["remaining_s"]


def test_the_wording_and_counts_are_real():
    j = parse(status())
    assert j["eta_note"] == "7 of 75 objects skipped, finish time adjusted"
    assert j["objects"]["total"] == 75 and j["objects"]["skipped"] == 7
    assert len(j["objects"]["skipped_names"]) == 7 and j["objects"]["current"].endswith("_74_COPY_0")
    assert "polygon" not in str(j["objects"])


def test_a_stale_excluded_name_is_not_counted():
    raw = status()
    raw["exclude_object"]["excluded_objects"] = ["NOT_ON_THIS_PLATE"] + names(75)[:2]
    assert parse(raw)["objects"]["skipped"] == 2


def test_confidence_reflects_the_added_uncertainty():
    plain = parse(status(skipped=0))["eta_confidence"]
    skipped = parse(status())["eta_confidence"]
    assert skipped < plain
    assert parse(status(skipped=20))["eta_confidence"] < skipped      # more skipped, less sure


def test_confidence_cost_is_in_seconds_not_in_fraction():
    # one object skipped with a couple of minutes left costs nothing visible
    assert skip_confidence(0.95, 5) == 0.95
    assert skip_confidence(0.95, 3600) < 0.95
    assert skip_confidence(0.95, 10**9) == 0.65          # capped at 0.30
    assert skip_confidence(0.5, 0) == 0.5


def test_apportion_edges():
    assert apportion_skipped(1000, 0, 3) == 1000
    assert apportion_skipped(1000, 10, 0) == 1000
    assert apportion_skipped(1000, 10, 99) == 0          # cannot skip more than exist


def test_a_printer_without_exclude_object_is_untouched():
    assert summarise_exclusion({}) is None
    assert summarise_exclusion({"exclude_object": {"objects": [], "excluded_objects": []}}) is None
    j = parse_status(status(with_exclude=False), printer_id="x", now=NOW)["job"]
    assert "objects" not in j and "eta_note" not in j

    asked = []

    class Boom:
        def get(self, *a, **k):
            asked.append(a)          # recorded, not raised: the driver swallows exceptions by design
            raise RuntimeError
    d = MoonrakerDriver({"id": "x", "family": "moonraker"}, "h")
    d._objects_list = {"print_stats"}
    d._session = Boom()
    assert asyncio.run(d._exclusion()) is None
    assert asked == []


def test_a_failing_query_leaves_the_estimate_alone():
    class Bad:
        def get(self, *a, **k):
            raise RuntimeError("nope")
    d = MoonrakerDriver({"id": "x", "family": "moonraker"}, "h")
    d._objects_list = {"exclude_object"}
    d._session = Bad()
    d._state = status(with_exclude=False)
    assert asyncio.run(d._exclusion()) is None


def test_the_query_is_cached_and_read_only():
    calls = []

    class Resp:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def json(self): return {"result": {"status": {"exclude_object": excl_status()}}}

    class Sess:
        def get(self, url, **k):
            calls.append(url)
            return Resp()
    d = MoonrakerDriver({"id": "x", "family": "moonraker"}, "h")
    d._objects_list = {"exclude_object"}
    d._session = Sess()
    d._state = status(with_exclude=False)
    a = asyncio.run(d._exclusion()); b = asyncio.run(d._exclusion())
    assert a == b and a["skipped"] == 7 and len(calls) == 1
    assert calls[0].endswith("/printer/objects/query?exclude_object") and "gcode" not in calls[0]


def test_a_daemon_estimate_does_not_keep_a_note_claiming_the_hub_adjusted_it():
    job = parse(status())
    # The hub must have NO estimate of its own for the daemon's to be taken; the note belongs to the hub's
    # number, so it is carried by a job whose number the daemon then replaces.
    printer = {"state": "printing", "job": {**job, "file": "75x.gcode", "eta_at": None, "eta_str": None,
                                            "remaining_s": None, "eta_method": None}}
    analytics.overlay(printer, {"filename": "75x.gcode", "eta_method": "x", "remaining_str": "7h 42m",
                                "eta_confidence": "high"}, now=NOW.timestamp())
    assert printer["job"]["eta_method"] == "daemon"
    assert "adjusted" not in printer["job"]["eta_note"]


def test_the_label_only_drops_once_about_82_minutes_are_saved():
    """Pins the figure quoted in apportion_skipped's docstring. The app calls 0.75 and above "Reliable"."""
    assert skip_confidence(0.95, 4919) >= 0.75
    assert skip_confidence(0.95, 4920) < 0.75
    assert skip_confidence(0.95, 7 / 75 * BASE_REMAINING) == 0.88      # The user's plate still reads "Reliable"
