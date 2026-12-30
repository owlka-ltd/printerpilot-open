//! COLOUR MIXING: two or three loaded filaments printed as thin alternating layers that read as an in-between colour
//! (OrcaSlicer 2.5's "mixed colour", an ordinary slice on the hub's OrcaSlicer 2.5.1). Offered while the hub reports
//! `can_mix` (`slicer_orca.rs` `Mixing`), never on the retired 2.5 preview. The Mac twin of the phone's mixing card (hub
//! contract, "Colour mixing").
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **Choosing writes nothing.** Picking filaments, moving the ratio, a gradient, fine layers and where it applies are held
//!   HERE and send nothing. The predicted colour (`POST /v1/slicer/mix/suggest`) and the extra tool changes
//!   (`POST /v1/slicer/mix/estimate`) are arithmetic on the hub, no OrcaSlicer and no printer. The mix goes with the next slice
//!   the customer asks for, as `mix` (and `mix_compare: true`, so the finished job says what mixing really added).
//! * **No mix, no key.** With mixing off the slice body is byte for byte what it always was.
//! * **The filaments are the printer's loaded ones, head 1 first.** A mixed slice names one filament per reported slot (the
//!   chosen filament preset, repeated: a mix is only of one material, which Orca requires and which this file checks against
//!   what each head reports), so filament N of the slice is head N.
//! * **The hub's band is kept here too**: every share 10% to 90%, at most three filaments, a gradient of two only and always
//!   with fine layers (the hub moves anything else and says so; this says so first).
//! * **A mix belongs to one file on one printer.** A different file or printer clears it, checked again at the click that slices.
//! * **On a printer that slices per tray (the Bambu Lab H3C) the filaments are its loaded TRAYS.** Bambu Studio mixes there (hub
//!   `mix_engine: "bambu_studio"`). The filaments to mix are read from `GET /v1/printers/{id}/trays` (the numbers a slice's
//!   `trays` names), and the slice sends `trays` = every loaded tray with a colour that the printer says which PrintTool feeds,
//!   in slot order, with the mix's components numbered into that list. No `filament` list is grown: the hub chooses each tray's
//!   filament profile from its reel (`service._bambu_trays`). A loose model (STL, OBJ, STEP) on such a printer takes ONE
//!   whole-model mix (hub: `apply_to` objects on a loose model is `422`), so only the whole model is offered.
//!
//! THREAT MODEL: accidents (a mix of PLA and PETG, a share outside the band, a mix carried to another file). Not a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

pub const TITLE: &str = "Colour mixing";
pub const BADGE: &str = "OrcaSlicer 2.5";
/// The badge on a printer Bambu Studio mixes for (the H3C).
pub const BADGE_BAMBU: &str = "Bambu Studio";
pub const NO_TRAYS_TO_MIX: &str = "This printer reports fewer than two loaded trays with a colour, so there is nothing to mix.";
pub const WHOLE_MODEL_ONLY: &str = "This file is a single model, so on this printer a mixed colour colours all of it. To mix only some objects, use a 3MF project with separate objects.";
pub const ALL_TRAYS_GO: &str = "Every loaded tray goes with this slice, so the mix can use any of them.";
pub const INTRO: &str = "Print two or three loaded filaments in thin alternating layers, so the part reads as a colour in between. Nothing is sliced until you press Slice.";
pub const NOT_ENOUGH: &str = "Mixing needs at least two filaments loaded. This printer reports fewer.";
pub const NO_FILAMENT_ROUTE: &str = "This hub does not say what is loaded on the printer, so there is nothing to mix.";
pub const CHOOSE_TWO: &str = "Choose two or three filaments to mix.";
pub const CHOOSE_OBJECTS: &str = "Choose at least one object to mix, or mix the whole model.";
pub const THREE_AT_MOST: &str = "A mix takes at most three filaments.";
pub const GRADIENT_TWO: &str = "A gradient blends exactly two filaments.";
pub const GRADIENT_FINE: &str = "A gradient needs fine layers, so they are on.";
pub const FINE_NOTE: &str = "Fine layers split every layer into thin layers of each filament: the exact ratio, about twice the tool changes. Off, whole layers alternate and OrcaSlicer prints the nearest simple ratio.";
pub const SHARE_MIN: f64 = 10.0;
pub const SHARE_MAX: f64 = 90.0;
pub const MAX_COMPONENTS: usize = 3;
/// How long reading a big project's objects may take: the phone's 120 s.
pub const OBJECTS_WAIT: std::time::Duration = std::time::Duration::from_secs(120);

// ------------------------------------------------------------------------------------- what is loaded

#[derive(Debug, Clone, PartialEq)]
pub struct Loaded {
    /// The filament number of a mixed slice: 1 = the first slot the printer reports.
    pub number: i64,
    pub colour: Option<String>,
    pub material: Option<String>,
    pub name: Option<String>,
    /// On a printer that slices per tray: the hub's tray number (what a slice's `trays` names). None everywhere else.
    pub tray: Option<i64>,
    /// On a printer that slices per tray: the tray's name ("AMS 1, slot 3").
    pub place: Option<String>,
}

fn hex(s: Option<&str>) -> Option<String> {
    let s = s?.trim().trim_start_matches('#');
    (s.len() == 6 && s.chars().all(|c| c.is_ascii_hexdigit())).then(|| format!("#{}", s.to_uppercase()))
}

