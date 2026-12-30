"""Append-only audit log of every command attempt: ~/.local/share/printerpilot/audit.jsonl."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from . import paths
from .models import now_iso

_lock = threading.Lock()


class AuditLog:
    def __init__(self, path: Path | None = None):
        self._path = path

    @property
    def path(self) -> Path:
        return self._path or paths.audit_log_path()

    def write(self, **fields: Any) -> dict[str, Any]:
        """Append one JSON line. Confirm tokens are never written (only whether one was used)."""
        fields.pop("confirm_token", None)
        entry = {"ts": now_iso(), **fields}
        line = json.dumps(entry, sort_keys=True, default=str)
        p = self.path
        with _lock:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return entry

    def read(self) -> list[dict[str, Any]]:
        p = self.path
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]

    def recent(self, printer_id: str, max_bytes: int = 262_144) -> list[dict[str, Any]]:
        """This printer's newest audit entries, from the END of the file only (it grows for ever and this is read on every
        status poll of a paused printer). Lines that do not parse are skipped, a torn first line included."""
        p = self.path
        try:
            with open(p, "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - max_bytes))
                raw = fh.read().decode("utf-8", "replace")
        except OSError:
            return []
        out = []
        for line in raw.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("printer") == printer_id:
                out.append(row)
        return out
