"""The H3C's optional BirdsEye camera. UNVERIFIED AGAINST A FITTED CAMERA: the "fitted" report below is MODELLED on pybambu's own comment
(`support_liveview_cams: [4, 5]`), not captured. The "not fitted" report IS captured: a Bambu H3C's own first-contact file (2026-11),
`ipcam` block copied verbatim except the address.

Nothing here talks to a printer. Each test names the mutation that turns it red."""
import pytest

from printerpilot_hub.drivers import bambu_birdseye as bb
from printerpilot_hub.drivers.base import DriverError
from test_bambu_robust_a import driver

REAL_NOT_FITTED = {"agora_service": "disable", "brtc_service": "enable", "bs_state": 0, "cam_present": [1, 4],
                   "cap_pic_enable": "disable", "current_liveview": 4, "enable_record_cams": [4], "ipcam_dev": "1",
                   "ipcam_record": "enable", "laser_preview_res": 7, "liveview_preview": True, "mode_bits": 2,
                   "resolution": "1080p", "rtsp_url": "rtsps://192.0.2.15:322/streaming/live/1",
                   "support_liveview_cams": [4], "support_record_cams": [4], "timelapse": "disable", "tutk_server": "disable"}


def fitted(current=4, **over):
    ip = {**REAL_NOT_FITTED, "cam_present": [1, 4, 5], "support_liveview_cams": [4, 5], "current_liveview": current, **over}
    return {"gcode_state": "IDLE", "ipcam": ip}


def h3c(state):
    d = driver("H3C", state)

    async def fake_stream():
        yield b"\xff\xd8chamber-or-birdseye\xff\xd9"
    d._rtsps_stream = fake_stream
    return d


async def first(d, cam):
    g = d.camera_stream(cam)
    try:
        return await g.__anext__()
    finally:
        await g.aclose()


def test_the_real_h3c_report_without_the_camera_lists_one_camera():
    """MUTATION: make has_birdseye return True for [1, 4] -- red."""
    d = h3c({"gcode_state": "IDLE", "ipcam": REAL_NOT_FITTED})
    assert [c["id"] for c in d.cameras()] == ["p-cam"]
    assert not bb.has_birdseye({"ipcam": REAL_NOT_FITTED})


def test_a_report_with_no_ipcam_at_all_is_not_a_birdseye():
    assert not bb.has_birdseye({}) and not bb.has_birdseye({"ipcam": "odd"}) and not bb.has_birdseye({"ipcam": {"support_liveview_cams": "x"}})
    assert bb.liveview({"ipcam": {"current_liveview": True}})["current"] is None      # a bool is not a camera number


def test_a_fitted_camera_appears_second_after_the_chamber_camera():
    """MUTATION: put the Birdseye first -- red (an old client reads cameras[0]); drop the append in cameras() -- red."""
    cams = h3c(fitted()).cameras()
    assert [c["id"] for c in cams] == ["p-cam", "p-cam-birdseye"]
    b = cams[1]
    assert b["name"] == "Birdseye" and b["live_url"] == "/v1/cameras/p-cam-birdseye/live" and b["snapshot_url"].endswith("/snapshot")
    assert "note" not in cams[0]


def test_the_note_says_what_is_needed_and_changes_when_it_is_showing():
    cur4 = h3c(fitted(4)).cameras()[1]["note"]
    cur5 = h3c(fitted(5)).cameras()[1]["note"]
    assert "Handy or Bambu Studio" in cur4 and "everyone watching" in cur4
    assert cur5.startswith("Showing now")
    present_only = h3c(fitted(4, support_liveview_cams=[4])).cameras()[1]["note"]
    assert "not offering it for live view yet" in present_only


async def test_while_the_chamber_camera_is_showing_it_serves_and_the_birdseye_refuses_in_words():
    """MUTATION: remove the refusal check in camera_stream -- red (the Birdseye would serve chamber pictures under its name)."""
    d = h3c(fitted(4))
    assert (await first(d, "p-cam")).startswith(b"\xff\xd8")
    with pytest.raises(DriverError) as e:
        await first(d, "p-cam-birdseye")
    assert "showing the chamber camera, not the BirdsEye" in e.value.reason
    assert "does not switch it" in e.value.fix


async def test_while_the_birdseye_is_showing_it_serves_and_the_chamber_camera_does_not_lie():
    d = h3c(fitted(5))
    assert (await first(d, "p-cam-birdseye")).startswith(b"\xff\xd8")
    with pytest.raises(DriverError) as e:
        await first(d, "p-cam")
    assert "showing the BirdsEye camera, not the chamber camera" in e.value.reason


async def test_a_printer_without_a_birdseye_is_unchanged_even_if_it_says_camera_5_is_current():
    """No Birdseye reported: nothing is gated. MUTATION: drop the has_birdseye guard in refusal() -- red."""
    d = h3c({"gcode_state": "IDLE", "ipcam": {**REAL_NOT_FITTED, "current_liveview": 5}})
    assert (await first(d, "p-cam")).startswith(b"\xff\xd8")


def test_the_hub_never_sends_the_camera_switch_command():
    """The hub must not publish `change_liveview_cam_idx`: it would switch Handy's and Studio's view too. MUTATION: add a publish -- red."""
    d = h3c(fitted(4))
    d.cameras()
    assert d._client.published == []
    import inspect
    from printerpilot_hub.drivers import bambu
    src = inspect.getsource(bambu) + inspect.getsource(bb).split('"""', 2)[2]
    assert "change_liveview_cam_idx" not in src


@pytest.mark.parametrize("model,keep", [("A1", "top"), ("Bambu Lab A1", "top"), ("A1 mini", "top"), ("P1S", None), ("H3C", None)])
def test_only_the_low_cameras_ask_for_the_top_of_their_picture_to_be_kept(model, keep):
    """The card's wide box cut the bed off the A1's picture. MUTATION: drop the `keep` line in cameras() -- red."""
    assert driver(model, {"gcode_state": "IDLE"}).cameras()[0].get("keep") == keep
