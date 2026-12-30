"""HEVC video for COMPACTED recordings, using the Mac's own AVFoundation (cap + compaction).

ON WINDOWS the same four entry points (`unavailable`, `encode`, `probe`, `Decoder`) hand over to video_mf.py, which writes and
reads H.264 through Media Foundation (hub on Windows, slice W8). Nothing below the `_windows()` checks changes on a Mac.

WHY AVFOUNDATION AND NOT FFMPEG. The hub is Mac-only, and a customer's Mac has no ffmpeg: it is a Homebrew install on the user's
Mac and nowhere else. AVFoundation is part of macOS on every Mac, encodes HEVC in hardware (VideoToolbox), and is reached from
Python through PyObjC (MIT; pinned in requirements.txt, so the installer bundles it like every other wheel). Measured on the
user's real U1 frames: 600 frames at 1920x1080 encoded in 3 s, 10.5x smaller, one frame decoded in ~30 ms.

THE ENCODE RUNS IN A CHILD PROCESS (`python -m printerpilot_hub.video encode <spec.json> <result.json>`), at background
priority. It is long, it is native code, and a crash in it must not take the recorder with it. The DECODE (one frame for
a scrub) runs in the hub, because a scrub cannot wait for a Python start-up.

Frame k of a compacted recording is presentation time k/FPS in the file: the timestamps live in the recorder's index,
not in the video, so the video's own clock is only a frame counter.
"""
from __future__ import annotations

import collections
import io
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import hostos

log = logging.getLogger("printerpilot.video")

FPS = 24                 # frame k is at k/FPS seconds in the file
GOP = 24                 # a keyframe every 24 frames: a scrub decodes at most 23 frames to reach the one it wants
TARGET_RATIO = 10.0
MIN_BITRATE = 150_000
MAX_BITRATE = 20_000_000
OUT_QUALITY = 0.72       # JPEG quality of a decoded frame; at this the answer is about the size of the original frame


def _windows() -> bool:
    """Compacted video is made and read through Media Foundation (video_mf.py). A function so a test can ask what the Windows branch would do."""
    return sys.platform == "win32"


def unavailable() -> str | None:
    """Why this Mac cannot make or read compacted video, or None when it can. Never raises."""
    if _windows():
        from . import video_mf
        return video_mf.unavailable()
    try:
        import AVFoundation as AVF  # noqa: F401
        import CoreMedia  # noqa: F401
        import Quartz  # noqa: F401
        if not hasattr(AVF, "AVVideoCodecTypeHEVC"):
            return "this Mac's AVFoundation has no HEVC encoder"
        return None
    except Exception as e:                   # ImportError, or a broken PyObjC install
        return f"PyObjC/AVFoundation not importable ({type(e).__name__}: {e})"


def bitrate_for(jpeg_bytes: int, frames: int, ratio: float = TARGET_RATIO) -> int:
    """The average bit rate that makes `frames` pictures, played at FPS, about `ratio` times smaller than their JPEGs."""
    if frames <= 0:
        return MIN_BITRATE
    seconds = frames / FPS
    return int(min(MAX_BITRATE, max(MIN_BITRATE, jpeg_bytes * 8 / ratio / seconds)))


# ---------------------------------------------------------------------------------------------------------------- encode
def _cgimage(path: str):
    import Quartz
    from Foundation import NSData
    data = NSData.dataWithContentsOfFile_(path)
    if data is None:
        return None
    src = Quartz.CGImageSourceCreateWithData(data, None)
    if src is None or Quartz.CGImageSourceGetCount(src) < 1:
        return None
    return Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)


