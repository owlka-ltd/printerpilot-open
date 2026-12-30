// The several-designs screen, end to end through the real command bodies, a real (fake) hub and the real client. Included from
// `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`).
//
// WHAT THESE PIN: that asking sends ONE request with the exact body; that a picture is fetched for EACH option and drawn from the
// bytes the hub sent; that choosing sends ONE choose request however often it is pressed, and what it opens; that a set nobody
// chose is discarded (and one that was chosen is not); and that a refusal reaches the screen in the hub's words.

use crate::design_options as dopt;

fn dopt_options_wire() -> serde_json::Value {
    ask_wire("design-options")
}

#[derive(Clone, Default)]
struct OptionsHub {
    /// Every ask route answers a missing-route 404 (a hub too old to have the route).
    old_hub: bool,
    /// The ask is refused with the hub's own reason, fix and rejected lines.
    refuse_ask: bool,
    /// The ask succeeds but nothing got through the checks.
    none_got_through: bool,
    /// The choose is refused: the set has gone.
    refuse_choose: bool,
    /// A picture is not a model the app can read.
    garbage_picture: bool,
}

fn dopt_handler(cfg: OptionsHub) -> relay::fake::Handler {
    use base64::Engine as _;
    let stl = base64::engine::general_purpose::STANDARD.encode(shapes::stl::cuboid([0.0; 3], [60.0, 40.0, 6.0]));
    let junk = base64::engine::general_purpose::STANDARD.encode(b"not a model");
    Arc::new(move |method, path, _q, body| {
        if cfg.old_hub && path.starts_with("/v1/ask") {
            return (404, serde_json::Value::Null);
        }
        match (method, path) {
            ("POST", "/v1/ask/design/options") if cfg.refuse_ask => (
                422,
                cj!({"reason": "No AI is set up on this hub, so I cannot write designs.", "fix": "Sign in to Claude on the Mac running the hub.",
                     "rejected": [{"reason": "The brief is too short to design from."}]}),
            ),
            ("POST", "/v1/ask/design/options") if cfg.none_got_through => (
                200,
                cj!({"created": false, "message": "None of the designs I wrote would print, so I am not showing any. Nothing was made."}),
            ),
            ("POST", "/v1/ask/design/options") => (200, dopt_options_wire()),
            ("GET", p) if p.starts_with("/v1/ask/design/options/os-c31d893dc7/") && p.ends_with("/model") => {
                (200, cj!({"content_type": "model/stl", "data_b64": if cfg.garbage_picture { junk.clone() } else { stl.clone() }}))
            }
            ("POST", "/v1/ask/design/options/os-c31d893dc7/choose") if cfg.refuse_choose => {
                (404, cj!({"reason": "No such set of options.", "fix": ""}))
            }
            ("POST", "/v1/ask/design/options/os-c31d893dc7/choose") => {
                let mut chosen = ask_wire("design-option-chosen");
                chosen["message"] = cj!(format!("Started from option {}: Upright tower.", body["option"]));
                (201, chosen)
            }
            ("POST", "/v1/ask/design/options/os-c31d893dc7/discard") => (200, cj!({"discarded": "os-c31d893dc7"})),
            _ => (404, cj!({"reason": "no such route", "fix": ""})),
        }
    })
}

async fn dopt_world(name: &str, cfg: OptionsHub, delay: Duration) -> World {
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay, handler: dopt_handler(cfg) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
}

/// Everything the hub saw. Every request must be one of this screen's four routes, and none may reach a printer, a queue, a
/// slicer, the chat routes or any other ask.
fn dopt_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
    let log = w.hub.log.lock().unwrap();
    let out: Vec<_> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
    for (m, p, _) in &out {
        assert!(p.starts_with("/v1/ask/design/options"), "the screen sent {m} {p}");
        for never in ["/start", "/pause", "/cancel", "/stop", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/chat"] {
            assert!(!p.contains(never), "the screen reached {p}");
        }
    }
    out
}

