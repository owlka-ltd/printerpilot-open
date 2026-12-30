"""THE A1 REFUSED A SKIP AND THE HUB CALLED IT "NO EFFECT", THEN THE PHONE SAID "PRINT FAILED".

a Bambu A1 (firmware 01.08.01.00) was printing Xmas_Slippers_94pc_x12_A1_14h18m at layer 122 of 443. He skipped "xmas
Slippers 3, front right" (label id 10). The printer answered nothing to the skip and raised HMS 0500_0500_0001_0007
"MQTT Command verification failed" -- Bambu's Authorization Control refusing an unsigned command. Its status carries NO
`fun` field, so `signature_required` had no way to know.

These pin the fix AS REWORKED AFTER REVIEW (decision):
  * a refusal is learned only when it is provably OUR command's (our sequence id + the refusal code, or the HMS
    appearing in our reply window after the hub saw it absent) -- never another client's reply, a "verif" word alone,
    or an HMS already showing at the first message;
  * what is learned withholds skip, speed, fans, temps, light, console and start, and NEVER stop, pause or resume;
  * it expires (12 h), can be forgotten on request (POST /v1/printers/{id}/controls/retry), records the firmware when
    it arrives late, and survives a corrupt memory file without losing it silently;
  * the HMS is a quiet info alert and never "Print failed".

A fake MQTT client plays the printer; nothing here talks to a real one.
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.print_notices import event_for_alert
from printerpilot_hub.safety import Profiles
from printerpilot_hub.state import HubState

# The HMS entry exactly as a Bambu sends it: two integers. 0x05000500 / 0x00010007.
VERIFY_HMS = {"attr": 83887360, "code": 65543}
DEV_MODE_FUN = "3EC18FFF9CFF"           # ha-bambulab's capture with Developer Mode on (bit 0x20000000 clear)
A1_FLAG3 = 221855                       # a Bambu A1, tests/fixtures/bambu_a1.json
SAFETY = {"stop", "pause", "resume"}


class Msg:
    def __init__(self, body):
        self.payload = json.dumps(body).encode()


class FakePrinter:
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


class A1(BambuDriver):
    async def current_state(self):
        return "printing"


def status(d, **fields):
    d._on_message(None, None, Msg({"print": {"command": "push_status", **fields}}))


def a1(script=None, firmware="01.08.01.00", hms=()):
    """A Bambu A1 as it was at 13:08: printing, no `fun`, flag3 as recorded. Its FIRST status message has arrived
    (`hms` is what that message listed), which is what seeds the hub's view of the verify HMS."""
    d = A1({"id": "bambu-a1", "name": "Bambu A1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"},
           "127.0.0.1", {"serial": "X", "access_code": "Y"})
    fake = FakePrinter(script)
    fake.driver = d
    d._client, d._connected = fake, True
    d._firmware = firmware
    d._state = {"gcode_state": "RUNNING", "flag3": A1_FLAG3, "layer_num": 122, "total_layer_num": 443,
                "subtask_name": "Xmas_Slippers_94pc_x12_A1_14h18m"}
    status(d, hms=list(hms))
    return d, fake


def silent_then_hms(d, body):
    """What the A1 did at 13:08:59: no reply to skip_objects, just the verify HMS in its next status delta."""
    status(d, hms=[VERIFY_HMS])


def verify_reply_ours(d, body):
    cmd = body["print"]["command"]
    d._on_message(None, None, Msg({"print": {"command": cmd, "result": "failed", "err_code": 84033543,
                                             "reason": "mqtt message verify failed",
                                             "sequence_id": body["print"]["sequence_id"]}}))


def learned_file():
    from printerpilot_hub import paths
    p = paths.data_dir() / bambu.SIGNED_LEARNED_FILE
    return json.loads(p.read_text()) if p.exists() else {}


def learned(d):
    return d._learned_signed is not None


async def skip_via_executor(d, tmp_path, names=("10",)):
    audit = AuditLog(tmp_path / "audit.jsonl")
    ex = Executor(lambda pid: d, audit, kill_switch=lambda: False, profiles=Profiles())
    body = {"action": "exclude_object", "args": {"names": list(names)}, "expect_state": "printing"}
    first = await ex.execute("bambu-a1", body)
    assert first.status == 428, first.body
    r = await ex.execute("bambu-a1", {**body, "confirm_token": first.body["confirm_token"]})
    return r, audit.read()


