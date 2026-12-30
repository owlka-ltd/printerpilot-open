//! The paint state and the slice body, without a hub. The wire shape is the phone's `PaintStroke.wire` and the hub's
//! `paint.check_strokes`; the end-to-end file runs the same through a fake hub.
use super::*;
use serde_json::json;

const PLACE: Place = Place { holder: [0.0, 0.0, 0.0], turn: 0.0 };

fn caps() -> Caps {
    Caps::parse(Some(&json!({
        "kinds": ["supports", "seam", "colour", "fuzzy_skin"], "modes": ["enforce", "block", "erase"], "radius_mm": [0.2, 100.0],
        "max_points": 20000, "frame": "plate_mm"
    })))
    .unwrap()
}

fn fils(n: i64) -> Vec<Filament> {
    (1..=n).map(|i| Filament { number: i, colour_hex: Some(["#FFFFFF", "#112233", "#ff0000"][(i as usize - 1) % 3].into()), name: format!("c{i}") }).collect()
}

fn held() -> Held {
    let mut h = Held::default();
    h.sync("/m/a.stl", 0);
    h.set_caps(Some(caps()), Some(fils(3)));
    h
}

/// A scene point whose plate point (with no turn and no holder) is (x, y, z): scene is (x, z, -y).
fn at(x: f64, y: f64, z: f64) -> [f64; 3] {
    [x, z, -y]
}

fn brush(h: &mut Held, kind: &str, mode: &str) {
    assert_eq!(h.brush(&BrushChange { kind: Some(kind.into()), mode: Some(mode.into()), ..Default::default() }), None);
}

// ------------------------------------------------------------------------------------- the wire

