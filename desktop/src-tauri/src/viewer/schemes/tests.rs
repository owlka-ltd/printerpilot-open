// The layer preview's colour schemes and its two-handled rail, tested without a screen. A port of the phone's
// `LayerPreviewOrcaModesTests`: the same rules, the same numbers. Each test names the change that makes it fail.
//
// SAMPLE DATA. `toolpaths_summary_scalars.json` and `toolpaths_window_scalars.json` are the hub's own replies
// (`toolpaths.summary` and `toolpaths.window(scalars=True)` on `hub/tests/fixtures/orca_sv08max_first4layers.gcode`, written by
// the hub code in this tree). The small inline summary is the very one the phone's tests decode.

use super::*;
use crate::viewer::{build_layers_view, build_window, decode_layer, decode_summary, pack, RunKind, Window, WireLayer, B64, TRAVEL_KEY};
use base64::Engine;
use serde_json::{json, Value};

const OLD_SUMMARY: &str = include_str!("../../../tests/fixtures/toolpaths_summary.json");
const OLD_WINDOW: &str = include_str!("../../../tests/fixtures/toolpaths_window.json");
const NEW_SUMMARY_REAL: &str = include_str!("../../../tests/fixtures/toolpaths_summary_scalars.json");
const NEW_WINDOW_REAL: &str = include_str!("../../../tests/fixtures/toolpaths_window_scalars.json");

/// The shape `toolpaths.summary` writes since hub #227, cut to two layers (the phone's `newSummaryJSON`).
const NEW_SUMMARY: &str = r##"
{"version":1,"source":{"kind":"path","name":"x.gcode"},"layer_count":2,"complete":true,
 "layers":[[0.2,0.2,12.5,3],[0.4,0.2,null,0]],"unit":0.01,"origin":[0,0],"bed":[0,0,100,100],"bounds":[10,10,20,20],
 "types":[{"name":"Outer wall","length_mm":10.0,"share":0.5,"moves":2},{"name":"Sparse infill","length_mm":10.0,"share":0.5,"moves":2}],
 "tools":[{"index":0,"colour":"#26A69A","length_mm":20.0}],"filament_colours":["#26A69A"],"has_travel":true,"moves":4,
 "features":["scalars"],
 "ranges":{"speed":[20.0,200.0],"fan":[0.0,100.0],"temp":[210.0,220.0],"flow":[1.5,15.0],"width":[0.42,0.45],"height":[0.2,0.2],"layer_time":[12.5,12.5]},
 "estimated_time_s":3725.0,"time_source":"orca_scaled"}
"##;

/// The phone's `newWindowJSON`: three runs (slow, fast, a travel move) sharing a three-row style table.
const NEW_WINDOW: &str = r##"
{"version":1,"from":1,"next":null,"layers":[{"n":1,"runs":[[0,0,0.45,2,0],[1,0,0.45,2,1],[-1,-1,null,2,2]],
 "points":"AAAAAOgDAAAAAOgD6APoAwAAAADoAwAA","styles":[[20.0,0,215.0,1.8],[200.0,100,215.0,18.0],[300.0,null,null,null]]}]}
"##;

fn summary_of(s: &str) -> Summary {
    decode_summary(&serde_json::from_str(s).unwrap()).unwrap()
}
fn new_summary() -> Summary {
    summary_of(NEW_SUMMARY)
}
fn layer_of(window: &str, i: usize) -> WireLayer {
    let w: Window = serde_json::from_str(window).unwrap();
    serde_json::from_value(w.layers[i].clone()).unwrap()
}
fn floats(b64: &str) -> Vec<f32> {
    B64.decode(b64).unwrap().chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect()
}

// ============================================================================ the wire, old and new

