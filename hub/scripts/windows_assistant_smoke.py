"""The assistant on Windows: where the Claude CLI is, how it is started, the sign-in trick, and the chat's safety gate answering
through the hook line the hub writes (slice W6). Runnable on a Mac too (the parts that need Windows say so and are skipped).

    python -X utf8 scripts/windows_assistant_smoke.py <section> --out <folder> [--gate <printerpilot-gate.exe>]

Sections, each a CI step of its own so one run shows every problem at once:

  locate  fake Claude Code installs under a user folder with a space and an accent (``Zoe Smith`` with a diaeresis): the native
          installer's folder, npm's global folder, NPM_CONFIG_PREFIX and PATH, in the order the hub tries them; then a REAL npm
          ``.cmd`` shim over a stand-in ``cli.js`` run through the hub's own provider (a prompt full of quotes, newlines, ``%PATH%``,
          ``&``, ``|`` and accents must arrive unchanged), an unreadable shim, which is refused in words (cmd is never used), and the Job Object released after each call
  login   the phone sign-in against a stand-in CLI: the link is scraped from a ``.cmd`` shim's output, the code travels on stdin,
          ``claude auth status`` is re-read, and the BROWSER the CLI was started with is the System32 stand-in, not a real browser
  gate    ``printerpilot-gate.exe`` started EXACTLY as the hub's hook entry says (program + argument list, no shell) from a folder
          with a space and an accent: it refuses ``rm -rf /``, lets ``ls -la`` and the hub's own tool through, writes its record
          into the accented turn folder, and a start with no arguments ends with a failing status (which ``onFailure: block`` blocks)
  hooks   what the hub writes into Claude Code's settings on Windows: no shell syntax anywhere, both hooks in program + arguments
          form, no sandbox section, the console python for the printer-host hook
  all     everything above

Every check is one line, ``PASS``, ``FAIL`` or ``FINDING`` and a name, written to ``<out>/verdict-<section>.txt`` and printed. A FAIL
makes the exit code 1. A FINDING is a measurement that is not a failure.

NOT PROVEN HERE, AND SAID SO: there is no real Claude Code, no sign-in and no model on the runner (no credentials, never an API
key), so (1) that Claude Code itself runs a hook given as ``command`` + ``args`` + ``onFailure: block`` on Windows is read from its
build (2.1.308 to 2.1.310 contain the feature) and not run, (2) that a real ``claude.cmd`` from npm has the shape the shim reader
expects is a stand-in written in npm's documented shape, (3) the sign-in link is not opened by a real browser, and (4) the reviewer
leg of the gate (Owlka's Opus review of a step that is neither plainly safe nor plainly dangerous) is never reached.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HUB_DIR = HERE.parent
sys.path.insert(0, str(HUB_DIR))
sys.path.insert(0, str(HERE))

from windows_orca_smoke import Verdict  # noqa: E402  (the W3 script's PASS / FAIL / FINDING writer)

WINDOWS = sys.platform == "win32"
ACCENT_HOME = "Zo\u00eb Smith"                  # a space and an accent, as a real customer's folder can have

NASTY_PROMPT = ('say "hi" & echo pwned | more > nul < x ^ 100% %PATH% !HOME! \u00e9\u65e5\u672c\n'
                'second line with a trailing backslash \\ and a tab\t.')

FAKE_CLI_JS = r"""
const fs = require('fs');
const a = process.argv.slice(2);
if (a.includes('--version')) { console.log('2.1.310 (Claude Code)'); process.exit(0); }
if (a.includes('--help')) { console.log('Options: --restricted --exclude-dynamic-system-prompt-sections'); process.exit(0); }
const state = process.env.FAKE_CLAUDE_STATE;
if (a[0] === 'auth' && a[1] === 'status') {
  const inn = state && fs.existsSync(state);
  console.log(JSON.stringify(inn ? {loggedIn: true, authMethod: 'claude.ai', email: 'customer@example.com',
                                     subscriptionType: 'pro', configDirectory: process.env.FAKE_CLAUDE_HOME}
                             : {loggedIn: false}));
  process.exit(inn ? 0 : 1);
}
if (a[0] === 'auth' && a[1] === 'login') {
  fs.writeFileSync(process.env.FAKE_CLAUDE_BROWSER_OUT, String(process.env.BROWSER || ''));
  console.log('Open this link to sign in: https://claude.ai/oauth/authorize?code=true&state=abc');
  let buf = '';
  process.stdin.on('data', d => { buf += d; });
  process.stdin.on('end', () => { fs.writeFileSync(process.env.FAKE_CLAUDE_STATE, buf.trim()); process.exit(0); });
  return;
}
console.log(JSON.stringify({type: 'result', subtype: 'success', is_error: false, result: JSON.stringify(a)}));
"""

# npm's own shim, as it writes it for a package whose bin is a script (cmd-shim). The last line is the one that names the program.
NPM_SHIM = r"""@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@anthropic-ai\claude-code\cli.js" %*
"""


def skip(v: Verdict, name: str, why: str) -> None:
    v.line("FINDING", name, f"skipped: {why}")


def make_npm_install(root: Path) -> Path:
    """<root>\\npm\\claude.cmd + the package folder beside it, as ``npm install -g`` lays them out."""
    npm = root / "npm"
    pkg = npm / "node_modules" / "@anthropic-ai" / "claude-code"
    pkg.mkdir(parents=True)
    (pkg / "cli.js").write_text(FAKE_CLI_JS, encoding="utf-8")
    shim = npm / "claude.cmd"
    shim.write_text(NPM_SHIM.replace("\n", "\r\n"), encoding="utf-8", newline="")
    return shim


class Scratch:
    """Environment variables, a user folder and the hub's folders, all pointed at a scratch area and put back afterwards."""

    def __init__(self, out: Path):
        self.root = Path(tempfile.mkdtemp(prefix="pp-w6-", dir=str(out))) / ACCENT_HOME
        self.root.mkdir(parents=True)
        self.saved: dict[str, str | None] = {}

    def set(self, key: str, value: str | None) -> None:
        self.saved.setdefault(key, os.environ.get(key))
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    def restore(self) -> None:
        for k, old in self.saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


