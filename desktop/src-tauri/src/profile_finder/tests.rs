use super::*;
use serde_json::json;

fn search() -> Value {
    json!({"query": "polymaker pla", "total": 30, "searched": {"filaments": 1240, "vendors": 63, "source": "orca"},
        "results": [
            {"name": "Polymaker PolyTerra PLA", "brand": "Polymaker", "material": "PLA", "vendor": "OrcaFilamentLibrary", "vendor_name": "Orca library",
             "profile": "Polymaker PolyTerra PLA @System", "nozzle_c": {"first_layer": 215, "other_layers": 210, "range": [190, 230]},
             "bed_c": {"Textured PEI Plate": {"first_layer": 60, "other_layers": 55}}, "density_g_cm3": 1.31, "diameter_mm": 1.75,
             "compatible": true, "importable": true, "made_for": [], "variants": 4, "also_in": ["BBL"], "notes": [], "score": 9},
            {"name": "Odd PLA", "profile": "Odd PLA @BBL A1", "compatible": false, "importable": false,
             "notes": ["The slicer has no PLA profile for this printer, so it cannot be imported."]}]})
}

/// The hit's facts in words, one row per filament, and no Import where the hub says it cannot be imported.
/// MUTANT: ignore `importable`, or drop the bed or nozzle lines.
#[test]
fn hits_carry_their_facts_and_only_importable_ones_offer_import() {
    let v = search_view(&search());
    assert_eq!(v.found, "30 found among 1240 filaments from 63 vendors, the best 2 shown");
    let a = &v.results[0];
    assert_eq!(a.subtitle, "Polymaker \u{00B7} PLA \u{00B7} from Orca library");
    assert_eq!(a.nozzle.as_deref(), Some("Nozzle 210 \u{00B0}C (first layer 215 \u{00B0}C), range 190\u{2013}230 \u{00B0}C"));
    assert_eq!(a.bed, vec!["Bed, Textured PEI Plate: 55 \u{00B0}C (first layer 60 \u{00B0}C)".to_string()]);
    assert_eq!(a.material_facts.as_deref(), Some("Density 1.31 g/cm\u{00B3}, 1.75 mm"));
    assert_eq!(a.fits, Some(true));
    assert!(a.can_import);
    assert_eq!(a.also.as_deref(), Some("Also shipped by BBL \u{00B7} 4 variants"));
    assert!(!v.results[1].can_import);
    assert_eq!(v.results[1].fit.as_deref(), Some("Made for other printers: importing adapts it to this one."));
    assert!(search_view(&json!({"query": "zzz", "total": 0, "results": []})).empty.unwrap().contains("zzz"));
}

/// The import's answer: copied, adapted WITH the reason, kept with the reason, every note. MUTANT: drop `why` or the notes.
#[test]
fn an_import_shows_what_was_copied_adapted_and_kept() {
    let m = imported(
        &json!({"preset": {"name": "Polymaker PolyTerra PLA"}, "created": true, "parent": {"name": "Generic PLA @U1", "matched": "generic"},
            "copied": [{"key": "nozzle_temperature", "label": "Nozzle temperature", "value": ["210"]}],
            "adapted": [{"key": "cool_plate_temp", "label": "Cool plate temperature", "value": ["50"], "why": "was 35; the bed is never under 50 C"}],
            "kept": [{"key": "pressure_advance", "label": "Pressure advance", "value": ["0.04"], "why": "tuned to this printer's extruder"}],
            "notes": ["Cool Plate raised from 35 to 50 C."]}),
        "Snapmaker U1",
    );
    assert_eq!(m.title, "Added to My presets");
    assert_eq!(m.copied, vec!["Nozzle temperature: 210".to_string()]);
    assert_eq!(m.adapted, vec!["Cool plate temperature: 50 (was 35; the bed is never under 50 C)".to_string()]);
    assert_eq!(m.kept, vec!["Pressure advance: 0.04 (tuned to this printer's extruder)".to_string()]);
    assert_eq!(m.notes.len(), 1);
    assert!(m.based_on.unwrap().contains("Generic PLA @U1"));
    assert!(m.where_text.contains("Snapmaker U1"));
}
