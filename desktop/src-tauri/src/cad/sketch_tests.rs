// The constrained sketch editor and the variables, pinned against the hub's own answers (`cad_sketch_wire.json`, written by
// `desktop/scripts/make-cad-sketch-fixture.py` from `cad/sketch.py` and `cad/schema.py`). Every test names the mutant it kills.

use super::sketch_edit::{Action, Editor, Tool};
use super::*;
use serde_json::json;

const VOC: &str = include_str!("../../tests/fixtures/cad_vocabulary_wire.json");
const SK: &str = include_str!("../../tests/fixtures/cad_sketch_wire.json");

fn voc() -> Vocabulary {
    parse_vocabulary(VOC.as_bytes()).expect("the hub's vocabulary")
}

fn fx() -> Value {
    serde_json::from_str(SK).unwrap()
}

fn spec(op: &str) -> sketch_edit::Spec {
    voc().op(op).unwrap().field("sketch").unwrap().sketch.clone().expect("the hub publishes the sketch editor")
}

fn empty_sketch() -> Value {
    json!({"plane": "flat", "points": {}, "entities": [], "constraints": []})
}

fn editor_on(value: &Value) -> Editor {
    Editor::new("extrude", "sketch", "Outline", spec("extrude"), value, Default::default(), Default::default(), vec![])
}

fn act(ed: &mut Editor, a: Action) {
    ed.act(&a).unwrap_or_else(|e| panic!("{a:?}: {e}"));
}

fn tool(ed: &mut Editor, t: Tool) {
    act(ed, Action::Tool { tool: t });
}

fn click(ed: &mut Editor, x: f64, y: f64) {
    act(ed, Action::Place { x, y, radius: 1.0 });
}

fn pick(ed: &mut Editor, x: f64, y: f64, add: bool) {
    act(ed, Action::Select { x, y, radius: 1.0, add });
}

fn rule(ed: &mut Editor, kind: &str) {
    act(ed, Action::AddRule { rule: kind.into() });
}

/// The bracket, drawn the way a customer draws it: six clicks round the outline (the last on the first point closes it), a
/// hole, a pin, and seven measurements picked from the palette.
fn draw_bracket(ed: &mut Editor) {
    tool(ed, Tool::Line);
    for (x, y) in [(0.0, 0.0), (40.0, 0.0), (40.0, 10.0), (10.0, 10.0), (10.0, 30.0), (0.0, 30.0), (0.0, 0.0)] {
        click(ed, x, y);
    }
    tool(ed, Tool::Circle);
    click(ed, 30.0, 5.0);
    click(ed, 33.0, 5.0);
    tool(ed, Tool::Select);
    pick(ed, 0.0, 0.0, false);
    rule(ed, "fixed");
    for (x, y) in [(20.0, 0.0), (40.0, 5.0), (25.0, 10.0), (10.0, 20.0)] {
        pick(ed, x, y, false);
        rule(ed, "distance");
    }
    for kind in ["distance_x", "distance_y"] {
        pick(ed, 0.0, 0.0, false);
        pick(ed, 30.0, 5.0, true);
        rule(ed, kind);
    }
    pick(ed, 33.0, 5.0, false);
    rule(ed, "diameter");
}

// ------------------------------------------------------------------------------------------------- the vocabulary

/// MUTANT: drop `"sketch" => FieldKind::Sketch`, or stop reading the field's `sketch` object.
#[test]
fn a_sketch_field_is_read_with_everything_the_hub_publishes_for_its_editor() {
    let v = voc();
    let f = v.op("extrude").unwrap().field("sketch").unwrap();
    assert_eq!(f.kind, FieldKind::Sketch);
    let s = f.sketch.as_ref().unwrap();
    assert_eq!(s.drawn_on, "flat");
    assert!(!s.is_side());
    assert_eq!((s.limits.points, s.limits.entities, s.limits.constraints), (64, 64, 200));
    assert_eq!(s.rules.len(), 17, "every rule the hub lists");
    let d = s.rule("distance").unwrap();
    assert!(d.value && d.unit == "mm" && d.min == Some(0.0));
    assert_eq!(d.takes.len(), 2, "two points, or a line");
    assert!(!s.rule("parallel").unwrap().value);
    assert_eq!(s.operand_kinds["curve"], "an arc or a circle");
    let r = v.op("revolve").unwrap().field("sketch").unwrap().sketch.clone().unwrap();
    assert!(r.is_side() && r.axes.contains("outward"));
    assert!(v.variables.is_some(), "the hub offers variables");
}

