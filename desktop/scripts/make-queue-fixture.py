#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/queue_wire.json from the hub's REAL code.

Same discipline as make-jobs-fixture.py and make-printer-detail-fixture.py: the Rust tests must not
check a decoder against the author's picture of the wire. So:

  * the queue file comes from a real `QueueStore` (throwaway directory) via `add`, `set_problem`
    and `reorder`, with real files on disk so `size_bytes` is measured, not typed;
  * `GET /v1/queue` is the hub's own `QueueService.view_with_ready()`, with `ready` produced by the
    hub's own `ready_prompts` over printers built by `models.blank_printer`;
  * every transfer is a `print_queue.Transfer` serialised by its own `to_dict()`;
  * the pre-flight report is `preflight.Report(...).to_dict()`, so its headline is the hub's wording;
  * the refusal bodies are the `QueueError`s the store raises, and the one remove-refusal that lives
    inline in server.py is READ OUT OF server.py and asserted present, not retyped.

What is typed here, and is therefore a choice and not a measurement: file names, the printers' names,
and the sentences of the problems the hub stored (they are the hub's words from print_queue.py,
copied from the NoRoom / pre-flight paths above, shaped by `set_problem`).

Nothing under ~/.local/share/printerpilot is touched: the store and the audit log are given explicit
throwaway paths. Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-queue-fixture.py
"""
import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))

from printerpilot_hub import models, preflight  # noqa: E402
from printerpilot_hub import print_queue as pq  # noqa: E402
from printerpilot_hub.audit import AuditLog  # noqa: E402

# Pinned so the output is byte-for-byte reproducible: ids and the added_at stamp are the only non-deterministic
# parts of the hub's `QueueStore.add`, and these two names are the ones it calls.
_n = iter(range(1, 100))
pq.new_ulid = lambda: "01QUEUE{:020d}".format(next(_n))
pq.now_iso = lambda: "2025-07-25T08:30:00Z"

tmp = Path(tempfile.mkdtemp(prefix="pp-queue-fixture-"))
store = pq.QueueStore(path=tmp / "queue.json", files_dir=tmp / "files")


def src(name: str, nbytes: int) -> Path:
    p = tmp / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"G1 X1\n" * (nbytes // 6))
    return p


sv08_pf = {"printer_id": "sv08", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max"}
u1_pf = {"printer_id": "u1", "name": "Snapmaker U1", "brand": "Snapmaker", "model": "U1"}

e1 = store.add(src("Owl_Nightlight.gcode", 3_400_000), name=None, target_printer=None, prepared_for=sv08_pf,
               adapt_job="adapt-1")
e2 = store.add(src("Dragon_Wing_SV08Max.gcode", 4_120_000), name="Dragon Wing", target_printer="sv08",
               prepared_for=sv08_pf)
e3 = store.add(src("Phone_Stand.gcode", 90_000), name=None, target_printer="u1", prepared_for=u1_pf)
e4 = store.add(src("Calibration_Cube.gcode", 1_200), name=None, target_printer=None, prepared_for=None)
e5 = store.add(src("Cable_Clip.gcode", 640_000), name=None, target_printer=None, prepared_for=u1_pf)

# The words the hub itself stores when a Start did not take (print_queue.QueueService._refuse / NoRoom path).
store.set_problem(e2["id"], {"reason": "Dragon_Wing_SV08Max.gcode is 412 MB, but SV08 Max has only 380 MB free.",
                             "fix": "Delete something from the printer's storage, then try again.",
                             "at": "2025-07-25T09:00:00Z"})

report = preflight.Report([
    preflight.Finding("travel", preflight.STOP, "A move in the start-up G-code lands outside the printer's travel limits.",
                      "Re-slice the model for this printer."),
    preflight.Finding("nozzle", preflight.LOOK, "The file was made for a 0.6 mm nozzle; a 0.4 mm one is fitted.",
                      "Check the nozzle you meant to use."),
    preflight.Finding("bed_clear", preflight.SKIPPED, "Nobody looked at the bed.", "Check it is clear before you start."),
])
done_report = preflight.Report([
    preflight.Finding("nozzle", preflight.LOOK, "The file was made for a 0.6 mm nozzle; a 0.4 mm one is fitted.",
                      "Check the nozzle you meant to use."),
    preflight.Finding("bed_clear", preflight.SKIPPED, "Nobody looked at the bed.", "Check it is clear before you start."),
])

transfers = {
    # The hub's own "started, but it could not be taken off the queue" state (print_queue.QueueService._run): the
    # print is on the printer, the entry is still here, and the printer reads as free again, so it is also `ready`.
    e1["id"]: pq.Transfer(e1["id"], "sv08", "SV08 Max", e1["file_name"], 3_399_996, state="started",
                          sent_bytes=3_399_996, free_bytes=9_000_000_000, preflight=done_report.to_dict(),
                          reason="Started, but it could not be taken off the queue.",
                          fix="Remove it from the queue yourself."),
    # sending right now
    e3["id"]: pq.Transfer(e3["id"], "u1", "Snapmaker U1", e3["file_name"], 90_000, state="uploading", sent_bytes=45_000,
                          free_bytes=9_000_000_000),
    # a pre-flight stop: refused, and the hub kept the words on the entry as `problem`
    e5["id"]: pq.Transfer(e5["id"], "u1", "Snapmaker U1", e5["file_name"], 640_000, state="refused",
                          reason=report.headline(), fix=report.stops[0].fix, preflight=report.to_dict()),
}
store.set_problem(e5["id"], {"reason": report.headline(), "fix": report.stops[0].fix, "at": "2025-07-25T09:05:00Z"})


class Mgr:
    async def printers(self):
        sv08 = models.blank_printer({"id": "sv08", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol",
                                     "model": "SV08 Max"})
        sv08.update(online=True, state="idle", tier="full", capabilities=["status", "start"])
        u1 = models.blank_printer({"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker",
                                   "model": "U1"})
        u1.update(online=True, state="printing", tier="full", capabilities=["status", "start"])
        for p in (sv08, u1):
            assert not models.validate_printer(p), models.validate_printer(p)
        return [sv08, u1]


svc = pq.QueueService(store, Mgr(), executor=None, audit=AuditLog(path=tmp / "audit.log"), kill_switch=lambda: False)
svc.transfers.update(transfers)
listing = asyncio.run(svc.view_with_ready())
assert listing["ready"], "the hub produced no ready prompt: the fixture would not exercise the Ready block"

# What PUT /v1/queue/order answers: the new list, from the hub's own reorder + view.
new_order = [e2["id"], e1["id"], e3["id"], e4["id"], e5["id"]]
store.reorder(new_order)
reordered = asyncio.run(svc.view_with_ready())
assert [e["id"] for e in reordered["entries"]] == new_order

# Refusals the routes produce, in the hub's words.
try:
    store.reorder([e1["id"]])
except pq.QueueError as e:
    reorder_refused = {"reason": e.reason, "fix": e.fix}
server_src = (ROOT / "hub" / "printerpilot_hub" / "server.py").read_text()
m = re.search(r'jerr\(409, "(That job is being sent to a printer right now\.)", "(Wait for it to finish\.)"\)', server_src)
assert m, "server.py no longer carries the busy-remove refusal this fixture quotes"
remove_busy = {"reason": m.group(1), "fix": m.group(2)}

# What POST /v1/queue/{id}/start answers. A refusal is the body server.py builds from the QueueError, which is
# `jerr(e.status, e.reason, e.fix, **e.extra)`; the accepted answer is the Transfer's own to_dict() (202).
def refusal_body(e):
    return {"status": e.status, "body": {"reason": e.reason, "fix": e.fix, **e.extra}}


start_refused_preflight = refusal_body(pq.QueueError(412, report.headline(), report.stops[0].fix, preflight=report.to_dict()))
start_refused_no_room = refusal_body(pq.QueueError(507, "Dragon_Wing_SV08Max.gcode is 412 MB, but SV08 Max has only 380 MB free.",
                                                   "Delete something from the printer's storage, then try again.",
                                                   file_bytes=412_000_000, free_bytes=380_000_000))
start_accepted = {"status": 202, "body": pq.Transfer(e2["id"], "sv08", "SV08 Max", e2["file_name"], 4_120_000,
                                                      state="checking").to_dict()}

out = {
    "listing": listing,
    "reordered": reordered,
    "ids": {"owl": e1["id"], "dragon": e2["id"], "stand": e3["id"], "cube": e4["id"], "clip": e5["id"]},
    "reorder_refused": reorder_refused,
    "remove_busy": remove_busy,
    "start_accepted": start_accepted,
    "start_refused_preflight": start_refused_preflight,
    "start_refused_no_room": start_refused_no_room,
    "printers": [{"id": "sv08", "name": "SV08 Max", "online": True, "state": "idle"},
                 {"id": "u1", "name": "Snapmaker U1", "online": True, "state": "printing"}],
}
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "queue_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, len(listing["entries"]), "entries,", len(listing["ready"]), "ready")
