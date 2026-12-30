import AuthenticationServices
import CryptoKit
import Foundation
import UIKit

/// Finding the Mac by the ACCOUNT, so a phone that has lost its relay pairing gets it back from anywhere, with no code
/// and no Wi-Fi. The hub's half is `hub/printerpilot_hub/account_directory.py`; read its docstring first, because the
/// safety argument lives there and this file must not drift from it.
///
/// THE TWO RULES THAT MAKE IT SAFE, as this side keeps them:
///  1. `AccountBinding.nonce` is what this phone asks Apple to put in the token. It covers THREE keys: this phone's
///     routing key, this phone's box key and the hub's routing key. A token made for one phone and one hub cannot be
///     spent by another phone or on another hub.
///  2. Nothing in this file can CLAIM a hub. It asks the hub to recognise an owner that already exists. An unclaimed
///     hub refuses; claiming stays `POST /v1/pair` on the home Wi-Fi.
enum AccountBinding {
    private static let bindContext = Data("printerpilot.siwa.bind.v1".utf8) + Data([0])
    private static let directoryContext = Data("printerpilot.account-directory.v1".utf8)

    /// Twin of `account_directory.bind_nonce`; both are pinned to the same hex in their tests. Nil if any key is not
    /// 32 bytes of base64, because hashing a short key would let two different triples collide.
    static func nonce(phoneRouting: String, phoneBox: String, hubRouting: String) -> String? {
        guard let a = Data(base64Encoded: phoneRouting), a.count == 32,
              let b = Data(base64Encoded: phoneBox), b.count == 32,
              let c = Data(base64Encoded: hubRouting), c.count == 32 else { return nil }
        return SHA256.hash(data: bindContext + a + b + c).map { String(format: "%02x", $0) }.joined()
    }

    /// Twin of `account_directory.directory_code`: 12 characters of the relay's alphabet derived from the account.
    static func directoryCode(provider: String, sub: String, slot: Int) -> String {
        let key = SymmetricKey(data: directoryContext)
        let mac = HMAC<SHA256>.authenticationCode(for: Data("\(provider):\(sub):\(slot)".utf8), using: key)
        let alphabet = Array(PairCode.alphabet)
        return String(Array(mac).prefix(PairCode.length).map { alphabet[Int($0) % alphabet.count] })
    }

    /// The claims of an identity token. NOT verified here: Apple handed this phone the token a moment ago, and the HUB
    /// is the one that checks the signature. Used only to learn who is signed in and to confirm the nonce survived.
    static func claims(ofIdentityToken token: String) -> [String: Any]? {
        let parts = token.split(separator: ".")
        guard parts.count == 3 else { return nil }
        var s = String(parts[1]).replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        s += String(repeating: "=", count: (4 - s.count % 4) % 4)
        guard let data = Data(base64Encoded: s) else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }

    static func subject(ofIdentityToken token: String) -> String? {
        (claims(ofIdentityToken: token)?["sub"] as? String).flatMap { $0.isEmpty ? nil : $0 }
    }
}

/// What the relay's directory says about one hub: public keys and where its relay is. No secret, by design.
struct HubDirectoryEntry: Equatable {
    var relayURL: URL
    var hubRouting: String
    var hubBox: String

    /// `printerpilot://pair?desktop=&desktop_box=&relay=&acct=1`. A link that carries a `secret=` is NOT an account
    /// entry and is refused here, so a one-time code can never be mistaken for a directory answer.
    static func parse(deeplink text: String) -> HubDirectoryEntry? {
        guard let comps = URLComponents(string: text), comps.scheme == "printerpilot", comps.host == "pair" else { return nil }
        func q(_ name: String) -> String? { comps.queryItems?.first { $0.name == name }?.value }
        guard q("acct") == "1", q("secret") == nil,
              let hub = q("desktop"), let box = q("desktop_box"), let relay = q("relay"),
              let url = URL(string: relay), ["https", "http"].contains(url.scheme?.lowercased() ?? ""), url.host != nil,
              Data(base64Encoded: hub)?.count == 32, Data(base64Encoded: box)?.count == 32 else { return nil }
        return HubDirectoryEntry(relayURL: url, hubRouting: hub, hubBox: box)
    }
}

