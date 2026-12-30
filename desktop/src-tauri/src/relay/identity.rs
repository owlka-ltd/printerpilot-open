//! This machine's identity on the relay: an ed25519 key (routing; signs the relay's challenge)
//! and an X25519 key (box; the end-to-end sealing). The hub's `relay_identity.py` and the
//! phone's `RelayIdentity.swift` have the same shape and this file is the same file format:
//! `{"v":1,"signing_seed_b64":..,"box_seed_b64":..}`.
//!
//! WHAT THIS KEY IS: this computer's name on the relay, and the thing the hub's pairing granted
//! access to. Losing it un-pairs the computer; replacing it quietly would do the same with no
//! message anywhere. So, as on the phone and the hub:
//!   * a missing file is created, once, and never overwritten (`create_new`);
//!   * a file that exists but cannot be used is a LOUD failure and is never replaced.

use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use ed25519_dalek::{Signer, SigningKey};
use rand::RngCore;
use std::fs;
use std::io::{self, Write};
use std::path::Path;
use x25519_dalek::{PublicKey, StaticSecret};

pub struct RelayIdentity {
    signing: SigningKey,
    boxk: StaticSecret,
}

#[derive(Debug)]
pub enum IdentityError {
    Io(String),
    /// The file is there and is not an identity this app can use. Never replaced.
    Unusable(String),
}

impl std::fmt::Display for IdentityError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            IdentityError::Io(e) => write!(f, "Could not read this computer's PrinterPilot key: {e}"),
            IdentityError::Unusable(e) => write!(
                f,
                "This computer's PrinterPilot key file could not be used, so it was left alone: {e}. \
                 It is what the hub recognises this computer by."
            ),
        }
    }
}

impl RelayIdentity {
    pub fn generate() -> RelayIdentity {
        let mut a = [0u8; 32];
        let mut b = [0u8; 32];
        rand::rngs::OsRng.fill_bytes(&mut a);
        rand::rngs::OsRng.fill_bytes(&mut b);
        RelayIdentity::from_seeds(a, b)
    }

    pub fn from_seeds(signing: [u8; 32], boxk: [u8; 32]) -> RelayIdentity {
        RelayIdentity { signing: SigningKey::from_bytes(&signing), boxk: StaticSecret::from(boxk) }
    }

    pub fn routing_public_b64(&self) -> String {
        STANDARD.encode(self.signing.verifying_key().to_bytes())
    }

    pub fn box_public_b64(&self) -> String {
        STANDARD.encode(PublicKey::from(&self.boxk).to_bytes())
    }

    pub fn box_secret(&self) -> &StaticSecret {
        &self.boxk
    }

    /// The relay verifies ed25519 over the challenge STRING's UTF-8 bytes (`auth.rs verify_hello`).
    pub fn sign_challenge(&self, challenge: &str) -> String {
        STANDARD.encode(self.signing.sign(challenge.as_bytes()).to_bytes())
    }

    fn encoded(&self) -> String {
        serde_json::json!({
            "v": 1,
            "signing_seed_b64": STANDARD.encode(self.signing.to_bytes()),
            "box_seed_b64": STANDARD.encode(self.boxk.to_bytes()),
        })
        .to_string()
    }

    fn decode(text: &str) -> Result<RelayIdentity, IdentityError> {
        let doc: serde_json::Value =
            serde_json::from_str(text).map_err(|e| IdentityError::Unusable(format!("not JSON ({e})")))?;
        let seed = |key: &str| -> Result<[u8; 32], IdentityError> {
            let s = doc
                .get(key)
                .and_then(|v| v.as_str())
                .ok_or_else(|| IdentityError::Unusable(format!("{key} is missing")))?;
            let raw = STANDARD
                .decode(s)
                .map_err(|_| IdentityError::Unusable(format!("{key} is not base64")))?;
            raw.try_into()
                .map_err(|_| IdentityError::Unusable(format!("{key} is not 32 bytes")))
        };
        Ok(RelayIdentity::from_seeds(seed("signing_seed_b64")?, seed("box_seed_b64")?))
    }

