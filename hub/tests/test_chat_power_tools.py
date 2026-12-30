"""Phase 2 chat tools: folder files, MakerWorld/Printables, slicing, CAD. None reaches a printer; none overwrites.

MUTATION lines say what to break to see each test fail."""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from printerpilot_hub import paths
from printerpilot_hub.chat import cad_tool, folder_tool, sites_tool, slice_tool
from printerpilot_hub.chat.tools import ChatToolContext
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.print_queue import QueueStore
from printerpilot_hub.sites.service import FetchViaClient
from printerpilot_hub.slicer.service import RequestError

NEW_MODULES = (cad_tool, folder_tool, sites_tool, slice_tool)


class Printers:
    entries = {"sv": {"id": "sv", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol", "model": "SV08 MAX",
                      "shape": "corexy_enclosed"}}


def _fixture_profiles(tmp_path):
    from adapt_helpers import add_vendors
    from slicer_helpers import make_profiles
    from printerpilot_hub.slicer.profiles import ProfileStore
    root = make_profiles(tmp_path / "profiles")
    add_vendors(root)
    return ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})


class NoExecutor:
    def __getattr__(self, name):
        raise AssertionError(f"a Phase 2 chat tool reached the executor ({name})")


def ctx(tmp_path, **kw):
    base = dict(printers=Printers(), executor=NoExecutor())
    base.update(kw)
    return ChatToolContext(**base)


def root() -> Path:
    r = paths.printerpilot_folder()
    r.mkdir(parents=True, exist_ok=True)
    return r


# ---- registration and the no-printer property -------------------------------------------------------------------

def test_every_new_tool_is_registered_in_a_fresh_interpreter():
    """MUTATION: drop any of the four imports from `chat/__init__.py`."""
    code = ("import printerpilot_hub.chat; from printerpilot_hub.chat.tools import registered_extras; "
            "print(sorted(t.name for t in registered_extras()))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    for name in ("search_models", "find_model_details", "add_model_to_library", "list_library", "slice_model",
                 "slice_status", "design_part", "revise_design", "list_designs", "list_folder", "read_folder_file",
                 "write_folder_file", "copy_in_folder", "move_in_folder", "make_folder"):
        assert f"'{name}'" in out, name