/// REVERT: drop `ranges` / `features` / `estimated_time_s` / `time_source` from `Summary` and these are None.
#[test]
fn a_new_summary_decodes_its_ranges_times_and_features() {
    let s = new_summary();
    assert!(s.has_scalars());
    let r = s.ranges.as_ref().unwrap();
    assert_eq!(r.speed, Some(vec![20.0, 200.0]));
    assert_eq!(r.layer_time, Some(vec![12.5, 12.5]), "layer_time, a snake-case key inside ranges");
    assert_eq!(r.temp, Some(vec![210.0, 220.0]));
    assert_eq!((s.estimated_time_s, s.time_source.as_deref()), (Some(3725.0), Some("orca_scaled")));
    assert_eq!((s.z(0), s.height(0), s.time(0)), (Some(0.2), Some(0.2), Some(12.5)), "Z and height stay in place in the longer row");
    assert_eq!(s.time(1), None, "a layer with no time says so");
    // The hub's own reply, not a hand-written one.
    let real = summary_of(NEW_SUMMARY_REAL);
    assert!(real.has_scalars());
    assert_eq!(real.ranges.as_ref().unwrap().speed, Some(vec![40.0, 180.0]));
    assert_eq!(real.time(0), Some(7444.7));
    assert_eq!(real.estimated_time_s, Some(9902.0));
}

/// An older hub (the sample fixture) still decodes, and says it has none of it.
#[test]
fn an_old_summary_still_decodes_and_has_no_scalars() {
    let s = summary_of(OLD_SUMMARY);
    assert!(!s.has_scalars());
    assert!(s.ranges.is_none());
    assert_eq!(s.time(0), None, "a two-field row has no time");
    assert_eq!(s.estimated_time_s, None);
}

/// REVERT: stop reading the fifth field of a run (or the layer's `styles`) and every style is None.
#[test]
fn a_new_window_carries_each_runs_style_and_an_old_one_does_not() {
    let s = new_summary();
    let l = layer_of(NEW_WINDOW, 0);
    assert_eq!(l.runs.iter().map(|r| r.style).collect::<Vec<_>>(), [Some(0), Some(1), Some(2)]);
    let d = decode_layer(&l, &s).unwrap();
    assert_eq!(d.runs[0].style, Some(RunStyle { speed: Some(20.0), fan: Some(0.0), temp: Some(215.0), flow: Some(1.8) }));
    assert_eq!(d.runs[1].style.unwrap().speed, Some(200.0));
    assert_eq!(d.runs[2].style, Some(RunStyle { speed: Some(300.0), ..Default::default() }), "travel has no fan, temperature or flow");
    let old = summary_of(OLD_SUMMARY);
    let w: Window = serde_json::from_str(OLD_WINDOW).unwrap();
    for v in &w.layers {
        let l: WireLayer = serde_json::from_value(v.clone()).unwrap();
        assert!(l.styles.is_none() && l.runs.iter().all(|r| r.style.is_none()));
        assert!(decode_layer(&l, &old).unwrap().runs.iter().all(|r| r.style.is_none()));
    }
    // The hub's six-field runs ([..., style, offset]) decode, the offset ignored.
    let real = layer_of(NEW_WINDOW_REAL, 0);
    assert!(real.runs.iter().all(|r| r.style.is_some()));
    assert!(decode_layer(&real, &summary_of(NEW_SUMMARY_REAL)).unwrap().runs.iter().all(|r| r.style.is_some()));
}

// ============================================================================ which schemes are offered

/// REVERT: offer every scheme unconditionally and the old hub gets seven made-up ones.
#[test]
fn schemes_are_offered_only_when_the_summary_carries_their_range() {
    use Colour::*;
    assert_eq!(Colour::available(&summary_of(OLD_SUMMARY)), [LineType, Filament], "an old hub: exactly as before");
    assert_eq!(Colour::available(&new_summary()), [LineType, Filament, Speed, Fan, Temperature, Flow, LayerHeight, LineWidth, LayerTime]);
    let mut s = new_summary();
    s.ranges.as_mut().unwrap().fan = None;
    s.ranges.as_mut().unwrap().layer_time = None;
    assert!(!Colour::available(&s).contains(&Fan), "no range, no scheme");
    assert!(!Colour::available(&s).contains(&LayerTime));
    s.features = None;
    assert_eq!(Colour::available(&s), [LineType, Filament, LayerHeight, LineWidth], "without `scalars` no run carries a speed, fan, temperature or flow");
    s.ranges.as_mut().unwrap().width = Some(vec![0.5, 0.4]);
    assert!(!Colour::available(&s).contains(&LineWidth), "a range upside down is not a range");
    s.ranges.as_mut().unwrap().height = Some(vec![0.2]);
    assert!(!Colour::available(&s).contains(&LayerHeight), "a range of one number is not a range");
    // No file colour for any tool: Filament is not offered, whatever else is.
    let mut bare = new_summary();
    bare.tools[0].colour = None;
    bare.filament_colours.clear();
    assert!(!Colour::available(&bare).contains(&Filament));
}

