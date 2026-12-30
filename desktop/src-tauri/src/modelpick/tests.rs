//! The frame, the two bodies and the words, pinned against the phone's own source where a sentence is shared.

use super::*;
use crate::viewer::{placement, Extent, Fit};

const PHONE_MODEL: &str = include_str!("../../../../PrinterPilot/Features/Make/ModelWorkModel.swift");
const PHONE_CANVAS: &str = include_str!("../../../../PrinterPilot/Features/Make/ModelWorkCanvas.swift");
const PHONE_WIRE: &str = include_str!("../../../../PrinterPilot/Hub/HubModelsModelWork.swift");

/// The forward direction, written out independently of `scene_to_plate`: file (x, y, z) -> (x, z, -y), move by the holder, then
/// turn about Y the way three.js does (`rotation.y`).
fn plate_to_scene(p: [f64; 3], holder: [f64; 3], turn: f64) -> [f64; 3] {
    let s = [p[0] + holder[0], p[2] + holder[1], -p[1] + holder[2]];
    let (sn, c) = turn.sin_cos();
    [s[0] * c + s[2] * sn, s[1], -s[0] * sn + s[2] * c]
}

fn close(a: [f64; 3], b: [f64; 3]) {
    for i in 0..3 {
        assert!((a[i] - b[i]).abs() < 1e-9, "{a:?} != {b:?}");
    }
}

#[test]
fn with_no_placement_the_scene_is_the_plate_stood_on_end() {
    // Z up on the plate is Y up in the scene; plate y (toward the back) is scene -z.
    close(scene_to_plate([10.0, 5.0, -20.0], [0.0; 3], 0.0), [10.0, 20.0, 5.0]);
    close(scene_to_plate([0.0, 0.0, 0.0], [0.0; 3], 0.0), [0.0, 0.0, 0.0]);
    close(scene_to_plate([1.0, 0.0, 0.0], [0.0; 3], 0.0), [1.0, 0.0, 0.0]);
    close(scene_to_plate([0.0, 1.0, 0.0], [0.0; 3], 0.0), [0.0, 0.0, 1.0]);
    close(scene_to_plate([0.0, 0.0, -1.0], [0.0; 3], 0.0), [0.0, 1.0, 0.0]);
}

#[test]
fn the_holders_move_is_taken_back_off() {
    let holder = [-5.0, -1.5, 7.0];
    close(scene_to_plate(plate_to_scene([12.0, 30.0, 4.0], holder, 0.0), holder, 0.0), [12.0, 30.0, 4.0]);
    // A literal case, worked by hand: plate (12, 30, 4) -> (12, 4, -30) -> + holder = (7, 2.5, -23).
    close(scene_to_plate([7.0, 2.5, -23.0], holder, 0.0), [12.0, 30.0, 4.0]);
}

#[test]
fn a_model_drawn_turned_a_quarter_is_picked_in_its_own_frame() {
    let holder = [-5.0, -1.5, 7.0];
    for turn in [std::f64::consts::FRAC_PI_2, 0.3, -1.1] {
        for p in [[12.0, 30.0, 4.0], [-3.0, 0.5, 99.0], [0.0, 0.0, 0.0]] {
            close(scene_to_plate(plate_to_scene(p, holder, turn), holder, turn), p);
        }
    }
    // A literal case: a quarter turn takes scene +x to scene -z, so a point drawn at scene (0, 0, -1) was at (1, 0, 0) before it.
    close(scene_to_plate([0.0, 0.0, -1.0], [0.0; 3], std::f64::consts::FRAC_PI_2), [1.0, 0.0, 0.0]);
}

