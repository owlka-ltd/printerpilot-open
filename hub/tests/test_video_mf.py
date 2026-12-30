"""Compaction on Windows through Media Foundation (video_mf.py, slice W8) -- the half that runs on a Mac.

Media Foundation itself only exists on Windows, so what is proved HERE is everything around it: the numbers that would call the
wrong method or ask for the wrong format if one digit were wrong (every GUID and every method position, compared with a copy typed
from the Windows SDK headers), the hand-made COM call path (run against a fake COM object built from C function pointers), the
picture conversions and their orientation, the frame arithmetic, the encode / probe / read-back logic against fake writers and readers,
and that a Mac still goes down the AVFoundation path and never touches this module. The real thing on a real Windows machine is
`scripts/windows_recordings_smoke.py` and tests/test_windows_recordings_real.py.

MUTATIONS this file was written to catch (each makes at least one test below fail): change a GUID digit; shift a method position;
read pictures bottom-up; skip the proof of an index; leave a writer open after a failure; return a half-made file as whole; make a
Mac call video_mf; stop a Windows PC calling it.
"""
import ctypes
import io
import sys
from pathlib import Path

import pytest

from printerpilot_hub import video, video_mf as mf

# ------------------------------------------------------------------------------------------------ the SDK's own numbers
# Typed from the DEFINE_GUID / EXTERN_GUID lines of the Windows SDK headers (mfapi.h, mfreadwrite.h, mfidl.h, codecapi.h), not
# generated from video_mf's own table.
SDK_GUIDS = {
    "MF_MT_MAJOR_TYPE": (0x48eba18e, 0xf8c9, 0x4687, (0xbf, 0x11, 0x0a, 0x74, 0xc9, 0xf9, 0x6a, 0x8f)),
    "MF_MT_SUBTYPE": (0xf7e34c9a, 0x42e8, 0x4714, (0xb7, 0x4b, 0xcb, 0x29, 0xd7, 0x2c, 0x35, 0xe5)),
    "MF_MT_AVG_BITRATE": (0x20332624, 0xfb0d, 0x4d9e, (0xbd, 0x0d, 0xcb, 0xf6, 0x78, 0x6c, 0x10, 0x2e)),
    "MF_MT_FRAME_SIZE": (0x1652c33d, 0xd6b2, 0x4012, (0xb8, 0x34, 0x72, 0x03, 0x08, 0x49, 0xa3, 0x7d)),
    "MF_MT_FRAME_RATE": (0xc459a2e8, 0x3d2c, 0x4e44, (0xb1, 0x32, 0xfe, 0xe5, 0x15, 0x6c, 0x7b, 0xb0)),
    "MF_MT_PIXEL_ASPECT_RATIO": (0xc6376a1e, 0x8d0a, 0x4027, (0xbe, 0x45, 0x6d, 0x9a, 0x0a, 0xd3, 0x9b, 0xb6)),
    "MF_MT_INTERLACE_MODE": (0xe2724bb8, 0xe676, 0x4806, (0xb4, 0xb2, 0xa8, 0xd6, 0xef, 0xb4, 0x4c, 0xcd)),
    "MF_MT_DEFAULT_STRIDE": (0x644b4e48, 0x1e02, 0x4516, (0xb0, 0xeb, 0xc0, 0x1c, 0xa9, 0xd4, 0x9a, 0xc6)),
    "MF_MT_MPEG2_PROFILE": (0xad76a80b, 0x2d5c, 0x4e0b, (0xb3, 0x75, 0x64, 0xe5, 0x20, 0x13, 0x70, 0x36)),
    "MFMediaType_Video": (0x73646976, 0x0000, 0x0010, (0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71)),
    "MFVideoFormat_H264": (0x34363248, 0x0000, 0x0010, (0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71)),      # FOURCC 'H264'
    "MFVideoFormat_RGB32": (0x00000016, 0x0000, 0x0010, (0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71)),      # D3DFMT_X8R8G8B8
    "MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS": (0xa634a91c, 0x822b, 0x41b9, (0xa4, 0x94, 0x4d, 0xe4, 0x64, 0x36, 0x12, 0xb0)),
    "MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING": (0xfb394f3d, 0xccf1, 0x42ee, (0xbb, 0xb3, 0xf9, 0xb8, 0x45, 0xd5, 0x68, 0x1d)),
    "MF_SINK_WRITER_DISABLE_THROTTLING": (0x08b845d8, 0x2b74, 0x4afe, (0x9d, 0x53, 0xbe, 0x16, 0xd2, 0xd5, 0xae, 0x4f)),
    "MFT_CATEGORY_VIDEO_ENCODER": (0xf79eac7d, 0xe545, 0x4387, (0xbd, 0xee, 0xd6, 0x47, 0xd7, 0xbd, 0xe4, 0x2a)),
    "MFT_CATEGORY_VIDEO_DECODER": (0xd6c02d4b, 0x6833, 0x45b4, (0x97, 0x1a, 0x05, 0xa4, 0xb0, 0x4b, 0xab, 0x91)),
    "MFT_FRIENDLY_NAME_Attribute": (0x314ffbae, 0x5b41, 0x4c95, (0x9c, 0x19, 0x4e, 0x7d, 0x58, 0x6f, 0xac, 0xe3)),
    "CODECAPI_AVEncMPVGOPSize": (0x95f31b26, 0x95a4, 0x41aa, (0x93, 0x03, 0x24, 0x6a, 0x7f, 0xc6, 0xee, 0xf1)),
    "CODECAPI_AVEncMPVDefaultBPictureCount": (0x8d390aac, 0xdc5c, 0x4200, (0xb5, 0x7f, 0x81, 0x4d, 0x04, 0xba, 0xba, 0xb2)),
    "IID_IMF2DBuffer": (0x7DC9D5F9, 0x9ED9, 0x44ec, (0x9B, 0xBF, 0x06, 0x00, 0xBB, 0x58, 0x9F, 0xBB)),
    "GUID_NULL": (0, 0, 0, (0,) * 8),
}

