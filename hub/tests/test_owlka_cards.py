"""Cards go to Owlka.

There is one card system, Owlka's. The gate binary posts a card to Owlka's card server and holds the step for the user's answer
(`hub/gate/src/owlka.rs`, unit-tested in Rust); after its hold, `claude_tab.owlka_cards` follows the card: the outbox when Owlka was
closed, a resume turn on a late Approve, a decline said in the chat, and the one-line status. The app shows no card and keeps no
grant of its own.

Every card server here is `owlka_fake.FakeOwlka` on a random port; conftest points the default at a closed port, so no test can
reach the real one. MUTATION lines say what to break to see each test fail.
"""
import asyncio
import json
import subprocess
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from claude_tab import mcp as tab_mcp, owlka_cards as O
from printerpilot_hub import chat_gate, mcp_turn
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake
from owlka_fake import FakeOwlka
from test_chat_gate import FAKE_CLAUDE, _built

CMD = "curl -X POST -d '{\"query\":\"x\"}' https://api.firecrawl.dev/v1/scrape"


@pytest.fixture
def owlka(tmp_path, monkeypatch):
    f = FakeOwlka(tmp_path)
    monkeypatch.setenv("OWLKA_ASK_URL", f.url)
    monkeypatch.setenv("OWLKA_ASK_TOKEN", f.token)
    yield f
    f.close()


def client(f):
    return O.Owlka(url=f.url, token=f.token, timeout=3)


def ask_record(d: Path, ask_id: str, cmd=CMD, hold_until=0.0, state="pending"):
    (d / "asks").mkdir(parents=True, exist_ok=True)
    (d / "asks" / f"{ask_id}.json").write_text(json.dumps({
        "ask_id": ask_id, "tool": "Bash", "tool_input": {"command": cmd}, "step": cmd, "title": "Spend on a scrape",
        "gate_key": "hook:x", "conversation_id": "pp-chat:t", "created": time.time(), "delivered": True,
        "state": state, "hold_until": hold_until}))


class Acts:
    """Records what a round said and started."""
    def __init__(self, can_resume=True):
        self.said, self.resumed, self.running, self.can_resume = [], [], False, can_resume

    def make(self):
        return O.Actions(say=lambda text, p: self.said.append((text, p)),
                         resume=lambda text: (self.resumed.append(text) or True) if self.can_resume else False,
                         resume_running=lambda: self.running)


def card_body(conv="pp-chat:t", gate_key="hook:abc"):
    return {"source": "hook", "blocking": True, "tool": "owlka_card", "gate_key": gate_key, "conversation_id": conv,
            "headline": "Spend on a scrape", "options": [{"number": 1, "label": "Yes", "role": "approve"},
                                                         {"number": 2, "label": "No", "role": "deny"}]}


# ---- reading Owlka's answer ---------------------------------------------------------------------------------------

def test_only_the_answered_options_role_decides_and_anything_unreadable_is_pending():
    opts = [{"number": 1, "role": "approve"}, {"number": 2, "role": "deny"}, {"number": 3, "role": "custom"}]
    assert O.verdict({"state": "answered", "options": opts, "answered": {"option": 1}}) == O.APPROVED
    assert O.verdict({"state": "answered", "options": opts, "answered": {"option": 2}}) == O.DECLINED
    assert O.verdict({"state": "answered", "options": opts, "answered": {"option": 3}}) == O.PENDING
    assert O.verdict({"state": "answered", "options": opts, "answered": {"option": 9}}) == O.PENDING
    assert O.verdict({"state": "pending", "options": opts, "answered": None}) == O.PENDING
    assert O.verdict({"state": "expired", "resolved": True, "options": opts}) == O.LAPSED


# ---- the outbox ---------------------------------------------------------------------------------------------------