/// The old hub's picker is the old picker, and says nothing it cannot back.
#[test]
fn an_older_hub_keeps_todays_feature_colouring_and_nine_floats_a_segment() {
    let s = summary_of(OLD_SUMMARY);
    let v = build_layers_view("Cube", &s);
    assert_eq!(v.schemes.iter().map(|x| x.id.as_str()).collect::<Vec<_>>(), ["lineType", "filament"]);
    assert_eq!(v.stride, 9);
    assert!(!v.has_numbers);
    assert!(v.schemes.iter().all(|x| !x.scalar && x.gradient.is_none()));
    let w = build_window(&serde_json::from_str(OLD_WINDOW).unwrap(), &s, false, 0);
    assert_eq!(w.stride, 9);
    assert_eq!(floats(&w.segments).len(), w.segment_count * 9, "segments are the nine floats they always were");
    assert_eq!(v.line_type.len(), 8, "and the line-type legend is unchanged");
}

// ============================================================================ the scale

/// REVERT: an off-by-one in `band` (e.g. `t * 11`) moves the middle, or the top value falls off the end (12).
#[test]
fn bands_split_the_range_into_twelve_and_the_ends_land_in_the_end_bands() {
    let r = (20.0, 200.0);
    assert_eq!(band(20.0, r), 0);
    assert_eq!(band(200.0, r), 11, "the top value is in the top band, not a thirteenth");
    assert_eq!(band(110.0, r), 6, "the middle");
    assert_eq!(band(34.9, r), 0);
    assert_eq!(band(35.1, r), 1, "each band is 15 mm/s wide");
    assert_eq!(band(-5.0, r), 0, "below the range clamps");
    assert_eq!(band(900.0, r), 11, "above it clamps");
    assert_eq!(band(0.2, (0.2, 0.2)), 0, "every run the same: one band");
    assert_eq!(band(f64::NAN, r), 0);
    assert_eq!(band_hex(0), STOPS[0], "the lowest is dark blue");
    assert_eq!(band_hex(11), STOPS[8], "the highest is red");
    let all: std::collections::HashSet<String> = (0..12).map(band_hex).collect();
    assert_eq!(all.len(), 12, "twelve different colours");
    assert_eq!(band_label(0, r, Colour::Speed), "20 to 35 mm/s");
    assert_eq!(band_label(11, (0.0, 100.0), Colour::Fan), "92 to 100%");
    assert_eq!(band_label(0, (0.2, 0.2), Colour::LayerHeight), "0.20 mm");
    assert_eq!(key(0), 200);
    assert_eq!(band_of_key(211), Some(11));
    assert_eq!(band_of_key(212), None);
    assert_eq!(band_of_key(NO_VALUE), None, "not given in the file is not a step");
}

#[test]
fn numbers_are_read_at_the_precision_of_their_unit() {
    assert_eq!(Colour::Speed.text(120.4), "120 mm/s");
    assert_eq!(Colour::LayerHeight.text(0.2), "0.20 mm");
    assert_eq!(Colour::LineWidth.text(0.456), "0.46 mm");
    assert_eq!(Colour::Flow.text(12.46), "12.5 mm\u{00B3}/s");
    assert_eq!(Colour::Fan.text(95.0), "95%");
    assert_eq!(Colour::Temperature.text(215.0), "215 \u{00B0}C");
    assert_eq!(Colour::LayerTime.text(12.5), "12 s");
}

// ============================================================================ the picture, by number

fn packed_for(window: &str, s: &Summary, travel: bool) -> (Vec<f32>, usize) {
    let w: Window = serde_json::from_str(window).unwrap();
    let layers: Vec<_> = w.layers.iter().map(|v| decode_layer(&serde_json::from_value(v.clone()).unwrap(), s).unwrap()).collect();
    let p = pack(&layers, [0.0, 0.0], travel, s);
    let stride = stride(s);
    assert_eq!(p.floats.len() % stride, 0);
    (p.floats, stride)
}