/// A new extrude step starts from the hub's own default sketch, and its form shows it as a sketch row with the editor's button.
/// MUTANT: return Other for a sketch field, or invent a starter sketch.
#[test]
fn a_new_extrude_step_carries_the_hubs_default_sketch_and_shows_a_sketch_row() {
    let v = voc();
    let op = v.op("extrude").unwrap();
    let f = op.field("sketch").unwrap();
    let step = new_step(&empty_doc(1), op, None);
    assert_eq!(step["sketch"], *f.default.as_ref().unwrap());
    let mut s = Session::default();
    s.reset(voc());
    apply(&mut s, None, &Edit::AddStep { op_id: "extrude".into(), shape_id: None }).unwrap();
    let e = view(&s, None, Some("extrude")).editor.unwrap();
    let row = e.rows.iter().find_map(|r| if let CadRow::Sketch(x) = r { Some(x) } else { None }).expect("a sketch row");
    assert_eq!(row.summary, "4 lines \u{00B7} 7 rules");
    assert_eq!(row.drawing.len(), 4);
    assert!(!row.side && row.spec.rules.len() == 17);
    assert!(e.rows.iter().any(|r| matches!(r, CadRow::Shape(shapes::Row::Number { name, .. }) if name == "height")));
    assert_eq!(facts_of(&step, Some(op)).split(" \u{00B7} ").next(), Some("outline, seen from above 4 lines"));
}

// ------------------------------------------------------------------------------------------------- drawing

/// THE EDITOR MAKES WHAT THE HUB TAKES. Clicking out the bracket gives, id for id and number for number, the sketch the hub's
/// solver calls fully defined; its answer then reads as "Fully defined" with the hub's sentence.
/// MUTANT: skip the level/upright rule a new line gets, mis-name a new rule, or start a measurement at 0 instead of its reading.
#[test]
fn drawing_a_bracket_click_by_click_makes_exactly_the_sketch_the_hub_solves() {
    let f = fx();
    let mut ed = editor_on(&empty_sketch());
    draw_bracket(&mut ed);
    assert!(same(&ed.sketch.wire(), &f["bracket"]), "drew:\n{}\nwanted:\n{}", ed.sketch.wire(), f["bracket"]);
    let (body, generation) = ed.solve_body();
    assert!(same(&body["sketch"], &f["bracket"]));
    assert!(ed.apply_solve(generation, &f["bracket_answer"]));
    let v = ed.view();
    assert_eq!((v.badge.state, v.badge.label.as_str()), ("exact", "Fully defined"));
    assert_eq!(v.badge.words, f["bracket_answer"]["words"].as_str().unwrap());
    assert!(v.open_note.is_none(), "the outline is closed");
    assert_eq!(v.dimensions.len(), 7);
    let d1 = v.dimensions.iter().find(|d| d.rule == "d1").unwrap();
    assert_eq!((d1.text.as_str(), d1.from, d1.to), ("40 mm", [0.0, 0.0], [40.0, 0.0]));
    assert_eq!(v.dimensions.iter().find(|d| d.rule == "d7").unwrap().text, "\u{2300} 6 mm");
    assert!(v.glyphs.iter().any(|g| g.rule == "k1" && g.symbol == "H"));
    // labels sit outside the drawing, and a second label along the same edge moves a row further out
    assert!(d1.normal[1] < 0.0, "the bottom edge is measured below it: {:?}", d1.normal);
    let d5 = v.dimensions.iter().find(|d| d.rule == "d5").unwrap();
    assert_eq!((d1.level, d5.level), (0, 1));
}

