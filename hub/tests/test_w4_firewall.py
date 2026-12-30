"""Slice W4: what the hub says when Windows Firewall would keep a phone out.

The PowerShell call is replaced by a function returning a canned report, so what is pinned is the DECISION and the WORDS: which
combinations of profile, rule and default mean "phones cannot reach this PC", that the sentence says so in plain words and says the
desktop app still works, that an unreadable answer is silent, and that nothing here ever changes the firewall. The real PowerShell
call is run on the Windows runner (``scripts/windows_lan_smoke.py firewall``), which prints the raw report as a FINDING.

MUTATIONS: let a Block rule on a profile that is not in force count; let "no rule" read as allowed; make ``unknown`` carry a message;
drop the "still works" sentence; let a Public-only Allow rule satisfy a Private network.
"""
import asyncio
import json

import pytest

from printerpilot_hub import firewall, hostos
from printerpilot_hub.firewall import Verdict, decide

ON = lambda name, inbound="Block": {"name": name, "enabled": "True", "inbound": inbound}
OFF = lambda name: {"name": name, "enabled": "False", "inbound": "NotConfigured"}
RULE = lambda action, profile="Any", enabled="True", direction="Inbound": {"enabled": enabled, "direction": direction, "action": action, "profile": profile}


def report(categories=("Private",), profiles=None, rules=()):
    return {"categories": list(categories), "profiles": profiles or [ON("Domain"), ON("Private"), ON("Public")], "rules": list(rules)}


def test_an_enabled_allow_rule_for_the_program_means_phones_can_reach_it():
    v = decide(report(rules=[RULE("Allow", "Private, Public")]))
    assert v.state == "allowed" and v.message is None and v.phones_can_reach is True


def test_a_block_rule_is_the_cancel_click_and_the_message_says_so_in_plain_words():
    v = decide(report(rules=[RULE("Block", "Any")]))
    assert v.state == "blocked" and v.phones_can_reach is False
    for must in ("phones", "PrinterPilot", "Windows Firewall", "Allow an app through firewall", "Private"):
        assert must in v.message, must
    assert "still works" in v.message, "the desktop app beside the hub is not affected, and the customer must be told so"
    for jargon in ("TCP", "inbound", "port", "netsh", "profile"):
        assert jargon not in v.message


def test_a_block_rule_beats_an_allow_rule_for_the_same_program():
    """Windows evaluates Block before Allow. MUTATION: return "allowed" as soon as any Allow is seen."""
    assert decide(report(rules=[RULE("Allow"), RULE("Block")])).state == "blocked"


def test_no_rule_at_all_with_the_firewall_on_is_the_prompt_waiting_or_missed():
    v = decide(report(rules=[]))
    assert v.state == "no_rule" and v.phones_can_reach is False
    assert "phones" in v.message and "Allow access" in v.message and "still works" in v.message


def test_the_firewall_off_for_the_network_in_force_is_open_whatever_the_rules():
    assert decide(report(profiles=[ON("Domain"), OFF("Private"), ON("Public")], rules=[RULE("Block")])).state == "open"


def test_only_the_network_in_force_counts():
    """On a Private network a Block rule for Public does not apply, and an Allow for Public does not help. MUTATION: ignore the profile."""
    assert decide(report(categories=["Private"], rules=[RULE("Block", "Public")])).state == "no_rule"
    assert decide(report(categories=["Private"], rules=[RULE("Allow", "Public")])).state == "no_rule"
    assert decide(report(categories=["Public"], rules=[RULE("Block", "Public")])).state == "blocked"
    assert decide(report(categories=["DomainAuthenticated"], rules=[RULE("Allow", "Domain")])).state == "allowed"


def test_a_disabled_rule_or_an_outbound_rule_does_not_count():
    assert decide(report(rules=[RULE("Block", enabled="False")])).state == "no_rule"
    assert decide(report(rules=[RULE("Allow", direction="Outbound")])).state == "no_rule"


def test_a_default_of_allow_for_inbound_is_open():
    assert decide(report(profiles=[ON("Private", inbound="Allow"), ON("Public", inbound="Allow"), ON("Domain", inbound="Allow")])).state == "open"


def test_a_machine_with_no_network_profile_considers_every_profile():
    assert decide(report(categories=[], rules=[RULE("Block", "Public")])).state == "blocked"


def test_powershell_collapses_a_single_item_to_an_object_and_that_is_read_too():
    r = {"categories": "Private", "profiles": ON("Private"), "rules": RULE("Allow", "Private")}
    assert decide(r).state == "allowed"


@pytest.mark.parametrize("bad", [{}, {"profiles": []}, {"profiles": "x"}, {"categories": 5, "profiles": [None]}, None, "text", [1, 2]])
def test_an_unreadable_report_is_unknown_and_says_nothing(bad):
    v = decide(bad)
    assert v.state == "unknown" and v.message is None and v.phones_can_reach is None


