"""Why the print came out like that: the join, and the citation check that stops an invented cause reaching the customer.

The tests that matter most here are the three in "INVENTION" below. The user's standing rule is that a hypothesis relayed to
him is a CLAIM, and the single thing that would make this feature worse than nothing is a confident wrong cause.
"""
from __future__ import annotations

import json

import pytest

from ask_helpers import SeqProvider
from printerpilot_hub.llm.evals.fake import ScriptedProvider
from printerpilot_hub import postprint
from printerpilot_hub.llm.errors import CapabilityMissing, ProviderError
from printerpilot_hub.postprint import Bundle, gather, gcode_header, verify


def bundle_with(*facts: tuple[str, str, object]) -> Bundle:
    b = Bundle(print_key="moonraker:00019A", title="t")
    for source, label, value in facts:
        b.add(source, label, value)
    return b


def cause(ref="E1", quote="bed_temp: 55", text="The bed ran cold.", confidence="likely", change="Raise the bed to 60."):
    return {"cause": text, "confidence": confidence, "change": change,
            "evidence": [{"ref": ref, "quote": quote}]}


def answered(*causes, cannot_tell="", next_step=""):
    return {"causes": list(causes), "cannot_tell": cannot_tell, "next_step": next_step}


CONFIG = ("config", "the printer's configuration file printer.cfg",
          "[heater_bed]\nsensor_type: Generic 3950\nbed_temp: 55\nmax_power: 1.0")


# ============================================================================================ INVENTION
def test_a_cause_citing_a_fact_that_does_not_exist_is_not_shown():
    """It must not be able to cite a log line or a config file that is not in the bundle at all.

    MUTATION: drop the `bundle.find(ref) is None` branch in verify() and a cause pointing at E99 -- a fact nobody
    gathered -- is shown to the customer as evidence-backed.
    """
    b = bundle_with(CONFIG)
    d = verify(answered(cause(ref="E99")), b)
    assert d.causes == [], "a cause citing a fact that does not exist must never be shown"
    assert len(d.dropped) == 1
    assert "E99" in d.dropped[0]["why"] and "not one of the facts I have" in d.dropped[0]["why"]


def test_a_cause_quoting_a_config_value_it_did_not_read_is_not_shown():
    """It must not be able to claim a config value it did not read.

    MUTATION: drop the quote-containment check and "your bed is set to 60" is reported as read out of a config file
    that plainly says 55 -- the exact confident invention this whole module exists to prevent.
    """
    b = bundle_with(CONFIG)
    d = verify(answered(cause(quote="bed_temp: 60")), b)
    assert d.causes == []
    assert "that is not in it" in d.dropped[0]["why"] and "E1" in d.dropped[0]["why"]


def test_a_cause_citing_a_log_line_nobody_recorded_is_not_shown():
    b = bundle_with(("window", "what the printer was doing during the print, as the hub recorded it",
                     [{"kind": "state", "what": "print ended: complete"}]))
    invented = cause(ref="E1", quote="Shutdown due to MCU 'mcu' shutdown: Timer too close")
    d = verify(answered(invented), b)
    assert d.causes == [] and "that is not in it" in d.dropped[0]["why"]


def test_a_cause_whose_quote_really_is_in_the_fact_survives_with_its_evidence():
    """The other half: a genuine citation must get through, or the feature does nothing."""
    b = bundle_with(CONFIG)
    d = verify(answered(cause()), b)
    assert len(d.causes) == 1
    c = d.causes[0]
    assert c.cause == "The bed ran cold." and c.change == "Raise the bed to 60."
    assert c.evidence == [{"ref": "E1", "label": CONFIG[1], "quote": "bed_temp: 55"}]
    assert d.dropped == []


def test_a_quote_retyped_with_different_spacing_still_counts():
    """A model re-typing a value out of JSON will not match byte for byte, and that is not dishonesty."""
    b = bundle_with(CONFIG)
    assert len(verify(answered(cause(quote="bed_temp:   55")), b).causes) == 1
    assert len(verify(answered(cause(quote="BED_TEMP: 55")), b).causes) == 1


def test_a_quote_out_of_a_structured_fact_counts():
    b = bundle_with(("print", "how long it ran", "4h 30m (started 2025-04-06T13:50:09Z, ended 2025-04-06T18:20:22Z)"))
    assert len(verify(answered(cause(quote="4h 30m")), b).causes) == 1