/// REVERT: key every scheme by the feature (write the line-type key into the band fields) and the slow and fast runs share
/// one group and one colour.
#[test]
fn under_speed_a_slow_and_a_fast_run_go_to_different_bands_in_different_colours() {
    let s = new_summary();
    assert_eq!(stride(&s), 9 + 7, "nine base floats and one band key for each of the seven number schemes");
    let views = scheme_views(&s);
    let field = |id: &str| views.iter().find(|v| v.id == id).unwrap().field;
    assert_eq!((field("lineType"), field("filament"), field("speed"), field("flow"), field("layerTime")), (7, 8, 9, 12, 15));
    let (f, n) = packed_for(NEW_WINDOW, &s, false);
    let segs: Vec<&[f32]> = f.chunks_exact(n).collect();
    assert_eq!(segs.len(), 2, "two printing runs of one segment each; the travel move is not asked for");
    assert_eq!(segs[0][field("speed")], 200.0, "20 mm/s is the bottom of 20 to 200: band 0, key 200");
    assert_eq!(segs[1][field("speed")], 211.0, "200 mm/s is the top: band 11, key 211");
    assert_eq!(segs[0][field("fan")], 200.0);
    assert_eq!(segs[1][field("fan")], 211.0);
    assert_eq!(segs[0][field("temperature")], 206.0, "215 of 210 to 220 is the middle: band 6");
    assert_eq!(segs[1][field("flow")], 211.0, "18 is above the range's 15: clamps to the top band");
    assert_eq!(segs[0][field("lineWidth")], 211.0, "0.45 is the top of 0.42 to 0.45");
    assert_eq!(segs[0][field("layerHeight")], 200.0, "every layer the same height: one band");
    assert_eq!(segs[0][field("layerTime")], 200.0, "layer 1's own 12.5 s");
    assert_ne!(band_hex(0), band_hex(11));
    // The line-type and filament keys are untouched by the new fields.
    assert_eq!((segs[0][7], segs[1][7]), (0.0, 1.0));
    assert_eq!((segs[0][8], segs[0][8]), (100.0, 100.0));
}

/// REVERT: give a run with no number the lowest band and a missing speed is drawn as slow.
#[test]
fn a_run_the_file_gives_no_number_for_is_its_own_group_never_a_guessed_band() {
    let s = new_summary();
    let mut l = layer_of(NEW_WINDOW, 0);
    l.styles = None;
    l.runs.iter_mut().for_each(|r| r.style = None);
    let d = decode_layer(&l, &s).unwrap();
    let p = pack(&[d], [0.0, 0.0], false, &s);
    let n = stride(&s);
    let speed = p.floats.chunks_exact(n).map(|c| c[9]).collect::<Vec<_>>();
    assert_eq!(speed, [NO_VALUE as f32, NO_VALUE as f32]);
    // Width and height come from elsewhere in the reply, so they still have a number.
    assert!(p.floats.chunks_exact(n).all(|c| band_of_key(c[14] as i64).is_some()));
    // The legend has a row for them, in the neutral colour.
    let g = scheme_views(&s).into_iter().find(|v| v.id == "speed").unwrap().gradient.unwrap();
    assert_eq!((g.no_value.key, g.no_value.title.as_str(), g.no_value.hex.as_str()), (NO_VALUE, "Not given in the file", UNRECOGNISED_HEX));
}

/// Travel and wipe keep their own keys under every scheme, so their legend rows isolate under every scheme.
#[test]
fn travel_keeps_its_own_key_under_every_scheme() {
    let s = new_summary();
    let (f, n) = packed_for(NEW_WINDOW, &s, true);
    let travel: Vec<&[f32]> = f.chunks_exact(n).filter(|c| c[7] == TRAVEL_KEY as f32).collect();
    assert_eq!(travel.len(), 1);
    assert!(travel[0][9..].iter().all(|k| *k == TRAVEL_KEY as f32));
}

