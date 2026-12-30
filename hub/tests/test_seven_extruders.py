"""A printer with more than four extruders (Sovol M1D: T0-T6) is read in full; the U1 and one-head printers are
unchanged. Each test fails if the four-name lists in drivers/moonraker.py or tool_map.PHYSICAL_HEAD_LIMIT = 4 return."""
from __future__ import annotations

import pytest

from printerpilot_hub import tool_map
from printerpilot_hub.drivers import moonraker as mk
from printerpilot_hub.drivers.moonraker import MoonrakerDriver

NAMES7 = ["extruder"] + [f"extruder{i}" for i in range(1, 7)]


def _status(names, active="extruder5"):
    o = {"print_stats": {"state": "standby", "filename": "", "info": {}},
         "heater_bed": {"temperature": 25.0, "target": 0.0},
         "toolhead": {"extruder": active}}
    for i, n in enumerate(names):
        o[n] = {"temperature": 20.0 + i, "target": 0.0, "state": "ACTIVATE" if n == active else "STANDBY"}
    return o


def _driver(names):
    d = MoonrakerDriver({"id": "m1d", "family": "moonraker", "brand": "Sovol", "model": "M1D"}, "127.0.0.1:1")
    d._objects_list = set(names) | {"print_stats", "toolhead", "heater_bed"}
    return d


def test_seven_nozzles_are_reported_with_their_temperatures():
    st = mk.parse_status(_status(NAMES7), printer_id="m1d")
    assert [n["id"] for n in st["temps"]["nozzles"]] == NAMES7
    assert [n["current"] for n in st["temps"]["nozzles"]] == [20.0 + i for i in range(7)]


def test_the_active_tool_beyond_the_fourth_is_found():
    st = mk.parse_status(_status(NAMES7, active="extruder5"), printer_id="m1d")
    assert st["temps"]["nozzles"][5]["id"] == "extruder5"
    assert mk._tool_index("extruder6") == 6


def test_u1_four_heads_and_single_head_are_unchanged():
    four = mk.parse_status(_status(NAMES7[:4], active="extruder2"), printer_id="u1")
    assert [n["id"] for n in four["temps"]["nozzles"]] == NAMES7[:4]
    one = mk.parse_status(_status(["extruder"], active="extruder"), printer_id="sv08")
    assert [n["id"] for n in one["temps"]["nozzles"]] == ["extruder"]


def test_head_count_is_what_the_printer_has():
    assert _driver(NAMES7)._head_count() == 7
    assert _driver(NAMES7[:4])._head_count() == 4
    assert _driver(["extruder"])._head_count() == 1
    assert _driver([])._head_count() == 1
    assert _driver(NAMES7)._multi_head() is True


def test_a_ninth_extruder_is_beyond_the_cap():
    names = ["extruder"] + [f"extruder{i}" for i in range(1, 10)]
    assert _driver(names)._head_count() == mk.MAX_EXTRUDERS == 8


def test_all_seven_are_subscribed_and_only_those_the_printer_has():
    assert [n for n in _driver(NAMES7)._wanted() if n.startswith("extruder")] == NAMES7
    assert [n for n in _driver(NAMES7[:4])._wanted() if n.startswith("extruder")] == NAMES7[:4]


def test_nozzles_and_limits_read_all_seven_sections():
    settings = {n: {"nozzle_diameter": 0.4, "max_temp": 300.0 - i} for i, n in enumerate(NAMES7)}
    settings["heater_bed"] = {"max_temp": 120.0}
    assert mk.nozzles_from_config(settings) == [0.4] * 7
    assert mk.temp_limits_from_config(settings)["nozzle_max_c"] == 294.0   # the weakest of the SEVEN


def test_a_mapping_to_head_six_is_accepted_on_seven_heads_and_refused_on_four():
    assert tool_map.validate_mapping([6, 5], tools=[0, 1], head_count=7) == [(0, 6), (1, 5)]
    with pytest.raises(tool_map.MappingProblem):
        tool_map.validate_mapping([6], tools=[0], head_count=4)