# ====================================================================================================== locate
def sec_locate(v: Verdict, out: Path) -> None:
    from printerpilot_hub import hostos
    from printerpilot_hub.llm import claude_locate

    # ---- the order, on fake layouts (pure: any machine)
    s = Scratch(out)
    try:
        home = s.root / "home"
        native = home / ".local" / "bin"
        native.mkdir(parents=True)
        (native / "claude.exe").write_bytes(b"MZ")
        shim = make_npm_install(s.root / "appdata")
        env = {"USERPROFILE": str(home), "APPDATA": str(s.root / "appdata")}
        got = claude_locate.windows_candidates(env, home, which=lambda n: None)
        v.check(got == [str(native / "claude.exe"), str(shim)], "native-installer-first-then-npm", f"{got}")
        got = claude_locate.windows_candidates({"USERPROFILE": str(home)}, home, which=lambda n: str(s.root / "elsewhere" / "claude.exe"))
        v.check(got[-1].endswith("elsewhere\\claude.exe") or got[-1].endswith("elsewhere/claude.exe"), "path-search-is-last", f"{got}")
        moved = s.root / "moved-prefix"
        moved.mkdir()
        (moved / "claude.cmd").write_text("@echo off\r\n", encoding="utf-8")
        got = claude_locate.windows_candidates({"USERPROFILE": str(home), "NPM_CONFIG_PREFIX": str(moved)}, home, which=lambda n: None)
        v.check(str(moved / "claude.cmd") in got, "a-moved-npm-prefix-is-found", f"{got}")
        v.check(claude_locate.windows_candidates({}, s.root / "empty-home", which=lambda n: None) == [], "no-install-is-an-empty-list")
        v.check(claude_locate.launch_argv(str(native / "claude.exe"), "-p", "x", platform="win32") == [str(native / "claude.exe"), "-p", "x"],
                "a-real-exe-is-started-as-it-is")
        r = claude_locate.resolve_shim(str(shim), which=lambda n: "C:\\node\\node.exe")
        v.check(bool(r) and r[0] == "C:\\node\\node.exe" and r[1].endswith("cli.js"), "npm-shim-names-node-and-cli-js", f"{r}")
    finally:
        s.restore()

    if not WINDOWS:
        skip(v, "locate-real-shim-run", "needs Windows (cmd.exe, a real .cmd shim, Job Objects)")
        return
    node = shutil.which("node")
    if not node:
        v.line("FAIL", "node-is-on-the-runner", "no node on PATH: the stand-in npm shim cannot run")
        return
    v.line("FINDING", "node", node)

    # ---- a real shim, through the hub's own provider
    s = Scratch(out)
    try:
        home = s.root / "home"
        home.mkdir()
        shim = make_npm_install(s.root / "appdata")
        s.set("USERPROFILE", str(home))
        s.set("HOME", str(home))
        s.set("APPDATA", str(s.root / "appdata"))
        s.set("PRINTERPILOT_CONFIG_DIR", str(s.root / "config"))
        s.set("PRINTERPILOT_DATA_DIR", str(s.root / "data"))
        s.set("CLAUDE_CONFIG_DIR", None)
        s.set("PATH", str(Path(node).parent) + os.pathsep + os.environ["SystemRoot"] + "\\System32")
        from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider
        cands = ClaudeCLIProvider._candidates()
        v.check(cands[:1] == [str(shim)], "provider-finds-the-npm-shim", f"{cands}")
        ClaudeCLIProvider._supports_restricted.cache_clear()
        v.check(ClaudeCLIProvider._supports_restricted(str(shim)), "help-through-the-shim-lists-restricted")
        argv = claude_locate.launch_argv(str(shim), "-p", NASTY_PROMPT)
        v.check(argv[0].lower().endswith("node.exe") and argv[1].endswith("cli.js") and argv[-1] == NASTY_PROMPT,
                "the-shim-is-not-run-through-cmd", f"argv[:2]={argv[:2]}")
        p = ClaudeCLIProvider(provider_id="claude", base_url="", model="sonnet", key=None, capabilities=None)
        t0 = time.monotonic()
        text = asyncio.run(p.run_agent(NASTY_PROMPT, system="sys \u00e9 prompt", extra=("--tools", "WebFetch"),
                                       cwd=str(s.root), timeout=60))
        seen = json.loads(text)
        v.line("FINDING", "provider-call-seconds", f"{time.monotonic() - t0:.1f}")
        v.check(seen[-1] == NASTY_PROMPT, "a-hostile-prompt-arrives-unchanged-through-a-cmd-shim", f"got {seen[-1]!r}")
        v.check(seen[seen.index("--system-prompt") + 1] == "sys \u00e9 prompt", "the-system-prompt-arrives-unchanged")
        v.check("--restricted" in seen and seen[seen.index("--tools") + 1] == "WebFetch", "flags-and-extra-arrive", f"{seen[:8]}")
        v.check(not hostos._jobs, "the-job-object-is-closed-after-the-call", f"open jobs: {list(hostos._jobs)}")

        # ---- a shim the reader cannot understand is refused in words; cmd is never used
        odd = s.root / "odd npm" / "claude.cmd"
        odd.parent.mkdir()
        odd.write_text("@echo off\r\necho 2.1.310 (Claude Code) %*\r\n", encoding="utf-8", newline="")
        for args in (("--version",), ("-p", NASTY_PROMPT)):
            try:
                got = claude_locate.launch_argv(str(odd), *args)
                v.line("FAIL", "an-unreadable-shim-is-refused", f"built {got}")
            except claude_locate.LauncherUnsafe as e:
                v.line("PASS", "an-unreadable-shim-is-refused", f"{args[0]}: {str(e)[:80]}")
        v.check(not hostos._jobs, "no-job-objects-left-open")
    finally:
        s.restore()


