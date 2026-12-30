"""The phone's copy of the printer-panel shapes is the hub's own output, and stays so.

`PrinterPilotTests/Fixtures/printer-panels.json` is what `printer_panel.py` makes of sample SV08 Max and U1 replies
(`fixtures/moonraker_panel.json`). The iPhone tests decode it, so a hub change to a shape fails HERE, by name, instead of as a
blank section on his phone. Regenerate after a deliberate change with `PP_REGEN_PANEL_WIRE=1 pytest <this file>`.
"""
import json
import os
from pathlib import Path

from printerpilot_hub import printer_panel as P

ROOT = Path(__file__).resolve().parents[2]
WIRE = ROOT / "PrinterPilotTests" / "Fixtures" / "printer-panels.json"
FX = json.loads((Path(__file__).parent / "fixtures" / "moonraker_panel.json").read_text())
# The profile forms the hub passes mid-print on these two printers (safety_profiles.json), as the route computes them.
VERIFIED = {"PAUSE", "RESUME", "CANCEL_PRINT_CONFIRMED", "M220", "M221", "SET_FAN_SPEED", "SET_GCODE_OFFSET",
            "SET_HEATER_TEMPERATURE", "M117", "MAINLED_ON", "MAINLED_OFF", "SET_PIN", "SET_LED", "SET_PURIFIER_MODE"}


def build() -> dict:
    out = {"_about": "Produced by hub/printerpilot_hub/printer_panel.py from the sample SV08 Max and U1 replies in "
                     "hub/tests/fixtures/moonraker_panel.json. Regenerate: hub/tests/test_printer_panel_wire.py."}
    for k, f in FX.items():
        names = [o.split(" ", 1)[1] for o in f["objects_list"] if o.startswith("gcode_macro ")]
        cmds = P.command_catalog(f["help"], names, VERIFIED)
        out[k] = {
            "console": {"entries": P.console_entries(f["gcode_store"], 40)},
            "catalog": {"commands": cmds, "count": len(cmds),
                        "z_offset_save": P.z_offset_save_command({c["name"] for c in cmds}, f["objects_list"])},
            "temps_history": P.temperature_history(f["temperature_store"], 90, 45),
            "system": {"klipper": P.klipper_part(f["info"]),
                       "host": P.host_part(f["proc_stats"], f["system_info"]["system_info"]),
                       "mcus": P.mcus_part(f["mcus"]), "totals": P.totals_part(f["totals"]),
                       "input_shaper": P.shaper_part({"input_shaper": f["settings_input_shaper"]}),
                       "updates": None, "power_devices": None, "save_config_pending": False, "spoolman": False},
            "mesh_profiles": P.mesh_profiles(f["bed_mesh"]),
            "endstops": {"endstops": {"x": "open", "y": "open", "z": "TRIGGERED"}, "state": "idle"},
        }
    return out


def test_the_phones_fixture_is_the_hubs_current_output():
    want = build()
    if os.environ.get("PP_REGEN_PANEL_WIRE"):
        WIRE.write_text(json.dumps(want, indent=1))
    assert json.loads(WIRE.read_text()) == want, "printer-panels.json is stale: regenerate it (see the docstring)"