def test_a_cause_that_cites_nothing_at_all_is_not_shown():
    b = bundle_with(CONFIG)
    d = verify(answered({"cause": "Probably warping.", "confidence": "likely", "change": "", "evidence": []}), b)
    assert d.causes == [] and "cited no evidence" in d.dropped[0]["why"]


def test_a_quote_too_small_to_mean_anything_is_not_evidence():
    """A one-character or punctuation quote occurs in almost every fact, so it would pass containment while citing
    nothing -- a cause with the APPEARANCE of evidence, which is worse than one openly citing none.

    MUTATION: drop the MIN_QUOTE_CHARS check and `"quote": ":"` carries a cause through against any fact at all.
    """
    b = bundle_with(CONFIG)
    for junk in (":", '"', "0", "5", "-", "[", ". ", "::", "--"):
        d = verify(answered(cause(quote=junk)), b)
        assert d.causes == [], f"{junk!r} must not count as evidence"
        assert "too small to mean anything" in d.dropped[0]["why"], f"{junk!r}: {d.dropped[0]['why']}"
    for blank in (" ", "\n", "\t", ""):           # nothing at all: rejected by the earlier branch, same outcome
        d = verify(answered(cause(quote=blank)), b)
        assert d.causes == [] and "without quoting anything" in d.dropped[0]["why"]


def test_the_short_quotes_that_genuinely_matter_still_count():
    """The floor must not reject a real one: a temperature, a nozzle size and a filament name are all 2-3 characters."""
    b = bundle_with(("gcode", "the G-code header of the file that was printed",
                     {"first layer bed temperature (C)": "55", "nozzle diameter (mm)": "0.4",
                      "filament type": "PLA"}))
    for real in ("55", "0.4", "PLA"):
        assert len(verify(answered(cause(quote=real)), b).causes) == 1, f"{real!r} is a real quote"


def test_a_cause_that_cites_a_real_fact_without_quoting_it_is_not_shown():
    b = bundle_with(CONFIG)
    d = verify(answered({"cause": "Bed too cold.", "confidence": "likely", "change": "",
                         "evidence": [{"ref": "E1", "quote": ""}]}), b)
    assert d.causes == [] and "without quoting anything" in d.dropped[0]["why"]


def test_one_good_citation_is_enough_even_if_another_is_bad():
    b = bundle_with(CONFIG, ("print", "chamber temperature at start (C)", 33.1))
    c = {"cause": "Bed cold.", "confidence": "possible", "change": "",
         "evidence": [{"ref": "E1", "quote": "bed_temp: 55"}, {"ref": "E99", "quote": "nope"}]}
    d = verify(answered(c), b)
    assert len(d.causes) == 1
    assert d.causes[0].evidence == [{"ref": "E1", "label": CONFIG[1], "quote": "bed_temp: 55"}], \
        "only the citation that checked out may be shown"


def test_the_dropped_causes_are_reported_rather_than_hidden():
    """A dropped cause is not a secret: the customer is told something was not shown, and why."""
    b = bundle_with(CONFIG)
    d = verify(answered(cause(ref="E99"), cause()), b)
    assert len(d.causes) == 1 and len(d.dropped) == 1
    assert d.to_dict()["not_shown"] == d.dropped


# ============================================================================================ confidence
def test_confidence_is_said_and_the_words_mean_different_things():
    """Are different claims, so they must not render the same."""
    b = bundle_with(CONFIG)
    d = verify(answered(cause(confidence="likely"), cause(text="Or draughts.", confidence="possible")), b)
    assert [c.confidence for c in d.causes] == ["likely", "possible"]
    shown = [c.to_dict()["how_sure"] for c in d.causes]
    assert shown == ["Most likely", "Possible"] and len(set(shown)) == 2


def test_an_unrecognised_confidence_word_claims_less_not_more():
    """MUTATION: pass the model's word through and "certain" / "definitely" reaches the customer as a stronger claim
    than the vocabulary allows."""
    b = bundle_with(CONFIG)
    for word in ("certain", "definitely", "high", "", None, 0.9):
        d = verify(answered(cause(confidence=word)), b)
        assert d.causes[0].confidence == "unsure"
        assert d.causes[0].to_dict()["how_sure"] == "Not sure"