# ---------------------------------------------------------------- the 13:09 skip, end to end
async def test_the_a1_skip_refusal_is_a_refusal_with_the_developer_mode_fix_not_no_effect(tmp_path, monkeypatch):
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 2.0)
    d, fake = a1(silent_then_hms)
    assert "skip_objects" in d.capabilities          # as it was: no `fun`, so nothing said otherwise
    r, audit = await skip_via_executor(d, tmp_path)
    sent = fake.published[-1]["print"]
    assert sent["command"] == "skip_objects" and sent["obj_list"] == [10]     # label id 10, the front-right slipper
    assert sent["sequence_id"].startswith("pp")      # our own sequence id, not Studio's "0"
    assert r.status == 502 and r.body["error"] == "printer_did_not_act"
    assert r.body["refusal"] == bambu.REFUSAL_SIGNED_ONLY
    assert "refused" in r.body["reason"] and "not signed" in r.body["reason"]
    assert "did not skip" not in r.body["reason"]
    assert r.body["fix"] == bambu.DEVELOPER_MODE_FIX
    assert audit[-1]["decision"] == "sent_rejected" and audit[-1]["printer_outcome"] == "rejected"
    assert audit[-1]["refusal"] == bambu.REFUSAL_SIGNED_ONLY
    caps = set(d.capabilities)
    assert not caps & bambu.LEARNED_WITHHELD_CAPS
    assert SAFETY <= caps, "stop, pause and resume are never withheld by a learned refusal"


async def test_the_refusal_is_reported_at_once_not_after_the_whole_wait(monkeypatch):
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 30.0)
    d, _ = a1(silent_then_hms)
    t0 = time.monotonic()
    r = await d.send("exclude_object", {"names": ["10"]})
    assert r["outcome"] == "rejected" and r["refusal"] == bambu.REFUSAL_SIGNED_ONLY
    assert time.monotonic() - t0 < 5


async def test_a_verify_failed_reply_carrying_our_sequence_id_is_learned(monkeypatch):
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 2.0)
    d, _ = a1(verify_reply_ours)
    r = await d.send("exclude_object", {"names": ["10"]})
    assert r["outcome"] == "rejected" and r["refusal"] == bambu.REFUSAL_SIGNED_ONLY and "Developer Mode" in r["fix"]
    assert learned(d) and "err_code 84033543" in d._learned_signed["evidence"]


# ---------------------------------------------------------------- never learned from what is not ours (finding 1, 2, 5)
def test_another_clients_refusal_is_never_learned():
    """A Home Assistant integration (or anyone) sending an unsigned pause: the printer's reply is broadcast to us too."""
    d, _ = a1()
    d._on_message(None, None, Msg({"print": {"command": "pause", "result": "failed", "err_code": 84033543,
                                             "reason": "mqtt message verify failed", "sequence_id": "12345"}}))
    status(d, hms=[VERIFY_HMS])                     # and the HMS it raised, with no command of ours in flight
    assert not learned(d) and "skip_objects" in d.capabilities


async def test_another_clients_skip_refusal_during_our_skip_is_not_ours(monkeypatch):
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 0.5)

    def theirs(d, body):
        d._on_message(None, None, Msg({"print": {"command": "skip_objects", "result": "failed", "err_code": 84033543,
                                                 "sequence_id": "0"}}))
    d, _ = a1(theirs)
    r = await d.send("exclude_object", {"names": ["10"]})
    assert r["outcome"] == "no_effect" and not learned(d)


async def test_a_verif_word_alone_is_reported_but_not_learned(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)

    def words_only(d, body):
        d._on_message(None, None, Msg({"print": {"command": body["print"]["command"], "result": "failed",
                                                 "reason": "verify failed", "sequence_id": body["print"]["sequence_id"]}}))
    d, _ = a1(words_only)
    r = await d.send("speed", {"pct": 124})
    assert r["outcome"] == "rejected" and "Developer Mode" in r["fix"] and "refusal" not in r
    assert not learned(d)


