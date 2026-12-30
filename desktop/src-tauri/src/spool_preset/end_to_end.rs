// Spoolman spools and "Make a preset", and "Logo from a picture", end to end. Included from `lib.rs`'s test module so it can use
// its fixtures (`world_with`, `paired_state`, `raw_hub`, `direct_state`).
//
// THE RULES PINNED HERE: the spool list is a read and is absent without Spoolman; "Make a preset" is ONE POST of exactly
// `{printer, spool_id}` to the hub's presets; a logo is create, picture, replace, in that order, each once, and the replace
// names the picture the hub kept; nothing reaches a printer, the queue or a slice.

fn spool_handler(has_spoolman: bool) -> relay::fake::Handler {
    use serde_json::json;
    Arc::new(move |method, path, _q, _body| match (method, path) {
        ("GET", "/v1/printers/sv08/filament/spoolman") => (200, if has_spoolman {
            json!({"printer_id": "sv08", "available": true, "note": "From Spoolman.", "spools": [
                {"id": 7, "brand": "Polymaker", "material": "PLA", "name": "PolyTerra Charcoal", "colour_hex": "333333", "remaining_g": 640.4,
                 "archived": false, "make_preset": {"eligible": true, "preset_id": null, "preset_name": null}},
                {"id": 8, "brand": "Elegoo", "material": null, "name": "Mystery", "archived": false,
                 "make_preset": {"eligible": false, "preset_id": null, "preset_name": null, "why_not": "Spoolman does not say what material this is."}}]})
        } else {
            json!({"printer_id": "sv08", "available": false, "spools": [], "note": "This printer does not have Spoolman set up."})
        }),
        ("POST", "/v1/slicer/my-presets/from-spool") => (201, json!({
            "preset": {"id": "p1", "name": "Polymaker PLA Charcoal (spool #7)", "printer": "sv08"},
            "created": true,
            "parent": {"name": "Polymaker PLA @base", "vendor": "Sovol", "matched": "brand_and_material"},
            "set": [{"key": "nozzle_temperature", "label": "Nozzle temperature", "value": ["215"], "from": "Spoolman"}],
            "inherited": [],
            "notes": ["Spoolman's bed of 45 C was set as 50 C: the bed is never under 50 C."],
            "spool": {"id": 7}
        })),
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}

/// THE LIST AND THE ONE WRITE. MUTANT: show a list for a printer with no Spoolman, offer the button where the hub said why not,
/// or send anything but `{printer, spool_id}`.
#[tokio::test]
async fn spools_are_listed_only_with_spoolman_and_make_a_preset_is_one_exact_post() {
    let w = world_with("spool-yes", spool_handler(true)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let list = spoolman_spools_in(&state, "sv08").await.expect("a list");
    assert_eq!(list.spools.len(), 2);
    assert_eq!(list.spools[0].title, "Polymaker PolyTerra Charcoal");
    assert_eq!(list.spools[0].colour.as_deref(), Some("#333333"));
    assert_eq!(list.spools[0].button.as_deref(), Some(spool_preset::BUTTON_MAKE));
    assert!(list.spools[1].button.is_none());
    assert_eq!(list.spools[1].why_not.as_deref(), Some("Spoolman does not say what material this is."));
    let made = spool_make_preset_in(&state, "sv08", "SV08 Max", 7).await.unwrap();
    assert_eq!(made.name, "Polymaker PLA Charcoal (spool #7)");
    assert_eq!(made.set, vec!["Nozzle temperature: 215 (from Spoolman)".to_string()]);
    assert_eq!(made.notes.len(), 1);
    assert!(made.where_text.contains("SV08 Max"));
    let ran: Vec<(String, String, serde_json::Value)> = w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
    assert_eq!(ran.len(), 2);
    assert_eq!((ran[1].0.as_str(), ran[1].1.as_str()), ("POST", "/v1/slicer/my-presets/from-spool"));
    assert_eq!(ran[1].2, serde_json::json!({"printer": "sv08", "spool_id": 7}));

    let w2 = world_with("spool-no", spool_handler(false)).await;
    let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
    assert!(spoolman_spools_in(&state2, "sv08").await.is_none(), "no Spoolman, no list");
}

fn logo_vocabulary() -> String {
    serde_json::json!({"schema": 1, "max_steps": 60, "steps": {
        "box": {"what": "a box", "fields": [{"name": "size", "what": "size", "kind": "vec3", "required": true, "unit": "mm", "min": 0.4, "max": 600, "default": [20, 20, 10]}]},
        "logo": {"what": "a multicolour logo, one part per colour", "first_only": true, "only_step": true, "fields": [
            {"name": "asset", "what": "logo picture", "kind": "asset", "required": true},
            {"name": "width", "what": "logo width", "kind": "num", "required": true, "unit": "mm", "min": 10, "max": 300},
            {"name": "heads", "what": "which head prints each colour", "kind": "text", "required": false, "default": "auto"}]}
    }})
    .to_string()
}

/// A LOGO IS CREATE, PICTURE, REPLACE, in that order, each once; the replace names the picture the hub kept, and the width is kept
/// inside the hub's range. Nothing else is written. MUTANT: replace before the picture is kept, or send the picture's bytes twice.
#[tokio::test]
async fn a_logo_is_create_then_picture_then_replace_and_nothing_else_is_written() {
    let voc = logo_vocabulary();
    let (base, seen) = raw_hub(move |method, path| match (method, path) {
        ("GET", "/v1/cad/vocabulary") => (200, voc.clone()),
        ("POST", "/v1/cad/designs") => (201, r#"{"design":"d1","revision":"r1"}"#.to_string()),
        ("POST", "/v1/cad/designs/d1/assets") => (201, r#"{"asset":"abc123","kind":"svg","bytes":5}"#.to_string()),
        ("POST", "/v1/cad/designs/d1/revisions") => (201, r#"{"design":"d1","revision":"r2"}"#.to_string()),
        ("GET", "/v1/cad/designs/d1") => (200, r#"{"id":"d1","name":"Owl","head":"r2","revisions":[{"id":"r1","seq":1},{"id":"r2","seq":2}]}"#.to_string()),
        ("GET", "/v1/cad/designs/d1/revisions/r2") => (200, r#"{"design":"d1","revision":"r2","part":{"schema":1,"name":"Owl","ops":[{"id":"logo","op":"logo","asset":"abc123","width":300}]},"checks":[],"files":{}}"#.to_string()),
        _ => (404, "{}".to_string()),
    })
    .await;
    let state = direct_state(&base);
    let v = cad::flow::logo_in(&state, "Owl", b"<svg/>".to_vec(), 900.0, Some("u1")).await.expect("made");
    assert_eq!(v.design_id.as_deref(), Some("d1"));
    assert!(!v.can_add, "a logo is the whole design: nothing can be added beside it");
    assert!(v.add_note.as_deref().unwrap_or("").contains("whole design"));
    let s = seen.lock().unwrap().clone();
    let writes: Vec<&Seen> = s.iter().filter(|r| r.method == "POST").collect();
    assert_eq!(writes.iter().map(|r| r.path.as_str()).collect::<Vec<_>>(), vec!["/v1/cad/designs", "/v1/cad/designs/d1/assets", "/v1/cad/designs/d1/revisions"]);
    let create: serde_json::Value = serde_json::from_slice(&writes[0].body).unwrap();
    assert_eq!(create["printer"], "u1");
    assert_eq!(create["part"]["ops"].as_array().unwrap().len(), 1);
    assert_eq!(writes[1].body, b"<svg/>".to_vec(), "the picture's bytes, as they are");
    let replace: serde_json::Value = serde_json::from_slice(&writes[2].body).unwrap();
    assert_eq!(replace["parent"], "r1");
    assert_eq!(replace["printer"], "u1");
    assert_eq!(replace["change"]["type"], "replace");
    assert_eq!(replace["change"]["ops"], serde_json::json!([{"id": "logo", "op": "logo", "asset": "abc123", "width": 300.0}]));
    for r in &s {
        for never in ["/v1/printers", "/v1/queue", "/v1/slicer", "/print"] {
            assert!(!r.path.contains(never), "making a logo reached {}", r.path);
        }
    }
}

/// THE COLOURS ROW: the hub's colour -> head list, and, when the printer's reels would put them elsewhere now, a one-click edit
/// that types those heads into the logo step (saved only by Save). A design that is not a logo shows nothing.
/// MUTANT: show `now` when it does not differ, or take the step name from anywhere but the hub's `change_with`.
#[test]
fn logo_colours_show_the_heads_and_offer_the_reels_loaded_now_only_when_they_differ() {
    let v = serde_json::json!({
        "colours": [{"colour": 1, "hex": "#FFFFFF", "extruder": 1, "head": 1, "area_mm2": 812.4, "role": "backing", "far": false,
                     "reel": {"hex": "#FFFFFF", "type": "PLA", "name": "Generic PLA"}, "words": "the same colour"},
                    {"colour": 2, "hex": "#E91E63", "extruder": 2, "head": 2, "area_mm2": 120.0, "role": "colour", "far": true,
                     "reel": {"hex": "#1E88E5", "type": "PLA", "name": null}, "words": "which is a different colour (nothing loaded is close)"}],
        "notes": ["Nothing narrower than 0.8 mm prints."],
        "change_with": {"type": "set", "values": {"logo.heads": "1,2"}},
        "printer": "u1",
        "now": [{"colour": 1, "hex": "#FFFFFF", "extruder": 2, "head": 2}, {"colour": 2, "hex": "#E91E63", "extruder": 1, "head": 1}],
        "differs": true
    });
    let c = cad::flow::logo_colours_view(&v, Some("Snapmaker U1"));
    assert_eq!(c.rows[0].title, "Colour 1, the backing");
    assert_eq!(c.rows[0].head, "Head 1");
    assert_eq!(c.rows[0].reel.as_deref(), Some("on Generic PLA (#FFFFFF)"));
    assert!(c.rows[1].far);
    assert_eq!(c.rows[1].reel.as_deref(), Some("on PLA (#1E88E5)"));
    assert_eq!(c.now.len(), 2);
    let u = c.use_now.expect("an offer");
    assert_eq!((u.step.as_str(), u.field.as_str(), u.text.as_str()), ("logo", "heads", "2,1"));

    let mut same = v.clone();
    same["differs"] = serde_json::json!(false);
    let c = cad::flow::logo_colours_view(&same, Some("Snapmaker U1"));
    assert!(c.now.is_empty() && c.use_now.is_none());
    assert!(c.notes.iter().any(|n| n.contains("match what is loaded on Snapmaker U1")));
}

fn finder_handler(has_route: bool) -> relay::fake::Handler {
    use serde_json::json;
    Arc::new(move |method, path, _q, _body| match (method, path) {
        ("GET", "/v1/slicer/filament-profiles/search") if has_route => (200, json!({"query": "polyterra", "total": 1,
            "results": [{"name": "Polymaker PolyTerra PLA", "profile": "Polymaker PolyTerra PLA @System", "vendor": "OrcaFilamentLibrary", "compatible": false, "importable": true}]})),
        ("POST", "/v1/slicer/my-presets/from-profile") if has_route => (201, json!({"preset": {"name": "Polymaker PolyTerra PLA"}, "created": true,
            "adapted": [{"key": "cool_plate_temp", "label": "Cool plate", "value": ["50"], "why": "was 35"}], "notes": ["Raised to 50 C."]})),
        // An older hub: aiohttp's bare 404, no sentence.
        _ => (404, json!({})),
    })
}

/// THE FINDER: a missing route hides it; a search is one GET naming the words and the printer; an import is ONE exact POST.
/// MUTANT: treat any error as "not available", drop `printer` from the search, or send the import anywhere else.
#[tokio::test]
async fn the_finder_hides_on_an_old_hub_searches_with_the_printer_and_imports_once() {
    let w = world_with("finder-yes", finder_handler(true)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert!(filament_profiles_available_in(&state, Some("u1")).await);
    let v = filament_profiles_search_in(&state, "  polyterra ", Some("u1")).await.unwrap();
    assert_eq!(v.results[0].profile, "Polymaker PolyTerra PLA @System");
    assert!(filament_profiles_search_in(&state, "   ", Some("u1")).await.is_err(), "an empty search is refused here, before the hub");
    let m = filament_profile_import_in(&state, "u1", "Snapmaker U1", "Polymaker PolyTerra PLA @System", Some("OrcaFilamentLibrary")).await.unwrap();
    assert_eq!(m.adapted, vec!["Cool plate: 50 (was 35)".to_string()]);
    let ran: Vec<(String, String, serde_json::Value, serde_json::Value)> =
        w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
    let searches: Vec<_> = ran.iter().filter(|r| r.1 == "/v1/slicer/filament-profiles/search").collect();
    assert_eq!(searches.len(), 2, "the availability probe and the one search");
    assert_eq!(searches[1].2["q"], "polyterra");
    assert_eq!(searches[1].2["printer"], "u1");
    let posts: Vec<_> = ran.iter().filter(|r| r.0 == "POST").collect();
    assert_eq!(posts.len(), 1);
    assert_eq!(posts[0].1, "/v1/slicer/my-presets/from-profile");
    assert_eq!(posts[0].3, serde_json::json!({"printer": "u1", "profile": "Polymaker PolyTerra PLA @System", "vendor": "OrcaFilamentLibrary"}));

    let w2 = world_with("finder-old", finder_handler(false)).await;
    let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
    assert!(!filament_profiles_available_in(&state2, Some("u1")).await, "an older hub offers no finder");
}
