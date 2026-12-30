//! PAINT ON THE MODEL BEFORE SLICING: OrcaSlicer's support, seam, colour and fuzzy-skin painting, from the slice screen.
//!
//! A port of the phone's `SlicePaintView.swift` / `PaintSession`, `PaintCanvas.swift`, `HubModelsPaint.swift` and the paint half of
//! `SliceFlowModel.swift` (PLAN C3, C3b). Every sentence, every rule, every number and every request body is decided here;
//! `SlicePaint.tsx` draws and `scene3d.ts` picks a point on the model and paints a coloured skin over it.
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **Painting writes nothing.** Opening the screen is ONE read (`POST /v1/slicer/objects`, with the slice's presets so the
//!   reply lists the filaments the colour brush can use). Choosing a brush, dragging over the model, Undo and Clear are held
//!   HERE and send nothing. The strokes go with the next slice the customer asks for, as `paint` in the body of
//!   `POST /v1/slicer/slice`; the hub writes them onto a temporary copy of the file (`hub/printerpilot_hub/slicer/paint.py`),
//!   never into his file.
//! * **The wire is the phone's.** A stroke is `{kind, mode, radius_mm, points: [[x, y, z]...], filament?}` in PLATE MILLIMETRES,
//!   rounded to three places. There are no triangle ids on this wire: the hub cuts the real mesh itself, around each ball of
//!   paint (a point plus the brush radius). So the only things this side can get wrong are a point that is not on the model, a
//!   radius or a mode the hub does not take, and a point in the wrong FRAME; the first is never picked, the second and third
//!   are refused here in words and the frame is `modelpick::scene_to_plate`, the one conversion the measure tool already uses.
//! * **No painting, no key.** A slice with no strokes carries no `paint` key, so it is byte for byte the slice it always was.
//! * **Painting belongs to ONE plate of ONE file.** Strokes are points in that file's frame, so a different model or plate
//!   clears them (the phone's `objectsContextChanged`), checked again at the click that slices.
//! * **Turning, tipping, scaling or arranging the plate does NOT clear it; changing the plate NUMBER does.** The phone clears on a
//!   change of file or of plate number only (`SliceFlowModel.plateOptions.didSet`), and the hub agrees: it writes the strokes onto the
//!   triangles of the temporary copy FIRST (in the frame of the file the customer looked at, which is also the frame the paint screen
//!   draws), and only then slices that copy with the plate options, so Orca's turn carries the painted triangles with the model.
//!   Clearing on a turn would throw away work the hub keeps correct; sending the points already turned would paint the wrong place.
//! * **The hub's lists win.** Which kinds and modes are offered, the brush range and the point limit are the hub's
//!   (`paint` in the objects reply). A hub that sends none offers no painting.
//!
//! THREAT MODEL: ACCIDENTS (a stroke kept across a plate change, a brush the hub would refuse, a painting too big for one
//! slice). Not a hub that lies: it checks every stroke again, and its refusal is quoted line by line.

use crate::hub::{self, HubError};
use crate::modelpick;
use crate::slicer_settings::Req;
use crate::{with_hub, AppState};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

pub const TITLE: &str = "Paint on the model";
pub const SCREEN_TITLE: &str = "Paint";
pub const ROW_HINT: &str = "Say where support and the seam go, which filament prints which part, and where the skin is fuzzy, as in OrcaSlicer.";
pub const NOTHING_SLICED: &str = "Nothing is sliced until you tap Slice. The hub paints a copy of your file; your file is not changed.";
pub const HUB_TOO_OLD: &str = "Your Mac's hub is too old to paint on a model. Update the PrinterPilot hub on your Mac.";
pub const NOT_OFFERED: &str = "This hub did not say that it can paint, so painting is not offered. Update the PrinterPilot hub on your Mac.";
pub const NO_3D: &str = "This computer could not start 3D drawing, so the model cannot be shown to paint on.";
pub const READING_MODEL: &str = "Your Mac is reading the model…";
pub const PAINT_WORD: &str = "Paint";
pub const BRUSH_WORD: &str = "Brush";
pub const UNDO: &str = "Undo";
pub const CLEAR: &str = "Clear";
pub const CUT_NOTE: &str = "The picture shows the newest paint only. All of it is still sent.";
pub const TURN_LABEL: &str = "Turn the model instead of painting";

/// The phone's `PaintWords`, word for word.
pub const SUPPORT_NOTE: &str = "Support painting works with support switched on. If support is off, painting green switches it on for the places you painted only.";
pub const SEAM_NOTE: &str = "The seam goes where you paint blue and never where you paint orange.";
pub const COLOUR_NOTE: &str = "Painting with filament 3 makes the slice use three filaments, each printed from the head with that number. Erase gives a part back to the model's own filament.";
pub const FUZZY_NOTE: &str = "Fuzzy skin roughens the outside wall only where you paint. If fuzzy skin is switched off, it is set to painted places only.";
/// The phone says "One finger paints. Two fingers turn the model; pinch to zoom." A mouse has buttons instead of fingers.
pub const GESTURE: &str = "Drag to paint. Right-drag, or switch on Turn the model, to turn it; scroll to zoom.";

/// The brush's range on the screen (the phone's `PaintSession.radiusRange`), in millimetres of RADIUS; the slider steps by 0.5.
pub const RADIUS_MIN: f64 = 0.5;
pub const RADIUS_MAX: f64 = 20.0;
pub const RADIUS_DEFAULT: f64 = 3.0;
/// The most dabs drawn on the model at once (the newest ones). The painting itself is not limited by this.
pub const MAX_DRAWN: usize = 4096;
/// The hub's highest filament number (`paint.MAX_FILAMENT`).
pub const MAX_FILAMENT: i64 = 16;
/// How long the hub may take to read a big project: the phone's 120 s.
pub const OBJECTS_WAIT: std::time::Duration = std::time::Duration::from_secs(120);

// ------------------------------------------------------------------------------------- kinds and modes

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Supports,
    Seam,
    Colour,
    FuzzySkin,
}

