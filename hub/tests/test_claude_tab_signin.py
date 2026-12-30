"""``claude_tab.signin``: the ONE way a product starts ``claude`` signed in.

Covers the folder rule (None never states a folder), the subscription-only guarantee, Owlka's account order, the titler's
opt-in account switching, and a GUARD that fails if a product grows its own copy of the sign-in environment again (the
drift that broke tab names twice). Every test names the mutation that turns it red. Nothing here spawns a real ``claude``.
"""
import asyncio
import io
import json
import tokenize
from pathlib import Path

import pytest

from claude_tab import API_VERSION, llm, signin
from claude_tab import titles as TT

HUB = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    signin.reset()
    monkeypatch.setattr(TT, "_overloaded", lambda: False)
    monkeypatch.delenv("CLAUDE_TAB_NO_SPEND", raising=False)
    yield
    signin.reset()


def test_api_version_is_at_least_one():
    """MUTATION: drop API_VERSION from claude_tab -> import error, red. Another app checks the same number."""
    assert API_VERSION >= 1


def test_none_means_the_macs_own_sign_in_and_never_states_a_folder(monkeypatch):
    """PrinterPilot's customer path: ``~/.claude`` is left alone. MUTATION: state a folder for None -> red."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/somewhere/inherited")
    env = signin.base_env(None, {"PATH": "/usr/bin", "ANTHROPIC_API_KEY": "sk-x", "HOME": "/h"})
    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDE_CONFIG_DIR" not in env, "base was given explicitly; None adds no folder of its own"


def test_a_folder_is_stated_and_its_settings_env_can_never_bring_an_api_key_back(tmp_path):
    """MUTATION: drop the second STRIP pass in base_env -> the folder's own ANTHROPIC_API_KEY survives, red."""
    (tmp_path / "settings.json").write_text(json.dumps(
        {"env": {"CLAUDE_CODE_ENABLE_TASKS": True, "N": 3, "ANTHROPIC_API_KEY": "sk-from-settings", "X": {"no": 1}}}))
    env = signin.base_env(tmp_path, {"PATH": "/usr/bin"})
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert "ANTHROPIC_API_KEY" not in env
    assert env["CLAUDE_CODE_ENABLE_TASKS"] == "true" and env["N"] == "3" and "X" not in env
    for k in llm.STRIP_ENV:
        assert k not in env


