"""Extra made-up data for the iPhone UX sweep's Jobs / Queue / Library tests (called from seed.py after the Library is seeded).

Everything goes through the hub's OWN stores, before the hub starts, so it is shaped exactly as production writes it:

  * a FAILED past print on the SV08 Max ("Castle keep", 2 days ago): one filament run-out pause with layer and time, then a
    Klipper shutdown with its fault text; ~20 camera frames written by `RecordingStore.write_frame`, NO compacted video; a plate
    picture; a bed mesh captured at its start; the ledger attempt (`Ledger.start_attempt` ... `finish_attempt`) that the app's
    Print details read (`GET /v1/ledger/attempts?printer_id=` and `/v1/ledger/attempts/<id>/bed-mesh`);
  * the existing completed "Spring newt" print gets a ledger attempt with a bed mesh too;
  * the Library gets a G-code sliced for another make ("Prusa bracket") and a 45 C G-code ("Cold plate coaster"), which is also put
    on the Voron's own file list so a Start of it can be tried from the printer;
  * the Voron's queue gets a refused job at its head and a second one behind it.

Writes every id the tests need to $PP_WORKSHOP_OUT/seeded_jobs.json (app ids: history row `print-<print_id>`, queue row
`queueEntry-<entry id>`).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from workshop import art, world

OUT = Path(os.environ["PP_WORKSHOP_OUT"])

CASTLE = world._f("Castle_keep_SV08Max.gcode", "cube", ["#9E9E9E"], 4.0, 200)
PRUSA = world._f("Prusa_bracket_MK4.gcode", "cube", ["#FB8C00"], 1.2, 60)
COLD = world._f("Cold_plate_coaster.gcode", "cube", ["#1565C0"], 0.8, 40, bed=45)
FAULT = "MCU 'mcu' shutdown: Timer too close"
FAULT_LONG = ("Klipper stopped the print: MCU 'mcu' shutdown: Timer too close. This is the printer's own fault text "
              "(Klipper error 'Timer too close'); restart the firmware to carry on.")


def _utc(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc)


def _mesh(bow: float, tilt: float, profile: str = "default") -> dict:
    """A 9 x 9 bed mesh in Klipper's own shape (mesh / probed / min / max / profile), a shallow bowl plus a tilt."""
    n = 9
    grid = [[round(bow * (((x - 4) / 4) ** 2 + ((y - 4) / 4) ** 2) - bow + tilt * (x - 4) / 4 + 0.01 * math.sin(x + y), 4)
             for x in range(n)] for y in range(n)]
    return {"profile": profile, "mesh": grid, "probed": [r[::2] for r in grid[::2]], "min": [20.0, 20.0], "max": [480.0, 480.0]}


def _castle_frames(store, pid: str, job_id: str, start: float, end: float, pause_at: float, resume_at: float) -> None:
    spec = next(p for p in world.printers() if p["id"] == pid)
    spec = dict(spec, files=[CASTLE], job={"file": CASTLE["name"]})
    n = 20
    for i in range(n):
        at = start + (end - start) * i / (n - 1)
        paused = pause_at <= at < resume_at
        last = i == n - 1
        state = "error" if last else "paused" if paused else "printing"
        layer = max(1, min(131, int(131 * (at - start) / (end - start)))) if not paused else 88
        status = {"print_stats": {"state": "paused" if paused else "printing" if not last else "error",
                                  "filename": CASTLE["name"]},
                  "virtual_sdcard": {"progress": max(0.05, layer / CASTLE["layers"])}}
        store.write_frame(job_id, pid, _utc(at), layer, state, art.camera_still(spec, status))


ADAPT_JOB_ID = "madeupadapt01"
ADAPT_FILE = "Corkscrew_tree_SV08Max_prepared.gcode"


def install_adapt_job(ctx) -> None:
    """Registers the finished prepared-file job written by `seed()` in the running hub's adapt service.

    Adapt jobs live ONLY in memory (`AdaptService.jobs`), so they cannot be seeded before the hub starts. The hub runner calls this
    once, right after it builds the hub's context (`ctx = orig_build(shared)`), and nothing is sliced: the result is a plain
    `AdaptResult(status="ready")` pointing at the G-code file `seed()` already wrote under the hub's data folder."""
    from printerpilot_hub import paths
    from printerpilot_hub.adapt.engine import AdaptEngine, AdaptResult, AdaptService, Job
    from printerpilot_hub.slicer.service import SlicerService
    gcode = paths.data_dir() / "adapt" / ADAPT_JOB_ID / ADAPT_FILE
    if not gcode.is_file():
        return
    if ctx.adapt is None:
        def engine():
            if ctx.slicer is None:
                ctx.slicer = SlicerService()
            return AdaptEngine(ctx.slicer, ledger=ctx.ledger, owned=lambda: list(ctx.manager.entries.values()))
        ctx.adapt = AdaptService(engine)
    res = AdaptResult(ok=True, status="ready", printer_id="sv08-max", printer_name="SV08 Max",
                      source_name="Corkscrew tree, prepared for SV08 Max.3mf",
                      headline="Prepared for your SV08 Max.", gcode_path=str(gcode), adapted_path=None)
    ctx.adapt.jobs[ADAPT_JOB_ID] = Job(id=ADAPT_JOB_ID, created=time.time(), printer_id="sv08-max", state="done",
                                       stage="done", message=res.headline, result=res,
                                       workdir=str(gcode.parent))


