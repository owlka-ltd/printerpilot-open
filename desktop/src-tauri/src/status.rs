//! How the printers are GROUPED on screen, and the one-line sentence each one gets.
//!
//! A port of the phone's `PrintersView` grouping: **Needs you**, **On track**, **Ready**,
//! **Offline**, in that order. The order is the point -- the thing that wants him is at the top,
//! and the machines that are fine are below it. He reads this at a glance.

use serde::{Deserialize, Serialize};

use crate::model::{Printer, State};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Group {
    NeedsYou,
    OnTrack,
    Ready,
    Offline,
}

impl Group {
    /// The heading this group appears under ON SCREEN.
    ///
    /// `Offline` has NO heading of its own, and that is the phone's layout, not an omission:
    /// `PrintersView.swift` renders `if !ready.isEmpty || !offline.isEmpty` under one
    /// `SectionLabel("Ready")`, with offline printers as `OfflineBar` rows beneath the ready ones.
    /// So `Offline` is a distinct group (the row looks different) under a shared heading.
    ///
    /// Corrected after review: the first version of this file gave Offline its own heading and
    /// its doc comment claimed to be "the phone's four in the phone's order", which was false.
    pub fn heading(self) -> Option<&'static str> {
        match self {
            Group::NeedsYou => Some("Needs you"),
            Group::OnTrack => Some("On track"),
            Group::Ready => Some("Ready"),
            Group::Offline => None,
        }
    }

    /// Screen order, top to bottom. Offline sits last, under Ready's heading.
    pub fn all() -> [Group; 4] {
        [Group::NeedsYou, Group::OnTrack, Group::Ready, Group::Offline]
    }
}

/// EVERY group a printer belongs in. A printer can be in TWO, and that is the phone's rule.
///
/// `PrintersLogic.swift:27-28`, verbatim: *"A printer in error or paused appears ONLY in Needs
/// you; a printer that is printing with a warning appears in both (it is still on track, and the
/// warning wants an answer)."*
///
/// The first version of this function returned ONE group and put a printing-with-warning printer
/// only in Needs you. That lost it from On track, which is where he looks to see what is running
/// — so a warning on a healthy print would have made the print appear to stop. Found in review.
///
/// Ported from `PrinterGroups`:
///   needsYou  not offline, and (error | paused | any non-info alert)
///   onTrack   not offline, and printing        <- state ALONE, which is why "both" happens
///   ready     not offline, and idle | complete | cancelled | unknown
///   offline   offline
pub fn groups_of(p: &Printer) -> Vec<Group> {
    // `isOffline` on the phone is the state; `online: false` is the hub's other way of saying it.
    // Either one means offline here, and an offline printer is in exactly one group.
    if !p.online || p.state == State::Offline {
        // NOTE: the phone ALSO puts a printer in Needs you if it dropped offline since the app
        // last saw it up ("Lost contact. It was online a moment ago."). That needs a memory of
        // the previous poll, which this app does not keep yet. A standing-offline printer is
        // treated the same by both; a just-dropped one is quieter here than on the phone.
        return vec![Group::Offline];
    }

    let mut groups = Vec::new();
    // `p.alerts.filter { $0.level != .info }` -- anything that is not info counts, including a
    // level this app does not recognise. Matching on "warn" | "error" would silently ignore a
    // new level, and ignoring an alert is the wrong way to be wrong.
    //
    // LIVE alerts only. A resolved note stays in the bell. The same test the Needs-you rows use (`needs_you::is_serious`).
    let serious = p.alerts.iter().any(crate::needs_you::is_serious);

    if p.state == State::Error || p.state == State::Paused || serious {
        groups.push(Group::NeedsYou);
    }
    if p.state == State::Printing {
        groups.push(Group::OnTrack);
    }
    if matches!(
        p.state,
        State::Idle | State::Complete | State::Cancelled | State::Unknown
    ) {
        groups.push(Group::Ready);
    }
    groups
}

/// The one line under the printer's name.
///
/// Printing gets layer and ETA, because that is what he asks the phone. An idle printer (idle, complete or cancelled:
/// Bambu says FINISH until the next print, Klipper says standby after a restart) gets "Last print finished 2h ago" when
/// the hub knows how the last print ended -- the plate may still hold it -- and "Ready" otherwise. The phone's
/// `Printer.lastPrintLine`.
pub fn line_of(p: &Printer) -> String {
    line_of_at(p, chrono::Utc::now())
}

pub fn line_of_at(p: &Printer, now: chrono::DateTime<chrono::Utc>) -> String {
    if !p.online {
        return "Offline".to_string();
    }
    match p.state {
        State::Printing | State::Paused => {
            let mut parts = Vec::new();
            if p.state == State::Paused {
                parts.push("Paused".to_string());
            }
            if let Some(t) = layer_text_of(p) {
                parts.push(t);
            }
            if let Some(t) = eta_text_of(p, now) {
                parts.push(t);
            }
            if parts.is_empty() {
                p.state.label().to_string()
            } else {
                parts.join(" · ")
            }
        }
        State::Error => "Needs attention".to_string(),
        State::Idle | State::Complete | State::Cancelled => last_print_text_at(p, now).unwrap_or_else(|| "Ready".to_string()),
        s => s.label().to_string(),
    }
}