def test_session_env_extra_removes_what_must_not_reach_a_tab(tmp_path):
    """MUTATION: leave a STRIP name out of session_env_extra -> it is not removed from the tab, red."""
    extra = signin.session_env_extra(tmp_path, token=None)
    assert extra["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert extra[signin.TOKEN_ENV] is None and extra["ANTHROPIC_API_KEY"] is None
    assert all(extra[k] is None for k in llm.STRIP_ENV)


def test_owlkas_active_account_first_and_capped_ones_skipped(tmp_path):
    """MUTATION: ignore ``capped_until`` -> b is offered, red; ignore ``active_id`` -> wrong first account, red."""
    p = tmp_path / "accounts.json"
    p.write_text(json.dumps({"active_id": "a", "accounts": [{"id": "b"}, {"id": "a"}, {"id": "c"}],
                             "capped_until": {"b": 9e18}}))
    assert signin.order(str(p)) == ["a", "c", "default"]
    signin.mark_capped("c")
    assert signin.order(str(p)) == ["a", "default"]
    assert signin.order(str(tmp_path / "missing")) == ["default"]


def test_the_default_account_never_inherits_a_token():
    """MUTATION: keep TOKEN_ENV for ``default`` -> red."""
    env = signin.env_for("default", {signin.TOKEN_ENV: "old"})
    assert signin.TOKEN_ENV not in env
    assert signin.env_for("added", {}, lambda a: None) is None
    assert signin.env_for("added", {}, lambda a: "tok")[signin.TOKEN_ENV] == "tok"


def test_an_accounts_name_rides_with_its_token_so_the_gate_can_sign_its_reviewer_in():
    """Claude Code strips TOKEN_ENV from its hooks; the gate reads ACCOUNT_ENV instead ("Not logged in").
    MUTATION: drop ``env[ACCOUNT_ENV] = account_id`` from env_for, or the ACCOUNT_ENV line from session_env_extra -> red."""
    env = signin.env_for("alex_example_org-1", {signin.ACCOUNT_ENV: "stale"}, lambda a: "tok")
    assert env[signin.ACCOUNT_ENV] == "alex_example_org-1" and env[signin.TOKEN_ENV] == "tok"
    assert signin.ACCOUNT_ENV not in signin.env_for("default", {signin.ACCOUNT_ENV: "stale"}), \
        "the folder's own login must not name an added account"
    assert signin.session_env_extra("/f", "tok", account_id="a")[signin.ACCOUNT_ENV] == "a"
    for extra in (signin.session_env_extra("/f", None, account_id="a"), signin.session_env_extra("/f", "tok"),
                  signin.session_env_extra("/f", "tok", account_id="default")):
        assert extra[signin.ACCOUNT_ENV] is None, "an inherited name must be removed when no token goes with it"


def test_the_gates_limit_markers_are_these():
    """The gate switches the reviewer's account on the same words the chat does. MUTATION: add or drop a marker on
    one side only -> red."""
    src = (HUB / "gate" / "src" / "accounts.rs").read_text(encoding="utf-8")
    block = src.split("pub const LIMIT_MARKERS: &[&str] = &[", 1)[1].split("];", 1)[0]
    rust = [s.encode().decode("unicode_escape").encode("latin-1").decode("utf-8")
            for s in __import__("re").findall(r'"((?:[^"\\]|\\.)*)"', block)]
    assert rust == list(signin.LIMIT_MARKERS)
    assert '"OWLKA_CLAUDE_ACCOUNT_ID"' in src and f'"{signin.ACCOUNT_ENV}"' in src


def _titler(tmp_path, replies, **kw):
    p = tmp_path / "accounts.json"
    p.write_text(json.dumps({"active_id": "acct2", "accounts": [{"id": "acct2"}]}))
    t = TT.HaikuTitler(launch=lambda: ("/bin/claude", {"CLAUDE_CONFIG_DIR": "/the/tabs/folder"}),
                       token_reader=lambda a: "tok-" + a, account_path=str(p), **kw)
    seen = []

    async def run(claude, env, prompt, cwd):
        seen.append(env.get(signin.TOKEN_ENV))
        return replies.pop(0)
    t.run_claude = run
    return t, seen


def test_a_capped_account_moves_the_name_on_to_the_next_account(tmp_path):
    """The defect: "You've hit your weekly limit" with exit 0. MUTATION: drop the is_limit branch in title -> "", red."""
    t, seen = _titler(tmp_path, [(0, "You've hit your weekly limit · resets 3pm", ""), (0, "Queue Screen Times", "")],
                      accounts=True)
    assert asyncio.run(t.title(["what is on the queue"])) == "Queue Screen Times"
    assert seen == ["tok-acct2", None], "the active account first, then the folder's own login with no token"
    assert "acct2" not in signin.order(t.account_path), "the capped account is skipped next time"


def test_a_title_that_mentions_a_rate_limit_caps_nobody(tmp_path):
    """MUTATION: is_limit on text alone -> "Rate limit handling" is treated as a cap, red."""
    t, seen = _titler(tmp_path, [(0, "Rate limit handling", "")], accounts=True)
    assert asyncio.run(t.title(["fix the rate limit"])) == "Rate limit handling"
    assert seen == ["tok-acct2"]


def test_without_accounts_the_titler_asks_once_with_the_launch_env(tmp_path):
    """PrinterPilot's titles are unchanged until decision 5. MUTATION: default accounts=True -> two calls, red."""
    t, seen = _titler(tmp_path, [(0, "You've hit your weekly limit", "")])
    assert asyncio.run(t.title(["hello"])) == ""
    assert seen == [None]


def test_no_spend_switch_never_spawns(monkeypatch):
    """MUTATION: drop the CLAUDE_TAB_NO_SPEND check in run_claude -> /bin/echo runs and answers, red."""
    monkeypatch.setenv("CLAUDE_TAB_NO_SPEND", "1")
    assert asyncio.run(TT.HaikuTitler().run_claude("/bin/echo", {}, "x", "/tmp")) == (1, "", "")


# ---------------------------------------------------------------- the guard: no private copy of the sign-in env
SIGNIN_NAMES = {"CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"}
# The engine's two modules own it. PrinterPilot's discovery module answers WHICH folder (its sweep, saved preference and
# the Mac's own login) and is the one named exemption; everything else calls these.
ALLOWED = {"claude_tab/llm.py", "claude_tab/signin.py", "printerpilot_hub/llm/providers/claude_cli.py"}


def _offences(path: Path) -> list[str]:
    """String literals naming a sign-in variable, and uses of STRIP_ENV, in CODE (comments and docstrings ignored:
    a docstring is a STRING token on its own line, which is how it is told apart)."""
    out, prev = [], None
    for tok in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline):
        if tok.type == tokenize.STRING:
            standalone = prev is None or prev.type in (tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT)
            body = tok.string.strip("rbuRBUfF").strip("'\"")
            if body in SIGNIN_NAMES and not standalone:
                out.append(f"{tok.start[0]}: {tok.string}")
        elif tok.type == tokenize.NAME and tok.string == "STRIP_ENV":
            out.append(f"{tok.start[0]}: STRIP_ENV")
        if tok.type not in (tokenize.COMMENT,):
            prev = tok
    return out


