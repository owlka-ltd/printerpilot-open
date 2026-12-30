//! The Cameras screen's logic. The model tests are PORTS of the phone's `PlaybackModelTests`
//! (`PrinterPilotTests/PlaybackTests.swift`), same inputs and same expected numbers.
use super::*;
use serde_json::json;
use std::sync::{Arc, Mutex};

const T0: i64 = 1_790_000_000_000;

fn frame(i: i64, step_ms: i64, layer: Option<i64>) -> Frame {
    Frame { at: format!("f{i}"), at_ms: T0 + i * step_ms, layer, state: State::Printing }
}

/// The phone's fixture: `count` entries 5 s apart, layer = 2i + 1.
fn entries(count: i64) -> Vec<Frame> {
    (0..count).map(|i| frame(i, 5_000, Some(i * 2 + 1))).collect()
}

fn flag(secs: i64, layer: i64, kind: FlagKind, text: &str) -> Flag {
    Flag { at_ms: T0 + secs * 1000, layer: Some(layer), kind, text: text.to_string() }
}

fn model(count: i64, flags: Vec<Flag>) -> PlaybackModel {
    PlaybackModel::new(entries(count), flags)
}

// ----------------------------------------------------------------- ported from PlaybackModelTests

#[test]
fn fraction_maps_to_entries() {
    let m = model(101, vec![]);
    assert_eq!(m.index_at_fraction(0.0), 0);
    assert_eq!(m.index_at_fraction(1.0), 100);
    assert_eq!(m.index_at_fraction(0.5), 50);
    assert_eq!(m.index_at_fraction(-3.0), 0, "clamped");
    assert_eq!(m.index_at_fraction(7.0), 100, "clamped");
    assert!((m.fraction_of_index(25) - 0.25).abs() < 1e-9);
}

#[test]
fn flags_become_ticks_at_their_time() {
    let m = model(101, vec![flag(250, 101, FlagKind::Pause, "p")]);
    let ticks = m.flag_ticks();
    assert_eq!(ticks.len(), 1);
    assert!((ticks[0].0 - 0.5).abs() < 0.01);
}

#[test]
fn first_problem_ignores_plain_state_flags_and_takes_the_earliest() {
    let m = model(
        101,
        vec![
            flag(50, 20, FlagKind::State, "started"),
            flag(400, 160, FlagKind::Error, "late"),
            flag(200, 80, FlagKind::Ai, "early"),
        ],
    );
    assert_eq!(m.first_problem().map(|f| f.text.as_str()), Some("early"));
    assert_eq!(m.index_of_first_problem(), Some(40));
}

#[test]
fn no_problem_means_no_jump() {
    assert!(model(101, vec![]).first_problem().is_none());
    assert!(model(101, vec![flag(10, 3, FlagKind::State, "started")]).index_of_first_problem().is_none());
}

#[test]
fn jump_to_layer_lands_on_the_first_picture_at_or_after_it() {
    let m = model(101, vec![]); // layer = 2i + 1
    assert_eq!(m.index_for_layer(1), Some(0));
    assert_eq!(m.index_for_layer(41), Some(20));
    assert_eq!(m.index_for_layer(42), Some(21), "first entry at or after the layer");
    assert_eq!(m.index_for_layer(9_999), Some(100), "past the end goes to the last frame");
    assert_eq!(m.layer_range(), Some((1, 201)));
}

#[test]
fn layer_axis_is_monotonic() {
    let axis = model(101, vec![]).layer_axis(5);
    assert_eq!(axis.len(), 5);
    assert_eq!(axis.first().map(|a| a.0), Some(1));
    assert_eq!(axis.last().map(|a| a.0), Some(201));
    let f: Vec<f64> = axis.iter().map(|a| a.1).collect();
    assert!(f.windows(2).all(|w| w[0] <= w[1]));
}

#[test]
fn empty_and_single_entry_are_safe() {
    let empty = PlaybackModel::new(vec![], vec![]);
    assert!(empty.is_empty());
    assert_eq!(empty.index_at_fraction(0.5), 0);
    assert_eq!(empty.index_for_layer(3), None);
    assert!(empty.layer_axis(5).is_empty());
    let one = model(1, vec![]);
    assert_eq!(one.index_at_fraction(1.0), 0);
    assert_eq!(one.fraction_of_index(0), 0.0);
}

