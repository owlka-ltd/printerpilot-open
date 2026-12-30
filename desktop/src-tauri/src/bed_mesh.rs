//! MAINSAIL-GRADE BED MESH on the desktop: the numbers and words behind the bed screen. A port of the phone's
//! `BedMeshAnalysis.swift` (the maths, with the same bands and the same sentences) plus the compare list and the compare load
//! from `BedMeshView.swift`. Rust decides, React renders: the screen asks `display` for everything it draws and says nothing of
//! its own.
//!
//! Everything works in BED MILLIMETRES, never in grid indices. Klipper's adaptive meshes cover only the part of the bed a print
//! uses, so two meshes from two prints usually cover different rectangles at different spacings. Comparing index [3][4] of one
//! with [3][4] of the other would subtract two different places on the bed.
//!
//! READ ONLY. Nothing here reaches a printer; the only network use is two reads of the hub's ledger (`ledger_attempts`,
//! `ledger_bed_mesh`), both made by the commands in `lib.rs`.
//!
//! THREAT MODEL: accidents (a short row, a mesh from another grid, a hub that sent no measured points). Not a hostile hub.

use chrono::TimeZone;
use serde::Serialize;
use serde_json::{json, Value};

// ------------------------------------------------------------------------------------------------ the mesh

/// One point on the bed: where it is, in bed millimetres, and its height in millimetres.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct BedPoint {
    pub x: f64,
    pub y: f64,
    pub z: f64,
}

/// The hub's `GET /v1/printers/{id}/bed-mesh` (and the ledger's recorded copy): `mesh[y][x]` is millimetres of deviation from flat.
#[derive(Debug, Clone, PartialEq)]
pub struct BedMesh {
    pub heights: Vec<Vec<f64>>,
    pub min_xy: Vec<f64>,
    pub max_xy: Vec<f64>,
    pub profile: Option<String>,
    /// The points the probe actually MEASURED, row-major like `heights`, over the same extent. Empty when none were sent.
    pub probed: Vec<Vec<f64>>,
}

fn grid_of(v: Option<&Value>) -> Option<Vec<Vec<f64>>> {
    v?.as_array()?
        .iter()
        .map(|r| r.as_array().and_then(|r| r.iter().map(Value::as_f64).collect::<Option<Vec<f64>>>()))
        .collect()
}

fn pair_of(v: Option<&Value>) -> Vec<f64> {
    v.and_then(Value::as_array)
        .and_then(|a| a.iter().map(Value::as_f64).collect::<Option<Vec<f64>>>())
        .unwrap_or_else(|| vec![0.0, 0.0])
}

impl BedMesh {
    pub fn new(heights: Vec<Vec<f64>>, min_xy: [f64; 2], max_xy: [f64; 2]) -> Self {
        BedMesh { heights, min_xy: min_xy.to_vec(), max_xy: max_xy.to_vec(), profile: None, probed: Vec::new() }
    }

    /// The phone's decoder: `mesh` is required, `min`/`max` default to 0,0 and `probed` to none, so an older reply still reads.
    pub fn from_value(v: &Value) -> Option<BedMesh> {
        Some(BedMesh {
            heights: grid_of(v.get("mesh"))?,
            min_xy: pair_of(v.get("min")),
            max_xy: pair_of(v.get("max")),
            profile: v.get("profile").and_then(Value::as_str).map(str::to_string),
            probed: grid_of(v.get("probed")).unwrap_or_default(),
        })
    }

    pub fn to_value(&self) -> Value {
        json!({"mesh": self.heights, "min": self.min_xy, "max": self.max_xy, "profile": self.profile, "probed": self.probed})
    }

    pub fn rows(&self) -> usize {
        self.heights.len()
    }
    pub fn cols(&self) -> usize {
        self.heights.first().map_or(0, Vec::len)
    }
    /// Every row the same length, checked rather than assumed.
    pub fn is_usable(&self) -> bool {
        self.rows() >= 2 && self.cols() >= 2 && self.heights.iter().all(|r| r.len() == self.cols())
    }
    pub fn min_x(&self) -> f64 {
        self.min_xy.first().copied().unwrap_or(0.0)
    }
    pub fn min_y(&self) -> f64 {
        self.min_xy.get(1).copied().unwrap_or(0.0)
    }
    pub fn max_x(&self) -> f64 {
        self.max_xy.first().copied().unwrap_or(0.0)
    }
    pub fn max_y(&self) -> f64 {
        self.max_xy.get(1).copied().unwrap_or(0.0)
    }

