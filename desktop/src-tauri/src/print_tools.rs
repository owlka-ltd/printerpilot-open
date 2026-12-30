//! THE PRINTTOOLS CARD on a multi-tool Bambu (the H3C has nine). Read-only: what the printer reports for each tool.
//!
//! Source: `tools[]` on `GET /v1/printers/{id}` (HUB-API-EXTENSIONS §8). Absent on every other printer, and then there is
//! no card. Every field is optional, and **a temperature the printer did not report is null, never 0**: it is shown as a
//! dash, because "0°" would read as a measurement.

use serde::Serialize;
use serde_json::Value;

use crate::model::Printer;

pub const NO_READING: &str = "No reading yet";
pub const DASH: &str = "—";

/// One tool as the card draws it. Every word decided here.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrintToolRow {
    pub index: i64,
    /// "PrintTool 1": the hub's label, else index + 1.
    pub label: String,
    /// "In the head", "Docked", or None when the printer did not say.
    pub place: Option<String>,
    /// "215° / 220°", "—" where a reading is missing.
    pub temps: String,
    /// "0.4 mm hardened steel", or None.
    pub nozzle: Option<String>,
    /// The filament's colour; None draws a dashed outline (nothing reported).
    pub colour_hex: Option<String>,
    /// "TPU 2.85 mm" for the purpose tool; None otherwise.
    pub purpose: Option<String>,
    /// False: the printer's report did not name this tool, and the card says "No reading yet".
    pub reported: bool,
    pub note: Option<String>,
}

fn num(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64).filter(|f| f.is_finite())
}
fn text(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

fn deg(v: Option<f64>) -> String {
    v.map(|c| format!("{}°", c.round() as i64)).unwrap_or_else(|| DASH.to_string())
}

fn mm(v: f64) -> String {
    // 0.4 -> "0.4", 2.85 -> "2.85", 1.0 -> "1"
    let s = format!("{v:.2}");
    s.trim_end_matches('0').trim_end_matches('.').to_string()
}

/// One row, or None when the entry has no index (it could not be titled without guessing).
pub fn row_of(v: &Value) -> Option<PrintToolRow> {
    let index = v.get("index").and_then(Value::as_i64)?;
    let reported = v.get("reported").and_then(Value::as_bool).unwrap_or(false);
    let place = match v.get("mounted").and_then(Value::as_bool) {
        Some(true) => Some("In the head".to_string()),
        Some(false) => Some("Docked".to_string()),
        None => None,
    };
    let nozzle = match (num(v, "nozzle_mm"), text(v, "nozzle_type")) {
        (Some(d), Some(t)) => Some(format!("{} mm {}", mm(d), t.replace('_', " "))),
        (Some(d), None) => Some(format!("{} mm", mm(d))),
        (None, Some(t)) => Some(t.replace('_', " ")),
        (None, None) => None,
    };
    let purpose = text(v, "purpose").map(|p| match num(v, "filament_mm") {
        Some(f) => format!("{p} {} mm", mm(f)),
        None => p,
    });
    Some(PrintToolRow {
        index,
        label: text(v, "label").unwrap_or_else(|| format!("PrintTool {}", index + 1)),
        place,
        temps: format!("{} / {}", deg(num(v, "current")), deg(num(v, "target"))),
        nozzle,
        colour_hex: text(v, "colour_hex"),
        purpose,
        reported,
        note: (!reported).then(|| NO_READING.to_string()),
    })
}

/// The card's rows, in the hub's order. Empty (no card) on a printer with no `tools[]`.
pub fn rows_of(p: &Printer) -> Vec<PrintToolRow> {
    p.tools.iter().filter_map(row_of).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn printer(tools: Value) -> Printer {
        serde_json::from_value(json!({"id": "h3c", "family": "bambu", "model": "H3C", "tools": tools})).unwrap()
    }

    // MUTATION: render a null temperature as 0 (unwrap_or(0.0)) -> red.
    #[test]
    fn null_temperatures_are_a_dash_never_zero() {
        let p = printer(json!([{"index": 0, "label": "PrintTool 1", "reported": true, "mounted": true, "current": 214.6, "target": null}]));
        let r = rows_of(&p);
        assert_eq!(r[0].temps, "215° / —");
        assert_eq!(r[0].place.as_deref(), Some("In the head"));
    }

    #[test]
    fn decodes_nine_tools_from_a_printer_doc_with_every_field_optional() {
        let mut tools: Vec<Value> = (0..9)
            .map(|i| json!({"index": i, "label": format!("PrintTool {}", i + 1), "reported": false, "mounted": null,
                            "current": null, "target": null, "nozzle_mm": null, "nozzle_type": null, "colour_hex": null,
                            "filament_mm": 1.75, "purpose": null, "ams_slot": null}))
            .collect();
        tools[7] = json!({"index": 7, "label": "PrintTool 8", "filament_mm": 2.85, "purpose": "TPU", "reported": true,
                          "mounted": false, "present": true, "current": 25.0, "target": 0.0, "nozzle_mm": 0.4,
                          "nozzle_type": "hardened_steel", "colour_hex": "#FF8800", "ams_slot": {"unit": 0, "tray": 7}});
        let p = printer(json!(tools));
        let r = rows_of(&p);
        assert_eq!(r.len(), 9);
        assert_eq!(r[0].note.as_deref(), Some(NO_READING));
        assert_eq!(r[0].temps, "— / —");
        assert_eq!(r[0].colour_hex, None);
        assert_eq!(r[0].place, None);
        let tpu = &r[7];
        assert_eq!(tpu.purpose.as_deref(), Some("TPU 2.85 mm"));
        assert_eq!(tpu.place.as_deref(), Some("Docked"));
        assert_eq!(tpu.temps, "25° / 0°");
        assert_eq!(tpu.nozzle.as_deref(), Some("0.4 mm hardened steel"));
        assert_eq!(tpu.note, None);
    }

    #[test]
    fn a_printer_without_tools_has_no_card_and_a_bad_row_costs_only_itself() {
        let p: Printer = serde_json::from_value(json!({"id": "a1", "family": "bambu"})).unwrap();
        assert!(rows_of(&p).is_empty());
        let p = printer(json!([{"label": "no index"}, {"index": 1, "reported": true}]));
        let r = rows_of(&p);
        assert_eq!(r.len(), 1);
        assert_eq!(r[0].label, "PrintTool 2");
    }
}