#[test]
fn unsorted_input_is_sorted() {
    let a = Frame { at: "a".into(), at_ms: T0 + 10_000, layer: Some(2), state: State::Printing };
    let b = Frame { at: "b".into(), at_ms: T0, layer: Some(1), state: State::Printing };
    let layers: Vec<_> = PlaybackModel::new(vec![a, b], vec![]).entries.iter().map(|e| e.layer).collect();
    assert_eq!(layers, vec![Some(1), Some(2)]);
}

// ------------------------------------------------------------------------------------- windowing

/// A hub holding `n` pictures one second apart, answering `from`/`to`/`limit` as `recorder.index` does
/// (both ends inclusive, oldest first, `limit` keeps the FIRST that many). Records every request.
struct FakeIndex {
    n: i64,
    step_ms: i64,
    asked: Mutex<Vec<(i64, Option<i64>, u32)>>,
}

impl FakeIndex {
    fn new(n: i64, step_ms: i64) -> Arc<Self> {
        Arc::new(FakeIndex { n, step_ms, asked: Mutex::new(vec![]) })
    }
    fn answer(&self, from: i64, to: Option<i64>, limit: u32) -> Vec<Value> {
        self.asked.lock().unwrap().push((from, to, limit));
        (0..self.n)
            .map(|i| T0 + i * self.step_ms)
            .filter(|t| *t >= from && to.map_or(true, |x| *t <= x))
            .take(limit as usize)
            .map(|t| {
                let iso = chrono::DateTime::from_timestamp_millis(t).unwrap().format("%Y-%m-%dT%H:%M:%S%.3fZ").to_string();
                json!({"at": iso, "layer": (t - T0) / 60_000, "state": "printing"})
            })
            .collect()
    }
}

async fn run(fake: &Arc<FakeIndex>, w: Window) -> (Vec<Frame>, bool) {
    let f = fake.clone();
    fetch_window(&w, move |from, to, limit| {
        let f = f.clone();
        async move { Ok::<_, HubError>(f.answer(from, to, limit)) }
    })
    .await
    .unwrap()
}

#[tokio::test]
async fn a_fourteen_thousand_picture_print_is_never_fetched_whole() {
    let fake = FakeIndex::new(14_377, 1_000);
    let end = T0 + 14_376 * 1_000;
    let w = window_for(Focus::Latest, T0, end);
    let (frames, truncated) = run(&fake, w).await;
    assert!(!truncated);
    // Twenty minutes at one picture a second, from the right-hand end.
    assert!((1199..=1201).contains(&frames.len()), "{}", frames.len());
    assert_eq!(frames.last().unwrap().at_ms, end);
    let asked = fake.asked.lock().unwrap();
    for (from, _, limit) in asked.iter() {
        assert!(*from > T0, "a request started at the beginning of the recording");
        assert!(*limit <= PAGE_LIMIT, "an unbounded page was requested");
    }
}

#[tokio::test]
async fn earlier_and_later_slide_the_window_without_overlap_or_gap() {
    let fake = FakeIndex::new(14_377, 1_000);
    let end = T0 + 14_376 * 1_000;
    let latest = window_for(Focus::Latest, T0, end);
    let (a, _) = run(&fake, latest).await;
    let earlier = window_for(Focus::Earlier { from_ms: a[0].at_ms }, T0, end);
    let (b, _) = run(&fake, earlier).await;
    assert_eq!(b.last().unwrap().at_ms + 1_000, a[0].at_ms, "no picture twice, none skipped");
    let later = window_for(Focus::Later { to_ms: b.last().unwrap().at_ms }, T0, end);
    let (c, _) = run(&fake, later).await;
    assert_eq!(c[0].at_ms, a[0].at_ms);
    for w in [earlier, later] {
        assert!(w.to_ms.is_some() || w == later);
    }
}