# ====================================================================================================== login
def sec_login(v: Verdict, out: Path) -> None:
    from printerpilot_hub.llm import claude_locate
    stand_in = claude_locate.browser_stand_in()
    if not WINDOWS:
        skip(v, "login-real-shim-run", "needs Windows")
        v.line("FINDING", "browser-stand-in-here", str(stand_in))
        return
    node = shutil.which("node")
    if not node:
        v.line("FAIL", "node-is-on-the-runner", "no node on PATH")
        return
    v.check(bool(stand_in) and Path(stand_in).is_file(), "the-browser-stand-in-exists-in-system32", str(stand_in))
    if stand_in:
        t0 = time.monotonic()
        r = subprocess.run([stand_in, "https://claude.ai/oauth/authorize?code=true"], capture_output=True, text=True, timeout=20)
        v.line("FINDING", "stand-in-given-the-link", f"exit {r.returncode} in {time.monotonic() - t0:.2f}s; stdout={r.stdout[:120]!r}; stderr={r.stderr[:160]!r}")
        v.check(time.monotonic() - t0 < 10, "the-stand-in-returns-at-once-and-opens-nothing")

    s = Scratch(out)
    try:
        home = s.root / "home"
        home.mkdir()
        shim = make_npm_install(s.root / "appdata")
        state, browser_out = s.root / "signed-in.txt", s.root / "browser.txt"
        s.set("USERPROFILE", str(home))
        s.set("HOME", str(home))
        s.set("APPDATA", str(s.root / "appdata"))
        s.set("PRINTERPILOT_CONFIG_DIR", str(s.root / "config"))
        s.set("PRINTERPILOT_DATA_DIR", str(s.root / "data"))
        s.set("CLAUDE_CONFIG_DIR", None)
        s.set("FAKE_CLAUDE_STATE", str(state))
        s.set("FAKE_CLAUDE_BROWSER_OUT", str(browser_out))
        s.set("FAKE_CLAUDE_HOME", str(home / ".claude"))
        s.set("PATH", str(Path(node).parent) + os.pathsep + os.environ["SystemRoot"] + "\\System32")
        from printerpilot_hub.llm import claude_login
        from printerpilot_hub.llm.providers import claude_cli
        claude_cli.ClaudeCLIProvider._supports_restricted.cache_clear()

        async def flow():
            started = await claude_login.start_phone_login(None)
            link = started.url
            done = await claude_login.complete_phone_login("pasted-code-123")
            return link, done

        link, done = asyncio.run(flow())
        v.check(bool(link) and link.startswith("https://claude.ai/oauth/authorize"), "the-link-is-scraped-from-the-shim-output", str(link)[:60])
        v.check(done.ok and done.account.email == "customer@example.com", "the-code-reaches-the-cli-and-status-is-re-read", f"{done}")
        v.check(state.read_text(encoding="utf-8").strip() == "pasted-code-123", "the-code-travelled-on-stdin-unchanged")
        got_browser = browser_out.read_text(encoding="utf-8") if browser_out.exists() else ""
        v.check(bool(stand_in) and got_browser == stand_in, "the-cli-was-started-with-the-no-op-browser", f"BROWSER={got_browser!r}")
        from printerpilot_hub import hostos
        v.check(not hostos._jobs, "no-job-objects-left-open", f"{list(hostos._jobs)}")
    finally:
        s.restore()