/// "Last print finished 2h ago" for an online idle printer, or None. From the hub's `last_print` (which survives a Klipper
/// restart); from an older hub, the printer's own `complete` / `cancelled` without a time.
pub fn last_print_text_at(p: &Printer, now: chrono::DateTime<chrono::Utc>) -> Option<String> {
    if !p.online || !p.state.is_free() {
        return None;
    }
    if let Some(lp) = p.last_print.as_ref().filter(|v| v.is_object()) {
        let verb = match lp.get("outcome").and_then(|v| v.as_str()) {
            Some("complete") => "finished",
            Some("cancelled") => "cancelled",
            Some("error") => "failed",
            _ => "ended",
        };
        let at = lp
            .get("ended_at")
            .and_then(|v| v.as_str())
            .and_then(|s| chrono::DateTime::parse_from_rfc3339(s).ok());
        return Some(match at {
            Some(t) => format!("Last print {verb} {}", ago((now - t.with_timezone(&chrono::Utc)).num_seconds())),
            None => format!("Last print {verb}"),
        });
    }
    match p.state {
        State::Complete => Some("Last print finished".to_string()),
        State::Cancelled => Some("Last print cancelled".to_string()),
        _ => None,
    }
}

/// "just now", "5 min ago", "2h ago", "3 days ago". The phone's `Printer.ago`.
pub fn ago(secs: i64) -> String {
    let s = secs.max(0);
    if s < 60 {
        "just now".to_string()
    } else if s < 3600 {
        format!("{} min ago", s / 60)
    } else if s < 86_400 {
        format!("{}h ago", s / 3600)
    } else if s / 86_400 == 1 {
        "1 day ago".to_string()
    } else {
        format!("{} days ago", s / 86_400)
    }
}

/// "Layer 46 of 109", when the printer says both numbers.
pub fn layer_text_of(p: &Printer) -> Option<String> {
    let j = p.job.as_ref()?;
    match (j.layer, j.total_layers) {
        (Some(l), Some(t)) if t > 0 => Some(format!("Layer {l} of {t}")),
        _ => None,
    }
}

/// "1h 12m left" or "about 1h 12m left (rough estimate)", when the printer gives an ETA.
pub fn eta_text_of(p: &Printer, now: chrono::DateTime<chrono::Utc>) -> Option<String> {
    let j = p.job.as_ref()?;
    // The hub says this finish time cannot be trusted yet: say nothing rather than a number that will move.
    if crate::truth::finish_unknown(p) {
        return None;
    }
    let eta = j.eta_at.as_ref()?;
    let soft = j.eta_confidence.as_ref().map(|c| c.is_soft()).unwrap_or(false);
    let when = until(eta, now);
    Some(if soft { format!("about {when} left (rough estimate)") } else { format!("{when} left") })
}

/// The one sentence said in place of a camera box when the printer has no camera.
pub const NO_CAMERA_SENTENCE: &str = "No camera on this printer, so there is no live picture or recording.";

/// The key of the shipped photo of this printer, or None (the screen then says so and draws no wrong photo).
/// Same chain as the phone's `PrinterImageResolver`: exact brand + model after lower-casing and dropping punctuation,
/// "Bambu" and "Bambu Lab" the same maker. No "nearest model of the same brand" rung: a photo of the wrong printer
/// fails silently, where an honest blank does not.
pub fn photo_key(p: &Printer) -> Option<String> {
    let key = |s: &str| s.to_lowercase().chars().filter(|c| c.is_alphanumeric()).collect::<String>();
    let brand = key(p.brand.as_deref()?);
    let brand = if brand == "bambu" { "bambulab".to_string() } else { brand };
    let model = key(p.model.as_deref()?);
    PHOTOS.iter().find(|(b, m, _)| *b == brand && *m == model).map(|(_, _, k)| (*k).to_string())
}

/// (brand key, model key, asset key). The only list of photos; the files are `src/assets/printers/<asset key>.jpg`.
const PHOTOS: [(&str, &str, &str); 4] = [
    ("sovol", "sv08max", "sovol-sv08-max"),
    ("snapmaker", "u1", "snapmaker-u1"),
    ("bambulab", "a1", "bambu-a1"),
    ("bambulab", "h3c", "bambu-h3c"),
];

/// "2h 30m", counted forward from now. NEVER a negative number: a printer whose ETA has passed
/// says "any moment now", which is true and is what the phone says, rather than "-4m left",
/// which reads as a bug.
pub fn until(iso: &str, now: chrono::DateTime<chrono::Utc>) -> String {
    let Ok(then) = chrono::DateTime::parse_from_rfc3339(iso) else {
        return "unknown".to_string();
    };
    let secs = (then.with_timezone(&chrono::Utc) - now).num_seconds();
    if secs <= 30 {
        return "any moment now".to_string();
    }
    let mins = (secs + 59) / 60; // round up: "0m left" on a running print is wrong
    if mins < 60 {
        return format!("{mins}m");
    }
    let (h, m) = (mins / 60, mins % 60);
    if h >= 24 {
        let (d, rh) = (h / 24, h % 24);
        return if rh == 0 { format!("{d}d") } else { format!("{d}d {rh}h") };
    }
    if m == 0 {
        format!("{h}h")
    } else {
        format!("{h}h {m}m")
    }
}

