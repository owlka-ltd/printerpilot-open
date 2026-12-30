use super::*;
use serde_json::json;

fn check(matches: Value) -> Value {
    json!({"orca_version_check": {"installed": "2.5.0", "settings_for": "2.4.2", "matches": matches,
        "message": "This Mac has OrcaSlicer 2.5.0 installed, but PrinterPilot's settings list is for OrcaSlicer 2.4.2.", "fix": "Install 2.4.2."}})
}

/// MUTANT: treat `matches: null` as blocking, or `false` as not blocking, or show anything for `true`.
#[test]
fn only_a_mismatch_blocks_could_not_tell_is_quiet_and_a_match_is_silent() {
    let no = status(&check(json!(false))).version.unwrap();
    assert!(no.blocks);
    assert_eq!(no.title, MISMATCH_TITLE);
    assert!(no.message.starts_with("This Mac has OrcaSlicer 2.5.0"));
    assert_eq!(no.fix.as_deref(), Some("Install 2.4.2."));
    let unknown = status(&check(Value::Null)).version.unwrap();
    assert!(!unknown.blocks);
    assert_eq!(unknown.title, UNKNOWN_TITLE);
    assert!(status(&check(json!(true))).version.is_none());
    // A hub too old to send the check: nothing at all.
    assert_eq!(status(&json!({"current": {}})), OrcaStatus::nothing());
}

/// A mismatch the hub sent without a sentence still names both versions, rather than an empty banner.
#[test]
fn a_mismatch_without_a_sentence_still_names_both_versions() {
    let v = status(&json!({"orca_version_check": {"installed": "2.5.0", "settings_for": "2.4.2", "matches": false, "message": "", "fix": ""}}));
    let n = v.version.unwrap();
    assert!(n.message.contains("2.5.0") && n.message.contains("2.4.2"), "{}", n.message);
    assert!(n.fix.is_none());
}

/// THE PREVIEW ROW EXISTS ONLY WHILE THE HUB SAYS IT IS ON. MUTANT: drop the `on` filter.
#[test]
fn the_preview_row_is_shown_only_while_the_preview_is_on() {
    let on = status(&json!({"orca_preview": {"on": true, "settings_for": "2.5.0-beta",
        "orca_version_check": {"installed": "2.5.0-alpha", "settings_for": "2.5.0-beta", "matches": false, "message": "The preview app is 2.5.0-alpha.", "fix": "Install the beta."}}}));
    let row = on.preview.unwrap();
    assert_eq!(row.version.as_deref(), Some("OrcaSlicer 2.5.0-beta"));
    assert!(row.problem.unwrap().blocks, "a preview app of another version is said, as comparing is refused");
    assert!(status(&json!({"orca_preview": {"on": false, "settings_for": "2.5.0-beta"}})).preview.is_none());
}

fn schema() -> Value {
    json!({"keys": {"a_new": {"label": "A new one"}, "b_changed": {"label": "Bee", "category": "Print"}, "c_same": {"label": "Sea"}},
           "preview": {"message": "This is the settings list for the OrcaSlicer 2.5.0-beta preview.",
                       "differences": {"new": ["a_new"], "removed": ["z_gone"], "changed_type": {"b_changed": ["coInt", "coInts"]}}}})
}

/// The filters and the search, and changes first. MUTANT: show removed keys under New, or drop the sort.
#[test]
fn the_preview_list_filters_searches_and_puts_what_changed_first() {
    let all = preview_list(&schema(), "", Filter::All).unwrap();
    assert_eq!(all.rows.iter().map(|r| r.kind).collect::<Vec<_>>(), vec!["new", "changed", "removed", "same"]);
    assert_eq!(all.counts, "3 settings: 1 new, 1 changed, 1 removed");
    assert_eq!(all.rows[1].badge.as_deref(), Some("Changed: now a list (was one value)"));
    assert_eq!(preview_list(&schema(), "", Filter::New).unwrap().rows.len(), 1);
    assert_eq!(preview_list(&schema(), "", Filter::Removed).unwrap().rows[0].key, "z_gone");
    assert_eq!(preview_list(&schema(), "sea", Filter::All).unwrap().rows[0].key, "c_same");
    let none = preview_list(&schema(), "nothing like it", Filter::All).unwrap();
    assert!(none.rows.is_empty() && none.empty.unwrap().contains("nothing like it"));
}

