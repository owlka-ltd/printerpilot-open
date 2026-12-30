"""A Claude Code PreToolUse hook: no web fetch, shell command or MCP call may be aimed at a printer.

It denies Bash, WebFetch and MCP calls aimed at any printer host, IP or port in printers.json, with "use printer_command".

WHY. Physical actions go through ``printer_command`` -> ``Executor`` and nowhere else: that is where the allowlist,
the state check and the customer's confirmation live. Moonraker answers ``GET /printer/gcode/script?script=...``, so a
plain web fetch of a printer's address IS a printer command with none of those checks. A model that has read a forum
post saying "just curl your printer" would, by accident, do exactly that. This hook makes that a refusal with the way
round it in the sentence.

WHAT IT REFUSES
  * WebFetch to a printer's host or address, to anything on the local network (private, loopback, link-local, CGNAT,
    ``.local``), or to a printer port. Web fetch is for the internet; nothing the customer needs from it is on the LAN.
  * Bash and any MCP tool whose input mentions a printer's host or address, or a printer port (Moonraker 7125, Bambu
    MQTT 8883, Bambu FTPS 990) after a colon. The hub's own ``mcp__pp__*`` tools are exempt: they ARE the safe route.

THE OWNER'S CHAT: WHAT IT MAY NOT DO, NOT WHAT IT MAY (a list of what is allowed would never be
complete). The SV08 Max crash fix is a file inside the printer; the rules above refused every way in, so the chat passed
printer work to Owlka. Where the blocklist says ``logins`` (the owner's conversation only), anything aimed at a printer
passes (ssh, scp, curl, a web fetch, a script) except these, each with the way to do it:
  * G-code, a print control, or a Bambu command (its MQTT port): ``printer_command``, which checks state and asks him.
  * Putting a print file on a printer, or anything into its print folder whatever it is called: ``put_file_on_printer``.
    The 50 C bed floor and the preflight live there; a copy over a login would skip both.
  * Deleting a print file: ``printer_command``'s ``delete_file``, which asks him.
  * Stopping or restarting a printer's software, computer or firmware while it is printing, paused or cannot be read. The
    live state is read here, because nothing else recognises "systemctl restart klipper" over ssh as a printer command.
A printer reached by a name this file is not told (an alias in ~/.ssh/config) is not seen here, nor is what a script file does
when it is run. The hosts listed are the ones in the hub's own printer list.

FAIL CLOSED. If the list of printers cannot be read, WebFetch/Bash/MCP are refused, because "I could not check" must
not become "allowed" for the one thing this exists to stop. Every other tool passes untouched.

STANDALONE ON PURPOSE. Run as ``python3 printer_host_hook.py <blocklist.json>`` from a Claude subprocess whose cwd is a
temp directory, so it imports only the standard library: the hub's package may not be importable from there. The hub
writes the blocklist (``write_blocklist``) from what it already knows; this file never reads ``printers.json`` itself.

THREAT MODEL: accidents. A determined author could encode an address so no substring check sees it; that is not what
this defends against (the review bar section 1), and the executor's allowlist stays the real gate either way.
"""
from __future__ import annotations

import ipaddress
import json
import re
import shlex
import socket
import sys
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

PRINTER_PORTS = (7125, 8883, 990)
GUARDED_PREFIXES = ("WebFetch", "Bash", "mcp__")
EXEMPT_PREFIX = "mcp__pp__"
REDIRECT = ("Printers are only reached through PrinterPilot's printer_command tool, which checks the printer's state "
            "and asks the customer where needed. Use printer_command (or the other printer tools) instead.")

# ---- the owner's chat: what a command DOES to a printer ----------------------------------------------------------------
# A command is read as the shell reads it (words, `;`/`|`, what `ssh host '...'` runs over there), not searched as text: a
# review found a text search letting "ssh host reboot" through and refusing "grep -A 5 'shutdown' klippy.log".
_CONTROL = re.compile(r"gcode[/.]script|sdcard_print_file|printer[/.]print[/.](?:start|pause|resume|cancel)|emergency_stop|"
                      r"api/printer/command|firmware_restart|printer[/.]restart\b|job_queue[/.]start|klippy_uds|"
                      r"klippy\.sock|\b8883\b|mosquitto_pub", re.I)
