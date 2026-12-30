"""Wave 3, feature (c): a picture with the notification. Which picture, frozen once, size-capped, pruned, served, and
never at the cost of the text.

Nothing here touches the network, a camera or Apple: every source and the APNs transport are fakes.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import stat

import pytest
from PIL import Image

from printerpilot_hub import notice_pictures as np_
from printerpilot_hub import overview
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import PushSender
from printerpilot_hub.state import HubState

from test_push import FakeKeychain, FakeState, FakeTransport, p8_pem

NOW = 1_791_000_000.0


def png(w=64, h=48, colour=(200, 30, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(out, "PNG")
    return out.getvalue()


def noisy(w, h) -> bytes:
    """A picture that does not compress, so the size cap has to work."""
    out = io.BytesIO()
    Image.frombytes("RGB", (w, h), os.urandom(w * h * 3)).save(out, "PNG")
    return out.getvalue()


class Sources:
    """Fake picture sources that record what was asked."""

    def __init__(self, frame=None, frame_age=10.0, snap=None, model=None, model_source="embedded", raises=()):
        self.asked: list[str] = []
        self._frame, self._age, self._snap, self._model, self._msrc = frame, frame_age, snap, model, model_source
        self._raises = raises

    def sources(self) -> np_.Sources:
        async def frame(pid):
            self.asked.append("frame")
            if "frame" in self._raises:
                raise OSError("disk")
            return (self._frame, NOW - self._age) if self._frame else None

        async def snapshot(pid):
            self.asked.append("snapshot")
            if "snapshot" in self._raises:
                raise TimeoutError
            return self._snap

        async def model(pid):
            self.asked.append("model")
            return (self._model, self._msrc) if self._model else None
        return np_.Sources(frame=frame, snapshot=snapshot, model=model)


def store(tmp_path, src: Sources | None = None, **kw) -> np_.NoticePictures:
    return np_.NoticePictures(tmp_path / "notice_pictures", src.sources() if src else None, clock=lambda: NOW, **kw)


# ---- which picture, per event ---------------------------------------------------------------------------------

@pytest.mark.parametrize("event", ["print_complete", "print_error", "print_paused"])
async def test_a_fresh_recorder_frame_is_the_picture_and_no_camera_is_woken(tmp_path, event):
    src = Sources(frame=png(), frame_age=60, snap=png(colour=(0, 0, 255)), model=png())
    got = await store(tmp_path, src).freeze(event, {"printerId": "a1"})
    assert got["picture"] == "camera"
    assert src.asked == ["frame"]


@pytest.mark.parametrize("event", ["print_complete", "print_error", "print_paused"])
async def test_a_frame_older_than_120_s_is_not_used_a_snapshot_is_taken(tmp_path, event):
    src = Sources(frame=png(), frame_age=121, snap=png(colour=(0, 0, 255)), model=png())
    got = await store(tmp_path, src).freeze(event, {"printerId": "a1"})
    assert got["picture"] == "camera" and src.asked == ["frame", "snapshot"]


@pytest.mark.parametrize("event", ["print_complete", "print_error", "print_paused"])
async def test_no_camera_means_the_model_render(tmp_path, event):
    src = Sources(frame=None, snap=None, model=png())
    got = await store(tmp_path, src).freeze(event, {"printerId": "a1"})
    assert got["picture"] == "model"


async def test_a_camera_that_fails_falls_to_the_model_not_to_an_error(tmp_path):
    src = Sources(frame=png(), raises=("frame", "snapshot"), model=png())
    got = await store(tmp_path, src).freeze("print_error", {"printerId": "a1"})
    assert got["picture"] == "model"


async def test_first_layer_is_camera_or_nothing_never_the_model(tmp_path):
    assert (await store(tmp_path, Sources(frame=png())).freeze("first_layer_done", {"printerId": "a1"}))["picture"] \
        == "camera"
    src = Sources(frame=None, snap=None, model=png())
    assert await store(tmp_path, src).freeze("first_layer_done", {"printerId": "a1"}) is None
    assert "model" not in src.asked


@pytest.mark.parametrize("event", ["print_started", "print_cancelled", "pause_forecast", "reel_runs_out", "ams_damp",
                                   "chat_reply", "connection_lost"])
async def test_events_that_were_not_asked_for_carry_no_picture(tmp_path, event):
    src = Sources(frame=png(), snap=png(), model=png())
    assert await store(tmp_path, src).freeze(event, {"printerId": "a1"}) is None
    assert src.asked == []


async def test_the_shutdown_followup_note_carries_no_picture_but_the_shutdown_does(tmp_path):
    src = Sources(frame=png())
    pics = store(tmp_path, src)
    assert await pics.freeze("print_error", {"printerId": "a1", "incident": "printer_shutdown_followup"}) is None
    assert (await pics.freeze("print_error", {"printerId": "a1", "incident": "printer_shutdown"}))["picture"] == "camera"


@pytest.mark.parametrize("source", ["gcode_preview", "layers", "camera", "none", "toolpath"])
async def test_never_a_gcode_layer_preview_or_any_source_that_is_not_a_model_render(tmp_path, source):
    src = Sources(frame=None, snap=None, model=png(), model_source=source)
    assert await store(tmp_path, src).freeze("print_complete", {"printerId": "a1"}) is None
    # and the store itself refuses any kind but camera / model
    if source != "camera":
        assert store(tmp_path).store(png(), source, printer_id="a1", event="print_complete") is None


def test_the_module_never_imports_the_gcode_preview():
    text = open(np_.__file__).read()
    assert "import gcode_preview" not in text and "from .gcode_preview" not in text and "gcode_preview import" not in text


# ---- frozen once, capped, private, pruned ---------------------------------------------------------------------

async def test_the_picture_is_frozen_once_as_a_private_capped_jpeg(tmp_path):
    pics = store(tmp_path, Sources(frame=noisy(3000, 2000)))
    got = await pics.freeze("print_complete", {"printerId": "a1"})
    path = tmp_path / "notice_pictures" / f"{got['notice_id']}.jpg"
    data = path.read_bytes()
    assert data[:3] == b"\xff\xd8\xff"                    # a JPEG
    assert len(data) <= np_.MAX_BYTES
    assert max(Image.open(io.BytesIO(data)).size) <= np_.MAX_SIDE
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # Frozen: the source changing afterwards does not change what is served for this notice.
    before = pics.get(got["notice_id"])
    assert before == (data, "camera")


async def test_each_push_freezes_its_own_picture(tmp_path):
    pics = store(tmp_path, Sources(frame=png()))
    a = await pics.freeze("print_paused", {"printerId": "a1"})
    b = await pics.freeze("print_paused", {"printerId": "a1"})
    assert a["notice_id"] != b["notice_id"]
    assert len(list((tmp_path / "notice_pictures").glob("*.jpg"))) == 2


def test_pruned_after_seven_days_and_past_200(tmp_path):
    t = [NOW]
    pics = np_.NoticePictures(tmp_path / "np", None, clock=lambda: t[0], keep_n=3)
    old = pics.store(png(), "camera", printer_id="a1", event="print_complete", at=NOW - 8 * 86400)
    ids = [pics.store(png(), "camera", printer_id="a1", event="print_complete", at=NOW - i) for i in range(4)]
    assert pics.get(old) is None and not (tmp_path / "np" / f"{old}.jpg").exists()
    assert pics.get(ids[3]) is None                      # the oldest of four, past keep_n=3
    assert all(pics.get(i) for i in ids[:3])
    assert np_.KEEP_N == 200 and np_.KEEP_S == 7 * 86400


def test_the_index_survives_a_restart(tmp_path):
    a = np_.NoticePictures(tmp_path / "np", None, clock=lambda: NOW)
    nid = a.store(png(), "model", printer_id="a1", event="print_error", alert_id="hms-1")
    b = np_.NoticePictures(tmp_path / "np", None, clock=lambda: NOW)
    assert b.get(nid)[1] == "model"
    assert b.latest("a1", alert_id="hms-1")["notice_id"] == nid


# ---- the sender: mutable-content only with a picture, and the text always goes ---------------------------------

def real_sender(tmp_path, pics):
    t = FakeTransport()
    s = PushSender(FakeState(), credentials=FakeKeychain({"key_id": "ABC123DEFG", "team_id": "YOURTEAMID",
                                                          "key_p8": p8_pem()}),
                   transport=t, bundle_id="com.owlkaltd.printerpilot", clock=lambda: NOW)

    async def deco(event, data):
        return await pics.freeze(event, data)
    s.decorate = deco
    return s, t


async def test_mutable_content_and_the_notice_id_are_sent_only_when_a_picture_exists(tmp_path):
    s, t = real_sender(tmp_path, store(tmp_path, Sources(frame=png())))
    await s.send(event="print_complete", title="A1 finished a print.", body="", data={"printerId": "a1"})
    p = t.calls[-1]["payload"]
    assert p["aps"]["mutable-content"] == 1
    assert p["picture"] == "camera" and p["printerId"] == "a1" and np_.valid_id(p["notice_id"])

    s2, t2 = real_sender(tmp_path, store(tmp_path, Sources()))           # no camera, no model
    await s2.send(event="print_complete", title="A1 finished a print.", body="", data={"printerId": "a1"})
    p2 = t2.calls[-1]["payload"]
    assert "mutable-content" not in p2["aps"] and "notice_id" not in p2 and "picture" not in p2


async def test_a_picture_that_hangs_or_raises_still_delivers_the_text(tmp_path, monkeypatch):
    from printerpilot_hub import push
    monkeypatch.setattr(push, "PICTURE_BUDGET_S", 0.05)
    for behaviour in ("hang", "raise"):
        t = FakeTransport()
        s = PushSender(FakeState(), credentials=FakeKeychain({"key_id": "ABC123DEFG", "team_id": "YOURTEAMID",
                                                              "key_p8": p8_pem()}), transport=t, clock=lambda: NOW)

        async def deco(event, data, b=behaviour):
            if b == "hang":
                await asyncio.sleep(10)
            raise RuntimeError("camera on fire")
        s.decorate = deco
        out = await s.send(event="print_error", title="Print failed", body="It stopped.", data={"printerId": "a1"})
        assert out and out[0].ok, behaviour
        p = t.calls[-1]["payload"]
        assert p["aps"]["alert"] == {"title": "Print failed", "body": "It stopped."}
        assert "mutable-content" not in p["aps"]


async def test_no_phone_or_no_key_means_no_camera_is_read(tmp_path):
    src = Sources(frame=png())
    s = PushSender(FakeState(tokens=()), credentials=FakeKeychain({"key_id": "A", "team_id": "B", "key_p8": p8_pem()}),
                   transport=FakeTransport(), clock=lambda: NOW)
    pics = store(tmp_path, src)
    s.decorate = lambda e, d: pics.freeze(e, d)
    assert await s.send(event="print_complete", title="t", body="b", data={"printerId": "a1"}) == []
    assert src.asked == []


async def test_print_notices_installs_the_hook_on_the_shared_sender(tmp_path):
    """The recorder's own print-finished buzz calls `PushSender.send` directly, so the hook must be on the SENDER."""
    s, t = real_sender(tmp_path, None)
    s.decorate = None
    notices = PrintNotices(HubState(path=tmp_path / "hub_state.json"), s)
    notices.pictures = store(tmp_path, Sources(frame=png()))
    await s.send(event="print_complete", title="A1 finished a print.", body="", data={"printerId": "a1"})
    assert t.calls[-1]["payload"]["aps"].get("mutable-content") == 1


