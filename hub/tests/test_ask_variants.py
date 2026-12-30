"""Three to five GENUINELY DIFFERENT designs for one brief, and the difference MEASURED. Real kernel, real sandbox,
scripted model.

What is tested here is a CHOICE plus a question -- and that the claim "these are different" is backed by a number taken off the
built solids, because a model asked for five designs will return five rescalings and prose cannot tell you that happened.

Mutation notes are on the tests that pin a rule, each run alone against an empty bytecode cache."""
import pytest

import cad_helpers as H
from ask_helpers import SeqProvider
from printerpilot_hub.ask import capabilities as caps
from printerpilot_hub.ask import variants as V
from printerpilot_hub.cad import sandbox
from printerpilot_hub.cad.service import CadError, CadService

H.require_kernel(module_level=True)
H.require_inprocess_kernel(module_level=True)
_ok, _why = sandbox.available()
if not _ok:
    pytest.skip(_why, allow_module_level=True)

ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}
KW = {"cpu_s": 40}

PLATE = "from build123d import *\nresult = Box(60, 40, 6)\n"
TOWER = "from build123d import *\nresult = Box(20, 20, 70)\n"
PAIR = ("from build123d import *\nresult = [Box(20, 20, 10), Pos(40, 0, 0) * Box(20, 20, 10)]\n")
RING = ("from build123d import *\nwith BuildPart() as p:\n    Cylinder(30, 8)\n"
        "    Hole(20, 8)\nresult = p.part\n")
PLATE_SCALED = "from build123d import *\nresult = Box(63, 42, 6.3)\n"      # the same design, 5% bigger
THIN = "from build123d import *\nresult = Box(100, 100, 0.3)\n"
BROKEN = "from build123d import *\nx = 1 / 0\nresult = Box(1, 1, 1)\n"


def approach(script, title="Design", approach="One way of doing it.", pieces=1):
    return {"title": title, "approach": approach, "pieces": pieces, "script": script}


def reply(*approaches, questions=()):
    return {"questions": list(questions), "approaches": list(approaches)}


@pytest.fixture
async def svc(tmp_path):
    s = CadService(tmp_path / "cad", H.kernel(), bed_lookup=lambda e: (H.A1_BED, None))
    yield s
    await s.close()


async def options(svc, *approaches, questions=(), count=3, provider=None, request="a desk tidy", **kw):
    p = provider or SeqProvider(reply(*approaches, questions=questions))
    return p, await V.generate_options(p, svc, request, entry=ENTRY, count=count, **KW, **kw)


# ---------------------------------------------------------------------------------- the measurement, on its own
def test_the_distance_between_two_sets_of_measurements_is_zero_only_when_they_match():
    a = V.profile({"size_mm": [60, 40, 6], "volume_mm3": 14400, "area_mm2": 6000, "solids": 1})
    assert V.distance(a, a) == 0.0


def test_a_rescaling_of_one_design_measures_as_the_same_design():
    """THE FAILURE THIS GUARDS. Five sizes of one part are not five options, and every ratio axis cancels under a pure
    scale, which is why the measure uses them. MUTATION: in `profile`, make shape_factor the raw `area` instead of
    `area / vol ** (2/3)`; it stops being scale-free, a rescaling looks like a new design, and a lookalike ships."""
    small = V.profile({"size_mm": [60, 40, 6], "volume_mm3": 14400, "area_mm2": 6000, "solids": 1})
    big = V.profile({"size_mm": [120, 80, 12], "volume_mm3": 115200, "area_mm2": 24000, "solids": 1})
    d = V.distance(small, big)
    assert d > 0, "it is bigger, and the span axis says so"
    assert all(abs(V.profile({"size_mm": [60, 40, 6], "volume_mm3": 14400, "area_mm2": 6000, "solids": 1})[k]
                   - V.profile({"size_mm": [120, 80, 12], "volume_mm3": 115200, "area_mm2": 24000,
                                "solids": 1})[k]) < 1e-6
               for k in ("aspect", "slenderness", "shape_factor")), "shape is unchanged by scale"


