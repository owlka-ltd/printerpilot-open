//! HOW MANY FIT ON EACH PRINTER. The Mac mirror of the phone's line and panel.
//!
//! `POST /v1/adapt/fits` is READ-ONLY on the hub: it writes, slices and sends nothing. This file decodes its answer into
//! what the screen draws (the screen draws and decides nothing), writes the one body for it, and does the arithmetic for
//! "this plate is too long, use fewer". The hub's `headline` is shown VERBATIM: nothing here rewrites it.

use serde::Serialize;
use serde_json::{json, Value};

/// A plate longer than this is long (the hub's `LONG_PLATE_S`).
pub const LONG_PLATE_S: f64 = 24.0 * 3600.0;
/// The user caps a print at one 1 kg reel less a margin (the hub's `ONE_REEL_G`).
pub const ONE_REEL_G: f64 = 960.0;

/// `POST /v1/adapt/fits` for a model file: every printer the hub knows, the hub's default gap, scale 1.
pub fn fits_body(path: &str) -> Value {
    json!({ "path": path })
}

/// `POST /v1/adapt/copies` for a file on the hub and ONE printer: writes a NEW 3MF with `count` copies laid out in that
/// printer's bed and returns its path. Slices nothing.
pub fn prepare_copies_body(path: &str, printer: &str, count: u32) -> Value {
    prepare_copies_body_at(path, printer, count, None)
}

/// The same at a size: `scale` is a factor of the file's own (the size table's "Prepare 9 at 90%"). 1, or none, is as authored
/// and sends nothing, so an older hub is never sent a field it does not know.
pub fn prepare_copies_body_at(path: &str, printer: &str, count: u32, scale: Option<f64>) -> Value {
    let mut v = json!({ "path": path, "printer": printer, "count": count.clamp(1, super::COPIES_MAX) });
    if let Some(s) = scale.filter(|s| s.is_finite() && (s - 1.0).abs() > 1e-9) {
        v["scale"] = json!(s.clamp(0.05, 20.0));
    }
    v
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct KeepOutView {
    /// The hub's own words for it: "the priming line".
    pub what: String,
    pub polygon: Vec<[f64; 2]>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BedView {
    pub polygon: Vec<[f64; 2]>,
    pub width: f64,
    pub depth: f64,
    pub kept_clear: Vec<KeepOutView>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CopyView {
    /// 1..N, in the hub's layout order: the number drawn on the copy.
    pub number: u32,
    pub polygon: Vec<[f64; 2]>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LongView {
    /// The hub's `why_long`, as written.
    pub why: String,
    /// The most copies that stay under both limits. None when the hub gave none.
    pub suggest: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FitsPrinter {
    pub printer_id: String,
    pub name: String,
    pub fits: u32,
    /// The hub's sentence for "I do not know this bed" or "not even one fits".
    pub reason: Option<String>,
    pub bed: Option<BedView>,
    pub copies: Vec<CopyView>,
    /// The hub's `kept_clear` words.
    pub kept_clear: Vec<String>,
    /// "About 52 h · 730 g — From your 9-copy print on the U1." Only from the hub's evidence.
    pub estimate_line: Option<String>,
    pub long: Option<LongView>,
    /// "Prepare N for the {name}" can be asked: at least one fits.
    pub can_prepare: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FitsView {
    /// The hub's sentence, verbatim: "Fits 36 on the SV08 Max · 9 on the Snapmaker U1".
    pub headline: String,
    pub printers: Vec<FitsPrinter>,
    pub objects_per_copy: Option<u32>,
    /// Shown under a printer with no estimate: the time and weight come with Prepare.
    pub estimate_note: Option<String>,
    /// The hub refused THIS file (several plates, unreadable...): its words, and no panel.
    pub problem: Option<String>,
}

/// What the hub said. `Hidden` = an older hub with no such route (a 404 with no reason): show nothing.
#[derive(Debug, Clone, PartialEq)]
pub enum Answer {
    Hidden,
    Shown(FitsView),
}

fn text(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|t| !t.is_empty()).map(str::to_string)
}

fn num(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64)
}

fn count(v: &Value, k: &str) -> Option<u32> {
    v.get(k).and_then(Value::as_f64).filter(|n| *n >= 0.0).map(|n| n.round() as u32)
}

/// `[[x, y], ...]`. A point that is not two numbers is dropped, never read as zero.
pub fn polygon(v: Option<&Value>) -> Vec<[f64; 2]> {
    v.and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|p| {
                    let p = p.as_array()?;
                    let (x, y) = (p.first()?.as_f64()?, p.get(1)?.as_f64()?);
                    (x.is_finite() && y.is_finite()).then_some([x, y])
                })
                .collect()
        })
        .unwrap_or_default()
}

fn bed_of(v: &Value) -> Option<BedView> {
    let b = v.get("bed").filter(|b| b.is_object())?;
    let outline = polygon(b.get("polygon"));
    let size = b.get("size_mm").and_then(Value::as_array);
    let (mut width, mut depth) = (size.and_then(|s| s.first()?.as_f64()), size.and_then(|s| s.get(1)?.as_f64()));
    if width.is_none() || depth.is_none() {
        // No size: the outline's own extent.
        let xs = outline.iter().map(|p| p[0]);
        let ys = outline.iter().map(|p| p[1]);
        width = xs.clone().reduce(f64::max).zip(xs.reduce(f64::min)).map(|(a, b)| a - b);
        depth = ys.clone().reduce(f64::max).zip(ys.reduce(f64::min)).map(|(a, b)| a - b);
    }
    let (width, depth) = (width?, depth?);
    if outline.len() < 3 || width <= 0.0 || depth <= 0.0 {
        return None;
    }
    let kept_clear = b
        .get("kept_clear")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|k| Some(KeepOutView { what: text(k, "what")?, polygon: polygon(k.get("polygon")) }))
                .filter(|k| k.polygon.len() >= 3)
                .collect()
        })
        .unwrap_or_default();
    Some(BedView { polygon: outline, width, depth, kept_clear })
}

