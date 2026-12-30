import Foundation

// Finding the Mac on the phone's own Wi-Fi, for a phone that was paired through the relay and was never given an
// address. The relay route works from anywhere, but it is slower, it cannot carry live video, and it keeps a
// WebSocket open across the internet to reach a machine in the next room.
// Who the machine is gets settled first: `HubIdentityCheck.swift`.

/// The token this phone holds for ITS OWN Mac's home-network door, keyed by that Mac's routing key so a token can never
/// be offered to a different Mac. Held in the Keychain; the ADDRESS is deliberately not stored (routers reassign them).
struct LANCredentialStore {
    let secrets: SecretStore
    private func account(_ hubRouting: String) -> String { "lan-credential:\(hubRouting)" }
    /// A token that has never crossed the network unencrypted. The other one is replaced once the encrypted door is in use.
    private func cleanAccount(_ hubRouting: String) -> String { "lan-credential-tls:\(hubRouting)" }

    func token(for hubRouting: String) -> String? { secrets.read(cleanAccount(hubRouting)) ?? secrets.read(account(hubRouting)) }
    func neverSentPlain(_ hubRouting: String) -> Bool { secrets.read(cleanAccount(hubRouting)) != nil }
    func save(_ token: String, for hubRouting: String, encrypted: Bool = false) {
        guard (try? secrets.write(token, account: encrypted ? cleanAccount(hubRouting) : account(hubRouting))) != nil else { return }
        secrets.delete(encrypted ? account(hubRouting) : cleanAccount(hubRouting))      // the Mac keeps only the newest
    }
    func forget(_ hubRouting: String) { secrets.delete(account(hubRouting)); secrets.delete(cleanAccount(hubRouting)) }
}

enum LANHome {
    /// Which of the announcements the phone heard can be the paired Mac, in the order to try them. Announcements
    /// carrying a DIFFERENT routing key are skipped without being contacted. This is only a filter: the signature
    /// check, not the announcement, is what decides.
    static func candidates(_ hubs: [DiscoveredHub], pinnedRouting: String) -> [URL] {
        hubs.filter { $0.hubId == nil || $0.hubId == pinnedRouting }
            .flatMap(\.addresses)
            .compactMap { HubSettings.baseURL(from: $0) }
    }

    /// The first announced address whose machine PROVES it is the paired Mac. nil = it is not on this network.
    static func find(in search: HubSearch, pinnedRouting: String,
                     verify: (URL, String) async -> Bool) async -> URL? {
        for url in candidates(search.hubs, pinnedRouting: pinnedRouting) {
            if await verify(url, pinnedRouting) { return url }
        }
        return nil
    }

    /// Asks the Mac, through the relay (sealed end to end), for a token that opens its home-network door.
    static let fetchCredentialOverRelay: (RelayTransport) async -> String? = { transport in
        guard let r = try? await transport.request(method: "POST", path: "/v1/lan/credential"), r.status == 200,
              let obj = (try? JSONSerialization.jsonObject(with: r.body)) as? [String: Any],
              let token = obj["token"] as? String, token.hasPrefix("pp_") else { return nil }
        return token
    }
}
