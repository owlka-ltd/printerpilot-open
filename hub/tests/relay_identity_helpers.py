"""Building the pre-Keychain state a real customer's Mac presents at the first start after the upgrade."""
from __future__ import annotations

import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from printerpilot_hub import paths
from printerpilot_hub.relay_identity import _document


def legacy_file(doc: dict | None = None) -> tuple[Path, dict]:
    """A hub installed before the keys moved: both seeds in a 0600 JSON file, Keychain empty.

    The document is built by the module's own `_document`, so a change to the stored shape cannot leave
    this helper describing a file format the hub no longer writes.
    """
    doc = doc if doc is not None else _document(Ed25519PrivateKey.generate(), X25519PrivateKey.generate())
    p = paths.relay_identity_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(doc))
    return p, doc
