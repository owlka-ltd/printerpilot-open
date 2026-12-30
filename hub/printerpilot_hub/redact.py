"""Hide credentials in a printer's own configuration before it is shown, sent to a model, or logged. TRUE POSITIVES ONLY.

THE RULE (corrected the same day): redact an option whose NAME is a credential name (``password``, ``api_key``, ``token``,
``secret`` and the obvious variants) AND which has a value after it. Nothing else.

This replaced a fail-closed first design ("drop any line we cannot classify; hide every link, e-mail address and long string").
Measured on an SV08 Max (3,083 lines, 19 config files) that design would have hidden ZERO credentials, because there
were none, and it WOULD have hidden `[authorization]`, a Moonraker section header that is exactly what a "why was I refused" question
needs.

  * A line we cannot classify is SENT. It is not dropped.
  * Nothing is hidden silently. Every hidden value is reported by the NAME of its option (and where it was), never by its
    value, so the reader sees what is missing and can decide. ``Redacted.hidden`` carries that list and callers say it in
    plain English.
  * The customer can ask to see it anyway (the routes take ``include_secrets``). It is their printer.
  * Backups (`.bak`, `.bkp`, `.backup`) are judged by the same rule as every other file, not by their extension.

WHAT IS STILL FAIL CLOSED, because it is a bug and not a judgement: if the filter itself raises, ``RedactionError`` is raised
and the caller sends NOTHING and says plainly that the file could not be checked. That is the one place "computer says no" is
right, because the alternative is sending unchecked text on a code fault.

THREAT MODEL (the review bar): this stops an ACCIDENT, a password someone put in a config option named like one. It does not
catch a credential hidden under an innocent name, and does not try to. No text filter can, and the attempt is what made the
first design hide `[authorization]`.

NO RAW TEXT IN ERRORS OR LOGS: nothing here logs, and ``RedactionError`` never carries the text it failed on.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REMOVED = "[hidden]"
KEY_BLOCK = "[private key hidden]"


class RedactionError(Exception):
    """The filter itself failed. The caller sends NOTHING. Carries no text from the input, ever."""


@dataclass
class Redacted:
    text: str
    hidden: list[dict[str, str]] = field(default_factory=list)   # [{"option": name, "where": "[section]" or macro}], never values

    @property
    def removed(self) -> int:
        return len(self.hidden)


# ------------------------------------------------------------------------------------------------ credential names
_SUBSTRINGS = ("password", "passwd", "passphrase", "passcode", "secret", "token", "credential", "webhook", "apikey",
               "accesskey", "privatekey", "secretkey", "authkey", "signingkey", "bearer", "authorization")
_WORDS = {"pwd", "pass", "psk", "cookie", "cookies"}


def key_is_sensitive(key: str) -> bool:
    """Is this option NAME a credential name? ``api_key``, ``apiKey``, ``wifi_password``, ``auth_token`` yes; ``homing_speed``,
    ``monkey``, ``ssid``, ``serial``, ``user`` no."""
    low = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower()
    parts = [p for p in re.split(r"[^a-z0-9]+", low) if p]
    joined = "".join(parts)
    return any(s in joined for s in _SUBSTRINGS) or any(p in _WORDS for p in parts)


_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")

# ``name: value`` / ``name=value`` / ``"name": "value"`` written INSIDE a line of G-code or a comment (a curl header, a template
# variable). Same rule as an option: a credential-shaped NAME followed by a value.
_NAMED = (r"[A-Za-z0-9_.\-]*(?:pass(?:w\w*|code|phrase)?|pwd|secret\w*|token\w*|api[_\-]?key|apikey|credential\w*|cookie\w*|"
          r"psk|webhook\w*|private[_\-]?key|access[_\-]?key|secret[_\-]?key|auth[_\-]?key|bearer)[A-Za-z0-9_.\-]*")
_INLINE = re.compile(r"(?P<k>" + _NAMED + r")(?P<sep>[\"']?\s*[:=]\s*[\"']?)(?P<v>[^\s\"',;}]+)", re.IGNORECASE)
_AUTH_HEADER = re.compile(r"(?P<k>authorization|proxy-authorization)(?P<sep>[\"']?\s*[:=]\s*)(?P<v>[^\n\"']+)", re.IGNORECASE)
_BEARER = re.compile(r"(?i)\b(bearer)\s+([A-Za-z0-9._~+/=\-]{6,})")
_CURL_USER = re.compile(r"(?i)\b((?:curl|wget)\b[^\n]*?\s(?:-u|--user|--proxy-user)(?:\s+|=))(\S+)")
_SET_VALUE = re.compile(r"(?i)(VARIABLE\s*=\s*)(" + _NAMED + r")(\s+VALUE\s*=\s*)(\"[^\"]*\"|'[^']*'|\S+)")


# A credential can live in a VALUE whose option name is innocent (`url: mqtt://bob:pw@broker/`, `url: tgram://123456:AAH-token/chat`).
# Two value shapes, looked at wherever they appear:
#   * `scheme://user:password@host`: the password is hidden, the rest kept so the address still reads;
#   * Apprise-style notification links (tgram, discord, slack, pover...), whose whole body after `://` IS the token.
_USERINFO = re.compile(r"(?P<pre>[A-Za-z][A-Za-z0-9+.\-]*://[^\s:/@\"']+:)(?P<pw>[^\s/@\"']+)(?P<post>@)")
_BARE_USERINFO = re.compile(r"^(?P<pre>[^\s:/@]+:)(?P<pw>[^\s/@]+)(?P<post>@[A-Za-z0-9.\-]+(?::\d+)?/?\S*)$")
_NOTIFY_SCHEMES = ("tgram", "discord", "slack", "pover", "pushover", "pbul", "ifttt", "mailgun", "mailto", "mailtos", "matrix",
                   "matrixs", "msteams", "twilio", "sns", "ntfy", "ntfys", "gotify", "gotifys", "json", "jsons", "form", "forms", "xml", "xmls")
_NOTIFY_URL = re.compile(r"\b(?P<scheme>" + "|".join(_NOTIFY_SCHEMES) + r")://(?P<body>[^\s\"']+)", re.IGNORECASE)
_URL_VALUE_KEYS = {"url", "uri", "address", "server", "host", "broker", "endpoint", "link"}

_EMPTY = {"", "''", '""', "none", "null", "false", "[]", "{}"}


def has_value(v: str) -> bool:
    """A real literal value. Not an empty one (`''`), and not a template reference like `{one_time_passcode}`, which names
    a variable and holds nothing."""
    t = v.strip().strip("'\"").strip()
    return t.lower() not in _EMPTY and not t.startswith(("{", "$", "%")) and t != REMOVED


def redact_line(line: str, where: str = "") -> tuple[str, list[dict[str, str]]]:
    """One line of G-code, a value or a comment. Returns (line, what was hidden by option name)."""
    hidden: list[dict[str, str]] = []

    def note(name: str) -> None:
        hidden.append({"option": name, "where": where})

    def keyed(m: re.Match[str]) -> str:
        if not has_value(m.group("v")):
            return m.group(0)
        note(m.group("k"))
        return m.group("k") + m.group("sep") + REMOVED

    def userinfo(m: re.Match[str]) -> str:
        if m.group("pw") == REMOVED:
            return m.group(0)
        note("password in a link")
        return m.group("pre") + REMOVED + m.group("post")

    def notify(m: re.Match[str]) -> str:
        if m.group("body") == REMOVED:
            return m.group(0)
        note(f"{m.group('scheme').lower()} link")
        return m.group("scheme") + "://" + REMOVED

    s = _USERINFO.sub(userinfo, line)
    s = _NOTIFY_URL.sub(notify, s)
    s = _SET_VALUE.sub(lambda m: (note(m.group(2)) or m.group(1) + m.group(2) + m.group(3) + REMOVED), s)
    s = _AUTH_HEADER.sub(lambda m: m.group(0) if m.group("v").strip() == REMOVED else (note(m.group("k")) or
                                                                                      m.group("k") + m.group("sep") + REMOVED), s)
    s = _BEARER.sub(lambda m: m.group(0) if m.group(2) == REMOVED else (note("bearer token") or m.group(1) + " " + REMOVED), s)
    s = _CURL_USER.sub(lambda m: m.group(0) if m.group(2) == REMOVED else (note("curl login") or m.group(1) + REMOVED), s)
    s = _INLINE.sub(keyed, s)
    return s, hidden


# ------------------------------------------------------------------------------------------------ a macro's G-code
def redact_gcode(text: str, where: str = "", reveal: bool = False) -> Redacted:
    """A macro body. Every line is scanned for credential-named values; nothing else is touched."""
    try:
        if reveal:
            return Redacted(text)
        out: list[str] = []
        hidden: list[dict[str, str]] = []
        in_key = False
        for raw in text.splitlines():
            if in_key:
                if _PEM_END.search(raw):
                    in_key = False
                continue
            if _PEM_BEGIN.search(raw):
                out.append(KEY_BLOCK)
                hidden.append({"option": "private key", "where": where})
                in_key = not _PEM_END.search(raw)
                continue
            s, h = redact_line(raw.rstrip("\r"), where)
            out.append(s)
            hidden += h
        return Redacted("\n".join(out), hidden)
    except Exception as e:                                                 # noqa: BLE001  fail closed, say nothing about the text
        raise RedactionError(type(e).__name__) from None


def redact_variable(name: str, value: object, where: str = "", reveal: bool = False) -> tuple[str, list[dict[str, str]]]:
    """A macro's ``variable_x`` value, as the text a reader sees."""
    try:
        if reveal:
            return str(value), []
        if key_is_sensitive(name) and has_value(str(value)):
            return REMOVED, [{"option": name, "where": where}]
        s, h = redact_line(str(value), where)
        return s, h
    except Exception as e:                                                 # noqa: BLE001
        raise RedactionError(type(e).__name__) from None