def test_check_runs_powershell_with_the_exe_in_the_environment_and_reads_the_last_line():
    seen = {}

    def runner(argv, env, timeout):
        seen.update(argv=argv, env=env, timeout=timeout)
        return 0, "WARNING: noise\n" + json.dumps(report(rules=[RULE("Allow")])) + "\n"
    v = firewall.check(runner, exes=[r"C:\Python311\python.exe"])
    assert v.state == "allowed"
    assert seen["argv"][0] == "powershell.exe" and "-NoProfile" in seen["argv"] and "-NonInteractive" in seen["argv"]
    import base64
    assert base64.b64decode(seen["argv"][-1]).decode("utf-16-le") == firewall.SCRIPT, "the script travels encoded, so no quoting can mangle it"
    assert seen["env"]["PP_FW_EXE"] == r"C:\Python311\python.exe"
    assert seen["timeout"] > 5


def test_check_never_raises_and_never_alarms():
    assert firewall.check(lambda *a: (1, ""), exes=["x"]).state == "unknown"
    assert firewall.check(lambda *a: (0, "not json"), exes=["x"]).state == "unknown"
    assert firewall.check(lambda *a: (0, "[1,2]"), exes=["x"]).state == "unknown"

    def boom(*a):
        raise OSError("powershell.exe missing")
    v = firewall.check(boom, exes=["x"])
    assert v.state == "unknown" and v.message is None


def test_the_script_only_reads_it_never_changes_a_rule():
    """The module's promise. MUTATION: add New-/Set-/Remove-/Enable-NetFirewallRule to the script."""
    import re
    assert not re.search(r"\b(New|Set|Remove|Enable|Disable|Add)-NetFirewall|netsh\s+advfirewall\s+firewall\s+(add|set|delete)", firewall.SCRIPT, re.I)
    assert "Get-NetFirewallApplicationFilter" in firewall.SCRIPT


def test_the_rule_is_looked_for_under_the_launcher_and_the_real_interpreter():
    paths = firewall.program_paths()
    assert paths and all(isinstance(p, str) and p for p in paths)


# ---- what the hub shows ---------------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _reset():
    firewall._current = None
    yield
    firewall._current = None


def test_health_is_empty_on_a_mac_whatever_was_found(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    firewall._set(Verdict("blocked", firewall.MESSAGES["blocked"]))
    assert firewall.health() == {}


def test_health_on_windows_carries_the_state_and_the_sentence(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    assert firewall.health() == {}, "nothing is claimed before a check has run"
    firewall._set(Verdict("blocked", firewall.MESSAGES["blocked"]))
    h = firewall.health()["lan"]
    assert h["firewall"] == "blocked" and h["phones_can_reach_this_pc"] is False and "phones" in h["message"]
    firewall._set(Verdict("allowed"))
    assert firewall.health()["lan"] == {"firewall": "allowed", "phones_can_reach_this_pc": True, "message": None}


def test_a_blocked_answer_is_logged_once_as_a_warning_not_on_every_check(caplog):
    caplog.set_level("INFO")
    v = Verdict("blocked", firewall.MESSAGES["blocked"])
    firewall._set(v)
    firewall._set(v)
    assert sum("Windows Firewall is blocking" in r.message for r in caplog.records) == 1
    assert next(r for r in caplog.records if "blocking" in r.message).levelname == "WARNING"


async def test_watch_checks_until_allowed_then_stops_and_a_late_click_is_noticed():
    answers = iter([Verdict("no_rule", "m"), Verdict("no_rule", "m"), Verdict("allowed")])
    sleeps = []

    async def sleep(s):
        sleeps.append(s)
    await firewall.watch(lambda: next(answers), first_delay=3, every=120, sleep=sleep)
    assert sleeps == [3, 120, 120] and firewall.current().state == "allowed"


async def test_watch_gives_up_after_three_unreadable_answers():
    calls = []

    def check():
        calls.append(1)
        return Verdict("unknown")

    async def sleep(s):
        pass
    await firewall.watch(check, sleep=sleep)
    assert len(calls) == 3


async def test_watch_runs_the_slow_check_off_the_event_loop():
    """PowerShell takes seconds. MUTATION: call ``check_fn()`` directly in the coroutine: the loop stops for the whole call."""
    import threading
    import time
    ids = []

    def check():
        ids.append(threading.get_ident())
        time.sleep(0.3)
        return Verdict("allowed")
    ticks = []

    async def ticker():
        for _ in range(10):
            ticks.append(1)
            await asyncio.sleep(0.03)

    async def sleep(s):
        pass
    await asyncio.gather(firewall.watch(check, sleep=sleep), ticker())
    assert ids and ids[0] != threading.get_ident() and len(ticks) == 10