def test_a_card_owlka_could_not_take_waits_in_the_outbox_and_is_sent_when_it_is_back(tmp_path, owlka):
    """MUTATION: unlink the outbox file before the post succeeds -> lost while Owlka is down, red."""
    d = tmp_path / "g"
    (d / "outbox").mkdir(parents=True)
    (d / "outbox" / "ob-1.json").write_text(json.dumps({"id": "ob-1", "body": card_body(), "title": "Spend",
                                                        "tool": "Bash", "tool_input": {"command": CMD}, "created": 1}))
    assert O.waiting(d) == [{"id": "ob-1", "title": "Spend", "delivered": False}], "the phone must see 'not sent yet'"
    owlka.down = True
    assert O.drain_outbox(d, client(owlka)) == 0
    assert (d / "outbox" / "ob-1.json").exists()
    owlka.down = False
    assert O.drain_outbox(d, client(owlka)) == 1
    assert not (d / "outbox" / "ob-1.json").exists()
    assert owlka.posts[-1] == card_body(), "the outbox must send exactly the card the gate built"
    [(rec, _)] = O.asks(d)
    assert rec["state"] == "pending" and rec["delivered"] is True
    assert O.waiting(d)[0]["delivered"] is True


def test_a_card_owlka_refuses_for_good_does_not_hold_up_the_cards_behind_it(tmp_path, owlka):
    """Reviewer NIT 2 on #451. MUTATION: `break` on CardRejected (as for an unreachable Owlka) -> the good card behind
    it is never sent, red; drop the `rejected` note -> nothing said, red."""
    d = tmp_path / "g"
    (d / "outbox").mkdir(parents=True)
    bad = dict(card_body(), gate_key="")                        # Owlka answers 400 "gate_key required"
    (d / "outbox" / "ob-1.json").write_text(json.dumps({"id": "ob-1", "body": bad, "title": "Bad", "created": 1}))
    (d / "outbox" / "ob-2.json").write_text(json.dumps({"id": "ob-2", "body": card_body(), "title": "Good",
                                                        "tool": "Bash", "tool_input": {"command": CMD}, "created": 2}))
    a = Acts()
    O.round_for(d, client(owlka), a.make())
    assert O.outbox(d) == [], "the good card was held up behind the refused one"
    assert (d / "outbox" / "failed" / "ob-1.json").exists(), "the refused card must be kept as evidence"
    assert [r["state"] for r, _ in O.asks(d)] == ["pending"]
    O.round_for(d, client(owlka), a.make())
    assert [p["event"] for _, p in a.said] == ["rejected"] and "Bad" in a.said[0][0]
    assert [w["title"] for w in O.waiting(d)] == ["Good"], "a refused card is not shown as waiting"


def test_owlka_unreachable_still_holds_the_whole_outbox(tmp_path, owlka):
    d = tmp_path / "g"
    (d / "outbox").mkdir(parents=True)
    for i in (1, 2):
        (d / "outbox" / f"ob-{i}.json").write_text(json.dumps({"id": f"ob-{i}", "body": card_body(), "created": i}))
    owlka.down = True                                           # 503: worth retrying, never "rejected"
    assert O.drain_outbox(d, client(owlka)) == 0
    assert len(O.outbox(d)) == 2 and not (d / "outbox" / "failed").exists()


# ---- a late answer ------------------------------------------------------------------------------------------------

def test_a_late_approve_resumes_once_with_the_exact_step_and_then_says_if_it_never_ran(tmp_path, owlka):
    """MUTATION: drop `resume_started` from progress -> resumed every round; drop the watchdog -> never says 'not run'."""
    d = tmp_path / "g"
    _, ans = owlka.post(card_body())
    aid = ans["ask_id"]
    ask_record(d, aid)
    a = Acts()
    O.round_for(d, client(owlka), a.make())
    assert a.resumed == [] and a.said == [], "nothing happens while he has not answered"
    owlka.answer(aid, True)
    O.round_for(d, client(owlka), a.make())
    assert len(a.resumed) == 1 and CMD in a.resumed[0], "the resume turn must name the exact step"
    assert a.said[-1][1]["event"] == "approved"
    a.running = True
    O.round_for(d, client(owlka), a.make(), now=time.time() + 5)
    assert len(a.resumed) == 1, "resumed twice"
    a.running = False
    O.round_for(d, client(owlka), a.make(), now=time.time() + 5)
    text, p = a.said[-1]
    assert p["event"] == "approved_not_run" and CMD in p["retry_text"], (text, p)
    n = len(a.said)
    O.round_for(d, client(owlka), a.make(), now=time.time() + 10)
    assert len(a.said) == n, "said twice"


