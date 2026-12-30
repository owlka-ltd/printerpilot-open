// The viewer's decisions, tested without a screen.
//
// SAMPLE DATA. The three fixtures are the hub's own replies, and were checked byte-for-byte against the hub in this tree
// when they were copied in (`build_preview` on `hub/tests/fixtures/makerworld_h2c_reduced.3mf`, `toolpaths.summary` and
// `toolpaths.window` on `orca_sv08max_first4layers.gcode`). The model and the first window are the very payloads the
// phone's `ModelPreview3MFTests` and `LayerPreviewTests` decode, so the two apps are pinned to one contract.

use super::*;
use serde_json::json;

const MODEL: &str = include_str!("../../tests/fixtures/model_preview_wire.json");
const SUMMARY: &str = include_str!("../../tests/fixtures/toolpaths_summary.json");
const WINDOW: &str = include_str!("../../tests/fixtures/toolpaths_window.json");
const WINDOW_TRAVEL: &str = include_str!("../../tests/fixtures/toolpaths_window_travel.json");

fn model() -> Value {
    serde_json::from_str(MODEL).unwrap()
}
fn summary() -> Summary {
    decode_summary(&serde_json::from_str(SUMMARY).unwrap()).unwrap()
}
fn window() -> Window {
    serde_json::from_str(WINDOW).unwrap()
}
fn wire_layer(v: &Value) -> WireLayer {
    serde_json::from_value(v.clone()).unwrap()
}
fn approx(a: f32, b: f32, tol: f32) -> bool {
    (a - b).abs() <= tol
}

// ============================================================================ the model: the hub's real reply

/// REVERT: drop the snake-case field names (or require a field an older hub leaves out) and this fails to decode.
#[test]
fn the_hubs_own_model_reply_decodes_into_two_coloured_parts() {
    let m = check_model(&model()).expect("decodes");
    assert_eq!(m.parts.len(), 2);
    assert_eq!(m.left_out, 0);
    assert_eq!(m.parts.iter().map(|p| p.hex.as_str()).collect::<Vec<_>>(), ["#FFFFFF", "#000000"]);
    assert_eq!(m.parts.iter().map(|p| p.triangle_count).sum::<usize>(), 12);
    assert_eq!(m.colours_needed, 2);
    assert_eq!(m.parts[0].label, "Part 1 (#FFFFFF)");
    // The hub's buffers are passed on unchanged once checked.
    assert_eq!(m.parts[0].vertices, model()["parts"][0]["vertices"].as_str().unwrap());
    let e = m.extent.expect("the hub's bounds");
    assert_eq!((e.width, e.depth, e.height), (20.0, 20.0, 20.0));
    assert_eq!((e.min_x, e.min_y, e.min_z), (165.0, 160.0, 0.0));
}

/// REVERT: skip the index-range check and a part that indexes past its vertices is handed to WebGL.
#[test]
fn a_part_that_does_not_add_up_is_left_out_and_counted_never_drawn_as_garbage() {
    let mut v = model();
    // Shorten the second part's vertex buffer by one vertex (12 bytes = 16 base64 chars).
    let verts = v["parts"][1]["vertices"].as_str().unwrap().to_string();
    v["parts"][1]["vertices"] = json!(verts[..verts.len() - 16]);
    let m = check_model(&v).unwrap();
    assert_eq!(m.parts.len(), 1);
    assert_eq!(left_out_words(m.left_out).unwrap(), "1 part of this model couldn't be read and is left out.");
    assert_eq!(m.parts[0].label, "Whole model", "one part left is the whole of what is drawn");
    // An index past the last vertex.
    let mut bad = model();
    let mut idx = vec![0u8; 6 * 12];
    idx[0..4].copy_from_slice(&99u32.to_le_bytes());
    bad["parts"][0]["indices"] = json!(B64.encode(&idx));
    assert_eq!(check_model(&bad).unwrap().left_out, 1);
    // Not base64, not finite, a missing field.
    let mut nan = model();
    let mut vb = B64.decode(nan["parts"][0]["vertices"].as_str().unwrap()).unwrap();
    vb[0..4].copy_from_slice(&f32::NAN.to_le_bytes());
    nan["parts"][0]["vertices"] = json!(B64.encode(&vb));
    assert_eq!(check_model(&nan).unwrap().left_out, 1);
    let mut junk = model();
    junk["parts"][0] = json!({"colour": "#FFFFFF"});
    assert_eq!(check_model(&junk).unwrap().left_out, 1);
}

#[test]
fn with_a_part_left_out_the_size_is_measured_from_what_is_drawn() {
    let mut v = model();
    v["parts"][1] = json!({"vertices": "###"});
    let m = check_model(&v).unwrap();
    assert!(m.extent.is_some());
    let mut no_bounds = model();
    no_bounds.as_object_mut().unwrap().remove("bounds");
    let e = check_model(&no_bounds).unwrap().extent.unwrap();
    assert!((e.width - 20.0).abs() < 1e-4 && (e.min_x - 165.0).abs() < 1e-4, "{e:?}");
}

#[test]
fn backwards_bounds_are_not_trusted_and_no_vertices_means_no_size() {
    let b = WireBounds { min: vec![10.0, 0.0, 0.0], max: vec![0.0, 5.0, 5.0] };
    assert_eq!(extent_of(Some(&b), &[]), None);
    let ok = WireBounds { min: vec![0.0, 0.0, 0.0], max: vec![1.0, 2.0, 3.0] };
    assert_eq!(extent_of(Some(&ok), &[]).unwrap().height, 3.0);
}

#[test]
fn a_reply_with_nothing_drawable_is_a_sentence_and_not_a_blank_canvas() {
    let v = build_model_view("Empty", &json!({"coloured": false, "colours": [], "triangle_count": 0, "parts": []}), &[], None).unwrap();
    assert_eq!(v.problem.as_deref(), Some(NOTHING_DRAWABLE));
    assert_eq!(v.stage.bed_note.as_deref(), Some(NO_PRINTER));
    let e = build_model_view("x", &json!("not a model"), &[], None).unwrap_err();
    assert!(e.starts_with("The hub's model could not be read"), "{e}");
}

#[test]
fn colours_are_normalised_and_a_plain_part_gets_the_plain_material() {
    assert_eq!(normalise_hex(Some("ff8800")).as_deref(), Some("#FF8800"));
    assert_eq!(normalise_hex(Some("#ff8800cc")).as_deref(), Some("#FF8800"));
    assert_eq!(normalise_hex(Some("red")), None);
    let mut v = model();
    v["parts"][0]["colour"] = Value::Null;
    v["coloured"] = json!(false);
    let m = check_model(&v).unwrap();
    assert_eq!(m.parts[0].hex, PLAIN_HEX);
    assert_eq!(m.colours_needed, 1);
}

#[test]
fn a_simplified_model_says_so_with_the_real_counts() {
    assert_eq!(
        simplified_model(12_000, Some(900_000)).unwrap(),
        "Simplified preview: showing 12,000 of 900,000 triangles. Full detail is kept for printing."
    );
    assert_eq!(simplified_model(12, Some(12)), None);
    assert_eq!(simplified_model(12, None), None);
}

// ============================================================================ the plate and the fit

#[test]
fn a_bed_is_only_drawn_from_a_real_size_and_says_who_said_so() {
    let p = plate_from_bed(&json!({"known": true, "width": 256.0, "depth": 256.0, "source": "printer"})).unwrap();
    assert_eq!(p.sentence, "Bed 256 \u{00D7} 256 mm, as the printer reports it.");
    let c = plate_from_bed(&json!({"known": true, "width": 270.5, "depth": 270, "source": "catalogue"})).unwrap();
    assert_eq!(c.sentence, "Bed 270.5 \u{00D7} 270 mm, from OrcaSlicer's profile for this printer.");
    for bad in [
        json!({"known": false, "width": null, "depth": null, "source": "unknown", "reason": "This printer's bed size isn't recorded yet, so the plate can't be drawn to scale."}),
        json!({"known": true, "width": 0, "depth": 256}),
        json!({"known": true, "width": 9000, "depth": 256}),
        json!({"known": true, "width": -5, "depth": -5}),
        json!({}),
    ] {
        let why = plate_from_bed(&bad).unwrap_err();
        assert!(why.contains("can't be drawn to scale"), "{bad}: {why}");
    }
}

