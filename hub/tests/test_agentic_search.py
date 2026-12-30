"""Agentic AI search: the loop, the streaming, the final pick, and the politeness towards the sites. No network, no Claude.

Every test that pins behaviour names the MUTATION that must turn it red. The table of results is in the commit message.
"""
import asyncio
import json

import pytest

from ask_helpers import SeqProvider, install
from search_index_helpers import item
from printerpilot_hub.ask import agentic as ag
from printerpilot_hub.search_index import live
from printerpilot_hub.server import CTX
from test_slicer_server import hub                           # noqa: F401  (hub is a fixture)


# ------------------------------------------------------------------------------------------------ fakes
def mk(source, n, title, **kw):
    return item(str(n), title, source=source, **kw)


class Router:
    """A model that answers each STEP of the loop from a script, and records what it was sent."""

    def __init__(self, plan=("flexi dragon", "articulated dragon"), judge=None, refine=(), conclude=None, conclude_error=None):
        self.plan_q, self.refine_q, self.conclude_out, self.conclude_error = list(plan), list(refine), conclude, conclude_error
        self.judge_fn = judge or (lambda r: {"good": [{"id": x["id"], "score": 5, "reason": "dragon"} for x in r if "dragon" in x["title"].lower()]})
        self.calls = []

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        u = json.loads(user)
        if schema is ag.PLAN_SCHEMA:
            self.calls.append(("plan", u))
            return {"queries": self.plan_q}
        if schema is ag.JUDGE_SCHEMA:
            self.calls.append(("judge", u))
            return self.judge_fn(u["results"])
        if schema is ag.REFINE_SCHEMA:
            self.calls.append(("refine", u))
            return {"queries": self.refine_q.pop(0) if self.refine_q else []}
        if schema is ag.CONCLUDE_SCHEMA:
            self.calls.append(("conclude", u))
            if self.conclude_error:
                raise self.conclude_error
            return self.conclude_out(u["finds"]) if callable(self.conclude_out) else (self.conclude_out or
                {"overview": "o", "nothing_good": False, "picks": [{"id": f["id"], "reason": "best"} for f in u["finds"]]})
        raise AssertionError("unexpected schema")

    def n(self, kind):
        return sum(1 for k, _ in self.calls if k == kind)


class FakeSite:
    def __init__(self, name, by_query=None, default=(), gate_after=None, error=None):
        self.name, self.by_query, self.default, self.gate_after, self.error = name, by_query or {}, list(default), gate_after, error
        self.calls, self.finished, self.gate, self.closed, self.cancelled = [], [], asyncio.Event(), False, False

    async def search(self, query, limit=40):
        self.calls.append(query)
        if self.error:
            raise self.error
        if self.gate_after is not None and len(self.calls) > self.gate_after:
            try:
                await self.gate.wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        self.finished.append(query)
        return list(self.by_query.get(query, self.default))

    async def close(self):
        self.closed = True


async def collect(gen):
    return [e async for e in gen]


def types(evs):
    return [e["type"] for e in evs]


DRAGONS_P = [mk("printables", 1, "Flexi Dragon"), mk("printables", 2, "Dragon Egg"), mk("printables", 3, "Vase")]
DRAGONS_M = [mk("makerworld", 11, "Articulated Dragon"), mk("makerworld", 12, "Gear")]


# ------------------------------------------------------------------------------------------------ the model decides
async def test_the_model_plans_queries_and_the_sentence_itself_is_never_searched():
    """MUTATION: search the description instead of the planned queries and `calls` holds the sentence."""
    site = FakeSite("printables", default=DRAGONS_P)
    sentence = "I want a cool bendy dragon for my desk please"
    await collect(ag.search(Router(), sentence, {"printables": site}))
    assert site.calls == ["flexi dragon", "articulated dragon"] and sentence not in site.calls


async def test_planned_queries_are_cleaned_deduplicated_and_capped():
    """MUTATION: drop the dedupe or the [:n] cut in `_queries`."""
    qs = ag._queries(["Flexi Dragon!!", "flexi   dragon", "", 5, "a b c d e f g h", "x", "y", "z", "w"], {"x"}, 4)
    assert qs == ["Flexi Dragon", "a b c d e f", "y", "z"]


# ------------------------------------------------------------------------------------------------ STREAMING
async def test_a_good_find_arrives_before_the_second_search_has_finished():
    """THE POINT OF THE DESIGN. Search 2 is held shut; the first find must already have been delivered.
    MUTATION: gather every search before judging/yielding (non-streaming) and this never reaches its first find: it times out."""
    site = FakeSite("printables", default=DRAGONS_P, gate_after=1)
    gen = ag.search(Router(), "dragon", {"printables": site})
    seen = []

    async def until_first_find():
        async for ev in gen:
            seen.append(ev)
            if ev["type"] == "find":
                return ev

    first = await asyncio.wait_for(until_first_find(), 5)
    assert first["still_looking"] is True and first["item"]["title"] == "Flexi Dragon"
    assert site.finished == ["flexi dragon"] and not site.gate.is_set()       # search 2 started, NOT finished
    assert "summary" not in types(seen)
    site.gate.set()
    rest = await asyncio.wait_for(collect(gen), 5)
    assert types(rest)[-2:] == ["summary", "done"]
    assert [e["still_looking"] for e in seen + rest if e["type"] in ("summary", "done")] == [False, False]


