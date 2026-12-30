"""The layer preview's filament legend: GRAMS per filament, and real filament lengths.

"showing g weight is more useful than m. i have no idea about length but i can judge g." And the metres it showed were
about 30 times too big: Sample_globe_trinket_U1_12h46m.gcode read 336.61 m / 1235.18 m / 87.43 m / 182.53 m, which is
the distance the NOZZLE travels while printing, not the filament it pushes. The file's own figures are 11.6 / 39.5 /
3.0 / 6.0 m and 36.89 / 125.51 / 9.40 / 19.19 g.

REAL FILE: ``fixtures/u1_sample_globe_header.gcode`` is that U1 file's head and its end block, kept verbatim, around
four short lines (one per tool) in place of its 2.2 million lines of print. The Bambu header lines are copied verbatim from
a Bambu Studio 02.09 A1 file (Slippers_94_A1x12, filaments 2 and 4)."""
import math
from pathlib import Path

import pytest

from printerpilot_hub.slicer import toolpaths as T

GLOBE = Path(__file__).parent / "fixtures" / "u1_sample_globe_header.gcode"
GLOBE_FULL = Path.home() / "code/xmas_fair/globe_trinket/out/CHINA_120mm_final/slice/Sample_globe_trinket_U1_12h46m.gcode"


def test_the_u1_globe_legend_is_the_slicers_own_grams_per_filament():
    s = T.summary(T.parse(GLOBE), {})
    assert [t["index"] for t in s["tools"]] == [0, 1, 2, 3]
    assert [t["grams"] for t in s["tools"]] == [36.89, 125.51, 9.40, 19.19]
    assert not any(t["grams_estimated"] for t in s["tools"]) and s["grams_estimated"] is False
    assert s["grams_total"] == 190.98                      # "; total filament used [g] = 190.98"
    # FILAMENT length, from the same header, not the nozzle's path (which here is 30 mm a tool)
    assert [t["length_mm"] for t in s["tools"]] == [11619.2, 39529.8, 2960.2, 6043.7]


def test_a_file_with_no_slicer_figures_estimates_grams_from_the_filament_it_pushes(tmp_path):
    # 100 mm of 1.75 mm filament pushed while the nozzle travels 300 mm, plus a retract and unretract that cancel.
    text = "\n".join(["M83", ";LAYER_CHANGE", ";Z:0.2", "T0", ";TYPE:Outer wall", "G1 X0 Y0 F3000",
                      "G1 X100 Y0 E40", "G1 E-1", "G1 E1", "G1 X100 Y100 E30", "G1 X0 Y100 E30"])
    p = tmp_path / "plain.gcode"
    p.write_text(text)
    s = T.summary(T.parse(p), {})
    (row,) = s["tools"]
    assert row["length_mm"] == 100.0, "filament pushed, not the 300 mm the nozzle moved"
    expected = 100 * math.pi * 1.75 ** 2 / 4 * 1.24 / 1000        # PLA's density when the file names none
    assert row["grams"] == round(expected, 2) and row["grams_estimated"] is True
    assert s["grams_estimated"] is True and s["grams_total"] == round(expected, 2)


def test_absolute_e_with_resets_counts_the_same_filament(tmp_path):
    text = "\n".join(["M82", "G92 E0", ";LAYER_CHANGE", ";Z:0.2", "T1", ";TYPE:Outer wall", "G1 X0 Y0 F3000",
                      "G1 X50 Y0 E20", "G1 E19", "G1 E20", "G92 E0", "G1 X50 Y50 E30",
                      "; filament_density = 1.24,1.32", "; filament_diameter = 1.75,1.75"])
    p = tmp_path / "abs.gcode"
    p.write_text(text)
    (row,) = T.summary(T.parse(p), {})["tools"]
    assert row["index"] == 1 and row["length_mm"] == 50.0
    assert row["grams"] == round(50 * math.pi * 1.75 ** 2 / 4 * 1.32 / 1000, 2), "tool 1's own density"


BAMBU_HEAD = """; HEADER_BLOCK_START
; BambuStudio 02.09.01.70
; model printing time: 14h 53m 51s; total estimated time: 15h 0m 6s
; total layer number: 443
; total filament length [mm] : 95536.05,27572.52
; total filament volume [cm^3] : 229791.13,66319.69
; total filament weight [g] : 289.54,83.56
; filament_density: 1.26,1.26,1.26,1.26
; filament_diameter: 1.75,1.75,1.75,1.75
; max_z_height: 88.80
; filament: 2,4
; HEADER_BLOCK_END
M83
;LAYER_CHANGE
;Z:0.2
T1
;TYPE:Outer wall
G1 X0 Y0 F3000
G1 X50 Y0 E2
T3
G1 X50 Y50 E2
"""


def test_a_bambu_header_gives_grams_per_filament_by_its_filament_number(tmp_path):
    p = tmp_path / "plate_1.gcode"
    p.write_text(BAMBU_HEAD)
    s = T.summary(T.parse(p), {})
    assert [(t["index"], t["grams"], t["length_mm"]) for t in s["tools"]] == [(1, 289.54, 95536.1), (3, 83.56, 27572.5)]
    assert s["grams_total"] == 373.1 and s["grams_estimated"] is False


def test_a_prusa_style_single_tool_file_with_no_t_uses_the_files_total(tmp_path):
    text = "M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X0 Y0 F3000\nG1 X10 Y0 E1\n; filament used [mm] = 1234.5\n" \
           "; filament used [g] = 3.68\n; total filament used [g] = 3.68\n"
    p = tmp_path / "prusa.gcode"
    p.write_text(text)
    s = T.summary(T.parse(p), {})
    assert [(t["index"], t["grams"]) for t in s["tools"]] == [(None, 3.68)] and s["grams_total"] == 3.68


@pytest.mark.skipif(not GLOBE_FULL.exists(), reason="the user's full U1 file is only on the Mac mini")
def test_the_whole_u1_globe_file_reads_191_g_not_1_8_km():
    s = T.summary(T.parse(GLOBE_FULL, budget_s=None), {})
    assert [t["grams"] for t in s["tools"]] == [36.89, 125.51, 9.40, 19.19]
    assert all(t["length_mm"] < 40000 for t in s["tools"])        # was 1,235,180 mm on tool 1