#[test]
fn the_fit_decision_and_its_sentences() {
    let p = plate(256.0, 256.0, PlateSource::Printer);
    let e = |w, d| Extent { width: w, depth: d, height: 10.0, min_x: 0.0, min_y: 0.0, min_z: 0.0 };
    assert_eq!(fit(Some(&e(256.4, 100.0)), Some(&p)), Fit::Fits, "within half a millimetre is a fit");
    let wide = plate(350.0, 250.0, PlateSource::Catalogue);
    assert_eq!(fit(Some(&e(200.0, 300.0)), Some(&wide)), Fit::FitsTurned);
    assert_eq!(fit_sentence(Fit::FitsTurned, Some(&wide)).unwrap(), "Shown turned a quarter turn so it fits the bed.");
    let big = fit(Some(&e(300.2, 290.0)), Some(&p));
    assert_eq!(fit_sentence(big, Some(&p)).unwrap(), "This model is 300 \u{00D7} 290 mm, which does not fit a 256 \u{00D7} 256 mm bed.");
    assert_eq!(fit(None, Some(&p)), Fit::Unknown);
    assert_eq!(fit(Some(&e(1.0, 1.0)), None), Fit::Unknown);
    // The stage turns it and rims the plate red.
    let s = stage(Some("u1".into()), Ok(p.clone()), Some(&e(300.0, 290.0)), None);
    assert!(s.plate.unwrap().too_big);
    let t = stage(Some("x".into()), Ok(wide), Some(&e(200.0, 300.0)), None);
    assert!((t.placement.turn - std::f64::consts::FRAC_PI_2).abs() < 1e-9);
}

/// The model's footprint is centred on the plate and its lowest point rests ON it.
#[test]
fn the_model_is_centred_on_the_plate_and_resting_on_it() {
    let m = check_model(&model()).unwrap();
    let pl = placement(m.extent.as_ref(), Fit::Fits);
    // File (x, y, z) -> scene (x, z, -y) + holder. The cube spans x 165..185, y 160..180, z 0..20.
    assert_eq!(pl.holder, [-175.0, 0.0, 170.0]);
    let scene = |x: f64, y: f64, z: f64| [x + pl.holder[0], z + pl.holder[1], -y + pl.holder[2]];
    assert_eq!(scene(165.0, 160.0, 0.0), [-10.0, 0.0, 10.0]);
    assert_eq!(scene(185.0, 180.0, 20.0), [10.0, 20.0, -10.0]);
}

#[test]
fn the_printer_is_the_contexts_then_the_remembered_then_the_only_one_and_otherwise_none() {
    let p = |id: &str| PrinterInfo { id: id.into(), name: id.into(), slots: None, loaded: vec![] };
    let ps = [p("a"), p("b"), p("c")];
    assert_eq!(initial_printer(Some("c"), Some("b"), &ps).as_deref(), Some("c"));
    assert_eq!(initial_printer(None, Some("b"), &ps).as_deref(), Some("b"));
    assert_eq!(initial_printer(Some("gone"), Some("gone too"), &ps), None, "stale ids are not used, nothing is guessed");
    assert_eq!(initial_printer(None, None, &ps), None);
    assert_eq!(initial_printer(None, None, &ps[..1]).as_deref(), Some("a"));
    assert_eq!(initial_printer(None, None, &[]), None);
}

#[test]
fn a_multi_colour_model_on_a_single_colour_printer_says_so_and_capable_printers_come_first() {
    let raw = json!([
        {"id": "sv08", "name": "SV08", "materials": [{"slot": "0"}]},
        {"id": "a1", "name": "A1"},
        {"id": "u1", "name": "U1", "materials": [{}, {}, {}, {}]}
    ]);
    let ps = printer_infos(&raw);
    assert_eq!(ps[1].slots, None, "no slots reported is not known, never one");
    assert_eq!(colour_sentence(6, &ps[0]).unwrap(), "This model uses 6 colours. The SV08 prints one.");
    assert_eq!(colour_sentence(6, &ps[2]).unwrap(), "This model uses 6 colours. The U1 prints 4.");
    assert_eq!(colour_sentence(4, &ps[2]), None);
    assert_eq!(colour_sentence(6, &ps[1]), None);
    let order: Vec<String> = printer_options(2, &ps).into_iter().map(|o| o.id).collect();
    assert_eq!(order, ["u1", "a1", "sv08"]);
}

// ============================================================================ the camera framing (pure)

#[test]
fn the_first_view_frames_the_whole_radius_from_the_front_and_above() {
    for r in [10.0_f32, 60.0, 400.0] {
        let c = Camera::framing(r);
        assert!(c.distance * (Camera::FIELD_OF_VIEW * std::f32::consts::PI / 360.0).sin() >= r);
        assert!(c.distance < r * 5.0);
        let p = c.position();
        assert!(p[1] > 0.0 && p[2] > 0.0, "looking down on the plate, from the front");
    }
}

#[test]
fn the_orbit_camera_matches_the_phones_arithmetic() {
    let c = Camera { target: [1.0, 2.0, 3.0], distance: 10.0, yaw: 0.0, pitch: 0.0 };
    assert_eq!(c.position(), [1.0, 2.0, 13.0], "yaw 0, pitch 0 looks from +Z");
    let mut o = Camera { target: [0.0; 3], distance: 100.0, yaw: 0.0, pitch: 0.5 };
    o.orbit(100.0, 0.0);
    assert!(o.position()[0] < 0.0, "drag right: the camera goes left so the model turns right");
    o.orbit(0.0, 1e6);
    assert_eq!(o.pitch, Camera::MAX_PITCH);
    o.orbit(0.0, -1e6);
    assert_eq!(o.pitch, Camera::MIN_PITCH);
    let range = Camera::distance_range(100.0);
    let mut z = Camera::framing(100.0);
    let d0 = z.distance;
    z.zoom(2.0, range);
    assert!(approx(z.distance, d0 / 2.0, 1e-3));
    let before = z.distance;
    for bad in [f32::NAN, 0.0, -2.0, f32::INFINITY] {
        z.zoom(bad, range);
    }
    assert_eq!(z.distance, before);
    let mut p = Camera { target: [0.0; 3], distance: 100.0, yaw: 0.0, pitch: 0.0 };
    p.pan(50.0, 0.0, 800.0);
    let expected = 2.0 * 100.0 * (Camera::FIELD_OF_VIEW * std::f32::consts::PI / 360.0).tan() / 800.0 * 50.0;
    assert!(approx(p.target[0], -expected, 1e-3), "{:?}", p.target);
}

