// "All settings" and saved presets, end to end through a real (fake) hub and the real RELAY client. Included from `lib.rs`'s test
// module so it can use its fixtures (`world_with`, `paired_state`). Every answer is the hub's own (`slicer_settings_wire.json`,
// from `make-slicer-settings-fixture.py`: the hub's routes over its own schema, profile store and my-presets store, with the
// hub's fake Orca). The world is reached the way a PC that is not the hub's machine reaches it: through the relay.
//
// THE RULES PINNED HERE: browsing, searching and editing are reads that happen ONCE and then send nothing; a slice with changes is
// ONE `POST /v1/slicer/slice` carrying the plain body plus `overrides`; a save is ONE `POST` (or `PUT`) to `/v1/slicer/my-presets`;
// and nothing here reaches a printer, the start route or the assistant. No real printer, no live hub.

const SETTINGS_WIRE: &str = include_str!("../../tests/fixtures/slicer_settings_wire.json");

fn stw() -> serde_json::Value {
    serde_json::from_str(SETTINGS_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct SettingsHub {
    /// `GET /v1/slicer/preset` answers the hub's own refusal for a preset it cannot find.
    preset_refuses: Arc<std::sync::atomic::AtomicBool>,
    /// `POST /v1/slicer/my-presets` answers the hub's own 409 (the name is taken).
    name_taken: bool,
    /// The hub is from before saved presets: aiohttp's plain-text 404 for every `my-presets` route.
    no_saved_presets: bool,
    /// The hub is from before the settings list.
    no_schema: bool,
    /// The finished slice reports that Orca did not use the wall-count change.
    ignores_wall_loops: bool,
    /// `PUT /v1/slicer/my-presets/{id}` answers the hub's own 409 for a name the printer already has.
    rename_taken: bool,
    /// `DELETE` (and the rename `PUT`) answer the hub's own 404: the preset is already gone.
    preset_gone: bool,
    /// What the hub's list holds after a rename or a delete (the hub keeps this; the fake does the same).
    renamed_to: Arc<std::sync::Mutex<Option<String>>>,
    deleted: Arc<std::sync::atomic::AtomicBool>,
}

const NOT_THERE: &str = "That preset is not there any more.";

fn settings_handler(cfg: SettingsHub) -> relay::fake::Handler {
    use serde_json::json;
    let w = stw();
    let s = sw();
    Arc::new(move |method, path, _query, body| {
        let plain_404 = (404, json!("404: Not Found"));
        match (method, path) {
            ("GET", "/v1/printers") => (200, s["printers"].clone()),
            ("GET", "/v1/slicer/presets") => (200, w["presets"].clone()),
            ("GET", "/v1/slicer/schema") if cfg.no_schema => plain_404,
            ("GET", "/v1/slicer/schema") => (200, w["schema"].clone()),
            ("GET", "/v1/slicer/preset") if cfg.preset_refuses.load(Ordering::SeqCst) => {
                (w["preset_unavailable"]["status"].as_u64().unwrap() as u16, w["preset_unavailable"]["body"].clone())
            }
            ("GET", "/v1/slicer/preset") => (200, w["preset"].clone()),
            (_, p) if cfg.no_saved_presets && p.starts_with("/v1/slicer/my-presets") => plain_404,
            ("GET", "/v1/slicer/my-presets") if cfg.deleted.load(Ordering::SeqCst) => (200, json!({"presets": []})),
            ("GET", "/v1/slicer/my-presets") => {
                let mut list = w["my_list"]["body"].clone();
                if let Some(n) = cfg.renamed_to.lock().unwrap().clone() {
                    list["presets"][0]["name"] = json!(n);
                }
                (200, list)
            }
            ("PUT" | "DELETE", p) if cfg.preset_gone && p.starts_with("/v1/slicer/my-presets/") => {
                (404, json!({"reason": NOT_THERE, "fix": "Pull down to refresh your presets."}))
            }
            ("PUT", p) if cfg.rename_taken && p.starts_with("/v1/slicer/my-presets/") => (409, w["my_duplicate"]["body"].clone()),
            ("DELETE", p) if p.starts_with("/v1/slicer/my-presets/") => {
                cfg.deleted.store(true, Ordering::SeqCst);
                (200, json!({"deleted": p.rsplit('/').next().unwrap()}))
            }
            ("PUT", p) if p.starts_with("/v1/slicer/my-presets/") && body.get("name").is_some() => {
                let n = body["name"].as_str().unwrap().to_string();
                *cfg.renamed_to.lock().unwrap() = Some(n.clone());
                let mut updated = w["my_updated"]["body"].clone();
                updated["name"] = json!(n);
                (200, updated)
            }
            ("POST", "/v1/slicer/my-presets") if cfg.name_taken => (409, w["my_duplicate"]["body"].clone()),
            ("POST", "/v1/slicer/my-presets") => (201, w["my_created"]["body"].clone()),
            ("PUT", p) if p.starts_with("/v1/slicer/my-presets/") => (200, w["my_updated"]["body"].clone()),
            ("POST", "/v1/slicer/slice") => (202, w["slice_accepted"].clone()),
            ("GET", p) if p.starts_with("/v1/slicer/jobs/") => {
                let mut job = w["slice_job"].clone();
                if cfg.ignores_wall_loops {
                    job["result"]["override_effects"]["wall_loops"] = json!({"requested": "4", "resolved": "2", "applied": false, "preset": "process"});
                }
                (200, job)
            }
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        }
    })
}

fn settings_ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect()
}

fn settings_writes(w: &World) -> Vec<(String, String, serde_json::Value)> {
    settings_ran(w).into_iter().filter(|(m, ..)| m != "GET").collect()
}

fn settings_count(w: &World, method: &str, path: &str) -> usize {
    settings_ran(w).iter().filter(|(m, p, _)| m == method && p == path).count()
}

/// THE ROUTE TABLE. Nothing here reaches a printer, a printer's command route, the start route or the assistant.
fn settings_routes_only(w: &World) {
    let ran = settings_ran(w);
    assert!(!ran.is_empty(), "the hub saw nothing, so this proves nothing");
    for (m, p, _) in &ran {
        let ok = matches!(
            (m.as_str(), p.as_str()),
            ("GET", "/v1/printers")
                | ("GET", "/v1/slicer/presets")
                | ("GET", "/v1/slicer/schema")
                | ("GET", "/v1/slicer/preset")
                | ("GET", "/v1/slicer/my-presets")
                | ("POST", "/v1/slicer/my-presets")
                | ("POST", "/v1/slicer/slice")
        ) || (matches!(m.as_str(), "PUT" | "DELETE") && p.starts_with("/v1/slicer/my-presets/"))
            || (m == "GET" && p.starts_with("/v1/slicer/jobs/"));
        assert!(ok, "the settings editor sent {m} {p}");
        for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/commands", "/v1/printers/", "/v1/queue"] {
            assert!(!p.contains(never), "the settings editor reached {p}");
        }
    }
}

