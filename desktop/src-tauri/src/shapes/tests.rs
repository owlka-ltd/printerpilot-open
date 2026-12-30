//! What "Start from a basic shape" decides: the catalogue as the hub really sends it, the settings (ranges, steps, what is hidden,
//! Reset), the request bodies, the sketch pad's rules and the pictures loop. The wire is `tests/fixtures/shapes_wire.json`,
//! captured from the hub's own code; the expected bodies and sentences are the phone's (`ShapeDraft`, `SketchDocument`,
//! `ShapePreviewDriver`).

use super::*;
use crate::hub::HubError;
use sketch::{Action, Mode, Sketch};

const WIRE: &str = include_str!("../../tests/fixtures/shapes_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn catalogue() -> Catalogue {
    parse_catalogue(&wire()["catalogue"]).unwrap()
}

fn shape(id: &str) -> Shape {
    catalogue().shape(id).unwrap_or_else(|| panic!("the hub has no {id}")).clone()
}

fn vals(pairs: &[(&str, Value)]) -> Values {
    pairs.iter().map(|(k, v)| (k.to_string(), v.clone())).collect()
}

fn number_row(v: &EditorView, name: &str) -> (f64, String, bool) {
    for g in &v.groups {
        for r in &g.rows {
            if let Row::Number { name: n, value, value_text, is_default, .. } = r {
                if n == name {
                    return (*value, value_text.clone(), *is_default);
                }
            }
        }
    }
    panic!("no number row {name}")
}

fn row_names(v: &EditorView) -> Vec<String> {
    v.groups
        .iter()
        .flat_map(|g| g.rows.iter())
        .map(|r| match r {
            Row::Number { name, .. } | Row::Toggle { name, .. } | Row::Choice { name, .. } | Row::Drawing { name, .. } => name.clone(),
        })
        .collect()
}

// ---------------------------------------------------------------- the catalogue is read as the hub sends it

#[test]
fn the_real_catalogue_is_read_whole() {
    let c = catalogue();
    assert_eq!(c.shapes.len(), 89);
    assert_eq!(c.categories.len(), 10);
    assert_eq!(c.unreadable, 0, "a shape this app cannot read is left out and counted; the hub's own must all read");
    assert_eq!(c.categories.iter().map(|k| k.count).sum::<usize>(), 89, "the hub's counts add up to the shapes");
    let box_ = c.shape("box").unwrap();
    let width = box_.param("width").unwrap();
    assert_eq!((width.kind, width.min, width.max, width.step, width.unit.as_str()), (Kind::Num, 2.0, 300.0, 1.0, "mm"));
    assert_eq!(width.default, json!(40), "a whole default reads whole");
    let teeth = c.shape("spur_gear").unwrap().param("teeth").unwrap();
    assert_eq!((teeth.kind, teeth.min, teeth.max), (Kind::Int, 8.0, 80.0));
}

#[test]
fn one_shape_this_app_cannot_read_is_left_out_and_the_rest_are_kept() {
    let mut raw = wire()["catalogue"].clone();
    raw["shapes"][0]["params"][0]["kind"] = json!("hologram");
    let c = parse_catalogue(&raw).unwrap();
    assert_eq!((c.shapes.len(), c.unreadable), (88, 1));
    match load_view(&c) {
        LoadView::Ready { unreadable, .. } => assert_eq!(unreadable.as_deref(), Some("1 shape from your Mac couldn't be read and is left out.")),
        other => panic!("{other:?}"),
    }
    assert!(parse_catalogue(&json!({"shapes": []})).is_err(), "no version, no library");
}

#[test]
fn every_default_drawing_in_the_hubs_library_is_one_the_pad_calls_buildable() {
    // The pad's check is a port of the hub's `outline_problem`; if the port disagreed with the hub, a shape would open already
    // refused.
    let c = catalogue();
    let sketches: Vec<&Shape> = c.shapes.iter().filter(|s| s.is_sketch()).collect();
    assert_eq!(sketches.iter().map(|s| s.id.as_str()).collect::<Vec<_>>(), ["draw_outline", "draw_smooth", "draw_stroke", "draw_spin"]);
    for s in sketches {
        assert_eq!(sketch_problem(s, &defaults(s)), None, "{}", s.id);
    }
}

// ---------------------------------------------------------------- the picker: search, categories, recents

#[test]
fn typing_gear_puts_the_gear_first_and_an_empty_search_is_everything_in_the_hubs_order() {
    let c = catalogue();
    let hits = c.search("gear");
    assert!(!hits.is_empty());
    assert!(hits.iter().any(|s| s.id == "spur_gear"));
    let named = hits.iter().take_while(|s| s.name.to_lowercase().contains("gear")).count();
    assert!(named >= 2, "the shapes with gear in their name come first");
    assert!(hits[named..].iter().all(|s| !s.name.to_lowercase().contains("gear")), "and none that merely mention one is above them");
    assert_eq!(hits[0].id, "gear_rack", "a name that BEGINS with the word ranks highest");
    assert_eq!(c.search("").len(), 89);
    assert_eq!(c.search("   ").len(), 89);
    assert!(c.search("zzzzqq").is_empty());
    // every typed word has to match
    assert!(c.search("gear zzzzqq").is_empty());
    assert_eq!(c.search("BOX")[0].id, "box", "case does not matter");
}

