//! The tier chip on a printer's page and the sheet it opens: "What you can do from here" / "Not on this printer". A port of
//! the phone's `PrinterAbilities` and `PrinterAbilitiesSheet` (`PrinterDetailView.swift`), word for word.
//!
//! THE SHEET IS BUILT FROM THE PRINTER'S OWN CAPABILITIES, not from the tier. The chip on a Bambu A1 reads "Control",
//! tapping it did nothing, and "full" explained nothing. A sentence per tier cannot describe a machine (the A1 is `control` AND has
//! files), so the lines are the facts. The tier word is the chip's text and the sheet's "Paired for control" line and nothing else
//! leans on it.
//!
//! `status` is deliberately in neither list: every printer has it. Only SIX absences are named (`NOTABLE`), because a list of
//! seventeen things a printer cannot do is a wall.
//!
//! This file sends nothing; the chip and the sheet are drawn from the printer the page already read.

use serde::Serialize;

use crate::model::Printer;

/// Plain-English phrase per capability, in the order a customer would care about.
const PHRASES: [(&str, &str); 17] = [
    ("camera", "see its camera"),
    ("pause", "pause a print"),
    ("resume", "resume a print"),
    ("stop", "stop a print"),
    ("temps", "change the nozzle and bed heat"),
    ("speed", "change how fast it prints"),
    ("fans", "control its fans"),
    ("light", "turn its light on and off"),
    ("files", "browse the files on it"),
    ("start", "start a print from a file on it"),
    ("jog", "move the head"),
    ("extrude", "load and unload filament"),
    ("calibrate", "run its calibrations"),
    ("gcode_console", "send G-code"),
    ("bed_mesh", "see the shape of its bed"),
    ("macros", "read its own settings and macros"),
    ("skip_objects", "drop objects from a running plate"),
];

/// Only the absences a customer would go looking for.
const NOTABLE: [&str; 6] = ["camera", "files", "start", "bed_mesh", "macros", "skip_objects"];

const REASON: &str = "This is what the printer itself lets PrinterPilot do. Nothing is switched off at this end.";

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TierChip {
    /// "Watch", "Control" or "Full".
    pub word: String,
    /// "watch", "control" or "full": which colour the chip takes. The word itself is not a style.
    pub tone: String,
    /// What a screen reader says: "Control pairing. What this printer can do."
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Abilities {
    pub chip: TierChip,
    pub title: String,
    /// "Paired for control".
    pub paired_for: String,
    pub can_heading: String,
    /// None when the printer reports nothing it can do: the heading is then not drawn either.
    pub can: Option<String>,
    pub cannot_heading: String,
    pub cannot: Option<String>,
    /// Said under the "Not on this printer" line, and only with it.
    pub cannot_reason: Option<String>,
}

fn has(p: &Printer, cap: &str) -> bool {
    p.capabilities.iter().any(|c| c == cap)
}

pub fn can(p: &Printer) -> Vec<&'static str> {
    PHRASES.iter().filter(|(c, _)| has(p, c)).map(|(_, t)| *t).collect()
}

pub fn cannot(p: &Printer) -> Vec<&'static str> {
    PHRASES.iter().filter(|(c, _)| NOTABLE.contains(c) && !has(p, c)).map(|(_, t)| *t).collect()
}

/// "See its camera, pause a print and stop a print." A sentence, not a bullet list, because it is read on a small screen.
pub fn sentence(items: &[&str]) -> String {
    let joined = match items {
        [] => return String::new(),
        [one] => (*one).to_string(),
        [rest @ .., last] => format!("{} and {}", rest.join(", "), last),
    };
    let mut chars = joined.chars();
    let first: String = chars.next().map(|c| c.to_uppercase().collect()).unwrap_or_default();
    format!("{first}{}.", chars.as_str())
}

/// The tier, as the phone reads it: `watch`, `control`, `full`, and anything else falls back to `watch` (`LenientEnum`).
fn chip(tier: &str) -> TierChip {
    let (word, tone) = match tier {
        "control" => ("Control", "control"),
        "full" => ("Full", "full"),
        _ => ("Watch", "watch"),
    };
    TierChip { word: word.to_string(), tone: tone.to_string(), label: format!("{word} pairing. What this printer can do.") }
}

/// None when the hub did not say a tier at all: a chip is not invented for a printer that has none.
pub fn of(p: &Printer) -> Option<Abilities> {
    let tier = p.tier.as_deref()?;
    let chip = chip(tier);
    let (yes, no) = (can(p), cannot(p));
    Some(Abilities {
        title: p.display_name(),
        paired_for: format!("Paired for {}", chip.word.to_lowercase()),
        can_heading: "What you can do from here".to_string(),
        can: (!yes.is_empty()).then(|| sentence(&yes)),
        cannot_heading: "Not on this printer".to_string(),
        cannot_reason: (!no.is_empty()).then(|| REASON.to_string()),
        cannot: (!no.is_empty()).then(|| sentence(&no)),
        chip,
    })
}

#[cfg(test)]
mod tests;
