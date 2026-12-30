//! What a person would SEE on the Models screen, asserted on the hub's own wire (made by the hub's own routes, its own
//! Library, its own sandbox and `model_child.py` in `make-modelwork-fixture.py`).

use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/modelwork_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn library() -> LibraryView {
    library_view(&wire()["library"]["body"]).expect("the hub's own Library")
}

fn inspect(which: &str) -> InspectView {
    let w = wire();
    inspect_view(&w["inspect"][which]["body"], "the library name").unwrap_or_else(|e| panic!("{which}: {e}"))
}

fn part<'a>(v: &'a InspectView, name: &str) -> &'a PartRow {
    v.parts.iter().find(|p| p.name == name).unwrap_or_else(|| panic!("no part {name}"))
}

fn tile<'a>(v: &'a InspectView, id: &str) -> &'a str {
    &v.tiles.iter().find(|t| t.id == id).unwrap_or_else(|| panic!("no tile {id}")).value
}

fn draft(op: &str) -> DraftStep {
    DraftStep { op: op.into(), part: "1".into(), axis: "z".into(), ..Default::default() }
}

fn stretch() -> DraftStep {
    DraftStep { by: "size".into(), amount: "18".into(), extruder: "2".into(), ..draft("scale") }
}

fn hex_hole() -> DraftStep {
    DraftStep {
        axis: "y".into(),
        across: "128".into(),
        up: "9".into(),
        size: "7.8".into(),
        shape: "hex".into(),
        reach: "end".into(),
        distance: "133.8709".into(),
        ..draft("hole")
    }
}

// ------------------------------------------------------------------------------------- the Library

#[test]
fn the_library_lists_the_3mf_and_stl_models_in_the_hubs_order_with_the_hubs_own_words() {
    let v = library();
    let names: Vec<&str> = v.models.iter().map(|m| m.name.as_str()).collect();
    assert_eq!(names, ["Garden gnome", "Kitty key ring", "Little cube", "Cube with a hole in its lid", "Model whose file is gone"]);
    let formats: Vec<&str> = v.models.iter().map(|m| m.format.as_str()).collect();
    assert_eq!(formats, ["3MF", "3MF", "STL", "3MF", ""]);
    assert_eq!(v.models[0].detail, "3MF file, 4 MB. In your PrinterPilot folder; removing it here does not delete the file.");
    assert!(v.models[0].problem.is_none() && v.empty.is_none());
}

#[test]
fn a_file_the_printer_takes_is_counted_as_not_listed_rather_than_vanishing() {
    let v = library();
    assert!(!v.models.iter().any(|m| m.name == "Sliced plate"), "a G-code file cannot be looked inside");
    assert_eq!(v.others_note.as_deref(), Some("1 other item in your Library is not listed: only STL and 3MF models can be looked inside."));
    assert_eq!(others_note(3), "3 other items in your Library are not listed: only STL and 3MF models can be looked inside.");
}

#[test]
fn a_model_whose_file_has_gone_is_listed_with_the_hubs_sentence_and_cannot_be_opened() {
    let v = library();
    let gone = v.models.iter().find(|m| m.name == "Model whose file is gone").expect("listed, not hidden");
    assert_eq!(
        gone.problem.as_deref(),
        Some("The file is no longer where it was kept. It may have been moved or deleted on your Mac. Removing it here does not touch any file.")
    );
    assert_eq!(gone.problem.as_deref(), Some(gone.detail.as_str()), "the hub's words, untouched");
}

#[test]
fn the_count_is_of_the_models_that_can_be_opened() {
    assert_eq!(library().count_text, "4 models you can look inside");
}

