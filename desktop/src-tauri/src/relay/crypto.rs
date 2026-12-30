//! End-to-end sealing between this machine and its hub: X25519 -> HKDF-SHA256 ->
//! ChaCha20-Poly1305. The hub's `relay_crypto.py` and the phone's `RelayCrypto.swift` byte for
//! byte: salt `owlka.relay.v1`, info `owlka.relay.envelope.v1`, a 12-byte nonce, and the wire
//! ciphertext is `ciphertext || 16-byte tag`.
//!
//! `tests` pins this against vectors PRODUCED BY THE HUB'S OWN PYTHON, because two correct-looking
//! implementations that differ in one constant would each pass their own tests and never talk.

use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use chacha20poly1305::aead::{Aead, KeyInit};
use chacha20poly1305::{ChaCha20Poly1305, Nonce};
use hkdf::Hkdf;
use rand::RngCore;
use sha2::Sha256;
use x25519_dalek::{PublicKey, StaticSecret};

pub const SALT: &[u8] = b"owlka.relay.v1";
pub const INFO: &[u8] = b"owlka.relay.envelope.v1";
pub const NONCE_LEN: usize = 12;
pub const TAG_LEN: usize = 16;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CryptoError {
    BadKey,
    BadBase64,
    BadNonce,
    TooShort,
    AuthFailed,
}

impl std::fmt::Display for CryptoError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // No key material is ever in these.
        write!(
            f,
            "{}",
            match self {
                CryptoError::BadKey => "a key was not usable",
                CryptoError::BadBase64 => "a frame was not valid base64",
                CryptoError::BadNonce => "the nonce was not 12 bytes",
                CryptoError::TooShort => "the ciphertext was shorter than its tag",
                CryptoError::AuthFailed => "a frame failed authentication",
            }
        )
    }
}

fn cipher(own: &StaticSecret, peer_box_public: &[u8]) -> Result<ChaCha20Poly1305, CryptoError> {
    let peer: [u8; 32] = peer_box_public.try_into().map_err(|_| CryptoError::BadKey)?;
    let shared = own.diffie_hellman(&PublicKey::from(peer));
    // A low-order peer key gives an all-zero secret; the hub refuses it too.
    if !shared.was_contributory() {
        return Err(CryptoError::BadKey);
    }
    let mut okm = [0u8; 32];
    Hkdf::<Sha256>::new(Some(SALT), shared.as_bytes())
        .expand(INFO, &mut okm)
        .map_err(|_| CryptoError::BadKey)?;
    Ok(ChaCha20Poly1305::new(&okm.into()))
}

/// `nonce` is for the cross-implementation vector only; every real call passes `None`.
pub fn seal(
    plaintext: &[u8],
    own: &StaticSecret,
    peer_box_public: &[u8],
    nonce: Option<[u8; NONCE_LEN]>,
) -> Result<([u8; NONCE_LEN], Vec<u8>), CryptoError> {
    let c = cipher(own, peer_box_public)?;
    let nonce = nonce.unwrap_or_else(|| {
        let mut n = [0u8; NONCE_LEN];
        rand::rngs::OsRng.fill_bytes(&mut n);
        n
    });
    let ct = c
        .encrypt(Nonce::from_slice(&nonce), plaintext)
        .map_err(|_| CryptoError::BadNonce)?;
    Ok((nonce, ct))
}

pub fn open(
    nonce: &[u8],
    ciphertext: &[u8],
    own: &StaticSecret,
    peer_box_public: &[u8],
) -> Result<Vec<u8>, CryptoError> {
    if nonce.len() != NONCE_LEN {
        return Err(CryptoError::BadNonce);
    }
    if ciphertext.len() < TAG_LEN {
        return Err(CryptoError::TooShort);
    }
    cipher(own, peer_box_public)?
        .decrypt(Nonce::from_slice(nonce), ciphertext)
        .map_err(|_| CryptoError::AuthFailed)
}

/// The forms that travel in `nonce_b64` / `ciphertext_b64`.
pub fn seal_b64(
    plaintext: &[u8],
    own: &StaticSecret,
    peer_box_public_b64: &str,
) -> Result<(String, String), CryptoError> {
    let peer = STANDARD.decode(peer_box_public_b64).map_err(|_| CryptoError::BadKey)?;
    let (n, ct) = seal(plaintext, own, &peer, None)?;
    Ok((STANDARD.encode(n), STANDARD.encode(ct)))
}