fn dopt_count(w: &World, method: &str, suffix: &str) -> usize {
    dopt_traffic(w).iter().filter(|(m, p, _)| m == method && p.ends_with(suffix)).count()
}

const DOPT_SET: &str = "os-c31d893dc7";
const DOPT_ASK: &str = "/v1/ask/design/options";

#[tokio::test]
async fn asking_sends_one_request_with_the_exact_body_and_holds_the_set() {
    let w = dopt_world("dopt-ask", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = ask_options_in(&state, "  A desk tidy for pens ", "  ", None).await.expect("offered");
    assert!(v.offered);
    assert_eq!(v.options.len(), 3);
    assert_eq!(v.option_set.as_deref(), Some(DOPT_SET));
    let t = dopt_traffic(&w);
    assert_eq!(t.len(), 1, "one ask, nothing else yet: {t:?}");
    assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", DOPT_ASK));
    assert_eq!(t[0].2, cj!({"request": "A desk tidy for pens"}), "the words trimmed; blank answers and no printer or count");
    assert!(state.options.lock().unwrap().holds(DOPT_SET, Some(3)), "the set is held so it can be drawn, chosen or thrown away");
}

#[tokio::test]
async fn what_the_customer_wants_different_is_sent_as_answers_on_the_next_ask() {
    let w = dopt_world("dopt-answers", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_in(&state, "A desk tidy", "Taller, with a slot for a phone", None).await.expect("offered");
    assert_eq!(dopt_traffic(&w)[0].2, cj!({"request": "A desk tidy", "answers": "Taller, with a slot for a phone"}));
}

#[tokio::test]
async fn nothing_is_asked_of_the_hub_for_empty_words() {
    let w = dopt_world("dopt-empty", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert_eq!(ask_options_in(&state, "   \n", "", None).await.unwrap_err(), dopt::NEEDS_WORDS);
    assert!(dopt_traffic(&w).is_empty());
}

#[tokio::test]
async fn pressing_ask_twice_at_once_sends_one_ask_and_the_second_press_is_told_why() {
    let w = dopt_world("dopt-ask-twice", OptionsHub::default(), Duration::from_millis(100)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    // A timeout, so that a missing guard FAILS here instead of leaving the run waiting on a hub that is asked twice.
    let both = tokio::time::timeout(Duration::from_secs(20), async { tokio::join!(ask_options_in(&state, "A desk tidy", "", None), ask_options_in(&state, "A desk tidy", "", None)) });
    let (a, b) = both.await.expect("two presses at once must not leave the screen waiting");
    let (ok, err) = match (a, b) {
        (Ok(v), Err(e)) | (Err(e), Ok(v)) => (v, e),
        other => panic!("exactly one of the two presses asks: {other:?}"),
    };
    assert!(ok.offered);
    assert_eq!(err, dopt::ALREADY_ASKING);
    assert_eq!(dopt_count(&w, "POST", DOPT_ASK), 1, "the model is asked once");
    // and the flag is down again: a later ask goes through (and throws the first set away, see below)
    ask_options_in(&state, "A desk tidy", "", None).await.expect("asked again");
}

#[tokio::test]
async fn asking_again_throws_the_set_on_offer_away_first() {
    let w = dopt_world("dopt-reask", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    assert_eq!(dopt_count(&w, "POST", "/discard"), 0);
    ask_options_in(&state, "A desk tidy", "taller", None).await.unwrap();
    let order: Vec<String> = dopt_traffic(&w).iter().map(|(m, p, _)| format!("{m} {p}")).collect();
    assert_eq!(
        order,
        [format!("POST {DOPT_ASK}"), format!("POST {DOPT_ASK}/{DOPT_SET}/discard"), format!("POST {DOPT_ASK}")],
        "asking again means none of those"
    );
}

#[tokio::test]
async fn a_picture_is_fetched_for_each_option_and_drawn_from_the_bytes_the_hub_sent() {
    let w = dopt_world("dopt-pictures", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    for o in &v.options {
        let p = ask_option_picture_in(&state, DOPT_SET, o.n).await.expect("drawn");
        assert_eq!(p.id, o.n.to_string());
        assert_eq!(p.part.triangle_count, 12, "the cuboid the hub sent was read, not an empty placeholder");
    }
    let got: Vec<String> = dopt_traffic(&w).iter().filter(|(m, ..)| m == "GET").map(|(_, p, _)| p.clone()).collect();
    assert_eq!(got, (1..=3).map(|n| format!("{DOPT_ASK}/{DOPT_SET}/{n}/model")).collect::<Vec<_>>(), "one read per option, in order");
}

#[tokio::test]
async fn a_picture_of_a_set_no_longer_on_offer_or_an_option_it_does_not_have_asks_the_hub_nothing() {
    let w = dopt_world("dopt-pic-gone", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert_eq!(ask_option_picture_in(&state, DOPT_SET, 1).await.unwrap_err(), dopt::SET_GONE, "nothing is on offer yet");
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    assert_eq!(ask_option_picture_in(&state, DOPT_SET, 9).await.unwrap_err(), dopt::SET_GONE);
    assert_eq!(ask_option_picture_in(&state, "os-other", 1).await.unwrap_err(), dopt::SET_GONE);
    assert_eq!(ask_option_picture_in(&state, "../etc", 1).await.unwrap_err(), dopt::SET_GONE);
    assert_eq!(dopt_traffic(&w).len(), 1, "only the ask");
}

#[tokio::test]
async fn a_model_the_app_cannot_read_is_a_quiet_sentence_for_that_option_only() {
    let w = dopt_world("dopt-pic-junk", OptionsHub { garbage_picture: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    assert_eq!(ask_option_picture_in(&state, DOPT_SET, 2).await.unwrap_err(), dopt::PICTURE_FAILED);
    assert!(state.options.lock().unwrap().holds(DOPT_SET, Some(2)), "the set is still on offer; only its picture failed");
}

#[tokio::test]
async fn choosing_sends_exactly_one_choose_request_however_often_it_is_pressed_and_opens_the_design() {
    let w = dopt_world("dopt-choose", OptionsHub::default(), Duration::from_millis(100)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    let all = tokio::time::timeout(Duration::from_secs(20), async {
        tokio::join!(
            ask_option_choose_in(&state, DOPT_SET, 2),
            ask_option_choose_in(&state, DOPT_SET, 2),
            ask_option_choose_in(&state, DOPT_SET, 3)
        )
    });
    let (a, b, c) = all.await.expect("three presses at once must not leave the screen waiting");
    let results = [a, b, c];
    let made: Vec<&dopt::ChosenView> = results.iter().filter_map(|r| r.as_ref().ok()).collect();
    assert_eq!(made.len(), 1, "exactly one press chose: {results:?}");
    assert_eq!(made[0].design, "upright-tower-dcfc3f", "the id the workbench opens");
    assert_eq!(made[0].message, "Started from option 2: Upright tower.");
    assert_eq!(made[0].note.as_deref(), Some(dopt::NO_STEPS_NOTE));
    for r in results.iter().filter_map(|r| r.as_ref().err()) {
        assert_eq!(r, dopt::ALREADY_STARTING);
    }
    let chooses: Vec<_> = dopt_traffic(&w).into_iter().filter(|(_, p, _)| p.ends_with("/choose")).collect();
    assert_eq!(chooses.len(), 1, "ONE choose request: {chooses:?}");
    assert_eq!(chooses[0].1, format!("{DOPT_ASK}/{DOPT_SET}/choose"));
    assert_eq!(chooses[0].2, cj!({"option": 2}));
    assert!(state.options.lock().unwrap().offered.is_none(), "the hub threw the rest away; nothing is held");
}

#[tokio::test]
async fn a_chosen_design_is_never_discarded_afterwards_by_leaving_the_screen() {
    let w = dopt_world("dopt-choose-leave", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    ask_option_choose_in(&state, DOPT_SET, 1).await.expect("chosen");
    ask_options_discard_in(&state).await.unwrap();
    assert_eq!(dopt_count(&w, "POST", "/discard"), 0, "leaving after choosing throws nothing away");
}

#[tokio::test]
async fn a_choice_the_screen_never_offered_sends_nothing() {
    let w = dopt_world("dopt-choose-bad", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert_eq!(ask_option_choose_in(&state, DOPT_SET, 1).await.unwrap_err(), dopt::SET_GONE);
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    assert_eq!(ask_option_choose_in(&state, DOPT_SET, 7).await.unwrap_err(), dopt::NO_SUCH_OPTION);
    assert_eq!(ask_option_choose_in(&state, "os-other", 1).await.unwrap_err(), dopt::SET_GONE);
    assert_eq!(dopt_count(&w, "POST", "/choose"), 0);
}

#[tokio::test]
async fn a_refused_choice_is_shown_in_the_hubs_words_and_the_set_stays_on_offer() {
    let w = dopt_world("dopt-choose-refused", OptionsHub { refuse_choose: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    assert_eq!(ask_option_choose_in(&state, DOPT_SET, 1).await.unwrap_err(), "No such set of options.");
    assert!(state.options.lock().unwrap().holds(DOPT_SET, Some(1)), "the customer can try another");
    assert!(!state.options.lock().unwrap().choosing, "the flag is down again");
}

#[tokio::test]
async fn none_of_these_discards_the_set_once_and_leaving_with_nothing_held_asks_nothing() {
    let w = dopt_world("dopt-discard", OptionsHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    ask_options_discard_in(&state).await.unwrap();
    assert!(dopt_traffic(&w).is_empty(), "nothing held, nothing sent");
    ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    ask_options_discard_in(&state).await.unwrap();
    ask_options_discard_in(&state).await.unwrap();
    let t = dopt_traffic(&w);
    assert_eq!(t.iter().filter(|(_, p, _)| p.ends_with("/discard")).count(), 1, "one discard however often it is pressed: {t:?}");
    assert_eq!(t.last().unwrap().1, format!("{DOPT_ASK}/{DOPT_SET}/discard"));
    assert!(state.options.lock().unwrap().offered.is_none());
}

#[tokio::test]
async fn a_refused_ask_is_shown_in_the_hubs_words_with_its_fix_and_its_rejected_lines() {
    let w = dopt_world("dopt-refused", OptionsHub { refuse_ask: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = ask_options_in(&state, "A desk tidy", "", None).await.unwrap_err();
    assert_eq!(
        e,
        "No AI is set up on this hub, so I cannot write designs. Sign in to Claude on the Mac running the hub.\nThe brief is too short to design from."
    );
    assert!(!state.options.lock().unwrap().asking, "the flag is down again, so the button works");
    assert!(!e.to_lowercase().contains("api key"), "the desktop never asks for an AI key");
}

#[tokio::test]
async fn an_ask_where_nothing_got_through_is_the_hubs_sentence_and_holds_no_set() {
    let w = dopt_world("dopt-none", OptionsHub { none_got_through: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = ask_options_in(&state, "A desk tidy", "", None).await.unwrap();
    assert!(!v.offered);
    assert_eq!(v.message, "None of the designs I wrote would print, so I am not showing any. Nothing was made.");
    assert!(state.options.lock().unwrap().offered.is_none());
}

#[tokio::test]
async fn a_hub_too_old_to_have_the_route_gets_the_phones_sentence_for_it() {
    let w = dopt_world("dopt-old", OptionsHub { old_hub: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert_eq!(ask_options_in(&state, "A desk tidy", "", None).await.unwrap_err(), dopt::UNAVAILABLE);
}