#[test]
fn other_kinds_of_entry_are_not_models_to_look_inside_but_are_counted_and_a_design_opens_in_the_workbench() {
    let raw = json!({"items": [
        {"id": "design-pot-1", "name": "Pot", "kind": "project", "detail": "Your design, 2 versions."},
        {"id": "weird-1", "name": "Odd", "kind": "project", "detail": "Not a design"},
        {"id": "m-1", "name": "Egg", "kind": "model", "path": "/x/Egg.STL", "detail": "STL file"},
    ]});
    let v = library_view(&raw).unwrap();
    assert_eq!(v.models.len(), 1);
    assert_eq!(v.models[0].format, "STL", "an upper-case extension is still an STL");
    assert_eq!(v.count_text, "1 model you can look inside");
    assert_eq!(v.others_note.as_deref(), Some("1 other item in your Library is not listed: only STL and 3MF models can be looked inside."), "a project that is not a design is still only counted");
    // a design is listed on its own, by the DESIGN's id (the hub's `design-` prefix removed), which the workbench opens
    assert_eq!(v.designs.len(), 1);
    assert_eq!((v.designs[0].id.as_str(), v.designs[0].name.as_str(), v.designs[0].open_label), ("pot-1", "Pot", "Open the steps"));
}

#[test]
fn an_empty_library_says_so_and_a_list_the_app_cannot_read_is_an_error_not_an_empty_library() {
    let v = library_view(&json!({"items": []})).unwrap();
    assert_eq!(v.empty.as_ref().unwrap().title, "No models yet");
    assert_eq!(v.count_text, "No models to look inside");
    let e = library_view(&json!({"nonsense": 1})).expect_err("a Library with no items key is not an empty Library");
    assert!(e.contains("could not be read"), "{e}");
    assert!(library_view(&json!({"items": "no"})).is_err());
}

#[test]
fn one_library_item_the_app_cannot_read_is_said_and_the_rest_are_listed() {
    let mut raw = wire()["library"]["body"].clone();
    raw["items"].as_array_mut().unwrap().insert(1, json!({"id": 7, "name": ["not", "text"], "kind": "model"}));
    raw["items"].as_array_mut().unwrap().push(json!({"name": "no id at all", "kind": "model", "path": "/a.stl"}));
    let v = library_view(&raw).unwrap();
    assert_eq!(v.models.len(), 5, "the five readable models are all still there");
    assert_eq!(v.unreadable_note.as_deref(), Some("2 items in the hub's Library list could not be read, so they are not shown."));
}

// ------------------------------------------------------------------------------------- the inspection

#[test]
fn the_gardengnome_man_is_described_in_the_numbers_the_hub_measured() {
    let v = inspect("ginger");
    assert_eq!(v.title, "Garden gnome", "the Library's name for the file, which is what the hub puts in its report");
    assert_eq!(tile(&v, "parts"), "15");
    assert_eq!(tile(&v, "size"), "120.0 × 162.6 × 10.6 mm");
    assert_eq!(tile(&v, "faces"), "208,436");
    assert_eq!(tile(&v, "volume"), "68.8 cm³");
    assert_eq!(tile(&v, "watertight"), "Every part is watertight");
    assert_eq!(v.frame_note, "Sizes are as the model sits on the build plate.");
    assert_eq!(v.subtitle.as_deref(), Some("“Baumschmuck Lebkuchenmann Ornament”, made in BambuStudio-02.08.03.66"));
    assert_eq!(v.parts.len(), 15);
}

#[test]
fn a_part_shows_its_size_where_it_lies_its_faces_volume_and_colours() {
    let v = inspect("ginger");
    let body = part(&v, "Lebkuchenmann v4-SOLID-1");
    assert_eq!(body.index, Some(1));
    assert_eq!(body.size.as_deref(), Some("120.0 × 162.6 × 6.9 mm"));
    assert_eq!(body.bounds.as_deref(), Some("x 68.0 to 188.0 · y 46.7 to 209.3 · z 0.0 to 6.9 mm"));
    assert_eq!(body.faces.as_deref(), Some("111,264 faces"));
    assert_eq!(body.volume, "67.3 cm³");
    assert_eq!(body.watertight, Some(true));
    assert!(body.gaps.is_none() && body.role.is_none() && body.unreadable.is_none());
    assert_eq!(body.extruder.as_deref(), Some("Extruder 1"));
    assert_eq!(body.colour.as_deref(), Some("#FFFFFF"));
    let used: Vec<(&str, Option<&str>, &str)> = body.colours.iter().map(|c| (c.label.as_str(), c.colour.as_deref(), c.area.as_str())).collect();
    assert_eq!(used, [("Extruder 1", Some("#FFFFFF"), "138.6 cm²"), ("Extruder 2", Some("#BDA071"), "105.6 cm²")]);
    // and the model as a whole says which colours it uses, in extruder order
    let all: Vec<&str> = v.colours.iter().map(|c| c.label.as_str()).collect();
    assert_eq!(all, ["Extruder 1", "Extruder 2", "Extruder 3", "Extruder 4"]);
}