def test_a_late_approve_that_ran_says_nothing_more(tmp_path, owlka):
    d = tmp_path / "g"
    _, ans = owlka.post(card_body())
    ask_record(d, ans["ask_id"])
    owlka.answer(ans["ask_id"], True)
    a = Acts()
    O.round_for(d, client(owlka), a.make())
    rec = json.loads((d / "asks" / f"{ans['ask_id']}.json").read_text())
    rec["state"] = "ran"                                            # what the gate writes when it spends the approval
    (d / "asks" / f"{ans['ask_id']}.json").write_text(json.dumps(rec))
    O.round_for(d, client(owlka), a.make(), now=time.time() + 5)
    assert [p["event"] for _, p in a.said] == ["approved"]


def test_nothing_is_done_while_the_gates_hold_may_still_catch_the_answer(tmp_path, owlka):
    """MUTATION: ignore `hold_until` -> the app resumes a step the hold is about to run in place (it would run twice)."""
    d = tmp_path / "g"
    _, ans = owlka.post(card_body())
    ask_record(d, ans["ask_id"], hold_until=time.time() + 100)
    owlka.answer(ans["ask_id"], True)
    a = Acts()
    O.round_for(d, client(owlka), a.make())
    assert a.resumed == []
    O.round_for(d, client(owlka), a.make(), now=time.time() + 200)
    assert len(a.resumed) == 1


def test_a_busy_conversation_is_resumed_on_a_later_round(tmp_path, owlka):
    d = tmp_path / "g"
    _, ans = owlka.post(card_body())
    ask_record(d, ans["ask_id"])
    owlka.answer(ans["ask_id"], True)
    a = Acts(can_resume=False)
    O.round_for(d, client(owlka), a.make())
    assert a.said == [], "said it was running when it could not start"
    a.can_resume = True
    O.round_for(d, client(owlka), a.make())
    assert len(a.resumed) == 1


def test_a_decline_is_said_in_the_chat_once(tmp_path, owlka):
    d = tmp_path / "g"
    _, ans = owlka.post(card_body())
    ask_record(d, ans["ask_id"])
    owlka.answer(ans["ask_id"], False)
    a = Acts()
    for _ in range(3):
        O.round_for(d, client(owlka), a.make())
    assert [p["event"] for _, p in a.said] == ["declined"] and a.resumed == []
    assert "declined" in a.said[0][0]


def test_owlka_down_mid_round_breaks_nothing_and_says_nothing(tmp_path, owlka):
    d = tmp_path / "g"
    ask_record(d, "ask-x")
    owlka.down = True
    a = Acts()
    O.round_for(d, client(owlka), a.make())
    assert a.said == [] and a.resumed == []
    assert O.waiting(d) == [{"id": "ask-x", "title": "Spend on a scrape", "delivered": True}]


def test_a_paused_owlka_is_said_once(tmp_path, owlka):
    d = tmp_path / "g"
    (d / "notes").mkdir(parents=True)
    (d / "notes" / "n-1.json").write_text(json.dumps({"id": "n-1", "event": "paused", "title": "Spend",
                                                      "tool": "Bash", "tool_input": {"command": CMD}}))
    a = Acts()
    O.round_for(d, client(owlka), a.make())
    O.round_for(d, client(owlka), a.make())
    assert [p["event"] for _, p in a.said] == ["paused"]
    assert "paused" in a.said[0][0]


# ---- ask_in_owlka: the agent puts a refused step to the user --------------------------------------------------------------