/// Typing a measurement and solving moves the drawing to the hub's points; an answer for an older drawing is thrown away.
/// MUTANT: drop the generation check in `apply_solve`, or write the points back on an "over" answer.
#[test]
fn a_typed_measurement_is_solved_by_the_hub_and_a_stale_answer_never_undoes_a_newer_edit() {
    let f = fx();
    let mut ed = editor_on(&f["bracket"]);
    act(&mut ed, Action::SetValue { rule: "d1".into(), text: "50".into() });
    assert!(same(&ed.sketch.wire(), &f["wider"]));
    let (_, g) = ed.solve_body();
    assert_eq!(ed.view().badge.state, "unknown");
    // the customer drags before the answer comes back
    act(&mut ed, Action::DragBegin { x: 30.0, y: 5.0, radius: 1.0 });
    act(&mut ed, Action::DragTo { x: 31.0, y: 6.0 });
    act(&mut ed, Action::DragEnd);
    let moved = ed.sketch.pt("p7").unwrap();
    assert_eq!(moved, [31.0, 6.0], "dragging moves the point here, with no hub");
    assert!(!ed.apply_solve(g, &f["wider_answer"]), "an answer for the drawing before the drag");
    assert_eq!(ed.sketch.pt("p7").unwrap(), moved);
    assert_eq!(ed.sketch.pt("p2").unwrap(), [40.0, 0.0]);
    // asked again, the answer is taken
    act(&mut ed, Action::Undo);
    let (_, g) = ed.solve_body();
    assert!(ed.apply_solve(g, &f["wider_answer"]));
    let p2 = ed.sketch.pt("p2").unwrap();
    assert!((p2[0] - 50.0).abs() < 1e-6 && p2[1].abs() < 1e-6, "{p2:?}");
    assert_eq!(ed.view().badge.label, "Fully defined");

    // A rule that disagrees: the hub names it, the points stay as sent, and its label is drawn as the conflict.
    let mut ed = editor_on(&f["bracket"]);
    pick(&mut ed, 5.0, 30.0, false);
    rule(&mut ed, "distance");
    act(&mut ed, Action::SetValue { rule: "d8".into(), text: "12".into() });
    assert!(same(&ed.sketch.wire(), &f["over"]));
    let before = ed.sketch.clone();
    let (_, g) = ed.solve_body();
    assert!(ed.apply_solve(g, &f["over_answer"]));
    assert_eq!(ed.sketch, before, "nothing moves on a sketch whose rules disagree");
    let v = ed.view();
    assert_eq!((v.badge.state, v.badge.label.as_str()), ("over", "Rules disagree"));
    assert!(v.dimensions.iter().find(|d| d.rule == "d8").unwrap().conflict);
    assert!(!v.dimensions.iter().find(|d| d.rule == "d1").unwrap().conflict);
}

/// THE PALETTE IS THE HUB'S RULES, FILTERED BY WHAT IS SELECTED.
/// MUTANT: ignore operand kinds in `assign`, or show every rule whatever is selected.
#[test]
fn the_rules_palette_offers_only_the_rules_that_fit_the_selection() {
    let f = fx();
    let mut ed = editor_on(&f["bracket"]);
    let names = |ed: &Editor| ed.view().palette.iter().map(|p| p.rule.clone()).collect::<Vec<_>>();
    assert!(names(&ed).is_empty());
    assert_eq!(ed.view().palette_hint, Some(sketch_edit::PALETTE_HINT));
    pick(&mut ed, 20.0, 0.0, false); // l1
    assert_eq!(names(&ed), ["horizontal", "vertical", "distance", "distance_x", "distance_y"]);
    let d = ed.view().palette.into_iter().find(|p| p.rule == "distance").unwrap();
    assert_eq!((d.reading.as_deref(), d.title.as_str()), (Some("40 mm"), "Distance"));
    pick(&mut ed, 40.0, 5.0, true); // + l2
    assert_eq!(names(&ed), ["parallel", "perpendicular", "equal", "angle"]);
    pick(&mut ed, 33.0, 5.0, false); // c1
    assert_eq!(names(&ed), ["radius", "diameter"]);
    pick(&mut ed, 30.0, 5.0, true); // + its centre p7
    assert_eq!(names(&ed), ["point_on"]);
    pick(&mut ed, 40.0, 0.0, false); // p2
    pick(&mut ed, 20.0, 0.0, true); // + l1
    assert_eq!(names(&ed), ["point_on", "midpoint"]);
    pick(&mut ed, 0.0, 0.0, false); // p1
    pick(&mut ed, 30.0, 5.0, true); // + p7
    pick(&mut ed, 20.0, 0.0, true); // + l1
    assert_eq!(names(&ed), ["symmetric"]);
    // a rule that does not fit is refused, not applied to whatever is there
    pick(&mut ed, 33.0, 5.0, false);
    assert_eq!(ed.act(&Action::AddRule { rule: "parallel".into() }).unwrap_err(), sketch_edit::NOTHING_FITS);
}