#[test]
fn a_model_with_gaps_says_so_and_gives_no_volume_instead_of_a_made_up_one() {
    let v = inspect("open");
    assert_eq!(tile(&v, "watertight"), "Some parts are not watertight");
    assert_eq!(tile(&v, "volume"), "Not given");
    let p = &v.parts[0];
    assert_eq!((p.watertight, p.volume.as_str(), p.gaps.as_deref()), (Some(false), "Not given", Some("4 open edges")));
    assert_eq!(p.colours[0].label, "No colour assigned");
    assert!(p.colours[0].colour.is_none(), "no colour is drawn for a part the file gave none");
    // The hub's own warning is passed on word for word.
    assert_eq!(v.warnings, ["Object 1 is not watertight (4 open edges), so its volume is not given."]);
}

#[test]
fn a_painted_model_that_orca_would_refuse_carries_the_hubs_sentence_and_the_hubs_notes() {
    let w = wire();
    let v = inspect("kitty");
    let note = v.slicer_note.clone().expect("this file was saved by a newer Bambu Studio");
    assert_eq!(note, "Saved by a newer Bambu Studio (2.8.3.66) than Orca's command line accepts; it needs a version stamp before slicing.");
    // The sentence is the HUB's: it is found, word for word, in the summary the hub itself wrote for this very file.
    assert!(w["inspect"]["kitty"]["body"]["summary"].as_str().unwrap().contains(&note));
    assert_eq!(v.notes.len(), 1);
    assert!(v.notes[0].starts_with("Bambu Studio recorded part of this model as imported from inches"), "{:?}", v.notes);
    let body = part(&v, "cat_like.stl");
    assert_eq!(body.approximate.as_deref(), Some("Areas are approximate: 2 triangles are hand-painted."));
    assert!(part(&v, "Generic-Torus").approximate.is_none());
}

#[test]
fn a_3mf_can_be_changed_and_the_form_offers_only_what_this_model_has() {
    let v = inspect("ginger");
    assert!(v.cannot_edit.is_none());
    let f = v.edit.expect("a 3MF can be edited");
    assert_eq!(f.max_steps, 8);
    assert_eq!(f.parts.len(), 15);
    assert_eq!((f.parts[0].value.as_str(), f.parts[0].label.as_str()), ("1", "1. Lebkuchenmann v4-SOLID-1"));
    let ex: Vec<&str> = f.extruders.iter().map(|e| e.label.as_str()).collect();
    assert_eq!(ex, ["Extruder 1 (#FFFFFF)", "Extruder 2 (#BDA071)", "Extruder 3 (#FF0000)", "Extruder 4 (#008000)"]);
    let y = f.axes.iter().find(|a| a.value == "y").unwrap();
    assert_eq!((y.across_label.as_str(), y.up_label.as_str()), ("Centre along x (mm)", "Centre along z (mm)"), "a hole along y is placed by x then z");
    let z = f.axes.iter().find(|a| a.value == "z").unwrap();
    assert_eq!((z.label.as_str(), z.across_label.as_str(), z.up_label.as_str()), ("z (height)", "Centre along x (mm)", "Centre along y (mm)"));
}

#[test]
fn an_stl_is_looked_at_but_no_change_is_offered_and_the_reason_is_said() {
    let v = inspect("stl");
    assert!(v.edit.is_none(), "an edit button that can only fail is a dead control");
    assert_eq!(v.cannot_edit.as_deref(), Some("Only a 3MF model can be changed here, because an STL has no separate parts or colours to keep."));
    // The reason is the hub's own: it refuses an STL edit for exactly this cause.
    let because = "because an STL has no separate parts or colours to keep";
    assert!(wire()["edit_refused"]["stl"]["body"]["reason"].as_str().unwrap().contains(because));
    assert!(STL_CANNOT_EDIT.contains(because));
    assert_eq!(tile(&v, "parts"), "1");
    assert_eq!(v.tiles.iter().find(|t| t.id == "parts").unwrap().label, "Part", "one part is not 'Parts'");
}