#[tokio::test]
async fn a_busy_camera_is_walked_in_pages_with_nothing_lost_or_doubled() {
    // Four pictures a second for 10 minutes = 2,400 in a window: more than one page.
    let fake = FakeIndex::new(2_400, 250);
    let w = Window { from_ms: T0, to_ms: Some(T0 + 600_000) };
    let (frames, truncated) = run(&fake, w).await;
    assert!(!truncated);
    assert_eq!(frames.len(), 2_400);
    assert!(frames.windows(2).all(|p| p[1].at_ms > p[0].at_ms));
    assert!(fake.asked.lock().unwrap().len() >= 2);
}

#[tokio::test]
async fn a_runaway_camera_stops_at_the_cap_and_says_so() {
    let fake = FakeIndex::new(20_000, 10);
    let (frames, truncated) = run(&fake, Window { from_ms: T0, to_ms: None }).await;
    assert!(truncated);
    assert_eq!(frames.len(), MAX_FRAMES);
    assert!(fake.asked.lock().unwrap().len() <= 4, "it kept asking past the cap");
}

#[test]
fn windows_are_at_most_twenty_minutes_and_never_before_the_start() {
    let end = T0 + 3 * 3_600_000;
    let w = window_for(Focus::Latest, T0, end);
    assert_eq!((w.from_ms, w.to_ms), (end - WINDOW_MS, None));
    let near_start = window_for(Focus::Around { at_ms: T0 + 60_000 }, T0, end);
    assert_eq!(near_start.from_ms, T0, "clamped to the start of the recording");
    assert_eq!(near_start.to_ms, Some(T0 + 60_000 + WINDOW_MS / 2));
    let short = window_for(Focus::Latest, T0, T0 + 5 * 60_000);
    assert_eq!(short.from_ms, T0);
}

// --------------------------------------------------------------------------------- the whole view

fn recording(job: &str, file: &str, ended: Option<i64>, flags: Vec<Flag>) -> Recording {
    Recording {
        job_id: job.into(),
        file: file.into(),
        started_ms: T0,
        ended_ms: ended,
        outcome: if ended.is_some() { "error".into() } else { String::new() },
        frames: 101,
        flags,
    }
}

#[test]
fn problem_marks_match_the_phones_for_the_same_input() {
    // The phone's three flags on its 101-picture fixture, in the same order of expectations.
    let rec = recording(
        "j1",
        "Benchy.gcode",
        Some(T0 + 500_000),
        vec![
            flag(50, 20, FlagKind::State, "started"),
            flag(400, 160, FlagKind::Error, "late"),
            flag(200, 80, FlagKind::Ai, "early"),
        ],
    );
    let w = Window { from_ms: T0, to_ms: None };
    let v = assemble(&[rec.clone()], &rec, Focus::Latest, w, entries(101), false, &Utc);
    assert_eq!(v.phase, Phase::Ready);
    // Sorted by time; "early" is the first problem and lands on picture 40.
    let first = v.first_problem.expect("a first problem");
    assert_eq!(v.flags[first].text, "early");
    assert_eq!(v.flags[first].index, Some(40));
    assert!((v.flags[first].tick.unwrap() - 0.4).abs() < 1e-9);
    assert_eq!(v.flags[0].kind, FlagKind::State);
    assert!(!v.flags[0].is_problem);
    assert_eq!(v.selected_index, 100, "opens on the newest picture");
    assert_eq!(v.title, None);
    assert_eq!(v.layer_range, Some((1, 201)));
    assert_eq!(v.layer_axis.len(), 5);
}

#[test]
fn a_problem_outside_the_window_is_listed_and_reachable_but_not_drawn_on_the_wrong_timeline() {
    let rec = recording("j1", "Benchy.gcode", Some(T0 + 10_000_000), vec![flag(60, 3, FlagKind::Error, "jam")]);
    // The window on screen is far from the flag.
    let w = Window { from_ms: T0 + 5_000_000, to_ms: None };
    let frames: Vec<Frame> = (0..50).map(|i| frame(i, 5_000, Some(100 + i))).map(|mut f| { f.at_ms += 5_000_000; f }).collect();
    let v = assemble(&[rec.clone()], &rec, Focus::Latest, w, frames, false, &Utc);
    assert_eq!(v.flags.len(), 1);
    assert_eq!(v.flags[0].index, None);
    assert_eq!(v.flags[0].tick, None);
    assert_eq!(v.first_problem, Some(0), "First problem still knows about it");
    assert!(v.has_earlier);
}

