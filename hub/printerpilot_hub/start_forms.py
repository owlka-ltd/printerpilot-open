"""The command forms that START a print, in one place.

WHY THIS FILE EXISTS. `chat/printer_tools.forbidden_reason` is the hub's backstop behind the phone's `ChatProposalGuard`: it exists so
that no RAW start line reaches a printer from a conversation. That is a statement about the ROUTE, not a ban: a start requested from chat
is turned into a proposal (`chat/start_tool.py`) that the customer confirms on the app's own start screen. These forms are what is never
typed. It held none of the start forms, so for them the phone's guard was the only line. The phone's list was rebuilt from the drivers
after review refused the first cut; this is the hub's copy of the same families, kept in ONE module that both the check
(`chat/printer_tools.forbidden_reason`) and the tests read.

WHAT THE FAMILIES ARE, read off the drivers (not guessed):
  * `drivers/moonraker.py` `script_for("start")` builds `HTTP_PRINT_START FILE=...`; the console door
    (`send`, G-code branch) also lets `SDCARD_PRINT_FILE` through, and `tool_map.py` builds and matches
    `SDCARD_PRINT_FILE_WITH_PARAMETERS` (what the Snapmaker touchscreen sends, and the U1's real start).
    `POST /printer/print/start` is an HTTP call, not a line, and is reached only by the `start` ACTION.
  * `preflight.START_MACROS` names `PRINT_START` and `START_PRINT` (the SV08 Max's and other Klipper
    printers' start macros).
  * `drivers/bambu.py` `build_message("start")` publishes the MQTT command `project_file`. It has no
    G-code-line form, but a model could still type the word, so it is refused as a word.
  * The standard print-start M-codes: M23 select SD file, M24 start/resume SD print, M32 select and start.

WHAT THIS DOES NOT COVER, said plainly. It matches NAMES. A start form whose name contains none of the
fragments below, and that lives in a driver nobody wrote a test for, is not found by this file. The
accompanying tests re-derive the forms from the drivers' own output (`script_for`, `build_message`,
`tool_map`) and scan their source for identifiers in these families, so a new driver that REUSES a family
is caught; a driver that invents a new family name is not, and has to be added here by hand.

THREAT MODEL: accidents (a client or model proposing a start by mistake), not an adversary. A word is
refused if it BEGINS or CONTAINS a family, because firmware extends names (`..._WITH_PARAMETERS`).
Leaf module: imports nothing, so a driver or a test may read it without a cycle.
"""
from __future__ import annotations

# A word beginning with one of these (the suffix may extend the command).
START_PREFIXES: tuple[str, ...] = ("SDCARD_PRINT_FILE",)
# A word containing one of these anywhere.
START_FRAGMENTS: tuple[str, ...] = ("PRINT_START", "START_PRINT", "PROJECT_FILE")
# Whole words.
START_WORDS: frozenset[str] = frozenset({"M23", "M24", "M32"})


def words(text: object) -> list[str]:
    """Upper-cased words. Letters, digits and underscore make a word; everything else (any whitespace,
    `;`, quotes, `=`) ends one. Same rule as the phone's `ChatProposalGuard.words`."""
    out: list[str] = []
    cur: list[str] = []
    for ch in str(text or "").upper():
        if ch.isalpha() or ch.isdigit() or ch == "_":
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


def is_start_word(word: str) -> bool:
    w = word.upper()
    return (w in START_WORDS
            or any(w.startswith(p) for p in START_PREFIXES)
            or any(f in w for f in START_FRAGMENTS))


def start_word_in(text: object) -> str | None:
    """-> the first word in `text` that is a print-start form, or None. Scans EVERY word, not only the
    first, because `M117 ...; SDCARD_PRINT_FILE ...` on one line is still a start."""
    for w in words(text):
        if is_start_word(w):
            return w
    return None