def test_the_sample_app_payload_is_unchanged():
    """`apns.alert_payload` is shared with another app: the picture key is added in PrinterPilot's sender
    only."""
    from appserver import apns
    p = apns.alert_payload("Title", "Body", data={"x": 1})
    assert p == {"x": 1, "aps": {"alert": {"title": "Title", "body": "Body"}, "sound": "default"}}
    assert "mutable-content" not in json.dumps(p)


# ---- the route, and the same picture on the in-app card and row ------------------------------------------------

class _Ctx:
    def __init__(self, notices):
        self.notices = notices


async def _route(notices, nid):
    from printerpilot_hub import server

    class Req:
        app = {server.CTX: _Ctx(notices)}
        match_info = {"notice_id": nid}
    return await server.notice_picture_route(Req())


async def test_the_route_serves_the_frozen_jpeg_and_says_its_source(tmp_path):
    pics = store(tmp_path)
    nid = pics.store(png(), "model", printer_id="a1", event="print_complete")

    class N:
        pictures = pics
    resp = await _route(N(), nid)
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert resp.headers["X-Picture-Source"] == "model"
    assert resp.body == pics.get(nid)[0]


@pytest.mark.parametrize("nid", ["0" * 32, "../../etc/passwd", "not-an-id"])
async def test_the_route_is_a_404_with_a_sentence_when_there_is_no_picture(tmp_path, nid):
    class N:
        pictures = store(tmp_path)
    resp = await _route(N(), nid)
    assert resp.status == 404
    body = json.loads(resp.body)
    assert body["reason"].endswith(".") and len(body["reason"]) > 20
    assert resp.headers["X-Picture-Source"] == "none"


