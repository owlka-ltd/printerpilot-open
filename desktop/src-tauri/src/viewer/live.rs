//! LIVE LAYERS (review gap 4): the layer view of the print running now, following the printer (Mainsail's live G-code
//! view). The phone's `LiveLayers` (`PrinterPilot/Features/Viewer/LayerLiveLogic.swift`), in behaviour and words.
//!
//! The Mac's hub reply carries the printer's own layer number, not the byte it has read to, so this always takes the
//! phone's second road: the layer the printer reports, clamped to the file's layers, and it says so. A READ: one
//! `GET /v1/printers/{id}`.

use crate::model::{Printer, State};
use serde::Serialize;

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LiveLayer {
    /// The 1-based layer printing now, clamped to the file's layers. None when the printer is not printing this file.
    pub layer: Option<usize>,
    /// "Printing layer 187 of 302." Absent when not printing.
    pub sentence: Option<String>,
    /// What the view can and cannot claim, in plain words.
    pub note: Option<String>,
}

/// The file's name without folder or extension, lower case: how the phone decides "the file it is printing" (a Bambu
/// names its job without `.3mf`).
pub fn file_stem(path: &str) -> String {
    let mut last = path.rsplit(['/', '\\']).next().unwrap_or(path).to_lowercase();
    for ext in [".gcode.3mf", ".3mf", ".gcode", ".gco", ".gc"] {
        if let Some(s) = last.strip_suffix(ext) {
            last = s.to_string();
            break;
        }
    }
    last
}

/// The G-code the hub keeps of a print or a printer file (`kept` / print-files `gcode`, state `kept`): what "Layers" opens.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct KeptGcode {
    pub path: String,
    pub name: String,
}

/// Reads a print-files answer (`{gcode: {state, path, name}}`). Only a `kept` G-code with a path is one: anything still
/// coming, gone or refused offers no Layers button.
pub fn kept_gcode(files: &serde_json::Value) -> Option<KeptGcode> {
    let g = files.get("gcode")?;
    if g.get("state").and_then(|s| s.as_str()) != Some("kept") {
        return None;
    }
    let path = g.get("path").and_then(|p| p.as_str()).filter(|p| !p.is_empty())?.to_string();
    let name = g
        .get("name")
        .and_then(|n| n.as_str())
        .filter(|n| !n.is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| path.rsplit(['/', '\\']).next().unwrap_or(&path).to_string());
    Some(KeptGcode { path, name })
}

pub fn is_printing(p: &Printer, file: &str) -> bool {
    matches!(p.state, State::Printing | State::Paused)
        && p.job.as_ref().and_then(|j| j.file.as_deref()).map(|f| !f.is_empty() && file_stem(f) == file_stem(file)).unwrap_or(false)
}

pub const NOT_PRINTING: &str = "The printer is not printing this file now, so this is the whole print.";
pub const REPORTED_LAYER: &str = "This follows the layer the printer reports, not where the nozzle is inside it.";

/// Where the printer is in a file of `count` layers.
pub fn live_layer(p: &Printer, file: &str, count: usize) -> LiveLayer {
    let reported = p.job.as_ref().and_then(|j| j.layer);
    match (is_printing(p, file), reported) {
        (true, Some(l)) if count > 0 => {
            let layer = (l.max(1) as usize).min(count);
            LiveLayer { layer: Some(layer), sentence: Some(format!("Printing layer {layer} of {count}.")), note: Some(REPORTED_LAYER.into()) }
        }
        (true, _) => LiveLayer {
            layer: None,
            sentence: None,
            note: Some("The printer has not said which layer it is on yet.".into()),
        },
        (false, _) => LiveLayer { layer: None, sentence: None, note: Some(NOT_PRINTING.into()) },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Job;

    fn printer(state: State, file: &str, layer: Option<u32>) -> Printer {
        Printer {
            id: "sv08".into(),
            state,
            job: Some(Job { file: Some(file.into()), layer, total_layers: Some(302), ..Default::default() }),
            ..Default::default()
        }
    }

    #[test]
    fn only_a_kept_gcode_offers_layers() {
        let kept = serde_json::json!({"gcode": {"state": "kept", "path": "/hub/kept/a.gcode", "name": "Tree.gcode"}});
        assert_eq!(kept_gcode(&kept), Some(KeptGcode { path: "/hub/kept/a.gcode".into(), name: "Tree.gcode".into() }));
        let unnamed = serde_json::json!({"gcode": {"state": "kept", "path": "/hub/kept/b.gcode"}});
        assert_eq!(kept_gcode(&unnamed).unwrap().name, "b.gcode");
        for state in ["fetching", "queued", "gone", "too_big"] {
            assert_eq!(kept_gcode(&serde_json::json!({"gcode": {"state": state, "path": "/x.gcode"}})), None, "{state}");
        }
        assert_eq!(kept_gcode(&serde_json::json!({})), None);
    }

    #[test]
    fn follows_the_layer_the_printer_reports_and_says_so() {
        let l = live_layer(&printer(State::Printing, "gcodes/Corkscrew tree x6.gcode", Some(187)), "/kept/corkscrew tree x6.gcode", 302);
        assert_eq!(l.layer, Some(187));
        assert_eq!(l.sentence.as_deref(), Some("Printing layer 187 of 302."));
        assert_eq!(l.note.as_deref(), Some(REPORTED_LAYER));
    }

    #[test]
    fn a_paused_print_is_still_followed_and_a_layer_past_the_end_is_clamped() {
        assert_eq!(live_layer(&printer(State::Paused, "a.gcode", Some(999)), "a.gcode", 302).layer, Some(302));
        assert_eq!(live_layer(&printer(State::Printing, "a.gcode", Some(0)), "a.gcode", 302).layer, Some(1));
    }

    #[test]
    fn a_bambu_job_without_its_extension_is_the_same_file() {
        assert!(is_printing(&printer(State::Printing, "Dragon Wing", Some(3)), "/x/Dragon Wing.gcode.3mf"));
    }

    #[test]
    fn another_file_or_an_idle_printer_is_not_followed() {
        let other = live_layer(&printer(State::Printing, "b.gcode", Some(5)), "a.gcode", 10);
        assert_eq!((other.layer, other.note.as_deref()), (None, Some(NOT_PRINTING)));
        assert_eq!(live_layer(&printer(State::Complete, "a.gcode", Some(5)), "a.gcode", 10).layer, None);
        assert_eq!(live_layer(&printer(State::Printing, "a.gcode", None), "a.gcode", 10).layer, None);
    }
}