def encode(paths: list[str], out: str, bitrate: int, max_height: int | None = None) -> dict[str, Any]:
    """Encode the JPEGs at `paths`, in order, into an HEVC MP4 at `out`.

    Returns {"encoded": [input indices that became frames 0..n-1, in order], "skipped": [input indices that could not
    be read], "width", "height"}. A picture of a different size from the first is scaled to fit. Raises on any failure
    of the writer itself; the caller then deletes `out` and keeps every JPEG.

    `max_height` makes a SMALLER video (a relay-sized timelapse, 720 p): the first picture's size is scaled down to it,
    keeping its shape, and every later picture is scaled to match. On Windows it is not applied (Media Foundation's
    encoder keeps the picture size); the bitrate cap the caller passes still keeps the file small."""
    if _windows():
        from . import video_mf
        return video_mf.encode(paths, out, bitrate)
    import objc
    import AVFoundation as AVF
    import CoreMedia as CM
    import Quartz
    from Foundation import NSURL

    first = None
    for i, p in enumerate(paths):
        first = _cgimage(p)
        if first is not None:
            break
    if first is None:
        raise RuntimeError("no readable picture to encode")
    w = Quartz.CGImageGetWidth(first) & ~1          # HEVC wants even dimensions
    h = Quartz.CGImageGetHeight(first) & ~1
    if max_height and h > max_height:
        w, h = (round(w * max_height / h) & ~1), (max_height & ~1)
    if w < 16 or h < 16:
        raise RuntimeError(f"pictures too small to encode ({w}x{h})")
    if os.path.exists(out):
        os.remove(out)
    writer, err = AVF.AVAssetWriter.assetWriterWithURL_fileType_error_(NSURL.fileURLWithPath_(out), AVF.AVFileTypeMPEG4,
                                                                       None)
    if writer is None:
        raise RuntimeError(f"cannot create the video writer: {err}")
    settings = {AVF.AVVideoCodecKey: AVF.AVVideoCodecTypeHEVC, AVF.AVVideoWidthKey: w, AVF.AVVideoHeightKey: h,
                AVF.AVVideoCompressionPropertiesKey: {AVF.AVVideoAverageBitRateKey: int(bitrate),
                                                      AVF.AVVideoMaxKeyFrameIntervalKey: GOP,
                                                      AVF.AVVideoAllowFrameReorderingKey: False}}
    inp = AVF.AVAssetWriterInput.assetWriterInputWithMediaType_outputSettings_(AVF.AVMediaTypeVideo, settings)
    inp.setExpectsMediaDataInRealTime_(False)
    attrs = {Quartz.kCVPixelBufferPixelFormatTypeKey: Quartz.kCVPixelFormatType_32BGRA,
             Quartz.kCVPixelBufferWidthKey: w, Quartz.kCVPixelBufferHeightKey: h}
    adaptor = AVF.AVAssetWriterInputPixelBufferAdaptor \
        .assetWriterInputPixelBufferAdaptorWithAssetWriterInput_sourcePixelBufferAttributes_(inp, attrs)
    writer.addInput_(inp)
    if not writer.startWriting():
        raise RuntimeError(f"the video writer would not start: {writer.error()}")
    writer.startSessionAtSourceTime_(CM.CMTimeMake(0, FPS))
    ci = Quartz.CIContext.contextWithOptions_(None)
    encoded: list[int] = []
    skipped: list[int] = []
    for i, p in enumerate(paths):
        with objc.autorelease_pool():           # 20,000 frames in one loop: without a pool every frame's buffers pile up
            img = _cgimage(p)
            if img is None:
                skipped.append(i)
                continue
            image = Quartz.CIImage.imageWithCGImage_(img)
            iw, ih = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img)
            if (iw, ih) != (w, h):
                image = image.imageByApplyingTransform_(Quartz.CGAffineTransformMakeScale(w / iw, h / ih))
            deadline = time.monotonic() + 60
            while not inp.isReadyForMoreMediaData():
                if writer.status() != AVF.AVAssetWriterStatusWriting or time.monotonic() > deadline:
                    raise RuntimeError(f"the video writer stopped taking frames: {writer.error()}")
                time.sleep(0.002)
            rv, pb = Quartz.CVPixelBufferPoolCreatePixelBuffer(None, adaptor.pixelBufferPool(), None)
            if rv != 0 or pb is None:
                raise RuntimeError(f"no pixel buffer ({rv})")
            ci.render_toCVPixelBuffer_(image, pb)
            if not adaptor.appendPixelBuffer_withPresentationTime_(pb, CM.CMTimeMake(len(encoded), FPS)):
                raise RuntimeError(f"the video writer refused frame {i}: {writer.error()}")
            encoded.append(i)
    if not encoded:
        writer.cancelWriting()
        raise RuntimeError("no picture could be read")
    inp.markAsFinished()
    done = threading.Event()
    writer.finishWritingWithCompletionHandler_(done.set)
    if not done.wait(600):
        raise RuntimeError("the video writer did not finish within 10 minutes")
    if writer.status() != AVF.AVAssetWriterStatusCompleted:
        raise RuntimeError(f"the video writer failed: {writer.error()}")
    return {"encoded": encoded, "skipped": skipped, "width": w, "height": h}


