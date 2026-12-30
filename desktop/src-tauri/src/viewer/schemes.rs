//! THE LAYER PREVIEW'S COLOUR SCHEMES AND ITS TWO-HANDLED RAIL. Port of the phone's `LayerColourScheme`, `LayerGradient`
//! and the rail half of `LayerReadout` (`LayerPreviewLogic.swift`).
//!
//! WHAT RUNS WHERE. This file decides which schemes are offered, the range and the words of each legend, which step of the
//! scale every segment falls in, and what the rail's two handles may do. The webview draws: it picks a field of each packed
//! segment and colours by it (`scene3d.ts` `LayerMeshes.build`), and it never works out a band, a range or a sentence.
//!
//! NOTHING IS INVENTED. A scheme is offered only when the hub's summary carries the numbers for it: a picture drawn from
//! numbers the file does not have would be a made-up picture. An older hub sends no `ranges` and no `features`, so it is
//! offered exactly what it always was (Line type, and Filament when the file names a colour). A run the file gives no number
//! for, under a number scheme, is drawn in the neutral colour and listed as "Not given in the file".

use serde::Serialize;

use super::{DecodedLayer, DecodedRun, LegendRow, Summary, SEGMENT_FLOATS, UNRECOGNISED_HEX};

// ============================================================================================ what a run was printed at

/// What the hub says a run was printed at (a window asked for `scalars`). Any of them None when the file did not say.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct RunStyle {
    pub speed: Option<f64>,
    pub fan: Option<f64>,
    pub temp: Option<f64>,
    pub flow: Option<f64>,
}

impl RunStyle {
    /// From one row of a layer's `styles` table, `[speed, fan, temp, flow]`.
    pub fn from_row(row: &[Option<f64>]) -> RunStyle {
        let at = |i: usize| row.get(i).copied().flatten();
        RunStyle { speed: at(0), fan: at(1), temp: at(2), flow: at(3) }
    }
}

// ============================================================================================ the schemes

/// What the picture is coloured by, as Orca's Preview offers (Line type, Filament, Speed, Fan, Temperature, Volumetric
/// flow, Layer height, Line width, Layer time). The ids are the phone's raw values and are what the webview sends back.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Colour {
    LineType,
    Filament,
    Speed,
    Fan,
    Temperature,
    Flow,
    LayerHeight,
    LineWidth,
    LayerTime,
}

/// Where in a packed segment the line-type key and the filament key sit (`viewer::SEGMENT_FLOATS` is 9). A number scheme's
/// band key follows, one float per offered number scheme, in `Colour::scalars` order.
pub const LINE_TYPE_FIELD: usize = 7;
pub const FILAMENT_FIELD: usize = 8;

