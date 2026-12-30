"""A Bambu job reported by its 3MF TITLE, not its file name.

Measured read-only on the printer while it printed: MQTT ``subtask_name`` was ``"Twisty Narwhal Bun Buns (Viral
Macaroons)"`` and ``gcode_file`` ``/data/Metadata/plate_1.gcode``; the file on its storage was
``Macaroon7_PINK_HF_9h15m_FIXED.gcode.3mf`` (saved 00:37, 414 layers). Beside it sat
``Macaroon5_PINK_0.4_11h26m_FIXED.gcode.3mf`` (saved 00:38, 199 layers) with THE SAME TITLE. The driver matched by
name only, so the recorder's three reads found nothing and the print's picture never came.

Each test names the MUTATION that turns it red."""
import io
import random
import zipfile
from pathlib import Path

from printerpilot_hub import thumbnails
from printerpilot_hub.drivers.bambu import BambuDriver
from test_bambu_job_head import FakeFTP, png, driver

TITLE = "Twisty Narwhal Bun Buns (Viral Macaroons)"
PIC7, PIC5 = png(256, (240, 150, 190)), png(256, (20, 20, 200))


def job(title: str, layers: int, pic: bytes, gcode_kb: int = 600, mesh_kb: int = 64) -> bytes:
    out = io.BytesIO()
    body = "".join(f"G1 X{i % 250} Y{i % 7} E0.0{i % 9}\n" for i in range(gcode_kb * 40))
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("Metadata/plate_1.png", pic, zipfile.ZIP_STORED)
        z.writestr("Metadata/plate_1_small.png", pic, zipfile.ZIP_STORED)
        z.writestr("3D/3dmodel.model", f'<model><metadata name="Title">{title.replace("(", "&#40;")}</metadata>'
                                        f'</model>', zipfile.ZIP_DEFLATED)
        # the MESH: big and incompressible, as on the printer (34 MB there), between the front and the G-code
        z.writestr("3D/Objects/object_1.model", random.Random(layers).randbytes(mesh_kb * 1024), zipfile.ZIP_STORED)
        z.writestr("Metadata/plate_1.gcode", f"; HEADER_BLOCK_START\n; total layer number: {layers}\n"
                                             f"; HEADER_BLOCK_END\n{body}", zipfile.ZIP_DEFLATED)
        z.writestr("Metadata/slice_info.config", "<config/>", zipfile.ZIP_DEFLATED)
    return out.getvalue()


D7, D5 = job(TITLE, 414, PIC7), job(TITLE, 199, PIC5)


class OrderedFTP(FakeFTP):
    """The files' LIST dates follow the dict order: the LAST one is the newest (Macaroon5 at 00:38, as on the printer)."""

    def retrlines(self, cmd, cb):
        self.mode = "A"           # as ftplib does: a LIST is an ASCII transfer
        folder = cmd.split(" ", 1)[1].rstrip("/")
        for i, (p, data) in enumerate(self.files.items()):
            if p.rsplit("/", 1)[0] == folder:
                cb(f"-rwxr-xr-x    1 103      107  {len(data):>12} Nov 08 00:{30 + i:02d} {p.rsplit('/', 1)[1]}")


def state(layers=414):
    return {"subtask_name": TITLE, "gcode_file": "/data/Metadata/plate_1.gcode", "total_layer_num": layers}


async def test_the_only_file_titled_after_the_job_gives_its_picture(tmp_path):
    """MUTANT: drop the title fallback in `_job_candidates` (return [] after `_find_job`) -- no head, no picture."""
    ftp = OrderedFTP({"/Other.gcode.3mf": job("Something else", 10, PIC5), "/Macaroon7.gcode.3mf": D7})
    p = await driver(ftp, state()).fetch_job_head(tmp_path)
    assert p is not None and Path(p).name == "Macaroon7.gcode.3mf"
    assert thumbnails.from_3mf(Path(p), thumbnails.PREFER_LARGE) == PIC7


