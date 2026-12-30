"""Seeds the made-up workshop's hub data through the hub's OWN stores, so everything is shaped exactly as production writes it.

Run as a child process (the hub's interpreter, the workshop's PRINTERPILOT_* directories) BEFORE the hub starts:
    python tools/workshop/seed.py
Writes: printers.json (config dir), the AI settings entry, the fake A1's credentials for the in-memory store
($OUT/creds.json), the printers' files ($OUT/printers/<id>/gcodes), print history (recorder.sqlite, with pictures), the
Library (files in the PrinterPilot folder), the search index the Mac's AI search reads, the print queue, two lists, three AI searches (run for real against the
made-up sites and the stand-in AI), two chat conversations, and an app token ($OUT/hub_token).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "hub"))

from workshop import netguard  # noqa: E402

netguard.install_from_env()

from workshop import art, world  # noqa: E402

OUT = Path(os.environ["PP_WORKSHOP_OUT"])


def _ago(days: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def write_config(printers: list[dict]) -> None:
    from printerpilot_hub import paths
    entries = []
    for p in printers:
        if p["family"] == "bambu":
            host, options = p.get("host", "127.0.0.1"), {"serial": p["serial"]}
        else:
            host, options = f"127.0.0.1:{p['port']}", {"camera_port": p["port"]}
        entries.append({"id": p["id"], "name": p["name"], "colour": None, "family": p["family"], "brand": p["brand"],
                        "model": p["model"], "shape": None, "host": host, "options": options})
    cfg = paths.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "printers.json").write_text(json.dumps({"printers": entries}, indent=1))
    creds = {p["id"]: {"serial": p["serial"], "access_code": p["access_code"]} for p in printers if p["family"] == "bambu"}
    (OUT / "creds.json").write_text(json.dumps(creds))
    llm = paths.llm_config_path()
    llm.parent.mkdir(parents=True, exist_ok=True)
    llm.write_text(json.dumps({"default": "workshop", "providers": {"workshop": {
        "kind": "openai_compatible", "name": "Made-up AI (workshop)", "base_url": "http://127.0.0.1:9/v1",
        "model": "made-up-model"}}}, indent=1))


def write_printer_files(printers: list[dict]) -> None:
    meta = {}
    for p in printers:
        if p["family"] == "moonraker" and p["kind"] != "none":
            meta[p["id"]] = world.write_printer_files(p, OUT / "printers" / p["id"] / "gcodes")
    (OUT / "printer_meta.json").write_text(json.dumps(meta))


def seed_history(printers: list[dict]) -> None:
    from printerpilot_hub.recorder import RecordingStore
    store = RecordingStore(min_free_bytes=1)
    outcome = {"completed": "complete", "cancelled": "cancelled", "klippy_shutdown": "error"}
    rows = []
    for p in printers:
        for j in p.get("history", []):
            f = next((x for x in p["files"] if x["name"] == j["filename"]), None)
            rows.append((p["id"], j, f))
    rows.append(("bambu-a1", {"filename": "Dragon_egg_A1.gcode.3mf", "status": "completed",
                              "start_time": time.time() - 2 * world.DAY, "end_time": time.time() - 2 * world.DAY + 5400},
                 {"art": "egg", "colours": ["#6A1B9A", "#FDD835"]}))
    for pid, j, f in rows:
        started = datetime.fromtimestamp(j["start_time"], timezone.utc)
        ended = datetime.fromtimestamp(j["end_time"], timezone.utc)
        jid = store.start_job(pid, None, j["filename"], started, observed_from="made-up workshop")
        store.end_job(jid, outcome.get(j["status"], "unknown"), ended)
        title = Path(j["filename"]).name.split(".")[0].replace("_", " ")
        store.note_title_try(jid, title, done=True)
        if f:
            store.save_plate(jid, art.thumbnail(f["art"], f["colours"], 64), art.thumbnail(f["art"], f["colours"], 300))
        if pid == "sv08-max" and j["filename"] == world.DRAGON["name"]:
            _record_in_full(store, pid, jid, j, f)
    store.close()


def _record_in_full(store, pid: str, jid: str, j: dict, f: dict) -> None:
    """ONE print with everything a real one carries, so "history is diagnosis" can be proved: the SV08 Max dragon that
    was cancelled three days ago. The recorder's pictures through the build (no compacted video) with a flagged problem,
    and its ledger attempt: the settings it was sliced with, the bed mesh at start, a run-out pause, how it ended
    (failure class and layer) and how many parts were attempted. Written through the hub's own stores, as production."""
    from printerpilot_hub.ledger import Ledger
    start, end = j["start_time"], j["end_time"]
    layers = f["layers"]
    n = 8
    for i in range(n):
        at = start + (end - start) * (i + 1) / (n + 1)
        layer = int(layers * 0.42 * (i + 1) / n) or 1
        jpeg = art.thumbnail(f["art"], f["colours"], 640, fmt="JPEG")
        store.write_frame(jid, pid, datetime.fromtimestamp(at, timezone.utc), layer, "printing", jpeg)
        if i == 5:
            store.add_flag(jid, datetime.fromtimestamp(at, timezone.utc), layer, "spaghetti",
                           "Loose strands on the left wing")
    led = Ledger()
    aid = led.start_attempt(
        pid, started_at=datetime.fromtimestamp(start, timezone.utc), source="project",
        family="moonraker", brand="Sovol", model="SV08 Max", nozzle_diameter=0.4, nozzle_status="captured",
        settings={"layer_height": "0.2", "brim_type": "no_brim", "sparse_infill_density": "15%",
                  "hot_plate_temp": "60", "nozzle_temperature": "220", "support_type": "tree(auto)",
                  "wall_loops": "3", "filament_type": "PLA"},
        bed_mesh={"profile": "default", "mesh": [[0.02, 0.05, 0.08, 0.04], [-0.01, 0.0, 0.03, 0.01],
                                                 [-0.04, -0.02, 0.0, -0.01], [-0.06, -0.05, -0.03, -0.02]],
                  "mesh_min": [10, 10], "mesh_max": [490, 490]})
    pause_at = start + (end - start) * 0.3
    led.sync_pause(aid, True, at_epoch=pause_at, layer=int(layers * 0.13), printer_said="Filament runout detected")
    led.sync_pause(aid, False, at_epoch=pause_at + 1200, layer=int(layers * 0.13))
    led.finish_attempt(aid, "cancelled_by_user", ended_at=datetime.fromtimestamp(end, timezone.utc),
                       failure_class="spaghetti", failed_at_layer=int(layers * 0.42), recording_id=jid)
    led.set_usable_objects(aid, 2, 4)
    led.close()


