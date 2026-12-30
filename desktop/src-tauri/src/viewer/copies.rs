//! COPIES, FILL THE PLATE AND SIZE, INSIDE THE 3D VIEWER (review gap 7; the phone's `Viewer/CopiesModel.swift`).
//!
//! The user's rules, as the phone keeps them: asking for copies RE-RENDERS THE PLATE and does nothing else. The hub lays the
//! copies out inside the chosen printer's own bed and writes a NEW plate file (`POST /v1/adapt/copies` with `path` + `printer`);
//! nothing is sliced and nothing goes near a printer. Asking for more than fit is not an error screen and not a silent smaller
//! plate: the hub says how many do, and that number is offered.

use serde::Serialize;
use serde_json::{json, Value};

use crate::make::{copies_answered, Copies, COPIES_MAX};

/// The request. `fill` asks for as many as fit; otherwise `count` (1 to 400). `scale` is a factor of the file's own size,
/// sent only when it is not 1.
pub fn body(path: &str, printer: &str, count: u32, fill: bool, scale: f64) -> Value {
    let mut v = if fill { json!({ "path": path, "printer": printer, "fill": true }) } else { json!({ "path": path, "printer": printer, "count": count.clamp(1, COPIES_MAX) }) };
    if scale.is_finite() && (scale - 1.0).abs() > 1e-9 {
        v["scale"] = json!(scale.clamp(0.05, 20.0));
    }
    v
}

/// What the viewer shows after an ask.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ViewerCopies {
    /// The plate to show (and to open the slicer on): the hub's new file. None when the hub said no, so the plate on
    /// screen stays what it was.
    pub path: Option<String>,
    pub placed: u32,
    /// "1 copy", "9 copies".
    pub label: String,
    /// The hub's own sentence about the layout.
    pub note: Option<String>,
    /// The hub's refusal, in its words.
    pub problem: Option<String>,
    /// "Use 9": how many DO fit, after a "too many".
    pub offer: Option<u32>,
    /// An older hub with no copies route: the control hides itself.
    pub unavailable: bool,
}

pub fn label(n: u32) -> String {
    if n == 1 {
        "1 copy".into()
    } else {
        format!("{n} copies")
    }
}

pub fn answer(status: u16, v: &Value) -> ViewerCopies {
    let mut c = Copies::default();
    copies_answered(&mut c, status, v);
    let ok = (200..300).contains(&status);
    let path = if ok { v.get("path").and_then(Value::as_str).filter(|p| !p.is_empty()).map(str::to_string) } else { None };
    // A 2xx with one copy still carries its headline (a size change): keep it, the phone shows it too.
    let note = if ok { c.note.clone().or_else(|| v.get("headline").and_then(Value::as_str).map(str::to_string)) } else { None };
    ViewerCopies {
        path,
        placed: c.placed,
        label: label(c.placed),
        note,
        problem: c.problem.clone(),
        offer: c.refused_max.filter(|m| *m >= 1),
        unavailable: c.unavailable,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_request_is_a_count_or_fill_on_this_file_for_this_printer_and_a_size_only_when_changed() {
        assert_eq!(body("/m/egg.3mf", "u1", 9, false, 1.0), json!({"path": "/m/egg.3mf", "printer": "u1", "count": 9}));
        assert_eq!(body("/m/egg.3mf", "u1", 9, true, 1.0), json!({"path": "/m/egg.3mf", "printer": "u1", "fill": true}));
        assert_eq!(body("/m/egg.3mf", "u1", 2, false, 1.5), json!({"path": "/m/egg.3mf", "printer": "u1", "count": 2, "scale": 1.5}));
        assert_eq!(body("/m/egg.3mf", "u1", 5000, false, 1.0)["count"], json!(400));
    }

    #[test]
    fn a_new_plate_is_shown_with_the_hubs_words() {
        let a = answer(201, &json!({"path": "/hub/plates/egg x9.3mf", "placed": 9, "max_fit": 9, "headline": "Filled the plate: 9 copies fit."}));
        assert_eq!(a.path.as_deref(), Some("/hub/plates/egg x9.3mf"));
        assert_eq!((a.placed, a.label.as_str()), (9, "9 copies"));
        assert_eq!(a.note.as_deref(), Some("Filled the plate: 9 copies fit."));
        assert_eq!(a.problem, None);
    }

    #[test]
    fn too_many_keeps_the_plate_and_offers_the_number_that_fits() {
        let a = answer(422, &json!({"reason": "Only 6 fit on the U1's plate.", "fix": "Try 6.", "max_fit": 6}));
        assert_eq!(a.path, None, "the plate on screen stays what it was");
        assert_eq!(a.problem.as_deref(), Some("Only 6 fit on the U1's plate. Try 6."));
        assert_eq!(a.offer, Some(6));
    }

    #[test]
    fn an_older_hub_hides_the_control() {
        assert!(answer(404, &json!({})).unavailable);
        assert!(!answer(404, &json!({"reason": "No such printer."})).unavailable);
    }
}