impl Colour {
    pub fn id(self) -> &'static str {
        match self {
            Colour::LineType => "lineType",
            Colour::Filament => "filament",
            Colour::Speed => "speed",
            Colour::Fan => "fan",
            Colour::Temperature => "temperature",
            Colour::Flow => "flow",
            Colour::LayerHeight => "layerHeight",
            Colour::LineWidth => "lineWidth",
            Colour::LayerTime => "layerTime",
        }
    }

    pub fn title(self) -> &'static str {
        match self {
            Colour::LineType => "Line type",
            Colour::Filament => "Filament",
            Colour::Speed => "Speed",
            Colour::Fan => "Fan",
            Colour::Temperature => "Temperature",
            Colour::Flow => "Volumetric flow",
            Colour::LayerHeight => "Layer height",
            Colour::LineWidth => "Line width",
            Colour::LayerTime => "Layer time",
        }
    }

    /// A scheme coloured along a scale of numbers (a gradient), not by category.
    pub fn is_scalar(self) -> bool {
        !matches!(self, Colour::LineType | Colour::Filament)
    }

    pub fn unit(self) -> &'static str {
        match self {
            Colour::Speed => "mm/s",
            Colour::Fan => "%",
            Colour::Temperature => "\u{00B0}C",
            Colour::Flow => "mm\u{00B3}/s",
            Colour::LayerHeight | Colour::LineWidth => "mm",
            Colour::LayerTime => "s",
            Colour::LineType | Colour::Filament => "",
        }
    }

    /// The lowest and highest value the hub reports for this scheme, or None when it reports none (then it is not offered).
    pub fn range(self, s: &Summary) -> Option<(f64, f64)> {
        if !self.is_scalar() {
            return None;
        }
        let r = s.ranges.as_ref()?;
        let pair = match self {
            Colour::Speed => &r.speed,
            Colour::Fan => &r.fan,
            Colour::Temperature => &r.temp,
            Colour::Flow => &r.flow,
            Colour::LayerHeight => &r.height,
            Colour::LineWidth => &r.width,
            Colour::LayerTime => &r.layer_time,
            Colour::LineType | Colour::Filament => return None,
        };
        match pair.as_deref() {
            Some([lo, hi]) if lo.is_finite() && hi.is_finite() && lo <= hi => Some((*lo, *hi)),
            _ => None,
        }
    }

    /// Line type is always there. Filament only when the G-code names a colour for at least one tool. Each number scheme only
    /// when the summary carries its range (speed, fan, temperature and flow also need a hub that says it sends them), so an
    /// older hub is offered exactly what it always was.
    pub fn available(s: &Summary) -> Vec<Colour> {
        let mut out = vec![Colour::LineType];
        if s.tools.iter().any(|t| t.index.and_then(|i| super::tool_colour(i, s)).is_some()) {
            out.push(Colour::Filament);
        }
        let per_run: &[Colour] = if s.has_scalars() { &[Colour::Speed, Colour::Fan, Colour::Temperature, Colour::Flow] } else { &[] };
        for c in per_run.iter().chain(&[Colour::LayerHeight, Colour::LineWidth, Colour::LayerTime]) {
            if c.range(s).is_some() {
                out.push(*c);
            }
        }
        out
    }

    /// The offered number schemes, in the order their band keys follow the 9 base floats of a segment.
    pub fn scalars(s: &Summary) -> Vec<Colour> {
        Colour::available(s).into_iter().filter(|c| c.is_scalar()).collect()
    }

    /// The number this scheme colours a run by, or None when the file does not give it for that run.
    pub fn value(self, run: &DecodedRun, layer: &DecodedLayer, s: &Summary) -> Option<f64> {
        match self {
            Colour::Speed => run.style.and_then(|x| x.speed),
            Colour::Fan => run.style.and_then(|x| x.fan),
            Colour::Temperature => run.style.and_then(|x| x.temp),
            Colour::Flow => run.style.and_then(|x| x.flow),
            Colour::LineWidth => run.width,
            Colour::LayerHeight => layer.height,
            Colour::LayerTime => s.time(layer.number.saturating_sub(1)),
            Colour::LineType | Colour::Filament => None,
        }
    }

    /// The number alone at the precision its unit is read at: "0.20" for millimetres, "12.5" for flow, "95" otherwise.
    pub fn number(self, v: f64) -> String {
        match self {
            Colour::LayerHeight | Colour::LineWidth => format!("{v:.2}"),
            Colour::Flow => format!("{v:.1}"),
            _ => format!("{v:.0}"),
        }
    }

    /// "120 mm/s", "0.20 mm", "95%".
    pub fn text(self, v: f64) -> String {
        if self.unit() == "%" {
            format!("{}%", self.number(v))
        } else {
            format!("{} {}", self.number(v), self.unit())
        }
    }
}

// ============================================================================================ the scale

/// The colour scale for the number schemes: dark blue for the lowest, through teal, green and yellow, to red for the
/// highest. The range is cut into `BANDS` equal steps and each step is ONE group, so the legend can show a step alone
/// exactly as it shows a line type alone. The phone's `LayerGradient`, number for number.
pub const BANDS: usize = 12;
/// Band groups start here, apart from line types (0...), tools (100...) and travel (negative).
pub const BAND_BASE: i64 = 200;
/// A run the file gives no number for, under a number scheme. Drawn in the neutral colour.
pub const NO_VALUE: i64 = 1001;
/// Dark blue, blue, teal, green, yellow-green, yellow, orange, orange-red, dark red.
pub const STOPS: [&str; 9] = ["#0B2C7A", "#1A56A8", "#1C8891", "#18B84E", "#A6E01A", "#FCE903", "#F5A20A", "#D9502B", "#941616"];