/// THREE MODELS, THREE FRAMINGS. A 20 mm cube on a 350 mm bed must be big on screen and still on its bed; a part bigger
/// than the plate must be wholly in view; with no plate the model alone is framed.
#[test]
fn the_model_framing_for_a_small_part_a_big_part_and_no_plate() {
    let cube = check_model(&model()).unwrap().extent.unwrap();
    let bed = plate(350.0, 350.0, PlateSource::Catalogue);
    let (c, frame, scene) = model_framing(Some(&cube), Some(&bed));
    let plate_r = (350.0_f32 * 350.0 * 2.0).sqrt() / 2.0;
    assert!(frame < plate_r * 0.5, "a 20 mm cube is not framed as a whole 350 mm plate: frame {frame}");
    assert!(frame >= plate_r * 0.45 - 1e-3, "but enough of the plate is in view to see it is on it");
    assert!(approx(c.target[1], 10.0, 1e-3), "looking at the middle of the cube, not at the floor");
    assert!(approx(scene, plate_r, 1e-2));
    let v = camera_view(c, frame, scene);
    assert!(v.max_distance >= Camera::distance_range(plate_r * 0.5).1 * 0.99, "zooming out reaches the whole plate");
    assert!(v.min_polar > 0.0 && v.max_polar < std::f32::consts::PI, "never flips over either pole");
    assert!(v.max_polar > std::f32::consts::FRAC_PI_2, "and it can look from underneath the plate");

    let big = Extent { width: 300.0, depth: 300.0, height: 200.0, min_x: 0.0, min_y: 0.0, min_z: 0.0 };
    let small_bed = plate(256.0, 256.0, PlateSource::Printer);
    let (c2, frame2, _) = model_framing(Some(&big), Some(&small_bed));
    let r_big = (300.0_f32 * 300.0 * 2.0 + 200.0 * 200.0).sqrt() / 2.0;
    assert!(approx(frame2, r_big, 1e-2));
    assert!(c2.distance * (Camera::FIELD_OF_VIEW * std::f32::consts::PI / 360.0).sin() >= r_big, "the whole part is in view");

    let (c3, frame3, scene3) = model_framing(Some(&cube), None);
    assert!(approx(frame3, (1200.0_f32).sqrt() / 2.0, 1e-3));
    assert_eq!(frame3, scene3);
    assert!(c3.distance < 100.0);
}

// ============================================================================ the layer preview: the wire (ported from the phone)

/// Phone: `testTheHubsOwnSummaryDecodes`.
#[test]
fn the_hubs_own_summary_decodes() {
    let s = summary();
    assert_eq!(s.layer_count, 4);
    assert_eq!(s.layers.len(), 4);
    assert_eq!(s.z(0), Some(0.25));
    assert_eq!(s.height(1), Some(0.2));
    assert_eq!(s.bed.clone().unwrap(), vec![0.0, 0.0, 500.0, 500.0]);
    assert!(s.types.iter().any(|t| t.name.as_deref() == Some("Outer wall")), "the slicer's own spelling");
    assert_eq!(s.filament_colours[0], "#26A69A");
    assert_eq!(s.tools[0].index, Some(0));
    assert!(s.complete);
    assert_eq!(s.has_travel, Some(true));
}

/// Phone: `testTheHubsOwnWindowDecodesIncludingTheRunArrays`. REVERT: decode a run as a keyed object and this fails.
#[test]
fn the_hubs_own_window_decodes_including_the_run_arrays() {
    let w = window();
    let ns: Vec<usize> = w.layers.iter().map(|l| wire_layer(l).n).collect();
    assert_eq!(ns, [1, 2, 3, 4]);
    assert_eq!(w.next, None);
    let first = wire_layer(&w.layers[0]).runs[0].clone();
    assert_eq!(first.tool, 0);
    assert!((first.width.unwrap() - 0.5).abs() < 1e-9, "the skirt's own width");
    assert!(first.count > 2);
}

