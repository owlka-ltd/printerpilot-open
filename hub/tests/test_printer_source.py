"""Reading a printer's own config and macros: the driver, the routes, the selection, and the question answered from them.
Everything runs against a fake Moonraker that records every request; nothing here touches a real printer or the network."""
import json

import pytest

from ask_helpers import SeqProvider, install, wire
from printer_source_helpers import API, PW, SECRET_VALUES, FakeMoonraker
from printerpilot_hub import printer_source as ps
from printerpilot_hub import redact
from printerpilot_hub.ask import why
from printerpilot_hub.drivers.base import BadArgs, Unsupported
from printerpilot_hub.drivers.bambu import BambuDriver
from test_server import hub  # noqa: F401  (a fixture)


@pytest.fixture
async def mr():
    f = FakeMoonraker()
    await f.start()
    yield f
    await f.stop()


@pytest.fixture
async def rig(hub, mr):  # noqa: F811
    """The hub's sv08-max printer, but backed by the REAL Moonraker driver talking to the fake."""
    d = mr.driver()
    hub.ctx.manager.drivers["sv08-max"] = d
    hub.ctx.manager.entries["sv08-max"].update({"brand": "Sovol", "model": "SV08 Max"})
    hub.mr = mr
    yield hub
    await d._session.close()


def writes(mr):
    return [r for r in mr.requests if r[0] != "GET"]


# ------------------------------------------------------------------------------------------------ routes
async def test_config_file_list_marks_what_can_be_read(rig):
    j = await (await rig.get("/v1/printers/sv08-max/config", headers=rig.h)).json()
    wire("printer-config-files", j)                       # the phone decodes this exact shape (PrinterSourceTests)
    by = {f["path"]: f for f in j["files"]}
    assert by["printer.cfg"]["readable"] is True and by["moonraker.conf.bkp"]["readable"] is True
    assert by["Macro.cfg.bak-2026-04-07"]["readable"] is True              # backups are read by the same rule as any file
    assert by["gcode_profile.json"]["readable"] is False and by["gcode_profile.json"]["why_not"]
    assert j["count"] == len(j["files"])


async def test_reading_a_file_hides_only_credential_options_and_says_which(rig):
    """MUTATION: return the raw bytes from MoonrakerDriver.read_config_file (skip printer_source.redact_file)."""
    j = await (await rig.get("/v1/printers/sv08-max/config/file?path=printer.cfg", headers=rig.h)).json()
    wire("printer-config-file", j)
    assert "s3cretSpoolman99" not in j["text"] and "serial: /dev/x" in j["text"] and "M117 hi" in j["text"]
    assert j["hidden"] == [{"option": "api_key", "where": "[spoolman]"}] and "api_key [spoolman]" in j["note"]
    assert j["redacted"] == 1 and "s3cretSpoolman99" not in json.dumps(j)


async def test_a_backup_is_judged_by_the_same_rule_not_its_extension(rig):
    j = await (await rig.get("/v1/printers/sv08-max/config/file?path=moonraker.conf.bkp", headers=rig.h)).json()
    assert PW not in j["text"] and j["hidden"][0]["option"] == "password"


async def test_include_secrets_shows_them(rig):
    """MUTATION: ignore include_secrets in get_config_file."""
    j = await (await rig.get("/v1/printers/sv08-max/config/file?path=printer.cfg&include_secrets=1", headers=rig.h)).json()
    assert "s3cretSpoolman99" in j["text"] and j["hidden"] == [] and j["note"] is None


async def test_nothing_hidden_means_no_note(rig):
    j = await (await rig.get("/v1/printers/sv08-max/config/file?path=moonraker.conf", headers=rig.h)).json()
    assert j["hidden"] == [] and j["note"] is None and "[authorization]" in j["text"] and "10.0.0.0/8" in j["text"]


@pytest.mark.parametrize("path,status", [("../etc/passwd", 422), ("../printer.cfg", 422), ("a/../printer.cfg", 422), ("/etc/passwd", 422), ("a//b.cfg", 422), ("gcode_profile.json", 422),
                                         ("nope.cfg", 404), ("blob.cfg", 422), ("", 422)])
async def test_a_bad_file_name_is_refused_plainly(rig, path, status):
    """MUTATION: drop safe_path / readable_name / the NUL check."""
    r = await rig.get("/v1/printers/sv08-max/config/file?path=" + path, headers=rig.h)
    j = await r.json()
    assert r.status == status and j["reason"] and ("fix" in j)


