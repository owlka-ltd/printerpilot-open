"""AI printer tuning (ask/tuning.py): proposals come from this printer's own prints, apply nothing, reach no printer.

THREAT MODEL: a tool that is merely WRONG (over-reads three prints, blames one of twenty settings that changed together,
tunes from a print the customer cancelled, reaches for a command). Not an adversarial boundary; see the module.

Interpreter: hub/.venv/bin/python (the live hub's, read only). Real Ledger on a temp path, real bundled schema, real
``Reach``; no network, no model, no printer. MUTATIONS are named on the tests that pin a rule."""
import ast
import dataclasses
from pathlib import Path

import pytest

from printerpilot_hub.ask import tuning as T
from printerpilot_hub.ask.reach import Reach
from printerpilot_hub.ask.tools import ToolContext, ToolRegistry
from printerpilot_hub.ask.tuning import PrintEvidence, analyse
from printerpilot_hub.ask.tuning_evidence import LedgerEvidence
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.slicer.schema import load_schema
from printerpilot_hub.slicer.service import bundled_schema_path

REACH = Reach(load_schema(bundled_schema_path()))
PRINTER = {"id": "a1", "name": "A1"}
BASE = {"outer_wall_speed": "100", "enable_support": "0", "seam_position": "aligned", "nozzle_temperature": ["230"]}


def pe(n, verdict="good", *, mats=("PETG",), printer="a1", rating=None, outcome=None, end_state=None, last_layer=None,
       settings=None, **over):
    """One past print. ``verdict`` picks the outcome the ledger would have recorded; ``over`` edits the settings."""
    out = outcome or {"good": "success", "bad": "failed", "unknown": "unknown"}[verdict]
    s = None if settings is False else (settings if settings is not None else {**BASE, **over})
    return PrintEvidence(f"att{n:02d}", printer, f"2026-10-{n:02d}T10:00:00Z", tuple(mats), s, out, end_state, rating,
                         last_layer)


def history(*, bad_speed=("200", "220"), good_speed=("60", "80", "100")):
    """Two bad prints fast, three good ones slower; the newest is a bad one, so 'what you use now' is the fast value."""
    return ([pe(i + 1, "good", outer_wall_speed=v) for i, v in enumerate(good_speed)]
            + [pe(10 + i, "bad", outer_wall_speed=v) for i, v in enumerate(bad_speed)])


def one(evidence, **kw):
    (g,) = analyse(evidence, REACH, **kw)
    return g


async def call(evidence, args=None, *, printer=PRINTER, extra=None):
    class Src:
        def prints(self, pid, limit):
            return list(evidence)
    reg = ToolRegistry()
    T.register_into(reg)
    ctx = ToolContext(provider=None, cad=None, printer=printer,
                      extra={"tuning_evidence": Src(), "reach": REACH, **(extra or {})})
    return await reg.call("tune_printer", args or {}, ctx)


# ------------------------------------------------------------------------------------------------ the evidence
async def test_a_clean_split_proposes_the_value_nearest_the_failures_that_has_already_worked():
    """MUTATION: in `_separators` pick `min(gn)` for the 'bad are higher' branch; the proposal becomes 60, not 100."""
    r = await call(history())
    assert r.ok and r.shown and r.data["status"] == "proposals"
    (c,) = r.data["proposals"]
    assert (c["key"], c["to"], c["from"], c["applied"]) == ("outer_wall_speed", "100", "220", False)
    assert "200 to 220" in c["why"] and "60 to 100" in c["why"] and "so far" in c["why"]
    assert set(c["evidence"]["bad_prints"]) == {"att10", "att11"} and set(c["evidence"]["good_prints"]) == {"att01", "att02", "att03"}


async def test_nothing_is_applied_and_the_result_says_so():
    r = await call(history())
    assert r.data["applied"] is False and r.data["commands_sent"] == [] and r.data["needs_customer_yes"] is True
    assert all(c["applied"] is False for c in r.data["proposals"]) and "Nothing has been changed" in r.message