enum AccountDirectory {
    static let slots = 4

    enum Outcome: Equatable {
        case found([HubDirectoryEntry])
        case none
        case failed(String)
    }

    /// Looks the account up on the relay, one slot at a time, stopping at the first slot nobody has used. A revoked
    /// slot (410) is skipped, not treated as the end: a Mac that was forgotten leaves a gap that another Mac of the
    /// same account may sit beyond. Each miss counts against the relay's per-client failure limit, so this never
    /// asks past the first empty slot.
    static func lookup(provider: String, sub: String, relay: URL = PairCode.lookupRelayURL,
                       session: URLSession = .shared) async -> Outcome {
        var found: [HubDirectoryEntry] = []
        for slot in 0..<slots {
            let code = AccountBinding.directoryCode(provider: provider, sub: sub, slot: slot)
            var req = URLRequest(url: relay.appendingPathComponent("pair-code/lookup"), timeoutInterval: 15)
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: ["code": code])
            guard let (data, resp) = try? await session.data(for: req), let http = resp as? HTTPURLResponse else {
                return .failed("Can't reach PrinterPilot. Check your internet connection and try again.")
            }
            switch http.statusCode {
            case 200:
                let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
                if let link = obj?["deeplink"] as? String, let entry = HubDirectoryEntry.parse(deeplink: link) { found.append(entry) }
            case 410:
                continue
            case 404:
                return found.isEmpty ? .none : .found(found)
            case 429:
                return .failed("Too many tries. Wait a minute, then try again.")
            default:
                return .failed("PrinterPilot couldn't look your Mac up (\(http.statusCode)). Try again in a moment.")
            }
        }
        return found.isEmpty ? .none : .found(found)
    }
}

/// Gets an identity token from the account the phone is signed in with. The nonce, when given, is put in the request
/// BEFORE the customer authorises, which is the only way it can end up inside what Apple signs.
@MainActor
protocol AccountSigner: AnyObject {
    func identityToken(nonce: String?) async throws -> String
}

enum AccountPairResult: Equatable {
    case paired
    case cancelled
    case problem(String)
}

enum AccountSignInError: Error, Equatable {
    case cancelled
    case failed
    var message: String? {
        switch self {
        case .cancelled: return nil
        case .failed: return "Sign in did not work. Try again."
        }
    }
}

@MainActor
final class AppleAccountSigner: NSObject, AccountSigner, ASAuthorizationControllerDelegate,
                                ASAuthorizationControllerPresentationContextProviding {
    private var continuation: CheckedContinuation<String, Error>?
    private var controller: ASAuthorizationController?

    func identityToken(nonce: String?) async throws -> String {
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<String, Error>) in
            let request = ASAuthorizationAppleIDProvider().createRequest()
            request.requestedScopes = []
            request.nonce = nonce
            let controller = ASAuthorizationController(authorizationRequests: [request])
            controller.delegate = self
            controller.presentationContextProvider = self
            self.continuation = c
            self.controller = controller
            controller.performRequests()
        }
    }

    func authorizationController(controller: ASAuthorizationController, didCompleteWithAuthorization authorization: ASAuthorization) {
        defer { continuation = nil; self.controller = nil }
        if let cred = authorization.credential as? ASAuthorizationAppleIDCredential,
           let data = cred.identityToken, let token = String(data: data, encoding: .utf8) {
            continuation?.resume(returning: token)
        } else {
            continuation?.resume(throwing: AccountSignInError.failed)
        }
    }

    func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        defer { continuation = nil; self.controller = nil }
        continuation?.resume(throwing: (error as? ASAuthorizationError)?.code == .canceled
                             ? AccountSignInError.cancelled : AccountSignInError.failed)
    }

    func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor {
        UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            .flatMap { $0.windows }.first { $0.isKeyWindow } ?? ASPresentationAnchor()
    }
}
