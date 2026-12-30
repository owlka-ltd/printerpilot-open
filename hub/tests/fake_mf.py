"""A stand-in for Media Foundation, built from real C function pointers, so video_mf's Windows-only code can run on a Mac.

Every object is a block of memory whose first word points at a method table, exactly as a COM object is, and every method is a C
callback with the SAME argument types the Windows SDK gives it. `video_mf.Com` calls through the table by position, with
`ctypes.WINFUNCTYPE` swapped for `CFUNCTYPE` (same calling convention on the 64-bit machines this runs on), so what is exercised is the
real marshalling code: the argument types, the by-reference outputs, the order of calls, and that everything created is released.

What it cannot show is what Windows' encoder DOES with a picture: that is the CI job's work (scripts/windows_recordings_smoke.py).
"""
import ctypes

from printerpilot_hub import video_mf as mf

C = ctypes
P = C.POINTER
HR_FAIL = -2147467259                          # E_FAIL
HR_NOINTERFACE = -2147467262
NAMES = {bytes(g): k for k, g in mf.G.items()}


def key_name(g) -> str:
    return NAMES.get(bytes(g.contents), "unknown-guid")


# (slot, method name, argument types after `this`, return type)
IUNKNOWN = [(0, "QueryInterface", [P(mf.GUID), P(C.c_void_p)], C.c_long), (2, "Release", [], C.c_ulong)]
ATTRIBUTES = [(7, "GetUINT32", [P(mf.GUID), P(C.c_uint32)], C.c_long), (8, "GetUINT64", [P(mf.GUID), P(C.c_uint64)], C.c_long),
              (21, "SetUINT32", [P(mf.GUID), C.c_uint32], C.c_long), (22, "SetUINT64", [P(mf.GUID), C.c_uint64], C.c_long),
              (24, "SetGUID", [P(mf.GUID), P(mf.GUID)], C.c_long)]
BUFFER = [(3, "Lock", [P(C.c_void_p), P(C.c_uint32), P(C.c_uint32)], C.c_long), (4, "Unlock", [], C.c_long),
          (6, "SetCurrentLength", [C.c_uint32], C.c_long)]
SAMPLE = [(36, "SetSampleTime", [C.c_int64], C.c_long), (38, "SetSampleDuration", [C.c_int64], C.c_long),
          (41, "ConvertToContiguousBuffer", [P(C.c_void_p)], C.c_long), (42, "AddBuffer", [C.c_void_p], C.c_long)]
TWOD = [(3, "Lock2D", [P(C.c_void_p), P(C.c_long)], C.c_long), (4, "Unlock2D", [], C.c_long)]
WRITER = [(3, "AddStream", [C.c_void_p, P(C.c_uint32)], C.c_long), (4, "SetInputMediaType", [C.c_uint32, C.c_void_p, C.c_void_p], C.c_long),
          (5, "BeginWriting", [], C.c_long), (6, "WriteSample", [C.c_uint32, C.c_void_p], C.c_long), (11, "Finalize", [], C.c_long)]
READER = [(4, "SetStreamSelection", [C.c_uint32, C.c_int32], C.c_long),
          (5, "GetNativeMediaType", [C.c_uint32, C.c_uint32, P(C.c_void_p)], C.c_long),
          (6, "GetCurrentMediaType", [C.c_uint32, P(C.c_void_p)], C.c_long),
          (7, "SetCurrentMediaType", [C.c_uint32, C.c_void_p, C.c_void_p], C.c_long),
          (8, "SetCurrentPosition", [P(mf.GUID), P(mf._PropVariant)], C.c_long),
          (9, "ReadSample", [C.c_uint32, C.c_uint32, P(C.c_uint32), P(C.c_uint32), P(C.c_int64), P(C.c_void_p)], C.c_long)]
ACTIVATE = [(13, "GetAllocatedString", [P(mf.GUID), P(C.c_void_p), P(C.c_uint32)], C.c_long)]