_PIPE = re.compile(r"/tmp/printer$|klippy\.serial$|klippy_uds$|klippy\.sock$", re.I)       # Klipper's own way in
_HTTP_STOPS = re.compile(r"machine[/.](?:reboot|shutdown|services[/.](?:restart|stop)|device_power[/.](?:on|off|device\b)|"
                         r"update[/.](?!status))", re.I)
_PRINT_FILE = re.compile(r"\.(?:gcode|gco|3mf)$", re.I)
_PRINT_FOLDER = re.compile(r"(?:^|[/:])gcodes(?:/|$)", re.I)              # Klipper's own; what goes in it can be printed
# Moonraker's OctoPrint-style upload, which can also start the print. Listing it is a read.
_OCTOPRINT = re.compile(r"api/files/(?:local|sdcard)", re.I)
_SENDS_DATA = re.compile(r"(?:^|\s)(?:-[A-Za-z]*[FdT]|--form\S*|--data\S*|--json|--upload-file|--post-\S+)|\bPOST\b|\.post\(|"
                         r"files\s*=")
_HTTP_DELETE = re.compile(r"(?:(?<!\S)-[a-z]*X\s*|--request[ =]|--method[ =]|method\W{1,5})DELETE\b|\.delete\(|"
                          r"server\.files\.delete_", re.I)
_FTP = ("sftp", "lftp", "ftp")
_PUTS = re.compile(r"(?:^|\s)(?:m?put|reput|mirror\s+(?:-\S+\s+)*-R)\b", re.I)
_FTP_DELETE = re.compile(r"(?:^|\W)(?:DELE|RMD|m?rm|delete)\s", re.I)
# The programs that can carry a command to a printer. Named, so that everything else (git, sed, grep, an editor, a tool nobody
# thought of) is never stopped for a word in what it reads or writes.
_SENDERS = re.compile(r"^(?:curl|wget|https?|xh|nc|ncat|netcat|socat|websocat|wscat|mosquitto_pub|python[\d.]*|node|perl|ruby|"
                      r"php|.*\.(?:py|sh))$", re.I)
_WRAPPERS = frozenset("sudo env nohup exec time command nice ionice caffeinate timeout sshpass setsid xargs watch do then else if while "
                      "until ! {".split())
_WRAPPER_VALUES = {"sudo": "ugpCh", "timeout": "ks", "sshpass": "pfdP", "nice": "n", "ionice": "cnp", "env": "u",
                   "xargs": "nPILsdaE", "watch": "n"}
_SSH_VALUES = "bcDEeFIiJLlmOopQRSWwB"
_SHELLS = ("sh", "bash", "zsh", "dash")
_STOP_PROGRAMS = ("reboot", "poweroff", "halt", "shutdown", "kill", "pkill", "killall", "init", "telinit", "dfu-util",
                  "avrdude", "stm32flash", "bossac")
_STOP_VERBS = frozenset("start restart try-restart reload-or-restart stop kill reload disable mask reboot poweroff halt "
                        "isolate soft-reboot kexec".split())
_FLASHES = re.compile(r"flash[\w-]*\.(?:sh|py)$|flash_usb|klipper.*install[\w-]*\.sh$", re.I)
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
_NOT_PRINTING = ("standby", "complete", "cancelled", "error")
_KLIPPY_STOPPED = ("shutdown", "error", "startup")

COMMANDS, PRINT_FILE, DELETES, STOPS = "commands", "print_file", "deletes", "stops"


