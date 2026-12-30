"""video_mf's Windows-only code, run on a Mac against a fake Media Foundation made of C function pointers (tests/fake_mf.py).

What this proves is the part the real Windows run would otherwise be the first to find: that every call is made with the argument types
the SDK gives it, in a working order, with the right values (stream numbers, times in 100 ns units, packed sizes, the key-frame setting),
that the file is only finished at the end, that every object created is released (on success AND on a failure half way), and that COM and
Media Foundation are started and stopped in pairs. What it cannot prove is what Windows' encoder and decoder do with the pixels: that is
scripts/windows_recordings_smoke.py on the Windows runner.
"""
import ctypes

import pytest

import fake_mf as F
from printerpilot_hub import video_mf as mf

H264, RGB32 = "MFVideoFormat_H264", "MFVideoFormat_RGB32"


@pytest.fixture
def world(monkeypatch):
    w = F.World()
    w.factory = F.install(monkeypatch, w)
    return w


def order(world, *names):
    idx = [next(i for i, e in enumerate(world.log) if e[0] == n) for n in names]
    assert idx == sorted(idx), f"{names} happened in the order {[world.log[i][0] for i in sorted(idx)]}"


def paired(world):
    assert (world.co_started, world.co_stopped) == (1, 1) and (world.mf_started, world.mf_stopped) == (1, 1)
    assert world.live == 0, f"{world.live} object(s) were not released"


# ---------------------------------------------------------------------------------------------------------- the sink writer
def test_the_writer_is_set_up_written_to_and_finished_in_order_with_the_right_values(world):
    w = mf.SinkWriter("clip.mp4", 64, 48, 500_000, fps=24, gop=24)
    wr = world.factory["writer"]
    frames = [bytes([i]) * (64 * 48 * 4) for i in range(3)]
    for i, f in enumerate(frames):
        w.write(f, i)
    w.finish()
    w.close()

    order(world, "MFStartup", "AddStream", "SetInputMediaType", "BeginWriting", "WriteSample", "Finalize")
    assert world.log.index(("BeginWriting", "sinkwriter")) < world.log.index(next(e for e in world.log if e[0] == "WriteSample"))
    assert wr.finalized and world.log[-1][0] == "Release"
    # the video that goes out
    out = wr.out_type
    assert out["MF_MT_SUBTYPE"] == H264 and out["MF_MT_MAJOR_TYPE"] == "MFMediaType_Video"
    assert out["MF_MT_AVG_BITRATE"] == 500_000 and out["MF_MT_MPEG2_PROFILE"] == 77 and out["MF_MT_INTERLACE_MODE"] == 2
    assert out["MF_MT_FRAME_SIZE"] == (64 << 32) | 48 and out["MF_MT_FRAME_RATE"] == (24 << 32) | 1
    assert out["MF_MT_PIXEL_ASPECT_RATIO"] == (1 << 32) | 1
    # the pictures that come in
    assert wr.in_type["MF_MT_SUBTYPE"] == RGB32 and wr.in_type["MF_MT_DEFAULT_STRIDE"] == 64 * 4
    assert wr.in_type["MF_MT_FRAME_SIZE"] == (64 << 32) | 48
    # the encoder is told to put a key frame every 24 pictures and use no B frames
    assert wr.params == {"CODECAPI_AVEncMPVGOPSize": 24, "CODECAPI_AVEncMPVDefaultBPictureCount": 0}
    # each picture: stream 0, its number as time in 100 ns units, one frame long, its bytes untouched
    assert [(s[0], s[1], s[2]) for s in wr.written] == [(0, 0, 416666), (0, 416666, 416666), (0, 833333, 416666)]
    assert [s[3] for s in wr.written] == frames
    # software encoder, no throttling
    attrs = [o for o in world.objs.values() if o.kind == "attributes"]
    assert any(a.attrs.get("MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS") == 0 and a.attrs.get("MF_SINK_WRITER_DISABLE_THROTTLING") == 1 for a in attrs)
    paired(world)