async def test_two_files_with_one_title_are_told_apart_by_the_printers_layer_count(tmp_path):
    """Macaroon5 is NEWER and has the same title; the printer is on Macaroon7's 414 layers. MUTANT: in `_jobs_by_title`
    skip the layer narrowing (newest wins) -- Macaroon5's blue picture is served for the pink print."""
    ftp = OrderedFTP({"/Macaroon7.gcode.3mf": D7, "/Macaroon5.gcode.3mf": D5})
    p = await driver(ftp, state(414)).fetch_job_head(tmp_path / "a")
    assert thumbnails.from_3mf(Path(p), thumbnails.PREFER_LARGE) == PIC7
    p = await driver(OrderedFTP({"/Macaroon7.gcode.3mf": D7, "/Macaroon5.gcode.3mf": D5}),
                     state(199)).fetch_job_head(tmp_path / "b")
    assert thumbnails.from_3mf(Path(p), thumbnails.PREFER_LARGE) == PIC5


async def test_the_layer_count_is_read_by_range_not_by_downloading_the_file(tmp_path):
    """Only the zip's directory and the G-code's front are read. MUTANT: set `RANGE_BUDGET` huge and read whole files
    in `_remote_layers` -- the byte count fails."""
    big7, big5 = job(TITLE, 414, PIC7, mesh_kb=6000), job(TITLE, 199, PIC5, mesh_kb=6000)
    ftp = OrderedFTP({"/Macaroon7.gcode.3mf": big7, "/Macaroon5.gcode.3mf": big5})
    read = []
    orig = ftp.transfercmd

    def counting(cmd, rest=None):
        conn = orig(cmd, rest)
        read.append(conn)
        return conn
    ftp.transfercmd = counting
    d = driver(ftp, state(414))
    paths, certain = d._job_candidates(ftp, TITLE, 414, 1)
    assert paths[0] == "/Macaroon7.gcode.3mf" and certain
    assert sum(c.src.n for c in read) < (len(big7) + len(big5)) // 4


async def test_the_whole_copy_is_kept_only_when_it_is_certainly_this_print(tmp_path):
    """Two same-titled files and NO layer count from the printer: nothing is downloaded as this print's file.
    MUTANT: in `_fetch_sync` ignore `certain` -- the newer sibling is kept as the print's G-code."""
    ftp = OrderedFTP({"/Macaroon7.gcode.3mf": D7, "/Macaroon5.gcode.3mf": D5})
    ftp.retrbinary = lambda cmd, cb: cb(ftp.files[cmd.split(" ", 1)[1]])
    assert await driver(ftp, state(0)).fetch_job_file(tmp_path / "x") is None
    p = await driver(ftp, state(414)).fetch_job_file(tmp_path / "y")
    assert p is not None and Path(p).read_bytes() == D7


async def test_a_name_match_is_still_used_and_no_title_is_read(tmp_path):
    """The A1 case (`subtask_name` IS the file) must not open any other file."""
    ftp = OrderedFTP({"/Macaroon5.gcode.3mf": D5, f"/{TITLE}.gcode.3mf": D7})
    paths, certain = driver(ftp, state())._job_candidates(ftp, TITLE)
    assert paths == [f"/{TITLE}.gcode.3mf"] and certain and ftp.retr == []


def test_titles_read_once_are_not_read_again_on_the_next_ask():
    """A long print re-asks every few minutes: one LIST, no re-reads. MUTANT: drop the `_title_seen` cache."""
    ftp = OrderedFTP({"/Macaroon7.gcode.3mf": D7, "/Other.gcode.3mf": job("Other", 3, PIC5)})
    d = driver(ftp, state())
    d._job_candidates(ftp, TITLE, 414)
    n = len(ftp.retr)
    assert d._job_candidates(ftp, TITLE, 414) == (["/Macaroon7.gcode.3mf"], True)
    assert len(ftp.retr) == n


def test_title_entities_and_spacing_do_not_hide_the_match():
    assert BambuDriver._title_key(" Twisty  Narwhal Bun Buns (Viral Macaroons) ") == BambuDriver._title_key(TITLE)