def _split(cmd: str) -> list[tuple[list[str], list[str]]]:
    """A shell line -> its simple commands, each as (words, files it writes to with `>`)."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()<>\n`")
        lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
        toks = list(lex)
    except ValueError:                       # an odd quote: read it without quotes rather than not at all
        toks = re.findall(r"[;&|()<>\n`]+|[^\s;&|()<>`'\"]+", cmd)
    out: list[tuple[list[str], list[str]]] = [([], [])]
    into = ""
    for t in toks:
        if t and all(c in ";&|()<>\n`" for c in t):
            if ">" in t and not t.endswith("&"):
                into = "write"
            elif "<" in t or t == ">&":
                into = "skip"
            else:
                out.append(([], []))
                into = ""
        elif into:
            if into == "write":
                out[-1][1].append(t)
            into = ""
        else:
            out[-1][0].append(t)
    return [c for c in out if c[0] or c[1]]


def _program(words: list[str]) -> list[str]:
    """The command itself: `FOO=1 sudo -u x timeout 60 reboot` -> ["reboot"]."""
    i, wrapper = 0, ""
    while i < len(words):
        w = words[i]
        base = w.rsplit("/", 1)[-1]
        if re.match(r"^\w+=", w):
            i += 1
        elif base in _WRAPPERS:
            wrapper, i = base, i + 1
        elif wrapper and w.startswith("-") and len(w) > 1:
            i += 2 if len(w) == 2 and w[1] in _WRAPPER_VALUES.get(wrapper, "") else 1
        elif wrapper == "timeout" and re.match(r"^\d+(\.\d+)?[smhd]?$", w):
            wrapper, i = "", i + 1
        else:
            return [base, *words[i + 1:]]
    return []


def _ssh_runs(args: list[str]) -> list[str]:
    """`ssh [options] host [options] what to run` -> what to run."""
    i, host = 0, False
    while i < len(args):
        a = args[i]
        if a.startswith("-") and len(a) > 1:
            i += 2 if len(a) == 2 and a[1] in _SSH_VALUES else 1
        elif not host:
            host, i = True, i + 1
        else:
            return args[i:]
    return []


def _effects(cmd: str, remote: bool = False, depth: int = 0) -> set[str]:
    """What a shell command does to a printer: any of COMMANDS, PRINT_FILE, DELETES, STOPS. Empty: reading, copying,
    editing."""
    if depth > 4:
        return set()
    found: set[str] = set()
    lines, kept, i = cmd.split("\n"), [], 0
    while i < len(lines):                    # here-documents: run by a shell, read by a script, or just data
        kept.append(lines[i])
        m = _HEREDOC.search(lines[i])
        i += 1
        if not m:
            continue
        body = []
        while i < len(lines) and lines[i].strip() != m.group(2):
            body.append(lines[i])
            i += 1
        i += 1
        for words, _ in _split(kept[-1][:m.start()] + kept[-1][m.end():]):
            prog, here = _program(words), remote
            reads_it = [prog]
            if prog and prog[0] == "ssh":            # what runs over there reads it; nothing named: the login shell does
                over_there = _split(" ".join(_ssh_runs(prog[1:]))) or [(["sh"], [])]
                reads_it, here = [_program(w) for w, _ in over_there], True
            for prog in reads_it:
                if prog and prog[0] in _SHELLS:
                    found |= _effects("\n".join(body), here, depth + 1)
                elif prog and prog[0] in _FTP:
                    found |= _ftp_effects(" ".join(prog) + "\n" + "\n".join(body))
                elif prog and _SENDERS.match(prog[0]):
                    found |= _text_effects("\n".join(body))
    in_prints = False                        # an earlier `cd` in the line went to the printer's print folder
    for words, writes in _split("\n".join(kept)):
        if any(_PIPE.search(w) for w in writes):
            found.add(COMMANDS)
        if remote and any(_a_print(w) or in_prints and not w.startswith(("/", "~")) for w in writes):
            found.add(PRINT_FILE)
        prog = _program(words)
        if not prog:
            continue
        name, args = prog[0], prog[1:]
        plain = [a for a in args if not a.startswith("-")]
        if remote and name == "cd":
            in_prints = bool(plain and _PRINT_FOLDER.search(plain[0]))
        elif remote:
            found |= _print_folder_effects(name, args, plain, in_prints, cmd)
        if name == "ssh":
            found |= _effects(" ".join(_ssh_runs(args)), True, depth + 1)
        elif name in (*_SHELLS, "su") and (c := next((i for i, a in enumerate(args) if re.match(r"^-[a-z]*c$", a)), None)) \
                is not None:                       # -c, -lc, -ic. Joined: ssh passes its words on without their quotes
            found |= _effects(" ".join(args[c + 1:]), remote, depth + 1)
        elif name in ("scp", "rsync"):
            if plain and re.match(r"^[^/]*:", plain[-1]) and (_a_print(plain[-1]) or any(map(_PRINT_FILE.search, plain[:-1]))):
                found.add(PRINT_FILE)
        elif name == "tee":
            if any(_PIPE.search(a) for a in args):
                found.add(COMMANDS)
            if remote and any(_a_print(a) for a in args):
                found.add(PRINT_FILE)
        elif (remote and name in _STOP_PROGRAMS
              or name == "systemctl" and _STOP_VERBS & set(args)
              or name == "service" and _STOP_VERBS & set(args[1:2])
              or name == "make" and any(a.endswith("flash") for a in args)
              or any(_FLASHES.search(w) for w in prog[:1 if name not in ("python", "python3", *_SHELLS) else 4])):
            found.add(STOPS)
        else:
            if _SENDERS.match(name):
                found |= _text_effects(" ".join(prog))
            sends = name == "curl" and any(a == "--upload-file" or re.match(r"-(?:T|[A-Za-z]+T$)", a) for a in args)
            if sends and any(_a_print(a) for a in args):
                found.add(PRINT_FILE)
            if name == "curl" and any(_FTP_DELETE.search(a) and _PRINT_FILE.search(a) for a in args):
                found.add(DELETES)
            if name in _FTP:
                found |= _ftp_effects(" ".join(prog))
    return found


def _a_print(path: str) -> bool:
    """A print file by its name, or anything in the printer's print folder whatever it is called."""
    return bool(_PRINT_FILE.search(path) or _PRINT_FOLDER.search(path))