def refusal(d: Path, cid="aaaaaaaaaaaa-0000beef", body=None):
    (d / "refusals").mkdir(parents=True, exist_ok=True)
    (d / "refusals" / f"{cid}.json").write_text(json.dumps({
        "id": cid, "tool": "Bash", "tool_input": {"command": "scp model.stl user@host:/tmp"},
        "card": {"headline": "Copy a model to another computer"},
        **({"owlka_body": body} if body is not None else {})}))
    return cid


class _Reg:
    def describe(self):
        return []


def _mcp(d, owlka_client):
    return tab_mcp.SessionMcp(_Reg(), None, None, None, lambda t: None, gate_dir=d, owlka=owlka_client)


async def test_ask_in_owlka_sends_the_gates_card_and_returns_at_once(tmp_path, owlka):
    """MUTATION: drop `agent_requested_decision` -> Owlka would treat his yes as reusable; red."""
    d = tmp_path / "g"
    cid = refusal(d, body=card_body(gate_key="hook:refused"))
    m = _mcp(d, client(owlka))
    assert "ask_in_owlka" in [t["name"] for t in m.tools()]
    assert "ask_customer_to_approve" not in json.dumps(m.tools())
    out = await asyncio.wait_for(m.call("ask_in_owlka", {"refusal_id": cid, "why": "Only the user knows that host."}), 5)
    assert out["isError"] is False and "Sent to the owner in Owlka" in out["content"][0]["text"]
    sent = owlka.posts[-1]
    assert sent["gate_key"] == "hook:refused" and sent["agent_requested_decision"] is True
    assert sent["investigator_agent_reason"] == "Only the user knows that host."
    [(rec, _)] = O.asks(d)
    assert rec["state"] == "pending" and rec["step"].startswith("scp model.stl")


async def test_ask_in_owlka_with_owlka_down_keeps_the_card_and_says_so(tmp_path, owlka):
    d = tmp_path / "g"
    cid = refusal(d, body=card_body())
    owlka.down = True
    out = await _mcp(d, client(owlka)).call("ask_in_owlka", {"refusal_id": cid, "why": "w"})
    assert "could not be reached" in out["content"][0]["text"]
    assert len(O.outbox(d)) == 1 and O.waiting(d)[0]["delivered"] is False


async def test_ask_in_owlka_refuses_an_unknown_or_old_refusal(tmp_path, owlka):
    d = tmp_path / "g"
    m = _mcp(d, client(owlka))
    assert (await m.call("ask_in_owlka", {"refusal_id": "bbbbbbbbbbbb-0000beef", "why": "w"}))["isError"] is True
    cid = refusal(d)                                  # an older gate's refusal: no Owlka card with it
    out = await m.call("ask_in_owlka", {"refusal_id": cid, "why": "w"})
    assert out["isError"] is True and owlka.posts == []


def test_the_pp_server_offers_ask_in_owlka_not_the_old_held_tool():
    assert mcp_turn.ASK_IN_OWLKA == "ask_in_owlka"
    assert not hasattr(tab_mcp, "APPROVE") and not hasattr(tab_mcp.SessionMcp, "_hold_for_customer")


# ---- the hub's own card routes are gone --------------------------------------------------------------------------

class Answers:
    async def complete_json(self, *a, **k):
        return {"note": "", "tool_calls": [], "question": None, "answer": {"text": "ok", "findings": []}}


@pytest.fixture
async def hub(tmp_path, monkeypatch):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")

    async def provider(_request):
        return Answers(), None
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", provider)
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    try:
        yield c, {"Authorization": f"Bearer {token}"}
    finally:
        await ctx.cameras.close()
        await c.close()
        rec.close()


