"""Starting a print from a conversation: PROTECTED, not banned.

THE PROPERTY, in one sentence: a chat that wants a print started produces a PROPOSAL for the app's own start
screen, and nothing about that reaches a printer; a raw start line typed into `gcode` is turned into the same
proposal and is never sent.

THREAT MODEL: accidents (a model starting the wrong file, or typing a start line by habit), not an adversary.
NOTHING HERE TOUCHES A REAL PRINTER: the driver is `FakeDriver`, which records what it was sent in `.sent`.
"""
import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.chat import printer_tools, start_tool
from printerpilot_hub.chat.runner import SYSTEM, allowlist_note
from printerpilot_hub.chat.tools import ChatToolContext
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager

from fakes import FakeDriver, ManagedFake


class StartableFake(FakeDriver):
    def __init__(self, *a, files=None, **k):
        super().__init__(*a, **k)
        self.files = files if files is not None else [
            {"path": "dragon.gcode", "name": "dragon.gcode"},
            {"path": "sub/Owl.gcode", "name": "Owl.gcode"}]
        self.list_error = None

    async def list_files(self):
        if self.list_error:
            raise self.list_error
        return list(self.files)


class FakeLibrary:
    def __init__(self, models):
        self.models = models

    def list_models(self):
        return list(self.models)


def ctx_for(driver, library=None):
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    pid = driver.identity["id"]
    mgr.entries[pid] = {**driver.identity, "host": "fake.local"}
    mgr.drivers[pid] = driver
    mgr.connected.add(pid)
    ex = Executor(mgr.get_driver, AuditLog(), kill_switch=lambda: False)
    return ChatToolContext(printers=mgr, executor=ex, library=library)


async def propose(driver, file, library=None):
    return await start_tool.propose_start(ctx_for(driver, library), "sv08-max", file)


# ---- the proposal --------------------------------------------------------------------------------------
async def test_a_start_is_proposed_for_the_customer_and_nothing_is_sent():
    """MUTATION: have `propose_start` call `ctx.executor.execute` -> `d.sent` is no longer empty.
    MUTATION 2: drop the `proposal=` argument -> no card reaches the customer and this fails."""
    d = StartableFake(state="idle")
    res = await propose(d, "dragon.gcode")
    assert res.ok is True and d.sent == []
    p = res.proposal
    assert p["kind"] == "start" and p["action"] == "start" and p["printer_id"] == "sv08-max"
    assert p["args"] == {"file": "dragon.gcode"}, "only the file: no line, no mapping, no token"
    assert p["state"] == "idle", "the state the HUB read, so a changed printer is a 409 on the phone"
    assert "dragon.gcode" in p["title"] and "dragon.gcode" in p["what_happens"]
    assert "nothing starts until you confirm" in p["why_risky"].lower()


@pytest.mark.parametrize("state", ["idle", "complete", "cancelled"])
async def test_a_free_printer_can_be_proposed_for(state):
    res = await propose(StartableFake(state=state), "dragon.gcode")
    assert res.proposal is not None and res.proposal["state"] == state


@pytest.mark.parametrize("state", ["printing", "paused", "error", "offline"])
async def test_a_busy_printer_gets_no_proposal(state):
    """State-bound at the source. MUTATION: delete the `FREE_STATES` check -> these four get a card."""
    d = StartableFake(state=state)
    res = await propose(d, "dragon.gcode")
    assert res.ok is False and res.proposal is None and d.sent == []
    assert state in res.message and "Nothing was sent" in res.message


async def test_the_file_is_found_by_name_or_path_ignoring_case_and_the_path_is_what_is_proposed():
    res = await propose(StartableFake(state="idle"), "OWL.GCODE")
    assert res.proposal["args"] == {"file": "sub/Owl.gcode"}


async def test_two_files_with_one_name_are_asked_about_not_guessed():
    d = StartableFake(state="idle", files=[{"path": "a/x.gcode", "name": "x.gcode"},
                                           {"path": "b/x.gcode", "name": "x.gcode"}])
    res = await propose(d, "x.gcode")
    assert res.proposal is None and "a/x.gcode" in res.message and "b/x.gcode" in res.message


async def test_a_file_that_is_not_there_is_said_plainly():
    res = await propose(StartableFake(state="idle"), "nothing.gcode")
    assert res.ok is False and res.proposal is None and "no file called" in res.message


async def test_a_printer_that_cannot_start_gets_no_proposal():
    res = await propose(StartableFake(state="idle", caps=["status", "files"]), "dragon.gcode")
    assert res.ok is False and res.proposal is None


async def test_a_model_in_the_library_needs_preparing_and_is_not_sliced():
    """NEVER SLICE UNASKED. The proposal is kind `prepare`, names the Library item, and carries no start.
    MUTATION: make the Library branch return a `start` proposal -> the kind assertion fails."""
    lib = FakeLibrary([{"id": "m1", "name": "Owl", "path": "/lib/owl.3mf"}])
    d = StartableFake(state="idle")
    res = await propose(d, "Owl.3mf", library=lib)
    p = res.proposal
    assert p["kind"] == "prepare" and p["library_id"] == "m1" and p["action"] == "prepare"
    assert p["args"] == {} and d.sent == []
    assert "prepar" in p["what_happens"].lower() and "prepar" in res.message.lower()


async def test_a_printer_file_wins_over_a_library_model_of_the_same_name():
    lib = FakeLibrary([{"id": "m1", "name": "dragon", "path": "/lib/dragon.3mf"}])
    res = await propose(StartableFake(state="idle"), "dragon.gcode", library=lib)
    assert res.proposal["kind"] == "start"


