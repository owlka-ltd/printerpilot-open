"""Compaction through the REAL Media Foundation (slice W8). Skipped off Windows, and on a Windows with no H.264 encoder (said in the skip
reason). The Windows CI job runs this file with the rest of the suite and then `scripts/windows_recordings_smoke.py` for the whole
pipeline; the Mac-runnable half is test_video_mf.py."""
import io
import sys

import pytest

from printerpilot_hub import video

pytestmark = [pytest.mark.skipif(sys.platform != "win32", reason="Media Foundation exists on Windows only"),
              pytest.mark.skipif(sys.platform == "win32" and video.unavailable() is not None,
                                 reason=f"no H.264 encoder/decoder on this Windows: {video.unavailable() if sys.platform == 'win32' else ''}")]


def picture(k, w=320, h=240):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (235, 235, 235))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 79, 49], fill=(220, 20, 20))                      # red, TOP-LEFT
    d.rectangle([w - 80, h - 50, w - 1, h - 1], fill=(20, 20, 220))      # blue, BOTTOM-RIGHT
    x = 100 + (k * 6) % 100
    d.rectangle([x, 90, x + 30, 150], fill=(90, 90, 90))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92)
    return out.getvalue()


@pytest.fixture
def clip(tmp_path):
    paths = []
    for k in range(40):
        p = tmp_path / f"f{k:02d}.jpg"
        p.write_bytes(picture(k))
        paths.append(str(p))
    out = tmp_path / "clip.mp4"
    res = video.encode(paths, str(out), 800_000)
    return paths, out, res


def test_encode_probe_decode_round_trip(clip):
    paths, out, res = clip
    assert res["encoded"] == list(range(40)) and out.stat().st_size > 1000
    assert video.probe(str(out)) == {"frames": 40, "width": 320, "height": 240}
    dec = video.Decoder(cache_bytes=0)
    for k in (0, 1, 17, 23, 24, 25, 39):
        got = dec.frame(str(out), k)
        assert got and got[:2] == b"\xff\xd8", k
        same, diff = video.looks_alike(got, open(paths[k], "rb").read(), 10)
        assert same, (k, diff)
        # and it is nearer its own source than a frame far away
        assert diff < video.looks_alike(got, open(paths[(k + 20) % 40], "rb").read(), 1e9)[1], k


def test_the_picture_is_upright_and_not_mirrored_or_colour_swapped(clip):
    from PIL import Image
    _, out, _ = clip
    im = Image.open(io.BytesIO(video.Decoder(cache_bytes=0).frame(str(out), 10))).convert("RGB")
    r, g, b = im.getpixel((20, 15))
    assert r > 160 and g < 90 and b < 90, "the red corner should be at the top-left"
    r, g, b = im.getpixel((300, 225))
    assert b > 160 and r < 90 and g < 90, "the blue corner should be at the bottom-right"


def test_a_file_that_is_not_a_video_raises_in_words(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"\x00" * 5000)
    with pytest.raises(Exception) as e:
        video.probe(str(bad))
    assert str(e.value)
    assert video.Decoder()._decode(str(bad), 0) is None


def test_a_missing_folder_is_an_error_not_a_silent_nothing(tmp_path):
    p = tmp_path / "f.jpg"
    p.write_bytes(picture(0))
    with pytest.raises(Exception):
        video.encode([str(p)] * 3, str(tmp_path / "nope" / "o.mp4"), 500_000)


def test_the_video_file_is_closed_after_a_decode_so_it_can_be_deleted(clip):
    _, out, _ = clip
    video.Decoder(cache_bytes=0).frame(str(out), 3)
    video.probe(str(out))
    out.unlink()                                                         # Windows would refuse if a reader were still holding it
    assert not out.exists()
