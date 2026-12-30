"""The search index behind AI search: what an item is, and the ONE interface the rest of the hub talks to.

WHY AN INTERFACE. and. Whether the index lives in a file on the customer's Mac (`LocalIndex`, today) or in a service the reference
app hosts is not decided. `SearchIndex` is the seam: the route, the curation and the phone call only these methods, so the answer
changes WHERE the index runs and not how it is used.

THE UNIT IS THE PRINT PROFILE, NOT THE MODEL. A design has several `Profile`s; each carries its OWN print time, filament weight, colour
count, target printer and nozzle, because "with AMS" and "without AMS" are different prints with different times. The printer a time
was MEASURED ON is kept, since it is the input to adapting that time to the customer's own machine. MakerWorld lists profiles in a
structured way for almost every design (28 of 28 sampled). Printables has them only for designs that upload a sliced file (about 6 to
13% by its own search filter) and names the printer only inside the file's name.

WHAT IS STORED. Everything the site returns for finding and judging a model: title, summary and description, tags and
categories, figures, profiles, one small thumbnail of our own. Anything the site returns that no field holds goes in `extra`.
NEVER the model files themselves.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Profile:
    pid: str
    title: str
    seconds: int | None = None          # print time as the DESIGNER's slice reported it; None = not listed
    grams: float | None = None          # total filament
    printer: str = ""                   # the printer that time was measured on; "" = the listing does not say
    nozzle_mm: float | None = None
    needs_ams: bool | None = None
    colours: int | None = None
    plates: int | None = None
    filament_grams: tuple = ()          # per colour, in the order the site lists them
    layer_mm: float | None = None

    @property
    def hours(self) -> float | None:
        return self.seconds / 3600 if self.seconds else None

    def note(self) -> str:
        """One honest sentence about this profile. Never a blank where a time is missing."""
        if self.hours is None:
            head = "No print time listed for this profile."
        else:
            head = f"Listed as {self.hours:.1f} h" + (f" for {self.printer}" if self.printer else ", printer not stated")
        bits = []
        if self.grams:
            bits.append(f"{self.grams:.0f} g")
        if self.colours:
            bits.append(f"{self.colours} colour{'s' if self.colours != 1 else ''}")
        if self.needs_ams:
            bits.append("needs AMS")
        if self.plates and self.plates > 1:
            bits.append(f"{self.plates} plates")
        return head + (f" ({', '.join(bits)})" if bits else "")


@dataclass(frozen=True)
class IndexItem:
    source: str                    # "makerworld" | "printables"
    source_id: str                 # the site's own id
    title: str
    summary: str
    category: str
    url: str
    thumb_url: str
    likes: int
    downloads: int
    rating: float
    published: str                 # ISO date, as the site gave it
    designer: str                  # the site's handle for who made it
    fetched_at: str                # ISO time this row was last read
    # ---- filled by the DETAIL pass (one request per model); empty until then -------------------------------------
    description: str = ""          # the designer's text, as plain text
    detail_at: str = ""            # when the detail pass read it ("" = not yet)
    profiles: tuple = ()           # tuple[Profile, ...], the default profile first where the site says which it is
    # FOUR STATES. ""         = not fetched yet.
    #              a path     = our stored thumbnail, relative to the image directory.
    #              "none"     = the site has no such image (a 404); never retried.
    #              "rejected" = an image came back that we could not keep (oversize, truncated, a GIF); retried only on request.
    # A bot-check reply is none of these: it stops the run and records nothing. Do NOT read "none" as "tried and failed".
    image_file: str = ""
    extra: str = "{}"              # JSON: anything the site returned that no field holds, so a new field is kept

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id}"

    def profile(self, pid: str) -> Profile | None:
        return next((p for p in self.profiles if p.pid == pid), None)

    @property
    def timed(self) -> list[Profile]:
        return [p for p in self.profiles if p.hours is not None]

    @property
    def listed_hours(self) -> float | None:
        return self.timed[0].hours if self.timed else None

    @property
    def listed_for(self) -> str:
        return self.timed[0].printer if self.timed else ""

    @property
    def time_note(self) -> str:
        """What the customer is told about print time, so an ABSENT time never reads as a fast one."""
        if not self.detail_at:
            # Not read yet is NOT the same claim as "the designer listed none"; the first would be a guess dressed as a finding.
            return "Print time not read yet. It is known once sliced for your printer."
        if not self.timed:
            return "No print time listed. It is known once sliced for your printer."
        first = self.timed[0]
        more = ""
        if len(self.timed) > 1:
            lo, hi = min(p.hours for p in self.timed), max(p.hours for p in self.timed)
            more = f" {len(self.timed)} profiles are listed, {lo:.1f} to {hi:.1f} h."
        return f"{first.note()}.{more} Your printer may differ; the real time comes from slicing."


@dataclass(frozen=True)
class IndexStatus:
    items: int
    updated_at: str | None         # newest fetched_at, or None for an empty index
    sources: tuple[str, ...]
    stale: bool = False            # a file exists but was written by another schema version: unusable until rebuilt


class SearchIndex(Protocol):
    def query(self, terms: list[str], limit: int) -> list[IndexItem]:
        """A broad net of candidates for these keyword searches. Not a ranked answer. Never raises for an empty or missing index."""

    def around(self, pick: "IndexItem", limit: int) -> list["IndexItem"]:
        """A broad net around one item for "find others like this". The model, not this, judges closeness."""

    def get(self, key: str) -> IndexItem | None:
        """One item by its `source:id` key, or None."""

    def status(self) -> IndexStatus: ...

    def drop(self, *, source: str | None = None, designer: str | None = None) -> int:
        """Remove a whole site, or one designer's items, and remember it so a crawl does not bring them back."""
