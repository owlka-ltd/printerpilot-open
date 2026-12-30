//! ONE OBJECT'S OWN SETTINGS AND HEIGHT RANGES, in words and rules: OrcaSlicer's right-click "Add settings" and "Height range
//! modifier", from the slice screen.
//!
//! A port of the phone's `SliceObjectsView.swift`, the object half of `SliceFlowModel.swift` and `HubModelsObjects.swift`
//! (PLAN C2, slice 15c). Every sentence, every rule and every request body is decided here; `SliceObjects.tsx` draws.
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **Listing writes nothing.** `POST /v1/slicer/objects` opens the file and changes nothing. Editing is local: a change is
//!   held HERE until the Slice button asks for it. Nothing is sliced until he taps Slice, and the hub writes the changes into a
//!   temporary copy of the model, never into his file.
//! * **Only what he changed is sent.** A slice with no object changes carries no `objects` key at all, so it is byte for byte
//!   the slice it always was. An object he did not touch is not named.
//! * **The hub's key lists win.** The objects reply says which settings one object, and one height range, may carry
//!   (`object_keys`, `range_keys`). Only those are offered, and a setting outside them is never sent: the click that slices
//!   refuses it in words before anything leaves. A hub that sends no list offers none (it is older than this screen); the
//!   phone's own copy of Orca's split is not kept here, because a second copy is the one that drifts.
//! * **Edits belong to ONE plate of ONE file.** Object ids mean something only there, so a different model or plate clears
//!   them (the phone's `objectsContextChanged`, #287). Checked again at the click that slices, so a stale screen cannot put
//!   an edit on a different object.
//! * A height range always travels as the WHOLE set the object should have once he has touched them; one he did not touch is
//!   left as the file has it. The hub adds a layer height to a range that has none.
//!
//! THREAT MODEL: ACCIDENTS (a key that cannot apply, an edit kept across a plate change, a range that overlaps another). Not a
//! hub that lies: the hub checks every request again and its refusal is quoted line by line.

use crate::hub::{self, HubError};
use crate::slicer_settings::{self, Req};
use crate::{with_hub, AppState};
use serde::Serialize;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

pub const TITLE: &str = "Objects";
pub const HUB_TOO_OLD: &str = "Your Mac's hub is too old to give one object its own settings. Update the PrinterPilot hub on your Mac.";
pub const NO_OBJECTS: &str = "The hub found no objects in this file.";
pub const FOOTNOTE: &str = "Changes here are for the one object only. The hub writes them into a copy of the file it slices; your file is not changed.";
pub const SUBTITLE_UNREAD: &str = "Give one object its own settings, or settings for a range of heights, as in OrcaSlicer.";
pub const OWN_HEADER: &str = "Its own settings";
pub const OWN_NONE: &str = "None yet. This object uses the print's settings.";
pub const OWN_FOOTER: &str =
    "Only settings OrcaSlicer lets one object have are offered: walls, infill, shells, supports, brim, seam and the speeds of each line.";
pub const ADD_OWN: &str = "Add a setting for this object";
pub const RANGES_HEADER: &str = "Height ranges";
pub const RANGES_NONE: &str = "None. Add one to use different settings between two heights.";
pub const RANGES_FOOTER: &str = "Between the two heights, this object prints with the range's settings, as OrcaSlicer's height range modifier does. Each range keeps a layer height; the hub adds the object's own when you do not set one.";
pub const ADD_RANGE: &str = "Add a height range";
pub const RANGE_NONE: &str = "No settings yet. Add one, like Sparse infill density at 100%.";
pub const ADD_IN_RANGE: &str = "Add a setting for this range";
pub const UNDO: &str = "Undo my changes to this object";
pub const NO_LISTS: &str = "This hub did not say which settings one object may have, so none are offered. Update the PrinterPilot hub on your Mac.";

// ------------------------------------------------------------------------------------- values

/// A setting's value the way Orca stores it: a string, or a list of strings for a setting with one value per extruder.
/// Two values are the same when their items are; whether the setting is a list is how it is SENT, not what it says.
#[derive(Debug, Clone)]
pub struct ObjVal {
    pub items: Vec<String>,
    pub list: bool,
}

