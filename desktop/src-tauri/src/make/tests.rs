//! The Make tab's words and decisions, asserted on the hub's OWN answers (`prepare_wire.json`, made by
//! `desktop/scripts/make-prepare-fixture.py` from the hub's real routes over its fake Orca), and the request bodies
//! asserted against what the phone's encoder sends for the same inputs.

use super::*;
use serde_json::json;

const WIRE: &str = include_str!("../../tests/fixtures/prepare_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn inspection(key: &str) -> Inspection {
    read_inspection(&wire()[key]["body"])
}

fn session_on(key: &str) -> Session {
    let mut s = Session::new("/models/Dragon Egg.3mf", "Dragon Egg");
    s.inspection = Some(inspection(key));
    s.phase = Some(Phase::Offer);
    s
}

fn answer(id: &str, status: &str, reason: Option<&str>, options: &[&str], m: Measurement) -> PrinterAnswer {
    PrinterAnswer {
        id: id.into(),
        name: match id {
            "max" => "SV08 Max",
            "u1" => "Snapmaker U1",
            _ => "Bambu A1",
        }
        .into(),
        status: Some(status.into()),
        reason: reason.map(str::to_string),
        options: options.iter().map(|o| o.to_string()).collect(),
        measurement: m,
        ..Default::default()
    }
}

fn applied(n: Next) -> Apply {
    match n {
        Next::Apply(a) => a,
        Next::Stay => panic!("expected an apply, got Stay"),
    }
}

// ------------------------------------------------------------------------------------- the offer

/// The hub's real inspect answer decodes, and every printer gets ONE "Open in Make" and no colour headline.
/// Port of `testEveryPrinterGetsOpenInMakeAndNoColourDecisionIsTheHeadline`.
#[test]
fn every_printer_gets_open_in_make_and_no_colour_decision_is_the_headline() {
    let i = inspection("inspect_four");
    assert_eq!(i.sentence.as_deref(), Some("This was prepared for a Bambu Lab A1. You have U1 and SV08 Max."));
    let rows = offer_rows(&i);
    let labels: Vec<&str> = rows.iter().flat_map(|r| r.actions.iter().map(|a| a.label.as_str())).collect();
    assert_eq!(labels, ["Open in Make for U1", "Open in Make for SV08 Max"]);
    assert!(rows.iter().all(|r| r.note.is_none()), "the hub's colour sentence is not the headline: {rows:?}");
    assert!(rows.iter().flat_map(|r| &r.actions).all(|a| a.option.is_none()), "nothing is converted by opening");
    assert!(rows.iter().flat_map(|r| &r.actions).all(|a| a.asks_about_colours), "both have a colour decision here");
}

/// THE COLOUR QUESTION APPEARS EXACTLY WHEN THE PHONE'S RULE SAYS: a `colour_mapping` (enough colours, a real
/// decision) or a shortfall. A one-colour file, an STL and a refusal for height ask nothing.
/// Port of the hub's `test_there_is_no_colour_question_when_there_is_no_decision_to_make` from the app's side.
/// MUTANT: ask about colours for every printer in `offer_rows` (`asks_about_colours: true`) and the one-colour rows fail.
#[test]
fn the_colour_question_is_asked_only_where_there_is_a_decision() {
    let asks = |key: &str| -> Vec<(String, bool)> {
        offer_rows(&inspection(key)).into_iter().flat_map(|r| r.actions).map(|a| (a.printer_id, a.asks_about_colours)).collect()
    };
    assert_eq!(asks("inspect_four"), [("u1".into(), true), ("max".into(), true)]);
    assert_eq!(asks("inspect_one_colour"), [("u1".into(), false), ("max".into(), false)]);
    assert_eq!(asks("inspect_stl"), [("u1".into(), false), ("max".into(), false)]);
    // The tall model: the U1 refuses in its own words and offers nothing; the Max is untouched by it.
    let rows = offer_rows(&inspection("inspect_tall"));
    let u1 = rows.iter().find(|r| r.printer_id == "u1").unwrap();
    assert_eq!(u1.note.as_deref(), Some("This is 340 mm tall and your U1 tops out at 335 mm."));
    assert!(u1.actions.is_empty() && u1.note_is_the_answer);
    assert_eq!(rows.iter().find(|r| r.printer_id == "max").unwrap().actions.len(), 1);
}

