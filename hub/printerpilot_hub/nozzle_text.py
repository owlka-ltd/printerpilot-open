"""The one place the words for "this file was made for a different nozzle" live.

The preflight check (before a send) and the adapt path (when a profile is chosen) both say this, and two copies of a
sentence drift apart and one of them stops being maintained. No imports, so either side can use it without a cycle.

WORTH A LOOK, NOT A STOP: the customer may have changed the nozzle since, and the printer's config is only as fresh as the last
time it was told. A mismatch prints badly rather than not at all, so nothing here refuses.
"""
from __future__ import annotations

NOZZLE_SLACK_MM = 0.05


def _fmt(mm: float) -> str:
    return f"{mm:g}mm"


def mismatch_sentence(file_mm: float, fitted: list[float], printer_name: str) -> str | None:
    """None when the file's nozzle matches every fitted nozzle; otherwise one plain sentence. ``fitted`` is per extruder,
    in order, so a toolchanger with different nozzles is described rather than collapsed."""
    if not fitted or all(abs(file_mm - f) <= NOZZLE_SLACK_MM for f in fitted):
        return None
    distinct = sorted(set(round(f, 3) for f in fitted))
    if len(distinct) == 1:
        return (f"This file was sliced for a {_fmt(file_mm)} nozzle and {printer_name} says it has a "
                f"{_fmt(distinct[0])} one fitted.")
    per_tool = ", ".join(f"tool {i + 1} {_fmt(f)}" for i, f in enumerate(fitted))
    return (f"This file was sliced for a {_fmt(file_mm)} nozzle and {printer_name} says it has different nozzles "
            f"fitted ({per_tool}).")