#[test]
fn browsing_groups_by_category_in_the_hubs_order_and_searching_is_one_list() {
    let c = catalogue();
    let b = browse(&c, "", None, &[]);
    assert!(!b.searching && b.count_text.is_none() && b.no_match.is_none());
    assert_eq!(b.sections.iter().map(|s| s.tiles.len()).sum::<usize>(), 89);
    assert_eq!(b.sections[0].id, "basic");
    assert_eq!(b.sections[0].title, "Basic solids");
    assert!(b.sections[0].subtitle.is_some());
    let pencil: Vec<&str> = b.sections.iter().flat_map(|s| s.tiles.iter()).filter(|t| t.sketch).map(|t| t.id.as_str()).collect();
    assert_eq!(pencil, ["draw_outline", "draw_smooth", "draw_stroke", "draw_spin"], "the sketch shapes say so");

    let one = browse(&c, "", Some("sketch"), &[]);
    assert_eq!(one.sections.len(), 1);
    assert_eq!(one.sections[0].tiles.len(), 4);

    let found = browse(&c, "gear", None, &[]);
    assert!(found.searching);
    assert_eq!(found.sections.len(), 1);
    assert_eq!(found.sections[0].tiles[0].id, "gear_rack");
    assert_eq!(found.sections[0].tiles[0].category.as_deref(), Some("Mechanical parts"), "a match says where it lives");
    assert_eq!(found.count_text, Some(format!("{} shapes", found.sections[0].tiles.len())));
    // a category narrows a search
    assert!(browse(&c, "gear", Some("basic"), &[]).no_match.is_some());
    // one hit reads "1 shape"
    assert_eq!(browse(&c, "spur", None, &[]).count_text.as_deref(), Some("1 shape"));
}

#[test]
fn nothing_found_says_so_and_offers_to_clear() {
    let b = browse(&catalogue(), "flux", None, &[]);
    let n = b.no_match.expect("a sentence, not an empty screen");
    assert_eq!(n.title, "No shape matches \u{201C}flux\u{201D}.");
    assert!(n.hint.contains("\u{201C}gear\u{201D}"));
    assert_eq!(n.clear_label, "Clear search");
    assert!(b.sections.is_empty());
}

#[test]
fn recently_used_shapes_sit_on_top_only_when_browsing_all() {
    let c = catalogue();
    let recent = vec!["spur_gear".to_string(), "box".to_string(), "no_such_shape".to_string()];
    let b = browse(&c, "", None, &recent);
    assert_eq!(b.sections[0].title, "Recently used");
    assert_eq!(b.sections[0].tiles.iter().map(|t| t.id.as_str()).collect::<Vec<_>>(), ["spur_gear", "box"], "a shape the hub no longer has is dropped");
    assert_ne!(browse(&c, "", Some("basic"), &recent).sections[0].title, "Recently used");
    assert_ne!(browse(&c, "box", None, &recent).sections[0].title, "Recently used");
}

#[test]
fn the_chips_are_all_then_each_category_with_the_hubs_count() {
    match load_view(&catalogue()) {
        LoadView::Ready { chips, search_placeholder, total, version, .. } => {
            assert_eq!(search_placeholder, "Search 89 shapes");
            assert_eq!(total, 89);
            assert_eq!(version, wire()["catalogue"]["version"].as_str().unwrap());
            assert_eq!((chips[0].id.clone(), chips[0].name.as_str(), chips[0].count), (None, "All", 89));
            assert_eq!(chips.len(), 11);
            assert_eq!(chips[1].id.as_deref(), Some("basic"));
            assert_eq!(chips[1].count, 17);
        }
        other => panic!("{other:?}"),
    }
}

// ---------------------------------------------------------------- the settings: ranges, units, defaults, Reset

#[test]
fn the_settings_open_at_the_defaults_in_the_hubs_groups_with_units_and_ranges() {
    let s = shape("box");
    let v = editor_view(&s, &defaults(&s), None);
    assert_eq!((v.title.as_str(), v.default_name.as_str()), ("Box", "Box"));
    assert_eq!(v.groups.iter().map(|g| g.title.as_str()).collect::<Vec<_>>(), ["Size", "Finish"]);
    assert_eq!(row_names(&v), ["width", "depth", "height", "corner_radius", "edge_round"]);
    assert!(v.all_default);
    match &v.groups[0].rows[0] {
        Row::Number { label, value, value_text, min_text, max_text, step, is_default, reset_label, edit_text, .. } => {
            assert_eq!(label, "Width (left to right)", "the hub writes lower case; the screen capitalises the first letter");
            assert_eq!((*value, value_text.as_str(), min_text.as_str(), max_text.as_str()), (40.0, "40 mm", "2 mm", "300 mm"));
            assert_eq!((*step, edit_text.as_str(), *is_default), (1.0, "40", true));
            assert_eq!(reset_label, "Reset width (left to right) to 40 mm");
        }
        other => panic!("{other:?}"),
    }
    // a half-millimetre step is kept
    match &v.groups[1].rows[1] {
        Row::Number { step, .. } => assert_eq!(*step, 0.5),
        other => panic!("{other:?}"),
    }
}

#[test]
fn units_read_as_the_phone_reads_them() {
    let p = |unit: &str| Param {
        name: "x".into(),
        kind: Kind::Num,
        label: "x".into(),
        unit: unit.into(),
        min: 0.0,
        max: 100.0,
        step: 1.0,
        default: json!(0),
        choices: vec![],
        help: String::new(),
        when: None,
        group: String::new(),
        min_points: 0,
        max_points: 0,
        extent: 300.0,
        drawing: String::new(),
    };
    assert_eq!(with_unit(2.5, &p("mm").unit), "2.5 mm");
    assert_eq!(with_unit(30.0, &p("%").unit), "30%");
    assert_eq!(with_unit(45.0, &p("degrees").unit), "45\u{00B0}");
    assert_eq!(with_unit(8.0, &p("").unit), "8", "a count has no unit");
    assert_eq!(number_text(0.15), "0.15");
    assert_eq!(number_text(2.0), "2");
}