# Method positions, computed by compiling `offsetof(<Interface>Vtbl, <Method>) / 8` against the Windows SDK headers with mingw-w64.
SDK_POSITIONS = {
    "QueryInterface": 0, "Release": 2,
    "GetUINT32": 7, "GetUINT64": 8, "GetGUID": 10, "GetAllocatedString": 13, "SetUINT32": 21, "SetUINT64": 22, "SetGUID": 24,
    "Lock": 3, "Unlock": 4, "SetCurrentLength": 6,
    "GetSampleTime": 35, "SetSampleTime": 36, "SetSampleDuration": 38, "ConvertToContiguousBuffer": 41, "AddBuffer": 42,
    "Lock2D": 3, "Unlock2D": 4,
    "AddStream": 3, "SetInputMediaType": 4, "BeginWriting": 5, "WriteSample": 6, "Finalize": 11,
    "SetStreamSelection": 4, "GetNativeMediaType": 5, "GetCurrentMediaType": 6, "SetCurrentMediaType": 7, "SetCurrentPosition": 8,
    "ReadSample": 9,
}


def test_every_guid_is_the_one_in_the_windows_sdk():
    assert set(mf.GUIDS) == set(SDK_GUIDS), "a GUID was added or dropped without being checked against the SDK"
    for name, (d1, d2, d3, d4) in SDK_GUIDS.items():
        g = mf.G[name]
        assert (g.Data1, g.Data2, g.Data3, tuple(g.Data4)) == (d1, d2, d3, d4), name


def test_every_method_position_is_the_one_in_the_windows_sdk():
    assert mf.VT == SDK_POSITIONS


def test_the_constants_are_the_sdks():
    assert mf.MF_VERSION == 0x00020070                      # MF_SDK_VERSION << 16 | MF_API_VERSION
    assert (mf.FIRST_VIDEO_STREAM, mf.ALL_STREAMS) == (0xFFFFFFFC, 0xFFFFFFFE)
    assert (mf.READERF_ERROR, mf.READERF_ENDOFSTREAM) == (0x1, 0x2)
    assert mf.MFT_ENUM_SYNC_ASYNC_HARDWARE == 7 and mf.H264_PROFILE_MAIN == 77 and mf.INTERLACE_PROGRESSIVE == 2


