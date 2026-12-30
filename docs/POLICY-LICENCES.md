# Licences in this repository, and the rules for adding code

| Part | Licence |
| --- | --- |
| `hub/` (including the approval judge in `hub/gate/vendor/`), `desktop/`, `tools/`, `scripts/`, `docs/` | AGPL-3.0-only (`LICENSE`) |
| `PrinterPilot/`, `PrinterPilotShare/`, `PrinterPilotWidgets/`, `PrinterPilotNotifications/`, `PrinterPilotTests/`, `PrinterPilotUITests/`, `PrinterPilot.xcodeproj/`, `ios/ClaudeTabUI/` | Apache-2.0 (`LICENSES/Apache-2.0.txt`) |
| `PrinterPilot/Resources/Fonts/` (Montserrat) | SIL OFL 1.1 (`OFL.txt` beside the fonts) |

Copyright (c) 2026 Owlka Ltd, except where a file says otherwise.

## The rule in one line

Nothing copyleft inside the iPhone app. Copyleft on the computer is fine, with its source offered. Nothing noncommercial anywhere.

GPL and AGPL forbid adding restrictions for whoever receives the code, and the App Store's terms add some, so copyleft code in
an App Store app is a breach whatever the price. That is why the iPhone app is Apache-2.0 and has no third-party code beyond
the font above.

## What the hub uses

| What | Licence | Where it runs | Obligation |
| --- | --- | --- | --- |
| OrcaSlicer | AGPL-3.0 | Separate app on the Mac, invoked by the hub | Offer its source. Never link it into the app. |
| `cadquery-ocp` / OCCT | LGPL-2.1 + exception | Separate CAD worker process | Keep the notice, offer the source. Already recorded in `hub/requirements-cad.txt`. |
| `zeroconf` | LGPL-2.1-or-later | Python import in the hub | Offer the source; it is replaceable, which is what LGPL asks. |
| `paho-mqtt` | EPL-2.0 / EDL-1.0 | Python import in the hub | Keep the notice. |
| `aiohttp`, `cryptography`, `build123d` | Apache-2.0 | Hub | Keep the notice. |
| `httpx` | BSD-3-Clause | Hub, imported lazily by `push.py` | Keep the notice. Needed because **APNs speaks HTTP/2 only** and `aiohttp` cannot. |
| `h2` (via `httpx[http2]`) | MIT | Hub | Keep the notice. |
| `Pillow` | MIT-CMU / HPND | Hub | Keep the notice. |
| `numpy` | BSD-3-Clause | Hub, imported lazily to draw model pictures (`model_preview.py`, `plate_layout.py`, `thumbnails.py`) | Keep the notice. |
| `fast-simplification` | MIT | Hub, imported lazily by `preview3mf.py` to simplify models for the 3D viewer | Keep the notice. |
| Fast-Quadric-Mesh-Simplification (Sven Forstmann) | MIT, Copyright (c) 2014 Sven Forstmann | Hub: the algorithm is ported to Rust in `hub/mesh/src/collapse.rs` | Keep the notice: it is in that file, and `hub/mesh/THIRD-PARTY-NOTICES.txt` ships beside the program with every notice it needs. |
| `rayon`, `flate2`, `crc32fast`, `memchr`, `rustc-hash`, `serde_json` and what they need | MIT or Apache-2.0 | Hub, compiled into `printerpilot-mesh` (`hub/mesh`) | Keep the notices. |
| `zlib-rs` (via `flate2`) | Zlib | Hub, compiled into `printerpilot-mesh` | Keep the notice in source form. |
| `pyobjc-core`, `pyobjc-framework-*` (AVFoundation, CoreMedia, Quartz, Cocoa, CoreAudio) | MIT | Hub, imported lazily by `video.py` | Keep the notice. Needed to compact old recordings into HEVC with the Mac's own AVFoundation: a customer's Mac has no ffmpeg. |
| `trimesh` | MIT | Hub and CAD worker | Keep the notice. |
| `lxml`, `networkx` | BSD-3-Clause | Hub | Keep the notice. |
| `manifold3d` | Apache-2.0 | Hub | Keep the notice. |
| `tzdata` | Apache-2.0 | Hub on Windows | Keep the notice. |
| `aiortc`, `aioice`, `pylibsrtp` | BSD-3-Clause, BSD-3-Clause, MIT | Hub, optional (`requirements-nest.txt`) | Keep the notice. |
| `av` (PyAV) | BSD-3-Clause; the ffmpeg libraries it bundles are LGPL | Hub, optional (`requirements-nest.txt`) | Keep the notice, offer ffmpeg's source. |
| `pyee`, `ifaddr` | MIT | Hub, optional (`requirements-nest.txt`) | Keep the notice. |
| `google-crc32c`, `pyOpenSSL`, `dnspython` | Apache-2.0, Apache-2.0, ISC | Hub, optional (`requirements-nest.txt`) | Keep the notice. |
| `certifi` | MPL-2.0 | CAD worker | Keep the notice; changes to its files stay MPL. |
| The rest of `hub/requirements-cad.lock` (`ezdxf`, `fonttools`, `numpy`, `scipy`, `scikit-learn`, `sympy` and others) | MIT, BSD, Apache-2.0, ISC or PSF, from each package's own metadata | CAD worker | Keep the notices. `bd-materials` states no licence in its metadata: check it before shipping the CAD worker. |
| `pytest`, `pytest-asyncio` | MIT, Apache-2.0 | Tests only | None when not shipped. |
| ha-bambulab (ideas, and one test fixture) | MIT (`LICENSES/ha-bambulab-MIT.txt`) | Hub | Keep the notice. |
| Klipper / Moonraker / Fluidd | GPL-3.0 | **The customer's printer.** We never ship them. | None. Calling an HTTP API is not deriving from it. |
| Spoolman | MIT | Either side | Keep the notice. Usable in the app itself. |
| `claude-local-memory` (Owlka's own memory) | MIT, Copyright (c) 2026 Owlka Ltd | Hub: the SQLite + FTS5 schema and query handling are ported into `chat/memory.py` | Keep the notice. Our own code, so the notice is ours to keep. |

The hub's settings schema and bed sizes (`hub/printerpilot_hub/slicer/data/`, `catalogue.json`) are generated from OrcaSlicer
(AGPL-3.0). Do not move them into the iPhone app.

The desktop app's npm and Cargo dependencies are listed in `desktop/package-lock.json` and `desktop/src-tauri/Cargo.lock`, and the
gate's in `hub/gate/Cargo.lock`; each keeps its own licence.

## Before adding third-party code

1. Which side does it run on? iPhone app: permissive only (MIT, BSD, Apache, ISC, Zlib). Hub or desktop: anything compatible
   with AGPL-3.0, never noncommercial.
2. Read its LICENSE file, not a badge, and add a row to the table above in the same change.
3. No photos or models you did not make or have written permission to share. The apps show a line drawing for every printer
   because the makers' product photos are theirs.
