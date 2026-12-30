"""The printer shut-down email is plain English.

It used to say "Klipper stopped it (Exception in Hotend_fan)". Now the main text names the cause in words a customer
reads, carries a "What it means:" line, and keeps the raw reason ONLY under "Technical detail (for support):" at the
very bottom. The checker is the private tooling's own `unfit_for_email`, loaded by path; skipped where that is absent.

Every test names the MUTATION that turns it red.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from printerpilot_hub import shutdown_incident as si

_PA = Path.home() / "code" / "owner-claude-private tooling" / "shared" / "lib" / "plain_alerts.py"
needs_checker = pytest.mark.skipif(not _PA.is_file(), reason="private tooling plain_alerts.py not on this machine")


def _checker():
    spec = importlib.util.spec_from_file_location("plain_alerts_for_test", _PA)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.unfit_for_email


FAN = "Exception in Hotend_fan"
CASES = [
    (FAN, "the hotend fan stopped, so the printer shut itself down to protect the hotend"),
    ("Exception in Part_fan", "the part-cooling fan stopped"),
    ("Exception in Controller_fan", "the controller-board fan stopped"),
    ("Exception in Aux_fan", "a cooling fan stopped, so the printer shut itself down for safety"),
    ("Heater extruder not heating at expected rate", "a heater was not warming up the way it should"),
    ("Heater bed verify_heater: something", "a heater was not warming up the way it should"),
    ("ADC out of range", "a temperature sensor gave a reading it could not trust"),
    ("Lost communication with MCU 'mcu'", "it lost contact with its controller board"),
    ("MCU 'mcu' shutdown: Move queue overflow", "its controller ran out of room for queued moves"),
    ("MCU 'mcu' shutdown: Timer too close", "its controller could not keep up with the moves it was sent"),
    ("MCU 'mcu' shutdown: Something new", "it stopped itself for a reason PrinterPilot has no plain words for yet"),
]


@pytest.mark.parametrize("raw,words", CASES)
def test_each_reason_is_said_in_plain_english(raw, words):
    """MUTATION: delete that reason's mapping (or the fan branch) and plain_cause falls to the unknown sentence."""
    assert words in si.plain_cause(raw)


def test_a_fan_exception_never_leaks_the_config_name():
    """MUTATION: drop `_fan_cause` and the unknown fallback hides the fan; restore the old f-string and the name returns."""
    said = si.plain_cause(FAN)
    assert "Hotend_fan" not in said and "Klipper" not in said and "Exception" not in said


def _email(raw=FAN):
    title, body = si.compose({"name": "SV08 Max", "family": "moonraker"}, bed=60.0, layer=43, klipper_text=raw)
    return title, si.email_body(body, technical=si.klipper_reason(raw))


def test_the_raw_message_sits_only_at_the_very_bottom_under_the_label():
    """MUTATION: put the raw reason in `compose` again, or drop the label, and the text above it names Hotend_fan."""
    _, text = _email()
    above, label, below = text.partition(si.TECHNICAL_LABEL)
    assert label and below.strip() == "Exception in Hotend_fan"
    assert text.rstrip().endswith("Exception in Hotend_fan")
    assert "Hotend_fan" not in above and "Klipper" not in above and "Exception" not in above


def test_no_technical_label_when_there_is_no_raw_reason():
    assert si.TECHNICAL_LABEL not in si.email_body("The printer stopped itself.", technical="")


def test_the_email_has_a_what_it_means_line_above_the_label():
    """MUTATION: drop the line from `email_body`."""
    _, text = _email()
    assert "\nWhat it means: " in si.plain_part(text)


@needs_checker
@pytest.mark.parametrize("raw,_w", CASES)
def test_title_and_plain_part_pass_the_email_checker(raw, _w):
    """MUTATION: any engineering word, path or code name above the label, or a missing 'What it means:' line."""
    title, text = _email(raw)
    assert _checker()(title, si.plain_part(text)) == []


@needs_checker
def test_the_checker_would_have_refused_the_old_wording():
    """Proves the check above can fail: the old sentence is refused (no 'What it means' line)."""
    old = "The printer stopped itself at layer 43: Klipper stopped it (Exception in Hotend_fan). Its heaters are off."
    assert _checker()("SV08 Max shut down mid-print", old)


@needs_checker
def test_the_followup_emails_are_plain_too():
    """MUTATION: put `why` back into the follow-up body in `_alert`/`_give_up`."""
    why = "HTTP 503: Klipper not ready (OSError)"
    body = si.email_body("PrinterPilot tried to restart it and could not. Open PrinterPilot to restart it and reheat the bed.",
                         technical=why, means=si.MEANS_FOLLOWUP)
    assert _checker()("SV08 Max could not be restarted automatically", si.plain_part(body)) == []
    assert body.rstrip().endswith(why)


async def test_send_owner_email_sends_the_plain_body_with_the_label_last(tmp_path, monkeypatch):
    script = tmp_path / "notify.py"
    script.write_text("")
    monkeypatch.setenv("PRINTERPILOT_OWNER_NOTIFY", str(script))
    seen = {}

    async def run(argv, env):
        seen["argv"] = argv
        return "sent"
    _, body = si.compose({"name": "SV08 Max", "family": "moonraker"}, bed=60.0, layer=43, klipper_text=FAN)
    await si.send_owner_email("t", body, technical=si.klipper_reason(FAN), run=run)
    sent = seen["argv"][3]
    assert "What it means:" in sent and sent.rstrip().endswith("Exception in Hotend_fan")
    assert "Hotend_fan" not in si.plain_part(sent)


def test_recovery_logic_still_reads_the_raw_text():
    """The auto-recovery gate matches on Klipper's own words, untouched by the translation."""
    assert si.auto_block_for_reason("Heater extruder not heating at expected rate")
    assert si.auto_block_for_reason(FAN) is None


# ----: say what happened AND what to do; never "the printer reported an internal error" for a fan ------------
@pytest.mark.parametrize("raw", ["Exception in Hotend_fan", "MCU 'extra_mcu' shutdown: Exception in Hotend_fan",
                                 "Hotend fan stopped", "heater_fan hotend_fan stalled"])
def test_a_hotend_fan_shutdown_names_the_fan_and_says_what_to_do(raw):
    """MUTATION: drop `_FAN_NAMED` and the two un-prefixed wordings fall to the unknown sentence; drop `next_step` from
    `klippy_fault_text` and the instruction goes."""
    said = si.klippy_fault_text(raw)
    assert said.startswith("Shut down: the hotend fan stopped, so the printer shut itself down to protect the hotend.")
    assert "Check the hotend fan spins freely" in said and "restart the printer" in said
    assert "internal error" not in said and "Hotend_fan" not in said


def test_no_instruction_is_invented_for_a_cause_without_one():
    assert si.next_step("MCU 'mcu' shutdown: Move queue overflow") == ""
    assert si.klippy_fault_text("MCU 'mcu' shutdown: ?60") == "Shut down: it stopped itself without saying why."
