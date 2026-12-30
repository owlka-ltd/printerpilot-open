"""NO TEST MAY WRITE THE USER'S LIVE PRINT DATA. Enforced, not remembered.

Why this exists: `~/.local/share/printerpilot/` holds the live hub's ledger, recorder db, recordings and the cached
Bambu fault table. Twice a probe/test replaced `bambu_hms_039.json` (2,257 fault descriptions) with a one-row stub, and
the user's phone showed a raw fault code instead of "AMS lite slot 3 filament may be tangled". Written instructions did
not stop the second time.

Mechanism: a process-wide audit hook (`sys.addaudithook`), installed when conftest is imported. Audit hooks run BEFORE
the operation, so a write is refused before it lands; they cannot be removed once installed, and no test has to ask
for them. They see open(), os.rename/replace/remove/mkdir/..., shutil copy/move/rmtree and sqlite3.connect, i.e. every
Python-level route in this process. The live path comes from the password database, not $HOME or
PRINTERPILOT_DATA_DIR, so a test that clears or redirects either still cannot reach it.

A refusal is also RECORDED, and an autouse fixture fails the test at teardown, because code under test that swallows
the exception (`except Exception`) must not turn the refusal into a pass.

WHAT THIS DOES NOT SOLVE (read this before you tell anyone the problem is closed). The root conftest already pointed
PRINTERPILOT_DATA_DIR at a tmp_path for every test, so neither of the two clobbers came from an ordinary pytest run:
they came from ad-hoc probe scripts an agent wrote on the spot, outside pytest. This guard covers pytest only. Any
script run by hand, and any child process, can still write the live directory; the only defence there is the discipline
of copying to a temp directory first. The guard's scope is not the problem's scope.

Reads are allowed (a test may read a real file as a fixture) with ONE exception: `sqlite3.connect` is refused outright,
read or write. The audit event fires at connect time and says nothing about intent, and a SQLite open can write
(journal, WAL, schema) even when the caller only meant to read, so there is no honest way to allow "read-only" there.
Copy the database into tmp_path and open the copy. Not covered, and said plainly: a child process
(subprocess) is not in this interpreter, so its writes are invisible here; and the guard is for the dirs below only.
There is deliberately no escape hatch: copy what you need into tmp_path.
"""
import os
import sys

if sys.platform == "win32":
    # No password database on Windows (``pwd`` does not exist there). The profile folder comes from the account's own
    # record of it, USERPROFILE, which a test is no more likely to redirect than HOME; the live hub keeps its files
    # under %LOCALAPPDATA%\\PrinterPilot (printerpilot_hub.hostos).
    _HOME = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    _LOCAL = os.environ.get("LOCALAPPDATA") or os.path.join(_HOME, "AppData", "Local")
    LIVE_DIRS = tuple(os.path.realpath(os.path.join(_LOCAL, "PrinterPilot", d)) for d in ("data", "config"))
else:
    import pwd
    _HOME = pwd.getpwuid(os.getuid()).pw_dir
    LIVE_DIRS = tuple(os.path.realpath(os.path.join(_HOME, p)) for p in (
        ".local/share/printerpilot", ".config/printerpilot"))

# THE SHARED CLAUDE ACCOUNT CAPS FILE (``claude_tab.signin.caps_path``): the live hub, another app and the safety check all skip
# an account it names for an hour, so a test that wrote it would take one of the user's accounts out of service. conftest points
# CLAUDE_TAB_CAPS_PATH at a tmp_path; this refuses the real one if anything still reaches it.
LIVE_DIRS = LIVE_DIRS + tuple(os.path.realpath(os.path.join(_HOME, ".claude", n)) for n in (
    "claude_tab_account_caps.json", "claude_tab_account_caps.json.lock"))

# THE CUSTOMER'S PRINTERPILOT FOLDER (``paths.printerpilot_folder``): his own models and G-code. conftest points
# PRINTERPILOT_FOLDER_DIR at a tmp_path; a test dropped that redirect and a fake download landed in it.
_DOCUMENTS = os.path.join(_HOME, "Documents")
LIVE_DIRS = LIVE_DIRS + (os.path.realpath(os.path.join(_DOCUMENTS, "PrinterPilot")),)

violations: list[str] = []

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
# audit event -> indexes of the arguments that are paths being changed
_PATH_EVENTS = {
    "os.rename": (0, 1), "os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.truncate": (0,),
    "os.chmod": (0,), "os.chown": (0,), "os.utime": (0,), "os.symlink": (1,), "os.link": (1,),
    "shutil.copyfile": (1,), "shutil.copymode": (1,), "shutil.copystat": (1,), "shutil.copytree": (1,),
    "shutil.move": (1,), "shutil.rmtree": (0,), "shutil.chown": (0,),
}


class LiveDataWriteError(AssertionError):
    pass


def _inside_live(p) -> bool:
    if not isinstance(p, (str, bytes, os.PathLike)):
        return False
    try:
        r = os.path.realpath(os.fsdecode(p))
    except (TypeError, ValueError):
        return False
    return any(r == d or r.startswith(d + os.sep) for d in LIVE_DIRS)


def _refuse(path, how):
    msg = (f"This test tried to write the user's live print data at {os.fsdecode(path)} ({how}); "
           f"set PRINTERPILOT_DATA_DIR to a tmp_path (PRINTERPILOT_FOLDER_DIR for the PrinterPilot folder)")
    violations.append(msg)
    raise LiveDataWriteError(msg)


def _hook(event, args):
    if event == "open":
        path, mode, flags = args[0], args[1], args[2]
        if _inside_live(path):
            writing = (isinstance(flags, int) and flags & _WRITE_FLAGS) or (
                isinstance(mode, str) and any(c in mode for c in "wax+"))
            if writing:
                _refuse(path, "open for write")
    elif event == "sqlite3.connect":
        if _inside_live(args[0]):
            _refuse(args[0], "sqlite connect")
    elif event in _PATH_EVENTS:
        for i in _PATH_EVENTS[event]:
            if i < len(args) and _inside_live(args[i]):
                _refuse(args[i], event)


_installed = False


def install():
    global _installed
    if not _installed:
        sys.addaudithook(_hook)
        _installed = True