def test_the_most_likely_cause_is_listed_first():
    b = bundle_with(CONFIG)
    d = verify(answered(cause(text="c1", confidence="unsure"), cause(text="c2", confidence="likely"),
                        cause(text="c3", confidence="possible")), b)
    assert [c.cause for c in d.causes] == ["c2", "c3", "c1"]


def test_no_more_than_three_causes_reach_the_customer():
    b = bundle_with(CONFIG)
    d = verify(answered(*[cause(text=f"c{n}") for n in range(8)]), b)
    assert len(d.causes) == postprint.MAX_CAUSES == 3


# ============================================================================================ cannot tell
def test_when_it_cannot_tell_it_says_so_and_gives_a_next_step():
    """"I could not tell" with a next step is a better answer than a confident wrong cause."""
    b = bundle_with(CONFIG)
    d = verify(answered(cannot_tell="I cannot see the first layer in what I have.",
                        next_step="Print the first layer again and photograph a corner."), b)
    assert d.causes == [] and d.answered is True
    assert d.cannot_tell == "I cannot see the first layer in what I have."
    assert d.next_step == "Print the first layer again and photograph a corner."


def test_every_cause_being_dropped_still_leaves_an_honest_answer():
    """MUTATION: leave cannot_tell empty when nothing survives and the customer gets a blank screen after asking for
    help, with no clue that anything was considered."""
    b = bundle_with(CONFIG)
    d = verify(answered(cause(ref="E99")), b)
    assert d.causes == [] and d.cannot_tell == postprint.CANNOT_TELL_DEFAULT and d.dropped


def test_a_next_step_is_kept_alongside_real_causes_too():
    b = bundle_with(CONFIG)
    d = verify(answered(cause(), next_step="Send a photo of the corner."), b)
    assert len(d.causes) == 1 and d.next_step == "Send a photo of the corner."


# ============================================================================================ the model call
async def test_no_facts_means_the_model_is_never_asked():
    """MUTATION: remove the empty-bundle early return and a model is asked why a print failed when nothing at all is
    recorded about it, which produces general advice in the voice of someone who looked."""
    p = SeqProvider()
    d = await postprint.diagnose(p, Bundle(print_key="k"))
    assert d.answered is False and d.cannot_tell == postprint.NOTHING and p.calls == []


async def test_prose_where_structure_was_asked_for_is_not_repeated_as_a_diagnosis():
    """MUTATION: fall back to showing the prose and an unverifiable claim reaches the customer wearing the same
    clothes as a verified one."""
    p = SeqProvider(text="Honestly it looks like the bed was at 60 and the nozzle was clogged.")
    d = await postprint.diagnose(p, bundle_with(CONFIG))
    assert d.answered is False and d.causes == []
    assert "could not check against the evidence" in d.cannot_tell or "not going to repeat" in d.cannot_tell
    assert "60" not in d.cannot_tell and "clogged" not in d.cannot_tell
    assert d.bundle["facts"], "what was gathered is still shown"


async def test_the_model_is_given_the_facts_with_their_refs_and_told_the_rules():
    b = bundle_with(CONFIG)
    p = SeqProvider(text=json.dumps(answered(cause())))
    d = await postprint.diagnose(p, b)
    assert len(d.causes) == 1
    sent = json.loads(p.calls[0][1])
    assert sent["context"]["risk_findings"][0]["ref"] == "E1"
    assert "quote the exact text" in sent["question"]
    assert "will be deleted before the customer sees it" in sent["question"]
    assert "Do not inflate" in sent["question"]


async def test_a_provider_that_fails_leaves_the_evidence_and_claims_nothing():
    p = SeqProvider(error=ProviderError("down", "try later"))
    d = await postprint.diagnose(p, bundle_with(CONFIG))
    assert d.answered is False and d.causes == [] and d.bundle["facts"]


async def test_the_customers_own_question_is_passed_on_without_replacing_the_rules():
    b = bundle_with(CONFIG)
    p = SeqProvider(text=json.dumps(answered(cause())))
    await postprint.diagnose(p, b, question="is my bed warped?")
    sent = json.loads(p.calls[0][1])
    assert "is my bed warped?" in sent["question"] and "quote the exact text" in sent["question"]


