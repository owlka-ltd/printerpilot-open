"""The Owlka-parity chat tab, shared by every product: one long-lived Claude Code session per tab, follow-ups written into it, Stop,
resume, the model ladder and account switch, turns the session starts itself, idle and stall handling, Owlka's safety check in
front of every step, and cards that go to the user through Owlka (the app shows none).

Extracted from PrinterPilot's chat (PRs #394, #396-#403) so another app's chat is the same code, not a copy (chat means "exactly
like Owlka"). IT IMPORTS NOTHING FROM ANY PRODUCT. A product subclasses ``session.ClaudeSession`` and ``service.TabService`` and
fills in the seams each documents:

  thread.py   Thread / ThreadStore: the conversation on disk (store folder injected)
  session.py  ClaudeSession: the live process and everything it does
  service.py  TabService, ChatJob, ChatBusy: the conversations, jobs and sessions of one product process
  mcp.py      TurnMcp / SessionMcp: the product's own tools over loopback MCP; ask_in_owlka for a refused step
  gate.py     the safety check's per-conversation folder: brief, refusals, the hook line
  owlka_cards.py  after the gate's hold: the outbox, the watch, the resume turn, the waiting status
  owlka_tasks.py  hand_to_owlka: system work to a visible Owlka tab (POST /task), its outcome said back here
  llm.py      Owlka's subscription-only rules: STRIP_ENV, the model ladder, finding `claude`
  signin.py   THE ONE way to start `claude` signed in: the folder's env, Owlka's accounts in turn, the shared caps file
              and the one account switch, ``next_account`` (stdlib only)
  reply_alert.py  the reply-ready push: once per unread state, never for a conversation on screen (product supplies the sender)
  tools.py    a small tool registry for a product that has none of its own
  osops.py    the few OS calls, replaceable (PrinterPilot installs its Windows-aware layer)

PrinterPilot: ``printerpilot_hub/chat/{session,runner,thread}.py``, ``mcp_turn.py``, ``chat_gate.py``. Another app: its own code.
Pinned by ``hub/tests/test_claude_tab_engine.py`` (no product at all) and PrinterPilot's chat tests.
"""

# Goes UP by one whenever a name a product may use is ADDED; a name is never removed while a product uses it. Another app imports this engine from the live hub checkout, so
# it checks the version it needs in its own tests (never at start-up: a refusal there would turn a PrinterPilot deploy into another app outage). 1 = ``signin`` and
# ``HaikuTitler(accounts=)``; 2 = ``HaikuTitler(accounts=)`` may be a callable; 3 = ``hand_to_owlka``: ``TurnMcp.hand_off_cwd`` / ``may_hand_off`` / ``attachment_path`` /
# ``system_work_note``, ``owlka_tasks``, ``gate.allow_hand_off``; 4 = ``reply_alert.ReplyAlerts`` + ``TabService.reply_alerts`` / ``seen`` / ``reply_person``, the shared
# account switch (``ClaudeSession.accounts_in_play`` / ``account_file`` / ``account_token_reader`` / ``first_account`` / ``account_lapsed``, ``signin.next_account``) and the
# shared caps file (``signin.caps_path``).
API_VERSION = 4