/// Pressing Open on a printer with a colour decision ASKS; it does not send. Port of `testTappingOpenOnAShortPrinterAsksAndSendsNothing`.
/// MUTANT: drop the `asks_about_colours` branch in `press` and this returns an apply.
#[test]
fn pressing_open_on_a_printer_with_a_colour_decision_asks_and_sends_nothing() {
    let mut s = session_on("inspect_four");
    assert_eq!(press(&mut s, "max|"), Next::Stay);
    assert_eq!(s.colour.as_ref().map(|c| c.printer_id.as_str()), Some("max"));
    assert!(matches!(s.phase(), Phase::Offer));
    let v = view(1, &s);
    assert!(v.rows.is_empty(), "the question replaces the printer list");
    let c = v.colour.unwrap();
    assert_eq!(c.mode, "shortfall");
    assert_eq!(c.sentence.as_deref(), Some("This uses 4 colours. Your SV08 Max prints one colour at a time."));
    assert!(!c.can_merge && !c.can_sort && c.one_colour == Some(true), "one loaded colour: no merge, no sorting");
}

/// No decision, no question: one press is one apply, with no option. Port of `testAPrinterThatHasEnoughColoursIsJustOpened`.
#[test]
fn a_printer_with_no_colour_decision_is_just_opened() {
    let mut s = session_on("inspect_one_colour");
    let a = applied(press(&mut s, "u1|"));
    assert_eq!((a.printer_id.as_str(), a.option.as_deref(), a.colour_map.is_none(), a.told), ("u1", None, true, false));
    assert!(s.colour.is_none());
}

/// The words follow what the number IS. Port of `testTheQuestionSaysWhatTheFileNeedsAndWhatThePrinterHas` and
/// `testALoadedCountIsAStateAndACapacityIsHardware`.
/// MUTANT: ignore `only_some_loaded` in `shortfall_choice` and the A1 is told it "can print 4 at once".
#[test]
fn the_question_says_what_the_file_needs_and_what_the_printer_has() {
    let sentence = |p: &PrinterAnswer| p.shortfall().map(|s| shortfall_choice(p, &s).sentence);
    let sv08 = answer("max", "cannot", None, &["one_colour"], Measurement { colours_needed: Some(12), colours_available: Some(1), ..Default::default() });
    let u1 = answer("u1", "cannot", None, &["one_colour"], Measurement { colours_needed: Some(12), colours_available: Some(4), ..Default::default() });
    let a1 = answer("a1", "cannot", None, &["one_colour"],
        Measurement { colours_needed: Some(12), colours_available: Some(4), colours_are_loaded: Some(true), ..Default::default() });
    assert_eq!(sentence(&sv08).as_deref(), Some("This uses 12 colours. Your SV08 Max prints one colour at a time."));
    assert_eq!(sentence(&u1).as_deref(), Some("This uses 12 colours. Your Snapmaker U1 can print 4 at once."));
    assert_eq!(sentence(&a1).as_deref(), Some("This uses 12 colours. Your Bambu A1 has 4 colours loaded right now."));
    let one_spool = answer("a1", "cannot", None, &["one_colour"],
        Measurement { colours_needed: Some(12), colours_available: Some(1), colours_are_loaded: Some(true), ..Default::default() });
    let c = shortfall_choice(&one_spool, &one_spool.shortfall().unwrap());
    assert_eq!(c.sentence, "This uses 12 colours. Your Bambu A1 has 1 colour loaded right now.");
    assert_eq!(c.state_note.as_deref(), Some(STATE_NOTE));
    assert!(shortfall_choice(&sv08, &sv08.shortfall().unwrap()).state_note.is_none(), "a capacity needs no caveat");
    // The hub's own U1 with two heads loaded.
    let two = inspection("inspect_two_loaded");
    let p = two.printers.iter().find(|p| p.id == "u1").unwrap();
    assert_eq!(shortfall_choice(p, &p.shortfall().unwrap()).sentence, "This uses 4 colours. Your U1 has 2 colours loaded right now.");
}

/// A hub that sends no counts still gets the question, in the hub's own words. Port of `testAHubThatSendsNoCountsStillGetsTheQuestion`.
#[test]
fn a_hub_that_sends_no_counts_still_gets_the_question_in_its_own_words() {
    let bare = answer("max", "cannot", Some("Hub sentence."), &["one_colour"], Measurement::default());
    let mut s = Session::new("/m.3mf", "m");
    s.inspection = Some(Inspection { printers: vec![bare], ..Default::default() });
    s.phase = Some(Phase::Offer);
    assert_eq!(press(&mut s, "max|"), Next::Stay);
    assert_eq!(s.colour.unwrap().sentence, "Hub sentence.");
}