def test_no_product_code_builds_its_own_sign_in_environment():
    """MUTATION: write ``env["CLAUDE_CONFIG_DIR"] = ...`` or ``for k in STRIP_ENV`` in any hub module outside ALLOWED
    (e.g. chat/runner.py) -> red, naming the file and line."""
    found = {}
    for root in ("claude_tab", "printerpilot_hub"):
        for f in sorted((HUB / root).rglob("*.py")):
            rel = f.relative_to(HUB).as_posix()
            if rel in ALLOWED:
                continue
            hits = _offences(f)
            if hits:
                found[rel] = hits
    assert not found, ("the sign-in environment is built outside claude_tab.signin / claude_tab.llm: "
                       f"{found}. Call signin.base_env / session_env_extra instead.")


def test_the_guard_catches_a_copy(tmp_path):
    """The guard is not vacuous: a planted copy is found, a comment or docstring naming the variable is not."""
    f = tmp_path / "x.py"
    f.write_text('"""Mentions CLAUDE_CONFIG_DIR in prose."""\n# and "ANTHROPIC_API_KEY" in a comment\n'
                 'env = {}\nenv["CLAUDE_CONFIG_DIR"] = "/x"\nfor k in STRIP_ENV:\n    pass\n')
    assert _offences(f) == ['4: "CLAUDE_CONFIG_DIR"', "5: STRIP_ENV"]


# ---------------------------------------------------------------- ONE SHARED CAPS FILE
# conftest points CLAUDE_TAB_CAPS_PATH at a tmp file for every test; the real ~/.claude one is refused by live_data_guard.
def _accounts_file(tmp_path, *ids, active=None):
    p = tmp_path / "owlka_accounts.json"
    p.write_text(json.dumps({"accounts": [{"id": i} for i in ids], "active_id": active or ids[0]}))
    return str(p)


def test_a_cap_is_shared_so_another_process_skips_the_account(tmp_path):
    """Another app capped "a"; PrinterPilot (a different process: nothing in memory) must skip it too.
    MUTATION: drop ``read_caps`` from ``order`` -> "a" is offered again, red. Drop ``_write_cap`` from ``mark_capped`` -> red."""
    path = _accounts_file(tmp_path, "a", "b")
    signin.mark_capped("a")
    signin.reset()                                   # the other process: no memory of the cap
    assert signin.order(path) == ["b", "default"]
    caps = json.loads(signin.caps_path().read_text())["capped_until"]
    assert set(caps) == {"a"} and caps["a"] > __import__("time").time() + 3500
    assert oct(signin.caps_path().stat().st_mode & 0o777) == "0o600", "owner-only, as every ~/.claude state file"


