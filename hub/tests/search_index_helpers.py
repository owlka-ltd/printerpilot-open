"""A small real index for AI-search tests: real SQLite, real FTS5, items shaped like Printables' own."""
from __future__ import annotations

from pathlib import Path

from printerpilot_hub.search_index import IndexItem, LocalIndex, Profile

NOW = "2026-10-13T10:00:00+00:00"


def item(pid: str, title: str, *, summary: str = "", category: str = "Toys & Games / Other Toys & Games",
         designer: str = "someone", likes: int = 10, downloads: int = 100, rating: float = 4.5, source: str = "printables",
         listed_hours: float | None = None, listed_for: str = "", description: str = "",
         profiles: tuple = ()) -> IndexItem:
    if listed_hours is not None and not profiles:
        profiles = (Profile(pid=f"{pid}-p", title="Default", seconds=int(listed_hours * 3600), printer=listed_for),)
    return IndexItem(source, pid, title, summary, category, f"https://www.printables.com/model/{pid}-x",
                     f"https://media.printables.com/picture_86ea6c.jpg", likes, downloads, rating, "2026-01-01T00:00:00+00:00", designer, NOW,
                     description=description, profiles=profiles, detail_at=NOW)


ITEMS = [
    item("1", "Flexi Dragon", summary="Print in place articulated dragon", designer="alice", downloads=16000),
    item("2", "Flexi Dragon Mini", summary="Smaller print in place dragon", designer="alice", downloads=900),
    item("3", "Dragon Egg Box", summary="A box shaped like a dragon egg", category="Home / Boxes", designer="bob"),
    item("4", "Low Poly Dragon Bust", summary="Static low poly dragon head for the shelf", category="Art / Sculptures", designer="cara"),
    item("5", "Dragon Phone Stand", summary="Dragon wrapped around your phone", category="Home / Desk", designer="dan"),
    item("6", "Gear Fidget", summary="Spinning gears", category="Toys & Games / Fidget"),
    item("7", "Vase Spiral", summary="Vase mode vase", category="Home / Vases"),
]


def make_index(tmp: Path, items=ITEMS, detail: bool = True) -> LocalIndex:
    idx = LocalIndex(tmp / "search-index.sqlite")
    idx.upsert(list(items))
    for i in items:                       # upsert writes the LIST fields only; detail goes through its own door
        if detail and i.detail_at:
            idx.set_detail(i.key, description=i.description, profiles=list(i.profiles), extra={}, at=NOW)
    return idx


def make_webp(pad: int = 0) -> bytes:
    """A COMPLETE (header-consistent) WebP container; not a decodable picture, which these tests do not need."""
    payload = b"WEBPVP8 " + b"\x00" * (16 + pad)
    return b"RIFF" + len(payload).to_bytes(4, "little") + payload