class World:
    """Everything the fake Media Foundation did, in order, and what is still alive."""

    def __init__(self):
        self.log: list[tuple] = []
        self.objs: dict[int, "Obj"] = {}
        self.live = 0
        self.mf_started = self.mf_stopped = self.co_started = self.co_stopped = 0
        self.fail: dict[str, int] = {}                        # method name -> HRESULT to return instead of success
        self.keep: list = []

    def calls(self, name=None):
        return [e for e in self.log if name is None or e[0] == name]


class Obj:
    kind = "object"
    tables = [IUNKNOWN]

    def __init__(self, world: World):
        self.world = world
        self.refs = 1
        self.counted = False                                   # True once code under test owns it (it must release it)
        self.attrs: dict[str, int | bytes] = {}
        slots = {}
        for table in self.tables:
            for slot, name, args, ret in table:
                slots[slot] = (name, args, ret)
        n = max(slots) + 1
        self._cbs = []
        entries = [0] * n
        for slot, (name, args, ret) in slots.items():
            if not hasattr(self, name):
                setattr(self, name, self._default(name))
            cb_t = C.CFUNCTYPE(ret, C.c_void_p, *args)
            cb = cb_t(self._wrap(name))
            self._cbs.append(cb)
            entries[slot] = C.cast(cb, C.c_void_p).value
        self._table = (C.c_void_p * n)(*entries)
        self._holder = C.c_void_p(C.addressof(self._table))
        self.addr = C.addressof(self._holder)
        world.objs[self.addr] = self

    def own(self):
        """Hand this object to the code under test: it now has to release it, and `world.live` counts it until it does."""
        self.counted = True
        self.world.live += 1
        return self

    def _wrap(self, name):
        def f(this, *a):
            if name == "Release":
                return self.Release()
            self.world.log.append((name, self.kind, *a))
            fail = self.world.fail.get(f"{self.kind}.{name}", self.world.fail.get(name))
            if fail is not None:
                return fail
            return getattr(self, name)(*a)
        return f

    def _default(self, name):
        return lambda *a: 0

    def Release(self):
        self.refs -= 1
        self.world.log.append(("Release", self.kind))
        if self.refs == 0 and self.counted:
            self.world.live -= 1
        assert self.refs >= 0, f"{self.kind} released more times than it was handed out"
        return self.refs

    def QueryInterface(self, iid, out):
        return HR_NOINTERFACE

    # attribute bag
    def SetUINT32(self, g, v):
        self.attrs[key_name(g)] = v
        return 0

    def SetUINT64(self, g, v):
        self.attrs[key_name(g)] = v
        return 0

    def SetGUID(self, g, v):
        self.attrs[key_name(g)] = key_name(v)
        return 0

    def GetUINT32(self, g, out):
        k = key_name(g)
        if k not in self.attrs:
            return -1072875802                                # MF_E_ATTRIBUTENOTFOUND
        out[0] = self.attrs[k]
        return 0

    def GetUINT64(self, g, out):
        return self.GetUINT32(g, out)


class Attrs(Obj):
    kind = "attributes"
    tables = [IUNKNOWN, ATTRIBUTES]


class MediaType(Obj):
    kind = "mediatype"
    tables = [IUNKNOWN, ATTRIBUTES]


class Buffer(Obj):
    kind = "buffer"
    tables = [IUNKNOWN, BUFFER]

    def __init__(self, world, size, twod=None, plain_stride_pixels=None):
        super().__init__(world)
        self.mem = (C.c_ubyte * max(size, 1))()
        self.length = 0
        self.locked = False
        self.twod = twod

    def Lock(self, pdata, pmax, pcur):
        self.locked = True
        pdata[0] = C.addressof(self.mem)
        pmax[0] = len(self.mem)
        pcur[0] = self.length or len(self.mem)
        return 0

    def Unlock(self):
        self.locked = False
        return 0

    def SetCurrentLength(self, n):
        self.length = n
        return 0

    def QueryInterface(self, iid, out):
        if self.twod and bytes(iid.contents) == bytes(mf.G["IID_IMF2DBuffer"]):
            self.twod.refs += 1
            out[0] = self.twod.addr
            return 0
        return HR_NOINTERFACE

    @property
    def data(self) -> bytes:
        return bytes(self.mem[:self.length]) if self.length else bytes(self.mem)


