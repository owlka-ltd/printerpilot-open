"""H.264 video for COMPACTED recordings on Windows, through Windows' own Media Foundation (hub on Windows, slice W8).

This is the Windows twin of the AVFoundation code in video.py. It offers the same four things, with the same results, so
compactor.py and recorder.py do not know which one they are using:

    unavailable()          why this PC cannot make or read compacted video, or None
    encode(paths, out, bitrate)      JPEGs in order -> an H.264 MP4
    probe(path)            {"frames", "width", "height"} counted from the FILE
    decode_jpeg(path, index)         frame `index` as a JPEG

WHY MEDIA FOUNDATION AND NOT FFMPEG. Windows 10 and 11 carry an H.264 encoder and decoder
of their own, and nothing has to be bundled. ffmpeg is NOT a hub dependency on Windows -- extra_cameras.py looks for one
on the Mac and, finding none, says "install ffmpeg" -- and bringing it would mean libx264 (GPL) or OpenH264 (Cisco's
binary-only terms), a licence question the plan chose not to open. Media Foundation is reached with ctypes alone: no
comtypes, no pywin32, no compiled helper, nothing new to install. Pillow (already a dependency) turns JPEGs into pixels
and back; Media Foundation only ever sees pixels.

WHAT IT NEEDS. mfplat.dll, mfreadwrite.dll and the Microsoft H.264 encoder and decoder. Windows 10 and 11 (Home, Pro,
Enterprise) have them. A Windows "N" or "KN" edition does NOT until the customer adds Microsoft's Media Feature Pack, and
Windows Server has them only once its "Media Foundation" feature is installed. `unavailable()` finds out by asking the
system to list the H.264 encoder and decoder, and says which is missing in a sentence: the hub then records exactly as it
does today (full-size JPEGs) and the compactor never runs.

HOW IT TALKS TO COM. By hand: an interface pointer's first word is its method table, and each method is called by its
position. Every position used here was read out of the Windows SDK headers (compiled with mingw, `offsetof(Vtbl, X)/8`),
and every GUID out of the same headers, and both are pinned by tests/test_video_mf.py. A wrong number would call the wrong
method, so they are named once, below, and not scattered.

THE SAFETY LIVES IN compactor.py AND IS NOT REPEATED HERE: nothing is deleted until the video has been proven (opened, its
frames counted from the file, several decoded and compared with their pictures). This module's part is to RAISE, in words,
on every failure -- never to return a half-made file as if it were whole.
"""
from __future__ import annotations

import contextlib
import ctypes
import io
import logging
import os
import struct
import sys
import uuid
from typing import Any, Callable, Iterator

from . import video as _video

log = logging.getLogger("printerpilot.video_mf")

FPS = _video.FPS
GOP = _video.GOP
HNS = 10_000_000                    # Media Foundation counts time in 100-nanosecond units
JPEG_QUALITY = int(round(_video.OUT_QUALITY * 100))
MIN_SIDE = 16

# ------------------------------------------------------------------------------------------------------------- numbers
MF_VERSION = (0x0002 << 16) | 0x0070          # MF_SDK_VERSION << 16 | MF_API_VERSION (mfapi.h)
MFSTARTUP_FULL = 0
COINIT_MULTITHREADED = 0
FIRST_VIDEO_STREAM = 0xFFFFFFFC
ALL_STREAMS = 0xFFFFFFFE
READERF_ERROR = 0x1
READERF_ENDOFSTREAM = 0x2
MFT_ENUM_SYNC_ASYNC_HARDWARE = 0x1 | 0x2 | 0x4          # SYNCMFT | ASYNCMFT | HARDWARE
INTERLACE_PROGRESSIVE = 2                               # MFVideoInterlace_Progressive
H264_PROFILE_MAIN = 77                                  # eAVEncH264VProfile_Main
VT_I8 = 20
S_OK, S_FALSE = 0, 1
RPC_E_CHANGED_MODE = -2147417850                        # 0x80010106: this thread is already apartment-threaded; usable
E_NOINTERFACE = -2147467262                             # 0x80004002