def seed_search_index() -> int:
    """The search index the Mac's AI search reads (`/v1/ask/ai-search`, the hub's `search-index.sqlite`): every listing of the
    made-up sites, through the hub's own `LocalIndex`, the way a real hub keeps the listings its
    searches fetched. The workshop never reaches a site, so it is written here from the same catalogue the made-up sites serve."""
    from printerpilot_hub import paths
    from printerpilot_hub.search_index.local import LocalIndex
    from workshop import fake_sites
    items = fake_sites.items_for("printables", "") + fake_sites.items_for("makerworld", "")
    return LocalIndex(paths.data_dir() / "search-index.sqlite").upsert(items)


def seed_library_queue_lists() -> dict[str, str]:
    from printerpilot_hub import paths
    from printerpilot_hub.library import LOC_FOLDER, LibraryStore
    from printerpilot_hub.lists import ListStore
    from printerpilot_hub.print_queue import QueueStore
    folder = paths.printerpilot_folder()
    folder.mkdir(parents=True, exist_ok=True)
    lib = LibraryStore()
    made: dict[str, str] = {}

    def add(name: str, data: bytes, title: str, age_days: float) -> None:
        p = folder / name
        p.write_bytes(data)
        t = time.time() - age_days * world.DAY
        os.utime(p, (t, t))
        view = lib.register(hashlib.sha256(data).hexdigest(), p, LOC_FOLDER, title)
        made[name] = view["id"]

    add("Borealis_dragon.3mf", world.model_3mf("Borealis dragon", "dragon", ["#2E7D32", "#C62828"], (120, 80, 90),
                                        made_for="Bambu Lab A1"),
        "Borealis dragon", 12)
    add("Corkscrew_tree.3mf", world.model_3mf("Corkscrew tree", "tree", ["#2E7D32", "#FDD835"], (60, 60, 110)),
        "Corkscrew tree", 5)
    add(world.LIZARD["name"], world.gcode_text(world.LIZARD, "Sovol SV08 MAX").encode(), "Spring newt", 8)
    add(world.U1_LIZARD["name"], world.gcode_text(world.U1_LIZARD, "Snapmaker U1").encode(), "Four-colour newt (U1)", 3)
    add(world.STOCKING["name"], world.gcode_text(world.STOCKING, "Sovol SV08 MAX").encode(), "Slinky slipper", 2)
    add("Dragon_egg_hinged.3mf", world.model_3mf("Dragon egg", "egg", ["#6A1B9A", "#FDD835"], (50, 50, 70)), "Dragon egg", 1)

    q = QueueStore()
    q.add(folder / world.STOCKING["name"], name="Slinky slipper", target_printer="sv08-max",
          prepared_for=world.prepared_for("sv08-max"))
    q.add(folder / world.U1_LIZARD["name"], name="Four-colour newt (U1)", target_printer="snapmaker-u1",
          prepared_for=world.prepared_for("snapmaker-u1"))
    q.add(folder / world.LIZARD["name"], name="Spring newt", target_printer=None, prepared_for=world.prepared_for("sv08-max"))

    lists = ListStore()
    fair = lists.create("Christmas fair")
    for n in ("Corkscrew_tree.3mf", world.STOCKING["name"]):
        lists.add_item(fair["id"], {"kind": "library", "library_id": made[n]})
    from workshop.fake_sites import SITES_PORT
    lists.add_item(fair["id"], {"kind": "link", "url": f"http://127.0.0.1:{SITES_PORT}/model/makerworld/7003"})
    kids = lists.create("For the kids")
    for n in ("Borealis_dragon.3mf", "Dragon_egg_hinged.3mf", world.LIZARD["name"]):
        lists.add_item(kids["id"], {"kind": "library", "library_id": made[n]})
    return made


