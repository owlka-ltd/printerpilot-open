"""The H3C's optional BirdsEye camera (he is fitting one). UNVERIFIED UNTIL IT IS FITTED.

WHAT IS KNOWN (read from ha-bambulab / pybambu, which copies Bambu Studio's `LiveviewCameraType`, and from this H3C's own
first-contact report, `~/.local/share/printerpilot/first_contact/h3c-0226-first.json`, no BirdsEye fitted):

* The printer's `ipcam` block lists cameras by number: 4 is the main (chamber) camera, 5 is the BirdsEye. `cam_present` = [1, 4],
  `support_liveview_cams` = [4], `current_liveview` = 4 on a Bambu H3C today. A fitted BirdsEye is expected to turn
  `support_liveview_cams` into [4, 5] (pybambu's own comment shows exactly that) and to add 5 to `cam_present`.
* THERE IS NO SECOND STREAM. The printer's one RTSPS live view (port 322) shows whichever camera `current_liveview` names.
  Changing it is the MQTT command Bambu Studio and Handy send,
  `{"camera": {"sequence_id": "0", "command": "change_liveview_cam_idx", "camera_id": 5, "peer_name": "studio", "version": 1}}`
  on `device/<serial>/request`, and it switches the view for EVERYONE watching (Handy, Studio, this hub).

WHAT THE HUB DOES, AND DOES NOT DO. It lists a second camera, "Birdseye", when the printer reports 5 in `support_liveview_cams`.
It NEVER sends `change_liveview_cam_idx`: that changes the view for other viewers, so it is not for the hub to do unasked. It
serves each camera's pictures only while the printer is actually showing that camera, and otherwise says so in words.
"""
from __future__ import annotations

from typing import Any

MAIN_CAM, BIRDSEYE_CAM = 4, 5
BIRDSEYE_SUFFIX = "-cam-birdseye"


def _ints(v: Any) -> list[int]:
    return [x for x in v if isinstance(x, int) and not isinstance(x, bool)] if isinstance(v, list) else []


def liveview(state: dict[str, Any]) -> dict[str, Any]:
    """What the printer's own report says about its cameras. Pure; tolerant of a missing or odd `ipcam` (an A1, a half report)."""
    ip = state.get("ipcam") if isinstance(state, dict) else None
    ip = ip if isinstance(ip, dict) else {}
    cur = ip.get("current_liveview")
    return {"current": cur if isinstance(cur, int) and not isinstance(cur, bool) else None,
            "supported": _ints(ip.get("support_liveview_cams")), "present": _ints(ip.get("cam_present"))}


def has_birdseye(state: dict[str, Any]) -> bool:
    lv = liveview(state)
    return BIRDSEYE_CAM in lv["supported"] or BIRDSEYE_CAM in lv["present"]


def birdseye_entry(base: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """The list entry for the second camera: `base` is `Driver.camera_entry(id + '-cam-birdseye', 'Birdseye')`."""
    lv = liveview(state)
    if BIRDSEYE_CAM not in lv["supported"]:
        note = "The printer reports a BirdsEye camera but is not offering it for live view yet."
    elif lv["current"] == BIRDSEYE_CAM:
        note = "Showing now. The printer has one video stream, so this replaces the chamber view for everyone watching."
    else:
        note = ("Needs the printer's live view switched to the BirdsEye camera (in Bambu Handy or Bambu Studio). "
                "The printer shows one camera at a time, so switching changes it for everyone watching.")
    return {**base, "note": note}


def refusal(camera_id: str, state: dict[str, Any]) -> tuple[str, str] | None:
    """(reason, fix) when the printer's one live view is NOT showing the camera asked for; None when it is, or when no
    BirdsEye is reported at all (then nothing changes from before: the one camera is the chamber camera)."""
    if not has_birdseye(state):
        return None
    lv = liveview(state)
    want_birdseye = camera_id.endswith(BIRDSEYE_SUFFIX)
    showing_birdseye = lv["current"] == BIRDSEYE_CAM
    if want_birdseye and BIRDSEYE_CAM not in lv["supported"]:
        return ("The printer is not offering the BirdsEye camera for live view yet.",
                "Check the BirdsEye camera is connected (Bambu's guide: replace-birdseye-camera) and try again.")
    if want_birdseye and not showing_birdseye:
        return ("The printer's live view is showing the chamber camera, not the BirdsEye.",
                "Switch the live view to the BirdsEye camera in Bambu Handy or Bambu Studio. "
                "PrinterPilot does not switch it, because that changes the view for everyone watching.")
    if not want_birdseye and showing_birdseye:
        return ("The printer's live view is showing the BirdsEye camera, not the chamber camera.",
                "Switch the live view back to the chamber camera in Bambu Handy or Bambu Studio.")
    return None