# Method positions in each interface's table (IUnknown is 0..2). Read from the SDK headers; pinned by a test.
VT = {
    "Release": 2, "QueryInterface": 0,
    # IMFAttributes
    "GetUINT32": 7, "GetUINT64": 8, "GetGUID": 10, "GetAllocatedString": 13, "SetUINT32": 21, "SetUINT64": 22, "SetGUID": 24,
    # IMFMediaBuffer
    "Lock": 3, "Unlock": 4, "SetCurrentLength": 6,
    # IMFSample (after IMFAttributes' 33 entries)
    "GetSampleTime": 35, "SetSampleTime": 36, "SetSampleDuration": 38, "ConvertToContiguousBuffer": 41, "AddBuffer": 42,
    # IMF2DBuffer
    "Lock2D": 3, "Unlock2D": 4,
    # IMFSinkWriter
    "AddStream": 3, "SetInputMediaType": 4, "BeginWriting": 5, "WriteSample": 6, "Finalize": 11,
    # IMFSourceReader
    "SetStreamSelection": 4, "GetNativeMediaType": 5, "GetCurrentMediaType": 6, "SetCurrentMediaType": 7,
    "SetCurrentPosition": 8, "ReadSample": 9,
}


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def guid(text: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def fourcc_guid(code: str) -> str:
    """A Media Foundation media-subtype GUID: the four letters (or a D3DFORMAT number) then the fixed tail."""
    (n,) = struct.unpack("<I", code.encode("ascii"))
    return "%08x-0000-0010-8000-00aa00389b71" % n


GUIDS = {
    "MF_MT_MAJOR_TYPE": "48eba18e-f8c9-4687-bf11-0a74c9f96a8f",
    "MF_MT_SUBTYPE": "f7e34c9a-42e8-4714-b74b-cb29d72c35e5",
    "MF_MT_AVG_BITRATE": "20332624-fb0d-4d9e-bd0d-cbf6786c102e",
    "MF_MT_FRAME_SIZE": "1652c33d-d6b2-4012-b834-72030849a37d",
    "MF_MT_FRAME_RATE": "c459a2e8-3d2c-4e44-b132-fee5156c7bb0",
    "MF_MT_PIXEL_ASPECT_RATIO": "c6376a1e-8d0a-4027-be45-6d9a0ad39bb6",
    "MF_MT_INTERLACE_MODE": "e2724bb8-e676-4806-b4b2-a8d6efb44ccd",
    "MF_MT_DEFAULT_STRIDE": "644b4e48-1e02-4516-b0eb-c01ca9d49ac6",
    "MF_MT_MPEG2_PROFILE": "ad76a80b-2d5c-4e0b-b375-64e520137036",
    "MFMediaType_Video": "73646976-0000-0010-8000-00aa00389b71",
    "MFVideoFormat_H264": fourcc_guid("H264"),
    "MFVideoFormat_RGB32": "00000016-0000-0010-8000-00aa00389b71",      # D3DFMT_X8R8G8B8 = 22
    "MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS": "a634a91c-822b-41b9-a494-4de4643612b0",
    "MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING": "fb394f3d-ccf1-42ee-bbb3-f9b845d5681d",
    "MF_SINK_WRITER_DISABLE_THROTTLING": "08b845d8-2b74-4afe-9d53-be16d2d5ae4f",
    "MFT_CATEGORY_VIDEO_ENCODER": "f79eac7d-e545-4387-bdee-d647d7bde42a",
    "MFT_CATEGORY_VIDEO_DECODER": "d6c02d4b-6833-45b4-971a-05a4b04bab91",
    "MFT_FRIENDLY_NAME_Attribute": "314ffbae-5b41-4c95-9c19-4e7d586face3",
    "CODECAPI_AVEncMPVGOPSize": "95f31b26-95a4-41aa-9303-246a7fc6eef1",
    "CODECAPI_AVEncMPVDefaultBPictureCount": "8d390aac-dc5c-4200-b57f-814d04babab2",
    "IID_IMF2DBuffer": "7dc9d5f9-9ed9-44ec-9bbf-0600bb589fbb",
    "GUID_NULL": "00000000-0000-0000-0000-000000000000",
}
G = {k: guid(v) for k, v in GUIDS.items()}

# Only codes read from the SDK's mferror.h; any other number is printed as a number.
_HR_WORDS = {
    0xC00D36B2: "the request is not valid at this point",
    0xC00D36B3: "there is no such stream",
    0xC00D36B4: "the media type was not accepted",
    0xC00D36C4: "the file is not a kind of video file Windows can open",
    0xC00D36D5: "not found",
    0xC00D36E6: "an expected setting is missing",
    0xC00D3E8C: "the video format is invalid",
    0xC00D3E98: "the video format is not supported",
    0xC00D4A41: "the writer has no streams",
    0xC00D5212: "no video codec for this format was found on this PC",
    0xC00D6D60: "the encoder was not given its media types",
    0xC00D6D72: "the encoder needs more input",
}


class MFError(RuntimeError):
    def __init__(self, what: str, hr: int):
        code = hr & 0xFFFFFFFF
        words = _HR_WORDS.get(code)
        super().__init__(f"{what} failed (Media Foundation error 0x{code:08X}{': ' + words if words else ''})")
        self.hr = code


def _check(hr: int, what: str) -> int:
    if hr < 0:
        raise MFError(what, hr)
    return hr


# ------------------------------------------------------------------------------------------------------------ the DLLs
_dlls: dict[str, Any] = {}


def _dll(name: str) -> Any:
    d = _dlls.get(name)
    if d is None:
        d = _dlls[name] = ctypes.WinDLL(name)          # AttributeError off Windows: callers turn it into a sentence
        P, V, U32, I = ctypes.POINTER, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_long
        if name == "ole32":
            d.CoInitializeEx.argtypes, d.CoInitializeEx.restype = [V, U32], I
            d.CoUninitialize.argtypes, d.CoUninitialize.restype = [], None
            d.CoTaskMemFree.argtypes, d.CoTaskMemFree.restype = [V], None
        elif name == "mfplat":
            d.MFStartup.argtypes, d.MFStartup.restype = [ctypes.c_ulong, ctypes.c_ulong], I
            d.MFShutdown.argtypes, d.MFShutdown.restype = [], I
            d.MFCreateAttributes.argtypes, d.MFCreateAttributes.restype = [P(V), U32], I
            d.MFCreateMediaType.argtypes, d.MFCreateMediaType.restype = [P(V)], I
            d.MFCreateSample.argtypes, d.MFCreateSample.restype = [P(V)], I
            d.MFCreateMemoryBuffer.argtypes, d.MFCreateMemoryBuffer.restype = [U32, P(V)], I
            d.MFTEnumEx.argtypes = [GUID, U32, P(_RegisterTypeInfo), P(_RegisterTypeInfo), P(P(V)), P(U32)]
            d.MFTEnumEx.restype = I
        elif name == "mfreadwrite":
            d.MFCreateSinkWriterFromURL.argtypes = [ctypes.c_wchar_p, V, V, P(V)]
            d.MFCreateSinkWriterFromURL.restype = I
            d.MFCreateSourceReaderFromURL.argtypes = [ctypes.c_wchar_p, V, P(V)]
            d.MFCreateSourceReaderFromURL.restype = I
    return d


class _RegisterTypeInfo(ctypes.Structure):
    _fields_ = [("guidMajorType", GUID), ("guidSubtype", GUID)]


class _PropVariant(ctypes.Structure):
    """PROPVARIANT, 24 bytes on 64-bit Windows; only ever used as a VT_I8 (a time) going in."""
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("value", ctypes.c_longlong), ("pad", ctypes.c_longlong)]