def test_a_bottom_up_writer_gives_no_stride_so_media_foundation_assumes_bottom_up(world):
    w = mf.SinkWriter("clip.mp4", 64, 48, 1, top_down=False)
    assert "MF_MT_DEFAULT_STRIDE" not in world.factory["writer"].in_type
    w.close()
    paired(world)


def test_an_encoder_that_refuses_the_key_frame_settings_is_retried_without_them_and_says_so(world):
    calls = []
    orig = F.Writer.SetInputMediaType

    def refuse_first(self, idx, mt, params):
        calls.append(params)
        if params:
            return -1072875852                                # MF_E_INVALIDMEDIATYPE
        return orig(self, idx, mt, params)
    F.Writer.SetInputMediaType = refuse_first
    try:
        w = mf.SinkWriter("clip.mp4", 64, 48, 1)
    finally:
        F.Writer.SetInputMediaType = orig
    assert len(calls) == 2 and calls[0] and not calls[1]
    assert any("refused its key-frame settings" in n and "0xC00D36B4" in n for n in w.notes)
    w.close()
    paired(world)


def test_a_writer_that_cannot_be_made_raises_in_words_and_leaves_nothing_running(world):
    world.fail["MFCreateSinkWriterFromURL"] = -1072875852
    with pytest.raises(mf.MFError, match="create the video writer failed"):
        mf.SinkWriter("clip.mp4", 64, 48, 1)
    paired(world)


def test_a_writer_that_will_not_start_raises_and_everything_is_released(world):
    world.fail["BeginWriting"] = -2147467259
    with pytest.raises(mf.MFError, match="start the video writer"):
        mf.SinkWriter("clip.mp4", 64, 48, 1)
    paired(world)


def test_a_write_that_fails_half_way_still_releases_everything_and_never_finalizes(world):
    w = mf.SinkWriter("clip.mp4", 64, 48, 1)
    w.write(b"\0" * (64 * 48 * 4), 0)
    world.fail["WriteSample"] = -2147467259
    with pytest.raises(mf.MFError, match="write picture 1"):
        w.write(b"\0" * (64 * 48 * 4), 1)
    w.close()
    assert not world.factory["writer"].finalized
    paired(world)


def test_a_finish_that_fails_is_an_error_so_a_half_made_file_is_never_taken_for_whole(world):
    w = mf.SinkWriter("clip.mp4", 64, 48, 1)
    world.fail["Finalize"] = -2147467259
    with pytest.raises(mf.MFError, match="finish the video file"):
        w.finish()
    w.close()
    paired(world)


def test_the_whole_encode_through_the_fake_writer_numbers_pictures_without_gaps(world, tmp_path):
    from PIL import Image
    pics = []
    for i in range(4):
        p = tmp_path / f"{i}.jpg"
        if i == 1:
            p.write_bytes(b"junk")
        else:
            Image.new("RGB", (64, 48), (i * 40, 0, 0)).save(p, "JPEG")
        pics.append(str(p))
    res = mf.encode(pics, str(tmp_path / "o.mp4"), 300_000)
    wr = world.factory["writer"]
    assert res["encoded"] == [0, 2, 3] and res["skipped"] == [1]
    assert [s[1] for s in wr.written] == [0, 416666, 833333] and wr.finalized
    paired(world)


# ---------------------------------------------------------------------------------------------------------- the source reader
def sample(world, ts, rows=None, w=8, h=4, pitch=None, mode="2d"):
    """A decoded-picture sample whose buffer holds `rows` (default: row r filled with byte r) in memory as given."""
    s = F.Sample(world)
    size = (abs(pitch) if pitch else w * 4) * h
    buf = F.Buffer(world, size)
    data = rows if rows is not None else F.bgrx_rows(w, h)
    ctypes.memmove(buf.mem, data, len(data))
    buf.length = len(data)
    if mode == "2d":
        base = ctypes.addressof(buf.mem) + (0 if (pitch or w * 4) > 0 else (h - 1) * abs(pitch))
        buf.twod = F.TwoD(world, base, pitch or w * 4)
    s.buffers.append(buf)
    return (0, ts, s)


def reader_factory(script_fn, **kw):
    return lambda w: F.Reader(w, script_fn(w), **kw)