async def test_hidden_option_names_are_named_to_the_model():
    """Fail OPEN and say what was hidden: a value we withheld must not look like a value that was not there."""
    b = bundle_with(CONFIG)
    b.hidden.append("moonraker_api_key")
    p = SeqProvider(text=json.dumps(answered(cause())))
    await postprint.diagnose(p, b)
    assert "moonraker_api_key" in json.loads(p.calls[0][1])["question"]


# ============================================================================================ the bundle
def test_the_bundle_says_which_evidence_it_had_and_which_it_could_not_see():
    """The diagnosis must say which evidence it had. MUTATION: stop recording `missing` and a diagnosis built on two
    facts looks exactly like one built on ten."""
    b = gather({"attempt_id": "01A", "printer_id": "sv08-max", "outcome": "success", "brand": "Sovol"})
    d = b.to_dict()
    assert "the print record (how long it ran, pauses, layer reached)" in d["looked_at"]
    missing = {m["source"] for m in d["could_not_see"]}
    assert {"photo", "gcode", "settings", "config", "history", "materials"} <= missing
    for m in d["could_not_see"]:
        assert m["why"].strip(), "every missing source must say WHY it is missing"


def test_a_sliced_file_that_was_not_available_says_so_in_words_a_person_understands():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"})
    why = next(m["why"] for m in b.missing if m["source"] == "gcode")
    assert "printer's own screen" in why or "SD card" in why


def test_klippys_own_log_is_named_as_not_read():
    """`printer_source` refuses to read logs on purpose, so the answer must not imply it read one."""
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"})
    assert any("klippy.log" in m["why"] for m in b.missing)
    note = next(m["why"] for m in b.missing if "klippy.log" in m["why"])
    assert "what the hub recorded" in note


def test_the_diagnosis_runs_with_no_photo_at_all():
    """A photo is never required: the diagnosis must still run on the file and the machine alone."""
    b = gather({"attempt_id": "01A", "printer_id": "sv08-max", "outcome": "failed", "failure_class": "adhesion",
                "failed_at_layer": 3})
    assert b.items, "there must be something to reason from without a photo"
    assert any(m["source"] == "photo" for m in b.missing)


def test_what_the_customer_said_is_part_of_the_evidence():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"}, rating="poor",
               note="rough on one side")
    labels = [i.label for i in b.items]
    assert "what you said about this print" in labels and "what you added in your own words" in labels


def test_every_fact_has_a_unique_ref_so_a_citation_is_unambiguous():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success", "brand": "Sovol",
                "nozzle_diameter": 0.4, "chamber_temp_at_start": 33.1}, rating="poor")
    refs = [i.ref for i in b.items]
    assert len(refs) == len(set(refs)) and all(r.startswith("E") for r in refs)
    assert b.find("e1") is not None and b.find("E1") is b.items[0] and b.find("nope") is None


def test_a_fact_with_no_value_is_not_added_as_an_empty_one():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": None})
    assert all(i.value not in (None, "", [], {}) for i in b.items)


def test_the_printers_file_name_is_offered_as_a_name_not_parsed_into_settings():
    """A slicer writes the material and its own estimate into the file name. "the name says 7h38m" is a fact;
    "the layer height was 0.2" inferred from a name is not, so nothing here turns a name into settings."""
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"},
               printer_file="Sovol SV08 MAX_Owl_lanterns_set_PLA_0.2_7h38m.gcode")
    it = next(i for i in b.items if "name of the file" in i.label)
    assert it.value == "Sovol SV08 MAX_Owl_lanterns_set_PLA_0.2_7h38m.gcode"
    assert not any("layer height" in i.label for i in b.items)
    assert any(m["source"] == "settings" for m in b.missing), "a file name is not a record of the settings used"


def test_a_file_that_could_not_be_read_is_named_with_its_reason():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"},
               unreadable=[{"source": "config", "what": "the printer's file printer.cfg",
                            "why": "it could not be read from the printer (timeout)."}])
    assert {"source": "config", "what": "the printer's file printer.cfg",
            "why": "it could not be read from the printer (timeout)."} in b.missing


def test_redacted_option_names_are_collected_for_the_customer():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"},
               config_files=[{"path": "moonraker.conf", "text": "[authorization]\nkey: [hidden]",
                              "hidden": [{"option": "key", "where": "moonraker.conf"}]}])
    assert b.hidden == ["key"] and b.to_dict()["hidden_values"] == ["key"]