#[test]
fn a_number_is_moved_inside_its_range_and_onto_its_step() {
    let s = shape("box");
    let width = s.param("width").unwrap();
    assert_eq!(snap(1000.0, width), 300.0);
    assert_eq!(snap(-5.0, width), 2.0);
    assert_eq!(snap(f64::NAN, width), 40.0, "not a number falls back to the default");
    let edge = s.param("edge_round").unwrap(); // 0 to 20 by 0.5
    assert_eq!(snap(3.3, edge), 3.5);
    assert_eq!(snap(3.2, edge), 3.0);
    let teeth = shape("spur_gear").param("teeth").unwrap().clone();
    assert_eq!(snap(20.4, &teeth), 20.0, "a count is whole");
    assert_eq!(snap(20.6, &teeth), 21.0);
    assert_eq!((snap(500.0, &teeth), snap(-5.0, &teeth)), (80.0, 8.0), "a count is kept inside its range too");
    // a step that would leave a gap before the maximum still lets the maximum through
    let odd = Param { min: 0.0, max: 10.0, step: 4.0, ..edge.clone() };
    assert_eq!(snap(10.0, &odd), 10.0);
}

#[test]
fn a_slider_move_a_typed_number_and_a_typed_mistake_are_each_handled_in_rust() {
    let s = shape("box");
    let (v, n) = apply(&s, &defaults(&s), &Edit::Number { name: "width".into(), value: 55.4 });
    assert_eq!(v["width"], json!(55));
    assert!(n.is_none());

    let (v, n) = apply(&s, &v, &Edit::Typed { name: "width".into(), text: " 12,4 ".into() });
    assert_eq!(v["width"], json!(12), "a comma is a decimal point, and 12.4 lands on the 1 mm step");
    assert!(n.is_none());

    let (v2, n) = apply(&s, &v, &Edit::Typed { name: "width".into(), text: "500".into() });
    assert_eq!(v2["width"], json!(300));
    assert_eq!(n.unwrap().text, "Limited to 300 mm: the range is 2 to 300 mm.");

    let (v3, n) = apply(&s, &v2, &Edit::Typed { name: "width".into(), text: "wide".into() });
    assert_eq!(v3["width"], json!(300), "a typo changes nothing");
    assert_eq!(n.unwrap().text, "That is not a number.");

    // an unknown setting, or a number sent for a switch, changes nothing
    let (v4, _) = apply(&s, &v3, &Edit::Number { name: "nope".into(), value: 1.0 });
    assert_eq!(v4, normalise(&s, &v3));
}

#[test]
fn reset_puts_one_setting_or_all_of_them_back() {
    let s = shape("box");
    let (v, _) = apply(&s, &defaults(&s), &Edit::Number { name: "width".into(), value: 80.0 });
    let (v, _) = apply(&s, &v, &Edit::Number { name: "height".into(), value: 90.0 });
    let view = editor_view(&s, &v, None);
    assert!(!view.all_default);
    assert_eq!(number_row(&view, "width"), (80.0, "80 mm".to_string(), false));
    assert_eq!(number_row(&view, "depth").2, true);

    let (one, _) = apply(&s, &v, &Edit::Reset { name: "width".into() });
    let view = editor_view(&s, &one, None);
    assert_eq!(number_row(&view, "width"), (40.0, "40 mm".to_string(), true));
    assert_eq!(number_row(&view, "height").0, 90.0, "the others are left alone");
    assert!(!view.all_default);

    let (all, _) = apply(&s, &v, &Edit::ResetAll);
    assert_eq!(all, defaults(&s));
    assert!(editor_view(&s, &all, None).all_default);
}

#[test]
fn a_setting_that_only_matters_with_another_on_is_hidden_until_it_is_on() {
    let s = shape("dome"); // `wall` only when `hollow` is on
    let off = apply(&s, &defaults(&s), &Edit::Flag { name: "hollow".into(), on: false }).0;
    let on = apply(&s, &defaults(&s), &Edit::Flag { name: "hollow".into(), on: true }).0;
    assert!(!row_names(&editor_view(&s, &off, None)).contains(&"wall".to_string()));
    assert!(row_names(&editor_view(&s, &on, None)).contains(&"wall".to_string()));
    // a whole group with nothing to show is not drawn
    let hidden = Param { when: Some(("hollow".into(), json!(true))), ..s.param("wall").unwrap().clone() };
    assert!(is_visible(&s, &on, &hidden) && !is_visible(&s, &off, &hidden));
}

#[test]
fn a_choice_is_taken_only_if_the_hub_offered_it_and_a_switch_only_as_a_switch() {
    let s = shape("finger_ring");
    let (v, _) = apply(&s, &defaults(&s), &Edit::Choice { name: "style".into(), value: "flat".into() });
    assert_eq!(v["style"], json!("flat"));
    let (v, _) = apply(&s, &v, &Edit::Choice { name: "style".into(), value: "spiky".into() });
    assert_eq!(v["style"], json!("flat"), "not on the hub's list, so not taken");
    let view = editor_view(&s, &v, None);
    let choice = view.groups.iter().flat_map(|g| &g.rows).find_map(|r| match r {
        Row::Choice { name, segmented, choices, value, .. } if name == "style" => Some((*segmented, choices.len(), value.clone())),
        _ => None,
    });
    assert_eq!(choice, Some((true, 2, "flat".to_string())), "up to three options sit side by side");
    // values from the window are never trusted as they came
    let mut dirty = defaults(&s);
    dirty.insert("style".into(), json!(12));
    dirty.insert("surprise".into(), json!(true));
    let n = normalise(&s, &dirty);
    assert_eq!(n["style"], s.param("style").unwrap().default);
    assert!(!n.contains_key("surprise"));
}

// ---------------------------------------------------------------- the request bodies

#[test]
fn the_preview_body_is_the_kind_and_the_settings_and_nothing_else() {
    let s = shape("box");
    let (v, _) = apply(&s, &defaults(&s), &Edit::Number { name: "width".into(), value: 50.0 });
    assert_eq!(
        preview_body(&s, &v),
        json!({"kind": "box", "params": {"width": 50, "depth": 30, "height": 20, "corner_radius": 0, "edge_round": 0}})
    );
    // the same settings in any order are the same key
    let mut shuffled = Values::new();
    for k in ["edge_round", "height", "width", "corner_radius", "depth"] {
        shuffled.insert(k.into(), v[k].clone());
    }
    assert_eq!(preview_key(&preview_body(&s, &v)), preview_key(&preview_body(&s, &shuffled)));
}

