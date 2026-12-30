"""Finding the Claude CLI, and starting it, on Windows (slice W6). On a Mac and Linux every function here returns what the
code it replaced did, so the Mac hub is unchanged.

WHERE THE CLI LIVES ON WINDOWS
  * ``%USERPROFILE%\\.local\\bin\\claude.exe``  the native installer (the same folder as the Mac's ``~/.local/bin``);
  * ``%APPDATA%\\npm\\claude.cmd``               ``npm install -g @anthropic-ai/claude-code`` (npm's own prefix, or
                                                 ``NPM_CONFIG_PREFIX`` when the customer moved it);
  * anywhere on PATH (``shutil.which`` honours PATHEXT).
The official installer comes first, as on the Mac: an older npm copy can be on PATH ahead of it and know fewer flags.

A ``.cmd`` SHIM CANNOT BE RUN BY ``create_subprocess_exec``, and ``cmd /c`` IS NEVER USED. ``cmd /c`` re-parses its command line:
a ``%``, ``^``, ``&``, ``|``, ``<``, ``>`` or a double quote in an argument is read as cmd syntax and a newline ends the command,
and every Claude call here carries a JSON prompt. Quoting for it cannot be made right, so there is no such path. Instead the shim
is READ: npm's shim is a few lines naming the real program (``claude.exe`` of the native package, or ``node`` plus ``cli.js``),
and that program is started directly with the arguments as a list. A shim that cannot be read is REFUSED in a sentence.

THREAT MODEL: accidents (a customer's odd install layout, a prompt with a percent sign in it), not a hostile PATH.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Callable, Mapping

COMMAND = "claude"

#: The oldest Claude Code known to read a hook as a program plus an argument list with ``onFailure: "block"`` (checked by
#: reading the 2.1.308, 2.1.309 and 2.1.310 builds; older ones were not looked at). The chat's gate on Windows is written
#: that way, because there is no shell syntax that both cmd and PowerShell read the same, so a build older than this
#: gets no full-power chat there rather than a gate it would not run.
MIN_EXEC_HOOK_VERSION = (2, 1, 308)


def is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform) == "win32"


class LauncherUnsafe(OSError):
    """A Claude launcher (a ``.cmd`` shim) that cannot be started directly. ``str()`` is the
    sentence to show. An ``OSError`` so every caller that already treats "could not start Claude" as that keeps doing so."""


# ---------------------------------------------------------------------------------------------------- where it is
def windows_candidates(env: Mapping[str, str] | None = None, home: Path | None = None,
                       is_file: Callable[[Path], bool] | None = None,
                       which: Callable[[str], str | None] | None = None) -> list[str]:
    """Every ``claude`` this Windows account has, in the order to try them. Pure: the environment, the file test and the PATH
    search are parameters, so a test can lay out any install on any machine."""
    env = os.environ if env is None else env
    is_file = is_file or (lambda p: p.is_file())
    which = which or shutil.which
    home = home if home is not None else Path(env.get("USERPROFILE") or Path.home())
    seen: list[str] = []

    def add(p: Path | str | None) -> None:
        if p and str(p) not in seen:
            seen.append(str(p))

    # `.exe` before `.cmd` in every folder: the real program, with no shim in front of it.
    native = home / ".local" / "bin"
    npm_dirs = [Path(d) for d in (env.get("NPM_CONFIG_PREFIX"), env.get("npm_config_prefix"),
                                  (str(Path(env["APPDATA"]) / "npm") if env.get("APPDATA") else None)) if d]
    for folder in [native, *npm_dirs]:
        for name in (COMMAND + ".exe", COMMAND + ".cmd"):
            if is_file(folder / name):
                add(folder / name)
    found = which(COMMAND)
    if found:
        add(found)
    return seen


# ---------------------------------------------------------------------------------------------------- shims
_SHIM_SUFFIXES = (".cmd", ".bat")
_DP0_TOKEN = re.compile(r'"%dp0%[\\/]*([^"]+)"', re.IGNORECASE)
_PROGRAMS = (".exe", ".js", ".mjs", ".cjs")


def is_shim(binary: str) -> bool:
    return binary.lower().endswith(_SHIM_SUFFIXES)


def resolve_shim(shim: str, which: Callable[[str], str | None] | None = None) -> list[str] | None:
    """What an npm ``.cmd`` shim really starts, as an argv prefix, or ``None`` when it cannot be worked out.

    npm writes one line of the form ``"%_prog%" "%dp0%\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*`` (node plus a
    script) or ``"%dp0%\\...\\claude.exe" %*`` (the native package). The LAST ``"%dp0%\\..."`` path that names an ``.exe`` or a
    script is the program."""
    which = which or shutil.which
    p = Path(shim)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    target: Path | None = None
    for m in _DP0_TOKEN.finditer(text):
        rel = [seg for seg in re.split(r"[\\/]+", m.group(1)) if seg]
        cand = p.parent.joinpath(*rel)
        if cand.suffix.lower() in _PROGRAMS and cand.is_file():
            target = cand
    if target is None:
        return None
    if target.suffix.lower() == ".exe":
        return [str(target)]
    node = p.parent / "node.exe"                       # npm's shim prefers a node.exe beside itself
    node_path = str(node) if node.is_file() else which("node")
    return [node_path, str(target)] if node_path else None


def launch_argv(binary: str, *args: str, platform: str | None = None,
                which: Callable[[str], str | None] | None = None) -> list[str]:
    """The argv that starts ``binary`` with ``args``. Not Windows, or a real program: ``[binary, *args]``, exactly the call the
    code made before. A ``.cmd`` shim: the program it names (see the module note). A shim that cannot be read raises
    ``LauncherUnsafe``; nothing is ever handed to ``cmd``."""
    if not is_windows(platform) or not is_shim(binary):
        return [binary, *args]
    prefix = resolve_shim(binary, which)
    if prefix is None:
        raise LauncherUnsafe("PrinterPilot could not work out how to start this copy of Claude Code. Reinstalling Claude Code "
                             "with its installer (not npm) fixes that.")
    return [*prefix, *args]


def version_of(text: str) -> tuple[int, int, int] | None:
    """``2.1.310 (Claude Code)`` -> (2, 1, 310)."""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def reads_exec_hooks(version_text: str) -> bool:
    v = version_of(version_text)
    return v is not None and v >= MIN_EXEC_HOOK_VERSION


# ---------------------------------------------------------------------------------------------------- hooks
def exec_hook(program: str, args: list[str], timeout: int) -> dict:
    """A Claude Code hook that starts ``program`` with ``args`` and NO SHELL, and blocks the step when it cannot run or ends
    with a failing status (``onFailure: "block"``). The only hook shape that means the same under cmd, PowerShell and Git
    Bash, because there is nothing for a shell to read. Needs Claude Code 2.1.308 or newer (``MIN_EXEC_HOOK_VERSION``)."""
    return {"type": "command", "command": str(program), "args": [str(a) for a in args], "onFailure": "block",
            "timeout": timeout}


# ---------------------------------------------------------------------------------------------------- the sign-in link
def browser_stand_in(env: Mapping[str, str] | None = None, is_file: Callable[[Path], bool] | None = None) -> str | None:
    """Windows' version of the Mac's ``BROWSER=/usr/bin/true``: a program that is always there and does no harm, so the CLI's
    own "open the browser" step opens nothing on the PC and the link goes to the customer's phone instead. ``whoami.exe`` is
    in System32 on every Windows; it rejects the link as an argument and exits non-zero, which the CLI ignores (the link is
    printed whatever the browser step does). ``None`` where it is not found: the PC's own browser may then open a tab, which
    is harmless, exactly as on the Mac when ``/usr/bin/true`` is missing."""
    env = os.environ if env is None else env
    is_file = is_file or (lambda p: p.is_file())
    root = env.get("SystemRoot") or env.get("SYSTEMROOT") or env.get("windir")
    if not root:
        return None
    p = Path(root) / "System32" / "whoami.exe"
    return str(p) if is_file(p) else None


def tool_dirs(candidates: list[str]) -> str:
    """The folders of the Claude copies found, joined for ``OWLKA_EXTRA_BIN_DIRS`` (Owlka's reviewer looks there before PATH)."""
    out: list[str] = []
    for c in candidates:
        d = str(Path(c).parent)
        if d not in out:
            out.append(d)
    return os.pathsep.join(out)
