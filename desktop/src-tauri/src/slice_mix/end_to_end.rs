// Colour mixing, OrcaSlicer's version and the 2.5 preview, end to end through a real (fake) hub and the real RELAY client.
// Included from `lib.rs`'s test module so it can use its fixtures (`world_with`, `paired_state`, `stw`, `sw`, `objects_model`).
//
// THE RULES PINNED HERE: choosing a mix sends nothing; the Slice click carries `mix`, `mix_compare: true` and one filament per
// loaded slot on BOTH ways of slicing, and a slice with mixing off (or for another file) carries none of it; the live check is
// two reads and never a slice; the version check turns Slice off with the hub's own sentence; the 2.5 list is read once and
// searched here; "Compare with 2.5" sends the plain slice body to the compare route. Nothing reaches a printer or the queue.

#[derive(Clone, Default)]
struct MixHub {
    /// `GET /v1/slicer/version` answers a mismatch.
    mismatch: bool,
    /// An older hub: no version, schema-preview, compare or mix routes at all (aiohttp's bare 404).
    old: bool,
    /// The H3C's Bambu Studio is missing: its `can_mix` is false with the hub's reason.
    no_bambu: bool,
    /// The version route answers 404 for any printer it is asked about.
    unknown_printer: bool,
}

fn mix_handler(cfg: MixHub) -> relay::fake::Handler {
    use serde_json::json;
    let w = stw();
    let s = sw();
    Arc::new(move |method, path, query, _body| {
        let bare = || (404, json!({}));
        match (method, path) {
            ("GET", "/v1/printers") => (200, s["printers"].clone()),
            ("GET", "/v1/slicer/presets") => (200, w["presets"].clone()),
            ("GET", "/v1/slicer/schema") if query.get("orca").and_then(|q| q.as_str()) == Some("preview") => {
                if cfg.old {
                    return bare();
                }
                (200, json!({
                    "keys": {"wall_loops": {"key": "wall_loops", "type": "coInt", "label": "Wall loops"},
                             "mixed_filament_height": {"key": "mixed_filament_height", "type": "coFloat", "label": "Mixed filament height"},
                             "bridge_speed": {"key": "bridge_speed", "type": "coFloats", "label": "Bridge speed"}},
                    "preview": {"on": true, "settings_for": "2.5.0-beta", "profiles_note": "Uses the 2.4.2 presets.",
                                "message": "This is the settings list for the OrcaSlicer 2.5.0-beta preview. PrinterPilot does not use it for normal slicing; it is here to compare.",
                                "differences": {"new": ["mixed_filament_height"], "removed": ["old_thing"], "changed_type": {"bridge_speed": ["coFloat", "coFloats"]}}},
                    "orca_version_check": {"installed": "2.5.0-beta", "settings_for": "2.5.0-beta", "matches": true, "message": "ok", "fix": ""}
                }))
            }
            ("GET", "/v1/slicer/schema") => (200, w["schema"].clone()),
            ("GET", "/v1/slicer/preset") => (200, w["preset"].clone()),
            ("GET", "/v1/slicer/version") if cfg.old => bare(),
            // PER PRINTER: the H3C answers Bambu Studio's can_mix; an unknown printer is a 404 with a sentence.
            ("GET", "/v1/slicer/version") if query.get("printer").and_then(|q| q.as_str()) == Some("h3c") => (200, if cfg.no_bambu {
                json!({"can_mix": false, "mix_engine": "bambu_studio", "mix_printer": "h3c",
                       "can_mix_reason": "Colour mixing on this printer needs Bambu Studio. Bambu Studio is not installed at /Applications/BambuStudio.app.",
                       "can_mix_fix": "Install Bambu Studio 02.09 or newer on the computer PrinterPilot runs on."})
            } else {
                json!({"can_mix": true, "can_mix_reason": null, "can_mix_fix": null, "mix_engine": "bambu_studio", "mix_printer": "h3c"})
            }),
            ("GET", "/v1/slicer/version") if query.get("printer").is_some_and(|q| !q.is_null()) && cfg.unknown_printer => {
                (404, json!({"reason": "No such printer.", "fix": ""}))
            }
            ("GET", "/v1/printers/h3c/trays") => (200, json!({"printer": "h3c", "trays": [
                {"slot": 3, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FFF200", "tool": 1, "mapping_id": 2, "label": "AMS 1, slot 3"},
                {"slot": 1, "type": "PLA", "name": "PLA Basic", "colour_hex": "#00AEEF", "tool": 0, "mapping_id": 0, "label": "AMS 1, slot 1"},
                {"slot": 2, "type": "PLA", "name": "PLA Basic", "colour_hex": "#EC008C", "tool": 0, "mapping_id": 1, "label": "AMS 1, slot 2"},
                {"slot": 4, "type": "PLA", "name": "PLA Basic", "colour_hex": "#000000", "tool": 1, "mapping_id": 3, "label": "AMS 1, slot 4"},
                {"slot": 5, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FFFFFF", "tool": 1, "mapping_id": 4, "label": "AMS 1, slot 5"}]})),
            ("GET", "/v1/slicer/version") => (200, json!({
                "orca_version_check": if cfg.mismatch {
                    json!({"installed": "2.5.0", "settings_for": "2.4.2", "matches": false,
                           "message": "This Mac has OrcaSlicer 2.5.0 installed, but PrinterPilot's settings list is for OrcaSlicer 2.4.2.",
                           "fix": "Install OrcaSlicer 2.4.2 from its releases page."})
                } else {
                    json!({"installed": "2.4.2", "settings_for": "2.4.2", "matches": true, "message": "matches", "fix": ""})
                },
                "orca_preview": {"on": true, "settings_for": "2.5.0-beta", "used_for_normal_slicing": false},
                "can_mix": true, "can_mix_reason": null, "can_mix_fix": null
            })),
            ("GET", "/v1/printers/acme-a1/filament") => (200, json!({"printer_id": "acme-a1", "slots": [
                {"slot": 0, "loaded": {"type": "PLA", "name": "Generic PLA", "colour_hex": "#FFFFFF"}},
                {"slot": 1, "loaded": {"type": "PLA", "name": "Generic PLA", "colour_hex": "1e88e5"}},
                {"slot": 2, "loaded": {"type": "PETG", "name": "Generic PETG", "colour_hex": "#000000"}}]})),
            ("POST", "/v1/slicer/mix/suggest") if cfg.old => bare(),
            ("POST", "/v1/slicer/mix/suggest") => (200, json!({
                "assumption": "Colours are averaged in linear light.",
                "suggestions": [{"components": [1, 2], "ratio": [3, 2], "predicted": "#9ABFEA", "closeness": {"phrase": "very close"}, "sentence": "60:40 white and blue."}],
                "preview": {"components": [1, 2], "ratio": [70, 30], "printed_ratio": [67, 33], "predicted": "#C9DDF4", "note_printed": "Whole layers print it as 2:1."}
            })),
            ("POST", "/v1/slicer/mix/estimate") => (200, json!({
                "per_mix": [{"layers": 100, "chosen": "whole_layers",
                             "whole_layers": {"tool_changes": 18, "extra_time_s": 504, "sentence": "About 18 extra tool changes, roughly 8 more minutes."},
                             "fine_layers": {"tool_changes": 36, "extra_time_s": 1260, "sentence": "About 36 extra tool changes, roughly 21 more minutes."}}],
                "notes": ["Counted over the mixed part's full height."], "slicing_available": true
            })),
            ("POST", "/v1/slicer/slice") => (202, w["slice_accepted"].clone()),
            ("POST", "/v1/slicer/compare") if cfg.old => bare(),
            ("POST", "/v1/slicer/compare") => (202, json!({"compare_id": "cmp1", "normal_job": "a", "preview_job": "b", "state": "running"})),
            ("GET", "/v1/slicer/compare/cmp1") => (200, json!({
                "compare_id": "cmp1", "state": "done", "message": "Both slices finished.", "profiles_note": "Uses the 2.4.2 presets.",
                "summary": {
                    "normal_orca": {"normal": "2.4.2", "preview": "2.5.0-beta", "same": false},
                    "preview_orca": {"normal": "2.4.2", "preview": "2.5.0-beta", "same": false},
                    "print_time_s": {"normal": 3600, "preview": 3840, "same": false, "change": 240, "change_pct": 6.7},
                    "filament_g": {"normal": 12.5, "preview": 12.5, "same": true},
                    "grams_per_filament": [{"normal": 12.5, "preview": 12.5, "same": true}],
                    "settings": {"changed": [{"key": "wall_loops", "label": "Wall loops", "normal": "2", "preview": "3"}], "only_in_preview": ["a", "b"], "only_in_normal": []},
                    "sentences": ["2.5 takes 4 minutes longer."]
                }
            })),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        }
    })
}

fn mix_ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect()
}

fn mix_slices(w: &World) -> Vec<serde_json::Value> {
    mix_ran(w).into_iter().filter(|(m, p, _)| m == "POST" && p == "/v1/slicer/slice").map(|(_, _, b)| b).collect()
}

/// No route here reaches a printer's commands, the start route or the queue.
fn mix_routes_only(w: &World) {
    for (m, p, _) in mix_ran(w) {
        let ok = matches!(
            (m.as_str(), p.as_str()),
            ("GET", "/v1/printers")
                | ("GET", "/v1/slicer/presets")
                | ("GET", "/v1/slicer/schema")
                | ("GET", "/v1/slicer/preset")
                | ("GET", "/v1/slicer/version")
                | ("GET", "/v1/printers/acme-a1/filament")
                | ("GET", "/v1/printers/h3c/trays")
                | ("POST", "/v1/slicer/mix/suggest")
                | ("POST", "/v1/slicer/mix/estimate")
                | ("POST", "/v1/slicer/slice")
                | ("POST", "/v1/slicer/compare")
                | ("GET", "/v1/slicer/compare/cmp1")
        );
        assert!(ok, "the mixing and preview screens sent {m} {p}");
    }
}

/// THE SLICE CARRIES THE MIX, exactly, on both ways of slicing; choosing sends nothing; mixing off (or another file) carries none.
/// MUTANT: drop `slice_mix::attach` from either start, drop `mix_compare`, or leave `filament` a single name.
#[tokio::test]
async fn a_mixed_slice_carries_the_mix_and_one_filament_per_slot_and_nothing_else_changes() {
    let w = world_with("mix-slice", mix_handler(MixHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.expect("plain slice");
    let plain = mix_slices(&w)[0].clone();
    assert!(plain.get("mix").is_none() && plain.get("mix_compare").is_none(), "{plain}");
    assert_eq!(plain["filament"], serde_json::json!(ACME_REQ_F));

    let v = slice_mix_open_in(&state, &model, "acme-a1").await.unwrap();
    assert!(v.unavailable.is_none() && !v.on);
    assert_eq!(v.filaments.len(), 3);
    let before = mix_ran(&w).len();
    {
        let mut h = state.slice_mix.lock().unwrap();
        assert!(h.change(&slice_mix::Change::On).is_none());
        h.change(&slice_mix::Change::Share { index: 0, value: 70.0 });
        // PETG beside PLA is refused here, in words, before it could reach Orca.
        let why = h.change(&slice_mix::Change::Filament { number: 3 }).expect("refused");
        assert!(why.contains("same material"), "{why}");
    }
    assert_eq!(mix_ran(&w).len(), before, "choosing a mix sent something");

    slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.expect("mixed slice");
    let mixed = mix_slices(&w)[1].clone();
    let expected = serde_json::json!([{"components": [1, 2], "ratio": [70.0, 30.0], "gradient": null, "fine_layers": false, "apply_to": "model"}]);
    assert_eq!(mixed["mix"], expected);
    assert_eq!(mixed["mix_compare"], serde_json::json!(true));
    assert_eq!(mixed["filament"], serde_json::json!([ACME_REQ_F, ACME_REQ_F, ACME_REQ_F]), "one filament per reported slot, head 1 first");
    let mut rest = mixed.clone();
    for k in ["mix", "mix_compare", "filament"] {
        rest.as_object_mut().unwrap().remove(k);
    }
    let mut plain_rest = plain.clone();
    plain_rest.as_object_mut().unwrap().remove("filament");
    assert_eq!(rest, plain_rest, "everything else is the plain slice, untouched");

    let req = acme_req();
    slicer_settings::slicing_start_changed_with_in(&state, &model, &req, &ed(&[("wall_loops", &["4"])]), None).await.unwrap();
    assert_eq!(mix_slices(&w)[2]["mix"], expected, "the slice with setting changes carries it too");

    // Another file: the mix named this file's printer heads, so it is not carried over.
    slicing_start_with_in(&state, "/elsewhere/other.stl", "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.unwrap();
    assert!(mix_slices(&w)[3].get("mix").is_none(), "a mix for one file reached another");

    // Off: back to the plain body.
    slice_mix_open_in(&state, &model, "acme-a1").await.unwrap();
    state.slice_mix.lock().unwrap().change(&slice_mix::Change::Off);
    slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.unwrap();
    assert_eq!(mix_slices(&w)[4], plain);
    mix_routes_only(&w);
}

/// THE LIVE CHECK IS TWO READS AND NEVER A SLICE: the predicted colour of THIS mix, and the extra tool changes for THIS file.
/// MUTANT: send the check's ratio from equal shares, or start a slice from it.
#[tokio::test]
async fn the_live_check_asks_for_this_mix_and_never_slices() {
    let w = world_with("mix-check", mix_handler(MixHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slice_mix_open_in(&state, &model, "acme-a1").await.unwrap();
    {
        let mut h = state.slice_mix.lock().unwrap();
        h.change(&slice_mix::Change::On);
        h.change(&slice_mix::Change::Share { index: 0, value: 70.0 });
    }
    let c = slice_mix_check_in(&state, &model, "acme-a1", ACME_REQ_M).await.unwrap();
    assert_eq!(c.predicted.as_deref(), Some("#C9DDF4"));
    assert_eq!(c.predicted_note.as_deref(), Some("Whole layers print it as 2:1."));
    assert_eq!(c.estimate.as_deref(), Some("About 18 extra tool changes, roughly 8 more minutes."));
    let ran = mix_ran(&w);
    let suggest = ran.iter().find(|(_, p, _)| p == "/v1/slicer/mix/suggest").unwrap();
    assert_eq!(suggest.2["preview"], serde_json::json!({"components": [1, 2], "ratio": [70.0, 30.0]}));
    assert_eq!(suggest.2["filaments"], serde_json::json!([{"slot": 1, "colour": "#FFFFFF"}, {"slot": 2, "colour": "#1E88E5"}, {"slot": 3, "colour": "#000000"}]));
    let est = ran.iter().find(|(_, p, _)| p == "/v1/slicer/mix/estimate").unwrap();
    assert_eq!(est.2["model_path"], serde_json::json!(model));
    assert_eq!(est.2["filaments"], serde_json::json!(3));
    assert_eq!(est.2["mix"][0]["ratio"], serde_json::json!([70.0, 30.0]));
    assert!(mix_slices(&w).is_empty(), "the check sliced");
    mix_routes_only(&w);
}

/// THE VERSION CHECK: a mismatch turns Slice off with the hub's own sentence and fix; a match says nothing; an older hub says
/// nothing and offers no preview. MUTANT: read `matches: false` as a quiet note, or show the preview row while it is off.
#[tokio::test]
async fn a_mismatched_orcaslicer_turns_slice_off_in_the_hubs_words_and_an_old_hub_shows_nothing() {
    let w = world_with("orca-mismatch", mix_handler(MixHub { mismatch: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let s = slicer_orca_status_in(&state).await;
    let v = s.version.expect("a note");
    assert!(v.blocks);
    assert!(v.message.starts_with("This Mac has OrcaSlicer 2.5.0 installed"), "{}", v.message);
    assert_eq!(v.fix.as_deref(), Some("Install OrcaSlicer 2.4.2 from its releases page."));
    assert!(s.preview.is_some());

    let w2 = world_with("orca-match", mix_handler(MixHub::default())).await;
    let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
    let s2 = slicer_orca_status_in(&state2).await;
    assert!(s2.version.is_none());
    // `can_mix` reaches the window through the relay: "Mix a colour" is offered on it, not on the preview.
    assert_eq!(s2.mixing, Some(slicer_orca::Mixing { available: true, reason: None, fix: None, engine: None }));

    let w3 = world_with("orca-old", mix_handler(MixHub { old: true, ..Default::default() })).await;
    let state3 = paired_state(&w3, "http://127.0.0.1:1").await;
    assert_eq!(slicer_orca_status_in(&state3).await, slicer_orca::OrcaStatus::nothing());
}

/// THE 2.5 LIST IS READ ONCE and searched here; it is labelled a preview; what changed is marked. MUTANT: re-read the list on
/// every search, or drop the `orca=preview` query (which would show the normal list as the preview).
#[tokio::test]
async fn the_preview_list_is_read_once_labelled_and_marked() {
    let w = world_with("orca-preview", mix_handler(MixHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let all = slicer_preview_list_in(&state, "", slicer_orca::Filter::All).await.unwrap();
    assert!(all.message.contains("preview"), "{}", all.message);
    assert_eq!(all.counts, "3 settings: 1 new, 1 changed, 1 removed");
    assert_eq!(all.rows.iter().map(|r| (r.key.as_str(), r.kind)).collect::<Vec<_>>(), vec![
        ("mixed_filament_height", "new"),
        ("bridge_speed", "changed"),
        ("old_thing", "removed"),
        ("wall_loops", "same"),
    ]);
    let found = slicer_preview_list_in(&state, "bridge", slicer_orca::Filter::All).await.unwrap();
    assert_eq!(found.rows.len(), 1);
    assert_eq!(found.rows[0].badge.as_deref(), Some("Changed: now a list (was one value)"));
    let reads: Vec<_> = w.hub.log.lock().unwrap().ran.iter().filter(|(_, _, p, _, _)| p == "/v1/slicer/schema").map(|(_, _, _, q, _)| q.clone()).collect();
    assert_eq!(reads, vec![serde_json::json!({"orca": "preview"})], "read once, and as the preview");
}

/// COMPARE WITH 2.5 sends the plain slice body to the compare route (two slices on the hub, nothing to a printer), and the summary
/// is the hub's own figures and sentences. MUTANT: send it to /v1/slicer/slice, or drop the vendor the slice would send.
#[tokio::test]
async fn compare_sends_the_plain_slice_body_and_shows_the_hubs_summary() {
    let w = world_with("orca-compare", mix_handler(MixHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.unwrap();
    let plain = mix_slices(&w)[0].clone();
    let started = slicer_compare_start_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.unwrap();
    assert_eq!(started.compare_id, "cmp1");
    assert_eq!(started.view.state, "running");
    let sent = mix_ran(&w).into_iter().find(|(_, p, _)| p == "/v1/slicer/compare").unwrap();
    assert_eq!(sent.2, plain);
    assert_eq!(mix_slices(&w).len(), 1, "comparing started no ordinary slice");
    let v = with_hub(&state, |h| async move { h.slicer_compare("cmp1").await }).await.unwrap();
    let view = slicer_orca::compare_view(&v);
    assert_eq!((view.normal_title.as_str(), view.preview_title.as_str()), ("OrcaSlicer 2.4.2", "OrcaSlicer 2.5.0-beta"));
    assert_eq!(view.rows[0].change.as_deref(), Some("+4m (+7%)"));
    assert_eq!(view.sentences, vec!["2.5 takes 4 minutes longer.".to_string()]);
    assert_eq!(view.settings[0].label, "Wall loops");
    mix_routes_only(&w);
}

/// THE BAMBU LAB H3C: the version is asked FOR the printer and carries Bambu Studio's answer; the card reads the trays; the
/// mixed slice sends `trays` = every coloured tray in slot order (not the one the Trays section chose) plus `mix`, numbered
/// into that list, with `filament` untouched; suggest carries the printer. Nothing reaches a printer.
/// MUTANT: ask the version without `printer`, read `/filament` on the H3C, or let `attach_trays` run after the mix -> red.
#[tokio::test]
async fn an_h3c_mix_is_asked_for_the_printer_and_sends_every_tray() {
    let w = world_with("mix-h3c", mix_handler(MixHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let s = slicer_orca_status_for_in(&state, Some("h3c")).await;
    assert_eq!(s.mixing.as_ref().and_then(|m| m.engine.as_deref()), Some(slicer_orca::BAMBU_STUDIO));
    assert!(s.mixing.unwrap().available);
    let asked: Vec<_> = w.hub.log.lock().unwrap().ran.iter().filter(|(_, _, p, _, _)| p == "/v1/slicer/version").map(|(_, _, _, q, _)| q.clone()).collect();
    assert_eq!(asked, vec![serde_json::json!({"printer": "h3c"})]);

    let model = objects_model();
    let v = slice_mix_open_by_in(&state, &model, "h3c", true).await.unwrap();
    assert_eq!(v.badge, slice_mix::BADGE_BAMBU);
    assert_eq!(v.filaments.iter().map(|f| f.label.as_str()).collect::<Vec<_>>()[0], "AMS 1, slot 1 \u{00B7} PLA Basic");
    {
        let mut h = state.slice_mix.lock().unwrap();
        h.change(&slice_mix::Change::On);
        h.change(&slice_mix::Change::Use { components: vec![1, 2], ratio: vec![60.0, 40.0] });
    }
    slicing_start_trays_in(&state, &model, "h3c", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None, Some(&[3])).await.expect("mixed slice");
    let b = mix_slices(&w)[0].clone();
    assert_eq!(b["trays"], serde_json::json!([1, 2, 3, 4, 5]));
    assert_eq!(b["mix"][0]["components"], serde_json::json!([1, 2]));
    assert_eq!(b["mix"][0]["ratio"], serde_json::json!([60.0, 40.0]));
    assert_eq!(b["filament"], serde_json::json!(ACME_REQ_F), "no filament list is grown on a printer that slices per tray");

    // Off again: the Trays section's one tray, as before.
    state.slice_mix.lock().unwrap().change(&slice_mix::Change::Off);
    slicing_start_trays_in(&state, &model, "h3c", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None, Some(&[3])).await.unwrap();
    let plain = mix_slices(&w)[1].clone();
    assert_eq!(plain["trays"], serde_json::json!([3]));
    assert!(plain.get("mix").is_none());

    // Match a colour carries the printer.
    state.slice_mix.lock().unwrap().change(&slice_mix::Change::On);
    let body = state.slice_mix.lock().unwrap().match_body("#8E7CC3");
    assert_eq!(body["printer"], serde_json::json!("h3c"));
    mix_routes_only(&w);
}

/// WITH BAMBU STUDIO MISSING the H3C's row carries the hub's reason and fix (the row is shown disabled, never hidden); a hub
/// that does not know the printer is asked again without it. MUTANT: swallow the reason, or give up on the 404.
#[tokio::test]
async fn an_h3c_without_bambu_studio_says_why_and_an_unknown_printer_falls_back() {
    let w = world_with("mix-h3c-missing", mix_handler(MixHub { no_bambu: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let m = slicer_orca_status_for_in(&state, Some("h3c")).await.mixing.unwrap();
    assert!(!m.available);
    assert!(m.reason.unwrap().starts_with("Colour mixing on this printer needs Bambu Studio"));
    assert!(m.fix.unwrap().contains("Bambu Studio 02.09"));

    let w2 = world_with("mix-unknown", mix_handler(MixHub { unknown_printer: true, ..Default::default() })).await;
    let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
    let m2 = slicer_orca_status_for_in(&state2, Some("gone")).await.mixing.unwrap();
    assert!(m2.available, "the hub-wide answer, after the 404");
    assert_eq!(m2.engine, None);
}