def test_one_more_piece_can_never_be_called_the_same_design():
    """The threshold has to sit BELOW the smallest real change of topology or a twin-dropper would drop a real option.
    MUTATION: raise NEAR_IDENTICAL above 0.084 and this fails."""
    one = V.profile({"size_mm": [60, 40, 6], "volume_mm3": 14400, "area_mm2": 6000, "solids": 1})
    two = dict(one, pieces=2.0)
    assert V.distance(one, two) >= V.NEAR_IDENTICAL


def test_the_spread_names_the_closest_pair_because_an_average_hides_a_twin():
    """MUTATION: report only the mean. Four spread-out designs plus one twin average well and the twin is invisible."""
    far = [V.profile({"size_mm": [60, 40, 6], "volume_mm3": 14400, "area_mm2": 6000, "solids": 1}),
           V.profile({"size_mm": [20, 20, 70], "volume_mm3": 28000, "area_mm2": 6400, "solids": 1}),
           V.profile({"size_mm": [60, 40, 6.1], "volume_mm3": 14640, "area_mm2": 6060, "solids": 1})]
    s = V.spread(far)
    assert len(s["pairs"]) == 3 and (s["closest"]["a"], s["closest"]["b"]) == (1, 3)
    assert s["closest"]["distance"] < V.NEAR_IDENTICAL < s["mean"]


def test_with_one_design_there_is_no_spread_and_it_says_so_rather_than_implying_variety():
    s = V.spread([V.profile({"size_mm": [60, 40, 6], "volume_mm3": 14400, "area_mm2": 6000, "solids": 1})])
    assert s["pairs"] == [] and s["closest"] is None and s["mean"] is None


# ---------------------------------------------------------------------------------- several real designs, built
async def test_one_reply_becomes_several_built_checked_options_with_the_spread_measured(svc):
    p, o = await options(svc, approach(PLATE, "Flat tray"), approach(TOWER, "Upright tower"),
                         approach(PAIR, "Two separate blocks", pieces=2))
    assert o.ok and len(o.options) == 3 and len(p.calls) == 1
    assert [x.title for x in o.options] == ["Flat tray", "Upright tower", "Two separate blocks"]
    s = o.spread()
    assert len(s["pairs"]) == 3 and s["closest"]["distance"] > V.NEAR_IDENTICAL
    assert s["axes"] == list(V.AXES) and s["mean"] >= s["closest"]["distance"]
    assert o.message.startswith("Built and checked 3 different designs") and V.CLOSE_ENOUGH in o.message
    for x in o.options:
        assert x.chk.ev["ready"], "only a design that passed every check is ever an option"
    o.discard_all()


async def test_a_lookalike_is_measured_and_dropped_rather_than_shown_as_a_choice(svc):
    """The user's complaint was being given one answer instead of a choice; five of the same thing is the same failure
    wearing a different hat. MUTATION: make drop_lookalikes return its input unchanged and this ships the twin."""
    _, o = await options(svc, approach(PLATE, "Flat tray"), approach(PLATE_SCALED, "Flat tray, bigger"),
                         approach(TOWER, "Upright tower"))
    assert o.ok and [x.title for x in o.options] == ["Flat tray", "Upright tower"]
    assert any("same design twice" in n for n in o.notes)
    assert any("Flat tray, bigger" in n for n in o.notes), "it names which one went, not just that one went"
    o.discard_all()


async def test_a_design_that_fails_its_checks_is_dropped_and_said_to_have_been_dropped(svc):
    """MUTATION: in generate.build_and_check, change `if not chk.ev["ready"]` to `if False`. The 0.3 mm plate is then
    returned as a checked part and offered as an option."""
    p = SeqProvider(reply(approach(THIN, "Paper-thin plate"), approach(PLATE, "Flat tray"),
                          approach(TOWER, "Upright tower")),
                    reply(approach(RING, "Ring")))
    _, o = await options(svc, provider=p)
    assert o.ok and [x.title for x in o.options] == ["Flat tray", "Upright tower", "Ring"]
    assert [d["title"] for d in o.dropped] == ["Paper-thin plate"]
    assert any("would not print" in n for n in o.notes)
    o.discard_all()