async def test_events_say_still_looking_until_the_summary():
    """MUTATION: set still_looking False on `find` or True on `summary`."""
    evs = await collect(ag.search(Router(), "dragon", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    for e in evs:
        assert e["still_looking"] is (e["type"] not in ("concluding", "summary", "done"))
    assert types(evs)[0] == "started"


# ------------------------------------------------------------------------------------------------ judging
async def test_the_model_cannot_invent_a_design_and_a_low_score_is_not_a_find():
    """MUTATION: drop the `k not in by_key` check (ghost shown) or the MIN_GOOD_SCORE test (the 2 shown)."""
    r = Router(plan=("q",), judge=lambda res: {"good": [
        {"id": "printables:999", "score": 5, "reason": "invented"}, {"id": res[0]["id"], "score": 2, "reason": "meh"},
        {"id": res[1]["id"], "score": 4, "reason": "good"}, {"id": res[1]["id"], "score": 5, "reason": "again"}]})
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    finds = [e for e in evs if e["type"] == "find"]
    assert [f["item"]["id"] for f in finds] == ["printables:2"] and finds[0]["item"]["title"] == "Dragon Egg"    # the site's title


async def test_a_result_already_judged_is_not_judged_again_and_only_the_listing_is_sent():
    """MUTATION: drop `run.seen` filtering and the second search re-sends Flexi Dragon; add `description`/`url` to the view and the key set changes."""
    r = Router(plan=("a", "b"))
    site = FakeSite("printables", by_query={"a": DRAGONS_P, "b": DRAGONS_P + [mk("printables", 4, "Dragon Bust")]})
    evs = await collect(ag.search(r, "x", {"printables": site}))
    judged = [[x["id"] for x in u["results"]] for k, u in r.calls if k == "judge"]
    assert judged == [["printables:1", "printables:2", "printables:3"], ["printables:4"]]
    assert set(r.calls[1][1]["results"][0]) == {"id", "title", "by", "summary", "likes", "downloads", "rating"}
    assert [e["new"] for e in evs if e["type"] == "searched"] == [3, 1]


async def test_at_most_forty_results_per_search_are_shown_to_the_model():
    """MUTATION: remove the [:MAX_JUDGE] cut."""
    big = [mk("printables", n, "Dragon %d" % n) for n in range(90)]
    r = Router(plan=("a",))
    await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=big)}))
    assert len(r.calls[1][1]["results"]) == ag.MAX_JUDGE == 40


async def test_a_judge_failure_skips_that_batch_and_says_so_without_ending_the_search():
    class Boom(Router):
        async def complete_json(self, system, user, schema, **kw):
            if schema is ag.JUDGE_SCHEMA and not self.calls_judge:
                self.calls_judge = 1
                raise RuntimeError("model down")
            return await super().complete_json(system, user, schema, **kw)
    r = Boom(plan=("a", "b"))
    r.calls_judge = 0
    site = FakeSite("printables", by_query={"a": DRAGONS_P, "b": [mk("printables", 9, "Dragon X")]})
    evs = await collect(ag.search(r, "x", {"printables": site}))
    assert "warning" in types(evs) and [e["item"]["id"] for e in evs if e["type"] == "find"] == ["printables:9"]
    assert evs[-1]["judge_failures"] == 1


# ------------------------------------------------------------------------------------------------ the allowance runs out mid-run
from datetime import datetime, timezone                                        # noqa: E402
from printerpilot_hub.llm.errors import ProviderError, ProviderExhausted       # noqa: E402

WHEN = datetime(2026, 10, 18, 2, 0, tzinfo=timezone.utc)
SAID_REASON = "Claude has used up this Mac's allowance for now."
SAID_FIX = "It will work again tomorrow at 2am. Tried claude-sonnet-5-5, haiku."


def _gone():
    return ProviderExhausted(SAID_REASON, SAID_FIX, reset_at=WHEN)


class OutOfAllowance(Router):
    """Judges the first `ok` sets normally, then every later judge call (and conclude) raises the provider's exhaustion."""

    def __init__(self, ok=0, exc=None, **kw):
        super().__init__(**kw)
        self.ok, self.exc, self.judge_calls = ok, exc or _gone(), 0

    async def complete_json(self, system, user, schema, **kw):
        if schema is ag.JUDGE_SCHEMA:
            self.judge_calls += 1
            if self.judge_calls > self.ok:
                raise self.exc
        if schema is ag.CONCLUDE_SCHEMA:
            self.calls.append(("conclude", None))
            raise self.exc
        return await super().complete_json(system, user, schema, **kw)


MANY = ("a", "b", "c", "d", "e", "f")


def _many_sites():
    by = {q: [mk("printables", i * 10 + k, f"Dragon {q}{k}") for k in range(2)] for i, q in enumerate(MANY)}
    return FakeSite("printables", by_query=by)


async def test_exhaustion_mid_run_reaches_the_stream_in_the_providers_own_words_with_the_reset_time():
    """MUTATION: catch it with the generic `except Exception` only (delete the ProviderExhausted branch in `search`) and there is no
    `ai_exhausted` event, only the generic warning."""
    evs = await collect(ag.search(OutOfAllowance(ok=1, plan=MANY), "x", {"printables": _many_sites()}))
    (ev,) = [e for e in evs if e["type"] == "ai_exhausted"]
    assert ev["reason"] == SAID_REASON and ev["fix"] == SAID_FIX and ev["reset_at"] == WHEN.isoformat() and ev["still_looking"] is True
    s = next(e for e in evs if e["type"] == "summary")
    assert SAID_REASON in s["overview"] and SAID_FIX in s["overview"]                      # reaches the line the phone shows too
    assert evs[-1]["ai_exhausted"]["fix"] == SAID_FIX and evs[-1]["stopped_because"] == "ai_exhausted"
    assert next(e for e in evs if e["type"] == "concluding")["reason"] == "ai_exhausted"


async def test_exhaustion_stops_the_run_instead_of_judging_or_fetching_every_remaining_set():
    """MUTATION: delete `run.stop = "ai_exhausted"` / the `break` after it and the judge is called for all six sets (judge_calls 6)."""
    r, site = OutOfAllowance(ok=1, plan=MANY), _many_sites()
    evs = await collect(ag.search(r, "x", {"printables": site}))
    assert r.judge_calls == 2                                  # the one that worked and the one that found the allowance gone
    assert len(site.calls) <= 4 < len(MANY)                    # at most the run-ahead the pacing allows; the rest never requested
    assert r.n("refine") == 0 and r.n("conclude") == 0         # no further model calls once it is known to be spent
    assert types(evs).count("searched") == 1                   # the set that could not be judged is not reported as searched


async def test_finds_already_made_survive_exhaustion_and_are_presented():
    """MUTATION: on exhaustion return before building the summary, or drop `run.finds`, and the picks are empty."""
    evs = await collect(ag.search(OutOfAllowance(ok=1, plan=MANY), "x", {"printables": _many_sites()}))
    found = [e["item"]["id"] for e in evs if e["type"] == "find"]
    assert found == ["printables:0", "printables:1"]
    s = next(e for e in evs if e["type"] == "summary")
    assert sorted(p["id"] for p in s["picks"]) == sorted(found) and s["of"] == 2
    assert s["ranked_by"] == "judge_score" and "only what I had checked so far" in s["overview"]
    assert evs[-1]["finds"] == found


