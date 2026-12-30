import Foundation

/// Which road the app is using to reach the Mac. THE CUSTOMER MUST BE ABLE TO SEE THIS: "Can't reach the hub" with
/// no hint of why is what a phone away from home showed when only the home-network client existed.
enum ConnectionRoute: Equatable {
    /// Straight to the Mac over the home network. Fastest; works only when the phone is near it.
    case lan
    /// Through the PrinterPilot relay, sealed end to end. Works from anywhere.
    case relay

    /// One line for Settings. It describes what the app is SET to use, never that a connection is up: Settings must not
    /// assert a live connection the main screen may be contradicting. Plain English; never names a private-network product.
    var summary: String {
        switch self {
        case .lan: return "Using your home Wi-Fi"
        case .relay: return "Using PrinterPilot's relay, which works from anywhere"
        }
    }
}

enum HubRouting {
    /// Which route to use. Pure, so the choice is testable without a network.
    ///  * only one route exists: that one;
    ///  * both exist: the home network, unless it was probed and did NOT answer (unknown counts as "try it": that is
    ///    what the app did before the relay existed, so launching can never be worse than it was).
    static func choose(lanConfigured: Bool, relayPaired: Bool, lanReachable: Bool?) -> ConnectionRoute? {
        switch (lanConfigured, relayPaired) {
        case (false, false): return nil
        case (true, false): return .lan
        case (false, true): return .relay
        case (true, true): return lanReachable == false ? .relay : .lan
        }
    }

    /// Appended to "Can't reach the hub", so the customer learns what to do, not just that it failed.
    ///
    /// IT MUST NOT NAME A CAUSE IT HAS NOT ESTABLISHED. The `.relay` line used to read "Check your Mac is on, awake
    /// and online." On the Mac was on, awake, online and answering throughout, and that sentence sent the
    /// investigation after the wrong machine for a while. The app cannot see which of the Mac, the internet and the
    /// relay is at fault, so it now says what it DID and what it OBSERVED, and says plainly that it cannot tell.
    ///
    /// The two sentences above the route switch are different in kind: each is a fact the app has MEASURED about this
    /// phone, and each names the one thing the customer can actually change. They come first for that reason.
    static func failureHint(route: ConnectionRoute?, relayPaired: Bool, relayProblem: String?,
                            localNetworkDenied: Bool = false, savedAddressRefused: Bool = false) -> String {
        if let measured = measuredProblem(relayProblem: relayProblem, localNetworkDenied: localNetworkDenied,
                                          savedAddressRefused: savedAddressRefused) { return measured }
        switch route {
        case .relay: return "Tried through PrinterPilot's relay and got no answer. That could be the Mac, your internet "
            + "or the relay itself, and the app cannot tell which from here."
        case .lan where relayPaired: return "Tried your home Wi-Fi; the relay will take over if it can."
        case .lan: return "Tried your home Wi-Fi only. To connect from anywhere, open PrinterPilot once while you are at home."
        case nil: return ""
        }
    }

    /// The facts the app has MEASURED about this phone, each naming the one thing the customer can change, or nil when
    /// there are none. Split out of `failureHint` so the "not connected to your Mac yet" card can show them too: a phone
    /// with no relay pairing is the phone most likely to have Local Network switched off, and must still be told.
    static func measuredProblem(relayProblem: String?, localNetworkDenied: Bool, savedAddressRefused: Bool) -> String? {
        if let relayProblem, !relayProblem.isEmpty { return relayProblem }
        if savedAddressRefused { return Self.savedAddressRefusedText }
        if localNetworkDenied { return Self.localNetworkDeniedText }
        return nil
    }

    /// ONE sentence for this problem, wherever it surfaces. It lives here rather than on the Connect screen because
    /// two screens now show it, and the Hub layer is the one both can see; `ConnectViewModel.blockedText` reads it
    /// from here. Two copies would let the Connect screen and the Printers screen tell the customer different things
    /// about the same switch.
    static let localNetworkDeniedText =
        "PrinterPilot is not allowed to look for your hub. Open the iPhone Settings app, choose PrinterPilot, and "
        + "turn on Local Network."

    /// The address in Settings cannot be loaded by this app at all, so no amount of waiting will connect it. Plain
    /// English and no jargon: the customer never typed "App Transport Security" and should not have to read it.
    static let savedAddressRefusedText =
        "The hub address saved in Settings is one this app is not allowed to open. PrinterPilot is looking for your "
        + "Mac on your Wi-Fi instead. If it does not appear, open Settings and connect to your Mac again."
}