def open_reader(world, script_fn, decode, **kw):
    world.factory["reader_factory"] = reader_factory(script_fn, **kw)
    return mf.Reader("clip.mp4", decode=decode)


def test_counting_frames_reads_native_samples_skips_empty_ticks_and_stops_at_the_end(world):
    def script(w):
        out = [(0, i * 416666, F.Sample(w)) for i in range(7)]
        out.insert(3, (0x100, 0, None))                       # a stream tick: no sample, not the end
        return out
    r = open_reader(world, script, decode=False)
    n = 0
    while (item := r.next()) is not None:
        item[1].release()
        n += 1
    assert n == 7
    assert world.factory["reader_attrs"] == {}                # not asked to decode: no video processing
    assert world.factory["reader"].set_type is None           # and no output format forced: samples stay as the file holds them
    assert (r.width, r.height) == (8, 4)
    r.close()
    paired(world)


def test_a_reader_asks_for_the_picture_stream_only_and_32_bit_pixels_when_decoding(world):
    r = open_reader(world, lambda w: [], decode=True, stride=8 * 4)
    rd = world.factory["reader"]
    assert rd.selection == [(mf.ALL_STREAMS, 0), (mf.FIRST_VIDEO_STREAM, 1)]
    assert world.factory["reader_attrs"] == {"MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING": 1}
    assert rd.set_type["MF_MT_SUBTYPE"] == RGB32 and rd.set_type["MF_MT_FRAME_SIZE"] == (8 << 32) | 4
    assert r.stride == 32
    r.close()
    paired(world)


def test_a_file_with_no_picture_track_is_said_so_and_released(world):
    with pytest.raises(RuntimeError, match="no picture track"):
        open_reader(world, lambda w: [], decode=False, has_video=False)
    paired(world)


def test_a_file_that_cannot_be_opened_raises_in_words(world):
    world.fail["MFCreateSourceReaderFromURL"] = -1072875836       # MF_E_UNSUPPORTED_BYTESTREAM_TYPE
    world.factory["reader_factory"] = reader_factory(lambda w: [])
    with pytest.raises(mf.MFError, match="open the video failed.*not a kind of video file"):
        mf.Reader("clip.mp4", decode=False)
    paired(world)


def test_an_error_flag_while_reading_is_an_error_and_the_sample_is_released(world):
    r = open_reader(world, lambda w: [(mf.READERF_ERROR, 0, None)], decode=False)
    with pytest.raises(RuntimeError, match="read to the end"):
        r.next()
    r.close()
    paired(world)


def test_seek_sends_a_64_bit_time_with_the_null_time_format(world):
    r = open_reader(world, lambda w: [], decode=True)
    r.seek(12_345_678)
    assert world.factory["reader"].positions == [(True, mf.VT_I8, 12_345_678)]
    r.close()
    paired(world)


def top_row_bytes(raw, w, h):
    return [raw[r * w * 4] for r in range(h)]


def test_pixels_from_a_top_down_2d_buffer_come_out_top_row_first(world):
    r = open_reader(world, lambda w: [sample(w, 0, mode="2d")], decode=True)
    ts, smp = r.next()
    raw = r.pixels(smp)
    smp.release()
    assert top_row_bytes(raw, 8, 4) == [0, 1, 2, 3]
    r.close()
    paired(world)


def test_pixels_from_a_bottom_up_2d_buffer_come_out_the_right_way_up(world):
    """Memory holds the BOTTOM row first (rows 3, 2, 1, 0 from the top of the picture); a negative pitch says so."""
    def script(w):
        mem = b"".join(bytes([r]) * 32 for r in (3, 2, 1, 0))
        return [sample(w, 0, rows=mem, pitch=-32, mode="2d")]
    r = open_reader(world, script, decode=True)
    ts, smp = r.next()
    raw = r.pixels(smp)
    smp.release()
    assert top_row_bytes(raw, 8, 4) == [0, 1, 2, 3]            # the top of the picture is the LAST row in memory
    r.close()
    paired(world)