async def test_an_unreadable_library_does_not_break_the_answer():
    class Broken:
        def list_models(self):
            raise RuntimeError("damaged")
    res = await propose(StartableFake(state="idle"), "nope.3mf", library=Broken())
    assert res.ok is False and "no file called" in res.message


async def test_a_listing_failure_is_reported_not_swallowed():
    d = StartableFake(state="idle")
    d.list_error = DriverError("boom")
    res = await propose(d, "dragon.gcode")
    assert res.proposal is None and "could not list" in res.message


# ---- raw start lines never go straight to the printer ----------------------------------------------------
@pytest.mark.parametrize("action,args,file", [
    ("start", {"file": "dragon.gcode"}, "dragon.gcode"),
    ("gcode", {"line": "SDCARD_PRINT_FILE FILENAME=dragon.gcode"}, "dragon.gcode"),
    ("gcode", {"line": "sdcard_print_file filename=\"dragon.gcode\""}, "dragon.gcode"),
    ("gcode", {"line": 'SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="dragon.gcode" MAP_TABLE="[[0,1]]"'},
     "dragon.gcode"),
    ("gcode", {"line": "HTTP_PRINT_START FILE=dragon.gcode"}, "dragon.gcode"),
    ("gcode", {"line": "M117 hi\nM23 dragon.gcode\nM24"}, "dragon.gcode"),
])
async def test_a_start_typed_into_chat_becomes_the_proposal_and_never_reaches_the_printer(action, args, file):
    """MUTATION: delete the routing block at the top of `_printer_command` -> `start` hits the raw-refusal
    path, so `res.proposal` is None and this fails. MUTATION 2: route to `ctx.executor.execute` instead of
    `propose_start` -> `d.sent` is not empty."""
    d = StartableFake(state="idle")
    res = await printer_tools._printer_command(ctx_for(d), {"printer_id": "sv08-max", "action": action,
                                                            "args": args})
    assert d.sent == [], f"{action} {args} reached the printer"
    assert res.proposal is not None and res.proposal["kind"] == "start"
    assert res.proposal["args"] == {"file": file}, "the raw line must not travel in the proposal"
    assert "never" in res.message.lower() and "directly" in res.message.lower()


@pytest.mark.parametrize("line", ["SDCARD_PRINT_FILE", "M24", "PRINT_START", "START_PRINT", "BAMBU_PROJECT_FILE"])
async def test_a_start_word_with_no_file_is_steered_in_words_and_sent_nowhere(line):
    """No file can be read off the line, so there is nothing to propose; the model is told what to do instead.
    MUTATION: reword START_NOTE to drop `propose_print_start` -> the steer assertion fails."""
    d = StartableFake(state="idle")
    res = await printer_tools._printer_command(ctx_for(d), {"printer_id": "sv08-max", "action": "gcode",
                                                            "args": {"line": line}})
    assert res.ok is False and res.proposal is None and d.sent == []
    assert "propose_print_start" in res.message and "Nothing was sent" in res.message


async def test_a_start_with_no_file_is_steered():
    d = StartableFake(state="idle")
    res = await printer_tools._printer_command(ctx_for(d), {"printer_id": "sv08-max", "action": "start",
                                                            "args": {}})
    assert res.ok is False and res.proposal is None and d.sent == []
    assert "propose_print_start" in res.message


@pytest.mark.parametrize("action,args", [("start", {"file": "dragon.gcode"}),
                                         ("gcode", {"line": "SDCARD_PRINT_FILE FILENAME=dragon.gcode"})])
async def test_a_typed_start_on_a_busy_printer_is_no_proposal_and_no_send(action, args):
    d = StartableFake(state="printing")
    res = await printer_tools._printer_command(ctx_for(d), {"printer_id": "sv08-max", "action": action,
                                                            "args": args})
    assert d.sent == [] and res.proposal is None and res.ok is False


def test_forbidden_reason_still_refuses_a_raw_start_if_the_routing_is_bypassed():
    """The backstop: whatever calls `forbidden_reason` directly still gets a refusal for a raw start, and the
    refusal points at the door rather than slamming it. MUTATION: remove `STEERED_ACTIONS` handling -> None."""
    why = printer_tools.forbidden_reason("start", {"file": "x"})
    assert why is not None and "propose_print_start" in why
    why = printer_tools.forbidden_reason("gcode", {"line": "M24"})
    assert why is not None and "propose_print_start" in why


# ---- what the model is told -----------------------------------------------------------------------------
def test_the_model_is_told_it_can_propose_a_start_and_how():
    """MUTATION: put the old `cannot start a print` wording back, or delete the paragraph -> fails."""
    assert "propose_print_start" in SYSTEM and "YOU CAN HELP START A PRINT" in SYSTEM
    assert "cannot start" not in SYSTEM.lower()
    note = allowlist_note("idle")
    assert "propose_print_start" in note["to_start_a_print"]
    assert "start" not in note["actions_i_may_attempt"], "printer_command is not the door for a start"
    assert "start" not in note["always_needs_the_customers_yes"], "start is protected, not banned"


def test_the_start_tool_is_registered_and_reaches_no_printer_by_itself():
    """(Other test modules clear the process-wide registry, so this reads the tool itself and the import that
    registers it, not the registry's current contents.) MUTATION: delete the import from `chat/__init__.py`
    -> the model is never offered the tool and this fails."""
    from pathlib import Path
    import printerpilot_hub.chat as chat_pkg
    tool = start_tool.PROPOSE_PRINT_START
    assert tool.name == "propose_print_start" and tool.writes is False
    assert set(tool.input_schema["required"]) == {"printer_id", "file"}
    assert "start_tool" in (Path(chat_pkg.__file__)).read_text()
