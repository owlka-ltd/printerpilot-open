//! The view builder (pages, groups, units, choice names, changed marks, search) and the bodies. The hub's answers are its own,
//! made by its routes in `desktop/scripts/make-slicer-settings-fixture.py`, so nothing is checked against the author's picture
//! of the wire.
//!
//! MUTANT notes are written above the test they cover: break the guarded line, watch the test go red, restore it.

use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/slicer_settings_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn schema() -> WireSchema {
    serde_json::from_value(wire()["schema"].clone()).expect("the hub's own schema decodes")
}

fn preset() -> WirePreset {
    serde_json::from_value(wire()["preset"].clone()).expect("the hub's own preset decodes")
}

fn catalog() -> Catalog {
    Catalog::new(&schema(), Ok(&preset()))
}

fn edits(pairs: &[(&str, &[&str])]) -> Edits {
    pairs.iter().map(|(k, v)| (k.to_string(), v.iter().map(|s| s.to_string()).collect())).collect()
}

fn q(text: &str) -> Query {
    Query { text: text.to_string(), ..Default::default() }
}

/// Every row on every page, found by opening each page in turn.
fn all_rows(cat: &Catalog, e: &Edits) -> Vec<RowView> {
    let index = cat.view(e, &Query::default());
    let mut out = Vec::new();
    for s in &index.sections {
        let v = cat.view(e, &Query { open: Some(s.id.clone()), ..Default::default() });
        for sec in v.sections.iter().filter(|x| x.id == s.id) {
            for g in &sec.groups {
                out.extend(g.rows.clone());
            }
        }
    }
    out
}

fn row(cat: &Catalog, e: &Edits, key: &str) -> RowView {
    all_rows(cat, e).into_iter().find(|r| r.key == key).unwrap_or_else(|| panic!("{key} is on no page"))
}

// ------------------------------------------------------------------------------------- pages and groups

/// MUTANT: sort the sections by title instead of by where Orca's dialog puts them -> "Print: Other" would come first.
#[test]
fn pages_come_in_the_order_orcas_own_dialog_puts_them() {
    let cat = catalog();
    let v = cat.view(&Edits::new(), &Query::default());
    let paged: Vec<&SectionView> = v.sections.iter().filter(|s| !s.id.starts_with("other.")).collect();
    assert!(paged.len() >= 5, "the fixture spans several pages: {:?}", v.sections.iter().map(|s| &s.id).collect::<Vec<_>>());
    // The first setting of Orca's dialog is the layer height, on the Quality page.
    assert_eq!(paged[0].id, "process.quality");
    assert_eq!(paged[0].title, "Print: Quality");
    // The hub's `ui_order` is the order: each page sits where its first setting does.
    let first_order = |id: &str| {
        schema()
            .keys
            .values()
            .filter(|d| d.page.as_deref() == Some(id))
            .filter_map(|d| d.ui_order)
            .min()
            .unwrap()
    };
    let orders: Vec<i64> = paged.iter().map(|s| first_order(&s.id)).collect();
    let mut sorted = orders.clone();
    sorted.sort();
    assert_eq!(orders, sorted, "pages are in Orca's dialog order");
    // Settings Orca's dialog places nowhere come after every page, "Other" last.
    let ids: Vec<&str> = v.sections.iter().map(|s| s.id.as_str()).collect();
    let first_other = ids.iter().position(|i| i.starts_with("other.")).expect("print_time has no page");
    assert!(ids[first_other..].iter().all(|i| i.starts_with("other.")), "{ids:?}");
}

#[test]
fn an_open_page_shows_orcas_groups_in_orcas_order_with_the_hubs_titles() {
    let cat = catalog();
    let v = cat.view(&Edits::new(), &Query { open: Some("process.quality".into()), ..Default::default() });
    let sec = v.sections.iter().find(|s| s.id == "process.quality").unwrap();
    assert!(sec.open);
    let titles: Vec<&str> = sec.groups.iter().map(|g| g.title.as_str()).collect();
    assert_eq!(titles.first(), Some(&"Layer height"), "{titles:?}");
    assert!(titles.contains(&"Seam"), "{titles:?}");
    let pos = |t: &str| titles.iter().position(|x| *x == t).unwrap();
    assert!(pos("Layer height") < pos("Seam"), "ui_order 0 comes before ui_order 11: {titles:?}");
    // Only the open page draws its rows; the others are an index line with a count.
    for other in v.sections.iter().filter(|s| s.id != "process.quality") {
        assert!(!other.open && other.groups.is_empty(), "{} drew rows unasked", other.id);
        assert!(other.count > 0);
    }
}

