use super::*;
use serde_json::json;

const VOC: &str = include_str!("../../tests/fixtures/cad_vocabulary_wire.json");
const WIRE: &str = include_str!("../../tests/fixtures/cad_wire.json");
const SHAPES: &str = include_str!("../../tests/fixtures/shapes_wire.json");

fn voc() -> Vocabulary {
    parse_vocabulary(VOC.as_bytes()).expect("the hub's vocabulary")
}

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn catalogue() -> shapes::Catalogue {
    let w: Value = serde_json::from_str(SHAPES).unwrap();
    shapes::parse_catalogue(&w["catalogue"]).unwrap()
}

/// A design that has been saved: the three-step "Pen tray", open and unchanged.
fn open() -> Session {
    let w = wire();
    let mut s = Session::default();
    s.reset(voc());
    s.design = Some(w["design_id"].as_str().unwrap().to_string());
    s.head = Some("01R3".into());
    s.base = Some(w["part_r3"].clone());
    s.draft = w["part_r3"].clone();
    s.versions = versions_of(&w["design"]);
    s.saved = Some(saved_card(&w["revision_head"]));
    s.formats = formats_of(&w["revision_head"]);
    s
}

/// A blank design.
fn blank() -> Session {
    let mut s = Session::default();
    s.reset(voc());
    s
}

fn go(s: &mut Session, e: Edit) -> Done {
    let c = catalogue();
    apply(s, Some(&c), &e).expect("the edit")
}

fn param(step: &str, edit: shapes::Edit) -> Edit {
    Edit::Param { step: step.to_string(), edit }
}

fn ids(s: &Session) -> Vec<String> {
    ops_of(&s.draft).iter().map(|x| step_id(x).to_string()).collect()
}

fn value_of(s: &Session, step_: &str, field: &str) -> Value {
    step(&s.draft, step_).unwrap()[field].clone()
}

// ------------------------------------------------------------------------------------- the vocabulary

#[test]
fn the_vocabulary_keeps_the_hubs_order_and_finds_the_shape_operation_by_its_fields() {
    let v = voc();
    let order: Vec<&str> = v.ops.iter().map(|o| o.id.as_str()).collect();
    assert_eq!(&order[..4], ["box", "cylinder", "prism", "tray"], "the order the hub lists them, not alphabetical");
    assert_eq!(order.len(), 22); // #307 added `mesh`; then `hole`, `extrude` + `revolve` (a step drawn as a sketch), `logo`,
                                 // and `loft` + `sweep` (two sketches each)
    assert_eq!(v.max_steps, 60);
    assert_eq!(v.axes.as_deref(), Some("X is left to right, Y is front to back, Z is up"));
    // found by having a `params` field: nothing here names it
    assert_eq!(v.shape_op().map(|o| o.id.as_str()), Some("shape"));
    assert_eq!(v.op("box").unwrap().field("size").unwrap().arity(), 3);
}

#[test]
fn the_copy_of_the_vocabulary_is_the_phones_copy_which_is_pinned_to_the_hub() {
    let phone = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../PrinterPilotTests/Fixtures/cad-vocabulary.json");
    // In the whole repository this is the hub's current vocabulary (hub/tests/test_cad_vocabulary_fixture.py). A checkout of
    // desktop/ alone has no phone to compare against.
    if let Ok(text) = std::fs::read_to_string(phone) {
        assert_eq!(serde_json::from_str::<Value>(&text).unwrap(), serde_json::from_str::<Value>(VOC).unwrap(), "copy the phone's fixture over this one");
    }
}

#[test]
fn something_that_is_not_a_vocabulary_is_said_in_words() {
    for bad in ["", "[]", "{}", r#"{"steps": {}}"#, "not json"] {
        let e = parse_vocabulary(bad.as_bytes()).unwrap_err();
        assert!(e.starts_with(CANT_OPEN_TITLE), "{bad:?} -> {e}");
    }
}

#[test]
fn a_number_is_moved_into_the_hubs_range_and_a_count_is_whole() {
    let v = voc();
    let size = v.op("box").unwrap().field("size").unwrap();
    assert_eq!(size.clamp(5000.0), 600.0);
    assert_eq!(size.clamp(0.0), 0.4);
    assert_eq!(size.clamp(f64::NAN), 0.4, "a number that is not one falls back to something in range");
    let sides = v.op("pot").unwrap().field("sides").unwrap();
    assert_eq!(sides.clamp(5.6), 6.0);
    assert_eq!(sides.clamp(99.0), 12.0);
}

// ------------------------------------------------------------------------------------- new steps and their ids

#[test]
fn a_new_steps_id_is_the_operations_name_then_a_number_in_the_shape_the_hub_accepts() {
    let mut s = blank();
    let idre = |id: &str| id.len() <= 32 && id.chars().next().unwrap().is_ascii_lowercase() && id.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
    for _ in 0..3 {
        go(&mut s, Edit::AddStep { op_id: "box".into(), shape_id: None });
    }
    assert_eq!(ids(&s), ["box", "box_2", "box_3"]);
    assert!(ids(&s).iter().all(|i| idre(i)));
    assert_eq!(fresh_id(&s.draft, "9 lives!"), "step9_lives_");
    assert_eq!(fresh_id(&s.draft, ""), "step");
    assert_eq!(fresh_id(&s.draft, "A".repeat(40).as_str()), "a".repeat(24));
    assert!(idre(&fresh_id(&s.draft, "Émboss")));
}