async def test_the_same_failure_twice_is_reported_once_not_counted_twice(svc):
    """A repeat of a verdict is not a second dropped design. MUTATION: append to `dropped` unconditionally and the
    note says two designs would not print when one did, twice."""
    _, o = await options(svc, approach(THIN, "Thin"), approach(PLATE, "Flat tray"), approach(TOWER, "Tower"))
    assert o.ok and o.rounds == 2 and [d["title"] for d in o.dropped] == ["Thin"]
    assert any("dropped 1 design that would not print" in n for n in o.notes)
    o.discard_all()


async def test_a_script_that_will_not_run_is_dropped_the_same_way(svc):
    _, o = await options(svc, approach(BROKEN, "Broken"), approach(PLATE), approach(TOWER))
    assert o.ok and len(o.options) == 2 and "ZeroDivisionError" in o.dropped[0]["problem"]
    o.discard_all()


async def test_a_second_round_is_asked_for_when_too_few_survived_and_it_is_told_what_failed(svc):
    """Estimates choose, builds decide: the replacement round carries the failures and what is already kept, so the
    model is not asked blind. MUTATION: set max_rounds to 1 and only one option comes back."""
    p = SeqProvider(reply(approach(THIN, "Thin"), approach(THIN, "Thinner"), approach(PLATE, "Flat tray")),
                    reply(approach(TOWER, "Upright tower"), approach(PAIR, "Two blocks", pieces=2)))
    _, o = await options(svc, provider=p)
    assert o.ok and o.rounds == 2 and len(o.options) == 3
    second = p.calls[1][1]
    assert "Flat tray" in second and "Do not repeat them" in second
    assert "FAILED" in second and "Thin" in second
    o.discard_all()


async def test_nothing_comes_back_and_nothing_is_stored_when_every_design_fails(svc):
    _, o = await options(svc, approach(THIN, "Thin"), approach(THIN, "Thinner"), approach(THIN, "Thinnest"))
    assert not o.ok and o.options == [] and svc.store.count() == 0
    assert "I could not get a printable design" in o.message and "round" in o.message


async def test_the_bed_and_the_customers_answers_reach_the_model(svc):
    p, o = await options(svc, approach(PLATE), approach(TOWER), approach(RING), answers="the notes are 3 mm thick")
    sent = p.calls[0][1]
    assert "256 x 256 mm and 256 mm tall" in sent and "Every design must fit" in sent
    assert "the notes are 3 mm thick" in sent and "answers to your earlier questions" in sent
    o.discard_all()


# ---------------------------------------------------------------------------------- the questions
async def test_the_models_questions_about_the_brief_come_back_with_the_options(svc):
    qs = ["How thick are the sticky notes?", "How many pens?", "A4 or Letter?", "a fourth that must be cut"]
    _, o = await options(svc, approach(PLATE), approach(TOWER), approach(RING), questions=qs)
    assert o.questions == qs[:3]
    i = o.info()
    assert i["question"] == V.CLOSE_ENOUGH and i["otherwise"] == V.OTHERWISE
    assert "close enough" in i["question"] and "differently" in i["otherwise"]
    o.discard_all()


async def test_a_number_the_model_invented_never_reaches_the_screen_in_an_approach_sentence(svc):
    """The same rule as the single-part path: a number on screen comes from the brief or from a measurement.
    MUTATION: pass `a["approach"]` through unchanged instead of clean_summary and the 80 mm appears."""
    _, o = await options(svc, approach(PLATE, "Flat tray", "A tray 80 mm across."),
                         approach(TOWER, "Tower", "A tall upright holder."), approach(RING, "Ring"))
    assert o.options[0].approach == "" and o.options[1].approach == "A tall upright holder."
    o.discard_all()