    /// Bed X of a column. The grid spans `min`...`max` evenly, first point to last point, as Klipper lays it out.
    pub fn x(&self, col: usize) -> f64 {
        let c = self.cols();
        if c > 1 {
            self.min_x() + col as f64 / (c - 1) as f64 * (self.max_x() - self.min_x())
        } else {
            self.min_x()
        }
    }
    /// Bed Y of a row (row 0 is the FRONT of the bed, the lowest Y).
    pub fn y(&self, row: usize) -> f64 {
        let r = self.rows();
        if r > 1 {
            self.min_y() + row as f64 / (r - 1) as f64 * (self.max_y() - self.min_y())
        } else {
            self.min_y()
        }
    }

    /// Every grid point as a point on the bed.
    pub fn points(&self) -> Vec<BedPoint> {
        if !self.is_usable() {
            return Vec::new();
        }
        let mut out = Vec::with_capacity(self.rows() * self.cols());
        for r in 0..self.rows() {
            let y = self.y(r);
            for c in 0..self.cols() {
                out.push(BedPoint { x: self.x(c), y, z: self.heights[r][c] });
            }
        }
        out
    }

    /// The probed matrix as a mesh of its own (same extent, coarser), or `None` when none was sent or it is malformed.
    pub fn probed_mesh(&self) -> Option<BedMesh> {
        let m = BedMesh {
            heights: self.probed.clone(),
            min_xy: self.min_xy.clone(),
            max_xy: self.max_xy.clone(),
            profile: self.profile.clone(),
            probed: self.probed.clone(),
        };
        m.is_usable().then_some(m)
    }

    pub fn probed_points(&self) -> Vec<BedPoint> {
        self.probed_mesh().map(|m| m.points()).unwrap_or_default()
    }

    /// The same grid with every height replaced. The measured points go through the same function, so a transform of the
    /// surface (tilt taken away) moves the dots drawn on it with it.
    pub fn mapped(&self, f: impl Fn(BedPoint) -> f64) -> BedMesh {
        let apply = |g: &Vec<Vec<f64>>| -> Vec<Vec<f64>> {
            let r = g.len();
            let c = g.first().map_or(0, Vec::len);
            if r < 1 || c < 1 {
                return g.clone();
            }
            g.iter()
                .enumerate()
                .map(|(ri, row)| {
                    let y = if r > 1 { self.min_y() + ri as f64 / (r - 1) as f64 * (self.max_y() - self.min_y()) } else { self.min_y() };
                    row.iter()
                        .enumerate()
                        .map(|(ci, z)| {
                            let x = if c > 1 { self.min_x() + ci as f64 / (c - 1) as f64 * (self.max_x() - self.min_x()) } else { self.min_x() };
                            f(BedPoint { x, y, z: *z })
                        })
                        .collect()
                })
                .collect()
        };
        BedMesh {
            heights: apply(&self.heights),
            min_xy: self.min_xy.clone(),
            max_xy: self.max_xy.clone(),
            profile: self.profile.clone(),
            probed: apply(&self.probed),
        }
    }

    /// The sentence under the picture: plain millimetres, no verdict (the phone's `BedMesh.summary`).
    pub fn summary(&self) -> String {
        match BedMeshStats::of(self) {
            Some(s) => format!("{:.3} mm between the lowest and highest point, across {} × {} measurements.", s.range(), self.cols(), self.rows()),
            None => String::new(),
        }
    }
}

// ------------------------------------------------------------------------------------------------ the numbers

/// Lowest, highest, range, mean and standard deviation of a set of heights, in millimetres.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BedMeshStats {
    pub lowest: f64,
    pub highest: f64,
    pub mean: f64,
    /// POPULATION standard deviation (divide by n, not n - 1): the mesh is the whole bed as measured, not a sample.
    pub standard_deviation: f64,
    pub count: usize,
}

impl BedMeshStats {
    pub fn range(&self) -> f64 {
        self.highest - self.lowest
    }

    /// `None` for no values. Non-finite values are skipped rather than allowed to turn every number into NaN.
    pub fn of_values(values: &[f64]) -> Option<BedMeshStats> {
        let (mut n, mut sum, mut lo, mut hi) = (0usize, 0.0, f64::INFINITY, f64::NEG_INFINITY);
        for v in values.iter().filter(|v| v.is_finite()) {
            n += 1;
            sum += v;
            lo = lo.min(*v);
            hi = hi.max(*v);
        }
        if n == 0 {
            return None;
        }
        let mean = sum / n as f64;
        let sq: f64 = values.iter().filter(|v| v.is_finite()).map(|v| (v - mean) * (v - mean)).sum();
        Some(BedMeshStats { lowest: lo, highest: hi, mean, standard_deviation: (sq / n as f64).sqrt(), count: n })
    }

