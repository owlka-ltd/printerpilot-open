"""Pieces shared by both sites: safe description text, licences, counts, and "does this match HIS printers and filament".

THREAT MODEL: accidents, not a hostile site. A site that changes shape must give an empty field, never a crash and never
a made-up number; a description written in HTML must reach the phone as plain text blocks, never as markup the phone
might render. The sanitiser below is an ALLOWLIST (p / h / li / img text), so anything it does not know is dropped
rather than passed through. It is not a defence against a site deliberately attacking a client: the phones render
only text and our own image views, which is the real boundary.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

MAX_BLOCKS = 400            # a runaway description must not become a 5 MB answer
MAX_BLOCK_CHARS = 4000


def count(v: Any) -> int | None:
    """A whole non-negative count, or None when the site did not give one (None is "unknown", never zero)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and v >= 0:
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f >= 0 else None     # NaN and negatives are not measurements


def norm(s: Any) -> str:
    """Lower-case letters and digits only: how printer names are compared ("Bambu Lab A1" == "bambulaba1")."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


# ---------------------------------------------------------------------------------------------- safe description
_BLOCK_TAGS = {"p", "div", "section", "article", "blockquote", "pre", "br", "tr", "table", "figure", "figcaption"}
_HEAD_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_DROP_TAGS = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math", "form", "button",
              "select", "textarea", "head", "title", "video", "audio", "canvas"}


def safe_image_url(u: Any, allowed_hosts: tuple[str, ...]) -> str | None:
    """An image address the phone may load: https, on one of the site's own image hosts. Anything else is dropped."""
    if not isinstance(u, str):
        return None
    u = u.strip()
    try:
        p = urlparse(u)
    except ValueError:
        return None
    if p.scheme != "https" or not p.hostname:
        return None
    host = p.hostname.lower()
    if not any(host == h or host.endswith("." + h) for h in allowed_hosts):
        return None
    return u


class _Blocks(HTMLParser):
    def __init__(self, image_hosts: tuple[str, ...]):
        super().__init__(convert_charrefs=True)
        self.out: list[dict[str, Any]] = []
        self.buf: list[str] = []
        self.kind = "p"
        self.drop = 0
        self.hosts = image_hosts

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text and len(self.out) < MAX_BLOCKS:
            self.out.append({"type": self.kind, "text": text[:MAX_BLOCK_CHARS]})
        self.kind = "p"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _DROP_TAGS:
            self.drop += 1
            return
        if self.drop:
            return
        if tag in _HEAD_TAGS:
            self._flush()
            self.kind = "h"
        elif tag == "li":
            self._flush()
            self.kind = "li"
        elif tag in _BLOCK_TAGS:
            self._flush()
        elif tag == "img":
            src = dict(attrs).get("src")
            url = safe_image_url(src, self.hosts)
            if url:
                self._flush()
                if len(self.out) < MAX_BLOCKS:
                    self.out.append({"type": "img", "url": url})

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _DROP_TAGS:
            return                                   # a self-closed <script/> must not open a drop that never closes
        self.handle_starttag(tag, attrs)
        if tag.lower() in _HEAD_TAGS or tag.lower() == "li":
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _DROP_TAGS:
            self.drop = max(0, self.drop - 1)
            return
        if self.drop:
            return
        if tag in _HEAD_TAGS or tag == "li" or tag in _BLOCK_TAGS or tag in ("ul", "ol"):
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self.drop:
            self.buf.append(data)