#[test]
fn a_new_step_has_the_hubs_defaults_and_a_starting_value_for_what_it_requires() {
    let v = voc();
    let doc = empty_doc(1);
    let b = new_step(&doc, v.op("box").unwrap(), None);
    assert_eq!(b["size"], json!([20, 20, 20]), "required, no default: a first size to look at");
    assert_eq!(b["mode"], "add");
    assert_eq!(b["corner_radius"], json!(0.0));
    let p = new_step(&doc, v.op("prism").unwrap(), None);
    assert_eq!(p["profile"], json!({"kind": "polygon", "points": [[-15, -15], [15, -15], [15, 15], [-15, 15]]}), "a square to look at and reshape");
    let t = new_step(&doc, v.op("emboss_text").unwrap(), None);
    assert_eq!(t["text"], "");
    assert_eq!(t["face"], "front", "a choice with no default starts at the first one");
    assert!(t.get("offset").is_some());
    let img = new_step(&doc, v.op("emboss_image").unwrap(), None);
    assert!(img.get("asset").is_none(), "a picture cannot be invented");
    // a number is moved into range: the tray's wall is at least 0.4 and 20 is fine, its outer size at least 4
    assert_eq!(new_step(&doc, v.op("tray").unwrap(), None)["wall"], json!(20));
}

#[test]
fn the_first_shape_proposes_the_name_but_never_overwrites_one() {
    let mut s = blank();
    let done = go(&mut s, Edit::AddStep { op_id: "shape".into(), shape_id: Some("box".into()) });
    assert_eq!(name_of(&s.draft), "Box");
    assert_eq!(done.selected, Some(Some("shape".into())), "the new step opens");
    let step_ = step(&s.draft, "shape").unwrap();
    assert_eq!((step_["op"].as_str(), step_["kind"].as_str()), (Some("shape"), Some("box")));
    assert_eq!(step_["params"]["width"], json!(40), "the shape's own defaults");

    let mut named = blank();
    go(&mut named, Edit::Name { text: "My thing".into() });
    go(&mut named, Edit::AddStep { op_id: "shape".into(), shape_id: Some("box".into()) });
    assert_eq!(name_of(&named.draft), "My thing");
}

#[test]
fn a_ready_made_shape_needs_a_shape_and_a_shape_the_library_has() {
    let c = catalogue();
    let mut s = blank();
    let e = apply(&mut s, Some(&c), &Edit::AddStep { op_id: "shape".into(), shape_id: None }).unwrap_err();
    assert_eq!(e, PICK_A_SHAPE);
    let e = apply(&mut s, Some(&c), &Edit::AddStep { op_id: "shape".into(), shape_id: Some("no-such-shape".into()) }).unwrap_err();
    assert_eq!(e, shapes::NO_SUCH_SHAPE);
    let e = apply(&mut s, Some(&c), &Edit::AddStep { op_id: "nonsense".into(), shape_id: None }).unwrap_err();
    assert_eq!(e, NO_SUCH_KIND);
    assert!(ops_of(&s.draft).is_empty(), "a refused add changes nothing");
}

#[test]
fn the_hubs_step_limit_is_kept_and_said() {
    let mut s = blank();
    s.vocabulary.as_mut().unwrap().max_steps = 2;
    go(&mut s, Edit::AddStep { op_id: "box".into(), shape_id: None });
    go(&mut s, Edit::AddStep { op_id: "box".into(), shape_id: None });
    assert!(s.at_step_limit());
    let e = apply(&mut s, None, &Edit::AddStep { op_id: "box".into(), shape_id: None }).unwrap_err();
    assert_eq!(e, "A design can have at most 2 steps.");
    assert!(apply(&mut s, None, &Edit::Duplicate { step: "box".into() }).is_err());
    assert!(!view(&s, None, None).can_add);
}

// ------------------------------------------------------------------------------------- the list

#[test]
fn duplicate_puts_the_copy_straight_after_with_a_fresh_id_and_delete_and_move_do_what_they_say() {
    let mut s = open();
    go(&mut s, Edit::Duplicate { step: "base".into() });
    assert_eq!(ids(&s), ["base", "box", "hole", "shape"]);
    assert_eq!(value_of(&s, "box", "size"), value_of(&s, "base", "size"), "a copy of the numbers");
    go(&mut s, Edit::MoveDown { step: "base".into() });
    assert_eq!(ids(&s), ["box", "base", "hole", "shape"]);
    go(&mut s, Edit::MoveUp { step: "hole".into() });
    assert_eq!(ids(&s), ["box", "hole", "base", "shape"]);
    // the ends do nothing, and say nothing
    go(&mut s, Edit::MoveUp { step: "box".into() });
    go(&mut s, Edit::MoveDown { step: "shape".into() });
    assert_eq!(ids(&s), ["box", "hole", "base", "shape"]);
    go(&mut s, Edit::Delete { step: "hole".into() });
    assert_eq!(ids(&s), ["box", "base", "shape"]);
    assert_eq!(apply(&mut s, None, &Edit::Delete { step: "gone".into() }).unwrap_err(), NO_SUCH_STEP);
    let rows = view(&s, Some(&catalogue()), None).steps;
    assert_eq!((rows[0].can_up, rows[0].can_down, rows[2].can_down), (false, true, false));
    assert_eq!(rows.iter().map(|r| r.number).collect::<Vec<_>>(), [1, 2, 3]);
}