def _print_folder_effects(name: str, args: list[str], plain: list[str], in_prints: bool, line: str) -> set[str]:
    """One command run ON the printer: does it delete prints, or bring files into the print folder?"""
    if name in ("rm", "unlink", "shred") or name == "find" and {"-delete", "rm", "unlink", "shred"} & set(args):
        # `... | xargs rm` names nothing itself: what it is given is in the rest of the line
        # and a copy in /tmp is not one of the user's prints
        if not plain:
            return {DELETES} if in_prints or re.search(r"gcode|\.3mf", line, re.I) else set()
        return {DELETES} if any(not a.startswith("/tmp/") and (_a_print(a) or in_prints and not a.startswith(("/", "~")))
                                for a in plain) else set()
    if name in ("cp", "mv", "rsync"):                                     # a rename inside the folder brings nothing in
        inside = [bool(_PRINT_FOLDER.search(a)) or in_prints and not a.startswith(("/", "~")) for a in plain]
        return {PRINT_FILE} if inside and inside[-1] and not all(inside) else set()
    unpacks = (name == "unzip" and not {"-l", "-t", "-v", "-Z"} & set(args)                # those four only list it
               or name == "tar" and any(re.match(r"^(?:-?[a-z]*x[a-z]*|--extract)$", a) for a in args[:2]))
    if name in ("curl", "wget") or unpacks:
        into = [b for a, b in zip(args, args[1:]) if a in ("-C", "-d", "-o", "-O", "-P", "--output", "--directory")]
        if any(_a_print(a) for a in into):
            return {PRINT_FILE}
        if in_prints and not into and (unpacks or any(_PRINT_FILE.search(a) for a in plain)):
            return {PRINT_FILE}
    return set()


def _ftp_effects(text: str) -> set[str]:
    """What an sftp / ftp session is told: `put` and `rm` of a print."""
    if not re.search(r"\.(?:gcode|gco|3mf)\b|\bgcodes\b", text, re.I):
        return set()
    return ({PRINT_FILE} if _PUTS.search(text) else set()) | ({DELETES} if _FTP_DELETE.search(text) else set())