    pub fn of(mesh: &BedMesh) -> Option<BedMeshStats> {
        let all: Vec<f64> = mesh.heights.iter().flatten().copied().collect();
        Self::of_values(&all)
    }
}

/// The plain sentence under the numbers. THE BANDS are set against a 0.2 mm first layer on a 0.4 mm nozzle (the phone's
/// reasoning, `BedMeshVerdict`): under 0.05 / 0.10 / 0.20 / 0.40 mm. They are GUIDANCE: the sentence says "most prints", never
/// "pass" or "fail", and the millimetres are always shown beside it.
pub fn flatness(range: f64, label: &str) -> String {
    let words = if range < 0.05 {
        "very flat, the mesh has almost nothing to correct"
    } else if range < 0.10 {
        "flat, fine for any print"
    } else if range < 0.20 {
        "flat enough for most prints"
    } else if range < 0.40 {
        "uneven; the mesh corrects it, but a wide first layer may show it, so levelling the bed is worth a look"
    } else {
        "very uneven; worth levelling the bed before a big print"
    };
    format!("{label} {range:.3} mm: {words}.")
}

/// For a DIFFERENCE between two meshes the number that matters is the largest change anywhere, either way. A Klipper probe
/// repeats to about 0.005-0.02 mm, so under 0.02 mm is "the same bed measured twice".
pub fn change(largest: f64) -> String {
    let words = if largest < 0.02 {
        "the bed has hardly changed; that is within what the probe repeats to"
    } else if largest < 0.05 {
        "a small change, normal from one print to the next"
    } else if largest < 0.10 {
        "a noticeable change; worth measuring again before a big print"
    } else {
        "a large change; the bed, its sheet or its mounting has moved"
    };
    format!("Largest change {largest:.3} mm: {words}.")
}

// ------------------------------------------------------------------------------------------------ tilt

/// The flat plane that best fits a set of points (least squares): `z = mean + slope_x * (x - centre_x) + slope_y * (y - centre_y)`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BedPlane {
    pub centre_x: f64,
    pub centre_y: f64,
    pub mean: f64,
    /// Millimetres of height per millimetre along X and along Y.
    pub slope_x: f64,
    pub slope_y: f64,
}

impl BedPlane {
    pub fn z(&self, x: f64, y: f64) -> f64 {
        self.mean + self.slope_x * (x - self.centre_x) + self.slope_y * (y - self.centre_y)
    }

    /// `None` when the points do not span a plane (fewer than three, or all on one line). Centred on the points' own middle
    /// before solving, so there is no big-number cancellation (bed coordinates are hundreds of mm, heights hundredths).
    pub fn fit(points: &[BedPoint]) -> Option<BedPlane> {
        let pts: Vec<&BedPoint> = points.iter().filter(|p| p.x.is_finite() && p.y.is_finite() && p.z.is_finite()).collect();
        if pts.len() < 3 {
            return None;
        }
        let n = pts.len() as f64;
        let cx = pts.iter().map(|p| p.x).sum::<f64>() / n;
        let cy = pts.iter().map(|p| p.y).sum::<f64>() / n;
        let cz = pts.iter().map(|p| p.z).sum::<f64>() / n;
        let (mut sxx, mut sxy, mut syy, mut sxz, mut syz) = (0.0, 0.0, 0.0, 0.0, 0.0);
        for p in &pts {
            let (dx, dy, dz) = (p.x - cx, p.y - cy, p.z - cz);
            sxx += dx * dx;
            sxy += dx * dy;
            syy += dy * dy;
            sxz += dx * dz;
            syz += dy * dz;
        }
        let det = sxx * syy - sxy * sxy;
        if det.abs() <= 1e-12 * (sxx * syy).max(1e-300) {
            return None;
        }
        Some(BedPlane { centre_x: cx, centre_y: cy, mean: cz, slope_x: (sxz * syy - syz * sxy) / det, slope_y: (syz * sxx - sxz * sxy) / det })
    }
}

// ------------------------------------------------------------------------------------------------ resampling and difference

/// How far outside a mesh's extent a point may sit and still count as inside: floating-point noise in the extents the printer
/// reports (SV08 says 368.17600000000004), not a licence to extrapolate.
pub const TOLERANCE: f64 = 0.01;

