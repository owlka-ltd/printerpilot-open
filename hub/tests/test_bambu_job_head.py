"""The A1's model TITLE and plate PICTURE are read from the FRONT of its job 3MF (drivers/zip_head.py).

Measured on a Bambu A1, with read-only FTPS while it printed:
* MQTT ``subtask_name`` was ``"0.15mm layer, 1 walls, 19% infill.3mf"``: WITH the extension. The driver matched only
  ``f"{subtask}.3mf"``, so it looked for ``….3mf.3mf``, found nothing, and the title and picture were never read.
* The job file was 39,177,822 bytes; the whole download took 530 s against the recorder's 90 s budget. Every member
  we need was in its first 281,184 bytes, and the head read took 6.8 s.
* Every member carries general-purpose flag bit 3 (sizes in a trailing data descriptor), the PNGs STORED, the model
  and settings DEFLATED, in this order: [Content_Types].xml, plate_1.png, plate_1_small.png, ..., 3D/3dmodel.model,
  ..., Metadata/plate_1.gcode (134 MB inflated), model_settings.config, slice_info.config.

The fixture below is built in that shape (the model text and names are synthetic; nothing from the printer is copied).
Each test names the MUTATION that turns it red."""
import io
import random
import struct
import zipfile
import zlib
from pathlib import Path

import pytest
from PIL import Image

from printerpilot_hub import thumbnails
from printerpilot_hub.adapt import source as adapt_source
from printerpilot_hub.drivers import zip_head
from printerpilot_hub.drivers.bambu import BambuDriver

TITLE = "little jointed sample figure"
JOB = "0.15mm layer, 1 walls, 19% infill.3mf"


def png(size, colour, decoy=False) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (size, size), colour).save(b, "PNG")
    data = b.getvalue()
    if decoy:
        # A data-descriptor signature INSIDE the stored picture (in a tEXt chunk), followed by a length that EQUALS
        # its own offset, so only the CRC tells it from the real end. The scan must check the CRC, not stop here.
        at = 33 + 4 + 4 + len(b"note\x00")                 # where the signature lands inside the PNG
        text = b"tEXt" + b"note\x00" + b"PK\x07\x08" + struct.pack("<II", 0, at) + b"x" * 8
        chunk = struct.pack(">I", len(text) - 4) + text + struct.pack(">I", zlib.crc32(text) & 0xFFFFFFFF)
        data = data[:33] + chunk + data[33:]
    return data


LARGE, SMALL = png(512, (200, 60, 60), decoy=True), png(128, (60, 200, 60))
MODEL = (f'<?xml version="1.0" encoding="UTF-8"?><model><metadata name="Application">BambuStudio-02.08.03.66</metadata>'
         f'<metadata name="ProfileTitle">0.15mm layer, 1 walls, 19% infill</metadata>'
         f'<metadata name="Title">{TITLE} </metadata><resources/><build/></model>')


def bambu_shaped_3mf(gcode_mb: float = 3.0) -> bytes:
    """A 3MF in the A1 job's member order, written to an UNSEEKABLE stream so every member gets flag bit 3 and a
    trailing data descriptor, exactly as Bambu Studio writes them."""
    class Unseekable(io.RawIOBase):
        def __init__(self):
            self.buf = bytearray()

        def writable(self):
            return True

        def write(self, b):
            self.buf += b
            return len(b)

    out = Unseekable()
    rnd = random.Random(7)
    gcode = "".join(f"G1 X{rnd.uniform(0, 256):.3f} Y{rnd.uniform(0, 256):.3f} E{rnd.uniform(0, 1):.5f}\n"
                    for _ in range(int(gcode_mb * 1024 * 1024 / 40)))
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>" * 20, zipfile.ZIP_DEFLATED)
        z.writestr("Metadata/plate_1.png", LARGE, zipfile.ZIP_STORED)
        z.writestr("Metadata/plate_1_small.png", SMALL, zipfile.ZIP_STORED)
        z.writestr("Metadata/top_1.png", png(512, (9, 9, 9)), zipfile.ZIP_STORED)
        z.writestr("Metadata/plate_1.json", "{}", zipfile.ZIP_DEFLATED)
        z.writestr("3D/3dmodel.model", MODEL, zipfile.ZIP_DEFLATED)
        z.writestr("Metadata/project_settings.config", "{}" * 4000, zipfile.ZIP_DEFLATED)
        z.writestr("Metadata/plate_1.gcode", gcode, zipfile.ZIP_DEFLATED)
        z.writestr("Metadata/model_settings.config", "<config/>", zipfile.ZIP_DEFLATED)
        z.writestr("Metadata/slice_info.config", "<config/>", zipfile.ZIP_DEFLATED)
    return bytes(out.buf)