def test_a_cap_the_gate_wrote_is_read_and_an_expired_one_is_not(tmp_path):
    """The gate writes the same shape (``accounts.rs`` ``mark_capped_in``). MUTATION: ignore the expiry in ``_caps_in`` -> red."""
    path = _accounts_file(tmp_path, "a", "b", "c")
    signin.caps_path().write_text(json.dumps({"capped_until": {"b": 9e18, "c": 5, "x": "soon"}}))
    assert signin.order(path) == ["a", "c", "default"]
    assert signin.order(path, include_capped=True) == ["a", "b", "c", "default"]
    signin.caps_path().write_text("not json")
    assert signin.order(path) == ["a", "b", "c", "default"], "an unreadable caps file caps nobody"


def test_writing_a_cap_keeps_the_others_and_drops_expired_ones(tmp_path):
    """MUTATION: write only the new cap (no read-modify-write) -> "b" is lost, red."""
    signin.caps_path().write_text(json.dumps({"capped_until": {"b": 9e18, "old": 1}}))
    signin.mark_capped("a")
    assert set(json.loads(signin.caps_path().read_text())["capped_until"]) == {"a", "b"}


def _mark_many(args):
    caps, prefix, n = args
    import os as _os
    _os.environ["CLAUDE_TAB_CAPS_PATH"] = caps
    from claude_tab import signin as s
    for i in range(n):
        s.mark_capped(f"{prefix}{i}")


def test_two_apps_capping_at_once_lose_no_cap(tmp_path):
    """Several processes (PrinterPilot, another app, the gate) write at once. MUTATION: drop the ``flock`` -> caps are
    lost to a read-modify-write race, red (measured: see the commit)."""
    import multiprocessing as mp
    caps = str(signin.caps_path())
    with mp.get_context("spawn").Pool(6) as pool:
        pool.map(_mark_many, [(caps, f"p{k}-", 25) for k in range(6)])
    got = json.loads(signin.caps_path().read_text())["capped_until"]
    assert len(got) == 150, f"{150 - len(got)} caps lost"


def test_an_unwritable_caps_file_still_caps_here_and_says_so(tmp_path, monkeypatch, caplog):
    """MUTATION: let the OSError escape ``mark_capped`` -> the switch itself fails, red."""
    monkeypatch.setenv(signin.CAPS_ENV, str(tmp_path / "not-a-dir" / "caps.json"))
    (tmp_path / "not-a-dir").write_text("a file, so nothing can be made under it")
    path = _accounts_file(tmp_path, "a", "b")
    signin.mark_capped("a")
    assert signin.order(path) == ["b", "default"]
    assert "could not share the cap" in caplog.text


def test_next_account_is_the_one_switch_and_shares_the_cap(tmp_path):
    """MUTATION: skip ``mark_capped`` in ``next_account`` -> the other app never hears of the cap, red. Return ``current``
    -> no switch, red. Drop the token check -> "c" (no token) is chosen, red."""
    path = _accounts_file(tmp_path, "a", "c", "b")
    tokens = {"a": "tok-a", "b": "tok-b"}.get
    assert signin.next_account("a", path=path, token_reader=tokens, mark=False) == "b"
    assert signin.read_caps() == {}, "mark=False only asks"
    assert signin.next_account("a", path=path, token_reader=tokens) == "b"
    assert set(signin.read_caps()) == {"a"}
    signin.reset()
    assert signin.next_account("b", path=path, token_reader=tokens) == "default"
    assert signin.next_account("default", path=path, token_reader=tokens) is None
    assert set(signin.read_caps()) == {"a", "b", "default"}


def test_both_apps_tabs_switch_through_the_engine_not_their_own_copy():
    """A GUARD: neither app's chat session may grow its own "next account" loop again (PrinterPilot ``chat/session.py`` and
    another app ``chat.py`` each had one until then). PrinterPilot's subclass must not override the switch."""
    from printerpilot_hub.chat.session import ClaudeSession
    from claude_tab import session as engine
    assert ClaudeSession.next_account is engine.ClaudeSession.next_account
    assert ClaudeSession.account_lapsed is engine.ClaudeSession.account_lapsed
    src = (HUB / "printerpilot_hub" / "chat" / "session.py").read_text()
    assert "mark_capped" not in src and "account_order()" not in src