/// The mesh's height at a bed position, by BILINEAR interpolation between its four nearest points. `None` outside the mesh:
/// a height is never invented for a place it did not measure.
pub fn height_at(mesh: &BedMesh, x: f64, y: f64) -> Option<f64> {
    if !mesh.is_usable() {
        return None;
    }
    let (w, d) = (mesh.max_x() - mesh.min_x(), mesh.max_y() - mesh.min_y());
    if !(w > 0.0 && d > 0.0)
        || x < mesh.min_x() - TOLERANCE
        || x > mesh.max_x() + TOLERANCE
        || y < mesh.min_y() - TOLERANCE
        || y > mesh.max_y() + TOLERANCE
    {
        return None;
    }
    let fx = ((x - mesh.min_x()) / w).clamp(0.0, 1.0) * (mesh.cols() - 1) as f64;
    let fy = ((y - mesh.min_y()) / d).clamp(0.0, 1.0) * (mesh.rows() - 1) as f64;
    let c0 = (fx.floor() as usize).min(mesh.cols() - 2);
    let r0 = (fy.floor() as usize).min(mesh.rows() - 2);
    let (tx, ty) = (fx - c0 as f64, fy - r0 as f64);
    let h = &mesh.heights;
    let front = h[r0][c0] * (1.0 - tx) + h[r0][c0 + 1] * tx;
    let back = h[r0 + 1][c0] * (1.0 - tx) + h[r0 + 1][c0 + 1] * tx;
    Some(front * (1.0 - ty) + back * ty)
}

/// Two meshes share a grid when they have the same shape over the same extent: then index [r][c] is the same place on both.
pub fn same_grid(a: &BedMesh, b: &BedMesh) -> bool {
    a.rows() == b.rows()
        && a.cols() == b.cols()
        && (a.min_x() - b.min_x()).abs() <= TOLERANCE
        && (a.min_y() - b.min_y()).abs() <= TOLERANCE
        && (a.max_x() - b.max_x()).abs() <= TOLERANCE
        && (a.max_y() - b.max_y()).abs() <= TOLERANCE
}

/// `current - earlier`, on the CURRENT mesh's points. Positive means the bed is higher there now than it was.
#[derive(Debug, Clone, PartialEq)]
pub struct BedMeshDifference {
    pub mesh: BedMesh,
    /// The earlier mesh was on a different grid, so its heights were estimated at this mesh's points (bilinear).
    pub resampled: bool,
    /// Only part of the current mesh is covered by the earlier one, so only that part is shown.
    pub cropped: bool,
}

impl BedMeshDifference {
    /// `None` when the meshes overlap in fewer than 2 x 2 of the current mesh's points: there is nothing to compare.
    pub fn between(current: &BedMesh, earlier: &BedMesh) -> Option<BedMeshDifference> {
        if !current.is_usable() || !earlier.is_usable() {
            return None;
        }
        if same_grid(current, earlier) {
            let h = current
                .heights
                .iter()
                .zip(&earlier.heights)
                .map(|(a, b)| a.iter().zip(b).map(|(x, y)| x - y).collect())
                .collect();
            let mut mesh = BedMesh::new(h, [current.min_x(), current.min_y()], [current.max_x(), current.max_y()]);
            mesh.min_xy = current.min_xy.clone();
            mesh.max_xy = current.max_xy.clone();
            mesh.profile = current.profile.clone();
            return Some(BedMeshDifference { mesh, resampled: false, cropped: false });
        }
        let cols: Vec<usize> = (0..current.cols()).filter(|c| {
            let x = current.x(*c);
            x >= earlier.min_x() - TOLERANCE && x <= earlier.max_x() + TOLERANCE
        }).collect();
        let rows: Vec<usize> = (0..current.rows()).filter(|r| {
            let y = current.y(*r);
            y >= earlier.min_y() - TOLERANCE && y <= earlier.max_y() + TOLERANCE
        }).collect();
        // Both are contiguous runs: a grid's columns are evenly spaced and the earlier extent is one interval.
        if cols.len() < 2 || rows.len() < 2 {
            return None;
        }
        let (c0, c1, r0, r1) = (cols[0], *cols.last()?, rows[0], *rows.last()?);
        let mut h = Vec::with_capacity(rows.len());
        for r in r0..=r1 {
            let y = current.y(r);
            let mut row = Vec::with_capacity(cols.len());
            for c in c0..=c1 {
                let then = height_at(earlier, current.x(c), y)?;
                row.push(current.heights[r][c] - then);
            }
            h.push(row);
        }
        let mut mesh = BedMesh::new(h, [current.x(c0), current.y(r0)], [current.x(c1), current.y(r1)]);
        mesh.profile = current.profile.clone();
        Some(BedMeshDifference { mesh, resampled: true, cropped: rows.len() < current.rows() || cols.len() < current.cols() })
    }
}

// ------------------------------------------------------------------------------------------------ what the screen draws

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    Smoothed,
    Probed,
}