/// Progress as a whole percent, clamped. The hub sends 0.0-1.0.
pub fn percent(p: &Printer) -> Option<u8> {
    let v = p.job.as_ref()?.progress?;
    if !v.is_finite() {
        return None;
    }
    Some((v.clamp(0.0, 1.0) * 100.0).round() as u8)
}

/// What the job line calls the file. The hub sometimes sends a slicer's description rather than a
/// filename (the A1 reports "12x50mm 0.2mm layer, 5 walls, 15% infill"), so this never assumes
/// there is an extension to strip.
pub fn job_title(p: &Printer) -> Option<String> {
    let f = p.job.as_ref()?.file.as_ref()?;
    if f.trim().is_empty() {
        return None;
    }
    Some(f.clone())
}

/// One printer, flattened for the screen, so the webview holds no logic.
#[derive(Debug, Clone, Serialize)]
pub struct PrinterCard {
    pub id: String,
    /// Where the hub lists this printer in the ONE shared order (0 = first). Lists of machines sort by it.
    pub position: usize,
    pub name: String,
    pub group: Group,
    pub state_label: String,
    pub line: String,
    pub percent: Option<u8>,
    pub job_title: Option<String>,
    pub can_start_now: bool,
    pub why_not_startable: Option<String>,
    pub nozzle_c: Option<f64>,
    pub bed_c: Option<f64>,
    pub colour: Option<String>,
    /// A print is on the machine (printing or paused, online): the card then uses the hero layout.
    pub running: bool,
    /// The print's name by the one rule (`jobs::print_name`), never the slicer's settings string.
    pub print_name: Option<String>,
    /// "Layer 46 of 109".
    pub layer_text: Option<String>,
    /// "1h 12m left".
    pub eta_text: Option<String>,
    /// The printer's first camera, in the shape the full camera view takes.
    pub camera: Option<crate::cameras::CameraTile>,
    /// Said in place of the camera box when there is no camera; only on a running card.
    pub no_camera_text: Option<String>,
    /// Which shipped photo is this printer's, or None.
    pub photo_key: Option<String>,
    /// The card offers "Controls": the printer is reachable and is not watch-only. The same rule as the
    /// controls panel itself (`controls::is_offered`), so the button never leads to an empty page.
    pub can_control: bool,
    /// A print that has STOPPED with its job still loaded (paused, or failed with the job on the printer). Its card stays under
    /// the Needs-you row (a stopped print is when the camera, the render and the timeline matter most). The phone's
    /// `PrinterGroups.stoppedWithJob`.
    pub stopped_with_job: bool,
    /// When the hub last heard from the printer (ISO). The app counts "Updated N s ago" from it, ticking.
    pub heard_at: Option<String>,
    /// When the print should finish (ISO), for "23:30 finishes" in the screen's own clock. Only on a running card.
    pub eta_at: Option<String>,
    /// The machine-readable state word (`printing`, `paused`, `idle`, ...), for the screen's lock rules.
    pub state_key: String,
    /// When the print started (ISO), running cards only: the left end of the timeline.
    pub started_at: Option<String>,
    /// The question Stop asks on a running card, naming what is lost, in the hub's own words (`stop_confirm`).
    pub stop_confirm: Option<String>,
    // ROBUSTNESS (workstream E). All empty from a hub that predates the contract; the screen then does as before.
    /// The print's stage in words ("Heating the bed"), said instead of "printing 0%". Only at the very start, or while paused.
    pub stage: Option<String>,
    /// The hub says the finish time cannot be trusted yet: no finish time is drawn, the screen says "Working it out".
    pub finish_unknown: bool,
    /// "Paused 3 h · nozzle cold, bed off". Paused cards only.
    pub paused_line: Option<String>,
    /// Paused with BOTH heaters off: "Check before resuming" leads and Resume steps back.
    pub paused_cold: bool,
    /// The hub's word on the bed while paused: Some(false) = the bed is OFF (the U1 idles it off), Some(true) = held hot, None = not said.
    pub paused_bed_hot: Option<bool>,
    /// Why it paused ("Paused for a colour change"), for a surface with no room for a finish time.
    pub paused_reason: Option<String>,
    /// The next planned pause, while it is still ahead. Printing cards only.
    pub next_pause: Option<crate::model::NextPause>,
    /// `job.skip`: the one answer to "can an object be skipped". None = the old rule.
    pub skip: Option<crate::model::SkipRule>,
    /// The print finished and its part is still on the plate: "Done, take it off" and a Plate cleared button.
    pub done: bool,
    /// "Done: Newt body · finished 2 h ago", only when `done`.
    pub done_line: Option<String>,
    /// What the printer can do (`capabilities` on the wire). Empty = not loaded: nothing is filtered.
    pub capabilities: Vec<String>,
    /// "3 colours" / "PLA": the material words under a print's name. Running cards only.
    pub material_line: Option<String>,
}