#[test]
fn building_sends_the_phones_part_document_and_intent() {
    let s = shape("box");
    let body = build_body(&s, &defaults(&s), "  My box ").unwrap();
    assert_eq!(
        body,
        json!({
            "part": {
                "schema": 1,
                "name": "My box",
                "description": "Made in PrinterPilot from the box shape.",
                "ops": [{"id": "body", "op": "shape", "kind": "box",
                         "params": {"width": 40, "depth": 30, "height": 20, "corner_radius": 0, "edge_round": 0}}]
            },
            "intent": "Started from the box shape."
        })
    );
}

#[test]
fn a_nameless_build_or_a_crossing_drawing_builds_no_body_at_all() {
    let s = shape("box");
    assert_eq!(build_body(&s, &defaults(&s), "   ").unwrap_err(), "Give it a name.");
    let d = shape("draw_outline");
    let bow_tie = apply(&d, &defaults(&d), &Edit::Points { name: "outline".into(), points: vec![[-20.0, -20.0], [20.0, 20.0], [20.0, -20.0], [-20.0, 20.0]] }).0;
    let why = build_body(&d, &bow_tie, "Bow").unwrap_err();
    assert!(why.starts_with("The line from point 1 to 2 crosses the line from point 3 to 4."), "{why}");
}

#[test]
fn the_build_button_says_why_it_is_off_and_when_to_say_it() {
    let s = shape("box");
    let v = defaults(&s);
    let fresh = build_bar(&s, &v, "", None, false);
    assert!(!fresh.can_build);
    assert_eq!(fresh.reason.as_deref(), Some("Give it a name."));
    assert!(!fresh.show_reason, "an empty name box on a fresh screen is not an accusation");
    let ok = build_bar(&s, &v, "Box", None, false);
    assert!(ok.can_build && ok.reason.is_none());
    assert_eq!(ok.button, "Build it");
    let busy = build_bar(&s, &v, "Box", None, true);
    assert!(!busy.can_build);
    assert_eq!(busy.button, "Building\u{2026}");
    // the hub said no to these settings, in words: shown, and Build is off
    let refused = build_bar(&s, &v, "Box", Some("A 20 mm hole leaves no wall."), false);
    assert!(!refused.can_build && refused.show_reason);
    assert_eq!(refused.reason.as_deref(), Some("A 20 mm hole leaves no wall."));
    // a drawing that crosses itself is said even before a name
    let d = shape("draw_outline");
    let bad = apply(&d, &defaults(&d), &Edit::Points { name: "outline".into(), points: vec![[0.0, 0.0], [10.0, 0.0]] }).0;
    let b = build_bar(&d, &bad, "", None, false);
    assert!(b.show_reason);
}

// ---------------------------------------------------------------- the answers

#[test]
fn the_real_created_design_is_drawn_with_its_checks_and_the_hubs_own_summary() {
    let b = built_from(&wire()["created_box"]["body"]).unwrap();
    assert_eq!((b.design.as_str(), b.name.as_str()), ("box-945ce7", "Box"));
    assert_eq!(b.size_text.as_deref(), Some("40 \u{00D7} 30 \u{00D7} 20 mm"));
    assert_eq!(b.volume_text.as_deref(), Some("24.0 cm\u{00B3} of plastic"));
    assert_eq!(b.summary.as_deref(), Some("I could not check everything: I do not know this printer's bed size, so I cannot say whether it fits."));
    assert_eq!(b.checks.len(), 7);
    assert_eq!(b.checks.iter().find(|c| c.check == "bed").unwrap().state, "unknown", "I could not tell is not a failure");
    assert_eq!(b.checks.iter().filter(|c| c.state == "pass").count(), 6);
    assert_eq!(b.checks_title, Some("Checks"));
    assert!(b.saved_where.contains("Library") && b.saved_where.contains("workbench") && !b.saved_where.contains("coming"), "says where it went and where to change its steps");
}

#[test]
fn an_answer_that_names_no_design_says_the_hub_may_still_have_made_one() {
    for raw in [json!(null), json!({}), json!({"design": "d"}), json!({"revision": "r"})] {
        let e = built_from(&raw).unwrap_err();
        assert!(e.contains("If it finished, the design is in your Library."), "{e}");
    }
    let sizes = built_from(&json!({"design": "d", "revision": "r", "dimensions_mm": [40.0, 30.5, 20.0]})).unwrap();
    assert_eq!(sizes.size_text.as_deref(), Some("40 \u{00D7} 30.5 \u{00D7} 20 mm"), "whole millimetres unless the number needs more");
    assert_eq!(sizes.name, "d", "no name: the design's own id");
    assert!(sizes.checks.is_empty() && sizes.checks_title.is_none());
}

#[test]
fn a_preview_refusal_is_the_hubs_sentence_alone_and_other_trouble_is_not_called_a_refusal() {
    let refused = &wire()["refused_gear"]["body"];
    let reason = refused["reason"].as_str().unwrap().to_string();
    let err = HubError::Refused { status: 422, reason: reason.clone(), fix: refused["fix"].as_str().map(str::to_string), rejected: vec![], retry_after_s: None };
    match preview_from(Err(err)) {
        Err(PreviewView::Refused { message }) => assert_eq!(message, reason, "the reason only; the phone shows no fix on a preview"),
        other => panic!("{other:?}"),
    }
    // 503: the engine is not installed -- not fixable by a setting
    let e = HubError::Refused { status: 503, reason: "The design engine is not installed.".into(), fix: Some("Install it.".into()), rejected: vec![], retry_after_s: None };
    assert!(matches!(preview_from(Err(e)), Err(PreviewView::Failed { message }) if message == "The design engine is not installed. Install it."));
    // a hub too old to have the route
    let e = crate::hub::refusal(404, b"404: Not Found");
    assert!(matches!(preview_from(Err(e)), Err(PreviewView::Failed { message }) if message == ENGINE_REFUSED));
    // no connection
    assert!(matches!(preview_from(Err(HubError::NotRunning)), Err(PreviewView::Failed { .. })));
    // bytes that are not a model
    assert!(matches!(preview_from(Ok(b"hello".to_vec())), Err(PreviewView::Failed { message }) if message == PREVIEW_UNREADABLE));
}