def test_a_very_large_bundle_is_trimmed_from_the_end_so_the_headline_facts_survive():
    b = Bundle()
    b.add("print", "the headline", "x")
    for n in range(400):
        b.add("config", f"filler {n}", "y" * 400)
    before = len(b.items)
    b.trim()
    out = b.for_model()
    assert len(json.dumps(out)) <= postprint.MAX_BUNDLE_CHARS
    assert out[0]["label"] == "the headline" and len(out) < before


def test_a_fact_dropped_for_room_is_named_rather_than_dropped_silently():
    """MUTATION: pop the tail without appending to `missing` and the answer claims to have looked at a source it
    never showed the model -- the same lie as never gathering it."""
    b = Bundle()
    for n in range(400):
        b.add("config", f"filler {n}", "y" * 400)
    b.trim()
    reasons = [m["why"] for m in b.missing]
    assert reasons, "a fact removed to make room must be reported"
    assert any("not room to include it" in r for r in reasons)


def test_a_single_huge_file_is_shortened_and_said_to_be_shortened_not_dropped():
    """An SV08 Max printer.cfg is 47 KB. It used to blow the budget and vanish from the prompt while
    `looked_at` still said the configuration had been read.

    MUTATION: drop the per-fact shortening and the config fact is popped whole, so the printer's own configuration is
    claimed as evidence and never shown to the model.
    """
    b = Bundle()
    b.add("config", "the printer's configuration file printer.cfg", "[heater_bed]\n" + "x" * 60000)
    b.trim()
    assert len(b.items) == 1, "the configuration must survive, shortened, not be dropped"
    assert b.items[0].value.startswith("[heater_bed]"), "the top of the file is the part that matters"
    assert b.items[0].value.endswith(postprint.TRUNCATED)
    assert any("only its first" in m["why"] for m in b.missing)


def test_what_the_model_saw_is_what_a_quote_is_checked_against():
    """After trimming, the shown evidence, the prompt and the citation check must be the same text."""
    b = Bundle()
    b.add("config", "printer.cfg", "[heater_bed]\nbed_temp: 55\n" + "x" * 60000 + "\nsecret_tail: 99")
    b.trim()
    assert len(verify(answered(cause(quote="bed_temp: 55")), b).causes) == 1
    d = verify(answered(cause(quote="secret_tail: 99")), b)
    assert d.causes == [], "a quote from the part that was cut was never shown and must not be accepted"
    assert b.to_dict()["facts"][0]["value"] == b.items[0].text()


def test_the_customers_own_photo_is_not_the_first_thing_dropped_to_fit_a_huge_config():
    """Trimming drops from the END, so the order facts are added in decides what survives. The photo is why we are
    answering at all; the printer's config is big and replaceable.

    MUTATION: add the photo verdicts last again (after config) and a 47 KB printer.cfg pushes the customer's own
    photo out of the prompt, which is honestly reported and still the wrong thing to lose.
    """
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"},
               rating="poor",
               photo_verdicts=[{"photo": 1, "question": "Is the base lifted?",
                                "answer": "lifted at one or more corners", "confidence": 0.8, "rationale": "curled"}],
               config_files=[{"path": "printer.cfg", "text": "[heater_bed]\n" + "x" * 60000},
                             {"path": "Macro.cfg", "text": "y" * 60000}])
    b.trim()
    sources = [i.source for i in b.items]
    assert "photo" in sources, "the customer's own photo must survive the trim"
    assert sources.index("photo") < (sources.index("config") if "config" in sources else len(sources))


def test_macros_that_were_read_but_matched_nothing_are_still_accounted_for():
    """MUTATION: drop the `elif macros is not None` branch and the macros appear in NEITHER looked_at nor
    could_not_see -- a source silently absent, which reads as "there was nothing to find"."""
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"}, macros={"macros": [], "count": 0})
    d = b.to_dict()
    assert "the printer's own macros" not in d["looked_at"]
    assert any(m["source"] == "macros" for m in d["could_not_see"])
    assert "none of them looked relevant" in next(m["why"] for m in d["could_not_see"] if m["source"] == "macros")


def test_a_config_file_that_came_back_empty_is_accounted_for():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"},
               config_files=[{"path": "printer.cfg", "text": ""}])
    d = b.to_dict()
    assert "the printer's own configuration" not in d["looked_at"]
    assert any("came back empty" in m["why"] for m in d["could_not_see"])