/// Merge is one of three real answers. Port of `testMergeSendsMergeColoursAndNothingElse`, on the hub's own two-loaded U1.
#[test]
fn merge_sends_merge_colours_and_nothing_else() {
    let mut s = session_on("inspect_two_loaded");
    assert_eq!(press(&mut s, "u1|"), Next::Stay);
    let c = s.colour.clone().unwrap();
    assert!(c.can_merge && c.can_sort_by_hand);
    let a = applied(colour_answer(&mut s, "merge"));
    assert_eq!((a.option.as_deref(), a.colour_map.is_none(), a.told), (Some("merge_colours"), true, false));
}

/// Sorting by hand starts from the hub's merge, only a loaded tool is accepted, and what is sent is what is on screen,
/// marked as TOLD. Port of `testSortingByHandStartsFromTheMergeAndSendsWhatIsOnScreen`.
/// MUTANT: send `c.suggested` instead of the hand map in `colour_answer("hand_open")` and the map assertion fails.
#[test]
fn sorting_by_hand_starts_from_the_merge_and_sends_what_is_on_screen_as_told() {
    let mut s = session_on("inspect_two_loaded");
    press(&mut s, "u1|");
    assert_eq!(colour_answer(&mut s, "hand"), Next::Stay);
    assert_eq!(s.hand.clone().unwrap(), BTreeMap::from([(1, 0), (2, 1), (3, 0), (4, 0)]), "starts from the hub's suggestion");
    let c = s.colour.clone().unwrap();
    let h = s.hand.as_mut().unwrap();
    assert!(set_hand(&c, h, 3, 1));
    assert!(!set_hand(&c, h, 4, 99), "not a loaded tool: ignored");
    let v = view(1, &s).colour.unwrap();
    assert_eq!(v.mode, "hand");
    assert_eq!(v.rows.iter().map(|r| r.target.as_ref().map(|t| t.slot)).collect::<Vec<_>>(), [Some(0), Some(1), Some(1), Some(0)]);
    let a = applied(colour_answer(&mut s, "hand_open"));
    assert_eq!(a.colour_map, Some(BTreeMap::from([("1".into(), 0), ("2".into(), 1), ("3".into(), 1), ("4".into(), 0)])));
    assert_eq!((a.option.as_deref(), a.told), (None, true), "a hand assignment is not also a merge, and it IS what he told us");
}

/// The hub's suggestion, accepted as shown: sent as a map, NOT as told (the hub's
/// `test_a_map_he_merely_accepted_is_not_remembered_as_if_he_had_told_us`, from the app's side).
/// MUTANT: pass `true` for `told` in the "suggested" arm and `colour_map_told` appears in the body.
#[test]
fn an_accepted_suggestion_is_sent_as_shown_and_not_as_told() {
    let mut s = session_on("inspect_four");
    press(&mut s, "u1|");
    let v = view(1, &s).colour.unwrap();
    assert_eq!(v.mode, "suggestion");
    assert_eq!(v.title, "Which colour goes on which spool?");
    assert_eq!(v.basis.as_deref(), Some("I matched each colour to the closest one you have loaded."));
    assert_eq!(v.suggestion_label.as_deref(), Some("MY SUGGESTION"));
    assert_eq!(v.rows[0].reason.as_deref(), Some("It matches Tool 1, Snapmaker PLA exactly."));
    assert_eq!(v.rows[0].target.as_ref().unwrap().label, "Tool 1, Snapmaker PLA");
    let a = applied(colour_answer(&mut s, "suggested"));
    let body = apply_body("/models/Dragon Egg.3mf", &a);
    assert_eq!(
        body,
        json!({"path": "/models/Dragon Egg.3mf", "printer": "u1", "colour_map": {"1": 0, "2": 1, "3": 2, "4": 3}, "slice": false})
    );
}

/// When the printer cannot say what is loaded, the card says so in the hub's words, the suggestion is labelled as the
/// file's order, and every tool is hollow, never the white it reports.
#[test]
fn when_the_printer_cannot_say_whats_loaded_the_card_says_so_and_draws_no_white() {
    let mut s = session_on("inspect_unknown");
    press(&mut s, "u1|");
    let v = view(1, &s).colour.unwrap();
    assert!(v.basis.as_deref().unwrap().contains("can't tell what is loaded"), "{:?}", v.basis);
    assert_eq!(v.suggestion_label.as_deref(), Some("MY SUGGESTION (the file's own order)"));
    assert!(v.targets.iter().all(|t| t.colour.is_none() && t.label.ends_with("colour not known")), "{:?}", v.targets);
    assert!(v.rows.iter().all(|r| r.reason.as_deref().unwrap().contains("don't know what is in it")));
}