def test_pixels_from_a_plain_buffer_use_the_stride_the_format_reports(world):
    # top-down plain buffer, stride +32
    r = open_reader(world, lambda w: [sample(w, 0, mode="plain")], decode=True, stride=32)
    ts, smp = r.next()
    assert top_row_bytes(r.pixels(smp), 8, 4) == [0, 1, 2, 3]
    smp.release()
    r.close()
    paired(world)


def test_pixels_from_a_plain_buffer_with_a_negative_stride_or_none_are_read_bottom_up(world):
    mem = b"".join(bytes([r]) * 32 for r in (3, 2, 1, 0))      # bottom row first in memory
    for stride in (-32, None):
        r = open_reader(world, lambda w: [sample(w, 0, rows=mem, mode="plain")], decode=True, stride=stride)
        ts, smp = r.next()
        assert top_row_bytes(r.pixels(smp), 8, 4) == [0, 1, 2, 3], stride
        smp.release()
        r.close()
    assert world.live == 0


def test_a_decoded_picture_smaller_than_its_size_is_refused(world):
    r = open_reader(world, lambda w: [sample(w, 0, rows=b"\0" * 40, mode="plain")], decode=True, stride=32)
    ts, smp = r.next()
    with pytest.raises(RuntimeError, match="smaller than"):
        r.pixels(smp)
    smp.release()
    r.close()
    paired(world)


def test_decode_jpeg_and_probe_through_the_fake_pair_up_every_start_and_stop(world):
    n = 30

    def script(w):
        return [sample(w, i * 416666, rows=bytes([i % 256]) * (8 * 4 * 4), w=8, h=4, mode="2d") for i in range(n)]
    world.factory["reader_factory"] = reader_factory(script)
    got = mf.decode_jpeg("clip.mp4", 5)
    assert got[:2] == b"\xff\xd8"
    assert world.factory["reader"].positions == [(True, mf.VT_I8, 5 * mf.HNS // mf.FPS)]
    world.factory["reader_factory"] = reader_factory(script)
    assert mf.probe("clip.mp4") == {"frames": n, "width": 8, "height": 4}
    assert (world.co_started, world.co_stopped, world.mf_started, world.mf_stopped) == (2, 2, 2, 2)
    assert world.live == 0


# --------------------------------------------------------------------------------------------------------------- availability
def test_the_codecs_listing_reads_names_and_frees_what_windows_hands_back(world):
    world.factory["mft"] = {bytes(mf.G["MFT_CATEGORY_VIDEO_ENCODER"]): ["H264 Encoder MFT"],
                            bytes(mf.G["MFT_CATEGORY_VIDEO_DECODER"]): ["Microsoft H264 Video Decoder MFT", "Hardware decoder"]}
    assert mf.codecs() == {"encoders": ["H264 Encoder MFT"], "decoders": ["Microsoft H264 Video Decoder MFT", "Hardware decoder"]}
    assert ("CoTaskMemFree",) in world.log
    paired_counts = (world.co_started, world.co_stopped, world.mf_started, world.mf_stopped)
    assert paired_counts == (1, 1, 1, 1) and world.live == 0


def test_a_machine_listing_no_encoder_is_unavailable_in_a_sentence(world, monkeypatch):
    monkeypatch.setattr(mf, "_is_windows", lambda: True)
    world.factory["mft"] = {bytes(mf.G["MFT_CATEGORY_VIDEO_DECODER"]): ["Microsoft H264 Video Decoder MFT"]}
    assert "no H.264 video encoder" in mf.unavailable()
    world.factory["mft"][bytes(mf.G["MFT_CATEGORY_VIDEO_ENCODER"])] = ["H264 Encoder MFT"]
    assert mf.unavailable() is None


def test_com_started_in_another_mode_is_used_not_stopped(world):
    world.fail["CoInitializeEx"] = mf.RPC_E_CHANGED_MODE
    with mf.session():
        pass
    assert world.co_stopped == 0 and world.mf_stopped == 1


def test_media_foundation_that_will_not_start_is_an_error_and_com_is_still_stopped(world):
    world.fail["MFStartup"] = -2147467259
    with pytest.raises(mf.MFError, match="start Media Foundation"):
        with mf.session():
            pass
    assert world.co_started == 1 and world.co_stopped == 1 and world.mf_stopped == 0