def test_a_single_failure_is_not_a_pattern():
    """MUTATION: set MIN_BAD = 1; one slow-vs-fast failure then produces a proposal."""
    g = one([pe(1, outer_wall_speed="60"), pe(2, outer_wall_speed="80"), pe(3, "bad", outer_wall_speed="200")])
    assert g.status == "not_enough_evidence" and not g.changes
    assert "do not have enough prints on this filament" in g.reason and "1 bad PETG print" in g.reason


def test_one_good_print_is_not_a_range_that_works():
    g = one([pe(1, outer_wall_speed="60"), pe(2, "bad", outer_wall_speed="200"), pe(3, "bad", outer_wall_speed="220")])
    assert g.status == "not_enough_evidence" and not g.changes


def test_a_print_the_customer_cancelled_is_not_evidence_either_way():
    """Cancelling says nothing about the settings. MUTATION: add 'cancelled_by_user' to BAD_OUTCOMES; the fast cancelled
    prints then count as failures and a proposal appears."""
    cancelled = [pe(10 + i, outcome="cancelled_by_user", outer_wall_speed="250") for i in range(4)]
    g = one([pe(1, outer_wall_speed="60"), pe(2, outer_wall_speed="80"), *cancelled])
    assert g.status == "no_failures" and not g.changes and g.unknown == 4


def test_the_customers_rating_outranks_what_the_ledger_called_the_print():
    """A 'success' they rated poor is bad; an 'unknown' they rated great is good. MUTATION: check outcome before rating
    in `verdict_of`."""
    assert pe(1, "good", rating="poor").verdict == "bad"
    assert pe(1, "unknown", rating="great").verdict == "good"
    assert pe(1, "bad", rating="ok").verdict == "good"
    assert pe(1, "unknown", end_state="error").verdict == "bad" and pe(1, "unknown", end_state="cancelled").verdict == "unknown"


def test_prints_with_no_recorded_settings_cannot_be_compared_and_are_counted_as_missing():
    ev = [pe(i, "good", settings=False) for i in range(1, 4)] + [pe(10 + i, "bad", settings=False) for i in range(3)]
    g = one(ev)
    assert g.status == "not_enough_evidence" and g.no_settings == 6 and "0 bad PETG prints with recorded settings" in g.reason
    assert "6 other PETG prints have no settings recorded" in g.reason


def test_settings_that_all_changed_together_are_not_blamed_one_at_a_time():
    """A different profile changes many keys at once. MUTATION: raise MAX_ATTRIBUTABLE to 10; four settings are then
    proposed as though each were known to matter."""
    good = [pe(i, outer_wall_speed="60", seam_position="aligned", enable_support="0", nozzle_temperature=["210"])
            for i in (1, 2)]
    bad = [pe(i, "bad", outer_wall_speed="200", seam_position="random", enable_support="1", nozzle_temperature=["250"])
           for i in (10, 11)]
    g = one(good + bad)
    assert g.status == "confounded" and not g.changes and "I cannot tell which of them mattered" in g.reason


def test_a_few_settings_that_changed_together_are_proposed_together_and_the_reason_says_it_cannot_tell():
    good = [pe(i, outer_wall_speed="60", enable_support="0") for i in (1, 2)]
    bad = [pe(i, "bad", outer_wall_speed="200", enable_support="1") for i in (10, 11)]
    g = one(good + bad)
    assert g.status == "proposals" and {c.key for c in g.changes} == {"outer_wall_speed", "enable_support"}
    assert all("cannot tell which of them mattered" in c.why for c in g.changes)


