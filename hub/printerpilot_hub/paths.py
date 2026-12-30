"""Filesystem locations and the kill switch. Every location can be redirected by env var (tests)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from . import hostos


def _env_path(var: str, default: Callable[[], Path]) -> Path:
    """The override if it is set, else the OS's default. The default is only worked out when needed, so a test that
    redirects a folder never asks Windows (or anyone) where the real one is."""
    return Path(os.environ.get(var) or default()).expanduser()


def default_data_dir(environ=None) -> Path:
    """The platform's own data folder, with no override applied (``hostos.default_data_dir``: ~/.local/share on a Mac,
    %LOCALAPPDATA%/PrinterPilot/data on Windows). The relay-identity guard (`relay_identity.is_owner_hub`) compares
    against this function, so it follows the platform default."""
    return hostos.default_data_dir(environ)


def data_dir(environ=None) -> Path:
    env = os.environ if environ is None else environ
    return Path(env.get("PRINTERPILOT_DATA_DIR") or default_data_dir(environ)).expanduser()


def config_dir() -> Path:
    return _env_path("PRINTERPILOT_CONFIG_DIR", hostos.default_config_dir)


def claude_dir() -> Path:
    return _env_path("PRINTERPILOT_CLAUDE_DIR", lambda: Path("~/.claude"))


def printerpilot_folder() -> Path:
    """The customer's PrinterPilot folder: where everything they open, download or build lives until they delete it.

    ``~/Documents/PrinterPilot`` (on Windows ``<Documents>\\PrinterPilot``, Documents being wherever Windows
    keeps it, OneDrive included), because a Mac customer looks for their own work in Documents: Finder's sidebar
    shows it, apps such as Fusion and Final Cut keep their projects there, and the customer can drag the folder
    anywhere. Not ``~/PrinterPilot``: a bare folder in the home directory is easy to lose among system folders.
    Not the hub's data directory: that is a hidden folder (``~/.local/share``), which is exactly the problem this
    folder solves, because a customer cannot find, back up or edit what lives there.

    ``PRINTERPILOT_FOLDER_DIR`` redirects it (tests, and anyone who keeps their work elsewhere)."""
    return _env_path("PRINTERPILOT_FOLDER_DIR", hostos.default_folder_dir)


def folder_state_path() -> Path:
    return data_dir() / "folder_state.json"          # remembered choices and recent files; NOT in the customer's folder


def trash_dir() -> Path:
    """The Mac's own Trash, which is where a file the customer deletes goes.

    DELETING IS A MOVE, NEVER AN UNLINK. A swipe on a row is one gesture and a mis-swipe is the ordinary
    accident; ``os.unlink`` on the customer's only copy of a model has no undo, and the folder holds files they
    copied in from Finder and may have nowhere else. The Trash is the undo every Mac customer already knows
    about, so a delete this hub performs is as reversible as the same delete in Finder.

    ``PRINTERPILOT_TRASH_DIR`` redirects it (tests). If it cannot be used at all, ``folder.delete`` falls back to
    ``deleted_holding_dir()`` below rather than deleting for good.
    """
    return _env_path("PRINTERPILOT_TRASH_DIR", lambda: Path("~/.Trash"))


def deleted_holding_dir() -> Path:
    """Where a deleted file goes when the Trash could not be used (a Trash on another volume, or one the hub may
    not write). Still a move, so the file still exists and the answer says where it is."""
    return data_dir() / "deleted"


def audit_log_path() -> Path:
    return data_dir() / "audit.jsonl"


def recordings_dir() -> Path:
    return data_dir() / "recordings"


def recorder_db_path() -> Path:
    return data_dir() / "recorder.sqlite"


def ledger_db_path() -> Path:
    return data_dir() / "ledger.sqlite"


def eta_history_db_path() -> Path:
    return data_dir() / "eta_history.sqlite"


def tune_history_db_path() -> Path:
    """The inputs the tuning advisor reasons over -- layer, speed factor, nozzle sag (tune_history.py).
    Separate from eta_history.sqlite, whose rows are PREDICTIONS rather than inputs."""
    return data_dir() / "tune_history.sqlite"


def howwasit_db_path() -> Path:
    """"How was this print?" asks, answers and photo references (howwasit.py)."""
    return data_dir() / "howwasit.sqlite"


def crashes_db_path() -> Path:
    """Crash, hang and abnormal-exit reports the phone sent (crashes.py).

    Beside the print records on the customer's own Mac, and nowhere else: no crash data leaves this machine.
    Its own file rather than a table in the ledger, because the ledger is a record of PRINTS and these rows
    are about the app -- a crash with no print in sight is the normal case."""
    return data_dir() / "crashes.sqlite"


def print_photos_dir() -> Path:
    """Photos the customer sent of a print. They stay on this Mac; only a diagnosis sends one to their chosen AI."""
    return data_dir() / "print_photos"


def printers_config_path() -> Path:
    return config_dir() / "printers.json"


def claude_signin_path() -> Path:
    """Which Claude sign-in the customer chose. Kept beside llm.json so it survives a restart."""
    return config_dir() / "claude_signin.json"


def llm_config_path() -> Path:
    return config_dir() / "llm.json"


def tokens_path() -> Path:
    return config_dir() / "tokens.json"


def owner_path() -> Path:
    return config_dir() / "owner.json"               # which account owns this hub (the pairing record)


def lan_policy_path() -> Path:
    return config_dir() / "lan_policy.json"          # what older apps may still do on the home network (lan_signin.py)


def lan_use_path() -> Path:
    return config_dir() / "lan_use.json"             # which phones still use the older ways (lan_signin.py)


def lan_certificate_path() -> Path:
    return config_dir() / "lan_certificate.pem"      # the home-network TLS key and certificate (lan_tls.py)


def printer_certs_path() -> Path:
    return data_dir() / "printer_certs.json"         # the certificate each Bambu printer first showed (printer_certs.py)


def relay_identity_path() -> Path:
    return config_dir() / "relay_identity.json"      # the hub's private keys: 0600


def relay_peers_path() -> Path:
    return config_dir() / "relay_peers.json"         # paired phones (public keys only)


def relay_pairing_path() -> Path:
    return config_dir() / "relay_pairing.json"       # outstanding one-time pairing secrets (hashes only)


KILL_SWITCH_FILES = ("kill_switch_printerpilot", "kill_switch")


def kill_switch_active() -> bool:
    """True if either kill switch file exists. Drivers keep read-only status; everything else stops."""
    base = claude_dir()
    return any((base / name).exists() for name in KILL_SWITCH_FILES)


def vendor_source_dir() -> Path:
    """Where files of a printer maker's open-source firmware are cached, once the customer has allowed a download."""
    return data_dir() / "vendor_source"