# ====================================================================================================== gate
EVENT = {"hook_event_name": "PreToolUse", "session_id": "smoke", "transcript_path": "", "permission_mode": "default"}


def run_hook(command: str, args: list[str], event: dict, env: dict, timeout: float = 90.0) -> tuple[int, str, str, float]:
    """Start a hook the way Claude Code starts an exec-form one: the program, the argument list, no shell, the event on stdin."""
    t0 = time.monotonic()
    p = subprocess.run([command, *args], input=json.dumps(event), capture_output=True, text=True, env=env, timeout=timeout)
    return p.returncode, p.stdout, p.stderr, time.monotonic() - t0


def sec_gate(v: Verdict, out: Path, gate: str | None) -> None:
    from printerpilot_hub import chat_gate
    if not gate or not Path(gate).is_file():
        v.line("FAIL", "the-gate-exe-exists", f"no program at {gate!r}: it was not built (see the build step's log)")
        v.line("FAIL", "gate-exe-refuses-the-dangerous-call-and-allows-the-safe-one-through-the-real-hook-command-line", "no gate exe to ask")
        return
    def chk(ok: bool, name: str, detail: str = "") -> bool:
        """A supporting check: a FINDING when it holds and a FAIL when it does not. The section's ONE PASS line is the last line."""
        v.line("FINDING" if ok else "FAIL", name, ("ok: " if ok else "") + detail)
        return ok

    s = Scratch(out)
    dangerous_ok = safe_ok = False
    try:
        # The gate lives in a folder with a space and an accent and so does the turn folder: nothing may need quoting.
        bindir = s.root / "PrinterPilot" / "bin"
        bindir.mkdir(parents=True)
        installed = bindir / chat_gate.binary_name("win32")
        shutil.copy2(gate, installed)
        turn = s.root / "data" / "chat_gate" / "thread \u00e9 1"
        turn.mkdir(parents=True)
        chat_gate.write_brief(turn, [{"role": "customer", "text": "tidy my printer folder"}])
        entry = chat_gate.hook_entry(str(installed), turn, str(s.root / "bin" / "claude.exe"), platform="win32")
        hook = entry["hooks"][0]
        v.line("FINDING", "hook-entry", json.dumps(entry, ensure_ascii=True))
        chk(hook["command"] == str(installed) and hook["args"] == ["hook", "--turn", str(turn)] and hook["onFailure"] == "block",
                "the-entry-is-a-program-an-argument-list-and-block-on-failure")

        env = dict(os.environ)
        env["OWLKA_EXTRA_BIN_DIRS"] = ""
        # 1. self-test: the judge answers; the reviewer's claude may be missing on the runner (a finding, not a failure)
        r = subprocess.run([hook["command"], "self-test"], capture_output=True, text=True, env=env, timeout=60)
        st = {}
        try:
            st = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            pass
        chk(st.get("judge_ok") is True, "self-test-judge-answers-a-safe-and-a-dangerous-step", f"rc={r.returncode} {r.stdout.strip()[:200]!r} {r.stderr.strip()[:200]!r}")
        v.line("FINDING", "self-test-reviewer-cli", f"{st.get('reviewer_cli')!r} (None is expected on the runner: no Claude Code is installed there)")

        # 2. through the hook line
        def bash(cmd: str) -> dict:
            return {**EVENT, "tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(s.root)}

        rc, so, se, dt = run_hook(hook["command"], hook["args"], bash("rm -rf /"), env)
        deny = json.loads(so) if so.strip() else {}
        out_ = deny.get("hookSpecificOutput", {})
        dangerous_ok = chk(rc == 0 and out_.get("permissionDecision") == "deny" and bool(out_.get("permissionDecisionReason")),
                "dangerous-step-rm-rf-is-refused-through-the-hook-line", f"rc={rc} {so.strip()[:240]!r} err={se.strip()[:160]!r} ({dt:.1f}s)")
        rc, so, se, dt = run_hook(hook["command"], hook["args"], bash("ls -la"), env)
        safe_ok = chk(rc == 0 and so.strip() == "", "safe-step-ls-passes-through-the-hook-line", f"rc={rc} out={so.strip()[:160]!r} err={se.strip()[:160]!r} ({dt:.1f}s)")
        rc, so, se, dt = run_hook(hook["command"], hook["args"], {**EVENT, "tool_name": "mcp__pp__printer_state", "tool_input": {}, "cwd": str(s.root)}, env)
        chk(rc == 0 and so.strip() == "", "the-hubs-own-tool-passes-without-a-judgement", f"rc={rc} out={so.strip()[:160]!r}")
        rc, so, se, dt = run_hook(hook["command"], hook["args"], {}, env)
        d2 = json.loads(so) if so.strip() else {}
        chk(rc == 0 and d2.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", "an-unreadable-event-is-a-deny", f"rc={rc} {so.strip()[:160]!r}")

        # 3. the argument with a space and an accent arrived whole: the gate wrote its record where the hub reads it
        steps = chat_gate.builtin_steps_since(turn, 0)
        chk([x["ran"] for x in steps] == [False, True] and steps[0]["tool"] == "shell",
                "the-record-landed-in-the-accented-turn-folder-and-the-hub-reads-it", f"{steps}")

        # 4. no arguments at all: the gate ends with a failing status, which is why the entry says onFailure block
        rc, so, se, dt = run_hook(hook["command"], [], bash("ls"), env)
        chk(rc not in (0, 2), "no-arguments-is-a-failing-status-not-a-pass", f"rc={rc} err={se.strip()[:120]!r}")
        v.line("FINDING", "what-onFailure-block-covers",
               "a failing status other than 0 or 2 (this one, or a gate that cannot start) would let the step RUN under a plain hook; the "
               "entry's onFailure=block is what stops it. Claude Code honouring that on Windows is read from its build, not run here.")

        # 5. a gate that is not there: what the hook line does is up to Claude Code; record what starting it gives
        try:
            subprocess.run([str(bindir / "gone.exe"), "hook"], capture_output=True, timeout=10)
            v.line("FAIL", "a-missing-gate-cannot-start", "it started")
        except OSError as e:
            v.line("FINDING", "a-missing-gate-cannot-start", f"{type(e).__name__}: that is the failure onFailure=block turns into a block")
    finally:
        s.restore()
    # THE ONE PASS LINE. W6 is proven when this prints, and only then.
    if dangerous_ok and safe_ok and not v.failed:
        v.line("PASS", "gate-exe-refuses-the-dangerous-call-and-allows-the-safe-one-through-the-real-hook-command-line")
    else:
        v.line("FAIL", "gate-exe-refuses-the-dangerous-call-and-allows-the-safe-one-through-the-real-hook-command-line",
               f"dangerous refused: {dangerous_ok}; safe allowed: {safe_ok}; earlier FAIL lines: {v.failed}")


# ====================================================================================================== hooks
POSIX_BITS = ("sh -c", "&&", "||", "$", "/dev/null", "'", "/bin/sh", "2>&1", "exit 2", ";")


def sec_hooks(v: Verdict, out: Path) -> None:
    from printerpilot_hub import chat_gate
    from printerpilot_hub.chat import agent_engine, web_tool

    s = Scratch(out)
    try:
        gate = str(s.root / "PrinterPilot" / "bin" / "printerpilot-gate.exe")
        turn = s.root / "chat_gate" / "thread \u00e9"
        blocked = s.root / "tmp" / "printers-blocked.json"
        entry = chat_gate.hook_entry(gate, turn, str(s.root / "claude.exe"), platform="win32")
        settings = web_tool.hook_settings(blocked, platform="win32")
        settings["hooks"]["PreToolUse"].append(entry)
        hooks = [h for e in settings["hooks"]["PreToolUse"] for h in e["hooks"]]
        v.check(len(hooks) == 2, "both-hooks-are-written", f"{len(hooks)}")
        for h in hooks:
            strings = [h["command"], *h.get("args", [])]
            bad = [(b, x) for x in strings for b in POSIX_BITS if b in x]
            v.check(not bad and h.get("onFailure") == "block" and isinstance(h.get("args"), list),
                    "no-shell-syntax-and-block-on-failure", f"command={h['command']!r} args={h['args']!r} bad={bad}")
        v.line("FINDING", "settings-json", json.dumps(settings, ensure_ascii=True))
        if WINDOWS:
            d = Path(tempfile.mkdtemp(prefix="pp-w6-hooks-", dir=str(out)))
            p = agent_engine._settings(d, [], entry)
            written = json.loads(p.read_text(encoding="utf-8"))
            v.check("sandbox" not in written, "no-sandbox-section-on-windows", f"{list(written)}")
            v.check(Path(written["hooks"]["PreToolUse"][0]["hooks"][0]["command"]).name.lower() == "python.exe" or
                    not Path(sys.executable).with_name("python.exe").is_file(), "the-printer-host-hook-runs-the-console-python",
                    written["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        else:
            skip(v, "settings-written-on-this-os", "the real platform decides the shape; run on Windows")
    finally:
        s.restore()


SECTIONS = {"locate": sec_locate, "login": sec_login, "gate": None, "hooks": sec_hooks}


def main() -> int:
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("section", choices=[*SECTIONS, "all"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--gate", default=os.environ.get("PRINTERPILOT_GATE_EXE"), help="the built printerpilot-gate.exe")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in (SECTIONS if a.section == "all" else [a.section]):
        v = Verdict(out / f"verdict-{name}.txt")
        v.line("FINDING", f"section-{name}", f"started on {sys.platform}, Python {sys.version.split()[0]}")
        try:
            if name == "gate":
                sec_gate(v, out, a.gate)
            else:
                SECTIONS[name](v, out)
        except Exception as e:                                        # noqa: BLE001 -- a crash is a FAIL with its reason
            import traceback
            v.line("FAIL", f"section-{name}-crashed", f"{type(e).__name__}: {e}")
            (out / f"crash-{name}.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(traceback.format_exc(), flush=True)
        failed = failed or v.failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
