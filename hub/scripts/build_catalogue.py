#!/usr/bin/env python3
"""Generate hub/printerpilot_hub/catalogue.json. Edit the tables here, then re-run.

Shapes are our own editorial classification (they pick the line-art illustration), not vendor claims.
`validated: true` means the driver has been run against that real model; everything else is a best
guess from public protocol notes and is shown to the user as such.
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "printerpilot_hub" / "catalogue.json"

FIELDS = {
    "moonraker": ["host"], "bambu": ["host", "serial", "access_code"], "creality": ["host"],
    "elegoo": ["host"], "prusalink": ["host", "api_key"], "flashforge": ["host"],
    "anycubic": ["host"], "octoprint": ["host", "api_key"], "snapmaker2": ["host"],
}

STEPS = {
    "moonraker": [
        ("Make sure the printer and the hub are on the same Wi-Fi or network.", "net_same_wifi"),
        ("Open the printer's web page (Mainsail or Fluidd). Its address in the browser bar, without the port, is what we need.", "moonraker_find_host"),
        ("Type that address into the Host box and tap Pair.", "enter_host"),
    ],
    "bambu": [
        ("Choose how you want to use this printer. Watch only keeps Bambu's own app and cloud working. Full control needs LAN Only mode, which signs the printer out of Bambu Handy and the Bambu cloud.", "bambu_choice"),
        ("On the printer screen open Settings, then Network (WLAN), and switch on LAN Only Mode. Newer firmware also asks you to switch on Developer Mode in the same place.", "bambu_lan_mode"),
        ("On the same screen read the Access Code (8 characters). Enter it in the Access code box.", "bambu_access_code"),
        ("Find the serial number: Settings, then Device, or the sticker on the back of the printer. Enter it in the Serial box.", "bambu_serial"),
        ("Enter the printer's IP address (shown on the same Network screen) and tap Pair. We never ask for your Bambu account password.", "enter_host"),
    ],
    "creality": [
        ("Make sure the printer is on your Wi-Fi and that it runs Creality OS (K1, K2, Ender-3 V3 and Hi do).", "net_same_wifi"),
        ("On the printer screen open Settings, then Network, and note the IP address.", "creality_ip"),
        ("Type the IP address into the Host box and tap Pair.", "enter_host"),
    ],
    "elegoo": [
        ("Make sure the printer is on your Wi-Fi.", "net_same_wifi"),
        ("On the printer screen open Settings, then Network, and note the IP address.", "elegoo_ip"),
        ("Type the IP address into the Host box and tap Pair. Elegoo printers allow only a few connections, so the hub shares one with the app.", "enter_host"),
    ],
    "prusalink": [
        ("Make sure the printer is on your network.", "net_same_wifi"),
        ("On the printer screen open Settings, then Network, then PrusaLink. Note the IP address and the API key shown there.", "prusalink_key"),
        ("Enter the IP address and the API key and tap Pair.", "enter_host"),
    ],
    "flashforge": [
        ("Make sure the printer is on your Wi-Fi.", "net_same_wifi"),
        ("On the printer screen open Settings, then Network, and switch on LAN mode. Note the IP address.", "flashforge_lan"),
        ("Type the IP address into the Host box and tap Pair.", "enter_host"),
    ],
    "anycubic": [
        ("Make sure the printer is on your Wi-Fi.", "net_same_wifi"),
        ("On the printer screen open Settings, then Network, and note the IP address.", "anycubic_ip"),
        ("Type the IP address into the Host box and tap Pair.", "enter_host"),
    ],
    "octoprint": [
        ("Open OctoPrint in your browser. The address in the browser bar is the Host.", "octoprint_host"),
        ("In OctoPrint open Settings, then Application Keys (or API), and create a key for PrinterPilot.", "octoprint_key"),
        ("Enter the address and the key and tap Pair.", "enter_host"),
    ],
    "snapmaker2": [
        ("Make sure the printer and the controller screen are on your Wi-Fi.", "net_same_wifi"),
        ("On the Snapmaker touchscreen open Settings, then Network, and note the IP address.", "snapmaker2_ip"),
        ("Enter the IP address and tap Pair. Confirm the connection on the touchscreen when it asks.", "enter_host"),
    ],
}
U1_STEPS = [
    ("Make sure the U1 is on your Wi-Fi.", "net_same_wifi"),
    ("On the U1 screen open Settings, then Network, and note the IP address.", "u1_ip"),
    ("Type the IP address into the Host box and tap Pair.", "enter_host"),
]

# brand id, brand name, default family, [(model id, model name, shape, validated, family override, note)]
B = [
    ("bambu", "Bambu Lab", "bambu", [
        ("x1-carbon", "X1 Carbon", "corexy_enclosed", False, None, ""),
        ("x1", "X1", "corexy_enclosed", False, None, ""),
        ("x1e", "X1E", "corexy_enclosed", False, None, ""),
        ("p1p", "P1P", "corexy_open", False, None, ""),
        ("p1s", "P1S", "corexy_enclosed", False, None, ""),
        ("p2s", "P2S", "corexy_enclosed", False, None, ""),
        ("a1", "A1", "bedslinger", True, None, ""),
        ("a1-mini", "A1 mini", "bedslinger", False, None, ""),
        ("h2d", "H2D", "idex", False, None, "Dual nozzle; camera is RTSP, which the hub does not read yet."),
        ("h2s", "H2S", "corexy_enclosed", False, None, "Camera is RTSP, which the hub does not read yet."),
        ("h2c", "H2C", "toolchanger", False, None, "Camera is RTSP, which the hub does not read yet."),
    ]),
    ("creality", "Creality", "creality", [
        ("k1", "K1", "corexy_enclosed", False, None, ""),
        ("k1c", "K1C", "corexy_enclosed", False, None, ""),
        ("k1-max", "K1 Max", "corexy_enclosed", False, None, ""),
        ("k2-plus", "K2 Plus", "corexy_enclosed", False, None, ""),
        ("k2", "K2", "corexy_enclosed", False, None, ""),
        ("ender-3-v3", "Ender-3 V3", "bedslinger", False, None, ""),
        ("ender-3-v3-ke", "Ender-3 V3 KE", "bedslinger", False, None, ""),
        ("hi", "Hi", "corexy_enclosed", False, None, ""),
    ]),
    ("elegoo", "Elegoo", "elegoo", [
        ("centauri-carbon", "Centauri Carbon", "corexy_enclosed", False, None, ""),
        ("neptune-4", "Neptune 4", "bedslinger", False, "moonraker", "Ships with Klipper and Moonraker."),
        ("neptune-4-pro", "Neptune 4 Pro", "bedslinger", False, "moonraker", "Ships with Klipper and Moonraker."),
        ("saturn-4-ultra", "Saturn 4 Ultra", "resin", False, None, ""),
        ("mars-5-ultra", "Mars 5 Ultra", "resin", False, None, ""),
    ]),
    ("sovol", "Sovol", "moonraker", [
        ("sv06", "SV06", "bedslinger", False, None, "Needs a Klipper build with Moonraker."),
        ("sv07", "SV07", "bedslinger", False, None, ""),
        ("sv08", "SV08", "corexy_enclosed", False, None, ""),
        ("sv08-max", "SV08 Max", "corexy_enclosed", True, None, ""),
        ("m1d", "M1D", "corexy_enclosed", False, None, "Shape is our best guess."),
    ]),
    ("snapmaker", "Snapmaker", "snapmaker2", [
        ("u1", "U1", "toolchanger", True, "moonraker", "Four toolheads. Stop uses the printer's own cancel command and always asks you to confirm."),
        ("snapmaker-2-a150", "2.0 A150", "bedslinger", False, None, ""),
        ("snapmaker-2-a250", "2.0 A250", "bedslinger", False, None, ""),
        ("snapmaker-2-a350", "2.0 A350", "bedslinger", False, None, ""),
        ("j1", "J1", "idex", False, None, ""),
        ("artisan", "Artisan", "bedslinger", False, None, ""),
    ]),
    ("prusa", "Prusa", "prusalink", [
        ("mk4", "MK4 / MK4S", "bedslinger", False, None, ""),
        ("core-one", "Core One", "corexy_enclosed", False, None, ""),
        ("mini-plus", "MINI+", "bedslinger", False, None, ""),
        ("xl", "XL", "toolchanger", False, None, ""),
    ]),
    ("anycubic", "Anycubic", "anycubic", [
        ("kobra-3", "Kobra 3", "bedslinger", False, None, ""),
        ("kobra-s1", "Kobra S1", "corexy_enclosed", False, None, ""),
    ]),
    ("qidi", "Qidi", "moonraker", [
        ("q1-pro", "Q1 Pro", "corexy_enclosed", False, None, ""),
        ("plus4", "Plus4", "corexy_enclosed", False, None, ""),
        ("q2", "Q2", "corexy_enclosed", False, None, ""),
        ("x-max-4", "X-Max 4", "corexy_enclosed", False, None, ""),
    ]),
    ("flashforge", "Flashforge", "flashforge", [
        ("adventurer-5m", "Adventurer 5M", "corexy_enclosed", False, None, ""),
        ("adventurer-5m-pro", "Adventurer 5M Pro", "corexy_enclosed", False, None, ""),
        ("ad5x", "AD5X", "corexy_enclosed", False, None, ""),
    ]),
    ("voron", "Voron", "moonraker", [
        ("voron-2-4", "Voron 2.4", "corexy_enclosed", False, None, ""),
        ("voron-trident", "Voron Trident", "corexy_enclosed", False, None, ""),
        ("voron-0", "Voron 0", "corexy_enclosed", False, None, ""),
    ]),
    ("lightmake", "LightMake", "moonraker", [
        ("l4", "L4", "multihead", False, None, "Likely Klipper. Shape is our best guess until a unit is tested."),
    ]),
    ("co-print", "Co Print", "moonraker", [
        ("quadro", "Quadro", "multihead", False, None, "Likely Klipper. Shape is our best guess until a unit is tested."),
    ]),
    ("atomform", "AtomForm", "moonraker", [
        ("palette-300", "Palette 300", "corexy_enclosed", False, None, "Unknown until units ship. Watch only until then."),
    ]),
    ("axiloop", "AxiLoop", "moonraker", [
        ("mc8", "MC8", "multihead", False, None, "Eight toolheads. Unknown until units ship. Watch only until then."),
    ]),
    ("other", "Other / not listed", "moonraker", [
        ("klipper", "Any Klipper printer (Moonraker)", "corexy_enclosed", False, None, "Works with anything running Moonraker."),
        ("octoprint", "Any printer running OctoPrint", "bedslinger", False, "octoprint", "Watch only."),
    ]),
]


def build() -> dict:
    brands = []
    for bid, bname, bfam, models in B:
        out = []
        for mid, mname, shape, validated, fam_override, note in models:
            fam = fam_override or bfam
            steps = U1_STEPS if (bid, mid) == ("snapmaker", "u1") else STEPS[fam]
            fam_fields = FIELDS[fam]
            out.append({
                "id": mid, "name": mname, "family": fam, "shape": shape,
                "tier_hint": "control" if fam in ("moonraker", "bambu") and validated else "watch",
                "validated": validated, "fields": fam_fields,
                "pairing_steps": [{"text": t, "image_key": k} for t, k in steps],
                **({"note": note} if note else {}),
            })
        brands.append({"id": bid, "name": bname, "models": out})
    return {"version": 1, "brands": brands}


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), indent=1) + "\n")
    print("wrote", OUT, sum(len(b["models"]) for b in build()["brands"]), "models")