async def test_an_unjudged_run_does_not_say_nothing_matched():
    """MUTATION: remove the `run.exhausted` branch so the zero-finds path falls to the old sentence."""
    evs = await collect(ag.search(OutOfAllowance(ok=0, plan=MANY), "x", {"printables": _many_sites()}))
    s = next(e for e in evs if e["type"] == "summary")
    assert s["picks"] == [] and s["ranked_by"] == "none" and s["of"] == 0
    assert "good match" not in s["overview"] and "nothing I found" not in s["overview"]
    assert SAID_REASON in s["overview"] and SAID_FIX in s["overview"] and "cannot tell you whether anything matched" in s["overview"]


async def test_genuinely_nothing_good_still_says_nothing_matched():
    """The old sentence is KEPT for a run that judged everything and found nothing. MUTATION: reword it for every case."""
    r = Router(plan=("a",), judge=lambda res: {"good": []})
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    s = next(e for e in evs if e["type"] == "summary")
    assert "nothing I found was a good match" in s["overview"] and not [e for e in evs if e["type"] == "ai_exhausted"]
    assert evs[-1]["ai_exhausted"] is None


async def test_an_ordinary_judging_failure_is_not_taken_for_exhaustion_even_with_the_same_words():
    """The discrimination is by TYPE, not prose. A plain ProviderError carrying the exhaustion sentence is one flaky call.
    MUTATION: catch `ProviderError` instead of `ProviderExhausted` and the run ends after the first set (judge_calls 1)."""
    r = OutOfAllowance(plan=("a", "b"), exc=ProviderError(SAID_REASON, SAID_FIX))
    r.ok = 0
    site = FakeSite("printables", by_query={"a": DRAGONS_P, "b": [mk("printables", 9, "Dragon X")]})
    evs = await collect(ag.search(r, "x", {"printables": site}))
    assert r.judge_calls == 2 and site.calls == ["a", "b"]                    # the second set was still tried
    assert types(evs).count("warning") == 2 and not [e for e in evs if e["type"] == "ai_exhausted"]
    assert evs[-1]["stopped_because"] != "ai_exhausted" and evs[-1]["ai_exhausted"] is None


async def test_exhaustion_on_the_final_pick_keeps_the_finds_and_says_why_in_the_providers_words():
    """MUTATION: delete the ProviderExhausted branch in `conclude` and the overview blames 'the final pick' without the reset time."""
    r = OutOfAllowance(ok=99, plan=("a",))
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    s = next(e for e in evs if e["type"] == "summary")
    assert s["ranked_by"] == "judge_score" and len(s["picks"]) == 2
    assert SAID_FIX in s["overview"] and evs[-1]["stopped_because"] != "ai_exhausted"


async def test_a_planning_failure_carries_the_providers_fix_line_too():
    """MUTATION: drop `fix` from the plan-failure `error` event and the reset time never reaches the phone."""
    class NoPlan(Router):
        async def complete_json(self, system, user, schema, **kw):
            raise _gone()
    evs = await collect(ag.search(NoPlan(), "x", {"printables": FakeSite("printables")}))
    assert evs[-1] == {"type": "error", "reason": SAID_REASON, "fix": SAID_FIX, "still_looking": False}


# ------------------------------------------------------------------------------------------------ stopping
async def test_stops_at_the_search_budget_and_never_makes_more_requests():
    """MUTATION: remove the `claimed >= max_searches` check in the producer."""
    r = Router(plan=("a", "b", "c", "d"), refine=[["e", "f"]], judge=lambda res: {"good": []})
    p, m = FakeSite("printables"), FakeSite("makerworld")
    evs = await collect(ag.search(r, "x", {"printables": p, "makerworld": m}, budget=ag.Budget(max_searches=5)))
    assert len(p.calls) + len(m.calls) == 5 and evs[-1]["stopped_because"] == "budget" and evs[-1]["requests_claimed"] == 5


async def test_stops_when_there_are_enough_good_finds_and_leaves_the_rest_unrun():
    """MUTATION: remove the target_good check."""
    many = [mk("printables", n, "Dragon %d" % n) for n in range(6)]
    site = FakeSite("printables", default=many)
    r = Router(plan=("a", "b", "c", "d"))
    evs = await collect(ag.search(r, "x", {"printables": site}, budget=ag.Budget(target_good=3)))
    assert evs[-1]["stopped_because"] == "enough" and len(site.calls) < 4
    assert len([e for e in evs if e["type"] == "find"]) >= 3


async def test_enough_waits_until_every_searchable_site_has_been_heard_from():
    """Measured live: 19 good Printables finds from ONE search ended the loop before MakerWorld answered. MUTATION: drop the all(...) clause."""
    many = [mk("printables", n, "Dragon %d" % n) for n in range(6)]
    p = FakeSite("printables", default=many)
    m = FakeSite("makerworld", default=DRAGONS_M, gate_after=0)
    gen = ag.search(Router(plan=("a", "b")), "x", {"printables": p, "makerworld": m}, budget=ag.Budget(target_good=3))
    evs = []

    async def run():
        async for e in gen:
            evs.append(e)
            if e["type"] == "searched" and e["site"] == "printables":
                await asyncio.sleep(0.05)               # Printables is long done; MakerWorld still has not answered
                assert "concluding" not in types(evs)
                m.gate.set()
    await asyncio.wait_for(run(), 5)
    assert "makerworld:11" in evs[-1]["finds"]


async def test_stops_exhausted_when_the_model_has_no_more_queries_and_refine_is_told_what_was_tried():
    """MUTATION: pass an empty `tried` set to _queries in refine and a repeated query is run again."""
    r = Router(plan=("a", "b"), refine=[["a", "c"], []])
    site = FakeSite("printables", default=DRAGONS_P)
    evs = await collect(ag.search(r, "x", {"printables": site}))
    assert site.calls == ["a", "b", "c"] and evs[-1]["stopped_because"] == "exhausted"
    ref = [u for k, u in r.calls if k == "refine"][0]
    assert [s["query"] for s in ref["searches_run"]] == ["a", "b"] and len(ref["good_finds"]) == 2