/// "Stop the print on SV08 Max and lose 3 h 20 m of printing? It cannot be resumed." A port of the hub's
/// `overview._stop_confirm`, word for word, so a Stop pressed on the app's own buttons asks exactly what the hub's card
/// asks. Pinned against the hub's output in `overview/tests.rs`.
pub fn stop_confirm(name: &str, elapsed_s: Option<f64>) -> String {
    let name = if name.trim().is_empty() { "this printer" } else { name };
    let mins = elapsed_s.filter(|e| e.is_finite() && *e > 0.0).map(|e| (e / 60.0).floor() as i64).unwrap_or(0);
    let lost = if mins >= 60 {
        format!("{} h {} m", mins / 60, mins % 60)
    } else if mins > 0 {
        format!("{mins} min")
    } else {
        return format!("Stop the print on {name}? It cannot be resumed.");
    };
    format!("Stop the print on {name} and lose {lost} of printing? It cannot be resumed.")
}

pub fn card(p: &Printer) -> PrinterCard {
    card_at(p, chrono::Utc::now(), Group::Ready)
}

pub fn card_at(p: &Printer, now: chrono::DateTime<chrono::Utc>, group: Group) -> PrinterCard {
    let temps = p.temps.as_ref();
    let running = p.online && matches!(p.state, State::Printing | State::Paused);
    PrinterCard {
        id: p.id.clone(),
        position: 0,
        name: p.display_name(),
        group,
        state_label: p.state.label().to_string(),
        line: line_of_at(p, now),
        percent: percent(p),
        job_title: job_title(p),
        can_start_now: p.can_start_now(),
        why_not_startable: p.why_not_startable(),
        nozzle_c: temps.and_then(|t| t.active_nozzle().and_then(|n| n.current)),
        bed_c: temps.and_then(|t| t.bed.as_ref().and_then(|b| b.current)),
        colour: p.colour.clone(),
        running: running,
        print_name: running.then(|| job_title(p).map(|f| crate::jobs::print_name::of(&f, None, None).0)).flatten(),
        layer_text: if running { layer_text_of(p) } else { None },
        eta_text: if running { eta_text_of(p, now) } else { None },
        camera: crate::cameras::tiles(std::slice::from_ref(p)).tiles.into_iter().next(),
        no_camera_text: (running && p.cameras.is_empty()).then(|| NO_CAMERA_SENTENCE.to_string()),
        photo_key: photo_key(p),
        can_control: crate::controls::is_offered(p),
        stopped_with_job: p.online && matches!(p.state, State::Paused | State::Error) && p.job.is_some(),
        heard_at: p.heard_at.clone(),
        eta_at: if running && !crate::truth::finish_unknown(p) { p.job.as_ref().and_then(|j| j.eta_at.clone()) } else { None },
        state_key: p.state.wire().to_string(),
        started_at: if running { p.job.as_ref().and_then(|j| j.started_at.clone()) } else { None },
        stop_confirm: running.then(|| stop_confirm(&p.display_name(), p.job.as_ref().and_then(|j| j.elapsed_s))),
        stage: if running { crate::truth::stage_words(p) } else { None },
        finish_unknown: running && crate::truth::finish_unknown(p),
        paused_line: if running && p.state == State::Paused { p.job.as_ref().and_then(|j| j.paused.as_ref()).map(|x| crate::truth::pause_line(x, now)) } else { None },
        paused_bed_hot: if running && p.state == State::Paused { p.job.as_ref().and_then(|j| j.paused.as_ref()).and_then(|x| x.bed_hot) } else { None },
        paused_cold: running && p.state == State::Paused && p.job.as_ref().and_then(|j| j.paused.as_ref()).map_or(false, crate::truth::all_cold),
        paused_reason: if running && p.state == State::Paused { p.job.as_ref().and_then(|j| j.paused.as_ref()).and_then(crate::truth::pause_reason) } else { None },
        next_pause: if running && p.state == State::Printing { p.job.as_ref().and_then(|j| j.next_pause.as_ref()).and_then(|n| crate::truth::live_next_pause(n, now)) } else { None },
        skip: if running { p.job.as_ref().and_then(|j| j.skip.clone()) } else { None },
        done: crate::truth::is_done(p),
        done_line: crate::truth::is_done(p).then(|| crate::truth::done_line(p, job_title(p).map(|f| crate::jobs::print_name::of(&f, None, None).0).as_deref(), now)),
        capabilities: p.capabilities.clone(),
        material_line: if running { crate::truth::material_line(p) } else { None },
    }
}

/// Every printer, in screen order — and a printer in two groups appears TWICE, once per group.
///
/// That is the phone's behaviour (a printing printer with a warning is in Needs you and On
/// track), so the list is keyed by `(group, id)` rather than by id alone.
pub fn cards(printers: &[Printer]) -> Vec<PrinterCard> {
    cards_at(printers, chrono::Utc::now())
}

