"""A Bambu cancel is a CANCEL, everywhere -- and the lock-screen tile hears about it.

Found live: the user cancelled the A1 at 18:36:37Z. The printer reported what a Bambu always reports for a cancel --
`gcode_state` FAILED with `print_error` 0x0300400C, "The task was canceled." -- and the hub called it an ERROR: the
recording ended `error` (History: "Failed"), the ledger wrote `failed`, an error-level alert was raised and a "The printer
reported a problem" push went to his phones. Separately, every Live Activity push since 17:27Z had been refused
`BadDeviceToken`, because the phone was a sandbox (Debug) install and the hub only ever sent tile pushes to production --
so the tile could only change while the app was open.

These tests drive the REAL driver parser into the REAL recorder and ledger, so the chain is pinned end to end:
the MQTT shape the A1 sent -> printer state -> Printers/Jobs (not printing) -> recording outcome -> ledger end state
-> the push event -> the tile's push host.

Threat model: ordinary misclassification and a wrong APNs host. Nothing here defends against a lying printer.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone

import pytest

from printerpilot_hub.drivers import bambu
from printerpilot_hub.howwasit import AskStore
from printerpilot_hub.recorder import Recorder

from test_drivers_parsing import full
from test_howwasit_on_print_end import FakePush
from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)
from test_push import FakeTransport, sender

NOW = datetime(2026, 10, 20, 18, 36, 40, tzinfo=timezone.utc)
TASK_CANCELED = 0x0300400C      # "The task was canceled."
JOB_CANCELLED = 0x0500400E      # "Job was cancelled."


def a1_report(fixture, gcode_state: str, print_error: int, layer: int = 44) -> dict:
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st.update(gcode_state=gcode_state, print_error=print_error, layer_num=layer, total_layer_num=352,
              subtask_name="Owl on the shelf lanterns and stand", mc_percent=12 if gcode_state == "RUNNING" else 0)
    return st


def parsed(fixture, gcode_state, print_error, layer=44) -> dict:
    return full(bambu.parse_status(a1_report(fixture, gcode_state, print_error, layer), printer_id="bambu-a1",
                                   now=NOW), "bambu-a1", "bambu", "bedslinger")


# ------------------------------------------------------------------------------------------- the driver's verdict
@pytest.mark.parametrize("code", [TASK_CANCELED, JOB_CANCELLED])
def test_failed_with_a_cancel_code_is_cancelled_not_error(fixture, code):
    """MUTATION: drop the `CANCEL_ERROR_CODES` check in `parse_status` and this reads `error` again -- the exact
    state the A1 reported."""
    p = parsed(fixture, "FAILED", code)
    assert p["state"] == "cancelled"
    assert not any(a["id"].startswith("print-error-") for a in p["alerts"]), \
        "a cancel is how the job ended, not a fault: no error alert, so no 'problem' push and no Needs you row"


def test_a_cancel_notice_beside_a_running_print_raises_nothing(fixture):
    """The A1 sent the code ~2 s BEFORE `gcode_state` left RUNNING, and the hub raised an error alert mid-print."""
    p = parsed(fixture, "RUNNING", TASK_CANCELED)
    assert p["state"] == "printing" and not any(a["id"].startswith("print-error-") for a in p["alerts"])


def test_a_real_fault_with_failed_is_still_an_error(fixture):
    """The fix must not turn every FAILED into a cancel. 0x0300400D is NOT a cancel code."""
    p = parsed(fixture, "FAILED", 0x0300400D)
    assert p["state"] == "error"
    assert any(a["id"] == "print-error-0300400D" and a["level"] == "error" for a in p["alerts"])


# ----------------------------------------------------------------------- the whole chain, driver -> recorder -> ledger
@pytest.fixture
def chain(isolated_dirs, lg, tmp_path):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    asks = AskStore(tmp_path / "howwasit.sqlite")
    sim = Sim()
    sim.p.update(id="bambu-a1", family="bambu", brand="Bambu Lab", model="A1",
                 cameras=[{"id": "bambu-a1-cam", "name": "Chamber camera"}])

    async def snap(cid):
        return b""
    push = FakePush()
    fired: list[str] = []
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, asks=asks, push=push)
    real_fire = rec._fire

    def spy(p, event):
        fired.append(event)
        return real_fire(p, event)
    rec._fire = spy
    yield sim, rec, store, push, fired
    asks.close()
    store.close()


def feed(sim, p: dict) -> None:
    for k in ("state", "job", "alerts", "online"):
        sim.p[k] = p.get(k)


async def test_a_bambu_cancel_ends_the_print_everywhere(fixture, chain, lg):
    """MUTATION: revert the driver change and the recording ends `error`, the ledger `error`/`failed`, and the
    event fired is `print_error` -- four assertions below fail, which is what the user saw."""
    sim, rec, store, push, fired = chain

    feed(sim, parsed(fixture, "RUNNING", 0, layer=43))
    await rec.tick()
    sim.t += 60
    feed(sim, parsed(fixture, "RUNNING", TASK_CANCELED, layer=44))     # the code arrives first
    await rec.tick()
    sim.t += 3
    final = parsed(fixture, "FAILED", TASK_CANCELED, layer=44)          # then the state
    feed(sim, final)
    await rec.tick()

    # Printers card / Jobs "Printing now" / Live Activity all key on the printer's state: not printing, not error.
    assert final["state"] == "cancelled"

    # History: the recording's outcome is what the Jobs row and Print details show ("Stopped", not "Failed").
    rows = store._db.execute("SELECT outcome, ended_at FROM jobs WHERE printer_id='bambu-a1'").fetchall()
    assert [r[0] for r in rows] == ["cancelled"] and rows[0][1] is not None

    # Ledger: the attempt is closed, its end state is the printer's own `cancelled`, and it is NOT a failure.
    [a] = lg.attempts()
    assert a["end_state"] == "cancelled" and a["outcome"] != "failed" and a["ended_at"]

    # The end is announced as a cancel (which also ends the Live Activity tile), never as an error.
    assert fired == ["print_cancelled"]
    assert [p["event"] for p in push.sent] == ["print_cancelled"]


# --------------------------------------------------------------------------------------------- the lock-screen tile
class ActState:
    """`HubState`'s activity half, by the methods the sender uses."""

    def __init__(self):
        self.envs: dict[str, str] = {}

    def devices(self):
        return []

    def push_allowed(self, event):
        return True

    def drop_activity(self, token):
        return False

    def activity_environment(self, token):
        return self.envs.get(token)

    def set_activity_environment(self, token, env):
        self.envs[token] = env
        return True