async def test_an_hms_already_up_at_the_first_message_is_not_new_evidence(monkeypatch):
    """The hub restarts (or reconnects) while an old verify HMS is still listed: a skip with no answer is NO EFFECT,
    said with what we saw, and nothing is learned."""
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 0.3)
    d, _ = a1(hms=[VERIFY_HMS])
    assert not learned(d) and "skip_objects" in d.capabilities
    r = await d.send("exclude_object", {"names": ["10"]})
    assert r["outcome"] == "no_effect" and "refusal" not in r
    assert "command verification failed" in r["reason"]
    assert not learned(d)


async def test_before_any_message_the_hms_is_not_known_absent(monkeypatch):
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 0.3)
    d, _ = a1(silent_then_hms)
    d._hms_seeded = False                           # a reconnect: the first message of this session has not come
    r = await d.send("exclude_object", {"names": ["10"]})
    assert r["outcome"] == "no_effect" and not learned(d)


def test_a_reconnect_reseeds():
    d, _ = a1()
    client = SimpleNamespace(subscribe=lambda *a, **k: None, publish=lambda *a, **k: None)
    d._on_connect(client, None, None, 0)
    assert d._hms_seeded is False
    status(d, hms=[VERIFY_HMS])
    assert d._hms_seeded is True and d._verify_hms_up is True and not learned(d)


async def test_a_non_verify_skip_failure_is_the_printers_reason_and_teaches_nothing(monkeypatch):
    def busy(d, body):
        d._on_message(None, None, Msg({"print": {"command": "skip_objects", "result": "fail", "reason": "busy",
                                                 "sequence_id": body["print"]["sequence_id"]}}))
    d, _ = a1(busy, hms=[VERIFY_HMS])               # even with an old verify HMS still listed
    r = await d.send("exclude_object", {"names": ["10"]})
    assert r["outcome"] == "rejected" and "busy" in r["reason"] and "refusal" not in r and "fix" not in r
    assert not learned(d) and "skip_objects" in d.capabilities


# ---------------------------------------------------------------- what is withheld: never the safety controls
def test_stop_pause_and_resume_are_still_offered_with_the_flag_set():
    d, _ = a1()
    d._learn_signed("test")
    caps = set(d.capabilities)
    assert SAFETY <= caps
    assert not caps & {"skip_objects", "speed", "fans", "temps", "light", "gcode_console", "start"}
    for action in ("stop", "pause", "resume"):
        d._require_capability(action)               # does not raise
    for action in ("exclude_object", "speed", "fan", "temp", "light", "gcode"):
        with pytest.raises(bambu.Unsupported):
            d._require_capability(action)
    note = next(n for n in d._model_notes() if n["id"] == "bambu-signed-commands-only")
    assert note["retry"] is True and "Stop and pause are still offered" in note["text"]
    assert bambu.DEVELOPER_MODE_FIX in note["text"]


async def test_a_refused_stop_is_a_plain_refusal_with_the_fix(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)
    d, _ = a1(verify_reply_ours)
    d._learn_signed("earlier")
    r = await d.send("stop", {})
    assert r["outcome"] == "rejected" and r["fix"] == bambu.DEVELOPER_MODE_FIX and "not signed" in r["reason"]


def test_the_fun_bit_rule_is_unchanged_and_still_hides_everything_on_the_h3c():
    d, _ = a1()
    d._model_notes()
    status(d, fun="10021FD1BB0F9CB7")
    assert not set(d.capabilities) & bambu.SIGNED_CONTROL_CAPS


# ---------------------------------------------------------------- remembering, and the way back (finding 3, 4, 6)
def test_it_survives_a_hub_restart():
    d, _ = a1()
    d._learn_signed("test")
    again, _ = a1()
    assert "skip_objects" not in again.capabilities and "stop" in again.capabilities


def test_it_expires_after_twelve_hours():
    d, _ = a1()
    d._learn_signed("test")
    d._learned_signed["since_epoch"] = time.time() - bambu.LEARNED_TTL_S - 1
    assert "skip_objects" in d.capabilities and not learned(d)
    assert "bambu-a1" not in learned_file()


async def test_the_forget_route_brings_the_controls_back():
    from printerpilot_hub import server
    d, _ = a1()
    d._learn_signed("test")
    ctx = SimpleNamespace(manager=SimpleNamespace(entries={"bambu-a1": {}}, get_driver=lambda pid: d))
    req = SimpleNamespace(app={server.CTX: ctx}, match_info={"id": "bambu-a1"})
    r = await server.retry_controls(req)
    body = json.loads(r.text)
    assert r.status == 200 and body["forgotten"] is True and "skip_objects" in body["capabilities"]
    assert "bambu-a1" not in learned_file()
    r = await server.retry_controls(req)
    assert json.loads(r.text)["forgotten"] is False
    missing = SimpleNamespace(app={server.CTX: ctx}, match_info={"id": "nope"})
    assert (await server.retry_controls(missing)).status == 404