/// "About 52 h", "About 40 min".
pub fn about_time(seconds: f64) -> String {
    if seconds < 3600.0 {
        format!("{} min", (seconds / 60.0).round().max(1.0) as u64)
    } else {
        format!("{} h", (seconds / 3600.0).round() as u64)
    }
}

/// "About 52 h · 730 g — From your 9-copy print on the U1." None when the hub has no estimate (`estimate: null`).
pub fn estimate_line(e: &Value) -> Option<String> {
    if !e.is_object() {
        return None;
    }
    let mut parts = vec![];
    if let Some(s) = num(e, "seconds").filter(|s| *s > 0.0) {
        parts.push(about_time(s));
    }
    if let Some(g) = num(e, "grams").filter(|g| *g > 0.0) {
        parts.push(format!("{} g", g.round() as u64));
    }
    if parts.is_empty() {
        return None;
    }
    let figures = format!("About {}", parts.join(" · "));
    Some(match text(e, "basis") {
        Some(b) => format!("{figures} — {b}"),
        None => figures,
    })
}

fn printer_of(p: &Value) -> Option<FitsPrinter> {
    let printer_id = text(p, "printer_id")?;
    let fits = count(p, "fits").unwrap_or(0);
    let copies = p
        .get("layout")
        .and_then(Value::as_array)
        .map(|a| a.iter().enumerate().map(|(i, c)| CopyView { number: i as u32 + 1, polygon: polygon(c.get("polygon")) }).collect())
        .unwrap_or_default();
    let bed = bed_of(p);
    let long = (p.get("long").and_then(Value::as_bool) == Some(true)).then(|| LongView {
        why: text(p, "why_long").unwrap_or_default(),
        suggest: count(p, "suggest").filter(|n| *n >= 1),
    });
    Some(FitsPrinter {
        name: text(p, "name").unwrap_or_else(|| printer_id.clone()),
        can_prepare: fits >= 1 && bed.is_some(),
        printer_id,
        fits,
        reason: text(p, "reason"),
        bed,
        copies,
        kept_clear: p.get("kept_clear").and_then(Value::as_array).map(|a| a.iter().filter_map(|w| w.as_str().map(str::to_string)).collect()).unwrap_or_default(),
        estimate_line: p.get("estimate").and_then(estimate_line),
        long,
    })
}