def _text_effects(text: str) -> set[str]:
    """The same for something that is not a shell line: a web address, a script's text, an MCP call's input."""
    found = set()
    if _CONTROL.search(text):
        found.add(COMMANDS)
    if _HTTP_STOPS.search(text):
        found.add(STOPS)
    if re.search(r"server/files/upload", text, re.I) and not re.search(r"root\W{1,4}config", text, re.I):
        found.add(PRINT_FILE)
    if _HTTP_DELETE.search(text) and re.search(r"server[/.]files[/.][\s\S]*\bgcodes\b|api/files/", text, re.I):
        found.add(DELETES)
    elif _OCTOPRINT.search(text) and _SENDS_DATA.search(text):
        found.add(PRINT_FILE)
    return found


def _host_of(raw: str) -> str:
    h = raw.strip().lower()
    if "://" in h:
        h = urlsplit(h).hostname or ""
    elif h.startswith("[") and "]" in h:
        h = h[1:h.index("]")]
    elif h.count(":") == 1:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def build_blocklist(entries: list[dict[str, Any]], *, resolve: bool = True, logins: bool = False) -> dict[str, Any]:
    """Every printer's host and the addresses it resolves to. Resolution is best-effort: a printer that is off still
    has its configured host listed."""
    names: set[str] = set()
    addrs: set[str] = set()
    for e in entries:
        h = _host_of(str(e.get("host") or ""))
        if not h:
            continue
        try:
            addrs.add(str(ipaddress.ip_address(h)))
            continue
        except ValueError:
            names.add(h)
        if resolve:
            try:
                for info in socket.getaddrinfo(h, None):
                    addrs.add(str(info[4][0]).split("%", 1)[0])
            except OSError:
                pass
    return {"names": sorted(names), "addresses": sorted(addrs), "ports": list(PRINTER_PORTS),
            "logins": bool(logins)}


def set_logins(path: Any, on: bool) -> None:
    """Whether this tab may work inside a printer, kept true turn by turn: one process can outlive a change of who is
    asking. Anything unreadable is left as it is (``main`` then refuses)."""
    from pathlib import Path
    try:
        got = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(got, dict) and got.get("logins") is not on:
        Path(path).write_text(json.dumps({**got, "logins": on}), encoding="utf-8")


def write_blocklist(path: Any, entries: list[dict[str, Any]], *, logins: bool = False) -> None:
    from pathlib import Path
    Path(path).write_text(json.dumps(build_blocklist(entries, logins=logins)), encoding="utf-8")


def _is_local_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if ip in ipaddress.ip_network("100.64.0.0/10"):          # CGNAT (Tailscale) addresses are another of his machines
        return True
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified or ip.is_multicast


def _resolves_local(host: str) -> bool:
    if _is_local_ip(host):
        return True
    try:
        socket.setdefaulttimeout(3.0)
        return any(_is_local_ip(str(i[4][0]).split("%", 1)[0]) for i in socket.getaddrinfo(host, None))
    except OSError:
        return False                                          # unresolvable: the fetch fails on its own


def _mentions(text: str, blocked: dict[str, Any]) -> str | None:
    low = text.lower()
    for token in list(blocked.get("names") or []) + list(blocked.get("addresses") or []):
        t = str(token).lower()
        if t and re.search(r"(?<![\w.-])" + re.escape(t) + r"(?![\w-])", low):
            return t
    for port in blocked.get("ports") or PRINTER_PORTS:
        if re.search(r":" + str(int(port)) + r"(?!\d)", low):
            return f"port {port}"
    return None