async def test_stops_at_the_wall_clock_budget():
    """MUTATION: remove the timeout from the queue wait."""
    site = FakeSite("printables", default=DRAGONS_P, gate_after=0)
    evs = await collect(ag.search(Router(), "x", {"printables": site}, budget=ag.Budget(max_seconds=0.05)))
    assert evs[-1]["stopped_because"] == "budget" and types(evs)[-3:] == ["concluding", "summary", "done"]


async def test_a_site_that_cannot_be_searched_is_reported_and_the_other_carries_on():
    """MUTATION: let SiteStopped escape instead of catching it, or keep asking the stopped site in round two."""
    mw = FakeSite("makerworld", error=live.SiteStopped("MakerWorld was not searched: no browser.", "absent"))
    p = FakeSite("printables", default=DRAGONS_P)
    evs = await collect(ag.search(Router(refine=[["z"]]), "x", {"printables": p, "makerworld": mw}))
    un = [e for e in evs if e["type"] == "site_unavailable"]
    assert [(e["site"], e["kind"]) for e in un] == [("makerworld", "absent")] and "no browser" in un[0]["reason"]
    assert evs[-1]["site_notes"] == {"makerworld": "MakerWorld was not searched: no browser."}
    assert len(mw.calls) == 1 and "z" in p.calls                         # round two went to Printables only


async def test_with_no_site_available_nothing_is_judged_and_the_answer_says_why():
    err = live.SiteStopped("both down", "outage")
    r = Router()
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", error=err)}))
    assert evs[-1]["stopped_because"] == "no_sites" and r.n("judge") == 0 and r.n("conclude") == 0
    s = [e for e in evs if e["type"] == "summary"][0]
    assert s["picks"] == [] and "both down" in s["overview"]


async def test_closing_the_stream_cancels_the_search_in_flight():
    """The client leaving must not leave a request running against the site. MUTATION: drop the finally-cancel."""
    site = FakeSite("printables", default=DRAGONS_P, gate_after=1)
    gen = ag.search(Router(), "x", {"printables": site})
    async for ev in gen:
        if ev["type"] == "find":
            break
    await asyncio.sleep(0)
    await gen.aclose()
    await asyncio.sleep(0)
    assert site.cancelled is True


# ------------------------------------------------------------------------------------------------ STREAM, THEN CONCLUDE
async def test_the_summary_ranks_across_both_sites_in_the_models_order_with_reasons():
    """MUTATION: sort picks by site/stream order instead of the model's order."""
    p = FakeSite("printables", default=DRAGONS_P)
    m = FakeSite("makerworld", default=DRAGONS_M)
    r = Router(plan=("a",), conclude=lambda finds: {"overview": "A mix.", "nothing_good": False, "picks": [
        {"id": "makerworld:11", "reason": "closest"}, {"id": "printables:1", "reason": "also bendy"}]})
    evs = await collect(ag.search(r, "x", {"printables": p, "makerworld": m}))
    s = [e for e in evs if e["type"] == "summary"][0]
    assert [(x["id"], x["rank"], x["reason"]) for x in s["picks"]] == [("makerworld:11", 1, "closest"), ("printables:1", 2, "also bendy")]
    assert s["ranked_by"] == "ai" and s["overview"] == "A mix." and s["of"] == 3
    sent = [u for k, u in r.calls if k == "conclude"][0]["finds"]
    assert {f["id"] for f in sent} == {"printables:1", "printables:2", "makerworld:11"}      # it saw EVERYTHING, both sites


async def test_the_stream_is_kept_every_streamed_find_is_listed_in_done_even_if_not_picked():
    """MUTATION: build done.finds from the picks."""
    r = Router(plan=("a",), conclude=lambda finds: {"overview": "o", "nothing_good": False, "picks": [{"id": finds[0]["id"], "reason": "r"}]})
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    streamed = [e["item"]["id"] for e in evs if e["type"] == "find"]
    assert streamed == ["printables:1", "printables:2"] and evs[-1]["finds"] == streamed
    assert len([e for e in evs if e["type"] == "summary"][0]["picks"]) == 1


async def test_thin_case_is_not_padded_and_an_invented_or_repeated_pick_is_dropped():
    """MUTATION: pad to five from the finds, or drop the `k in by_key` check."""
    r = Router(plan=("a",), conclude=lambda finds: {"overview": "o", "nothing_good": False, "picks": [
        {"id": "printables:1", "reason": "a"}, {"id": "printables:1", "reason": "dup"}, {"id": "ghost:1", "reason": "x"},
        {"id": "printables:2", "reason": "b"}]})
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    assert [x["id"] for x in [e for e in evs if e["type"] == "summary"][0]["picks"]] == ["printables:1", "printables:2"]


async def test_the_summary_is_capped_at_ten():
    """MUTATION: remove the MAX_SUMMARY break."""
    many = [mk("printables", n, "Dragon %d" % n) for n in range(15)]
    evs = await collect(ag.search(Router(plan=("a",)), "x", {"printables": FakeSite("printables", default=many)}))
    assert len([e for e in evs if e["type"] == "summary"][0]["picks"]) == 10 and len([e for e in evs if e["type"] == "find"]) == 15


async def test_no_good_finds_says_so_and_the_model_is_not_asked_to_conclude():
    """MUTATION: promote the least bad."""
    r = Router(plan=("a",), judge=lambda res: {"good": [{"id": res[0]["id"], "score": 2, "reason": "weak"}]})
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    s = [e for e in evs if e["type"] == "summary"][0]
    assert s["picks"] == [] and s["of"] == 0 and "nothing I found was a good match" in s["overview"] and r.n("conclude") == 0


async def test_nothing_good_from_the_model_gives_no_picks_rather_than_the_least_bad():
    r = Router(plan=("a",), conclude={"overview": "None of these really fit.", "nothing_good": True, "picks": []})
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    s = [e for e in evs if e["type"] == "summary"][0]
    assert s["picks"] == [] and s["overview"] == "None of these really fit." and s["ranked_by"] == "ai"