pub fn cards_at(printers: &[Printer], now: chrono::DateTime<chrono::Utc>) -> Vec<PrinterCard> {
    let mut out: Vec<PrinterCard> = Vec::new();
    for (i, p) in printers.iter().enumerate() {
        for g in groups_of(p) {
            let mut c = card_at(p, now, g);
            c.position = i;
            out.push(c);
        }
    }
    let rank = |g: Group| Group::all().iter().position(|x| *x == g).unwrap_or(99);
    // Inside a group the order is the hub's: the ONE printer order the customer drags into (`PUT /v1/printers/order`), the same
    // on the phone. `sort_by` is stable, so only the group moves a card.
    out.sort_by(|a, b| rank(a.group).cmp(&rank(b.group)));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn now() -> chrono::DateTime<chrono::Utc> {
        chrono::DateTime::parse_from_rfc3339("2025-09-28T20:00:00Z")
            .unwrap()
            .with_timezone(&chrono::Utc)
    }

    fn p(json: &str) -> Printer {
        serde_json::from_str(json).unwrap()
    }

    /// THREE headings, not four, and `Offline` has none. Corrected after review: this test used
    /// to assert four and was named "the phone's four in the phone's order", which was wrong on
    /// both counts -- `PrintersView.swift` renders offline rows under the "Ready" label.
    #[test]
    fn there_are_three_headings_and_offline_has_none() {
        assert_eq!(
            Group::all().map(|g| g.heading()),
            [Some("Needs you"), Some("On track"), Some("Ready"), None]
        );
        // Offline is still last in screen order, so its rows land directly beneath Ready's.
        assert_eq!(Group::all()[3], Group::Offline);
    }

    /// The cards keep the hub's printer order inside each group, whatever the names say. MUTANT: put the sort by name back.
    #[test]
    fn cards_keep_the_hubs_order_inside_a_group() {
        let ps: Vec<Printer> = ["zeta", "alpha", "mid"]
            .iter()
            .map(|n| p(&format!(r#"{{"id":"{n}","name":"{n}","state":"idle","online":true}}"#)))
            .collect();
        let ids: Vec<String> = cards_at(&ps, now()).into_iter().map(|c| c.id).collect();
        assert_eq!(ids, ["zeta", "alpha", "mid"]);
    }

    #[test]
    fn a_resolved_warning_does_not_put_a_printer_in_needs_you() {
        let x = p(r#"{"id":"a","state":"idle","online":true,"alerts":[{"level":"warning","text":"hot","live":false}]}"#);
        assert_eq!(groups_of(&x), vec![Group::Ready]);
        let y = p(r#"{"id":"a","state":"idle","online":true,"alerts":[{"level":"warning","text":"hot","resolved_at":"2025-10-10T10:00:00Z"}]}"#);
        assert_eq!(groups_of(&y), vec![Group::Ready]);
    }

    #[test]
    fn a_stopped_print_keeps_its_card_and_an_idle_or_running_one_is_not_stopped() {
        let card_of = |j: &str| card(&p(j)).stopped_with_job;
        assert!(card_of(r#"{"id":"a","state":"paused","online":true,"job":{"file":"x.gcode"}}"#));
        assert!(card_of(r#"{"id":"a","state":"error","online":true,"job":{"file":"x.gcode"}}"#));
        assert!(!card_of(r#"{"id":"a","state":"error","online":true}"#), "no job, nothing to show");
        assert!(!card_of(r#"{"id":"a","state":"printing","online":true,"job":{"file":"x.gcode"}}"#));
        assert!(!card_of(r#"{"id":"a","state":"paused","online":false,"job":{"file":"x.gcode"}}"#));
    }

    #[test]
    fn a_printing_printer_is_on_track_not_needs_you() {
        let x = p(r#"{"id":"a","state":"printing","online":true}"#);
        assert_eq!(groups_of(&x), vec![Group::OnTrack]);
    }

    /// THE PHONE'S RULE, WHICH THIS CODE GOT WRONG FIRST TIME.
    ///
    /// `PrintersLogic.swift:27-28`: *"A printer in error or paused appears ONLY in Needs you; a
    /// printer that is printing with a warning appears in both (it is still on track, and the
    /// warning wants an answer)."*
    ///
    /// The original returned a single group and put this printer only in Needs you, which took a
    /// running print off the On track list -- so a warning on a healthy print made the print look
    /// as though it had stopped.
    #[test]
    fn a_printing_printer_with_a_warning_is_in_both_needs_you_and_on_track() {
        let x = p(r#"{"id":"a","state":"printing","online":true,
                      "alerts":[{"level":"warn","text":"Nozzle temperature is unstable."}]}"#);
        assert_eq!(groups_of(&x), vec![Group::NeedsYou, Group::OnTrack]);
    }

    /// The other half of the same sentence: paused and error appear in Needs you ONLY, even
    /// though a paused print is arguably still "on" the printer.
    #[test]
    fn paused_and_error_appear_only_in_needs_you() {
        for s in ["paused", "error"] {
            let x = p(&format!(r#"{{"id":"a","state":"{s}","online":true}}"#));
            assert_eq!(groups_of(&x), vec![Group::NeedsYou], "{s}");
        }
    }

    /// An alert level this app has never heard of must still count as serious. Matching on
    /// "warn" | "error" would silently ignore a level the hub adds later, and ignoring an alert
    /// is the wrong way to be wrong. The phone's filter is `level != .info`, which this mirrors.
    #[test]
    fn an_unrecognised_alert_level_counts_as_serious_rather_than_being_ignored() {
        let x = p(r#"{"id":"a","state":"idle","online":true,
                      "alerts":[{"level":"critical","text":"something new"}]}"#);
        assert!(groups_of(&x).contains(&Group::NeedsYou), "an unknown level must not be dropped");
    }

    /// `unknown` sits in Ready on the phone (`[.idle, .complete, .cancelled, .unknown]`), so a
    /// printer whose state this app cannot read is still shown as a machine he owns.
    #[test]
    fn an_unknown_state_is_ready_and_not_dropped_from_the_screen() {
        let x = p(r#"{"id":"a","state":"levitating","online":true}"#);
        assert_eq!(groups_of(&x), vec![Group::Ready]);
    }

    /// Every printer must land in at least one group, or it vanishes off the screen entirely.
    #[test]
    fn every_state_puts_a_printer_somewhere() {
        for s in ["idle", "printing", "paused", "complete", "cancelled", "error", "offline", "nonsense"] {
            let x = p(&format!(r#"{{"id":"a","state":"{s}","online":true}}"#));
            assert!(!groups_of(&x).is_empty(), "{s} put the printer nowhere");
        }
    }

    /// A paused print is the case he actually hit: the U1 sat paused for 3.3 hours with the
    /// heaters off and nothing told him. Paused belongs at the TOP of the screen.
    #[test]
    fn a_paused_print_needs_him() {
        let x = p(r#"{"id":"a","state":"paused","online":true}"#);
        assert!(groups_of(&x).contains(&Group::NeedsYou));
    }

    #[test]
    fn an_error_needs_him() {
        assert!(groups_of(&p(r#"{"id":"a","state":"error","online":true}"#)).contains(&Group::NeedsYou));
    }

    /// A warn-or-error alert promotes an otherwise-fine printer. An `info` alert does not: if
    /// every notice moved a printer to the top, the top would stop meaning anything.
    #[test]
    fn a_loud_alert_promotes_a_printing_printer_but_an_info_alert_does_not() {
        let loud = p(r#"{"id":"a","state":"printing","online":true,
                         "alerts":[{"level":"warn","text":"Nozzle temperature is unstable."}]}"#);
        assert!(groups_of(&loud).contains(&Group::NeedsYou));

        let quiet = p(r#"{"id":"a","state":"printing","online":true,
                          "alerts":[{"level":"info","text":"Filament changed."}]}"#);
        assert_eq!(groups_of(&quiet), vec![Group::OnTrack], "info must not promote");
    }

    #[test]
    fn offline_beats_everything_including_a_loud_alert() {
        let x = p(r#"{"id":"a","state":"printing","online":false,
                      "alerts":[{"level":"error","text":"boom"}]}"#);
        assert_eq!(groups_of(&x), vec![Group::Offline], "an unreachable printer cannot be acted on");
        assert_eq!(line_of_at(&x, now()), "Offline");
    }

    #[test]
    fn idle_done_and_cancelled_are_all_ready() {
        for s in ["idle", "complete", "cancelled"] {
            let x = p(&format!(r#"{{"id":"a","state":"{s}","online":true}}"#));
            assert_eq!(groups_of(&x), vec![Group::Ready], "{s}");
        }
    }

    /// Every idle printer's chip says "Ready"; the line says how the last print ended. From an older hub with no `last_print`,
    /// the printer's own word without a time.
    #[test]
    fn the_ready_line_says_how_the_last_print_ended() {
        let line = |s: &str| line_of_at(&p(&format!(r#"{{"id":"a","state":"{s}","online":true}}"#)), now());
        assert_eq!(line("idle"), "Ready");
        assert_eq!(line("complete"), "Last print finished");
        assert_eq!(line("cancelled"), "Last print cancelled");
        assert_eq!(line("error"), "Needs attention");
        for s in ["idle", "complete", "cancelled"] {
            let x = p(&format!(r#"{{"id":"a","state":"{s}","online":true}}"#));
            assert_eq!(card_at(&x, now(), Group::Ready).state_label, "Ready", "{s}");
        }
    }

    /// MUTATION: drop the `last_print` branch of `last_print_text_at`.
    #[test]
    fn the_hubs_last_print_gives_the_time_and_survives_a_restart() {
        let t = now() - chrono::Duration::minutes(125);
        let mk = |state: &str, outcome: &str| {
            p(&format!(
                r#"{{"id":"a","state":"{state}","online":true,"last_print":{{"outcome":"{outcome}","ended_at":"{}"}}}}"#,
                t.to_rfc3339()
            ))
        };
        assert_eq!(line_of_at(&mk("complete", "complete"), now()), "Last print finished 2h ago");
        assert_eq!(line_of_at(&mk("idle", "complete"), now()), "Last print finished 2h ago", "Klipper standby after a restart");
        assert_eq!(line_of_at(&mk("idle", "error"), now()), "Last print failed 2h ago");
        assert_eq!(line_of_at(&mk("idle", "unknown"), now()), "Last print ended 2h ago");
        assert_eq!(last_print_text_at(&mk("printing", "complete"), now()), None);
        let bad = p(r#"{"id":"a","state":"idle","online":true,"last_print":"garbage"}"#);
        assert_eq!(line_of_at(&bad, now()), "Ready", "a shape it cannot read costs the line, never the printer");
    }

    /// The real SV08 line on the night this was written.
    #[test]
    fn a_printing_line_gives_the_layer_and_the_time_left() {
        let x = p(r#"{"id":"sv08-max","name":"SV08 Max","state":"printing","online":true,
                      "job":{"file":"16x_Wyverns_60pct_SV08Max.gcode","progress":0.77,"layer":46,
                             "total_layers":109,"eta_at":"2025-09-29T04:01:44Z",
                             "eta_confidence":"high"}}"#);
        assert_eq!(line_of_at(&x, now()), "Layer 46 of 109 · 8h 2m left");
        assert_eq!(percent(&x), Some(77));
    }

    /// A LOW-confidence estimate must SAY it is rough. Presenting a soft number as a hard one is
    /// how an ETA stops being trusted at all.
    #[test]
    fn a_low_confidence_eta_is_labelled_rough() {
        let x = p(r#"{"id":"a","state":"printing","online":true,
                      "job":{"layer":1,"total_layers":10,"eta_at":"2025-09-28T21:00:00Z",
                             "eta_confidence":0.2}}"#);
        assert_eq!(line_of_at(&x, now()), "Layer 1 of 10 · about 1h left (rough estimate)");
    }

    #[test]
    fn a_high_confidence_eta_is_not_hedged() {
        let x = p(r#"{"id":"a","state":"printing","online":true,
                      "job":{"eta_at":"2025-09-28T21:00:00Z","eta_confidence":0.95}}"#);
        assert_eq!(line_of_at(&x, now()), "1h left");
    }

    #[test]
    fn a_paused_line_leads_with_paused() {
        let x = p(r#"{"id":"a","state":"paused","online":true,
                      "job":{"layer":0,"total_layers":250,"eta_at":"2025-09-28T20:03:04Z",
                             "eta_confidence":0.95}}"#);
        let l = line_of_at(&x, now());
        assert!(l.starts_with("Paused · "), "{l}");
        assert!(l.contains("Layer 0 of 250"), "{l}");
    }

    /// A printing printer with no job detail at all still gets a word, not an empty row.
    #[test]
    fn printing_with_no_job_detail_still_says_printing() {
        assert_eq!(line_of_at(&p(r#"{"id":"a","state":"printing","online":true}"#), now()), "Printing");
    }

    /// An ETA in the past is "any moment now", never a negative. The U1's ETA had already passed
    /// while it sat paused, so this is the live case and not a hypothetical.
    #[test]
    fn a_passed_eta_never_prints_a_negative() {
        assert_eq!(until("2025-09-28T19:00:00Z", now()), "any moment now");
        assert_eq!(until("2025-09-28T20:00:00Z", now()), "any moment now");
        let x = p(r#"{"id":"a","state":"printing","online":true,
                      "job":{"eta_at":"2025-09-28T19:21:24Z","eta_confidence":"medium"}}"#);
        let l = line_of_at(&x, now());
        assert!(!l.contains('-'), "{l}");
        assert_eq!(l, "any moment now left");
    }

    #[test]
    fn time_left_reads_as_english_at_every_scale() {
        assert_eq!(until("2025-09-28T20:01:00Z", now()), "1m");
        assert_eq!(until("2025-09-28T20:45:00Z", now()), "45m");
        assert_eq!(until("2025-09-28T21:00:00Z", now()), "1h");
        assert_eq!(until("2025-09-28T22:30:00Z", now()), "2h 30m");
        assert_eq!(until("2025-09-29T04:01:44Z", now()), "8h 2m");
        assert_eq!(until("2025-09-29T20:00:00Z", now()), "1d");
        assert_eq!(until("2025-09-30T02:00:00Z", now()), "1d 6h");
        assert_eq!(until("not a date", now()), "unknown");
    }

    /// Progress is clamped, and a nonsense value yields no bar rather than a bar off the end of
    /// the card.
    #[test]
    fn progress_is_clamped_and_nonsense_shows_no_bar() {
        let mk = |v: &str| p(&format!(r#"{{"id":"a","state":"printing","online":true,"job":{{"progress":{v}}}}}"#));
        assert_eq!(percent(&mk("0.77")), Some(77));
        assert_eq!(percent(&mk("0")), Some(0));
        assert_eq!(percent(&mk("1")), Some(100));
        assert_eq!(percent(&mk("1.4")), Some(100));
        assert_eq!(percent(&mk("-0.2")), Some(0));
        assert_eq!(percent(&p(r#"{"id":"a","state":"idle"}"#)), None);
    }

    /// The A1 reports a slicer description where a filename is expected. Stripping an extension
    /// that is not there, or refusing to show it, would both lose the only thing naming the job.
    #[test]
    fn a_job_title_that_is_not_a_filename_is_shown_as_it_is() {
        let x = p(r#"{"id":"bambu-a1","state":"paused","online":true,
                      "job":{"file":"12x50mm 0.2mm layer, 5 walls, 15% infill"}}"#);
        assert_eq!(job_title(&x).unwrap(), "12x50mm 0.2mm layer, 5 walls, 15% infill");
        assert!(job_title(&p(r#"{"id":"a","job":{"file":"  "}}"#)).is_none());
        assert!(job_title(&p(r#"{"id":"a"}"#)).is_none());
    }

    /// THE SCREEN, as it stood live: a paused A1 at the top, two printing Klippers below it.
    #[test]
    fn the_live_three_sort_into_needs_you_then_on_track() {
        let ps: Vec<Printer> = serde_json::from_str(
            r#"[{"id":"sv08-max","name":"SV08 Max","state":"printing","online":true,
                 "capabilities":["start"],
                 "job":{"layer":46,"total_layers":109,"eta_at":"2025-09-29T04:01:44Z",
                        "eta_confidence":"high","progress":0.77}},
                {"id":"snapmaker-u1","name":"Snapmaker U1","state":"printing","online":true,
                 "capabilities":["start"],
                 "job":{"layer":12,"total_layers":20,"eta_at":"2025-09-28T20:21:24Z",
                        "eta_confidence":"medium","progress":0.59}},
                {"id":"bambu-a1","name":"Bambu A1","state":"paused","online":true,
                 "capabilities":["status"],"job":{"progress":0.0,"total_layers":250,"layer":0}}]"#,
        )
        .unwrap();

        let cs = cards_at(&ps, now());
        assert_eq!(
            cs.iter().map(|c| (c.group, c.name.as_str())).collect::<Vec<_>>(),
            vec![
                (Group::NeedsYou, "Bambu A1"),
                // Inside a group the order is the hub's (the one shared printer order), here SV08 first.
                (Group::OnTrack, "SV08 Max"),
                (Group::OnTrack, "Snapmaker U1"),
            ],
            "the paused one goes first; inside a group it is the hub's order"
        );
        // And not one of them offers a Print button, each for its own reason.
        assert!(cs.iter().all(|c| !c.can_start_now));
        assert!(cs.iter().all(|c| c.why_not_startable.is_some()));
    }

    #[test]
    fn an_empty_hub_produces_an_empty_screen_rather_than_an_error() {
        assert!(cards_at(&[], now()).is_empty());
    }

    #[test]
    fn the_card_carries_the_temperatures_it_has_and_omits_the_ones_it_has_not() {
        let x = p(r#"{"id":"a","state":"printing","online":true,
                      "temps":{"nozzles":[{"id":"0","current":220.1,"target":220.0}],
                               "bed":{"current":60.0,"target":60.0}}}"#);
        let c = card_at(&x, now(), Group::OnTrack);
        assert_eq!(c.nozzle_c, Some(220.1));
        assert_eq!(c.bed_c, Some(60.0));

        let bare = card_at(&p(r#"{"id":"a","state":"idle","online":true}"#), now(), Group::Ready);
        assert!(bare.nozzle_c.is_none() && bare.bed_c.is_none());
    }

    #[test]
    fn a_running_print_card_carries_everything_the_hero_layout_draws() {
        let x = p(r#"{"id":"a","name":"SV08 Max","brand":"Sovol","model":"SV08 Max","state":"printing","online":true,
                      "cameras":[{"id":"cam1","name":"Chamber"}],
                      "job":{"file":"0.15mm layer, 1 walls, 19% infill.gcode","layer":46,"total_layers":109,
                             "eta_at":"2025-09-28T21:12:00Z","progress":0.4}}"#);
        let c = card_at(&x, now(), Group::OnTrack);
        assert!(c.running);
        assert_eq!(c.layer_text.as_deref(), Some("Layer 46 of 109"));
        assert_eq!(c.eta_text.as_deref(), Some("1h 12m left"));
        assert_eq!(c.print_name.as_deref(), Some(crate::jobs::print_name::UNNAMED), "settings-only file is never shown as the name");
        assert_eq!(c.camera.as_ref().unwrap().camera_id, "cam1");
        assert!(c.no_camera_text.is_none());
        assert_eq!(c.photo_key.as_deref(), Some("sovol-sv08-max"));
    }

    #[test]
    fn a_running_print_with_no_camera_gets_the_one_plain_sentence() {
        let x = p(r#"{"id":"a","state":"paused","online":true,"job":{"file":"Benchy.gcode"}}"#);
        let c = card_at(&x, now(), Group::NeedsYou);
        assert!(c.running && c.camera.is_none());
        assert_eq!(c.no_camera_text.as_deref(), Some("No camera on this printer, so there is no live picture or recording."));
    }

    #[test]
    fn an_idle_or_offline_printer_is_not_a_hero_card() {
        for j in [r#"{"id":"a","state":"idle","online":true}"#, r#"{"id":"a","state":"printing","online":false}"#] {
            let c = card_at(&p(j), now(), Group::Ready);
            assert!(!c.running && c.print_name.is_none() && c.layer_text.is_none() && c.no_camera_text.is_none(), "{j}");
        }
    }

    #[test]
    fn a_photo_is_only_ever_the_exact_model_never_the_nearest() {
        let k = |b: &str, m: &str| photo_key(&p(&format!(r#"{{"id":"a","brand":"{b}","model":"{m}"}}"#)));
        assert_eq!(k("Bambu", "A1").as_deref(), Some("bambu-a1"));
        assert_eq!(k("Bambu Lab", "a1").as_deref(), Some("bambu-a1"));
        assert_eq!(k("Snapmaker", "U1").as_deref(), Some("snapmaker-u1"));
        assert_eq!(k("Bambu Lab", "A1 Mini"), None);
        assert_eq!(k("Bambu Lab", "H3C").as_deref(), Some("bambu-h3c"));
        assert_eq!(k("Bambu", "h3c").as_deref(), Some("bambu-h3c"));
        assert_eq!(k("Bambu Lab", "H3"), None);
    }
}