# --------------------------------------------------------------------------------------------------------- COM objects
class Com:
    """A raw COM interface pointer, released exactly once. Methods are called by their position in the method table."""

    def __init__(self, ptr: int):
        if not ptr:
            raise RuntimeError("Media Foundation gave back no object")
        self.ptr: int | None = int(ptr)

    def fn(self, name: str, *argtypes: Any) -> Callable[..., int]:
        assert self.ptr, "used after release"
        table = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        addr = ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p))[VT[name]]
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(addr)

    def call(self, name: str, what: str, *argtypes_and_args: Any) -> int:
        """call("SetUINT32", "set X", (types...), args...)"""
        types, args = argtypes_and_args[0], argtypes_and_args[1:]
        return _check(self.fn(name, *types)(self.ptr, *args), what)

    def release(self) -> None:
        if self.ptr:
            p, self.ptr = self.ptr, None
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(
                ctypes.cast(ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))[VT["Release"]])(p)

    # attribute bag (media types, samples and attribute stores all are one)
    def set_u32(self, key: str, v: int) -> None:
        self.call("SetUINT32", f"set {key}", (ctypes.POINTER(GUID), ctypes.c_uint32), ctypes.byref(G[key]), v)

    def set_u64(self, key: str, v: int) -> None:
        self.call("SetUINT64", f"set {key}", (ctypes.POINTER(GUID), ctypes.c_uint64), ctypes.byref(G[key]), v)

    def set_guid(self, key: str, value: str) -> None:
        self.call("SetGUID", f"set {key}", (ctypes.POINTER(GUID), ctypes.POINTER(GUID)), ctypes.byref(G[key]), ctypes.byref(G[value]))

    def get_u32(self, key: str) -> int | None:
        out = ctypes.c_uint32()
        hr = self.fn("GetUINT32", ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_uint32))(self.ptr, ctypes.byref(G[key]), ctypes.byref(out))
        return None if hr < 0 else out.value

    def get_u64(self, key: str) -> int | None:
        out = ctypes.c_uint64()
        hr = self.fn("GetUINT64", ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_uint64))(self.ptr, ctypes.byref(G[key]), ctypes.byref(out))
        return None if hr < 0 else out.value