impl PartialEq for ObjVal {
    fn eq(&self, o: &ObjVal) -> bool {
        self.items == o.items
    }
}

impl ObjVal {
    pub fn one(s: &str) -> ObjVal {
        ObjVal { items: vec![s.to_string()], list: false }
    }

    fn from_json(v: &Value) -> Option<ObjVal> {
        fn scalar(v: &Value) -> Option<String> {
            match v {
                Value::String(s) => Some(s.clone()),
                Value::Number(n) => Some(n.to_string()),
                Value::Bool(b) => Some(if *b { "1" } else { "0" }.to_string()),
                _ => None,
            }
        }
        match v {
            Value::Array(a) => Some(ObjVal { items: a.iter().map(scalar).collect::<Option<Vec<_>>>()?, list: true }),
            other => Some(ObjVal { items: vec![scalar(other)?], list: false }),
        }
    }

    /// As it goes in a request: one string, or a list of strings.
    pub fn wire(&self) -> Value {
        if self.list || self.items.len() > 1 {
            json!(self.items)
        } else {
            json!(self.items.first().cloned().unwrap_or_default())
        }
    }

}

/// "From 20 mm to 30 mm use these settings".
#[derive(Debug, Clone, PartialEq)]
pub struct Range {
    pub from_mm: f64,
    pub to_mm: f64,
    pub overrides: BTreeMap<String, ObjVal>,
}

impl Range {
    /// "20 to 30 mm".
    pub fn title(&self) -> String {
        format!("{} to {} mm", mm(self.from_mm), mm(self.to_mm))
    }

    fn wire(&self) -> Value {
        json!({
            "from_mm": self.from_mm,
            "to_mm": self.to_mm,
            "overrides": self.overrides.iter().map(|(k, v)| (k.clone(), v.wire())).collect::<Map<_, _>>(),
        })
    }
}

/// One object as the hub listed it.
#[derive(Debug, Clone, PartialEq)]
pub struct HubObject {
    pub id: i64,
    pub name: String,
    pub parts: usize,
    /// The settings the object already carries in the file.
    pub overrides: BTreeMap<String, ObjVal>,
    /// Its height ranges as the file has them.
    pub ranges: Vec<Range>,
    /// `[x, y, z]` mm for an STL; None for a 3MF.
    pub size_mm: Option<Vec<f64>>,
}

/// The reply of `POST /v1/slicer/objects`.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Listing {
    pub project: bool,
    pub objects: Vec<HubObject>,
    /// Which settings one object, and one height range, may carry, as the hub says.
    pub object_keys: Option<BTreeSet<String>>,
    pub range_keys: Option<BTreeSet<String>>,
    /// What the hub can paint on the model (PLAN C3); None from a hub that cannot, so no painting is offered.
    pub paint: Option<crate::slice_paint::Caps>,
}

fn values_of(v: Option<&Value>) -> BTreeMap<String, ObjVal> {
    v.and_then(|v| v.as_object())
        .map(|m| m.iter().filter_map(|(k, v)| ObjVal::from_json(v).map(|v| (k.clone(), v))).collect())
        .unwrap_or_default()
}

fn int_of(v: Option<&Value>) -> Option<i64> {
    v.and_then(|v| v.as_i64().or_else(|| v.as_str().and_then(|s| s.parse().ok())))
}

fn keys_of(v: Option<&Value>) -> Option<BTreeSet<String>> {
    v.and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|k| k.as_str().map(str::to_string)).collect())
}

