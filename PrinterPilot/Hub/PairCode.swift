import Foundation

/// The 12-character pairing code, the phone's half. Ported from Owlka (the relay's `pair_code.rs`; the hub's half
/// is `relay_pair_code.py`): same alphabet, same normalisation, same `/pair-code/lookup` route. The relay maps a code to
/// a deeplink; it never decides who may pair, the Mac still checks the one-time secret inside it.
enum PairCode {
    /// One setting to move the lookup to a different relay. A phone that has never paired does not yet know the relay
    /// its Mac uses, so the code is looked up here first; the deeplink then names the Mac's own relay.
    ///
    /// This is PrinterPilot's own relay, a separate service with its own pair-code database: a code registered on one relay
    /// cannot be found on another. `relay.example.com` is a placeholder for the relay you host. The hub's half of the
    /// same answer is `PRINTERPILOT_RELAY_URL` in `hub/launchd/com.example.printerpilot-hub.plist`, and
    /// `hub/tests/test_relay_pairing_routes.py::test_the_app_and_the_hub_agree_on_which_relay` reads THIS line and fails if the two ever
    /// disagree again.
    static let defaultRelayURL = URL(string: "https://relay.example.com")!

    /// The relay a lookup goes to: `defaultRelayURL`, except in a UI test run (DEBUG build launched with `--uitesting`) given
    /// `PP_TEST_RELAY_URL`, which points at the made-up workshop's stand-in relay on loopback (tools/workshop/fake_relay.py).
    /// The UX sweep must never reach the real relay; a release build never reads the variable.
    static var lookupRelayURL: URL {
        #if DEBUG
        if CommandLine.arguments.contains("--uitesting"),
           let s = ProcessInfo.processInfo.environment["PP_TEST_RELAY_URL"], let u = URL(string: s), u.host != nil { return u }
        #endif
        return defaultRelayURL
    }

    static let alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    static let length = 12

    /// Strip spaces and hyphens, upper-case: exactly what the relay does, so a pasted `abcd-efgh-jkmn` works.
    static func normalize(_ raw: String) -> String {
        String(raw.filter { !$0.isWhitespace && $0 != "-" }).uppercased()
    }

    static func isWellFormed(_ normalized: String) -> Bool {
        normalized.count == length && normalized.allSatisfy { alphabet.contains($0) }
    }

    enum Outcome: Equatable {
        case found(RelayPairingPayload)
        case failed(String)
    }

    /// `printerpilot://pair?desktop=<routing>&desktop_box=<box>&relay=<url>&secret=<one-time secret>`
    static func payload(fromDeeplink text: String) -> RelayPairingPayload? {
        guard let comps = URLComponents(string: text), comps.scheme == "printerpilot", comps.host == "pair" else { return nil }
        func q(_ name: String) -> String? { comps.queryItems?.first { $0.name == name }?.value }
        guard let hub = q("desktop"), let box = q("desktop_box"), let relay = q("relay"), let secret = q("secret"),
              let url = URL(string: relay), ["https", "http"].contains(url.scheme?.lowercased() ?? ""), url.host != nil,
              Data(base64Encoded: hub)?.count == 32, Data(base64Encoded: box)?.count == 32, !secret.isEmpty
        else { return nil }
        return RelayPairingPayload(relayURL: url, hubRouting: hub, hubBox: box, secret: secret)
    }

    /// Plain English for every way the relay can say no (`pair_code.rs`, contract section 2).
    static func message(forStatus status: Int, error: String?, retryAfter: Int?) -> String {
        switch (status, error) {
        case (400, _): return "That doesn't look like a PrinterPilot code. It has 12 letters and numbers."
        case (404, _): return "That code isn't recognised. Check it, or ask for a new one."
        case (410, "code_revoked"): return "That code was cancelled. Ask for a new one."
        case (410, _): return "That code has expired. Ask for a new one."
        case (429, _):
            if let s = retryAfter, s > 0 { return "Too many tries. Wait \(s < 90 ? "\(s) seconds" : "\(s / 60) minutes"), then try again." }
            return "Too many tries. Wait a minute, then try again."
        default: return "PrinterPilot couldn't look that code up (\(status)). Try again in a moment."
        }
    }

    static func lookup(code raw: String, relay: URL = lookupRelayURL, session: URLSession = .shared) async -> Outcome {
        let code = normalize(raw)
        guard isWellFormed(code) else { return .failed(message(forStatus: 400, error: nil, retryAfter: nil)) }
        var req = URLRequest(url: relay.appendingPathComponent("pair-code/lookup"), timeoutInterval: 15)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: ["code": code])
        guard let (data, resp) = try? await session.data(for: req), let http = resp as? HTTPURLResponse else {
            return .failed("Can't reach PrinterPilot. Check your internet connection and try again.")
        }
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        guard http.statusCode == 200 else {
            return .failed(message(forStatus: http.statusCode, error: obj?["error"] as? String,
                                   retryAfter: obj?["retry_after_secs"] as? Int))
        }
        guard let link = obj?["deeplink"] as? String, let payload = payload(fromDeeplink: link) else {
            return .failed("That code led somewhere this version of PrinterPilot can't open.")
        }
        return .found(payload)
    }
}