def test_mixed_filament_and_other_printers_never_leak_into_one_filaments_evidence():
    ev = history() + [pe(30 + i, "bad", mats=("PLA",), outer_wall_speed="999") for i in range(3)]
    gs = {g.filament: g for g in analyse(ev, REACH)}
    assert gs["PETG"].status == "proposals" and gs["PLA"].status == "not_enough_evidence"
    mixed = [pe(40, "bad", mats=("PETG", "PLA")), pe(41, "bad", mats=("PETG", "PLA"))]
    assert analyse(mixed, REACH) == []


async def test_a_printer_with_no_history_says_so_and_proposes_nothing():
    r = await call([])
    assert r.ok and not r.shown and r.data["status"] == "no_history" and "nothing to tune from" in r.message


async def test_asking_for_a_filament_with_no_prints_refuses_rather_than_guessing():
    r = await call(history(), {"filament": "asa"})
    assert r.ok and not r.shown and "no recorded ASA prints" in r.message


def test_early_failures_are_reported_as_pointing_away_from_settings_and_name_the_route():
    ev = [pe(i, outer_wall_speed="60") for i in (1, 2)] + [pe(10 + i, "bad", last_layer=2, outer_wall_speed="60") for i in range(3)]
    g = one(ev)
    assert g.observations and "ended by layer 3" in g.observations[0]
    assert "printer controls" in g.observations[0] and "ask you first" in g.observations[0]
    assert not g.changes


# ------------------------------------------------------------------------------------------------ what may be proposed
def _separate(key, good_value, bad_value):
    return ([pe(i, **{key: good_value}) for i in (1, 2)] + [pe(i, "bad", **{key: bad_value}) for i in (10, 11)])


@pytest.mark.parametrize("key,good,bad", [
    ("machine_max_acceleration_x", ["5000"], ["20000"]),       # machine profile: a limit of the printer, not tuning
    ("before_layer_change_gcode", "G4 P0", "G28"),             # text, runs on the printer
    ("post_process", ["a.sh"], ["b.sh"]),                      # runs on the computer
    ("printable_area", ["0x0,10x10"], ["0x0,500x500"]),        # a set of positions
])
def test_scripts_machine_limits_and_positions_are_never_proposed_however_cleanly_they_separate(key, good, bad):
    """MUTATION: delete the `reach.gate(...)` line, then the scope test, then the type test in `_tunable` -- one parameter
    above goes red for each."""
    ev = _separate(key, good, bad)
    assert [k for k, *_ in T._separators(ev[:2], ev[2:], REACH)] == []
    assert one(ev).changes == []


def test_a_plain_text_setting_is_never_tuned_even_when_it_is_in_the_print_profile_and_not_a_script():
    """`filename_format` is text in the process profile and is not gated. MUTATION: drop the `d.type not in _TUNABLE`
    test in `_tunable`; it is then proposed."""
    d = REACH._def("filename_format")
    assert d.type == "coString" and d.scope == "process" and REACH.gate("filename_format", "x", {}) is None
    assert one(_separate("filename_format", "a.gcode", "b.gcode")).changes == []


def test_a_gated_key_is_refused_by_tunable_even_where_scope_and_type_would_allow_it(monkeypatch):
    """Isolates the gate: pretend `post_process` were a tunable numeric in the process profile."""
    monkeypatch.setattr(T, "_TUNABLE", T._TUNABLE | {"coStrings"})
    assert REACH.gate("post_process", "", {}) is not None and not T._tunable(REACH, "post_process")


def test_a_locked_setting_is_left_alone():
    g = one(history(), locks=["outer_wall_speed"])
    assert not g.changes and g.refused and g.refused[0].kind == "locked"


def test_a_value_the_schema_forbids_is_refused_never_clamped():
    """Sparse infill density is capped at 100%. Good prints at 140-150 and bad at 160-170 split cleanly; the nearest working
    value, 150, is outside the schema's own limit. MUTATION: pass `clamp=True` to `check_proposals`; 100 is proposed."""
    ev = [pe(i, sparse_infill_density=v) for i, v in ((1, "140%"), (2, "150%"))] \
        + [pe(i, "bad", sparse_infill_density=v) for i, v in ((10, "160%"), (11, "170%"))]
    g = one(ev)
    assert not g.changes and [r.kind for r in g.refused] == ["out_of_range"] and "outside the slicer's own limits" in g.refused[0].reason