/// Phone: `testAReplyWithNullZHeightAndTypeStillDecodes`.
#[test]
fn a_reply_with_null_z_height_and_type_still_decodes() {
    let raw = json!({"layer_count":1,"layers":[[null,null]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,
        "types":[{"name":null,"length_mm":5.0,"share":1.0,"moves":1}],"tools":[{"index":null,"colour":null,"length_mm":5.0}],
        "filament_colours":[],"complete":true});
    let s = decode_summary(&raw).unwrap();
    assert_eq!(s.z(0), None);
    assert_eq!(s.height(0), None);
    assert_eq!(s.types[0].name, None);
    assert_eq!(s.bed, None);
}

/// Phone: `testRealPointsLandInsideTheBedTheFileDeclares`. REVERT: read big-endian or forget the origin.
#[test]
fn real_points_land_inside_the_bed_the_file_declares() {
    let s = summary();
    for l in window().layers.iter().map(wire_layer) {
        let d = decode_layer(&l, &s).unwrap_or_else(|| panic!("layer {} must decode", l.n));
        assert!(!d.runs.is_empty());
        for r in &d.runs {
            for p in &r.points {
                assert!((0.0..=500.0).contains(&p[0]) && (0.0..=500.0).contains(&p[1]), "{p:?} is off the 500 mm bed");
            }
        }
    }
    let l1 = decode_layer(&wire_layer(&window().layers[0]), &s).unwrap();
    assert_eq!((l1.z, l1.height), (Some(0.25), Some(0.25)));
    let skirt = l1
        .runs
        .iter()
        .find(|r| matches!(r.kind, RunKind::Feature(i) if s.types[i].name.as_deref() == Some("Skirt")))
        .unwrap();
    assert!(approx(skirt.points[0][0], 231.669, 0.02) && approx(skirt.points[0][1], 231.459, 0.02), "{:?}", skirt.points[0]);
}

/// Phone: `testALayerThatDoesNotAddUpIsLeftOutNotDrawnAsGarbage`.
#[test]
fn a_layer_that_does_not_add_up_is_left_out_not_drawn_as_garbage() {
    let s = summary();
    let good = wire_layer(&window().layers[0]);
    assert!(decode_layer(&good, &s).is_some());
    let short = WireLayer { points: good.points[..good.points.len() - 8].to_string(), ..good.clone() };
    assert!(decode_layer(&short, &s).is_none(), "fewer bytes than the runs claim");
    let not_b64 = WireLayer { points: "###".into(), ..good.clone() };
    assert!(decode_layer(&not_b64, &s).is_none());
    let eight = B64.encode([0u8; 8]);
    let bad_type = WireLayer { n: 1, runs: vec![Run { kind: 99, tool: 0, width: Some(0.4), count: 2, style: None }], points: eight.clone(), simplified: None, styles: None };
    assert!(decode_layer(&bad_type, &s).is_none(), "a type index the legend does not have");
    let past = WireLayer { n: 9, runs: vec![Run { kind: 0, tool: 0, width: Some(0.4), count: 2, style: None }], points: eight, simplified: None, styles: None };
    assert!(decode_layer(&past, &s).is_none(), "layer 9 of a 4-layer print");
    // In a window, the bad layer is counted and said; the good ones are drawn.
    let mut raw: Value = serde_json::from_str(WINDOW).unwrap();
    raw["layers"][2]["points"] = json!("###");
    let v = build_window(&raw, &s, false, 0);
    assert_eq!(v.notes, vec![unreadable(1)]);
    assert_eq!(v.layer_starts.iter().map(|l| l[0]).collect::<Vec<_>>(), [1, 2, 4]);
}

/// Phone: `testTravelAndWipeAreTheirOwnKindsAndNoToolIsNil`.
#[test]
fn travel_and_wipe_are_their_own_kinds_and_no_tool_is_none() {
    let s = summary();
    let l = WireLayer {
        n: 2,
        runs: vec![Run { kind: -1, tool: -1, width: None, count: 2, style: None }, Run { kind: -2, tool: 0, width: None, count: 2, style: None }],
        points: B64.encode([0u8; 16]),
        simplified: Some(true),
        styles: None,
    };
    let d = decode_layer(&l, &s).unwrap();
    assert_eq!(d.runs.iter().map(|r| r.kind.clone()).collect::<Vec<_>>(), [RunKind::Travel, RunKind::Wipe]);
    assert_eq!(d.runs[0].tool, None, "the G-code named no tool: it is not assumed to be tool 0");
    assert!(d.thinned);
}

// ============================================================================ feature names, colours, the legend (ported)

/// Phone: `testAMoveWithNoTypeIsUnknownAndNeverGuessedIntoACategory`.
#[test]
fn a_move_with_no_type_is_unknown_and_never_guessed_into_a_category() {
    let u = style(None);
    assert_eq!((u.title.as_str(), u.known, u.hex.as_str()), ("Unknown", false, UNKNOWN_HEX));
    for name in FEATURE_ORDER {
        assert_ne!(style(Some(name)).hex, UNKNOWN_HEX, "{name}");
    }
    let m = style(Some("Mystery fill"));
    assert_eq!((m.title.as_str(), m.known, m.hex.as_str()), ("Mystery fill", false, UNRECOGNISED_HEX));
    assert_ne!(UNRECOGNISED_HEX, UNKNOWN_HEX);
    assert!(style(Some("Internal Bridge")).known, "Orca 2.4.2 writes a capital B");
    assert_eq!(style(Some("Internal Bridge")).title, "Internal Bridge");
}

#[test]
fn every_known_feature_has_its_own_colour() {
    let hexes: Vec<String> = FEATURE_ORDER.iter().map(|n| style(Some(n)).hex).collect();
    let mut uniq = hexes.clone();
    uniq.sort();
    uniq.dedup();
    assert_eq!(uniq.len(), hexes.len());
}

/// Phone: `testTheLegendIsInOrcasOrderThenTheRestThenUnknown`.
#[test]
fn the_legend_is_in_orcas_order_then_the_rest_then_unknown() {
    let names = [Some("Top surface"), Some("Zebra"), None, Some("Outer wall"), Some("Sparse infill")];
    let rows: Vec<TypeRow> = names
        .iter()
        .enumerate()
        .map(|(i, n)| TypeRow { name: n.map(str::to_string), length_mm: (100 - i) as f64, share: 0.2, moves: 1 })
        .collect();
    let order: Vec<Option<&str>> = legend_order(&rows).into_iter().map(|i| rows[i].name.as_deref()).collect();
    assert_eq!(order, [Some("Outer wall"), Some("Sparse infill"), Some("Top surface"), Some("Zebra"), None]);
    // On the sample file: Orca's order, each row's own key (its index in the hub's list).
    let s = summary();
    let lt = line_type_rows(&s);
    assert_eq!(lt[0].title, "Outer wall");
    assert_eq!(lt[0].key, 5, "Outer wall is the hub's sixth type");
    assert_eq!(lt[0].length_text, "553 mm");
    assert_eq!(lt[0].share_text, "6.7%");
}

/// Phone: `testLengthAndShareWords`.
#[test]
fn length_and_share_words() {
    assert_eq!(length_text(952.0), "952 mm");
    assert_eq!(length_text(5470.0), "5.47 m");
    assert_eq!(share_text(0.191), "19.1%");
    assert_eq!(share_text(0.0004), "<0.1%");
    assert_eq!(share_text(0.0), "0%");
}

#[test]
fn the_filament_legend_uses_the_files_own_colours_and_only_offers_the_scheme_when_there_is_one() {
    let s = summary();
    let f = filament_rows(&s);
    assert_eq!(f.len(), 1);
    assert_eq!((f[0].key, f[0].title.as_str(), f[0].hex.as_str(), f[0].share_text.as_str()), (100, "Filament 1", "#26A69A", "100.0%"));
    assert_eq!(schemes(&s).len(), 2);
    let none = Summary { tools: vec![ToolRow { index: Some(0), colour: None, length_mm: 1.0, ..Default::default() }], filament_colours: vec![], ..s };
    assert_eq!(schemes(&none), vec![("lineType", "Line type")]);
    assert_eq!(filament_rows(&none)[0].hex, UNRECOGNISED_HEX, "no colour in the file: the neutral colour, never a guess");
}

/// Phone: `testTheGlobeLegendIsInGramsFromTheSlicersOwnFigures`. The U1 globe trinket's own `; filament used [g]` figures, as
/// the hub sends them. REVERT: show `length_text(t.length_mm)` again and the grams are gone.
#[test]
fn the_filament_legend_is_in_grams_with_the_total_in_the_footer() {
    let g = [(36.89, 11619.2), (125.51, 39529.8), (9.40, 2960.2), (19.19, 6043.7)];
    let s = Summary {
        tools: g.iter().enumerate().map(|(i, (g, mm))| ToolRow { index: Some(i as i64), colour: None, length_mm: *mm, grams: Some(*g), grams_estimated: Some(false) }).collect(),
        filament_colours: vec!["#39FF14".into(), "#8BD5EE".into(), "#E72F1D".into(), "#F4C032".into()],
        grams_total: Some(190.98),
        grams_estimated: Some(false),
        ..summary()
    };
    let f = filament_rows(&s);
    assert_eq!(f.iter().map(|r| r.length_text.as_str()).collect::<Vec<_>>(), ["37 g", "126 g", "9.4 g", "19 g"]);
    assert_eq!(f.iter().map(|r| r.share_text.as_str()).collect::<Vec<_>>(), ["19.3%", "65.7%", "4.9%", "10.0%"]);
    let v = schemes::scheme_views(&s);
    let fil = v.iter().find(|x| x.id == "filament").expect("filament offered");
    assert!(fil.footer.starts_with("191 g of filament in all. Weights and shares"), "{}", fil.footer);
    let light_heavy = Summary { tools: vec![ToolRow { index: Some(0), length_mm: 1000.0, grams: Some(10.0), ..Default::default() },
                                            ToolRow { index: Some(1), length_mm: 1000.0, grams: Some(30.0), ..Default::default() }], ..s.clone() };
    assert_eq!(filament_rows(&light_heavy).iter().map(|r| r.share_text.as_str()).collect::<Vec<_>>(), ["25.0%", "75.0%"], "by weight");
    let old = Summary { tools: vec![ToolRow { index: Some(0), length_mm: 336610.0, ..Default::default() }], grams_total: None, ..s };
    assert_eq!(filament_rows(&old)[0].length_text, "", "an old hub's nozzle path is not shown as filament");
    assert!(filament_total_text(&old).is_none());
}

// ============================================================================ the readout and the rail (ported)

/// Phone: `testTheReadoutIsOrcasLayerOverZAndAMissingZIsADashNeverZero`.
#[test]
fn the_readout_is_orcas_layer_over_z_and_a_missing_z_is_a_dash_never_zero() {
    assert_eq!(readout(286, Some(55.28)), ("286".into(), "55.28".into()));
    assert_eq!(readout(1, None).1, "\u{2014}");
    assert!(layer_sentence(3, 9, None, None).contains("height not in the file"));
    assert_eq!(layer_sentence(3, 9, Some(0.65), Some(0.2)), "Layer 3 of 9 \u{00B7} Z 0.65 mm \u{00B7} 0.20 mm thick");
}

/// Phone: `testATypedJumpMustBeALayerThePrintHas`.
#[test]
fn a_typed_jump_must_be_a_layer_the_print_has() {
    assert_eq!(jump("286", 400), Some(286));
    assert_eq!(jump(" 1 ", 400), Some(1));
    for bad in ["0", "401", "-3", "abc", "", "2.5"] {
        assert_eq!(jump(bad, 400), None, "{bad}");
    }
}

/// Phone: `testTheRailMapsEveryFractionToALayerAndBack`.
#[test]
fn the_rail_maps_every_fraction_to_a_layer_and_back() {
    assert_eq!(layer_for_fraction(0.0, 235), 1);
    assert_eq!(layer_for_fraction(1.0, 235), 235);
    assert_eq!(layer_for_fraction(-4.0, 235), 1);
    assert_eq!(layer_for_fraction(9.0, 235), 235);
    for n in [1, 2, 117, 234, 235] {
        assert_eq!(layer_for_fraction(fraction_for_layer(n, 235), 235), n);
    }
    assert_eq!(layer_for_fraction(0.5, 1), 1);
}

/// Phone: `testTheCutUsesTheChosenLayersZOrTheHighestKnownBelowIt`.
#[test]
fn the_cut_uses_the_chosen_layers_z_or_the_highest_known_below_it() {
    assert_eq!(clip_z(3, &summary()), Some(0.65));
    let s = Summary { layer_count: 3, layers: vec![vec![Some(0.2), Some(0.2)], vec![None, None], vec![None, None]], unit: 0.01, origin: vec![0.0, 0.0], ..Default::default() };
    assert_eq!(clip_z(3, &s), Some(0.2));
    let none = Summary { layer_count: 1, layers: vec![vec![None, None]], unit: 0.01, origin: vec![0.0, 0.0], ..Default::default() };
    assert_eq!(clip_z(1, &none), None, "no Z anywhere: no cut, not a cut at 0");
}

/// Phone: `testSimplifiedUsesTheModelViewersWords`.
#[test]
fn simplified_uses_the_model_viewers_words() {
    let thinned = Summary { simplified_from: Some(2_000_000), moves: Some(400_000), ..summary() };
    let s = simplified_layers(&thinned, false).unwrap();
    assert!(s.starts_with("Simplified preview: showing 400,000 of 2,000,000 moves."), "{s}");
    let m = simplified_model(10, Some(100)).unwrap();
    assert_eq!(&s[..28], &m[..28], "same opening words as the model viewer");
    assert_eq!(&s[s.len() - 29..], &m[m.len() - 29..], "same closing words");
    assert_eq!(simplified_layers(&summary(), false), None);
    assert!(simplified_layers(&summary(), true).is_some());
}

// ============================================================================ framing and segments

/// Phone: `LayerFraming.make` on the sample file: the bed's middle is the origin, the print is framed, not the plate.
#[test]
fn the_layer_framing_puts_the_beds_middle_at_the_origin_and_frames_the_print() {
    let f = layer_framing(&summary());
    assert_eq!(f.centre, [250.0, 250.0]);
    assert_eq!(f.plate.as_ref().unwrap().sentence, "Bed 500 \u{00D7} 500 mm, as the slice declares it.");
    assert!(f.model_radius < 60.0 && f.scene_radius > 350.0, "{} {}", f.model_radius, f.scene_radius);
    assert!(approx(f.model_centre[1], 0.425, 1e-4), "half the top layer's Z");
    let home = f.home();
    assert_eq!(home.target, f.model_centre);
    let no_bed = Summary { bed: None, ..summary() };
    let g = layer_framing(&no_bed);
    assert!(g.plate.is_none());
    assert_eq!(build_layers_view("x", &no_bed).bed_note.as_deref(), Some(NO_BED_IN_FILE));
}

/// REVERT: flip the sign of scene Z and the front of the print ends up at the back.
#[test]
fn segments_are_in_scene_coordinates_with_both_legend_keys_and_layers_in_order() {
    let s = summary();
    let v = build_window(&serde_json::from_str(WINDOW).unwrap(), &s, false, 0);
    assert!(v.segment_count > 1000, "{}", v.segment_count);
    assert_eq!(v.layer_starts.iter().map(|l| l[0]).collect::<Vec<_>>(), [1, 2, 3, 4]);
    assert_eq!(v.layer_starts[0][1], 0);
    assert!(v.layer_starts.windows(2).all(|w| w[0][1] < w[1][1]));
    assert_eq!(v.next, None);
    assert_eq!(v.loaded, 4);
    let bytes = B64.decode(&v.segments).unwrap();
    assert_eq!(bytes.len(), v.segment_count * SEGMENT_FLOATS * 4);
    let f: Vec<f32> = floats(&bytes).collect();
    let skirt_key = s.types.iter().position(|t| t.name.as_deref() == Some("Skirt")).unwrap() as f32;
    let first = &f[..SEGMENT_FLOATS];
    // The skirt starts at bed (231.669, 231.459): scene x = -18.331, scene z = +18.541 (in FRONT of the middle).
    assert!(approx(first[0], 231.669 - 250.0, 0.02) && approx(first[1], 250.0 - 231.459, 0.02), "{first:?}");
    assert_eq!((first[4], first[6]), (0.25, 0.25), "layer 1's Z and thickness");
    assert_eq!((first[7], first[8]), (skirt_key, 100.0), "the line-type key and the filament key");
    for seg in f.chunks_exact(SEGMENT_FLOATS) {
        assert!(seg[7] >= 0.0, "no travel without asking for it");
        assert!(seg.iter().all(|x| x.is_finite()));
    }
}

#[test]
fn travel_is_only_drawn_when_asked_for_and_a_next_window_is_followed() {
    let s = summary();
    let raw: Value = serde_json::from_str(WINDOW_TRAVEL).unwrap();
    let without = build_window(&raw, &s, false, 0);
    let with = build_window(&raw, &s, true, 0);
    assert!(with.segment_count > without.segment_count);
    let f: Vec<f32> = floats(&B64.decode(&with.segments).unwrap()).collect();
    assert!(f.chunks_exact(SEGMENT_FLOATS).any(|x| x[7] == TRAVEL_KEY as f32));
    assert!(f.chunks_exact(SEGMENT_FLOATS).any(|x| x[7] == WIPE_KEY as f32));
    assert_eq!(with.next, Some(3));
    assert_eq!(with.loading_text, "Loading layers: 2 of 4");
    // A `next` that does not move forward would ask for the same window for ever.
    let mut stuck = raw.clone();
    stuck["next"] = json!(1);
    assert_eq!(build_window(&stuck, &s, false, 2).next, None);
}

#[test]
fn a_layer_with_no_height_is_not_drawn_and_is_counted() {
    let mut s = summary();
    s.layers[1] = vec![None, None];
    let v = build_layers_view("x", &s);
    assert!(v.notes.contains(&no_heights(1)));
    assert_eq!(v.layers[1].bottom, "\u{2014}");
    let w = build_window(&serde_json::from_str(WINDOW).unwrap(), &s, false, 0);
    assert_eq!(w.layer_starts.iter().map(|l| l[0]).collect::<Vec<_>>(), [1, 3, 4]);
}

#[test]
fn the_layers_view_carries_every_layer_its_legend_and_its_words() {
    let v = build_layers_view("Benchy.gcode", &summary());
    assert_eq!(v.layer_count, 4);
    assert_eq!(v.layers[3].top, "4");
    assert_eq!(v.layers[3].bottom, "0.85");
    assert_eq!(v.line_type.len(), 8);
    assert!(v.has_travel);
    assert_eq!(v.schemes.len(), 2);
    assert!(v.notes.is_empty(), "nothing simplified, nothing missing: nothing said");
    let incomplete = Summary { complete: false, ..summary() };
    assert!(build_layers_view("x", &incomplete).notes.contains(&INCOMPLETE.to_string()));
}

// ============================================================================ a failure is a sentence

#[test]
fn a_failure_is_a_sentence() {
    // The hub's own words pass through.
    let e = HubError::Refused { status: 422, reason: "G-code is a list of printer moves, so there is no model in it to show.".into(), fix: Some("Open the original 3MF or STL to see the model.".into()), rejected: vec![], retry_after_s: None };
    assert_eq!(old_hub(e, OLD_HUB_MODEL).to_string(), "G-code is a list of printer moves, so there is no model in it to show. Open the original 3MF or STL to see the model.");
    // A wordless 404 is a hub that predates the route, and is said so.
    let bare = crate::hub::refusal(404, b"");
    assert_eq!(old_hub(bare, OLD_HUB_LAYERS).to_string(), OLD_HUB_LAYERS);
    // A worded 404 ("no longer keeps the model") keeps its words.
    let worded = crate::hub::refusal(404, br#"{"reason":"The hub no longer keeps the model behind this prepared file.","fix":"Open the original model from your Library to see it."}"#);
    assert!(old_hub(worded, OLD_HUB_MODEL).to_string().starts_with("The hub no longer keeps"));
    assert_eq!(stopped(60, "The hub is busy."), "Layers after 60 couldn't be loaded. The hub is busy.");
    assert!(decode_summary(&json!({"layer_count": 0, "unit": 0.01})).unwrap_err().contains("no layers"));
    let bad = build_window(&json!("garbage"), &summary(), false, 3);
    assert!(bad.problem.unwrap().starts_with("Layers after 3 couldn't be loaded."));
    for w in [NO_WEBGL, NOTHING_DRAWABLE, NO_PRINTER, CHOOSE_PRINTER, NO_BED_IN_FILE, NOTHING_TO_SHOW, QUEUE_NO_MODEL] {
        assert!(w.ends_with('.') || w.ends_with('?'), "{w}");
        assert!(w.split_whitespace().count() >= 5, "{w}");
    }
}

// ============================================================================ which file opens what, and the tools bar

fn lib() -> Vec<library_match::Item> {
    library_match::items(&json!({"items": [
        {"id": "m1", "name": "Benchy", "kind": "model", "path": "/lib/Benchy.3mf"},
        {"id": "m2", "name": "Owl Pip", "kind": "model", "path": "/lib/Owl_Pip.stl"},
        {"id": "p1", "name": "Plate", "kind": "project", "path": "/lib/Plate.3mf"},
        {"id": "b1", "name": "Bookmarked", "kind": "model", "bookmark": true, "path": "/lib/b.3mf"}
    ]}))
}

#[test]
fn a_model_file_opens_the_model_and_a_gcode_file_opens_its_layers_with_its_library_model() {
    let l = lib();
    let m = plan_open(&Source::Path { path: "/lib/Benchy.3mf".into(), name: "Benchy.3mf".into() }, None, Ok(&l), None);
    assert_eq!(m.first, "model");
    assert_eq!(m.model.unwrap().body(), json!({"path": "/lib/Benchy.3mf", "max_triangles": FULL_DETAIL_TRIANGLES}), "the Mac asks the hub for every triangle, not its 150,000 default");
    assert!(m.layers.is_none());
    assert_eq!(m.tools.slice_path.as_deref(), Some("/lib/Benchy.3mf"));
    assert_eq!(m.tools.cad_model_id.as_deref(), Some("m1"));
    assert!(m.tools.slicer_note.is_none() && m.tools.cad_note.is_none());

    let g = plan_open(&Source::Path { path: "/p/Benchy_SV08.gcode".into(), name: "Benchy.gcode".into() }, Some("sv08".into()), Ok(&l), None);
    assert_eq!(g.first, "layers");
    assert_eq!(g.layers.clone().unwrap().body(Some(1), true, false), json!({"path": "/p/Benchy_SV08.gcode", "from": 1, "travel": true, "parts": true, "wait": false}));
    assert_eq!(g.layers.unwrap().body(None, true, true), json!({"path": "/p/Benchy_SV08.gcode", "wait": false}), "the summary never carries a window, and always lets the hub read in the background");
    assert_eq!(g.model.unwrap().path.as_deref(), Some("/lib/Benchy.3mf"), "the one Library model of that name");
    assert_eq!(g.printer_id.as_deref(), Some("sv08"));

    let plain = plan_open(&Source::Path { path: "/p/notes.txt".into(), name: "notes.txt".into() }, None, Ok(&l), None);
    assert_eq!(plain.nothing.as_deref(), Some(NOTHING_TO_SHOW));
}

#[test]
fn sliced_gcode_never_opens_the_slicer_and_says_why_and_cad_says_when_it_cannot() {
    let l = lib();
    let s = plan_open(&Source::SliceJob { job: "j1".into(), name: "Benchy".into() }, None, Ok(&l), None);
    assert_eq!(s.layers.unwrap().body(Some(61), false, false), json!({"job": "j1", "from": 61, "parts": true, "wait": false}));
    assert_eq!(s.tools.slice_path, None);
    assert!(s.tools.slicer_note.unwrap().contains("already sliced"));
    assert_eq!(s.tools.slicer_label, "Slicer settings");
    assert_eq!(s.tools.cad_label, "CAD options");
    let outside = plan_open(&Source::Path { path: "/Downloads/Dragon.3mf".into(), name: "Dragon.3mf".into() }, None, Ok(&l), None);
    assert_eq!(outside.tools.slice_path.as_deref(), Some("/Downloads/Dragon.3mf"), "any model can be sliced");
    assert_eq!(outside.tools.cad_note.unwrap(), not_in_library_words("Dragon.3mf"));
    let broken = plan_open(&Source::Path { path: "/lib/Benchy.3mf".into(), name: "Benchy".into() }, None, Err("The hub could not read the Library."), None);
    assert!(broken.tools.cad_note.unwrap().contains("The hub could not read the Library."));
    assert!(is_sliced_file("x.GCODE") && is_sliced_file("x.bgcode") && !is_sliced_file("x.3mf"));
    assert!(!is_model("plate.gcode.3mf"), "a sliced 3MF holds G-code, not a model to preview");
}

#[test]
fn a_queued_file_opens_its_library_model_else_the_prepared_model_else_says_neither() {
    let l = lib();
    let src = Source::QueueEntry { entry: "q1".into() };
    let e = json!({"id": "q1", "name": "Owl_Pip.gcode", "target_printer": "u1", "adapt_job": "a9"});
    let v = plan_open(&src, None, Ok(&l), Some(&e));
    assert_eq!(v.model.unwrap().path.as_deref(), Some("/lib/Owl_Pip.stl"));
    assert_eq!(v.printer_id.as_deref(), Some("u1"));
    let e2 = json!({"id": "q1", "name": "Unknown.gcode", "prepared_for": {"printer_id": "sv08"}, "adapt_job": "a9"});
    let v2 = plan_open(&src, None, Ok(&l), Some(&e2));
    assert_eq!(v2.model.unwrap().body(), json!({"adapt_job": "a9", "max_triangles": FULL_DETAIL_TRIANGLES}));
    assert_eq!(v2.printer_id.as_deref(), Some("sv08"));
    let e3 = json!({"id": "q1", "name": "Unknown.gcode"});
    assert_eq!(plan_open(&src, None, Ok(&l), Some(&e3)).nothing.as_deref(), Some(QUEUE_NO_MODEL));
}

#[test]
fn a_queued_job_opens_on_its_own_layers_and_a_same_named_gcode_is_never_its_model() {
    // Mac UX sweep: the queued Slinky slipper matched the Library's Slinky slipper G-code, opened it as a model
    // ("there is no model in it to show") and offered no layers at all.
    let items = library_match::items(&json!({"items": [{"id": "1", "name": "Slinky slipper", "path": "/lib/Slinky_slipper_v2_SV08Max.gcode"}]}));
    let src = Source::QueueEntry { entry: "q1".into() };
    let e = json!({"id": "q1", "name": "Slinky slipper", "gcode_path": "/hub/queue/q1/Slinky_slipper_v2_SV08Max.gcode"});
    let v = plan_open(&src, None, Ok(&items), Some(&e));
    assert!(v.model.is_none(), "a G-code is not the model");
    let layers = v.layers.expect("a queued job has layers");
    assert_eq!(layers.path.as_deref(), Some("/hub/queue/q1/Slinky_slipper_v2_SV08Max.gcode"));
    assert_eq!(v.first, "layers");
    assert!(v.nothing.is_none());
    // The same for a Library G-code opened by path: its twin G-code is not offered as its model.
    let lib_src = Source::Path { path: "/lib/Slinky_slipper_v2_SV08Max.gcode".into(), name: "Slinky slipper".into() };
    assert!(plan_open(&lib_src, None, Ok(&items), None).model.is_none());
}

#[test]
fn a_name_links_to_exactly_one_library_model_or_to_nothing() {
    let items = library_match::items(&json!({"items": [
        {"id": "1", "name": "Benchy", "path": "/a.3mf"}, {"id": "2", "name": "benchy", "path": "/b.3mf"},
        {"id": "3", "name": "Owl", "kind": "project", "path": "/c.3mf"}, {"id": "4", "name": "Cat", "bookmark": true, "path": "/d.3mf"},
        {"id": "5", "name": "Dog"}
    ]}));
    assert_eq!(library_match::find("Benchy.gcode", &items), None, "two match: nothing");
    assert_eq!(library_match::find("Owl.gcode", &items), None);
    assert_eq!(library_match::find("Cat.gcode", &items), None);
    assert_eq!(library_match::find("Dog.gcode", &items), None);
    assert_eq!(library_match::key("Robin+Coloured_17cm.gcode.3mf"), "robincoloured17cm");
}

// ============================================================================ the route table proves reads only

#[test]
fn the_route_table_is_reads_only() {
    for (method, path, what) in ROUTES {
        assert!(method == "GET" || method == "POST", "{method} {path}");
        assert!(what.starts_with("read"), "{path} is not described as a read");
        assert!(!path.contains("command") && !path.contains("queue/") && !path.contains("slicer") && !path.contains("cad"), "{path}");
        if method == "POST" {
            assert!(path.starts_with("/v1/preview/"), "the only POSTs are the hub's preview reads: {path}");
        }
    }
    // The source of this file never names a write or a printer route.
    let me = include_str!("../viewer.rs");
    let ours = me.split("#[cfg(test)]").next().unwrap();
    for bad in ["\"PUT\"", "\"DELETE\"", "\"PATCH\"", ".command(", "/commands", "queue_add", "queue_start", "slicer_slice", "model_edit", "post_json"] {
        assert!(!ours.contains(bad), "viewer.rs mentions {bad}");
    }
    // Every hub call it makes is one of these routes.
    let hub = include_str!("../hub.rs");
    for needle in ["/v1/printers/{}/bed\"", "\"/v1/preview/model\"", "\"/v1/preview/toolpaths\""] {
        assert!(hub.contains(needle), "{needle}");
    }
    for call in ["h.printers_raw()", "h.bed_size(", "h.library()", "h.queue()", ".preview_model(", ".preview_toolpaths("] {
        assert!(ours.contains(call), "{call}");
    }
}

#[test]
fn every_viewer_command_is_registered_and_called_from_the_screens() {
    let lib = include_str!("../lib.rs");
    let api = include_str!("../../../src/api.ts");
    for (call, cmd) in [
        ("viewerOpen", "viewer_open"),
        ("viewerModel", "viewer_model"),
        ("viewerStage", "viewer_stage"),
        ("viewerColours", "viewer_colours"),
        ("viewerLayers", "viewer_layers"),
        ("viewerLayerWindow", "viewer_layer_window"),
        ("viewerJump", "viewer_jump"),
    ] {
        assert!(lib.contains(&format!("            {cmd}")), "{cmd} is not registered");
        assert!(api.contains(&format!("'{cmd}'")), "api.ts has no {cmd}");
        assert!(api.contains(&format!("{call}:")), "api.ts has no {call}");
    }
    let viewer = include_str!("../../../src/Viewer.tsx");
    for call in ["viewerOpen", "viewerModel", "viewerStage", "viewerColours", "viewerLayers", "viewerLayerWindow", "viewerJump"] {
        assert!(viewer.contains(&format!(".{call}(")), "Viewer.tsx never calls {call}");
    }
    // Opened from every desktop file view.
    for (file, text) in [
        ("Files.tsx", include_str!("../../../src/Files.tsx")),
        ("Models.tsx", include_str!("../../../src/Models.tsx")),
        ("Queue.tsx", include_str!("../../../src/Queue.tsx")),
        ("Slice.tsx", include_str!("../../../src/Slice.tsx")),
        ("Make.tsx", include_str!("../../../src/Make.tsx")),
    ] {
        assert!(text.contains("<ViewerSheet"), "{file} does not open the viewer");
    }
}

/// Make's prepared and sliced files offer the viewer: the model by the job that prepared it, the layers by the G-code
/// the hub wrote. REVERT: drop `view_layers` from `plan_view` and the sliced file has no layers to show.
#[test]
fn makes_prepared_and_sliced_files_offer_the_model_and_the_layers() {
    let ready = crate::make::read_result(&json!({"ok": true, "status": "ready", "printer_id": "u1",
        "gcode_path": "/data/out/Cube_U1.gcode", "adapted_path": "/data/adapt/Cube.3mf"}));
    assert_eq!(
        crate::make::sliced_gcode(&ready, "Cube"),
        Some(Source::Path { path: "/data/out/Cube_U1.gcode".into(), name: "Cube_U1.gcode".into() })
    );
    let mut sess = crate::make::Session::new("/lib/Cube.3mf", "Cube");
    sess.prepared_job = Some("a1".into());
    sess.sliced_job = Some("a2".into());
    let v = crate::make::plan_view(&sess, &ready);
    assert_eq!(v.view_model, Some(Source::AdaptJob { job: "a2".into(), name: "Cube".into() }));
    assert!(v.view_layers.is_some());
    assert_eq!(v.printer_id.as_deref(), Some("u1"));
    let prepared = crate::make::read_result(&json!({"ok": true, "status": "prepared", "adapted_path": "/data/adapt/Cube.3mf"}));
    let mut p = crate::make::Session::new("/lib/Cube.3mf", "Cube");
    p.prepared_job = Some("a1".into());
    let pv = crate::make::plan_view(&p, &prepared);
    assert_eq!(pv.view_model, Some(Source::AdaptJob { job: "a1".into(), name: "Cube".into() }));
    assert_eq!(pv.view_layers, None, "prepared is not sliced: no layers yet");
    let no_gcode = crate::make::read_result(&json!({"ok": true, "status": "ready", "gcode_path": "/data/out/Cube.3mf"}));
    assert_eq!(crate::make::sliced_gcode(&no_gcode, "Cube"), None);
}

/// Switching the colour scheme while layers are still loading must not be undone by the next window (review of #103:
/// the loop rebuilt every layer with the scheme captured when the load began). MUTATION: build with `scheme` in the loop.
#[test]
fn the_loading_loop_colours_each_window_with_the_scheme_shown_now() {
    let viewer = include_str!("../../../src/Viewer.tsx");
    let lp = viewer.find("while (from !== null && live)").expect("the window-by-window loading loop");
    let body = &viewer[lp..lp + viewer[lp..].find("const go = nextAsk(w)").expect("end of the loop body")];
    assert!(body.contains("const s = schemeNow.current") && body.contains("m.build(s.field"), "the loop must read the scheme shown now");
    assert!(!body.contains("m.build(scheme."), "the loop must not use the scheme captured when loading began");
    assert!(viewer.contains("schemeNow.current = scheme"), "the ref follows the scheme on every render");
}

// ============================================================================================ Handy-style colours
// Before any choice the viewer draws the file's own colours; a part with none takes the reel of a printer that reports exactly one.
mod handy_colours {
    use super::super::colours::*;
    use super::super::{build_model_view, printer_infos};
    use serde_json::json;

    fn file(cs: &[Option<&str>]) -> Vec<Option<String>> {
        cs.iter().map(|c| c.map(str::to_string)).collect()
    }

    /// The plan the screen gets for a printer whose slots report these colours (None = a slot with no colour).
    fn planned(slots: &[Option<&str>], cs: &[Option<&str>]) -> ColourPlan {
        let materials: Vec<_> = slots.iter().map(|h| json!({"type": "PLA", "colour_hex": h})).collect();
        let ps = printer_infos(&json!([{"id": "p", "name": "P", "materials": materials}]));
        plan(&file(cs), &ps, Some("p"))
    }

    // MUTATION: put `only` before the file's colour and drop its `slots` filter -> pink and blue are drawn in the first reel, red.
    #[test]
    fn a_several_slot_printer_keeps_the_files_own_colours_whatever_is_loaded() {
        let p = planned(&[Some("#DE4343"), Some("#4A0E14")], &[Some("#FF69B4"), Some("#1E6FD9")]);
        assert_eq!(p.defaults, file(&[Some("#FF69B4"), Some("#1E6FD9")]));
        assert_eq!(p.loaded.len(), 2, "the loaded filaments are still offered");
    }

    // MUTATION: filter on `loaded.len() == 1` instead of the reported slots -> the colourless part is drawn in the one known reel, red.
    #[test]
    fn several_slots_with_only_one_known_colour_keep_the_files_colours() {
        let p = planned(&[Some("#DE4343"), None, Some("junk")], &[Some("#FF69B4"), Some("#1E6FD9"), None]);
        assert_eq!(p.defaults, file(&[Some("#FF69B4"), Some("#1E6FD9"), None]));
        let same = planned(&[Some("#DE4343"), Some("#DE4343")], &[Some("#FF69B4")]);
        assert_eq!(same.defaults, file(&[Some("#FF69B4")]), "two slots of one colour are still two slots");
    }

    // Empty slots are not reported, so one reported reel may be a four-head printer with one reel in: the file's colours stay.
    // MUTATION: put `only` before the file's colour in `make_default` -> every part is green.
    #[test]
    fn the_one_reported_reel_is_only_for_parts_with_no_colour() {
        let p = planned(&[Some("#3A7D44")], &[Some("#FF0000"), Some("#0000FF"), None]);
        assert_eq!(p.defaults, file(&[Some("#FF0000"), Some("#0000FF"), Some("#3A7D44")]));
    }

    #[test]
    fn with_no_usable_colour_or_no_printer_the_files_own_colours_are_drawn() {
        assert_eq!(planned(&[None], &[Some("#ff0000"), None]).defaults, file(&[Some("#FF0000"), None]));
        assert_eq!(planned(&[], &[Some("#ff0000")]).defaults, file(&[Some("#FF0000")]));
        assert_eq!(plan(&file(&[Some("#ff0000")]), &[], None).defaults, file(&[Some("#FF0000")]));
    }

    #[test]
    fn a_colourless_part_stays_plain_when_several_filaments_are_loaded() {
        assert_eq!(planned(&[Some("#FFFFFF"), Some("#000000")], &[None]).defaults, file(&[None]));
    }

    #[test]
    fn the_printers_materials_are_read_from_the_hubs_fields_one_swatch_per_colour() {
        let ps = printer_infos(&json!([
            {"id": "u1", "name": "U1", "materials": [
                {"colour_hex": "#d81b1b", "type": "PLA", "name": "Red PLA"},
                {"colour_hex": "#D81B1B", "type": "PLA"},
                {"colour_hex": "1E4FD8FF", "type": "PETG"},
                {"type": "PLA"}
            ]}
        ]));
        assert_eq!(ps[0].loaded.iter().map(|s| (s.hex.as_str(), s.name.as_str())).collect::<Vec<_>>(), vec![("#D81B1B", "Red PLA"), ("#1E4FD8", "PETG")]);
    }

    #[test]
    fn the_library_is_the_other_printers_filaments_and_the_palette_is_sixteen() {
        let ps = printer_infos(&json!([
            {"id": "a", "name": "A1", "materials": [{"colour_hex": "#111111"}]},
            {"id": "b", "name": "SV08", "materials": [{"colour_hex": "#111111"}, {"colour_hex": "#222222", "name": "Teal"}]}
        ]));
        let p = plan(&file(&[Some("#111111")]), &ps, Some("a"));
        assert_eq!(p.loaded.len(), 1);
        assert_eq!(p.library, vec![Swatch { hex: "#222222".into(), name: "Teal (SV08)".into() }]);
        assert_eq!(p.palette.len(), 16);
    }

    #[test]
    fn the_model_view_carries_the_plan_for_the_chosen_printer() {
        let raw = super::model();
        let ps = printer_infos(&json!([{"id": "u1", "name": "U1", "materials": [{"colour_hex": "#FFFFFF"}]}]));
        let v = build_model_view("m", &raw, &ps, Some(("u1".into(), Err("x".into())))).unwrap();
        assert_eq!(v.colours.defaults.len(), v.parts.len());
        for (drawn, p) in v.colours.defaults.iter().zip(&v.parts) {
            assert_eq!(drawn.as_deref(), p.file_colour.as_deref().or(Some("#FFFFFF")), "the file's colour, or the one loaded reel for a part with none");
        }
        assert!(v.parts.iter().all(|p| p.file_colour.as_deref().map_or(true, |c| c.starts_with('#'))));
    }
}

/// A print's viewer source carries `plate` (which print's copies to ask the hub for). That field is read by the webview
/// alone, so the Rust side must keep accepting the source with it present and ignore it.
/// MUTANT: add `#[serde(deny_unknown_fields)]` to `Source`.
#[test]
fn a_path_source_with_a_plate_reference_still_deserialises() {
    let s: Source = serde_json::from_value(json!({
        "kind": "path", "path": "/lib/Dragon.3mf", "name": "Dragon",
        "plate": { "printerId": "u1", "file": "Dragon.gcode", "startedAt": "2026-10-22T10:00:00Z" }
    }))
    .unwrap();
    assert_eq!(s, Source::Path { path: "/lib/Dragon.3mf".into(), name: "Dragon".into() });
}

#[test]
fn a_bambu_print_file_opens_on_its_layers() {
    // Mac UX sweep: the A1's finished Dragon_egg_A1.gcode.3mf offered "See the layers" and the viewer said there was
    // nothing to show. The hub now reads the plate G-code inside it.
    assert!(is_gcode("/prints/Dragon_egg_A1.gcode.3mf") && !is_model("/prints/Dragon_egg_A1.gcode.3mf"));
    assert!(!is_gcode("/lib/Borealis_dragon.3mf"));
    let src = Source::Path { path: "/prints/Dragon_egg_A1.gcode.3mf".into(), name: "Dragon_egg_A1".into() };
    let v = plan_open(&src, None, Ok(&[]), None);
    assert_eq!(v.layers.and_then(|l| l.path).as_deref(), Some("/prints/Dragon_egg_A1.gcode.3mf"));
    assert_eq!(v.first, "layers");
}

/// The WIRE of a layer in parts, straight into `build_window`: a part that says `next_part` keeps `next` on its own layer and is
/// not loaded; the last part moves on. REVERT: ignore `next_part` and `loaded` reads 1 and `next_part` is None.
#[test]
fn a_part_reply_keeps_next_on_its_layer_and_the_layer_unloaded_until_the_last_part() {
    let s = summary();
    let mut raw: Value = serde_json::from_str(WINDOW).unwrap();
    let one = raw["layers"][0].clone();
    raw["layers"] = json!([one]);
    raw["next"] = json!(1);
    raw["next_part"] = json!(1);
    let v = build_window(&raw, &s, false, 0);
    assert_eq!((v.next, v.next_part, v.loaded), (Some(1), Some(1), 0));
    raw["next"] = json!(2);
    raw.as_object_mut().unwrap().remove("next_part");
    let last = build_window(&raw, &s, false, 0);
    assert_eq!((last.next, last.next_part, last.loaded), (Some(2), None, 1));
}

/// LOOK at the layers, for `desktop/scripts/render/render-layers.sh`: runs a replay folder of the hub's own replies
/// (`summary.json`, `window-<from>.json` or `window-<from>-<part>.json`) through the REAL `build_layers_view` and `build_window`,
/// asking the way the screen does (`next`, `next_part`), and writes what the screen would receive. Ignored: the suite never runs it.
#[test]
#[ignore]
fn dump_the_layers_for_the_render_check() {
    let dir = std::env::var("PP_REPLAY_DIR").expect("PP_REPLAY_DIR names a replay folder");
    let out = std::env::var("PP_RENDER_OUT").expect("PP_RENDER_OUT names the file to write");
    let read = |f: String| std::fs::read_to_string(format!("{dir}/{f}")).ok().map(|t| serde_json::from_str::<Value>(&t).unwrap());
    let s = decode_summary(&read("summary.json".into()).expect("summary.json")).unwrap();
    let view = build_layers_view("Layers", &s);
    let (mut from, mut part, mut loaded, mut windows) = (1usize, 0usize, 0usize, vec![]);
    loop {
        let raw = read(format!("window-{from}-{part}.json")).or_else(|| if part == 0 { read(format!("window-{from}.json")) } else { None }).expect("a window file");
        let w = build_window(&raw, &s, false, loaded);
        loaded = w.loaded;
        let go = w.next.map(|n| (n, w.next_part.unwrap_or(0)));
        windows.push(serde_json::to_value(&w).unwrap());
        match go {
            Some((n, p)) => (from, part) = (n, p),
            None => break,
        }
    }
    std::fs::write(out, serde_json::to_string(&json!({"view": view, "windows": windows})).unwrap()).unwrap();
}