#[test]
fn the_views_own_placement_puts_the_middle_of_the_footprint_at_the_scene_origin() {
    let e = Extent { width: 40.0, depth: 20.0, height: 30.0, min_x: 100.0, min_y: 50.0, min_z: 2.0 };
    let pl = placement(Some(&e), Fit::Fits);
    // The lowest point under the middle of the footprint is drawn at the scene origin, so a click there is exactly that plate point.
    close(scene_to_plate([0.0, 0.0, 0.0], pl.holder, pl.turn), [120.0, 60.0, 2.0]);
    // And the top corner, as the model's own numbers say it is: x 140, y 70, z 32 on the plate.
    close(scene_to_plate(plate_to_scene([140.0, 70.0, 32.0], pl.holder, pl.turn), pl.holder, pl.turn), [140.0, 70.0, 32.0]);
    let turned = placement(Some(&e), Fit::FitsTurned);
    assert!(turned.turn != 0.0);
    close(scene_to_plate(plate_to_scene([101.0, 52.0, 3.0], turned.holder, turned.turn), turned.holder, turned.turn), [101.0, 52.0, 3.0]);
}

#[test]
fn a_hand_over_that_is_not_three_finite_numbers_is_a_sentence_not_a_guess() {
    assert_eq!(point(&[1.0, 2.0, 3.0], "first"), Ok([1.0, 2.0, 3.0]));
    assert_eq!(point(&[1.0, 2.0], "first").unwrap_err(), "The first point was not three numbers, so nothing was measured.");
    assert!(point(&[1.0, f64::NAN, 3.0], "second").is_err());
    assert!(point(&[1.0, 2.0, f64::INFINITY], "second").is_err());
    assert!(point(&[], "first").is_err());
}

#[test]
fn points_are_rounded_to_three_places_as_the_phone_does() {
    assert_eq!(rounded([1.00049, -2.0006, 3.0]), [1.0, -2.001, 3.0]);
    assert!(PHONE_CANVAS.contains("static func rounded(_ v: SIMD3<Double>, places: Double = 1000)"), "the phone's rounding moved");
}