/// Deleting a line takes the rules about it and the points only it used; nothing is left naming something gone.
/// MUTANT: leave rules that name a deleted line, or delete a point another line still uses.
#[test]
fn deleting_cleans_up_every_rule_and_point_it_leaves_behind() {
    let f = fx();
    let mut ed = editor_on(&f["bracket"]);
    ed.links.insert("d7".into(), "hole".into());
    pick(&mut ed, 33.0, 5.0, false);
    act(&mut ed, Action::Delete);
    assert!(ed.sketch.entity("c1").is_none() && ed.sketch.pt("p7").is_none());
    assert!(ed.sketch.rule("d5").is_none() && ed.sketch.rule("d6").is_none() && ed.sketch.rule("d7").is_none());
    assert!(!ed.links.contains_key("d7"), "a deleted measurement's link goes with it");
    pick(&mut ed, 20.0, 0.0, false); // l1: its points are shared with l2 and l6, so they stay
    act(&mut ed, Action::Delete);
    assert!(ed.sketch.pt("p1").is_some() && ed.sketch.pt("p2").is_some());
    assert!(ed.sketch.rule("k1").is_none() && ed.sketch.rule("d1").is_none());
    let names: std::collections::BTreeSet<String> = ed.sketch.points.iter().map(|p| p.0.clone()).chain(ed.sketch.entities.iter().map(|e| e.id.clone())).collect();
    assert!(ed.sketch.rules.iter().all(|r| r.names().all(|n| names.contains(n))));
    assert!(ed.view().open_note.unwrap().contains("open at p1, p2"));
    act(&mut ed, Action::Undo);
    act(&mut ed, Action::Undo);
    assert!(same(&ed.sketch.wire(), &f["bracket"]), "undo puts it all back");
    assert_eq!(ed.links.get("d7").map(String::as_str), Some("hole"));
}

/// A pinned point does not move; a side sketch never goes left of its middle line; the hub's limits are kept.
/// MUTANT: drop the pin check in DragBegin, or the `x.max(0)` for a side sketch.
#[test]
fn pins_the_middle_line_and_the_limits_are_kept_while_drawing() {
    let f = fx();
    let mut ed = editor_on(&f["bracket"]);
    act(&mut ed, Action::DragBegin { x: 0.0, y: 0.0, radius: 1.0 });
    act(&mut ed, Action::DragTo { x: 5.0, y: 5.0 });
    assert_eq!(ed.sketch.pt("p1"), Some([0.0, 0.0]));
    assert_eq!(ed.view().note.as_deref(), Some(sketch_edit::PINNED));
    let mut side = Editor::new("spin", "sketch", "Half", spec("revolve"), &empty_sketch(), Default::default(), Default::default(), vec![]);
    assert!(side.view().side);
    tool(&mut side, Tool::Line);
    click(&mut side, -12.0, 4.0);
    assert_eq!(side.sketch.pt("p1"), Some([0.0, 4.0]), "left of the middle line is the middle line");
    tool(&mut side, Tool::Select);
    assert!(side.sketch.points.is_empty(), "a line run abandoned at its first point leaves nothing behind");
}

/// A measurement that follows a variable shows it, takes its number at once when the variable is a plain number, and stops
/// following it when a number is typed over it.
/// MUTANT: forget the link on a typed number, or leave the measurement at its old number when linked to a known variable.
#[test]
fn a_measurement_can_follow_a_variable_and_typing_a_number_unlinks_it() {
    let f = fx();
    let known = [("width".to_string(), 55.0)].into_iter().collect();
    let mut ed = Editor::new("extrude", "sketch", "Outline", spec("extrude"), &f["bracket"], Default::default(), known, vec!["width".into()]);
    act(&mut ed, Action::SetValue { rule: "d1".into(), text: "width".into() });
    assert_eq!(ed.sketch.rule("d1").unwrap().value, Some(55.0));
    let v = ed.view();
    let d1 = v.dimensions.iter().find(|d| d.rule == "d1").unwrap();
    assert_eq!(d1.linked.as_deref(), Some("width"));
    assert_eq!(v.variables, ["width"]);
    assert_eq!(ed.link_keys().get("extrude.sketch.d1").map(String::as_str), Some("width"));
    act(&mut ed, Action::SetValue { rule: "d1".into(), text: "width / 2".into() });
    assert_eq!(ed.view().note.as_deref(), Some(sketch_edit::WORKED_OUT_LATER), "a formula the app cannot know is said to be the hub's");
    act(&mut ed, Action::SetValue { rule: "d1".into(), text: "42".into() });
    assert!(ed.links.is_empty());
    assert_eq!(ed.view().note.as_deref(), Some("d1 no longer follows \u{2018}width / 2\u{2019}."));
    act(&mut ed, Action::SetValue { rule: "d1".into(), text: "-3".into() });
    assert_eq!(ed.sketch.rule("d1").unwrap().value, Some(0.0), "kept inside the hub's range, and said");
    assert!(ed.view().note.unwrap().starts_with("Limited to 0"));
}