// ------------------------------------------------------------------------------------- words: units, choice names

/// MUTANT: show the raw enum value instead of its name -> "tree(auto)" and "auto_brim" on screen.
#[test]
fn a_choice_reads_as_its_name_and_a_number_carries_its_unit() {
    let cat = catalog();
    let none = Edits::new();
    assert_eq!(row(&cat, &none, "layer_height").value_text, "0.20 mm", "the unit comes from the hub's `unit`");
    assert_eq!(row(&cat, &none, "sparse_infill_density").value_text, "15%");
    assert_eq!(row(&cat, &none, "wall_loops").value_text, "2", "a whole number with no unit has none");
    assert_eq!(row(&cat, &none, "nozzle_diameter").value_text, "0.4 mm", "per-extruder value, unit once");
    // Choices: the preset says nothing about these, so Orca's own value is shown, in the hub's words for it. Brim is the
    // one the hub sets at slice time (no brim unless he asks), so that is what is shown, with the preset's own value
    // beside it (real-maker check). MUTATION: drop SLICE_TIME_DEFAULTS -> "Automatic" -> red.
    let brim = row(&cat, &none, "brim_type");
    assert_eq!(brim.value_text, "No brim");
    assert!(brim.preset_text.as_deref().unwrap_or("").contains("Automatic (only where needed)"), "{:?}", brim.preset_text);
    assert_eq!(row(&cat, &none, "support_type").value_text, "Tree, placed automatically");
    assert_eq!(row(&cat, &none, "seam_position").value_text, "Aligned");
    assert_eq!(row(&cat, &none, "enable_support").value_text, "Off", "a switch reads On or Off, never 0 or 1");
    assert_eq!(row(&cat, &none, "ironing_type").value_text, "Off");
}

#[test]
fn the_title_is_the_hubs_label_and_the_key_is_the_fallback() {
    let cat = catalog();
    assert_eq!(row(&cat, &Edits::new(), "wall_loops").title, "Wall count");
    // A setting the hub sends no label for reads as its key's own words, not as a blank.
    let mut s = schema();
    s.keys.get_mut("wall_loops").unwrap().label = None;
    let cat = Catalog::new(&s, Ok(&preset()));
    assert_eq!(row(&cat, &Edits::new(), "wall_loops").title, "Wall loops");
}

#[test]
fn every_setting_is_reachable_and_nothing_is_curated_out() {
    let cat = catalog();
    let rows = all_rows(&cat, &Edits::new());
    // The schema's keys, plus the preset keys the schema has no definition for (shown view-only), each exactly once.
    let mut keys: Vec<String> = rows.iter().map(|r| r.key.clone()).collect();
    keys.sort();
    let n = keys.len();
    keys.dedup();
    assert_eq!(keys.len(), n, "a setting appears twice");
    for k in schema().keys.keys() {
        assert!(keys.contains(k), "{k} is in the hub's list and on no page");
    }
}

// ------------------------------------------------------------------------------------- what can be changed

#[test]
fn a_setting_that_is_not_a_print_setting_says_what_it_is_and_has_no_control() {
    let cat = catalog();
    let r = row(&cat, &Edits::new(), "print_time");
    assert!(r.control.is_none());
    assert!(r.view_only.as_deref().unwrap().starts_with("This is something OrcaSlicer works out"), "{:?}", r.view_only);
    let r = row(&cat, &Edits::new(), "printhost_apikey");
    assert!(r.control.is_none());
    assert!(r.view_only.as_deref().unwrap().contains("not shown here and not changed here"), "{:?}", r.view_only);
}