impl Source {
    pub fn parse(s: &str) -> Result<Source, String> {
        match s {
            "smoothed" => Ok(Source::Smoothed),
            "probed" => Ok(Source::Probed),
            other => Err(format!("The bed screen asked for a surface it does not know ({other}). Nothing was drawn.")),
        }
    }
}

/// Everything the bed screen draws for one choice of options, worked out once.
#[derive(Debug, Clone, PartialEq)]
pub struct BedMeshDisplay {
    /// The surface to draw (smoothed or probed; tilt removed or not; or the difference from an earlier mesh).
    pub mesh: BedMesh,
    /// The measured points, in the same frame as `mesh` (tilt removed with it). Empty when comparing.
    pub points: Vec<BedPoint>,
    pub stats: BedMeshStats,
    pub verdict: String,
    /// Plain sentences saying what is being shown and what was done to it.
    pub notes: Vec<String>,
    pub is_difference: bool,
}

impl BedMeshDisplay {
    /// `earlier` is the mesh recorded when an earlier print began, `earlier_name` how to name it.
    pub fn make(current: &BedMesh, source: Source, remove_tilt: bool, earlier: Option<&BedMesh>, earlier_name: Option<&str>) -> Option<BedMeshDisplay> {
        if !current.is_usable() {
            return None;
        }
        let mut notes: Vec<String> = Vec::new();
        let probed_now = current.probed_mesh();
        let mut surface = current.clone();
        if source == Source::Probed {
            match &probed_now {
                Some(p) => surface = p.clone(),
                None => notes.push("This printer did not send its measured points, so the smoothed surface is shown.".to_string()),
            }
        }
        let mut points = if source == Source::Probed && probed_now.is_some() { surface.points() } else { current.probed_points() };
        let mut is_difference = false;

        if let Some(earlier) = earlier {
            let mut then = earlier.clone();
            if source == Source::Probed {
                match earlier.probed_mesh() {
                    Some(p) => then = p,
                    None => notes.push("The earlier mesh has no measured points kept, so its smoothed surface is used.".to_string()),
                }
            }
            let diff = BedMeshDifference::between(&surface, &then)?;
            surface = diff.mesh.clone();
            points = Vec::new();
            is_difference = true;
            let name = earlier_name.unwrap_or("the earlier mesh");
            notes.push(format!("Showing how the bed changed since {name}: red is higher now than then, blue is lower now, pale is unchanged."));
            if diff.resampled {
                notes.push("The two meshes were measured on different grids, so the earlier heights were estimated at today's points by blending its four nearest points (bilinear).".to_string());
            }
            if diff.cropped {
                notes.push(format!(
                    "Only the part of the bed both meshes cover is shown: X {:.0} to {:.0} mm, Y {:.0} to {:.0} mm.",
                    surface.min_x(), surface.max_x(), surface.min_y(), surface.max_y()
                ));
            }
        }

        let mut tilted = false;
        if remove_tilt {
            if let Some(plane) = BedPlane::fit(&surface.points()) {
                tilted = true;
                surface = surface.mapped(|p| p.z - plane.z(p.x, p.y));
                points = points.iter().map(|p| BedPoint { x: p.x, y: p.y, z: p.z - plane.z(p.x, p.y) }).collect();
                let across_x = plane.slope_x * (surface.max_x() - surface.min_x());
                let across_y = plane.slope_y * (surface.max_y() - surface.min_y());
                notes.push(format!(
                    "Tilt removed: the best-fit flat plane is taken away, so this is the bed's own shape. It leaned {across_x:.3} mm from left to right and {across_y:.3} mm from front to back ({}).",
                    if is_difference { "the change in lean between the two" } else { "levelling or Z tilt adjusts that part" }
                ));
            }
        }

        let stats = BedMeshStats::of(&surface)?;
        let verdict = if is_difference {
            change(stats.lowest.abs().max(stats.highest.abs()))
        } else {
            flatness(stats.range(), if tilted { "Range without tilt" } else { "Range" })
        };
        Some(BedMeshDisplay { mesh: surface, points, stats, verdict, notes, is_difference })
    }

    /// "Lowest", "-0.067 mm" and so on, in the order the screen shows them.
    pub fn stat_rows(&self) -> Vec<(String, String)> {
        let s = &self.stats;
        // A mean of -0.0000004 (tilt removed) must not read "-0.000": rounded to the shown precision first.
        let mean = if s.mean.abs() < 0.0005 { 0.0 } else { s.mean };
        vec![
            ("Lowest".to_string(), format!("{:+.3} mm", s.lowest)),
            ("Highest".to_string(), format!("{:+.3} mm", s.highest)),
            ("Range".to_string(), format!("{:.3} mm", s.range())),
            ("Mean".to_string(), format!("{:+.3} mm", mean)),
            ("Standard deviation".to_string(), format!("{:.3} mm", s.standard_deviation)),
        ]
    }

