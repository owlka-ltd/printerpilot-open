"""Plain words instead of engineer words (PrinterPilot review, C17 C18 C19 C40 C11)."""
import pytest

from printerpilot_hub.drivers import moonraker as mk
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.slicer import runner


def test_a_klipper_print_error_reads_as_a_sentence_and_keeps_the_raw_text_aside():
    """MUTATION: put `ps["message"]` back as the alert text -- red."""
    raw = "Move out of range: 0.000 250.000 0.000 [0.000]"
    out = mk.parse_status({"print_stats": {"state": "error", "message": raw}}, printer_id="sv08-max")
    [a] = [a for a in out["alerts"] if a["id"] == "print-error"]
    assert raw not in a["text"] and a["text"].startswith("The print stopped with an error:")
    assert a["detail"] == raw


def test_a_refusal_never_shows_the_http_number():
    """MUTATION: return f"printer refused: HTTP {status} {text}" from `_refusal_words` -- red."""
    s = mk._refusal_words(400, '{"error": {"message": "Must home axis first"}}')
    assert "400" not in s and "HTTP" not in s and "Must home" not in s


def test_the_incompatible_preset_names_what_to_do():
    """MUTATION: restore the old one-line message -- red."""
    kind, msg, _ = runner.classify_failure(1, "", "Process 'X' process not compatible with printer 'Y'", "")
    assert kind == "incompatible_preset" and "prepare it again" in msg and "'Y'" in msg


async def test_a_held_printer_says_so_in_words(isolated_dirs, monkeypatch):
    """MUTATION: restore "(printer_hold file)" in the message -- red."""
    d = mk.MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "fake.local")
    d._session = object()
    monkeypatch.setattr(d, "held", lambda: True)
    with pytest.raises(DriverError) as e:
        await d._post("/printer/gcode/script", {"script": "M117 hi"})
    assert "printer_hold" not in e.value.reason and e.value.reason.startswith("This printer is on hold")
    assert e.value.fix


async def test_a_driver_bug_does_not_put_an_exception_name_on_screen(isolated_dirs):
    """MUTATION: restore f"Status failed: {type(e2).__name__}" as the alert text -- red."""
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.credentials import MemoryStore

    class Boom:
        async def status(self):
            raise KeyError("x")

    mgr = Manager(MemoryStore())
    entry = {"id": "u1", "name": "U1", "family": "moonraker", "host": "h", "brand": "Snapmaker", "model": "U1",
             "shape": "corexy_enclosed", "colour": "#fff"}
    mgr.entries["u1"], mgr.drivers["u1"] = entry, Boom()
    mgr.connected.add("u1")
    p = await mgr._printer_raw("u1", entry)
    [a] = p["alerts"]
    assert "KeyError" not in a["text"] and a["id"] == "driver-error"


def test_a_resume_refused_for_no_filament_says_so():
    """Maker test: Resume in a run-out pause with the sensor still empty read "The printer would not do that right now".
    MUTATION: drop the "no filament" needles from `_refusal_words` -- red."""
    for raw in ('{"error": {"code": 400, "message": "refused: no filament"}}',
                '{"error": {"message": "!! Filament not detected: load filament before resuming"}}'):
        s = mk._refusal_words(400, raw)
        assert s.startswith("The printer still reads no filament"), s
        assert "400" not in s