#[test]
fn the_real_preview_is_measured_from_the_mesh_that_arrived() {
    use base64::Engine as _;
    let w = &wire()["preview_box_50_20_10"];
    let bytes = B64.decode(w["stl_b64"].as_str().unwrap()).unwrap();
    let mesh = stl::parse(&bytes).unwrap();
    assert_eq!(mesh.triangles, 12);
    assert_eq!(mesh.vertices.len() / 3, 8, "the corners are welded: a box has eight");
    let size = mesh.size();
    assert_eq!((size[0].round(), size[1].round(), size[2].round()), (50.0, 20.0, 10.0), "the same as the hub's own header, {}", w["x_size_mm"]);
    assert!((mesh.volume_cm3() - 10.0).abs() < 1e-3, "{}", mesh.volume_cm3());
    let r = ready_from(&mesh);
    assert_eq!(r.size_text, "50 \u{00D7} 20 \u{00D7} 10 mm");
    assert_eq!(r.volume_text, "10.0 cm\u{00B3}");
    assert_eq!(r.dims.iter().map(|d| (d.axis, d.text.as_str())).collect::<Vec<_>>(), [("W", "50"), ("D", "20"), ("H", "10")]);
    // the viewer's own check accepts what is handed to it
    let p = &r.part;
    let wp = viewer::WirePart { colour: None, vertex_count: p.vertex_count, triangle_count: p.triangle_count, vertices: p.vertices.clone(), indices: p.indices.clone() };
    assert!(viewer::check_part(&wp).is_some(), "the 3D view would draw it");
}

// ---------------------------------------------------------------- the 3D view: Views, size box, wireframe (the phone's ShapeViewerCard)

fn box_ready() -> Ready {
    ready_from(&stl::parse(&stl::cuboid([0.0; 3], [50.0, 20.0, 10.0])).unwrap())
}

#[test]
fn the_views_menu_has_the_phones_four_views_in_the_phones_order_and_words() {
    let r = box_ready();
    assert_eq!(r.views.iter().map(|v| (v.id, v.title)).collect::<Vec<_>>(), [("isometric", "Isometric"), ("front", "Front"), ("top", "Top"), ("right", "Right")]);
    let w = words();
    assert_eq!((w.views, w.show_size_box, w.show_wireframe, w.reset_view), ("Views", "Show the size box", "Show the wireframe", "Reset the view"));
}

#[test]
fn each_view_looks_from_the_phones_direction_at_the_distance_the_model_was_framed_from() {
    let r = box_ready();
    let home = &r.frame.camera;
    let dist = |c: &viewer::CameraView| (0..3).map(|i| (c.position[i] - c.target[i]).powi(2)).sum::<f32>().sqrt();
    for v in &r.views {
        assert_eq!(v.camera.target, home.target, "{}: same point looked at", v.id);
        assert!((dist(&v.camera) - dist(home)).abs() < 1e-3, "{}: same distance", v.id);
    }
    let dir = |id: &str| {
        let c = &r.views.iter().find(|v| v.id == id).unwrap().camera;
        let d = dist(c);
        [(c.position[0] - c.target[0]) / d, (c.position[1] - c.target[1]) / d, (c.position[2] - c.target[2]) / d]
    };
    let near = |a: [f32; 3], b: [f32; 3]| (0..3).all(|i| (a[i] - b[i]).abs() < 1e-4);
    let n = |v: [f32; 3]| {
        let l = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt();
        [v[0] / l, v[1] / l, v[2] / l]
    };
    assert!(near(dir("isometric"), n([0.75, 0.62, 1.0])));
    assert!(near(dir("front"), n([0.0, 0.10, 1.0])));
    assert!(near(dir("top"), n([0.0, 1.0, 0.012])));
    assert!(near(dir("right"), n([1.0, 0.10, 0.0])));
}

#[test]
fn the_top_view_is_not_pulled_back_down_by_the_orbit_limits() {
    let r = box_ready();
    let top = &r.views.iter().find(|v| v.id == "top").unwrap().camera;
    let polar = (1.0f32 / (1.0f32 + 0.012 * 0.012).sqrt()).acos(); // about 0.012 rad from straight up
    assert!(top.min_polar <= polar + 1e-6, "min_polar {} must allow a look from almost straight above ({polar})", top.min_polar);
    assert!(top.max_polar >= r.frame.camera.max_polar, "never narrower than the framed camera");
}

#[test]
fn the_size_box_is_the_phones_wire_box_round_the_model() {
    let b = box_ready().size_box;
    assert_eq!(b.hex, "#FF6BA1");
    assert_eq!(b.points.len(), 24, "twelve edges, two ends each");
    for p in &b.points {
        assert!(p[0].abs() == 25.0 && p[2].abs() == 10.0 && (p[1] == 0.0 || p[1] == 10.0), "{p:?}: a corner of 50 x 20 wide and 10 tall, on the plate and centred");
    }
    let uniq: std::collections::HashSet<String> = b.points.iter().map(|p| format!("{p:?}")).collect();
    assert_eq!(uniq.len(), 8, "eight corners");
    // each edge joins corners that differ along exactly one axis
    for e in b.points.chunks(2) {
        let diff = (0..3).filter(|i| e[0][*i] != e[1][*i]).count();
        assert_eq!(diff, 1, "{e:?}");
    }
}

#[test]
fn the_wireframe_colour_is_the_phones_edge_colour() {
    assert_eq!(box_ready().wire_hex, "#1A2B45");
}

