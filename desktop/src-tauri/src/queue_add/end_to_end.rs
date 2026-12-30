// Browsing the hub's Mac and the Queue's "Add a file", end to end through a real (fake) hub and the real RELAY client.
// Included from `lib.rs`'s test module so it can use its fixtures (`world_with`, `paired_state`). Every answer is the hub's own
// (`mac_browser_wire.json`, from `make-mac-browser-fixture.py`), and the world is reached the way a PC that is not the hub's
// machine reaches it: through the relay, with no address and no token. That is also the proof that none of these calls needs a
// file upload (the relay carries JSON only). No real printer, no live hub.

const BROWSER_WIRE: &str = include_str!("../../tests/fixtures/mac_browser_wire.json");

fn bw() -> serde_json::Value {
    serde_json::from_str(BROWSER_WIRE).unwrap()
}

fn mac(w: &serde_json::Value, rel: &str) -> String {
    format!("{}/{rel}", w["home"].as_str().unwrap())
}

#[derive(Clone, Default)]
struct BrowserHub {
    /// `GET /v1/files/gcode/check` answers 502 (the hub could not check): the instant answer must still be said.
    check_fails: Arc<std::sync::atomic::AtomicBool>,
    /// The hub is from before browsing: it has none of these routes (aiohttp's plain-text 404, no `reason`).
    old_hub: bool,
}

fn browser_handler(cfg: BrowserHub) -> relay::fake::Handler {
    use serde_json::json;
    let w = bw();
    Arc::new(move |method, path, query, body| {
        let answer = |k: &str| (w[k]["status"].as_u64().unwrap() as u16, w[k]["body"].clone());
        if cfg.old_hub && (path.starts_with("/v1/files") || path.starts_with("/v1/folder")) {
            return (404, json!("404: Not Found"));
        }
        let q = |k: &str| query[k].as_str().unwrap_or("").to_string();
        let (downloads, wyverns, empty) = (mac(&w, "Downloads"), mac(&w, "Downloads/Wyverns"), mac(&w, "Downloads/Empty"));
        let (egg, sv08, plain) = (mac(&w, "Downloads/Dragon Egg.3mf"), mac(&w, "Downloads/sv08.gcode"), mac(&w, "Downloads/plain.gcode"));
        match (method, path) {
            ("GET", "/v1/printers") => (
                200,
                json!([{"id": "sv08-max", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "online": true, "state": "idle"},
                       {"id": "u1", "name": "Snapmaker U1", "brand": "Snapmaker", "model": "U1", "online": true, "state": "idle"}]),
            ),
            ("GET", "/v1/files/places") => answer("places"),
            ("GET", "/v1/files/list") => match q("path") {
                p if p == downloads => answer("list_downloads"),
                p if p == wyverns => answer("list_wyverns"),
                p if p == empty => answer("list_empty"),
                p if p == "/etc" => answer("list_not_shared"),
                _ => answer("list_gone"),
            },
            ("POST", "/v1/folder/open") if body["path"] == egg.as_str() => answer("open_ask"),
            ("POST", "/v1/folder/open") => answer("open_remembered"),
            ("POST", "/v1/folder/choose") => answer("choose_copy"),
            ("GET", "/v1/queue/candidates") => answer("candidates"),
            ("GET", "/v1/queue") => answer("queue_with_queues"),
            ("POST", "/v1/queue") if body["adapt_job"] == "j1" => answer("queue_add_candidate"),
            ("POST", "/v1/queue") => answer("queue_add_gcode"),
            ("GET", "/v1/files/gcode") => match q("path") {
                p if p == sv08 => answer("gcode_names_one"),
                p if p == plain => answer("gcode_names_none"),
                _ => answer("gcode_not_gcode"),
            },
            ("GET", "/v1/files/gcode/check") if cfg.check_fails.load(Ordering::SeqCst) => {
                (502, json!({"reason": "The hub could not check this file against that printer.", "fix": "You can still add it to the queue; the check runs again when you press Start."}))
            }
            ("GET", "/v1/files/gcode/check") => match q("printer").as_str() {
                "u1" => answer("check_mismatch"),
                "sv08-max" => answer("check_match"),
                _ => answer("check_unknown_printer"),
            },
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        }
    })
}

/// (method, path, query, body) of every request the hub ran.
fn browser_ran(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect()
}

fn browser_writes(w: &World) -> Vec<(String, serde_json::Value)> {
    browser_ran(w).into_iter().filter(|(m, ..)| m != "GET").map(|(_, p, _, b)| (p, b)).collect()
}