class TwoD(Obj):
    kind = "2dbuffer"
    tables = [IUNKNOWN, TWOD]

    def __init__(self, world, base_addr, pitch):
        super().__init__(world)
        self.base_addr, self.pitch = base_addr, pitch

    def Lock2D(self, pscan0, ppitch):
        pscan0[0] = self.base_addr
        ppitch[0] = self.pitch
        return 0


class Sample(Obj):
    kind = "sample"
    tables = [IUNKNOWN, ATTRIBUTES, SAMPLE]

    def __init__(self, world):
        super().__init__(world)
        self.time = self.duration = None
        self.buffers: list[Buffer] = []

    def SetSampleTime(self, t):
        self.time = t
        return 0

    def SetSampleDuration(self, d):
        self.duration = d
        return 0

    def AddBuffer(self, b):
        self.buffers.append(self.world.objs[b])
        return 0

    def ConvertToContiguousBuffer(self, out):
        buf = self.buffers[0]
        buf.refs += 1                                             # handed out with a reference the caller must release
        out[0] = buf.addr
        return 0


class Writer(Obj):
    kind = "sinkwriter"
    tables = [IUNKNOWN, WRITER]

    def __init__(self, world, path):
        super().__init__(world)
        self.path = path
        self.written: list[tuple] = []
        self.out_type = self.in_type = self.params = None
        self.finalized = False

    def AddStream(self, mt, pidx):
        self.out_type = dict(self.world.objs[mt].attrs)
        pidx[0] = 0
        return 0

    def SetInputMediaType(self, idx, mt, params):
        self.in_type = dict(self.world.objs[mt].attrs)
        self.params = dict(self.world.objs[params].attrs) if params else None
        return 0

    def WriteSample(self, idx, s):
        smp = self.world.objs[s]
        self.written.append((idx, smp.time, smp.duration, smp.buffers[0].data))
        return 0

    def Finalize(self):
        self.finalized = True
        return 0


class Reader(Obj):
    kind = "sourcereader"
    tables = [IUNKNOWN, READER]

    def __init__(self, world, script, size=(8, 4), stride=None, has_video=True):
        super().__init__(world)
        self.script = list(script)                            # (flags, timestamp, Sample | None)
        self.size, self.stride, self.has_video = size, stride, has_video
        self.selection: list[tuple] = []
        self.set_type = None
        self.positions: list[tuple] = []

    def SetStreamSelection(self, stream, on):
        self.selection.append((stream, on))
        if stream == mf.FIRST_VIDEO_STREAM and not self.has_video:
            return -1072875853                                # MF_E_INVALIDSTREAMNUMBER
        return 0

    def _type(self, with_stride):
        mt = MediaType(self.world).own()
        mt.attrs["MF_MT_FRAME_SIZE"] = mf._pack(*self.size)
        if with_stride and self.stride is not None:
            mt.attrs["MF_MT_DEFAULT_STRIDE"] = self.stride & 0xFFFFFFFF
        return mt

    def GetNativeMediaType(self, stream, index, out):
        out[0] = self._type(False).addr
        return 0

    def GetCurrentMediaType(self, stream, out):
        out[0] = self._type(True).addr
        return 0

    def SetCurrentMediaType(self, stream, reserved, mt):
        self.set_type = dict(self.world.objs[mt].attrs)
        return 0

    def SetCurrentPosition(self, g, pv):
        self.positions.append((bytes(g.contents) == bytes(mf.G["GUID_NULL"]), pv.contents.vt, pv.contents.value))
        return 0

    def ReadSample(self, stream, flags, pactual, pflags, pts, psample):
        if not self.script:
            pflags[0] = mf.READERF_ENDOFSTREAM
            return 0
        f, ts, smp = self.script.pop(0)
        pflags[0], pts[0], pactual[0] = f, ts, 0
        if smp is not None:
            psample[0] = smp.addr
        return 0