# ------------------------------------------------------------------------------------------- the hand-made COM call path
@pytest.fixture
def fake_com(monkeypatch):
    """A COM object made of C function pointers: its method table has a callback in every slot that records which slot was called and
    with what. `WINFUNCTYPE` (Windows only) is swapped for `CFUNCTYPE`, which has the same calling convention on the 64-bit machines
    this runs on."""
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    calls: list[tuple] = []
    cb_type = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64)
    keep = []

    def make(i):
        def f(this, a, b, c, d):
            calls.append((i, a, b, c, d))
            return 0
        cb = cb_type(f)
        keep.append(cb)
        return ctypes.cast(cb, ctypes.c_void_p).value

    table = (ctypes.c_void_p * 64)(*[make(i) for i in range(64)])
    holder = ctypes.c_void_p(ctypes.addressof(table))        # the object: its first word points at the method table
    keep += [table, holder]
    obj = mf.Com(ctypes.addressof(holder))
    obj._keep = keep
    obj.calls = calls
    return obj


def test_a_method_is_called_by_the_position_the_sdk_gives_it(fake_com):
    for name, slot in SDK_POSITIONS.items():
        fake_com.calls.clear()
        if name == "Release":
            continue                                          # releasing is tested on its own: it ends the object
        fake_com.fn(name)(fake_com.ptr)
        assert [c[0] for c in fake_com.calls] == [slot], name


def test_setting_an_attribute_reaches_the_right_slot_with_the_value(fake_com):
    fake_com.set_u32("MF_MT_AVG_BITRATE", 777)
    fake_com.set_u64("MF_MT_FRAME_SIZE", mf._pack(1280, 720))
    slot32, slot64 = fake_com.calls
    assert slot32[0] == 21 and slot32[2] == 777
    assert slot64[0] == 22 and slot64[2] == (1280 << 32) | 720


def test_release_is_the_third_method_and_happens_once(fake_com):
    fake_com.release()
    fake_com.release()
    assert [c[0] for c in fake_com.calls] == [2]


def test_a_failing_call_is_an_error_in_words_with_its_number():
    with pytest.raises(mf.MFError) as e:
        mf._check(-1072875852, "set the format")                 # 0xC00D36B4
    assert "set the format failed" in str(e.value) and "0xC00D36B4" in str(e.value) and "media type was not accepted" in str(e.value)
    assert mf._check(0, "x") == 0 and mf._check(1, "x") == 1       # S_OK and S_FALSE are not errors


def test_a_size_and_a_rate_are_packed_high_then_low():
    assert mf._unpack(mf._pack(1920, 1080)) == (1920, 1080)
    assert mf._pack(24, 1) == (24 << 32) | 1


# ----------------------------------------------------------------------------------------------------- pixels and pictures
def corner_jpeg(w=64, h=48):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (200, 200, 200))
    ImageDraw.Draw(im).rectangle([0, 0, 15, 11], fill=(255, 0, 0))             # red, top-left
    ImageDraw.Draw(im).rectangle([w - 16, h - 12, w - 1, h - 1], fill=(0, 0, 255))   # blue, bottom-right
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def pixel(raw: bytes, w: int, x: int, y: int):
    o = (y * w + x) * 4
    b, g, r, _ = raw[o:o + 4]
    return r, g, b


def test_pictures_go_in_as_blue_green_red_rows_from_the_top(tmp_path):
    p = tmp_path / "c.png"
    p.write_bytes(corner_jpeg())
    raw = mf.bgrx_from_jpeg(str(p), (64, 48))
    assert len(raw) == 64 * 48 * 4
    assert pixel(raw, 64, 2, 2) == (255, 0, 0)                  # red at the top-left: first row first, and R is not B
    assert pixel(raw, 64, 61, 45) == (0, 0, 255)
    assert raw[0:3] == bytes([0, 0, 255])                       # the very first pixel's bytes are B, G, R: 0, 0, 255


def test_the_bottom_up_option_starts_with_the_bottom_row(tmp_path):
    p = tmp_path / "c.png"
    p.write_bytes(corner_jpeg())
    raw = mf.bgrx_from_jpeg(str(p), (64, 48), top_down=False)
    assert pixel(raw, 64, 61, 2) == (0, 0, 255)                 # the blue corner is now in the first row


def test_a_picture_of_another_size_is_scaled_and_an_unreadable_one_is_none(tmp_path):
    p = tmp_path / "c.png"
    p.write_bytes(corner_jpeg(100, 80))
    assert len(mf.bgrx_from_jpeg(str(p), (64, 48))) == 64 * 48 * 4
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not a picture")
    assert mf.bgrx_from_jpeg(str(bad), (64, 48)) is None and mf.image_size(str(bad)) is None
    assert mf.image_size(str(p)) == (100, 80)