def test_firmware_unknown_at_learn_time_is_recorded_when_it_arrives_and_a_change_then_clears():
    d, _ = a1(firmware=None)
    d._learn_signed("test")
    assert learned_file()["bambu-a1"]["firmware"] is None
    d._on_message(None, None, Msg({"info": {"command": "get_version",
                                            "module": [{"name": "ota", "sw_ver": "01.08.01.00"}]}}))
    assert d._firmware == "01.08.01.00", "the fixture's version report must parse"
    assert learned_file()["bambu-a1"]["firmware"] == "01.08.01.00"
    assert "skip_objects" not in d.capabilities
    d._firmware = "01.09.00.00"
    assert "skip_objects" in d.capabilities and "bambu-a1" not in learned_file()


def test_developer_mode_shown_in_fun_forgets_it():
    d, _ = a1()
    d._learn_signed("test")
    status(d, fun=DEV_MODE_FUN, hms=[VERIFY_HMS])
    assert "speed" in d.capabilities and not learned(d)


async def test_a_success_reply_to_our_own_command_forgets_it(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 5)

    def success(d, body):
        d._on_message(None, None, Msg({"print": {"command": body["print"]["command"], "result": "success",
                                                 "sequence_id": body["print"]["sequence_id"]}}))
    d, _ = a1(success)
    d._learn_signed("test")
    assert (await d.send("pause", {}))["ok"] is True
    assert not learned(d)


def test_a_corrupt_memory_file_is_moved_aside_loudly_not_overwritten(caplog):
    from printerpilot_hub import paths
    p = paths.data_dir() / bambu.SIGNED_LEARNED_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"bambu-h3c": {"since": "x"}, broken')
    d, _ = a1()
    assert not learned(d)
    aside = list(p.parent.glob(bambu.SIGNED_LEARNED_FILE + ".corrupt-*"))
    assert len(aside) == 1 and "bambu-h3c" in aside[0].read_text()
    assert any(r.levelname == "ERROR" and "not valid JSON" in r.getMessage() for r in caplog.records)
    d._learn_signed("test")
    assert set(learned_file()) == {"bambu-a1"}


async def test_nothing_is_signed_by_the_hub(monkeypatch):
    """Signing stays forbidden: the payload the hub publishes carries no signature or certificate field."""
    monkeypatch.setattr(bambu, "SKIP_CONFIRM_WAIT_S", 1.0)
    d, fake = a1(silent_then_hms)
    await d.send("exclude_object", {"names": ["10"]})
    sent = json.dumps(fake.published)
    assert "sign" not in sent.lower() and "cert" not in sent.lower()


# ---------------------------------------------------------------- the alert, and the false "Print failed"
def test_the_verify_hms_is_a_quiet_info_alert_that_names_the_printer_and_never_says_failed():
    from datetime import datetime, timezone
    other_fatal = {"attr": 0x05000500, "code": 0x00010001}
    st = {"gcode_state": "RUNNING", "hms": [VERIFY_HMS, other_fatal]}
    out = bambu.parse_status(st, printer_id="bambu-a1", now=datetime(2024, 12, 15, 13, 9, tzinfo=timezone.utc),
                             printer_name="Bambu A1")
    by_id = {a["id"]: a for a in out["alerts"]}
    a = by_id["hms-0500_0500_0001_0007"]
    assert a["level"] == "info" and "kind" not in a
    assert a["text"].startswith("Bambu A1 refused a command from PrinterPilot")
    for word in ("fail", "fatal", "paused", "cancel", "complete", "finished", "offline", "hms", "error"):
        assert word not in a["text"].lower(), word
    assert event_for_alert(a) == "alert"              # never the print_error switch
    assert out["state"] == "printing"                 # the print is not called anything but printing
    assert by_id["hms-0500_0500_0001_0001"]["level"] == "error"   # every other fatal HMS is unchanged


