import Foundation

/// Everything that arrives by `printerpilot://` goes through here first. A URL scheme is callable by
/// any web page, so the rules are strict, and the route never fetches anything: an import link becomes
/// an inbox item the customer sees and decides on.
enum ImportURLPolicy {
    enum Route: Equatable {
        case importLink(URL)
        case open(id: String)
        /// `printerpilot://printer?id=<printer id>` — show that printer's page. What a tap on a
        /// Live Activity or an alert notification resolves to. Navigation only: it starts nothing
        /// and fetches nothing, so a web page calling it costs the customer a screen change.
        case printer(id: String)
    }

    enum Rejection: Error, Equatable {
        case wrongScheme, unknownAction, missingValue, duplicateValue, tooLong
        case notHTTPS, badHost, credentialsInURL, badID
    }

    static let scheme = "printerpilot"
    static let maxLength = 2048

    static func parse(_ url: URL) -> Result<Route, Rejection> {
        guard url.absoluteString.count <= maxLength else { return .failure(.tooLong) }
        guard url.scheme?.lowercased() == scheme else { return .failure(.wrongScheme) }
        guard let comps = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return .failure(.unknownAction) }
        // `printerpilot://import?...`: the action is the host. Nothing else is a route.
        let action = (comps.host ?? "").lowercased()
        guard comps.path.isEmpty || comps.path == "/" else { return .failure(.unknownAction) }
        let items = comps.queryItems ?? []
        switch action {
        case "import":
            let values = items.filter { $0.name == "url" }
            guard values.count <= 1 else { return .failure(.duplicateValue) }
            guard let raw = values.first?.value, !raw.isEmpty else { return .failure(.missingValue) }
            return validatedImportURL(raw).map(Route.importLink)
        case "open":
            let values = items.filter { $0.name == "id" }
            guard values.count <= 1 else { return .failure(.duplicateValue) }
            guard let raw = values.first?.value, !raw.isEmpty else { return .failure(.missingValue) }
            return validatedLibraryID(raw).map(Route.open(id:))
        case "printer":
            let values = items.filter { $0.name == "id" }
            guard values.count <= 1 else { return .failure(.duplicateValue) }
            guard let raw = values.first?.value, !raw.isEmpty else { return .failure(.missingValue) }
            return validatedPrinterID(raw).map(Route.printer(id:))
        default:
            return .failure(.unknownAction)
        }
    }

    /// An import URL must be `https`, carry no credentials, and name a public-looking host: it needs a
    /// dot and must not be an IP address or `localhost`, so a web page cannot aim us at the home network.
    static func validatedImportURL(_ raw: String) -> Result<URL, Rejection> {
        guard raw.count <= maxLength, let url = URL(string: raw), let comps = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            return .failure(.badHost)
        }
        guard comps.scheme?.lowercased() == "https" else { return .failure(.notHTTPS) }
        guard comps.user == nil, comps.password == nil else { return .failure(.credentialsInURL) }
        guard let host = comps.host?.lowercased(), isPublicLookingHost(host) else { return .failure(.badHost) }
        return .success(url)
    }

    static func isPublicLookingHost(_ host: String) -> Bool {
        guard host.contains("."), host != "localhost", !host.hasSuffix(".local"), !host.hasSuffix(".localhost") else { return false }
        if host.contains(":") { return false }                       // IPv6 literal
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        if labels.contains(where: \.isEmpty) { return false }
        if labels.allSatisfy({ $0.allSatisfy(\.isNumber) }) { return false }   // IPv4 literal
        return true
    }

    /// Library ids are opaque, but they are never a path: letters, digits, `.`, `_`, `-`.
    static func validatedLibraryID(_ raw: String) -> Result<String, Rejection> {
        guard raw.count <= 128, !raw.contains(".."), let first = raw.unicodeScalars.first,
              CharacterSet.alphanumerics.contains(first), first.isASCII,
              raw.unicodeScalars.allSatisfy({ $0.isASCII && (CharacterSet.alphanumerics.contains($0) || "._-".unicodeScalars.contains($0)) })
        else { return .failure(.badID) }
        return .success(raw)
    }

    /// Printer ids are minted by the hub from whatever the printer calls itself, so they are NOT
    /// held to the library id's shape — a serial with a `+` or a `:` in it would be refused and
    /// the customer would get "That link isn't one PrinterPilot can open" for tapping their own
    /// notification. The route only ever changes which screen is showing, and an id matching no
    /// printer does nothing at all, so the bar is "not a path and not a control character".
    static func validatedPrinterID(_ raw: String) -> Result<String, Rejection> {
        guard raw.count <= 128, !raw.contains(".."), !raw.contains("/"), !raw.contains("\\"),
              raw.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) })
        else { return .failure(.badID) }
        return .success(raw)
    }

    /// The first `https` URL in a block of text, for shares of plain text that contain a link.
    static func firstHTTPSURL(in text: String) -> URL? {
        guard let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue) else { return nil }
        let range = NSRange(text.startIndex..., in: text)
        for match in detector.matches(in: text, options: [], range: range) {
            if let u = match.url, case .success(let ok) = validatedImportURL(u.absoluteString) { return ok }
        }
        return nil
    }
}