async def test_the_macros_route_gives_every_body_with_secrets_hidden_by_name(rig):
    j = await (await rig.get("/v1/printers/sv08-max/config/macros", headers=rig.h)).json()
    wire("printer-macros", j)
    by = {m["name"]: m for m in j["macros"]}
    assert j["count"] == len(j["macros"]) == 6 and by["resume"]["renamed_from"] == "RESUME_BASE"
    assert "_TOOLHEAD_PARK_PAUSE_CANCEL" in by["resume"]["gcode"] and "G28 Z" in by["resume"]["gcode"]
    assert by["resume"]["variables"] == {"state": "idle"} and by["resume"]["description"] == "Resume the print"
    blob = json.dumps(j)
    for v in SECRET_VALUES:
        assert v not in blob
    assert {h["option"] for h in j["hidden"]} == {"X-Api-Key", "variable_api_key"} and "X-Api-Key in macro notify" in j["note"]
    j2 = await (await rig.get("/v1/printers/sv08-max/config/macros?include_secrets=true", headers=rig.h)).json()
    assert API in json.dumps(j2) and j2["hidden"] == []


async def test_these_routes_are_read_only_end_to_end(rig):
    """No route writes, and no request reached the printer other than a GET. MUTATION: add any write route or driver POST."""
    for path in ("/config", "/config/file?path=printer.cfg", "/config/macros"):
        assert (await rig.get("/v1/printers/sv08-max" + path, headers=rig.h)).status == 200
        for m in ("post", "put", "patch", "delete"):
            assert (await getattr(rig, m)("/v1/printers/sv08-max" + path.split("?")[0], headers=rig.h)).status == 405
    assert writes(rig.mr) == [] and rig.mr.requests
    routes = [(r.method, r.resource.canonical) for r in rig.server.app.router.routes() if "/config" in r.resource.canonical and r.method != "HEAD"]
    assert routes and {m for m, _ in routes} == {"GET"}


async def test_config_routes_need_the_token(rig):
    for p in ("/config", "/config/file?path=printer.cfg", "/config/macros"):
        assert (await rig.get("/v1/printers/sv08-max" + p)).status == 401


async def test_unknown_printer_and_unconnected_printer(rig):
    assert (await rig.get("/v1/printers/nope/config/macros", headers=rig.h)).status == 404
    rig.ctx.manager.drivers.pop("sv08-max")
    assert (await rig.get("/v1/printers/sv08-max/config/macros", headers=rig.h)).status == 502


async def test_a_bambu_printer_says_it_has_no_macros(rig):
    """MUTATION: remove the Bambu overrides and the base sentence ('does not let the hub read') replaces the honest one."""
    d = BambuDriver({"id": "a1", "family": "bambu"}, "x")
    for call in (d.macros, d.config_files, lambda: d.read_config_file("printer.cfg")):
        with pytest.raises(Unsupported) as e:
            await call()
        assert "Bambu" in e.value.fix and "cannot show how it decided" in e.value.fix


async def test_the_filter_failing_sends_nothing(rig, monkeypatch):
    """MUTATION: swallow RedactionError in the driver and return the raw text."""
    def boom(line, where=""):
        raise ValueError("x")
    monkeypatch.setattr(redact, "redact_line", boom)
    for p in ("/config/file?path=printer.cfg", "/config/macros"):
        r = await rig.get("/v1/printers/sv08-max" + p, headers=rig.h)
        j = await r.json()
        assert r.status == 502 and "filter failed" in j["fix"] and "s3cretSpoolman99" not in json.dumps(j)


# ------------------------------------------------------------------------------------------------ selection
def macros_of(mr):
    return ps.macros_from_settings(mr.settings)["macros"]


def test_a_macro_named_in_the_question_is_picked_with_its_callees_two_deep():
    """MUTATION: set CALL_DEPTH to 0 (or delete the expansion loop) and `leaf` and `mid` go missing."""
    m = ps.macros_from_settings({"gcode_macro top": {"gcode": "  mid\n"}, "gcode_macro mid": {"gcode": "  leaf\n"},
                                 "gcode_macro leaf": {"gcode": "  G1 X1\n"}, "gcode_macro other": {"gcode": "  G1\n"},
                                 "gcode_macro too_deep": {"gcode": "  G1\n"}})["macros"]
    sel = {s["name"]: s["why"] for s in ps.select_macros(m, "what does top do", fallback_family=False)}
    assert sel == {"top": ["named in your question"], "mid": ["called by top"], "leaf": ["called by mid"]}