def test_no_source_is_ever_silently_absent():
    """Every source the join knows about must land in looked_at or could_not_see. Never neither."""
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"})
    d = b.to_dict()
    named = set(d["looked_at"]) | {m["what"] for m in d["could_not_see"]}
    for source, label in postprint.SOURCES.items():
        if source in ("macros",):
            continue                      # only claimed either way when a driver was actually asked; see above
        assert label in named, f"{source} is in neither list"


def test_a_history_of_the_same_file_is_part_of_the_join():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "failed"},
               history=[{"started_at": "2025-04-03T00:53:00Z", "printer_id": "p", "outcome": "failed",
                         "failure_class": "adhesion", "usable_objects": 0}])
    it = next(i for i in b.items if "printed before" in i.label)
    assert it.value[0]["failure"] == "adhesion"


# ============================================================================================ the g-code header
def test_the_gcode_header_gives_slicer_profile_nozzle_temperatures_and_speeds():
    head = gcode_header(
        "; generated by OrcaSlicer 2.1.1 on 2025-04-06\n"
        "G28\n"
        "; nozzle_diameter = 0.4\n"
        "; first_layer_bed_temperature = 55\n"
        "; first_layer_speed = 40\n"
        "; filament_type = PLA\n"
        "; print_settings_id = 0.20mm Standard\n")
    assert head["slicer"].startswith("OrcaSlicer 2.1.1")
    assert head["nozzle diameter (mm)"] == "0.4"
    assert head["first layer bed temperature (C)"] == "55"
    assert head["first layer speed (mm/s)"] == "40"
    assert head["filament type"] == "PLA" and head["print profile"] == "0.20mm Standard"


def test_the_gcode_header_keeps_only_keys_it_knows_so_a_prompt_is_not_buried():
    head = gcode_header("; nozzle_diameter = 0.4\n; wipe_tower_x = 170\n; some_vendor_blob = aaaa\n")
    assert head == {"nozzle diameter (mm)": "0.4"}


def test_the_gcode_header_reads_only_comment_lines():
    """MUTATION: parse non-comment lines and a `M104 S240` or an object name becomes a "setting"."""
    assert gcode_header("nozzle_diameter = 9.9\nM104 S240\n") == {}


def test_the_gcode_header_of_nothing_is_nothing():
    for v in (None, "", "   ", 5, b"; nozzle_diameter = 0.4"):
        assert gcode_header(v) == {}


def test_the_first_value_wins_so_a_trailing_summary_does_not_overwrite_the_header():
    head = gcode_header("; first_layer_speed = 40\n; first_layer_speed = 999\n")
    assert head["first layer speed (mm/s)"] == "40"


def test_a_key_with_no_value_is_not_recorded_as_empty():
    assert gcode_header("; nozzle_diameter = \n; filament_type = PLA\n") == {"filament type": "PLA"}


def test_the_settings_block_at_the_END_of_a_sliced_file_is_read(tmp_path):
    """The real shape, measured: in an OrcaSlicer 2.4.2 file this hub produced, the settings block began 153 bytes
    from the end of 2,323,256. Reading only the top found ONE key of fourteen and no temperatures.

    MUTATION: read only the head in gcode_comment_text and this finds nothing but the slicer name, so a print whose
    settings WERE recorded is reported as having none.
    """
    p = tmp_path / "plate_1.gcode"
    p.write_bytes(b"; generated by OrcaSlicer 2.4.2\n"
                  + b"G1 X1 Y1 E1\n" * 60_000                       # megabytes of moves in between
                  + b"; CONFIG_BLOCK_START\n; first_layer_bed_temperature = 55\n"
                    b"; filament_type = PLA\n; CONFIG_BLOCK_END\n")
    assert p.stat().st_size > postprint.GCODE_HEAD_BYTES, "the fixture must be big enough to need the tail read"
    head = gcode_header(p.read_bytes()[:postprint.GCODE_HEAD_BYTES].decode())
    assert "first layer bed temperature (C)" not in head, "the fixture must have its settings out of head reach"

    both = gcode_header(postprint.gcode_comment_text(p))
    assert both["first layer bed temperature (C)"] == "55" and both["filament type"] == "PLA"
    assert both["slicer"].startswith("OrcaSlicer 2.4.2"), "the top of the file is still read"