# ---------------------------------------------------------------------------------------------------------------- decode
def probe(path: str) -> dict[str, Any]:
    """{"frames", "width", "height"} counted from the file itself (every sample read, none decoded). Raises if unreadable."""
    if _windows():
        from . import video_mf
        return video_mf.probe(path)
    import objc
    import AVFoundation as AVF
    from Foundation import NSURL
    asset = AVF.AVURLAsset.URLAssetWithURL_options_(NSURL.fileURLWithPath_(path), None)
    tracks = asset.tracksWithMediaType_(AVF.AVMediaTypeVideo)
    if not tracks:
        raise RuntimeError("the video has no picture track")
    track = tracks[0]
    size = track.naturalSize()
    reader, err = AVF.AVAssetReader.assetReaderWithAsset_error_(asset, None)
    if reader is None:
        raise RuntimeError(f"cannot read the video: {err}")
    output = AVF.AVAssetReaderTrackOutput.assetReaderTrackOutputWithTrack_outputSettings_(track, None)
    reader.addOutput_(output)
    if not reader.startReading():
        raise RuntimeError(f"cannot read the video: {reader.error()}")
    n = 0
    while True:
        with objc.autorelease_pool():
            sb = output.copyNextSampleBuffer()
            if sb is None:
                break
            import CoreMedia as CM
            n += CM.CMSampleBufferGetNumSamples(sb)
    if reader.status() != AVF.AVAssetReaderStatusCompleted:
        raise RuntimeError(f"the video could not be read to the end: {reader.error()}")
    return {"frames": n, "width": int(size.width), "height": int(size.height)}