#[test]
fn a_binary_stl_is_only_one_whose_length_matches_its_own_count() {
    let good = stl::cuboid([0.0; 3], [2.0, 3.0, 4.0]);
    assert!(stl::parse(&good).is_some());
    assert!(stl::parse(&good[..good.len() - 1]).is_none());
    assert!(stl::parse(&good[..40]).is_none());
    let mut empty = good.clone();
    empty.truncate(84);
    empty[80..84].copy_from_slice(&0u32.to_le_bytes());
    assert!(stl::parse(&empty).is_none(), "no triangles is not a model");
    let mut nan = good.clone();
    nan[96..100].copy_from_slice(&f32::NAN.to_le_bytes());
    assert!(stl::parse(&nan).is_none());
}

#[test]
fn the_camera_is_set_again_only_when_the_size_changes_a_lot() {
    assert!(needs_reframe(None, 50.0));
    assert!(!needs_reframe(Some(50.0), 55.0));
    assert!(!needs_reframe(Some(50.0), 41.0));
    assert!(needs_reframe(Some(50.0), 100.0));
    assert!(needs_reframe(Some(50.0), 30.0));
    assert!(needs_reframe(Some(0.0), 30.0));
}

#[test]
fn only_the_last_twenty_four_previews_are_remembered() {
    let mesh = stl::parse(&stl::cuboid([0.0; 3], [1.0, 1.0, 1.0])).unwrap();
    let mut s = Session::default();
    for i in 0..(MEMORY_LIMIT + 3) {
        s.remember(&format!("k{i}"), ready_from(&mesh));
    }
    assert!(s.remembered("k0").is_none() && s.remembered("k2").is_none());
    assert!(s.remembered("k3").is_some() && s.remembered(&format!("k{}", MEMORY_LIMIT + 2)).is_some());
    // asking again refreshes it
    s.remember("k3", ready_from(&mesh));
    s.remember("late", ready_from(&mesh));
    assert!(s.remembered("k3").is_some() && s.remembered("k4").is_none());
}

// ---------------------------------------------------------------- the pictures loop

fn loaded() -> Session {
    let mut s = Session::default();
    s.adopt(catalogue(), None, &[]);
    s
}

fn page(thumbs: &[&str], pending: u64, more: &[&str], failed: &[(&str, &str)]) -> Value {
    use base64::Engine as _;
    let stl = B64.encode(stl::cuboid([0.0; 3], [10.0, 10.0, 10.0]));
    json!({
        "version": wire()["catalogue"]["version"],
        "pending": pending,
        "failed": failed.iter().map(|(id, why)| json!({"id": id, "reason": why})).collect::<Vec<_>>(),
        "thumbs": thumbs.iter().map(|id| json!({"id": id, "stl": stl})).collect::<Vec<_>>(),
        "more": more,
    })
}

#[test]
fn pictures_are_asked_for_in_small_pages_of_the_shapes_with_none() {
    let mut s = loaded();
    assert_eq!(s.missing().len(), 89);
    assert_eq!(s.next_ids().len(), PICTURES_PER_ASK);
    assert_eq!(s.next_ids()[0], "box".to_string().max(s.next_ids()[0].clone()), "in the hub's order");
    let v = s.absorb(&page(&["box", "sphere"], 80, &[], &[]));
    assert_eq!(v.pictures.iter().map(|p| p.id.as_str()).collect::<Vec<_>>(), ["box", "sphere"]);
    assert_eq!(v.next, Next::Again { wait_ms: 0 }, "progress: ask again at once");
    assert_eq!(v.pending_text.as_deref(), Some("Drawing pictures of the shapes. 87 to go."));
    assert!(!s.next_ids().contains(&"box".to_string()), "a shape with a picture is not asked for again");
    // the window already holds some: a second opening does not ask for them
    let mut again = Session::default();
    again.adopt(catalogue(), Some(&wire()["catalogue"]["version"].as_str().unwrap().to_string()), &["box".to_string(), "nonsense".to_string()]);
    assert_eq!(again.missing().len(), 88);
    // pictures kept for ANOTHER version are not trusted
    let mut other = Session::default();
    other.adopt(catalogue(), Some("some-older-version"), &["box".to_string()]);
    assert_eq!(other.missing().len(), 89);
}

#[test]
fn an_answer_that_moves_nothing_is_waited_on_only_while_the_hub_is_still_drawing() {
    let mut s = loaded();
    let waiting = s.absorb(&page(&[], 89, &[], &[]));
    assert_eq!(waiting.next, Next::Again { wait_ms: STALL_WAIT_MS }, "the hub is still drawing: ask again shortly");
    let ready_but_not_sent = s.absorb(&page(&[], 80, &["box"], &[]));
    assert_eq!(ready_but_not_sent.next, Next::Again { wait_ms: 0 }, "ready pictures that did not fit: ask for them now");
    let never = s.absorb(&page(&[], 0, &[], &[]));
    assert_eq!(never.next, Next::Stop, "nothing left to wait for, so it never will");
}

#[test]
fn a_shape_the_hub_could_not_draw_is_named_with_its_reason_and_not_asked_for_again() {
    let mut s = loaded();
    let v = s.absorb(&page(&[], 5, &[], &[("sphere", "The engine could not build this.")]));
    assert_eq!(v.failed, vec![PictureFailure { id: "sphere".into(), reason: "The engine could not build this.".into() }]);
    assert!(!s.next_ids().contains(&"sphere".to_string()));
    assert_eq!(s.missing().len(), 88);
}

#[test]
fn a_picture_that_is_not_a_model_is_a_failure_not_a_blank() {
    let mut s = loaded();
    let mut p = page(&[], 0, &[], &[]);
    p["thumbs"] = json!([{"id": "box", "stl": "aGVsbG8="}]);
    let v = s.absorb(&p);
    assert!(v.pictures.is_empty());
    assert_eq!(v.failed[0].reason, PICTURE_UNDRAWABLE);
}

#[test]
fn a_library_that_changed_under_the_pictures_is_loaded_again() {
    let mut s = loaded();
    let mut p = page(&["box"], 0, &[], &[]);
    p["version"] = json!("a-newer-library");
    let v = s.absorb(&p);
    assert_eq!(v.next, Next::Reload);
    assert!(v.pictures.is_empty(), "pictures of a library that has changed are not used");
}