async def test_if_the_final_pick_fails_the_best_scored_finds_are_shown_and_labelled_as_such():
    """MUTATION: swallow the error into an empty summary."""
    r = Router(plan=("a",), conclude_error=RuntimeError("down"))
    evs = await collect(ag.search(r, "x", {"printables": FakeSite("printables", default=DRAGONS_P)}))
    s = [e for e in evs if e["type"] == "summary"][0]
    assert s["ranked_by"] == "judge_score" and len(s["picks"]) == 2 and "could not make the final pick" in s["overview"]


async def test_no_design_detail_page_is_ever_requested():
    """The cost that killed indexing. Drives the REAL MakerWorld and Printables searchers over fake wires, whole loop."""
    paths, bodies = [], []

    class F:
        async def fetch_text(self, p):
            paths.append(p)
            return 200, "User-agent: *\nDisallow: /my\n"

        async def fetch_json(self, p):
            paths.append(p)
            return 200, {"hits": [{"id": 5, "title": "Dragon", "slug": "d", "cover": "https://x/y.png"}]}

        async def close(self):
            pass

    async def post(body):
        bodies.append(body)
        return 200, {"data": {"result": {"items": [{"id": "7", "name": "Printables Dragon", "slug": "p"}]}}}, None

    async def text(url):
        return 404, "", None

    async def getf():
        return F()
    c = live.Courtesy.__new__(live.Courtesy)
    import tempfile, pathlib
    c.__init__(pathlib.Path(tempfile.mkdtemp()) / "s.json", delay=1.0, sleep=_nosleep, clock=_Clock())
    sites = {"printables": live.PrintablesLive(c, post=post, text=text), "makerworld": live.MakerWorldLive(c, get_fetcher=getf)}
    evs = await collect(ag.search(Router(plan=("dragon",)), "x", sites))
    assert {e["item"]["id"] for e in evs if e["type"] == "find"} == {"makerworld:5", "printables:7"}
    assert not [p for p in paths if "/design/" in p and "select" not in p] and all(p.startswith("/api/v1/search-service/select/design2?keyword=dragon") or "robots" in p for p in paths)
    assert all(b["variables"]["limit"] <= 36 and b["variables"]["q"] == "dragon" for b in bodies)


# ------------------------------------------------------------------------------------------------ politeness
class _Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _nosleep_factory(clock):
    async def sl(secs):
        clock.t += secs
    return sl


async def _nosleep(secs):
    return None


def courtesy(tmp_path, **kw):
    clk = kw.pop("clock", _Clock())
    return live.Courtesy(tmp_path / "state.json", clock=clk, sleep=_nosleep_factory(clk), **kw), clk


def ok_post(items=()):
    async def post(body):
        return 200, {"data": {"result": {"items": list(items)}}}, None
    return post


async def robots_404(url):
    return 404, "", None


async def test_requests_to_one_site_are_paced_at_least_the_delay_apart(tmp_path):
    """MUTATION: remove the pacing sleep in Courtesy.request."""
    c, clk = courtesy(tmp_path, delay=3.0)
    stamps = []

    async def post(body):
        stamps.append(clk.t)
        return 200, {"data": {"result": {"items": []}}}, None
    s = live.PrintablesLive(c, post=post, text=robots_404)
    for q in "abc":
        await s.search(q)
    assert [round(b - a, 1) for a, b in zip(stamps, stamps[1:])] == [3.0, 3.0]


async def test_the_delay_can_never_be_configured_below_one_second(tmp_path):
    c, _ = courtesy(tmp_path, delay=0.0)
    assert c.delay == live.MIN_DELAY


async def test_requests_to_one_site_never_overlap(tmp_path):
    """MUTATION: remove the per-site lock."""
    c, clk = courtesy(tmp_path)
    active, peak = [0], [0]

    async def post(body):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        await asyncio.sleep(0.01)
        active[0] -= 1
        return 200, {"data": {"result": {"items": []}}}, None
    s = live.PrintablesLive(c, post=post, text=robots_404)
    await asyncio.gather(*(s.search(q) for q in "abcd"))
    assert peak[0] == 1


async def test_an_unreadable_robots_txt_means_the_site_is_not_searched(tmp_path):
    """MUTATION: treat a 500 robots.txt as 'no rules'."""
    c, _ = courtesy(tmp_path)
    called = []

    async def post(body):
        called.append(body)
        return 200, {"data": {"result": {"items": []}}}, None

    async def text(url):
        return 500, "", None
    with pytest.raises(live.SiteStopped):
        await live.PrintablesLive(c, post=post, text=text).search("x")
    assert called == []


async def test_a_robots_txt_that_disallows_what_we_call_stops_the_search_and_a_404_means_no_rules(tmp_path):
    """MUTATION: skip the robots_allows check."""
    c, _ = courtesy(tmp_path)

    async def text(url):
        return 200, "User-agent: *\nDisallow: /graphql/\n", None
    called = []

    async def post(body):
        called.append(1)
        return 200, {"data": {"result": {"items": []}}}, None
    with pytest.raises(live.SiteStopped) as e:
        await live.PrintablesLive(c, post=post, text=text).search("x")
    assert e.value.kind == "robots" and called == []
    (tmp_path / "other").mkdir()
    c2, _ = courtesy(tmp_path / "other")
    assert await live.PrintablesLive(c2, post=post, text=robots_404).search("x") == []


async def test_robots_txt_is_read_once_a_day_not_every_search(tmp_path):
    """MUTATION: drop the ROBOTS_TTL_S check."""
    c, clk = courtesy(tmp_path)
    reads = []

    async def text(url):
        reads.append(url)
        return 404, "", None
    s = live.PrintablesLive(c, post=ok_post(), text=text)
    await s.search("a")
    await s.search("b")
    assert len(reads) == 2                                      # www + api, once
    clk.t += live.ROBOTS_TTL_S + 1
    await s.search("c")
    assert len(reads) == 4


@pytest.mark.parametrize("status,payload,kind", [(429, {"x": 1}, "rate"), (503, None, "outage"), (403, None, "challenge"), (200, None, "challenge")])
async def test_a_refusal_stops_the_site_and_is_remembered_across_a_restart(tmp_path, status, payload, kind):
    """MUTATION: keep the backoff in memory only (the second Courtesy would then call the site)."""
    c, clk = courtesy(tmp_path)

    async def post(body):
        return status, payload, None
    with pytest.raises(live.SiteStopped) as e:
        await live.PrintablesLive(c, post=post, text=robots_404).search("x")
    assert e.value.kind == kind
    hits = []

    async def post2(body):
        hits.append(1)
        return 200, {"data": {"result": {"items": []}}}, None
    c2 = live.Courtesy(tmp_path / "state.json", clock=clk, sleep=_nosleep_factory(clk))        # a restart: a new object, the same file
    with pytest.raises(live.SiteStopped):
        await live.PrintablesLive(c2, post=post2, text=robots_404).search("y")
    assert hits == []