    /// The identity at `path`, created if (and only if) there is no file there at all.
    pub fn load_or_create(path: &Path) -> Result<RelayIdentity, IdentityError> {
        match fs::read_to_string(path) {
            Ok(text) => return RelayIdentity::decode(&text),
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) => return Err(IdentityError::Io(format!("{}: {e}", path.display()))),
        }
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|e| IdentityError::Io(e.to_string()))?;
        }
        let fresh = RelayIdentity::generate();
        let mut opts = fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        match opts.open(path) {
            Ok(mut f) => {
                f.write_all(fresh.encoded().as_bytes()).map_err(|e| IdentityError::Io(e.to_string()))?;
                Ok(fresh)
            }
            // Someone created it between our read and our open: theirs is the identity.
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
                RelayIdentity::decode(&fs::read_to_string(path).map_err(|e| IdentityError::Io(e.to_string()))?)
            }
            Err(e) => Err(IdentityError::Io(format!("{}: {e}", path.display()))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> std::path::PathBuf {
        let d = crate::testtmp::dir().join(format!("pp-ident-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        d.join("relay_identity.json")
    }

    #[test]
    fn created_once_then_the_same_identity_every_launch() {
        let p = tmp("once");
        let a = RelayIdentity::load_or_create(&p).unwrap();
        let b = RelayIdentity::load_or_create(&p).unwrap();
        assert_eq!(a.routing_public_b64(), b.routing_public_b64());
        assert_eq!(a.box_public_b64(), b.box_public_b64());
    }

    /// THE IDENTITY IS WHAT THE HUB RECOGNISES US BY. An unusable file must be reported and left
    /// exactly as it was -- replacing it would un-pair this computer with no message anywhere.
    #[test]
    fn an_unusable_file_is_refused_and_never_replaced() {
        for (i, junk) in ["{{{ nope", r#"{"v":1}"#, r#"{"signing_seed_b64":"AAAA","box_seed_b64":"AAAA"}"#]
            .iter()
            .enumerate()
        {
            let p = tmp(&format!("junk{i}"));
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(&p, junk).unwrap();
            assert!(matches!(RelayIdentity::load_or_create(&p), Err(IdentityError::Unusable(_))), "{junk}");
            assert_eq!(fs::read_to_string(&p).unwrap(), *junk, "the file must be untouched");
        }
    }

    #[cfg(unix)]
    #[test]
    fn the_identity_file_is_owner_only() {
        use std::os::unix::fs::PermissionsExt;
        let p = tmp("mode");
        RelayIdentity::load_or_create(&p).unwrap();
        assert_eq!(fs::metadata(&p).unwrap().permissions().mode() & 0o777, 0o600);
    }

    /// The file format is the hub's. A document the hub's `relay_identity` wrote must load.
    #[test]
    fn it_reads_the_hubs_own_file_format() {
        let a = RelayIdentity::from_seeds([5u8; 32], [6u8; 32]);
        let b = RelayIdentity::decode(&a.encoded()).unwrap();
        assert_eq!(a.routing_public_b64(), b.routing_public_b64());
        let v: serde_json::Value = serde_json::from_str(&a.encoded()).unwrap();
        assert_eq!(v["v"], 1);
        assert!(v["signing_seed_b64"].is_string() && v["box_seed_b64"].is_string());
    }

    /// The relay verifies ed25519 over the challenge's UTF-8 bytes. Verified here with the
    /// library's verifier, not with our own signing code.
    #[test]
    fn the_challenge_signature_verifies_over_the_strings_bytes() {
        use ed25519_dalek::{Signature, Verifier, VerifyingKey};
        let id = RelayIdentity::from_seeds([5u8; 32], [6u8; 32]);
        let sig = STANDARD.decode(id.sign_challenge("abc+/=")).unwrap();
        let vk = VerifyingKey::from_bytes(
            &STANDARD.decode(id.routing_public_b64()).unwrap().try_into().unwrap(),
        )
        .unwrap();
        let sig = Signature::from_bytes(&sig.try_into().unwrap());
        assert!(vk.verify(b"abc+/=", &sig).is_ok());
        assert!(vk.verify(b"abc+/", &sig).is_err());
    }
}