/// MUTANT: drop the `hides_value` check in `display` -> a printer's sign-in is drawn in plain text.
#[test]
fn a_printers_sign_in_is_never_drawn_even_when_a_preset_holds_one() {
    let mut p = preset();
    p.values.insert("printhost_apikey".into(), json!("s3cret-key-123"));
    let cat = Catalog::new(&schema(), Ok(&p));
    let r = row(&cat, &Edits::new(), "printhost_apikey");
    assert_eq!(r.value_text, WITHHELD);
    let all = serde_json::to_string(&cat.view(&Edits::new(), &q("api key"))).unwrap();
    assert!(!all.contains("s3cret-key-123"), "the value reached the view: {all}");
}

#[test]
fn a_setting_the_presets_hold_that_the_hub_does_not_define_is_listed_view_only() {
    let mut p = preset();
    p.values.insert("maker_special_thing".into(), json!("on"));
    let cat = Catalog::new(&schema(), Ok(&p));
    let r = row(&cat, &Edits::new(), "maker_special_thing");
    assert_eq!(r.value_text, "on");
    assert!(r.control.is_none() && r.view_only.is_some());
    assert!(cat.view(&Edits::new(), &Query::default()).summary.contains("1 setting in your presets isn't in the hub's settings list"));
}

#[test]
fn a_setting_orca_does_not_define_is_view_only_and_says_changing_it_would_do_nothing() {
    let mut p = preset();
    p.unrecognised = vec!["wall_loops".into()];
    let cat = Catalog::new(&schema(), Ok(&p));
    let r = row(&cat, &Edits::new(), "wall_loops");
    assert!(r.control.is_none());
    assert!(r.view_only.as_deref().unwrap().contains("changing it would do nothing"));
}

/// The hub could not ask Orca what it uses for the settings the presets leave alone: those settings that have a scope are
/// still editable (the runner writes them to the right file), and the banner says what the hub could not do.
#[test]
fn when_orca_could_not_be_asked_for_its_defaults_the_banner_says_so_in_the_hubs_words() {
    let mut p = preset();
    p.defaults = None;
    p.defaults_error = Some("OrcaSlicer did not finish the check run.".into());
    let cat = Catalog::new(&schema(), Ok(&p));
    let v = cat.view(&Edits::new(), &Query::default());
    assert_eq!(v.banners.len(), 1);
    assert_eq!(v.banners[0].tone, "warn");
    assert!(v.banners[0].text.ends_with("OrcaSlicer did not finish the check run."), "{}", v.banners[0].text);
    // seam_position is in no preset and has a scope: still editable, with no value to start from.
    let r = row(&cat, &Edits::new(), "seam_position");
    assert_eq!(r.value_text, "No value to show");
    let c = r.control.expect("editable");
    assert!(c.no_value_note.as_deref().unwrap().contains("so nothing is being set"), "{:?}", c.no_value_note);
    // brim_type is set by the hub at slice time whatever the presets hold: that is shown, never "nothing is being set".
    let r = row(&cat, &Edits::new(), "brim_type");
    assert_eq!(r.value_text, "No brim");
    assert!(r.control.expect("editable").no_value_note.is_none());
}

#[test]
fn when_the_hub_cannot_say_what_the_presets_hold_nothing_is_editable_and_it_says_why() {
    let cat = Catalog::new(&schema(), Err("The hub could not read Orca's profiles.".into()));
    let v = cat.view(&Edits::new(), &Query::default());
    assert_eq!(v.banners[0].tone, "bad");
    assert!(v.banners[0].text.starts_with("Couldn't read what your presets hold, so settings are view-only for now."));
    assert!(all_rows(&cat, &Edits::new()).iter().all(|r| r.control.is_none()), "an edit was offered with no values to compare");
    assert!(!cat.reports_values);
}

// ------------------------------------------------------------------------------------- controls