def description_blocks(raw: Any, image_hosts: tuple[str, ...]) -> list[dict[str, Any]]:
    """A site's description HTML -> `[{"type": "p"|"h"|"li"|"img", "text"?|"url"?}]`. NO HTML survives: tags are read,
    never copied; text is unescaped once and handed over as plain text; links become their words (the client opens the
    site page itself, never a link from here); images only from the site's own https image hosts."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    p = _Blocks(image_hosts)
    try:
        p.feed(raw)
        p.close()
    except Exception:      # noqa: BLE001 - malformed markup must cost the description, never the page
        return [{"type": "p", "text": re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", raw))).strip()[:MAX_BLOCK_CHARS]}]
    p._flush()
    return p.out


def plain_text(raw: Any, limit: int = 4000) -> str:
    """One line of plain text from text-or-HTML (comments)."""
    blocks = description_blocks(raw, ()) if isinstance(raw, str) and "<" in raw else None
    if blocks is not None:
        s = " ".join(b.get("text", "") for b in blocks if b.get("text"))
    else:
        s = str(raw or "")
    return re.sub(r"\s+", " ", s).strip()[:limit]


# ---------------------------------------------------------------------------------------------- licences
_CC = {
    "CC0": ("Public domain (CC0)", True, True),
    "BY": ("Creative Commons Attribution", True, True),
    "BY-SA": ("Creative Commons Attribution-ShareAlike", True, True),
    "BY-ND": ("Creative Commons Attribution-NoDerivatives", True, False),
    "BY-NC": ("Creative Commons Attribution-NonCommercial", False, True),
    "BY-NC-SA": ("Creative Commons Attribution-NonCommercial-ShareAlike", False, True),
    "BY-NC-ND": ("Creative Commons Attribution-NonCommercial-NoDerivatives", False, False),
    "GPL": ("GNU General Public License", True, True),
    "LGPL": ("GNU Lesser General Public License", True, True),
    "BSD": ("BSD License", True, True),
    "MIT": ("MIT License", True, True),
    "SDFL": ("Standard Digital File License", False, False),
    "APACHE-2.0": ("Apache License 2.0", True, True),
    "CERN-OHL": ("CERN Open Hardware Licence", True, True),
    "COMMERCIAL": ("Commercial use allowed", True, False),           # Printables' own "Commercial Use" licences
}


def licence_code(raw: Any) -> str | None:
    """The canonical code for a licence as a site spells it ("CC BY-NC-SA 4.0", "BY-NC", "Creative Commons -
    Attribution - Non-Commercial", "Standard Digital File License"), or None when it is not one we know."""
    s = str(raw or "").strip()
    if not s:
        return None
    up = s.upper()
    if "STANDARD DIGITAL FILE" in up:
        return "SDFL"
    if up.startswith("COMMERCIAL USE") or up.startswith("COMM."):
        return "COMMERCIAL"
    if "APACHE" in up:
        return "APACHE-2.0"
    if "CERN" in up and "OHL" in up.replace(" ", "-") or "CERN OPEN HARDWARE" in up:
        return "CERN-OHL"
    if "PUBLIC DOMAIN" in up or re.search(r"\bCC0\b|\bCC-?ZERO\b", up):
        return "CC0"
    for k in ("LGPL", "GPL", "BSD", "MIT"):
        if re.search(rf"\b{k}\b", up):
            return k
    words = re.sub(r"[^A-Z]+", " ", up)
    has = lambda *ws: any(re.search(rf"\b{w}\b", words) for w in ws)   # noqa: E731
    by = has("BY", "ATTRIBUTION")
    if not by and not has("CC", "CREATIVE", "COMMONS"):
        return None
    parts = ["BY"]
    if has("NC", "NONCOMMERCIAL") or re.search(r"NON\s*-?\s*COMMERCIAL", up):
        parts.append("NC")
    if has("ND", "NODERIVATIVES", "NODERIVS") or re.search(r"NO\s*-?\s*DERIV", up):
        parts.append("ND")
    elif has("SA", "SHAREALIKE") or re.search(r"SHARE\s*-?\s*ALIKE", up):
        parts.append("SA")
    return "-".join(parts)


def classify_licence(raw: Any, *, exclude_commercial: bool = False, disallow_remixing: bool | None = None,
                     name: str | None = None) -> dict[str, Any]:
    """`{"code","name","commercial_ok","remix_ok","note"}`. Unknown is never treated as permissive: an unrecognised
    licence is `commercial_ok: False` with a note to read it on the site. Printables' own "exclude commercial usage"
    switch and "disallow remixing" flag override what the licence text alone would allow."""
    code = licence_code(raw)
    if code is None:
        return {"code": None, "name": (name or str(raw or "")).strip() or "Licence not stated",
                "commercial_ok": False, "remix_ok": False,
                "note": "The licence is not one PrinterPilot recognises. Read it on the site before selling or sharing prints."}
    title, commercial, remix = _CC[code]
    if exclude_commercial:
        commercial = False
    if disallow_remixing is True:
        remix = False
    notes = []
    if not commercial:
        notes.append("Not for commercial use.")
    if not remix:
        notes.append("Do not share remixes or changed versions.")
    if code == "SDFL":
        notes.append("Do not share or sell the file or prints of it.")
    if code.startswith("BY") or code in ("GPL", "LGPL", "BSD", "MIT", "APACHE-2.0", "CERN-OHL"):
        notes.append("Credit the designer.")
    return {"code": "Standard Digital File License" if code == "SDFL" else code, "name": name or title,
            "commercial_ok": commercial, "remix_ok": remix, "note": " ".join(notes)}


# ---------------------------------------------------------------------------------------------- his printers / filament
def profile_matches(*, site_printer_names: list[str], nozzle_mm: float | None, materials: list[dict[str, Any]],
                    my_printers: list[dict[str, Any]], my_filaments: list[dict[str, Any]], site: str) -> dict[str, Any]:
    """`{"printer_id": <his printer this profile is FOR> | None, "filament": True | False | None}`.

    printer_id: the profile names one of his printers, as the printer it was made for or one the site lists it as
    compatible with (by the same name match the filters use). It does NOT say "an SV08 Max could print this" when the
    site does not.
    filament: True when every material the profile needs is a material he has loaded on that printer (or, with no
    printer match, on any printer); False when he has none of one of them; None when either side does not say."""
    pid = None
    names = {norm(n) for n in site_printer_names if n}
    for p in my_printers:
        site_name = p.get("makerworld_name") if site == "makerworld" else p.get("printables_name")
        cands = {norm(p.get("name")), norm(f"{p.get('brand', '')} {p.get('model', '')}"), norm(site_name)}
        cands.discard("")
        if names & cands:
            nz = p.get("nozzle_mm")
            if nozzle_mm is None or nz is None or abs(float(nz) - float(nozzle_mm)) < 0.01:
                pid = p["id"]
                break
    need = {norm(m.get("material")) for m in materials if m.get("material")}
    need.discard("")
    pool = [f for f in my_filaments if pid is None or f.get("printer_id") == pid]
    have = {norm(f.get("material")) for f in pool if f.get("material")}
    have.discard("")
    filament = None if not need or not have else need <= have
    return {"printer_id": pid, "filament": filament}
