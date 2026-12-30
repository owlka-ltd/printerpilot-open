#!/usr/bin/env python3
"""Start a local hub (the real one) in front of a fake Klipper, for the iPhone app's Z-offset tests to talk to.

    hub/.venv/bin/python hub/scripts/z_offset_rig_server.py          # prints one JSON line, then serves until killed

The line carries `hub` (base URL), `token` and `klipper` (the fake printer's URL, whose `/_posted` lists every script it
received). Everything lives in a temp directory; no printer and none of the machine's own hub data is touched.
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp(prefix="pp-zrig-")
for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"), ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    os.makedirs(f"{tmp}/{name}", exist_ok=True)
    os.environ[var] = f"{tmp}/{name}"
os.environ["PRINTERPILOT_NO_AI_AUTOSETUP"] = "1"
os.environ["PRINTERPILOT_NO_HMS_LOOKUP"] = "1"
HUB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HUB), str(HUB / "tests")]

import z_offset_rig as R                      # noqa: E402


async def main() -> None:
    rig = await R.build_rig()
    client = R.hub_client(rig)
    await client.start_server()
    print(json.dumps({"hub": f"http://127.0.0.1:{client.port}", "token": rig.token, "klipper": rig.klipper_url}), flush=True)
    await asyncio.Event().wait()


asyncio.run(main())