/// Which step of the scale `v` falls in. A range with no width (every run the same) is all one step, the lowest.
pub fn band(v: f64, range: (f64, f64)) -> usize {
    let span = range.1 - range.0;
    if span <= 1e-9 || !v.is_finite() {
        return 0;
    }
    let t = ((v - range.0) / span).clamp(0.0, 1.0);
    ((t * BANDS as f64) as usize).min(BANDS - 1)
}

pub fn key(band: usize) -> i64 {
    BAND_BASE + band as i64
}

pub fn band_of_key(key: i64) -> Option<usize> {
    (BAND_BASE..BAND_BASE + BANDS as i64).contains(&key).then(|| (key - BAND_BASE) as usize)
}

fn rgb(hex: &str) -> (u8, u8, u8) {
    match (hex.strip_prefix('#'), hex.len()) {
        (Some(h), 7) => u32::from_str_radix(h, 16).map(|v| ((v >> 16) as u8, (v >> 8) as u8, v as u8)).unwrap_or((200, 200, 208)),
        _ => (200, 200, 208),
    }
}

/// The colour at `t` (0 lowest, 1 highest) on the scale.
pub fn hex_at(t: f64) -> String {
    let t = t.clamp(0.0, 1.0) * (STOPS.len() - 1) as f64;
    let i = (t as usize).min(STOPS.len() - 2);
    let f = t - i as f64;
    let (a, b) = (rgb(STOPS[i]), rgb(STOPS[i + 1]));
    let mix = |x: u8, y: u8| (x as f64 + (y as f64 - x as f64) * f).round() as u8;
    format!("#{:02X}{:02X}{:02X}", mix(a.0, b.0), mix(a.1, b.1), mix(a.2, b.2))
}

/// A step's colour: the first is the scale's lowest colour, the last its highest.
pub fn band_hex(band: usize) -> String {
    hex_at(band as f64 / (BANDS - 1) as f64)
}

/// The numbers a step covers.
pub fn bounds(band: usize, range: (f64, f64)) -> (f64, f64) {
    let span = range.1 - range.0;
    (range.0 + span * band as f64 / BANDS as f64, range.0 + span * (band + 1) as f64 / BANDS as f64)
}

/// One legend row's words: "40 to 55 mm/s".
pub fn band_label(band: usize, range: (f64, f64), scheme: Colour) -> String {
    if range.1 - range.0 <= 1e-9 {
        return scheme.text(range.0);
    }
    let (lo, hi) = bounds(band, range);
    format!("{} to {}", scheme.number(lo), scheme.text(hi))
}

/// The band key a number scheme gives a run: the step its number falls in, else the "not given" group.
pub fn run_key(scheme: Colour, run: &DecodedRun, layer: &DecodedLayer, s: &Summary) -> i64 {
    match (scheme.range(s), scheme.value(run, layer, s)) {
        (Some(r), Some(v)) => key(band(v, r)),
        _ => NO_VALUE,
    }
}

/// Floats per packed segment for this summary: the 9 base ones, then one band key per offered number scheme.
pub fn stride(s: &Summary) -> usize {
    SEGMENT_FLOATS + Colour::scalars(s).len()
}

