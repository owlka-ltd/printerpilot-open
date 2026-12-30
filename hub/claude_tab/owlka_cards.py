"""The app's side of "cards go to Owlka".

There is ONE card system, Owlka's. The gate binary posts a card to Owlka's local card server and holds the step until the user
answers or its hook budget runs out (`hub/gate/src/owlka.rs`). Everything that happens AFTER that budget is here:

  * the OUTBOX: a card the gate could not post (Owlka closed, restarting) is retried until Owlka takes it;
  * the WATCH: every card that reached Owlka is followed with `GET /ask/<id>` (as devd does);
  * a LATE APPROVE starts a resume turn naming the exact step; the gate's claim at the top of every call spends the
    approval when it re-runs (Owlka's own `/ask/claim-approval`, so the unconsumed-approval alarm still applies);
  * the WATCHDOG: approved, resumed, and still not run -> "Approved but not run" in the chat, with a Retry button;
  * a DECLINE, a paused Owlka (kill switch) and Owlka's cards switched off are each said in the chat, once;
  * The STATUS: the one-line "waiting for the user in Owlka" the phone shows, including "not sent to Owlka yet".

The app shows no card and records no answer of its own. Nothing here approves anything: an approval only exists in Owlka's
store, and only the gate spends it.

FILES (one conversation's gate folder, written atomically, read by both sides):
  asks/<ask_id>.json        the gate's record of a card Owlka took (state pending, then "ran" once the step ran);
  asks/<ask_id>.app.json    THIS module's own progress for it (answer seen, resume started, notes said), kept apart so
                            the gate's "ran" can never be overwritten by the app;
  outbox/<id>.json          a whole card body, not yet taken by Owlka;
  notes/<id>.json           something to say once.

THREAT MODEL: accidents (a card lost, a step run twice, a wait nobody can see). The token is Owlka's own file, read as
Owlka's hook reads it.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("claude_tab.owlka_cards")

DEFAULT_URL = "http://127.0.0.1:8097"
URL_ENV = "OWLKA_ASK_URL"                 # test seam (the gate reads the same one): a loopback address only
TOKEN_ENV = "OWLKA_ASK_TOKEN"             # Owlka's own hook-side seam
TOKEN_FILE_ENV = "OWLKA_ASK_TOKEN_FILE"
TOKEN_HEADER = "X-Owlka-Ask-Token"
WATCH_EVERY_S = 15.0                      # devd polls Owlka every 15 s too
AFTER_HOLD_S = 5.0                        # after the gate's hold could have ended, before a late answer is acted on
RESUME_GRACE_S = 10 * 60                  # a resume turn that has not run the step after this is "approved but not run"

PENDING, APPROVED, DECLINED, RAN, LAPSED = "pending", "approved", "declined", "ran", "lapsed"


# ---------------------------------------------------------------- Owlka's card server
class CardRejected(OSError):
    """Owlka was reached and refused THIS card for good (a malformed body: 400, 413, 422). Sending it again cannot work,
    so it must not hold up the cards behind it. Every other failure (unreachable, 401 token, 5xx) is worth retrying."""


REJECTED_CODES = (400, 413, 422)


def default_token_file() -> Path:
    return Path.home() / "Library" / "Application Support" / "Owlka" / "owlka-ask-server-token.json"


def _loopback(url: str) -> str | None:
    u = str(url or "").strip().rstrip("/")
    for host in ("http://127.0.0.1:", "http://localhost:"):
        if u.startswith(host) and u[len(host):].isdigit():
            return u
    return None


class Owlka:
    """Owlka's card server: ``POST /ask`` and ``GET /ask/<id>``, with the token header. Short timeouts: a card server
    that does not answer is "Owlka could not be reached", never a hung app."""

    def __init__(self, url: str | None = None, token: str | None = None, timeout: float = 8.0) -> None:
        port = os.environ.get("OWLKA_RUST_ASK_PORT", "").strip()
        self.url = (_loopback(url or "") or _loopback(os.environ.get(URL_ENV, ""))
                    or (f"http://127.0.0.1:{port}" if port.isdigit() else DEFAULT_URL))
        self._token = token
        self.timeout = timeout

    def token(self) -> str | None:
        if self._token:
            return self._token
        t = os.environ.get(TOKEN_ENV, "").strip()
        if t:
            return t
        try:
            f = Path(os.environ.get(TOKEN_FILE_ENV) or default_token_file())
            return f.read_text(encoding="utf-8").strip().strip('"') or None
        except OSError:
            return None

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        token = self.token()
        if not token:
            raise OSError("Owlka's card server token could not be read")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header(TOKEN_HEADER, token)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    def post_ask(self, body: dict[str, Any]) -> dict[str, Any]:
        """-> Owlka's answer (`ok`, `ask_id`, `created`). Raises OSError when it cannot be reached or did not take it."""
        try:
            code, v = self._call("POST", "/ask", body)
        except (OSError, ValueError) as e:
            raise OSError(f"could not reach Owlka ({type(e).__name__})") from e
        if code in REJECTED_CODES:
            raise CardRejected(f"Owlka refused the card ({code}: {v.get('error') or ''})")
        if code != 200 or v.get("ok") is not True or not str(v.get("ask_id") or "").strip():
            raise OSError(f"Owlka did not take the card ({code}: {v.get('error') or ''})")
        return v

    def get_ask(self, ask_id: str) -> dict[str, Any] | None:
        """-> the ask's envelope, None when Owlka says it does not have it. Raises OSError when it cannot be reached."""
        try:
            code, v = self._call("GET", "/ask/" + ask_id)
        except (OSError, ValueError) as e:
            raise OSError(f"could not reach Owlka ({type(e).__name__})") from e
        if code == 404:
            return None
        if code != 200:
            raise OSError(f"Owlka answered {code}")
        a = v.get("ask") if isinstance(v.get("ask"), dict) else v
        return a if isinstance(a, dict) else None