def _new(create: Callable[[Any], int], what: str) -> Com:
    p = ctypes.c_void_p()
    _check(create(ctypes.byref(p)), what)
    return Com(p.value)


def _attributes(size: int = 4) -> Com:
    mfp = _dll("mfplat")
    return _new(lambda out: mfp.MFCreateAttributes(out, size), "create the settings holder")


def _pack(hi: int, lo: int) -> int:
    return (int(hi) << 32) | int(lo)


def _unpack(v: int) -> tuple[int, int]:
    return (v >> 32) & 0xFFFFFFFF, v & 0xFFFFFFFF


def _media_type(subtype: str, w: int, h: int, fps: int, *, bitrate: int | None = None, stride: int | None = None,
                profile: int | None = None) -> Com:
    mfp = _dll("mfplat")
    mt = _new(mfp.MFCreateMediaType, "create a media type")
    try:
        mt.set_guid("MF_MT_MAJOR_TYPE", "MFMediaType_Video")
        mt.set_guid("MF_MT_SUBTYPE", subtype)
        mt.set_u32("MF_MT_INTERLACE_MODE", INTERLACE_PROGRESSIVE)
        mt.set_u64("MF_MT_FRAME_SIZE", _pack(w, h))
        mt.set_u64("MF_MT_FRAME_RATE", _pack(fps, 1))
        mt.set_u64("MF_MT_PIXEL_ASPECT_RATIO", _pack(1, 1))
        if bitrate is not None:
            mt.set_u32("MF_MT_AVG_BITRATE", int(bitrate))
        if stride is not None:
            mt.set_u32("MF_MT_DEFAULT_STRIDE", stride & 0xFFFFFFFF)
        if profile is not None:
            mt.set_u32("MF_MT_MPEG2_PROFILE", profile)
        return mt
    except BaseException:
        mt.release()
        raise


@contextlib.contextmanager
def session() -> Iterator[None]:
    """COM and Media Foundation started for this thread and shut down after (both are counted, so nesting is fine)."""
    ole, mfp = _dll("ole32"), _dll("mfplat")
    hr = ole.CoInitializeEx(None, COINIT_MULTITHREADED)
    inited = hr in (S_OK, S_FALSE)             # RPC_E_CHANGED_MODE: the thread is already usable and is not ours to close
    if hr < 0 and hr != RPC_E_CHANGED_MODE:
        raise MFError("start COM", hr)
    try:
        _check(mfp.MFStartup(MF_VERSION, MFSTARTUP_FULL), "start Media Foundation")
    except BaseException:
        if inited:
            ole.CoUninitialize()
        raise
    try:
        yield
    finally:
        mfp.MFShutdown()
        if inited:
            ole.CoUninitialize()


# ------------------------------------------------------------------------------------------------------- availability
def _mft_names(category: str, subtype: str, as_output: bool) -> list[str]:
    """Friendly names of the transforms Windows lists for H.264 in `category` (encoder: H.264 out; decoder: H.264 in)."""
    mfp, ole = _dll("mfplat"), _dll("ole32")
    h264 = _RegisterTypeInfo(G["MFMediaType_Video"], G[subtype])
    arr, n = ctypes.POINTER(ctypes.c_void_p)(), ctypes.c_uint32(0)
    args = (None, ctypes.byref(h264)) if as_output else (ctypes.byref(h264), None)
    _check(mfp.MFTEnumEx(G[category], MFT_ENUM_SYNC_ASYNC_HARDWARE, args[0], args[1], ctypes.byref(arr), ctypes.byref(n)),
           "list the H.264 transforms")
    names: list[str] = []
    try:
        for i in range(n.value):
            act = Com(arr[i])
            try:
                s, ln = ctypes.c_void_p(), ctypes.c_uint32()
                hr = act.fn("GetAllocatedString", ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32))(
                    act.ptr, ctypes.byref(G["MFT_FRIENDLY_NAME_Attribute"]), ctypes.byref(s), ctypes.byref(ln))
                if hr >= 0 and s.value:
                    names.append(ctypes.wstring_at(s.value))
                    ole.CoTaskMemFree(s)
                else:
                    names.append("(unnamed)")
            finally:
                act.release()
    finally:
        if arr:
            ole.CoTaskMemFree(ctypes.cast(arr, ctypes.c_void_p))
    return names