/// A phone that is already connected at home asks the Mac for what it needs to pair through the relay, so nothing is
/// typed, scanned or run in a terminal. The Mac's answer is the same JSON `RelayPairingPayload.parse` reads.
enum RelayEnrollment {
    static func fetchPayload(baseURL: URL, token: String, session: URLSession = .hub) async -> RelayPairingPayload? {
        var req = URLRequest(url: baseURL.appendingPathComponent("v1/relay/pairing"), timeoutInterval: 10)
        req.httpMethod = "POST"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        guard let (data, resp) = try? await session.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let text = String(data: data, encoding: .utf8) else { return nil }
        return try? RelayPairingPayload.parse(text)
    }
}

/// Can the app load this address AT ALL, given the App Transport Security exception it ships with?
///
/// WHY THIS EXISTS, and it is a regression not a theory. The app shipped `NSAllowsLocalNetworking` in place of a blanket
/// `NSAllowsArbitraryLoads` (`Info.plist`). That was a real security improvement and is not being undone here. But the user's
/// phone had a Tailscale address saved in Settings, and EVERY camera frame he ever saw arrived over it: the hub's access log for
/// to shows one phone address, `100.64.10.21`, and never a `192.168.x` one. From the build that narrowed ATS onwards, iOS
/// refused that saved address with `-1022` BEFORE a packet left the phone, so the hub logged nothing at all and the app fell to
/// the relay, which cannot carry MJPEG.
///
/// The app then could not recover, because `AppModel.reselectRoute` only looked for the Mac on the Wi-Fi when NO
/// address was saved. A saved address that can never be loaded is a shut door, and the whole point of this type is to
/// let the app tell that apart from a door that is merely closed right now.
///
/// PERMANENT VERSUS TRANSIENT, which is the distinction the fix turns on:
///  * refused here  -> a property of the ADDRESS STRING. It will be refused on every attempt, forever, on every
///    network. So the phone should stop waiting on it and go looking for its Mac immediately.
///  * a timeout or a DNS failure -> a property of the MOMENT. The Mac may be asleep or the phone may be out of the
///    house. Retrying is right and `lanProbe`'s existing three-second probe already handles it. Nothing here fires.
///
/// THIS IS A MODEL OF APPLE'S RULE, NOT APPLE'S RULE. It is therefore pinned against the real thing rather than
/// trusted: `CleartextReachTests` asks a live `URLSession` about each case below and fails if `-1022` and this
/// function ever disagree. That test is the authority; this function is the fast, offline copy. A model that silently
/// drifted from the platform would hand back exactly the bug it was written to fix, so the test is load-bearing.
///
/// Scope, stated so this is not reviewed against a claim it never made: this answers "will ATS refuse the load". It
/// says nothing about whether the host exists, is awake, is the right Mac, or holds the private key — that is
/// `HubIdentityCheck`'s job and it still runs.
enum CleartextReach {

    /// False when ATS will refuse this URL. The aim is to match the platform EXACTLY, not to lean one way: a wrong
    /// "refused" stops the app using a hub that works, and a wrong "permitted" merely costs one doomed request, so
    /// the two errors are not equally cheap but neither is acceptable. Correctness is therefore established by
    /// measurement (`CleartextReachTests.testTheModelAgreesWithRealATSOnThisDevice`) rather than by erring.
    ///
    /// Two places DO deliberately answer "permitted" without knowing: a scheme that is not `http`, and a URL with no
    /// host. Neither is a hub address, and letting them through hands them to the network layer, which already has
    /// sensible answers for both.
    static func permitsLoad(_ url: URL) -> Bool {
        // TLS is never a cleartext question. ATS has opinions about weak TLS; this type does not model them, and a
        // hub on `https` has never been the case that broke.
        guard let scheme = url.scheme?.lowercased(), scheme == "http" else { return true }
        guard let host = url.host?.lowercased(), !host.isEmpty else { return true }
        return permitsCleartext(host: host)
    }