#[test]
fn a_step_is_named_by_the_hubs_words_or_by_its_shape_and_shows_only_what_was_chosen() {
    let s = open();
    let c = catalogue();
    let v = view(&s, Some(&c), None);
    let t: Vec<_> = v.steps.iter().map(|r| (r.title.as_str(), r.facts.as_str(), r.cuts)).collect();
    assert_eq!(t[0], ("A box", "size 60 \u{00D7} 40 \u{00D7} 10 mm \u{00B7} corner rounding 2 mm", false), "position and turn are at their defaults, so left out");
    assert_eq!(t[1].0, "A cylinder");
    assert!(t[1].2, "a cut is badged");
    assert!(t[1].1.contains("width 8 mm") && t[1].1.contains("position 0 \u{00D7} 0 \u{00D7} -1 mm"), "{}", t[1].1);
    assert_eq!(t[2].0, "Box", "a ready-made shape is named by the library");
    assert_eq!(view(&s, None, None).steps[2].title, "A ready-made shape", "with no library, the hub's own phrase");
}

// ------------------------------------------------------------------------------------- the form

#[test]
fn a_steps_form_is_drawn_from_the_vocabulary_with_add_or_cut_first() {
    let s = open();
    let c = catalogue();
    let e = view(&s, Some(&c), Some("hole")).editor.expect("open");
    assert_eq!((e.title.as_str(), e.what.as_str(), e.cuts), ("A cylinder", "A cylinder", true));
    let names: Vec<String> = e
        .rows
        .iter()
        .map(|r| match r {
            CadRow::Shape(shapes::Row::Number { name, .. }) | CadRow::Shape(shapes::Row::Choice { name, .. }) => name.clone(),
            CadRow::Heading(h) => format!("# {}", h.label),
            _ => "?".into(),
        })
        .collect();
    assert_eq!(names, ["mode", "diameter", "height", "# Position", "at#0", "at#1", "at#2"]);
    match &e.rows[0] {
        CadRow::Shape(shapes::Row::Choice { label, value, segmented, .. }) => assert_eq!((label.as_str(), value.as_str(), *segmented), ("Add or cut", "cut", true)),
        other => panic!("{other:?}"),
    }
    match &e.rows[5] {
        CadRow::Shape(shapes::Row::Number { label, value, min, max, step, .. }) => {
            assert_eq!((label.as_str(), *value, *min, *max, *step), ("Position, Y", 0.0, -1000.0, 1000.0, 0.1));
        }
        other => panic!("{other:?}"),
    }
    assert!(e.axes.is_some(), "the hub's axes sentence is shown under a step with positions");
}

#[test]
fn a_ready_made_shape_step_shows_the_shapes_own_settings_and_edits_them_in_range() {
    let mut s = open();
    let e = view(&s, Some(&catalogue()), Some("shape")).editor.unwrap();
    assert_eq!(e.shape.as_ref().unwrap().name, "Box");
    assert!(e.shape.as_ref().unwrap().can_change);
    assert!(e.shape_groups.iter().any(|g| g.title == "Size"));
    assert_eq!(e.shape_id.as_deref(), Some("box"));
    go(&mut s, Edit::ShapeParam { step: "shape".into(), edit: shapes::Edit::Typed { name: "width".into(), text: "5000".into() } });
    assert_eq!(value_of(&s, "shape", "params")["width"], json!(300), "moved into the shape's range");
    assert_eq!(s.param_note.as_ref().unwrap().text, "Limited to 300 mm: the range is 2 to 300 mm.");
    go(&mut s, Edit::ChangeShape { step: "shape".into(), shape_id: "cylinder".into() });
    assert_eq!(value_of(&s, "shape", "kind"), "cylinder");
    assert_eq!(value_of(&s, "shape", "params")["height"], shapes::defaults(catalogue().shape("cylinder").unwrap())["height"], "its settings start again from that shape's defaults");
}

#[test]
fn without_the_shape_library_a_shape_step_says_so_and_is_kept_as_it_is() {
    let s = open();
    let e = view(&s, None, Some("shape")).editor.unwrap();
    assert_eq!(e.shape.as_ref().unwrap().note, Some(NO_SHAPE_LIBRARY));
    assert!(!e.shape.as_ref().unwrap().can_change && e.shape_groups.is_empty());
    let mut s = open();
    assert_eq!(apply(&mut s, None, &Edit::ShapeParam { step: "shape".into(), edit: shapes::Edit::ResetAll }).unwrap_err(), NO_SHAPE_LIBRARY);
}

