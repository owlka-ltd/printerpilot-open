"""A slicer's plate picture that is mostly empty plate is cropped to what is drawn (thumbnails.crop_to_content). The user's
"Busy Gecko 3.0" is one plate with its parts scattered across it, so its embedded picture is a few small sprites.

Conservative: a picture that already fills the frame, has nothing drawn, or has no plain background comes back as the SAME
bytes. Each test names the MUTATION that must turn it red."""
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from printerpilot_hub import thumbnails


def png(im: Image.Image, fmt="PNG") -> bytes:
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def sprite_on_transparent(size=512, box=(300, 100, 400, 180)) -> bytes:
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    im.paste((200, 30, 30, 255), box)
    return png(im)


def sprite_on_white(size=512, box=(300, 100, 400, 180)) -> bytes:
    im = Image.new("RGB", (size, size), (255, 255, 255))
    im.paste((30, 160, 60), box)
    return png(im)


def drawn_box(data: bytes):
    """Bounding box of what is not background in a picture (alpha or white)."""
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    bg = im.getpixel((0, 0))
    px = im.load()
    xs = [x for x in range(im.width) for y in range(im.height) if px[x, y] != bg]
    ys = [y for x in range(im.width) for y in range(im.height) if px[x, y] != bg]
    return im.size, (min(xs), min(ys), max(xs), max(ys))


@pytest.mark.parametrize("make", [sprite_on_transparent, sprite_on_white])
def test_a_tiny_sprite_on_a_big_plate_is_cropped_and_blown_up(make):
    """Both a transparent plate (alpha) and a plain-coloured one (corner colour). MUTANT: delete the crop, or compare the
    share against the wrong threshold (>= 0.45 never true here), or stop scaling back up."""
    before = make()
    after = thumbnails.crop_to_content(before)
    assert after != before
    (w, h), (x0, y0, x1, y1) = drawn_box(after)
    assert (w, h) == (512, 512)                              # back to the original size
    assert (x1 - x0) > 3 * 100 and (y1 - y0) > 3 * 80 * 0.9  # the 100x80 sprite now fills the frame (was 100 of 512 wide)
    assert x0 > 0 and y0 > 0 and x1 < 511 and y1 < 511       # with a margin, not touching the edge


def test_the_margin_is_about_eight_percent_and_the_result_is_square():
    """MUTANT: change SPRITE_MARGIN to 0 (the sprite then touches the frame), or skip squaring (a 100x80 sprite becomes a
    non-square crop)."""
    (w, h), (x0, y0, x1, y1) = drawn_box(thumbnails.crop_to_content(sprite_on_transparent()))
    assert w == h
    assert 0.04 * 512 < x0 < 0.2 * 512 or 0.04 * 512 < 512 - x1 < 0.2 * 512
    assert (x1 - x0 + 1) == pytest.approx(512 / 1.16, rel=0.08)      # the longer side plus 8% each side fills the frame


def test_a_picture_that_already_fills_the_frame_is_returned_byte_for_byte():
    """MUTANT: crop whatever the share (drop the `SPRITE_MAX_SHARE` test)."""
    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    im.paste((10, 90, 200, 255), (40, 30, 470, 480))
    full = png(im)
    assert thumbnails.crop_to_content(full) is full
    solid = png(Image.new("RGB", (512, 512), (90, 120, 200)))
    assert thumbnails.crop_to_content(solid) is solid


def test_a_picture_with_nothing_drawn_is_returned_unchanged_and_does_not_crash():
    """MUTANT: delete the `not len(xs)` guard."""
    for blank in (png(Image.new("RGBA", (512, 512), (0, 0, 0, 0))), png(Image.new("RGB", (512, 512), (255, 255, 255)))):
        assert thumbnails.crop_to_content(blank) is blank


def test_a_speck_or_a_picture_with_no_plain_background_is_left_alone():
    """A 2px speck is not a model; four different corners are not a plate on a plain ground. MUTANT: delete
    `SPRITE_MIN_SIDE_PX`, or the corner-agreement test."""
    speck = sprite_on_transparent(box=(300, 100, 302, 102))
    assert thumbnails.crop_to_content(speck) is speck
    im = Image.new("RGB", (512, 512), (255, 255, 255))
    for xy, c in (((0, 0), (255, 0, 0)), ((511, 0), (0, 255, 0)), ((0, 511), (0, 0, 255))):
        im.putpixel(xy, c)
    im.paste((30, 30, 30), (300, 100, 360, 160))
    odd = png(im)
    assert thumbnails.crop_to_content(odd) is odd


def test_something_that_is_not_a_picture_comes_back_as_it_was():
    """MUTANT: let the exception out."""
    for junk in (b"", b"not a picture", b"\x89PNG\r\n\x1a\ntruncated"):
        assert thumbnails.crop_to_content(junk) is junk


def test_a_cropped_jpeg_stays_a_jpeg():
    """MUTANT: always save as PNG (the content type would then change under the caller)."""
    im = Image.new("RGB", (512, 512), (255, 255, 255))
    im.paste((30, 160, 60), (300, 100, 400, 180))
    out = thumbnails.crop_to_content(png(im, "JPEG"))
    assert thumbnails.content_type(out) == "image/jpeg" and Image.open(io.BytesIO(out)).size == (512, 512)


def test_a_3mf_plate_picture_and_a_gcode_thumbnail_both_come_out_cropped(tmp_path):
    """The crop is applied where pictures are READ, so every route that serves an embedded picture gets it. MUTANT: apply it
    in `from_3mf` only (G-code would keep the sprite), or in neither."""
    raw = sprite_on_transparent()
    p = tmp_path / "Gecko.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/plate_1.png", raw)
    got = thumbnails.extract(p, thumbnails.PREFER_LARGE)
    assert got != raw and Image.open(io.BytesIO(got)).size == (512, 512)
    import base64
    b64 = base64.b64encode(raw).decode()
    g = tmp_path / "Gecko.gcode"
    g.write_text(f"; thumbnail begin 512x512 {len(b64)}\n; {b64}\n; thumbnail end\nG1 X1 Y1\n")
    got_g = thumbnails.extract(g, thumbnails.PREFER_LARGE)
    assert got_g == got


def test_a_full_frame_3mf_picture_stays_byte_identical_through_extract(tmp_path):
    """MUTANT: re-encode every picture."""
    im = Image.new("RGB", (64, 64), (200, 40, 40))
    raw = png(im)
    p = tmp_path / "Full.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/plate_1.png", raw)
    assert thumbnails.extract(p) == raw


def test_a_model_filling_half_the_frame_is_not_cropped():
    """Share 0.49 (a 360px square on 512px): cropping would zoom 1.2x for nothing. MUTANT: delete the share test (only the
    gain test would then catch it, and it lets this one through)."""
    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    im.paste((10, 90, 200, 255), (76, 76, 436, 436))
    full = png(im)
    assert thumbnails.crop_to_content(full) is full


def test_a_long_thin_sprite_that_a_square_crop_could_not_improve_is_left_alone():
    """MUTANT: delete the `SPRITE_MIN_GAIN` test (a 500x60 strip would be re-encoded for no gain)."""
    strip = sprite_on_transparent(box=(6, 200, 506, 260))
    assert thumbnails.crop_to_content(strip) is strip
