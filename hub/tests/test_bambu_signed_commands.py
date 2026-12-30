"""A BAMBU THAT ONLY TAKES SIGNED COMMANDS.

A Bambu H3C refused a speed change from the hub with HMS 0500_0500_0001_0007 "MQTT Command verification failed", and
the app still said "Sent". The same command works on a Bambu A1. Two fixes, both held here:

  * the printer's own `fun` flag says whether it demands signed commands; while it does, the control rows are not
    offered at all (and come back by themselves once Developer Mode clears the flag);
  * if a command is refused anyway, the refusal reaches the app as an error with the printer's reason.

The `fun` values are the H3C's own, read off `first_contact/h3c-0226-*.json` on the user's hub.
"""
from __future__ import annotations

import json

import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.safety import Profiles

H3C_FUN_IDLE = "14021FD1BB0F9CB7"       # the H3C at first contact
H3C_FUN_PRINTING = "10021FD1BB0F9CB7"   # the H3C mid-print
DEV_MODE_FUN = "3EC18FFF9CFF"           # ha-bambulab's capture with Developer Mode on
NO_DEV_MODE_FUN = "3EC1AFFF9CFF"        # ... and the same printer with it off


class Msg:
    def __init__(self, body):
        self.payload = json.dumps(body).encode()


class FakePrinter:
    def __init__(self, script=None, published_ok=True):
        self.published = []
        self.script = script
        self.published_ok = published_ok

    def publish(self, topic, payload, qos=0):
        body = json.loads(payload)
        self.published.append(body)
        if self.script:
            self.script(self.driver, body)
        info = type("Info", (), {})()
        info.wait_for_publish = lambda t=None: None
        info.is_published = lambda: self.published_ok
        return info


class Printing(BambuDriver):
    async def current_state(self):
        return "printing"


def printer(script=None, fun=None, model="H3C", published_ok=True):
    d = Printing({"id": "p", "family": "bambu", "brand": "Bambu Lab", "model": model}, "127.0.0.1",
                 {"serial": "X", "access_code": "Y"})
    fake = FakePrinter(script, published_ok)
    fake.driver = d
    d._client, d._connected = fake, True
    d._state = {"gcode_state": "RUNNING", **({"fun": fun} if fun is not None else {})}
    return d, fake


def verify_failed_reply(d, body):
    """The shape a Bambu answers an unsigned command with."""
    cmd = body["print"]["command"]
    d._on_message(None, None, Msg({"print": {"command": cmd, "result": "failed", "err_code": 84033543,
                                             "reason": "mqtt message verify failed",
                                             "sequence_id": body["print"]["sequence_id"]}}))


def verify_failed_hms_only(d, body):
    """What the user actually saw: the HMS, with no reply naming the command."""
    d._on_message(None, None, Msg({"print": {"command": "push_status",
                                             "hms": [{"attr": 0x05000500, "code": 0x00010007}]}}))


def plain_failure(d, body):
    d._on_message(None, None, Msg({"print": {"command": body["print"]["command"], "result": "fail",
                                             "reason": "busy"}}))


def success(d, body):
    d._on_message(None, None, Msg({"print": {"command": body["print"]["command"], "result": "success",
                                             "sequence_id": body["print"]["sequence_id"]}}))


def light_success(d, body):
    d._on_message(None, None, Msg({"system": {"command": "ledctrl", "result": "success"}}))


# ---------------------------------------------------------------- reading the flag
@pytest.mark.parametrize("fun,expected", [
    (H3C_FUN_IDLE, True), (H3C_FUN_PRINTING, True), (NO_DEV_MODE_FUN, True),
    (DEV_MODE_FUN, False), (None, False), ("", False), ("not hex", False), (12, False)])
def test_signature_required_reads_the_printers_own_flag(fun, expected):
    assert bambu.signature_required(fun) is expected


def test_the_h3c_offers_no_controls_it_would_refuse_but_still_status_files_and_camera():
    d, _ = printer(fun=H3C_FUN_PRINTING)
    caps = set(d.capabilities)
    assert not caps & bambu.SIGNED_CONTROL_CAPS, caps & bambu.SIGNED_CONTROL_CAPS
    assert {"status", "files"} <= caps
    alerts = d._model_notes()
    signed = [a for a in alerts if a["id"] == "bambu-signed-commands-only"]
    assert signed and "Developer Mode" in signed[0]["text"] and "Handy" in signed[0]["text"]


def test_the_a1_reports_no_fun_and_keeps_every_control():
    """A Bambu A1 sends no `fun` (its flag3 has bit 0x10 set, which is why flag3 is NOT read) and accepts commands."""
    d, _ = printer(fun=None, model="A1")
    d._state["flag3"] = 221855
    caps = set(d.capabilities)
    assert {"pause", "resume", "stop", "speed", "fans", "temps", "light"} <= caps
    assert not [a for a in d._model_notes() if a["id"] == "bambu-signed-commands-only"]


def test_developer_mode_brings_the_controls_back_without_a_restart():
    d, _ = printer(fun=H3C_FUN_PRINTING)
    assert "speed" not in d.capabilities
    d._on_message(None, None, Msg({"print": {"command": "push_status", "fun": DEV_MODE_FUN}}))
    assert "speed" in d.capabilities


async def test_a_refused_speed_change_is_not_sent_when_the_capability_is_withheld():
    d, fake = printer(fun=H3C_FUN_PRINTING)
    with pytest.raises(bambu.Unsupported):
        await d.send("speed", {"pct": 124})
    assert fake.published == []