#[test]
fn a_sketch_field_is_kept_as_the_hubs_default_and_the_other_fields_still_edit() {
    // The hub's `extrude` and `revolve` steps carry a constrained sketch (kind "sketch"), edited in the sketch editor
    // (`sketch_edit.rs`, pinned in `sketch_tests.rs`). A new step carries the hub's default sketch untouched (a 40 x 20
    // rectangle, so the part builds), and every other field of the step is still a normal editable row.
    let v = voc();
    let op = v.op("extrude").expect("the hub offers extrude");
    let f = op.field("sketch").unwrap();
    assert_eq!(f.kind, FieldKind::Sketch);
    assert_eq!(op.field("height").unwrap().kind, FieldKind::Num);
    assert_eq!(op.field("at").unwrap().kind, FieldKind::Vec3);
    assert_eq!(op.field("mode").unwrap().choices, ["add", "cut"]);
    let step = new_step(&empty_doc(1), op, None);
    assert_eq!(step["sketch"], *f.default.as_ref().unwrap(), "the hub's default sketch, not dropped and not invented");
    assert_eq!(step["sketch"]["entities"].as_array().unwrap().len(), 4);
    assert_eq!(step["mode"], "add");
    let mut s = blank();
    go(&mut s, Edit::AddStep { op_id: "extrude".into(), shape_id: None });
    let sid = ids(&s)[0].clone();
    let e = view(&s, None, Some(&sid)).editor.expect("open");
    assert!(e.rows.iter().any(|r| matches!(r, CadRow::Sketch(k) if k.name == "sketch" && k.value == *f.default.as_ref().unwrap())));
    assert!(e.rows.iter().any(|r| matches!(r, CadRow::Shape(shapes::Row::Number { name, .. }) if name == "height")));
    assert_eq!(value_of(&s, &sid, "sketch"), *f.default.as_ref().unwrap(), "kept as it is in the document sent to the hub");
    assert_eq!(v.op("revolve").unwrap().field("sketch").unwrap().kind, FieldKind::Sketch);
    // A kind this app does not know is still listed and kept, with the sentence.
    let mut odd = v.clone();
    odd.ops.iter_mut().find(|o| o.id == "extrude").unwrap().fields.iter_mut().find(|f| f.name == "sketch").unwrap().kind = FieldKind::Other("lattice".into());
    s.vocabulary = Some(odd);
    let e = view(&s, None, Some(&sid)).editor.expect("open");
    assert!(e.rows.iter().any(|r| matches!(r, CadRow::Other(o) if o.note.contains("(lattice)") && o.note.contains(UNSUPPORTED_FIELD))));
}

#[test]
fn loft_and_sweep_keep_the_hubs_default_sketches_and_their_other_fields_still_edit() {
    // `loft` carries two sketches, `sweep` a profile and an open path. Each is a sketch field (edited in the sketch editor,
    // which follows the field's `draws`), starting as the hub's default so the step builds; the numbers are ordinary rows.
    let v = voc();
    let loft = v.op("loft").expect("the hub offers loft");
    for name in ["bottom", "top"] {
        assert_eq!(loft.field(name).unwrap().kind, FieldKind::Sketch, "{name}");
        assert_eq!(loft.field(name).unwrap().sketch.as_ref().unwrap().draws, "outline", "{name}");
    }
    assert_eq!(loft.field("height").unwrap().kind, FieldKind::Num);
    assert!(loft.field("ruled").is_none(), "no smooth/ruled switch until a loft can have middle outlines");
    let step = new_step(&empty_doc(1), loft, None);
    assert_eq!(step["bottom"], *loft.field("bottom").unwrap().default.as_ref().unwrap());
    let sweep = v.op("sweep").expect("the hub offers sweep");
    assert_eq!(sweep.field("path").unwrap().kind, FieldKind::Sketch);
    assert!(sweep.field("path").unwrap().sketch.as_ref().unwrap().is_path());
    let step = new_step(&empty_doc(1), sweep, None);
    assert_eq!(step["path"], *sweep.field("path").unwrap().default.as_ref().unwrap());
    assert_eq!(step["profile"]["entities"].as_array().unwrap().len(), 1);
    assert_eq!(step["mode"], "add");
}

#[test]
fn a_step_the_hub_no_longer_offers_can_still_be_seen_and_removed() {
    let mut s = open();
    ops_mut(&mut s.draft).push(json!({"id": "gizmo", "op": "gizmo", "wobble": 3}));
    let v = view(&s, None, Some("gizmo"));
    assert_eq!(v.steps[3].title, "gizmo");
    let e = v.editor.unwrap();
    assert!(e.rows.is_empty() && e.what.contains("cannot be edited here. It can still be removed."));
    go(&mut s, Edit::Delete { step: "gizmo".into() });
    assert_eq!(ids(&s).len(), 3);
}

#[test]
fn a_number_dragged_or_typed_is_kept_inside_the_hubs_range_before_anything_else_sees_it() {
    let mut s = open();
    go(&mut s, param("base", shapes::Edit::Number { name: "size#1".into(), value: 9999.0 }));
    assert!(same(&value_of(&s, "base", "size"), &json!([60, 600, 10])), "one axis, and the others untouched");
    go(&mut s, param("base", shapes::Edit::Typed { name: "size#0".into(), text: " 12,5 ".into() }));
    assert_eq!(value_of(&s, "base", "size")[0], json!(12.5), "a comma is a decimal point");
    assert!(s.param_note.is_none());
    go(&mut s, param("base", shapes::Edit::Typed { name: "size#2".into(), text: "0".into() }));
    assert_eq!(value_of(&s, "base", "size")[2], json!(0.4));
    assert_eq!(s.param_note.as_ref().unwrap().text, "Limited to 0.4 mm: the range is 0.4 to 600 mm.");
    go(&mut s, param("base", shapes::Edit::Typed { name: "corner_radius".into(), text: "abc".into() }));
    assert_eq!(value_of(&s, "base", "corner_radius"), json!(2.0), "not a number: nothing changes");
    assert_eq!(s.param_note.as_ref().unwrap().text, "That is not a number.");
    go(&mut s, param("base", shapes::Edit::Reset { name: "corner_radius".into() }));
    assert_eq!(value_of(&s, "base", "corner_radius"), json!(0.0));
    go(&mut s, param("base", shapes::Edit::Reset { name: "size#0".into() }));
    assert_eq!(value_of(&s, "base", "size")[0], json!(12.5), "a required size has no default to go back to");
}

