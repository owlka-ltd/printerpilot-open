//! The Cameras screen: every camera, and ONE camera screen where live is the right-hand end of the
//! timeline and everything to its left is what the hub recorded. Port of the phone's `CamerasView`,
//! `PlaybackModel`, `PlaybackLoader` and `PlaybackView`. Every sentence and every position is decided
//! here; the webview draws.
//!
//! RULES THIS FILE KEEPS (from memory, each one a thing that went wrong once):
//!
//! * **A camera READS.** Nothing here can send a printer anything. `ROUTES` lists every hub route this
//!   screen uses; a test fails if one is not a GET or if one is a command route, and a second test drives
//!   the real commands through a fake hub and checks each request it saw against that table.
//! * **Never gate pictures on `has_video`.** The hub hardcodes it `false`; it means "a compacted video
//!   file exists", not "there are no frames". This file does not read it at all.
//! * **Never fetch a whole recording index.** A 14,377-frame print is 3.3 MB, and over the relay one answer
//!   may not exceed about 1 MiB. The screen asks for a TIME WINDOW (`from`/`to`) of `WINDOW_MS`, in pages of
//!   at most `PAGE_LIMIT`, and never holds more than `MAX_FRAMES`. Earlier/Later slide the window.
//! * **When pictures cannot be loaded, SAY SO.** A failure is a sentence in the hub's own words, never a
//!   blank area, and the live picture stays on screen beneath it (as the phone does).
//! * Real names: a recording is its file without `.gcode`, a printer is its own name.