pub fn open_b64(
    nonce_b64: &str,
    ciphertext_b64: &str,
    own: &StaticSecret,
    peer_box_public_b64: &str,
) -> Result<Vec<u8>, CryptoError> {
    let n = STANDARD.decode(nonce_b64).map_err(|_| CryptoError::BadBase64)?;
    let c = STANDARD.decode(ciphertext_b64).map_err(|_| CryptoError::BadBase64)?;
    let p = STANDARD.decode(peer_box_public_b64).map_err(|_| CryptoError::BadKey)?;
    open(&n, &c, own, &p)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn secret(byte: u8) -> StaticSecret {
        StaticSecret::from([byte; 32])
    }
    fn public(byte: u8) -> [u8; 32] {
        PublicKey::from(&secret(byte)).to_bytes()
    }

    /// PRODUCED BY THE HUB'S PYTHON (`printerpilot_hub.relay_crypto._key(...).encrypt`), seeds 0x01 x32
    /// (ours) and 0x02 x32 (the hub's), nonce 0x07 x12, run from `hub/printerpilot_hub`:
    ///   from printerpilot_hub import relay_crypto as rc
    ///   k = rc._key(X25519PrivateKey.from_private_bytes(b'\x01'*32), b64(pub of b'\x02'*32))
    ///   b64(k.encrypt(b'\x07'*12, b'{"k":"pair-ok"}', None))
    /// If this fails, the desktop and the hub cannot talk, and nothing else in this crate would
    /// notice: a Rust-only round trip passes with ANY constants.
    const PYTHON_CT_B64: &str = "hw5nD5xhH5818Fp2F0rf4fbIMOUhbmSSHt7iacIp+w==";

    #[test]
    fn our_seal_is_byte_for_byte_the_hubs() {
        let (nonce, ct) =
            seal(br#"{"k":"pair-ok"}"#, &secret(1), &public(2), Some([7u8; NONCE_LEN])).unwrap();
        assert_eq!(nonce, [7u8; 12]);
        assert_eq!(STANDARD.encode(ct), PYTHON_CT_B64);
    }

    #[test]
    fn a_frame_the_hub_sealed_opens_here() {
        // Direction reversed: sealed by the hub's side (seed 2) to our public key.
        let ct = STANDARD.decode(PYTHON_HUB_TO_US_CT_B64).unwrap();
        let plain = open(&[9u8; 12], &ct, &secret(1), &public(2)).unwrap();
        assert_eq!(plain, br#"{"k":"res","id":"x","status":200,"body":[]}"#);
    }
    const PYTHON_HUB_TO_US_CT_B64: &str = "8BbH185Xf/PP4pvQtNxrYXPnrDIfhH+G4UlkwSA/gdpi2kAIonS5OmZtCrLrU1EJpSCyDHkVTyfQLhc=";

    #[test]
    fn a_wrong_key_a_flipped_bit_and_a_short_frame_are_all_refused() {
        let (n, ct) = seal(b"hello", &secret(1), &public(2), None).unwrap();
        assert_eq!(open(&n, &ct, &secret(3), &public(2)), Err(CryptoError::AuthFailed));
        let mut bad = ct.clone();
        bad[0] ^= 1;
        assert_eq!(open(&n, &bad, &secret(1), &public(2)), Err(CryptoError::AuthFailed));
        assert_eq!(open(&n, &ct[..8], &secret(1), &public(2)), Err(CryptoError::TooShort));
        assert_eq!(open(&n[..4], &ct, &secret(1), &public(2)), Err(CryptoError::BadNonce));
    }

    #[test]
    fn a_low_order_peer_key_is_refused() {
        assert_eq!(seal(b"x", &secret(1), &[0u8; 32], None).unwrap_err(), CryptoError::BadKey);
        assert_eq!(seal(b"x", &secret(1), &[1u8; 5], None).unwrap_err(), CryptoError::BadKey);
    }

    #[test]
    fn two_seals_of_the_same_text_use_different_nonces() {
        let (a, _) = seal(b"x", &secret(1), &public(2), None).unwrap();
        let (b, _) = seal(b"x", &secret(1), &public(2), None).unwrap();
        assert_ne!(a, b);
    }
}