#[test]
fn each_kind_of_setting_gets_the_control_that_fits_it() {
    let cat = catalog();
    let none = Edits::new();
    let c = row(&cat, &none, "enable_support").control.unwrap();
    assert_eq!((c.kind.as_str(), c.values.as_slice()), ("switch", &["0".to_string()][..]));
    let c = row(&cat, &none, "brim_type").control.unwrap();
    assert_eq!(c.kind, "choice");
    assert_eq!(c.values, ["no_brim"], "the control starts at what the slice uses (the hub's no-brim)");
    assert_eq!(c.choices.iter().find(|x| x.value == "no_brim").unwrap().name, "No brim", "names come from the hub");
    assert_eq!(c.choices.len(), 7);
    let c = row(&cat, &none, "layer_height").control.unwrap();
    assert_eq!((c.kind.as_str(), c.unit.as_deref()), ("number", Some("mm")));
    assert_eq!(c.range_note.as_deref(), Some("At least 0 mm"));
    let c = row(&cat, &none, "sparse_infill_density").control.unwrap();
    assert_eq!((c.unit.as_deref(), c.range_note.as_deref()), (Some("%"), Some("Between 0 and 100%")));
    let c = row(&cat, &none, "machine_start_gcode").control.unwrap();
    assert_eq!((c.kind.as_str(), c.multiline), ("text", true));
    let c = row(&cat, &none, "printable_area").control.unwrap();
    assert_eq!(c.kind, "text");
    assert!(c.hint.as_deref().unwrap().starts_with("A point is two numbers"), "{:?}", c.hint);
}

#[test]
fn a_choice_the_preset_holds_but_orca_no_longer_lists_is_kept_so_the_menu_is_never_blank() {
    let mut p = preset();
    p.values.insert("wall_generator".into(), json!("legacy-thing"));
    let cat = Catalog::new(&schema(), Ok(&p));
    let c = row(&cat, &Edits::new(), "wall_generator").control.unwrap();
    assert_eq!(c.choices[0].value, "legacy-thing");
}

// ------------------------------------------------------------------------------------- changed marks

/// MUTANT: compare as text instead of as numbers -> "0.2" for "0.20" is marked changed.
#[test]
fn a_value_equal_to_the_preset_is_not_a_change_and_one_that_differs_is_marked_with_what_it_was() {
    let cat = catalog();
    // "0.2" is the preset's "0.20": removing the change, not storing it.
    let e = set_edit(&cat, &Edits::new(), "layer_height", &["0.2".into()]).unwrap();
    assert!(e.is_empty(), "{e:?}");
    // "15" for "15%" is the same number.
    assert!(set_edit(&cat, &Edits::new(), "sparse_infill_density", &["15".into()]).unwrap().is_empty());
    let e = set_edit(&cat, &Edits::new(), "wall_loops", &["4".into()]).unwrap();
    assert_eq!(e, edits(&[("wall_loops", &["4"])]));
    let r = row(&cat, &e, "wall_loops");
    assert!(r.changed);
    assert_eq!((r.value_text.as_str(), r.was.as_deref()), ("4", Some("2")));
    assert!(!row(&cat, &e, "layer_height").changed);
    // Setting it back to the preset's value removes the mark.
    let back = set_edit(&cat, &e, "wall_loops", &["2".into()]).unwrap();
    assert!(back.is_empty());
}

#[test]
fn a_percent_is_stored_the_way_orcas_own_files_write_it() {
    let cat = catalog();
    let e = set_edit(&cat, &Edits::new(), "sparse_infill_density", &[" 40 ".into()]).unwrap();
    assert_eq!(e["sparse_infill_density"], ["40%"]);
}

#[test]
fn the_view_counts_the_changes_per_page_and_in_all() {
    let cat = catalog();
    let e = edits(&[("wall_loops", &["4"]), ("sparse_infill_density", &["40%"]), ("layer_height", &["0.28"])]);
    let v = cat.view(&e, &Query::default());
    assert_eq!(v.changed_count, 3);
    assert_eq!(v.changed_text, "3 changed from the preset.");
    assert_eq!(v.sections.iter().find(|s| s.id == "process.strength").unwrap().changed, 2);
    assert_eq!(v.sections.iter().find(|s| s.id == "process.quality").unwrap().changed, 1);
    assert_eq!(cat.view(&Edits::new(), &Query::default()).changed_text, "Nothing changed from the preset.");
}

