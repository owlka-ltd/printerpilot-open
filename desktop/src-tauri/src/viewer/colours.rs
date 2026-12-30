//! BAMBU HANDY'S "CUSTOMIZE COLORS" for the 3D viewer, the desktop's copy of the phone's `ViewerColourMap.swift`.
//!
//! Each colour of the file is drawn as "file colour -> chosen colour". THE DEFAULT NEVER GUESSES: it is the file's own colour.
//! Only a part with NO colour of its own is drawn in the reel of a printer that reports exactly one. A nearest-colour guess
//! ignores material and is wrong whenever the wanted reel is not reported or is another material, and one reported reel does
//! not mean a one-head printer: the hub leaves empty slots out of `materials`. The loaded filaments are still
//! offered first in the panel.
//!
//! THREAT MODEL: forgetting and mis-matching. This only changes what is DRAWN; the file and the print are never touched.
//! Not mirrored from the phone: the answer a file got from Prepare (`slot_remaps`), because the desktop viewer is not handed
//! one.

use serde::Serialize;

use super::{normalise_hex, PrinterInfo};

/// One filament colour on offer, "#RRGGBB" upper-case.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Swatch {
    pub hex: String,
    pub name: String,
}

/// The phone's `ColourChoices.palette`: the same 16 swatches.
pub const PALETTE: [(&str, &str); 16] = [
    ("#FFFFFF", "White"), ("#D9D9D9", "Light grey"), ("#808080", "Grey"), ("#1A1A1A", "Black"),
    ("#E53935", "Red"), ("#FF7043", "Orange"), ("#FDD835", "Yellow"), ("#7CB342", "Green"),
    ("#00897B", "Teal"), ("#29B6F6", "Sky blue"), ("#1E5BD8", "Blue"), ("#6A3FC6", "Purple"),
    ("#EC407A", "Pink"), ("#8D6E63", "Brown"), ("#D7B98E", "Wood"), ("#C0A060", "Gold"),
];

pub fn palette() -> Vec<Swatch> {
    PALETTE.iter().map(|(h, n)| Swatch { hex: (*h).into(), name: (*n).into() }).collect()
}

/// What the printer reports loaded: only slots with a real colour, one swatch per distinct colour in slot order, named by the
/// material's own name or type and never invented. Reads the hub's `materials[]` (`colour_hex`, `type`, `name`).
pub fn loaded_from(materials: &serde_json::Value) -> Vec<Swatch> {
    let mut out: Vec<Swatch> = Vec::new();
    for m in materials.as_array().map(|a| a.as_slice()).unwrap_or_default() {
        let Some(hex) = normalise_hex(m.get("colour_hex").and_then(|v| v.as_str())) else { continue };
        if out.iter().any(|s| s.hex == hex) {
            continue;
        }
        let word = |k: &str| m.get(k).and_then(|v| v.as_str()).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
        out.push(Swatch { hex, name: word("name").or_else(|| word("type")).unwrap_or_else(|| "Loaded filament".into()) });
    }
    out
}

// ------------------------------------------------------------------------------------------ the default

/// What the viewer draws before the customer changes anything: one per part, in part order; None = draw the plain material
/// (the part has no colour of its own). `slots` is how many filament slots the printer REPORTS, with or without a usable
/// colour (`PrinterInfo::slots`); `loaded` is the usable colours among them.
pub fn make_default(file_colours: &[Option<String>], loaded: &[Swatch], slots: Option<usize>) -> Vec<Option<String>> {
    // The one reported reel is for parts with no colour of their own, never over a colour the file has.
    let only = loaded.first().filter(|_| slots == Some(1)).and_then(|s| normalise_hex(Some(&s.hex)));
    file_colours.iter().map(|c| normalise_hex(c.as_deref()).or_else(|| only.clone())).collect()
}

// ------------------------------------------------------------------------------------------ what the panel shows

/// Everything the "Customize colours" panel and the first draw need, for one printer.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ColourPlan {
    pub printer_id: Option<String>,
    pub printer_name: Option<String>,
    /// One per part: what is drawn before any choice, or None for the plain material.
    pub defaults: Vec<Option<String>>,
    pub loaded: Vec<Swatch>,
    /// Filaments on the customer's OTHER printers: the only library of filament colours the app has.
    pub library: Vec<Swatch>,
    pub palette: Vec<Swatch>,
}

pub fn plan(file_colours: &[Option<String>], printers: &[PrinterInfo], chosen: Option<&str>) -> ColourPlan {
    let here = chosen.and_then(|id| printers.iter().find(|p| p.id == id));
    let loaded = here.map(|p| p.loaded.clone()).unwrap_or_default();
    let defaults = make_default(file_colours, &loaded, here.and_then(|p| p.slots));
    let mut library: Vec<Swatch> = Vec::new();
    for p in printers.iter().filter(|p| Some(p.id.as_str()) != chosen) {
        for s in &p.loaded {
            if !loaded.iter().any(|l| l.hex == s.hex) && !library.iter().any(|l| l.hex == s.hex) {
                library.push(Swatch { hex: s.hex.clone(), name: format!("{} ({})", s.name, p.name) });
            }
        }
    }
    ColourPlan {
        printer_id: here.map(|p| p.id.clone()),
        printer_name: here.map(|p| p.name.clone()),
        defaults,
        loaded,
        library,
        palette: palette(),
    }
}