    /// `NSAllowsLocalNetworking` permits cleartext to unqualified names, `.local` names, the private and link-local
    /// IPv4 ranges, and the IPv6 loopback, link-local and unique-local forms. Everything else — a public DNS name, a
    /// public IPv4 or IPv6 address, and the `100.64/10` shared range Tailscale uses — is refused. The `100.64/10`
    /// case is the one that cost the cameras, and every line of this is MEASURED rather than read off Apple's
    /// documentation: `CleartextReachTests.testTheModelAgreesWithRealATSOnThisDevice` drives a real request per case
    /// on iOS, and `AppTransportSecurityTests` pins the exception the bundle ships.
    static func permitsCleartext(host: String) -> Bool {
        let bare = host.hasSuffix(".") ? String(host.dropLast()) : host

        // An IPv6 literal arrives bracketed from some URL spellings and bare from others.
        let unbracketed = bare.hasPrefix("[") && bare.hasSuffix("]") ? String(bare.dropFirst().dropLast()) : bare
        if let v6 = IPv6Shape(unbracketed) { return v6.isLocal }

        if let v4 = IPv4Shape(bare) { return v4.isPrivateOrLinkLocalOrLoopback }

        // A name, not an address. No dot at all is an unqualified host name; `.local` is Bonjour. Both are permitted.
        if !bare.contains(".") { return true }
        return bare.hasSuffix(".local")
    }

    // MARK: Address shapes

    /// A dotted-quad, or nil if the string is not one. Deliberately strict: a name that merely looks numeric
    /// ("10.foo.com") must be treated as a name, or it would be wrongly permitted.
    private struct IPv4Shape {
        let octets: [Int]
        init?(_ s: String) {
            let parts = s.split(separator: ".", omittingEmptySubsequences: false)
            guard parts.count == 4 else { return nil }
            var out: [Int] = []
            for p in parts {
                guard !p.isEmpty, p.count <= 3, p.allSatisfy(\.isASCII), p.allSatisfy(\.isNumber),
                      let v = Int(p), (0...255).contains(v) else { return nil }
                out.append(v)
            }
            octets = out
        }

        /// RFC 1918 private, RFC 3927 link-local, and loopback. NOT RFC 6598 `100.64/10`, which is the shared
        /// address space Tailscale hands out and which ATS treats as public.
        var isPrivateOrLinkLocalOrLoopback: Bool {
            switch (octets[0], octets[1]) {
            case (127, _): return true                      // 127.0.0.0/8   loopback
            case (10, _): return true                       // 10.0.0.0/8
            case (192, 168): return true                    // 192.168.50.0/16
            case (169, 254): return true                    // 169.254.0.0/16 link-local
            case (172, let b) where (16...31).contains(b): return true   // 172.16.0.0/12
            default: return false
            }
        }
    }

    /// Just enough of an IPv6 literal to spot loopback and link-local. Anything else IPv6 is treated as public,
    /// which is the conservative answer for a hub at home (it would be reached by `.local` or a private v4).
    private struct IPv6Shape {
        let text: String
        init?(_ s: String) {
            // A zone index (`fe80::1%en0`) is part of the literal, not the address.
            let withoutZone = s.split(separator: "%", maxSplits: 1).first.map(String.init) ?? s
            guard withoutZone.contains(":") else { return nil }
            let allowed = Set("0123456789abcdef:.")
            guard !withoutZone.isEmpty, withoutZone.allSatisfy({ allowed.contains($0) }) else { return nil }
            text = withoutZone
        }

        /// Loopback, link-local (`fe80::/10`) and unique-local (`fc00::/7`). ULA is included because a hub on an
        /// IPv6-only home network is reached that way and refusing it would stop the app using a hub that works —
        /// the one failure worse than the bug this type fixes. Which of these the platform ACTUALLY permits is
        /// measured, not assumed: `CleartextReachTests.testTheModelAgreesWithRealATSOnThisDevice` drives a real
        /// request for each of these forms, so a wrong guess here turns that test red rather than shipping.
        var isLocal: Bool {
            // `::1` is the usual spelling; the fully written-out form is legal and does appear from some URL
            // parsers, so both are accepted rather than only the short one.
            if text == "::1" || text == "0:0:0:0:0:0:0:1" { return true }
            // Leading nibbles: fe80::/10 is fe8/fe9/fea/feb; fc00::/7 is fc/fd.
            if ["fe8", "fe9", "fea", "feb"].contains(where: { text.hasPrefix($0) }) { return true }
            return ["fc", "fd"].contains { text.hasPrefix($0) }
        }
    }
}