    /// Five numbers from the lowest point to the highest, written under the colour bar.
    pub fn scale_labels(&self) -> Vec<String> {
        let (lo, hi) = (self.stats.lowest, self.stats.highest);
        (0..5).map(|i| format!("{:+.3}", lo + (hi - lo) * i as f64 / 4.0)).collect()
    }

    pub fn scale_note(&self) -> &'static str {
        if self.is_difference {
            "Millimetres of change. Blue is lower now, red is higher now, pale is unchanged."
        } else {
            "Millimetres from flat. Blue is below flat, red is above, pale is flat."
        }
    }
}

// ------------------------------------------------------------------------------------------------ the flat map's geometry

/// Where things sit on the flat map. Each grid point owns one equal cell, so point (row, col) is centred at
/// ((col + 0.5) / cols, ...). The BACK of the bed (highest Y) is at the TOP, as you look down at it standing in front of the
/// printer, which is how Mainsail and Fluidd draw it.
pub fn position(mesh: &BedMesh, x: f64, y: f64) -> (f64, f64) {
    let (w, d) = (mesh.max_x() - mesh.min_x(), mesh.max_y() - mesh.min_y());
    let fc = if w > 0.0 { (x - mesh.min_x()) / w * (mesh.cols() as f64 - 1.0) } else { 0.0 };
    let fr = if d > 0.0 { (y - mesh.min_y()) / d * (mesh.rows() as f64 - 1.0) } else { 0.0 };
    ((fc + 0.5) / mesh.cols() as f64, 1.0 - (fr + 0.5) / mesh.rows() as f64)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Pick {
    pub row: usize,
    pub col: usize,
    pub point: BedPoint,
}

/// The grid point under a click at a normalised position (0...1, top-left origin).
pub fn pick(mesh: &BedMesh, nx: f64, ny: f64) -> Option<Pick> {
    if !mesh.is_usable() || !nx.is_finite() || !ny.is_finite() {
        return None;
    }
    let col = ((nx * mesh.cols() as f64).floor().max(0.0) as usize).min(mesh.cols() - 1);
    let row_from_top = ((ny * mesh.rows() as f64).floor().max(0.0) as usize).min(mesh.rows() - 1);
    let row = mesh.rows() - 1 - row_from_top;
    Some(Pick { row, col, point: BedPoint { x: mesh.x(col), y: mesh.y(row), z: mesh.heights[row][col] } })
}

/// The readout for a picked point.
pub fn readout(p: &BedPoint, measured: bool, difference: bool) -> String {
    let what = if difference { "change" } else if measured { "measured" } else { "smoothed" };
    format!("X {:.1} mm, Y {:.1} mm: {:+.3} mm ({what})", p.x, p.y, p.z)
}

/// How much the 3D height is exaggerated so the shape is visible: the tallest feature stands about a sixth of the bed's width
/// proud (the phone's `BedMeshScene.heightExaggeration`, with its `dimensions` width).
pub fn exaggeration(mesh: &BedMesh) -> f64 {
    let range = BedMeshStats::of(mesh).map_or(0.0, |s| s.range());
    let width = mesh.max_x().max(1.0) - mesh.min_x();
    if range > 0.0 && width > 0.0 {
        (width / 6.0) / range
    } else {
        1.0
    }
}

/// "heights drawn 240× real": the exaggeration the picture is using, so the slider's effect has a number.
pub fn height_words(exaggeration: f64, scale: f64) -> String {
    let x = exaggeration * scale;
    if x >= 10.0 {
        format!("heights drawn {x:.0}× real")
    } else {
        format!("heights drawn {x:.1}× real")
    }
}

pub const MAP_HINT: &str = "Click the map for the height at any point.";
pub const MAP_LABEL: &str = "A flat map of the bed seen from above, back of the bed at the top. Blue is low, red is high, pale is flat. Click a point for its height.";

// ------------------------------------------------------------------------------------------------ the compare list

/// An earlier mesh the bed can be compared with: the one the hub recorded when a print on this printer began.
#[derive(Debug, Clone, PartialEq)]
pub struct Earlier {
    pub attempt_id: String,
    pub started_at: chrono::DateTime<chrono::Utc>,
    pub file: Option<String>,
}

impl Earlier {
    /// "21 Oct 23:22 · Saxon_Helmet_120pct" (the file name without its extension, cut to fit a menu), in the zone given.
    pub fn title_in<Tz: TimeZone>(&self, tz: &Tz) -> String
    where
        Tz::Offset: std::fmt::Display,
    {
        let date = self.started_at.with_timezone(tz).format("%-d %b %H:%M").to_string();
        let Some(file) = self.file.as_deref().filter(|f| !f.is_empty()) else { return date };
        let mut name = match file.rfind('.') {
            Some(i) if i > 0 && !file[i..].contains('/') => file[..i].to_string(),
            _ => file.to_string(),
        };
        if name.chars().count() > 28 {
            name = name.chars().take(27).collect::<String>() + "…";
        }
        format!("{date} · {name}")
    }
}

/// Recorded prints that have a mesh, newest first, at most `limit`. Reads FOUR keys of each record and nothing else: the full
/// list is 50 MB for the SV08 Max (almost all finish-time predictions), so a record that cannot be read otherwise still reads.
pub fn earlier_from(attempts: &[Value], limit: usize) -> Vec<Earlier> {
    let mut out: Vec<Earlier> = attempts
        .iter()
        .filter(|a| a.get("bed_mesh_status").and_then(Value::as_str) == Some("captured"))
        .filter_map(|a| {
            Some(Earlier {
                attempt_id: a.get("attempt_id")?.as_str()?.to_string(),
                started_at: crate::jobs::parse_ts(a.get("started_at")?.as_str()?)?,
                file: a.get("printer_file").and_then(Value::as_str).map(str::to_string),
            })
        })
        .collect();
    out.sort_by(|a, b| b.started_at.cmp(&a.started_at));
    out.truncate(limit);
    out
}

pub const NO_EARLIER: &str = "No earlier meshes are recorded for this printer to compare with.";
pub const LIST_FAILED: &str = "The hub couldn't list this printer's earlier prints just now.";
pub const LOAD_FAILED: &str = "The bed for that print couldn't be loaded.";
pub const NO_OVERLAP: &str = "That print's mesh covers a different part of the bed from today's, so there is nothing to compare.";
pub const SAME_MESH: &str = "That is the same measurement the printer holds now, so every point shows no change.";

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EarlierItem {
    pub attempt_id: String,
    pub title: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EarlierList {
    pub items: Vec<EarlierItem>,
    /// Said instead of a list: the hub could not be asked, or has nothing to offer.
    pub problem: Option<String>,
}

pub fn earlier_list<Tz: TimeZone>(fetched: Result<Vec<Value>, String>, tz: &Tz) -> EarlierList
where
    Tz::Offset: std::fmt::Display,
{
    match fetched {
        Err(_) => EarlierList { items: Vec::new(), problem: Some(LIST_FAILED.to_string()) },
        Ok(values) => {
            let items: Vec<EarlierItem> = earlier_from(&values, 12)
                .into_iter()
                .map(|e| EarlierItem { title: e.title_in(tz), attempt_id: e.attempt_id })
                .collect();
            let problem = items.is_empty().then(|| NO_EARLIER.to_string());
            EarlierList { items, problem }
        }
    }
}

/// What choosing an earlier print comes to: its mesh to hand back to `display`, a sentence of trouble (no mesh then), or a
/// note to show beside a mesh that is usable.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CompareLoad {
    pub earlier: Option<Value>,
    pub problem: Option<String>,
    pub note: Option<String>,
}

fn trouble(why: &str) -> CompareLoad {
    CompareLoad { earlier: None, problem: Some(why.to_string()), note: None }
}

/// `record` is `GET /v1/ledger/attempts/{id}/bed-mesh` -> `{status, mesh: {mesh, min, max, probed, profile}}`, or why it was not had.
pub fn compare_load(current: &BedMesh, source: Source, remove_tilt: bool, record: Result<Value, String>) -> CompareLoad {
    let Ok(record) = record else { return trouble(LOAD_FAILED) };
    if crate::printdetails::bed_state(record.get("status").and_then(Value::as_str)) != crate::printdetails::BedState::Captured {
        return trouble(LOAD_FAILED);
    }
    let Some(then) = record.get("mesh").and_then(BedMesh::from_value) else { return trouble(LOAD_FAILED) };
    if BedMeshDisplay::make(current, source, remove_tilt, Some(&then), None).is_none() {
        return trouble(NO_OVERLAP);
    }
    let same = then.heights == current.heights && then.min_xy == current.min_xy && then.max_xy == current.max_xy;
    CompareLoad { earlier: Some(then.to_value()), problem: None, note: same.then(|| SAME_MESH.to_string()) }
}

// ------------------------------------------------------------------------------------------------ views for the webview

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct StatRow {
    pub label: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PointView {
    pub x: f64,
    pub y: f64,
    pub z: f64,
    /// Where it sits on the flat map of the SHOWN surface, 0 to 1 from the top-left.
    pub mx: f64,
    pub my: f64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DisplayView {
    /// The shown surface: `mesh[y][x]`, with its bed extent, so the screen can draw it and ask for a pick.
    pub mesh: Value,
    pub points: Vec<PointView>,
    pub lowest: f64,
    pub highest: f64,
    pub range: f64,
    pub verdict: String,
    pub notes: Vec<String>,
    pub is_difference: bool,
    pub stat_rows: Vec<StatRow>,
    /// "Over 9919 points (109 × 91)."
    pub points_line: String,
    pub scale_labels: Vec<String>,
    pub scale_note: String,
    /// The phone's summary of the mesh the printer holds (not of the transformed surface).
    pub summary: String,
    /// The printer sent measured points, so "Smoothed / Probed only" and "Show the measured points" are offered.
    pub has_probed: bool,
    /// Said under the surface choice (only when `has_probed`).
    pub source_note: Option<String>,
    /// The cells ARE the probe's measurements (probed-only), so they are drawn as sharp squares.
    pub measured_surface: bool,
    pub profile: Option<String>,
    /// 3D height exaggeration before the slider (for `height_words`).
    pub exaggeration: f64,
    pub map_top: &'static str,
    pub map_bottom: &'static str,
    pub map_left: String,
    pub map_right: String,
    pub map_hint: &'static str,
    pub map_label: &'static str,
}

pub fn display_view(current: &BedMesh, source: Source, remove_tilt: bool, earlier: Option<&BedMesh>, earlier_name: Option<&str>) -> Option<DisplayView> {
    let d = BedMeshDisplay::make(current, source, remove_tilt, earlier, earlier_name)?;
    let probed = current.probed_mesh();
    let source_note = probed.as_ref().map(|p| match source {
        Source::Smoothed => format!(
            "Smoothed: the printer's surface between the {} points it measured ({} × {}).",
            current.probed_points().len(), current.cols(), current.rows()
        ),
        Source::Probed => format!("Probed only: just the {} points the probe touched ({} × {}).", current.probed_points().len(), p.cols(), p.rows()),
    });
    Some(DisplayView {
        mesh: json!({"mesh": d.mesh.heights, "min": d.mesh.min_xy, "max": d.mesh.max_xy}),
        points: d
            .points
            .iter()
            .map(|p| {
                let (mx, my) = position(&d.mesh, p.x, p.y);
                PointView { x: p.x, y: p.y, z: p.z, mx, my }
            })
            .collect(),
        lowest: d.stats.lowest,
        highest: d.stats.highest,
        range: d.stats.range(),
        verdict: d.verdict.clone(),
        notes: d.notes.clone(),
        is_difference: d.is_difference,
        stat_rows: d.stat_rows().into_iter().map(|(label, value)| StatRow { label, value }).collect(),
        points_line: format!("Over {} points ({} × {}).", d.stats.count, d.mesh.cols(), d.mesh.rows()),
        scale_labels: d.scale_labels(),
        scale_note: d.scale_note().to_string(),
        summary: current.summary(),
        has_probed: probed.is_some(),
        source_note,
        measured_surface: source == Source::Probed && probed.is_some(),
        profile: current.profile.clone(),
        exaggeration: exaggeration(&d.mesh),
        map_top: "Back of the bed",
        map_bottom: "Front of the bed",
        map_left: format!("X {:.0} mm", d.mesh.min_x()),
        map_right: format!("X {:.0} mm", d.mesh.max_x()),
        map_hint: MAP_HINT,
        map_label: MAP_LABEL,
    })
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PickView {
    pub row: usize,
    pub col: usize,
    pub x: f64,
    pub y: f64,
    pub z: f64,
    /// The cell's centre on the map, 0 to 1 from the top-left (where the ring is drawn).
    pub mx: f64,
    pub my: f64,
    /// "X 0.0 mm, Y 100.0 mm: +4.000 mm (measured)"
    pub readout: String,
}

pub fn pick_view(mesh: &BedMesh, nx: f64, ny: f64, measured: bool, difference: bool) -> Option<PickView> {
    let p = pick(mesh, nx, ny)?;
    let (mx, my) = position(mesh, p.point.x, p.point.y);
    Some(PickView { row: p.row, col: p.col, x: p.point.x, y: p.point.y, z: p.point.z, mx, my, readout: readout(&p.point, measured, difference) })
}

#[cfg(test)]
mod tests;