class Decoder:
    """Pictures out of compacted videos, one at a time, with a byte-bounded cache of the answers.

    A scrub asks for the same few frames again and again (the thumbnail strip, then the frame it settles on), so the
    decoded JPEGs are kept, newest-used first, up to CACHE_BYTES. One lock: AVAssetImageGenerator is not promised to be
    safe across threads, and a scrub is one person moving one slider."""

    CACHE_BYTES = 64 * 1024 * 1024
    GENERATORS = 4

    def __init__(self, cache_bytes: int | None = None):
        self._lock = threading.Lock()
        self._cache: collections.OrderedDict[tuple[str, int, bool], bytes] = collections.OrderedDict()
        self._cache_bytes = 0
        self._limit = self.CACHE_BYTES if cache_bytes is None else cache_bytes
        self._gens: collections.OrderedDict[str, Any] = collections.OrderedDict()
        self.decodes = 0

    def forget(self, path: str) -> None:
        """Drop everything held for a video that is about to be deleted."""
        with self._lock:
            self._gens.pop(path, None)
            for k in [k for k in self._cache if k[0] == path]:
                self._cache_bytes -= len(self._cache.pop(k))

    def _generator(self, path: str):
        import AVFoundation as AVF
        import CoreMedia as CM
        from Foundation import NSURL
        g = self._gens.get(path)
        if g is None:
            asset = AVF.AVURLAsset.URLAssetWithURL_options_(NSURL.fileURLWithPath_(path), None)
            g = AVF.AVAssetImageGenerator.assetImageGeneratorWithAsset_(asset)
            g.setRequestedTimeToleranceBefore_(CM.kCMTimeZero)      # the EXACT frame, never a neighbouring keyframe
            g.setRequestedTimeToleranceAfter_(CM.kCMTimeZero)
            self._gens[path] = g
            while len(self._gens) > self.GENERATORS:
                self._gens.popitem(last=False)
        else:
            self._gens.move_to_end(path)
        return g

    def frame(self, path: str, index: int, thumb: bool = False) -> bytes | None:
        """Frame `index` of the video at `path` as a JPEG (a thumbnail when `thumb`), or None if it cannot be read."""
        key = (path, int(index), bool(thumb))
        with self._lock:
            got = self._cache.get(key)
            if got is not None:
                self._cache.move_to_end(key)
                return got
            full = self._cache.get((path, int(index), False))
            if full is None:
                full = self._decode(path, int(index))
                if full is None:
                    return None
                self._put((path, int(index), False), full)
            if not thumb:
                return full
        from .recorder import make_thumb          # the same thumbnail the recorder makes for a live frame
        small = make_thumb(full) or full
        with self._lock:
            self._put(key, small)
        return small

    def _put(self, key: tuple[str, int, bool], data: bytes) -> None:
        if key in self._cache:
            return
        self._cache[key] = data
        self._cache_bytes += len(data)
        while self._cache_bytes > self._limit and self._cache:
            _, old = self._cache.popitem(last=False)
            self._cache_bytes -= len(old)

    def _decode(self, path: str, index: int) -> bytes | None:
        if _windows():
            if not os.path.exists(path):
                return None
            try:
                from . import video_mf
                got = video_mf.decode_jpeg(path, index)
            except Exception as e:
                log.warning("could not decode frame %d of %s: %s: %s", index, path, type(e).__name__, e)
                return None
            if got is not None:
                self.decodes += 1
            return got
        import objc
        import CoreMedia as CM
        import Quartz
        if not os.path.exists(path):
            return None
        try:
            with objc.autorelease_pool():
                got = self._generator(path).copyCGImageAtTime_actualTime_error_(CM.CMTimeMake(index, FPS), None, None)
                img = got[0] if isinstance(got, tuple) else got
                if img is None:
                    return None
                data = Quartz.CFDataCreateMutable(None, 0)
                dst = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
                Quartz.CGImageDestinationAddImage(dst, img, {Quartz.kCGImageDestinationLossyCompressionQuality: OUT_QUALITY})
                if not Quartz.CGImageDestinationFinalize(dst):
                    return None
                self.decodes += 1
                return bytes(data)
        except Exception as e:
            log.warning("could not decode frame %d of %s: %s: %s", index, path, type(e).__name__, e)
            return None


def looks_alike(a: bytes, b: bytes, limit: float = 24.0) -> tuple[bool, float]:
    """Do two JPEGs show the same picture? Mean absolute difference of small grey copies, 0-255. A frame decoded from
    the video differs from its original by compression only (a few units); a DIFFERENT frame, or a wrong order, by
    far more on a printer camera whose toolhead moves. Used to prove the video before any JPEG is deleted."""
    from PIL import Image, ImageChops, ImageStat
    x = Image.open(io.BytesIO(a)).convert("L").resize((64, 36))
    y = Image.open(io.BytesIO(b)).convert("L").resize((64, 36))
    d = ImageStat.Stat(ImageChops.difference(x, y)).mean[0]
    return d <= limit, d


# ------------------------------------------------------------------------------------------------------------ child entry
def _child(spec_path: str, result_path: str) -> int:
    hostos.lower_own_priority(15)
    spec = json.loads(Path(spec_path).read_text())
    try:
        res = encode(spec["paths"], spec["out"], int(spec["bitrate"]), spec.get("max_height"))
        res["ok"] = True
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    Path(result_path).write_text(json.dumps(res))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "encode":
        sys.exit(_child(sys.argv[2], sys.argv[3]))
    print("usage: python -m printerpilot_hub.video encode <spec.json> <result.json>", file=sys.stderr)
    sys.exit(2)