/// With the hub's own reply: bands are in range, and every number scheme the summary offers has a field.
#[test]
fn the_hubs_own_window_packs_into_bands_inside_the_scale() {
    let s = summary_of(NEW_SUMMARY_REAL);
    let (f, n) = packed_for(NEW_WINDOW_REAL, &s, false);
    assert_eq!(n, 9 + Colour::scalars(&s).len());
    assert!(f.len() / n > 1000);
    for seg in f.chunks_exact(n) {
        for k in &seg[9..] {
            assert!(band_of_key(*k as i64).is_some() || *k == NO_VALUE as f32, "{k}");
        }
    }
    // Layer 1 prints at 40 to 65 mm/s and layer 2 at 93 to 127: the second layer is at the fast end of 40 to 180.
    let speed = scheme_views(&s).iter().find(|v| v.id == "speed").unwrap().field;
    let w = build_window(&serde_json::from_str(NEW_WINDOW_REAL).unwrap(), &s, false, 0);
    assert_eq!(w.stride, n);
    let starts = &w.layer_starts;
    let band_at = |layer_idx: usize| band_of_key(f[starts[layer_idx][1] as usize * n + speed] as i64).unwrap();
    assert!(band_at(1) > band_at(0), "layer 2 is faster than layer 1");
    assert!(w.notes.is_empty());
}

// ============================================================================ the legend

#[test]
fn a_number_scheme_has_twelve_rows_highest_first_a_scale_and_the_phones_words() {
    let s = new_summary();
    let v = scheme_views(&s);
    let speed = v.iter().find(|x| x.id == "speed").unwrap();
    assert_eq!(speed.heading, "SPEED \u{00B7} MM/S");
    assert_eq!(speed.rows.len(), 12);
    assert_eq!(speed.rows[0].key, key(11), "highest first, as Orca lists them");
    assert_eq!(speed.rows[0].title, "185 to 200 mm/s");
    assert_eq!(speed.rows[11].title, "20 to 35 mm/s");
    assert_eq!(speed.rows[11].hex, STOPS[0]);
    assert!(speed.only_drawn && speed.scalar);
    let g = speed.gradient.as_ref().unwrap();
    assert_eq!((g.low.as_str(), g.high.as_str()), ("20 mm/s", "200 mm/s"));
    assert_eq!(g.bar_label, "From 20 mm/s in dark blue to 200 mm/s in red");
    assert_eq!(g.stops.len(), 9);
    assert!(speed.footer.starts_with("The scale runs from the lowest to the highest speed in the whole print."));
    let time = v.iter().find(|x| x.id == "layerTime").unwrap();
    assert!(time.footer.contains("Each layer is coloured by how long it takes."));
    assert_eq!(time.rows[0].title, "12 s", "a scale with no width is one value");
    let lt = v.iter().find(|x| x.id == "lineType").unwrap();
    assert_eq!(lt.heading, "LINE TYPE \u{00B7} WHOLE PRINT");
    assert!(!lt.only_drawn && lt.gradient.is_none() && lt.rows.len() == 2);
    assert!(lt.footer.contains("Tap a line type to see only that"));
    let fi = v.iter().find(|x| x.id == "filament").unwrap();
    assert!(fi.footer.contains("Tap a filament to see only that"));
    assert_eq!(fi.rows[0].title, "Filament 1");
    assert_eq!(v.iter().map(|x| x.title.as_str()).collect::<Vec<_>>(), [
        "Line type", "Filament", "Speed", "Fan", "Temperature", "Volumetric flow", "Layer height", "Line width", "Layer time"
    ]);
}

// ============================================================================ the rail

/// REVERT: leave the low handle where it is whatever the top one does, and the bottom handle ends up above the top one.
#[test]
fn the_two_handles_cannot_cross_and_this_layer_only_ties_them() {
    assert_eq!(rail_state(1, 120, false, 120), (1, 120), "opens on the whole print");
    assert_eq!(rail_state(10, 20, false, 120), (10, 20));
    assert_eq!(rail_state(50, 20, false, 120), (20, 20), "the bottom handle stops at the top one");
    assert_eq!(rail_state(20, 5, false, 120), (5, 5), "moving the top handle below it pushes it down");
    assert_eq!(rail_state(5, 30, true, 120), (30, 30), "this layer only: the bottom handle follows");
    assert_eq!(rail_state(0, 999, false, 120), (1, 120), "out of range is clamped");
    assert_eq!(rail_state(-4, -4, false, 120), (1, 1));
    assert_eq!(rail_state(1, 1, false, 0), (1, 1), "no layers is still a handle on layer 1, not a crash");
}