# ---------------------------------------------------------------- hearing the printer's answer
async def test_a_verify_failure_reply_is_a_rejection_with_the_developer_mode_fix(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)
    d, _ = printer(verify_failed_reply)
    r = await d.send("speed", {"pct": 124})
    assert r["ok"] is False and r["outcome"] == "rejected"
    assert "not signed" in r["reason"] and "Developer Mode" in r["fix"]


async def test_the_verify_hms_alone_is_also_a_rejection(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)
    d, _ = printer(verify_failed_hms_only)
    d._on_message(None, None, Msg({"print": {"command": "push_status", "hms": []}}))   # seen absent first
    r = await d.send("pause", {})
    assert r["outcome"] == "rejected" and "Developer Mode" in r["fix"]


async def test_an_hms_still_showing_from_an_earlier_refusal_never_reads_as_sent_nor_as_a_refusal(monkeypatch):
    """The H3C names no command when it refuses; the HMS stays up until cleared, so a retry must not read as Sent. But
    that old HMS does not prove THIS command was refused either (a Stop may have worked), so it is "no
    confirmation, check the printer's screen", not "Nothing was changed"."""
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.2)
    d, _ = printer()
    d._state["hms"] = [{"attr": 0x05000500, "code": 0x00010007}]
    r = await d.send("pause", {})
    assert r["ok"] is False and r["outcome"] == "unconfirmed" and "refusal" not in r
    assert "No confirmation" in r["reason"] and "screen" in r["fix"] and "Nothing was changed" not in r["reason"]


async def test_but_a_success_reply_beats_a_stale_hms(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 30)
    d, _ = printer(success)
    d._state["hms"] = [{"attr": 0x05000500, "code": 0x00010007}]
    assert (await d.send("pause", {}))["ok"] is True


async def test_a_reply_to_someone_elses_command_is_ignored(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.2)

    def stale_failure(d, body):
        d._on_message(None, None, Msg({"print": {"command": "pause", "result": "failed",
                                                 "reason": "old", "sequence_id": "12345"}}))
    d, _ = printer(stale_failure)
    assert await d.send("pause", {}) == {"ok": True}


async def test_a_system_echo_without_a_result_is_not_taken_as_an_answer(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.2)

    def echo(d, body):
        d._on_message(None, None, Msg({"system": {"command": "ledctrl", "led_mode": "on"}}))
    d, _ = printer(echo)
    assert ("system", "ledctrl") not in d._replies
    assert await d.send("light", {"on": True}) == {"ok": True}


def test_skip_and_start_are_withheld_too():
    d, _ = printer(fun=H3C_FUN_PRINTING)
    for action in ("exclude_object", "start", "gcode", "fan", "temp", "light"):
        with pytest.raises(bambu.Unsupported):
            d._require_capability(action)


async def test_another_failure_carries_the_printers_reason_and_no_developer_mode_advice(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)
    d, _ = printer(plain_failure)
    r = await d.send("pause", {})
    assert r["outcome"] == "rejected" and "busy" in r["reason"] and "fix" not in r


async def test_a_success_reply_ends_the_wait_and_is_ok(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 30)
    d, _ = printer(success)
    r = await d.send("speed", {"pct": 124})
    assert r["ok"] is True and r["printer_reply"]["result"] == "success"


async def test_a_light_reply_on_the_system_topic_is_heard(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 30)
    d, _ = printer(light_success)
    r = await d.send("light", {"on": True})
    assert r["ok"] is True


async def test_silence_is_still_sent_as_before(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.2)
    d, _ = printer()
    assert await d.send("pause", {}) == {"ok": True}


async def test_a_publish_that_never_left_is_no_effect_not_ok():
    d, _ = printer(published_ok=False)
    r = await d.send("pause", {})
    assert r["ok"] is False and r["outcome"] == "no_effect"


async def test_the_app_gets_an_error_not_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)
    d, _ = printer(verify_failed_reply, model="A1")
    audit = AuditLog(tmp_path / "audit.jsonl")
    ex = Executor(lambda pid: d, audit, kill_switch=lambda: False, profiles=Profiles())
    body = {"action": "speed", "args": {"pct": 124}, "expect_state": "printing"}
    r = await ex.execute("p", body)
    if r.status == 428:
        r = await ex.execute("p", {**body, "confirm_token": r.body["confirm_token"]})
    assert r.status == 502 and r.body["error"] == "printer_did_not_act", r.body
    assert "Developer Mode" in r.body["fix"]
    assert audit.read()[-1]["decision"] == "sent_rejected"


async def test_standing_facts_about_the_printer_are_notes_never_alerts(monkeypatch):
    """Reached his phone as "Needs attention" at every print start, because as ALERTS each new print bound a fresh copy to itself.
    They are page notes: in `notes`, never in `alerts`. MUTANT: append `_model_notes()` to `p["alerts"]` again."""
    d, _ = printer(fun=H3C_FUN_PRINTING)
    d._last_msg = __import__("time").monotonic()
    monkeypatch.setattr(bambu.HMS, "needs_refresh", lambda prefix: False)
    monkeypatch.setattr(d, "_catalogue_entry", lambda: {"awaiting_first_connection": True})
    st = await d.status()
    ids = {a["id"] for a in st["alerts"]}
    assert not ids & {"bambu-signed-commands-only", "awaiting-first-connection"}, ids
    assert {n["id"] for n in st["notes"]} == {"bambu-signed-commands-only", "awaiting-first-connection"}