/// What `/v1/adapt/fits` said. 2xx: the answer. A 404 with no `reason`: an older hub, nothing shown. Any other refusal
/// is the hub's own sentence about THIS file.
pub fn read_answer(status: u16, v: &Value) -> Answer {
    if (200..300).contains(&status) {
        return Answer::Shown(FitsView {
            headline: text(v, "headline").unwrap_or_default(),
            printers: v.get("printers").and_then(Value::as_array).map(|a| a.iter().filter_map(printer_of).collect()).unwrap_or_default(),
            objects_per_copy: count(v, "objects_per_copy"),
            estimate_note: text(v, "estimate_note"),
            problem: None,
        });
    }
    let reason = text(v, "reason");
    if status == 404 && reason.is_none() {
        return Answer::Hidden;
    }
    let words = [reason.unwrap_or_else(|| crate::hub::unsaid(status).to_string()), text(v, "fix").unwrap_or_default()]
        .into_iter()
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    Answer::Shown(FitsView { headline: String::new(), printers: vec![], objects_per_copy: None, estimate_note: None, problem: Some(words) })
}

// ------------------------------------------------------------------------------------------ a plate that is too long

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LongPlateView {
    /// "This plate is about 52 h / 730 g."
    pub sentence: String,
    /// "Use 4 copies": the most that stay under a day and one reel.
    pub offer: Option<u32>,
    pub offer_label: Option<String>,
}

/// The most copies (of `copies`) whose time and weight both stay within a day and one reel, by proportion. 0 = not even one.
pub fn copies_within_limits(copies: u32, seconds: Option<f64>, grams: Option<f64>) -> u32 {
    if copies == 0 {
        return 0;
    }
    let mut most = f64::INFINITY;
    for (total, limit) in [(seconds, LONG_PLATE_S), (grams, ONE_REEL_G)] {
        if let Some(t) = total.filter(|t| *t > 0.0) {
            most = most.min(((limit / (t / copies as f64)) + 1e-9).floor());
        }
    }
    if most.is_infinite() {
        copies
    } else {
        most.max(0.0).min(copies as f64) as u32
    }
}

