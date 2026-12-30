//! ADDING, CHANGING AND REMOVING A PRINTER on the desktop: a port of the phone's Add Printer flow
//! (`PairingViewModel.swift`, `AddPrinterFlowView.swift`), its per-printer settings (`PrinterSettingsView.patch`) and its
//! Remove printer screen (`RemovePrinterView.swift`, `RemovalPlan.swift`).
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/discover` | what answered on the network (the hub searches; this app never scans anything itself) |
//! | `GET /v1/catalogue` | brands, models, and each model's fields and pairing steps |
//! | `GET /v1/printers` | the names already taken, so a new printer defaults to one nobody has |
//! | `POST /v1/printers` | add: `{family, host, credentials, name, colour}` (the phone's `AddPrinterRequest`) |
//! | `GET /v1/printers/{id}` | the printer's current name, colour and address, for its settings |
//! | `PATCH /v1/printers/{id}` | rename, recolour, change address / camera port / Bambu serial and access code |
//! | `GET /v1/printers/{id}/recordings` | how many recordings Remove would delete or keep |
//! | `DELETE /v1/printers/{id}?keep_history=true | false` | remove, keeping the history or not, as chosen |
//!
//! THE FLOW IS THE PHONE'S STATE MACHINE, and it lives HERE, not in the webview:
//!
//! ```text
//!   scanning -> found ----select----> [bambuChoice] -> steps -> pairing -> capability -> naming -> done
//!                 |                                      ^         |
//!                 +-- enterIP -> brandGrid -> modelGrid -+         +--422--> failed --retry--> steps
//!                 +-- notListed -> brandGrid
//! ```
//!
//! Every move is a method on `Flow`, every sentence is in `WORDS`, and `Flow::view` is all the screen gets.
//!
//! THE BODIES ARE THE PHONE'S. `add_body` and `settings_patch` produce exactly the JSON the phone's `HubCoding` encoder
//! writes for the same inputs (snake_case keys, an absent optional is an absent key). The tests state those bodies.
//!
//! THREAT MODEL: accidents -- a printer removed without the customer being shown what goes with it, history deleted
//! that they meant to keep, a body that differs from the phone's so the hub pairs it differently. Not a hostile hub.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

/// What was typed into the steps screen's fields, by field name.
pub type Credentials = BTreeMap<String, String>;

/// `PrinterFamily`'s cases. A family the phone does not know is sent as `unknown`, because that is what the phone's
/// lenient enum decodes it to and then encodes again.
pub const FAMILIES: &[&str] =
    &["moonraker", "bambu", "creality", "elegoo", "prusalink", "flashforge", "anycubic", "octoprint", "snapmaker2", "unknown"];

/// `PrinterShape`'s cases; an unknown one is `corexy_enclosed` (the phone's fallback).
pub const SHAPES: &[&str] = &["bedslinger", "corexy_enclosed", "corexy_open", "idex", "toolchanger", "multihead", "resin"];

/// `PairingViewModel.colourChoices`. The FIRST is the default -- the brand blue, not the old pink (see the phone's note
/// on why pink stopped being first).
pub const COLOUR_CHOICES: &[&str] = &["#3D9BFF", "#3DC8D2", "#4285F4", "#33B366", "#F2C433", "#F28C2E", "#E04848", "#66236E", "#FF6BA0"];

fn family(s: &str) -> String {
    let l = s.to_ascii_lowercase();
    if FAMILIES.contains(&l.as_str()) { l } else { "unknown".into() }
}

fn shape(s: Option<&str>) -> String {
    match s {
        Some(v) if SHAPES.contains(&v) => v.to_string(),
        _ => "corexy_enclosed".into(),
    }
}

fn s(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(|x| x.as_str()).map(str::to_string)
}