# ------------------------------------------------------------------------------------------------ a config FILE
_HEADER = re.compile(r"^\[([^\]\n]{1,120})\]")
_KV = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.\- ]*?)\s*([:=])(.*)$")


def redact_config(text: str, reveal: bool = False) -> Redacted:
    """A config file. An option with a credential name and a value has the value hidden (and any continuation lines of it);
    every other line, classified or not, is returned exactly as it was."""
    try:
        if reveal:
            return Redacted(text)
        out: list[str] = []
        hidden: list[dict[str, str]] = []
        section = ""
        in_notifier = False              # inside a [notifier ...] section: every value there is an Apprise link with a token
        in_value = False                 # inside the continuation lines of a hidden value
        in_key = False
        for raw in text.splitlines():
            line = raw.rstrip("\r")
            if in_key:
                if _PEM_END.search(line):
                    in_key = False
                continue
            if _PEM_BEGIN.search(line):
                out.append(KEY_BLOCK)
                hidden.append({"option": "private key", "where": section})
                in_key = not _PEM_END.search(line)
                continue
            if line and line[0] in " \t":
                if in_value or in_notifier:
                    if in_notifier and not in_value and line.strip():
                        hidden.append({"option": "notifier value", "where": section})
                    continue
                s, h = redact_line(line, section)
                out.append(s)
                hidden += h
                continue
            if line.strip():
                in_value = False
            h_m = _HEADER.match(line)
            if h_m:
                section = f"[{h_m.group(1)}]"
                in_notifier = h_m.group(1).strip().lower().split(" ")[0] == "notifier"
                out.append(line)
                continue
            if line[:1] in ("#", ";"):
                s, h = redact_line(line, section)
                out.append(s)
                hidden += h
                continue
            m = _KV.match(line)
            if m:
                key, sep, val = m.group(1).strip(), m.group(2), m.group(3)
                if in_notifier and has_value(val):
                    out.append(f"{key}{sep} {REMOVED}")
                    hidden.append({"option": key, "where": section})
                    in_value = True
                    continue
                if key.lower() in _URL_VALUE_KEYS:
                    bm = _BARE_USERINFO.match(val.strip())
                    if bm and bm.group("pw") != REMOVED:
                        hidden.append({"option": "password in " + key, "where": section})
                        out.append(f"{key}{sep} {bm.group('pre')}{REMOVED}{bm.group('post')}")
                        continue
                if key_is_sensitive(key) and (has_value(val) or (not val.strip() and _has_continuation(text, raw))):
                    out.append(f"{key}{sep} {REMOVED}")
                    hidden.append({"option": key, "where": section})
                    in_value = True
                    continue
                s, h = redact_line(val, section)
                out.append(f"{key}{sep}{s}")
                hidden += h
                continue
            s, h = redact_line(line, section)                              # unclassifiable: SENT (checked for inline names)
            out.append(s)
            hidden += h
        return Redacted("\n".join(out), hidden)
    except Exception as e:                                                 # noqa: BLE001
        raise RedactionError(type(e).__name__) from None


def _has_continuation(text: str, raw: str) -> bool:
    """A credential option written as `password:` with the value on the indented lines below it."""
    lines = text.splitlines()
    try:
        i = lines.index(raw)
    except ValueError:
        return False
    return i + 1 < len(lines) and bool(lines[i + 1][:1] in (" ", "\t") and lines[i + 1].strip())


def describe_hidden(hidden: list[dict[str, str]]) -> str | None:
    """Plain English, naming the options and never their values. None when nothing was hidden."""
    if not hidden:
        return None
    seen: list[str] = []
    for h in hidden:
        label = f"{h['option']} {h['where']}".strip() if h.get("where") else h["option"]
        if label not in seen:
            seen.append(label)
    shown = ", ".join(seen[:12]) + (f" and {len(seen) - 12} more" if len(seen) > 12 else "")
    return (f"I hid the value of {len(hidden)} setting{'s' if len(hidden) != 1 else ''} that look like passwords or keys: "
            f"{shown}. Everything else is shown as it is. Ask to include them if you want to see them.")