#[test]
fn has_video_false_does_not_hide_the_pictures() {
    // The hub hardcodes has_video to false. Pictures are gated on frames, never on that.
    let wire = vec![json!({"job_id": "j9", "file": "Dragon.gcode", "started_at": "2025-07-23T12:00:00Z",
                           "ended_at": null, "outcome": null, "frames": 4200, "has_video": false, "flags": []})];
    let recs = decode_recordings(&wire);
    assert_eq!(recs.len(), 1);
    let sel = pick(&recs, None).unwrap();
    let w = Window { from_ms: sel.started_ms, to_ms: None };
    let v = assemble(&recs, sel, Focus::Latest, w, entries(10), false, &Utc);
    assert_eq!(v.phase, Phase::Ready);
    assert_eq!(v.frames.len(), 10);
    assert!(v.running);
    assert_eq!(v.recordings[0].title, "Dragon", "a real name, not the file extension");
    assert_eq!(v.recordings[0].outcome_word, "Recording");
}

#[test]
fn the_running_recording_opens_before_a_newer_looking_finished_one() {
    let wire = vec![
        json!({"job_id": "old", "file": "A.gcode", "started_at": "2025-07-23T09:00:00Z", "ended_at": "2025-07-23T10:00:00Z", "outcome": "complete"}),
        json!({"job_id": "run", "file": "B.gcode", "started_at": "2025-07-23T08:00:00Z", "ended_at": null}),
        json!({"no_id": true}),
    ];
    let recs = decode_recordings(&wire);
    assert_eq!(recs.len(), 2, "a row with no id is skipped, the rest kept");
    assert_eq!(pick(&recs, None).unwrap().job_id, "run");
    assert_eq!(pick(&recs, Some("old")).unwrap().job_id, "old");
    assert_eq!(recs[0].job_id, "old", "newest first");
    assert_eq!(recs[0].outcome_word(), "Finished");
}

#[test]
fn a_stretch_with_no_pictures_says_so_and_still_offers_the_neighbours() {
    let rec = recording("j1", "Benchy.gcode", Some(T0 + 3_600_000), vec![]);
    let w = Window { from_ms: T0 + 1_000_000, to_ms: Some(T0 + 2_000_000) };
    let v = assemble(&[rec.clone()], &rec, Focus::Around { at_ms: T0 + 1_500_000 }, w, vec![], false, &Utc);
    assert_eq!(v.phase, Phase::Empty);
    assert!(v.sentence.as_deref().unwrap().contains("saved no pictures of Benchy"));
    assert!(v.has_earlier && v.has_later);
}

#[test]
fn a_failure_to_load_is_a_sentence_in_the_hubs_words() {
    let e = HubError::Refused { status: 503, reason: "The hub is busy.".into(), fix: Some("Try again in a moment.".into()), rejected: vec![], retry_after_s: None };
    let v = failure_view(&[], &e);
    assert_eq!(v.phase, Phase::Failed);
    assert_eq!(v.title.as_deref(), Some("Can't load the recording"));
    let s = v.sentence.unwrap();
    assert!(s.contains("The hub is busy. Try again in a moment."), "{s}");
    assert!(v.can_retry);
    // A removed pairing cannot be fixed by asking again.
    assert!(!failure_view(&[], &HubError::NotPaired).can_retry);
    // And the words for a picture that is missing are never empty.
    assert!(!NO_FRAME_SENTENCE.is_empty() && !NO_LIVE_SENTENCE.is_empty());
}

#[test]
fn a_printer_with_no_recording_is_told_it_is_not_being_recorded() {
    let v = not_recording_view("SV08 Max");
    assert_eq!(v.phase, Phase::Empty);
    assert!(v.sentence.unwrap().starts_with("SV08 Max is not being recorded."));
}