def _get_json(url: str) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:                     # noqa: S310 - a printer from the list
            got = json.load(r).get("result")
        return got if isinstance(got, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def not_printing(host: str) -> bool | None:
    """True: nothing is printing. False: printing or paused. None: could not be read. Read-only, and the same reading of
    the state as the Mac's own printer rule (a Klipper that has shut down is not printing, whatever print_stats says)."""
    got = _get_json(f"http://{host}:7125/printer/objects/query?print_stats&webhooks")
    status = (got or {}).get("status")
    if isinstance(status, dict):
        if (status.get("webhooks") or {}).get("state") in _KLIPPY_STOPPED:
            return True
        state = (status.get("print_stats") or {}).get("state")
        if state in ("printing", "paused"):
            return False
        return True if state in _NOT_PRINTING else None
    info = _get_json(f"http://{host}:7125/server/info")
    return True if (info or {}).get("klippy_state") in _KLIPPY_STOPPED else None


def _named(text: str, blocked: dict[str, Any]) -> list[str]:
    """Every printer named in the text (``_mentions`` stops at the first)."""
    return [t for key in ("names", "addresses") for t in blocked.get(key) or [] if _mentions(text, {key: [t], "ports": [0]})]


def _owner_step(tool: str, text: str, hosts: list[str], idle: Callable[[str], bool | None]) -> str | None:
    """A step aimed at a printer in the owner's chat -> why not, or None to let it through (on to the safety check)."""
    does = _effects(text) if tool == "Bash" else _text_effects(text)
    if COMMANDS in does:
        return ("This tells the printer to DO something. Send it with printer_command (or the other printer tools), which "
                "checks the printer's state first. Its files, logs, settings and software you can work on directly.")
    if PRINT_FILE in does:
        return ("This puts a print file on the printer without the bed temperature and print checks. Use put_file_on_printer, "
                "which does them.")
    if DELETES in does:
        return ("This deletes a print file from the printer for good. Copy it to the print archive on this Mac first, then use "
                "printer_command with the action delete_file and its path, which asks the customer.")
    if STOPS in does:
        states = [idle(h) for h in hosts] or [None]          # every printer named, not just the first
        if False in states:
            return ("The printer is printing or paused, and this would restart or stop its software and lose the print. "
                    "Do the rest now, and do this step yourself once the print has finished. (If the command names several "
                    "printers, all of them are checked: do an idle one on its own.)")
        if None in states:
            return ("Whether the printer is printing could not be read, so its software was not restarted or stopped. Check "
                    "it with read_printer_state and try again; if it stays unreadable, tell the customer plainly.")
    return None


def decide(event: dict[str, Any], blocked: dict[str, Any] | None,
           idle: Callable[[str], bool | None] = not_printing) -> str | None:
    """-> the refusal sentence, or None to let the call through untouched."""
    tool = str(event.get("tool_name") or "")
    if tool.startswith(EXEMPT_PREFIX) or not tool.startswith(GUARDED_PREFIXES):
        return None
    if blocked is None:
        return "The list of printers could not be read, so this was not checked and was not run. " + REDIRECT
    args = event.get("tool_input") or {}
    if blocked.get("logins"):
        said = str(args.get("command") or "") if tool == "Bash" else json.dumps(args, default=str)
        return _owner_step(tool, said, _named(said, blocked), idle) if _mentions(said, blocked) else None
    if tool == "WebFetch":
        url = str(args.get("url") or "")
        host = _host_of(url)
        port = urlsplit(url).port if "://" in url else None
        if not host:
            return None
        if host in (blocked.get("names") or []) or host in (blocked.get("addresses") or []):
            return f"{host} is one of the customer's printers. " + REDIRECT
        if host.endswith(".local") or host == "localhost" or _resolves_local(host):
            return (f"{host} is on the local network, and web fetch is only for the internet. "
                    "If this is a printer: " + REDIRECT)
        if port in (blocked.get("ports") or PRINTER_PORTS):
            return f"Port {port} is a printer's control port. " + REDIRECT
        return None
    text = str(args.get("command") or "") if tool == "Bash" else json.dumps(args, default=str)
    hit = _mentions(text, blocked)
    return f"This is aimed at a printer ({hit}). " + REDIRECT if hit else None


def main(argv: list[str]) -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    blocked: dict[str, Any] | None
    try:
        with open(argv[1], encoding="utf-8") as fh:
            blocked = json.load(fh)
        if not isinstance(blocked, dict):
            blocked = None
    except (IndexError, OSError, ValueError):
        blocked = None
    why = decide(event if isinstance(event, dict) else {}, blocked)
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