async def test_backoff_doubles_honours_retry_after_and_a_check_waits_a_day_for_a_person(tmp_path):
    """MUTATION: ignore retry_after, or use the same step every time, or back a challenge off for 15 minutes."""
    c, clk = courtesy(tmp_path)

    async def post(body):
        return 429, {"x": 1}, 7200.0
    with pytest.raises(live.SiteStopped):
        await live.PrintablesLive(c, post=post, text=robots_404).search("x")
    assert c.site_state("printables")["backoff_until"] - clk.t == 7200.0                     # Retry-After beats the 900 s step
    clk.t += 7201

    async def post2(body):
        return 429, {"x": 1}, None
    with pytest.raises(live.SiteStopped):
        await live.PrintablesLive(c, post=post2, text=robots_404).search("x")
    assert c.site_state("printables")["backoff_until"] - clk.t == 1800.0                    # the second step
    clk.t += 1801

    async def post3(body):
        return 403, None, None
    with pytest.raises(live.SiteStopped) as e:
        await live.PrintablesLive(c, post=post3, text=robots_404).search("x")
    st = c.site_state("printables")
    assert st["backoff_until"] - clk.t == live.CHALLENGE_BACKOFF_S and st["needs_a_person"] is True
    assert "never works around a check" in e.value.reason


async def test_a_success_resets_the_failure_streak(tmp_path):
    c, clk = courtesy(tmp_path)

    async def bad(body):
        return 500, None, None
    with pytest.raises(live.SiteStopped):
        await live.PrintablesLive(c, post=bad, text=robots_404).search("x")
    clk.t += 901
    await live.PrintablesLive(c, post=ok_post(), text=robots_404).search("x")
    assert c.site_state("printables")["fail_streak"] == 0


async def test_the_daily_request_cap_stops_the_site_and_counts_every_request(tmp_path):
    """MUTATION: remove the cap check in stand_down."""
    c, clk = courtesy(tmp_path, daily_cap=4)
    s = live.PrintablesLive(c, post=ok_post(), text=robots_404)
    await s.search("a")                                          # 2 robots + 1 search = 3
    await s.search("b")                                          # 4
    with pytest.raises(live.SiteStopped) as e:
        await s.search("c")
    assert e.value.kind == "cap" and c.requests["printables"] == 4 and c.spent_today("printables") == 4
    clk.t += 86400
    assert c.spent_today("printables") == 0


async def test_makerworld_without_a_browser_makes_zero_requests_and_says_why(tmp_path):
    """MUTATION: fall back to a plain HTTP request when there is no browser."""
    c, _ = courtesy(tmp_path)

    async def none():
        return None
    with pytest.raises(live.SiteStopped) as e:
        await live.MakerWorldLive(c, get_fetcher=none).search("dragon")
    assert e.value.kind == "absent" and "Chrome" in e.value.reason and "other sites were still searched" in e.value.reason
    assert c.requests.get("makerworld", 0) == 0 and c.site_state("makerworld") == {}


async def test_a_browser_that_goes_silent_is_not_held_against_the_site(tmp_path):
    """MUTATION: let a TimeoutError reach the outage branch and the site is backed off for 15 minutes."""
    c, _ = courtesy(tmp_path)

    class F:
        async def fetch_text(self, p):
            return 200, "User-agent: *\nDisallow: /my\n"

        async def fetch_json(self, p):
            raise TimeoutError("no answer")

        async def close(self):
            pass

    async def getf():
        return F()
    with pytest.raises(live.SiteStopped) as e:
        await live.MakerWorldLive(c, get_fetcher=getf).search("dragon")
    assert e.value.kind == "browser" and "backoff_until" not in c.site_state("makerworld")


async def test_makerworlds_bot_check_is_never_worked_around(tmp_path):
    """A non-JSON 200 from the browser is a challenge: one request, then a day's wait for a person."""
    c, _ = courtesy(tmp_path)
    asked = []

    class F:
        async def fetch_text(self, p):
            return 200, "User-agent: *\nDisallow: /my\n"

        async def fetch_json(self, p):
            asked.append(p)
            return 200, None

        async def close(self):
            pass

    async def getf():
        return F()
    s = live.MakerWorldLive(c, get_fetcher=getf)
    with pytest.raises(live.SiteStopped) as e:
        await s.search("dragon")
    assert e.value.kind == "challenge" and c.site_state("makerworld")["needs_a_person"] is True
    with pytest.raises(live.SiteStopped):
        await s.search("again")
    assert len(asked) == 1


# ------------------------------------------------------------------------------------------------ the route
def sse(text):
    return [json.loads(b[6:]) for b in text.split("\n\n") if b.startswith("data: ")]


def route_sites(p=None, m=None):
    sites = {"printables": p or FakeSite("printables", default=DRAGONS_P), "makerworld": m or FakeSite("makerworld", default=DRAGONS_M)}
    return lambda courtesy: sites, sites


async def test_the_route_streams_server_sent_events_from_started_to_done(hub):
    """MUTATION: build a JSON body instead of a stream (content type and framing fail), or leave the sites open."""
    install(hub.server.app[CTX], SeqProvider({}))
    ctx = hub.server.app[CTX]
    ctx.llm.default_provider = lambda: Router()
    factory, sites = route_sites()
    ctx.live_sites_factory = factory
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "a bendy dragon"})
    assert r.status == 200 and r.headers["Content-Type"].startswith("text/event-stream")
    evs = sse(await r.text())
    assert types(evs)[0] == "started" and types(evs)[-2:] == ["summary", "done"] and "find" in types(evs)
    assert all(s.closed for s in sites.values()) and ctx.live_search_running is False


async def test_no_ai_means_no_search_before_any_stream_starts(hub):
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "a dragon"})
    assert r.status == 422 and "No AI" in (await r.json())["reason"]


async def test_an_empty_description_is_refused(hub):
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "  "})
    assert r.status == 422