impl Kind {
    pub const ALL: [Kind; 4] = [Kind::Supports, Kind::Seam, Kind::Colour, Kind::FuzzySkin];

    pub fn wire(self) -> &'static str {
        match self {
            Kind::Supports => "supports",
            Kind::Seam => "seam",
            Kind::Colour => "colour",
            Kind::FuzzySkin => "fuzzy_skin",
        }
    }

    pub fn from_wire(s: &str) -> Option<Kind> {
        Kind::ALL.into_iter().find(|k| k.wire() == s)
    }

    pub fn title(self) -> &'static str {
        match self {
            Kind::Supports => "Supports",
            Kind::Seam => "Seam",
            Kind::Colour => "Colour",
            Kind::FuzzySkin => "Fuzzy skin",
        }
    }

    /// The word in "3 colour strokes".
    pub fn word(self) -> &'static str {
        match self {
            Kind::Supports => "support",
            Kind::Seam => "seam",
            Kind::Colour => "colour",
            Kind::FuzzySkin => "fuzzy skin",
        }
    }

    /// The brush's modes for this kind, as the hub takes them (`paint.KIND_MODES`): colour and fuzzy skin have no "never here".
    pub fn modes(self) -> &'static [Mode] {
        match self {
            Kind::Colour | Kind::FuzzySkin => &[Mode::Enforce, Mode::Erase],
            _ => &[Mode::Enforce, Mode::Block, Mode::Erase],
        }
    }

    pub fn note(self) -> &'static str {
        match self {
            Kind::Supports => SUPPORT_NOTE,
            Kind::Seam => SEAM_NOTE,
            Kind::Colour => COLOUR_NOTE,
            Kind::FuzzySkin => FUZZY_NOTE,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Enforce,
    Block,
    Erase,
}

impl Mode {
    pub const ALL: [Mode; 3] = [Mode::Enforce, Mode::Block, Mode::Erase];

    pub fn wire(self) -> &'static str {
        match self {
            Mode::Enforce => "enforce",
            Mode::Block => "block",
            Mode::Erase => "erase",
        }
    }

    pub fn from_wire(s: &str) -> Option<Mode> {
        Mode::ALL.into_iter().find(|m| m.wire() == s)
    }

    /// The button's words, per kind (the phone's `PaintMode.title`).
    pub fn title(self, kind: Kind) -> &'static str {
        match (kind, self) {
            (Kind::Supports, Mode::Enforce) => "Support here",
            (Kind::Supports, Mode::Block) => "No support",
            (Kind::Seam, Mode::Enforce) => "Seam here",
            (Kind::Seam, Mode::Block) => "No seam",
            (Kind::Colour, Mode::Enforce) => "Paint",
            (Kind::FuzzySkin, Mode::Enforce) => "Fuzzy here",
            (_, Mode::Block) => "Never here",
            (_, Mode::Erase) => "Erase",
        }
    }

    /// The hub's state number (Orca's: 1 enforce, 2 block, 0 nothing). A colour stroke's state is its filament.
    pub fn state(self) -> u32 {
        match self {
            Mode::Enforce => 1,
            Mode::Block => 2,
            Mode::Erase => 0,
        }
    }
}

// ------------------------------------------------------------------------------------- what the hub says

/// What this hub can paint, from the `paint` block of the objects reply. None: an older hub, so no painting is offered.
#[derive(Debug, Clone, PartialEq)]
pub struct Caps {
    pub kinds: Vec<Kind>,
    pub modes: Vec<Mode>,
    pub radius_mm: (f64, f64),
    pub max_points: usize,
}