def seed(made: dict[str, str]) -> dict:
    from printerpilot_hub import paths
    from printerpilot_hub.ledger import Ledger
    from printerpilot_hub.library import LOC_FOLDER, LibraryStore
    from printerpilot_hub.print_queue import QueueStore
    from printerpilot_hub.recorder import RecordingStore

    now = time.time()
    ids: dict = {}
    store = RecordingStore(min_free_bytes=1)
    ledger = Ledger()

    # ---- 1. the failed print --------------------------------------------------------------------------------------------
    t0 = now - 2 * world.DAY
    pause_at, resume_at = t0 + 5400, t0 + 5400 + 1500              # run-out 1 h 30 in, 25 minutes to reload
    t_end = t0 + 10200                                              # the shutdown, 2 h 50 in
    jid = store.start_job("sv08-max", None, CASTLE["name"], _utc(t0), observed_from="made-up workshop")
    _castle_frames(store, "sv08-max", jid, t0, t_end, pause_at, resume_at)
    store.add_flag(jid, _utc(pause_at), 88, "pause", "printing -> paused")
    store.add_flag(jid, _utc(pause_at + 5), 88, "error", "Filament run-out: the reel is empty (layer 88)")
    store.add_flag(jid, _utc(resume_at), 88, "state", "paused -> printing")
    store.add_flag(jid, _utc(t_end - 3), 131, "error", FAULT)
    store.add_flag(jid, _utc(t_end - 2), 131, "error", "printing -> error")
    store.add_flag(jid, _utc(t_end), 131, "state", "print ended: error")
    store.end_job(jid, "error", _utc(t_end))
    store.note_title_try(jid, "Castle keep", done=True)
    store.save_plate(jid, art.thumbnail("cube", CASTLE["colours"], 64), art.thumbnail("cube", CASTLE["colours"], 300))

    aid = ledger.start_attempt("sv08-max", started_at=_utc(t0), family="moonraker", brand="Sovol", model="SV08 Max",
                               source="printer_sdcard", nozzle_diameter=0.4, bed_mesh=_mesh(0.18, 0.06, "castle-start"))
    ledger.note_print(aid, printer_file=CASTLE["name"], observed_from="start", printer_start_epoch=t0)
    ledger.sync_pause(aid, True, at_epoch=pause_at, layer=88, printer_said="Filament run-out: the reel is empty")
    ledger.sync_pause(aid, False, at_epoch=resume_at, layer=88)
    ledger.touch(aid, file=CASTLE["name"], layer=131, at_epoch=t_end, print_s=10200 - 1500)
    ledger.note_time(aid, print_s=10200 - 1500, total_s=10200)
    ledger.note_end_state(aid, "error", source="printer")
    ledger.finish_attempt(aid, "failed", ended_at=_utc(t_end), failure_class="other", failure_detail=FAULT_LONG,
                          failed_at_layer=131, failed_at_height_mm=26.2, failed_at_elapsed_s=10200 - 1500, recording_id=jid)
    ids["failed_print_id"], ids["failed_attempt_id"], ids["failed_recording_id"] = jid, aid, jid

    # ---- 2. the completed Spring newt gets a ledger attempt with a bed mesh ----------------------------------------------
    liz = next((p for p in store.list_prints("sv08-max") if p["file"] == world.LIZARD["name"]), None)
    if liz is not None:
        ls = datetime.fromisoformat(liz["started_at"].replace("Z", "+00:00")).timestamp()
        le = datetime.fromisoformat(liz["ended_at"].replace("Z", "+00:00")).timestamp()
        la = ledger.start_attempt("sv08-max", started_at=_utc(ls), family="moonraker", brand="Sovol", model="SV08 Max",
                                  source="printer_sdcard", nozzle_diameter=0.4, bed_mesh=_mesh(0.12, -0.04, "newt-start"))
        ledger.note_print(la, printer_file=world.LIZARD["name"], observed_from="start", printer_start_epoch=ls)
        ledger.note_time(la, print_s=round(le - ls), total_s=round(le - ls))
        ledger.note_end_state(la, "complete", source="printer")
        ledger.finish_attempt(la, "success", ended_at=_utc(le), recording_id=liz["print_id"])
        ids.update(newt_print_id=liz["print_id"], newt_attempt_id=la)
    store.close()

    # ---- 3 + 4. Library: another make's file, and a 45 C file ----------------------------------------------------------------
    folder = paths.printerpilot_folder()
    folder.mkdir(parents=True, exist_ok=True)
    lib = LibraryStore()

    def add(name: str, text: str, title: str, age_days: float) -> tuple[Path, str]:
        p = folder / name
        data = text.encode()
        p.write_bytes(data)
        t = now - age_days * world.DAY
        os.utime(p, (t, t))
        return p, lib.register(hashlib.sha256(data).hexdigest(), p, LOC_FOLDER, title)["id"]

    # Sliced for ANOTHER MAKE (header + its own start-up macro, which the SV08 Max does not have): hub preflight gives a STOP.
    # The header names a Prusa MK3S, which the workshop does not have: a file that names the ONE printer of the customer's
    # that it was made for goes straight into that printer's queue with no question (GcodeChoiceModel.start), and the
    # workshop's Prusa is an MK4, so "Prusa MK4" here skipped the "Which printer?" screen and the check the sweep proves.
    prusa = world.gcode_text(PRUSA, "Prusa MK3S").replace("G28\n", "PRUSA_MK4_START_GCODE\nG28\n", 1).replace(
        "; generated by OrcaSlicer", "; generated by PrusaSlicer", 1)
    _, ids["other_make_library_id"] = add(PRUSA["name"], prusa, "Prusa bracket", 4)
    ids["other_make_file"] = str(folder / PRUSA["name"])
    cold_path, ids["cold_library_id"] = add(COLD["name"], world.gcode_text(COLD, "Voron 2.4"), "Cold plate coaster", 3)
    ids["cold_file"] = str(cold_path)
    voron = next(p for p in world.printers() if p["id"] == "voron-bench")
    meta = world.write_printer_files(dict(voron, files=[COLD]), OUT / "printers" / "voron-bench" / "gcodes")
    mp = OUT / "printer_meta.json"
    allmeta = json.loads(mp.read_text()) if mp.exists() else {}
    allmeta.setdefault("voron-bench", {}).update(meta)
    mp.write_text(json.dumps(allmeta))
    ids["cold_printer_file"] = COLD["name"]

    # ---- 5. a refused job at the head of the Voron's queue, and one behind it ---------------------------------------------------
    q = QueueStore()
    newt_file = folder / world.LIZARD["name"]
    head = q.add(newt_file, name="Brim test (refused)", target_printer="voron-bench", prepared_for=world.prepared_for("voron-bench"))
    q.set_problem(head["id"], {"reason": "Voron 2.4 (bench) refused the start: its bed is not calibrated for this file.",
                               "fix": "Prepare the file again for the Voron, or Remove it.", "at": datetime.now(timezone.utc)
                               .strftime("%Y-%m-%dT%H:%M:%SZ")})
    behind = q.add(folder / world.STOCKING["name"], name="Slinky slipper (behind)", target_printer="voron-bench",
                   prepared_for=world.prepared_for("voron-bench"))
    ids.update(stuck_entry_id=head["id"], behind_entry_id=behind["id"])

    # ---- 6. remembered assistant facts: seeded by seed.py's seed_assistant_memory (one place, not two) -----------------

    # ---- 7. an ACCOUNT-minted app token that OWNS the hub (so POST /v1/release works for it) -------------------------------------
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.identity import Identity
    from printerpilot_hub.ownership import OwnerStore
    OwnerStore().claim(Identity("apple", "madeup-owner"))
    acct = TokenStore().create("made-up workshop (owner account)", account="apple:madeup-owner")
    tf = OUT / "hub_token_account"
    tf.write_text(acct + "\n")
    os.chmod(tf, 0o600)
    ids["account_token_file"] = str(tf)

    # ---- 8. the prepared file for the queue's Add sheet (registered at hub start by `install_adapt_job`) ------------------------------
    adir = paths.data_dir() / "adapt" / ADAPT_JOB_ID
    adir.mkdir(parents=True, exist_ok=True)
    (adir / ADAPT_FILE).write_text(world.gcode_text(world.TREE, "Sovol SV08 MAX"))
    ids["candidate_adapt_job"] = ADAPT_JOB_ID
    ids["candidate_row"] = f"queueCandidate-{ADAPT_JOB_ID}"

    ids["rows"] = {"failed_history_row": f"print-{jid}", "newt_history_row": f"print-{ids.get('newt_print_id')}",
                   "stuck_queue_row": f"queueEntry-{head['id']}", "behind_queue_row": f"queueEntry-{behind['id']}"}
    (OUT / "seeded_jobs.json").write_text(json.dumps(ids, indent=1))
    return ids