def codecs() -> dict[str, list[str]]:
    """What this PC lists for H.264: {"encoders": [...], "decoders": [...]} (names). Raises if Media Foundation will not start."""
    with session():
        return {"encoders": _mft_names("MFT_CATEGORY_VIDEO_ENCODER", "MFVideoFormat_H264", True),
                "decoders": _mft_names("MFT_CATEGORY_VIDEO_DECODER", "MFVideoFormat_H264", False)}


def _is_windows() -> bool:
    return sys.platform == "win32"


def explain(found: dict[str, list[str]]) -> str | None:
    """The sentence for what `codecs()` found, or None when both an H.264 encoder and decoder are listed."""
    if not found.get("encoders"):
        return ("this PC has no H.264 video encoder (a Windows N edition needs Microsoft's Media Feature Pack, and Windows "
                "Server needs its Media Foundation feature)")
    if not found.get("decoders"):
        return "this PC has no H.264 video decoder (a Windows N edition needs Microsoft's Media Feature Pack)"
    return None


def unavailable() -> str | None:
    """Why this PC cannot make or read compacted video, or None when it can. Never raises."""
    if not _is_windows():
        return "Media Foundation video is for Windows"
    try:
        found = codecs()
    except OSError as e:                     # the DLLs are not there (Windows Server without its Media Foundation feature, an N edition)
        return f"Media Foundation is not installed on this PC, or would not start ({type(e).__name__}: {e})"
    except Exception as e:
        return f"Media Foundation is not usable here ({type(e).__name__}: {e})"
    return explain(found)


# ----------------------------------------------------------------------------------------------------- pixels <-> JPEG
def _open_image(path: str):
    from PIL import Image
    try:
        im = Image.open(path)
        im.load()
        return im
    except Exception:
        return None


def image_size(path: str) -> tuple[int, int] | None:
    im = _open_image(path)
    return None if im is None else im.size


def bgrx_from_jpeg(path: str, size: tuple[int, int], top_down: bool = True) -> bytes | None:
    """The picture at `path` as 4 bytes per pixel (B, G, R, unused), scaled to `size` when it differs, or None if unreadable.
    Rows run top to bottom when `top_down`, else bottom to top (the Media Foundation default for RGB when no stride is given)."""
    from PIL import Image
    im = _open_image(path)
    if im is None:
        return None
    im = im.convert("RGB")
    if im.size != size:
        im = im.resize(size, Image.Resampling.BILINEAR)
    if not top_down:
        im = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return im.tobytes("raw", "BGRX")


def jpeg_from_bgrx(raw: bytes, w: int, h: int, quality: int = JPEG_QUALITY) -> bytes:
    from PIL import Image
    im = Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX", 0, 1)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality)
    return out.getvalue()


def copy_rows(base: int, pitch: int, w: int, h: int, read: Callable[[int, int], bytes] = ctypes.string_at) -> bytes:
    """`h` rows of `w` pixels (4 bytes each), top row first, from a buffer whose top row starts at `base` and whose rows are
    `pitch` bytes apart. A NEGATIVE pitch is a bottom-up buffer: `base` is still its top row and the next row is lower in memory."""
    row = w * 4
    if abs(pitch) < row:
        raise RuntimeError(f"the decoded picture's rows are {abs(pitch)} bytes, fewer than the {row} its width needs")
    if pitch == row:
        return read(base, row * h)
    return b"".join(read(base + r * pitch, row) for r in range(h))


