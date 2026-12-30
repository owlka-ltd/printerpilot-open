//! THE RELAY, from the desktop. This is how the app reaches a hub that is NOT on the machine it
//! is running on.
//!
//! The phone has had this for a while (`PrinterPilot/Hub/Relay*.swift`); this is the same
//! protocol in Rust, so a Mac or a Windows PC away from the hub's own Mac can pair and then see
//! the printers. The hub's side is unchanged: `hub/printerpilot_hub/relay_client.py`.
//!
//! The pairing route is the twelve-character code and nothing else. A code is shown on a phone
//! that is already connected, typed here once, and looked up on the relay. There is no sign-in,
//! no account and no password anywhere in this module, and
//! `hub::tests::this_app_never_calls_the_hubs_sign_in_route` fails the build if one appears.
//!
//! What is here, in the order a pairing uses it:
//!
//! * `paircode`  normalise and look up the code -> the hub's public keys and a one-time secret
//! * `identity`  this machine's two keys on the relay (created once, never silently replaced)
//! * `link`      challenge, WebSocket, hello: an authenticated socket
//! * `pairing`   seal the secret to the hub, wait for `pair-ok`
//! * `store`     the paired hub, remembered between launches
//! * `client`    the hub's HTTP API as sealed request/response envelopes
//! * `crypto`    X25519 -> HKDF-SHA256 -> ChaCha20-Poly1305, byte for byte the hub's
//!
//! THREAT MODEL, stated so this is not reviewed against one it never claimed. It defends against
//! accidents and an honest network: a dropped socket, a sleeping Mac, a mistyped code. The relay
//! sees routing keys, sizes and timing and nothing else (everything is sealed to the hub's box
//! key). It is not a defence against malware already running as the customer on this computer,
//! which could read the identity file as easily as the app does.

pub mod client;
pub mod crypto;
pub mod identity;
pub mod link;
pub mod pairing;
pub mod paircode;
pub mod store;

#[cfg(test)]
pub(crate) mod fake;