async def test_a_sandbox_activity_token_is_found_and_remembered():
    """MUTATION: delete the retry in `send_live_activity` and the first push fails `BadDeviceToken` and stays failed
    -- every tile push after 17:27Z, including the cancel."""
    st = ActState()
    s, t = sender(st, transport=FakeTransport((400, '{"reason":"BadDeviceToken"}'), (200, ""), (200, "")))
    out = await s.send_live_activity(activity_token="SANDBOXACTIVITY01", content_state={"x": 1}, ending=True)
    assert out.ok
    assert "api.push.apple.com" in t.calls[0]["url"] and "api.sandbox.push.apple.com" in t.calls[1]["url"]
    assert st.envs == {"SANDBOXACTIVITY01": "sandbox"}
    # Learned: the next push goes straight to the right host, with no probe.
    await s.send_live_activity(activity_token="SANDBOXACTIVITY01", content_state={"x": 2})
    assert len(t.calls) == 3 and "api.sandbox.push.apple.com" in t.calls[2]["url"]


async def test_a_known_environment_is_never_probed_and_other_failures_are_not_retried():
    """MUTATION: retry on any failure. A 410 (activity over) or a known-host failure must cost exactly one request."""
    st = ActState()
    st.envs["PRODACTIVITY0001"] = "production"
    s, t = sender(st, transport=FakeTransport((400, '{"reason":"BadDeviceToken"}')))
    out = await s.send_live_activity(activity_token="PRODACTIVITY0001", content_state={})
    assert not out.ok and len(t.calls) == 1

    st2 = ActState()
    s2, t2 = sender(st2, transport=FakeTransport((410, "")))
    out2 = await s2.send_live_activity(activity_token="GONEACTIVITY0001", content_state={})
    assert out2.status == 410 and len(t2.calls) == 1 and st2.envs == {}


def test_the_real_hub_state_remembers_an_activity_environment(tmp_path):
    """MUTATION: make `set_activity_environment` not save. The probe would then run on every push, for ever."""
    from printerpilot_hub.state import HubState
    st = HubState(tmp_path / "hub_state.json")
    st.register_activity(st.FLEET_ACTIVITY_ID, "FLEETTOKEN000001")
    assert st.activity_environment("FLEETTOKEN000001") is None
    assert st.set_activity_environment("FLEETTOKEN000001", "sandbox") is True
    assert HubState(tmp_path / "hub_state.json").activity_environment("FLEETTOKEN000001") == "sandbox"
    assert st.set_activity_environment("FLEETTOKEN000001", "bogus") is False
    assert st.set_activity_environment("NOSUCHTOKEN00001", "sandbox") is False
    assert json.loads((tmp_path / "hub_state.json").read_text())["activities"][0]["apns_environment"] == "sandbox"