#[test]
fn switches_choices_and_words_only_take_what_the_field_allows() {
    let mut s = open();
    go(&mut s, param("hole", shapes::Edit::Choice { name: "mode".into(), value: "add".into() }));
    assert_eq!(value_of(&s, "hole", "mode"), "add");
    go(&mut s, param("hole", shapes::Edit::Choice { name: "mode".into(), value: "dissolve".into() }));
    assert_eq!(value_of(&s, "hole", "mode"), "add", "a choice the hub does not list is ignored");
    go(&mut s, param("hole", shapes::Edit::Flag { name: "mode".into(), on: true }));
    assert_eq!(value_of(&s, "hole", "mode"), "add", "a switch is only for a yes or no field");
    go(&mut s, Edit::AddStep { op_id: "emboss_text".into(), shape_id: None });
    go(&mut s, Edit::Text { step: "emboss_text".into(), field: "text".into(), text: "Alex".into() });
    assert_eq!(value_of(&s, "emboss_text", "text"), "Alex");
    go(&mut s, Edit::Text { step: "emboss_text".into(), field: "size".into(), text: "no".into() });
    assert!(value_of(&s, "emboss_text", "size").is_number(), "words go only into a words field");
    go(&mut s, Edit::AddStep { op_id: "emboss_image".into(), shape_id: None });
    go(&mut s, param("emboss_image", shapes::Edit::Flag { name: "invert".into(), on: true }));
    assert_eq!(value_of(&s, "emboss_image", "invert"), json!(true));
}

// ------------------------------------------------------------------------------------- an outline

#[test]
fn an_outline_switches_kind_keeping_its_size_and_comes_back_with_its_points() {
    let mut s = open();
    go(&mut s, Edit::AddStep { op_id: "prism".into(), shape_id: None });
    let to_regular = Edit::ProfileKind { step: "prism".into(), field: "profile".into(), kind: "regular_polygon".into() };
    go(&mut s, to_regular);
    let p = value_of(&s, "prism", "profile");
    assert_eq!(p, json!({"kind": "regular_polygon", "sides": 6, "diameter": 30}), "about the same size as the square");
    go(&mut s, Edit::ProfileKind { step: "prism".into(), field: "profile".into(), kind: "rounded_rect".into() });
    assert_eq!(value_of(&s, "prism", "profile"), json!({"kind": "rounded_rect", "width": 30, "depth": 30, "radius": 0}));
    go(&mut s, param("prism", shapes::Edit::Number { name: "profile@width".into(), value: 9000.0 }));
    assert_eq!(value_of(&s, "prism", "profile")["width"], json!(600));
    go(&mut s, Edit::ProfileKind { step: "prism".into(), field: "profile".into(), kind: "polygon".into() });
    assert_eq!(value_of(&s, "prism", "profile")["kind"], "polygon");
    assert_eq!(value_of(&s, "prism", "profile")["points"].as_array().unwrap().len(), 4, "a drawing is started from, not lost");
    go(&mut s, Edit::ProfileKind { step: "prism".into(), field: "profile".into(), kind: "star".into() });
    assert_eq!(value_of(&s, "prism", "profile")["kind"], "polygon", "a kind the hub does not list is ignored");
}

#[test]
fn drawn_points_go_into_a_polygon_and_the_pads_limits_are_the_hubs() {
    let mut s = open();
    go(&mut s, Edit::AddStep { op_id: "prism".into(), shape_id: None });
    go(&mut s, param("prism", shapes::Edit::Points { name: "profile".into(), points: vec![[0.0, 0.0], [40.0, 0.0], [20.0, 30.0]] }));
    assert_eq!(value_of(&s, "prism", "profile")["points"], json!([[0, 0], [40, 0], [20, 30]]));
    let e = view(&s, None, Some("prism")).editor.unwrap();
    let CadRow::Profile(row) = e.rows.iter().find(|r| matches!(r, CadRow::Profile(_))).unwrap() else { unreachable!() };
    assert_eq!(row.summary.as_deref(), Some("3 points, 40 \u{00D7} 30 mm"));
    assert!(row.drawable && row.numbers.is_empty());
    assert_eq!(row.kinds.iter().map(|k| k.kind.as_str()).collect::<Vec<_>>(), ["polygon", "regular_polygon", "rounded_rect"]);
    let p = sketch_param(&s, "prism", "profile").unwrap();
    assert_eq!((p.min_points, p.max_points, p.extent), (3, 64, 600.0), "the hub's own limits for an outline");
    assert!(sketch_param(&s, "base", "size").is_none());
    go(&mut s, Edit::ProfileKind { step: "prism".into(), field: "profile".into(), kind: "regular_polygon".into() });
    go(&mut s, param("prism", shapes::Edit::Points { name: "profile".into(), points: vec![[1.0, 1.0]] }));
    assert_eq!(value_of(&s, "prism", "profile")["kind"], "regular_polygon", "points do not turn a many-sided shape into a drawing");
}