#[test]
fn a_part_the_app_cannot_read_is_a_row_that_says_so_and_the_other_fourteen_still_draw() {
    let mut raw = wire()["inspect"]["ginger"]["body"].clone();
    raw["report"]["parts"][1] = json!({"index": 2, "name": "Lebkuchenmann v4-SOLID-2", "triangles": "lots"});
    raw["report"]["parts"][2] = json!("not even an object");
    let v = inspect_view(&raw, "x").expect("the screen stands");
    assert_eq!(v.parts.len(), 15);
    let bad = &v.parts[1];
    assert_eq!(bad.name, "Lebkuchenmann v4-SOLID-2", "named, so the customer knows which");
    assert!(bad.unreadable.as_deref().unwrap().contains("could not be read"), "{:?}", bad.unreadable);
    assert!(bad.size.is_none() && bad.faces.is_none(), "nothing is drawn for it that the hub did not report");
    assert_eq!(v.parts[2].name, "Part 3");
    assert!(v.parts[2].unreadable.is_some());
    let fine = v.parts.iter().filter(|p| p.unreadable.is_none()).count();
    assert_eq!(fine, 13, "every other part drew");
    assert_eq!(part(&v, "Lebkuchenmann v4-SOLID-1").size.as_deref(), Some("120.0 × 162.6 × 6.9 mm"));
}

#[test]
fn a_colour_that_is_not_a_plain_hex_value_is_never_handed_to_the_webview() {
    for bad in ["red", "#FFF", "#GGGGGG", "#FFFFFF;background:url(x)", "javascript:1", ""] {
        assert_eq!(clean_colour(&Some(bad.to_string())), None, "{bad}");
    }
    assert_eq!(clean_colour(&Some("#bda071".into())), Some("#BDA071".into()));
    let mut raw = wire()["inspect"]["ginger"]["body"].clone();
    raw["report"]["parts"][0]["colour"] = json!("red;position:fixed");
    assert!(inspect_view(&raw, "x").unwrap().parts[0].colour.is_none());
}

#[test]
fn a_modifier_or_a_part_that_is_not_printed_is_named_and_is_not_offered_to_stretch_or_cut() {
    let mut raw = wire()["inspect"]["ginger"]["body"].clone();
    raw["report"]["parts"][3]["role"] = json!("modifier");
    raw["report"]["parts"][4]["printable"] = json!(false);
    raw["report"]["parts"][5]["role"] = json!("support_blocker");
    let v = inspect_view(&raw, "x").unwrap();
    assert_eq!(v.parts[3].role.as_deref(), Some("Modifier"));
    assert_eq!(v.parts[4].role.as_deref(), Some("Not printed"));
    assert_eq!(v.parts[5].role.as_deref(), Some("Support blocker"));
    assert!(v.parts[0].role.is_none(), "an ordinary part says nothing");
    let offered: Vec<String> = v.edit.unwrap().parts.into_iter().map(|p| p.value).collect();
    assert_eq!(offered.len(), 12);
    assert!(!offered.contains(&"4".to_string()) && !offered.contains(&"5".to_string()) && !offered.contains(&"6".to_string()));
}

#[test]
fn an_answer_with_no_report_is_an_error_and_never_an_empty_model() {
    let e = inspect_view(&json!({"summary": "x"}), "m").expect_err("no report");
    assert!(e.contains("could not be read"), "{e}");
    assert!(inspect_view(&json!({"report": "text"}), "m").is_err());
}

#[test]
fn numbers_read_as_a_person_reads_them() {
    assert_eq!(thousands(0), "0");
    assert_eq!(thousands(999), "999");
    assert_eq!(thousands(1000), "1,000");
    assert_eq!(thousands(1_234_567), "1,234,567");
    assert_eq!(size_text(&[120.0, 162.648, 10.554]).as_deref(), Some("120.0 × 162.6 × 10.6 mm"));
    assert_eq!(size_text(&[1.0, 2.0]), None, "two numbers are not a size");
    assert_eq!(size_text(&[1.0, f64::NAN, 3.0]), None);
}