#[test]
fn a_change_the_presets_no_longer_hold_is_dropped_and_said_not_silently_kept() {
    let cat = catalog();
    let e = edits(&[("wall_loops", &["4"]), ("print_time", &["5"]), ("no_such_setting", &["1"])]);
    let v = cat.view(&e, &Query::default());
    assert_eq!(v.edits, edits(&[("wall_loops", &["4"])]));
    let note = v.dropped.unwrap();
    assert!(note.contains("No such setting") || note.contains("no_such_setting"), "{note}");
    assert!(note.contains("Print time") && note.contains("were dropped"), "{note}");
}

// ------------------------------------------------------------------------------------- refusing bad values

#[test]
fn a_value_orca_would_refuse_is_not_taken_and_the_sentence_names_the_limit() {
    let cat = catalog();
    let none = Edits::new();
    let why = |k: &str, v: &str| set_edit(&cat, &none, k, &[v.into()]).unwrap_err();
    assert_eq!(why("wall_loops", "abc"), "Enter a whole number.");
    assert_eq!(why("wall_loops", "2.5"), "Enter a whole number.");
    assert_eq!(why("wall_loops", "-1"), "Wall count must be at least 0.");
    assert_eq!(why("wall_loops", "5000"), "Wall count can be at most 1000.");
    assert_eq!(why("sparse_infill_density", "150"), "Infill density can be at most 100%.");
    assert_eq!(why("sparse_infill_density", "lots"), "Enter a percentage, such as 15%.");
    assert_eq!(why("layer_height", "-0.1"), "Layer height must be at least 0 mm.");
    assert_eq!(why("layer_height", "thin"), "Enter a number.");
    assert_eq!(why("brim_type", "enormous"), "Choose one of the options Orca offers.");
    assert_eq!(why("enable_support", "maybe"), "Choose on or off.");
    assert_eq!(why("printable_area", "wide"), "Enter a point as two numbers, like 120x0.");
}

#[test]
fn a_refused_value_leaves_the_changes_as_they_were() {
    let cat = catalog();
    let e = edits(&[("wall_loops", &["4"])]);
    assert!(set_edit(&cat, &e, "wall_loops", &["x".into()]).is_err());
    assert_eq!(e, edits(&[("wall_loops", &["4"])]), "set_edit works on a copy");
}

#[test]
fn a_setting_that_cannot_be_changed_is_refused_with_its_reason_not_stored() {
    let cat = catalog();
    let why = set_edit(&cat, &Edits::new(), "print_time", &["1".into()]).unwrap_err();
    assert!(why.starts_with("This is something OrcaSlicer works out"), "{why}");
    assert!(set_edit(&cat, &Edits::new(), "not_a_key", &["1".into()]).unwrap_err().contains("does not list"));
}

#[test]
fn a_point_is_checked_and_kept_in_the_shape_it_arrived_in() {
    let cat = catalog();
    let e = set_edit(&cat, &Edits::new(), "printable_area", &["10x20".into(), "300x20".into()]).unwrap();
    assert_eq!(e["printable_area"], ["10x20", "300x20"]);
    assert_eq!(Point::parse("3,3").unwrap().sep, ',');
    assert!(Point::parse("3x").is_none());
}

// ------------------------------------------------------------------------------------- search

/// MUTANT: search only the title -> "gyroid" (a choice) and "sparse_infill_density" (a key) find nothing.
#[test]
fn search_finds_a_setting_by_its_name_its_key_or_the_name_of_one_of_its_choices() {
    let cat = catalog();
    let keys = |text: &str| -> Vec<String> {
        cat.view(&Edits::new(), &q(text)).sections.iter().flat_map(|s| s.groups.iter().flat_map(|g| g.rows.iter().map(|r| r.key.clone()))).collect()
    };
    assert_eq!(keys("wall count"), ["wall_loops"]);
    assert_eq!(keys("sparse_infill_density"), ["sparse_infill_density"], "a key pasted from a forum post");
    assert!(keys("gyroid").contains(&"sparse_infill_pattern".to_string()), "a choice's name");
    assert!(keys("Tree, placed").contains(&"support_type".to_string()));
    // Every word must match somewhere.
    assert!(keys("wall nonsense").is_empty());
    // The name a person reads ranks before a match in the description.
    let infill = keys("infill");
    assert!(infill.iter().position(|k| k == "sparse_infill_density").unwrap() < infill.iter().position(|k| k == "ironing_type").unwrap_or(usize::MAX));
    let v = cat.view(&Edits::new(), &q("wall nonsense"));
    assert_eq!(v.empty.as_deref(), Some("No setting matches that."));
    assert!(v.match_text.unwrap().starts_with("0 of "));
}