def test_a_macro_named_in_the_question_is_picked_and_62_are_not_dumped():
    m = ps.macros_from_settings(__import__("printer_source_helpers").SETTINGS)["macros"]
    sel = {s["name"]: s["why"] for s in ps.select_macros(m, "what does my resume macro do?")}
    assert "named in your question" in sel["resume"] and "_toolhead_park_pause_cancel" in sel
    assert "mainled_on" not in sel and "notify" not in sel


def test_the_pause_resume_cancel_family_comes_with_a_stop_question():
    m = ps.macros_from_settings(__import__("printer_source_helpers").SETTINGS)["macros"]
    sel = {s["name"] for s in ps.select_macros(m, "why did it home Z in the middle of the print?")}
    assert {"resume", "pause", "cancel_print"} <= sel                      # "home" is a trigger word
    assert "mainled_on" not in sel


def test_a_question_that_points_nowhere_gets_the_family_only_when_asked_to():
    m = ps.macros_from_settings(__import__("printer_source_helpers").SETTINGS)["macros"]
    assert ps.select_macros(m, "how are you", fallback_family=False) == []
    assert {s["name"] for s in ps.select_macros(m, "how are you")} >= {"resume"}


def test_what_the_print_called_is_picked_and_says_so():
    m = ps.macros_from_settings(__import__("printer_source_helpers").SETTINGS)["macros"]
    sel = {s["name"]: s["why"] for s in ps.select_macros(m, "it looked odd", called=["mainled_on"], fallback_family=False,
                                                         gcode="NOTIFY\nG1 X1\n")}
    assert sel["mainled_on"] == ["called during the print"] and sel["notify"] == ["called by the print's G-code"]


def test_a_renamed_builtin_is_flagged_as_not_read():
    m = ps.macros_from_settings(__import__("printer_source_helpers").SETTINGS)["macros"]
    notes = ps.renamed_notes(m, ps.select_macros(m, "resume"))
    assert any("RESUME_BASE" in n and "was not read" in n for n in notes)


# ------------------------------------------------------------------------------------------------ the question
ASK = "/v1/ask/why"


async def ask(rig, body):
    return await rig.post(ASK, json=body, headers=rig.h)


async def test_the_answer_is_given_the_macros_that_matter_and_names_them(rig):
    """MUTATION: stop calling add_printer_source (no macros reach the model), or list names not actually sent."""
    p = install(rig.ctx, SeqProvider(text="Your resume macro runs G28 Z."))
    j = await (await ask(rig, {"question": "why did resume home Z?", "subject": {"kind": "printer", "printer": "sv08-max"}})).json()
    assert j["answered"] is True and j["answer"] == "Your resume macro runs G28 Z."
    sent = json.loads(p.calls[0][1])
    facts = sent["context"]["risk_findings"][0]["facts"]
    labels = [f["label"] for f in facts]
    listed = next(f for f in facts if f["label"].startswith("macros read"))["value"]
    names = [x["name"] for x in listed]
    assert "resume" in names and "_toolhead_park_pause_cancel" in names and "mainled_on" not in names
    assert all(f"macro {n}" in labels for n in names) and not any(l.startswith("macro ") and l[6:] not in names for l in labels)
    body = next(f for f in facts if f["label"] == "macro resume")["value"]
    assert "G28 Z" in body["G-code"] and body["replaces the built-in"] == "RESUME_BASE"
    assert "CITE each one by its exact name" in sent["question"] and "was not read" in sent["question"]
    assert j["based_on"] == [f["label"] for f in facts]                    # the answer says what it rested on


async def test_no_credential_reaches_the_model_or_the_phone(rig):
    """MUTATION: remove the redaction in macros_from_settings and the second pass in answer_why; the secret reaches the provider."""
    p = install(rig.ctx, SeqProvider(text="ok"))
    r = await ask(rig, {"question": "what does notify do?", "subject": {"kind": "printer", "printer": "sv08-max"}})
    j = await r.json()
    wire_to_model = json.dumps([c[1] for c in p.calls])
    for v in SECRET_VALUES:
        assert v not in wire_to_model and v not in json.dumps(j)
    facts = json.loads(p.calls[0][1])["context"]["risk_findings"][0]["facts"]
    hidden = next(f for f in facts if f["label"].startswith("values hidden"))["value"]
    assert "X-Api-Key in macro notify" in hidden and "include them" in hidden
    assert "values hidden" in "".join(p.calls[0][1]) and "name" in json.loads(p.calls[0][1])["question"]