const ACME_REQ_M: &str = "Acme A1 (0.4 nozzle)";
const ACME_REQ_P: &str = "0.20mm Standard @Acme A1 (0.4 nozzle)";
const ACME_REQ_F: &str = "Acme PLA";

fn acme_req() -> slicer_settings::Req {
    slicer_settings::Req { printer_id: "acme-a1".into(), machine: ACME_REQ_M.into(), process: ACME_REQ_P.into(), filament: ACME_REQ_F.into() }
}

fn ed(pairs: &[(&str, &[&str])]) -> slicer_settings::Edits {
    pairs.iter().map(|(k, v)| (k.to_string(), v.iter().map(|s| s.to_string()).collect())).collect()
}

fn rows_of(v: &slicer_settings::SettingsView) -> Vec<slicer_settings::RowView> {
    v.sections.iter().flat_map(|s| s.groups.iter().flat_map(|g| g.rows.clone())).collect()
}

/// MUTANT: fetch inside `settings_view_in` on every call (skip the cache) -> the counts below go to 1 per call.
#[tokio::test]
async fn browsing_searching_and_editing_all_settings_reads_three_things_once_and_sends_nothing() {
    let w = world_with("settings-browse", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let req = acme_req();
    let q = slicer_settings::Query::default();
    // Open the page the customer looks at first, then search, then edit three times, reset one, look again.
    let v = slicer_settings::settings_view_in(&state, &req, &slicer_settings::Query { open: Some("process.quality".into()), ..q.clone() }, &Default::default(), false).await.unwrap();
    assert_eq!(v.title, "All settings");
    assert!(rows_of(&v).iter().any(|r| r.key == "layer_height"));
    let v = slicer_settings::settings_view_in(&state, &req, &slicer_settings::Query { text: "walls".into(), ..q.clone() }, &Default::default(), false).await.unwrap();
    assert!(rows_of(&v).iter().any(|r| r.key == "wall_loops"));
    let mut edits = slicer_settings::Edits::new();
    for (k, val) in [("wall_loops", "4"), ("sparse_infill_density", "40"), ("brim_type", "outer_only")] {
        let r = slicer_settings::settings_set_in(&state, &req, k, &[val.to_string()], &edits).await.unwrap();
        assert!(r.problem.is_none(), "{:?}", r.problem);
        edits = r.edits;
    }
    let bad = slicer_settings::settings_set_in(&state, &req, "wall_loops", &["lots".to_string()], &edits).await.unwrap();
    assert_eq!(bad.problem.as_deref(), Some("Enter a whole number."));
    assert_eq!(bad.edits, edits, "a refused value changes nothing");
    edits = slicer_settings::settings_reset(&edits, Some("brim_type"));
    let v = slicer_settings::settings_view_in(&state, &req, &q, &edits, false).await.unwrap();
    assert_eq!(v.changed_count, 2);
    assert_eq!(v.edits, ed(&[("wall_loops", &["4"]), ("sparse_infill_density", &["40%"])]));

    settings_routes_only(&w);
    assert!(settings_writes(&w).is_empty(), "browsing or editing wrote something: {:?}", settings_writes(&w));
    // ONE read of each, however many times the customer looked, searched and edited.
    for path in ["/v1/slicer/schema", "/v1/slicer/preset", "/v1/slicer/presets"] {
        assert_eq!(settings_count(&w, "GET", path), 1, "{path} was asked for more than once");
    }
    assert_eq!(settings_ran(&w).len(), 3, "{:?}", settings_ran(&w));
}

#[tokio::test]
async fn the_preset_read_names_the_printer_the_vendor_and_the_three_profiles() {
    let w = world_with("settings-preset-query", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    slicer_settings::settings_view_in(&state, &acme_req(), &Default::default(), &Default::default(), false).await.unwrap();
    let ran: Vec<_> = w.hub.log.lock().unwrap().ran.iter().filter(|(_, _, p, _, _)| p == "/v1/slicer/preset").map(|(_, _, _, q, _)| q.clone()).collect();
    assert_eq!(ran.len(), 1);
    assert_eq!(ran[0]["printer"], "acme-a1");
    assert_eq!(ran[0]["vendor"], "Acme");
    assert_eq!(ran[0]["machine"], ACME_REQ_M);
    assert_eq!(ran[0]["process"], ACME_REQ_P);
    assert_eq!(ran[0]["filament"], ACME_REQ_F);
}

/// MUTANT: leave `overrides` out of `slice_body` -> the slice runs as the preset is and this goes red; or add a default `brim_type`.
#[tokio::test]
async fn slicing_with_changes_sends_one_slice_with_the_plain_body_plus_overrides() {
    let w = world_with("settings-slice", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let req = acme_req();
    let model = stw()["model_path"].as_str().unwrap().to_string();
    let mut edits = slicer_settings::Edits::new();
    for (k, val) in [("wall_loops", "4"), ("brim_type", "outer_only"), ("enable_support", "1")] {
        edits = slicer_settings::settings_set_in(&state, &req, k, &[val.to_string()], &edits).await.unwrap().edits;
    }
    assert!(settings_writes(&w).is_empty(), "editing sent something before the click");

    let s = slicer_settings::slicing_start_changed_in(&state, &model, &req, &edits).await.expect("slice started");
    assert_eq!(s.job_id, stw()["slice_accepted"]["job_id"].as_str().unwrap());
    let writes = settings_writes(&w);
    assert_eq!(writes.len(), 1, "one click, one request: {writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/slicer/slice"));
    // EXACTLY the body the phone sends, and the very one the fixture's real hub accepted.
    assert_eq!(
        writes[0].2,
        serde_json::json!({
            "model_path": model, "printer": "acme-a1", "vendor": "Acme", "machine": ACME_REQ_M, "process": ACME_REQ_P,
            "filament": ACME_REQ_F, "overrides": {"wall_loops": "4", "brim_type": "outer_only", "enable_support": "1"}
        })
    );
    let accepted = &stw()["slice_body"];
    let mut keys: Vec<&String> = writes[0].2.as_object().unwrap().keys().collect();
    let mut accepted_keys: Vec<&String> = accepted.as_object().unwrap().keys().collect();
    keys.sort();
    accepted_keys.sort();
    assert_eq!(keys, accepted_keys, "the same keys as the body the hub's own route accepted in the fixture");
    assert!(writes[0].2.get("proposals").is_none() && writes[0].2.get("request").is_none() && writes[0].2.get("locks").is_none());
    settings_routes_only(&w);
}

#[tokio::test]
async fn a_slice_with_no_changes_is_still_the_plain_slice_with_no_overrides_key() {
    let w = world_with("settings-plain", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = stw()["model_path"].as_str().unwrap().to_string();
    slicing_start_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F).await.expect("started");
    let writes = settings_writes(&w);
    assert_eq!(writes.len(), 1);
    assert!(writes[0].2.get("overrides").is_none(), "{}", writes[0].2);
    assert_eq!(settings_count(&w, "GET", "/v1/slicer/preset"), 0, "the plain slice must not ask Orca for its defaults");
}

#[tokio::test]
async fn a_change_the_presets_no_longer_hold_stops_the_click_before_anything_is_sent() {
    let w = world_with("settings-stale", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slicer_settings::slicing_start_changed_in(&state, "/m.stl", &acme_req(), &ed(&[("wall_loops", &["4"]), ("print_time", &["9"])])).await.unwrap_err();
    assert_eq!(e, "Print time no longer fit the presets you chose. Open All settings to look at them again.");
    assert!(settings_writes(&w).is_empty());
    // And a profile the hub no longer lists is the plain slice's own refusal, with nothing sent.
    let mut req = acme_req();
    req.process = "A profile that was deleted".into();
    let e = slicer_settings::slicing_start_changed_in(&state, "/m.stl", &req, &ed(&[("wall_loops", &["4"])])).await.unwrap_err();
    assert_eq!(e, slicing::CHOOSE_PRESETS);
    assert!(settings_writes(&w).is_empty());
}

#[tokio::test]
async fn a_change_orca_did_not_use_is_said_on_the_finished_slice() {
    let w = world_with("settings-unapplied", settings_handler(SettingsHub { ignores_wall_loops: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let req = acme_req();
    // Open the editor first so the kept settings list supplies the name ("Wall count").
    slicer_settings::settings_view_in(&state, &req, &Default::default(), &Default::default(), false).await.unwrap();
    match slicing_job_in(&state, "any", "Acme A1").await.unwrap() {
        slicing::JobView::Done { warnings, .. } => {
            assert!(warnings.contains(&"Orca did not use your change to Wall count: you asked for 4 and it used 2.".to_string()), "{warnings:?}");
        }
        other => panic!("{other:?}"),
    }
}

#[tokio::test]
async fn saving_the_changes_posts_one_named_preset_for_that_printer_and_starts_no_slice() {
    let w = world_with("settings-save", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let req = acme_req();
    let edits = ed(&[("wall_loops", &["5"]), ("sparse_infill_density", &["40%"])]);
    let saved = slicer_settings::my_preset_save_in(&state, &req, &edits, "  Strong   walls ", None).await.expect("saved");
    assert_eq!(saved.name, "Strong walls");
    assert!(saved.text.starts_with("Saved \"Strong walls\"."), "{}", saved.text);
    let writes = settings_writes(&w);
    assert_eq!(writes.len(), 1, "{writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/slicer/my-presets"));
    assert_eq!(
        writes[0].2,
        serde_json::json!({
            "name": "Strong walls", "printer": "acme-a1", "vendor": "Acme", "machine": ACME_REQ_M, "process": ACME_REQ_P,
            "filament": ACME_REQ_F, "overrides": {"wall_loops": "5", "sparse_infill_density": "40%"}
        })
    );
    assert_eq!(settings_count(&w, "POST", "/v1/slicer/slice"), 0, "saving must never slice");
    settings_routes_only(&w);
}

#[tokio::test]
async fn updating_the_chosen_preset_puts_the_new_changes_and_does_not_rename_it() {
    let w = world_with("settings-update", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let id = stw()["my_created"]["body"]["id"].as_str().unwrap().to_string();
    slicer_settings::my_preset_save_in(&state, &acme_req(), &ed(&[("wall_loops", &["6"])]), "Strong walls", Some(&id)).await.expect("updated");
    let writes = settings_writes(&w);
    assert_eq!(writes.len(), 1);
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("PUT", format!("/v1/slicer/my-presets/{id}").as_str()));
    assert_eq!(
        writes[0].2,
        serde_json::json!({"machine": ACME_REQ_M, "process": ACME_REQ_P, "filament": ACME_REQ_F, "vendor": "Acme", "overrides": {"wall_loops": "6"}})
    );
}

#[tokio::test]
async fn a_blank_name_or_no_changes_sends_nothing_at_all() {
    let w = world_with("settings-save-refused", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let edits = ed(&[("wall_loops", &["5"])]);
    let e = slicer_settings::my_preset_save_in(&state, &acme_req(), &edits, "   ", None).await.unwrap_err();
    assert!(e.starts_with("Give the preset a name"), "{e}");
    let e = slicer_settings::my_preset_save_in(&state, &acme_req(), &Default::default(), "Nothing", None).await.unwrap_err();
    assert!(e.starts_with("Change at least one setting first"), "{e}");
    assert!(settings_ran(&w).is_empty(), "something was sent: {:?}", settings_ran(&w));
}

#[tokio::test]
async fn a_name_the_hub_already_has_is_the_hubs_own_sentence_and_the_changes_are_still_there() {
    let w = world_with("settings-save-dup", settings_handler(SettingsHub { name_taken: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slicer_settings::my_preset_save_in(&state, &acme_req(), &ed(&[("wall_loops", &["5"])]), "strong WALLS", None).await.unwrap_err();
    assert_eq!(e, "You already have a preset called strong WALLS for this printer. Pick another name, or change the one you have.");
}

#[tokio::test]
async fn saved_presets_are_listed_and_chosen_by_reading_only() {
    let w = world_with("settings-choose", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = slicer_settings::my_presets_in(&state, "acme-a1").await.unwrap();
    assert!(v.problem.is_none());
    assert_eq!(v.presets.len(), 1);
    assert_eq!(v.presets[0].name, "Strong walls");
    let id = v.presets[0].id.clone();
    let u = slicer_settings::my_preset_use_in(&state, "acme-a1", &id).await.unwrap();
    assert_eq!(u.edits, ed(&[("wall_loops", &["6"])]));
    assert_eq!(u.picks.machine.as_deref(), Some(ACME_REQ_M));
    assert!(u.notes.is_empty());
    assert!(settings_writes(&w).is_empty(), "choosing a saved preset wrote something");
    settings_routes_only(&w);
}

#[tokio::test]
async fn a_hub_without_saved_presets_or_without_the_settings_list_says_to_update_it() {
    let w = world_with("settings-old-hub", settings_handler(SettingsHub { no_saved_presets: true, no_schema: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = slicer_settings::my_presets_in(&state, "acme-a1").await.unwrap();
    assert_eq!(v.problem.as_deref(), Some(slicer_settings::NO_SAVED_PRESETS));
    let e = slicer_settings::settings_view_in(&state, &acme_req(), &Default::default(), &Default::default(), false).await.err().unwrap();
    assert_eq!(e, slicer_settings::NO_SETTINGS_LIST);
    let e = slicer_settings::my_preset_save_in(&state, &acme_req(), &ed(&[("wall_loops", &["5"])]), "X", None).await.unwrap_err();
    assert_eq!(e, slicer_settings::NO_SETTINGS_LIST);
}

#[tokio::test]
async fn when_the_hub_cannot_read_the_presets_the_editor_is_view_only_with_the_hubs_words_and_try_again_asks_again() {
    let refuses = Arc::new(std::sync::atomic::AtomicBool::new(true));
    let w = world_with("settings-no-values", settings_handler(SettingsHub { preset_refuses: refuses.clone(), ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let req = acme_req();
    let v = slicer_settings::settings_view_in(&state, &req, &Default::default(), &Default::default(), false).await.unwrap();
    assert_eq!(v.banners[0].tone, "bad");
    assert!(v.banners[0].text.contains("No machine preset named 'Nope'"), "the hub's own sentence: {}", v.banners[0].text);
    // Nothing can be changed, so a click is refused in words.
    let e = slicer_settings::slicing_start_changed_in(&state, "/m.stl", &req, &ed(&[("wall_loops", &["4"])])).await.unwrap_err();
    assert!(e.starts_with("Couldn't") || e.contains("No machine preset"), "{e}");
    assert!(settings_writes(&w).is_empty());
    // The failure was not kept: once the hub can answer, "Try again" gets the real thing.
    refuses.store(false, Ordering::SeqCst);
    let v = slicer_settings::settings_view_in(&state, &req, &Default::default(), &Default::default(), true).await.unwrap();
    assert!(v.banners.is_empty(), "{:?}", v.banners);
    assert_eq!(settings_count(&w, "GET", "/v1/slicer/preset"), 3, "two refusals (view, start) and the retry");
}

// ------------------------------------------------------------------------------- rename and delete a saved preset

fn preset_id() -> String {
    stw()["my_created"]["body"]["id"].as_str().unwrap().to_string()
}

/// MUTANT: send the whole preset body (or the wrong verb/path) from `my_preset_rename_in` -> the exact-request assertion goes red.
/// MUTANT: skip the re-read of the list in `list_after` -> `saved.presets[0].name` is still the old name.
#[tokio::test]
async fn renaming_sends_one_put_with_only_the_new_name_and_shows_the_hubs_list() {
    let w = world_with("settings-rename", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let id = preset_id();
    let r = slicer_settings::my_preset_rename_in(&state, "acme-a1", &id, "  PETG   strong ").await.expect("renamed");
    assert_eq!(r.note, "Renamed to \u{201C}PETG strong\u{201D}.");
    assert_eq!(r.saved.presets.len(), 1);
    assert_eq!(r.saved.presets[0].name, "PETG strong", "the list is the hub's list after the rename");
    let writes = settings_writes(&w);
    assert_eq!(writes.len(), 1, "{writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("PUT", format!("/v1/slicer/my-presets/{id}").as_str()));
    assert_eq!(writes[0].2, serde_json::json!({"name": "PETG strong"}), "a rename sends the name and nothing else");
    assert_eq!(settings_count(&w, "GET", "/v1/slicer/my-presets"), 1, "the list was read again");
    assert_eq!(settings_count(&w, "POST", "/v1/slicer/slice"), 0);
    settings_routes_only(&w);
}

/// MUTANT: drop the `confirmed` check in `my_preset_delete_in` -> the unconfirmed call reaches the hub and this goes red.
#[tokio::test]
async fn deleting_sends_one_delete_and_only_after_the_customer_confirmed() {
    let w = world_with("settings-delete", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let id = preset_id();
    let e = slicer_settings::my_preset_delete_in(&state, "acme-a1", &id, "Strong walls", false).await.unwrap_err();
    assert_eq!(e, "Nothing was deleted. Answer the question first.");
    assert!(settings_ran(&w).is_empty(), "something was sent before the customer said yes: {:?}", settings_ran(&w));
    let r = slicer_settings::my_preset_delete_in(&state, "acme-a1", &id, "Strong walls", true).await.expect("deleted");
    assert_eq!(r.note, "Deleted \u{201C}Strong walls\u{201D}. The settings on screen are not changed.");
    assert!(r.saved.presets.is_empty(), "the list is the hub's list after the delete");
    let writes = settings_writes(&w);
    assert_eq!(writes.len(), 1, "{writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("DELETE", format!("/v1/slicer/my-presets/{id}").as_str()));
    settings_routes_only(&w);
}

#[tokio::test]
async fn a_refused_rename_or_delete_is_the_hubs_own_sentence() {
    let w = world_with("settings-rename-refused", settings_handler(SettingsHub { rename_taken: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slicer_settings::my_preset_rename_in(&state, "acme-a1", &preset_id(), "strong WALLS").await.unwrap_err();
    assert_eq!(e, "You already have a preset called strong WALLS for this printer. Pick another name, or change the one you have.");

    let w = world_with("settings-delete-gone", settings_handler(SettingsHub { preset_gone: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slicer_settings::my_preset_delete_in(&state, "acme-a1", &preset_id(), "Strong walls", true).await.unwrap_err();
    assert_eq!(e, "That preset is not there any more. Pull down to refresh your presets.");
}

#[tokio::test]
async fn a_blank_or_too_long_new_name_sends_nothing_and_an_old_hub_says_to_update() {
    let w = world_with("settings-rename-blank", settings_handler(SettingsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slicer_settings::my_preset_rename_in(&state, "acme-a1", &preset_id(), "   ").await.unwrap_err();
    assert_eq!(e, "Give the preset a name.");
    let e = slicer_settings::my_preset_rename_in(&state, "acme-a1", &preset_id(), &"x".repeat(61)).await.unwrap_err();
    assert_eq!(e, "Keep the name to 60 characters or fewer.");
    assert!(settings_ran(&w).is_empty(), "{:?}", settings_ran(&w));

    let w = world_with("settings-rename-old-hub", settings_handler(SettingsHub { no_saved_presets: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slicer_settings::my_preset_delete_in(&state, "acme-a1", &preset_id(), "X", true).await.unwrap_err();
    assert_eq!(e, slicer_settings::NO_SAVED_PRESETS);
}