class Activate(Obj):
    kind = "activate"
    tables = [IUNKNOWN, ACTIVATE]

    def __init__(self, world, name):
        super().__init__(world)
        self.name = name

    def GetAllocatedString(self, g, pstr, plen):
        buf = C.create_unicode_buffer(self.name)
        self.world.keep.append(buf)
        pstr[0] = C.addressof(buf)
        plen[0] = len(self.name)
        return 0


class FakeDll:
    """Stands in for ctypes.WinDLL('mfplat' / 'mfreadwrite' / 'ole32'). Functions are plain Python."""

    def __init__(self, world: World, factory):
        self.w, self.factory = world, factory

    # -- ole32
    def CoInitializeEx(self, reserved, flags):
        self.w.co_started += 1
        return self.w.fail.get("CoInitializeEx", 0)

    def CoUninitialize(self):
        self.w.co_stopped += 1

    def CoTaskMemFree(self, p):
        self.w.log.append(("CoTaskMemFree",))

    # -- mfplat
    def MFStartup(self, version, flags):
        self.w.mf_started += 1
        self.w.log.append(("MFStartup", version, flags))
        return self.w.fail.get("MFStartup", 0)

    def MFShutdown(self):
        self.w.mf_stopped += 1
        return 0

    def _give(self, out, obj):
        out._obj.value = obj.own().addr
        return 0

    def MFCreateAttributes(self, out, size):
        return self._give(out, Attrs(self.w))

    def MFCreateMediaType(self, out):
        return self._give(out, MediaType(self.w))

    def MFCreateSample(self, out):
        return self._give(out, Sample(self.w))

    def MFCreateMemoryBuffer(self, n, out):
        return self._give(out, Buffer(self.w, n))

    def MFTEnumEx(self, category, flags, in_type, out_type, parr, pcount):
        names = self.factory.get("mft", {}).get(bytes(category), [])
        acts = [Activate(self.w, n).own() for n in names]
        arr = (C.c_void_p * max(len(acts), 1))(*[a.addr for a in acts])
        self.w.keep.append(arr)
        C.memmove(C.addressof(parr._obj), C.byref(C.c_void_p(C.addressof(arr))), C.sizeof(C.c_void_p))
        pcount._obj.value = len(acts)
        return 0

    # -- mfreadwrite
    def MFCreateSinkWriterFromURL(self, path, bytestream, attrs, out):
        if "MFCreateSinkWriterFromURL" in self.w.fail:
            return self.w.fail["MFCreateSinkWriterFromURL"]
        wr = Writer(self.w, path)
        self.factory["writer"] = wr
        return self._give(out, wr)

    def MFCreateSourceReaderFromURL(self, path, attrs, out):
        if "MFCreateSourceReaderFromURL" in self.w.fail:
            return self.w.fail["MFCreateSourceReaderFromURL"]
        rd = self.factory["reader_factory"](self.w)
        self.factory["reader"] = rd
        self.factory["reader_attrs"] = dict(self.w.objs[attrs].attrs) if attrs else None
        return self._give(out, rd)


def install(monkeypatch, world: World, factory: dict | None = None) -> dict:
    """Route video_mf at the fake DLLs and the fake method-table calls. Returns the shared `factory` dict (the writer / reader made)."""
    factory = factory if factory is not None else {}
    dll = FakeDll(world, factory)
    monkeypatch.setattr(C, "WINFUNCTYPE", C.CFUNCTYPE, raising=False)
    monkeypatch.setattr(mf, "_dll", lambda name: dll)
    return factory


def bgrx_rows(w, h, tag=0):
    """h rows of w pixels; row r is filled with the byte (r + tag)."""
    return b"".join(bytes([(r + tag) % 256]) * (w * 4) for r in range(h))

