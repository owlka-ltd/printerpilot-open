"""The reference app's STATUS BLOCK, Haiku TAB NAMES, a person's RENAME, and several FILES on one message, in the shared
tab engine.

The chat must be the reference app's ("Working · 4m 48s", "Replied 4m ago", "1 task running (1 agent)", "Opus agent: ...", "Main
agent: Opus 5.5" instead of raw tool output) and "tasks should get Haiku names and everything". Driven through the toy product
of ``test_claude_tab_engine`` (no PrinterPilot code). MUTATION lines say what to break to see each test fail."""
import asyncio
import json

from claude_tab import service as V
from claude_tab import titles as TT
from claude_tab.thread import ThreadStore
from test_claude_tab_engine import Provider, ToySvc, _job_done  # noqa: F401  (fixtures shared with the engine tests)


def _assistant(content, model="claude-opus-5-5", parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"model": model, "content": content}}


def _result_for(call_id, text, parent=None):
    return {"type": "user", "parent_tool_use_id": parent,
            "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": text}]}}


async def _until(pred, timeout=5):
    for _ in range(int(timeout / 0.02)):
        if pred():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition never held")


async def test_a_background_agent_is_running_until_its_notification_and_after_the_reply(tmp_path):
    """The reply lands while a sub-agent it launched into the background still works: the THREAD still says "1 task running
    (1 agent)" with that agent's own model, and only Claude Code's task_notification ends it.
    MUTATION: drop the `is_async_launch_result` branch in `_call_answered` -> agents is 0 after the launch ack, red.
    MUTATION: pop the call on ANY task_notification -> the ordinary Bash call below ends early, red.
    MUTATION: clear `self.calls` in `_end` -> the thread shows nothing running after the reply, red."""
    gate = asyncio.Event()

    async def script(prov, proc, text):
        proc.emit({"type": "system", "subtype": "init", "model": "claude-opus-5-5[1m]"})
        proc.emit(_assistant([{"type": "tool_use", "id": "ag1", "name": "Agent",
                               "input": {"description": "Check the queue screen", "prompt": "...",
                                         "run_in_background": True}}]))
        proc.emit(_assistant([{"type": "text", "text": "looking"}], model="claude-sonnet-5", parent="ag1"))
        proc.emit(_result_for("ag1", "Async agent launched successfully.\nagentId: a1234 (internal ID)"))
        proc.emit(_assistant([{"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "sleep 1"}}]))
        proc.emit({"type": "system", "subtype": "task_notification", "tool_use_id": "b1", "status": "completed"})
        await gate.wait()
        proc.emit(_result_for("b1", "ok"))
        proc.emit(_assistant([{"type": "text", "text": "Started a helper; it will report back."}]))
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(tmp_path)
    t = svc.threads.create()
    try:
        job = svc.start(t, "check the queue screen in the background", prov)
        await _until(lambda: (job.to_dict().get("activity") or {}).get("tasks") == 2)
        a = job.to_dict()["activity"]
        assert a["working"] is True and a["turn_started_at"] == round(job.created, 1)
        assert a["agents"] == 1, "the ordinary call stays running despite a task_notification naming it"
        assert a["agents_detail"][0]["description"] == "Check the queue screen"
        assert a["agents_detail"][0]["model"] == "claude-sonnet-5", "the sub-agent's OWN model"
        assert a["model"] == "claude-opus-5-5", "the main session's model, from its own replies"
        gate.set()
        await _job_done(svc, job)
        live = svc.thread(t.id).to_dict(full=False)["activity"]
        assert live["working"] is False and live["tasks"] == 1 and live["agents"] == 1
        assert live["last_reply_at"] is not None and live["last_sent_at"] is not None
        assert live["last_reply_at"] >= live["last_sent_at"]
        listed = next(x for x in svc.list() if x.id == t.id).to_dict(full=False)["activity"]
        assert listed["agents"] == 1, "the tab strip's summary carries it too"
        prov.procs[0].emit({"type": "system", "subtype": "task_notification", "tool_use_id": "ag1", "status": "completed"})
        await _until(lambda: svc.thread(t.id).to_dict(full=False)["activity"]["tasks"] == 0)
        on_disk = json.loads((tmp_path / "threads" / f"{t.id}.json").read_text())
        assert "activity" not in on_disk, "live facts are never stored"
    finally:
        await svc.shutdown()


async def test_a_synchronous_agent_ends_at_its_result_and_the_process_exit_clears_everything(tmp_path):
    """MUTATION: drop `self.calls = {}` from `_on_exit` -> a dead process still shows a running agent, red."""
    async def script(prov, proc, text):
        proc.emit(_assistant([{"type": "tool_use", "id": "s1", "name": "Task", "input": {"description": "Sync"}},
                              {"type": "tool_use", "id": "bg", "name": "Agent", "input": {"description": "Bg"}}]))
        proc.emit(_result_for("s1", "The answer is 4."))
        proc.emit(_result_for("bg", "Async agent launched successfully."))
        proc.emit(_assistant([{"type": "text", "text": "done"}]))
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(tmp_path)
    t = svc.threads.create()
    try:
        await _job_done(svc, svc.start(t, "go", prov))
        a = svc.thread(t.id).to_dict(full=False)["activity"]
        assert (a["tasks"], a["agents"]) == (1, 1) and a["agents_detail"][0]["description"] == "Bg"
        prov.procs[0].exit(0)
        await _until(lambda: svc.thread(t.id).to_dict(full=False)["activity"]["tasks"] == 0)
    finally:
        await svc.shutdown()


def test_a_tab_with_no_session_still_says_when_it_last_replied(tmp_path):
    """No session in this process (after a restart): the times only. Nothing is reported as zero that is not known.
    MUTATION: return `{}` from `activity_for` when there is no session -> no last_reply_at, red."""
    svc = ToySvc(tmp_path)
    t = svc.threads.create()
    t.say("customer", "hello")
    t.say("assistant", "hi")
    svc.threads.save(t)
    a = svc.thread(t.id).to_dict(full=False)["activity"]
    assert a["last_reply_at"] is not None and a["working"] is False
    assert "tasks" not in a and "model" not in a


class FakeTitler:
    def __init__(self, names):
        self.names, self.calls = list(names), []

    async def title(self, prompts):
        self.calls.append(list(prompts))
        return self.names.pop(0) if self.names else ""


async def test_haiku_names_the_tab_from_the_first_message_and_again_every_third(tmp_path):
    """The reference app's buckets: named after message 1, again at 4, 7, ...; at most once every two
    minutes per tab.
    MUTATION: drop the bucket check in `Namer.due` -> named on every message, red."""
    clock = [1000.0]
    svc = ToySvc(tmp_path)
    svc.namer = TT.Namer(FakeTitler(["Queue Screen Times", "Bed Mesh Check"]), clock=lambda: clock[0])
    t = svc.threads.create()
    for i, words in enumerate(["show time left on the queue", "and the colour", "ok", "now the bed mesh"]):
        t.say("customer", words)
        svc.name_soon(t)
        await asyncio.sleep(0.05)
        clock[0] += 200
        if i == 0:
            assert t.title == "Queue Screen Times" and t.title_bucket == 0
    assert len(svc.namer.titler.calls) == 2 and t.title == "Bed Mesh Check" and t.title_bucket == 1
    assert svc.threads.get(t.id).title == "Bed Mesh Check", "saved"


async def test_a_rename_is_his_for_good(tmp_path):
    """MUTATION: drop the `title_locked` check in `Namer.due` -> Haiku overwrites his name, red.
    MUTATION: don't persist `title_locked` -> after a reload Haiku renames it, red."""
    svc = ToySvc(tmp_path)
    svc.namer = TT.Namer(FakeTitler(["Something Else"] * 5), clock=lambda: 0.0)
    t = svc.threads.create()
    t.say("customer", "first")
    svc.threads.save(t)
    assert svc.rename(t.id, "My bed levelling").title == "My bed levelling"
    again = ThreadStore(tmp_path / "threads").get(t.id)
    assert again.title_locked and again.to_dict(full=False)["title_locked"] is True
    for _ in range(4):
        again.say("customer", "more")
    svc.name_soon(again)
    await asyncio.sleep(0.05)
    assert again.title == "My bed levelling" and svc.namer.titler.calls == []
    svc.rename(t.id, "")
    assert not svc.thread(t.id).title_locked, "clearing his name hands it back to Haiku"


async def test_a_rename_while_haiku_is_thinking_wins(tmp_path):
    """MUTATION: drop the post-await `title_locked` check in `Namer.name` -> Haiku's late answer replaces his, red."""
    release = asyncio.Event()

    class Slow:
        async def title(self, prompts):
            await release.wait()
            return "Haiku Name"

    svc = ToySvc(tmp_path)
    svc.namer = TT.Namer(Slow(), clock=lambda: 0.0)
    t = svc.threads.create()
    t.say("customer", "hello")
    svc.name_soon(t)
    await asyncio.sleep(0.02)
    t.rename("Mine")
    release.set()
    await asyncio.sleep(0.05)
    assert t.title == "Mine"


def test_owlkas_title_parser_refuses_prose_before_cutting_it():
    """MUTATION: truncate before `is_title_shaped` -> the apology becomes a 60-character 'title', red."""
    assert TT.parse_title('Title: "Queue Screen Times"\n') == "Queue Screen Times"
    assert TT.parse_title("Could you share the content of the file you mean?") == ""
    assert TT.parse_title("I am sorry but I cannot do that because the messages are data to be summarised") == ""
    p = TT.build_title_prompt([f"m{i}" for i in range(12)])
    assert "Earlier messages (context only):\n- m0" in p and "Most recent messages (title these):\n- m4" in p
    assert TT.DATA_NOT_INSTRUCTIONS in TT.build_title_prompt(["one"])


def test_the_default_titler_never_runs_under_a_test(tmp_path, monkeypatch):
    """A test run must never spend the subscription. MUTATION: drop the PYTEST_CURRENT_TEST guard, red."""
    spawned = []
    monkeypatch.setattr(asyncio, "ensure_future", lambda c: spawned.append(c) or c.close())
    svc = ToySvc(tmp_path)
    t = svc.threads.create()
    t.say("customer", "hello")
    svc.name_soon(t)
    assert spawned == []


async def test_several_files_on_one_message_reach_the_tab_and_the_saved_message(tmp_path):
    """MUTATION: keep only the first file in `customer_payload` -> attached_files missing, red.
    MUTATION: drop ALL_FILES from `message_for` -> the tab is told of one file only, red."""
    async def script(prov, proc, text):
        proc.emit(_assistant([{"type": "text", "text": "seen"}]))
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(tmp_path)
    t = svc.threads.create()
    files = [{"attachment_id": "a1", "name": "one.jpg"}, {"attachment_id": "a2", "name": "two.jpg"}]
    try:
        await _job_done(svc, svc.start(t, "look at these", prov, attached_file=V.bundle_files(files)))
        p = svc.thread(t.id).turns[0].payload
        assert p["attached_file"] == files[0] and p["attached_files"] == files
        assert '"attached_files":[{"attachment_id":"a1"' in prov.messages[0][1]
        one = V.bundle_files(files[:1])
        assert V.ALL_FILES not in one and V.files_of(one) == (files[0], [files[0]])
    finally:
        await svc.shutdown()


def test_one_photo_sent_as_file_and_in_files_is_kept_once():
    """The shared composer sends its first file as `file` AND inside `files`; the server joins them. The user saw every photo drawn
    twice. MUTATION: drop the `seen` check in `bundle_files` -> the photo is bundled twice, red."""
    a = {"attachment_id": "a1", "name": "photo.jpg", "kind": "image"}
    b = {"attachment_id": "a2", "name": "photo.jpg", "kind": "image"}
    one = V.bundle_files([a, dict(a)])
    assert one == a and V.ALL_FILES not in one                       # one photo, not a bundle of two copies
    two = V.bundle_files([a, dict(a), b, dict(b)])
    assert two[V.ALL_FILES] == [a, b]                                # order kept, each once
    p = {"path": "/x/model.gcode"}
    assert V.bundle_files([p, dict(p)]) == p                         # a path is one file too
    assert V.bundle_files([{"name": "x"}, {"name": "x"}])[V.ALL_FILES] == [{"name": "x"}, {"name": "x"}]  # no id: kept


async def test_a_plain_call_never_answered_does_not_outlive_its_turn(tmp_path):
    """An interrupt can end a turn without a result for the call it cut off: that call is not "running" afterwards. A
    background sub-agent still is. MUTATION: drop the `calls` filter in `_end` -> "1 task running" stays for good, red."""
    async def script(prov, proc, text):
        proc.emit(_assistant([{"type": "tool_use", "id": "b9", "name": "Bash", "input": {"command": "sleep 99"}},
                              {"type": "tool_use", "id": "bg", "name": "Agent", "input": {"description": "Bg"}}]))
        proc.emit(_result_for("bg", "Async agent launched successfully."))
        proc.emit(_assistant([{"type": "text", "text": "stopped"}]))
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(tmp_path)
    t = svc.threads.create()
    try:
        await _job_done(svc, svc.start(t, "go", prov))
        a = svc.thread(t.id).to_dict(full=False)["activity"]
        assert (a["tasks"], a["agents"]) == (1, 1)
    finally:
        await svc.shutdown()


def test_a_tab_starts_on_owlkas_model_not_the_hubs_default(tmp_path, monkeypatch):
    """Exact the reference app parity. A PrinterPilot chat tab starts on the model in the reference app's settings (Opus), never on
    the hub's Sonnet default for its one-off AI jobs. MUTATION: drop `ClaudeSession.__init__`'s model line in
    printerpilot_hub/chat/session.py -> the tab runs the provider's Sonnet, red. MUTATION: return "sonnet" from the fallback in
    `owlka_default_model` -> the no-the reference app case is red."""
    import json as _json
    from types import SimpleNamespace
    from claude_tab import llm
    from printerpilot_hub.chat import session as pps
    from printerpilot_hub.llm.providers import claude_cli

    owlka = tmp_path / "owlka"
    owlka.mkdir()
    (owlka / "settings.json").write_text(_json.dumps({"model": "opus[1m]"}))
    monkeypatch.setattr(llm, "OWLKA_CONFIG_DIR", owlka)
    monkeypatch.setattr(claude_cli, "_chosen_config_dir", None)
    s = pps.ClaudeSession.__new__(pps.ClaudeSession)
    monkeypatch.setattr(pps._tab.ClaudeSession, "__init__", lambda self, *a, **k: setattr(self, "model", "claude-sonnet-5-5"))
    pps.ClaudeSession.__init__(s, None, SimpleNamespace(id="t"), SimpleNamespace(model="claude-sonnet-5-5"), None, None, "")
    assert s.model == "opus[1m]"
    monkeypatch.setattr(llm, "OWLKA_CONFIG_DIR", tmp_path / "nowhere")
    assert llm.owlka_default_model() == "opus"
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    (chosen / "settings.json").write_text(_json.dumps({"model": "opus"}))
    assert llm.owlka_default_model(str(chosen)) == "opus", "the sign-in folder the tab runs in comes first"
