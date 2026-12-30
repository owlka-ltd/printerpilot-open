//! THE SKETCH PAD'S RULES, with no screen in them: what a click does to a list of points, what a drag does, and when the
//! result is a drawing the hub can build. The Mac twin of the phone's `SketchGeometry.swift`, rule for rule and sentence for
//! sentence.
//!
//! The check for "this outline crosses itself" is the SAME ONE the hub makes (`defs_sketch.outline_problem`), so the pad
//! can say so while the pointer is still moving and the hub never has to refuse a drawing it was handed. Points are
//! millimetres, [across, back] from the middle of the sketch.
//!
//! The webview draws the canvas and reports pointer positions in millimetres; every decision below is made here.

use serde::{Deserialize, Serialize};

use super::{number_text, Param};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Mode {
    Closed,
    Smooth,
    Open,
    /// Half a section, to spin round the middle line.
    Profile,
}

impl Mode {
    pub fn from_word(w: &str) -> Mode {
        match w {
            "smooth" => Mode::Smooth,
            "open" => Mode::Open,
            "profile" => Mode::Profile,
            _ => Mode::Closed,
        }
    }
}

pub type Pt = [f64; 2];

#[derive(Debug, Clone, PartialEq)]
pub struct Sketch {
    pub points: Vec<Pt>,
    pub mode: Mode,
    pub min_points: usize,
    pub max_points: usize,
    /// A point may be this far from the middle, either way (the hub's own limit).
    pub extent: f64,
    /// Snap to this many millimetres when it is above zero.
    pub snap: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Problem {
    pub message: String,
    /// The two lines to draw in red, as the index of each line's first point; empty for a problem that is not a crossing.
    pub segments: Vec<usize>,
}

impl Sketch {
    pub fn new(p: &Param, points: Vec<Pt>) -> Sketch {
        Sketch {
            points,
            mode: Mode::from_word(&p.drawing),
            min_points: p.min_points,
            max_points: p.max_points,
            extent: p.extent,
            snap: 0.0,
        }
    }

    pub fn is_closed(&self) -> bool {
        self.mode != Mode::Open
    }

    /// A point as it will be stored: inside the hub's limits, on the snap grid, and for a profile never left of the middle line.
    pub fn tidy(&self, x: f64, y: f64) -> Pt {
        let (mut x, mut y) = (x, y);
        if !x.is_finite() || !y.is_finite() {
            return [0.0, 0.0];
        }
        if self.snap > 0.0 {
            x = (x / self.snap).round() * self.snap;
            y = (y / self.snap).round() * self.snap;
        }
        if self.mode == Mode::Profile {
            x = x.max(0.0);
        }
        x = x.clamp(-self.extent, self.extent);
        y = y.clamp(-self.extent, self.extent);
        [(x * 100.0).round() / 100.0, (y * 100.0).round() / 100.0]
    }

    pub fn can_add(&self) -> bool {
        self.points.len() < self.max_points
    }

    pub fn can_remove(&self) -> bool {
        self.points.len() > self.min_points
    }

    /// Add a point where the pointer went down. Near an existing line it goes INTO that line, between its two ends, so an outline
    /// can be reshaped without rebuilding it; anywhere else it is added at the end. -> the new point's index.
    pub fn add(&mut self, x: f64, y: f64, near_edge_within: f64) -> Option<usize> {
        if !self.can_add() {
            return None;
        }
        let q = self.tidy(x, y);
        let n = self.points.len();
        if n >= 2 {
            let mut best: Option<(usize, f64)> = None;
            let segments = if self.is_closed() && n >= 3 { n } else { n - 1 };
            for i in 0..segments {
                let d = distance_to_segment(q, self.points[i], self.points[(i + 1) % n]);
                if d <= near_edge_within && d < best.map(|b| b.1).unwrap_or(f64::INFINITY) {
                    best = Some((i, d));
                }
            }
            if let Some((i, _)) = best {
                self.points.insert(i + 1, q);
                return Some(i + 1);
            }
        }
        self.points.push(q);
        Some(self.points.len() - 1)
    }