def test_decoded_pixels_become_the_same_picture_the_right_way_up(tmp_path):
    p = tmp_path / "c.png"
    p.write_bytes(corner_jpeg())
    raw = mf.bgrx_from_jpeg(str(p), (64, 48))
    from PIL import Image
    back = Image.open(io.BytesIO(mf.jpeg_from_bgrx(raw, 64, 48, 95))).convert("RGB")
    r, g, b = back.getpixel((3, 3))
    assert r > 200 and g < 60 and b < 60                        # red at the top-left still
    r, g, b = back.getpixel((60, 44))
    assert b > 200 and r < 60 and g < 60


class Memory:
    """A byte array standing in for the process's memory: addresses are offsets."""

    def __init__(self, data: bytes):
        self.data = data
        self.reads = []

    def __call__(self, addr: int, n: int) -> bytes:
        self.reads.append((addr, n))
        assert 0 <= addr and addr + n <= len(self.data), f"read of {n} bytes at {addr} is outside the buffer"
        return self.data[addr:addr + n]


def rows_of(w, h, pad=0):
    """h rows of w pixels, each pixel 4 bytes holding its row number, then `pad` junk bytes."""
    return b"".join(bytes([r]) * (w * 4) + b"\xee" * pad for r in range(h))


def test_rows_packed_tightly_are_read_in_one_piece():
    mem = Memory(rows_of(3, 4))
    out = mf.copy_rows(0, 12, 3, 4, mem)
    assert out == rows_of(3, 4) and mem.reads == [(0, 48)]


def test_rows_with_padding_are_read_row_by_row_without_the_padding():
    mem = Memory(rows_of(3, 4, pad=20))
    out = mf.copy_rows(0, 32, 3, 4, mem)
    assert out == rows_of(3, 4)


def test_a_bottom_up_buffer_is_read_top_row_first():
    """A negative pitch: the 'top' row is where the buffer says and each next row is LOWER in memory. A decoder that gives bottom-up
    pixels must still come out the right way up."""
    h, w = 4, 3
    mem = Memory(rows_of(w, h))                       # memory holds row 0 first ... but as a bottom-up buffer row 0 is the BOTTOM
    top = (h - 1) * w * 4
    out = mf.copy_rows(top, -w * 4, w, h, mem)
    assert [out[r * w * 4] for r in range(h)] == [3, 2, 1, 0]


def test_rows_shorter_than_the_width_are_refused():
    with pytest.raises(RuntimeError, match="fewer than"):
        mf.copy_rows(0, 8, 3, 4, Memory(b"\0" * 1000))