async def test_the_second_filter_catches_a_gatherer_that_forgot_the_first(rig):
    """MUTATION: remove _scrub from answer_why."""
    f = why.Facts("printer", "p")
    f.add("macros read from the printer (x)", [{"name": "m"}])
    f.add("macro m", {"G-code": f"curl -H 'X-Api-Key: {API}'"})
    f.source_read = True
    p = SeqProvider(text="ok")
    await why.answer_why(p, "q", f)
    assert API not in p.calls[0][1] and "[hidden]" in p.calls[0][1]


async def test_include_secrets_in_the_question_sends_them(rig):
    p = install(rig.ctx, SeqProvider(text="ok"))
    await ask(rig, {"question": "what does notify do?", "include_secrets": True,
                    "subject": {"kind": "printer", "printer": "sv08-max"}})
    assert API in p.calls[0][1]
    p2 = install(rig.ctx, SeqProvider(text="ok"))
    await ask(rig, {"question": "what does notify do?", "include_secrets": "yes",     # only a real true counts
                    "subject": {"kind": "printer", "printer": "sv08-max"}})
    assert API not in p2.calls[0][1]


async def test_a_printer_whose_macros_cannot_be_read_is_told_so_and_the_model_is_not_asked(rig):
    """MUTATION: remove the unreadable early return and the model answers from how Klipper usually behaves."""
    rig.ctx.manager.drivers["sv08-max"] = BambuDriver({"id": "sv08-max", "family": "bambu"}, "x")
    p = install(rig.ctx, SeqProvider(text="Klipper usually does X"))
    j = await (await ask(rig, {"question": "why did resume home Z?", "subject": {"kind": "printer", "printer": "sv08-max"}})).json()
    assert j["answered"] is False and "could not read this printer's macros" in j["answer"] and "closed" in j["answer"]
    assert p.calls == []


async def test_a_disconnected_printer_is_a_fact_not_a_guess(rig):
    rig.ctx.manager.drivers.pop("sv08-max")
    p = install(rig.ctx, SeqProvider(text="x"))
    j = await (await ask(rig, {"question": "why?", "subject": {"kind": "printer", "printer": "sv08-max"}})).json()
    assert j["answered"] is False and "not connected" in j["answer"] and p.calls == []


async def test_a_print_question_about_pausing_brings_the_macros_and_one_about_colour_does_not(rig):
    """MUTATION: always add the macros (prompt bloat) or never add them."""
    lg = rig.ctx.ledger
    aid = lg.start_attempt("sv08-max")
    p = install(rig.ctx, SeqProvider(text="ok"))
    await ask(rig, {"question": "why did it home Z when I resumed?", "subject": {"kind": "print", "id": aid}})
    labels = [f["label"] for f in json.loads(p.calls[0][1])["context"]["risk_findings"][0]["facts"]]
    assert "macro resume" in labels
    p2 = install(rig.ctx, SeqProvider(text="ok"))
    await ask(rig, {"question": "why is the colour wrong?", "subject": {"kind": "print", "id": aid}})
    labels2 = [f["label"] for f in json.loads(p2.calls[0][1])["context"]["risk_findings"][0]["facts"]]
    assert not any(l.startswith("macro ") for l in labels2)


async def test_the_capabilities_list_includes_the_new_subject_and_its_limits(rig):
    j = await (await rig.get("/v1/ask", headers=rig.h)).json()
    assert "printer" in j["why"]["subjects"]
    assert any("firmware source" in c for c in j["why"]["cannot"]) and any("Bambu" in c for c in j["why"]["cannot"])


async def test_a_print_question_on_a_printer_with_no_macros_is_not_cluttered_with_a_could_not_read_fact(rig):
    """The gate on the print subject: a colour question must not read the printer at all. MUTATION: drop the gate in _why_facts
    (so every print question reads, and a Bambu print question gains a 'macros could NOT be read' fact)."""
    rig.ctx.manager.drivers["sv08-max"] = BambuDriver({"id": "sv08-max", "family": "bambu"}, "x")
    aid = rig.ctx.ledger.start_attempt("sv08-max")
    p = install(rig.ctx, SeqProvider(text="ok"))
    await ask(rig, {"question": "why is the colour wrong?", "subject": {"kind": "print", "id": aid}})
    labels = [f["label"] for f in json.loads(p.calls[0][1])["context"]["risk_findings"][0]["facts"]]
    assert not any("macros" in l or l.startswith("firmware source") for l in labels)