#[test]
fn the_grid_uses_real_names_and_says_when_a_camera_is_offline_or_there_are_none() {
    let printers: Vec<Printer> = serde_json::from_value(json!([
        {"id": "sv08", "name": "SV08 Max", "online": true, "state": "printing",
         "cameras": [{"id": "sv08-cam", "name": "Toolhead", "note": "About one picture a second."}]},
        {"id": "u1", "name": "Snapmaker U1", "online": false, "state": "offline", "cameras": [{"id": "u1-cam"}]},
        {"id": "a1", "name": "A1", "online": true, "state": "idle"}
    ]))
    .unwrap();
    let v = tiles(&printers);
    assert_eq!(v.tiles.len(), 2);
    assert_eq!((v.tiles[0].printer_name.as_str(), v.tiles[0].name.as_str()), ("SV08 Max", "Toolhead"));
    assert_eq!(v.tiles[0].note.as_deref(), Some("About one picture a second."));
    assert_eq!(v.tiles[0].state_word, "Printing");
    assert!(v.tiles[1].offline);
    assert_eq!(v.tiles[1].name, "Camera");
    assert_eq!(v.tiles[1].state_word, "Offline");
    assert!(v.empty.is_none());
    assert!(tiles(&[]).empty.unwrap().starts_with("No cameras yet"));
}

/// The hub's `keep: "top"` (the A1's low camera) reaches the screens that crop a picture; absent or unknown keeps the middle.
#[test]
fn a_camera_the_hub_says_to_keep_the_top_of_says_so_on_its_tile_and_on_the_plate_check() {
    let printers: Vec<Printer> = serde_json::from_value(json!([
        {"id": "a1", "name": "A1", "online": true, "state": "idle", "cameras": [{"id": "a1-cam", "keep": "top"}]},
        {"id": "u1", "name": "U1", "online": true, "state": "idle", "cameras": [{"id": "u1-cam"}]},
        {"id": "x", "name": "X", "online": true, "state": "idle", "cameras": [{"id": "x-cam", "keep": "left"}]}
    ]))
    .unwrap();
    assert_eq!(tiles(&printers).tiles.iter().map(|t| t.keep_top).collect::<Vec<_>>(), [true, false, false]);
    assert_eq!(
        printers.iter().map(|p| crate::model_page::loaded(p).camera_keep_top).collect::<Vec<_>>(),
        [true, false, false]
    );
}

#[test]
fn jump_to_layer_stays_inside_what_is_on_screen_and_says_when_it_is_not() {
    let layers: Vec<Option<i64>> = (0..101).map(|i| Some(i * 2 + 1)).collect();
    assert_eq!(jump_to_layer(&layers, 42), LayerJump { index: Some(21), sentence: None });
    let out = jump_to_layer(&layers, 900);
    assert_eq!(out.index, None);
    assert!(out.sentence.unwrap().contains("Layers 1 to 201 are on screen"));
    assert!(jump_to_layer(&[None, None], 3).sentence.is_some());
}

// ------------------------------------------------------------------------------------ read only

#[test]
fn routes_are_reads_only() {
    for (method, path) in ROUTES {
        assert_eq!(method, "GET", "{path}");
        assert!(!path.contains("command"), "{path} is a printer command route");
    }
    // The source of this file and of the hub calls it uses never names a write.
    let me = include_str!("../cameras.rs");
    let ours = me.split("#[cfg(test)]").next().unwrap();
    for bad in ["\"POST\"", "\"PUT\"", "\"DELETE\"", "\"PATCH\"", ".command(", "/commands"] {
        assert!(!ours.contains(bad), "cameras.rs mentions {bad}");
    }
}

#[test]
fn every_hub_call_the_cameras_screen_makes_is_in_the_route_table() {
    let hub = include_str!("../hub.rs");
    for needle in ["/v1/printers/{}/recordings", "/v1/recordings/{}/index?from=", "/v1/recordings/{}/{}/{}", "/v1/cameras/{}/snapshot"] {
        assert!(hub.contains(needle), "{needle}");
    }
}