def verdict(env: dict[str, Any]) -> str:
    """PENDING / APPROVED / DECLINED / LAPSED from Owlka's envelope: the answered option's ROLE decides (Owlka's
    `ledger_answer_record` rule). Anything it cannot read as a decision is PENDING, never an approval."""
    state = str(env.get("state") or "")
    ans = env.get("answered") if isinstance(env.get("answered"), dict) else {}
    num = ans.get("option")
    if num is not None:
        for o in env.get("options") or []:
            if isinstance(o, dict) and o.get("number") == num:
                role = str(o.get("role") or "").lower()
                if role in ("approve", "approve_always"):
                    return APPROVED
                if role in ("deny", "decline"):
                    return DECLINED
        return PENDING
    if state in ("expired", "lapsed") or (env.get("resolved") and state != "pending"):
        return LAPSED
    return PENDING


# ---------------------------------------------------------------- the folder
def _read(p: Path) -> dict[str, Any] | None:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def _write(p: Path, v: dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(json.dumps(v, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _safe(ask_id: str) -> bool:
    return bool(ask_id) and len(ask_id) <= 80 and all(c.isalnum() or c in "-_" for c in ask_id)


def asks(d: Path) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Every card this conversation has in Owlka: (the gate's record, this module's progress), oldest first."""
    out = []
    folder = Path(d) / "asks"
    for p in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if p.name.endswith(".app.json"):
            continue
        rec = _read(p)
        if rec and _safe(str(rec.get("ask_id") or "")):
            out.append((rec, _read(folder / f"{rec['ask_id']}.app.json") or {}))
    return sorted(out, key=lambda x: float(x[0].get("created") or 0))


def progress(d: Path, ask_id: str, **kv: Any) -> dict[str, Any]:
    p = Path(d) / "asks" / f"{ask_id}.app.json"
    v = _read(p) or {}
    v.update(kv)
    _write(p, v)
    return v


def outbox(d: Path) -> list[dict[str, Any]]:
    folder = Path(d) / "outbox"
    rows = [r for r in (_read(p) for p in sorted(folder.glob("*.json"))) if r] if folder.is_dir() else []
    return sorted(rows, key=lambda r: float(r.get("created") or 0))


def record_posted(d: Path, ask_id: str, meta: dict[str, Any]) -> None:
    """A card this module posted (from the outbox, or `ask_in_owlka`): the same record the gate writes."""
    if not _safe(ask_id):
        return
    p = Path(d) / "asks" / f"{ask_id}.json"
    if _read(p) is not None:
        return                                          # Owlka folded it onto a card already watched here
    rec = {k: v for k, v in meta.items() if k not in ("body", "id", "delivered")}
    rec.update({"ask_id": ask_id, "delivered": True, "state": PENDING, "hold_until": 0})
    _write(p, rec)


def drain_outbox(d: Path, owlka: Owlka) -> int:
    """Post every card the gate could not. -> how many Owlka took. A card stays until Owlka takes it, EXCEPT one Owlka
    refuses for good (`CardRejected`): that one is moved to `outbox/failed/`, said in the chat once (a `rejected` note),
    and the cards behind it carry on. One bad card must never hold up the rest."""
    n = 0
    for row in outbox(d):
        body = row.get("body")
        src = Path(d) / "outbox" / f"{row.get('id')}.json"
        if not isinstance(body, dict):
            _fail(d, src, row, "the saved card could not be read")
            continue
        try:
            v = owlka.post_ask(body)
        except CardRejected as e:
            log.warning("Owlka refused a saved card for good; moving on (%s)", e)
            _fail(d, src, row, str(e))
            continue
        except OSError as e:
            log.info("an Owlka card is still waiting to be sent (%s)", e)
            break                                       # Owlka is down: the rest wait for the next round
        record_posted(d, str(v["ask_id"]), row)
        (Path(d) / "outbox" / f"{row.get('id')}.json").unlink(missing_ok=True)
        n += 1
    return n


def _fail(d: Path, src: Path, row: dict[str, Any], why: str) -> None:
    """Out of the outbox (kept under `outbox/failed/` as evidence) and one `rejected` note for the chat."""
    failed = Path(d) / "outbox" / "failed"
    failed.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, failed / src.name)
    except OSError:
        src.unlink(missing_ok=True)
    meta = {k: v for k, v in row.items() if k != "body"}
    nid = f"n-{int(time.time())}-{os.urandom(4).hex()}"
    _write(Path(d) / "notes" / f"{nid}.json", {**meta, "id": nid, "event": "rejected", "why": why[:300]})


def notes(d: Path) -> list[tuple[Path, dict[str, Any]]]:
    folder = Path(d) / "notes"
    return [(p, r) for p, r in ((p, _read(p)) for p in sorted(folder.glob("*.json"))) if r] if folder.is_dir() else []


def waiting(d: Path) -> list[dict[str, Any]]:
    """What the phone shows as one line: every card still waiting for the user, and every one not yet sent to Owlka."""
    out: list[dict[str, Any]] = []
    for rec, prog in asks(d):
        if rec.get("state") == PENDING and prog.get("verdict") in (None, PENDING):
            out.append({"id": rec["ask_id"], "title": title_of(rec), "delivered": True})
    for row in outbox(d):
        out.append({"id": str(row.get("id") or ""), "title": title_of(row), "delivered": False})
    return out


def title_of(rec: dict[str, Any]) -> str:
    t = str(rec.get("title") or "").strip()
    return (t or str(rec.get("step") or "one step").strip())[:200]


def step_text(rec: dict[str, Any]) -> str:
    """The exact step, as the agent must re-run it: a shell command verbatim, or the tool and its input."""
    inp = rec.get("tool_input") if isinstance(rec.get("tool_input"), dict) else {}
    if rec.get("tool") == "Bash" and isinstance(inp.get("command"), str):
        return inp["command"]
    return f"{rec.get('tool')} {json.dumps(inp, sort_keys=True)}"


# ---------------------------------------------------------------- one round for one conversation
class Actions:
    """What a round may do to the conversation, supplied by the service: say something in the chat once, and start a
    resume turn (-> True if it started, False if the conversation cannot take one right now)."""

    def __init__(self, say: Callable[[str, dict[str, Any]], None], resume: Callable[[str], bool],
                 resume_running: Callable[[], bool], owner: str = "the owner", person: str = "the customer") -> None:
        self.say, self.resume, self.resume_running = say, resume, resume_running
        self.owner, self.person = owner, person


def resume_text(rec: dict[str, Any], owner: str) -> str:
    return (f"[Owlka] {owner} approved this step in Owlka. Run exactly this now, unchanged, then carry on with what you "
            f"were doing and say how it went:\n{step_text(rec)}")


def retry_text(rec: dict[str, Any], owner: str) -> str:
    return f"Please run the step {owner} approved in Owlka, exactly as approved: {step_text(rec)}"


def note_payload(event: str, rec: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"kind": "owlka", "event": event, "ask_id": str(rec.get("ask_id") or rec.get("id") or ""),
            "step": step_text(rec)[:2000], **extra}


def round_for(d: Path, owlka: Owlka, act: Actions, now: float | None = None) -> None:
    """One watch round for one conversation's gate folder. Safe to run any number of times: each thing it says or
    starts is recorded first (`progress`), so a restart never says it twice."""
    now = time.time() if now is None else now
    d = Path(d)
    for p, note in notes(d):
        ev = str(note.get("event") or "")
        if ev == "paused":
            act.say(f"Owlka's approvals are paused (its kill switch is on), so this needs {act.owner} and was not "
                    f"sent to him: {title_of(note)}", note_payload("paused", note))
        elif ev == "rejected":
            act.say(f"Owlka would not take this card, so it did not reach {act.owner} and the step did not run: "
                    f"{title_of(note)}. Ask again if it is still needed.", note_payload("rejected", note))
        elif ev == "cards_off":
            act.say(f"Owlka's cards are switched off on this Mac, so this needs {act.owner} and could not be sent to "
                    f"him: {title_of(note)}", note_payload("cards_off", note))
        p.unlink(missing_ok=True)
    drain_outbox(d, owlka)
    for rec, prog in asks(d):
        aid = rec["ask_id"]
        if rec.get("state") == RAN or prog.get("done"):
            continue
        v = prog.get("verdict") or PENDING
        if v == PENDING:
            if now < float(rec.get("hold_until") or 0) + AFTER_HOLD_S:
                continue                                # the gate's own hold may still catch the answer in place
            try:
                env = owlka.get_ask(aid)
            except OSError as e:
                log.info("could not read an Owlka card (%s)", e)
                return                                  # Owlka down: nothing else this round
            v = LAPSED if env is None else verdict(env)
            if v == PENDING:
                continue
            prog = progress(d, aid, verdict=v, answered_seen=now)
        if v == DECLINED:
            act.say(f"{act.owner} declined this in Owlka, so it was not run: {title_of(rec)}", note_payload("declined", rec))
            progress(d, aid, done=True)
        elif v == LAPSED:
            act.say(f"Owlka closed this card without an answer, so it was not run: {title_of(rec)}",
                    note_payload("lapsed", rec))
            progress(d, aid, done=True)
        elif v == APPROVED:
            if not prog.get("resume_started"):
                if act.resume(resume_text(rec, act.owner)):
                    act.say(f"{act.owner} approved this in Owlka, so it is running now: {title_of(rec)}",
                            note_payload("approved", rec))
                    progress(d, aid, resume_started=now)
                continue
            started = float(prog["resume_started"])
            if act.resume_running() and now - started < RESUME_GRACE_S:
                continue
            if now - started < 2.0:
                continue
            act.say(f"{act.owner} approved this in Owlka, but it has not run yet: {title_of(rec)}",
                    note_payload("approved_not_run", rec, retry_text=retry_text(rec, act.owner)))
            progress(d, aid, done=True, not_run_said=now)


def post_refusal(d: Path, card_id: str, why: str, owlka: Owlka) -> tuple[str, str]:
    """``ask_in_owlka``: the agent puts a step Owlka's reviewer refused to the user. The card is the one the gate built for that
    refusal (one builder), marked as the agent's own request (Owlka's `agent_requested_decision`: an approval of it is good
    for one run). -> ("sent" | "outbox" | "rejected" | "missing", ask id or outbox id)."""
    from .gate import find_card
    card = find_card(Path(d), card_id)
    body = card.get("owlka_body") if card else None
    if not isinstance(body, dict):
        return "missing", ""
    body = dict(body)
    body["agent_requested_decision"] = True
    if why.strip():
        body["investigator_agent_reason"] = why.strip()[:500]
        body["investigator_agent_reason_source"] = "decision_request"
    meta = {"tool": card.get("tool"), "tool_input": card.get("tool_input"), "gate_key": body.get("gate_key"),
            "title": str((card.get("card") or {}).get("headline") or "").strip()[:200],
            "step": step_text(card)[:300], "conversation_id": body.get("conversation_id"), "created": time.time()}
    try:
        v = owlka.post_ask(body)
    except CardRejected:
        return "rejected", ""
    except OSError:
        oid = f"ob-{int(time.time())}-{os.urandom(4).hex()}"
        _write(Path(d) / "outbox" / f"{oid}.json", {**meta, "id": oid, "body": body, "delivered": False})
        return "outbox", oid
    record_posted(Path(d), str(v["ask_id"]), meta)
    return "sent", str(v["ask_id"])