/// After a slice of a plate of `copies` copies: is it over a day or one reel, and what would fit. Only when the copies
/// count is KNOWN (more than one) and the slice reported at least one of the two numbers.
pub fn long_plate(copies: u32, seconds: Option<f64>, grams: Option<f64>) -> Option<LongPlateView> {
    if copies < 2 {
        return None;
    }
    let long_time = seconds.map_or(false, |s| s > LONG_PLATE_S);
    let long_weight = grams.map_or(false, |g| g > ONE_REEL_G);
    if !long_time && !long_weight {
        return None;
    }
    let mut figures = vec![];
    if let Some(s) = seconds.filter(|s| *s > 0.0) {
        figures.push(about_time(s));
    }
    if let Some(g) = grams.filter(|g| *g > 0.0) {
        figures.push(format!("{} g", g.round() as u64));
    }
    let m = copies_within_limits(copies, seconds, grams);
    let offer = (m >= 1 && m < copies).then_some(m);
    Some(LongPlateView {
        sentence: format!("This plate is about {}.", figures.join(" / ")),
        offer,
        offer_label: offer.map(|m| format!("Use {}", super::copies_label(m))),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Value {
        json!({
            "ok": true,
            "headline": "Fits 36 on the SV08 Max · 9 on the Snapmaker U1",
            "objects_per_copy": 2,
            "estimate_note": "The time and weight come with Prepare, which slices the plate when you ask.",
            "printers": [
                {"printer_id": "max", "name": "SV08 Max", "fits": 3,
                 "layout": [
                    {"angle": 0, "x": 10, "y": 10, "polygon": [[0,0],[10,0],[10,10],[0,10]]},
                    {"angle": 90, "x": 30, "y": 10, "polygon": [[20,0],[30,0],[30,10],[20,10]]},
                    {"angle": 0, "x": 50, "y": 10, "polygon": [[40,0],[50,0],[50,10],[40,10]]}],
                 "bed": {"polygon": [[0,0],[300,0],[300,300],[0,300]], "size_mm": [300, 300],
                         "kept_clear": [{"what": "the priming line", "polygon": [[0,0],[300,0],[300,5],[0,5]]}]},
                 "kept_clear": ["the priming line"], "gap_mm": 8, "edge_margin_mm": 3,
                 "estimate": {"grams": 730.4, "seconds": 187200, "basis": "From your 9-copy print on the SV08 Max."},
                 "long": true, "why_long": "A full plate is about 52 hours.", "suggest": 1, "reason": null},
                {"printer_id": "a1", "name": "Bambu A1", "fits": 0, "layout": [], "bed": null, "kept_clear": [],
                 "estimate": null, "long": false, "why_long": "", "suggest": null,
                 "reason": "I do not know how big the Bambu A1's bed is, so I cannot say how many fit."}
            ]
        })
    }

    /// MUTANT: read `headline` from anywhere but the hub's field (or rebuild it from the rows).
    #[test]
    fn the_headline_is_the_hubs_sentence_verbatim() {
        let Answer::Shown(v) = read_answer(200, &sample()) else { panic!("shown") };
        assert_eq!(v.headline, "Fits 36 on the SV08 Max · 9 on the Snapmaker U1");
    }

    /// MUTANT: number copies from 0, or sort them, instead of the hub's layout order.
    #[test]
    fn copies_are_numbered_from_one_in_layout_order() {
        let Answer::Shown(v) = read_answer(200, &sample()) else { panic!("shown") };
        let c = &v.printers[0].copies;
        assert_eq!(c.iter().map(|c| c.number).collect::<Vec<_>>(), [1, 2, 3]);
        assert_eq!(c[1].polygon[0], [20.0, 0.0], "number 2 is the SECOND layout entry");
        assert_eq!(c[2].polygon[0], [40.0, 0.0]);
    }

    /// MUTANT: treat a missing `estimate`/`bed`/`layout` as an error, or as zeros.
    #[test]
    fn optional_fields_may_be_absent() {
        let bare = json!({"headline": "Fits 2 on the U1", "printers": [{"printer_id": "u1", "name": "U1", "fits": 2}]});
        let Answer::Shown(v) = read_answer(200, &bare) else { panic!("shown") };
        let p = &v.printers[0];
        assert_eq!((p.fits, p.bed.is_none(), p.copies.len(), p.estimate_line.is_none(), p.long.is_none()), (2, true, 0, true, true));
        assert!(!p.can_prepare, "no bed, nothing to lay out");
        assert_eq!(v.estimate_note, None);
    }

    #[test]
    fn a_full_row_decodes() {
        let Answer::Shown(v) = read_answer(200, &sample()) else { panic!("shown") };
        let p = &v.printers[0];
        assert_eq!((p.fits, p.can_prepare), (3, true));
        let bed = p.bed.as_ref().unwrap();
        assert_eq!((bed.width, bed.depth, bed.kept_clear.len(), bed.kept_clear[0].what.as_str()), (300.0, 300.0, 1, "the priming line"));
        assert_eq!(p.kept_clear, ["the priming line"]);
        assert_eq!(p.long, Some(LongView { why: "A full plate is about 52 hours.".into(), suggest: Some(1) }));
        let a1 = &v.printers[1];
        assert!(a1.reason.as_deref().unwrap().starts_with("I do not know how big"));
        assert!(!a1.can_prepare);
        assert_eq!(v.objects_per_copy, Some(2));
    }

    /// MUTANT: return `Shown` for a reasonless 404, so an older hub gets an error line.
    #[test]
    fn an_older_hub_shows_nothing_but_a_refusal_with_a_reason_is_said() {
        assert_eq!(read_answer(404, &json!("404: Not Found")), Answer::Hidden);
        assert_eq!(read_answer(404, &Value::Null), Answer::Hidden);
        let Answer::Shown(v) = read_answer(422, &json!({"reason": "That file has several plates.", "fix": "Split it first."})) else { panic!("shown") };
        assert_eq!(v.problem.as_deref(), Some("That file has several plates. Split it first."));
        assert!(v.printers.is_empty());
        let Answer::Shown(gone) = read_answer(404, &json!({"reason": "That file is gone.", "fix": ""})) else { panic!("shown") };
        assert_eq!(gone.problem.as_deref(), Some("That file is gone."));
    }

    #[test]
    fn the_estimate_line_is_time_weight_then_the_hubs_basis() {
        let e = json!({"grams": 730.4, "seconds": 187200, "basis": "From your 9-copy print on the U1."});
        assert_eq!(estimate_line(&e).as_deref(), Some("About 52 h · 730 g — From your 9-copy print on the U1."));
        // Another printer's evidence carries the weight only.
        let w = json!({"grams": 120.0, "seconds": null, "basis": "Weight from your print on the A1; the time comes with Prepare."});
        assert_eq!(estimate_line(&w).as_deref(), Some("About 120 g — Weight from your print on the A1; the time comes with Prepare."));
        assert_eq!(estimate_line(&Value::Null), None);
        assert_eq!(estimate_line(&json!({"grams": null, "seconds": null})), None);
        assert_eq!(about_time(2400.0), "40 min");
    }

    #[test]
    fn the_bodies_are_the_hubs_documented_ones() {
        assert_eq!(fits_body("/m/Egg.3mf"), json!({"path": "/m/Egg.3mf"}));
        assert_eq!(prepare_copies_body("/m/Egg.3mf", "u1", 9), json!({"path": "/m/Egg.3mf", "printer": "u1", "count": 9}));
        assert_eq!(prepare_copies_body("/m/Egg.3mf", "u1", 0)["count"], 1);
        assert_eq!(prepare_copies_body_at("/m/Egg.3mf", "u1", 9, Some(0.9)), json!({"path": "/m/Egg.3mf", "printer": "u1", "count": 9, "scale": 0.9}));
        assert!(prepare_copies_body_at("/m/Egg.3mf", "u1", 9, Some(1.0)).get("scale").is_none(), "the file's own size sends no size");
        assert!(prepare_copies_body_at("/m/Egg.3mf", "u1", 9, None).get("scale").is_none());
    }

    /// MUTANT: use `<` for `<=`, use only the time or only the weight, or round the other way.
    #[test]
    fn the_long_plate_arithmetic() {
        // 9 copies: 52 h and 730 g. Per copy 5.78 h and 81.1 g. A day holds 4 (23.1 h); a reel holds 11 (so time binds).
        assert_eq!(copies_within_limits(9, Some(187_200.0), Some(730.0)), 4);
        // Weight binds: 9 copies 1,080 g is 120 g each, 8 x 120 = 960 exactly (<=, not <).
        assert_eq!(copies_within_limits(9, Some(36_000.0), Some(1080.0)), 8);
        // Only a time, only a weight.
        assert_eq!(copies_within_limits(10, Some(360_000.0), None), 2);
        assert_eq!(copies_within_limits(10, None, Some(1920.0)), 5);
        // Exactly a day for 3 copies of 8 h.
        assert_eq!(copies_within_limits(6, Some(172_800.0), None), 3);
        // One copy alone is already over.
        assert_eq!(copies_within_limits(2, Some(200_000.0), None), 0);
    }

    #[test]
    fn a_plate_is_long_past_a_day_or_a_reel_and_only_with_a_known_count() {
        let l = long_plate(9, Some(187_200.0), Some(730.0)).unwrap();
        assert_eq!(l.sentence, "This plate is about 52 h / 730 g.");
        assert_eq!((l.offer, l.offer_label.as_deref()), (Some(4), Some("Use 4 copies")));
        // Exactly a day and exactly a reel are NOT long (the hub's rule is "passes").
        assert_eq!(long_plate(9, Some(86_400.0), Some(960.0)), None);
        // Heavy but quick: the weight alone makes it long.
        let heavy = long_plate(4, Some(3600.0), Some(1200.0)).unwrap();
        assert_eq!(heavy.sentence, "This plate is about 1 h / 1200 g.");
        assert_eq!(heavy.offer, Some(3));
        // The count is not known (one copy, or none said): nothing to offer.
        assert_eq!(long_plate(1, Some(200_000.0), Some(2000.0)), None);
        assert_eq!(long_plate(0, Some(200_000.0), None), None);
        // Over, but even one copy is over: said, with no number to offer.
        let one_over = long_plate(2, Some(200_000.0), None).unwrap();
        assert_eq!(one_over.offer, None);
        // Not long.
        assert_eq!(long_plate(9, Some(3600.0), Some(100.0)), None);
        assert_eq!(long_plate(9, None, None), None);
    }
}
