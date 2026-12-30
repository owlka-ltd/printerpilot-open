import Foundation

/// Registers the phone's APNs token with the hub.
///
/// The old app read a UserDefaults key (`serverHost`) that nothing ever wrote, so it
/// never registered. The host now comes from `HubSettings`, the same place every other
/// hub call reads it. The contract (v1) does not list a registration route; this uses
/// `POST /register-device` on the hub, as the old conversation server did.
enum PushRegistrar {
    static let tokenKey = "apnsDeviceToken"

    /// The identity the hub will use as the APNs topic, taken from the BUILD rather than
    /// written down. A hard-coded value here survived the move to Owlka Ltd and would have
    /// sent `com.example.printerpilot` alongside a token minted for
    /// `com.owlkaltd.printerpilot`: Apple answers `TopicDisallowed`, every push is dropped,
    /// and nothing on the phone says so. Asking the bundle cannot drift from what was signed.
    static var bundleId: String { Bundle.main.bundleIdentifier ?? "" }

    /// WHICH APPLE SERVER THIS BUILD'S TOKEN BELONGS TO, taken from how the build is signed.
    ///
    /// A device token only works against one APNs environment, and Apple answers `BadDeviceToken` to the other.
    /// Debug builds (Xcode, `deploy_to_phone.sh`) use `PrinterPilot.entitlements` (`aps-environment` =
    /// development, so a SANDBOX token); Release builds, which is what TestFlight and the App Store ship, use
    /// `PrinterPilotRelease.entitlements` (`production`). The two entitlements files and this switch are the same
    /// fact written twice, so change them together. The hub reads this and sends to the matching host.
    static var apnsEnvironment: String {
        #if DEBUG
        return "sandbox"
        #else
        return "production"
        #endif
    }

    static func request(token: String, settings: HubSettings) -> URLRequest? {
        request(token: token, base: settings.baseURL, bearer: settings.token)
    }

    /// THE ONE CHOKEPOINT, which is why the refused-address check lives here rather than at each caller. Four paths
    /// reach this: `request(token:settings:)`, `register(settings:)`, `register(base:bearer:)` and
    /// `registerIfPossible(settings:)`. Two of them take the address straight from `HubSettings`, so a saved address
    /// iOS will not load (`CleartextReach`) produced a fire-and-forget POST that could never arrive. Harmless, but it
    /// is also pointless, and leaving it meant "a refused address is never handed to the network" was not true.
    /// Returning nil here is what the callers already do for a missing address, so no caller changes.
    static func request(token: String, base: URL?, bearer: String) -> URLRequest? {
        guard let base, !token.isEmpty, CleartextReach.permitsLoad(base) else { return nil }
        var r = URLRequest(url: HubTLS.shared.secured(base).appendingPathComponent("register-device"), timeoutInterval: 15)
        r.httpMethod = "POST"
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if !bearer.isEmpty { r.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization") }
        r.httpBody = try? JSONSerialization.data(withJSONObject: ["device_token": token, "bundle_id": bundleId,
                                                                    "apns_environment": apnsEnvironment])
        return r
    }

    /// The JSON the hub's `/register-device` takes. One builder for both roads, so the home network and the relay send the same thing.
    static func body(token: String) -> Data? {
        guard !token.isEmpty else { return nil }
        return try? JSONSerialization.data(withJSONObject: ["device_token": token, "bundle_id": bundleId,
                                                                    "apns_environment": apnsEnvironment])
    }

    /// Registers over the home network. Returns the HTTP status, or nil when nothing answered (a transport error): the
    /// caller must tell those apart, because a refusal will not get better by asking again and silence might.
    static func register(settings: HubSettings, defaults: UserDefaults = .standard,
                         session: URLSession = .hub) async -> Int? {
        guard let token = defaults.string(forKey: tokenKey),
              let req = request(token: token, settings: settings),
              let (_, resp) = try? await session.data(for: req) else { return nil }
        return (resp as? HTTPURLResponse)?.statusCode
    }

    /// The same registration to a home-network door that is not in `HubSettings` (one the phone found on its own).
    static func register(base: URL, bearer: String, defaults: UserDefaults = .standard,
                         session: URLSession = .hub) async -> Int? {
        guard let token = defaults.string(forKey: tokenKey),
              let req = request(token: token, base: base, bearer: bearer),
              let (_, resp) = try? await session.data(for: req) else { return nil }
        return (resp as? HTTPURLResponse)?.statusCode
    }

    /// Call after the token arrives AND whenever the hub address changes.
    static func registerIfPossible(settings: HubSettings, defaults: UserDefaults = .standard,
                                   session: URLSession = .hub) {
        guard let token = defaults.string(forKey: tokenKey),
              let req = request(token: token, settings: settings) else { return }
        session.dataTask(with: req) { _, _, _ in }.resume()
    }
}