impl Caps {
    pub fn parse(v: Option<&Value>) -> Option<Caps> {
        let o = v?.as_object()?;
        if o.get("frame").and_then(Value::as_str) != Some("plate_mm") {
            return None;
        }
        let strs = |k: &str| -> Vec<String> {
            o.get(k).and_then(Value::as_array).map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect()).unwrap_or_default()
        };
        let kinds: Vec<Kind> = strs("kinds").iter().filter_map(|s| Kind::from_wire(s)).collect();
        let modes: Vec<Mode> = strs("modes").iter().filter_map(|s| Mode::from_wire(s)).collect();
        let r: Vec<f64> = o.get("radius_mm").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_f64).collect()).unwrap_or_default();
        if kinds.is_empty() || modes.is_empty() || r.len() != 2 || r[0] <= 0.0 || r[1] < r[0] {
            return None;
        }
        Some(Caps { kinds, modes, radius_mm: (r[0], r[1]), max_points: o.get("max_points").and_then(Value::as_u64).unwrap_or(20_000) as usize })
    }
}

/// One filament the colour brush can paint with, as the hub numbers and names it.
#[derive(Debug, Clone, PartialEq)]
pub struct Filament {
    pub number: i64,
    pub colour_hex: Option<String>,
    pub name: String,
}

impl Filament {
    /// "Filament 2: white".
    pub fn words(&self) -> String {
        format!("Filament {}: {}", self.number, self.name)
    }
}

/// The colour picker's filaments for this slice. None from a hub that sends none (or an unresolvable preset).
pub fn parse_filaments(v: Option<&Value>) -> Option<Vec<Filament>> {
    let list = v?.get("filaments")?.as_array()?;
    Some(
        list.iter()
            .filter_map(|f| {
                let number = f.get("number").and_then(|n| n.as_i64().or_else(|| n.as_str().and_then(|s| s.parse().ok())))?;
                (number >= 1).then(|| Filament {
                    number,
                    colour_hex: f.get("colour").and_then(Value::as_str).map(str::to_string),
                    name: f.get("name").and_then(Value::as_str).map(str::to_string).unwrap_or_else(|| "an unknown colour".to_string()),
                })
            })
            .collect(),
    )
}

// ------------------------------------------------------------------------------------- colours

fn rgb(r: f64, g: f64, b: f64) -> u32 {
    let c = |v: f64| (v * 255.0).round() as u32;
    (c(r) << 16) | (c(g) << 8) | c(b)
}

const GREY: u32 = 0x80_80_80;
fn green() -> u32 {
    rgb(0.16, 0.74, 0.33)
}
fn red() -> u32 {
    rgb(0.90, 0.22, 0.24)
}
fn blue() -> u32 {
    rgb(0.20, 0.48, 0.96)
}
fn orange() -> u32 {
    rgb(0.96, 0.60, 0.08)
}
fn purple() -> u32 {
    rgb(0.58, 0.30, 0.86)
}

fn hex_of(c: u32) -> String {
    format!("#{c:06x}")
}

fn parse_hex(s: &str) -> Option<u32> {
    let t = s.trim().trim_start_matches('#');
    (t.len() == 6).then(|| u32::from_str_radix(t, 16).ok()).flatten()
}

/// The colour a stroke is drawn in. The colour brush draws each filament in its own colour; the others have a fixed meaning.
fn colour_of(kind: Kind, state: u32, filaments: &[Filament]) -> u32 {
    match (kind, state) {
        (Kind::Supports, 1) => green(),
        (Kind::Supports, _) => red(),
        (Kind::Seam, 1) => blue(),
        (Kind::Seam, _) => orange(),
        (Kind::Colour, n) => filaments.iter().find(|f| f.number == n as i64).and_then(|f| f.colour_hex.as_deref()).and_then(parse_hex).unwrap_or(GREY),
        (Kind::FuzzySkin, _) => purple(),
    }
}

// ------------------------------------------------------------------------------------- strokes

/// One drag of the brush: every point it touched, one brush size, in PLATE millimetres. Later strokes paint over earlier ones.
#[derive(Debug, Clone, PartialEq)]
pub struct Stroke {
    pub kind: Kind,
    pub mode: Mode,
    pub radius_mm: f64,
    pub points: Vec<[f64; 3]>,
    /// Colour only: which of the slice's filaments paints here, 1 = the first.
    pub filament: Option<i64>,
}

fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}

impl Stroke {
    /// The hub's state for this stroke: a colour stroke's filament, else the mode's.
    pub fn state(&self) -> u32 {
        if self.kind == Kind::Colour && self.mode == Mode::Enforce {
            self.filament.unwrap_or(0).clamp(0, 255) as u32
        } else {
            self.mode.state()
        }
    }

    /// The phone's `PaintStroke.wire`, key for key.
    pub fn wire(&self) -> Value {
        let mut o = json!({
            "kind": self.kind.wire(),
            "mode": self.mode.wire(),
            "radius_mm": round3(self.radius_mm),
            "points": self.points.iter().map(|p| [round3(p[0]), round3(p[1]), round3(p[2])]).collect::<Vec<_>>(),
        });
        if self.kind == Kind::Colour && self.mode == Mode::Enforce {
            if let Some(f) = self.filament {
                o["filament"] = json!(f);
            }
        }
        o
    }
}