/// `GET /v1/printers/{id}/filament` -> one entry per slot, in slot order, numbered from 1.
pub fn loaded_of(v: &Value) -> Vec<Loaded> {
    let mut slots: Vec<&Value> = v.get("slots").and_then(Value::as_array).map(|a| a.iter().collect()).unwrap_or_default();
    slots.sort_by_key(|s| s.get("slot").and_then(Value::as_i64).unwrap_or(0));
    slots
        .iter()
        .enumerate()
        .map(|(i, s)| {
            let l = s.get("loaded").filter(|l| l.is_object());
            let text = |k: &str| l.and_then(|l| l.get(k)).and_then(Value::as_str).map(str::trim).filter(|t| !t.is_empty()).map(str::to_string);
            Loaded {
                number: i as i64 + 1,
                colour: hex(l.and_then(|l| l.get("colour_hex")).and_then(Value::as_str)),
                material: text("type"),
                name: text("name"),
                tray: None,
                place: None,
            }
        })
        .collect()
}

/// `GET /v1/printers/{id}/trays` on a printer that slices per tray (the H3C) -> the trays a mixed slice can send: every loaded
/// tray with a colour whose PrintTool the printer reports (the hub refuses a tray without one), in SLOT order, numbered from 1.
/// That numbering IS the slice: filament N of the mix is the N-th tray of the `trays` it sends.
pub fn loaded_of_trays(v: &Value) -> Vec<Loaded> {
    let mut trays = crate::trays::trays_of(v);
    trays.sort_by_key(|t| t.slot);
    trays
        .iter()
        .filter(|t| t.tool.is_some())
        .filter_map(|t| Some((t, hex(t.colour_hex.as_deref())?)))
        .enumerate()
        .map(|(i, (t, colour))| Loaded {
            number: i as i64 + 1,
            colour: Some(colour),
            material: t.kind.clone(),
            name: t.name.clone(),
            tray: Some(t.slot),
            place: Some(crate::trays::tray_label(t.slot, Some(t))),
        })
        .collect()
}

// ------------------------------------------------------------------------------------- the mix being chosen

#[derive(Debug, Clone, PartialEq)]
pub struct ObjectChoice {
    pub id: Value,
    pub name: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Mix {
    pub components: Vec<i64>,
    /// Percentages, one per component, each 10..=90, adding to 100.
    pub shares: Vec<f64>,
    /// The first component's share at the bottom and at the top.
    pub gradient: Option<(f64, f64)>,
    pub fine_layers: bool,
    /// None = the whole model; Some = these object ids.
    pub objects: Option<Vec<Value>>,
}

impl Default for Mix {
    fn default() -> Self {
        Mix { components: Vec::new(), shares: Vec::new(), gradient: None, fine_layers: false, objects: None }
    }
}

/// One change from the window. The window names what was touched; this decides what it means.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "op", rename_all = "camelCase")]
pub enum Change {
    On,
    Off,
    /// Add or take away one filament.
    Filament { number: i64 },
    /// One component's share, in percent.
    Share { index: usize, value: f64 },
    Gradient { on: bool },
    /// The first filament's share at the bottom (`from`) or the top (`to`).
    GradientEnd { end: String, value: f64 },
    FineLayers { on: bool },
    WholeModel,
    /// Mix only the objects ticked below (none yet: Slice says to choose one).
    ChosenObjects,
    Object { id: Value, on: bool },
    /// A suggestion from "Match a colour".
    Use { components: Vec<i64>, ratio: Vec<f64> },
}

#[derive(Debug, Default)]
pub struct Held {
    model_path: String,
    printer_id: String,
    loaded: Option<Vec<Loaded>>,
    mix: Option<Mix>,
    objects: Option<Vec<ObjectChoice>>,
    objects_problem: Option<String>,
    note: Option<String>,
    /// The printer slices per tray (the H3C): `loaded` came from its trays, and the slice sends them as `trays`.
    by_tray: bool,
}

/// What a mixed slice adds to the body (`attach`).
#[derive(Debug, Clone, PartialEq)]
pub struct MixRequest {
    /// The hub's `mix` list.
    pub mix: Value,
    /// How many filaments the slice names.
    pub filaments: usize,
    /// On a printer that slices per tray: the trays to send, in order (filament N = the N-th). None everywhere else.
    pub trays: Option<Vec<i64>>,
}

fn equal_shares(n: usize) -> Vec<f64> {
    if n == 0 {
        return vec![];
    }
    let each = (100.0 / n as f64).floor();
    let mut v = vec![each; n];
    v[0] += 100.0 - each * n as f64;
    v
}

/// Move share `i` to `value` and the others with it, keeping every share in the band and the total at 100.
pub fn set_share(shares: &mut [f64], i: usize, value: f64) {
    let n = shares.len();
    if i >= n || n < 2 {
        return;
    }
    let hi = (100.0 - SHARE_MIN * (n as f64 - 1.0)).min(SHARE_MAX);
    let v = if value.is_finite() { value.round().clamp(SHARE_MIN, hi) } else { shares[i] };
    let rest = 100.0 - v;
    let others: Vec<usize> = (0..n).filter(|j| *j != i).collect();
    let old: f64 = others.iter().map(|j| shares[*j]).sum();
    for j in &others {
        shares[*j] = if old > 0.0 { (shares[*j] / old * rest).round() } else { (rest / others.len() as f64).round() };
        shares[*j] = shares[*j].max(SHARE_MIN);
    }
    shares[i] = v;
    // Rounding and the floor can leave the total off by a little: the largest other share takes the difference.
    let total: f64 = shares.iter().sum();
    if let Some(&big) = others.iter().max_by(|a, b| shares[**a].total_cmp(&shares[**b])) {
        shares[big] += 100.0 - total;
    }
}

/// Any list of positive shares (`[3, 2]`) as percentages inside the band.
pub fn fit_shares(ratio: &[f64]) -> Vec<f64> {
    let total: f64 = ratio.iter().filter(|x| x.is_finite() && **x > 0.0).sum();
    if ratio.len() < 2 || total <= 0.0 {
        return equal_shares(ratio.len());
    }
    let mut v: Vec<f64> = ratio.iter().map(|x| (x.max(0.0) / total * 100.0).round()).collect();
    let first = v[0];
    set_share(&mut v, 0, first);
    v
}

impl Held {
    /// The file and printer the screen is on. A different one throws the mix away (it named that printer's heads).
    pub fn sync(&mut self, model_path: &str, printer_id: &str) -> bool {
        if self.model_path == model_path && self.printer_id == printer_id {
            return false;
        }
        *self = Held { model_path: model_path.to_string(), printer_id: printer_id.to_string(), ..Held::default() };
        true
    }

