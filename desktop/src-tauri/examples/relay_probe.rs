//! END-TO-END PROOF THAT THE APP WORKS OFF THE HUB'S MACHINE, against a real hub's own code.
//!
//!     cargo run --example relay_probe -- <relay url> <12-character code> <scratch dir>
//!
//! It plays a computer with NO hub on it: the "config directory" it is pointed at does not exist,
//! the direct address it is given goes nowhere, and the only things it is told are a relay and a
//! code. It then does what the app does -- `connect_in` finds no hub and asks for a code,
//! `pair_with_code_in` pairs, `with_hub` reads the printers -- through the app's own functions,
//! not a re-implementation of them.
//!
//! Driven by `hub/scripts/relay_e2e_desktop.py`, which runs the hub's REAL `RelayClient` and
//! `Tunnel` over fake printers on the other end. It prints one line per fact and exits non-zero
//! the moment one is false. SENDS NO PRINTER COMMAND: pair, then read.

use printerpilot_desktop_lib::{connect_in, pair_with_code_in, status, with_hub, AppState};
use std::path::PathBuf;

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() == 5 && args[4] != "--removed" && args[1] != "--removed" {
        // fallthrough to usage below
    }
    if args.len() == 6 && args[4] == "--removed" {
        return removed(&args[1], &args[2], PathBuf::from(&args[3]), &args[5]).await;
    }
    if args.len() != 4 {
        eprintln!("usage: relay_probe <relay url> <code> <scratch dir>");
        std::process::exit(2);
    }
    let (relay, code, scratch) = (&args[1], &args[2], PathBuf::from(&args[3]));
    let tokens = scratch.join("no-hub-on-this-computer").join("tokens.json");
    let app_dir = scratch.join("app");
    // An address that is certainly not a hub. If any request went here it would fail loudly.
    let state = AppState::with_base("http://127.0.0.1:1".into());

    let before = connect_in(&state, Some(tokens.clone()), Some(app_dir.clone()));
    println!("1. before pairing   paired={} needs_a_code={}", before.paired, before.needs_a_code);
    if before.paired || !before.needs_a_code {
        eprintln!("FAIL: a computer with no hub must ask for a code");
        std::process::exit(1);
    }

    let c = match pair_with_code_in(&state, code, relay, &app_dir, Default::default()).await {
        Ok(c) => c,
        Err(e) => {
            eprintln!("FAIL: pairing: {e}");
            std::process::exit(1);
        }
    };
    println!("2. paired           paired={} via_relay={}", c.paired, c.via_relay);

    let cards = match with_hub(&state, |h| async move { h.printers().await }).await {
        Ok(ps) => status::cards(&ps),
        Err(e) => {
            eprintln!("FAIL: reading printers: {e}");
            std::process::exit(1);
        }
    };
    println!("3. printers         {} read through the relay", cards.len());
    for c in &cards {
        println!("     - {} | {}", c.name, c.line);
    }
    if cards.is_empty() {
        eprintln!("FAIL: no printers came back");
        std::process::exit(1);
    }

    // A fresh process in effect: new state, same folders, no code.
    let again = AppState::with_base("http://127.0.0.1:1".into());
    let c2 = connect_in(&again, Some(tokens), Some(app_dir));
    println!("4. after relaunch   paired={} via_relay={} needs_a_code={}", c2.paired, c2.via_relay, c2.needs_a_code);
    let n = with_hub(&again, |h| async move { h.printers().await }).await.map(|p| p.len());
    println!("5. printers again   {:?}", n);
    if !(c2.paired && c2.via_relay) || n.is_err() {
        eprintln!("FAIL: the saved pairing did not survive a relaunch");
        std::process::exit(1);
    }
    println!("OK");
}

/// Second leg, after the hub has REMOVED this computer: the app is paired on disk, the hub now drops
/// every frame it sends. Expect silence three times, then the code screen, then a working pairing
/// from a new code. Uses the hub's real behaviour; short timings so it does not take two minutes.
async fn removed(relay: &str, new_code: &str, scratch: PathBuf, _code_arg: &str) {
    use printerpilot_desktop_lib::relay::client::Timing;
    use std::time::Duration;
    let tokens = scratch.join("no-hub-on-this-computer").join("tokens.json");
    let app_dir = scratch.join("app");
    let t = Timing {
        request_timeout: Duration::from_secs(3),
        offline_grace: Duration::from_secs(1),
        reconnect_pause: Duration::from_millis(100),
        settle_margin: Duration::ZERO,
    };
    let state = AppState::with_base("http://127.0.0.1:1".into()).with_relay_timing(t);
    let c = connect_in(&state, Some(tokens.clone()), Some(app_dir.clone()));
    println!("R1. paired on disk       paired={}", c.paired);
    for i in 1..=3 {
        let r = with_hub(&state, |h| async move { h.printers().await }).await;
        println!("R{}. request {i}            {:?}", i + 1, r.as_ref().map(|p| p.len()).map_err(|e| e.clone()));
        if r.is_ok() {
            eprintln!("FAIL: a removed computer got an answer");
            std::process::exit(1);
        }
    }
    let c = connect_in(&state, Some(tokens), Some(app_dir.clone()));
    println!("R5. after three          paired={} needs_a_code={}", c.paired, c.needs_a_code);
    if c.paired || !c.needs_a_code {
        eprintln!("FAIL: the code screen did not come back");
        std::process::exit(1);
    }
    let again = pair_with_code_in(&state, new_code, relay, &app_dir, Default::default()).await;
    println!("R6. new code             {:?}", again.as_ref().map(|c| c.paired).map_err(|e| e.clone()));
    let n = with_hub(&state, |h| async move { h.printers().await }).await.map(|p| p.len());
    println!("R7. printers             {:?}", n);
    if again.is_err() || n.is_err() {
        eprintln!("FAIL: could not pair again");
        std::process::exit(1);
    }
    println!("OK-REMOVED");
}
