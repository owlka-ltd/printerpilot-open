"""hand_to_owlka: system work goes to Owlka as a visible tab.

The app's chat calls ``hand_to_owlka``; ``claude_tab`` posts ONE ``POST /task`` to Owlka's card server; Owlka opens a tab
and gives it the request; the tab writes a report file where Owlka's brief says; the app's Owlka watch reads ``GET /task/<id>`` and
says the outcome in the conversation that asked, once. Owlka closed: an outbox and an honest "not passed on yet".

Every card server here is ``owlka_fake.FakeOwlka`` on a random port (never the real 8097). MUTATION lines name what to break
to see each test fail.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest

from claude_tab import gate, mcp as tab_mcp, owlka_cards as O, owlka_tasks as T
from claude_tab.thread import ROLE_ASSISTANT, ROLE_CUSTOMER, Thread

from owlka_fake import FakeOwlka


@pytest.fixture
def owlka(tmp_path, monkeypatch):
    f = FakeOwlka(tmp_path)
    monkeypatch.setenv("OWLKA_ASK_URL", f.url)
    monkeypatch.setenv("OWLKA_ASK_TOKEN", f.token)
    yield f
    f.close()


def client(f):
    return O.Owlka(url=f.url, token=f.token, timeout=3)


class Acts:
    def __init__(self):
        self.said = []

    def make(self):
        return O.Actions(say=lambda text, p: self.said.append((text, p)), resume=lambda text: True,
                         resume_running=lambda: False)


class _Reg:
    def describe(self):
        return []


class AppMcp(tab_mcp.SessionMcp):
    product = "Sample App"
    person = "Alex or Robin"
    hand_off_cwd = "/Users/x/code/sample-app"


def thread(who="Alex", tid="thr-1"):
    t = Thread(tid, time.time(), time.time())
    t.say(ROLE_CUSTOMER, "please add a dark mode", payload={"who": who})
    return t


def mcp(d, f, who="Alex", cls=AppMcp):
    t = thread(who)
    saved = []
    m = cls(_Reg(), None, t, None, lambda th: saved.append(len(th.turns)), gate_dir=d, owlka=client(f))
    return m, t, saved


def body(**kw):
    return T.task_body("Add a dark mode to the iPhone app.", [], app="Sample App", thread_id="thr-1", asker="Alex",
                       cwd="/Users/x/code/sample-app", **kw)


# ---- the tool ------------------------------------------------------------------------------------------------------

async def test_a_system_request_is_one_task_call_with_the_right_origin_and_the_chat_says_so(tmp_path, owlka):
    """MUTATION: post the request with the owner as asker regardless of `who` -> the asker assertion is red."""
    d = tmp_path / "g"
    d.mkdir()
    m, t, saved = mcp(d, owlka, who="Robin")
    assert tab_mcp.HAND_TO_OWLKA in [x["name"] for x in m.tools()]
    out = await asyncio.wait_for(m.call("hand_to_owlka", {"request": "Add a dark mode to the iPhone app.",
                                                          "title": "Dark mode"}), 5)
    assert out["isError"] is False, out
    assert len(owlka.task_posts) == 1
    sent = owlka.task_posts[0]
    assert sent["prompt"] == "Add a dark mode to the iPhone app."
    assert sent["cwd"] == "/Users/x/code/sample-app" and sent["label"] == "Dark mode"
    assert sent["origin"]["app"] == "Sample App" and sent["origin"]["thread_id"] == "thr-1"
    assert sent["origin"]["asker"] == "Robin"
    assert sent["origin"]["request_id"].startswith("h-")
    # The chat says it, whatever the model says next, and it is saved.
    last = t.turns[-1]
    assert last.role == ROLE_ASSISTANT and last.text.startswith("Passing this to Owlka")
    assert last.payload["event"] == "handed" and last.payload["task_id"].startswith("task-")
    assert saved
    # The task is recorded in the conversation's folder, for the outcome to come back to.
    [rec] = T.tasks(d)
    assert rec["task_id"] == last.payload["task_id"] and rec["asker"] == "Robin" and rec["done"] is False


async def test_with_owlka_closed_it_waits_in_the_outbox_and_is_sent_once_when_owlka_is_back(tmp_path, owlka):
    """MUTATION: drop the outbox write in `hand_to_owlka` -> nothing is waiting and nothing is sent later; red."""
    d = tmp_path / "g"
    d.mkdir()
    m, t, _ = mcp(d, owlka)
    owlka.down = True
    out = await m.call("hand_to_owlka", {"request": "Ship the fix."})
    assert out["isError"] is False and "could not be reached" in out["content"][0]["text"]
    assert "could not be reached" in t.turns[-1].text and "has not started" in t.turns[-1].text
    [w] = T.waiting(d)
    assert w["delivered"] is False and "Ship the fix." in w["title"]
    a = Acts()
    T.round_for(d, client(owlka), a.make())          # still down: nothing said, still waiting
    assert a.said == [] and len(T.waiting(d)) == 1
    owlka.down = False
    T.round_for(d, client(owlka), a.make())
    assert len([p for p in owlka.task_posts if p["prompt"] == "Ship the fix."]) == 1
    assert T.waiting(d) == [] and len(T.tasks(d)) == 1
    assert [p["event"] for _, p in a.said] == ["passed"]
    T.round_for(d, client(owlka), a.make())          # nothing new: nothing said, nothing re-posted
    assert len(a.said) == 1 and len([p for p in owlka.task_posts if p["prompt"] == "Ship the fix."]) == 1


def test_a_hand_off_owlka_took_but_whose_reply_was_lost_opens_no_second_tab(tmp_path, owlka):
    """Owlka took the task, the answer never came back, so the app kept it and sends it again: the retry carries the same
    request id and Owlka answers with the same task. MUTATION: give the outbox retry a fresh request id -> two tasks; red."""
    d = tmp_path / "g"
    owlka.lose_next_task_reply = True
    how, _ = T.hand_to_owlka(d, body(), client(owlka))
    assert how == "outbox" and len(owlka.tasks) == 1
    a = Acts()
    T.round_for(d, client(owlka), a.make())
    assert len(owlka.task_posts) == 2 and len(owlka.tasks) == 1
    assert [r["task_id"] for r in T.tasks(d)] == list(owlka.tasks)
    assert T.waiting(d) == []


async def test_a_paused_owlka_is_said_and_nothing_is_kept_to_start_later(tmp_path, owlka):
    d = tmp_path / "g"
    d.mkdir()
    m, t, _ = mcp(d, owlka)
    owlka.paused = True
    out = await m.call("hand_to_owlka", {"request": "Deploy it."})
    assert out["isError"] is True and "paused" in out["content"][0]["text"]
    assert "paused" in t.turns[-1].text
    assert T.waiting(d) == [] and T.tasks(d) == []


# ---- the way back ----------------------------------------------------------------------------------------------------

def test_each_report_is_said_once_and_the_final_one_ends_the_watch(tmp_path, owlka):
    """MUTATION: skip the `said` bookkeeping -> the progress note is said again on the next round; red."""
    d = tmp_path / "g"
    _, tid = T.hand_to_owlka(d, body(), client(owlka))
    a = Acts()
    T.round_for(d, client(owlka), a.make())
    assert a.said == []                               # working: silence between "passed on" and the outcome
    owlka.report(tid, "progress", "The release is waiting for the user's card in Owlka.")
    T.round_for(d, client(owlka), a.make())
    T.round_for(d, client(owlka), a.make())
    assert [t for t, _ in a.said] == ["The release is waiting for the user's card in Owlka."]
    owlka.report(tid, "done", "Dark mode is merged and live in build 41.")
    T.round_for(d, client(owlka), a.make())
    assert [p["event"] for _, p in a.said] == ["progress", "done"]
    assert a.said[-1][0] == "Dark mode is merged and live in build 41."
    assert a.said[-1][1]["task_id"] == tid
    assert T.tasks(d)[0]["done"] is True
    owlka.down = True                                  # a finished task is never read again
    T.round_for(d, client(owlka), a.make())
    assert len(a.said) == 2


def test_a_tab_owlka_could_not_open_is_said_once(tmp_path, owlka):
    d = tmp_path / "g"
    _, tid = T.hand_to_owlka(d, body(), client(owlka))
    owlka.set_task_state(tid, "not_opened", "could not start a Claude session for the new tab")
    a = Acts()
    T.round_for(d, client(owlka), a.make())
    T.round_for(d, client(owlka), a.make())
    assert [p["event"] for _, p in a.said] == ["not_opened"]
    assert "could not open a tab" in a.said[0][0]


def test_owlka_down_mid_watch_says_nothing_and_loses_nothing(tmp_path, owlka):
    d = tmp_path / "g"
    _, tid = T.hand_to_owlka(d, body(), client(owlka))
    owlka.report(tid, "done", "Done.")
    owlka.down = True
    a = Acts()
    T.round_for(d, client(owlka), a.make())
    assert a.said == []
    owlka.down = False
    T.round_for(d, client(owlka), a.make())
    assert [t for t, _ in a.said] == ["Done."]


async def test_the_services_owlka_watch_posts_the_outcome_into_the_conversation(tmp_path, owlka):
    """The engine's own watch round, not a hand-driven one: the outcome lands in the thread that asked, once, and the
    one-line status shows a hand-off not yet passed on. MUTATION: drop the `owlka_tasks.round_for` call (or the "tasks"
    folder from the round's filter) in `TabService._owlka_round_blocking` -> nothing lands; red."""
    from claude_tab import service as V
    from claude_tab.thread import ThreadStore

    class Svc(V.TabService):
        def gate_base(self):
            return tmp_path / "gates"

        def owlka(self):
            return client(owlka)

    svc = Svc(lambda: None, ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    d = gate.thread_dir(tmp_path / "gates", t.id)
    owlka.down = True
    T.hand_to_owlka(d, T.task_body("Bump the build number.", [], app="Sample App", thread_id=t.id, asker="Alex",
                                   cwd=None), client(owlka))
    assert [w["kind"] for w in svc.owlka_waiting(t.id)] == ["task"]
    owlka.down = False
    await svc.owlka_round()
    [rec] = T.tasks(d)
    owlka.report(rec["task_id"], "done", "Build 42 is on TestFlight for you.")
    await svc.owlka_round()
    await svc.owlka_round()
    texts = [x.text for x in svc.threads.get(t.id).turns]
    assert texts.count("Build 42 is on TestFlight for you.") == 1
    assert any(x.startswith("Owlka has it now") for x in texts)
    assert svc.owlka_waiting(t.id) == []


# ---- where it is offered ---------------------------------------------------------------------------------------------

class NoHandOff(tab_mcp.SessionMcp):
    product = "PrinterPilot"


class NotNow(AppMcp):
    def may_hand_off(self):
        return False


async def test_offered_only_where_the_product_allows_it_and_the_gate_is_told(tmp_path, owlka):
    """No folder named, or the product says no: no tool, no gate marker, and a call is refused without posting."""
    d = tmp_path / "g"
    d.mkdir()
    for cls in (NoHandOff, NotNow):
        m, _, _ = mcp(d, owlka, cls=cls)
        assert tab_mcp.HAND_TO_OWLKA not in [x["name"] for x in m.tools()]
        out = await m.call("hand_to_owlka", {"request": "x"})
        assert out["isError"] is True
    assert owlka.task_posts == []
    gate.allow_hand_off(d, True)
    assert (d / gate.CAN_HAND_OFF).exists()
    gate.allow_hand_off(d, False)
    assert not (d / gate.CAN_HAND_OFF).exists()


async def test_an_attachment_must_be_a_real_file(tmp_path, owlka):
    d = tmp_path / "g"
    d.mkdir()
    m, _, _ = mcp(d, owlka)
    pic = tmp_path / "shot.png"
    pic.write_bytes(b"png")
    out = await m.call("hand_to_owlka", {"request": "Fix this screen.", "attachments": ["/nope/missing.png"]})
    assert out["isError"] is True and owlka.task_posts == []
    out = await m.call("hand_to_owlka", {"request": "Fix this screen.", "attachments": [str(pic)]})
    assert out["isError"] is False and owlka.task_posts[-1]["attachments"] == [str(pic)]


def test_the_system_prompt_names_hand_to_owlka_only_where_the_tab_has_it(tmp_path, owlka):
    """One wording for every product (the engine's). MUTATION: always say "pass it to hand_to_owlka" -> a customer's tab
    is told to call a tool it does not have; red."""
    d = tmp_path / "g"
    d.mkdir()
    m, _, _ = mcp(d, owlka)
    assert "mcp__tab__hand_to_owlka" in m.system_work_note() and "SYSTEM WORK" in m.system_work_note()
    n, _, _ = mcp(d, owlka, cls=NotNow)
    assert "hand_to_owlka" not in n.system_work_note() and "SYSTEM WORK" in n.system_work_note()