/// Painted colour can only go one colour, and says why. Port of `testAPaintedModelCanOnlyGoOneColourAndSaysWhy`.
#[test]
fn a_painted_model_can_only_go_one_colour_and_says_why() {
    let srcs = vec![Source { slot: 1, colour: Some("#FF0000".into()) }, Source { slot: 2, colour: Some("#00FF00".into()) }];
    let tgts = vec![
        Target { slot: 0, name: Some("Red".into()), colour: Some("#FF0000".into()), source: None },
        Target { slot: 2, name: Some("Blue".into()), colour: Some("#0000FF".into()), source: None },
    ];
    let p = answer("u1", "cannot", Some("r"), &["one_colour"],
        Measurement { colours_needed: Some(3), colours_loaded: Some(2), painted: true, sources: srcs, targets: tgts, ..Default::default() });
    let mut s = Session::new("/m.3mf", "m");
    s.inspection = Some(Inspection { printers: vec![p], ..Default::default() });
    s.phase = Some(Phase::Offer);
    press(&mut s, "u1|");
    let c = s.colour.clone().unwrap();
    assert!(!c.can_merge && !c.can_sort_by_hand);
    assert_eq!(c.painted_note.as_deref(), Some(PAINTED_NOTE));
    assert_eq!(colour_answer(&mut s, "merge"), Next::Stay, "nothing painted is merged behind his back");
    assert_eq!(colour_answer(&mut s, "hand"), Next::Stay);
    assert!(s.hand.is_none());
    assert_eq!(applied(colour_answer(&mut s, "one_colour")).option.as_deref(), Some("one_colour"));
}

/// Back to the printers drops the question. Port of `testBackToThePrintersClosesTheQuestion`.
#[test]
fn back_to_the_printers_closes_the_question() {
    let mut s = session_on("inspect_four");
    press(&mut s, "max|");
    assert_eq!(colour_answer(&mut s, "back"), Next::Stay);
    assert!(s.colour.is_none() && matches!(s.phase(), Phase::Offer));
    assert_eq!(view(1, &s).rows.len(), 2);
}

// ------------------------------------------------------------------------------------- the bodies

/// THE PHONE'S BODIES, key for key, for the same inputs (`HubCoding.makeEncoder`: snake_case, nil left out).
/// MUTANT: drop `"slice": false` from `apply_body` (or make it `true`) and every apply assertion fails.
#[test]
fn every_request_body_is_the_phones_for_the_same_inputs() {
    assert_eq!(inspect_body("/m/a.3mf"), json!({"path": "/m/a.3mf"}));
    let plain = Apply { printer_id: "u1".into(), printer_name: "U1".into(), option: None, colour_map: None, told: false };
    assert_eq!(apply_body("/m/a.3mf", &plain), json!({"path": "/m/a.3mf", "printer": "u1", "slice": false}));
    let one = Apply { option: Some("one_colour".into()), printer_id: "max".into(), ..plain.clone() };
    assert_eq!(apply_body("/m/a.3mf", &one), json!({"path": "/m/a.3mf", "printer": "max", "option": "one_colour", "slice": false}));
    let told = Apply { colour_map: Some(BTreeMap::from([("1".into(), 2), ("2".into(), 0)])), told: true, ..plain.clone() };
    assert_eq!(
        apply_body("/m/a.3mf", &told),
        json!({"path": "/m/a.3mf", "printer": "u1", "colour_map": {"1": 2, "2": 0}, "slice": false, "colour_map_told": true})
    );
    assert_eq!(copies_body("j1", Some(9), false), json!({"adapt_job": "j1", "count": 9}));
    assert_eq!(copies_body("j1", None, true), json!({"adapt_job": "j1", "fill": true}));
    assert_eq!(copies_body("j1", Some(9000), false), json!({"adapt_job": "j1", "count": 400}), "the phone's range");
    assert_eq!(queue_body("s1"), json!({"adapt_job": "s1"}), "no printer: the destination is chosen at Start");
    assert_eq!(import_metadata("c1", "Egg.3mf"), json!({"client_id": "c1", "kind": "file", "filename": "Egg.3mf"}));
}