// ------------------------------------------------------------------------------------- what counts as a change

#[test]
fn the_hubs_spelling_of_a_number_is_not_a_change_and_a_real_one_is() {
    let mut s = open();
    assert!(!s.dirty(), "as opened");
    // the same numbers, written the way this app writes them
    s.draft["ops"][0]["size"] = json!([60, 40, 10]);
    s.draft["name"] = json!("Pen tray  ");
    assert!(!s.dirty(), "60 and 60.0 are one number; trailing spaces are not a rename");
    assert_eq!(s.cannot_save_because().as_deref(), Some(NOTHING_CHANGED));
    go(&mut s, Edit::MoveDown { step: "base".into() });
    assert!(s.dirty());
    assert!(s.cannot_save_because().is_none());
    go(&mut s, Edit::MoveUp { step: "base".into() });
    assert!(!s.dirty(), "moved back: nothing to save");
}

#[test]
fn save_is_off_for_a_missing_name_then_a_missing_step_and_says_so_only_once_there_is_something_to_blame() {
    let mut s = blank();
    let bar = view(&s, None, None).save;
    assert!(!bar.can_save && !bar.show_reason, "an empty fresh screen is not an accusation");
    assert_eq!(bar.button, "Save design");
    go(&mut s, Edit::AddStep { op_id: "box".into(), shape_id: None });
    let bar = view(&s, None, None).save;
    assert_eq!((bar.reason.as_deref(), bar.show_reason), (Some(NEEDS_A_NAME), true));
    go(&mut s, Edit::Name { text: "  ".into() });
    assert_eq!(view(&s, None, None).save.reason.as_deref(), Some(NEEDS_A_NAME), "spaces are not a name");
    go(&mut s, Edit::Name { text: "Cube".into() });
    assert!(view(&s, None, None).save.can_save);
    go(&mut s, Edit::Delete { step: "box".into() });
    assert_eq!(view(&s, None, None).save.reason.as_deref(), Some(NEEDS_A_STEP));
    s.busy = true;
    let bar = view(&s, None, None).save;
    assert_eq!((bar.can_save, bar.button), (false, SAVING));
    // and while it is on its way a change is refused in words, whole: nothing half-applied, nothing queued to be replayed
    let before = s.draft.clone();
    let e = apply(&mut s, None, &Edit::AddStep { op_id: "box".into(), shape_id: None }).unwrap_err();
    assert_eq!(e, BUSY_EDIT);
    assert_eq!(s.draft, before);
    assert!(view(&s, None, None).busy);
}

// ------------------------------------------------------------------------------------- the requests

#[test]
fn a_new_design_is_one_create_with_the_trimmed_name_and_the_whole_part() {
    let mut s = blank();
    go(&mut s, Edit::AddStep { op_id: "box".into(), shape_id: None });
    go(&mut s, Edit::Name { text: "  Cube  ".into() });
    let b = create_body(&s);
    assert_eq!(b["intent"], "Built step by step.");
    assert_eq!(b["part"]["name"], "Cube");
    assert_eq!(b["part"]["schema"], 1);
    assert_eq!(b["part"]["ops"].as_array().unwrap().len(), 1);
    assert_eq!(b["part"]["ops"][0]["id"], "box");
    assert!(revise_body(&s).is_none(), "a design that has never been saved has no version to build on");
}

#[test]
fn saving_an_open_design_is_one_replace_of_the_whole_list_on_top_of_the_version_shown() {
    let mut s = open();
    go(&mut s, Edit::MoveDown { step: "base".into() });
    go(&mut s, param("hole", shapes::Edit::Number { name: "diameter".into(), value: 10.0 }));
    let b = revise_body(&s).unwrap();
    assert_eq!(b["parent"], "01R3");
    assert_eq!(b["change"]["type"], "replace", "the whole list: an edit in the middle or a reorder is still ONE version");
    assert_eq!(b["change"]["name"], "Pen tray");
    let sent: Vec<&str> = b["change"]["ops"].as_array().unwrap().iter().map(|o| o["id"].as_str().unwrap()).collect();
    assert_eq!(sent, ["hole", "base", "shape"]);
    assert_eq!(b["change"]["ops"][0]["diameter"], json!(10));
    assert!(b.get("instruction").is_none() && b["change"].get("values").is_none());
}

#[test]
fn the_live_picture_asks_for_the_whole_part_names_the_design_for_its_pictures_and_never_for_a_name() {
    let mut s = blank();
    go(&mut s, Edit::AddStep { op_id: "box".into(), shape_id: None });
    let b = preview_body(&s);
    assert_eq!(b["part"]["name"], "Preview", "a blank name is not a reason for the picture to say no");
    assert!(b.get("design").is_none(), "a design that is not saved yet has no pictures to lend");
    assert_eq!(name_of(&s.draft), "", "and the draft's own name is untouched");
    let b = preview_body(&open());
    assert_eq!(b["design"], "pen-tray-4f2a9c");
    assert_eq!(b["part"]["name"], "Pen tray");
    assert_eq!(revert_body("01R1"), json!({"to": "01R1"}));
}

// ------------------------------------------------------------------------------------- versions, cards and lists