#[test]
fn only_what_i_changed_lists_the_changes_and_says_so_when_there_are_none() {
    let cat = catalog();
    let changed = Query { changed_only: true, ..Default::default() };
    let v = cat.view(&Edits::new(), &changed);
    assert_eq!(v.empty.as_deref(), Some("You haven't changed anything. Every setting is as the preset has it."));
    let v = cat.view(&edits(&[("wall_loops", &["4"])]), &changed);
    let keys: Vec<&str> = v.sections.iter().flat_map(|s| s.groups.iter().flat_map(|g| g.rows.iter().map(|r| r.key.as_str()))).collect();
    assert_eq!(keys, ["wall_loops"]);
}

#[test]
fn the_level_filter_and_only_what_i_can_change_narrow_the_list() {
    let cat = catalog();
    let simple = cat.view(&Edits::new(), &Query { level: "simple".into(), ..Default::default() });
    let rows: Vec<RowView> = simple.sections.iter().flat_map(|s| s.groups.iter().flat_map(|g| g.rows.clone())).collect();
    assert!(!rows.is_empty() && rows.iter().all(|r| r.level.as_deref() == Some("Simple")), "{:?}", rows.iter().map(|r| &r.key).collect::<Vec<_>>());
    let editable = cat.view(&Edits::new(), &Query { editable_only: true, ..Default::default() });
    assert!(editable.sections.iter().flat_map(|s| s.groups.iter().flat_map(|g| g.rows.iter())).all(|r| r.control.is_some()));
}

#[test]
fn a_search_with_hundreds_of_matches_shows_the_first_two_hundred_and_says_so() {
    let mut s = schema();
    for i in 0..250 {
        let mut d = WireDef { type_: "coInt".into(), label: Some(format!("Bulk setting {i}")), ..Default::default() };
        d.settable = true;
        s.keys.insert(format!("bulk_{i:03}"), d);
    }
    let cat = Catalog::new(&s, Ok(&preset()));
    let v = cat.view(&Edits::new(), &q("bulk"));
    let n: usize = v.sections.iter().flat_map(|s| s.groups.iter()).map(|g| g.rows.len()).sum();
    assert_eq!(n, 200);
    assert!(v.truncated.unwrap().starts_with("Showing the first 200 of 250."));
}

// ------------------------------------------------------------------------------------- the basics

#[test]
fn the_summary_shows_the_six_basics_with_what_was_changed() {
    let cat = catalog();
    let v = cat.view(&edits(&[("brim_type", &["outer_only"])]), &Query::default());
    let labels: Vec<&str> = v.highlights.iter().map(|h| h.label.as_str()).collect();
    assert_eq!(labels, ["Nozzle", "Layer height", "Walls", "Infill", "Supports", "Brim"]);
    let brim = v.highlights.iter().find(|h| h.key == "brim_type").unwrap();
    assert!(brim.changed);
    assert_eq!((brim.value.as_str(), brim.was.as_deref()), ("Outside only", Some("No brim")), "was = what the slice would have used");
    let nozzle = v.highlights.iter().find(|h| h.key == "nozzle_diameter").unwrap();
    assert_eq!(nozzle.value, "0.4 mm");
    assert!(!nozzle.changed && nozzle.was.is_none());
}

// ------------------------------------------------------------------------------------- bodies