/// NO UNNECESSARY BRIM: no body this file builds carries a brim, whatever the answer. The hub's advice is shown as written.
#[test]
fn nothing_sent_ever_carries_a_brim_and_the_hubs_advice_is_shown_verbatim() {
    let a = Apply { printer_id: "u1".into(), printer_name: "U1".into(), option: Some("merge_colours".into()),
        colour_map: Some(BTreeMap::from([("1".into(), 0)])), told: true };
    for body in [apply_body("/m.3mf", &a), copies_body("j", Some(2), false), copies_body("j", None, true), queue_body("j"), inspect_body("/m.3mf")] {
        assert!(!body.to_string().contains("brim"), "{body}");
    }
    let mut r = read_result(&wire()["job_sliced"]["result"]);
    r.warnings = vec!["This is tall and narrow, so it may peel off or topple. A brim would help.".into()];
    let mut s = Session::new("/m.3mf", "m");
    s.sliced_job = Some("s1".into());
    assert_eq!(plan_view(&s, &r).warnings, r.warnings);
}

#[test]
fn the_multipart_import_is_metadata_then_file_with_a_safe_name() {
    let body = import_multipart("B", &import_metadata("c1", "x.3mf"), "Egg\"\r\n.3mf", b"PK\x03\x04");
    let t = String::from_utf8_lossy(&body);
    let meta = t.find("name=\"metadata\"").unwrap();
    let file = t.find("name=\"file\"; filename=\"Egg.3mf\"").expect("quotes and breaks stripped");
    assert!(meta < file, "the hub reads metadata first");
    assert!(t.contains("{\"client_id\":\"c1\",\"filename\":\"x.3mf\",\"kind\":\"file\"}") || t.contains("\"client_id\":\"c1\""));
    assert!(t.ends_with("\r\n--B--\r\n"));
    assert_eq!(safe_filename("C:\\Users\\alex\\Egg.stl"), "Egg.stl");
}

#[test]
fn only_an_option_the_api_takes_is_offered_and_a_second_keeps_the_first() {
    assert!(is_takeable("one_colour,use_nearest_legal") && !is_takeable("one_colour,nope") && !is_takeable(""));
    assert_eq!(combined(Some("one_colour"), "use_nearest_legal"), "one_colour,use_nearest_legal");
    assert_eq!(combined(Some("one_colour"), "one_colour"), "one_colour");
    let p = answer("u1", "cannot", Some("No."), &["use_nearest_legal", "make_it_better"], Measurement::default());
    let rows = offer_rows(&Inspection { printers: vec![p], ..Default::default() });
    assert_eq!(rows[0].actions.iter().map(|a| a.label.as_str()).collect::<Vec<_>>(), ["Adapt for Snapmaker U1 with the fix applied"]);
    assert_eq!(rows[0].note.as_deref(), Some("No."));
}

// ------------------------------------------------------------------------------------- the outcomes

/// A prepared file is a plan with NO numbers made up, the render of the model, and Slice on; never a queue button.
/// MUTANT: drop `prepared.then(...)` for `not_sliced_yet`, or offer the queue for a prepared result, and this fails.
#[test]
fn a_prepared_file_is_a_plan_with_no_invented_numbers_and_slicing_is_offered_not_done() {
    let job = read_job(&wire()["job_prepared"]).unwrap();
    let mut s = session_on("inspect_four");
    s.phase = Some(Phase::Working(Working::from_job(&job, "U1")));
    polled(&mut s, &job);
    assert_eq!(s.prepared_job.as_deref(), Some(job.job_id.as_str()));
    let p = view(1, &s).plan.expect("a plan");
    assert_eq!(p.title, "Prepared for your U1");
    assert_eq!(p.not_sliced_yet.as_deref(), Some(NOT_SLICED_YET));
    assert!(p.metrics.is_empty(), "a prepared file has no numbers, and none are made up");
    assert_eq!(p.change_count.as_deref(), Some("I changed 5 things."));
    assert_eq!(p.big_changes[0], "Your U1's start and end G-code instead of the Bambu Lab A1's");
    assert_eq!(p.picture.path.as_deref(), Some("/models/Dragon Egg.3mf"), "the model render first");
    assert!(p.can_slice && p.queue.is_none() && p.copies.is_some());
    assert!(p.sections.iter().any(|x| x.title == "Replaced with your U1's own"));
}