def test_no_new_tool_can_reach_a_printer():
    """The modules import no driver and never read the executor; every tool registers writes=False.
    MUTATION: add `ctx.executor` to any of the four modules, or `writes=True` to any tool."""
    import ast
    for mod in NEW_MODULES:
        tree = ast.parse(Path(mod.__file__).read_text())
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert "executor" not in attrs, mod.__name__
        imported = {(n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not any("drivers" in m for m in imported), mod.__name__
    for mod in NEW_MODULES:
        for v in vars(mod).values():
            if type(v).__name__ == "ChatTool":
                assert v.writes is False, v.name


# ---- folder -----------------------------------------------------------------------------------------------------

async def test_write_never_overwrites(tmp_path):
    """MUTATION: drop O_EXCL from `_write`."""
    (root() / "notes.txt").write_text("original")
    r = await folder_tool.WRITE_FOLDER_FILE.run(ctx(tmp_path), {"path": "notes.txt", "text": "new"})
    assert not r.ok and "never overwrite" in r.message
    assert (root() / "notes.txt").read_text() == "original"
    r = await folder_tool.WRITE_FOLDER_FILE.run(ctx(tmp_path), {"path": "Sub/new.txt", "text": "hi"})
    assert r.ok and (root() / "Sub" / "new.txt").read_text() == "hi"


async def test_paths_outside_the_folder_are_refused(tmp_path):
    """`..`, an absolute path elsewhere and a symlink pointing out are all refused.
    MUTATION: make `_inside` return `target` without the containment check."""
    outside = tmp_path / "secret.txt"
    outside.write_text("private")
    (root() / "link").symlink_to(tmp_path)
    for p in ("../secret.txt", str(outside), "link/secret.txt"):
        r = await folder_tool.READ_FOLDER_FILE.run(ctx(tmp_path), {"path": p})
        assert not r.ok and "outside the PrinterPilot folder" in r.message, p
    r = await folder_tool.WRITE_FOLDER_FILE.run(ctx(tmp_path), {"path": "../escape.txt", "text": "x"})
    assert not r.ok and not (tmp_path / "escape.txt").exists()


async def test_move_copies_first_and_keeps_the_original_in_the_trash(tmp_path):
    """MUTATION: replace `_move`'s body with `shutil.move(src, dst)` -- the original then never reaches the Trash."""
    (root() / "a.stl").write_bytes(b"solid a\nendsolid\n")
    r = await folder_tool.MOVE_IN_FOLDER.run(ctx(tmp_path), {"source": "a.stl", "destination": "Parts/b.stl"})
    assert r.ok, r.message
    assert (root() / "Parts" / "b.stl").read_bytes() == b"solid a\nendsolid\n"
    assert not (root() / "a.stl").exists()
    assert (paths.trash_dir() / "a.stl").read_bytes() == b"solid a\nendsolid\n"


async def test_move_and_copy_refuse_an_existing_destination(tmp_path):
    """MUTATION: drop the `dst.exists()` refusal in `_copy_into_place`."""
    (root() / "a.txt").write_text("A")
    (root() / "b.txt").write_text("B")
    for tool in (folder_tool.MOVE_IN_FOLDER, folder_tool.COPY_IN_FOLDER):
        r = await tool.run(ctx(tmp_path), {"source": "a.txt", "destination": "b.txt"})
        assert not r.ok and "never overwrite" in r.message
    assert (root() / "a.txt").read_text() == "A" and (root() / "b.txt").read_text() == "B"
    assert not paths.trash_dir().exists() or not any(paths.trash_dir().iterdir())


async def test_into_a_folder_keeps_the_name_and_binary_is_not_read(tmp_path):
    (root() / "Box").mkdir()
    (root() / "m.3mf").write_bytes(b"PK\x03\x04\x00\x00binary")
    r = await folder_tool.COPY_IN_FOLDER.run(ctx(tmp_path), {"source": "m.3mf", "destination": "Box"})
    assert r.ok and (root() / "Box" / "m.3mf").exists() and (root() / "m.3mf").exists()
    r = await folder_tool.READ_FOLDER_FILE.run(ctx(tmp_path), {"path": "m.3mf"})
    assert not r.ok and "binary" in r.message
    r = await folder_tool.LIST_FOLDER.run(ctx(tmp_path), {})
    assert r.ok and {i["name"] for i in r.data["items"]} >= {"Box", "m.3mf"}


# ---- sites ------------------------------------------------------------------------------------------------------

class FakeSites:
    def __init__(self, fail_site=None, add_raises=None):
        self.fail_site, self.add_raises, self.added = fail_site, add_raises, []

    def site_ids(self):
        return ("makerworld", "printables", "thingiverse", "myminifactory")

    async def models(self, site, q):
        if site == self.fail_site:
            raise ConnectionError(f"{site} is down")
        return {"items": [{"site": site, "id": "1", "title": f"{q['q']} on {site}", "url": "u",
                           "designer": {"name": "D"}}]}

    async def add(self, site, mid, body, lib):
        if self.add_raises:
            raise self.add_raises
        self.added.append((site, mid, body))
        return {"id": "lib1", "name": "Benchy", "path": "/x/benchy.stl"}, True


async def test_search_still_answers_when_one_site_is_down(tmp_path):
    """MUTATION: let the per-site exception propagate out of `_search`."""
    r = await sites_tool.SEARCH_MODELS.run(ctx(tmp_path, sites=FakeSites(fail_site="makerworld")), {"query": "benchy"})
    assert r.ok and "makerworld" not in r.data["results"] and "printables" in r.data["results"]
    assert "makerworld: could not be reached" in r.message


async def test_makerworld_needing_the_app_is_said_not_faked(tmp_path):
    fv = FetchViaClient("makerworld", "GET", "/p", "download", "MakerWorld downloads need your sign-in.", "https://mw/1")
    r = await sites_tool.ADD_MODEL.run(ctx(tmp_path, sites=FakeSites(add_raises=fv), library=object()),
                                       {"site": "makerworld", "model_id": "1", "profile_id": "9"})
    assert not r.ok and "https://mw/1" in r.message and r.data["open_in_app"] == "https://mw/1"


async def test_add_passes_the_chosen_file_and_says_nothing_was_sliced(tmp_path):
    s = FakeSites()
    r = await sites_tool.ADD_MODEL.run(ctx(tmp_path, sites=s, library=object()),
                                       {"site": "printables", "model_id": "42", "file_id": "stl:7"})
    assert r.ok and s.added == [("printables", "42", {"file_id": "stl:7"})]
    assert "Nothing was sliced or sent" in r.message


# ---- slicing ----------------------------------------------------------------------------------------------------

class FakeSlicer:
    def __init__(self, tmp_path, raise_=None, state="done"):
        self.tmp, self.raise_, self.state, self.bodies, self.jobs = tmp_path, raise_, state, [], {}
        self._profiles = _fixture_profiles(tmp_path)

    def profiles(self):
        return self._profiles

    def profiles_for(self, printer):
        return self._profiles

    def presets_for(self, printer):
        return self._profiles.presets_for(printer)

    async def submit(self, body, printer=None, owned=None):
        self.bodies.append(body)
        if self.raise_:
            raise self.raise_
        g = self.tmp / "out.gcode"
        g.write_text("; sliced\nG1 X1\n")
        res = SimpleNamespace(ok=True, gcode_path=str(g),
                              to_dict=lambda: {"predicted_time_s": 3720, "filament_g": 12.5, "plate_count": 1})
        job = SimpleNamespace(id="j1", state=self.state, result=res, summary={"model": "cube.stl"}, warnings=[],
                              limit_fixes=[], plan=None, message="")
        self.jobs[job.id] = job
        return job


def _cube():
    p = root() / "cube.stl"
    p.write_bytes(b"solid c\nendsolid\n")
    return p


async def test_slice_keeps_gcode_without_overwriting_and_queues_without_starting(tmp_path):
    """MUTATION: drop free_name (write straight to the plain name); or drop the queue.add call.
    ("xb" is a backstop for a same-moment race that free_name cannot see, and is not what this test pins.)"""
    _cube()
    sliced = root() / "Sliced"
    sliced.mkdir()
    (sliced / "cube - SV08 Max.gcode").write_text("EARLIER")
    q = QueueStore(tmp_path / "q.json", tmp_path / "qf")
    c = ctx(tmp_path, slicer=FakeSlicer(tmp_path), queue=q)
    r = await slice_tool.SLICE_MODEL.run(c, {"model": "cube.stl", "printer_id": "sv", "add_to_queue": True})
    assert r.ok, r.message
    assert "1 h 2 min" in r.message and "Nothing was sent to the printer" in r.message
    assert (sliced / "cube - SV08 Max.gcode").read_text() == "EARLIER"
    assert (sliced / "cube - SV08 Max 2.gcode").read_text().startswith("; sliced")
    [e] = q.entries()
    assert e["kind"] == "file" and e["prepared_for"]["printer_id"] == "sv"


async def test_setting_changes_go_through_the_confirmation_gate_not_raw_overrides(tmp_path):
    """A change is a PROPOSAL so `submit`'s safety confirmation applies; a gated one comes back as a question.
    MUTATION: send args["changes"] as body["overrides"]."""
    _cube()
    err = RequestError(422, "Some changes need your yes first, so nothing was sliced.", "Send confirmed.",
                       needs_confirmation=[{"key": "nozzle_temperature", "to": 300}])
    s = FakeSlicer(tmp_path, raise_=err)
    r = await slice_tool.SLICE_MODEL.run(ctx(tmp_path, slicer=s), {
        "model": "cube.stl", "printer_id": "sv", "changes": [{"key": "nozzle_temperature", "value": 300, "why": "x"}]})
    assert "overrides" not in s.bodies[0] and s.bodies[0]["proposals"][0]["key"] == "nozzle_temperature"
    assert not r.ok and "confirmed" in r.message and r.data["needs_confirmation"]


async def test_slice_refuses_a_model_outside_the_folder_and_library(tmp_path):
    """MUTATION: drop the `root in cand.parents or ... lib_paths` check in `_model_path`."""
    stray = tmp_path / "stray.stl"
    stray.write_bytes(b"solid s\nendsolid\n")
    s = FakeSlicer(tmp_path)
    lib = LibraryStore(root=tmp_path / "lib", folder=root())
    r = await slice_tool.SLICE_MODEL.run(ctx(tmp_path, slicer=s, library=lib), {"model": str(stray), "printer_id": "sv"})
    assert not r.ok and "will not slice" in r.message and s.bodies == []


async def test_slice_uses_the_presets_make_would_pick_for_the_printer(tmp_path):
    """The real profile choice (`adapt.plan.resolve_target` + `choose_filament`) against a fixture library: before this,
    a live slice failed with "Missing preset name(s): machine, process, filament".
    MUTATION: drop the `_choose_presets` call in `_slice`."""
    _cube()
    s = FakeSlicer(tmp_path)
    r = await slice_tool.SLICE_MODEL.run(ctx(tmp_path, slicer=s), {"model": "cube.stl", "printer_id": "sv"})
    assert r.ok, r.message
    body = s.bodies[0]
    assert body["vendor"] == "Sovol" and "SV08" in body["machine"] and body["process"] and body["filament"]
    assert "PLA" in body["filament"][0], "an STL says nothing about filament; PLA is Make's default too"


async def test_a_printer_with_no_profiles_is_told_not_sliced(tmp_path):
    _cube()

    class Unknown(Printers):
        entries = {"x": {"id": "x", "name": "Mystery", "brand": "Nobody", "model": "Nothing"}}
    s = FakeSlicer(tmp_path)
    r = await slice_tool.SLICE_MODEL.run(ctx(tmp_path, slicer=s, printers=Unknown()), {"model": "cube.stl", "printer_id": "x"})
    assert not r.ok and "profiles for Mystery" in r.message and s.bodies == []


async def test_a_failed_slice_says_orcas_own_reason(tmp_path):
    """MUTATION: read only error["reason"] in `_finish` (SliceError.to_dict uses "message")."""
    _cube()
    s = FakeSlicer(tmp_path)
    job = SimpleNamespace(id="j", state="failed", warnings=[], limit_fixes=[], plan=None, message="", summary={},
                          result=SimpleNamespace(ok=False, gcode_path=None,
                                                 to_dict=lambda: {"error": {"message": "Orca: model is empty"}}))
    r = await slice_tool._finish(ctx(tmp_path, slicer=s), job, root() / "cube.stl", "sv", False)
    assert not r.ok and "Orca: model is empty" in r.message


async def test_slice_needs_a_known_printer(tmp_path):
    _cube()
    r = await slice_tool.SLICE_MODEL.run(ctx(tmp_path, slicer=FakeSlicer(tmp_path)), {"model": "cube.stl", "printer_id": "x"})
    assert not r.ok and "sv" in r.message


# ---- CAD --------------------------------------------------------------------------------------------------------

class FakeCad:
    def __init__(self):
        self.revised = []

    def bed_for(self, entry):
        return None, None

    async def create_ai_design(self, part, req, info, entry):
        return {"design": "d1", "name": "Hook"}

    def last_printer(self, did, rev):
        return "sv"

    async def revise(self, did, body, entry, provider):
        self.revised.append((did, body, entry["id"], provider))
        return {"changed": True, "design": did, "revision": "r2"}

    def list_designs(self):
        return [{"id": "d1", "name": "Hook"}]


async def test_a_catalogue_substitute_is_announced_first(tmp_path, monkeypatch):
    """MUTATION: build the message from a fixed "Designed it" for every route."""
    from printerpilot_hub.ask import make as ask_make

    async def fake_make(provider, cad, request, **kw):
        return ask_make.MakeOutcome(True, "catalogue", "This is NOT the thing you described: a hook.", part=object())
    monkeypatch.setattr(ask_make, "make_part", fake_make)
    r = await cad_tool.DESIGN_PART.run(ctx(tmp_path, cad=FakeCad(), provider=object()), {"description": "a dragon"})
    assert r.ok and r.message.startswith("This is NOT the thing you described") and r.data["substituted"] is True


async def test_revise_uses_the_head_the_remembered_printer_and_the_chats_ai(tmp_path):
    cad, prov = FakeCad(), object()
    r = await cad_tool.REVISE_DESIGN.run(ctx(tmp_path, cad=cad, provider=prov),
                                         {"design_id": "d1", "change": "10 mm taller"})
    assert r.ok and cad.revised == [("d1", {"parent": "head", "instruction": "10 mm taller"}, "sv", prov)]


class GeneratedCad(FakeCad):
    """A design the AI generator wrote: `revise` refuses it exactly as CadService does (409)."""

    def __init__(self, route="generated"):
        super().__init__()
        rec = {"source": "ai", "intent": "Wall hook 40 mm wide, 30 mm deep", "ai": {"route": route}}
        self.store = SimpleNamespace(head=lambda did: ("r1", None), revision=lambda did, rev: {"record": rec})

    async def revise(self, did, body, entry, provider):
        from printerpilot_hub.cad.service import CadError
        raise CadError(409, "This design uses steps this version of PrinterPilot does not know, so I can show it "
                            "and print it but not change it.", "Update PrinterPilot, then edit it.")


async def test_a_generated_design_is_remade_with_the_change_and_the_original_kept(tmp_path, monkeypatch):
    """MUTATION: return the refusal in `_revise` without trying `_generated_brief` / `_remake`."""
    from printerpilot_hub.ask import make as ask_make
    asked = []

    async def fake_make(provider, cad, request, **kw):
        asked.append(request)
        return ask_make.MakeOutcome(True, "generated", "ok", revision={"design": "d2", "name": "Hook v2"})
    monkeypatch.setattr(ask_make, "make_part", fake_make)
    r = await cad_tool.REVISE_DESIGN.run(ctx(tmp_path, cad=GeneratedCad(), provider=object()),
                                         {"design_id": "d1", "change": "stick out 40 mm"})
    assert r.ok and r.data["design"] == "d2" and r.data["replaces"] == "d1"
    assert asked == ["Wall hook 40 mm wide, 30 mm deep\nChange from the previous version: stick out 40 mm"]
    assert "NEW design" in r.message and "original is kept" in r.message


async def test_a_refused_revise_of_any_other_design_still_refuses(tmp_path, monkeypatch):
    """MUTATION: drop the `route == "generated"` check in `_generated_brief`."""
    from printerpilot_hub.ask import make as ask_make

    async def boom(*a, **k):
        raise AssertionError("must not remake a design that is not generated")
    monkeypatch.setattr(ask_make, "make_part", boom)
    r = await cad_tool.REVISE_DESIGN.run(ctx(tmp_path, cad=GeneratedCad(route="catalogue"), provider=object()),
                                         {"design_id": "d1", "change": "taller"})
    assert not r.ok and "Nothing was changed" in r.message