fn dist(a: [f64; 3], b: [f64; 3]) -> f64 {
    ((a[0] - b[0]).powi(2) + (a[1] - b[1]).powi(2) + (a[2] - b[2]).powi(2)).sqrt()
}

/// The points of a drag from `a` to `b` (both on the model), spaced at most half the radius apart. `b` is always the last.
pub fn dab_points(a: [f64; 3], b: [f64; 3], radius: f64) -> Vec<[f64; 3]> {
    let d = dist(a, b);
    let step = (radius / 2.0).max(0.05);
    let n = (d / step).ceil() as usize;
    if n <= 1 {
        return vec![b];
    }
    (1..=n)
        .map(|i| {
            let t = i as f64 / n as f64;
            [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]
        })
        .collect()
}

/// A finger that jumps further than this between two hits has left the model and come back somewhere else (or crossed a gap):
/// the two are not joined, so no paint lands in the air between them.
pub fn joins(a: [f64; 3], b: [f64; 3], radius: f64) -> bool {
    dist(a, b) <= (4.0 * radius).max(2.0)
}

/// Where the 3D view put the model, so a scene point can be turned back into a plate point and the other way (`modelpick`).
#[derive(Debug, Clone, Copy, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Place {
    pub holder: [f64; 3],
    pub turn: f64,
}

/// The inverse of `modelpick::scene_to_plate`: a plate point (Z up) as the scene point the 3D view draws it at.
pub fn plate_to_scene(p: [f64; 3], place: &Place) -> [f64; 3] {
    // file (x, y, z) -> (x, z, -y); then the holder's move; then turned about Y.
    let (bx, by, bz) = (p[0] + place.holder[0], p[2] + place.holder[1], -p[1] + place.holder[2]);
    let (s, c) = place.turn.sin_cos();
    [bx * c + bz * s, by, -bx * s + bz * c]
}

// ------------------------------------------------------------------------------------- what is held

#[derive(Debug, Clone, Copy, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    Began,
    Moved,
    Ended,
}

/// The brush and the painting of ONE plate of ONE file. Kept in `AppState`; the window holds none of it.
#[derive(Debug)]
pub struct Held {
    /// (model path, the plate being sliced; 0 = every plate) these strokes belong to.
    ctx: Option<(String, i64)>,
    strokes: Vec<Stroke>,
    stroking: bool,
    caps: Option<Caps>,
    filaments: Vec<Filament>,
    kind: Kind,
    mode: Mode,
    radius_mm: f64,
    filament: i64,
    /// Bumped when the file or plate changes, so an answer still on its way for the old one is thrown away.
    generation: u64,
}

impl Default for Held {
    fn default() -> Held {
        Held {
            ctx: None,
            strokes: Vec::new(),
            stroking: false,
            caps: None,
            filaments: Vec::new(),
            kind: Kind::Supports,
            mode: Mode::Enforce,
            radius_mm: RADIUS_DEFAULT,
            filament: 1,
            generation: 0,
        }
    }
}

impl Held {
    /// Painting is in the frame of ONE file and plate: a different one would put it somewhere else. A different context drops
    /// the strokes (and what was read for the old one). -> true when painting was dropped.
    pub fn sync(&mut self, model_path: &str, plate: i64) -> bool {
        let now = (model_path.to_string(), plate);
        if self.ctx.as_ref() == Some(&now) {
            return false;
        }
        let dropped = !self.strokes.is_empty();
        self.ctx = Some(now);
        self.strokes.clear();
        self.stroking = false;
        self.caps = None;
        self.filaments.clear();
        self.generation += 1;
        dropped
    }

    pub fn strokes(&self) -> &[Stroke] {
        &self.strokes
    }

    /// A stroke of these plate points as if he had painted it (tests only: a real one takes thousands of pointer events).
    #[cfg(test)]
    pub fn push_for_test(&mut self, points: Vec<[f64; 3]>) {
        self.strokes.push(Stroke { kind: Kind::Supports, mode: Mode::Enforce, radius_mm: 3.0, points, filament: None });
    }

    /// What the hub offers, less colour when there is only one filament to paint with.
    pub fn kinds(&self) -> Vec<Kind> {
        let hub = self.caps.as_ref().map(|c| c.kinds.clone()).unwrap_or_else(|| vec![Kind::Supports, Kind::Seam]);
        hub.into_iter().filter(|k| *k != Kind::Colour || self.filaments.len() > 1).collect()
    }

    fn modes(&self) -> Vec<Mode> {
        let hub = self.caps.as_ref().map(|c| c.modes.clone()).unwrap_or_else(|| Mode::ALL.to_vec());
        self.kind.modes().iter().copied().filter(|m| hub.contains(m)).collect()
    }