    /// Whether the printer slices per tray (the H3C). Set with what is loaded, from the same answer.
    pub fn set_by_tray(&mut self, by_tray: bool) {
        self.by_tray = by_tray;
    }

    /// The printer slices per tray and the file is a loose model: only the whole model can be mixed.
    pub fn whole_model_only(&self) -> bool {
        self.by_tray && !self.model_path.to_lowercase().ends_with(".3mf")
    }

    /// The slicer that mixes, by name, for sentences: Bambu Studio on a printer that slices per tray.
    fn slicer_name(&self) -> &'static str {
        if self.by_tray { "Bambu Studio" } else { "OrcaSlicer" }
    }

    pub fn set_loaded(&mut self, loaded: Option<Vec<Loaded>>) {
        self.loaded = loaded;
        let ok: Vec<i64> = self.mixable().iter().map(|l| l.number).collect();
        if let Some(m) = self.mix.as_mut() {
            let before = m.components.len();
            m.components.retain(|c| ok.contains(c));
            if m.components.len() != before {
                m.shares = equal_shares(m.components.len());
                m.gradient = None;
                self.note = Some("A filament you had chosen is no longer loaded, so it was taken out of the mix.".to_string());
            }
        }
    }

    pub fn set_objects(&mut self, objects: Result<Vec<ObjectChoice>, String>) {
        match objects {
            Ok(o) => {
                self.objects = Some(o);
                self.objects_problem = None;
            }
            Err(e) => self.objects_problem = Some(e),
        }
    }

    pub fn has_objects(&self) -> bool {
        self.objects.is_some()
    }

    /// The slots that can be mixed: something loaded, with a colour.
    fn mixable(&self) -> Vec<&Loaded> {
        self.loaded.as_deref().unwrap_or(&[]).iter().filter(|l| l.colour.is_some()).collect()
    }

    fn loaded_one(&self, n: i64) -> Option<&Loaded> {
        self.loaded.as_deref().unwrap_or(&[]).iter().find(|l| l.number == n)
    }

    pub fn is_on(&self) -> bool {
        self.mix.is_some()
    }