def test_the_bogus_error_row_already_stored_is_corrected_in_place(tmp_path):
    """The live hub holds the 13:09 row at level "error" with Bambu's "Fatal fault" words. After the fix the same id is
    reported as info; the stored row must follow, not keep claiming a fatal fault. MUTANT: drop the level refresh."""
    s = HubState(path=tmp_path / "hub_state.json")
    job = {"file": "Xmas_Slippers_94pc_x12_A1_14h18m.gcode.3mf", "started_at": "2024-12-15T08:28:11Z"}
    old = {"id": "hms-0500_0500_0001_0007", "at": "2024-12-15T13:09:00Z", "level": "error",
           "text": "Fatal fault: MQTT Command verification failed. Please update Studio/Suite."}
    s.merge_alerts("bambu-a1", [old], printer_state="printing", job=job)
    new = {**old, "at": "2024-12-15T14:00:00Z", "level": "info", "text": bambu.refused_command_text("Bambu A1")}
    live = s.merge_alerts("bambu-a1", [new], printer_state="printing", job=job)
    row = next(a for a in live if a["id"] == "hms-0500_0500_0001_0007")
    assert row["level"] == "info" and row["text"] == new["text"] and row["at"] == "2024-12-15T13:09:00Z"


# ---------------------------------------------------------------- an OLD verify HMS and no answer: unconfirmed (follow-up)
async def test_a_stop_with_no_answer_and_an_old_hms_is_unconfirmed_not_a_refusal(monkeypatch):
    """The verify HMS was ALREADY showing before Stop went out, and the printer said nothing. That HMS may be left over
    from an earlier refusal, so "Nothing was changed; the print carries on" could be false for a Stop that worked.
    MUTANT: put `refused_by_hms` back into the signed-refusal condition in `_send_and_hear`."""
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.3)
    d, _ = a1(hms=[VERIFY_HMS])
    r = await d.send("stop", {})
    assert r["outcome"] == "unconfirmed" and r["ok"] is False and "refusal" not in r
    assert "No confirmation from the printer" in r["reason"] and "screen" in r["fix"]
    assert "Nothing was changed" not in r["reason"] and "carries on" not in r["reason"]
    assert not learned(d) and "skip_objects" in d.capabilities


async def test_before_the_first_message_a_silent_stop_is_unconfirmed_too(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.3)
    d, _ = a1(hms=[VERIFY_HMS])
    d._hms_seeded = False
    r = await d.send("pause", {})
    assert r["outcome"] == "unconfirmed" and not learned(d)


async def test_the_hms_newly_appearing_after_a_stop_is_still_a_learned_refusal(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.3)
    d, _ = a1(silent_then_hms)                      # seen absent first, then it appears in our window
    r = await d.send("stop", {})
    assert r["outcome"] == "rejected" and r["refusal"] == bambu.REFUSAL_SIGNED_ONLY and learned(d)


async def test_our_own_refusal_code_with_an_old_hms_up_is_still_a_learned_refusal(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)
    d, _ = a1(verify_reply_ours, hms=[VERIFY_HMS])
    r = await d.send("stop", {})
    assert r["outcome"] == "rejected" and r["refusal"] == bambu.REFUSAL_SIGNED_ONLY and learned(d)


async def test_another_failure_with_an_old_hms_up_is_the_printers_reason_not_a_signing_refusal(monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.5)

    def busy(d, body):
        d._on_message(None, None, Msg({"print": {"command": body["print"]["command"], "result": "failed",
                                                 "reason": "busy", "sequence_id": body["print"]["sequence_id"]}}))
    d, _ = a1(busy, hms=[VERIFY_HMS])
    r = await d.send("stop", {})
    assert r["outcome"] == "rejected" and "busy" in r["reason"] and "refusal" not in r and "fix" not in r
    assert not learned(d)


async def test_the_executor_says_no_confirmation_for_an_unconfirmed_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.3)
    d, _ = a1(hms=[VERIFY_HMS])
    audit = AuditLog(tmp_path / "audit.jsonl")
    ex = Executor(lambda pid: d, audit, kill_switch=lambda: False, profiles=Profiles())
    body = {"action": "stop", "args": {}, "expect_state": "printing"}
    r = await ex.execute("bambu-a1", body)
    if r.status == 428:
        r = await ex.execute("bambu-a1", {**body, "confirm_token": r.body["confirm_token"]})
    assert r.status == 502 and r.body["error"] == "printer_did_not_confirm", r.body
    assert "No confirmation" in r.body["reason"] and "screen" in r.body["fix"]
    assert "Nothing changed" not in r.body["fix"] and "refusal" not in r.body
    last = audit.read()[-1]
    assert last["decision"] == "sent_unconfirmed" and last["printer_outcome"] == "unconfirmed"