@pytest.mark.parametrize("title,request_text,shown", [
    ("Flat tray", "a desk tidy", "Flat tray"),
    ("3-stage reducer", "a desk tidy", "Design 1"),            # 3 is the model's number about a part it never measured
    ("3-stage reducer", "a 3 stage reducer", "3-stage reducer"),  # 3 is the customer's
    ("", "a desk tidy", "Design 1")])
async def test_a_number_the_model_invented_never_reaches_an_option_title_either(svc, title, request_text, shown):
    """An option's heading is on screen as much as its description, and it becomes the design's name in the Library.
    MUTATION: in `_approaches`, use `str(item.get("title"))` instead of gen.clean_title, and "3-stage reducer" ships."""
    _, o = await options(svc, approach(PLATE, title), approach(TOWER, "Tower"), approach(RING, "Ring"),
                         request=request_text)
    assert o.options[0].title == shown
    o.discard_all()


async def test_with_no_printer_the_options_say_so_rather_than_calling_every_design_bad(svc):
    """Every option comes back "I do not know the bed size", which is not a bad design. MUTATION: drop the
    `unfinished` branch in generate_options and it reports "could not get a printable design", a false reason."""
    p = SeqProvider(reply(approach(PLATE), approach(TOWER), approach(RING)))
    o = await V.generate_options(p, svc, "a desk tidy", entry=None, **KW)
    assert not o.ok and o.unfinished and o.options == []
    assert o.message.startswith("I designed those, but I will not offer a part I could not finish checking")
    assert "Choose a printer" in o.message and o.info()["route"] == "unfinished"
    assert len(p.calls) == 1, "no script could fix an unknown bed, so a second round is not spent"


async def test_a_dropped_design_is_explained_without_sending_out_the_scripts_own_output(svc):
    """The sandbox's one-sentence `reason` is written to be shown; `problem` adds the line number and whatever the
    script printed, which is for the MODEL's retry. MUTATION: send `problem` in info()["dropped"] instead of `reason`
    and the script's own log goes to the customer."""
    noisy = "from build123d import *\nprint('WORKING-NOTE-FROM-THE-SCRIPT')\nx = 1 / 0\nresult = Box(1, 1, 1)\n"
    _, o = await options(svc, approach(noisy, "Broken"), approach(PLATE), approach(TOWER))
    (d,) = o.info()["dropped"]
    assert d["title"] == "Broken" and d["reason"] == o.dropped[0]["reason"]
    assert "WORKING-NOTE-FROM-THE-SCRIPT" not in d["reason"] and "(line 3)" not in d["reason"]
    assert "WORKING-NOTE-FROM-THE-SCRIPT" in o.dropped[0]["problem"], "kept for the model, just not sent out"
    o.discard_all()


async def test_with_no_sandbox_the_model_is_never_even_asked(svc, monkeypatch):
    from printerpilot_hub.cad import winsandbox

    def no_api():                                           # Windows' way of having no sandbox (the Mac's is SANDBOX_EXEC)
        raise OSError("userenv.dll could not be loaded")
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", "/nonexistent")
    monkeypatch.setattr(winsandbox, "get_api", no_api)
    p = SeqProvider(reply(approach(PLATE)))
    o = await V.generate_options(p, svc, "a desk tidy", entry=ENTRY, **KW)
    assert not o.ok and p.calls == [] and "not available" in o.message


@pytest.mark.parametrize("bad", ["", "   ", None, 7])
async def test_an_empty_brief_asks_for_one_and_calls_no_model(svc, bad):
    p = SeqProvider(reply(approach(PLATE)))
    o = await V.generate_options(p, svc, bad, entry=ENTRY, **KW)
    assert not o.ok and p.calls == [] and o.message == "Say what you want made."


def test_the_capabilities_sentence_and_the_generator_agree_on_how_many_options():
    """A customer-facing claim that drifts from the code is a lie with a long half-life."""
    assert caps.MAX_OPTIONS == V.MAX_OPTIONS


