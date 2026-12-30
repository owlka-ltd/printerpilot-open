"""Chat can put a model on a queue or a list, and that is all it can do with them: nothing is started.

MUTATION lines say what to break to see each test fail."""
from pathlib import Path

from printerpilot_hub.chat.lineup_tool import ADD_TO_LIST, ADD_TO_QUEUE
from printerpilot_hub.chat.tools import ChatToolContext
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.lists import ListStore
from printerpilot_hub.print_queue import QueueStore


class Printers:
    entries = {"sv": {"name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max"}}


class NoExecutor:
    async def execute(self, *a, **k):
        raise AssertionError("a queue/list tool must never reach the executor")


def ctx(tmp_path):
    lib = LibraryStore(root=tmp_path / "lib", folder=tmp_path / "folder")
    q = QueueStore(tmp_path / "q.json", tmp_path / "qf")
    q.ensure_defaults([("sv", "SV08 Max")])
    return ChatToolContext(printers=Printers(), executor=NoExecutor(), library=lib, queue=q,
                           lists=ListStore(tmp_path / "l.json")), lib, q


def model(lib, tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"; printer_model = SV08 Max\nG1 X1\n" if name.endswith(".gcode") else b"solid\nendsolid\n")
    return lib.register("c-" + name, p, "in_place", name=Path(name).stem)


def test_both_tools_are_registered():
    """Asked in a FRESH interpreter: other chat tests empty the process-wide registry with `_forget_extras()`.
    MUTATION: drop the `lineup_tool` import from `chat/__init__.py`."""
    import subprocess
    import sys
    code = ("import printerpilot_hub.chat; from printerpilot_hub.chat.tools import registered_extras; "
            "print(sorted(t.name for t in registered_extras()))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert "'add_to_list'" in out and "'add_to_queue'" in out, out
    assert not ADD_TO_QUEUE.writes and not ADD_TO_LIST.writes, "neither reaches a printer"


async def test_chat_adds_a_model_to_a_named_queue_as_needs_preparing(tmp_path):
    c, lib, q = ctx(tmp_path)
    model(lib, tmp_path, "Dragon.stl")
    r = await ADD_TO_QUEUE.run(c, {"model": "dragon", "queue": "SV08 Max"})
    assert r.ok and "SV08 Max" in r.message and "Nothing was started" in r.message
    assert [(e["kind"], e["name"]) for e in q.entries()] == [("model", "Dragon")]


async def test_chat_adds_gcode_to_a_printer_queue_ready_to_start(tmp_path):
    c, lib, q = ctx(tmp_path)
    model(lib, tmp_path, "Owl.gcode")
    r = await ADD_TO_QUEUE.run(c, {"model": "Owl", "queue": "SV08 Max"})
    assert r.ok and q.entries()[0]["kind"] == "file"
    r = await ADD_TO_QUEUE.run(c, {"model": "Owl"})
    assert not r.ok and "which printer" in r.message, "G-code to All printers needs a machine named"


async def test_chat_asks_rather_than_guesses(tmp_path):
    """MUTATION: take the first of several matches."""
    c, lib, q = ctx(tmp_path)
    model(lib, tmp_path, "Dragon Head.stl")
    model(lib, tmp_path, "Dragon Tail.stl")
    r = await ADD_TO_QUEUE.run(c, {"model": "dragon"})
    assert not r.ok and "Several" in r.message and q.entries() == []
    r = await ADD_TO_QUEUE.run(c, {"model": "Dragon Head", "queue": "Nope"})
    assert not r.ok and "no queue called" in r.message


async def test_chat_adds_to_the_default_list_or_a_named_one(tmp_path):
    c, lib, _ = ctx(tmp_path)
    model(lib, tmp_path, "Dragon.stl")
    r = await ADD_TO_LIST.run(c, {"model": "Dragon"})
    assert r.ok and "To print" in r.message
    again = await ADD_TO_LIST.run(c, {"model": "Dragon"})
    assert again.ok and "already" in again.message
    c.lists.create("Gifts")
    r = await ADD_TO_LIST.run(c, {"url": "https://makerworld.com/en/models/9", "title": "Dragon", "list": "gifts"})
    assert r.ok and "Gifts" in r.message