    pub fn move_to(&mut self, index: usize, x: f64, y: f64) {
        if index < self.points.len() {
            self.points[index] = self.tidy(x, y);
        }
    }

    pub fn remove(&mut self, index: usize) -> bool {
        if !self.can_remove() || index >= self.points.len() {
            return false;
        }
        self.points.remove(index);
        true
    }

    /// The index of the point nearest (x, y) within `radius` millimetres, if any.
    pub fn hit(&self, x: f64, y: f64, radius: f64) -> Option<usize> {
        let mut best: Option<(usize, f64)> = None;
        for (i, p) in self.points.iter().enumerate() {
            let d = (p[0] - x).hypot(p[1] - y);
            if d <= radius && d < best.map(|b| b.1).unwrap_or(f64::INFINITY) {
                best = Some((i, d));
            }
        }
        best.map(|b| b.0)
    }

    /// Why this cannot be built yet, in a sentence, or None when it can. Written to match the hub's own sentences.
    pub fn problem(&self) -> Option<Problem> {
        let n = self.points.len();
        if n < self.min_points {
            let more = self.min_points - n;
            return Some(Problem {
                message: if n == 0 {
                    "Tap to place the first point.".to_string()
                } else {
                    format!("Add {more} more point{} (it needs at least {}).", if more == 1 { "" } else { "s" }, self.min_points)
                },
                segments: vec![],
            });
        }
        let closed = self.is_closed();
        for i in 0..n {
            let j = (i + 1) % n;
            if (closed || j != 0) && (self.points[i][0] - self.points[j][0]).hypot(self.points[i][1] - self.points[j][1]) < 0.2 {
                return Some(Problem { message: format!("Points {} and {} are in the same place. Move one of them.", i + 1, j + 1), segments: vec![] });
            }
        }
        let segs = if closed { n } else { n - 1 };
        for i in 0..segs {
            for j in (i + 1)..segs.max(i + 1) {
                if closed && (j == i + 1 || (i == 0 && j == segs - 1)) {
                    continue;
                }
                if !closed && j == i + 1 {
                    continue;
                }
                if segments_cross(self.points[i], self.points[(i + 1) % n], self.points[j], self.points[(j + 1) % n]) {
                    return Some(Problem {
                        message: format!(
                            "The line from point {} to {} crosses the line from point {} to {}. Move a point so the outline does not cross itself.",
                            i + 1,
                            (i + 1) % n + 1,
                            j + 1,
                            (j + 1) % n + 1
                        ),
                        segments: vec![i, j],
                    });
                }
            }
        }
        if closed && self.area().abs() < 1.0 {
            return Some(Problem { message: "Those points enclose almost no area.".to_string(), segments: vec![] });
        }
        if self.mode == Mode::Profile && self.points.iter().map(|p| p[0]).fold(0.0, f64::max) < 1.0 {
            return Some(Problem { message: "The profile is flat against the middle line, so there is nothing to spin.".to_string(), segments: vec![] });
        }
        None
    }

    /// Signed area of the outline in square millimetres.
    pub fn area(&self) -> f64 {
        let n = self.points.len();
        if n < 3 {
            return 0.0;
        }
        let mut s = 0.0;
        for i in 0..n {
            let j = (i + 1) % n;
            s += self.points[i][0] * self.points[j][1] - self.points[j][0] * self.points[i][1];
        }
        s / 2.0
    }

    /// Width and height of the drawing in millimetres, or None with fewer than two points.
    pub fn size(&self) -> Option<(f64, f64)> {
        if self.points.len() < 2 {
            return None;
        }
        let (mut xl, mut xh, mut yl, mut yh) = (f64::INFINITY, f64::NEG_INFINITY, f64::INFINITY, f64::NEG_INFINITY);
        for p in &self.points {
            xl = xl.min(p[0]);
            xh = xh.max(p[0]);
            yl = yl.min(p[1]);
            yh = yh.max(p[1]);
        }
        Some((xh - xl, yh - yl))
    }