// ============================================================================================ the legend, as the screen draws it

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct GradientView {
    /// The scale's colour stops, lowest first, for the bar above the rows.
    pub stops: Vec<String>,
    pub low: String,
    pub high: String,
    /// "From 40 mm/s in dark blue to 180 mm/s in red": what a screen reader says for the bar.
    pub bar_label: String,
    /// The row for runs the file gives no number for; shown only when some are drawn.
    pub no_value: LegendRow,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SchemeView {
    pub id: String,
    pub title: String,
    /// Which float of a packed segment holds this scheme's key.
    pub field: usize,
    pub scalar: bool,
    pub heading: String,
    pub footer: String,
    /// The legend's rows. For a number scheme, the twelve steps highest first, as Orca lists them.
    pub rows: Vec<LegendRow>,
    /// Number schemes list only the steps that have something drawn; line type and filament list every row.
    pub only_drawn: bool,
    pub gradient: Option<GradientView>,
}

pub fn heading(c: Colour) -> String {
    match c {
        Colour::LineType => "LINE TYPE \u{00B7} WHOLE PRINT".into(),
        Colour::Filament => "FILAMENT \u{00B7} WHOLE PRINT".into(),
        _ => format!("{} \u{00B7} {}", c.title().to_uppercase(), c.unit().to_uppercase()),
    }
}

pub fn footer(c: Colour) -> String {
    match c {
        Colour::LineType => "Lengths and shares are for the whole print, not the layer you are on. Tap a line type to see only that; tap it again to see everything.".into(),
        Colour::Filament => "Weights and shares are for the whole print, not the layer you are on. Tap a filament to see only that; tap it again to see everything.".into(),
        Colour::LayerTime => "The scale runs over the whole print. Each layer is coloured by how long it takes. Tap a step to see only the layers in it; tap it again to see everything.".into(),
        _ => format!(
            "The scale runs from the lowest to the highest {} in the whole print. Tap a step to see only the lines in it; tap it again to see everything.",
            c.title().to_lowercase()
        ),
    }
}

/// The offered schemes with everything the legend says, in the order the picker lists them.
pub fn scheme_views(s: &Summary) -> Vec<SchemeView> {
    let scalars = Colour::scalars(s);
    Colour::available(s)
        .into_iter()
        .map(|c| {
            let field = match c {
                Colour::LineType => LINE_TYPE_FIELD,
                Colour::Filament => FILAMENT_FIELD,
                _ => SEGMENT_FLOATS + scalars.iter().position(|x| *x == c).unwrap_or(0),
            };
            let (rows, gradient) = match (c, c.range(s)) {
                (Colour::LineType, _) => (super::line_type_rows(s), None),
                (Colour::Filament, _) => (super::filament_rows(s), None),
                (_, Some(r)) => {
                    let rows = (0..BANDS)
                        .rev()
                        .map(|b| LegendRow {
                            key: key(b),
                            title: band_label(b, r, c),
                            hex: band_hex(b),
                            length_text: String::new(),
                            share_text: String::new(),
                            known: true,
                        })
                        .collect();
                    let g = GradientView {
                        stops: STOPS.iter().map(|x| x.to_string()).collect(),
                        low: c.text(r.0),
                        high: c.text(r.1),
                        bar_label: format!("From {} in dark blue to {} in red", c.text(r.0), c.text(r.1)),
                        no_value: LegendRow {
                            key: NO_VALUE,
                            title: "Not given in the file".into(),
                            hex: UNRECOGNISED_HEX.into(),
                            length_text: String::new(),
                            share_text: String::new(),
                            known: false,
                        },
                    };
                    (rows, Some(g))
                }
                (_, None) => (Vec::new(), None),
            };
            SchemeView {
                id: c.id().into(),
                title: c.title().into(),
                field,
                scalar: c.is_scalar(),
                heading: heading(c),
                // The filament total leads the footer: "191 g of filament in all. Weights and shares are ..."
                footer: match (c, super::filament_total_text(s)) {
                    (Colour::Filament, Some(t)) => format!("{t}. {}", footer(c)),
                    _ => footer(c),
                },
                rows,
                only_drawn: c.is_scalar(),
                gradient,
            }
        })
        .collect()
}

// ============================================================================================ the rail

pub fn clamp(layer: i64, count: usize) -> usize {
    super::clamp_layer(layer, count)
}

/// The phone's rule for the two handles, as its model applies it: the top handle never goes below the bottom one (it pushes
/// the bottom one down with it), the bottom one never goes above the top, and with "This layer only" on the bottom handle IS
/// the top one. Whichever handle moved, the answer is the same, so the screen asks with both numbers and takes what comes back.
pub fn rail_state(low: i64, layer: i64, single: bool, count: usize) -> (usize, usize) {
    let layer = clamp(layer, count);
    (if single { layer } else { clamp(low, count).min(layer) }, layer)
}

/// The Z BELOW which the picture is cut, for the rail's lower handle: just above the top of the layer under `low`, so that
/// layer and everything below it are discarded and `low` itself (whose sides reach down to there) is kept. None for layer 1,
/// or when no layer below has a known Z: nothing is cut from below.
pub fn low_clip_z(low: usize, s: &Summary) -> Option<f64> {
    if low > 1 {
        super::clip_z(low - 1, s).map(|z| z + 0.001)
    } else {
        None
    }
}

/// "about 4 min 10 s", "about 3 h 12 min", "about 45 s". Rounded the way a person says it.
pub fn duration(seconds: f64) -> String {
    let t = seconds.max(0.0).round() as i64;
    if t < 60 {
        return format!("about {} s", t.max(1));
    }
    if t < 3600 {
        let (m, s) = (t / 60, t % 60);
        return if s == 0 { format!("about {m} min") } else { format!("about {m} min {s} s") };
    }
    let (h, m) = (t / 3600, (t % 3600) / 60);
    if m == 0 {
        format!("about {h} h")
    } else {
        format!("about {h} h {m} min")
    }
}

/// The time readout under the layer sentence: the shown layer (or band of layers), the whole print, and the caveat when the
/// times are worked out from the file's speeds alone. None when the hub sent no times.
pub fn time_sentence(low: usize, layer: usize, s: &Summary) -> Option<String> {
    // With the bottom handle at layer 1 nothing is cut from below, so the readout is the top layer's own time (as Orca's is);
    // a band's total only when the bottom handle has been raised.
    let hi = clamp(layer as i64, s.layer_count);
    let lo = if low > 1 { clamp(low.min(layer) as i64, s.layer_count) } else { hi };
    let times: Vec<f64> = (lo..=hi).filter_map(|n| s.time(n - 1)).collect();
    let mut parts: Vec<String> = Vec::new();
    if !times.is_empty() {
        let sum: f64 = times.iter().sum();
        parts.push(if lo == hi { format!("This layer takes {}.", duration(sum)) } else { format!("Layers {lo} to {hi} take {}.", duration(sum)) });
    }
    if let Some(total) = s.estimated_time_s.filter(|t| *t > 0.0) {
        parts.push(format!("The whole print takes {}.", duration(total)));
    }
    if parts.is_empty() {
        return None;
    }
    if s.time_source.as_deref() == Some("feedrate") {
        parts.push("Worked out from the speeds in the file alone, so the real print usually takes longer.".into());
    }
    Some(parts.join(" "))
}

/// Everything the rail says and cuts, for the two handles where they now are.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RailView {
    pub low: usize,
    pub layer: usize,
    pub single: bool,
    /// "Layer 12 of 120 . Z 2.40 mm . 0.20 mm thick".
    pub sentence: String,
    /// Said when a band of layers is shown.
    pub band: Option<String>,
    pub time: Option<String>,
    /// The Z the GPU cuts BELOW, or None for no cut from below.
    pub clip_low: Option<f64>,
    pub only_label: String,
    pub low_label: String,
    pub high_label: String,
}

pub fn rail(s: &Summary, low: i64, layer: i64, single: bool) -> RailView {
    let (low, layer) = rail_state(low, layer, single, s.layer_count);
    RailView {
        low,
        layer,
        single,
        sentence: super::layer_sentence(layer, s.layer_count, s.z(layer - 1), s.height(layer - 1)),
        band: (low > 1 && low < layer).then(|| format!("Showing layers {low} to {layer}. Drag the lower handle down to see the layers below.")),
        time: time_sentence(low, layer, s),
        clip_low: low_clip_z(low, s),
        only_label: "This layer only".into(),
        low_label: format!("Lowest layer shown: {low}"),
        high_label: format!("Highest layer shown: {layer}"),
    }
}

#[cfg(test)]
mod tests;
