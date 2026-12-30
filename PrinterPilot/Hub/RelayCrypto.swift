import CryptoKit
import Foundation

/// End-to-end encryption between the phone and its hub: X25519 -> HKDF-SHA256 -> ChaCha20-Poly1305.
///
/// The construction is the hub's `relay_crypto.py` byte for byte (salt, info, 12-byte nonce, and the
/// wire ciphertext is `ciphertext || 16-byte tag`). `RelayCryptoTests` pins it against vectors the hub's
/// own code produced, because two correct-looking implementations that differ in one constant would
/// both pass their own tests and never talk to each other. The relay holds neither box key and cannot open anything.
enum RelayCryptoError: Error, Equatable {
    case badKey, badBase64, badNonce, tooShort, authFailed
}

enum RelayCrypto {
    static let salt = Data("owlka.relay.v1".utf8)
    static let info = Data("owlka.relay.envelope.v1".utf8)
    static let nonceLength = 12
    static let tagLength = 16

    static func key(own: Curve25519.KeyAgreement.PrivateKey, peerBoxPublic: Data) throws -> SymmetricKey {
        guard peerBoxPublic.count == 32,
              let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: peerBoxPublic),
              let shared = try? own.sharedSecretFromKeyAgreement(with: peer)
        else { throw RelayCryptoError.badKey }
        return shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: salt, sharedInfo: info, outputByteCount: 32)
    }

    /// `nonce` is for the cross-implementation vector only; every real call takes a fresh random one.
    static func seal(_ plaintext: Data, own: Curve25519.KeyAgreement.PrivateKey, peerBoxPublic: Data,
                     nonce fixedNonce: Data? = nil) throws -> (nonce: Data, ciphertext: Data) {
        let k = try key(own: own, peerBoxPublic: peerBoxPublic)
        let nonceBytes = fixedNonce ?? Data((0..<nonceLength).map { _ in UInt8.random(in: 0...255) })
        guard let n = try? ChaChaPoly.Nonce(data: nonceBytes),
              let box = try? ChaChaPoly.seal(plaintext, using: k, nonce: n)
        else { throw RelayCryptoError.badNonce }
        return (nonceBytes, box.ciphertext + box.tag)
    }

    static func open(nonce: Data, ciphertext: Data, own: Curve25519.KeyAgreement.PrivateKey,
                     peerBoxPublic: Data) throws -> Data {
        guard nonce.count == nonceLength else { throw RelayCryptoError.badNonce }
        guard ciphertext.count >= tagLength else { throw RelayCryptoError.tooShort }
        let k = try key(own: own, peerBoxPublic: peerBoxPublic)
        let body = ciphertext.prefix(ciphertext.count - tagLength), tag = ciphertext.suffix(tagLength)
        guard let n = try? ChaChaPoly.Nonce(data: nonce),
              let box = try? ChaChaPoly.SealedBox(nonce: n, ciphertext: body, tag: tag),
              let plain = try? ChaChaPoly.open(box, using: k)
        else { throw RelayCryptoError.authFailed }
        return plain
    }

    // Base64 forms, which are what travels in `nonce_b64` / `ciphertext_b64`.
    static func sealB64(_ plaintext: Data, own: Curve25519.KeyAgreement.PrivateKey,
                        peerBoxPublicB64: String) throws -> (nonce: String, ciphertext: String) {
        guard let peer = Data(base64Encoded: peerBoxPublicB64) else { throw RelayCryptoError.badKey }
        let s = try seal(plaintext, own: own, peerBoxPublic: peer)
        return (s.nonce.base64EncodedString(), s.ciphertext.base64EncodedString())
    }

    static func openB64(nonce: String, ciphertext: String, own: Curve25519.KeyAgreement.PrivateKey,
                        peerBoxPublicB64: String) throws -> Data {
        guard let n = Data(base64Encoded: nonce), let c = Data(base64Encoded: ciphertext),
              let peer = Data(base64Encoded: peerBoxPublicB64) else { throw RelayCryptoError.badBase64 }
        return try open(nonce: n, ciphertext: c, own: own, peerBoxPublic: peer)
    }
}