# -------------------------------------------------------------------------------------------------------- the writer
class SinkWriter:
    """An H.264 MP4 being written, one picture at a time. Software encoder (`MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS` off):
    a graphics driver's hardware encoder differs from PC to PC, and this runs in the background where speed is not the point."""

    def __init__(self, path: str, width: int, height: int, bitrate: int, *, fps: int = FPS, gop: int = GOP, top_down: bool = True):
        if not path.lower().endswith(".mp4"):
            raise RuntimeError(f"the video file name must end in .mp4 (Media Foundation chooses the container from it): {path}")
        self.fps, self.width, self.height = fps, width, height
        self.notes: list[str] = []
        self._stack = contextlib.ExitStack()
        self._writer: Com | None = None
        try:
            self._stack.enter_context(session())
            mfrw = _dll("mfreadwrite")
            attrs = _attributes(3)
            self._own(attrs)
            attrs.set_u32("MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS", 0)
            attrs.set_u32("MF_SINK_WRITER_DISABLE_THROTTLING", 1)
            self._writer = _new(lambda out: mfrw.MFCreateSinkWriterFromURL(os.path.abspath(path), None, attrs.ptr, out),
                                "create the video writer")
            self._own(self._writer)
            out_t = _media_type("MFVideoFormat_H264", width, height, fps, bitrate=bitrate, profile=H264_PROFILE_MAIN)
            self._own(out_t)
            stream = ctypes.c_uint32()
            self._writer.call("AddStream", "add the video stream", (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)),
                              out_t.ptr, ctypes.byref(stream))
            self.stream = stream.value
            in_t = _media_type("MFVideoFormat_RGB32", width, height, fps, stride=(width * 4) if top_down else None)
            self._own(in_t)
            self._set_input(in_t, gop)
            self._writer.call("BeginWriting", "start the video writer", ())
        except BaseException:
            self.close()
            raise

    def _own(self, obj: Com) -> None:
        self._stack.callback(obj.release)

    def _set_input(self, in_t: Com, gop: int) -> None:
        """Hand the writer the picture format and the encoder's own settings (a key frame every `gop` pictures, no B frames, so a
        scrub decodes at most `gop - 1` pictures and picture order is file order). If the encoder refuses the settings, retry with
        none and say so: a video with the encoder's default key-frame spacing still works, it only scrubs slower."""
        types = (ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p)
        params = _attributes(2)
        try:
            params.set_u32("CODECAPI_AVEncMPVGOPSize", gop)
            params.set_u32("CODECAPI_AVEncMPVDefaultBPictureCount", 0)
            hr = self._writer.fn("SetInputMediaType", *types)(self._writer.ptr, self.stream, in_t.ptr, params.ptr)
        finally:
            params.release()
        if hr < 0:
            self.notes.append(f"the encoder refused its key-frame settings (0x{hr & 0xFFFFFFFF:08X}); used its defaults")
            self._writer.call("SetInputMediaType", "give the video writer its picture format", types, self.stream, in_t.ptr, None)

    def write(self, bgrx: bytes, index: int) -> None:
        mfp = _dll("mfplat")
        n = len(bgrx)
        buf = _new(lambda out: mfp.MFCreateMemoryBuffer(n, out), "make a picture buffer")
        try:
            data, mx, cur = ctypes.c_void_p(), ctypes.c_uint32(), ctypes.c_uint32()
            buf.call("Lock", "lock a picture buffer", (ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
                                                       ctypes.POINTER(ctypes.c_uint32)), ctypes.byref(data), ctypes.byref(mx), ctypes.byref(cur))
            try:
                if mx.value < n:
                    raise RuntimeError(f"a picture buffer of {mx.value} bytes cannot hold a picture of {n}")
                ctypes.memmove(data.value, bgrx, n)
            finally:
                buf.fn("Unlock")(buf.ptr)
            buf.call("SetCurrentLength", "size a picture buffer", (ctypes.c_uint32,), n)
            sample = _new(mfp.MFCreateSample, "make a picture sample")
            try:
                sample.call("AddBuffer", "add the picture to its sample", (ctypes.c_void_p,), buf.ptr)
                sample.call("SetSampleTime", "time a picture", (ctypes.c_int64,), index * HNS // self.fps)
                sample.call("SetSampleDuration", "give a picture its length", (ctypes.c_int64,), HNS // self.fps)
                self._writer.call("WriteSample", f"write picture {index}", (ctypes.c_uint32, ctypes.c_void_p), self.stream, sample.ptr)
            finally:
                sample.release()
        finally:
            buf.release()

    def finish(self) -> None:
        self._writer.call("Finalize", "finish the video file", ())

    def close(self) -> None:
        self._stack.close()


# -------------------------------------------------------------------------------------------------------- the reader
class Reader:
    """A video file opened for reading its pictures in order. `decode=False` hands back the file's own (compressed) samples, which
    is all counting frames needs; `decode=True` has Windows decode them to 32-bit pixels."""

    def __init__(self, path: str, *, decode: bool):
        self._stack = contextlib.ExitStack()
        self.decode = decode
        self.stride: int | None = None
        self.width = self.height = 0
        try:
            self._stack.enter_context(session())
            mfrw = _dll("mfreadwrite")
            attrs = _attributes(2)
            self._own(attrs)
            if decode:
                attrs.set_u32("MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING", 1)
            self._r = _new(lambda out: mfrw.MFCreateSourceReaderFromURL(os.path.abspath(path), attrs.ptr, out), "open the video")
            self._own(self._r)
            self._r.call("SetStreamSelection", "ignore the non-picture streams", (ctypes.c_uint32, ctypes.c_int32), ALL_STREAMS, 0)
            try:
                self._r.call("SetStreamSelection", "select the picture stream", (ctypes.c_uint32, ctypes.c_int32), FIRST_VIDEO_STREAM, 1)
            except MFError as e:
                if e.hr == 0xC00D36B3:
                    raise RuntimeError("the video has no picture track") from None
                raise
            native = self._media_type("GetNativeMediaType", 0)
            try:
                size = native.get_u64("MF_MT_FRAME_SIZE")
            finally:
                native.release()
            if size is None:
                raise RuntimeError("the video does not say how big its pictures are")
            self.width, self.height = _unpack(size)
            if decode:
                want = _media_type("MFVideoFormat_RGB32", self.width, self.height, FPS)
                try:
                    self._r.call("SetCurrentMediaType", "ask Windows to decode to 32-bit pixels",
                                 (ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p), FIRST_VIDEO_STREAM, None, want.ptr)
                finally:
                    want.release()
                cur = self._media_type("GetCurrentMediaType", None)
                try:
                    s = cur.get_u32("MF_MT_DEFAULT_STRIDE")
                    self.stride = None if s is None else struct.unpack("<i", struct.pack("<I", s))[0]
                    sz = cur.get_u64("MF_MT_FRAME_SIZE")
                    if sz:
                        self.width, self.height = _unpack(sz)
                finally:
                    cur.release()
        except BaseException:
            self.close()
            raise

    def _own(self, obj: Com) -> None:
        self._stack.callback(obj.release)

    def _media_type(self, which: str, index: int | None) -> Com:
        if index is None:
            return _new(lambda out: self._r.fn(which, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(self._r.ptr, FIRST_VIDEO_STREAM, out),
                        "read the video's picture format")
        return _new(lambda out: self._r.fn(which, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(
            self._r.ptr, FIRST_VIDEO_STREAM, index, out), "read the video's picture format")

    def seek(self, hns: int) -> None:
        pv = _PropVariant(vt=VT_I8, value=int(hns))
        self._r.call("SetCurrentPosition", "move within the video",
                     (ctypes.POINTER(GUID), ctypes.POINTER(_PropVariant)), ctypes.byref(G["GUID_NULL"]), ctypes.byref(pv))

    def next(self) -> tuple[int, Com] | None:
        """The next picture as (its number in the file, its sample), or None at the end. Empty ticks are skipped. The caller
        releases the sample."""
        for _ in range(1_000_000):
            actual, flags, ts, sample = ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_int64(), ctypes.c_void_p()
            self._r.call("ReadSample", "read the next picture",
                         (ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32),
                          ctypes.POINTER(ctypes.c_int64), ctypes.POINTER(ctypes.c_void_p)),
                         FIRST_VIDEO_STREAM, 0, ctypes.byref(actual), ctypes.byref(flags), ctypes.byref(ts), ctypes.byref(sample))
            if flags.value & READERF_ERROR:
                if sample.value:
                    Com(sample.value).release()
                raise RuntimeError("the video could not be read to the end")
            if sample.value:
                return index_of(ts.value), Com(sample.value)
            if flags.value & READERF_ENDOFSTREAM:
                return None
        raise RuntimeError("the video kept returning empty reads")

    def pixels(self, sample: Com) -> bytes:
        """The decoded picture of `sample` as BGRX rows, top row first."""
        w, h = self.width, self.height
        buf = _new(lambda out: sample.fn("ConvertToContiguousBuffer", ctypes.POINTER(ctypes.c_void_p))(sample.ptr, out),
                   "gather a decoded picture")
        try:
            twod = ctypes.c_void_p()
            hr = buf.fn("QueryInterface", ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
                buf.ptr, ctypes.byref(G["IID_IMF2DBuffer"]), ctypes.byref(twod))
            if hr >= 0 and twod.value:
                b2 = Com(twod.value)
                try:
                    scan0, pitch = ctypes.c_void_p(), ctypes.c_long()
                    b2.call("Lock2D", "lock a decoded picture", (ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_long)),
                            ctypes.byref(scan0), ctypes.byref(pitch))
                    try:
                        return copy_rows(scan0.value, pitch.value, w, h)
                    finally:
                        b2.fn("Unlock2D")(b2.ptr)
                finally:
                    b2.release()
            data, mx, cur = ctypes.c_void_p(), ctypes.c_uint32(), ctypes.c_uint32()
            buf.call("Lock", "lock a decoded picture", (ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
                                                        ctypes.POINTER(ctypes.c_uint32)), ctypes.byref(data), ctypes.byref(mx), ctypes.byref(cur))
            try:
                stride = self.stride if self.stride else -(w * 4)       # no stride given: RGB in Media Foundation is bottom-up
                base = data.value if stride > 0 else data.value + (h - 1) * abs(stride)
                if cur.value < abs(stride) * h:
                    raise RuntimeError(f"a decoded picture of {cur.value} bytes is smaller than {w}x{h} pixels")
                return copy_rows(base, stride, w, h)
            finally:
                buf.fn("Unlock")(buf.ptr)
        finally:
            buf.release()

    def close(self) -> None:
        self._stack.close()


def index_of(timestamp_hns: int) -> int:
    """Which picture a sample is: frame k was written at k/FPS seconds, so the number is the time back in frames."""
    return int(round(timestamp_hns * FPS / HNS))


# --------------------------------------------------------------------------------------------------- the four operations
def encode(paths: list[str], out: str, bitrate: int, *,
           writer_factory: Callable[..., Any] | None = None, top_down: bool = True) -> dict[str, Any]:
    """Encode the JPEGs at `paths`, in order, into an H.264 MP4 at `out`. Same contract as `video.encode`: returns
    {"encoded": [...], "skipped": [...], "width", "height"}; raises on any failure of the writer, and the caller then deletes
    `out` and keeps every JPEG. A picture of another size from the first is scaled to fit."""
    factory = writer_factory or SinkWriter
    first = next((s for s in (image_size(p) for p in paths) if s), None)
    if first is None:
        raise RuntimeError("no readable picture to encode")
    w, h = first[0] & ~1, first[1] & ~1                      # the encoder wants even sides
    if w < MIN_SIDE or h < MIN_SIDE:
        raise RuntimeError(f"pictures too small to encode ({w}x{h})")
    if os.path.exists(out):
        os.remove(out)
    encoded: list[int] = []
    skipped: list[int] = []
    wr = factory(out, w, h, int(bitrate), top_down=top_down)
    try:
        for i, p in enumerate(paths):
            raw = bgrx_from_jpeg(p, (w, h), top_down)
            if raw is None:
                skipped.append(i)
                continue
            wr.write(raw, len(encoded))
            encoded.append(i)
        if not encoded:
            raise RuntimeError("no picture could be read")
        wr.finish()
    finally:
        wr.close()
    res: dict[str, Any] = {"encoded": encoded, "skipped": skipped, "width": w, "height": h, "codec": "h264-mediafoundation"}
    notes = getattr(wr, "notes", None)
    if notes:
        res["notes"] = list(notes)
    return res


def probe(path: str, *, reader_factory: Callable[..., Any] | None = None) -> dict[str, Any]:
    """{"frames", "width", "height"} counted from the file itself (every sample read, none decoded). Raises if unreadable."""
    r = (reader_factory or Reader)(path, decode=False)
    try:
        n = 0
        while True:
            item = r.next()
            if item is None:
                break
            item[1].release()
            n += 1
        return {"frames": n, "width": r.width, "height": r.height}
    finally:
        r.close()


def read_frame(reader: Any, k: int) -> bytes | None:
    """Picture `k` of an open decoding reader as BGRX, or None if the file has no such picture. Windows seeks to a key frame at or
    before the time asked, so pictures are read forward to `k`; if a seek lands PAST `k` (a reader that skips its lead-in), the file
    is read from its start instead, which is slower and always right."""
    def walk(start_hns: int) -> tuple[str, bytes | None]:
        reader.seek(start_hns)
        while True:
            item = reader.next()
            if item is None:
                return "end", None
            idx, sample = item
            try:
                if idx == k:
                    return "found", reader.pixels(sample)
                if idx > k:
                    return "past", None
            finally:
                sample.release()

    how, raw = walk(k * HNS // FPS)
    if how == "past" and k > 0:
        log.info("seeking to picture %d landed after it; reading from the start", k)
        how, raw = walk(0)
    return raw if how == "found" else None


def decode_jpeg(path: str, index: int, *, reader_factory: Callable[..., Any] | None = None) -> bytes | None:
    """Picture `index` of the video at `path` as a JPEG. The file is opened and closed per call: a reader kept open would hold the
    file and stop the cap or the compactor deleting or replacing it (Windows will not delete an open file)."""
    r = (reader_factory or Reader)(path, decode=True)
    try:
        raw = read_frame(r, int(index))
        return None if raw is None else jpeg_from_bgrx(raw, r.width, r.height)
    finally:
        r.close()