// ------------------------------------------------------------------------------------- the request

#[test]
fn the_pencil_topper_typed_into_the_form_is_the_request_the_hub_accepted() {
    let w = wire();
    let steps = build_steps(&[stretch(), hex_hole()]).expect("typed correctly");
    let sent = &w["edit"]["topper"]["request"];
    assert_eq!(Value::Array(steps.clone()), sent["steps"], "the steps the hub took, field for field");
    assert_eq!(w["edit"]["topper"]["status"], 201);
    let body = edit_body(w["ids"]["ginger"].as_str().unwrap(), "Pencil topper", steps);
    assert_eq!(body, *sent, "the whole body, name and all");
}

#[test]
fn a_name_is_sent_only_when_one_was_typed() {
    let steps = build_steps(&[stretch()]).unwrap();
    assert!(edit_body("m", "", steps.clone()).get("name").is_none());
    assert!(edit_body("m", "   ", steps.clone()).get("name").is_none());
    assert_eq!(edit_body("m", "  Tall one ", steps)["name"], "Tall one");
}

#[test]
fn what_was_left_at_the_hubs_choice_is_left_out_of_the_request() {
    let plain = DraftStep { by: "factor".into(), amount: "1.5".into(), ..draft("scale") };
    assert_eq!(build_steps(&[plain]).unwrap()[0], json!({"op": "scale", "part": 1, "axis": "z", "factor": 1.5}), "no extruder, no zone");
    let uniform = DraftStep { by: "factor".into(), amount: "1.5".into(), zone: "uniform".into(), ..draft("scale") };
    assert_eq!(build_steps(&[uniform]).unwrap()[0]["zone"], "uniform");
    let mut h = hex_hole();
    h.direction = "+".into();
    assert!(build_steps(&[h.clone()]).unwrap()[0].get("direction").is_none(), "+ is the hub's default");
    h.direction = "-".into();
    h.wall_extruder = "3".into();
    h.reach = "depth".into();
    h.distance = "5".into();
    let s = build_steps(&[h]).unwrap();
    assert_eq!((s[0]["direction"].clone(), s[0]["wall_extruder"].clone(), s[0]["depth_mm"].clone()), (json!("-"), json!(3), json!(5.0)));
    assert!(s[0].get("end_mm").is_none(), "depth or end, never both");
}

#[test]
fn something_that_is_not_a_number_is_said_in_a_sentence_and_nothing_is_sent() {
    let mut s = stretch();
    s.amount = "".into();
    assert_eq!(build_steps(&[s.clone()]).unwrap_err(), "Change 1: Say how long, in millimetres, the part should be along that axis.");
    s.amount = "eighteen".into();
    assert_eq!(build_steps(&[s]).unwrap_err(), "Change 1: “eighteen” is not a number. Say how long, in millimetres, the part should be along that axis.");
    let mut h = hex_hole();
    h.up = "9,5".into();
    let e = build_steps(&[stretch(), h]).unwrap_err();
    assert!(e.starts_with("Change 2: “9,5” is not a number."), "the second change is named: {e}");
    for bad in ["NaN", "inf", "-inf", "1e999"] {
        let mut s = stretch();
        s.amount = bad.into();
        assert!(build_steps(&[s]).is_err(), "{bad} is not a size");
    }
}

#[test]
fn an_incomplete_form_is_refused_before_the_hub_is_asked() {
    assert_eq!(build_steps(&[]).unwrap_err(), "Add at least one change.");
    let mut s = stretch();
    s.axis = "".into();
    assert_eq!(build_steps(&[s]).unwrap_err(), "Change 1: choose an axis, x, y or z.");
    let mut s = stretch();
    s.op = "melt".into();
    assert_eq!(build_steps(&[s]).unwrap_err(), "Change 1: choose whether to stretch a part or cut a hole.");
    let mut s = stretch();
    s.by = "".into();
    assert!(build_steps(&[s]).unwrap_err().contains("choose whether to give a length or a multiple"));
    let mut h = hex_hole();
    h.reach = "".into();
    assert!(build_steps(&[h]).unwrap_err().contains("how deep the hole goes or where it stops"));
    let mut s = stretch();
    s.part = "the body".into();
    assert!(build_steps(&[s]).unwrap_err().contains("is not a whole number"));
    assert!(build_steps(&vec![stretch(); 9]).unwrap_err().starts_with("That is more than 8 changes at once."));
    assert_eq!(build_steps(&vec![stretch(); 8]).unwrap().len(), 8);
}