/// A long list is cut and says so. MUTANT: drop the truncate or its sentence.
#[test]
fn a_long_list_is_cut_and_says_so() {
    let mut keys = serde_json::Map::new();
    for i in 0..(MAX_ROWS + 5) {
        keys.insert(format!("k{i:04}"), json!({"label": format!("K {i}")}));
    }
    let l = preview_list(&json!({"keys": keys}), "", Filter::All).unwrap();
    assert_eq!(l.rows.len(), MAX_ROWS);
    assert_eq!(l.shown.as_deref(), Some("Showing 300 of 305. Search to find the rest."));
}

/// The compare summary: each figure in its own unit, the change only when it differs, the hub's sentences verbatim.
#[test]
fn the_compare_summary_is_the_hubs_figures_in_words() {
    let v = compare_view(&json!({"state": "done", "summary": {
        "normal_orca": "2.4.2", "preview_orca": {"normal": "2.4.2", "preview": "2.5.0-beta"},
        "print_time_s": {"normal": 3600, "preview": 3300, "same": false, "change": -300, "change_pct": -8.3},
        "bed_first_layer_c": {"normal": 60, "preview": 60, "same": true},
        "tool_changes": {"normal": 4, "preview": 6, "same": false, "change": 2},
        "sentences": ["2.5 is 5 minutes quicker."]}}));
    assert_eq!(v.title, "OrcaSlicer 2.4.2 and 2.5.0-beta, side by side");
    assert_eq!((v.normal_title.as_str(), v.preview_title.as_str()), ("OrcaSlicer 2.4.2", "OrcaSlicer 2.5.0-beta"));
    let row = |id: &str| v.rows.iter().find(|r| r.id == id).unwrap().clone();
    assert_eq!(row("print_time_s").change.as_deref(), Some("\u{2212}5m (\u{2212}8%)"));
    assert_eq!(row("bed_first_layer_c").normal, "60 \u{00B0}C");
    assert!(row("bed_first_layer_c").change.is_none());
    assert_eq!(row("tool_changes").change.as_deref(), Some("+2"));
    assert_eq!(v.sentences, vec!["2.5 is 5 minutes quicker.".to_string()]);
    let running = compare_view(&json!({"state": "running"}));
    assert_eq!(running.title, COMPARE_RUNNING);
    assert!(running.rows.is_empty());
}

// MUTATION: gate `mixing` on `orca_preview.on` again (the bug) and the first assert fails.
#[test]
fn mixing_follows_the_hubs_can_mix_not_the_retired_preview() {
    let on = status(&json!({"can_mix": true, "can_mix_reason": null, "orca_preview": {"on": false}}));
    assert_eq!(on.mixing, Some(Mixing { available: true, reason: None, fix: None, engine: None }), "a 2.5.1 hub offers mixing with the preview off");
    assert!(on.preview.is_none());
    let back = status(&json!({"can_mix": false,
        "can_mix_reason": "Colour mixing needs OrcaSlicer 2.5, and this hub is set back to OrcaSlicer 2.4.2. Normal slicing is not affected.",
        "can_mix_fix": "To mix colours again, delete the file orca_use_2_4_2 in the hub's settings folder."}));
    let m = back.mixing.expect("a hub that says no is shown, not hidden");
    assert!(!m.available);
    assert!(m.reason.unwrap().contains("set back to OrcaSlicer 2.4.2"));
    assert!(m.fix.unwrap().contains("orca_use_2_4_2"));
    let wordless = status(&json!({"can_mix": false})).mixing.unwrap();
    assert_eq!(wordless.reason.as_deref(), Some(MIX_UNAVAILABLE), "never a blank reason");
}

#[test]
fn a_hub_older_than_can_mix_is_read_from_which_orcaslicer_it_slices_with() {
    assert!(status(&json!({"orca_choice": {"version": "2.5.1"}})).mixing.unwrap().available);
    assert!(status(&json!({"orca_preview": {"on": true}})).mixing.unwrap().available);
    assert!(status(&json!({"orca_choice": {"version": "2.4.2"}})).mixing.is_none(), "an old 2.4.2 hub says nothing: hidden as before");
    assert!(status(&json!({})).mixing.is_none());
}