/// The slice result becomes the plan; its plate is the picture; the queue is offered; a print is started from the queue.
#[test]
fn a_sliced_file_shows_the_slicers_numbers_its_plate_and_the_queue() {
    let prepared = read_job(&wire()["job_prepared"]).unwrap();
    let sliced = read_job(&wire()["job_sliced"]).unwrap();
    let mut s = session_on("inspect_four");
    s.phase = Some(Phase::Plan(prepared.result.clone().unwrap()));
    s.prepared_job = Some(prepared.job_id.clone());
    s.slicing = Some(Working::from_job(&sliced, "U1"));
    slice_polled(&mut s, &sliced);
    let p = view(1, &s).plan.unwrap();
    assert_eq!(p.title, "Ready for your U1");
    assert!(p.metrics.iter().any(|m| m.label == "Print time"), "{:?}", p.metrics);
    assert_eq!(p.picture.address.as_deref(), Some(sliced_picture_address(&sliced.job_id).as_str()));
    assert!(crate::hub::picture_address_ok(p.picture.address.as_deref().unwrap()), "Picture.tsx may ask for it");
    assert!(!p.can_slice && p.copies.is_none());
    let q = p.queue.unwrap();
    assert_eq!((q.label.as_str(), q.done), ("Add to the queue", false));
    s.queued = true;
    assert_eq!(view(1, &s).plan.unwrap().queue.unwrap().note.as_deref(), Some(PRINT_FROM_QUEUE));
}

/// REFUSALS VERBATIM: the engine's own sentence, and only the options the API takes.
#[test]
fn a_refusal_is_the_engines_own_sentence() {
    let job = read_job(&wire()["job_refused"]).unwrap();
    let v = match outcome(&job) {
        Phase::Refused(r) => refusal_view(&r),
        other => panic!("{other:?}"),
    };
    assert_eq!(v.title, "Not for your U1");
    assert_eq!(v.sentence, "This is 340 mm tall and your U1 tops out at 335 mm.");
    assert!(v.options.is_empty());
}

/// A failed slice keeps the prepared plan on screen with the hub's words. Port of `testASliceThatCannotBeDoneKeepsThePreparedFileAndSaysWhy`.
#[test]
fn a_slice_that_fails_keeps_the_prepared_plan_and_says_why() {
    let prepared = read_job(&wire()["job_prepared"]).unwrap();
    let mut s = session_on("inspect_four");
    s.phase = Some(Phase::Plan(prepared.result.clone().unwrap()));
    s.prepared_job = Some(prepared.job_id.clone());
    let failed = Job { job_id: "s9".into(), state: "failed".into(), message: Some("Orca said no.".into()), ..Default::default() };
    s.slicing = Some(Working::from_job(&failed, "U1"));
    slice_polled(&mut s, &failed);
    let p = view(1, &s).plan.unwrap();
    assert!(p.prepared && p.can_slice);
    assert_eq!(p.slice_problem.as_deref(), Some("Orca said no."));
}

/// Five failed polls in a row end the wait honestly; one good poll resets the count; a 404 is "the hub forgot it".
#[test]
fn a_lost_hub_ends_the_wait_honestly_and_a_forgotten_job_says_so() {
    let job = read_job(&wire()["apply_accepted"]).unwrap();
    let mut s = session_on("inspect_four");
    s.phase = Some(Phase::Working(Working::from_job(&job, "U1")));
    for _ in 0..4 {
        poll_failed(&mut s, false);
    }
    assert!(matches!(s.phase(), Phase::Working(_)));
    polled(&mut s, &job);
    for _ in 0..4 {
        poll_failed(&mut s, false);
    }
    assert!(matches!(s.phase(), Phase::Working(_)), "a good poll resets the count");
    poll_failed(&mut s, false);
    assert_eq!(s.phase(), &Phase::Failed(LOST_TOUCH.into()));
    s.phase = Some(Phase::Working(Working::from_job(&job, "U1")));
    poll_failed(&mut s, true);
    assert_eq!(s.phase(), &Phase::Failed(JOB_GONE.into()));
}