    /// Apply one change. Answers a sentence when the change was refused or adjusted.
    pub fn change(&mut self, c: &Change) -> Option<String> {
        self.note = None;
        if let Change::On = c {
            if self.mixable().len() < 2 {
                return Some(NOT_ENOUGH.to_string());
            }
            if self.mix.is_none() {
                // Start from the first two loaded filaments of one material, half and half: something to look at at once.
                let pick: Vec<i64> = {
                    let all = self.mixable();
                    let first = all[0];
                    let same: Vec<i64> = all.iter().filter(|l| l.material == first.material).map(|l| l.number).take(2).collect();
                    if same.len() == 2 { same } else { vec![first.number] }
                };
                self.mix = Some(Mix { shares: equal_shares(pick.len()), components: pick, ..Mix::default() });
            }
            return None;
        }
        if let Change::Off = c {
            self.mix = None;
            return None;
        }
        let whole_only = self.whole_model_only();
        let slicer = self.slicer_name();
        let ok: Vec<(i64, Option<String>)> = self.mixable().iter().map(|l| (l.number, l.material.clone())).collect();
        let material = |n: i64| ok.iter().find(|(x, _)| *x == n).and_then(|(_, m)| m.clone());
        let Some(m) = self.mix.as_mut() else { return Some("Switch colour mixing on first.".to_string()) };
        let mut note = None;
        match c {
            Change::On | Change::Off => {}
            Change::Filament { number } => {
                if let Some(pos) = m.components.iter().position(|x| x == number) {
                    m.components.remove(pos);
                } else if !ok.iter().any(|(n, _)| n == number) {
                    note = Some("That filament is not loaded, so it cannot be mixed.".to_string());
                } else if m.components.len() >= MAX_COMPONENTS {
                    note = Some(THREE_AT_MOST.to_string());
                } else if let Some(first) = m.components.first().copied() {
                    if material(first) != material(*number) {
                        note = Some(format!(
                            "{slicer} only mixes filaments of the same material, and these are {} and {}.",
                            material(first).unwrap_or_else(|| "unknown".into()),
                            material(*number).unwrap_or_else(|| "unknown".into())
                        ));
                    } else {
                        m.components.push(*number);
                    }
                } else {
                    m.components.push(*number);
                }
                if note.is_none() {
                    m.shares = equal_shares(m.components.len());
                    if m.components.len() != 2 && m.gradient.is_some() {
                        m.gradient = None;
                        note = Some(format!("{GRADIENT_TWO} The gradient was switched off."));
                    }
                }
            }
            Change::Share { index, value } => {
                if m.gradient.is_some() {
                    note = Some("With a gradient the ratio is set by its bottom and top.".to_string());
                } else {
                    let before = *value;
                    set_share(&mut m.shares, *index, before);
                    if m.shares.get(*index).map_or(false, |v| (v - before.round()).abs() > 0.5) {
                        note = Some("Each filament keeps between 10% and 90%, so both heads keep flowing.".to_string());
                    }
                }
            }
            Change::Gradient { on } => {
                if !*on {
                    m.gradient = None;
                } else if m.components.len() != 2 {
                    note = Some(GRADIENT_TWO.to_string());
                } else {
                    m.gradient = Some((SHARE_MAX, SHARE_MIN));
                    if !m.fine_layers {
                        m.fine_layers = true;
                        note = Some(GRADIENT_FINE.to_string());
                    }
                }
            }
            Change::GradientEnd { end, value } => {
                if let Some(g) = m.gradient.as_mut() {
                    let v = if value.is_finite() { value.round().clamp(SHARE_MIN, SHARE_MAX) } else { 50.0 };
                    if end == "from" {
                        g.0 = v;
                    } else {
                        g.1 = v;
                    }
                }
            }
            Change::FineLayers { on } => {
                if !*on && m.gradient.is_some() {
                    note = Some(GRADIENT_FINE.to_string());
                } else {
                    m.fine_layers = *on;
                }
            }
            Change::WholeModel => m.objects = None,
            Change::ChosenObjects | Change::Object { .. } if whole_only => {
                m.objects = None;
                note = Some(WHOLE_MODEL_ONLY.to_string());
            }
            Change::ChosenObjects => {
                m.objects.get_or_insert_with(Vec::new);
            }
            Change::Object { id, on } => {
                let list = m.objects.get_or_insert_with(Vec::new);
                list.retain(|x| x != id);
                if *on {
                    list.push(id.clone());
                }
            }
            Change::Use { components, ratio } => {
                let valid = components.len() >= 2
                    && components.len() <= MAX_COMPONENTS
                    && components.iter().all(|c| ok.iter().any(|(n, _)| n == c));
                if valid {
                    m.components = components.clone();
                    m.shares = fit_shares(ratio);
                    if m.components.len() != 2 {
                        m.gradient = None;
                    }
                } else {
                    note = Some("That suggestion names a filament that is not loaded now.".to_string());
                }
            }
        }
        self.note = note.clone();
        note
    }

    /// What goes in the slice: the one mix (as the hub's `mix` list) and how many filaments the slice must name. None with
    /// mixing off. A mix that cannot be sent is refused in words, and nothing is sliced.
    pub fn request(&self) -> Result<Option<MixRequest>, String> {
        let Some(m) = &self.mix else { return Ok(None) };
        if m.components.len() < 2 {
            return Err(CHOOSE_TWO.to_string());
        }
        if m.objects.is_some() && self.whole_model_only() {
            return Err(WHOLE_MODEL_ONLY.to_string());
        }
        if m.objects.as_ref().map_or(false, Vec::is_empty) {
            return Err(CHOOSE_OBJECTS.to_string());
        }
        let n = self.loaded.as_ref().map_or(0, Vec::len);
        // Per tray: every loaded tray with a colour (all of `loaded`, built that way by `loaded_of_trays`), in order.
        let trays: Option<Vec<i64>> = if self.by_tray {
            let t: Vec<i64> = self.loaded.as_deref().unwrap_or(&[]).iter().filter_map(|l| l.tray).collect();
            if t.len() != n || n < 2 {
                return Err(NO_TRAYS_TO_MIX.to_string());
            }
            Some(t)
        } else {
            None
        };
        if m.components.iter().any(|c| *c < 1 || *c as usize > n) {
            return Err("The mix names a filament the printer no longer reports. Choose again.".to_string());
        }
        let apply = match &m.objects {
            None => json!("model"),
            Some(ids) => Value::Array(ids.iter().map(|id| json!({ "object": id })).collect()),
        };
        let gradient = match m.gradient {
            Some((from, to)) => json!({ "from": [from, 100.0 - from], "to": [to, 100.0 - to] }),
            None => Value::Null,
        };
        let one = json!({
            "components": m.components,
            "ratio": m.shares,
            "gradient": gradient,
            "fine_layers": m.fine_layers || m.gradient.is_some(),
            "apply_to": apply,
        });
        Ok(Some(MixRequest { mix: Value::Array(vec![one]), filaments: n, trays }))
    }

    /// The suggest body that asks for this mix's predicted colour.
    pub fn preview_body(&self) -> Option<Value> {
        let m = self.mix.as_ref().filter(|m| m.components.len() >= 2)?;
        let ratio = match m.gradient {
            Some((from, to)) => {
                let mid = ((from + to) / 2.0).round();
                vec![mid, 100.0 - mid]
            }
            None => m.shares.clone(),
        };
        let mut b = json!({
            "filaments": self.filaments_wire(),
            "fine_layers": m.fine_layers || m.gradient.is_some(),
            "preview": { "components": m.components, "ratio": ratio },
        });
        self.with_printer(&mut b);
        Some(b)
    }