@pytest.fixture(scope="module")
def blob() -> bytes:
    return bambu_shaped_3mf()


class Counted:
    def __init__(self, data: bytes):
        self.f, self.n = io.BytesIO(data), 0

    def recv(self, k):
        b = self.f.read(k)
        self.n += len(b)
        return b


WANT = {"3D/3dmodel.model", "Metadata/plate_1.png", "Metadata/plate_1_small.png"}


def test_the_fixture_has_the_printers_shape(blob):
    """Pins the shape the reader is for: if the fixture stops setting bit 3, the hard path is no longer tested."""
    z = zipfile.ZipFile(io.BytesIO(blob))
    assert all(i.flag_bits & 0x08 for i in z.infolist())
    names = [i.filename for i in z.infolist()]
    assert names.index("3D/3dmodel.model") < names.index("Metadata/plate_1.gcode")
    assert struct.unpack_from("<I", blob, z.getinfo("Metadata/plate_1.png").header_offset + 18)[0] == 0   # size 0


def test_the_front_members_are_read_and_the_gcode_is_not(blob):
    """MUTANT: in `read_head`, keep walking past the `.gcode` member (delete the `.gcode` break)."""
    src = Counted(blob)
    got = zip_head.read_head(src.recv, WANT.__contains__, lambda d: WANT <= d.keys(), limit=len(blob))
    assert got["Metadata/plate_1.png"] == LARGE and got["Metadata/plate_1_small.png"] == SMALL
    assert TITLE in got["3D/3dmodel.model"].decode()
    assert src.n < len(blob) // 4, (src.n, len(blob))


def test_a_descriptor_signature_inside_a_stored_png_is_not_its_end(blob):
    """The 512 px PNG carries `PK\\x07\\x08` in a text chunk. MUTANT: in `_stored`, drop the CRC comparison."""
    assert b"PK\x07\x08" in LARGE
    got = zip_head.read_head(Counted(blob).recv, {"Metadata/plate_1.png"}.__contains__,
                             lambda d: "Metadata/plate_1.png" in d)
    assert got["Metadata/plate_1.png"] == LARGE
    Image.open(io.BytesIO(got["Metadata/plate_1.png"])).verify()


def test_a_member_behind_the_gcode_is_not_reached_and_nothing_raises(blob):
    """What the walk cannot reach cheaply it does not pretend to have."""
    src = Counted(blob)
    got = zip_head.read_head(src.recv, {"Metadata/slice_info.config"}.__contains__,
                             lambda d: "Metadata/slice_info.config" in d)
    assert got == {} and src.n < len(blob) // 4


@pytest.mark.parametrize("cut", [10, 100, 400, 2000, 30000])
def test_a_transfer_cut_short_returns_what_it_had(blob, cut):
    got = zip_head.read_head(Counted(blob[:cut]).recv, WANT.__contains__, lambda d: WANT <= d.keys())
    for k, v in got.items():
        assert v == zipfile.ZipFile(io.BytesIO(blob)).read(k)


def test_the_byte_limit_is_a_hard_ceiling(blob):
    src = Counted(blob)
    zip_head.read_head(src.recv, lambda n: True, lambda d: False, limit=5000)
    assert src.n <= 5000


# ------------------------------------------------------------------------------------------------ the driver, over FTP
class FakeConn:
    def __init__(self, data):
        self.src, self.closed = Counted(data), False

    def recv(self, k):
        return self.src.recv(k)

    def close(self):
        self.closed = True


class FakeFTP:
    """Answers like the A1's server: `nlst` gives BARE names, a missing file is a 550."""

    def __init__(self, files: dict[str, bytes]):
        self.files, self.retr, self.conn = files, [], None

    def nlst(self, folder):
        return [p.rsplit("/", 1)[-1] for p in self.files if p.rsplit("/", 1)[0] == folder.rstrip("/")]

    mode = "A"            # vsftpd starts in ASCII, and every LIST (`retrlines`) leaves it there

    def transfercmd(self, cmd, rest=None):
        path = cmd.split(" ", 1)[1]
        if rest and self.mode != "I":
            from ftplib import error_perm
            raise error_perm("550 No support for resume of ASCII transfer.")      # the H3C's own words
        self.retr.append(path)
        if path not in self.files:
            from ftplib import error_perm
            raise error_perm("550")
        self.conn = FakeConn(self.files[path][rest or 0:])
        return self.conn

    def voidcmd(self, cmd):
        if cmd.startswith("TYPE "):
            self.mode = cmd.split(" ", 1)[1]
        return "200"

    def voidresp(self):
        return "226"

    def retrlines(self, cmd, cb):
        self.mode = "A"
        folder = cmd.split(" ", 1)[1].rstrip("/")
        for i, (p, data) in enumerate(self.files.items()):
            if p.rsplit("/", 1)[0] == folder:
                cb(f"-rwxr-xr-x    1 103      107  {len(data):>12} Nov 0{1 + i % 8} 00:3{i % 10} {p.rsplit('/', 1)[1]}")

    def quit(self):
        pass


