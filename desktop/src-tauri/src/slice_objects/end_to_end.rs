// One object's own settings and height ranges, end to end through a real (fake) hub and the real RELAY client. Included from
// `lib.rs`'s test module so it can use its fixtures (`world_with`, `paired_state`) and the settings editor's (`stw`, `acme_req`).
// Every answer is the hub's own: `slice_objects_wire.json` (from `make-slice-objects-fixture.py`: the hub's `list_objects`,
// its key lists and its own refusal) and `slicer_settings_wire.json` (its settings list and presets).
//
// THE RULES PINNED HERE: listing the objects is ONE read and writes nothing; editing is local; the Slice button's request carries
// the edits in `objects`, exactly the array the hub took in the fixture, and carries NO `objects` key when nothing was changed;
// a change of plate drops the edits before they can reach another object; and the hub's refusal is shown line by line.
// Nothing here reaches a printer, the start route or the queue. No real printer, no live hub.

const OBJECTS_WIRE: &str = include_str!("../../tests/fixtures/slice_objects_wire.json");

fn sow() -> serde_json::Value {
    serde_json::from_str(OBJECTS_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct ObjectsHub {
    /// The slice itself is refused with the hub's own 422 and its per-setting `refused` list.
    refuse_slice: bool,
    /// The hub is from before the objects route: aiohttp's plain-text 404.
    no_objects_route: bool,
}

fn objects_handler(cfg: ObjectsHub) -> relay::fake::Handler {
    use serde_json::json;
    let w = stw();
    let s = sw();
    let o = sow();
    Arc::new(move |method, path, _query, body| match (method, path) {
        ("GET", "/v1/printers") => (200, s["printers"].clone()),
        ("GET", "/v1/slicer/presets") => (200, w["presets"].clone()),
        ("GET", "/v1/slicer/schema") => (200, w["schema"].clone()),
        ("GET", "/v1/slicer/preset") => (200, w["preset"].clone()),
        ("POST", "/v1/slicer/objects") if cfg.no_objects_route => (404, json!("404: Not Found")),
        // The hub reads the plate the body names: plate 2 lists only the objects on it.
        ("POST", "/v1/slicer/objects") if body["plate"] == json!(2) => {
            let mut l = o["list"].clone();
            l["objects"] = json!([o["list"]["objects"][1].clone()]);
            (200, l)
        }
        ("POST", "/v1/slicer/objects") => (200, o["list"].clone()),
        ("POST", "/v1/slicer/slice") if cfg.refuse_slice => (o["refusal"]["status"].as_u64().unwrap() as u16, o["refusal"]["body"].clone()),
        ("POST", "/v1/slicer/slice") => (202, w["slice_accepted"].clone()),
        ("POST", "/v1/ask/slice") => (202, json!({"started": false, "message": "ok", "ai": {}, "changes": []})),
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}

fn objects_ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect()
}

fn objects_writes(w: &World) -> Vec<(String, String, serde_json::Value)> {
    objects_ran(w).into_iter().filter(|(m, p, _)| m != "GET" && p != "/v1/slicer/objects").collect()
}

/// THE ROUTE TABLE. Nothing here reaches a printer, a printer's command route, the start route or the queue.
fn objects_routes_only(w: &World) {
    let ran = objects_ran(w);
    assert!(!ran.is_empty(), "the hub saw nothing, so this proves nothing");
    for (m, p, _) in &ran {
        let ok = matches!(
            (m.as_str(), p.as_str()),
            ("GET", "/v1/printers")
                | ("GET", "/v1/slicer/presets")
                | ("GET", "/v1/slicer/schema")
                | ("GET", "/v1/slicer/preset")
                | ("POST", "/v1/slicer/objects")
                | ("POST", "/v1/slicer/slice")
                | ("POST", "/v1/ask/slice")
        );
        assert!(ok, "the objects screen sent {m} {p}");
        for never in ["/start", "/pause", "/cancel", "/stop", "/commands", "/v1/printers/", "/v1/queue"] {
            assert!(!p.contains(never), "the objects screen reached {p}");
        }
    }
}

fn objects_model() -> String {
    sow()["model_path"].as_str().unwrap().to_string()
}

fn plate_two() -> slice_plate::PlateInput {
    slice_plate::PlateInput { options: slice_plate::PlateOptions { plate: 2, ..Default::default() }, known_count: Some(3) }
}

async fn start_plain(state: &AppState, plate: Option<&slice_plate::PlateInput>) -> Result<slicing::Started, String> {
    slicing_start_with_in(state, &objects_model(), "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, plate).await
}

/// LISTING WRITES NOTHING. Opening the screen is ONE `POST /v1/slicer/objects` (a read) naming the file, and asking again, or
/// looking at an object, or choosing a value, sends nothing more. MUTANT: have `open_in` skip the held list, or start a slice.
#[tokio::test]
async fn listing_the_objects_is_one_read_and_looking_and_editing_write_nothing() {
    let w = world_with("objects-list", objects_handler(ObjectsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = slice_objects::open_in(&state, &objects_model(), 0).await.expect("listed");
    assert_eq!(v.objects.iter().map(|o| o.name.as_str()).collect::<Vec<_>>(), vec!["a.stl", "b.stl"]);
    assert_eq!(v.row.subtitle, "2 objects. Give one its own settings, or settings for a range of heights.");
    let again = slice_objects::open_in(&state, &objects_model(), 0).await.expect("listed again");
    assert_eq!(again.objects.len(), 2);
    let asked: Vec<_> = objects_ran(&w).into_iter().filter(|(_, p, _)| p == "/v1/slicer/objects").collect();
    assert_eq!(asked.len(), 1, "the list is asked for once per file and plate: {asked:?}");
    assert_eq!(asked[0].2, serde_json::json!({"model_path": objects_model()}), "no plate key for every plate");

    // Looking and editing: reads of the settings list at most, and no write.
    let req = acme_req();
    let obj = slice_objects::view_in(&state, 4, None).unwrap();
    assert_eq!(obj.title, "b.stl");
    assert_eq!(obj.own.iter().map(|l| l.key.as_str()).collect::<Vec<_>>(), vec!["extruder", "wall_loops"]);
    let picker = slice_objects::settings_view_in(&state, &req, 4, None, "").await.unwrap();
    let keys: Vec<String> = picker.sections.iter().flat_map(|s| s.groups.iter().flat_map(|g| g.rows.iter().map(|r| r.key.clone()))).collect();
    assert!(keys.contains(&"sparse_infill_density".to_string()) && keys.contains(&"wall_loops".to_string()), "{keys:?}");
    assert!(!keys.contains(&"skirt_loops".to_string()), "a whole-plate setting is not offered on an object: {keys:?}");
    let r = slice_objects::set_in(&state, &req, 4, None, "wall_loops", &["5".to_string()]).await.unwrap();
    assert_eq!(r.problem, None);
    assert_eq!(r.row.pill.as_deref(), Some("1 changed"));
    assert!(objects_writes(&w).is_empty(), "editing sent something before the click: {:?}", objects_writes(&w));
    objects_routes_only(&w);
}

/// A plate number is named in the objects request, and the old hub's plain 404 is said in words.
#[tokio::test]
async fn the_plate_being_sliced_is_named_and_an_old_hub_is_told_to_update() {
    let w = world_with("objects-plate", objects_handler(ObjectsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = slice_objects::open_in(&state, &objects_model(), 2).await.unwrap();
    assert_eq!(v.objects.iter().map(|o| o.name.as_str()).collect::<Vec<_>>(), vec!["b.stl"], "plate 2 lists only its objects");
    let asked = objects_ran(&w).into_iter().find(|(_, p, _)| p == "/v1/slicer/objects").unwrap();
    assert_eq!(asked.2["plate"], serde_json::json!(2));

    let w = world_with("objects-old", objects_handler(ObjectsHub { no_objects_route: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slice_objects::open_in(&state, &objects_model(), 0).await.unwrap_err();
    assert_eq!(e, slice_objects::HUB_TOO_OLD);
    // A failed look is not remembered: the next open asks again.
    assert_eq!(objects_ran(&w).iter().filter(|(_, p, _)| p == "/v1/slicer/objects").count(), 1);
    let _ = slice_objects::open_in(&state, &objects_model(), 0).await;
    assert_eq!(objects_ran(&w).iter().filter(|(_, p, _)| p == "/v1/slicer/objects").count(), 2);
}

/// A SLICE CARRIES THE EDITS, in the array the hub took; and a slice with no edits carries no `objects` key, so it is the slice
/// it always was. MUTANT: drop `attach` in `slicing_start_with_in`, or send `objects: []` when nothing changed.
#[tokio::test]
async fn a_slice_carries_the_edits_exactly_and_an_unedited_one_carries_none() {
    let w = world_with("objects-slice", objects_handler(ObjectsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    // Nothing edited: the plain slice.
    start_plain(&state, None).await.expect("started");
    assert!(objects_writes(&w)[0].2.get("objects").is_none(), "{}", objects_writes(&w)[0].2);

    slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    let req = acme_req();
    let s = |k: &str, v: &str| vec![k.to_string(), v.to_string()];
    let _ = s;
    slice_objects::set_in(&state, &req, 4, None, "wall_loops", &["5".into()]).await.unwrap();
    slice_objects::set_in(&state, &req, 4, None, "sparse_infill_density", &["100%".into()]).await.unwrap();
    slice_objects::clear_in(&state, 4, None, "extruder");
    assert_eq!(slice_objects::add_range_in(&state, 4, "12", "20").problem, None);
    slice_objects::set_in(&state, &req, 4, Some(1), "layer_height", &["0.12".into()]).await.unwrap();
    slice_objects::set_in(&state, &req, 4, Some(1), "wall_loops", &["4".into()]).await.unwrap();
    assert_eq!(objects_writes(&w).len(), 1, "editing wrote nothing");

    start_plain(&state, None).await.expect("started");
    let writes = objects_writes(&w);
    assert_eq!(writes.len(), 2);
    assert_eq!(writes[1].2["objects"], sow()["accepted"], "the array the hub's own check took");
    // The rest of the body is the plain slice, untouched.
    let mut rest = writes[1].2.clone();
    rest.as_object_mut().unwrap().remove("objects");
    assert_eq!(rest, writes[0].2);

    // The same edits ride a slice with settings changes, and the assistant's two requests.
    slicer_settings::slicing_start_changed_with_in(&state, &objects_model(), &req, &ed(&[("wall_loops", &["4"])]), None).await.unwrap();
    assert_eq!(objects_writes(&w)[2].2["objects"], sow()["accepted"]);
    assert_eq!(objects_writes(&w)[2].2["overrides"], serde_json::json!({"wall_loops": "4"}));
    slice_ask::ask_in(&state, &objects_model(), &req, &slicer_settings::Edits::new(), None, "stronger", None).await.unwrap();
    assert_eq!(objects_writes(&w)[3].1, "/v1/ask/slice");
    assert_eq!(objects_writes(&w)[3].2["objects"], sow()["accepted"]);
    objects_routes_only(&w);
}

/// MUTANT: leave the edits when the plate changes (take the `sync` out of `for_request`, or of `row_in`).
#[tokio::test]
async fn a_change_of_plate_clears_the_edits_before_a_slice_can_carry_them() {
    let w = world_with("objects-plate-change", objects_handler(ObjectsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    slice_objects::set_in(&state, &acme_req(), 4, None, "wall_loops", &["5".into()]).await.unwrap();
    assert_eq!(slice_objects::row_in(&state, &objects_model(), 0).pill.as_deref(), Some("1 changed"));
    // The screen noticed: another plate, and the row says no edits.
    let row = slice_objects::row_in(&state, &objects_model(), 2);
    assert_eq!(row.pill, None);
    assert_eq!(row.subtitle, slice_objects::SUBTITLE_UNREAD, "the list was for the old plate");
    // Even a slice that never asked the row: edit, then slice another plate straight away.
    slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    slice_objects::set_in(&state, &acme_req(), 4, None, "wall_loops", &["5".into()]).await.unwrap();
    start_plain(&state, Some(&plate_two())).await.expect("started");
    let last = objects_writes(&w).pop().unwrap().2;
    assert!(last.get("objects").is_none(), "an edit for plate 0 went with a slice of plate 2: {last}");
    assert_eq!(last["plate"], serde_json::json!({"plate": 2}));
    // And another file does the same.
    slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    slice_objects::set_in(&state, &acme_req(), 4, None, "wall_loops", &["5".into()]).await.unwrap();
    slicing_start_with_in(&state, "/Desktop/Other.3mf", "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.unwrap();
    assert!(objects_writes(&w).pop().unwrap().2.get("objects").is_none());
}

/// A SETTING OUTSIDE THE HUB'S LIST IS NEVER SENT, and is said at the control. MUTANT: take the list check out of `set_in` or
/// out of `Held::request`.
#[tokio::test]
async fn a_setting_the_hub_does_not_list_is_refused_at_the_control_and_never_sent() {
    let w = world_with("objects-keys", objects_handler(ObjectsHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    let req = acme_req();
    let r = slice_objects::set_in(&state, &req, 4, None, "skirt_loops", &["3".into()]).await.unwrap();
    assert!(r.problem.unwrap().ends_with("is not a setting one object can have of its own. Change it in the print settings instead."));
    assert_eq!(r.row.pill, None, "nothing was kept");
    // A value the settings list refuses is said too, and kept nowhere.
    let r = slice_objects::set_in(&state, &req, 4, None, "sparse_infill_density", &["150".into()]).await.unwrap();
    assert!(r.problem.is_some() && r.row.pill.is_none());
    // Even if one were somehow held, the click that slices refuses and sends nothing.
    state.slice_objects.lock().unwrap().set_object_setting(4, "skirt_loops", slice_objects::ObjVal::one("3"));
    let e = start_plain(&state, None).await.unwrap_err();
    assert!(e.contains("Nothing was sliced") && e.contains("b.stl: Skirt loops"), "{e}");
    assert!(objects_writes(&w).is_empty(), "a refused click sent something: {:?}", objects_writes(&w));
}

/// A REFUSAL IS SHOWN: the hub's headline, its fix, and each setting's sentence under it, naming the object.
#[tokio::test]
async fn the_hubs_refusal_is_shown_line_by_line() {
    let w = world_with("objects-refused", objects_handler(ObjectsHub { refuse_slice: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    slice_objects::set_in(&state, &acme_req(), 4, None, "wall_loops", &["5".into()]).await.unwrap();
    let e = start_plain(&state, None).await.unwrap_err();
    let b = &sow()["refusal"]["body"];
    let lines: Vec<&str> = e.lines().collect();
    assert_eq!(lines[0], format!("{} {}", b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap()));
    assert_eq!(lines.len(), 3, "{e}");
    for (line, r) in lines[1..].iter().zip(b["refused"].as_array().unwrap()) {
        assert_eq!(*line, format!("{}: {}", r["where"].as_str().unwrap(), r["reason"].as_str().unwrap()));
    }
    assert!(lines[1].contains("applies to the whole plate"), "{e}");
    // The edits are still there to fix.
    assert_eq!(slice_objects::row_in(&state, &objects_model(), 0).pill.as_deref(), Some("1 changed"));
}