/// Copies: the hub's layout sentence, its "too many" in its own words with the number that DOES fit, and an older hub
/// hides the control. Port of `CopiesModel`'s three outcomes.
/// MUTANT: drop `c.refused_max = ...` in the refusal arm of `copies_answered` and the offer is gone.
#[test]
fn copies_say_what_the_hub_laid_out_and_offer_what_fits() {
    let w = wire();
    let mut c = Copies::default();
    copies_answered(&mut c, 200, &w["copies_two"]["body"]);
    assert_eq!((c.placed, c.note.as_deref()), (2, Some("2 copies on U1's 270 x 270 mm bed. Each is 20 x 20 mm with 8 mm between them.")));
    copies_answered(&mut c, w["copies_too_many"]["status"].as_u64().unwrap() as u16, &w["copies_too_many"]["body"]);
    assert_eq!(c.placed, 2, "the plate is still what it was");
    assert_eq!(
        c.problem.as_deref(),
        Some("Only 81 of the 400 copies fit on U1's 270 x 270 mm bed: one copy is 20 x 20 mm, with 8 mm between them. Ask for 81 or fewer, or use fill the plate.")
    );
    let mut s = Session::new("/m.3mf", "m");
    s.phase = Some(Phase::Plan(read_result(&w["job_prepared"]["result"])));
    s.prepared_job = Some("p".into());
    s.copies = c.clone();
    let cv = view(1, &s).plan.unwrap().copies.unwrap();
    assert_eq!(cv.offer, Some(81));
    assert!(cv.plate_note.unwrap().contains("2 copies"));
    copies_answered(&mut c, 200, &w["copies_fill"]["body"]);
    assert_eq!(c.placed, 81);
    let mut old = Copies::default();
    copies_answered(&mut old, 404, &json!("404: Not Found"));
    assert!(old.unavailable);
}

// ------------------------------------------------------------------------------------- the home and the arrival

/// NEVER A BUTTON THAT DOES NOTHING. Every option is either one `Make.tsx` handles by id, or carries the sentence that
/// says it is coming next (and is drawn as a card, not a button).
#[test]
fn every_door_option_is_wired_in_the_screen_or_says_it_is_coming_next() {
    let screen = include_str!("../../../src/Make.tsx");
    let h = home(true);
    assert_eq!(h.doors.iter().map(|d| d.title).collect::<Vec<_>>(), ["Build something new", "Open something that exists"]);
    for o in h.doors.iter().flat_map(|d| &d.options) {
        match o.coming_next {
            Some(why) => assert!(why.contains("coming to this computer next"), "{}: {why}", o.id),
            None => assert!(screen.contains(&format!("case '{}'", o.id)), "Make.tsx has no case for '{}'", o.id),
        }
    }
    assert!(screen.contains("comingNext"), "the screen must draw the coming-next sentence");
}

/// "Use your Meshy account" is a real door on this computer when the hub holds a key, in the phone's words, and ABSENT when it
/// does not: no card, no "coming next", no prompt (never ask a customer for an API key).
/// MUTANT: leave the option in when `meshy_available` is false; or put `coming_next: Some(..)` back on it.
#[test]
fn the_meshy_door_is_live_when_available_and_absent_when_not() {
    let on = home(true);
    let o = on.doors.iter().flat_map(|d| &d.options).find(|o| o.id == "meshy").expect("the Meshy option");
    assert_eq!(o.title, "Use your Meshy account");
    assert!(o.coming_next.is_none(), "{:?}", o.coming_next);
    assert!(o.blurb.contains("on your own Meshy subscription") && o.blurb.contains("which a generated model often will not"), "{}", o.blurb);
    assert!(include_str!("../../../src/Make.tsx").contains("case 'meshy'"));
    let off = home(false);
    assert!(off.doors.iter().flat_map(|d| &d.options).all(|o| o.id != "meshy"));
    assert!(!serde_json::to_string(&off).unwrap().to_lowercase().contains("meshy"));
    assert_eq!(off.doors.len(), on.doors.len(), "the doors stay; only the option goes");
}

/// ONE gateway to the two sites, mirroring the iPhone: the Make screen's own "Browse online models" button, and no second
/// per-site entry inside a door. MUTATION: put the old "sites" door option back -- red.
#[test]
fn the_two_sites_are_one_browse_online_models_entry() {
    let h = home(true);
    for o in h.doors.iter().flat_map(|d| &d.options) {
        assert!(o.id != "sites" && !o.title.contains("Printables") && !o.title.contains("MakerWorld"), "{}: {}", o.id, o.title);
    }
    let screen = include_str!("../../../src/Make.tsx");
    assert!(screen.contains("Browse online models") && !screen.contains("Browse MakerWorld and Printables"));
}