def test_the_gate_reads_and_writes_the_same_caps_file():
    """The name and the variable are the gate's too. MUTATION: rename either side -> red."""
    src = (HUB / "gate" / "src" / "accounts.rs").read_text()
    assert f'"{signin.CAPS_NAME}"' in src and f'"{signin.CAPS_ENV}"' in src


def _gate_with_shared_caps():
    import os
    import subprocess
    for p in (os.environ.get("PRINTERPILOT_GATE_TEST_BIN"), HUB / "gate/target/release/printerpilot-gate"):
        if p and Path(p).is_file():
            try:
                out = subprocess.run([str(p), "self-test"], capture_output=True, text=True, timeout=30).stdout
                if "shared_caps" in json.loads(out.strip().splitlines()[-1]).get("features", []):
                    return Path(p)
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                pass
    return None


@pytest.mark.skipif(_gate_with_shared_caps() is None, reason="no printerpilot-gate build with shared_caps "
                    "(PRINTERPILOT_GATE_TEST_BIN, or cargo build --release in hub/gate)")
def test_a_cap_from_python_reaches_the_real_gate_and_back(tmp_path):
    """The REAL binary and this module on one file, both ways. MUTATION: point either side at another file, or drop the
    caps from the gate's order -> red."""
    import os
    import subprocess
    gate = _gate_with_shared_caps()
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "owlka_claude_accounts.json").write_text(
        json.dumps({"accounts": [{"id": "a"}, {"id": "b"}], "active_id": "a"}))
    env = dict(os.environ, HOME=str(home), CLAUDE_TAB_CAPS_PATH=str(signin.caps_path()))

    def gate_order(*extra):
        r = subprocess.run([str(gate), "accounts", *extra], capture_output=True, text=True, timeout=30, env=env)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)["order"]
    assert gate_order() == ["a", "b", "default"]
    signin.mark_capped("a")                               # an app hit a's limit
    assert gate_order() == ["b", "default"], "the gate skips the account the app capped"
    gate_order("--mark-capped", "b")                      # the gate's reviewer hit b's limit
    signin.reset()
    assert set(signin.read_caps()) == {"a", "b"}
    assert signin.order(str(home / ".claude" / "owlka_claude_accounts.json")) == ["default"]


async def test_the_engine_switch_is_what_sample_app_gets(tmp_path):
    """Another app's tab uses the ENGINE's ``is_exhausted`` / ``next_account`` as they are (it only says accounts apply and
    where they are). MUTATION: drop ``account_lapsed`` from the engine's ``is_exhausted`` -> a lapsed login steps the model
    down instead of switching account, red. Drop the shared mark -> the gate never hears of the cap, red."""
    from claude_tab import session as engine
    path = _accounts_file(tmp_path, "a", "b")

    class Tab(engine.ClaudeSession):
        def accounts_in_play(self):
            return True

        def account_file(self):
            return path

        def account_token_reader(self):
            return {"a": "tok-a", "b": "tok-b"}.get
    s = Tab.__new__(Tab)
    s.account = s.first_account()
    assert s.account == "a"
    assert s.is_exhausted("Not logged in · Please run /login")
    assert await s.next_account() and s.account == "b"
    assert set(signin.read_caps()) == {"a"}
    assert await s.next_account() and s.account == "default"
    assert not await s.next_account()
    assert not s.is_exhausted("Not logged in · Please run /login"), "no account left: not a reason to switch"


def test_the_tool_gap_list_is_what_both_apps_allow():
    """MUTATION: drop an added tool from BUILTIN_TOOLS -> red; allow a left-out one (a worktree, a
    cron that dies with the idle session) -> red."""
    from claude_tab import session as engine
    from printerpilot_hub.chat.session import allowed_tools
    pp = allowed_tools().split(",")
    for t in engine.APP_TOOLS_ADDED:
        assert t in engine.BUILTIN_TOOLS and t in pp, t
    for t in engine.APP_TOOLS_LEFT_OUT:
        assert t not in engine.BUILTIN_TOOLS and t not in pp, t