#[test]
fn how_big_is_the_verbs_to_judge_so_a_zero_or_a_negative_is_sent_for_the_hub_to_refuse_in_its_words() {
    let mut s = stretch();
    s.amount = "0".into();
    assert!(build_steps(&[s]).is_ok());
    let mut h = hex_hole();
    h.size = "-4".into();
    assert!(build_steps(&[h]).is_ok());
}

// ------------------------------------------------------------------------------------- the answer

fn topper() -> EditDone {
    edit_done(&wire()["edit"]["topper"]["body"], "Garden gnome").expect("the hub's own answer")
}

#[test]
fn a_saved_edit_says_where_it_went_and_that_the_original_is_untouched() {
    let d = topper();
    assert_eq!(d.title, "Saved as a new model");
    assert_eq!(d.text, "Saved as “Pencil topper” in your Library. Your original, “Garden gnome”, is untouched.");
    assert_eq!(d.saved.name, "Pencil topper");
    assert_eq!(d.saved.format, "3MF");
    assert!(d.saved.id.starts_with("m-") && d.saved.id != wire()["ids"]["ginger"].as_str().unwrap());
}

#[test]
fn each_step_is_told_back_in_the_numbers_the_verb_reported() {
    let d = topper();
    assert_eq!(d.lines.len(), 2);
    assert_eq!(
        d.lines[0].text,
        "Stretched Lebkuchenmann v4-SOLID-1 along z: the band from 3.5 to 4.8 mm was made 9.50 times longer. \
         14 parts attached to it moved 11.1 mm along z to stay on."
    );
    assert_eq!(d.lines[0].warnings, ["1 triangles of the held colours touch the stretched colour where it moved and were moved with it; the colour boundary is not level."]);
    assert_eq!(
        d.lines[1].text,
        "Cut a hexagonal hole into Lebkuchenmann v4-SOLID-1, 7.8 mm across the flats, from 83.7 to 133.9 mm along y (50.2 mm deep). It took out 2.7 cm³."
    );
    assert!(d.lines[1].warnings.is_empty());
}

#[test]
fn the_result_is_drawn_from_the_report_the_hub_read_back_from_the_saved_file() {
    let d = topper();
    assert_eq!(d.result.title, "Pencil topper");
    assert_eq!(tile(&d.result, "size"), "120.0 × 162.6 × 21.6 mm", "the body is 18 mm tall now, and the decorations rode up with it");
    assert_eq!(tile(&d.result, "parts"), "15");
    assert_eq!(tile(&d.result, "faces"), "209,216");
    assert!(d.result.edit.is_some(), "the new model can be changed again");
}

#[test]
fn an_edit_with_no_attached_parts_does_not_claim_any_moved() {
    let w = wire();
    let d = edit_done(&w["edit"]["second_stretch_zone"]["body"], "Garden gnome").unwrap();
    assert!(!d.lines[0].text.contains("attached"), "{}", d.lines[0].text);
    assert_eq!(d.lines[0].text, "Stretched Lebkuchenmann v4-SOLID-2 along z: the band from 6.9 to 10.6 mm was made 1.50 times longer.");
    assert_eq!(d.saved.name, "Garden gnome (edited)", "the hub's own default name when none was typed");
}

#[test]
fn a_round_hole_is_called_round_and_measured_across() {
    let mut raw = wire()["edit"]["topper"]["body"].clone();
    raw["steps"][1]["shape"] = json!("round");
    let d = edit_done(&raw, "x").unwrap();
    assert!(d.lines[1].text.starts_with("Cut a round hole into Lebkuchenmann v4-SOLID-1, 7.8 mm across, from"), "{}", d.lines[1].text);
}