async def test_requires_the_token(hub):
    assert (await hub.post("/v1/ask/ai-search/stream", json={"description": "x"})).status in (401, 403)


async def test_a_second_search_while_one_runs_is_refused_and_the_flag_clears_afterwards(hub):
    """MUTATION: drop the live_search_running guard."""
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: Router()
    slow = FakeSite("printables", default=DRAGONS_P, gate_after=0)
    ctx.live_sites_factory = lambda c: {"printables": slow}
    first = asyncio.ensure_future(hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"}))
    for _ in range(200):
        if ctx.live_search_running and slow.calls:
            break
        await asyncio.sleep(0.01)
    second = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
    assert second.status == 429
    slow.gate.set()
    r = await first
    await r.text()
    assert ctx.live_search_running is False


async def test_while_a_printer_is_printing_a_question_is_capped_at_eight_requests(hub):
    """The hub fixture's printer IS printing. MUTATION: ignore the printing state (the cap becomes 20)."""
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    r_ = Router(plan=("a", "b", "c", "d"), refine=[["e", "f", "g"], ["h", "i", "j"]], judge=lambda res: {"good": []})
    ctx.llm.default_provider = lambda: r_
    factory, sites = route_sites(FakeSite("printables"), FakeSite("makerworld"))
    ctx.live_sites_factory = factory
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
    evs = sse(await r.text())
    assert evs[-1]["requests_claimed"] == 8 and evs[-1]["stopped_because"] == "budget"
    assert len(sites["printables"].calls) + len(sites["makerworld"].calls) == 8


# ------------------------------------------------------------------------------------------------ round 2 (independent review)
async def test_a_phone_that_drops_mid_search_does_not_leave_the_hub_locked_or_the_browser_tab_open(hub, monkeypatch):
    """The keep-alive write fails while a judge call is still pending (the reviewer's reproduction). Before the fix aclose() raised
    'already running', the lock stayed held and every later search was a 429 until the hub restarted.
    MUTATION: close the generator without first awaiting the cancelled task, or move `live_search_running = False` out of the finally."""
    from aiohttp import web
    from printerpilot_hub import server
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))

    class Slow(Router):
        def __init__(self):
            super().__init__()
            self.release = asyncio.Event()

        async def complete_json(self, system, user, schema, **kw):
            if schema is ag.JUDGE_SCHEMA:
                await self.release.wait()               # a judge call still pending when the phone goes
            return await super().complete_json(system, user, schema, **kw)
    slow = Slow()
    ctx.llm.default_provider = lambda: slow
    factory, sites = route_sites()
    ctx.live_sites_factory = factory
    monkeypatch.setattr(server, "SSE_HEARTBEAT_S", 0.05)
    real_write = web.StreamResponse.write

    async def write(self, data):
        if data.startswith(b": keep-alive"):
            raise ConnectionResetError("the phone went away")
        return await real_write(self, data)
    monkeypatch.setattr(web.StreamResponse, "write", write)
    try:
        r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
        await r.read()
    except Exception:
        pass                                            # the connection dying on the client side is the scenario
    for _ in range(100):
        if not ctx.live_search_running:
            break
        await asyncio.sleep(0.02)
    assert ctx.live_search_running is False and all(s.closed for s in sites.values())
    monkeypatch.setattr(web.StreamResponse, "write", real_write)
    slow.release.set()
    ctx.llm.default_provider = lambda: Router()
    ctx.live_sites_factory = route_sites()[0]
    again = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
    assert again.status == 200 and "summary" in types(sse(await again.text()))


async def test_pacing_is_end_to_start_so_a_slow_round_trip_is_still_followed_by_the_full_delay(tmp_path):
    """MUTATION: set _next_ok before the call again (start-to-start): the gap after a 5 s request is then 0."""
    c, clk = courtesy(tmp_path, delay=3.0)
    marks = []

    async def post(body):
        marks.append(("start", clk.t))
        clk.t += 5.0                                     # a slow browser round-trip
        marks.append(("end", clk.t))
        return 200, {"data": {"result": {"items": []}}}, None
    s = live.PrintablesLive(c, post=post, text=robots_404)
    await s.search("a")
    await s.search("b")
    (_, _), (_, end1), (_, start2), _ = marks
    assert start2 - end1 >= 3.0


async def test_an_aiohttp_error_that_is_not_an_oserror_is_an_outage_with_a_backoff(tmp_path):
    """ServerDisconnectedError / ClientPayloadError / ContentTypeError are not OSError. MUTATION: drop aiohttp.ClientError from the except."""
    import aiohttp
    for exc in (aiohttp.ServerDisconnectedError(), aiohttp.ClientPayloadError("x")):
        assert not isinstance(exc, OSError)
        (tmp_path / exc.__class__.__name__).mkdir()
        c, _ = courtesy(tmp_path / exc.__class__.__name__)

        async def post(body, exc=exc):
            raise exc
        with pytest.raises(live.SiteStopped) as e:
            await live.PrintablesLive(c, post=post, text=robots_404).search("x")
        assert e.value.kind == "outage" and c.site_state("printables")["backoff_until"] > c.clock()


async def test_a_disallowing_or_unreadable_robots_txt_is_remembered_not_refetched_on_every_search(tmp_path):
    """MUTATION: drop the _back_off call on either robots path and the robots file is fetched again on the next search."""
    c, _ = courtesy(tmp_path)
    reads = []

    async def text(url):
        reads.append(url)
        return 200, "User-agent: *\nDisallow: /graphql/\n", None
    s = live.PrintablesLive(c, post=ok_post(), text=text)
    for _ in range(3):
        with pytest.raises(live.SiteStopped) as e:
            await s.search("x")
        assert e.value.kind == "robots"
    assert len(reads) == 2                               # www + api, once; the next two searches did not touch the network
    (tmp_path / "mw").mkdir()
    c2, _ = courtesy(tmp_path / "mw")
    asked = []

    class F:
        async def fetch_text(self, p):
            asked.append(p)
            return 200, "<html>not a robots file</html>"

        async def fetch_json(self, p):
            raise AssertionError("must not search")

        async def close(self):
            pass

    async def getf():
        return F()
    m = live.MakerWorldLive(c2, get_fetcher=getf)
    for _ in range(3):
        with pytest.raises(live.SiteStopped):
            await m.search("x")
    assert len(asked) == 2                               # /robots.txt and /en/robots.txt, once; the next two searches asked nothing