// ------------------------------------------------------------------------------------------------- the design and Save

fn session_with_extrude() -> Session {
    let mut s = Session::default();
    s.reset(voc());
    apply(&mut s, None, &Edit::AddStep { op_id: "extrude".into(), shape_id: None }).unwrap();
    apply(&mut s, None, &Edit::Param { step: "extrude".into(), edit: shapes::Edit::Number { name: "height".into(), value: 5.0 } }).unwrap();
    apply(&mut s, None, &Edit::Name { text: "PP test bracket".into() }).unwrap();
    ops_mut(&mut s.draft)[0]["sketch"] = empty_sketch();
    s
}

/// THE WHOLE ROUND TRIP. A variable, a drawn bracket whose first measurement follows it, Done, and the part the window would save
/// is the part the hub's own parser accepted with that link (the measurement already at the variable's number).
/// MUTANT: drop the links from `SketchDone`, or leave `variables`/`links` out of the replace body.
#[test]
fn a_sketch_drawn_and_linked_to_a_variable_is_saved_as_the_part_the_hub_parsed() {
    let f = fx();
    let mut s = session_with_extrude();
    apply(&mut s, None, &Edit::AddVariable { name: "width".into(), text: "50".into() }).unwrap();
    open_sketch(&mut s, "extrude", "sketch").unwrap();
    {
        let ed = s.sketch.as_mut().unwrap();
        draw_bracket(ed);
        ed.act(&Action::Link { rule: "d1".into(), formula: Some("width".into()) }).unwrap();
    }
    apply(&mut s, None, &Edit::SketchDone { step: "extrude".into(), field: "sketch".into() }).unwrap();
    assert!(s.sketch.is_none());
    let doc = document(&s);
    let want = &f["linked_part"];
    assert!(same(&doc["variables"], &want["variables"]), "{}", doc["variables"]);
    assert!(same(&doc["links"], &want["links"]));
    assert!(same(&ops_of(&doc)[0]["sketch"], &f["wider"]), "the measurement already reads the variable's 50");
    let parsed_d1 = f["linked_parsed"]["ops"][0]["sketch"]["constraints"].as_array().unwrap().iter().find(|c| c["id"] == "d1").unwrap()["value"].clone();
    assert_eq!(parsed_d1.as_f64(), Some(50.0), "the hub writes the same number in");
    // the replace body carries them whole
    s.design = Some("d1".into());
    s.head = Some("r1".into());
    s.base = Some(json!({"schema": 1, "name": "PP test bracket", "ops": []}));
    let body = revise_body(&s).unwrap();
    assert!(same(&body["change"]["variables"], &want["variables"]) && same(&body["change"]["links"], &want["links"]));
    // the step's form shows the link chip on nothing else, and the card shows the variable
    let v = view(&s, None, Some("extrude"));
    let card = v.variables.unwrap();
    assert_eq!(card.rows[0].name, "width");
    assert_eq!(card.rows[0].value_text, "= 50");
    assert_eq!(card.rows[0].uses_text.as_deref(), Some("Used in 1 place"));
}

