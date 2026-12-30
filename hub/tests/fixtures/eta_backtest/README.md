# Print history for the estimate backtest

**This is made-up data.** No name, date, time or job id in these files comes from a real print or a real printer.
`make_history.py` writes them from fixed random seeds and reads nothing:

    python3 tests/fixtures/eta_backtest/make_history.py

The files have the shape of Moonraker's `/server/history/list`, with the things the estimate has to cope with: files
printed many times and files printed once, durations from minutes to days, a slicer that runs fast on one printer and
slow on the other, cancelled and shut-down runs, records with no slicer figure, speed changes, very long pauses, a
file re-sliced under the same name, and runs marked "completed" after a couple of minutes.

* `tests/test_eta_backtest.py` scores the estimate over this history and fails if it gets worse.
* `scripts/eta_backtest.py --part baseline` prints the error tables.

The error figures quoted in `printerpilot_hub/eta_blend.py` and in the script were measured on a real history that is
not included, so the script prints different numbers here.