#[test]
fn a_new_library_forgets_the_old_ones_failures_and_previews_and_the_same_one_keeps_them() {
    let mesh = stl::parse(&stl::cuboid([0.0; 3], [1.0, 1.0, 1.0])).unwrap();
    let mut s = loaded();
    s.absorb(&page(&[], 5, &[], &[("sphere", "no")]));
    s.remember("k", ready_from(&mesh));
    s.adopt(catalogue(), None, &[]);
    assert!(s.remembered("k").is_some(), "the same version: what was learned stays");
    assert!(!s.next_ids().contains(&"sphere".to_string()));
    let mut raw = wire()["catalogue"].clone();
    raw["version"] = json!("next");
    s.adopt(parse_catalogue(&raw).unwrap(), None, &[]);
    assert!(s.remembered("k").is_none(), "a preview of the old shape is not a preview of the new one");
    assert!(s.next_ids().contains(&"sphere".to_string()), "and a shape that failed before gets another go");
}

#[test]
fn the_pictures_loop_gives_up_after_a_fixed_number_of_empty_answers() {
    let mut s = loaded();
    let mut last = Next::Stop;
    for _ in 0..MAX_STALLS {
        last = s.absorb(&page(&[], 50, &[], &[])).next;
    }
    assert_eq!(last, Next::Stop, "the phone's maxAttempts: it does not wait for ever");
}

// ---------------------------------------------------------------- the sketch pad

fn pad(id: &str) -> Param {
    let s = shape(id);
    s.params.iter().find(|p| p.kind == Kind::Points).unwrap().clone()
}

fn square() -> Vec<[f64; 2]> {
    vec![[-20.0, -20.0], [20.0, -20.0], [20.0, 20.0], [-20.0, 20.0]]
}

#[test]
fn a_new_point_near_a_line_goes_into_that_line_and_anywhere_else_goes_on_the_end() {
    let p = pad("draw_outline");
    let mut s = Sketch::new(&p, square());
    assert_eq!(s.add(0.0, -19.0, 3.0), Some(1), "between points 1 and 2");
    assert_eq!(s.points[1], [0.0, -19.0]);
    assert_eq!(s.points.len(), 5);
    assert_eq!(s.add(100.0, 100.0, 3.0), Some(5), "on the end");
    assert_eq!(s.points.last(), Some(&[100.0, 100.0]));
    // the limit
    let mut full = Sketch::new(&p, (0..p.max_points).map(|i| [i as f64, 0.0]).collect());
    assert_eq!(full.add(5.0, 5.0, 3.0), None);
    assert!(!full.can_add());
}

#[test]
fn a_point_is_kept_inside_the_hubs_limits_on_the_grid_and_a_profile_never_crosses_the_middle() {
    let mut s = Sketch::new(&pad("draw_outline"), square());
    s.snap = 5.0;
    assert_eq!(s.tidy(12.3, -7.4), [10.0, -5.0]);
    assert_eq!(s.tidy(9999.0, -9999.0), [300.0, -300.0]);
    s.snap = 0.0;
    assert_eq!(s.tidy(1.23456, 2.0), [1.23, 2.0]);
    let prof = Sketch::new(&pad("draw_spin"), vec![]);
    assert_eq!(prof.mode, Mode::Profile);
    assert_eq!(prof.tidy(-12.0, 4.0), [0.0, 4.0]);
}

#[test]
fn a_point_cannot_be_removed_below_the_minimum_and_one_under_the_pointer_is_found() {
    let p = pad("draw_outline"); // minimum 3
    let mut s = Sketch::new(&p, vec![[0.0, 0.0], [30.0, 0.0], [0.0, 30.0]]);
    assert!(!s.can_remove());
    assert!(!s.remove(0));
    s.add(30.0, 30.0, 0.0);
    assert!(s.remove(3));
    assert_eq!(s.hit(29.0, 1.0, 5.0), Some(1));
    assert_eq!(s.hit(15.0, 15.0, 5.0), None);
    // the nearest of two within reach
    assert_eq!(Sketch::new(&p, vec![[0.0, 0.0], [4.0, 0.0], [0.0, 30.0]]).hit(3.0, 0.0, 10.0), Some(1));
}

#[test]
fn the_pad_says_in_the_hubs_own_words_why_a_drawing_cannot_be_built_yet() {
    let p = pad("draw_outline");
    let words = |pts: Vec<[f64; 2]>| Sketch::new(&p, pts).problem().map(|x| x.message);
    assert_eq!(words(vec![]).as_deref(), Some("Tap to place the first point."));
    assert_eq!(words(vec![[0.0, 0.0]]).as_deref(), Some("Add 2 more points (it needs at least 3)."));
    assert_eq!(words(vec![[0.0, 0.0], [10.0, 0.0]]).as_deref(), Some("Add 1 more point (it needs at least 3)."));
    assert_eq!(words(vec![[0.0, 0.0], [0.1, 0.0], [10.0, 10.0]]).as_deref(), Some("Points 1 and 2 are in the same place. Move one of them."));
    let bow = Sketch::new(&p, vec![[-20.0, -20.0], [20.0, 20.0], [20.0, -20.0], [-20.0, 20.0]]).problem().unwrap();
    assert_eq!(bow.message, "The line from point 1 to 2 crosses the line from point 3 to 4. Move a point so the outline does not cross itself.");
    assert_eq!(bow.segments, vec![0, 2], "the two lines to draw in red");
    assert_eq!(words(vec![[0.0, 0.0], [10.0, 0.0], [20.0, 0.0]]).as_deref(), Some("Those points enclose almost no area."));
    assert_eq!(words(square()), None);
    let spin = pad("draw_spin");
    let flat = Sketch::new(&spin, vec![[0.0, 0.0], [0.5, 30.0], [0.0, 60.0]]).problem().unwrap().message;
    assert_eq!(flat, "The profile is flat against the middle line, so there is nothing to spin.");
}