/// THE VARIABLES CARD. Values the hub worked out come from the saved version's JSON; a plain-number change drives every number
/// that follows it at once; a variable in use cannot be removed; removing the last one is saved as empty lists.
/// MUTANT: drop `follow`, allow removing a used variable, or omit empty lists when the base had variables.
#[test]
fn variables_drive_their_numbers_and_are_saved_whole() {
    let f = fx();
    let mut s = Session::default();
    s.reset(voc());
    s.design = Some("d1".into());
    s.head = Some("r1".into());
    s.base = Some(f["linked_parsed"].clone());
    s.draft = f["linked_parsed"].clone();
    s.evaluated = f["linked_variables"].as_array().unwrap().clone();
    assert!(!s.dirty());
    let card = view(&s, None, None).variables.unwrap();
    assert_eq!((card.rows[0].text.as_str(), card.rows[0].value_text.as_str()), ("50", "= 50"));
    apply(&mut s, None, &Edit::Variable { name: "width".into(), text: "60".into() }).unwrap();
    let d1 = |s: &Session| ops_of(&s.draft)[0]["sketch"]["constraints"].as_array().unwrap().iter().find(|c| c["id"] == "d1").unwrap()["value"].as_f64();
    assert_eq!(d1(&s), Some(60.0), "the measurement follows at once");
    assert!(s.dirty());
    apply(&mut s, None, &Edit::Variable { name: "width".into(), text: "wall * 2".into() }).unwrap();
    assert_eq!(view(&s, None, None).variables.unwrap().rows[0].value_text, variables::NOT_WORKED_OUT);
    assert!(apply(&mut s, None, &Edit::AddVariable { name: "Wall".into(), text: "2".into() }).unwrap_err().starts_with("A name starts with a small letter"));
    assert!(apply(&mut s, None, &Edit::AddVariable { name: "sqrt".into(), text: "2".into() }).unwrap_err().contains("already the name"));
    apply(&mut s, None, &Edit::AddVariable { name: "wall".into(), text: "2".into() }).unwrap();
    let e = apply(&mut s, None, &Edit::RemoveVariable { name: "wall".into() }).unwrap_err();
    assert!(e.contains("used by 1"), "{e}");
    apply(&mut s, None, &Edit::Variable { name: "width".into(), text: "40".into() }).unwrap();
    apply(&mut s, None, &Edit::RemoveVariable { name: "wall".into() }).unwrap();
    assert!(apply(&mut s, None, &Edit::RemoveVariable { name: "width".into() }).is_err(), "still followed by d1");
    apply(&mut s, None, &Edit::Link { key: "extrude.sketch.d1".into(), formula: None }).unwrap();
    apply(&mut s, None, &Edit::RemoveVariable { name: "width".into() }).unwrap();
    assert!(s.draft.get("variables").is_none() && s.draft.get("links").is_none());
    let body = revise_body(&s).unwrap();
    assert_eq!(body["change"]["variables"], json!([]), "removing the last one is saved");
    assert_eq!(body["change"]["links"], json!({}));
}

/// A number in a step's form that follows a variable shows its chip; typing over it stops it following, and says so.
/// MUTANT: drop `unlink` from the Param edit.
#[test]
fn a_linked_number_shows_its_chip_and_typing_over_it_unlinks_it() {
    let mut s = session_with_extrude();
    apply(&mut s, None, &Edit::AddVariable { name: "tall".into(), text: "12".into() }).unwrap();
    apply(&mut s, None, &Edit::Link { key: "extrude.height".into(), formula: Some("tall".into()) }).unwrap();
    assert_eq!(ops_of(&s.draft)[0]["height"], json!(12), "a known variable's number is written in at once");
    let e = view(&s, None, Some("extrude")).editor.unwrap();
    let chip = e.links.iter().find(|c| c.row == "height").unwrap();
    assert_eq!((chip.key.as_str(), chip.formula.as_deref(), chip.scope), ("extrude.height", Some("tall"), "field"));
    assert!(e.links.iter().any(|c| c.row == "at#2" && c.key == "extrude.at.2" && c.formula.is_none()));
    apply(&mut s, None, &Edit::Param { step: "extrude".into(), edit: shapes::Edit::Typed { name: "height".into(), text: "9".into() } }).unwrap();
    assert!(variables::links(&s.draft).is_empty());
    assert_eq!(s.param_note.as_ref().unwrap().text, "This number no longer follows \u{2018}tall\u{2019}.");
    // a hub without variables shows no card and no chips
    let mut v = voc();
    v.variables = None;
    s.vocabulary = Some(v);
    let w = view(&s, None, Some("extrude"));
    assert!(w.variables.is_none() && w.editor.unwrap().links.is_empty());
}