def driver(ftp, state) -> BambuDriver:
    d = BambuDriver.__new__(BambuDriver)
    d._ftp = lambda: ftp
    d.snapshot_state = lambda: state
    return d


def test_a_subtask_name_that_carries_its_extension_still_finds_the_file():
    """The live A1 reports `subtask_name` WITH `.3mf`. MUTANT: delete the `re.sub` in `_find_job`."""
    ftp = FakeFTP({"/cache/" + JOB: b"x"})
    assert BambuDriver._find_job(ftp, JOB) == "/cache/" + JOB
    assert BambuDriver._find_job(ftp, JOB[:-4]) == "/cache/" + JOB          # and without it, as before


async def test_the_head_is_a_small_3mf_with_the_title_and_the_plate_picture(tmp_path, blob):
    """End to end through the driver: the recorder's own readers find the title and both plate sizes in what
    `fetch_job_head` wrote, and only the front of the job was read. MUTANT: make `fetch_job_head` call
    `_fetch_sync` (the whole file) -- the byte count fails; or drop the plate PNG from `names` -- the picture fails."""
    ftp = FakeFTP({"/cache/" + JOB: blob})
    d = driver(ftp, {"subtask_name": JOB, "gcode_file": JOB})
    p = await d.fetch_job_head(tmp_path / "scratch")
    assert p is not None and ftp.retr == ["/cache/" + JOB] and ftp.conn.closed
    assert ftp.conn.src.n < len(blob) // 4
    assert adapt_source._model_metadata(Path(p)).get("Title") == TITLE
    assert thumbnails.from_3mf(Path(p), thumbnails.PREFER_LARGE) == LARGE
    assert thumbnails.from_3mf(Path(p), thumbnails.PREFER_SMALL) == SMALL


async def test_the_plate_being_printed_is_the_one_read(tmp_path):
    """`gcode_file` naming plate 2 reads plate_2.png, never plate 1's picture. MUTANT: hard-code plate 1."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("Metadata/plate_1.png", SMALL)
        z.writestr("Metadata/plate_2.png", LARGE)
        z.writestr("3D/3dmodel.model", MODEL)
    ftp = FakeFTP({"/" + JOB: out.getvalue()})
    d = driver(ftp, {"subtask_name": JOB, "gcode_file": "/data/Metadata/plate_2.gcode"})
    p = await d.fetch_job_head(tmp_path)
    assert thumbnails.from_3mf(Path(p), thumbnails.PREFER_LARGE) == LARGE
    assert "Metadata/plate_1.png" not in zipfile.ZipFile(p).namelist()


async def test_no_job_file_on_the_card_is_none_not_an_error(tmp_path):
    assert await driver(FakeFTP({}), {"subtask_name": JOB}).fetch_job_head(tmp_path) is None
    assert await driver(FakeFTP({}), {}).fetch_job_head(tmp_path) is None


async def test_the_recorder_is_given_the_head_not_the_whole_file(isolated_dirs, tmp_path):
    """The hub wires the recorder to `fetch_job_head` when the driver has one. MUTANT: revert `hub.job_file` to call
    `fetch_job_file` unconditionally."""
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.hub import build_context

    class Drv:
        calls = []

        async def fetch_job_head(self, dest):
            self.calls.append("head")
            return dest / "head.3mf"

        async def fetch_job_file(self, dest):
            self.calls.append("whole")
            return dest / "whole.3mf"

    ctx = build_context(MemoryStore())
    try:
        ctx.manager.drivers["a1"] = Drv()
        ctx.manager.connected.add("a1")
        got = await ctx.recorder._job_file("a1", tmp_path)
        assert got == tmp_path / "head.3mf" and Drv.calls == ["head"]
    finally:
        ctx.store.close()