def test_the_route_is_registered():
    from printerpilot_hub import server
    src = open(server.__file__).read()
    assert 'r.add_get("/v1/notices/{notice_id}/picture", notice_picture_route)' in src


async def test_the_paused_card_and_the_alert_row_carry_the_picture_their_push_carried(tmp_path):
    state = HubState(path=tmp_path / "hub_state.json")
    s, _ = real_sender(tmp_path, None)
    notices = PrintNotices(state, s)
    pics = store(tmp_path, Sources(frame=png()))
    notices.pictures = pics
    paused = await pics.freeze("print_paused", {"printerId": "a1"})
    hms = await pics.freeze("print_error", {"printerId": "a1", "alert_id": "a1|hms-0300"})
    p = {"id": "a1", "name": "A1", "online": True, "state": "paused",
         "pause_reason": {"kind": "app", "text": "You paused it.", "at": NOW - 30}, "alerts": []}
    card = overview.cards_for(p, extras=notices.overview_extras("a1"))[0]
    assert card["kind"] == "paused" and card["picture_url"] == f"/v1/notices/{paused['notice_id']}/picture"
    # and with no extras (an old wiring) the card is exactly as before
    assert "picture_url" not in overview.cards_for(p)[0]
    # the alerts feed: the row for the alert whose push carried a picture
    rows = state.merge_alerts("a1", [{"id": "hms-0300", "at": "2026-12-14T00:00:00Z", "level": "error",
                                      "text": "AMS slot 3 is jammed"}], printer_state="printing",
                              job={"file": "x.3mf", "started_at": "2026-12-14T00:00:00Z"})
    assert rows[0]["picture_url"] == f"/v1/notices/{hms['notice_id']}/picture"


async def test_a_paused_card_does_not_show_an_older_pauses_picture(tmp_path):
    state = HubState(path=tmp_path / "hub_state.json")
    notices = PrintNotices(state, real_sender(tmp_path, None)[0])
    pics = store(tmp_path)
    notices.pictures = pics
    pics.store(png(), "camera", printer_id="a1", event="print_paused", at=NOW - 3600)
    p = {"id": "a1", "name": "A1", "online": True, "state": "paused",
         "pause_reason": {"kind": "app", "text": "You paused it.", "at": NOW - 30}, "alerts": []}
    assert "picture_url" not in overview.cards_for(p, extras=notices.overview_extras("a1"))[0]