// ------------------------------------------------------------------------------------------------ what the hub sends

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Step {
    pub text: String,
    pub image_key: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CatalogueModel {
    pub id: String,
    pub label: String,
    pub family: String,
    pub shape: String,
    pub fields: Vec<String>,
    pub steps: Vec<Step>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Brand {
    pub id: String,
    pub label: String,
    pub models: Vec<CatalogueModel>,
    /// "3 models".
    pub count_text: String,
}

/// `GET /v1/catalogue`: `{"brands": [...]}` or a bare array of brands (the phone accepts both). A model may carry
/// `fields_needed` instead of `fields`. A model with no name or no family is skipped rather than hiding the rest.
pub fn catalogue(raw: &Value) -> Vec<Brand> {
    let list = raw.as_array().or_else(|| raw.get("brands").and_then(|b| b.as_array()));
    let Some(list) = list else { return vec![] };
    list.iter()
        .map(|b| {
            let label = s(b, "name").or_else(|| s(b, "brand")).unwrap_or_default();
            let id = s(b, "id").unwrap_or_else(|| label.to_lowercase());
            let models: Vec<CatalogueModel> = b
                .get("models")
                .and_then(|m| m.as_array())
                .map(|ms| {
                    ms.iter()
                        .filter_map(|m| {
                            let label = s(m, "name")?;
                            let fam = s(m, "family")?;
                            let fields = m
                                .get("fields")
                                .or_else(|| m.get("fields_needed"))
                                .and_then(|f| f.as_array())
                                .map(|f| f.iter().filter_map(|x| x.as_str().map(str::to_string)).collect())
                                .unwrap_or_default();
                            let steps = m
                                .get("pairing_steps")
                                .and_then(|p| p.as_array())
                                .map(|p| {
                                    p.iter()
                                        .filter_map(|st| Some(Step { text: s(st, "text")?, image_key: s(st, "image_key") }))
                                        .collect()
                                })
                                .unwrap_or_default();
                            Some(CatalogueModel {
                                id: s(m, "id").unwrap_or_else(|| label.to_lowercase()),
                                label,
                                family: family(&fam),
                                shape: shape(m.get("shape").and_then(|x| x.as_str())),
                                fields,
                                steps,
                            })
                        })
                        .collect()
                })
                .unwrap_or_default();
            let n = models.len();
            Brand { id, label, models, count_text: format!("{n} model{}", if n == 1 { "" } else { "s" }) }
        })
        .collect()
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Discovered {
    pub family: String,
    pub brand: String,
    pub model: String,
    pub shape: String,
    pub host: String,
    pub serial: Option<String>,
    pub name_hint: Option<String>,
    pub already_paired: bool,
    /// "Bambu Lab P1S".
    pub title: String,
    /// The name hint, else the address.
    pub subtitle: String,
}

/// `GET /v1/discover`. A row with no family or no address is skipped (the phone's decoder requires both).
pub fn discovered(raw: &Value) -> Vec<Discovered> {
    raw.as_array()
        .map(|rows| {
            rows.iter()
                .filter_map(|d| {
                    let fam = s(d, "family")?;
                    let host = s(d, "host")?;
                    let brand = s(d, "brand").unwrap_or_default();
                    let model = s(d, "model").unwrap_or_default();
                    let name_hint = s(d, "name_hint");
                    Some(Discovered {
                        family: family(&fam),
                        title: format!("{brand} {model}").trim().to_string(),
                        subtitle: name_hint.clone().unwrap_or_else(|| host.clone()),
                        brand,
                        model,
                        shape: shape(d.get("shape").and_then(|x| x.as_str())),
                        host,
                        serial: s(d, "serial"),
                        name_hint,
                        already_paired: d.get("already_paired").and_then(|x| x.as_bool()).unwrap_or(false),
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

/// `PrinterRoster.defaultName`: "Base", "Base 2", "Base 3"... the first nobody has. Case-insensitive.
pub fn default_name(base: &str, existing: &[String]) -> String {
    let b = base.trim();
    if b.is_empty() {
        return String::new();
    }
    let taken: std::collections::HashSet<String> = existing.iter().map(|e| e.trim().to_lowercase()).collect();
    if !taken.contains(&b.to_lowercase()) {
        return b.to_string();
    }
    let mut n = 2;
    while taken.contains(&format!("{b} {n}").to_lowercase()) {
        n += 1;
    }
    format!("{b} {n}")
}

/// `PairingViewModel.defaultFields`: what is asked when the catalogue has no entry for a discovered printer.
pub fn default_fields(family: &str) -> Vec<String> {
    match family {
        "bambu" => vec!["access_code".into(), "serial".into()],
        "octoprint" | "prusalink" => vec!["api_key".into()],
        _ => vec![],
    }
}

/// `PairingViewModel.fieldTitle`. These are the PRINTER's own credentials (a Bambu access code, an OctoPrint key) and
/// go to the hub, which keeps them in its Keychain.
pub fn field_title(field: &str) -> String {
    match field {
        "access_code" => "Access code".into(),
        "serial" => "Serial number".into(),
        "api_key" => "API key".into(),
        "host" => "Printer address".into(),
        other => {
            let spaced = other.replace('_', " ");
            spaced
                .split(' ')
                .map(|w| {
                    let mut c = w.chars();
                    match c.next() {
                        Some(f) => f.to_uppercase().collect::<String>() + &c.as_str().to_lowercase(),
                        None => String::new(),
                    }
                })
                .collect::<Vec<_>>()
                .join(" ")
        }
    }
}

// ------------------------------------------------------------------------------------------------ the flow

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Screen {
    Scanning,
    Found,
    EnterIp,
    BrandGrid,
    #[serde(rename_all = "camelCase")]
    ModelGrid { brand_id: String },
    BambuChoice,
    Steps,
    Pairing,
    Capability,
    Naming,
    Done,
    Failed { reason: String, fix: String },
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub enum BambuMode {
    WatchOnly,
    FullControl,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Target {
    pub family: String,
    pub brand: String,
    pub model: String,
    pub shape: String,
    pub host: Option<String>,
    pub serial: Option<String>,
    pub name_hint: Option<String>,
    pub fields: Vec<String>,
    pub steps: Vec<Step>,
}

/// What the screen asks Rust to do. One command takes all of these, so the webview cannot reach a move the flow does
/// not have.
#[derive(Debug, Clone, Deserialize, PartialEq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Action {
    Select { index: usize },
    EnterIp,
    NotListed,
    ManualHost { host: String },
    Brand { id: String },
    #[serde(rename_all = "camelCase")]
    Model { brand_id: String, model_id: String },
    Bambu { mode: BambuMode },
    Back,
    Retry,
    Continue,
}

#[derive(Debug, Clone, Default)]
pub struct Flow {
    pub screen: Option<Screen>,
    pub history: Vec<Screen>,
    pub discovered: Vec<Discovered>,
    pub brands: Vec<Brand>,
    pub target: Option<Target>,
    pub bambu_mode: Option<BambuMode>,
    pub manual_host: String,
    pub credentials: BTreeMap<String, String>,
    pub validation: Option<String>,
    /// The hub's answer to the add, as it sent it.
    pub paired: Option<Value>,
    pub name: String,
    pub colour: String,
    pub load_error: Option<String>,
    pub existing_names: Vec<String>,
}

impl Flow {
    /// `start()` before the hub has answered.
    pub fn scanning() -> Flow {
        Flow { screen: Some(Screen::Scanning), colour: COLOUR_CHOICES[0].into(), ..Flow::default() }
    }

    fn screen(&self) -> Screen {
        self.screen.clone().unwrap_or(Screen::Scanning)
    }

    /// `start()` once discovery and the catalogue have answered. `None` for either means it failed; a failed
    /// discovery is said in words and still leaves both manual routes open.
    pub fn found(discovered: Option<Vec<Discovered>>, brands: Option<Vec<Brand>>, existing_names: Vec<String>) -> Flow {
        let mut f = Flow::scanning();
        f.load_error = discovered.is_none().then(|| WORDS.search_failed.to_string());
        f.discovered = discovered.unwrap_or_default();
        f.brands = brands.unwrap_or_default();
        f.existing_names = existing_names;
        f.screen = Some(Screen::Found);
        f
    }

    pub fn can_go_back(&self) -> bool {
        match self.screen() {
            Screen::Pairing | Screen::Capability | Screen::Naming | Screen::Done | Screen::Failed { .. } => false,
            _ => !self.history.is_empty(),
        }
    }

    fn go(&mut self, next: Screen) {
        self.history.push(self.screen());
        self.screen = Some(next);
    }

    fn catalogue_model(&self, brand: &str, model: &str, fam: &str) -> Option<&CatalogueModel> {
        let by_brand = self
            .brands
            .iter()
            .filter(|b| b.label.eq_ignore_ascii_case(brand))
            .flat_map(|b| b.models.iter())
            .find(|m| m.label.eq_ignore_ascii_case(model));
        by_brand.or_else(|| {
            self.brands.iter().flat_map(|b| b.models.iter()).find(|m| m.family == fam && m.label.eq_ignore_ascii_case(model))
        })
    }

    fn go_to_steps_or_bambu(&mut self) {
        if self.target.as_ref().is_some_and(|t| t.family == "bambu") {
            self.go(Screen::BambuChoice)
        } else {
            self.go(Screen::Steps)
        }
    }

    /// Applies one move. A move that does not belong on the current screen changes nothing.
    pub fn act(&mut self, a: Action) {
        match a {
            Action::Select { index } => {
                let Some(d) = self.discovered.get(index).cloned() else { return };
                if d.already_paired {
                    return;
                }
                let hit = self.catalogue_model(&d.brand, &d.model, &d.family).cloned();
                self.target = Some(Target {
                    family: d.family.clone(),
                    brand: d.brand.clone(),
                    model: d.model.clone(),
                    shape: d.shape.clone(),
                    host: Some(d.host.clone()),
                    serial: d.serial.clone(),
                    name_hint: d.name_hint.clone(),
                    fields: hit.as_ref().map(|m| m.fields.clone()).unwrap_or_else(|| default_fields(&d.family)),
                    steps: hit.map(|m| m.steps).unwrap_or_default(),
                });
                self.credentials.clear();
                if let Some(sn) = &d.serial {
                    self.credentials.insert("serial".into(), sn.clone());
                }
                let base = d.name_hint.clone().unwrap_or_else(|| format!("{} {}", d.brand, d.model));
                self.name = default_name(&base, &self.existing_names);
                self.go_to_steps_or_bambu();
            }
            Action::EnterIp => {
                self.manual_host.clear();
                self.go(Screen::EnterIp);
            }
            Action::NotListed => {
                self.manual_host.clear();
                self.go(Screen::BrandGrid);
            }
            Action::ManualHost { host } => {
                let h = host.trim().to_string();
                if h.is_empty() || h.contains(' ') {
                    self.validation = Some(WORDS.type_address.into());
                    return;
                }
                self.validation = None;
                self.manual_host = h;
                self.go(Screen::BrandGrid);
            }
            Action::Brand { id } => {
                if self.brands.iter().any(|b| b.id == id) {
                    self.go(Screen::ModelGrid { brand_id: id });
                }
            }
            Action::Model { brand_id, model_id } => {
                let Some(brand) = self.brands.iter().find(|b| b.id == brand_id).cloned() else { return };
                let Some(m) = brand.models.iter().find(|m| m.id == model_id).cloned() else { return };
                self.target = Some(Target {
                    family: m.family.clone(),
                    brand: brand.label.clone(),
                    model: m.label.clone(),
                    shape: m.shape.clone(),
                    host: (!self.manual_host.is_empty()).then(|| self.manual_host.clone()),
                    serial: None,
                    name_hint: None,
                    fields: m.fields.clone(),
                    steps: m.steps.clone(),
                });
                self.credentials.clear();
                self.name = default_name(&format!("{} {}", brand.label, m.label), &self.existing_names);
                self.go_to_steps_or_bambu();
            }
            Action::Bambu { mode } => {
                if self.screen() == Screen::BambuChoice {
                    self.bambu_mode = Some(mode);
                    self.go(Screen::Steps);
                }
            }
            Action::Back => {
                if !self.can_go_back() {
                    return;
                }
                if let Some(prev) = self.history.pop() {
                    self.screen = Some(prev);
                    self.validation = None;
                }
            }
            Action::Retry => {
                if matches!(self.screen(), Screen::Failed { .. }) {
                    self.screen = Some(self.history.pop().unwrap_or(Screen::Steps));
                }
            }
            Action::Continue => {
                if self.paired.is_some() {
                    self.screen = Some(Screen::Naming);
                    self.history.clear();
                }
            }
        }
    }

    /// `fieldsToAsk`: the target's fields, without `host` when the address is already known.
    pub fn fields_to_ask(&self) -> Vec<String> {
        let Some(t) = &self.target else { return vec![] };
        let host_known = t.host.as_deref().is_some_and(|h| !h.is_empty());
        t.fields.iter().filter(|f| f.as_str() != "host" || !host_known).cloned().collect()
    }

    /// The first half of `submitCredentials`: check what was typed, and if it will do, move to "pairing" and hand back
    /// the body to send. `None` means nothing is to be sent (the reason is in `validation`).
    pub fn prepare_add(&mut self, typed: BTreeMap<String, String>) -> Option<Value> {
        if self.screen() != Screen::Steps {
            return None;
        }
        let t = self.target.clone()?;
        self.credentials = typed;
        for f in self.fields_to_ask() {
            if self.credentials.get(&f).map(|v| v.trim().is_empty()).unwrap_or(true) {
                self.validation = Some(format!("Fill in {} first.", field_title(&f).to_lowercase()));
                return None;
            }
        }
        self.validation = None;
        let host = t
            .host
            .clone()
            .or_else(|| self.credentials.get("host").map(|h| h.trim().to_string()))
            .unwrap_or_default();
        if host.is_empty() {
            self.validation = Some(WORDS.type_address_first.into());
            return None;
        }
        let mut creds: BTreeMap<String, String> =
            self.credentials.iter().map(|(k, v)| (k.clone(), v.trim().to_string())).collect();
        creds.remove("host");
        if !creds.contains_key("serial") {
            if let Some(sn) = &t.serial {
                creds.insert("serial".into(), sn.clone());
            }
        }
        let name = if self.name.is_empty() { format!("{} {}", t.brand, t.model) } else { self.name.clone() };
        self.go(Screen::Pairing);
        Some(add_body(&t.family, &host, &creds, &name, &self.colour))
    }

    /// The second half: the hub's answer to the add. A 422 is the hub's own reason and fix; anything else gets the
    /// phone's "Check the hub is reachable" fix.
    pub fn added(&mut self, r: Result<Value, crate::hub::HubError>) {
        match r {
            Ok(p) => {
                if let Some(n) = s(&p, "name") {
                    self.name = n;
                }
                if let Some(c) = s(&p, "colour") {
                    self.colour = c;
                }
                self.paired = Some(p);
                self.screen = Some(Screen::Capability);
            }
            Err(crate::hub::HubError::Refused { status: 422, reason, fix, .. }) => {
                let reason = if reason.starts_with(crate::hub::UNSAID_PREFIX) { WORDS.could_not_pair.to_string() } else { reason };
                self.screen = Some(Screen::Failed { reason, fix: fix.unwrap_or_default() });
            }
            Err(e) => {
                self.screen = Some(Screen::Failed { reason: e.to_string(), fix: WORDS.check_hub.into() });
            }
        }
    }

    /// The first half of `finishNaming`. `Ok(None)`: nothing changed, so the flow is done with no request.
    /// `Ok(Some((id, body)))`: send this PATCH. `Err(())`: refused here, the reason is in `validation`.
    pub fn prepare_finish(&mut self, name: &str, colour: &str) -> Result<Option<(String, Value)>, ()> {
        if self.screen() != Screen::Naming {
            return Err(());
        }
        let Some(p) = self.paired.clone() else { return Err(()) };
        self.name = name.to_string();
        if COLOUR_CHOICES.iter().any(|c| c.eq_ignore_ascii_case(colour)) {
            self.colour = colour.to_string();
        }
        let trimmed = name.trim().to_string();
        if trimmed.is_empty() {
            self.validation = Some(WORDS.give_it_a_name.into());
            return Err(());
        }
        self.validation = None;
        let id = s(&p, "id").unwrap_or_default();
        if trimmed != s(&p, "name").unwrap_or_default() || Some(self.colour.clone()) != s(&p, "colour") {
            return Ok(Some((id, json!({"name": trimmed, "colour": self.colour}))));
        }
        self.screen = Some(Screen::Done);
        Ok(None)
    }

    pub fn finished(&mut self, r: Result<Value, crate::hub::HubError>) {
        match r {
            Ok(p) => {
                self.paired = Some(p);
                self.screen = Some(Screen::Done);
            }
            Err(e) => self.validation = Some(e.to_string()),
        }
    }

    pub fn view(&self) -> FlowView {
        let screen = self.screen();
        let paired = self.paired.as_ref().map(|p| {
            let caps: Vec<String> = p
                .get("capabilities")
                .and_then(|c| c.as_array())
                .map(|c| c.iter().filter_map(|x| x.as_str().map(str::to_string)).collect())
                .unwrap_or_default();
            let can = |c: &str| caps.iter().any(|x| x == c);
            let tier = s(p, "tier").filter(|t| ["watch", "control", "full"].contains(&t.as_str())).unwrap_or_else(|| "watch".into());
            let row = |label: &'static str, ok: bool| CapabilityRow { label, ok, text: if ok { "Works" } else { "Not available" } };
            PairedView {
                id: s(p, "id").unwrap_or_default(),
                title: format!("{} {}", s(p, "brand").unwrap_or_default(), s(p, "model").unwrap_or_default()).trim().to_string(),
                printer_name: s(p, "name").unwrap_or_default(),
                tier_title: tier_title(&tier),
                tier_summary: tier_summary(&tier),
                capabilities: vec![
                    row("Status", can("status")),
                    row("Camera", can("camera")),
                    row("Files", can("files")),
                    row("Control", can("pause") || can("resume") || can("stop")),
                ],
                bambu_watch_warning: (tier == "watch"
                    && self.target.as_ref().is_some_and(|t| t.family == "bambu")
                    && self.bambu_mode == Some(BambuMode::FullControl))
                .then_some(WORDS.bambu_paired_watch),
            }
        });
        let done_text = format!(
            "{} is on your Printers screen",
            self.paired.as_ref().and_then(|p| s(p, "name")).unwrap_or_else(|| "Printer".into())
        );
        FlowView {
            heading: match &screen {
                Screen::Found if self.discovered.is_empty() => WORDS.none_found.into(),
                Screen::Found => WORDS.found.into(),
                Screen::EnterIp => WORDS.address_title.into(),
                Screen::BrandGrid => WORDS.which_brand.into(),
                Screen::ModelGrid { brand_id } => {
                    self.brands.iter().find(|b| &b.id == brand_id).map(|b| b.label.clone()).unwrap_or_else(|| "Models".into())
                }
                Screen::BambuChoice => WORDS.bambu_title.into(),
                Screen::Steps => format!(
                    "Pair {}",
                    self.target.as_ref().map(|t| format!("{} {}", t.brand, t.model).trim().to_string()).unwrap_or_else(|| "printer".into())
                ),
                Screen::Pairing => WORDS.checking.into(),
                Screen::Capability => WORDS.paired.into(),
                Screen::Naming => WORDS.name_it.into(),
                Screen::Done => done_text,
                Screen::Failed { .. } => WORDS.failed.into(),
                Screen::Scanning => WORDS.looking.into(),
            },
            can_go_back: self.can_go_back(),
            screen,
            discovered: self.discovered.clone(),
            brands: self.brands.clone(),
            target: self.target.clone(),
            bambu_mode: self.bambu_mode,
            mode_label: self.bambu_mode.map(|m| match m {
                BambuMode::WatchOnly => WORDS.bambu_watch,
                BambuMode::FullControl => WORDS.bambu_full,
            }),
            fields: self.fields_to_ask().into_iter().map(|f| Field { title: field_title(&f), key: f }).collect(),
            credentials: self.credentials.clone(),
            manual_host: self.manual_host.clone(),
            validation: self.validation.clone(),
            load_error: self.load_error.clone(),
            nothing_answered: (self.discovered.is_empty() && self.load_error.is_none()).then_some(WORDS.nothing_answered),
            no_catalogue: self.brands.is_empty().then_some(WORDS.no_catalogue),
            paired,
            name: self.name.clone(),
            colour: self.colour.clone(),
            colour_choices: COLOUR_CHOICES,
            words: WORDS,
        }
    }
}

fn tier_title(t: &str) -> &'static str {
    match t {
        "control" => "Control",
        "full" => "Full",
        _ => "Watch",
    }
}

/// `CapabilityTier.summary`.
fn tier_summary(t: &str) -> &'static str {
    match t {
        "control" => "Pause, resume, stop and change temperatures, with safety checks.",
        "full" => "Everything: files, start, calibration and tuning.",
        _ => "See status and the camera. No controls.",
    }
}

/// `AddPrinterRequest`, encoded as the phone encodes it.
pub fn add_body(family_: &str, host: &str, credentials: &BTreeMap<String, String>, name: &str, colour: &str) -> Value {
    json!({"family": family(family_), "host": host, "credentials": credentials, "name": name, "colour": colour})
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Field {
    pub key: String,
    pub title: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CapabilityRow {
    pub label: &'static str,
    pub ok: bool,
    pub text: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PairedView {
    pub id: String,
    pub title: String,
    pub printer_name: String,
    pub tier_title: &'static str,
    pub tier_summary: &'static str,
    pub capabilities: Vec<CapabilityRow>,
    pub bambu_watch_warning: Option<&'static str>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FlowView {
    pub screen: Screen,
    pub heading: String,
    pub can_go_back: bool,
    pub discovered: Vec<Discovered>,
    pub brands: Vec<Brand>,
    pub target: Option<Target>,
    pub bambu_mode: Option<BambuMode>,
    pub mode_label: Option<&'static str>,
    pub fields: Vec<Field>,
    pub credentials: BTreeMap<String, String>,
    pub manual_host: String,
    pub validation: Option<String>,
    pub load_error: Option<String>,
    pub nothing_answered: Option<&'static str>,
    pub no_catalogue: Option<&'static str>,
    pub paired: Option<PairedView>,
    pub name: String,
    pub colour: String,
    pub colour_choices: &'static [&'static str],
    pub words: Words,
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub add_printer: &'static str,
    pub looking: &'static str,
    pub looking_detail: &'static str,
    pub found: &'static str,
    pub none_found: &'static str,
    pub nothing_answered: &'static str,
    pub search_failed: &'static str,
    pub no_catalogue: &'static str,
    pub already_added: &'static str,
    pub not_here: &'static str,
    pub enter_ip: &'static str,
    pub enter_ip_detail: &'static str,
    pub not_listed: &'static str,
    pub not_listed_detail: &'static str,
    pub address_title: &'static str,
    pub address_help: &'static str,
    pub address_placeholder: &'static str,
    pub type_address: &'static str,
    pub type_address_first: &'static str,
    pub next: &'static str,
    pub which_brand: &'static str,
    pub pick_model: &'static str,
    pub bambu_title: &'static str,
    pub bambu_explain: &'static str,
    pub bambu_watch: &'static str,
    pub bambu_watch_detail: &'static str,
    pub bambu_full: &'static str,
    pub bambu_full_detail: &'static str,
    pub no_steps: &'static str,
    pub pair: &'static str,
    pub checking: &'static str,
    pub checking_detail: &'static str,
    pub paired: &'static str,
    pub bambu_paired_watch: &'static str,
    #[serde(rename = "continueLabel")]
    pub continue_: &'static str,
    pub name_it: &'static str,
    pub name_placeholder: &'static str,
    pub colour: &'static str,
    pub done: &'static str,
    pub back_to_printers: &'static str,
    pub failed: &'static str,
    pub try_again: &'static str,
    pub back: &'static str,
    pub close: &'static str,
    pub could_not_pair: &'static str,
    pub check_hub: &'static str,
    pub give_it_a_name: &'static str,
}

/// The phone's words (`AddPrinterFlowView`, `PairingViewModel`), with "Floor" made "Printers" for this app's screen.
pub const WORDS: Words = Words {
    add_printer: "Add printer",
    looking: "Looking on your network…",
    looking_detail: "Make sure your printer is switched on and on the same network as your Mac.",
    found: "Found on your network",
    none_found: "No printers found",
    nothing_answered: "Nothing answered. You can add a printer by its address, or pick it from the list.",
    search_failed: "Could not search your Wi-Fi. You can still add a printer by hand.",
    no_catalogue: "Your hub did not send its list of printers. Try again in a moment.",
    already_added: "Already added",
    not_here: "Not here?",
    enter_ip: "Enter IP address",
    enter_ip_detail: "Type the printer's address yourself.",
    not_listed: "My printer isn't listed",
    not_listed_detail: "Pick the brand and model from our list.",
    address_title: "Printer address",
    address_help: "On the printer's screen look under Settings, then Network. It looks like 192.168.1.x.",
    address_placeholder: "192.168.1.x",
    type_address: "Type the printer's address, for example 192.168.1.x.",
    type_address_first: "Type the printer's address first.",
    next: "Next",
    which_brand: "Which brand?",
    pick_model: "Pick your model.",
    bambu_title: "How do you want to use your Bambu?",
    bambu_explain: "Bambu's newest firmware only lets other apps control the printer when it is in LAN Only mode with Developer Mode on. That switches off Bambu Handy and Bambu's cloud for this printer. You choose, and we never ask for your Bambu cloud password.",
    bambu_watch: "Watch only",
    bambu_watch_detail: "Keep Bambu's app and cloud exactly as they are. You see status and the camera here, but no controls.",
    bambu_full: "Full control (LAN mode)",
    bambu_full_detail: "Pause, resume, stop and change temperatures from here. Bambu Handy and cloud stop working for this printer.",
    no_steps: "Switch the printer on and make sure it is on your Wi-Fi.",
    pair: "Pair",
    checking: "Checking what this printer can do…",
    checking_detail: "Status, camera, files and control, live.",
    paired: "Paired",
    bambu_paired_watch: "It paired as Watch only. Check that LAN Only mode and Developer Mode are both on, then pair again for full control.",
    continue_: "Continue",
    name_it: "Name it",
    name_placeholder: "Printer name",
    colour: "Colour",
    done: "Done",
    back_to_printers: "Back to Printers",
    failed: "That didn't work",
    try_again: "Try again",
    back: "Back",
    close: "Close",
    could_not_pair: "The hub could not pair that printer.",
    check_hub: "Check the hub is reachable and try again.",
    give_it_a_name: "Give it a name.",
};

// ------------------------------------------------------------------------------------------------ printer settings

/// What the per-printer settings screen starts from: `PrinterSettingsView.onAppear`.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SettingsForm {
    pub printer_id: String,
    pub printer_name: String,
    pub connected: bool,
    pub connected_text: &'static str,
    pub name: String,
    pub colour: String,
    pub host: String,
    /// Bambu printers also offer their serial and access code ("Leave blank to keep").
    pub bambu: bool,
    pub colour_choices: &'static [&'static str],
    pub words: SettingsWords,
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SettingsWords {
    pub title: &'static str,
    pub name: &'static str,
    pub colour: &'static str,
    pub connection: &'static str,
    pub address: &'static str,
    pub camera_port: &'static str,
    pub serial: &'static str,
    pub access_code: &'static str,
    pub leave_blank: &'static str,
    pub secrets_note: &'static str,
    pub apply: &'static str,
    pub applying: &'static str,
    pub cancel: &'static str,
    pub saved: &'static str,
}

pub const SETTINGS_WORDS: SettingsWords = SettingsWords {
    title: "Printer settings",
    name: "Name",
    colour: "Colour",
    connection: "Connection",
    address: "Address",
    camera_port: "Camera port",
    serial: "Serial number",
    access_code: "Access code",
    leave_blank: "Leave blank to keep",
    secrets_note: "Secrets are stored in the hub's Keychain, never on this computer.",
    apply: "Apply and reconnect",
    applying: "Applying…",
    cancel: "Cancel",
    saved: "Saved.",
};

impl SettingsForm {
    pub fn from_printer(p: &Value) -> SettingsForm {
        let online = p.get("online").and_then(|o| o.as_bool()).unwrap_or(false);
        let offline = !online || s(p, "state").as_deref() == Some("offline");
        SettingsForm {
            printer_id: s(p, "id").unwrap_or_default(),
            printer_name: s(p, "name").unwrap_or_default(),
            connected: !offline,
            connected_text: if offline { "Not connected" } else { "Connected through the hub" },
            name: s(p, "name").unwrap_or_default(),
            colour: s(p, "colour").unwrap_or_else(|| COLOUR_CHOICES[0].into()),
            host: s(p, "host").unwrap_or_default(),
            bambu: s(p, "family").as_deref() == Some("bambu"),
            colour_choices: COLOUR_CHOICES,
            words: SETTINGS_WORDS,
        }
    }
}

/// `PrinterSettingsView.patch`: ONLY WHAT CHANGED, as the phone sends it. The camera port goes whenever it is a whole
/// number (the phone's field starts empty, so it is sent only when typed); the serial and access code only when typed.
pub fn settings_patch(
    p: &Value,
    name: &str,
    colour: &str,
    host: &str,
    camera_port: &str,
    serial: &str,
    access_code: &str,
) -> Value {
    let mut out = serde_json::Map::new();
    let n = name.trim();
    if !n.is_empty() && Some(n.to_string()) != s(p, "name") {
        out.insert("name".into(), json!(n));
    }
    if colour.to_lowercase() != s(p, "colour").unwrap_or_default().to_lowercase() {
        out.insert("colour".into(), json!(colour));
    }
    let h = host.trim();
    if !h.is_empty() && h != s(p, "host").unwrap_or_default() {
        out.insert("host".into(), json!(h));
    }
    if let Ok(port) = camera_port.trim().parse::<i64>() {
        out.insert("camera_port".into(), json!(port));
    }
    let mut creds = serde_json::Map::new();
    if !serial.trim().is_empty() {
        creds.insert("serial".into(), json!(serial.trim()));
    }
    if !access_code.trim().is_empty() {
        creds.insert("access_code".into(), json!(access_code.trim()));
    }
    if !creds.is_empty() {
        out.insert("credentials".into(), Value::Object(creds));
    }
    Value::Object(out)
}

// ------------------------------------------------------------------------------------------------ remove

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PlanItem {
    pub title: &'static str,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Plan {
    pub will_delete: Vec<PlanItem>,
    pub will_keep: Vec<PlanItem>,
}

/// `RemovalPlan.make`. `frames` is each recording's camera-frame count.
pub fn removal_plan(printer_name: &str, frames: &[i64], keep_history: bool) -> Plan {
    let total: i64 = frames.iter().sum();
    let n = frames.len();
    let credentials = PlanItem {
        title: "Pairing details",
        detail: format!("The access code, key or password for {printer_name}. Wiped from the hub's Keychain."),
    };
    let rec_text = if n == 0 {
        "No recordings.".to_string()
    } else {
        format!("{n} recording{}, {} camera frames.", if n == 1 { "" } else { "s" }, grouped(total))
    };
    let recordings = PlanItem { title: "Camera recordings", detail: rec_text };
    let history = PlanItem {
        title: "Print history",
        detail: if n == 0 {
            "No past prints.".into()
        } else {
            format!("{n} past print{} with outcomes and flags.", if n == 1 { "" } else { "s" })
        },
    };
    if keep_history {
        Plan { will_delete: vec![credentials], will_keep: vec![recordings, history] }
    } else {
        Plan { will_delete: vec![credentials, recordings, history], will_keep: vec![] }
    }
}

/// 12345 -> "12,345", as Swift's `.formatted()` writes it in English.
fn grouped(n: i64) -> String {
    let digits = n.abs().to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    if n < 0 { format!("-{out}") } else { out }
}

/// The DELETE route, with the choice spelled out every time (the hub's own default is to keep, and the phone never
/// relies on it).
pub fn delete_path(printer_id: &str, keep_history: bool) -> String {
    format!("/v1/printers/{}?keep_history={}", crate::hub::path_key(printer_id), if keep_history { "true" } else { "false" })
}

/// What the Remove screen shows: both plans, so flipping "Keep history" asks the hub nothing.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RemoveView {
    pub printer_id: String,
    pub title: String,
    pub intro: &'static str,
    pub keep: Plan,
    pub delete_all: Plan,
    pub words: RemoveWords,
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RemoveWords {
    pub keep_history: &'static str,
    pub keep_history_detail: &'static str,
    pub will_delete: &'static str,
    pub will_keep: &'static str,
    pub remove: &'static str,
    pub removing: &'static str,
    pub cancel: &'static str,
    pub open: &'static str,
}

pub const REMOVE_WORDS: RemoveWords = RemoveWords {
    keep_history: "Keep history",
    keep_history_detail: "Keep its recordings and past prints so you can still look back.",
    will_delete: "Will be deleted",
    will_keep: "Will be kept",
    remove: "Remove printer",
    removing: "Removing…",
    cancel: "Cancel",
    open: "Remove printer…",
};

/// Said when a remove arrives without the confirmation. No request has been made.
pub const REMOVE_NEEDS_CONFIRMATION: &str = "Removing a printer needs your confirmation first. Nothing was removed.";

impl RemoveView {
    pub fn new(printer_id: &str, printer_name: &str, frames: &[i64]) -> RemoveView {
        RemoveView {
            printer_id: printer_id.into(),
            title: format!("Remove {printer_name}?"),
            intro: "Here is exactly what happens. Nothing is deleted until you confirm.",
            keep: removal_plan(printer_name, frames, true),
            delete_all: removal_plan(printer_name, frames, false),
            words: REMOVE_WORDS,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The hub's REAL catalogue, in the shape `catalogue.wire_shape()` serves (extra bookkeeping keys are ignored).
    fn real_brands() -> Vec<Brand> {
        catalogue(&serde_json::from_str(include_str!("../../../hub/printerpilot_hub/catalogue.json")).unwrap())
    }

    /// The phone's `MockHub.discover()` rows, on the wire.
    fn phone_discovery() -> Vec<Discovered> {
        discovered(&json!([
            {"family": "bambu", "brand": "Bambu Lab", "model": "P1S", "shape": "corexy_enclosed", "host": "192.0.2.41",
             "serial": "01P00A000000042", "name_hint": "P1S-0042", "already_paired": false},
            {"family": "prusalink", "brand": "Prusa", "model": "Core One", "shape": "corexy_enclosed", "host": "192.0.2.57",
             "name_hint": "prusa-core-one"},
            {"family": "moonraker", "brand": "Sovol", "model": "SV08 Max", "shape": "corexy_enclosed", "host": "192.0.2.108",
             "name_hint": "sv08-max", "already_paired": true},
            {"brand": "no family, skipped"}
        ]))
    }

    fn found() -> Flow {
        Flow::found(Some(phone_discovery()), Some(real_brands()), vec![])
    }

    #[test]
    fn the_real_catalogue_decodes_with_its_steps_and_fields() {
        let b = real_brands();
        assert!(b.len() >= 5, "{} brands", b.len());
        let bambu = b.iter().find(|x| x.id == "bambu").unwrap();
        assert_eq!(bambu.label, "Bambu Lab");
        let x1 = bambu.models.iter().find(|m| m.id == "x1-carbon").unwrap();
        assert_eq!(x1.fields, ["host", "serial", "access_code"]);
        assert!(!x1.steps.is_empty() && x1.steps[0].image_key.as_deref() == Some("bambu_choice"));
        assert_eq!(catalogue(&json!([{"brand": "Bare", "models": [{"name": "One", "family": "weird", "fields_needed": ["host"]}]}]))[0].models[0],
            CatalogueModel { id: "one".into(), label: "One".into(), family: "unknown".into(), shape: "corexy_enclosed".into(), fields: vec!["host".into()], steps: vec![] });
    }

    #[test]
    fn discovery_decodes_tolerantly_and_skips_a_row_it_cannot_use() {
        let d = phone_discovery();
        assert_eq!(d.len(), 3);
        assert_eq!(d[0].title, "Bambu Lab P1S");
        assert_eq!(d[0].subtitle, "P1S-0042");
        assert!(d[2].already_paired && !d[1].already_paired);
    }

    /// `testBambuDiscoveryGoesThroughTheChoiceScreenThenStepsThenCapabilityThenNamingThenDone`, to the request.
    #[test]
    fn a_discovered_bambu_goes_choice_steps_and_sends_the_phones_body() {
        let mut f = found();
        f.act(Action::Select { index: 0 });
        assert_eq!(f.screen(), Screen::BambuChoice);
        assert_eq!(f.credentials.get("serial").map(String::as_str), Some("01P00A000000042"), "serial from discovery is prefilled");
        assert_eq!(f.name, "P1S-0042");
        f.act(Action::Bambu { mode: BambuMode::FullControl });
        assert_eq!(f.screen(), Screen::Steps);
        // The catalogue's P1S asks host/serial/access_code; host is known from discovery.
        assert_eq!(f.fields_to_ask(), ["serial", "access_code"]);
        // Empty access code: refused here, nothing to send.
        let mut typed = f.credentials.clone();
        assert!(f.prepare_add(typed.clone()).is_none());
        assert_eq!(f.validation.as_deref(), Some("Fill in access code first."));
        typed.insert("access_code".into(), " 12345678 ".into());
        let body = f.prepare_add(typed).unwrap();
        // THE PHONE'S AddPrinterRequest for these inputs, as HubCoding writes it.
        assert_eq!(
            body,
            json!({"family": "bambu", "host": "192.0.2.41", "credentials": {"serial": "01P00A000000042", "access_code": "12345678"},
                   "name": "P1S-0042", "colour": "#3D9BFF"})
        );
        assert_eq!(f.screen(), Screen::Pairing);
        assert!(!f.can_go_back());
        f.added(Ok(json!({"id": "p1s-1", "name": "P1S-0042", "brand": "Bambu Lab", "model": "P1S", "tier": "control",
                          "capabilities": ["status", "camera", "pause"]})));
        assert_eq!(f.screen(), Screen::Capability);
        let v = f.view();
        let p = v.paired.unwrap();
        assert_eq!(p.tier_summary, "Pause, resume, stop and change temperatures, with safety checks.");
        assert_eq!(p.capabilities.iter().map(|c| c.ok).collect::<Vec<_>>(), [true, true, false, true]);
        f.act(Action::Continue);
        assert_eq!(f.screen(), Screen::Naming);
        let (id, patch) = f.prepare_finish("Shop P1S", "#4285F4").unwrap().unwrap();
        assert_eq!(id, "p1s-1");
        assert_eq!(patch, json!({"name": "Shop P1S", "colour": "#4285F4"}), "the phone's PrinterPatch(name:colour:)");
        f.finished(Ok(json!({"id": "p1s-1", "name": "Shop P1S", "colour": "#4285F4"})));
        assert_eq!(f.screen(), Screen::Done);
        assert_eq!(f.view().heading, "Shop P1S is on your Printers screen");
    }

    #[test]
    fn back_walks_the_stack_in_reverse() {
        let mut f = found();
        f.act(Action::Select { index: 0 });
        f.act(Action::Bambu { mode: BambuMode::WatchOnly });
        f.act(Action::Back);
        assert_eq!(f.screen(), Screen::BambuChoice);
        f.act(Action::Back);
        assert_eq!(f.screen(), Screen::Found);
        assert!(!f.can_go_back());
    }

    #[test]
    fn an_already_added_printer_cannot_be_selected() {
        let mut f = found();
        f.act(Action::Select { index: 2 });
        assert_eq!(f.screen(), Screen::Found);
        assert!(f.target.is_none());
    }

    #[test]
    fn a_printer_the_catalogue_does_not_list_gets_the_phones_default_fields() {
        let mut f = Flow::found(Some(phone_discovery()), Some(vec![]), vec![]);
        f.act(Action::Select { index: 1 });
        assert_eq!(f.screen(), Screen::Steps, "not a Bambu: no choice screen");
        assert_eq!(f.fields_to_ask(), ["api_key"]);
        assert_eq!(f.view().fields[0].title, "API key");
    }

    #[test]
    fn the_manual_route_refuses_a_blank_address_then_carries_the_typed_one() {
        let mut f = found();
        f.act(Action::EnterIp);
        f.act(Action::ManualHost { host: "  ".into() });
        assert_eq!(f.screen(), Screen::EnterIp);
        assert!(f.validation.is_some());
        f.act(Action::ManualHost { host: "192.168.1.9".into() });
        assert_eq!(f.screen(), Screen::BrandGrid);
        f.act(Action::Brand { id: "sovol".into() });
        assert_eq!(f.screen(), Screen::ModelGrid { brand_id: "sovol".into() });
        let sovol = f.brands.iter().find(|b| b.id == "sovol").unwrap().clone();
        let m = sovol.models.iter().find(|m| m.label == "SV08 Max").unwrap().clone();
        f.act(Action::Model { brand_id: "sovol".into(), model_id: m.id.clone() });
        assert_eq!(f.screen(), Screen::Steps);
        assert_eq!(f.target.as_ref().unwrap().host.as_deref(), Some("192.168.1.9"));
        let body = f.prepare_add(BTreeMap::new()).unwrap();
        assert_eq!(body, json!({"family": "moonraker", "host": "192.168.1.9", "credentials": {}, "name": "Sovol SV08 Max", "colour": "#3D9BFF"}));
    }

    #[test]
    fn not_listed_asks_for_the_address_on_the_steps_screen() {
        let mut f = Flow::found(Some(vec![]), Some(real_brands()), vec!["Sovol SV08 Max".into()]);
        f.act(Action::NotListed);
        let sovol = f.brands.iter().find(|b| b.id == "sovol").unwrap().clone();
        let m = sovol.models.iter().find(|m| m.label == "SV08 Max").unwrap().clone();
        f.act(Action::Model { brand_id: "sovol".into(), model_id: m.id });
        assert_eq!(f.name, "Sovol SV08 Max 2", "a name nobody has");
        assert!(f.fields_to_ask().contains(&"host".to_string()));
        assert!(f.prepare_add(BTreeMap::new()).is_none());
        assert_eq!(f.screen(), Screen::Steps);
        let body = f.prepare_add(BTreeMap::from([("host".into(), " 192.168.1.77 ".into())])).unwrap();
        assert_eq!(body["host"], "192.168.1.77");
        assert_eq!(body["credentials"], json!({}), "the address is not a credential");
    }

    #[test]
    fn a_hub_refusal_shows_its_reason_and_fix_and_retry_returns_to_the_form_keeping_what_was_typed() {
        let mut f = found();
        f.act(Action::Select { index: 0 });
        f.act(Action::Bambu { mode: BambuMode::FullControl });
        let mut typed = f.credentials.clone();
        typed.insert("access_code".into(), "00000000".into());
        f.prepare_add(typed).unwrap();
        f.added(Err(crate::hub::HubError::Refused {
            status: 422,
            reason: "The printer refused that access code.".into(),
            fix: Some("Read it again.".into()),
            rejected: Vec::new(),
            retry_after_s: None,
        }));
        assert_eq!(f.screen(), Screen::Failed { reason: "The printer refused that access code.".into(), fix: "Read it again.".into() });
        assert!(f.paired.is_none());
        f.act(Action::Retry);
        assert_eq!(f.screen(), Screen::Steps);
        assert_eq!(f.credentials.get("access_code").map(String::as_str), Some("00000000"));
        f.prepare_add(f.credentials.clone()).unwrap();
        f.added(Err(crate::hub::HubError::Other("down".into())));
        assert_eq!(f.screen(), Screen::Failed { reason: "down".into(), fix: "Check the hub is reachable and try again.".into() });
    }

    #[test]
    fn naming_requires_a_name_and_an_unchanged_one_sends_nothing() {
        let mut f = found();
        f.act(Action::Select { index: 1 });
        f.prepare_add(BTreeMap::from([("api_key".into(), "k".into())])).unwrap();
        f.added(Ok(json!({"id": "c1", "name": "prusa-core-one", "colour": "#3D9BFF"})));
        f.act(Action::Continue);
        assert!(f.prepare_finish("   ", "#3D9BFF").is_err());
        assert_eq!(f.validation.as_deref(), Some("Give it a name."));
        assert_eq!(f.screen(), Screen::Naming);
        assert_eq!(f.prepare_finish("prusa-core-one", "#3D9BFF"), Ok(None));
        assert_eq!(f.screen(), Screen::Done);
    }

    #[test]
    fn a_failed_discovery_still_allows_both_manual_routes() {
        let mut f = Flow::found(None, Some(real_brands()), vec![]);
        assert_eq!(f.screen(), Screen::Found);
        assert_eq!(f.load_error.as_deref(), Some("Could not search your Wi-Fi. You can still add a printer by hand."));
        f.act(Action::NotListed);
        assert_eq!(f.screen(), Screen::BrandGrid);
    }

    /// `ParityTests.testSettingsPatchSendsOnlyWhatChanged`, to the byte.
    #[test]
    fn the_settings_patch_sends_only_what_changed_exactly_as_the_phone() {
        let p = json!({"id": "a", "name": "SV08", "host": "192.0.2.5", "colour": "#FF6BA0"});
        assert_eq!(settings_patch(&p, "SV08", "#ff6ba0", "192.0.2.5", "", "", ""), json!({}));
        assert_eq!(
            settings_patch(&p, "Shop", "#3DC8D2", "192.0.2.77", "8082", " S1 ", "12345678"),
            json!({"name": "Shop", "colour": "#3DC8D2", "host": "192.0.2.77", "camera_port": 8082,
                   "credentials": {"serial": "S1", "access_code": "12345678"}})
        );
        // A printer with no colour opens on the first swatch, which differs from "none", so it is sent (the phone too).
        let bare = json!({"id": "b", "name": "X"});
        let form = SettingsForm::from_printer(&bare);
        assert_eq!(form.colour, "#3D9BFF");
        assert_eq!(settings_patch(&bare, &form.name, &form.colour, "", "", "", ""), json!({"colour": "#3D9BFF"}));
    }

    #[test]
    fn the_removal_plan_says_what_goes_and_what_stays_in_the_phones_words() {
        let keep = removal_plan("SV08", &[1200, 34], true);
        assert_eq!(keep.will_delete.iter().map(|i| i.title).collect::<Vec<_>>(), ["Pairing details"]);
        assert_eq!(keep.will_keep[0].detail, "2 recordings, 1,234 camera frames.");
        assert_eq!(keep.will_keep[1].detail, "2 past prints with outcomes and flags.");
        let all = removal_plan("SV08", &[], false);
        assert_eq!(all.will_delete.len(), 3);
        assert!(all.will_keep.is_empty());
        assert_eq!(all.will_delete[1].detail, "No recordings.");
        assert_eq!(delete_path("sv08 max", true), "/v1/printers/sv08%20max?keep_history=true");
        assert_eq!(delete_path("a1", false), "/v1/printers/a1?keep_history=false", "the phone's CommandFlowTests URL");
    }

    #[test]
    fn default_names_and_field_titles_match_the_phone() {
        assert_eq!(default_name("Voron", &["voron".into(), "Voron 2".into()]), "Voron 3");
        assert_eq!(default_name("  ", &[]), "");
        assert_eq!(field_title("access_code"), "Access code");
        assert_eq!(field_title("lan_password"), "Lan Password");
    }
}