#[test]
fn an_answer_the_app_cannot_read_never_says_the_edit_failed() {
    let w = wire();
    for broken in [json!({}), json!({"report": null}), json!({"model": {"id": ""}, "report": w["edit"]["topper"]["body"]["report"]}), json!("nope")] {
        let e = edit_done(&broken, "x").expect_err("unreadable");
        assert!(e.ends_with("If it saved the change, the new model is in your Library."), "{e}");
        assert!(!e.to_lowercase().contains("failed") && !e.contains("not saved"), "{e}");
    }
}

#[test]
fn a_step_the_app_cannot_read_is_a_line_that_says_so_and_the_rest_are_told() {
    let mut raw = wire()["edit"]["topper"]["body"].clone();
    raw["steps"][0] = json!({"op": "scale", "part": "one"});
    let d = edit_done(&raw, "x").unwrap();
    assert_eq!(d.lines[0].text, "The hub made a change, but its account of it could not be read.");
    assert!(d.lines[1].text.starts_with("Cut a hexagonal hole"));
}

#[test]
fn a_timed_out_edit_says_it_may_still_finish_but_any_other_failure_is_the_hubs_own_sentence() {
    assert_eq!(edit_failed(crate::hub::NO_ANSWER_IN_TIME.to_string()), EDIT_NO_ANSWER);
    assert!(EDIT_NO_ANSWER.contains("Look in your Library before trying again"));
    let hub_said = "That hole is wider than Lebkuchenmann v4-SOLID-1 itself is in that direction, so it cannot be cut into it. Nothing was saved and your original model is untouched.";
    assert_eq!(edit_failed(hub_said.to_string()), hub_said);
}

#[test]
fn the_app_waits_longer_than_the_hub_may_work() {
    // The hub stops one job at 120 s and runs one at a time; a request can wait out a job and then run its own.
    assert!(MODEL_JOB_WAIT >= Duration::from_secs(2 * 120 + 30), "{MODEL_JOB_WAIT:?}");
    assert_eq!(MAX_STEPS, 8, "the hub's own limit (meshwork.MAX_STEPS)");
}

#[test]
fn a_step_file_is_offered_to_be_made_printable_not_counted_as_not_listed() {
    let raw = json!({"items": [
        {"id": "m-1", "name": "Egg", "kind": "model", "path": "/x/Egg.stl", "detail": "STL file"},
        {"id": "s-1", "name": "Bracket.step", "kind": "model", "path": "/x/Bracket.step", "detail": "STEP file, 3 MB."},
        {"id": "s-2", "name": "Hinge", "kind": "model", "path": "/x/HINGE.STP", "detail": "STEP file"},
        {"id": "g-1", "name": "Plate", "kind": "model", "path": "/x/Plate.gcode", "detail": "G-code"},
    ]});
    let v = library_view(&raw).unwrap();
    assert_eq!(v.models.len(), 1, "a STEP file is not a model to look inside");
    assert_eq!(v.count_text, "1 model you can look inside", "and is not counted as one");
    let steps: Vec<(&str, &str, &str)> = v.step_files.iter().map(|m| (m.id.as_str(), m.format.as_str(), m.path.as_str())).collect();
    assert_eq!(steps, [("s-1", "STEP", "/x/Bracket.step"), ("s-2", "STEP", "/x/HINGE.STP")], ".stp in any case is a STEP file too");
    assert_eq!(v.step_files[0].detail, "STEP file, 3 MB.");
    assert_eq!(v.others_note.as_deref(), Some("1 other item in your Library is not listed: only STL and 3MF models can be looked inside."), "only the G-code is left over");
}

#[test]
fn a_library_of_only_a_step_file_is_not_empty() {
    let raw = json!({"items": [{"id": "s-1", "name": "Bracket", "kind": "model", "path": "/x/Bracket.step", "detail": "STEP file"}]});
    let v = library_view(&raw).unwrap();
    assert!(v.empty.is_none(), "the screen must not say there are no models when there is a drawing to make printable");
    assert_eq!(v.step_files.len(), 1);
    assert_eq!(v.count_text, "No models to look inside");
    assert!(library_view(&json!({"items": []})).unwrap().empty.is_some(), "a truly empty Library still says so");
}