    /// A smooth curve through the points (Catmull-Rom), as many short straight pieces as it takes to look round. The hub draws
    /// its own spline through the same points; this is the preview of it while drawing.
    pub fn smooth_curve(&self, samples_per_segment: usize) -> Vec<Pt> {
        let n = self.points.len();
        if n < 3 {
            return self.points.clone();
        }
        let mut out = Vec::with_capacity(n * samples_per_segment);
        for i in 0..n {
            let p0 = self.points[(i + n - 1) % n];
            let p1 = self.points[i];
            let p2 = self.points[(i + 1) % n];
            let p3 = self.points[(i + 2) % n];
            for s in 0..samples_per_segment {
                let t = s as f64 / samples_per_segment as f64;
                let (t2, t3) = (t * t, t * t * t);
                let c = |a: f64, b: f64, cc: f64, d: f64| {
                    0.5 * ((2.0 * b) + (-a + cc) * t + (2.0 * a - 5.0 * b + 4.0 * cc - d) * t2 + (-a + 3.0 * b - 3.0 * cc + d) * t3)
                };
                out.push([c(p0[0], p1[0], p2[0], p3[0]), c(p0[1], p1[1], p2[1], p3[1])]);
            }
        }
        out
    }
}

pub fn segments_cross(a: Pt, b: Pt, c: Pt, d: Pt) -> bool {
    let orient = |p: Pt, q: Pt, r: Pt| (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]);
    let on = |p: Pt, q: Pt, r: Pt| {
        p[0].min(q[0]) - 1e-9 <= r[0] && r[0] <= p[0].max(q[0]) + 1e-9 && p[1].min(q[1]) - 1e-9 <= r[1] && r[1] <= p[1].max(q[1]) + 1e-9
    };
    let (o1, o2, o3, o4) = (orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b));
    if ((o1 > 0.0) != (o2 > 0.0)) && ((o3 > 0.0) != (o4 > 0.0)) && o1 != 0.0 && o2 != 0.0 && o3 != 0.0 && o4 != 0.0 {
        return true;
    }
    (o1 == 0.0 && on(a, b, c)) || (o2 == 0.0 && on(a, b, d)) || (o3 == 0.0 && on(c, d, a)) || (o4 == 0.0 && on(c, d, b))
}

pub fn distance_to_segment(p: Pt, a: Pt, b: Pt) -> f64 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len2 = dx * dx + dy * dy;
    if len2 == 0.0 {
        return (p[0] - a[0]).hypot(p[1] - a[1]);
    }
    let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2).clamp(0.0, 1.0);
    ((p[0] - a[0]) - t * dx).hypot((p[1] - a[1]) - t * dy)
}

// ------------------------------------------------------------------------------------- what the pad is told