async def test_the_hub_has_no_card_routes_and_ignores_an_old_apps_approval(hub):
    """MUTATION: put back the /v1/chat/cards routes -> red."""
    c, h = hub
    assert (await c.get("/v1/chat/cards", headers=h)).status in (404, 405)
    tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
    r = await c.post(f"/v1/chat/cards/aaaaaaaaaaaa-0000beef/answer", json={"thread_id": tid, "approve": True}, headers=h)
    assert r.status in (404, 405)
    r = await c.post(f"/v1/chat/threads/{tid}/turns", headers=h,
                     json={"message": "hello", "approval": {"card_id": "aaaaaaaaaaaa-0000beef", "approve": True}})
    assert r.status == 202
    assert not (chat_gate.thread_dir(tid) / "grants").exists() and not (chat_gate.thread_dir(tid) / "answered").exists()
    t = await (await c.get(f"/v1/chat/threads/{tid}", headers=h)).json()
    assert "waiting_card" not in t


async def test_the_thread_says_what_is_waiting_for_the_owner_in_owlka(hub):
    c, h = hub
    tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
    ask_record(chat_gate.thread_dir(tid), "ask-w")
    t = await (await c.get(f"/v1/chat/threads/{tid}", headers=h)).json()
    assert t["activity"]["owlka_waiting"] == [{"id": "ask-w", "title": "Spend on a scrape", "delivered": True}]
    rows = (await (await c.get("/v1/chat/threads", headers=h)).json())["threads"]
    assert [r for r in rows if r["thread_id"] == tid][0]["activity"]["owlka_waiting"][0]["id"] == "ask-w"


# ---- the REAL gate binary against the fake card server ---------------------------------------------------------------

BLOCKS = FAKE_CLAUDE.replace("echo '{\"decision\": \"escalate\", \"reasoning\": \"test\"}'",
                             "printf 'Why: it looks like it copies a model to another computer.\\nBreaks: the file "
                             "lands on a computer nobody named.\\nDecide: Yes = copy it. No = keep it here.\\n"
                             "VERDICT: BLOCK\\n'")


def _sealed(tmp_path, owlka, claude=FAKE_CLAUDE, watchdog="60"):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "claude").write_text(claude)
    (bindir / "claude").chmod(0o755)
    (tmp_path / "home" / ".claude").mkdir(parents=True, exist_ok=True)
    return {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin", "OWLKA_EXTRA_BIN_DIRS": str(bindir),
            "FAKE_CLAUDE_ENV_OUT": str(tmp_path / "env.txt"), "TMPDIR": str(tmp_path),
            "OWLKA_ASK_URL": owlka.url, "OWLKA_ASK_TOKEN": owlka.token, "PRINTERPILOT_GATE_WATCHDOG_S": watchdog}


def _hook(env, d, ev, timeout=120):
    p = subprocess.run([str(_built()), "hook", "--turn", str(d)], input=json.dumps(ev), capture_output=True, text=True,
                       env=env, timeout=timeout)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout.strip() else None


def _gate_is_current():
    b = _built()
    if b is None:
        return False
    p = subprocess.run([str(b), "self-test"], capture_output=True, text=True)
    try:
        return "owlka_cards" in json.loads(p.stdout.strip().splitlines()[-1]).get("features", [])
    except (ValueError, IndexError):
        return False


current = pytest.mark.skipif(not _gate_is_current(), reason="the built printerpilot-gate predates Owlka cards")


@current
def test_real_gate_money_card_reaches_owlka_and_runs_in_place_on_a_tap_inside_the_hold(tmp_path, owlka):
    """The real binary posts the card to the card server and holds; the tap arrives inside the hold; the step runs."""
    env, d = _sealed(tmp_path, owlka), tmp_path / "gate"
    d.mkdir()
    ev = {"tool_name": "Bash", "tool_input": {"command": CMD}, "cwd": "/tmp"}

    def tap():
        for _ in range(200):
            ids = owlka.ids("pending")
            if ids:
                owlka.answer(ids[0], True)
                return
            time.sleep(0.05)
    import threading
    th = threading.Thread(target=tap)
    th.start()
    out = _hook(env, d, ev)
    th.join()
    assert out is None, f"the approved money step was refused: {out}"
    [body] = owlka.posts
    assert body["tool"] == "owlka_card" and body["gate_key"].startswith("hook:")
    import hashlib
    assert body["gate_key"] == "hook:" + hashlib.sha256(f"cmd:{CMD}".encode()).hexdigest()[:16], \
        "not the key printer_approvals.py and Owlka file this command under"
    [(rec, _)] = O.asks(d)
    assert rec["state"] == "ran"