/// The hub's answer, read by hand: setting names are Orca's own. An object with no numeric id is skipped (a slice names an
/// object by that id, so there is nothing to send for it), as the phone does.
pub fn parse_listing(v: &Value) -> Result<Listing, String> {
    let Some(o) = v.as_object() else {
        return Err("The hub's object list could not be read.".to_string());
    };
    let objects = o
        .get("objects")
        .and_then(|a| a.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|j| {
                    let id = int_of(j.get("id"))?;
                    let ranges = j
                        .get("ranges")
                        .and_then(|r| r.as_array())
                        .map(|a| {
                            a.iter()
                                .filter_map(|r| {
                                    Some(Range {
                                        from_mm: r.get("from_mm")?.as_f64()?,
                                        to_mm: r.get("to_mm")?.as_f64()?,
                                        overrides: values_of(r.get("overrides")),
                                    })
                                })
                                .collect()
                        })
                        .unwrap_or_default();
                    Some(HubObject {
                        id,
                        name: j.get("name").and_then(|n| n.as_str()).map(str::to_string).unwrap_or_else(|| format!("Object {id}")),
                        parts: j.get("parts").and_then(|p| p.as_array()).map_or(0, |p| p.len()),
                        overrides: values_of(j.get("overrides")),
                        ranges,
                        size_mm: j.get("size_mm").and_then(|s| s.as_array()).map(|s| s.iter().filter_map(|n| n.as_f64()).collect()),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    Ok(Listing {
        project: o.get("project").and_then(|p| p.as_bool()).unwrap_or(false),
        objects,
        object_keys: keys_of(o.get("object_keys")),
        range_keys: keys_of(o.get("range_keys")),
        paint: crate::slice_paint::Caps::parse(o.get("paint")),
    })
}

// ------------------------------------------------------------------------------------- words and rules

/// "20", "20.5".
pub fn mm(v: f64) -> String {
    if v.fract() == 0.0 {
        format!("{v:.0}")
    } else {
        format!("{v:.2}").trim_end_matches('0').to_string()
    }
}

/// Why a height range cannot be added (the hub's own refusals, said first), or None.
pub fn range_problem(from: f64, to: f64, existing: &[Range], height: Option<f64>) -> Option<String> {
    if !from.is_finite() || !to.is_finite() || from < 0.0 {
        return Some("Give the range a start and an end in millimetres, from 0 up.".to_string());
    }
    if to <= from {
        return Some("The end of the range has to be above its start.".to_string());
    }
    if let Some(h) = height {
        if from >= h {
            return Some(format!("The range starts above the top of the object ({} mm).", mm(h)));
        }
    }
    if existing.iter().any(|r| from < r.to_mm && r.from_mm < to) {
        return Some("It overlaps another range on this object. Ranges cannot overlap.".to_string());
    }
    None
}

/// One object row's words: "2 own settings · 1 height range" or "Uses the print's settings".
pub fn summary(own: usize, ranges: usize) -> String {
    let mut parts: Vec<String> = Vec::new();
    if own > 0 {
        parts.push(if own == 1 { "1 own setting".to_string() } else { format!("{own} own settings") });
    }
    if ranges > 0 {
        parts.push(if ranges == 1 { "1 height range".to_string() } else { format!("{ranges} height ranges") });
    }
    if parts.is_empty() {
        "Uses the print's settings".to_string()
    } else {
        parts.join(" \u{00B7} ")
    }
}

fn setting_count(n: usize) -> String {
    match n {
        0 => "No settings yet".to_string(),
        1 => "1 setting".to_string(),
        n => format!("{n} settings"),
    }
}

// ------------------------------------------------------------------------------------- what is held

/// What he changed on one object: settings laid over what the file carries (`None` removes one the file carries) and, once he
/// touches them, the whole set of height ranges it should have.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Edit {
    pub overrides: BTreeMap<String, Option<ObjVal>>,
    pub ranges: Option<Vec<Range>>,
}

impl Edit {
    fn is_empty(&self) -> bool {
        self.overrides.is_empty() && self.ranges.is_none()
    }
}

/// The objects of ONE plate of ONE file, and what he changed on them. Kept in `AppState`; the window holds none of it.
#[derive(Debug, Default)]
pub struct Held {
    /// (model path, the plate being sliced; 0 = every plate) these ids belong to.
    ctx: Option<(String, i64)>,
    listing: Option<Listing>,
    edits: BTreeMap<i64, Edit>,
    /// Bumped when the file or plate changes, so a list still on its way for the old one is thrown away.
    generation: u64,
}

impl Held {
    /// Object ids belong to ONE plate of ONE file: an edit kept across a change could land on a different object. A different
    /// context drops the list and the edits. -> true when something that had been read was dropped.
    pub fn sync(&mut self, model_path: &str, plate: i64) -> bool {
        let now = (model_path.to_string(), plate);
        if self.ctx.as_ref() == Some(&now) {
            return false;
        }
        let dropped = self.listing.is_some() || !self.edits.is_empty();
        self.ctx = Some(now);
        self.listing = None;
        self.edits.clear();
        self.generation += 1;
        dropped
    }

    pub fn listing(&self) -> Option<&Listing> {
        self.listing.as_ref()
    }

    pub fn object(&self, id: i64) -> Option<&HubObject> {
        self.listing.as_ref()?.objects.iter().find(|o| o.id == id)
    }

    /// The settings an object will slice with of its own: what the file carries, with his changes on top.
    pub fn overrides(&self, id: i64) -> BTreeMap<String, ObjVal> {
        let mut out = self.object(id).map(|o| o.overrides.clone()).unwrap_or_default();
        if let Some(e) = self.edits.get(&id) {
            for (k, v) in &e.overrides {
                match v {
                    Some(v) => {
                        out.insert(k.clone(), v.clone());
                    }
                    None => {
                        out.remove(k);
                    }
                }
            }
        }
        out
    }

    pub fn ranges(&self, id: i64) -> Vec<Range> {
        self.edits.get(&id).and_then(|e| e.ranges.clone()).or_else(|| self.object(id).map(|o| o.ranges.clone())).unwrap_or_default()
    }

    /// The object's height, when the hub knows it (an STL); None for a 3MF, where the hub checks.
    pub fn height(&self, id: i64) -> Option<f64> {
        self.object(id)?.size_mm.as_ref().filter(|s| s.len() == 3).map(|s| s[2])
    }

    fn store(&mut self, id: i64, mut e: Edit) {
        // Ranges edited back to exactly what the file had are no change.
        let file_ranges = self.object(id).map(|o| o.ranges.clone()).unwrap_or_default();
        if e.ranges.as_ref() == Some(&file_ranges) {
            e.ranges = None;
        }
        if e.is_empty() {
            self.edits.remove(&id);
        } else {
            self.edits.insert(id, e);
        }
    }

    pub fn set_object_setting(&mut self, id: i64, key: &str, value: ObjVal) {
        let mut e = self.edits.get(&id).cloned().unwrap_or_default();
        if self.object(id).and_then(|o| o.overrides.get(key)) == Some(&value) {
            e.overrides.remove(key);
        } else {
            e.overrides.insert(key.to_string(), Some(value));
        }
        self.store(id, e);
    }

    /// Back to the print's own value for this object: his change dropped, and a setting the file carried removed.
    pub fn clear_object_setting(&mut self, id: i64, key: &str) {
        let mut e = self.edits.get(&id).cloned().unwrap_or_default();
        if self.object(id).map_or(false, |o| o.overrides.contains_key(key)) {
            e.overrides.insert(key.to_string(), None);
        } else {
            e.overrides.remove(key);
        }
        self.store(id, e);
    }

    pub fn add_range(&mut self, id: i64, from: f64, to: f64) -> Option<String> {
        let ranges = self.ranges(id);
        if let Some(why) = range_problem(from, to, &ranges, self.height(id)) {
            return Some(why);
        }
        let mut e = self.edits.get(&id).cloned().unwrap_or_default();
        let mut next = ranges;
        next.push(Range { from_mm: from, to_mm: to, overrides: BTreeMap::new() });
        next.sort_by(|a, b| a.from_mm.total_cmp(&b.from_mm));
        e.ranges = Some(next);
        self.store(id, e);
        None
    }

    pub fn remove_range(&mut self, id: i64, index: usize) {
        let mut ranges = self.ranges(id);
        if index >= ranges.len() {
            return;
        }
        ranges.remove(index);
        let mut e = self.edits.get(&id).cloned().unwrap_or_default();
        e.ranges = Some(ranges);
        self.store(id, e);
    }

    pub fn set_range_setting(&mut self, id: i64, index: usize, key: &str, value: Option<ObjVal>) {
        let mut ranges = self.ranges(id);
        let Some(r) = ranges.get_mut(index) else { return };
        match value {
            Some(v) => {
                r.overrides.insert(key.to_string(), v);
            }
            None => {
                r.overrides.remove(key);
            }
        }
        let mut e = self.edits.get(&id).cloned().unwrap_or_default();
        e.ranges = Some(ranges);
        self.store(id, e);
    }

    /// Everything he changed on this object, undone: it slices as the file says again.
    pub fn reset_object(&mut self, id: i64) {
        self.edits.remove(&id);
    }

    pub fn changed_count(&self) -> usize {
        self.edits.len()
    }

    /// The `objects` array of a slice request: only objects he changed. -> Ok(None) when he changed none, so the slice is as
    /// before. A setting outside the hub's list for the object (or the range) is refused in words and NOTHING is sent: it is
    /// never silently dropped either, because he asked for it. Removing a setting the file carries needs no list (the key
    /// came from the file).
    pub fn request(&self, titles: &dyn Fn(&str) -> String) -> Result<Option<Vec<Value>>, String> {
        let mut out = Vec::new();
        let mut refused: Vec<String> = Vec::new();
        for (id, e) in &self.edits {
            if e.is_empty() {
                continue;
            }
            let name = self.object(*id).map(|o| o.name.clone()).unwrap_or_else(|| format!("object {id}"));
            let obj_keys = self.listing.as_ref().and_then(|l| l.object_keys.as_ref());
            let range_keys = self.listing.as_ref().and_then(|l| l.range_keys.as_ref());
            let mut o = Map::new();
            o.insert("id".into(), json!(id));
            if !e.overrides.is_empty() {
                let mut m = Map::new();
                for (k, v) in &e.overrides {
                    match v {
                        Some(v) => {
                            if obj_keys.map_or(true, |a| !a.contains(k)) {
                                refused.push(format!("{name}: {} is not a setting one object can have of its own.", titles(k)));
                                continue;
                            }
                            m.insert(k.clone(), v.wire());
                        }
                        None => {
                            m.insert(k.clone(), Value::Null);
                        }
                    }
                }
                o.insert("overrides".into(), Value::Object(m));
            }
            if let Some(ranges) = &e.ranges {
                let mut arr = Vec::new();
                for r in ranges {
                    for k in r.overrides.keys() {
                        if range_keys.map_or(true, |a| !a.contains(k)) {
                            refused.push(format!("{name}, {}: {} cannot change part-way up an object.", r.title(), titles(k)));
                        }
                    }
                    arr.push(r.wire());
                }
                o.insert("ranges".into(), Value::Array(arr));
            }
            out.push(Value::Object(o));
        }
        if !refused.is_empty() {
            return Err(HubError::Refused {
                status: 422,
                reason: "Some per-object settings cannot be sent. Nothing was sliced.".to_string(),
                fix: Some("Take them off the object, or change them in the print settings instead.".to_string()),
                rejected: refused,
                retry_after_s: None,
            }
            .to_string());
        }
        Ok((!out.is_empty()).then_some(out))
    }
}

// ------------------------------------------------------------------------------------- the slice request

/// What a slice for `model_path` (slicing plate `sent_plate`; 0 = every plate) carries: the `objects` array, or None. Checks
/// the context first, so edits made on another file or plate are gone rather than put on a different object.
pub fn for_request(state: &AppState, model_path: &str, sent_plate: i64) -> Result<Option<Vec<Value>>, String> {
    let cat = slicer_settings::kept_catalog(state);
    let titles = |k: &str| slicer_settings::title_of(cat.as_deref(), k).unwrap_or_else(|| slicer_settings::humanise(k));
    let mut h = state.slice_objects.lock().unwrap();
    h.sync(model_path, sent_plate);
    h.request(&titles)
}

/// Put the `objects` array in a request body, when there is one. No array, no key.
pub fn attach(mut body: Value, objects: Option<Vec<Value>>) -> Value {
    if let Some(o) = objects {
        body["objects"] = Value::Array(o);
    }
    body
}

// ------------------------------------------------------------------------------------- the views

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObjectsRow {
    pub title: String,
    pub subtitle: String,
    /// "2 changed", beside the row.
    pub pill: Option<String>,
}

fn row_of(h: &Held) -> ObjectsRow {
    let subtitle = match h.listing() {
        Some(l) => {
            let n = l.objects.len();
            format!("{}. Give one its own settings, or settings for a range of heights.", if n == 1 { "1 object".to_string() } else { format!("{n} objects") })
        }
        None => SUBTITLE_UNREAD.to_string(),
    };
    ObjectsRow { title: TITLE.to_string(), subtitle, pill: (h.changed_count() > 0).then(|| format!("{} changed", h.changed_count())) }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObjectLine {
    pub id: i64,
    pub name: String,
    pub summary: String,
    pub parts: Option<String>,
    pub changed: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObjectsView {
    pub title: String,
    pub objects: Vec<ObjectLine>,
    pub empty: Option<String>,
    pub footnote: String,
    pub row: ObjectsRow,
    /// "Paint on the model", offered only by a hub that says it can paint (`slice_paint.rs`).
    pub paint: Option<crate::slice_paint::PaintRow>,
}

fn objects_view(h: &Held) -> ObjectsView {
    let objects: Vec<ObjectLine> = h
        .listing()
        .map(|l| {
            l.objects
                .iter()
                .map(|o| ObjectLine {
                    id: o.id,
                    name: o.name.clone(),
                    summary: summary(h.overrides(o.id).len(), h.ranges(o.id).len()),
                    parts: (o.parts > 1).then(|| format!("{} parts", o.parts)),
                    changed: h.edits.contains_key(&o.id),
                })
                .collect()
        })
        .unwrap_or_default();
    ObjectsView {
        title: TITLE.to_string(),
        empty: objects.is_empty().then(|| NO_OBJECTS.to_string()),
        objects,
        footnote: FOOTNOTE.to_string(),
        row: row_of(h),
        paint: None,
    }
}

/// The list with the Paint entry, which lives in `slice_paint.rs`' own state (taken after the objects lock, never before).
fn with_paint(state: &AppState, h: &Held, model_path: &str, plate: i64) -> ObjectsView {
    let mut v = objects_view(h);
    let offered = h.listing().map_or(false, |l| l.paint.is_some());
    v.paint = crate::slice_paint::entry_in(state, model_path, plate, offered);
    v
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OwnLine {
    pub key: String,
    pub title: String,
    pub value_text: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RangeLine {
    /// Its place among the object's ranges, in the order shown: what the other calls name.
    pub index: usize,
    pub title: String,
    pub summary: String,
}

/// One object, or one height range of it.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObjectView {
    pub name: String,
    /// The screen's heading: the object's name, or the range's "20 to 30 mm".
    pub title: String,
    /// "For b.stl only", said in the settings editor.
    pub note: String,
    pub own_header: String,
    pub own_none: String,
    pub own_footer: Option<String>,
    pub own: Vec<OwnLine>,
    pub add_own: String,
    /// "A setting for b.stl": the settings picker's title.
    pub picker_title: String,
    /// Absent for a height range.
    pub ranges: Option<RangesBlock>,
    pub undo: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RangesBlock {
    pub header: String,
    pub none: String,
    pub footer: String,
    pub add: String,
    pub lines: Vec<RangeLine>,
}

fn own_lines(cat: Option<&slicer_settings::Catalog>, values: &BTreeMap<String, ObjVal>) -> Vec<OwnLine> {
    values
        .iter()
        .map(|(k, v)| OwnLine {
            key: k.clone(),
            title: slicer_settings::title_of(cat, k).unwrap_or_else(|| slicer_settings::humanise(k)),
            value_text: slicer_settings::show_value(cat, k, &v.wire()),
        })
        .collect()
}

fn object_view(state: &AppState, h: &Held, id: i64, range: Option<usize>) -> Option<ObjectView> {
    let o = h.object(id)?;
    let cat = slicer_settings::kept_catalog(state);
    let cat = cat.as_deref();
    match range {
        None => {
            let ranges = h.ranges(id);
            Some(ObjectView {
                name: o.name.clone(),
                title: o.name.clone(),
                note: format!("For {} only", o.name),
                own_header: OWN_HEADER.to_string(),
                own_none: OWN_NONE.to_string(),
                own_footer: Some(OWN_FOOTER.to_string()),
                own: own_lines(cat, &h.overrides(id)),
                add_own: ADD_OWN.to_string(),
                picker_title: format!("A setting for {}", o.name),
                ranges: Some(RangesBlock {
                    header: RANGES_HEADER.to_string(),
                    none: RANGES_NONE.to_string(),
                    footer: RANGES_FOOTER.to_string(),
                    add: ADD_RANGE.to_string(),
                    lines: ranges
                        .iter()
                        .enumerate()
                        .map(|(i, r)| RangeLine { index: i, title: r.title(), summary: setting_count(r.overrides.len()) })
                        .collect(),
                }),
                undo: h.edits.contains_key(&id).then(|| UNDO.to_string()),
            })
        }
        Some(i) => {
            let ranges = h.ranges(id);
            let r = ranges.get(i)?;
            Some(ObjectView {
                name: o.name.clone(),
                title: r.title(),
                note: format!("From {} on {} only", r.title(), o.name),
                own_header: r.title(),
                own_none: RANGE_NONE.to_string(),
                own_footer: None,
                own: own_lines(cat, &r.overrides),
                add_own: ADD_IN_RANGE.to_string(),
                picker_title: format!("A setting for {}", r.title()),
                ranges: None,
                undo: None,
            })
        }
    }
}

// ------------------------------------------------------------------------------------- the commands' bodies

/// The Objects screen: reads the hub's list ONCE per file and plate (a read: nothing is written), then answers from memory.
/// `plate` is the plate being sliced (0 = every plate). A different file or plate than last time clears the edits first.
pub async fn open_in(state: &AppState, model_path: &str, plate: i64) -> Result<ObjectsView, String> {
    let generation = {
        let mut h = state.slice_objects.lock().unwrap();
        h.sync(model_path, plate);
        if h.listing.is_some() {
            return Ok(with_paint(state, &h, model_path, plate));
        }
        h.generation
    };
    let (path, n) = (model_path.to_string(), plate);
    let got = with_hub(state, move |hub| {
        let path = path.clone();
        async move { hub.patient(OBJECTS_WAIT).slicer_objects(&path, (n > 0).then_some(n)).await }
    })
    .await;
    let reply = match got {
        Ok(v) => v,
        Err(e) => {
            return Err(if e.contains(hub::UNSAID_PREFIX) { HUB_TOO_OLD.to_string() } else { e });
        }
    };
    let listing = parse_listing(&reply)?;
    let mut h = state.slice_objects.lock().unwrap();
    if h.generation != generation {
        return Err("The file or the plate changed while the objects were being read. Open Objects again.".to_string());
    }
    h.listing = Some(listing);
    Ok(with_paint(state, &h, model_path, plate))
}

/// How long the hub may take to read a big project: the phone's 120 s.
pub const OBJECTS_WAIT: std::time::Duration = std::time::Duration::from_secs(120);

/// The row on the slice screen. Also where a change of file or plate is noticed: the edits for the old one are gone.
pub fn row_in(state: &AppState, model_path: &str, plate: i64) -> ObjectsRow {
    let mut h = state.slice_objects.lock().unwrap();
    h.sync(model_path, plate);
    row_of(&h)
}

pub fn view_in(state: &AppState, object_id: i64, range: Option<usize>) -> Result<ObjectView, String> {
    let h = state.slice_objects.lock().unwrap();
    object_view(state, &h, object_id, range).ok_or_else(|| "That object is not in the list any more. Go back and open Objects again.".to_string())
}

/// The settings editor's list, cut to the settings this object (or this range) may carry, with the same search, in Orca's
/// sections. A setting he has set on it shows as Changed with the print's value beside it.
pub async fn settings_view_in(
    state: &AppState,
    req: &Req,
    object_id: i64,
    range: Option<usize>,
    text: &str,
) -> Result<slicer_settings::SettingsView, String> {
    let (allowed, own) = {
        let h = state.slice_objects.lock().unwrap();
        let allowed = allowed_for(&h, range.is_some())?;
        (allowed, target_values(&h, object_id, range)?)
    };
    let (cat, _) = slicer_settings::load(state, req, false).await?;
    let edits: slicer_settings::Edits = own.into_iter().map(|(k, v)| (k, v.items)).collect();
    let q = slicer_settings::Query { text: text.to_string(), level: "all".into(), only: Some(allowed), ..Default::default() };
    Ok(cat.view(&edits, &q))
}

fn allowed_for(h: &Held, range: bool) -> Result<BTreeSet<String>, String> {
    let l = h.listing().ok_or_else(|| "Open Objects first.".to_string())?;
    let keys = if range { l.range_keys.as_ref() } else { l.object_keys.as_ref() };
    keys.cloned().ok_or_else(|| NO_LISTS.to_string())
}

fn target_values(h: &Held, id: i64, range: Option<usize>) -> Result<BTreeMap<String, ObjVal>, String> {
    if h.object(id).is_none() {
        return Err("That object is not in the list any more. Go back and open Objects again.".to_string());
    }
    match range {
        None => Ok(h.overrides(id)),
        Some(i) => h.ranges(id).get(i).map(|r| r.overrides.clone()).ok_or_else(|| "That height range is not there any more.".to_string()),
    }
}

/// What a change did: why it was not taken (or None), and the row for the slice screen.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Changed {
    pub problem: Option<String>,
    pub row: ObjectsRow,
}

fn changed(state: &AppState, problem: Option<String>) -> Changed {
    Changed { problem, row: row_of(&state.slice_objects.lock().unwrap()) }
}

/// Give one object (or one height range of it) a value for a setting. Checked against the presets in memory; nothing is sent.
pub async fn set_in(
    state: &AppState,
    req: &Req,
    object_id: i64,
    range: Option<usize>,
    key: &str,
    values: &[String],
) -> Result<Changed, String> {
    {
        let h = state.slice_objects.lock().unwrap();
        let allowed = allowed_for(&h, range.is_some())?;
        target_values(&h, object_id, range)?;
        if !allowed.contains(key) {
            let words = if range.is_some() {
                "cannot change part-way up an object, so a height range cannot carry it. Set it on the whole object instead."
            } else {
                "is not a setting one object can have of its own. Change it in the print settings instead."
            };
            let cat = slicer_settings::kept_catalog(state);
            let t = slicer_settings::title_of(cat.as_deref(), key).unwrap_or_else(|| slicer_settings::humanise(key));
            return Ok(Changed { problem: Some(format!("{t} {words}")), row: row_of(&h) });
        }
    }
    let (cat, _) = slicer_settings::load(state, req, false).await?;
    let items = match slicer_settings::check_plain(&cat, key, values) {
        Ok(items) => items,
        Err(why) => return Ok(changed(state, Some(why))),
    };
    let value = ObjVal { list: slicer_settings::is_list_key(&cat, key, &items), items };
    let mut h = state.slice_objects.lock().unwrap();
    if h.object(object_id).is_none() {
        return Err("That object is not in the list any more. Go back and open Objects again.".to_string());
    }
    match range {
        None => h.set_object_setting(object_id, key, value),
        Some(i) => h.set_range_setting(object_id, i, key, Some(value)),
    }
    Ok(Changed { problem: None, row: row_of(&h) })
}

/// Take a setting off an object (back to the print's value, or removing one the file carried) or off a height range.
pub fn clear_in(state: &AppState, object_id: i64, range: Option<usize>, key: &str) -> Changed {
    let mut h = state.slice_objects.lock().unwrap();
    match range {
        None => h.clear_object_setting(object_id, key),
        Some(i) => h.set_range_setting(object_id, i, key, None),
    }
    Changed { problem: None, row: row_of(&h) }
}

/// Add a height range. `from` and `to` are millimetres as typed (a comma is a decimal point); a refusal is the sentence.
pub fn add_range_in(state: &AppState, object_id: i64, from: &str, to: &str) -> Changed {
    let num = |s: &str| s.trim().replace(',', ".").parse::<f64>().unwrap_or(f64::NAN);
    let mut h = state.slice_objects.lock().unwrap();
    let problem = h.add_range(object_id, num(from), num(to));
    Changed { problem, row: row_of(&h) }
}

pub fn remove_range_in(state: &AppState, object_id: i64, index: usize) -> Changed {
    let mut h = state.slice_objects.lock().unwrap();
    h.remove_range(object_id, index);
    Changed { problem: None, row: row_of(&h) }
}

pub fn reset_in(state: &AppState, object_id: i64) -> Changed {
    let mut h = state.slice_objects.lock().unwrap();
    h.reset_object(object_id);
    Changed { problem: None, row: row_of(&h) }
}

#[cfg(test)]
mod tests;