#[test]
fn the_measure_body_is_the_phones_body_key_for_key() {
    assert_eq!(
        measure_body("m-cube", [1.0, 2.0, 3.0], [4.0, 5.0, 6.5], false),
        json!({"base": {"model": "m-cube"}, "a": [1.0, 2.0, 3.0], "b": [4.0, 5.0, 6.5], "snap": false, "frame": "plate"})
    );
    assert_eq!(measure_body("m", [0.0; 3], [1.0; 3], true)["snap"], json!(true));
    // The phone's body, read out of its own source so a change there shows here.
    assert!(PHONE_WIRE.contains(r#"["base": ["model": modelId], "a": a, "b": b, "snap": snap, "frame": "plate"]"#));
}

#[test]
fn the_from_step_body_names_the_model_and_a_name_only_when_one_was_typed() {
    assert_eq!(from_step_body("m-step", ""), json!({"base": {"model": "m-step"}}));
    assert_eq!(from_step_body("m-step", "   "), json!({"base": {"model": "m-step"}}));
    assert_eq!(from_step_body("m-step", "  Bracket "), json!({"base": {"model": "m-step"}, "name": "Bracket"}));
    assert!(PHONE_WIRE.contains(r#"var b: [String: Any] = ["base": ["model": modelId]]"#));
}

#[test]
fn the_measurement_is_said_in_the_phones_words() {
    let v = measure_view(&json!({"distance_mm": 12.345, "dx_mm": 1.0, "dy_mm": -2.04, "dz_mm": 3.96, "snapped": null})).unwrap();
    assert_eq!(v.distance, "12.3 mm");
    assert_eq!(v.axes, "x +1.0 · y \u{2212}2.0 · z +4.0 mm");
    assert_eq!(v.snapped_note, None, "null snapped means the points were used as given");
    let s = measure_view(&json!({"distance_mm": 0.0, "snapped": {"a": {"point": [0, 0, 0]}, "b": {"point": [1, 0, 0]}}})).unwrap();
    assert_eq!(s.snapped_note.as_deref(), Some("Both points moved to the nearest corner."));
    assert_eq!(s.axes, "x +0.0 · y +0.0 · z +0.0 mm", "a missing axis reads as nothing, as the phone decodes it");
    // The phone's sentences, read out of its source.
    assert!(PHONE_CANVAS.contains(r#"Text("Both points moved to the nearest corner.")"#));
    assert!(PHONE_CANVAS.contains(r#"(v >= 0 ? "+" : "−")"#));
    assert!(PHONE_CANVAS.contains(r#""x \(signed(m.dxMm)) · y \(signed(m.dyMm)) · z \(signed(m.dzMm)) mm""#));
}

#[test]
fn an_answer_with_no_distance_is_an_error_and_not_a_zero() {
    let e = measure_view(&json!({"dx_mm": 1.0})).unwrap_err();
    assert!(e.contains("could not be read"), "{e}");
    assert!(measure_view(&json!("nope")).is_err());
    assert!(measure_view(&json!({"distance_mm": "far"})).is_err());
}

#[test]
fn the_step_sentences_are_the_phones() {
    assert!(PHONE_MODEL.contains(&format!("static let stepWords = \"{STEP_WORDS}\"")), "STEP_WORDS drifted from the phone");
    assert!(PHONE_MODEL.contains(&format!("stepError = \"{STEP_TOO_OLD}\"")));
    assert!(PHONE_MODEL.contains(&format!("measureError = \"{MEASURE_TOO_OLD}\"")));
    assert!(PHONE_MODEL.contains("Button(\"Make printable\")") || include_str!("../../../../PrinterPilot/Features/Make/ModelWorkView.swift").contains("Button(\"Make printable\")"));
    assert!(PHONE_CANVAS.contains(&format!("static let measureFirst = \"Now tap the second point.\"")));
    assert!(MEASURE_FIRST.starts_with("Now click"), "the desktop says click, not tap");
    assert!(PHONE_CANVAS.contains(&format!("Toggle(\"{SNAP_LABEL}\"")));
}

#[test]
fn no_word_says_tap_or_this_mac() {
    let w = serde_json::to_string(&words()).unwrap();
    assert!(!w.to_lowercase().contains(" tap"), "{w}");
    assert!(!w.contains("this Mac"), "{w}");
}

#[test]
fn a_too_old_hub_and_a_stopped_wait_are_told_apart() {
    let old = crate::hub::HUB_ROUTE_MISSING.to_string();
    assert_eq!(measure_failed(old.clone()), MEASURE_TOO_OLD);
    assert_eq!(step_failed(old), STEP_TOO_OLD);
    // A 404 with a sentence ("No such model.") is the hub's own words and passes through.
    assert_eq!(step_failed("No such model.".to_string()), "No such model.");
    assert_eq!(measure_failed("No such model.".to_string()), "No such model.");
    assert_eq!(step_failed(crate::hub::NO_ANSWER_IN_TIME.to_string()), STEP_NO_ANSWER, "a conversion may still finish");
    assert_eq!(measure_failed(crate::hub::NO_ANSWER_IN_TIME.to_string()), crate::hub::NO_ANSWER_IN_TIME, "a measure saves nothing");
}

// LAY FLAT on the Mac (the phone's ModelPick.layFlatStep): the face picked in the 3D view, as the plate point and outward
// normal the hub's `lay_flat` takes. MUTATION: send the scene normal unturned -> red.
#[test]
fn lay_flat_sends_the_picked_face_in_the_plate_frame() {
    // A face pointing straight down in the scene (Y up) points straight down on the plate (Z up).
    assert_eq!(scene_dir_to_plate([0.0, -1.0, 0.0], 0.0), [0.0, 0.0, -1.0]);
    // A side facing the camera (+Z in the scene) faces -Y on the plate.
    assert_eq!(scene_dir_to_plate([0.0, 0.0, 2.0], 0.0), [0.0, -1.0, 0.0]);
    let s = lay_flat_step([10.0, 5.0, -3.0], [0.0, 0.0, 1.0], [0.0, 0.0, 0.0], 0.0);
    assert_eq!(s, json!({"op": "lay_flat", "point": [10.0, 3.0, 5.0], "normal": [0.0, -1.0, 0.0]}));
    // A turned placement is undone for the direction too.
    let turned = scene_dir_to_plate([1.0, 0.0, 0.0], std::f64::consts::FRAC_PI_2);
    assert!((turned[0]).abs() < 1e-9 && (turned[1] + 1.0).abs() < 1e-9, "{turned:?}");
}
