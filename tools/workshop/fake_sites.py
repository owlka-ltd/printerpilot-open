"""Made-up model sites for AI search: a small invented catalogue served in place of Printables and MakerWorld.

The hub's AI search asks `ctx.live_sites_factory(courtesy)` for its site searchers (a seam the hub's own tests use). The
workshop sets it to these, so a search finds models and never reaches a real site. Pictures and model pages point at the
workshop's loopback picture server (`SITES_PORT`), never the internet.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from printerpilot_hub.search_index.base import IndexItem

from . import art
from .world import BASE

SITES_PORT = BASE + 40
CATALOGUE = [
    ("printables", "9001", "Articulated Dragon, print in place", "dragon", ["#2E7D32", "#C62828"], "Toys", 4210, 61000),
    ("printables", "9002", "Dragon Egg with hinged lid", "egg", ["#6A1B9A", "#FDD835"], "Toys", 1880, 20500),
    ("printables", "9003", "Spring Newt, flexi print in place", "newt", ["#7CB342"], "Toys", 3020, 40100),
    ("printables", "9004", "Corkscrew Tree, spiral ornament", "tree", ["#2E7D32", "#FDD835"], "Seasonal", 990, 8800),
    ("makerworld", "7001", "Flexi Dragon (multi-colour)", "dragon", ["#1565C0", "#FDD835"], "Toys", 8800, 120000),
    ("makerworld", "7002", "Gecko and Newt set", "newt", ["#FB8C00", "#000000"], "Toys", 1500, 14000),
    ("makerworld", "7003", "Slinky Christmas slipper", "slipper", ["#C62828"], "Seasonal", 640, 5100),
    ("makerworld", "7004", "Calibration cube, 20 mm", "cube", ["#9E9E9E"], "Tools", 300, 90000),
]


def picture(art_kind: str, colours: list[str]) -> bytes:
    return art.thumbnail(art_kind, colours, 300, "PNG")


def items_for(source: str, query: str) -> list[IndexItem]:
    words = {w for w in query.lower().split() if len(w) > 2}
    now = datetime.now(timezone.utc).isoformat()
    out = []
    for src, sid, title, kind, colours, cat, likes, dls in CATALOGUE:
        if src != source:
            continue
        if words and not (words & set(title.lower().replace(",", " ").split())):
            continue
        base = f"http://127.0.0.1:{SITES_PORT}"
        out.append(IndexItem(source=src, source_id=sid, title=title,
                             summary=f"A made-up {kind} for the workshop. Prints without supports at 0.2 mm.",
                             category=cat, url=f"{base}/model/{src}/{sid}", thumb_url=f"{base}/img/{src}/{sid}.png",
                             likes=likes, downloads=dls, rating=4.7, published="2026-09-01", designer="madeup_maker",
                             fetched_at=now))
    return out


class FakeLiveSite:
    def __init__(self, name: str):
        self.name = name
        self.closed = False

    async def search(self, query: str, limit: int = 40) -> list[IndexItem]:
        log = os.environ.get("PP_WORKSHOP_SITES_LOG")
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{self.name}\t{query}\n")
        return items_for(self.name, query)[:limit]

    async def close(self) -> None:
        self.closed = True


def factory(courtesy) -> dict[str, FakeLiveSite]:
    return {"printables": FakeLiveSite("printables"), "makerworld": FakeLiveSite("makerworld")}


def catalogue_picture(source: str, sid: str) -> bytes | None:
    for src, s, _title, kind, colours, *_ in CATALOGUE:
        if src == source and s == sid:
            return picture(kind, colours)
    return None