/// THE EXACT WIRE, key for key: kind, mode, radius_mm and points, rounded to three places, in plate millimetres. A support stroke
/// has no `filament`. MUTANT: round to two places, rename a key, or send the scene point instead of the plate point.
#[test]
fn a_support_stroke_is_the_phones_wire_exactly() {
    let mut h = held();
    brush(&mut h, "supports", "block");
    h.brush(&BrushChange { radius_mm: Some(2.5), ..Default::default() });
    h.touch(Phase::Began, &[at(10.12345, -4.0, 7.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    assert_eq!(
        h.request().unwrap().unwrap(),
        vec![json!({"kind": "supports", "mode": "block", "radius_mm": 2.5, "points": [[10.123, -4.0, 7.0]]})]
    );
}

/// A COLOUR stroke names its filament; every other stroke does not, even if a filament is chosen. Erase on colour has none.
/// MUTANT: always send `filament`, or never.
#[test]
fn only_a_colour_enforce_stroke_carries_a_filament() {
    let mut h = held();
    h.brush(&BrushChange { filament: Some(3), ..Default::default() });
    brush(&mut h, "colour", "enforce");
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    brush(&mut h, "colour", "erase");
    h.touch(Phase::Began, &[at(2.0, 1.0, 1.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    brush(&mut h, "fuzzy_skin", "enforce");
    h.touch(Phase::Began, &[at(3.0, 1.0, 1.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    let w = h.request().unwrap().unwrap();
    assert_eq!(w[0]["filament"], json!(3));
    assert_eq!(w[0]["kind"], json!("colour"));
    assert!(w[1].get("filament").is_none(), "{}", w[1]);
    assert_eq!(w[1]["mode"], json!("erase"));
    assert!(w[2].get("filament").is_none() && w[2]["kind"] == json!("fuzzy_skin"), "{}", w[2]);
    // Whatever a stroke happens to hold, only colour 'enforce' puts the filament on the wire.
    let stray = Stroke { kind: Kind::Seam, mode: Mode::Enforce, radius_mm: 3.0, points: vec![[1.0, 1.0, 1.0]], filament: Some(2) };
    assert!(stray.wire().get("filament").is_none(), "{}", stray.wire());
    let erase = Stroke { kind: Kind::Colour, mode: Mode::Erase, radius_mm: 3.0, points: vec![[1.0, 1.0, 1.0]], filament: Some(2) };
    assert!(erase.wire().get("filament").is_none(), "{}", erase.wire());
}

/// NO PAINTING, NO KEY. MUTANT: send `paint: []`.
#[test]
fn nothing_painted_adds_no_key() {
    let h = held();
    assert_eq!(h.request().unwrap(), None);
    let body = json!({"model_path": "/m/a.stl"});
    assert_eq!(attach(body.clone(), None), body);
    let with = attach(body, Some(vec![json!({"kind": "seam"})]));
    assert_eq!(with["paint"], json!([{"kind": "seam"}]));
}

/// The objects read names the presets, the filament as a list, as the phone sends it.
#[test]
fn the_open_request_names_the_slices_presets_as_the_phone_does() {
    assert_eq!(
        objects_body("/m/a.stl", 0, "u1", Some("Snapmaker"), "M", "P", "F"),
        json!({"model_path": "/m/a.stl", "machine": "M", "process": "P", "filament": ["F"], "printer": "u1", "vendor": "Snapmaker"})
    );
    let b = objects_body("/m/a.3mf", 2, "u1", None, "M", "P", "F");
    assert_eq!(b["plate"], json!(2));
    assert!(b.get("vendor").is_none());
}

// ------------------------------------------------------------------------------------- only valid strokes

/// WHAT THE HUB WOULD REFUSE IS REFUSED HERE, in words, before anything leaves: a kind it did not offer, a brush outside its
/// range, a colour stroke with no filament, too many points. MUTANT: skip the checks in `request`.
#[test]
fn a_stroke_the_hub_would_refuse_is_refused_here_in_words() {
    let mut h = held();
    brush(&mut h, "supports", "enforce");
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    h.strokes[0].radius_mm = 500.0;
    let e = h.request().unwrap_err();
    assert!(e.contains("Paint stroke 1 has a brush size the hub does not take. Nothing was sliced."), "{e}");

    let mut h = held();
    brush(&mut h, "colour", "enforce");
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    h.strokes[0].filament = None;
    assert!(h.request().unwrap_err().contains("does not say which filament"));
    h.strokes[0].filament = Some(17);
    assert!(h.request().unwrap_err().contains("does not say which filament"));

    let mut h = held();
    brush(&mut h, "supports", "enforce");
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    h.strokes[0].points = vec![[0.0, 0.0, 0.0]; 20_001];
    let e = h.request().unwrap_err();
    assert!(e.starts_with("The painting has more than 20,000 points. Nothing was sliced. Paint with a bigger brush"), "{e}");

    let mut h = held();
    brush(&mut h, "fuzzy_skin", "enforce");
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    h.strokes[0].mode = Mode::Block; // fuzzy skin has no "never here"
    assert!(h.request().unwrap_err().contains("fuzzy skin painting does not have"));

    let mut h = held();
    h.caps.as_mut().unwrap().kinds.retain(|k| *k != Kind::Seam);
    h.strokes.push(Stroke { kind: Kind::Seam, mode: Mode::Enforce, radius_mm: 3.0, points: vec![[1.0, 1.0, 1.0]], filament: None });
    assert!(h.request().unwrap_err().contains("Paint stroke 1 paints seam, which the hub cannot paint"));
}

/// A POINT THAT IS NOT A NUMBER IS NEVER PAINTED: it is left out and said. MUTANT: take the finite check out of `touch`.
#[test]
fn a_point_that_is_not_a_number_is_left_out_and_said() {
    let mut h = held();
    let why = h.touch(Phase::Began, &[[f64::NAN, 0.0, 0.0], at(5.0, 5.0, 5.0)], &PLACE);
    assert_eq!(why.as_deref(), Some("A point on the model could not be read, so it was left out."));
    assert_eq!(h.strokes()[0].points, vec![[5.0, 5.0, 5.0]]);
    assert!(h.strokes()[0].points.iter().all(|p| p.iter().all(|v| v.is_finite())));
}

/// THE FRAME: a scene point is turned into plate millimetres by the measure tool's own conversion, and the painted dab is drawn
/// back at the scene point it came from. MUTANT: skip `scene_to_plate`, or draw without `plate_to_scene`.
#[test]
fn a_scene_point_becomes_the_same_plate_point_the_measure_tool_uses_and_is_drawn_back_where_it_was() {
    let place = Place { holder: [-5.0, -1.5, 7.0], turn: std::f64::consts::FRAC_PI_2 };
    let scene = [3.0, 4.0, -2.0];
    let mut h = held();
    h.touch(Phase::Began, &[scene], &place);
    let plate = modelpick::scene_to_plate(scene, place.holder, place.turn);
    for (a, b) in h.strokes()[0].points[0].iter().zip(plate) {
        assert!((a - b).abs() < 1e-9);
    }
    let back = plate_to_scene(plate, &place);
    for (a, b) in back.iter().zip(scene) {
        assert!((a - b).abs() < 1e-9, "{back:?} vs {scene:?}");
    }
    let v = view_of(&h, &place, None);
    assert_eq!(v.dabs.len(), 1);
    assert_eq!(&v.dabs[0][..3], &[3.0, 4.0, -2.0]);
    assert_eq!(v.dabs[0][4] as u32, 0x29bd54, "green: support here");
}

// ------------------------------------------------------------------------------------- strokes as the phone makes them

/// A drag adds dabs at most half a radius apart; a jump too far to join starts again there with no paint between; a still
/// pointer adds nothing. MUTANT: join every jump, or drop the spacing.
#[test]
fn a_drag_is_spaced_a_jump_is_not_joined_and_a_still_pointer_adds_nothing() {
    let mut h = held();
    h.brush(&BrushChange { radius_mm: Some(2.0), ..Default::default() });
    h.touch(Phase::Began, &[at(0.0, 0.0, 0.0)], &PLACE);
    h.touch(Phase::Moved, &[at(4.0, 0.0, 0.0)], &PLACE);
    let p = &h.strokes()[0].points;
    assert_eq!(p.len(), 5, "0, then 4 mm in steps of 1 (half the radius): {p:?}");
    assert!(p.windows(2).all(|w| (w[1][0] - w[0][0] - 1.0).abs() < 1e-9));
    h.touch(Phase::Moved, &[at(4.0, 0.0, 0.0)], &PLACE);
    h.touch(Phase::Moved, &[at(4.1, 0.0, 0.0)], &PLACE);
    assert_eq!(h.strokes()[0].points.len(), 5, "a still pointer adds nothing");
    h.touch(Phase::Moved, &[at(60.0, 0.0, 0.0)], &PLACE);
    assert_eq!(h.strokes()[0].points.len(), 6, "a far jump is ONE point, not a line of paint through the air");
    h.touch(Phase::Ended, &[], &PLACE);
    assert_eq!(h.strokes().len(), 1);
}

#[test]
fn a_press_always_starts_a_stroke_and_a_move_without_one_starts_where_it_lands() {
    let mut h = held();
    h.touch(Phase::Moved, &[at(1.0, 1.0, 1.0)], &PLACE);
    assert_eq!(h.strokes().len(), 1, "a drag that began off the model begins where it first touches it");
    h.touch(Phase::Began, &[at(9.0, 9.0, 9.0)], &PLACE);
    assert_eq!(h.strokes().len(), 2, "a press while a stroke is open is a new stroke");
    h.touch(Phase::Ended, &[], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    assert_eq!(h.strokes().len(), 2, "an end with nothing open does nothing");
    h.touch(Phase::Moved, &[at(9.5, 9.0, 9.0)], &PLACE);
    assert_eq!(h.strokes().len(), 3, "after the end a move is a new stroke, not an extension of the old one");
}

#[test]
fn undo_takes_the_last_stroke_and_clear_takes_only_the_kind_being_painted() {
    let mut h = held();
    for (k, x) in [("supports", 1.0), ("seam", 2.0), ("supports", 3.0)] {
        brush(&mut h, k, "enforce");
        h.touch(Phase::Began, &[at(x, 0.0, 0.0)], &PLACE);
        h.touch(Phase::Ended, &[], &PLACE);
    }
    assert_eq!(h.summary().as_deref(), Some("Painted: 2 support strokes, 1 seam stroke"));
    h.undo();
    assert_eq!(h.summary().as_deref(), Some("Painted: 1 support stroke, 1 seam stroke"));
    brush(&mut h, "seam", "enforce");
    h.clear();
    assert_eq!(h.summary().as_deref(), Some("Painted: 1 support stroke"));
    h.undo();
    assert_eq!(h.summary(), None);
    assert_eq!(h.request().unwrap(), None);
}

// ------------------------------------------------------------------------------------- clear on change

/// PAINTING BELONGS TO ONE PLATE OF ONE FILE. MUTANT: keep the strokes when the context changes.
#[test]
fn a_different_file_or_plate_clears_the_painting_but_the_same_one_keeps_it() {
    let mut h = held();
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    assert!(!h.sync("/m/a.stl", 0), "same file and plate: kept");
    assert_eq!(h.strokes().len(), 1);
    assert!(h.sync("/m/a.stl", 2), "another plate: dropped");
    assert!(h.strokes().is_empty());
    h.touch(Phase::Began, &[at(1.0, 1.0, 1.0)], &PLACE);
    assert!(h.sync("/m/b.stl", 2), "another file: dropped");
    assert!(h.strokes().is_empty() && h.request().unwrap().is_none());
    assert!(h.caps.is_none(), "what was read for the old file is read again");
}

// ------------------------------------------------------------------------------------- the brush

#[test]
fn the_kind_decides_the_modes_and_colour_needs_two_filaments() {
    let mut h = held();
    assert_eq!(h.kinds(), vec![Kind::Supports, Kind::Seam, Kind::Colour, Kind::FuzzySkin]);
    brush(&mut h, "supports", "block");
    brush(&mut h, "fuzzy_skin", "enforce");
    assert_eq!(h.mode, Mode::Enforce, "fuzzy skin has no 'never here', so the brush goes back to 'here'");
    assert_eq!(h.modes(), vec![Mode::Enforce, Mode::Erase]);
    assert!(h.brush(&BrushChange { mode: Some("block".into()), ..Default::default() }).is_some());
    assert_eq!(h.mode, Mode::Enforce);
    // One filament: no colour painting, and a colour brush falls back to the first kind.
    brush(&mut h, "colour", "enforce");
    h.set_filaments(fils(1));
    assert_eq!(h.kinds(), vec![Kind::Supports, Kind::Seam, Kind::FuzzySkin]);
    assert_eq!(h.kind, Kind::Supports);
    assert!(h.brush(&BrushChange { kind: Some("colour".into()), ..Default::default() }).is_some());
    // A filament that is not in the picker is not chosen; a size outside the range is clamped.
    h.set_filaments(fils(3));
    assert!(h.brush(&BrushChange { filament: Some(9), ..Default::default() }).is_some());
    assert_eq!(h.filament, 1);
    h.brush(&BrushChange { radius_mm: Some(500.0), ..Default::default() });
    assert_eq!(h.radius_mm, 20.0);
    h.brush(&BrushChange { radius_mm: Some(0.0), ..Default::default() });
    assert_eq!(h.radius_mm, 0.5);
}

#[test]
fn the_view_says_it_in_the_phones_words() {
    let mut h = held();
    let v = view_of(&h, &PLACE, None);
    assert_eq!(v.kinds.iter().map(|k| k.title.as_str()).collect::<Vec<_>>(), vec!["Supports", "Seam", "Colour", "Fuzzy skin"]);
    assert_eq!(v.modes.iter().map(|k| k.title.as_str()).collect::<Vec<_>>(), vec!["Support here", "No support", "Erase"]);
    assert_eq!(v.brush_text, "6 mm", "the diameter");
    assert_eq!(v.note, SUPPORT_NOTE);
    assert_eq!(v.legend.iter().map(|l| l.words.as_str()).collect::<Vec<_>>(), vec!["Green: support here", "Red: never support here"]);
    assert_eq!(v.count_text, "0 support strokes");
    assert!(!v.can_undo && !v.can_clear);
    assert!(v.filaments.is_empty(), "the filament picker is for the colour brush only");
    brush(&mut h, "colour", "enforce");
    let v = view_of(&h, &PLACE, None);
    assert_eq!(v.filaments.iter().map(|f| f.label.as_str()).collect::<Vec<_>>(), vec!["1 c1", "2 c2", "3 c3"]);
    assert_eq!(v.filaments[1].colour, "#112233");
    assert!(v.filaments[0].chosen && !v.filaments[1].chosen);
    assert_eq!(v.legend[2].words, "Filament 3: c3");
    brush(&mut h, "colour", "erase");
    assert!(view_of(&h, &PLACE, None).filaments.is_empty(), "no filament to choose when erasing");
    for words in [TITLE, ROW_HINT, NOTHING_SLICED, GESTURE, SUPPORT_NOTE, SEAM_NOTE, COLOUR_NOTE, FUZZY_NOTE, HUB_TOO_OLD, NO_3D, READING_MODEL] {
        assert!(!words.contains("this Mac"), "the hub's Mac is 'your Mac', this computer is 'this computer': {words}");
    }
}

/// The picture follows the kind being painted, an erase dab is drawn as 'off', and only the newest dabs are drawn.
#[test]
fn only_the_kind_being_painted_is_drawn_erase_is_off_and_the_newest_win() {
    let mut h = held();
    brush(&mut h, "seam", "enforce");
    h.touch(Phase::Began, &[at(1.0, 0.0, 0.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    brush(&mut h, "supports", "enforce");
    h.touch(Phase::Began, &[at(2.0, 0.0, 0.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    brush(&mut h, "supports", "erase");
    h.touch(Phase::Began, &[at(2.0, 0.0, 0.0)], &PLACE);
    h.touch(Phase::Ended, &[], &PLACE);
    let v = view_of(&h, &PLACE, None);
    assert_eq!(v.dabs.iter().map(|d| d[5]).collect::<Vec<_>>(), vec![1.0, 0.0], "supports only: paint, then the erase over it");
    brush(&mut h, "seam", "enforce");
    assert_eq!(view_of(&h, &PLACE, None).dabs[0][4] as u32, 0x337af5, "blue: seam here");

    let mut h = held();
    h.strokes.push(Stroke { kind: Kind::Supports, mode: Mode::Enforce, radius_mm: 1.0, points: (0..MAX_DRAWN + 10).map(|i| [i as f64, 0.0, 0.0]).collect(), filament: None });
    let v = view_of(&h, &PLACE, None);
    assert_eq!((v.dabs.len(), v.cut_note.as_deref()), (MAX_DRAWN, Some(CUT_NOTE)));
    assert_eq!(v.dabs.last().unwrap()[0], (MAX_DRAWN + 9) as f64, "the newest are kept");
    assert_eq!(h.strokes()[0].points.len(), MAX_DRAWN + 10, "the painting itself is not cut");
}

// ------------------------------------------------------------------------------------- what the hub says

#[test]
fn the_hubs_paint_block_is_read_by_hand_and_an_older_hub_offers_nothing() {
    assert!(caps().kinds.contains(&Kind::FuzzySkin) && caps().max_points == 20000 && caps().radius_mm == (0.2, 100.0));
    assert_eq!(Caps::parse(None), None);
    assert_eq!(Caps::parse(Some(&json!({"kinds": ["supports"], "modes": ["enforce"], "radius_mm": [0.2, 100], "frame": "image_px"}))), None, "not the plate frame");
    assert_eq!(Caps::parse(Some(&json!({"kinds": ["lasers"], "modes": ["enforce"], "radius_mm": [0.2, 100], "frame": "plate_mm"}))), None);
    let f = parse_filaments(Some(&json!({"filaments": [{"number": 1, "colour": "#FFFFFF", "name": "white"}, {"number": 0, "name": "x"}, {"number": 2}]}))).unwrap();
    assert_eq!(f.len(), 2, "a filament numbered below 1 is skipped");
    assert_eq!(f[0].words(), "Filament 1: white");
    assert_eq!(f[1].name, "an unknown colour");
    assert_eq!(parse_filaments(Some(&json!({"kinds": []}))), None);
}
