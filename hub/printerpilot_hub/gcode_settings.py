"""The slicer settings a print was sliced with, read from the sliced file's OWN embedded configuration block.

WHY HERE AND NOT AT SLICE TIME. The Print Ledger has accepted `settings=` at `start_attempt` since it was written, and
for months nothing passed it: 0 of 216 attempts had settings, `settings_blobs` was empty, and the AI tuning tool
(`ask/tuning.py`) refused every filament for want of evidence. The recorder is a printer WATCHER; it never sees the
slicer. But Orca writes the whole resolved config into the file it produces, so the file says what it was sliced with
whether the hub sliced it, the customer sliced it an hour ago, or they put it on the printer themselves. (A hub-side
slice-time map would only ever cover the first of those.)

WHERE IT LIVES, measured on four real files (48 MB to 455 MB): the LAST ~22 to 29 KB of the file, between
`; CONFIG_BLOCK_START` and `; CONFIG_BLOCK_END` (each line `; key = value`), with the END marker the final line. So the
whole job is to read the end of the file and nothing else: never the file. `TAIL_BYTES` is a window several times
the largest block seen, and a block longer than the window is reported as such, not guessed at.

EVERY OUTCOME HAS A NAME, because a column that stays empty for six different reasons teaches nobody anything (the
`firmware_version` column sat unwritten for months and nothing said so). The ledger records one of `SETTINGS_STATES`
in `attempts.settings_status`, exactly as `bed_mesh_status` does for the mesh:

  captured      the block was read and parsed; `settings` holds it
  no_block      the end of the file has no config block (not from Orca / PrusaSlicer, or stripped): say so, never infer
  failed        a block was there and could not be read (cut short, longer than the window, no keys), or the read broke
  unsupported   this printer cannot serve any part of its running file
  ambiguous     (Bambu) the file could not be tied to this print; tail_only: (Bambu) the block is at the end of a
                file the printer cannot seek in. See `drivers/bambu_config.py`.
  unreachable   the printer could not be asked within the time allowed at print start
  (NULL)        the attempt predates this feature: reads back as `not_recorded`

VALUES ARE KEPT AS THE SLICER WROTE THEM, as strings ("0.2", "20%", "0,0,0,0"). `ask/tuning._raw` / `_scalar` already
parse that form, and re-typing here would be a second parser that could drift from the first.

THREAT MODEL. This is for accidents: a file that is truncated, from another slicer, or on a printer that did not
answer. It does not defend against a file crafted to carry false settings; the customer's own file saying so is,
for tuning, still what the customer printed.
"""
from __future__ import annotations

from pathlib import Path

TAIL_BYTES = 192 * 1024            # measured blocks: 22-29 KB. Generous; one small HTTP range request.
MAX_KEYS = 5000                    # a real Orca block has ~600; a runaway "block" is not a config
_ORCA = ("; CONFIG_BLOCK_START", "; CONFIG_BLOCK_END")
_PRUSA = ("; prusaslicer_config = begin", "; prusaslicer_config = end")


class SettingsError(Exception):
    """`status` is one of SETTINGS_STATES (never "captured"); `detail` is plain text for the log."""

    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def parse_config_block(tail: str) -> dict[str, str]:
    """The settings from the LAST config block in `tail` (the end of a sliced file), or `SettingsError`.

    Only the last block is read: a file can contain an earlier copy in a thumbnail comment or a merged-in
    snippet, and the one the slicer wrote last is the one that governs.
    """
    for begin, end in (_ORCA, _PRUSA):
        s = tail.rfind(begin)
        e = tail.rfind(end)
        if s < 0 and e < 0:
            continue
        if s < 0:
            raise SettingsError("failed", f"found the end of a config block but not its start in the last "
                                          f"{len(tail)} characters of the file (block longer than the window)")
        if e < s:
            raise SettingsError("failed", "a config block starts but never ends (the file is cut short)")
        out: dict[str, str] = {}
        for line in tail[s:e].splitlines()[1:]:
            if not line.startswith("; "):
                continue
            key, sep, val = line[2:].partition(" = ")
            key = key.strip()
            if sep and key and " " not in key:
                out[key] = val.strip()
        if not out:
            raise SettingsError("failed", "the config block holds no `key = value` lines")
        if len(out) > MAX_KEYS:
            raise SettingsError("failed", f"the config block has {len(out)} keys, which is not a slicer config")
        return out
    raise SettingsError("no_block", "no embedded slicer configuration at the end of the file")


def read_settings_from_file(path: str | Path, tail_bytes: int = TAIL_BYTES) -> dict[str, str]:
    """Same answer for a file on THIS computer. Seeks to the end; the cost does not depend on the file's size."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            raw = f.read()
    except OSError as e:
        raise SettingsError("failed", f"cannot read {path}: {type(e).__name__}") from e
    return parse_config_block(raw.decode("utf-8", "replace"))


#: The slicer's banner on the first lines of the file: ``; generated by OrcaSlicer 2.4.2 on 2026-01-02 at 00:04:08``.
_BANNER_HEAD = 4096


def slicer_name(path: str | Path) -> str | None:
    """"OrcaSlicer 2.4.2": who sliced the file, from its own first lines; None when it does not say. Never raises. What
    the app's "Sliced with" chip names (the chip said "Sliced with" and nothing else)."""
    import re
    try:
        with open(path, "rb") as f:
            head = f.read(_BANNER_HEAD).decode("utf-8", "replace")
    except OSError:
        return None
    m = re.search(r"^;\s*(?:generated by|produced by)\s+(.+?)(?:\s+on\s+\d{4}-\d{2}-\d{2}.*)?\s*$", head, re.M | re.I)
    if not m:
        return None
    name = m.group(1).strip()[:60]
    return name or None