    /// "Match a colour": the suggest body for `target`. Carries the printer, so on the H3C the hub answers from Bambu's own
    /// measured colour recipes.
    pub fn match_body(&self, target: &str) -> Value {
        let mut b = json!({ "target": target, "filaments": self.filaments_wire(), "max_components": MAX_COMPONENTS });
        self.with_printer(&mut b);
        b
    }

    fn with_printer(&self, b: &mut Value) {
        if !self.printer_id.trim().is_empty() {
            b["printer"] = json!(self.printer_id);
        }
    }

    pub fn filaments_wire(&self) -> Vec<Value> {
        self.mixable().iter().map(|l| json!({ "slot": l.number, "colour": l.colour })).collect()
    }

    pub fn colour_of(&self, n: i64) -> Option<String> {
        self.loaded_one(n).and_then(|l| l.colour.clone())
    }

    /// "Head 2 · Generic PLA" ("AMS 1, slot 3 · PLA Basic" on a printer that slices per tray): where the filament is, and
    /// what the printer says is loaded there.
    fn words_of(&self, n: i64) -> String {
        let what = self.loaded_one(n).and_then(|l| l.name.clone().or(l.material.clone())).unwrap_or_else(|| "nothing reported".to_string());
        format!("{} \u{00B7} {what}", self.place_of(n))
    }

    /// A gradient end's filament inside a sentence: "head 1", or the tray's own name.
    fn end_place(&self, n: i64) -> String {
        if self.by_tray { self.place_of(n) } else { format!("head {n}") }
    }

    /// "Head 2", or the tray's name on a printer that slices per tray.
    pub fn place_of(&self, n: i64) -> String {
        self.loaded_one(n).and_then(|l| l.place.clone()).unwrap_or_else(|| format!("Head {n}"))
    }

    pub fn view(&self) -> MixView {
        let mixable = self.mixable();
        let unavailable = match &self.loaded {
            None => Some(NO_FILAMENT_ROUTE.to_string()),
            Some(_) if mixable.len() < 2 && self.by_tray => Some(NO_TRAYS_TO_MIX.to_string()),
            Some(_) if mixable.len() < 2 => Some(NOT_ENOUGH.to_string()),
            _ => None,
        };
        let slicer = self.slicer_name();
        let m = self.mix.as_ref();
        let chosen = |n: i64| m.map_or(false, |m| m.components.contains(&n));
        let first_material = m.and_then(|m| m.components.first()).and_then(|n| self.loaded_one(*n)).and_then(|l| l.material.clone());
        let filaments = self
            .loaded
            .as_deref()
            .unwrap_or(&[])
            .iter()
            .map(|l| FilamentChoice {
                number: l.number,
                colour: l.colour.clone(),
                label: self.words_of(l.number),
                colour_text: l.colour.clone().unwrap_or_else(|| "no colour reported".to_string()),
                material: l.material.clone(),
                chosen: chosen(l.number),
                disabled: if l.colour.is_none() {
                    Some("Nothing loaded, or no colour reported.".to_string())
                } else if m.is_some() && !chosen(l.number) && first_material.is_some() && l.material != first_material {
                    Some(format!("Not {}: {slicer} only mixes one material.", first_material.clone().unwrap_or_default()))
                } else {
                    None
                },
            })
            .collect();
        let shares = m
            .map(|m| {
                m.components
                    .iter()
                    .zip(m.shares.iter())
                    .enumerate()
                    .map(|(i, (n, v))| ShareRow {
                        index: i,
                        number: *n,
                        colour: self.colour_of(*n),
                        label: self.words_of(*n),
                        place: self.place_of(*n),
                        value: *v,
                        value_text: format!("{v:.0}%"),
                        // The last share is what the others leave: shown, not dragged.
                        adjustable: i + 1 < m.components.len() && m.gradient.is_none(),
                    })
                    .collect()
            })
            .unwrap_or_default();
        let summary = m.filter(|m| m.components.len() >= 2).map(|m| {
            let place = if m.objects.is_some() { "chosen objects" } else { "the whole model" };
            if self.by_tray {
                // Named by tray, and saying that every tray goes with the slice (the Trays section above picks one colour).
                let parts = m.components.iter().zip(m.shares.iter()).map(|(n, s)| format!("{} {s:.0}%", self.place_of(*n))).collect::<Vec<_>>().join(", ");
                let what = match m.gradient {
                    Some((a, b)) => format!("Mixing {} and {} as a gradient ({a:.0}% to {b:.0}% of {}), on {place}.", self.place_of(m.components[0]), self.place_of(m.components[1]), self.place_of(m.components[0])),
                    None => format!("Mixing {parts}, on {place}."),
                };
                return format!("{what} {ALL_TRAYS_GO}");
            }
            let parts = m.components.iter().zip(m.shares.iter()).map(|(n, s)| format!("filament {n} {s:.0}%")).collect::<Vec<_>>().join(", ");
            match m.gradient {
                Some((a, b)) => format!("Mixing filaments {} and {} as a gradient ({a:.0}% to {b:.0}% of filament {}), on {place}.", m.components[0], m.components[1], m.components[0]),
                None => format!("Mixing {parts}, on {place}."),
            }
        });
        let (predicted_local, predicted_gradient, predicted_missing) = match m.filter(|m| m.components.len() >= 2) {
            None => (None, None, None),
            Some(m) => {
                let colours: Option<Vec<String>> = m.components.iter().map(|n| self.colour_of(*n)).collect();
                match colours {
                    None => (None, None, Some("The printer did not report the colour of every filament in this mix, so no colour can be predicted.".to_string())),
                    Some(c) => match m.gradient {
                        Some((from, to)) => (
                            mix_colour(&c, &[(from + to) / 2.0, 100.0 - (from + to) / 2.0]),
                            mix_colour(&c, &[from, 100.0 - from]).zip(mix_colour(&c, &[to, 100.0 - to])),
                            None,
                        ),
                        None => (mix_colour(&c, &m.shares), None, None),
                    },
                }
            }
        };
        MixView {
            predicted_local,
            predicted_gradient: predicted_gradient.map(|(bottom, top)| GradientColours { bottom, top }),
            predicted_missing,
            title: TITLE.to_string(),
            badge: if self.by_tray { BADGE_BAMBU } else { BADGE }.to_string(),
            intro: INTRO.to_string(),
            unavailable,
            on: m.is_some(),
            filaments,
            shares,
            can_gradient: m.map_or(false, |m| m.components.len() == 2),
            gradient: m.and_then(|m| m.gradient).map(|(from, to)| GradientRow {
                from,
                to,
                from_text: format!("Bottom: {from:.0}% {}", self.end_place(m.map_or(1, |m| m.components[0]))),
                to_text: format!("Top: {to:.0}% {}", self.end_place(m.map_or(1, |m| m.components[0]))),
            }),
            fine_layers: m.map_or(false, |m| m.fine_layers || m.gradient.is_some()),
            fine_note: FINE_NOTE.replace("OrcaSlicer", slicer),
            whole_model: m.map_or(true, |m| m.objects.is_none()),
            whole_model_only: self.whole_model_only(),
            objects: self
                .objects
                .as_deref()
                .unwrap_or(&[])
                .iter()
                .map(|o| ObjectRow { id: o.id.clone(), name: o.name.clone(), chosen: m.and_then(|m| m.objects.as_ref()).map_or(false, |l| l.contains(&o.id)) })
                .collect(),
            objects_problem: self.objects_problem.clone(),
            problem: if m.is_some() { self.request().err() } else { None },
            note: self.note.clone(),
            summary,
        }
    }
}