#[test]
fn the_formula_word_check_matches_whole_names_only() {
    assert!(variables::mentions("width/2", "width"));
    assert!(variables::mentions("2*wall + 1", "wall"));
    assert!(!variables::mentions("wall_thick*2", "wall"));
    assert!(!variables::mentions("drawall", "wall"));
}

// ------------------------------------------------------------------------------------------------- loft and sweep: `draws`

fn field_spec(key: &str) -> sketch_edit::Spec {
    sketch_edit::Spec::parse(&fx()["fields"][key]["sketch"]).unwrap_or_else(|| panic!("{key} publishes an editor"))
}

/// Each sketch field says what it needs drawn, from the hub's own vocabulary: a loft's two ends and a sweep's profile are
/// ONE closed outline, a sweep's path is ONE open line drawn from the side but not spun.
/// MUTANT: stop reading `draws`, or treat every side sketch as one that spins.
#[test]
fn loft_and_sweep_fields_say_what_they_need_drawn() {
    for (key, drawn_on, draws) in [("loft.bottom", "flat", "outline"), ("loft.top", "flat", "outline"), ("sweep.profile", "across", "outline"), ("sweep.path", "side", "path"), ("revolve.sketch", "side", "outlines"), ("extrude.sketch", "flat", "outlines")] {
        let s = field_spec(key);
        assert_eq!((s.drawn_on.as_str(), s.draws.as_str()), (drawn_on, draws), "{key}");
        assert!(s.shape_note.is_some(), "{key} carries the hub's sentence");
    }
    assert!(field_spec("sweep.path").is_path() && !field_spec("sweep.path").is_side(), "a path is drawn from the side but never spun");
    assert!(field_spec("revolve.sketch").is_side());
    assert!(field_spec("loft.bottom").shape_note.unwrap().contains("exactly one closed outline"));
    assert!(field_spec("sweep.profile").axes.contains("looking along the path"));
}

/// THE EDITOR'S WARNING AGREES WITH THE HUB'S CHECK. For every small sketch the hub's `sketch.for_step` was asked about, the
/// editor warns exactly when the hub refuses, in the hub's own sentence; and a path's two free ends are not marked as faults.
/// MUTANT: drop the `is_path` branch (a sweep path then reads "The outline is open"), or the exactly-one count for `outline`.
#[test]
fn the_shape_warning_is_the_hubs_verdict_for_paths_and_single_outlines() {
    let f = fx();
    for (name, v) in f["verdicts"].as_object().unwrap() {
        let key = if v["draws"] == "path" { "sweep.path" } else { "loft.bottom" };
        let ed = Editor::new("s", "f", "x", field_spec(key), &f["shapes"][name], Default::default(), Default::default(), vec![]);
        let view = ed.view();
        match v["verdict"].as_str().unwrap() {
            "ok" => assert_eq!(view.open_note, None, "{name}: the hub takes it, so the editor must not warn"),
            why => assert_eq!(view.open_note.as_deref(), Some(why), "{name}"),
        }
        if name == "path_left" {
            assert!(view.points.iter().all(|p| !p.open_end), "a path's ends are its start and finish");
            assert_eq!(view.shape_note, field_spec("sweep.path").shape_note);
            assert!(view.tools.iter().all(|t| t.tool != Tool::Circle), "a path has no circles");
        }
    }
    // the same open L in an extrude outline IS a fault
    let ed = Editor::new("s", "f", "x", spec("extrude"), &f["shapes"]["path_left"], Default::default(), Default::default(), vec![]);
    assert!(ed.view().open_note.unwrap().starts_with("The outline is open at p1, p3"));
}

/// A sweep's path may go left of (0, 0); only a revolve's half section is kept right of its middle line.
/// MUTANT: clamp every side sketch (`is_side` back to `drawn_on == "side"`).
#[test]
fn a_sweep_path_can_go_left_and_a_revolve_section_cannot() {
    for (key, want) in [("sweep.path", -15.0), ("revolve.sketch", 0.0)] {
        let mut ed = Editor::new("s", "f", "x", field_spec(key), &empty_sketch(), Default::default(), Default::default(), vec![]);
        tool(&mut ed, Tool::Line);
        click(&mut ed, -15.0, 20.0);
        assert_eq!(ed.sketch.pt("p1"), Some([want, 20.0]), "{key}");
        assert_eq!(ed.view().side, key == "revolve.sketch", "only the revolve draws its spin line");
    }
}