# ---------------------------------------------------------------------------------- holding them, then choosing one
async def test_the_options_are_held_unstored_and_the_chosen_one_is_saved_from_the_bytes_that_were_checked(svc):
    """Re-running the script on choosing would store something that was never what the customer saw. MUTATION: in
    commit_generated_option, rebuild from the script instead of the staged directory."""
    _, o = await options(svc, approach(PLATE, "Flat tray"), approach(TOWER, "Upright tower"),
                         approach(PAIR, "Two blocks", pieces=2))
    sets = await svc.save_generated_options([x.for_commit() for x in o.options], request="a desk tidy", entry=ENTRY,
                                            info=o.info(), notes=o.notes)
    assert svc.store.count() == 0, "options are not designs"
    assert sets["kind"] == "generated" and [x["n"] for x in sets["options"]] == [1, 2, 3]
    assert all(x["ready"] for x in sets["options"]) and sets["ai"]["spread"]["closest"]["distance"] > 0
    assert sets["options"][0]["dimensions_mm"] == [60.0, 40.0, 6.0]
    assert sets["options"][2]["pieces"] == 2

    view = await svc.commit_generated_option(sets["option_set"], 2, ENTRY)
    assert svc.store.count() == 1 and view["name"] == "Upright tower" and view["ready"]
    assert view["dimensions_mm"] == [20.0, 20.0, 70.0], "the one that was chosen, measured as it was shown"
    assert view["part"]["generated"]["script"] == TOWER
    assert view["ai"]["chosen_from"] == {"option_set": sets["option_set"], "option": 2, "of": 3}
    assert svc.store.file(view["design"], view["revision"], "stl").stat().st_size > 0
    # the set is spent: the geometry of the ones nobody chose is gone, and asking again says so rather than guessing
    with pytest.raises(CadError) as e:
        await svc.commit_generated_option(sets["option_set"], 1, ENTRY)
    assert e.value.status == 409 and "no longer have the exact part" in e.value.reason


async def test_an_option_set_refuses_to_hold_a_design_that_failed_its_checks(svc):
    """The gate is at the storing end as well as in the caller, exactly as for a single generated part.
    MUTATION: delete the `bad is not None` guard in save_generated_options."""
    res = await sandbox.run_script_async(THIN, **KW)
    chk = await svc.check_generated(res.files["step"], 1, ENTRY)
    res.cleanup()
    assert not chk.ev["ready"]
    with pytest.raises(CadError):
        await svc.save_generated_options([{"title": "x", "approach": "", "script": THIN, "pieces": 1, "chk": chk,
                                           "profile": {}}], request="x", entry=ENTRY, info={}, notes=[])
    chk.discard()
    assert svc.store.count() == 0


async def test_choosing_from_a_catalogue_option_set_through_the_generated_door_is_refused(svc):
    """The two kinds of option set are not interchangeable: a catalogue option has a part description and no staged
    geometry, so reading one as the other would either crash or store the wrong thing."""
    sets = await svc.options({"pen_pot": {"pens": 6}, "count": 2}, ENTRY)
    with pytest.raises(CadError) as e:
        await svc.commit_generated_option(sets["option_set"], 1, ENTRY)
    assert e.value.status == 409 and "catalogue shapes" in e.value.reason


@pytest.mark.parametrize("n", [0, 4, "1", None])
async def test_choosing_an_option_that_is_not_in_the_set_is_refused_and_stores_nothing(svc, n):
    _, o = await options(svc, approach(PLATE), approach(TOWER), approach(RING))
    sets = await svc.save_generated_options([x.for_commit() for x in o.options], request="x", entry=ENTRY,
                                            info=o.info(), notes=o.notes)
    with pytest.raises(CadError) as e:
        await svc.commit_generated_option(sets["option_set"], n, ENTRY)
    assert e.value.status == 404 and svc.store.count() == 0
    svc.discard_generated_options(sets["option_set"])