    fn radius_range(&self) -> (f64, f64) {
        match &self.caps {
            Some(c) => (RADIUS_MIN.max(c.radius_mm.0), RADIUS_MAX.min(c.radius_mm.1).max(RADIUS_MIN.max(c.radius_mm.0))),
            None => (RADIUS_MIN, RADIUS_MAX),
        }
    }

    pub fn set_caps(&mut self, caps: Option<Caps>, filaments: Option<Vec<Filament>>) {
        self.caps = caps;
        self.set_filaments(filaments.unwrap_or_default());
        let kinds = self.kinds();
        if !kinds.contains(&self.kind) {
            self.kind = kinds.first().copied().unwrap_or(Kind::Supports);
        }
        self.fix_mode();
        let (lo, hi) = self.radius_range();
        self.radius_mm = self.radius_mm.clamp(lo, hi);
    }

    fn set_filaments(&mut self, list: Vec<Filament>) {
        self.filaments = list;
        if !self.filaments.iter().any(|f| f.number == self.filament) {
            self.filament = self.filaments.first().map_or(1, |f| f.number);
        }
        if self.kind == Kind::Colour && !self.kinds().contains(&Kind::Colour) {
            self.kind = self.kinds().first().copied().unwrap_or(Kind::Supports);
            self.fix_mode();
        }
    }

    fn fix_mode(&mut self) {
        if !self.modes().contains(&self.mode) {
            self.mode = Mode::Enforce;
        }
    }

    /// Change the brush. A kind the hub does not offer, a mode the kind does not have, a filament that is not in the picker and a
    /// brush outside the range are left as they were. -> the sentence for why, when one was refused.
    pub fn brush(&mut self, change: &BrushChange) -> Option<String> {
        let mut why = None;
        if let Some(k) = &change.kind {
            match Kind::from_wire(k).filter(|k| self.kinds().contains(k)) {
                Some(k) => {
                    self.kind = k;
                    self.fix_mode();
                }
                None => why = Some(format!("{k} painting is not offered for this slice.")),
            }
        }
        if let Some(m) = &change.mode {
            match Mode::from_wire(m).filter(|m| self.modes().contains(m)) {
                Some(m) => self.mode = m,
                None => why = Some(format!("{} painting does not have that brush.", self.kind.word())),
            }
        }
        if let Some(r) = change.radius_mm {
            let (lo, hi) = self.radius_range();
            if r.is_finite() {
                self.radius_mm = r.clamp(lo, hi);
            } else {
                why = Some("That brush size is not a number.".to_string());
            }
        }
        if let Some(f) = change.filament {
            if self.filaments.iter().any(|x| x.number == f) {
                self.filament = f;
            } else {
                why = Some("The slice has no such filament to paint with.".to_string());
            }
        }
        why
    }

    fn begin(&mut self, p: [f64; 3]) {
        let colour = self.kind == Kind::Colour && self.mode == Mode::Enforce;
        self.strokes.push(Stroke {
            kind: self.kind,
            mode: self.mode,
            radius_mm: self.radius_mm,
            points: vec![p],
            filament: colour.then_some(self.filament),
        });
        self.stroking = true;
    }

    fn extend(&mut self, p: [f64; 3]) {
        let Some(s) = self.strokes.last_mut() else { return };
        let Some(last) = s.points.last().copied() else { return };
        let pts = if joins(last, p, s.radius_mm) { dab_points(last, p, s.radius_mm) } else { vec![p] };
        for q in pts {
            // a still finger adds nothing
            if s.points.last().map_or(false, |prev| dist(q, *prev) < s.radius_mm / 8.0) {
                continue;
            }
            s.points.push(q);
        }
    }

    /// The brush meets the model. `scene` are points the 3D view found UNDER the pointer (so on the model), in scene space;
    /// they become plate millimetres here. -> a sentence when a point could not be used.
    pub fn touch(&mut self, phase: Phase, scene: &[[f64; 3]], place: &Place) -> Option<String> {
        let mut why = None;
        // A press always starts a new stroke, whatever came before it.
        if phase == Phase::Began {
            self.stroking = false;
        }
        for s in scene {
            if !s.iter().all(|n| n.is_finite()) {
                why = Some("A point on the model could not be read, so it was left out.".to_string());
                continue;
            }
            let p = modelpick::scene_to_plate(*s, place.holder, place.turn);
            // A drag that started off the model begins where it first touches it.
            if self.stroking {
                self.extend(p);
            } else {
                self.begin(p);
            }
        }
        if phase == Phase::Ended {
            self.stroking = false;
        }
        why
    }

    pub fn undo(&mut self) {
        self.stroking = false;
        self.strokes.pop();
    }

    /// Clear the strokes of the kind being painted.
    pub fn clear(&mut self) {
        self.stroking = false;
        let k = self.kind;
        self.strokes.retain(|s| s.kind != k);
    }