async def seed_ai_searches() -> None:
    from printerpilot_hub import paths
    from printerpilot_hub.ask import agentic, history
    from workshop import fake_sites
    from workshop.fake_llm import WorkshopProvider
    h = history.AISearchHistory(paths.data_dir() / "ai-search-history.sqlite")
    for days, desc in ((6, "an articulated dragon for my desk"), (3, "a print in place newt"),
                       (1, "christmas slipper for the fair")):
        events = [e async for e in agentic.search(WorkshopProvider(), desc, fake_sites.factory(None))]
        h.record(history.new_id(), _ago(days).strftime("%Y-%m-%dT%H:%M:%SZ"), desc, events,
                 bool(events) and events[-1].get("type") == "done")


def seed_chat() -> None:
    from printerpilot_hub.chat.thread import ROLE_ASSISTANT, ROLE_CUSTOMER, ThreadStore
    store = ThreadStore()
    for convo in (
        [(ROLE_CUSTOMER, "How is the dragon getting on?"),
         (ROLE_ASSISTANT, "The SV08 Max is printing the Borealis dragon, a bit under half way, and it looks fine on the "
                          "camera. About eight hours to go.")],
        [(ROLE_CUSTOMER, "Why did the garage printer stop?"),
         (ROLE_ASSISTANT, "The SV08 in the garage paused because its reel ran out at layer 121. Load more filament, then "
                          "press Resume and it carries on from where it stopped."),
         (ROLE_CUSTOMER, "Thanks, I will load a new reel after dinner.")],
    ):
        t = store.create()
        for role, text in convo:
            t.say(role, text)
        store.save(t)


def seed_chat_extras() -> None:
    """Two older conversations carrying everything a chat line can be, as the hub itself writes each one, so the apps'
    chat screens can be proved line by line (desktop/sweep/SweepMacChat.mjs):

      * "Make the queue page...": the work the assistant did (two tool turns, shown as one "Used tools" line), an Owlka
        note "approved in Owlka, but it has not run yet" with its Retry words (`claude_tab.owlka_cards`), and a hand-over
        to Owlka (the gate folder's `tasks/task-madeup-1.json`, as `owlka_tasks.record_task` writes it) sent 40 minutes
        ago and not picked up, so its card offers Send again. `fake_owlka.py` answers the hub's reads of it.
      * "Fix the queue times...": a picture devd took (filed through `AttachmentStore.add_file`) and devd's release
        question with option buttons, the conversation waiting for the answer (as `ChatService.add_note` writes it)."""
    import tempfile

    from claude_tab import gate, owlka_tasks
    from printerpilot_hub import paths
    from printerpilot_hub.chat.attachments import AttachmentStore
    from printerpilot_hub.chat.thread import ROLE_ASSISTANT, ROLE_CUSTOMER, ROLE_TOOL, ThreadStore
    store = ThreadStore()
    t = store.create()
    t.say(ROLE_CUSTOMER, "Make the queue page show each print's time")
    t.say(ROLE_TOOL, "3 printers, 2 printing.", tool="list_printers", payload={"ok": True})
    t.say(ROLE_TOOL, "Queue has 3 prints.", tool="read_print_history", payload={"ok": True})
    t.say(ROLE_ASSISTANT, "That is a change to PrinterPilot itself, so I handed it to Owlka. Its card is below.")
    t.say(ROLE_ASSISTANT, "Alex approved this in Owlka, but it has not run yet: add print times to the queue page",
          payload={"kind": "owlka", "event": "approved_not_run", "ask_id": "ask-madeup-1",
                   "step": "add print times to the queue page",
                   "retry_text": "Please run the step the user approved in Owlka, exactly as approved: add print times to the "
                                 "queue page"})
    old = time.time() - 3 * 3600                     # older than the two above, so they stay first in the list
    t.created = t.updated = old
    store.save(t)
    # A SECOND one for devd (PrinterPilot's development runner): its picture and its release question. Separate, because a
    # message in either conversation ends the other's Retry or option buttons (a customer turn answers both).
    v = store.create()
    v.say(ROLE_CUSTOMER, "Fix the queue times on my phone")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(art.thumbnail("dragon", ["#2E7D32", "#C62828"], 300, "PNG"))
    pic = AttachmentStore().add_file(v.id, Path(f.name), "queue-page-screenshot.png")
    os.unlink(f.name)
    v.say(ROLE_ASSISTANT, "Here is the queue page with the times on it.",
          payload={"kind": "progress", "source": "devd", "job_id": "devd-madeup-1",
                   "image": {"attachment_id": pic["attachment_id"], "name": pic["name"], "kind": "image"}})
    q = {"question": "The change is ready. Release it to your phone?", "why_i_need_it": "",
         "options": ["Release", "Not yet"], "devd_kind": "release", "devd_job": "devd-madeup-1", "devd_jobs": []}
    v.say(ROLE_ASSISTANT, q["question"], payload={"kind": "question", "source": "devd", "job_id": "devd-madeup-1",
                                                  "question": q["question"], "options": q["options"], "why_i_need_it": ""})
    v.pending_question = q
    v.status = "needs_answer"
    v.created = v.updated = old - 600
    store.save(v)
    d = Path(paths.data_dir()) / "chat_gate" / gate.safe_id(t.id)
    body = owlka_tasks.task_body("Make the queue page show each print's time", [], app="printerpilot", thread_id=t.id,
                                 asker="Alex", cwd=None, request_id="h-madeup-1")
    owlka_tasks.record_task(d, "task-madeup-1", body)
    rec_path = d / owlka_tasks.TASKS / "task-madeup-1.json"
    rec = json.loads(rec_path.read_text())
    rec["created"] = time.time() - 40 * 60           # sent 40 minutes ago, never picked up: stalled
    rec_path.write_text(json.dumps(rec))


