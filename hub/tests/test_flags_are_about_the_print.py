"""The flags list is about the PRINT.

The user, build 40: dozens of "offline -> printing", "recording resumed after a hub restart", and a false "print ended:
unknown" on an SV08 that was still printing at layer 26/109. The false end came from the printer's print clock being read out
of order by 9 s (74672.7 then 74663.6), which `print_boundary` took for a new print starting.

Drives the real Recorder with fakes. No printer is touched.
"""
from printerpilot_hub.print_identity import print_boundary
from test_fold_reason_is_true import _flags, _record, _running_print
from test_one_print_one_record import Printer


def test_a_clock_read_out_of_order_mid_print_is_not_a_new_print():
    # the SV08 reading: 9 s back on a 74,000 s clock, 3 s after the previous read
    assert not print_boundary(print_s_before=74672.7, print_s_now=74663.6, since_s=3.0)


def test_a_clock_back_at_the_start_is_still_a_new_print():
    assert print_boundary(print_s_before=74672.7, print_s_now=4.0, since_s=10.0)
    assert print_boundary(print_s_before=9005.0, print_s_now=4.0)          # callers with no timing keep the old rule


async def test_a_jumpy_print_clock_neither_ends_nor_flags_a_running_print(isolated_dirs):
    pr = Printer()
    hub = await _running_print(pr)                       # clock 9005
    pr.p["job"]["print_duration_s"] = 8995.0             # read out of order, 10 s back, 5 s later
    await hub.tick(advance=5)
    pr.p["job"]["print_duration_s"] = 9015.0
    await hub.tick(advance=5)
    assert not any("print ended" in f or "kept running" in f for f in _flags(hub)), _flags(hub)
    assert hub.ledger.attempts("snapmaker-u1")[0]["outcome"] in (None, "unknown")
    assert len(hub.ledger.attempts("snapmaker-u1")) == 1
    hub.crash()


async def test_a_state_change_through_offline_is_not_flagged(isolated_dirs):
    pr = Printer()
    hub = await _running_print(pr)
    pr.p.update(state="offline", online=False)
    await hub.tick(advance=5)
    pr.p.update(state="printing", online=True)
    await hub.tick(advance=5)
    assert not any("offline" in f for f in _flags(hub)), _flags(hub)
    hub.crash()