def test_a_small_sliced_file_is_not_read_twice(tmp_path):
    p = tmp_path / "small.gcode"
    p.write_text("; generated by OrcaSlicer 2.4.2\n; filament_type = PLA\nG1 X1\n")
    assert gcode_header(postprint.gcode_comment_text(p))["filament type"] == "PLA"


def test_an_unreadable_sliced_file_raises_rather_than_returning_nothing(tmp_path):
    """A missing file must not quietly look like a file with no settings in it."""
    with pytest.raises(OSError):
        postprint.gcode_comment_text(tmp_path / "nope.gcode")


# ============================================================================================ the photo
async def test_a_photo_becomes_typed_verdicts_not_free_interpretation():
    """The photo contributes an answer FROM A LIST plus a confidence, so a cause may cite it as a checkable fact."""
    p = ScriptedProvider(image_out=json.dumps(
        {"answer": "lifted at one or more corners", "confidence": 0.8, "rationale": "the near corner is curled up"}))
    verdicts, missing = await postprint.read_photos(p, [b"jpegbytes"])
    assert missing == [] and verdicts
    assert all(v["answer"] in sum([list(q[2]) for q in postprint.PHOTO_QUESTIONS], []) for v in verdicts)
    assert verdicts[0]["confidence"] == 0.8 and verdicts[0]["photo"] == 1


async def test_a_model_that_cannot_see_is_reported_and_the_photo_is_not_answered_from_the_text():
    """MUTATION: swallow CapabilityMissing and the answer silently describes a photo nobody looked at."""
    p = ScriptedProvider(error=CapabilityMissing("vision", "this model cannot see", "pick a model that can"))
    verdicts, missing = await postprint.read_photos(p, [b"jpeg"])
    assert verdicts == [] and len(missing) == 1
    assert "cannot look at pictures" in missing[0]["why"]


async def test_a_cannot_see_verdict_is_the_absence_of_evidence_not_evidence():
    p = ScriptedProvider(image_out=json.dumps(
        {"answer": "cannot see the base", "confidence": 0.9, "rationale": "too dark"}))
    verdicts, missing = await postprint.read_photos(p, [b"jpeg"])
    assert verdicts == []
    assert "nothing could be made out" in missing[0]["why"]
    assert "sharper photo" in missing[0]["why"], "it should say what would help"


async def test_an_unsure_verdict_is_not_recorded_as_a_finding():
    p = ScriptedProvider(image_out=json.dumps({"answer": "unsure", "confidence": 0.1, "rationale": "no idea"}))
    verdicts, _ = await postprint.read_photos(p, [b"jpeg"])
    assert verdicts == []


async def test_no_photo_means_no_vision_call():
    p = ScriptedProvider()
    assert await postprint.read_photos(p, []) == ([], [])
    assert await postprint.read_photos(p, [b"", None]) == ([], [])      # type: ignore[list-item]
    assert p.calls == []


async def test_several_photos_are_each_looked_at():
    p = ScriptedProvider(image_out=json.dumps(
        {"answer": "aligned", "confidence": 0.7, "rationale": "walls line up"}))
    verdicts, _ = await postprint.read_photos(p, [b"a", b"b"])
    assert {v["photo"] for v in verdicts} == {1, 2}


async def test_photo_verdicts_become_citable_facts_in_the_bundle():
    b = gather({"attempt_id": "01A", "printer_id": "p", "outcome": "success"},
               photo_verdicts=[{"photo": 1, "question": "Is any part of the bottom layer lifted?",
                                "answer": "lifted at one or more corners", "confidence": 0.8,
                                "rationale": "the near corner is curled"}])
    it = next(i for i in b.items if i.source == "photo")
    assert it.value["answer"] == "lifted at one or more corners" and it.value["how sure"] == 0.8
    d = verify(answered(cause(ref=it.ref, quote="lifted at one or more corners", text="The corner lifted.")), b)
    assert len(d.causes) == 1


async def test_a_photo_that_breaks_the_provider_is_reported_rather_than_ignored():
    p = ScriptedProvider(error=ProviderError("boom", "later"))
    verdicts, missing = await postprint.read_photos(p, [b"jpeg"])
    assert verdicts == [] and len(missing) == 1 and "could not be read" in missing[0]["why"]