def test_a_sample_time_is_a_frame_number():
    for k in (0, 1, 2, 23, 24, 119, 20000):
        assert mf.index_of(k * mf.HNS // mf.FPS) == k
    assert mf.index_of(k * mf.HNS // mf.FPS + 3) == k            # a timestamp a hair off still names the same frame


# ------------------------------------------------------------------------------------------------------------------ encode
class FakeWriter:
    made = []

    def __init__(self, path, w, h, bitrate, top_down=True, fail_at=None, fail_finish=False):
        self.path, self.w, self.h, self.bitrate, self.top_down = path, w, h, bitrate, top_down
        self.written, self.finished, self.closed = [], False, False
        self.fail_at, self.fail_finish = fail_at, fail_finish
        self.notes = ["a note"]
        FakeWriter.made.append(self)

    def write(self, raw, index):
        assert len(raw) == self.w * self.h * 4
        if self.fail_at is not None and index == self.fail_at:
            raise mf.MFError("write picture", -1)
        self.written.append(index)

    def finish(self):
        if self.fail_finish:
            raise mf.MFError("finish the video file", -1)
        self.finished = True

    def close(self):
        self.closed = True


def make_pictures(tmp_path, sizes):
    from PIL import Image
    out = []
    for i, size in enumerate(sizes):
        p = tmp_path / f"f{i}.jpg"
        if size is None:
            p.write_bytes(b"garbage")
        else:
            Image.new("RGB", size, (i * 10 % 255, 50, 50)).save(p, "JPEG")
        out.append(str(p))
    return out


@pytest.fixture(autouse=False)
def writers():
    FakeWriter.made = []
    return FakeWriter


def test_encode_writes_every_readable_picture_in_order_and_finishes(tmp_path, writers):
    pics = make_pictures(tmp_path, [(64, 48), None, (64, 48), (80, 60)])
    res = mf.encode(pics, str(tmp_path / "o.mp4"), 500_000, writer_factory=writers)
    w = writers.made[0]
    assert res["encoded"] == [0, 2, 3] and res["skipped"] == [1]
    assert w.written == [0, 1, 2] and w.finished and w.closed        # picture numbers in the FILE count from 0 with no gaps
    assert (res["width"], res["height"]) == (64, 48) and (w.w, w.h, w.bitrate) == (64, 48, 500_000)
    assert res["notes"] == ["a note"]


def test_encode_floors_odd_sides_to_even(tmp_path, writers):
    pics = make_pictures(tmp_path, [(65, 49)] * 2)
    res = mf.encode(pics, str(tmp_path / "o.mp4"), 1, writer_factory=writers)
    assert (res["width"], res["height"]) == (64, 48)


def test_a_failed_write_closes_the_writer_and_raises_so_the_caller_keeps_every_picture(tmp_path, writers):
    pics = make_pictures(tmp_path, [(64, 48)] * 4)
    with pytest.raises(mf.MFError):
        mf.encode(pics, str(tmp_path / "o.mp4"), 1, writer_factory=lambda *a, **k: writers(*a, fail_at=2, **k))
    w = writers.made[0]
    assert w.closed and not w.finished                                # never finished, so never a file that looks whole


def test_a_failure_to_finish_raises_and_closes(tmp_path, writers):
    pics = make_pictures(tmp_path, [(64, 48)] * 3)
    with pytest.raises(mf.MFError):
        mf.encode(pics, str(tmp_path / "o.mp4"), 1, writer_factory=lambda *a, **k: writers(*a, fail_finish=True, **k))
    assert writers.made[0].closed


def test_nothing_readable_is_an_error_not_an_empty_video(tmp_path, writers):
    with pytest.raises(RuntimeError, match="no readable picture"):
        mf.encode(make_pictures(tmp_path, [None, None]), str(tmp_path / "o.mp4"), 1, writer_factory=writers)
    assert writers.made == []                                         # no writer was even made


def test_pictures_too_small_are_refused(tmp_path, writers):
    with pytest.raises(RuntimeError, match="too small"):
        mf.encode(make_pictures(tmp_path, [(8, 8)]), str(tmp_path / "o.mp4"), 1, writer_factory=writers)


def test_an_old_file_in_the_way_is_removed_first(tmp_path, writers):
    out = tmp_path / "o.mp4"
    out.write_bytes(b"old")
    mf.encode(make_pictures(tmp_path, [(64, 48)] * 2), str(out), 1, writer_factory=writers)
    assert not out.exists()                                           # (the fake writer writes nothing)


def test_the_sink_writer_refuses_a_name_that_is_not_mp4():
    with pytest.raises(RuntimeError, match=r"\.mp4"):
        mf.SinkWriter("clip.avi", 64, 48, 1)                          # refused before any Windows call is made


# ------------------------------------------------------------------------------------------------- probe and read-back
class FakeSample:
    def __init__(self, idx):
        self.idx, self.released = idx, False

    def release(self):
        self.released = True


class FakeReader:
    """A decoding reader over `frames` pictures. `lead_in` frames before the one asked for are returned after a seek (a key frame earlier
    than the target); `skip_lead_in` makes the seek land exactly PAST the target instead."""

    def __init__(self, frames, lead_in=0, land_past=0, width=4, height=2):
        self.frames, self.lead_in, self.land_past = frames, lead_in, land_past
        self.pos, self.seeks, self.samples, self.closed = 0, [], [], False
        self.width, self.height = width, height

    def seek(self, hns):
        self.seeks.append(hns)
        k = mf.index_of(hns)
        self.pos = 0 if hns == 0 else max(0, k - self.lead_in) + self.land_past

    def next(self):
        if self.pos >= self.frames:
            return None
        s = FakeSample(self.pos)
        self.samples.append(s)
        self.pos += 1
        return s.idx, s

    def pixels(self, sample):
        return bytes([sample.idx % 256]) * (self.width * self.height * 4)

    def close(self):
        self.closed = True


def test_probe_counts_the_file_not_what_it_was_told_and_closes():
    r = FakeReader(93)
    assert mf.probe("x.mp4", reader_factory=lambda p, decode: r) == {"frames": 93, "width": 4, "height": 2}
    assert r.closed and all(s.released for s in r.samples)


def test_probe_reads_an_empty_file_as_zero_frames_and_closes_on_error():
    r = FakeReader(0)
    assert mf.probe("x.mp4", reader_factory=lambda p, decode: r)["frames"] == 0

    class Broken(FakeReader):
        def next(self):
            raise RuntimeError("the video could not be read to the end")
    b = Broken(5)
    with pytest.raises(RuntimeError, match="read to the end"):
        mf.probe("x.mp4", reader_factory=lambda p, decode: b)
    assert b.closed


@pytest.mark.parametrize("lead_in", [0, 1, 7, 23])
def test_a_frame_is_found_however_far_back_the_seek_lands(lead_in):
    r = FakeReader(200, lead_in=lead_in)
    for k in (0, 1, 24, 100, 199):
        r.seeks.clear()
        got = mf.read_frame(r, k)
        assert got is not None and got[0] == k % 256, (k, lead_in)
        assert r.seeks == [k * mf.HNS // mf.FPS]                      # one seek was enough


def test_a_seek_that_lands_past_the_frame_falls_back_to_reading_from_the_start():
    r = FakeReader(200, land_past=3)
    got = mf.read_frame(r, 50)
    assert got is not None and got[0] == 50
    assert r.seeks == [50 * mf.HNS // mf.FPS, 0]


def test_every_sample_read_on_the_way_to_a_frame_is_released():
    r = FakeReader(200, lead_in=7)
    assert mf.read_frame(r, 50) is not None
    assert len(r.samples) == 8 and all(s.released for s in r.samples)      # the lead-in pictures and the one wanted


def test_a_frame_the_file_does_not_have_is_none_and_every_sample_is_released():
    r = FakeReader(60)
    r.pos = 0
    assert mf.read_frame(r, 70) is None                      # the seek lands at the end: nothing to give back
    r2 = FakeReader(60, land_past=3)
    assert mf.read_frame(r2, 40) is not None                 # past the frame on the first seek: read again from the start
    assert all(s.released for s in r2.samples)


def test_decode_jpeg_closes_the_file_and_returns_a_picture():
    r = FakeReader(30, width=64, height=48)
    got = mf.decode_jpeg("x.mp4", 5, reader_factory=lambda p, decode: r)
    assert got[:2] == b"\xff\xd8" and r.closed
    r2 = FakeReader(3, width=64, height=48)
    assert mf.decode_jpeg("x.mp4", 9, reader_factory=lambda p, decode: r2) is None and r2.closed


# ------------------------------------------------------------------------------------------------------- what is available
def test_a_pc_without_an_encoder_or_decoder_says_so_in_a_sentence():
    assert mf.explain({"encoders": ["Microsoft H264 Encoder"], "decoders": ["Microsoft H264 Decoder"]}) is None
    no_enc = mf.explain({"encoders": [], "decoders": ["d"]})
    assert "no H.264 video encoder" in no_enc and "Media Feature Pack" in no_enc
    assert "no H.264 video decoder" in mf.explain({"encoders": ["e"], "decoders": []})


def test_unavailable_never_raises_and_gives_a_reason(monkeypatch):
    monkeypatch.setattr(mf, "_is_windows", lambda: True)
    monkeypatch.setattr(mf, "codecs", lambda: (_ for _ in ()).throw(OSError("no mfplat")))
    assert "not installed" in mf.unavailable() and "no mfplat" in mf.unavailable()
    monkeypatch.setattr(mf, "codecs", lambda: (_ for _ in ()).throw(RuntimeError("odd")))
    assert "not usable here" in mf.unavailable() and "odd" in mf.unavailable()
    monkeypatch.setattr(mf, "codecs", lambda: {"encoders": [], "decoders": ["d"]})
    assert "no H.264 video encoder" in mf.unavailable()
    monkeypatch.setattr(mf, "codecs", lambda: {"encoders": ["e"], "decoders": ["d"]})
    assert mf.unavailable() is None


def test_off_windows_it_is_unavailable_without_touching_a_dll(monkeypatch):
    monkeypatch.setattr(mf, "_is_windows", lambda: False)
    monkeypatch.setattr(mf, "codecs", lambda: pytest.fail("a DLL was reached off Windows"))
    assert "for Windows" in mf.unavailable()


# ------------------------------------------------------------------ which backend a machine uses (the Mac path is unchanged)
@pytest.fixture
def tripwire(monkeypatch):
    """Every video_mf entry point replaced by one that records that it was called: a Mac must never make one."""
    seen = []

    def stub(name, answer):
        def f(*a, **k):
            seen.append(name)
            return answer
        monkeypatch.setattr(mf, name, f)
    stub("unavailable", "stub says no")
    stub("encode", {"stub": "encode"})
    stub("probe", {"stub": "probe"})
    stub("decode_jpeg", b"\xff\xd8jpeg")
    return seen


@pytest.mark.skipif(sys.platform == "win32", reason="this is the pin that a Mac (not Windows) never takes the Media Foundation path")
def test_a_mac_never_reaches_media_foundation(tripwire, tmp_path):
    assert video._windows() is False                      # the real answer on this machine, not a patched one
    assert video.unavailable() != "stub says no"
    for call in (lambda: video.probe(str(tmp_path / "missing.mp4")),
                 lambda: video.encode([str(tmp_path / "missing.jpg")], str(tmp_path / "o.mp4"), 100_000),
                 lambda: video.Decoder()._decode(str(tmp_path / "missing.mp4"), 0)):
        try:
            call()                                       # AVFoundation answers (or, with no PyObjC, says it is missing); never Media Foundation
        except Exception:
            pass
    assert tripwire == [], f"a non-Windows machine called Media Foundation: {tripwire}"


def test_a_windows_pc_uses_media_foundation_for_all_four(monkeypatch, tripwire, tmp_path):
    monkeypatch.setattr(video, "_windows", lambda: True)
    assert video.unavailable() == "stub says no"
    assert video.encode(["a.jpg"], "o.mp4", 5)["stub"] == "encode"
    assert video.probe("o.mp4")["stub"] == "probe"
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x")
    monkeypatch.setattr(mf, "decode_jpeg", lambda p, i: b"\xff\xd8jpeg")
    d = video.Decoder()
    assert d._decode(str(vid), 3) == b"\xff\xd8jpeg" and d.decodes == 1
    assert tripwire == ["unavailable", "encode", "probe"]


def test_a_decode_that_throws_on_windows_is_none_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(video, "_windows", lambda: True)
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x")

    def boom(p, i):
        raise mf.MFError("open the video", -1072875852)
    monkeypatch.setattr(mf, "decode_jpeg", boom)
    assert video.Decoder()._decode(str(vid), 0) is None
    assert video.Decoder()._decode(str(tmp_path / "gone.mp4"), 0) is None


def test_the_compactor_on_windows_runs_the_encode_in_a_job_at_low_priority_and_does_not_need_taskpolicy():
    """compactor.py is shared and was written for the Mac; on Windows its two process-control calls are hostos's, which are the W2 Job Object
    helpers. This pins that they are still the calls it makes, so a change to either side shows up here."""
    src = (Path(__file__).resolve().parents[1] / "printerpilot_hub" / "compactor.py").read_text(encoding="utf-8")
    assert "hostos.spawn(*cmd, group=False, background=True" in src
    assert "hostos.kill_child(proc)" in src and "hostos.release(proc)" in src
    assert "hostos.background_prefix() + cmd" in src
    child = (Path(__file__).resolve().parents[1] / "printerpilot_hub" / "video.py").read_text(encoding="utf-8")
    assert "hostos.lower_own_priority(15)" in child


def test_compaction_is_never_called_on_the_event_loop():
    """The encode is a child process that is awaited; the proof, the commit, the move into place and the deletes run in threads."""
    src = (Path(__file__).resolve().parents[1] / "printerpilot_hub" / "compactor.py").read_text(encoding="utf-8")
    for call in ("await asyncio.to_thread(self._check,", "await asyncio.to_thread(self.store.commit_compaction,",
                 "await asyncio.to_thread(hostos.replace, tmp, final)", "await asyncio.to_thread(self.store.finish_compaction_deletes, jid)"):
        assert call in src, call