#[test]
fn versions_are_listed_oldest_first_and_only_an_older_good_one_can_be_gone_back_to() {
    let mut s = open();
    let v = view(&s, None, None);
    assert_eq!(v.versions.iter().map(|r| (r.title.as_str(), r.shown, r.can_revert)).collect::<Vec<_>>(), [("Version 1", false, true), ("Version 2", false, true), ("Version 3", true, false)]);
    assert_eq!(v.versions[2].size_text.as_deref(), Some("60 \u{00D7} 40 \u{00D7} 15 mm"));
    assert_eq!(v.versions[1].intent.as_deref(), Some("Added hole."));
    assert!(v.versions.iter().all(|r| r.revert_warning.is_none()), "nothing to lose");
    go(&mut s, Edit::MoveDown { step: "base".into() });
    let v = view(&s, None, None);
    assert_eq!(v.versions[0].revert_warning, Some(REVERT_LOSES_EDITS), "said BEFORE going back, when that would throw changes away");
    assert!(v.versions[2].revert_warning.is_none());
    s.versions[1].ok = false;
    s.versions[1].problem = Some("It could not be built.".into());
    let v = view(&s, None, None);
    assert!(!v.versions[1].can_revert);
    assert_eq!(v.versions[1].problem.as_deref(), Some("It could not be built."));
    let mut one = open();
    one.versions.truncate(1);
    assert!(view(&one, None, None).versions.is_empty(), "a design with one version has no history to show");
}

#[test]
fn the_card_is_the_hubs_own_account_and_its_actions_say_when_they_use_the_saved_version() {
    let s = open();
    let c = s.saved.clone().unwrap();
    assert_eq!(c.size_text.as_deref(), Some("60 \u{00D7} 40 \u{00D7} 15 mm"));
    assert_eq!(c.volume_text.as_deref(), Some("23.4 cm\u{00B3} of plastic"));
    assert!(c.summary.unwrap().starts_with("I could not check everything"), "the hub's sentence, not ours");
    assert_eq!(c.checks.iter().map(|k| k.state).collect::<Vec<_>>(), ["pass", "unknown"], "'I could not tell' is not drawn as a failure");
    let a = view(&s, None, None).actions.unwrap();
    assert_eq!(a.formats.iter().map(|f| (f.format.as_str(), f.label.as_str())).collect::<Vec<_>>(), [("3mf", "3MF"), ("glb", "GLB"), ("step", "STEP"), ("stl", "STL")]);
    assert!(a.uses_saved_note.is_none());
    let mut d = open();
    go(&mut d, Edit::MoveDown { step: "base".into() });
    assert_eq!(view(&d, None, None).actions.unwrap().uses_saved_note, Some(USES_SAVED));
    assert!(view(&blank(), None, None).actions.is_none(), "nothing saved, nothing to export");
}

#[test]
fn the_list_of_designs_counts_versions_and_marks_one_that_cannot_be_read() {
    let DesignsView::Ready { rows, empty } = designs_view(&wire()["designs"]) else { panic!() };
    assert!(empty.is_none());
    assert_eq!(rows.iter().map(|r| (r.name.as_str(), r.versions_text.as_str(), r.problem)).collect::<Vec<_>>(), [("Pen tray", "3 versions", None), ("Box", "1 version", None), ("broken-0000", "0 versions", Some(DAMAGED))]);
    let DesignsView::Ready { empty, .. } = designs_view(&json!([])) else { panic!() };
    assert_eq!(empty.unwrap().title, NO_DESIGNS_TITLE);
    assert!(matches!(designs_view(&json!({"nope": 1})), DesignsView::Failed { .. }));
}

#[test]
fn the_print_time_job_is_worked_waited_on_and_given_up_on_in_the_hubs_words() {
    let w = wire();
    assert!(matches!(time_view(&w["job_queued"], 0), TimeView::Working { wait_ms: 1000, .. }));
    assert!(matches!(time_view(&w["job_running"], 5), TimeView::Working { .. }));
    assert_eq!(time_view(&w["job_done"], 2), TimeView::Done { sentence: "The slicer says it will take 1 h 12 min.".into() });
    assert_eq!(time_view(&w["job_failed"], 2), TimeView::Failed { message: "Something went wrong measuring the print time: boom".into() });
    assert_eq!(time_view(&w["job_running"], TIME_POLLS), TimeView::Failed { message: SLICER_BUSY.into() });
    assert_eq!(time_view(&json!({"state": "done", "items": []}), 1), TimeView::Failed { message: NO_PRINT_TIME.into() });
    // a job the hub finished with no printer to measure for still says why, in its words
    let unknown = json!({"job_id": "x", "state": "done", "items": [{"print_time": {"status": "unknown", "sentence": "No slicer is set up."}}]});
    assert_eq!(time_view(&unknown, 1), TimeView::Done { sentence: "No slicer is set up.".into() });
}

// ------------------------------------------------------------------------------------- the rules of the feature

