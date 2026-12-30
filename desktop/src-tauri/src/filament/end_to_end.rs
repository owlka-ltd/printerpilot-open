// Filament, end to end through the real command bodies, a real (fake) hub and the real client. Included from `lib.rs`'s
// test module so it can use its fixtures (`paired_state`, `World`).

fn filament_handler(has_route: bool) -> relay::fake::Handler {
    Arc::new(move |method, path, _q, body| match (method, path) {
        ("GET", "/v1/printers/sv08/filament") if has_route => (
            200,
            serde_json::json!({"printer_id": "sv08", "slots": [
                {"slot": 0, "loaded": null, "reel": null, "can_adopt": false, "slot_unreported": true}]}),
        ),
        ("GET", "/v1/printers/u1/filament") if has_route => (
            200,
            serde_json::json!({"printer_id": "u1", "slots": [
                {"slot": 1, "loaded": {"type": "PLA"}, "can_adopt": false, "reel": {
                    "id": "reel-9", "name": "Overture PLA", "state": "active", "confidence_text": "Counted.",
                    "remaining": {"grams": 300.0, "metres": 100.0, "margin_g": 9.0, "margin_m": 3.0}, "spool_weight_g": 210.0}}]}),
        ),
        ("PUT", "/v1/printers/sv08/filament/0") => {
            assert_eq!(*body, serde_json::json!({"colour_hex": "#1E90FF"}), "a colour and nothing else: no reel_id");
            (200, serde_json::json!({"id": "reel-9", "colour_hex": "#1E90FF"}))
        }
        ("PUT", "/v1/printers/sv08/filament/3") => (
            409,
            serde_json::json!({"reason": "There is no reel in that slot to give a colour to.", "fix": "Add the reel first, then set its colour."}),
        ),
        ("POST", "/v1/filament/reels/reel-9/weigh") => {
            assert_eq!(*body, serde_json::json!({"remaining_g": 250.0}));
            (200, serde_json::json!({"id": "reel-9"}))
        }
        ("PUT", "/v1/printers/u1/filament/3/fullness") => {
            assert_eq!(*body, serde_json::json!({"fraction": 0.75}));
            (200, serde_json::json!({"slot": 3, "fullness_ask": false}))
        }
        ("PUT", "/v1/printers/u1/filament/4/fullness") => (
            409,
            serde_json::json!({"reason": "Slot 4 already has a reel.", "fix": "Weigh that reel instead."}),
        ),
        ("POST", "/v1/filament/reels") => {
            assert_eq!(*body, serde_json::json!({"material": "PETG", "printer_id": "sv08", "slot": 0, "start_weight_g": 800.0}));
            (201, serde_json::json!({"id": "reel-10"}))
        }
        _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
    })
}

async fn filament_world(name: &str, has_route: bool) -> (World, AppState) {
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: filament_handler(has_route) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    let w = World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    (w, state)
}

/// MUTANT: `Hub::printer_filament` returns the 404 as an error, or the weigh goes to another path.
#[tokio::test]
async fn the_card_reads_the_hub_and_both_writes_reach_the_ledger_routes_and_nothing_else() {
    let (w, state) = filament_world("filament-ok", true).await;
    let v = printer_filament_in(&state, "u1").await.unwrap().expect("a card");
    assert_eq!(v.rows[0].reel.as_ref().unwrap().headline, "about 300 g left (100 m), give or take 9 g");
    filament_weigh_in(&state, "reel-9", "250").await.unwrap();
    filament_add_reel_in(&state, "sv08", 0, "PETG", "800").await.unwrap();
    assert!(filament_weigh_in(&state, "reel-9", "lots").await.is_err());
    let log = w.hub.log.lock().unwrap();
    let seen: Vec<(String, String)> = log.ran.iter().map(|(_, m, p, _, _)| (m.clone(), p.clone())).collect();
    assert_eq!(
        seen,
        [
            ("GET", "/v1/printers/u1/filament"),
            ("POST", "/v1/filament/reels/reel-9/weigh"),
            ("POST", "/v1/filament/reels"),
        ]
        .map(|(a, b)| (a.to_string(), b.to_string())),
        "the bad weight never left this computer, and no printer command was sent"
    );
}

/// A hub without the route: no card, no error.
#[tokio::test]
async fn a_hub_without_the_filament_route_gives_no_card() {
    let (_w, state) = filament_world("filament-404", false).await;
    assert!(printer_filament_in(&state, "u1").await.unwrap().is_none());
}

/// WAVE 3 (a). The hub-only save is a PUT of the colour alone to the slot's filament route, and the hub's refusal comes back
/// in its own words. MUTANT: send it as a printer command, add a `reel_id`, drop the `fix`, or accept a bad colour -> red.
#[tokio::test]
async fn saving_a_hub_colour_is_one_put_with_the_colour_and_a_refusal_keeps_the_hubs_words() {
    let (w, state) = filament_world("filament-colour", true).await;
    filament_save_colour_in(&state, "sv08", 0, "1e90ff").await.unwrap();
    let e = filament_save_colour_in(&state, "sv08", 3, "#1E90FF").await.unwrap_err();
    assert_eq!(e, "There is no reel in that slot to give a colour to. Add the reel first, then set its colour.");
    assert!(filament_save_colour_in(&state, "sv08", 0, "blueish").await.is_err());
    let log = w.hub.log.lock().unwrap();
    let seen: Vec<(String, String)> = log.ran.iter().map(|(_, m, p, _, _)| (m.clone(), p.clone())).collect();
    assert_eq!(
        seen,
        [("PUT", "/v1/printers/sv08/filament/0"), ("PUT", "/v1/printers/sv08/filament/3")].map(|(a, b)| (a.to_string(), b.to_string())),
        "the bad colour never left this computer, and no printer command was sent"
    );
}

/// MUTANT: `Hub::set_fullness` sends a POST, or to a path other than `/filament/{slot}/fullness`, or swallows the hub's refusal
/// (the reason and the fix must reach the screen word for word).
#[tokio::test]
async fn a_fullness_tap_is_one_put_to_the_slot_and_a_refusal_comes_back_in_the_hubs_words() {
    let (w, state) = filament_world("filament-fullness", true).await;
    let tap = |slot: i64, fraction: f64| crate::filament::FullnessAnswer { printer_id: "u1".into(), slot, fraction };
    filament_fullness_in(&state, &tap(3, 0.75)).await.unwrap();
    let why = filament_fullness_in(&state, &tap(4, 0.5)).await.unwrap_err();
    assert!(why.contains("Slot 4 already has a reel.") && why.contains("Weigh that reel instead."), "{why}");
    assert!(filament_fullness_in(&state, &tap(3, 2.0)).await.is_err(), "not a fraction: never sent");
    let log = w.hub.log.lock().unwrap();
    let seen: Vec<(String, String)> = log.ran.iter().map(|(_, m, p, _, _)| (m.clone(), p.clone())).collect();
    assert_eq!(
        seen,
        [("PUT", "/v1/printers/u1/filament/3/fullness"), ("PUT", "/v1/printers/u1/filament/4/fullness")]
            .map(|(a, b)| (a.to_string(), b.to_string())),
    );
}