#[test]
fn the_arrival_card_says_what_is_known_and_refuses_what_the_library_will_not_take() {
    let a = arrival_words("Dragon Egg.3MF");
    assert!(a.known[0].starts_with("A 3MF project file."));
    assert!(a.refused.is_none());
    let stl = arrival_words("benchy.stl");
    assert!(stl.unknown[0].contains("An STL carries no printer"));
    assert!(arrival_words("plate.gcode").refused.unwrap().contains("print it from Files"));
    assert!(arrival_words("notes.txt").refused.unwrap().contains("is not a model file"));
}

#[test]
fn the_tools_route_to_the_existing_screens_for_every_model_file() {
    assert!(tools_view("/a/b.3mf").can_slice_yourself && tools_view("/a/b.STL").can_slice_yourself);
    assert!(!tools_view("/a/b.step").can_slice_yourself);
    assert_eq!(tools_view("/a/b.3mf").models_label, "Look inside it or change a part");
}

#[test]
fn a_warning_arrives_with_its_colour_dots_and_a_malformed_entry_is_skipped() {
    let raw = serde_json::json!({"materials": {"warning_colours": [
        {"text": "Nothing loaded is close to colour 1 (lilac); I used the nearest loaded spool (pink).", "colours": ["#D4B1DD", "#F55A7C"]},
        {"text": "no colours", "colours": []},
        {"colours": ["#000000"]},
    ]}});
    let got = warning_colours(&raw);
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].colours, vec!["#D4B1DD".to_string(), "#F55A7C".to_string()]);
    assert!(warning_colours(&serde_json::json!({})).is_empty());
}

/// "Logo from a picture" is offered only when the hub's step list has a logo step, after "Your designs", and Make.tsx handles it.
/// MUTANT: add it whatever the hub says, or drop its case from the screen.
#[test]
fn the_logo_option_is_there_only_when_the_hub_can_make_one() {
    let on = with_logo(home(true), true);
    let new = on.doors.iter().find(|d| d.id == "new").unwrap();
    let ids: Vec<&str> = new.options.iter().map(|o| o.id).collect();
    let at = ids.iter().position(|i| *i == "logo").expect("the logo option");
    assert_eq!(ids[at - 1], "designs");
    assert!(include_str!("../../../src/Make.tsx").contains("case 'logo'"));
    let off = with_logo(home(true), false);
    assert!(off.doors.iter().flat_map(|d| &d.options).all(|o| o.id != "logo"));
}

/// A LINK goes to the Library as a bookmark (review gap 16): the metadata part ALONE, through the same door as a file, to
/// a fake hub on loopback. MUTANT: adding a file part (the hub would read it as a file and refuse), or sending the link
/// somewhere other than `/v1/library/models`.
#[tokio::test]
async fn a_pasted_link_is_saved_as_a_bookmark_with_no_file_part() {
    use std::io::{Read, Write};
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let base = format!("http://{}", l.local_addr().unwrap());
    let seen = std::thread::spawn(move || {
        let (mut s, _) = l.accept().unwrap();
        s.set_read_timeout(Some(std::time::Duration::from_secs(5))).unwrap();
        let mut got = Vec::new();
        let mut buf = [0u8; 8192];
        loop {
            let n = s.read(&mut buf).unwrap_or(0);
            got.extend_from_slice(&buf[..n]);
            if n == 0 || String::from_utf8_lossy(&got).contains("--\r\n") {
                break;
            }
        }
        let body = r#"{"id":"m-1","name":"Dragon","bookmark":true}"#;
        let _ = s.write_all(format!("HTTP/1.1 201 Created\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}", body.len()).as_bytes());
        String::from_utf8_lossy(&got).to_string()
    });
    let review = crate::outside::link_review("https://makerworld.com/en/models/1").unwrap();
    let hub = crate::hub::Hub::new(base, "t").unwrap();
    let entry = hub.library_bookmark(&crate::outside::bookmark_metadata("desk-9", &review)).await.expect("saved");
    assert_eq!(entry["bookmark"], serde_json::json!(true));
    let req = seen.join().unwrap();
    assert!(req.starts_with("POST /v1/library/models "), "{req}");
    assert!(req.contains(r#"name="metadata""#) && req.contains(r#""kind":"bookmark""#) && req.contains(r#""source_url":"https://makerworld.com/en/models/1""#));
    assert!(!req.contains(r#"name="file""#), "a bookmark carries no file part");
}