# ------------------------------------------------------------------------------------------------ the one-answer route (relay)
async def _run_route(hub, router=None, sites=None):
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: router or Router()
    ctx.live_sites_factory = sites or route_sites()[0]
    return await hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "a bendy dragon"})


async def test_the_one_answer_route_returns_the_same_events_the_stream_sends(hub):
    """THE LOOP IS NOT FORKED: for identical fakes the answer's events equal the stream's, in order, and the sites are closed and
    the lock free afterwards. MUTATION: build the answer from anything but `ask_agentic.search` (e.g. return only the summary) and the
    types differ."""
    ctx = hub.server.app[CTX]
    streamed = sse(await (await _run_stream_same(hub)).text())
    r = await _run_route(hub)
    assert r.status == 200 and r.headers["Content-Type"].startswith("application/json")
    events = (await r.json())["events"]
    assert types(events) == types(streamed) and types(events)[0] == "started" and types(events)[-2:] == ["summary", "done"]
    assert "find" in types(events)
    assert [e["item"]["id"] for e in events if e["type"] == "find"] == [e["item"]["id"] for e in streamed if e["type"] == "find"]
    assert ctx.live_search_running is False


async def _run_stream_same(hub):
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: Router()
    ctx.live_sites_factory = route_sites()[0]
    return await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "a bendy dragon"})


async def test_the_one_answer_route_reports_a_site_that_failed(hub):
    """A site that cannot be searched is in the answer, in the hub's words, and the other site's finds still arrive.
    MUTATION: drop `site_unavailable` events from the answer."""
    stopped = FakeSite("makerworld", error=live.SiteStopped("MakerWorld wants a person to check in.", "challenge"))
    factory, _ = route_sites(m=stopped)
    r = await _run_route(hub, sites=factory)
    events = (await r.json())["events"]
    bad = [e for e in events if e["type"] == "site_unavailable"]
    assert bad and bad[0]["site"] == "makerworld" and bad[0]["kind"] == "challenge"
    assert "find" in types(events) and types(events)[-1] == "done"


async def test_the_one_answer_route_refuses_without_an_ai_and_with_an_empty_description(hub):
    r = await hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "a dragon"})
    assert r.status == 422 and "No AI" in (await r.json())["reason"]
    r = await hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "  "})
    assert r.status == 422
    assert (await hub.post("/v1/ask/ai-search/run", json={"description": "x"})).status in (401, 403)


async def test_the_one_answer_route_honours_the_single_search_lock_and_frees_it(hub):
    """MUTATION: drop the `live_search_running` guard (the second is not refused) or release it outside the `finally`."""
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: Router()
    slow = FakeSite("printables", default=DRAGONS_P, gate_after=0)
    ctx.live_sites_factory = lambda c: {"printables": slow}
    first = asyncio.ensure_future(hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "dragon"}))
    for _ in range(200):
        if ctx.live_search_running and slow.calls:
            break
        await asyncio.sleep(0.01)
    assert (await hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "dragon"})).status == 429
    assert (await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})).status == 429, \
        "the stream and the one-answer route share ONE lock"
    slow.gate.set()
    r = await first
    assert r.status == 200
    assert ctx.live_search_running is False and slow.closed


async def test_the_one_answer_route_frees_the_lock_when_the_run_blows_up_or_is_cancelled(hub):
    """The tunnel cancels a handler at its own timeout, and a crash inside the loop must not leave every later search a 429.
    MUTATION: move `ctx.live_search_running = False` out of the `finally`."""
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: Router()

    def boom(c):
        raise RuntimeError("sites could not be built")
    ctx.live_sites_factory = boom
    r = await hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "dragon"})
    assert r.status >= 500
    assert ctx.live_search_running is False
    # cancelled mid-run, as the tunnel's timeout does it: call the handler itself
    from unittest import mock
    from printerpilot_hub import server
    slow = FakeSite("printables", default=DRAGONS_P, gate_after=0)
    ctx.live_sites_factory = lambda c: {"printables": slow}
    req = mock.Mock()
    req.app = hub.server.app
    req.match_info = {}

    async def fake_json(request):
        return {"description": "dragon"}, None
    with mock.patch.object(server, "_json_body", fake_json):
        task = asyncio.ensure_future(server.ask_ai_search_run(req))
        for _ in range(300):
            if slow.calls:
                break
            await asyncio.sleep(0.01)
        assert ctx.live_search_running is True
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert ctx.live_search_running is False and slow.closed


async def test_the_one_answer_route_runs_under_the_same_busy_printer_cap_as_the_stream(hub):
    """Same courtesy, one helper. The fixture's printer IS printing. MUTATION: build the budget in the new route without
    `_live_sites_and_budget` (cap becomes 20)."""
    r_ = Router(plan=("a", "b", "c", "d"), refine=[["e", "f", "g"], ["h", "i", "j"]], judge=lambda res: {"good": []})
    factory, sites = route_sites(FakeSite("printables"), FakeSite("makerworld"))
    r = await _run_route(hub, router=r_, sites=factory)
    done = (await r.json())["events"][-1]
    assert done["requests_claimed"] == 8 and done["stopped_because"] == "budget"
    assert len(sites["printables"].calls) + len(sites["makerworld"].calls) == 8


def test_the_phones_one_answer_search_timeout_outlasts_the_tunnels_own_backstop():
    """The phone must not hang up before the hub has spoken: `AskTimeouts.aiSearch` (Swift) >= `tunnel.CALL_TIMEOUT_S`, and
    >= the searching loop's own clock. MUTATION: set `aiSearch` in HubClient.swift to 1500 and this fails."""
    import pathlib
    import re
    from printerpilot_hub import tunnel
    swift = (pathlib.Path(__file__).resolve().parents[2] / "PrinterPilot" / "Hub" / "HubClient.swift").read_text()
    m = re.search(r"static let aiSearch: TimeInterval = (\d+)", swift)
    assert m, "AskTimeouts.aiSearch not found"
    assert int(m.group(1)) >= tunnel.CALL_TIMEOUT_S
    assert int(m.group(1)) > ag.MAX_SECONDS
