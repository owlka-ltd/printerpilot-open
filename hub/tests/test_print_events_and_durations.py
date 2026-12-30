"""The print log says WHAT HAPPENED: a hub restart and a pause are EVENTS inside one print, and the record holds
both clocks, wall clock (what the customer waited) and printing time (what the printer actually printed).

Driven through the real Recorder + Ledger + RecordingStore; the printer is a fake that behaves like Klipper's
print_stats: `print_duration` stops while paused, `total_duration` does not.
"""
from datetime import datetime, timezone

from printerpilot_hub.print_identity import PRINT_GAP_S  # noqa: F401  (module must import)

from test_one_print_one_record import FILE, KEY, START, Hub, Printer


def klipper(pr, *, layer, pdur, tdur, state="printing"):
    pr.p.update(state=state, job={"file": FILE, "layer": layer, "total_layers": 172,
                                  "print_duration_s": pdur, "total_duration_s": tdur})


def at(pr):
    return datetime.fromtimestamp(pr.t, timezone.utc)


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def test_restart_mid_print_is_ONE_record_with_a_visible_restart_event_and_both_durations(isolated_dirs):
    pr = Printer()
    first = await Hub(pr).up()
    await first.tick()
    klipper(pr, layer=1, pdur=1, tdur=1)
    await first.tick()
    t0 = pr.t
    for i in range(1, 11):                                  # 10 minutes of printing
        klipper(pr, layer=1 + i, pdur=1 + 60 * i, tdur=1 + 60 * i)
        await first.tick(advance=60)
    last_seen = pr.t
    first.crash()

    pr.t += 120                                             # the hub is away for two minutes
    second = await Hub(pr).up()
    for i in range(11, 21):
        klipper(pr, layer=1 + i, pdur=1 + 60 * i + 120, tdur=1 + 60 * i + 120)
        await second.tick(advance=60 if i > 11 else 0)
    klipper(pr, layer=172, pdur=1500, tdur=1520, state="complete")
    await second.tick(advance=60)
    end = pr.t

    [a] = second.ledger.attempts("snapmaker-u1")           # ONE record
    restarts = [e for e in a["events"] if e["kind"] == "hub_restart"]
    assert len(restarts) == 1, a["events"]
    r = restarts[0]
    assert r["at"] == iso(last_seen)                       # the hub was last watching the print here ...
    assert r["ended_at"] == iso(last_seen + 120)           # ... and was back here
    assert r["duration_s"] == 120
    assert a["restarts"] == 1
    assert a["wall_s"] == round(end - START.timestamp())   # the whole print, from the PRINTER's own start
    assert a["printing_s"] == 1500                         # the printer's own print_duration, not ours, not doubled
    assert a["printing_s_source"] == "printer"
    assert a["outcome"] == "success"
    second.crash()


async def test_a_pause_is_recorded_with_printing_time_excluding_it_and_wall_clock_including_it(isolated_dirs):
    pr = Printer()
    hub = await Hub(pr).up()
    await hub.tick()
    klipper(pr, layer=1, pdur=1, tdur=1)
    await hub.tick()
    for i in range(1, 6):                                   # 5 min printing, reaching layer 54
        klipper(pr, layer=54 if i == 5 else i, pdur=1 + 60 * i, tdur=1 + 60 * i)
        await hub.tick(advance=60)
    pause_at = pr.t
    for i in range(1, 21):                                  # paused for 20 minutes: print_duration stands still
        klipper(pr, layer=54, pdur=301, tdur=301 + 60 * i, state="paused")
        await hub.tick(advance=60)
    resume_at = pr.t
    for i in range(1, 6):
        klipper(pr, layer=54 + i, pdur=301 + 60 * i, tdur=301 + 1200 + 60 * i)
        await hub.tick(advance=60)
    klipper(pr, layer=172, pdur=601, tdur=1801, state="complete")
    await hub.tick(advance=0)
    end = pr.t

    [a] = hub.ledger.attempts("snapmaker-u1")
    [p] = [e for e in a["events"] if e["kind"] == "pause"]
    assert p["layer"] == 54
    assert p["at"] == iso(pause_at + 60)                    # the first tick the hub SAW it paused
    assert p["ended_at"] is not None and abs(datetime.fromisoformat(p["ended_at"].replace("Z", "+00:00")).timestamp() - resume_at) <= 60
    assert 1140 <= p["duration_s"] <= 1260
    assert p["printer_measured_s"] is not None and 1140 <= p["printer_measured_s"] <= 1260   # total - print, corroborating
    assert a["pauses"] == 1
    assert 1140 <= a["paused_s"] <= 1260
    assert a["printing_s"] == 601                           # excludes the pause
    assert a["wall_s"] == round(end - START.timestamp())   # includes it
    assert a["wall_s"] - a["printing_s"] >= 1140
    hub.crash()


async def test_a_restart_during_a_pause_keeps_one_pause_and_one_record(isolated_dirs):
    pr = Printer()
    a = await Hub(pr).up()
    await a.tick()
    klipper(pr, layer=1, pdur=1, tdur=1)
    await a.tick()
    klipper(pr, layer=20, pdur=600, tdur=600, state="paused")
    await a.tick(advance=60)
    await a.tick(advance=60)
    a.crash()
    pr.t += 60
    klipper(pr, layer=20, pdur=600, tdur=900, state="paused")
    b = await Hub(pr).up()
    await b.tick()
    await b.tick(advance=600)
    klipper(pr, layer=21, pdur=660, tdur=1560)
    await b.tick(advance=60)
    [rec] = b.ledger.attempts("snapmaker-u1")
    assert [e["kind"] for e in rec["events"]].count("pause") == 1       # one pause, not one per piece
    pause = [e for e in rec["events"] if e["kind"] == "pause"][0]
    assert pause["ended_at"] is not None and pause["duration_s"] >= 600
    assert pause["note"] is None            # it was carried over and ended in view, not "resumed while we were away"
    assert [e["kind"] for e in rec["events"]].count("hub_restart") == 1
    b.crash()


async def test_a_print_with_no_printer_clock_falls_back_to_derived_printing_time_and_says_so(isolated_dirs):
    pr = Printer()
    hub = await Hub(pr).up()
    await hub.tick()
    pr.printing(1)
    await hub.tick()
    pr.printing(30)
    await hub.tick(advance=600)
    pr.p.update(state="paused")
    await hub.tick(advance=60)
    await hub.tick(advance=300)
    pr.printing(31)
    await hub.tick(advance=60)
    pr.p.update(state="complete")
    await hub.tick(advance=60)
    [a] = hub.ledger.attempts("snapmaker-u1")
    assert a["printing_s_source"] == "derived"
    assert a["printing_s"] == a["wall_s"] - a["paused_s"] - 0
    assert a["paused_s"] > 0
    hub.crash()