fn count_of(w: &World, method: &str, path: &str) -> usize {
    browser_ran(w).iter().filter(|(m, p, ..)| m == method && p == path).count()
}

/// THE ROUTE TABLE. Nothing in browsing or adding reaches a printer, a printer's command route, the start route or an upload.
fn browser_routes_only(w: &World) {
    const ALLOWED: [&str; 10] = [
        "/v1/printers", "/v1/files/places", "/v1/files/list", "/v1/folder/open", "/v1/folder/choose", "/v1/queue/candidates", "/v1/queue",
        "/v1/files/gcode", "/v1/files/gcode/check", "/v1/queue/candidates/j1/picture",
    ];
    for (m, p, ..) in browser_ran(w) {
        assert!(ALLOWED.contains(&p.as_str()), "browsing or adding reached {m} {p}");
        assert!(!p.contains("/commands") && !p.ends_with("/start") && !p.contains("/library/models"), "{m} {p}");
    }
}

/// BROWSING IS GETS, and the first write is the customer's. Looking at places and folders, searching, listing the ready files,
/// asking which queue and running the pre-flight check send only GETs; choosing a file asks the hub what that means (one POST that
/// moves nothing); and only the answer or the add changes anything, once each, with the exact bodies.
/// MUTANT: make `places_in`/`folder_in` POST, or let `gcode_check_in` add the file when it comes back clean, and the first
/// assertion block (or the "exactly one add" block) fails.
#[tokio::test]
async fn browsing_is_gets_only_and_the_first_write_is_the_customers() {
    use serde_json::json;
    let w = world_with("browse-reads", browser_handler(BrowserHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let wire = bw();
    let (downloads, wyverns) = (mac(&wire, "Downloads"), mac(&wire, "Downloads/Wyverns"));

    let places = mac_browser::places_in(&state).await.unwrap();
    assert_eq!(places.sections[0].title, "Your PrinterPilot folder");
    let top = mac_browser::folder_in(&state, &downloads, &places.places, &[]).await.unwrap();
    assert_eq!((top.rows[0].name.as_str(), top.rows[1].name.as_str()), ("Empty", "Wyverns"));
    let inner = mac_browser::folder_in(&state, &wyverns, &places.places, &["gcode".to_string()]).await.unwrap();
    assert_eq!(inner.crumbs.iter().map(|c| c.name.as_str()).collect::<Vec<_>>(), ["Downloads", "Wyverns"]);
    let arranged = mac_browser::arrange(top.rows.clone(), "date", "egg");
    assert_eq!(arranged.rows.len(), 1);
    let ready = queue_add::candidates_in(&state).await.unwrap();
    assert_eq!(ready.rows[0].adapt_job, "j1");
    let opts = queue_add::options_in(&state, "sv08-max", "SV08 Max").await.unwrap();
    assert_eq!(opts.mode, "queue");
    let sv08 = mac(&wire, "Downloads/sv08.gcode");
    let outcome = queue_add::gcode_check_in(&state, &sv08, "u1").await.unwrap();
    assert!(matches!(outcome, queue_add::CheckOutcome::Review { .. }));

    // Everything so far is a GET: exactly these, with the path the hub named, sent as the query (spaces and all).
    assert_eq!(browser_writes(&w), vec![], "looking, searching and checking wrote nothing");
    let gets: Vec<(String, String)> = browser_ran(&w).into_iter().map(|(m, p, q, _)| (p, q["path"].as_str().unwrap_or("").to_string() + &q["printer"].as_str().map(|s| format!("|{s}")).unwrap_or_default())).filter(|_| true).collect();
    assert!(gets.iter().any(|(p, q)| p == "/v1/files/list" && *q == downloads), "{gets:?}");
    assert!(gets.iter().any(|(p, q)| p == "/v1/files/list" && *q == wyverns));
    assert!(gets.iter().any(|(p, q)| p == "/v1/files/gcode/check" && *q == format!("{sv08}|u1")), "the check names the file AND the printer: {gets:?}");
    assert_eq!(count_of(&w, "GET", "/v1/files/places"), 1);
    browser_routes_only(&w);

    // Choosing a file asks what it means. One POST, the path as the hub gave it, nothing moved.
    let egg = mac(&wire, "Downloads/Dragon Egg.3mf");
    let r = mac_browser::resolve_in(&state, &egg, "Dragon Egg.3mf").await.unwrap();
    assert!(matches!(r, mac_browser::Resolution::Ask { .. }));
    assert_eq!(browser_writes(&w), vec![("/v1/folder/open".to_string(), json!({"path": egg}))]);
    assert_eq!(count_of(&w, "POST", "/v1/folder/choose"), 0, "asking is not answering");

    // The answer is the only thing that moves or copies, once, with the customer's word.
    let done = mac_browser::answer_in(&state, &egg, "Dragon Egg.3mf", "copy").await.unwrap();
    let mac_browser::AnswerOutcome::Done { path, .. } = done else { panic!("{done:?}") };
    assert!(path.ends_with("/PrinterPilot/Dragon Egg.3mf"));
    assert_eq!(browser_writes(&w).last().unwrap(), &("/v1/folder/choose".to_string(), json!({"path": egg, "choice": "copy"})));
    assert_eq!(browser_writes(&w).len(), 2);
    browser_routes_only(&w);
}

/// A word that is not one of the three never reaches the hub. MUTANT: drop the `CHOICES` check in `answer_in`.
#[tokio::test]
async fn an_answer_that_is_not_move_copy_or_leave_is_not_sent() {
    let w = world_with("browse-bad-choice", browser_handler(BrowserHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let r = mac_browser::answer_in(&state, "/h/a.3mf", "a.3mf", "delete").await.unwrap();
    assert_eq!(r, mac_browser::AnswerOutcome::Failed { message: "Choose move, copy or leave.".to_string() });
    assert!(browser_ran(&w).iter().all(|(m, p, ..)| !(m == "POST" && p.starts_with("/v1/folder"))), "nothing was sent");
}

/// The hub's refusals are quoted whole; an old hub is told to update, never shown an empty list. MUTANT: swallow the error and
/// return an empty folder, or show `OLD_HUB_PLACES` for a refusal that has a reason.
#[tokio::test]
async fn refusals_are_the_hubs_words_and_an_old_hub_is_told_to_update() {
    let w = world_with("browse-refusals", browser_handler(BrowserHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = mac_browser::folder_in(&state, "/etc", &[], &[]).await.unwrap_err();
    assert_eq!(e, "That folder is not one the hub shares. Only your home folder and your cloud-sync folders can be browsed.");
    let gone = mac_browser::folder_in(&state, &mac(&bw(), "Downloads/Gone"), &[], &[]).await.unwrap_err();
    assert_eq!(gone, "That folder is not there any more. Go back and pick it again.");

    let old = world_with("browse-old-hub", browser_handler(BrowserHub { old_hub: true, ..Default::default() })).await;
    let state = paired_state(&old, "http://127.0.0.1:1").await;
    assert_eq!(mac_browser::places_in(&state).await.unwrap_err(), mac_browser::OLD_HUB_PLACES);
    // A hub from before the PrinterPilot folder: the file is used where it is, as the phone does.
    let r = mac_browser::resolve_in(&state, "/h/a.3mf", "a.3mf").await.unwrap();
    assert_eq!(r, mac_browser::Resolution::Use { path: "/h/a.3mf".into(), name: "a.3mf".into() });
    let a = mac_browser::answer_in(&state, "/h/a.3mf", "a.3mf", "copy").await.unwrap();
    assert_eq!(a, mac_browser::AnswerOutcome::Failed { message: mac_browser::OLD_HUB_ANSWER.to_string() });
}

/// A G-code file, every outcome. The file that names one printer goes in without a question; one that does not asks, checks
/// before adding, and adds only on the press; "Add without checking" never runs the check; a check that cannot run still says a
/// wrong printer. Every add is the phone's body: no `printer` key.
/// MUTANT: add inside `gcode_check_in`, send `printer` in the body, or skip the open's single-match shortcut.
#[tokio::test]
async fn a_gcode_file_is_added_the_way_the_phone_adds_it() {
    use serde_json::json;
    let w = world_with("gcode-flow", browser_handler(BrowserHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let wire = bw();
    let (sv08, plain) = (mac(&wire, "Downloads/sv08.gcode"), mac(&wire, "Downloads/plain.gcode"));

    // The file names the SV08, one of two printers: nobody is asked, and it is added for that printer.
    let step = queue_add::gcode_open_in(&state, &sv08, "sv08.gcode").await.unwrap();
    assert_eq!(step, queue_add::GcodeStep::Added { text: "This file says it was made for SV08 Max, so it went into the queue for SV08 Max.".into() });
    assert_eq!(browser_writes(&w), vec![("/v1/queue".to_string(), json!({"path": sv08, "prepared_for": "sv08-max", "name": "sv08.gcode"}))]);

    // A file that does not say asks, and nothing is added by asking.
    let step = queue_add::gcode_open_in(&state, &plain, "plain.gcode").await.unwrap();
    let queue_add::GcodeStep::Choose { choose } = step else { panic!("must ask") };
    assert_eq!(choose.rows.iter().map(|r| r.printer_id.as_str()).collect::<Vec<_>>(), ["sv08-max", "u1"]);
    assert_eq!(browser_writes(&w).len(), 1, "asking added nothing");

    // He picks the U1: the check runs, finds the file belongs to another printer, and STILL adds nothing.
    let CheckOut::Review { review } = queue_add::gcode_check_in(&state, &sv08, "u1").await.unwrap() else { panic!() };
    assert!(!review.findings.is_empty());
    assert_eq!(browser_writes(&w).len(), 1, "a check never adds");
    // "Choose another printer" is a different pick: the SV08 comes back clean.
    assert_eq!(queue_add::gcode_check_in(&state, &sv08, "sv08-max").await.unwrap(), CheckOut::Clean);
    assert_eq!(browser_writes(&w).len(), 1);

    // "Add it anyway": one add, for the printer he picked, in the phone's body.
    let added = queue_add::gcode_add_in(&state, &sv08, "sv08.gcode", "u1").await.unwrap();
    assert_eq!(added.text, "Added sv08.gcode to the queue for Snapmaker U1.");
    assert_eq!(browser_writes(&w).last().unwrap(), &("/v1/queue".to_string(), json!({"path": sv08, "prepared_for": "u1", "name": "sv08.gcode"})));
    assert_eq!(browser_writes(&w).len(), 2);
    for (_, b) in browser_writes(&w) {
        assert!(b.get("printer").is_none() && b.get("send_anyway").is_none(), "{b}");
    }
    browser_routes_only(&w);
}

type CheckOut = queue_add::CheckOutcome;

/// "Add without checking": the add is its own call, so pressing it while a check is still out cannot be followed by a second
/// add, and the check route is never needed. MUTANT: have `gcode_add_in` run the check first.
#[tokio::test]
async fn add_without_checking_never_asks_the_hub_to_check() {
    let w = world_with("gcode-skip", browser_handler(BrowserHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let plain = mac(&bw(), "Downloads/plain.gcode");
    queue_add::gcode_add_in(&state, &plain, "plain.gcode", "sv08-max").await.unwrap();
    assert_eq!(count_of(&w, "GET", "/v1/files/gcode/check"), 0);
    assert_eq!(browser_writes(&w).len(), 1);
}

/// A check the hub could not run: the answer from opening the file is still true, so a wrong printer is still said.
/// MUTANT: call a failed check clean.
#[tokio::test]
async fn a_check_that_cannot_run_still_says_a_wrong_printer() {
    let cfg = BrowserHub::default();
    cfg.check_fails.store(true, Ordering::SeqCst);
    let w = world_with("gcode-check-fails", browser_handler(cfg)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let sv08 = mac(&bw(), "Downloads/sv08.gcode");
    let CheckOut::Review { review } = queue_add::gcode_check_in(&state, &sv08, "u1").await.unwrap() else { panic!("a wrong printer must be said") };
    assert!(review.headline.contains("Sovol SV08 MAX") || review.headline.contains("prepared for"), "{}", review.headline);
    assert!(!review.would_be_stopped);
    // The right printer with no check is simply clean: the hub checks again at Start.
    assert_eq!(queue_add::gcode_check_in(&state, &sv08, "sv08-max").await.unwrap(), CheckOut::Clean);
    assert!(browser_writes(&w).is_empty());
}

/// A prepared file: the options come from the hub's queues; the add names the queue and nothing else; the answer says where.
/// MUTANT: send `printer` as well as `queue`, or add a second request.
#[tokio::test]
async fn a_prepared_file_goes_into_the_queue_the_customer_chose() {
    use serde_json::json;
    let w = world_with("candidate-add", browser_handler(BrowserHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let wire = bw();
    let ready = queue_add::candidates_in(&state).await.unwrap();
    let r = &ready.rows[0];
    let opts = queue_add::options_in(&state, &r.printer_id, &r.printer_name).await.unwrap();
    let qid = opts.selected.clone().expect("a queue is chosen until he picks another");
    assert_eq!(qid, wire["queue_with_queues"]["body"]["queues"][0]["id"]);
    let added = queue_add::add_candidate_in(&state, &r.adapt_job, &opts.mode, &qid).await.unwrap();
    assert_eq!(added.text, "Added Owl Nightlight to sv08-max.");
    assert_eq!(browser_writes(&w), vec![("/v1/queue".to_string(), json!({"adapt_job": "j1", "queue": qid}))]);
    // An empty choice sends nothing.
    assert!(queue_add::add_candidate_in(&state, "j1", "queue", "").await.is_err());
    assert_eq!(browser_writes(&w).len(), 1);
    browser_routes_only(&w);
}