/// What one pointer does to the drawing, as the webview reports it. Positions are millimetres.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "op", rename_all = "camelCase")]
pub enum Action {
    /// Just look: the drawing as it stands.
    View,
    Add { x: f64, y: f64, tolerance: f64 },
    Move { index: usize, x: f64, y: f64 },
    Remove { index: usize },
    /// Which point is under the pointer? Changes nothing; the answer is `index`.
    Hit { x: f64, y: f64, radius: f64 },
    /// A number typed into the Numbers view. Exact: typed numbers are never snapped. `axis` is "across" or "back".
    Coordinate { index: usize, axis: String, text: String },
    /// "Add a point" in the Numbers view: ten millimetres along from the last one.
    AddNext,
    Clear,
    Replace { points: Vec<Pt> },
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SketchView {
    pub points: Vec<Pt>,
    pub mode: Mode,
    /// Joined up at the end (everything but an open line).
    pub closed: bool,
    /// The smooth curve through the points to draw, when the drawing is a smooth one with enough points.
    pub curve: Option<Vec<Pt>>,
    pub problem: Option<Problem>,
    /// "40 × 30 mm   ·   5 points": said when nothing is wrong and there is something to measure.
    pub size_text: Option<String>,
    /// "5 of 64 points".
    pub count_text: String,
    pub can_add: bool,
    pub can_remove: bool,
    /// Done is lit only for a drawing the hub can build.
    pub can_finish: bool,
    /// The point an action created or found.
    pub index: Option<usize>,
    /// A number the pad could not use, in words.
    pub note: Option<String>,
    /// The hub's own words for the half-section drawing's middle line.
    pub profile_note: Option<&'static str>,
}

pub const PROFILE_NOTE: &str = "middle: the shape spins round this line";
pub const EMPTY_HINT: &str = "Tap to place the first point";

/// Apply one action to a drawing and say what it looks like now. Pure.
pub fn run(p: &Param, points: Vec<Pt>, snap: f64, action: &Action) -> SketchView {
    let mut s = Sketch::new(p, points);
    s.snap = snap.max(0.0);
    let mut index = None;
    let mut note = None;
    match action {
        Action::View => {}
        Action::Add { x, y, tolerance } => index = s.add(*x, *y, tolerance.max(0.0)),
        Action::Move { index: i, x, y } => {
            s.move_to(*i, *x, *y);
            index = Some(*i).filter(|i| *i < s.points.len());
        }
        Action::Remove { index: i } => {
            s.remove(*i);
        }
        Action::Hit { x, y, radius } => index = s.hit(*x, *y, *radius),
        Action::Coordinate { index: i, axis, text } => {
            if *i < s.points.len() {
                let cleaned = text.replace(',', ".");
                match cleaned.trim().parse::<f64>().ok().filter(|v| v.is_finite()) {
                    None => note = Some("That is not a number.".to_string()),
                    Some(v) => {
                        let old = s.points[*i];
                        let mut typed = s.clone();
                        typed.snap = 0.0;
                        let (x, y) = if axis == "across" { (v, old[1]) } else { (old[0], v) };
                        typed.move_to(*i, x, y);
                        if typed.points != s.points {
                            s.points = typed.points;
                        }
                        index = Some(*i);
                    }
                }
            }
        }
        Action::AddNext => {
            if s.can_add() {
                let last = s.points.last().copied().unwrap_or([0.0, 0.0]);
                // Exact too: this is the Numbers view, so the new point is where the number says, not on the snap grid.
                let keep = s.snap;
                s.snap = 0.0;
                index = s.add(last[0] + 10.0, last[1], 0.0);
                s.snap = keep;
            }
        }
        Action::Clear => s.points.clear(),
        Action::Replace { points } => s.points = points.iter().map(|q| s.tidy(q[0], q[1])).collect(),
    }
    view(&s, index, note)
}

pub fn view(s: &Sketch, index: Option<usize>, note: Option<String>) -> SketchView {
    let problem = s.problem();
    let size_text = if problem.is_none() {
        s.size().map(|(w, h)| format!("{} \u{00D7} {} mm   \u{00B7}   {} points", number_text(w.round()), number_text(h.round()), s.points.len()))
    } else {
        None
    };
    SketchView {
        points: s.points.clone(),
        mode: s.mode,
        closed: s.is_closed(),
        curve: (s.mode == Mode::Smooth && s.points.len() >= 3).then(|| s.smooth_curve(14)),
        can_finish: problem.is_none(),
        problem,
        size_text,
        count_text: format!("{} of {} points", s.points.len(), s.max_points),
        can_add: s.can_add(),
        can_remove: s.can_remove(),
        index,
        note,
        profile_note: (s.mode == Mode::Profile).then_some(PROFILE_NOTE),
    }
}
