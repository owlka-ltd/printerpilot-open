"""The made-up workshop's fake Bambu echoes `ams_filament_setting` into its NEXT report (wave 3, D1), so a sweep sees the whole
colour-set loop (tap, send, the printer's own report, the dot goes solid) without a printer.

MUTATION: delete the `ams_filament_setting` branch in tools/workshop/fake_bambu.py `_apply` -> every test here fails.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from workshop import fake_bambu  # noqa: E402


class _Log:
    def write(self, **kw):
        pass


def _state(tmp_path):
    return fake_bambu.BambuState({"id": "bambu-a1", "serial": "SIM", "model": "A1"}, tmp_path, _Log(), None)


def _say(st, **body):
    return st.apply("device/SIM/request", {"print": {"command": "ams_filament_setting", "sequence_id": "9", **body}})


def _tray(st, i):
    return st.snapshot()["print"]["ams"]["ams"][0]["tray"][i]


def test_the_next_report_carries_the_new_colour_and_nothing_else_changes(tmp_path):
    st = _state(tmp_path)
    before = dict(_tray(st, 2))
    _say(st, ams_id=0, tray_id=2, tray_color="1E90FFFF")
    after = _tray(st, 2)
    assert after["tray_color"] == "1E90FFFF" and after["cols"] == ["1E90FFFF"]
    assert {k: v for k, v in after.items() if k not in ("tray_color", "cols")} == {k: v for k, v in before.items() if k not in ("tray_color", "cols")}
    assert _tray(st, 1)["tray_color"] != "1E90FFFF"        # the other trays are untouched


def test_the_fields_the_command_echoes_are_written_as_sent(tmp_path):
    st = _state(tmp_path)
    _say(st, ams_id=0, tray_id=0, tray_color="FF0000FF", tray_type="PETG", tray_info_idx="GFG00", nozzle_temp_min=220, nozzle_temp_max=250)
    t = _tray(st, 0)
    assert (t["tray_type"], t["tray_info_idx"], t["nozzle_temp_min"], t["nozzle_temp_max"]) == ("PETG", "GFG00", "220", "250")


def test_the_external_spool_is_ams_255_tray_254(tmp_path):
    st = _state(tmp_path)
    _say(st, ams_id=255, tray_id=254, tray_color="00FF00FF", tray_type="PLA")
    assert st.snapshot()["print"]["vt_tray"]["tray_color"] == "00FF00FF"


def test_an_unknown_tray_changes_nothing(tmp_path):
    st = _state(tmp_path)
    before = st.snapshot()["print"]["ams"]
    assert "ignored" in _say(st, ams_id=0, tray_id=9, tray_color="FF0000FF")
    assert "ignored" in _say(st, tray_color="FF0000FF")
    assert st.snapshot()["print"]["ams"] == before