/// MUTANT: send `overrides: {}` when nothing changed -> the plain slice stops being byte for byte the plain slice.
#[test]
fn a_slice_body_is_the_plain_body_plus_only_the_changes() {
    let cat = catalog();
    let plain = hub::slice_body("/m.stl", "acme-a1", Some("Acme"), "M", "P", "F");
    let none = slice_body("/m.stl", "acme-a1", Some("Acme"), "M", "P", "F", &Map::new());
    assert_eq!(none, plain, "no changes -> no overrides key at all");
    let o = checked_overrides(&cat, &edits(&[("wall_loops", &["4"]), ("brim_type", &["outer_only"]), ("nozzle_diameter", &["0.6"])])).unwrap();
    let b = slice_body("/m.stl", "acme-a1", Some("Acme"), "M", "P", "F", &o);
    let mut keys: Vec<&str> = b.as_object().unwrap().keys().map(String::as_str).collect();
    keys.sort();
    assert_eq!(keys, ["filament", "machine", "model_path", "overrides", "printer", "process", "vendor"], "no proposals, locks or request");
    assert_eq!(b["overrides"], json!({"wall_loops": "4", "brim_type": "outer_only", "nozzle_diameter": ["0.6"]}));
}

#[test]
fn a_per_extruder_setting_goes_as_a_list_and_a_plain_one_as_a_string() {
    let cat = catalog();
    let o = overrides_of(&cat, &edits(&[("nozzle_diameter", &["0.6"]), ("wall_loops", &["3"])]));
    assert_eq!(o["nozzle_diameter"], json!(["0.6"]));
    assert_eq!(o["wall_loops"], json!("3"));
}

#[test]
fn a_click_is_refused_in_words_when_a_change_no_longer_fits_and_nothing_is_dropped_silently() {
    let cat = catalog();
    let e = checked_overrides(&cat, &edits(&[("wall_loops", &["4"]), ("print_time", &["5"])])).unwrap_err();
    assert_eq!(e, "Print time no longer fit the presets you chose. Open All settings to look at them again.");
}

#[test]
fn the_save_bodies_carry_the_name_the_printer_the_presets_and_the_changes() {
    let o: Map<String, Value> = json!({"wall_loops": "5"}).as_object().unwrap().clone();
    let b = my_preset_body("Strong walls", "acme-a1", Some("Acme"), "M", "P", "F", &o);
    assert_eq!(b, json!({"name": "Strong walls", "printer": "acme-a1", "vendor": "Acme", "machine": "M", "process": "P", "filament": "F", "overrides": {"wall_loops": "5"}}));
    // The body the fixture's real create used has exactly these keys.
    let used = wire()["my_create_body"].as_object().unwrap().keys().cloned().collect::<std::collections::BTreeSet<_>>();
    let mine = b.as_object().unwrap().keys().cloned().collect::<std::collections::BTreeSet<_>>();
    assert_eq!(mine, used, "the body the hub accepted in the fixture");
    let u = my_preset_update_body(None, "M", "P", "F", &o);
    assert_eq!(u, json!({"machine": "M", "process": "P", "filament": "F", "overrides": {"wall_loops": "5"}}), "an update never renames");
}

#[test]
fn a_preset_name_is_tidied_and_a_blank_one_is_refused_before_anything_is_sent() {
    assert_eq!(clean_name("  Alex   PETG  strong ").unwrap(), "Alex PETG strong");
    assert!(clean_name("   ").unwrap_err().starts_with("Give the preset a name"));
    assert!(clean_name(&"x".repeat(61)).unwrap_err().contains("longer than 60"));
    assert!(clean_name(&"x".repeat(60)).is_ok());
}

// ------------------------------------------------------------------------------------- saved presets

#[test]
fn the_saved_presets_list_reads_the_hubs_own_answer() {
    let v = saved_view(&wire()["my_list"]["body"]);
    assert_eq!(v.presets.len(), 1);
    assert_eq!((v.presets[0].name.as_str(), v.presets[0].summary.as_str()), ("Strong walls", "1 setting changed"));
    assert!(saved_view(&json!({"presets": []})).presets.is_empty());
}