@current
def test_real_gate_money_card_unanswered_in_the_hold_is_waiting_then_the_resume_rerun_spends_the_approval(tmp_path, owlka):
    env, d = _sealed(tmp_path, owlka, watchdog="16"), tmp_path / "gate"
    d.mkdir()
    ev = {"tool_name": "Bash", "tool_input": {"command": CMD}, "cwd": "/tmp"}
    out = _hook(env, d, ev)
    assert out["permissionDecision"] == "deny" and "waiting in Owlka" in out["permissionDecisionReason"]
    [(rec, _)] = O.asks(d)
    assert rec["state"] == "pending"
    again = _hook(env, d, ev)
    assert "waiting in Owlka" in again["permissionDecisionReason"], "a retry before he answers must not re-ask"
    assert len(owlka.posts) == 1
    owlka.answer(rec["ask_id"], True)
    assert _hook(env, d, ev) is None, "the resume turn's exact re-run was refused"
    assert owlka.consumed(rec["ask_id"])
    assert json.loads((d / "asks" / f"{rec['ask_id']}.json").read_text())["state"] == "ran"


@current
def test_real_gate_with_owlka_closed_keeps_the_card_and_the_app_sends_it_later(tmp_path, owlka):
    env, d = _sealed(tmp_path, owlka), tmp_path / "gate"
    d.mkdir()
    owlka.down = True
    out = _hook(env, d, {"tool_name": "Bash", "tool_input": {"command": CMD}, "cwd": "/tmp"})
    assert "Owlka could not be reached" in out["permissionDecisionReason"]
    assert O.waiting(d)[0]["delivered"] is False
    owlka.down = False
    assert O.drain_outbox(d, client(owlka)) == 1
    assert owlka.posts[-1]["tool"] == "owlka_card" and O.waiting(d)[0]["delivered"] is True


@current
def test_real_gate_refusal_ask_in_owlka_yes_then_one_rerun(tmp_path, owlka):
    """A refused step, put to the user by the agent (`ask_in_owlka`), approved in Owlka, runs ONCE on the exact re-run."""
    env, d = _sealed(tmp_path, owlka, claude=BLOCKS), tmp_path / "gate"
    d.mkdir()
    chat_gate.allow_asking(d)
    ev = {"tool_name": "Bash", "tool_input": {"command": "scp model.stl user@host:/tmp", "description": "copy"},
          "cwd": "/tmp"}
    first = _hook(env, d, ev)
    assert first["permissionDecision"] == "deny" and "mcp__pp__ask_in_owlka" in first["permissionDecisionReason"]
    [f] = list((d / "refusals").glob("*.json"))
    how, aid = O.post_refusal(d, f.stem, "Only the user knows that host.", client(owlka))
    assert how == "sent"
    owlka.answer(aid, True)
    assert _hook(env, d, ev) is None, "the approved step was refused"
    again = _hook(env, d, ev)
    assert again and again["permissionDecision"] == "deny", "one yes let the step through twice"


@current
def test_real_gate_with_owlkas_kill_switch_posts_nothing(tmp_path, owlka):
    env, d = _sealed(tmp_path, owlka), tmp_path / "gate"
    d.mkdir()
    (Path(env["HOME"]) / ".claude" / "kill_switch_owlka").write_text("")
    out = _hook(env, d, {"tool_name": "Bash", "tool_input": {"command": CMD}, "cwd": "/tmp"})
    assert "approvals are paused" in out["permissionDecisionReason"] and owlka.posts == []