# ---------------------------------------------------------------- the learned state is locked (follow-up)
class _TrackedLock:
    """A re-entrant lock that knows which thread holds it, so a test can see the order locks are taken in."""

    def __init__(self, inner):
        import threading
        self._inner, self._owner, self._depth = inner, None, 0
        self._threading = threading

    def __enter__(self):
        self._inner.acquire()
        self._owner = self._threading.get_ident()
        self._depth += 1
        return self

    def __exit__(self, *exc):
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
        self._inner.release()

    def held_here(self):
        return self._owner == self._threading.get_ident()


class _StateLockThatChecksOrder:
    def __init__(self, learned_lock, inner):
        self._learned, self._inner, self.violations = learned_lock, inner, 0

    def __enter__(self):
        if self._learned.held_here():
            self.violations += 1
        self._inner.acquire()
        return self

    def __exit__(self, *exc):
        self._inner.release()


async def test_the_state_lock_is_never_taken_while_the_learned_lock_is_held(monkeypatch):
    """LOCK ORDER (`_learned_lock`): every path that touches the learned refusal, from either thread, takes
    `self._lock` only when it does NOT hold `_learned_lock`. MUTANT: read `fun` inside the learned lock."""
    import threading
    monkeypatch.setattr(bambu, "COMMAND_REPLY_WAIT_S", 0.3)
    d, _ = a1(verify_reply_ours)
    d._learned_lock = _TrackedLock(threading.RLock())
    d._lock = guard = _StateLockThatChecksOrder(d._learned_lock, threading.Lock())
    await d.send("speed", {"pct": 124})            # learns, from our own sequence id
    assert learned(d)
    d._model_notes()
    _ = d.capabilities
    d._learned_signed["firmware"] = None
    d._note_firmware()
    status(d, fun=DEV_MODE_FUN)                     # paho path: Developer Mode forgets it
    assert not learned(d)
    d._learn_signed("again")
    d._learned_signed["since_epoch"] = 0            # expiry path
    _ = d.capabilities
    d._learn_signed("again")
    d.forget_signed_refusal()
    assert guard.violations == 0


def test_a_decision_on_an_old_snapshot_never_wipes_a_newer_refusal():
    d, _ = a1()
    d._learn_signed("first")
    old = d._learned_signed
    d._learn_signed("second")                       # the other thread learned again in between
    assert d._forget_signed("decided on the old one", only=old) is False
    assert learned(d) and "second" in d._learned_signed["evidence"]
    assert "bambu-a1" in learned_file()


def test_the_paho_thread_and_the_loop_thread_together_never_deadlock_or_crash():
    """Hammer the learned state from a 'paho' thread (status messages, Developer Mode on/off, firmware) while this
    thread learns, forgets and reads capabilities. It must finish, and memory and file must agree at the end."""
    import threading
    d, _ = a1()
    errors: list[BaseException] = []
    stop = threading.Event()

    def paho():
        try:
            i = 0
            while not stop.is_set():
                status(d, fun=DEV_MODE_FUN if i % 2 else "", hms=[VERIFY_HMS] if i % 3 else [])
                d._firmware = "01.08.01.00"
                d._note_firmware()
                i += 1
        except BaseException as e:             # noqa: BLE001 - reported below
            errors.append(e)

    t = threading.Thread(target=paho, daemon=True)
    t.start()
    try:
        for i in range(300):
            d._learn_signed(f"loop {i}")
            _ = d.capabilities
            d._model_notes()
            if i % 5 == 0:
                d.forget_signed_refusal()
    finally:
        stop.set()
        t.join(timeout=10)
    assert not t.is_alive(), "the paho thread is stuck: a deadlock"
    assert not errors, errors
    on_file = learned_file().get("bambu-a1")
    assert (on_file is None) == (d._learned_signed is None)
    if on_file is not None:
        assert on_file["evidence"] == d._learned_signed["evidence"]