#[test]
fn choosing_a_saved_preset_returns_what_it_was_made_on_and_its_changes() {
    let w = wire();
    let id = w["my_created"]["body"]["id"].as_str().unwrap();
    let u = use_saved(&w["my_list"]["body"], id, &w["presets"]).unwrap();
    assert_eq!(u.name, "Strong walls");
    assert_eq!(u.picks.machine.as_deref(), Some("Acme A1 (0.4 nozzle)"));
    assert_eq!(u.picks.process.as_deref(), Some("0.20mm Standard @Acme A1 (0.4 nozzle)"));
    assert_eq!(u.picks.filament.as_deref(), Some("Acme PLA"));
    assert_eq!(u.picks.changed, Some(slicing::Changed::Process), "a machine change must not swap his saved print profile");
    assert_eq!(u.edits, edits(&[("wall_loops", &["6"])]));
    assert!(u.notes.is_empty());
}

#[test]
fn a_profile_the_hub_no_longer_has_is_said_and_left_out_not_sent() {
    let w = wire();
    let id = w["my_created"]["body"]["id"].as_str().unwrap();
    let mut lists = w["presets"].clone();
    lists["process"] = json!([]);
    let u = use_saved(&w["my_list"]["body"], id, &lists).unwrap();
    assert_eq!(u.picks.process, None);
    assert_eq!(u.notes, ["The print profile it was made on (0.20mm Standard @Acme A1 (0.4 nozzle)) is no longer there, so yours was left as it is."]);
    assert_eq!(use_saved(&w["my_list"]["body"], "nope", &lists).unwrap_err(), "That preset is not there any more. Choose another.");
}

// ------------------------------------------------------------------------------------- a change Orca did not use

#[test]
fn a_change_orca_did_not_use_is_said_with_what_was_asked_and_what_it_used() {
    let cat = catalog();
    let job = json!({"result": {"override_effects": {
        "wall_loops": {"requested": "4", "resolved": "2", "applied": false, "preset": "process"},
        "brim_type": {"requested": "outer_only", "resolved": "outer_only", "applied": true},
        "sparse_infill_density": {"requested": "40%", "resolved": "15%", "applied": false},
        "printhost_apikey": {"requested": "abc", "resolved": "def", "applied": false},
    }}});
    let s = unapplied_sentences(Some(&cat), &job);
    // Sorted by key; the applied one is not mentioned.
    assert_eq!(
        s,
        vec![
            "Orca did not use your change to Print host API key. Its value isn't shown here because it is a printer connection detail.".to_string(),
            "Orca did not use your change to Infill density: you asked for 40% and it used 15%.".to_string(),
            "Orca did not use your change to Wall count: you asked for 4 and it used 2.".to_string(),
        ]
    );
    assert!(unapplied_sentences(Some(&cat), &json!({"result": {}})).is_empty());
}

/// MUTANT: add `"printer"` or `"overrides"` to `rename_body` -> a rename would rewrite what the preset holds; this goes red.
#[test]
fn a_rename_body_is_the_name_alone_and_the_names_are_the_phones() {
    assert_eq!(rename_body("PETG strong"), json!({"name": "PETG strong"}));
    assert_eq!(rename_name("  PETG \t strong ").unwrap(), "PETG strong");
    assert_eq!(rename_name(" \n").unwrap_err(), "Give the preset a name.");
    assert!(rename_name(&"x".repeat(60)).is_ok());
    assert_eq!(rename_name(&"x".repeat(61)).unwrap_err(), "Keep the name to 60 characters or fewer.");
}

/// MUTANT: change a word in `saved_delete_confirm` -> red. These are `MyPresetsView.swift`'s own words.
#[test]
fn the_delete_question_is_the_phones_and_every_saved_row_carries_it() {
    let c = saved_delete_confirm("PETG strong");
    assert_eq!(c.title, "Delete \u{201C}PETG strong\u{201D}?");
    assert_eq!(c.body, "It is removed from your Mac. The settings on screen stay as they are.");
    assert_eq!((c.yes.as_str(), c.no.as_str()), ("Delete preset", "Keep it"));
    let v = saved_view(&json!({"presets": [{"id": "a", "name": "PETG strong", "overrides": {}}]}));
    assert_eq!(v.presets[0].delete_confirm, c);
    assert_eq!(v.words.rename_title, "Rename preset");
    assert_eq!((v.words.rename_yes.as_str(), v.words.rename_no.as_str()), ("Rename", "Cancel"));
}