def test_a_setting_already_at_a_value_that_worked_is_not_proposed():
    ev = [pe(i, outer_wall_speed="60") for i in (1, 2)] + [pe(10, "bad", outer_wall_speed="200"),
                                                          pe(11, "bad", outer_wall_speed="220"),
                                                          pe(20, outer_wall_speed="60")]   # newest: already back to 60
    g = one(ev)
    assert not g.changes and g.status == "nothing_to_change"


def test_a_choice_already_at_the_working_value_is_not_proposed():
    """MUTATION: delete the `now == target` skip in `analyse_group`; for a choice there is no numeric fallback."""
    ev = _separate("seam_position", "aligned", "random") + [pe(20, seam_position="aligned")]
    assert one(ev).changes == []


def test_a_choice_setting_moves_to_the_choice_the_good_prints_used():
    ev = _separate("seam_position", "aligned", "random")
    g = one(ev)
    assert [(c.key, c.value) for c in g.changes] == [("seam_position", "aligned")]


# ------------------------------------------------------------------------------------------------ the printer boundary
FORBIDDEN = {"executor", "drivers", "manager", "server", "safety", "recorder", "hub", "relay_client", "push"}


def _imports(path):
    tree = ast.parse(Path(path).read_text())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods |= {(n.module or "").split(".")[0]} if n.level == 0 else {(n.module or "").split(".")[0]}
    return mods


@pytest.mark.parametrize("name", ["tuning.py", "tuning_evidence.py"])
def test_the_tuning_modules_import_nothing_that_can_reach_a_printer(name):
    """The boundary as a property of the code. MUTATION: add `from ..executor import Executor` to tuning.py."""
    import printerpilot_hub.ask as ask
    path = Path(ask.__file__).with_name(name)
    assert not (_imports(path) & FORBIDDEN), _imports(path) & FORBIDDEN
    # and no way to name a driver or an executor in code, whatever it is imported as
    src = path.read_text()
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    tree = ast.parse(src)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not (names & {"send", "driver", "executor", "gcode_line", "run_gcode", "start_print"}), names & {"send", "driver", "executor"}
    assert code


def test_the_tool_context_offers_no_driver_to_the_tool():
    fields = {f.name for f in dataclasses.fields(ToolContext)}
    assert not any("driver" in f or "executor" in f for f in fields)


class Tripwire:
    """A stand-in for a printer driver that fails the test on ANY use."""
    def __getattr__(self, name):
        raise AssertionError(f"the tuning tool touched the printer: {name}")


async def test_a_driver_planted_everywhere_the_tool_could_find_one_is_never_touched():
    r = await call(history(), printer={**PRINTER, "driver": Tripwire()}, extra={"driver": Tripwire(), "executor": Tripwire()})
    assert r.ok and r.data["commands_sent"] == []


async def test_the_result_has_nowhere_to_put_a_printer_command():
    """Every proposal is a slicer setting that is tunable by the same predicate the tool used. MUTATION: add a
    `gcode` field to Change.to_dict; the key set below changes."""
    r = await call(history())
    for c in r.data["proposals"]:
        assert set(c) == {"key", "label", "to", "from", "why", "evidence", "applied"}
        assert T._tunable(REACH, c["key"])
    assert set(r.data) == {"status", "printer", "applied", "commands_sent", "needs_customer_yes", "groups", "proposals",
                           "refused", "observations", "next_step"}


async def test_the_tool_says_it_leaves_a_running_print_alone():
    r = await call(history())
    assert "NEXT slice" in r.data["next_step"] and "running print is not touched" in r.data["next_step"]