#[test]
fn an_open_line_may_cross_back_on_its_ends_and_a_closed_one_may_not_touch_itself() {
    let stroke = pad("draw_stroke");
    let line = Sketch::new(&stroke, vec![[-40.0, 0.0], [0.0, 30.0], [40.0, 0.0]]);
    assert!(line.problem().is_none());
    assert!(!line.is_closed());
    assert_eq!(line.size(), Some((80.0, 30.0)));
    assert_eq!(Sketch::new(&stroke, vec![[0.0, 0.0]]).problem().unwrap().message, "Add 1 more point (it needs at least 2).");
}

#[test]
fn a_smooth_drawing_is_previewed_as_a_curve_through_its_points() {
    let p = pad("draw_smooth");
    let s = Sketch::new(&p, vec![[30.0, 0.0], [0.0, 30.0], [-30.0, 0.0], [0.0, -30.0]]);
    let curve = s.smooth_curve(14);
    assert_eq!(curve.len(), 4 * 14);
    assert_eq!(curve[0], [30.0, 0.0], "it starts on the first point");
    assert_eq!(curve[14], [0.0, 30.0], "and passes through the second");
    assert!(Sketch::new(&p, vec![[0.0, 0.0], [1.0, 1.0]]).smooth_curve(14).len() == 2, "under three points there is no curve");
}

#[test]
fn the_pad_commands_report_what_the_drawing_looks_like_after_each_one() {
    let p = pad("draw_outline");
    let v = sketch::run(&p, vec![[0.0, 0.0], [30.0, 0.0]], 5.0, &Action::Add { x: 31.0, y: 29.0, tolerance: 1.0 });
    assert_eq!(v.points, vec![[0.0, 0.0], [30.0, 0.0], [30.0, 30.0]], "snapped to 5 mm");
    assert_eq!(v.index, Some(2));
    assert!(v.can_finish && v.problem.is_none());
    assert_eq!(v.size_text.as_deref(), Some("30 \u{00D7} 30 mm   \u{00B7}   3 points"));
    assert_eq!(v.count_text, "3 of 64 points");

    let v = sketch::run(&p, v.points, 0.0, &Action::Remove { index: 2 });
    assert_eq!(v.points.len(), 3 - 0, "three is the minimum, so nothing was removed");
    let v = sketch::run(&p, v.points, 0.0, &Action::Move { index: 2, x: 0.0, y: 40.0 });
    assert_eq!(v.points[2], [0.0, 40.0]);
    let v = sketch::run(&p, v.points, 0.0, &Action::Hit { x: 1.0, y: 39.0, radius: 5.0 });
    assert_eq!(v.index, Some(2));
    assert_eq!(v.points.len(), 3, "looking changes nothing");
    let v = sketch::run(&p, v.points, 0.0, &Action::Clear);
    assert!(v.points.is_empty() && !v.can_finish);
    assert_eq!(v.problem.unwrap().message, "Tap to place the first point.");
    assert_eq!(v.size_text, None);
}

#[test]
fn a_number_typed_into_the_numbers_view_is_exact_and_a_typo_changes_nothing() {
    let p = pad("draw_outline");
    let pts = vec![[0.0, 0.0], [30.0, 0.0], [0.0, 30.0]];
    let v = sketch::run(&p, pts.clone(), 5.0, &Action::Coordinate { index: 1, axis: "across".into(), text: "33,3".into() });
    assert_eq!(v.points[1], [33.3, 0.0], "typed numbers are never snapped");
    let v = sketch::run(&p, pts.clone(), 5.0, &Action::Coordinate { index: 1, axis: "back".into(), text: "x".into() });
    assert_eq!(v.points, pts);
    assert_eq!(v.note.as_deref(), Some("That is not a number."));
    let v = sketch::run(&p, pts, 5.0, &Action::AddNext);
    assert_eq!(v.points.last(), Some(&[10.0, 30.0]), "ten millimetres along from the last point, exactly");
}

#[test]
fn the_default_names_are_also_the_phones_words_for_the_profile_pad() {
    let spin = pad("draw_spin");
    let v = sketch::run(&spin, vec![], 5.0, &Action::View);
    assert_eq!(v.profile_note, Some("middle: the shape spins round this line"));
    assert_eq!(sketch::run(&pad("draw_outline"), vec![], 5.0, &Action::View).profile_note, None);
}

// ---------------------------------------------------------------- the shapes used lately

fn scratch(name: &str) -> std::path::PathBuf {
    let d = crate::testtmp::dir().join(format!("pp-shapes-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    d
}

#[test]
fn the_last_six_shapes_are_remembered_newest_first_without_repeats() {
    let d = scratch("recent");
    assert!(recent_ids(Some(&d)).is_empty());
    for id in ["a", "b", "c", "d", "e", "f", "g", "c"] {
        add_recent(Some(&d), id);
    }
    assert_eq!(recent_ids(Some(&d)), ["c", "g", "f", "e", "d", "b"]);
    std::fs::write(d.join("recent_shapes.json"), "not json").unwrap();
    assert!(recent_ids(Some(&d)).is_empty(), "a file that cannot be read is no history, not an error");
    assert!(recent_ids(None).is_empty());
    add_recent(None, "x"); // not kept, no panic
}

#[test]
fn the_route_table_is_one_write_and_it_is_a_design() {
    let writes: Vec<_> = ROUTES.iter().filter(|r| r.2.starts_with("WRITE")).collect();
    assert_eq!(writes.len(), 1);
    assert_eq!((writes[0].0, writes[0].1), ("POST", "/v1/cad/designs"));
    assert!(ROUTES.iter().any(|r| r.1 == "/v1/cad/preview" && r.2.starts_with("read")), "a preview is a read");
    assert!(ROUTES.iter().all(|r| r.1.starts_with("/v1/cad/")), "no printer, queue or slicer route");
}