#[test]
fn the_route_table_is_three_writes_each_named_and_the_rest_reads() {
    let writes: Vec<_> = ROUTES.iter().filter(|r| r.2.starts_with("WRITE")).collect();
    assert_eq!(writes.len(), 3);
    assert_eq!(writes.iter().map(|r| (r.0, r.1)).collect::<Vec<_>>(), [("POST", "/v1/cad/designs"), ("POST", "/v1/cad/designs/{id}/revisions"), ("POST", "/v1/cad/designs/{id}/revert")]);
    // every other POST is the live picture (a read), the print-time measure or a picture kept with the design (none writes a version)
    for r in ROUTES.iter().filter(|r| r.0 == "POST" && !r.2.starts_with("WRITE")) {
        assert!(r.1 == "/v1/cad/preview" || r.1 == "/v1/cad/sketch/solve" || r.1.ends_with("/print-time") || r.1.ends_with("/assets"), "{r:?}");
    }
    assert!(ROUTES.iter().all(|r| !r.1.contains("/printers") && !r.1.contains("/queue") && !r.1.contains("/start")), "no printer is addressed");
}

#[test]
fn the_screens_words_call_the_hub_your_mac_and_this_machine_this_computer() {
    let w = serde_json::to_string(&words()).unwrap();
    for t in [&w, OUT_OF_DATE, SAVE_TIMED_OUT, NO_SHAPE_LIBRARY, NO_PICTURE_YET, REVERT_LOSES_EDITS, USES_SAVED, MEASURING] {
        assert!(!t.contains("this Mac"), "{t}");
    }
}

#[test]
fn a_file_name_is_made_safe_and_never_empty() {
    assert_eq!(flow::file_stem("Pen tray"), "Pen tray");
    assert_eq!(flow::file_stem("../../etc/passwd"), "etc-passwd");
    assert_eq!(flow::file_stem("a/b\\c:d"), "a-b-c-d");
    assert_eq!(flow::file_stem("///"), "design");
    assert_eq!(flow::file_stem(&"x".repeat(100)).len(), 60);
}

#[test]
fn an_id_that_would_add_a_path_segment_is_never_sent_to_the_hub() {
    for bad in ["", "a/b", "..%2f", "a b", "x?y", "a#b"] {
        assert!(crate::hub::cad_segment(bad).is_err(), "{bad:?}");
    }
    for good in ["pen-tray-4f2a9c", "01R3", "a1b2c3d4e5f6", "v1.2_x"] {
        assert!(crate::hub::cad_segment(good).is_ok(), "{good:?}");
    }
}

fn logo_voc() -> Vocabulary {
    parse_vocabulary(
        json!({"schema": 1, "steps": {
            "box": {"what": "a box", "fields": [{"name": "size", "kind": "vec3", "required": true, "min": 0.4, "max": 600}]},
            "mesh": {"what": "a model you already have", "first_only": true, "fields": [{"name": "model", "kind": "text", "required": true}]},
            "logo": {"what": "a multicolour logo", "first_only": true, "only_step": true, "fields": [{"name": "asset", "kind": "asset", "required": true}, {"name": "width", "kind": "num", "min": 10, "max": 300}]}
        }})
        .to_string()
        .as_bytes(),
    )
    .unwrap()
}

/// THE HUB'S FLAGS ARE HONOURED: a whole-design step (a logo) and a first-only step are offered only on an empty design, and once a
/// logo is the design nothing else can be added or duplicated. MUTANT: ignore `only_step` or `first_only` when parsing or filtering.
#[test]
fn only_step_and_first_only_are_honoured_in_the_add_list_and_in_apply() {
    let v = logo_voc();
    assert!(v.op("logo").unwrap().only_step && v.op("logo").unwrap().first_only);
    assert!(v.op("mesh").unwrap().first_only && !v.op("mesh").unwrap().only_step);
    let mut s = Session::default();
    s.reset(v.clone());
    let ids = |s: &Session| view(s, None, None).ops.iter().map(|o| o.id.clone()).collect::<Vec<_>>();
    assert_eq!(ids(&s), vec!["box", "logo", "mesh"], "an empty design offers everything");
    apply(&mut s, None, &Edit::AddStep { op_id: "box".into(), shape_id: None }).unwrap();
    assert_eq!(ids(&s), vec!["box"], "after a step: no first-only, no whole-design step");
    let err = apply(&mut s, None, &Edit::AddStep { op_id: "logo".into(), shape_id: None }).unwrap_err();
    assert!(err.contains("only step"), "{err}");

    let mut l = Session::default();
    l.reset(v);
    apply(&mut l, None, &Edit::AddStep { op_id: "logo".into(), shape_id: None }).unwrap();
    let w = view(&l, None, None);
    assert!(!w.can_add && w.ops.is_empty());
    assert!(w.add_note.unwrap().contains("whole design"));
    let id = step_id(&ops_of(&l.draft)[0]).to_string();
    assert!(apply(&mut l, None, &Edit::Duplicate { step: id }).is_err());
    assert!(apply(&mut l, None, &Edit::AddStep { op_id: "box".into(), shape_id: None }).is_err());
}

/// The logo step is found by the hub's flags, not by name, and its width is kept inside the hub's range.
#[test]
fn the_logo_step_is_found_by_its_flags_and_its_width_is_kept_in_range() {
    let v = logo_voc();
    let op = flow::logo_op(&v).unwrap();
    assert_eq!(op.id, "logo");
    assert_eq!(flow::logo_ops(op, "sha", 5.0), json!([{"id": "logo", "op": "logo", "asset": "sha", "width": 10.0}]));
    let doc = flow::logo_placeholder(&v, "Owl").unwrap();
    assert_eq!(ops_of(&doc).len(), 1);
    assert_eq!(doc["name"], "Owl");
}
