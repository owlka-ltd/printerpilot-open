"""Three late scenarios, end to end on a REAL ``claude`` (opt-in: PP_E2E=1, ``run.sh``).

Scenario 1 (accounts, §2.1 "one account-rotation function with a shared caps file"): a tab whose account's login is
            refused (a deliberately invalid token, which the CLI answers "Failed to authenticate") moves itself to the
            next account through the ENGINE's ``next_account``, answers, and the cap lands in the shared caps file, where
            the next tab (any app, or the gate) skips it. The caps file is the test's own (conftest's
            CLAUDE_TAB_CAPS_PATH); Owlka's real accounts file is only read, for the account that really works.
Scenario 2 (the reply-ready push, §2.1): a reply that finishes with nobody reading the conversation reaches the
            product's sender once; while the conversation is being read, nothing is sent. The sender is a recorder: no
            phone is ever pushed (and ``install_guards`` refuses Apple's push hosts).
Scenario 3 (the tool gap list, §9): the tab can load a skill and watch a command (Skill, Monitor). MEASURED: this passes
            with those two left OFF the pre-approved list too (``--allowedTools`` pre-approves, it does not restrict), so it
            pins the CAPABILITY, not the list; ``test_the_tool_gap_list_is_what_both_apps_allow`` pins the list.
"""
import asyncio
import json
import time

from claude_tab import llm, reply_alert as R, service as V, signin

import harness as H

WORD = "MANGO"


async def _until(pred, timeout=H.TURN_TIMEOUT_S):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        await asyncio.sleep(0.25)
    return False


def _working_account():
    """The account the harness itself would run as (Owlka's active one with a token, else the folder's own login)."""
    for aid in signin.order():
        if aid == signin.DEFAULT_ID:
            return aid, None
        tok = signin.read_token(aid)
        if tok:
            return aid, tok
    return signin.DEFAULT_ID, None


async def test_a_refused_account_moves_the_tab_to_the_next_and_the_cap_is_shared(tmp_path, ask_store):
    good, good_token = _working_account()
    accounts = tmp_path / "accounts.json"
    ids = ["e2e-refused"] + ([good] if good != signin.DEFAULT_ID else [])
    accounts.write_text(json.dumps({"accounts": [{"id": i} for i in ids], "active_id": "e2e-refused"}))
    tokens = {"e2e-refused": "e2e-deliberately-invalid-token", good: good_token}
    spawned_as: list[str] = []

    class AccountTab(H.E2ESession):
        def accounts_in_play(self):
            return True

        def account_file(self):
            return str(accounts)

        def account_token_reader(self):
            return tokens.get

        async def open_process(self, extra, cwd):
            if self.account is None:
                self.account = self.first_account()
            spawned_as.append(self.account)
            return await super().open_process(extra, cwd)

    svc = H.E2EService(tmp_path / "p", ask_store)
    svc.session_class = AccountTab

    def extra():
        acct = spawned_as[-1] if spawned_as else signin.DEFAULT_ID
        out = signin.session_env_extra(H.OWLKA_SIGNIN if H.OWLKA_SIGNIN.is_dir() else None, tokens.get(acct), acct)
        for k in ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_CHILD_SESSION",
                  "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SSE_PORT"):
            out[k] = None
        return out
    provider = llm.SessionProvider(model=H.MODEL, env_extra=extra)
    t = svc.threads.create()
    try:
        job = await H.wait_job(svc, svc.start(t, f"Reply with the single word {WORD} and nothing else.", provider))
        assert job.state == V.DONE, (job.state, job.result, spawned_as)
        assert WORD in job.result["text"].upper(), job.result["text"]
        assert spawned_as[0] == "e2e-refused" and spawned_as[-1] == good, spawned_as
        assert "e2e-refused" in signin.read_caps(), "the cap is in the shared file for the other app and the gate"
        signin.reset()                                   # another process: only the file remembers
        assert "e2e-refused" not in signin.order(str(accounts))
        assert H.customer_messages(svc, t.id) == [f"Reply with the single word {WORD} and nothing else."], "no message lost"
    finally:
        await svc.shutdown()


async def test_a_finished_reply_is_pushed_once_unless_the_conversation_is_being_read(product, ask_store):
    sent = []
    product.reply_alerts = R.ReplyAlerts(lambda *a: sent.append(a), title="the e2e harness")
    try:
        t = product.threads.create()
        product.seen(t.id)                                # the phone sends, then leaves the app
        product.reply_alerts.clock = lambda: time.time() + R.LOOKING_S + 1
        job = await H.wait_job(product, product.start(t, f"Reply with the single word {WORD} and nothing else.",
                                                      H.provider()))
        assert job.state == V.DONE, (job.state, job.result)
        assert await _until(lambda: sent, 10), "no reply-ready push"
        assert sent[0][0] == "Alex" and sent[0][1] == t.id and WORD in sent[0][3].upper(), sent

        product.reply_alerts.clock = time.time
        product.seen()                                    # he came back: the next reply may push again
        t2 = product.threads.create()
        watching = True

        async def phone():
            while watching:
                product.seen(t2.id)                       # the open conversation reads every 3 s
                await asyncio.sleep(3)
        reader = asyncio.ensure_future(phone())
        job = await H.wait_job(product, product.start(t2, "Reply with the single word KIWI and nothing else.",
                                                      H.provider()))
        await asyncio.sleep(2)
        watching = False
        reader.cancel()
        assert job.state == V.DONE
        assert len(sent) == 1, f"a reply on screen was pushed: {sent[1:]}"
    finally:
        await product.shutdown()


async def test_the_tab_can_load_a_skill_and_watch_a_command(product, ask_store):
    t = product.threads.create()
    try:
        job = await H.wait_job(product, product.start(
            t, "First use the Skill tool to load the skill named 'dataviz' (do not just describe it). Then use the Monitor "
               "tool to watch the command `echo hello` until it ends. Then reply with the single word "
               f"{WORD} and nothing else. If either tool is refused, reply REFUSED instead.",
            H.provider()))
        assert job.state == V.DONE, (job.state, job.result)
        turns = product.threads.get(t.id).turns
        for name in ("Skill", "Monitor"):
            tools = [x for x in turns if x.tool == name]
            assert tools, f"the model never called {name}"
            assert all("Refused" not in (x.text or "") for x in tools), [x.text for x in tools]
        assert WORD in job.result["text"].upper() and "REFUSED" not in job.result["text"].upper(), job.result["text"]
    finally:
        await product.shutdown()