    pub fn count(&self, kind: Kind) -> usize {
        self.strokes.iter().filter(|s| s.kind == kind).count()
    }

    fn total_points(&self) -> usize {
        self.strokes.iter().map(|s| s.points.len()).sum()
    }

    /// "Painted: 2 support strokes, 3 colour strokes", or None.
    pub fn summary(&self) -> Option<String> {
        if self.strokes.is_empty() {
            return None;
        }
        let parts: Vec<String> = Kind::ALL.iter().filter(|k| self.count(**k) > 0).map(|k| strokes_words(self.count(*k), *k)).collect();
        Some(format!("Painted: {}", parts.join(", ")))
    }

    /// The `paint` array of a slice request: every stroke, in painting order. -> Ok(None) when there is none, so the slice is as
    /// before. Anything the hub would refuse is refused HERE in words and nothing is sent.
    pub fn request(&self) -> Result<Option<Vec<Value>>, String> {
        if self.strokes.is_empty() {
            return Ok(None);
        }
        let refuse = |reason: String, fix: &str| -> String {
            HubError::Refused { status: 422, reason, fix: Some(fix.to_string()), rejected: Vec::new(), retry_after_s: None }.to_string()
        };
        for (i, s) in self.strokes.iter().enumerate() {
            let n = i + 1;
            if let Some(c) = &self.caps {
                if !c.kinds.contains(&s.kind) {
                    return Err(refuse(format!("Paint stroke {n} paints {}, which the hub cannot paint. Nothing was sliced.", s.kind.word()), "Clear it and slice again."));
                }
                if s.radius_mm < c.radius_mm.0 || s.radius_mm > c.radius_mm.1 {
                    return Err(refuse(format!("Paint stroke {n} has a brush size the hub does not take. Nothing was sliced."), "Clear it and paint it again."));
                }
            }
            if !s.mode_is_valid() {
                return Err(refuse(format!("Paint stroke {n} has a brush that {} painting does not have. Nothing was sliced.", s.kind.word()), "Clear it and paint it again."));
            }
            if s.kind == Kind::Colour && s.mode == Mode::Enforce && !s.filament.map_or(false, |f| (1..=MAX_FILAMENT).contains(&f)) {
                return Err(refuse(format!("Paint stroke {n} paints a colour but does not say which filament. Nothing was sliced."), "Choose the filament to paint with."));
            }
            if s.points.is_empty() || s.points.iter().any(|p| !p.iter().all(|v| v.is_finite())) {
                return Err(refuse(format!("A point in paint stroke {n} is not three numbers. Nothing was sliced."), "Clear it and paint it again."));
            }
        }
        let max = self.caps.as_ref().map_or(20_000, |c| c.max_points);
        if self.total_points() > max {
            return Err(refuse(format!("The painting has more than {} points. Nothing was sliced.", thousands(max)), "Paint with a bigger brush, or in fewer strokes."));
        }
        Ok(Some(self.strokes.iter().map(Stroke::wire).collect()))
    }
}

impl Stroke {
    fn mode_is_valid(&self) -> bool {
        self.kind.modes().contains(&self.mode)
    }
}

fn thousands(n: usize) -> String {
    let s = n.to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// "1 support stroke", "3 seam strokes", "2 colour strokes", "1 fuzzy skin stroke".
pub fn strokes_words(n: usize, kind: Kind) -> String {
    if n == 1 {
        format!("1 {} stroke", kind.word())
    } else {
        format!("{n} {} strokes", kind.word())
    }
}

// ------------------------------------------------------------------------------------- the slice request

/// The body of `POST /v1/slicer/objects` for the paint screen: the phone's `sliceObjectsBody` with the slice's presets, so the
/// reply also lists the filaments the colour brush can paint with. The filament goes as a list, as the phone sends it.
pub fn objects_body(model_path: &str, plate: i64, printer_id: &str, vendor: Option<&str>, machine: &str, process: &str, filament: &str) -> Value {
    let mut b = json!({ "model_path": model_path, "machine": machine, "process": process, "filament": [filament], "printer": printer_id });
    if plate > 0 {
        b["plate"] = json!(plate);
    }
    if let Some(v) = vendor {
        b["vendor"] = json!(v);
    }
    b
}

/// What a slice for `model_path` (slicing plate `sent_plate`; 0 = every plate) carries: the `paint` array, or None. Checks the
/// context first, so painting made on another file or plate is gone rather than put on a different model.
pub fn for_request(state: &AppState, model_path: &str, sent_plate: i64) -> Result<Option<Vec<Value>>, String> {
    let mut h = state.slice_paint.lock().unwrap();
    h.sync(model_path, sent_plate);
    h.request()
}

/// Put the `paint` array in a request body, when there is one. No array, no key.
pub fn attach(mut body: Value, paint: Option<Vec<Value>>) -> Value {
    if let Some(p) = paint {
        body["paint"] = Value::Array(p);
    }
    body
}

// ------------------------------------------------------------------------------------- the views

/// The Paint entry on the Objects screen, and the pill on the slice screen's Objects row.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PaintRow {
    pub title: String,
    pub subtitle: String,
    /// "Painted" once he has painted something.
    pub pill: Option<String>,
}

