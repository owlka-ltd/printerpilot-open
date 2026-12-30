"""One small picture, fetched whole and only if it really is a picture."""
from __future__ import annotations

from .live import USER_AGENT

UNLABELLED_BINARY = ("binary/octet-stream", "application/octet-stream")
MAX_IMAGE_BYTES = 400_000              # a 400-640 px WebP is 20-60 KB; anything this large is not the variant we asked for


class NotAnImage(Exception):
    """A reply that was not an image: what the server said, kept so the stop sentence says what actually came back instead of
    guessing. (On a run stopped on such a reply and the reply was not kept, so nobody could say what it was.)"""

    def __init__(self, status: int, content_type: str, head: bytes):
        super().__init__(f"{status} {content_type}")
        self.status, self.content_type = status, content_type
        self.head = head[:200].decode("utf-8", "replace").replace("\n", " ").strip()


async def http_image(url: str) -> tuple[int, "bytes | None"]:
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}) as s:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
            if r.status != 200:
                return r.status, None
            ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()      # "Binary/Octet-Stream; charset=..." too
            # `image/*`, or an UNLABELLED binary: the CDN serves an address whose extension it does not recognise (a `.jfif` cover,
            # seen, 200 `binary/octet-stream`) with no image type even after converting it. The BODY then decides
            # (`looks_like_webp` in fetch_images). Anything else (text/html, JSON, ...) is a page, not a picture.
            if not (ctype.startswith("image/") or ctype in UNLABELLED_BINARY):
                raise NotAnImage(r.status, ctype, await r.content.read(200))
            # READ THE WHOLE BODY. `content.read(n)` returns only what has ARRIVED so far (one network chunk), which cut 93 of 100
            # thumbnails off at about 390 bytes. Loop to the end, but stop past the size we would ever keep.
            chunks, total = [], 0
            async for chunk in r.content.iter_chunked(16384):
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    break
            return r.status, b"".join(chunks)