/// PER PRINTER: the H3C's answer is Bambu Studio's, and a "no" carries Bambu Studio's reason and fix word for word.
/// MUTATION: drop `mix_engine` from the wire and the first assert fails; read the hub-wide reason and the second does.
#[test]
fn a_printer_bambu_studio_mixes_for_says_so_and_carries_its_own_reason() {
    let yes = status(&json!({"can_mix": true, "mix_engine": "bambu_studio", "mix_printer": "h3c"})).mixing.unwrap();
    assert_eq!(yes, Mixing { available: true, reason: None, fix: None, engine: Some(BAMBU_STUDIO.to_string()) });
    let no = status(&json!({"can_mix": false, "mix_engine": "bambu_studio",
        "can_mix_reason": "Colour mixing on this printer needs Bambu Studio. Bambu Studio is not installed at /Applications/BambuStudio.app.",
        "can_mix_fix": "Install Bambu Studio 02.09 or newer on the computer PrinterPilot runs on."})).mixing.unwrap();
    assert!(!no.available);
    assert!(no.reason.unwrap().starts_with("Colour mixing on this printer needs Bambu Studio"));
    assert!(no.fix.unwrap().contains("Install Bambu Studio"));
    assert_eq!(no.engine.as_deref(), Some(BAMBU_STUDIO));
}

// MUTATION: return the offer for a hub that did not send `can_compare` (or hard-code the title) and these asserts fail.
#[test]
fn compare_follows_the_hubs_can_compare() {
    let on = status(&json!({"can_compare": true, "compare_with": "2.4.2", "compare_name": "OrcaSlicer 2.4.2", "compare_engine": "orcaslicer",
        "orca_choice": {"version": "2.5.1"}}));
    let o = on.compare.expect("a hub that can compare offers it");
    assert_eq!(o.title, "Compare with OrcaSlicer 2.4.2");
    assert!(o.enabled && o.reason.is_none() && o.fix.is_none() && o.note.is_none());
    assert!(o.hint.starts_with("Slices this file on OrcaSlicer 2.5.1 and on OrcaSlicer 2.4.2, then lists"), "{}", o.hint);
    assert!(o.hint.ends_with("Nothing is sent to a printer."));
    let h3c = status(&json!({"can_compare": false, "can_compare_reason": "Compare slices a file on two versions of OrcaSlicer, and this printer is sliced only by Bambu Studio, so there is no second slicer to compare with.",
        "can_compare_fix": null, "compare_with": null, "compare_name": null, "compare_engine": "bambu_studio"}));
    let o = h3c.compare.expect("a hub that says no is shown, not hidden");
    assert!(!o.enabled);
    assert!(o.reason.unwrap().contains("sliced only by Bambu Studio"));
    assert_eq!(o.title, "Compare settings");
    let no_reason = status(&json!({"can_compare": false})).compare.unwrap();
    assert_eq!(no_reason.reason.as_deref(), Some(COMPARE_UNAVAILABLE));
    assert!(status(&json!({"can_mix": true})).compare.is_none(), "an older hub offers no Compare row");
}

// MUTATION: put the old fixed "2.4 and 2.5" title back and the 2.5.1 / 2.4.2 comparison is titled with the wrong versions.
#[test]
fn the_finished_compare_card_is_titled_from_the_versions_compared() {
    let v = compare_view(&json!({"state": "done", "with": "other", "compare_with": "2.4.2",
        "summary": {"normal_orca": "2.5.1", "preview_orca": "2.4.2",
            "settings": {"changed": [{"key": "wall_loops", "label": "Wall loops", "normal": 3, "preview": 2}], "only_in_preview": [], "only_in_normal": ["a"]}}}));
    assert_eq!(v.title, "OrcaSlicer 2.5.1 and 2.4.2, side by side");
    assert_eq!((v.normal_title.as_str(), v.preview_title.as_str()), ("OrcaSlicer 2.5.1", "OrcaSlicer 2.4.2"));
    assert_eq!(v.settings.len(), 1);
    assert_eq!(v.settings_count.as_deref(), Some("1 setting differs; 0 exist only in the second version; 1 only in the first."));
    assert_eq!(compare_view(&json!({"state": "done"})).title, COMPARE_DONE);
}

// MUTATION: drop `note` from the offer, or `profiles_note` from the view, and these asserts fail.
#[test]
fn the_lent_presets_are_said_before_and_after_the_compare() {
    let words = "OrcaSlicer 2.4.2 has no presets for this printer, so it slices with the OrcaSlicer 2.5.1 presets. The comparison shows what the slicer itself changes.";
    let o = status(&json!({"can_compare": true, "compare_name": "OrcaSlicer 2.4.2", "compare_note": words})).compare.unwrap();
    assert!(o.enabled);
    assert_eq!(o.note.as_deref(), Some(words));
    let v = compare_view(&json!({"state": "done", "presets_lent": true, "profiles_note": "Both slices used the OrcaSlicer 2.5.1 presets."}));
    assert_eq!(v.note.as_deref(), Some("Both slices used the OrcaSlicer 2.5.1 presets."));
}