/// REVERT: leave the cut at "none" whatever the bottom handle says, and the band cannot be shown.
#[test]
fn the_bottom_handle_cuts_just_above_the_layer_under_it() {
    let s = summary_of(NEW_SUMMARY_REAL);
    assert_eq!(low_clip_z(1, &s), None, "layer 1: nothing cut from below");
    let z = low_clip_z(3, &s).unwrap();
    assert!((z - 0.451).abs() < 1e-9, "just above layer 2's top (0.45), so layer 3 is kept: {z}");
    // A layer under it with no Z of its own: the highest Z known below.
    let mut gap = s.clone();
    gap.layers[1] = vec![None, None];
    assert!((low_clip_z(3, &gap).unwrap() - 0.251).abs() < 1e-9);
    let mut none = s.clone();
    none.layers = vec![vec![None, None]; 4];
    assert_eq!(low_clip_z(3, &none), None, "no Z known below: nothing is cut");
}

#[test]
fn the_rail_says_where_the_handles_are_in_words() {
    let s = summary_of(NEW_SUMMARY_REAL);
    let r = rail(&s, 1, 4, false);
    assert_eq!((r.low, r.layer), (1, 4));
    assert_eq!(r.sentence, "Layer 4 of 4 \u{00B7} Z 0.85 mm \u{00B7} 0.20 mm thick");
    assert!(r.band.is_none() && r.clip_low.is_none());
    let b = rail(&s, 2, 4, false);
    assert_eq!(b.band.as_deref(), Some("Showing layers 2 to 4. Drag the lower handle down to see the layers below."));
    assert!(b.clip_low.is_some());
    assert!(rail(&s, 4, 4, false).band.is_none(), "one layer is not a band");
    let one = rail(&s, 1, 3, true);
    assert_eq!((one.low, one.layer, one.single), (3, 3, true));
    assert_eq!(one.only_label, "This layer only");
    assert_eq!(one.low_label, "Lowest layer shown: 3");
    assert!(rail(&s, 9, 99, false).layer == 4, "a layer the print does not have is the last one");
}

// ============================================================================ the time readout

#[test]
fn durations_are_said_the_way_a_person_says_them() {
    assert_eq!(duration(250.0), "about 4 min 10 s");
    assert_eq!(duration(11_520.0), "about 3 h 12 min");
    assert_eq!(duration(45.0), "about 45 s");
    assert_eq!(duration(120.0), "about 2 min");
    assert_eq!(duration(7200.0), "about 2 h");
    assert_eq!(duration(0.2), "about 1 s");
}

/// REVERT: sum the band whatever the bottom handle says, or drop the caveat.
#[test]
fn the_time_readout_says_the_layer_and_the_print_and_the_caveat() {
    let mut three: Value = serde_json::from_str(NEW_SUMMARY).unwrap();
    three["layer_count"] = json!(3);
    three["layers"] = json!([[0.2, 0.2, 12.5, 3], [0.4, 0.2, 20.0, 0], [0.6, 0.2, 30.0, 0]]);
    let three = decode_summary(&three).unwrap();
    assert!(time_sentence(2, 3, &three).unwrap().starts_with("Layers 2 to 3 take about 50 s."), "a raised bottom handle: the band's total");
    assert!(time_sentence(1, 3, &three).unwrap().starts_with("This layer takes about 30 s."));
    let mut s = new_summary();
    assert_eq!(time_sentence(1, 1, &s).unwrap(), "This layer takes about 13 s. The whole print takes about 1 h 2 min.");
    s.time_source = Some("feedrate".into());
    assert!(time_sentence(1, 2, &s).unwrap().starts_with("The whole print"), "layer 2 has no time, so only the whole print");
    assert!(time_sentence(1, 1, &s).unwrap().ends_with("usually takes longer."), "the scale caveat");
    assert_eq!(time_sentence(1, 1, &summary_of(OLD_SUMMARY)), None, "no times: nothing said");
}

#[test]
fn a_decoded_layer_keeps_the_kinds_it_had() {
    let d = decode_layer(&layer_of(NEW_WINDOW, 0), &new_summary()).unwrap();
    assert_eq!(d.runs.iter().map(|r| r.kind.clone()).collect::<Vec<_>>(), [RunKind::Feature(0), RunKind::Feature(1), RunKind::Travel]);
}