use chrono::{DateTime, TimeZone, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::hub::HubError;
use crate::jobs::parse_ts;
use crate::model::{Printer, State};

/// Every hub route the Cameras screen uses. All reads. `routes_are_reads_only` pins the table; the end-to-end
/// test pins that nothing outside it is ever requested.
pub const ROUTES: [(&str, &str); 7] = [
    ("GET", "/v1/printers"),
    ("GET", "/v1/printers/{id}"),
    ("GET", "/v1/printers/{id}/recordings"),
    ("GET", "/v1/recordings/{job}/index"),
    ("GET", "/v1/recordings/{job}/thumb/{at}"),
    ("GET", "/v1/recordings/{job}/frame/{at}"),
    ("GET", "/v1/cameras/{id}/snapshot"),
];

/// How much of a recording one screen shows: twenty minutes.
pub const WINDOW_MS: i64 = 20 * 60 * 1000;
/// Pictures per answer. 1,500 x ~274 sealed bytes is about 411 KB, well under the relay's ceiling.
pub const PAGE_LIMIT: u32 = 1500;
/// The most pictures one screen ever holds, however fast the camera: a runaway guard, not a limit anyone meets.
pub const MAX_FRAMES: usize = 3000;

pub const NO_FRAME_SENTENCE: &str = "The hub did not keep a picture for this moment.";
pub const NO_LIVE_SENTENCE: &str = "The hub did not send a picture.";

// ------------------------------------------------------------------------------------ the tiles

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CameraTile {
    pub printer_id: String,
    pub printer_name: String,
    pub camera_id: String,
    /// The camera's own name; "Camera" when the hub gave none.
    pub name: String,
    /// The hub's own words for how fast this camera really is. Shown verbatim.
    pub note: Option<String>,
    pub offline: bool,
    /// What the printer is doing, in the phone's words.
    pub state_word: String,
    /// An additional camera: shown live only, it has no recording.
    pub extra: bool,
    /// A box that crops this camera's picture keeps the top of it (the hub's `keep`).
    pub keep_top: bool,
    /// THE SWITCHER, decided here: every camera of this printer in the hub's order, labelled with its name, when the
    /// printer has MORE THAN ONE. Empty for one camera (and for none), and then the screen draws no switcher.
    pub choices: Vec<CameraChoice>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CameraChoice {
    pub camera_id: String,
    pub name: String,
    pub note: Option<String>,
    pub extra: bool,
}

fn camera_name(c: &crate::model::Camera) -> String {
    c.name.clone().filter(|n| !n.is_empty()).unwrap_or_else(|| "Camera".to_string())
}

/// The switcher's buttons for one printer: none unless it has more than one camera.
pub fn choices_of(p: &Printer) -> Vec<CameraChoice> {
    if p.cameras.len() < 2 {
        return Vec::new();
    }
    p.cameras
        .iter()
        .map(|c| CameraChoice {
            camera_id: c.id.clone(),
            name: camera_name(c),
            note: c.note.clone().filter(|n| !n.is_empty()),
            extra: c.extra,
        })
        .collect()
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CamerasView {
    pub tiles: Vec<CameraTile>,
    /// Said instead of a blank grid when no printer has a camera.
    pub empty: Option<String>,
}

pub fn tiles(printers: &[Printer]) -> CamerasView {
    let mut out = Vec::new();
    for p in printers {
        for c in &p.cameras {
            out.push(CameraTile {
                printer_id: p.id.clone(),
                printer_name: p.display_name(),
                camera_id: c.id.clone(),
                name: camera_name(c),
                note: c.note.clone().filter(|n| !n.is_empty()),
                offline: !p.online || p.state == State::Offline,
                state_word: if p.online { p.state.label().to_string() } else { "Offline".to_string() },
                extra: c.extra,
                keep_top: c.keeps_top(),
                choices: choices_of(p),
            });
        }
    }
    let empty = out
        .is_empty()
        .then(|| "No cameras yet. Cameras appear here once a printer with a camera is paired.".to_string());
    CamerasView { tiles: out, empty }
}

// -------------------------------------------------------------------------------- recordings, flags

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum FlagKind {
    Pause,
    Error,
    Ai,
    State,
    Other,
}

impl FlagKind {
    fn of(s: &str) -> FlagKind {
        match s {
            "pause" => FlagKind::Pause,
            "error" => FlagKind::Error,
            "ai" => FlagKind::Ai,
            "state" => FlagKind::State,
            _ => FlagKind::Other,
        }
    }
    fn label(self) -> &'static str {
        match self {
            FlagKind::Pause => "PAUSE",
            FlagKind::Error => "ERROR",
            FlagKind::Ai => "AI",
            FlagKind::State => "STATE",
            FlagKind::Other => "OTHER",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Flag {
    pub at_ms: i64,
    pub layer: Option<i64>,
    pub kind: FlagKind,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Recording {
    pub job_id: String,
    pub file: String,
    pub started_ms: i64,
    pub ended_ms: Option<i64>,
    pub outcome: String,
    pub frames: i64,
    pub flags: Vec<Flag>,
}

impl Recording {
    pub fn running(&self) -> bool {
        self.ended_ms.is_none()
    }
    /// The file as a person names it.
    pub fn title(&self) -> String {
        let t = self.file.strip_suffix(".gcode").unwrap_or(&self.file);
        if t.is_empty() { "Recording".to_string() } else { t.to_string() }
    }
    /// The phone's `RecordingOutcome` (vocabulary 1, the `.clip` wording).
    pub fn outcome_word(&self) -> &'static str {
        if self.running() {
            return "Recording";
        }
        match self.outcome.as_str() {
            "complete" => "Finished",
            "cancelled" => "Cancelled",
            "error" => "Failed",
            _ => "Result not recorded",
        }
    }
}

/// Read the hub's recordings. A row with no id or no readable start cannot be placed and is skipped, like the
/// phone's lossy list. `hasVideo` is deliberately not read.
pub fn decode_recordings(values: &[Value]) -> Vec<Recording> {
    let mut out: Vec<Recording> = values
        .iter()
        .filter_map(|v| {
            let job_id = v.get("job_id")?.as_str()?.to_string();
            let started = parse_ts(v.get("started_at")?.as_str()?)?;
            let ended = v.get("ended_at").and_then(|e| e.as_str()).and_then(parse_ts);
            let flags = v
                .get("flags")
                .and_then(|f| f.as_array())
                .map(|a| {
                    a.iter()
                        .filter_map(|f| {
                            Some(Flag {
                                at_ms: parse_ts(f.get("at")?.as_str()?)?.timestamp_millis(),
                                layer: f.get("layer").and_then(|l| l.as_i64()),
                                kind: FlagKind::of(f.get("kind").and_then(|k| k.as_str()).unwrap_or("")),
                                text: f.get("text").and_then(|t| t.as_str()).unwrap_or("").to_string(),
                            })
                        })
                        .collect()
                })
                .unwrap_or_default();
            Some(Recording {
                job_id,
                file: v.get("file").and_then(|f| f.as_str()).unwrap_or("").to_string(),
                started_ms: started.timestamp_millis(),
                ended_ms: ended.map(|e| e.timestamp_millis()),
                outcome: v.get("outcome").and_then(|o| o.as_str()).unwrap_or("").to_string(),
                frames: v.get("frames").and_then(|n| n.as_i64()).unwrap_or(0),
                flags,
            })
        })
        .collect();
    out.sort_by(|a, b| b.started_ms.cmp(&a.started_ms));
    out
}

/// Which recording opens: the one asked for, else the one still running, else the newest.
pub fn pick<'a>(recs: &'a [Recording], preferred: Option<&str>) -> Option<&'a Recording> {
    preferred
        .and_then(|j| recs.iter().find(|r| r.job_id == j))
        .or_else(|| recs.iter().find(|r| r.running()))
        .or_else(|| recs.first())
}

// -------------------------------------------------------------------------------------- the window

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Window {
    pub from_ms: i64,
    /// `None` is "to the end of the recording, and onward while it grows".
    pub to_ms: Option<i64>,
}

/// Where the next window goes. Sent by the webview, decided here.
#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Focus {
    /// The newest stretch: the right-hand end of the timeline.
    Latest,
    /// Centred on a moment (a flag, "first problem").
    #[serde(rename_all = "camelCase")]
    Around { at_ms: i64 },
    /// The stretch just before `from_ms`.
    #[serde(rename_all = "camelCase")]
    Earlier { from_ms: i64 },
    /// The stretch just after `to_ms`.
    #[serde(rename_all = "camelCase")]
    Later { to_ms: i64 },
}

/// The time window to ask the hub for. `end_ms` is when the recording ended, or now while it runs.
/// NEVER the whole recording: the widest answer is `WINDOW_MS`.
pub fn window_for(focus: Focus, start_ms: i64, end_ms: i64) -> Window {
    let end_ms = end_ms.max(start_ms);
    let (lo, hi) = match focus {
        Focus::Latest => (end_ms - WINDOW_MS, end_ms),
        Focus::Around { at_ms } => (at_ms - WINDOW_MS / 2, at_ms + WINDOW_MS / 2),
        // `to` is inclusive on the hub, so stop one millisecond short of the picture the screen already holds.
        Focus::Earlier { from_ms } => (from_ms - 1 - WINDOW_MS, from_ms - 1),
        Focus::Later { to_ms } => (to_ms + 1, to_ms + 1 + WINDOW_MS),
    };
    Window { from_ms: lo.max(start_ms), to_ms: (hi < end_ms).then_some(hi.max(start_ms)) }
}

/// One decoded picture of a recording.
#[derive(Debug, Clone, PartialEq)]
pub struct Frame {
    pub at: String,
    pub at_ms: i64,
    pub layer: Option<i64>,
    pub state: State,
}

/// Read one answer of the hub's index. A picture with no readable time cannot be placed and is skipped.
pub fn decode_frames(values: &[Value]) -> Vec<Frame> {
    values
        .iter()
        .filter_map(|v| {
            let at = v.get("at")?.as_str()?.to_string();
            let when = parse_ts(&at)?;
            Some(Frame {
                at,
                at_ms: when.timestamp_millis(),
                layer: v.get("layer").and_then(|l| l.as_i64()),
                state: v
                    .get("state")
                    .and_then(|s| serde_json::from_value::<State>(s.clone()).ok())
                    .unwrap_or(State::Printing),
            })
        })
        .collect()
}

/// Walk one window in pages. Each page is asked `from` the last picture received (inclusive, so that picture
/// comes back once more and is dropped), exactly as the phone's `RecordingPaging.collect` does. Stops at the
/// window's end, at a short page, or at `MAX_FRAMES` (the second value is then `true`).
pub async fn fetch_window<F, Fut>(w: &Window, mut fetch: F) -> Result<(Vec<Frame>, bool), HubError>
where
    F: FnMut(i64, Option<i64>, u32) -> Fut,
    Fut: std::future::Future<Output = Result<Vec<Value>, HubError>>,
{
    let mut all: Vec<Frame> = Vec::new();
    let mut from = w.from_ms;
    for _ in 0..(MAX_FRAMES / PAGE_LIMIT as usize + 2) {
        let page = decode_frames(&fetch(from, w.to_ms, PAGE_LIMIT).await?);
        let floor = all.last().map(|f| f.at_ms);
        let fresh: Vec<Frame> = page.iter().filter(|f| floor.map_or(true, |l| f.at_ms > l)).cloned().collect();
        if fresh.is_empty() {
            break;
        }
        all.extend(fresh);
        if all.len() >= MAX_FRAMES {
            all.truncate(MAX_FRAMES);
            return Ok((all, true));
        }
        if (page.len() as u32) < PAGE_LIMIT {
            break;
        }
        from = all[all.len() - 1].at_ms;
    }
    Ok((all, false))
}

// --------------------------------------------------------------------------- the phone's model, ported

/// `PlaybackModel`: the maths behind the scrubber. `flags` are the ones that fall inside the entries' window.
pub struct PlaybackModel {
    pub entries: Vec<Frame>,
    pub flags: Vec<Flag>,
}

impl PlaybackModel {
    pub fn new(mut entries: Vec<Frame>, mut flags: Vec<Flag>) -> Self {
        entries.sort_by_key(|e| e.at_ms);
        flags.sort_by_key(|f| f.at_ms);
        PlaybackModel { entries, flags }
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// Entry nearest a horizontal fraction of the timeline.
    pub fn index_at_fraction(&self, f: f64) -> usize {
        if self.entries.len() <= 1 {
            return 0;
        }
        (f.clamp(0.0, 1.0) * (self.entries.len() - 1) as f64).round() as usize
    }

    /// Where an entry sits on the timeline, 0...1, by entry count so a burst of frames around a pause stays scrubbable.
    pub fn fraction_of_index(&self, i: usize) -> f64 {
        if self.entries.len() <= 1 {
            return 0.0;
        }
        i.min(self.entries.len() - 1) as f64 / (self.entries.len() - 1) as f64
    }

    /// Index of the entry closest in time to `at_ms`.
    pub fn nearest_index(&self, at_ms: i64) -> usize {
        let mut best = 0;
        let mut best_delta = i64::MAX;
        for (i, e) in self.entries.iter().enumerate() {
            let d = (e.at_ms - at_ms).abs();
            if d < best_delta {
                best = i;
                best_delta = d;
            }
        }
        best
    }

    /// Timeline positions of the red ticks: (fraction, index into `flags`).
    pub fn flag_ticks(&self) -> Vec<(f64, usize)> {
        self.flags
            .iter()
            .enumerate()
            .map(|(i, f)| (self.fraction_of_index(self.nearest_index(f.at_ms)), i))
            .collect()
    }

    /// "Jump to first problem": the earliest flag that is not just an informational state change.
    pub fn first_problem(&self) -> Option<&Flag> {
        self.flags.iter().find(|f| f.kind != FlagKind::State)
    }

    pub fn index_of_first_problem(&self) -> Option<usize> {
        self.first_problem().map(|f| self.nearest_index(f.at_ms))
    }

    /// "Jump to layer N": the first entry at or after that layer; the last entry if N is beyond the end.
    pub fn index_for_layer(&self, layer: i64) -> Option<usize> {
        if self.entries.is_empty() {
            return None;
        }
        Some(self.entries.iter().position(|e| e.layer.unwrap_or(0) >= layer).unwrap_or(self.entries.len() - 1))
    }

    pub fn layer_range(&self) -> Option<(i64, i64)> {
        let layers: Vec<i64> = self.entries.iter().filter_map(|e| e.layer).collect();
        Some((*layers.iter().min()?, *layers.iter().max()?))
    }

    /// Ticks for the layer axis: roughly `count` evenly spaced layer numbers with their timeline position.
    pub fn layer_axis(&self, count: usize) -> Vec<(i64, f64)> {
        let Some((lo, hi)) = self.layer_range() else { return Vec::new() };
        if hi <= lo || count <= 1 {
            return Vec::new();
        }
        (0..count)
            .filter_map(|k| {
                let layer = lo + (hi - lo) * k as i64 / (count as i64 - 1);
                self.index_for_layer(layer).map(|i| (layer, self.fraction_of_index(i)))
            })
            .collect()
    }
}

// ------------------------------------------------------------------------------------- the view

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    Ready,
    /// Nothing recorded, or nothing in this stretch. Not an error.
    Empty,
    Failed,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RecordingRow {
    pub job_id: String,
    pub title: String,
    pub outcome_word: String,
    pub running: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FrameView {
    /// Exactly as the hub wrote it; sent back to ask for the picture.
    pub at: String,
    pub at_ms: i64,
    /// "Mon 14:03:22".
    pub time_text: String,
    pub layer: Option<i64>,
    /// Only when the printer was not printing at that moment ("Paused").
    pub state_word: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FlagView {
    pub kind: FlagKind,
    pub kind_label: String,
    pub layer_text: Option<String>,
    pub time_text: String,
    pub text: String,
    pub at_ms: i64,
    /// The picture to land on, when this flag falls inside the window on screen. `None` means "load around it".
    pub index: Option<usize>,
    /// Where the red tick sits on the timeline, 0...1; `None` when the flag is outside this window.
    pub tick: Option<f64>,
    pub is_problem: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AxisTick {
    pub layer: i64,
    pub fraction: f64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlaybackView {
    pub phase: Phase,
    /// The card's heading when the phase is not `ready`.
    pub title: Option<String>,
    /// The card's sentence when the phase is not `ready`.
    pub sentence: Option<String>,
    /// Whether "Try again" is honest: not when the same request would fail the same way.
    pub can_retry: bool,
    pub recordings: Vec<RecordingRow>,
    pub selected_job: Option<String>,
    /// Whether the selected recording is the one still being recorded (its right-hand end is now).
    pub running: bool,
    pub frames: Vec<FrameView>,
    pub selected_index: usize,
    pub flags: Vec<FlagView>,
    /// Index into `flags` of the earliest problem anywhere in the recording, for "First problem".
    pub first_problem: Option<usize>,
    pub layer_range: Option<(i64, i64)>,
    pub layer_axis: Vec<AxisTick>,
    pub window: Option<Window>,
    pub has_earlier: bool,
    pub has_later: bool,
    /// "Mon 14:03:22 to Mon 14:23:20, 1,198 pictures".
    pub span_text: String,
    /// Said beside the timeline when something about this stretch is partial.
    pub note: Option<String>,
    pub no_frame_text: &'static str,
    pub no_live_text: &'static str,
}

impl PlaybackView {
    fn bare(phase: Phase, title: &str, sentence: String, can_retry: bool, recordings: Vec<RecordingRow>) -> Self {
        PlaybackView {
            phase,
            title: Some(title.to_string()),
            sentence: Some(sentence),
            can_retry,
            recordings,
            selected_job: None,
            running: false,
            frames: Vec::new(),
            selected_index: 0,
            flags: Vec::new(),
            first_problem: None,
            layer_range: None,
            layer_axis: Vec::new(),
            window: None,
            has_earlier: false,
            has_later: false,
            span_text: String::new(),
            note: None,
            no_frame_text: NO_FRAME_SENTENCE,
            no_live_text: NO_LIVE_SENTENCE,
        }
    }
}

fn rows(recs: &[Recording]) -> Vec<RecordingRow> {
    recs.iter()
        .map(|r| RecordingRow {
            job_id: r.job_id.clone(),
            title: r.title(),
            outcome_word: r.outcome_word().to_string(),
            running: r.running(),
        })
        .collect()
}

/// "Mon 14:03:22", the phone's `EEE HH:mm:ss`.
pub fn time_text<Tz: TimeZone>(ms: i64, tz: &Tz) -> String
where
    Tz::Offset: std::fmt::Display,
{
    let d: DateTime<Utc> = Utc.timestamp_millis_opt(ms).single().unwrap_or_default();
    d.with_timezone(tz).format("%a %H:%M:%S").to_string()
}

/// A failure to load, as a sentence. The hub's own words are kept; nothing is paraphrased.
pub fn failure_view(recs: &[Recording], e: &HubError) -> PlaybackView {
    PlaybackView::bare(
        Phase::Failed,
        "Can't load the recording",
        format!("The pictures of this print could not be loaded. {e}"),
        // A removed pairing is not fixed by asking again; the app pairs again on restart.
        !matches!(e, HubError::NotPaired),
        rows(recs),
    )
}

/// No recording at all: not an error, and not a blank area either.
pub fn not_recording_view(printer_name: &str) -> PlaybackView {
    PlaybackView::bare(
        Phase::Empty,
        "Not recording yet",
        format!("{printer_name} is not being recorded. The hub starts saving pictures when a print starts, and you can scrub back through them here."),
        false,
        Vec::new(),
    )
}

/// Everything the screen needs for one window of one recording. Pure: the hub has already answered.
#[allow(clippy::too_many_arguments)]
pub fn assemble<Tz: TimeZone>(
    recs: &[Recording],
    selected: &Recording,
    focus: Focus,
    mut window: Window,
    frames: Vec<Frame>,
    truncated: bool,
    tz: &Tz,
) -> PlaybackView
where
    Tz::Offset: std::fmt::Display,
{
    if truncated {
        // The window ends where the pictures we hold end, so "Later" carries on from there.
        if let Some(last) = frames.last() {
            window.to_ms = Some(last.at_ms);
        }
    }
    let has_earlier = window.from_ms > selected.started_ms;
    let has_later = window.to_ms.is_some();
    let in_window = |ms: i64| ms >= window.from_ms && window.to_ms.map_or(true, |t| ms <= t);

    if frames.is_empty() {
        let mut v = PlaybackView::bare(
            Phase::Empty,
            "No pictures here",
            format!(
                "The hub saved no pictures of {} between {} and {}.",
                selected.title(),
                time_text(window.from_ms, tz),
                window.to_ms.map_or_else(|| "now".to_string(), |t| time_text(t, tz)),
            ),
            false,
            rows(recs),
        );
        v.selected_job = Some(selected.job_id.clone());
        v.running = selected.running();
        v.window = Some(window);
        v.has_earlier = has_earlier;
        v.has_later = has_later;
        return v;
    }

    let model = PlaybackModel::new(frames, selected.flags.iter().filter(|f| in_window(f.at_ms)).cloned().collect());
    // The first problem is looked for among ALL the recording's flags, not only the ones on screen.
    let all = {
        let mut f = selected.flags.clone();
        f.sort_by_key(|f| f.at_ms);
        f
    };
    let flags: Vec<FlagView> = all
        .iter()
        .map(|f| {
            let inside = in_window(f.at_ms);
            FlagView {
                kind: f.kind,
                kind_label: f.kind.label().to_string(),
                layer_text: f.layer.map(|l| format!("Layer {l}")),
                time_text: time_text(f.at_ms, tz),
                text: f.text.clone(),
                at_ms: f.at_ms,
                index: inside.then(|| model.nearest_index(f.at_ms)),
                tick: inside.then(|| model.fraction_of_index(model.nearest_index(f.at_ms))),
                is_problem: f.kind != FlagKind::State,
            }
        })
        .collect();
    let first_problem = all.iter().position(|f| f.kind != FlagKind::State);

    let last = model.entries.len() - 1;
    let selected_index = match focus {
        Focus::Latest | Focus::Earlier { .. } => last,
        Focus::Around { at_ms } => model.nearest_index(at_ms),
        Focus::Later { .. } => 0,
    };
    let span_text = format!(
        "{} to {}, {} pictures",
        time_text(model.entries[0].at_ms, tz),
        time_text(model.entries[last].at_ms, tz),
        model.entries.len()
    );
    let note = truncated.then(|| {
        format!("This stretch has more than {MAX_FRAMES} pictures, so only the first {MAX_FRAMES} are shown. Use Later to carry on.")
    });
    PlaybackView {
        phase: Phase::Ready,
        title: None,
        sentence: None,
        can_retry: false,
        recordings: rows(recs),
        selected_job: Some(selected.job_id.clone()),
        running: selected.running(),
        frames: model
            .entries
            .iter()
            .map(|e| FrameView {
                at: e.at.clone(),
                at_ms: e.at_ms,
                time_text: time_text(e.at_ms, tz),
                layer: e.layer,
                state_word: (e.state != State::Printing).then(|| e.state.label().to_string()),
            })
            .collect(),
        selected_index,
        flags,
        first_problem,
        layer_range: model.layer_range(),
        layer_axis: model.layer_axis(5).into_iter().map(|(layer, fraction)| AxisTick { layer, fraction }).collect(),
        window: Some(window),
        has_earlier,
        has_later,
        span_text,
        note,
        no_frame_text: NO_FRAME_SENTENCE,
        no_live_text: NO_LIVE_SENTENCE,
    }
}

/// "Jump to layer": the picture to land on, or a sentence saying why not. `layers` is one per picture on screen.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LayerJump {
    pub index: Option<usize>,
    pub sentence: Option<String>,
}

pub fn jump_to_layer(layers: &[Option<i64>], layer: i64) -> LayerJump {
    let entries: Vec<Frame> = layers
        .iter()
        .enumerate()
        .map(|(i, l)| Frame { at: String::new(), at_ms: i as i64, layer: *l, state: State::Printing })
        .collect();
    let m = PlaybackModel::new(entries, Vec::new());
    match m.layer_range() {
        None => LayerJump { index: None, sentence: Some("These pictures do not say which layer they show.".to_string()) },
        Some((lo, hi)) if layer < lo || layer > hi => LayerJump {
            index: None,
            sentence: Some(format!(
                "Layers {lo} to {hi} are on screen. Use Earlier or Later to reach layer {layer}."
            )),
        },
        Some(_) => LayerJump { index: m.index_for_layer(layer), sentence: None },
    }
}

// ------------------------------------------------------------------------------- asking the hub

/// The Cameras grid. A read.
pub async fn cameras_view_in(state: &crate::AppState) -> Result<CamerasView, String> {
    let printers = crate::with_hub(state, |h| async move { h.printers().await }).await?;
    Ok(tiles(&printers))
}

/// One camera's screen: the recordings, and one window of the chosen one. A read.
///
/// A failure to load the recording is NOT an `Err`: it is a view whose card says so, because the live picture
/// stays on screen beneath it. Only a removed pairing is an `Err`, since `with_hub` has to see that one.
pub async fn playback_in(
    state: &crate::AppState,
    printer_id: &str,
    job_id: Option<&str>,
    focus: Focus,
) -> Result<PlaybackView, String> {
    let (pid, job) = (printer_id.to_string(), job_id.map(str::to_string));
    crate::with_hub(state, move |h| {
        let (pid, job) = (pid.clone(), job.clone());
        async move {
            let printer_name = match h.printer(&pid).await {
                Ok(p) => p.display_name(),
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                Err(_) => "This printer".to_string(),
            };
            let recs = match h.recordings(&pid).await {
                Ok(v) => decode_recordings(&v),
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                Err(e) => return Ok(failure_view(&[], &e)),
            };
            let Some(sel) = pick(&recs, job.as_deref()) else {
                return Ok(not_recording_view(&printer_name));
            };
            let now = Utc::now().timestamp_millis();
            let w = window_for(focus, sel.started_ms, sel.ended_ms.unwrap_or(now));
            let jid = sel.job_id.clone();
            let got = fetch_window(&w, |from, to, limit| {
                let (h, jid) = (&h, jid.clone());
                async move { h.recording_window(&jid, from, to, limit).await }
            })
            .await;
            match got {
                Ok((frames, truncated)) => Ok(assemble(&recs, sel, focus, w, frames, truncated, &chrono::Local)),
                Err(HubError::NotPaired) => Err(HubError::NotPaired),
                Err(e) => {
                    let mut v = failure_view(&recs, &e);
                    v.selected_job = Some(sel.job_id.clone());
                    v.running = sel.running();
                    Ok(v)
                }
            }
        }
    })
    .await
}


// ------------------------------------------------------------------- the Printers screen's timeline

/// How many pictures the Printers screen asks the hub for, per card. The hub thins a recording to at most this many
/// (`?max=`), so a 14,000-picture print costs about as much as a 240-picture one. Never the 3 MB full index.
pub const HERO_MAX_FRAMES: u32 = 240;

/// The WHOLE of the printer's current recording, thinned, in the shape the camera screen draws: the same flags, ticks,
/// first problem and layer axis, because it is the same `assemble`. Only the RUNNING recording counts: a printer that
/// is printing with no recording yet must show the plain bar, not the timeline of the print before.
pub fn assemble_whole_thinned<Tz: TimeZone>(recs: &[Recording], frames: Vec<Frame>, tz: &Tz) -> PlaybackView
where
    Tz::Offset: std::fmt::Display,
{
    let Some(sel) = recs.iter().find(|r| r.running()) else {
        return not_recording_view("This printer");
    };
    let w = Window { from_ms: sel.started_ms, to_ms: None };
    assemble(recs, sel, Focus::Latest, w, frames, false, tz)
}

/// A read. `GET /v1/printers/{id}/recordings`, then `GET /v1/recordings/{job}/index?max=240` for the running one.
/// A hub that cannot answer is a view whose phase says so (the card then keeps its plain bar), never an `Err`;
/// only a removed pairing is an `Err`.
pub async fn hero_timeline_in(state: &crate::AppState, printer_id: &str) -> Result<PlaybackView, String> {
    let pid = printer_id.to_string();
    crate::with_hub(state, move |h| {
        let pid = pid.clone();
        async move {
            let recs = match h.recordings(&pid).await {
                Ok(v) => decode_recordings(&v),
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                Err(e) => return Ok(failure_view(&[], &e)),
            };
            let Some(sel) = recs.iter().find(|r| r.running()) else {
                return Ok(not_recording_view("This printer"));
            };
            match h.recording_index(&sel.job_id, HERO_MAX_FRAMES).await {
                Ok(values) => Ok(assemble_whole_thinned(&recs, decode_frames(&values), &chrono::Local)),
                Err(HubError::NotPaired) => Err(HubError::NotPaired),
                Err(e) => {
                    let mut v = failure_view(&recs, &e);
                    v.selected_job = Some(sel.job_id.clone());
                    Ok(v)
                }
            }
        }
    })
    .await
}

#[cfg(test)]
mod tests;
