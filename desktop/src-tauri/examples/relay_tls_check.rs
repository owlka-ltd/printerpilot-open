//! Does the app's relay link work over TLS (`wss://`)? Every other test here uses a plain local
//! relay, so the rustls path is otherwise unexercised.
//!
//!     cargo run --example relay_tls_check -- https://relay.example.com
//!
//! Opens ONE connection with a throwaway identity that exists only in memory, completes the
//! challenge and hello, and closes. It pairs with nothing, registers nothing and sends nothing.
use printerpilot_desktop_lib::relay::{identity::RelayIdentity, link};

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let url = std::env::args().nth(1).expect("usage: relay_tls_check <relay url>");
    let id = RelayIdentity::generate();
    match link::connect(&url, &id).await {
        Ok(mut s) => {
            println!("OK: challenge, wss upgrade and hello-ack against {url}");
            s.close().await;
        }
        Err(e) => {
            eprintln!("FAIL: {}", e.message());
            std::process::exit(1);
        }
    }
}