#[test]
fn the_app_has_no_cameras_tab_and_the_full_camera_view_is_reached_from_the_printers_card() {
    let app = include_str!("../../../src/App.tsx");
    assert!(!app.contains("<Cameras") && !app.contains("'cameras'"), "the Cameras navigation entry is gone");
    let lib = include_str!("../lib.rs");
    let api = include_str!("../../../src/api.ts");
    let tsx = include_str!("../../../src/Cameras.tsx");
    for (call, cmd) in [("cameraPlayback", "camera_playback"), ("cameraJumpLayer", "camera_jump_layer")] {
        assert!(lib.contains(&format!("            {cmd},")), "{cmd} is not registered");
        assert!(api.contains(&format!("'{cmd}'")), "api.ts has no {cmd}");
        assert!(tsx.contains(&format!("api.{call}(")) || tsx.contains(&format!(".{call}(")), "Cameras.tsx never calls {call}");
    }
    let printers = include_str!("../../../src/Printers.tsx");
    assert!(printers.contains("CameraScreen"), "the Printers screen must open the full camera view");
}

fn live_recording(job: &str) -> Recording {
    recording(job, "Dragon_Wing.gcode", None, vec![
        flag(30, 3, FlagKind::Pause, "Paused for a filament change."),
        flag(60, 5, FlagKind::State, "Resumed."),
    ])
}

#[test]
fn the_printers_timeline_is_the_whole_running_recording_with_its_flags_as_ticks() {
    let recs = vec![live_recording("run1"), recording("old1", "Benchy.gcode", Some(T0 - 1), vec![])];
    let v = assemble_whole_thinned(&recs, entries(240), &chrono::Utc);
    assert_eq!(v.phase, Phase::Ready);
    assert_eq!(v.selected_job.as_deref(), Some("run1"));
    assert_eq!(v.frames.len(), 240);
    assert!(!v.has_earlier && !v.has_later, "the whole recording, not a window of it");
    assert_eq!(v.flags.len(), 2);
    assert!(v.flags.iter().all(|f| f.tick.is_some()), "every flag is a tick on the timeline");
    assert_eq!(v.flags.iter().filter(|f| f.is_problem).count(), 1, "state flags are notes, not issues");
}

#[test]
fn a_printing_printer_with_only_finished_recordings_gets_no_timeline() {
    let recs = vec![recording("old1", "Benchy.gcode", Some(T0 + 5), vec![])];
    let v = assemble_whole_thinned(&recs, entries(240), &chrono::Utc);
    assert_ne!(v.phase, Phase::Ready, "the previous print's timeline must not be shown on this print");
}

#[test]
fn the_printers_screen_asks_for_a_thinned_index_never_the_whole_one() {
    assert_eq!(HERO_MAX_FRAMES, 240);
    let hub = include_str!("../hub.rs");
    assert!(hub.contains("/index?max={max}"));
    let ours = include_str!("../cameras.rs").split("#[cfg(test)]").next().unwrap();
    assert!(ours.contains("recording_index(&sel.job_id, HERO_MAX_FRAMES)"));
}

// ------------------------------------------------------------------------- the camera switcher

fn printer_with(which: &str) -> Printer {
    let wire: serde_json::Value = serde_json::from_str(include_str!("../../tests/fixtures/two_cameras_wire.json")).unwrap();
    serde_json::from_value(wire[which].clone()).unwrap()
}

#[test]
fn a_printer_with_two_cameras_offers_both_in_the_hubs_order_and_marks_the_extra() {
    let p = printer_with("two");
    let c = choices_of(&p);
    assert_eq!(c.iter().map(|x| x.name.as_str()).collect::<Vec<_>>(), ["Chamber", "Front"]);
    assert_eq!(c.iter().map(|x| x.camera_id.as_str()).collect::<Vec<_>>(), ["sv08-cam", "sv08-xcam-front"]);
    assert_eq!(c.iter().map(|x| x.extra).collect::<Vec<_>>(), [false, true]);
    let t = tiles(std::slice::from_ref(&p));
    assert_eq!(t.tiles.len(), 2);
    assert!(t.tiles.iter().all(|x| x.choices == c), "every tile of the printer carries the same switcher");
}

#[test]
fn one_camera_or_none_offers_no_switcher() {
    assert!(choices_of(&printer_with("one")).is_empty());
    let mut none = printer_with("one");
    none.cameras.clear();
    assert!(choices_of(&none).is_empty());
}

#[test]
fn an_older_hub_with_no_extra_field_reads_as_not_extra() {
    let p = printer_with("one");
    assert!(!p.cameras[0].extra);
    assert!(!tiles(std::slice::from_ref(&p)).tiles[0].extra);
}