// ------------------------------------------------------------------------------------- the views

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FilamentChoice {
    pub number: i64,
    pub colour: Option<String>,
    /// "#1E88E5", or "no colour reported".
    pub colour_text: String,
    pub label: String,
    pub material: Option<String>,
    pub chosen: bool,
    /// Why it cannot be added to the mix now.
    pub disabled: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GradientColours {
    pub bottom: String,
    pub top: String,
}

fn to_linear(c: f64) -> f64 {
    if c <= 0.04045 {
        c / 12.92
    } else {
        ((c + 0.055) / 1.055).powf(2.4)
    }
}

fn to_srgb(c: f64) -> f64 {
    if c <= 0.003_130_8 {
        c * 12.92
    } else {
        1.055 * c.powf(1.0 / 2.4) - 0.055
    }
}

/// Colours mixed in proportion to `shares`, averaged in LINEAR light, as the hub's `mixing.py` predicts them (black and
/// white 50:50 is `#BCBCBC`, not `#808080`). None when a colour is not `#RRGGBB` or the shares do not fit.
pub fn mix_colour(colours: &[String], shares: &[f64]) -> Option<String> {
    if colours.len() != shares.len() || colours.is_empty() {
        return None;
    }
    let total: f64 = shares.iter().sum();
    if total <= 0.0 {
        return None;
    }
    let mut acc = [0.0f64; 3];
    for (c, w) in colours.iter().zip(shares) {
        let h = hex(Some(c))?;
        for (i, slot) in acc.iter_mut().enumerate() {
            let v = u8::from_str_radix(&h[1 + 2 * i..3 + 2 * i], 16).ok()? as f64 / 255.0;
            *slot += to_linear(v) * w / total;
        }
    }
    let b = |x: f64| (to_srgb(x).clamp(0.0, 1.0) * 255.0).round() as u8;
    Some(format!("#{:02X}{:02X}{:02X}", b(acc[0]), b(acc[1]), b(acc[2])))
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ShareRow {
    pub index: usize,
    pub number: i64,
    pub colour: Option<String>,
    pub label: String,
    /// "Head 2", or the tray's name ("AMS 1, slot 3") on a printer that slices per tray.
    pub place: String,
    pub value: f64,
    pub value_text: String,
    pub adjustable: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GradientRow {
    pub from: f64,
    pub to: f64,
    pub from_text: String,
    pub to_text: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObjectRow {
    pub id: Value,
    pub name: String,
    pub chosen: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MixView {
    /// The predicted colour of the mix as it stands now, worked out here as the hub works it out (the colours averaged in
    /// proportion to the ratio, in linear light), so the swatch follows the slider at once. The hub's own answer
    /// (`slice_mix_check`) brings the notes and the cost.
    pub predicted_local: Option<String>,
    /// A gradient's colour at the bottom and at the top.
    pub predicted_gradient: Option<GradientColours>,
    /// Why there is no predicted colour: a filament in the mix has no reported colour. Never a made-up grey.
    pub predicted_missing: Option<String>,
    pub title: String,
    pub badge: String,
    pub intro: String,
    /// Why mixing cannot be offered on this printer now. The card says so instead of offering a switch that cannot work.
    pub unavailable: Option<String>,
    pub on: bool,
    pub filaments: Vec<FilamentChoice>,
    pub shares: Vec<ShareRow>,
    pub can_gradient: bool,
    pub gradient: Option<GradientRow>,
    pub fine_layers: bool,
    pub fine_note: String,
    pub whole_model: bool,
    /// The file is a loose model on a printer that slices per tray: a mix colours all of it, so "Chosen objects" is not offered
    /// and `WHOLE_MODEL_ONLY` says why.
    pub whole_model_only: bool,
    pub objects: Vec<ObjectRow>,
    pub objects_problem: Option<String>,
    /// Why this mix cannot go with a slice yet. Slice is off while it is set.
    pub problem: Option<String>,
    /// What the last change did that the customer did not ask for, in words.
    pub note: Option<String>,
    /// One line for the slice screen: what will be mixed.
    pub summary: Option<String>,
}

/// The live prediction and the cost, before slicing.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MixCheck {
    pub predicted: Option<String>,
    pub predicted_note: Option<String>,
    pub assumption: Option<String>,
    /// "About 18 extra tool changes, roughly 8 more minutes."
    pub estimate: Option<String>,
    pub estimate_notes: Vec<String>,
    pub problem: Option<String>,
}

fn strings(v: Option<&Value>) -> Vec<String> {
    v.and_then(Value::as_array).map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).filter(|s| !s.trim().is_empty()).collect()).unwrap_or_default()
}

/// `POST /v1/slicer/mix/suggest`'s `preview` and `POST /v1/slicer/mix/estimate`, as the card shows them.
pub fn check_view(suggest: Option<&Value>, estimate: Option<&Value>, fine_layers: bool, problem: Option<String>) -> MixCheck {
    let p = suggest.and_then(|s| s.get("preview"));
    let predicted = p.and_then(|p| p.get("predicted")).and_then(Value::as_str).and_then(|s| hex(Some(s)));
    let predicted_note = p
        .and_then(|p| p.get("note_printed").or(p.get("note")))
        .and_then(Value::as_str)
        .map(str::to_string)
        .filter(|s| !s.trim().is_empty());
    let assumption = suggest.and_then(|s| s.get("assumption")).and_then(Value::as_str).map(str::to_string);
    let per = estimate.and_then(|e| e.get("per_mix")).and_then(Value::as_array).and_then(|a| a.first());
    let pick = per.and_then(|m| {
        let chosen = m.get("chosen").and_then(Value::as_str);
        let key = match chosen {
            Some(k) if m.get(k).map_or(false, Value::is_object) => k.to_string(),
            _ => if fine_layers { "fine_layers" } else { "whole_layers" }.to_string(),
        };
        m.get(&key).filter(|x| x.is_object()).cloned()
    });
    let estimate_text = pick.as_ref().and_then(|x| x.get("sentence")).and_then(Value::as_str).map(str::to_string);
    let mut estimate_notes = strings(estimate.and_then(|e| e.get("notes")));
    if let Some(n) = estimate.and_then(|e| e.get("slicing_note")).and_then(Value::as_str).filter(|s| !s.trim().is_empty()) {
        estimate_notes.push(n.to_string());
    }
    MixCheck { predicted, predicted_note, assumption, estimate: estimate_text, estimate_notes, problem }
}

/// One way to get near a colour, from "Match a colour".
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Suggestion {
    pub components: Vec<i64>,
    pub ratio: Vec<f64>,
    pub predicted: Option<String>,
    /// The colours of the filaments it mixes, in order.
    pub swatches: Vec<Option<String>>,
    /// "60% filament 1, 40% filament 2".
    pub recipe: String,
    /// The hub's closeness phrase ("very close").
    pub closeness: Option<String>,
    pub sentence: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MatchView {
    pub target: String,
    pub suggestions: Vec<Suggestion>,
    pub assumption: Option<String>,
    pub empty: Option<String>,
    /// Where the suggestions come from, in the hub's words, when it says (`basis`): on the H3C, Bambu's own measured colour
    /// recipes, or why they could not be used.
    pub basis: Option<String>,
    /// The hub's note on the recipes (`note`: Bambu measured them with fine layers), when it sends one.
    pub note: Option<String>,
    /// True when the suggestions are Bambu's measured recipes (`source: "bambu_recipes"`).
    pub measured: bool,
}

/// A colour typed or picked: `#RRGGBB`, upper case, or the reason it is not one.
pub fn target_colour(text: &str) -> Result<String, String> {
    hex(Some(text)).ok_or_else(|| "Give the colour as six hex digits, like #3A7BD5.".to_string())
}

pub fn match_view(target: &str, v: &Value, held: &Held) -> MatchView {
    let suggestions: Vec<Suggestion> = v
        .get("suggestions")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|s| {
                    let components: Vec<i64> = s.get("components")?.as_array()?.iter().filter_map(Value::as_i64).collect();
                    let ratio: Vec<f64> = s.get("ratio").and_then(Value::as_array).map(|r| r.iter().filter_map(Value::as_f64).collect()).unwrap_or_default();
                    let shares = fit_shares(&ratio);
                    Some(Suggestion {
                        recipe: components.iter().zip(shares.iter()).map(|(c, r)| format!("{} {r:.0}%", held.place_of(*c))).collect::<Vec<_>>().join(" + "),
                        swatches: components.iter().map(|c| held.colour_of(*c)).collect(),
                        predicted: hex(s.get("predicted").and_then(Value::as_str)),
                        closeness: s.get("closeness").and_then(|c| c.get("phrase")).and_then(Value::as_str).map(str::to_string)
                            // The hub's sentence already carries the phrase: shown once, not twice.
                            .filter(|p| !s.get("sentence").and_then(Value::as_str).unwrap_or("").contains(p.as_str())),
                        sentence: s.get("sentence").and_then(Value::as_str).map(str::to_string),
                        components,
                        ratio: shares,
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    MatchView {
        target: target.to_string(),
        empty: suggestions.is_empty().then(|| "The loaded filaments cannot be mixed towards that colour.".to_string()),
        suggestions,
        assumption: v.get("assumption").and_then(Value::as_str).map(str::to_string),
        basis: v.get("source").is_some().then(|| v.get("basis").and_then(Value::as_str)).flatten().map(str::trim).filter(|s| !s.is_empty()).map(str::to_string),
        note: v.get("note").and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string),
        measured: v.get("source").and_then(Value::as_str) == Some("bambu_recipes"),
    }
}

/// The estimate body for this mix, counted against the file being sliced.
pub fn estimate_body(mix: &Value, n: usize, model_path: &str, machine: &str, printer_id: &str) -> Value {
    json!({ "mix": mix, "model_path": model_path, "filaments": n, "machine": machine, "printer": printer_id })
}

/// Put the mix in a slice body: `mix`, `mix_compare: true`, and one filament per loaded slot. On a printer that slices per tray
/// the slots are its trays: `trays` (replacing the one the Trays section chose) and the `filament` left as it was, since the hub
/// chooses each tray's profile from its reel. No mix, no change at all.
pub fn attach(mut body: Value, mix: Option<MixRequest>) -> Value {
    if let Some(MixRequest { mix: m, filaments: n, trays }) = mix {
        if let Some(t) = trays {
            body["trays"] = json!(t);
            body["mix"] = m;
            body["mix_compare"] = Value::Bool(true);
            return body;
        }
        let one = match &body["filament"] {
            Value::String(s) => Some(s.clone()),
            Value::Array(a) => a.first().and_then(Value::as_str).map(str::to_string),
            _ => None,
        };
        if let Some(f) = one {
            body["filament"] = Value::Array(vec![Value::String(f); n.max(1)]);
        }
        body["mix"] = m;
        body["mix_compare"] = Value::Bool(true);
    }
    body
}

/// The mix for the slice about to start, from what is held. The file and printer are checked first: a mix for another file is
/// not sent (it is cleared).
pub fn for_request(state: &crate::AppState, model_path: &str, printer_id: &str) -> Result<Option<MixRequest>, String> {
    let mut h = state.slice_mix.lock().unwrap();
    h.sync(model_path, printer_id);
    h.request()
}

// ------------------------------------------------------------------------------------- after the slice

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MixSwatch {
    pub colour: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MixReport {
    pub title: String,
    pub swatches: Vec<MixSwatch>,
    /// What the finished file says mixing did (the hub's sentences), then its notes.
    pub lines: Vec<String>,
}

fn whole(v: &Value) -> Option<i64> {
    v.as_f64().map(|x| x.round() as i64)
}

/// A finished job's `mix`, as the result screen shows it. None for a slice without one.
pub fn report(job_mix: Option<&Value>) -> Option<MixReport> {
    let m = job_mix.filter(|m| m.is_object())?;
    let mut swatches = Vec::new();
    for s in m.get("slots").and_then(Value::as_array).into_iter().flatten() {
        let comps: Vec<String> = s.get("components").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_i64).map(|c| c.to_string()).collect()).unwrap_or_default();
        let ratio: Vec<String> = s
            .get("printed_ratio")
            .or(s.get("ratio"))
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(Value::as_f64).map(|r| format!("{r:.0}")).collect())
            .unwrap_or_default();
        let label = format!("Filaments {} at {}", comps.join(" + "), ratio.join(":"));
        if let Some(g) = s.get("predicted_gradient").filter(|g| g.is_object()) {
            for (end, word) in [("bottom", "bottom"), ("top", "top")] {
                if let Some(c) = hex(g.get(end).and_then(Value::as_str)) {
                    swatches.push(MixSwatch { colour: c, label: format!("{label}, {word}") });
                }
            }
        } else if let Some(c) = hex(s.get("predicted_colour").and_then(Value::as_str)) {
            swatches.push(MixSwatch { colour: c, label });
        }
    }
    let mut lines = Vec::new();
    if let Some(a) = m.get("actual").filter(|a| a.is_object()) {
        lines.extend(strings(a.get("sentences")));
        let extra_tc = a.get("extra_tool_changes").and_then(whole);
        let extra_t = a.get("extra_time_s").and_then(Value::as_f64);
        if extra_tc.is_some() || extra_t.is_some() {
            let tc = extra_tc.map(|n| format!("{n} more tool change{}", if n == 1 { "" } else { "s" }));
            let t = extra_t.map(|s| format!("{} more time", crate::jobs::duration(s)));
            lines.push(format!("Against the same slice without mixing: {}.", [tc, t].into_iter().flatten().collect::<Vec<_>>().join(" and ")));
        }
        if let Some(e) = a.get("estimate_error").filter(|e| e.is_object()) {
            if let Some(d) = e.get("tool_changes").and_then(whole) {
                lines.push(format!("The estimate before slicing was {} tool change{} {}.", d.abs(), if d.abs() == 1 { "" } else { "s" }, if d > 0 { "too high" } else if d < 0 { "too low" } else { "out" }));
            }
        }
        if let Some(e) = a.get("unmixed_error").and_then(Value::as_str).filter(|s| !s.trim().is_empty()) {
            lines.push(e.to_string());
        }
    }
    lines.extend(strings(m.get("notes")));
    (!swatches.is_empty() || !lines.is_empty()).then(|| MixReport { title: TITLE.to_string(), swatches, lines })
}

#[cfg(test)]
mod tests;