def seed_assistant_memory() -> None:
    """Three notes the assistant kept from earlier conversations, so Settings' "What the assistant remembers" has rows to
    delete one by one and to forget all. Written through the hub's own store (`chat/memory.py`)."""
    from printerpilot_hub.chat.memory import AssistantMemory
    mem = AssistantMemory()
    for text, topic in (("Prefers a 60 C bed for PLA on every printer.", "printing"),
                        ("The SV08 Max lives in the garage and the U1 in the study.", "printers"),
                        ("Never wants a brim unless the part needs one.", "printing")):
        mem.remember(text, topic)


def seed_scenarios(printers: list[dict]) -> None:
    """Opt-in scenes a script asked for on its reset (`scenarios.py`, PP_WORKSHOP_SCENARIO). None on a plain reset."""
    from workshop import scenarios
    for pid, kind in scenarios.parse(os.environ.get("PP_WORKSHOP_SCENARIO")).items():
        if kind in ("calm", "blank-heads"):
            continue
        if kind == "four-colour-3mf":
            print(f"scenario {kind}: library {scenarios.seed_four_colour_3mf()}", flush=True)
            continue
        if kind == "orca-file":
            print(f"scenario {kind}: library {scenarios.seed_orca_file()}", flush=True)
            continue
        spec = next(p for p in printers if p["id"] == pid)
        print(f"scenario {kind} on {pid}: recording {scenarios.seed_recording(spec)}", flush=True)


def mint_token() -> None:
    from printerpilot_hub.auth import TokenStore
    token = TokenStore().create("made-up workshop (UX sweep)")
    (OUT / "hub_token").write_text(token + "\n")
    os.chmod(OUT / "hub_token", 0o600)


def main() -> int:
    printers = world.printers()
    from workshop import scenarios
    if scenarios.is_calm(os.environ.get("PP_WORKSHOP_SCENARIO")):
        printers = scenarios.calm(printers)
    blank = [pid for pid, k in scenarios.parse(os.environ.get("PP_WORKSHOP_SCENARIO")).items() if k == "blank-heads"]
    printers = [scenarios.blank_heads(p) if p["id"] in blank else p for p in printers]
    write_config(printers)
    write_printer_files(printers)
    seed_history(printers)
    made = seed_library_queue_lists()
    if os.environ.get("PP_WORKSHOP_FOR") == "iphone":     # the iPhone sweep's extra jobs and queue (see hub_runner.IPHONE)
        from workshop import seed_jobs
        seed_jobs.seed(made)
    seed_search_index()
    asyncio.run(seed_ai_searches())
    seed_chat()
    seed_chat_extras()
    seed_assistant_memory()
    seed_scenarios(printers)
    mint_token()
    print("seeded", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
