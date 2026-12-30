"""DOES A RESOLVED NOTE'S AGEING TEXT REACH THE LOCK SCREEN? No, and this pins why.

The hub serves a resolved note with its age in the sentence ("No longer reported, 20 min ago"),
which changes every minute for the first hour. The worry was an extra Live Activity push per minute
per note, against the deliberate ceiling of 12 an hour (`print_notices.PROGRESS_REFRESH_MIN_GAP_S`),
because Apple throttles priority-5 updates.

It does not, and the reason is structural rather than lucky: a Live Activity push is built from the
printer's job (`print_notices._snapshot`) and triggered by a change in whole percent or layer
(`_progress_key`) or by a state transition. Alerts are in neither. The text reaches only the two
channels that diff the whole printer dict -- the relay's `_ev_loop` and the SSE route -- which are
WebSocket frames to a subscribed phone, not APNs and not subject to Apple's budget.

MUTATION that makes this fail: let `_progress_key` also depend on the printer's alerts.
"""
from __future__ import annotations

import json

from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.state import HubState

from tests.test_print_notices import FakeSender, printer

JOB = {"file": "bracket.gcode", "started_at": "2026-10-11T19:00:00Z"}
NOTE = {"id": "hms-0700_2000_0002_0001", "at": "2026-10-11T21:00:00Z", "level": "error",
        "text": "The filament in AMS lite slot 3 is jammed."}
T = 1_760_000_000.0


async def test_a_resolved_notes_ageing_text_causes_no_live_activity_push(tmp_path):
    state = HubState(path=tmp_path / "hub_state.json")
    state.register_activity("sv08", "ACTIVITY")
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    fleet = printer()

    async def provider():
        return [fleet]

    notices = PrintNotices(state, sender, printers=provider)

    # The fault is raised and shown, then stops being reported and the resolved form is shown too.
    state.merge_alerts("sv08", [NOTE], printer_state="printing", job=JOB, now=T)
    state.mark_alerts_surfaced("sv08", [NOTE["id"]], now=T)
    state.merge_alerts("sv08", [], printer_state="printing", job=JOB, now=T + 60)
    state.mark_alerts_surfaced("sv08", [NOTE["id"]], now=T + 60)

    payloads = set()
    for minute in range(2, 62):                       # an hour of the printer printing, percent and layer fixed
        now = T + 60 * minute
        p = printer()                                  # progress 0.63, layer 412 every time
        p["alerts"] = state.merge_alerts("sv08", [], printer_state="printing", job=JOB, now=now)
        state.mark_alerts_surfaced("sv08", [a["id"] for a in p["alerts"]], now=now)
        payloads.add(json.dumps(p, sort_keys=True))
        await notices.announce_conditions(p, now=now)

    assert sender.activities == [], f"{len(sender.activities)} Live Activity pushes from alert text alone"
    assert sender.alerts == []
    # The premise: the snapshot the relay and SSE diff really did change, repeatedly. Without this the
    # assertion above would pass for the boring reason that the note had simply gone.
    assert len(payloads) > 1, "the note never changed, so this test measured nothing"
