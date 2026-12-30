"""Skip objects on the Bambu A1, switched.

The request has never reached a real printer, so what these pin is the part that does not depend on the firmware:
the A1 declares the capability, goes through the same confirm card as the other printers, and -- the point of the
change -- that the app is told the PRINTER'S outcome (accepted / rejected / no effect) and never a success the printer
did not confirm, with the outcome written to the audit log and the print's command timeline.

A fake MQTT client plays the printer. Nothing here talks to a real printer."""
import json

import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.safety import Profiles


class Msg:
    def __init__(self, body):
        self.payload = json.dumps(body).encode()


class FakePrinter:
    """Records every publish; `script(driver, payload)` plays the printer's answer."""
    def __init__(self, script=None):
        self.published = []
        self.script = script

    def publish(self, topic, payload, qos=0):
        body = json.loads(payload)
        self.published.append(body)
        if self.script:
            self.script(self.driver, body)
        info = type("Info", (), {})()
        info.wait_for_publish = lambda t=None: None
        info.is_published = lambda: True
        return info


def accepts(d, body):
    ids = body["print"]["obj_list"]
    d._on_message(None, None, Msg({"print": {"command": "skip_objects", "result": "success", "s_obj": ids}}))


def rejects(d, body):
    d._on_message(None, None, Msg({"print": {"command": "skip_objects", "result": "fail", "reason": "not supported"}}))


def acks_but_does_nothing(d, body):
    d._on_message(None, None, Msg({"print": {"command": "skip_objects", "result": "success"}}))


class A1(BambuDriver):
    async def current_state(self):
        return "printing"


def a1(script=None, s_obj=None):
    d = A1({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "127.0.0.1",
           {"serial": "X", "access_code": "Y"})
    fake = FakePrinter(script)
    fake.driver = d
    d._client, d._connected = fake, True
    d._state = {"gcode_state": "RUNNING", **({"s_obj": s_obj} if s_obj is not None else {})}
    return d, fake


class StubLedger:
    def __init__(self):
        self.rows = []

    def live_attempt(self, printer_id):
        return "attempt-1"

    def record_command(self, attempt_id, action, args, card, state_before, result):
        self.rows.append((action, result))

    def note_intervention(self, *a, **k):
        pass


async def run_skip(d, tmp_path, token=None):
    audit = AuditLog(tmp_path / "audit.jsonl")
    ledger = StubLedger()
    ex = Executor(lambda pid: d, audit, kill_switch=lambda: False, profiles=Profiles(), ledger=ledger)
    body = {"action": "exclude_object", "args": {"names": ["25"]}, "expect_state": "printing"}
    first = await ex.execute("a1", body)
    assert first.status == 428, first.body            # the same confirm sheet as the other printers
    r = await ex.execute("a1", {**body, "confirm_token": first.body["confirm_token"]})
    return first, r, audit.read(), ledger.rows


def test_the_a1_declares_skip_objects_and_the_map_is_skippable():
    d, _ = a1()
    assert "skip_objects" in d.capabilities
    assert d.commands_for("exclude_object", {"names": ["25"]}) == ["BAMBU_SKIP_OBJECTS IDS=25"]


def test_the_64_object_limit_still_holds():
    from printerpilot_hub.slicer.object_labels import BAMBU_MAX_SKIPPABLE
    assert BAMBU_MAX_SKIPPABLE == 64
    with pytest.raises(Exception):
        bambu.skip_objects_payload([str(i) for i in range(65)])
    rows = [type("O", (), {"id": i, "name": f"o{i}", "bbox": [0, 0, 1, 1]})() for i in range(65)]
    assert bambu.objects_map(rows, {}, "A1")["skippable"] is False
    assert bambu.objects_map(rows[:64], {}, "A1")["skippable"] is True


async def test_confirm_card_then_accepted_when_the_printer_lists_it(tmp_path):
    d, fake = a1(accepts)
    first, r, audit, ledger = await run_skip(d, tmp_path)
    assert "Skip these objects" in first.body["card"]["what_happens"]
    assert r.status == 200 and r.body["result"]["outcome"] == "accepted"
    assert len(fake.published) == 1 and fake.published[0]["print"]["obj_list"] == [25]
    assert audit[-1]["decision"] == "sent" and audit[-1]["printer_outcome"] == "accepted"
    assert ledger[-1] == ("exclude_object", "sent (200) [printer: accepted]")


async def test_a_refusal_is_an_error_the_app_can_show_and_is_recorded(tmp_path):
    d, _ = a1(rejects)
    _, r, audit, ledger = await run_skip(d, tmp_path)
    assert r.status == 502 and r.body["error"] == "printer_did_not_act"
    assert "refused" in r.body["reason"] and "not supported" in r.body["reason"]
    assert audit[-1]["decision"] == "sent_rejected" and audit[-1]["printer_outcome"] == "rejected"
    assert ledger[-1] == ("exclude_object", "sent_rejected (502) [printer: rejected]")


async def test_a_printer_that_does_not_act_is_never_reported_as_success(tmp_path, monkeypatch):
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 0.3)
    for script, said in ((None, "did not answer"), (acks_but_does_nothing, "acknowledged")):
        d, _ = a1(script)
        _, r, audit, ledger = await run_skip(d, tmp_path)
        assert r.status == 502 and r.body.get("ok") is not True
        assert said in r.body["reason"] and "did not skip" in r.body["reason"]
        assert audit[-1]["decision"] == "sent_no_effect" and audit[-1]["printer_outcome"] == "no_effect"
        assert ledger[-1][1] == "sent_no_effect (502) [printer: no_effect]"


async def test_an_object_the_printer_already_lists_is_not_called_a_success(tmp_path):
    d, fake = a1(accepts, s_obj=[25])
    _, r, audit, _ = await run_skip(d, tmp_path)
    assert r.status == 502 and "already" in r.body["reason"]
    assert audit[-1]["printer_outcome"] == "no_effect"


def test_the_flag_that_switches_it_on_is_the_only_gate():
    d, _ = a1()
    assert bambu.SKIP_ENABLED is True and "skip_objects" in d.capabilities