# ------------------------------------------------------------------------------------------------ registry
async def test_the_tool_registers_beside_generate_part_and_a_missing_source_fails_plainly():
    from printerpilot_hub.ask import generate as G
    reg = ToolRegistry()
    G.register_into(reg)
    T.register_into(reg)
    assert reg.names() == ["generate_part", "tune_printer"]
    assert "tune_printer" in {d["name"] for d in reg.describe()}
    r = await reg.call("tune_printer", {}, ToolContext(provider=None, cad=None, printer=PRINTER))
    assert not r.ok and "cannot tune anything" in r.message and not r.shown
    r = await reg.call("tune_printer", {}, ToolContext(provider=None, cad=None, extra={"tuning_evidence": object(), "reach": REACH}))
    assert not r.ok and "which printer" in r.message
    r = await reg.call("tune_printer", {"filament": 3}, ToolContext(provider=None, cad=None))
    assert not r.ok and "must be a string" in r.message


async def test_a_schema_less_hub_fails_closed_rather_than_proposing_unchecked_values():
    class Src:
        def prints(self, *a):
            return history()
    reg = ToolRegistry()
    T.register_into(reg)
    r = await reg.call("tune_printer", {}, ToolContext(provider=None, cad=None, printer=PRINTER,
                                                       extra={"tuning_evidence": Src(), "reach": Reach(None)}))
    assert not r.ok and not r.shown


# ------------------------------------------------------------------------------------------------ the real ledger
def ledger_with(tmp_path, rows, *, settings=True):
    lg = Ledger(tmp_path / "ledger.sqlite")
    for i, (speed, outcome, mat) in enumerate(rows, 1):
        s = {**BASE, "outer_wall_speed": speed} if settings else None
        aid = lg.start_attempt("a1", settings=s, materials=[{"slot": "0", "type": mat}],
                               started_at=f"2026-10-{i:02d}T10:00:00Z")
        lg.finish_attempt(aid, outcome, ended_at=f"2026-10-{i:02d}T12:00:00Z")
    return lg


async def test_end_to_end_from_a_real_ledger_to_a_proposal(tmp_path):
    lg = ledger_with(tmp_path, [("60", "success", "PETG"), ("80", "success", "PETG"), ("200", "failed", "PETG"),
                                ("220", "failed", "PETG"), ("90", "success", "PLA")])
    ev = LedgerEvidence(lg).prints("a1", 50)
    assert len(ev) == 5 and {e.filament for e in ev} == {"PETG", "PLA"}
    r = await call(ev)
    (c,) = r.data["proposals"]
    assert (c["key"], c["to"]) == ("outer_wall_speed", "80") and r.data["groups"][0]["filament"] == "PETG"


async def test_a_ledger_that_never_recorded_settings_gets_an_honest_refusal_not_a_guess(tmp_path):
    """This is the live ledger today: 216 attempts, none with settings (measured on a copy)."""
    lg = ledger_with(tmp_path, [("60", "success", "PETG"), ("80", "success", "PETG"), ("200", "failed", "PETG"),
                                ("220", "failed", "PETG")], settings=False)
    r = await call(LedgerEvidence(lg).prints("a1", 50))
    assert r.ok and not r.shown and r.data["proposals"] == [] and r.data["status"] == "not_enough_evidence"
    assert "do not have enough prints" in r.message and "4 other PETG prints have no settings recorded" in r.message


def test_the_ledger_adapter_only_reads():
    """No write path: the only methods the adapter calls on the stores are these three readers. MUTATION: call
    `self._ledger.supersede(...)` or `self._asks.answer(...)` in the adapter."""
    import printerpilot_hub.ask.tuning_evidence as m
    tree = ast.parse(Path(m.__file__).read_text())
    called = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and isinstance(n.func.value, ast.Attribute) and n.func.value.attr in ("_ledger", "_asks")}
    assert called == {"attempts", "settings_blob", "print_info", "recent"}