fn row_of(h: &Held) -> PaintRow {
    PaintRow {
        title: TITLE.to_string(),
        subtitle: h.summary().unwrap_or_else(|| ROW_HINT.to_string()),
        pill: (!h.strokes.is_empty()).then(|| "Painted".to_string()),
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Choice {
    pub id: String,
    pub title: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FilamentChip {
    pub number: i64,
    /// "2 white".
    pub label: String,
    /// "Filament 2: white".
    pub words: String,
    pub colour: String,
    pub chosen: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LegendItem {
    pub colour: String,
    pub words: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PaintView {
    pub title: String,
    pub kinds: Vec<Choice>,
    pub kind: String,
    pub modes: Vec<Choice>,
    pub mode: String,
    pub radius_mm: f64,
    pub radius_min: f64,
    pub radius_max: f64,
    pub brush_label: String,
    /// "6 mm": the brush's DIAMETER, as the phone says it.
    pub brush_text: String,
    pub filaments: Vec<FilamentChip>,
    pub legend: Vec<LegendItem>,
    pub note: String,
    pub gesture: String,
    pub footnote: String,
    pub undo: String,
    pub clear: String,
    pub turn_label: String,
    pub no_3d: String,
    pub reading_model: String,
    /// "3 seam strokes", for the kind being painted.
    pub count_text: String,
    pub can_undo: bool,
    pub can_clear: bool,
    /// Why something was not taken, or that the painting is too big for one slice. Said in words.
    pub problem: Option<String>,
    /// The paint of the kind being painted, in order, for the 3D view to draw: `[x, y, z, radius, 0xRRGGBB, on]` in SCENE
    /// space (`on` is 0 for Erase). At most `MAX_DRAWN`, the newest.
    pub dabs: Vec<[f64; 6]>,
    /// Said when the picture is cut to the newest dabs.
    pub cut_note: Option<String>,
    pub row: PaintRow,
}

fn dabs_of(h: &Held, place: &Place) -> (Vec<[f64; 6]>, bool) {
    let mut all: Vec<[f64; 6]> = Vec::new();
    for s in h.strokes.iter().filter(|s| s.kind == h.kind) {
        let on = s.mode != Mode::Erase;
        let colour = colour_of(s.kind, s.state(), &h.filaments);
        for p in &s.points {
            let c = plate_to_scene(*p, place);
            all.push([round3(c[0]), round3(c[1]), round3(c[2]), s.radius_mm, colour as f64, if on { 1.0 } else { 0.0 }]);
        }
    }
    let cut = all.len() > MAX_DRAWN;
    if cut {
        all.drain(..all.len() - MAX_DRAWN);
    }
    (all, cut)
}

fn legend_of(h: &Held) -> Vec<LegendItem> {
    let item = |c: u32, w: &str| LegendItem { colour: hex_of(c), words: w.to_string() };
    match h.kind {
        Kind::Supports => vec![item(green(), "Green: support here"), item(red(), "Red: never support here")],
        Kind::Seam => vec![item(blue(), "Blue: put the seam here"), item(orange(), "Orange: never put the seam here")],
        Kind::Colour => h.filaments.iter().map(|f| item(colour_of(Kind::Colour, f.number as u32, &h.filaments), &f.words())).collect(),
        Kind::FuzzySkin => vec![item(purple(), "Purple: fuzzy skin here")],
    }
}

fn view_of(h: &Held, place: &Place, problem: Option<String>) -> PaintView {
    let (dabs, dabs_cut) = dabs_of(h, place);
    let (lo, hi) = h.radius_range();
    let max = h.caps.as_ref().map_or(20_000, |c| c.max_points);
    let too_big = (h.total_points() > max)
        .then(|| format!("The painting has more than {} points, which is more than one slice can take. Paint with a bigger brush, or in fewer strokes.", thousands(max)));
    let n = h.count(h.kind);
    let colour_brush = h.kind == Kind::Colour && h.mode == Mode::Enforce;
    PaintView {
        title: SCREEN_TITLE.to_string(),
        kinds: h.kinds().into_iter().map(|k| Choice { id: k.wire().to_string(), title: k.title().to_string() }).collect(),
        kind: h.kind.wire().to_string(),
        modes: h.modes().into_iter().map(|m| Choice { id: m.wire().to_string(), title: m.title(h.kind).to_string() }).collect(),
        mode: h.mode.wire().to_string(),
        radius_mm: h.radius_mm,
        radius_min: lo,
        radius_max: hi,
        brush_label: BRUSH_WORD.to_string(),
        brush_text: format!("{} mm", crate::slice_objects::mm(h.radius_mm * 2.0)),
        filaments: if colour_brush {
            h.filaments
                .iter()
                .map(|f| FilamentChip {
                    number: f.number,
                    label: format!("{} {}", f.number, f.name),
                    words: f.words(),
                    colour: hex_of(colour_of(Kind::Colour, f.number as u32, &h.filaments)),
                    chosen: f.number == h.filament,
                })
                .collect()
        } else {
            Vec::new()
        },
        legend: legend_of(h),
        note: h.kind.note().to_string(),
        gesture: GESTURE.to_string(),
        footnote: NOTHING_SLICED.to_string(),
        undo: UNDO.to_string(),
        clear: CLEAR.to_string(),
        turn_label: TURN_LABEL.to_string(),
        no_3d: NO_3D.to_string(),
        reading_model: READING_MODEL.to_string(),
        count_text: strokes_words(n, h.kind),
        can_undo: !h.strokes.is_empty(),
        can_clear: n > 0,
        problem: problem.or(too_big),
        dabs,
        cut_note: dabs_cut.then(|| CUT_NOTE.to_string()),
        row: row_of(h),
    }
}

/// What he changed about the brush; every field is optional and only the ones sent are changed.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct BrushChange {
    pub kind: Option<String>,
    pub mode: Option<String>,
    pub radius_mm: Option<f64>,
    pub filament: Option<i64>,
}

// ------------------------------------------------------------------------------------- the commands' bodies

/// The entry on the Objects screen: present only when the hub said it can paint. Also where a change of file or plate is noticed.
pub fn entry_in(state: &AppState, model_path: &str, plate: i64, offered: bool) -> Option<PaintRow> {
    let mut h = state.slice_paint.lock().unwrap();
    h.sync(model_path, plate);
    offered.then(|| row_of(&h))
}

/// The pill on the slice screen's Objects row. Sends nothing. Also where a change of file or plate is noticed: the painting
/// kept for the old one is gone.
pub fn row_in(state: &AppState, model_path: &str, plate: i64) -> PaintRow {
    let mut h = state.slice_paint.lock().unwrap();
    h.sync(model_path, plate);
    row_of(&h)
}

/// Open the Paint screen: ONE read of the hub (a POST that writes nothing), naming the slice's presets so the reply lists the
/// filaments. What was painted before is kept (the strokes live here and survive the screen closing).
pub async fn open_in(state: &AppState, req: &Req, model_path: &str, plate: i64, place: &Place) -> Result<PaintView, String> {
    let generation = {
        let mut h = state.slice_paint.lock().unwrap();
        h.sync(model_path, plate);
        h.generation
    };
    let (printer_id, machine, process, filament, path) =
        (req.printer_id.clone(), req.machine.clone(), req.process.clone(), req.filament.clone(), model_path.to_string());
    let got = with_hub(state, move |hub| {
        let (printer_id, machine, process, filament, path) = (printer_id.clone(), machine.clone(), process.clone(), filament.clone(), path.clone());
        async move {
            let presets = hub.slicer_presets(&printer_id).await?;
            let vendor = crate::slicing::slice_choice(&presets, &machine, &process, &filament).map_err(HubError::Other)?;
            let body = objects_body(&path, plate, &printer_id, vendor.as_deref(), &machine, &process, &filament);
            hub.patient(OBJECTS_WAIT).slicer_objects_body(body).await
        }
    })
    .await;
    let reply = got.map_err(|e| if e.contains(hub::UNSAID_PREFIX) { HUB_TOO_OLD.to_string() } else { e })?;
    let caps = Caps::parse(reply.get("paint"));
    if caps.is_none() {
        return Err(NOT_OFFERED.to_string());
    }
    let mut h = state.slice_paint.lock().unwrap();
    if h.generation != generation {
        return Err("The file or the plate changed while the hub was being asked. Open Paint again.".to_string());
    }
    h.set_caps(caps, parse_filaments(reply.get("paint")));
    Ok(view_of(&h, place, None))
}

pub fn brush_in(state: &AppState, change: &BrushChange, place: &Place) -> PaintView {
    let mut h = state.slice_paint.lock().unwrap();
    let why = h.brush(change);
    view_of(&h, place, why)
}

pub fn touch_in(state: &AppState, phase: Phase, points: &[[f64; 3]], place: &Place) -> PaintView {
    let mut h = state.slice_paint.lock().unwrap();
    let why = h.touch(phase, points, place);
    view_of(&h, place, why)
}

pub fn undo_in(state: &AppState, place: &Place) -> PaintView {
    let mut h = state.slice_paint.lock().unwrap();
    h.undo();
    view_of(&h, place, None)
}

pub fn clear_in(state: &AppState, place: &Place) -> PaintView {
    let mut h = state.slice_paint.lock().unwrap();
    h.clear();
    view_of(&h, place, None)
}

#[cfg(test)]
mod tests;
