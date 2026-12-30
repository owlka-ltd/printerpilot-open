import Foundation

// Compiled into BOTH the app and the PrinterPilotShare extension. Keep it Foundation-only:
// the extension has a small memory ceiling and must never link UI, hub or networking code.

/// What a share (or a `printerpilot://import` link) leaves in the inbox for the app.
struct InboxItem: Codable, Equatable, Identifiable, Sendable {
    enum Kind: String, Codable, Sendable { case file, link }

    var id: String
    var receivedAt: Date
    var kind: Kind
    /// Files only: a clean, single-component name (see `SafeFilename`).
    var filename: String?
    /// Links only: an `https` URL (see `ImportURLPolicy`).
    var url: String?
    /// "MakerWorld", "Printables", or the bare host. Derived from the URL, never trusted from outside.
    var sourceSite: String?
    // What the page itself offered, all optional. Safari's page script supplies them when it can.
    var title: String?
    var author: String?
    var license: String?
    var thumbnailUrl: String?

    init(id: String = UUID().uuidString, receivedAt: Date = Date(), kind: Kind, filename: String? = nil,
         url: String? = nil, sourceSite: String? = nil, title: String? = nil, author: String? = nil,
         license: String? = nil, thumbnailUrl: String? = nil) {
        // Whole milliseconds, so the stored JSON reads back equal.
        self.id = id; self.receivedAt = Date(timeIntervalSince1970: (receivedAt.timeIntervalSince1970 * 1000).rounded(.down) / 1000); self.kind = kind; self.filename = filename
        self.url = url; self.sourceSite = sourceSite ?? url.flatMap { SourceSite.name(forURL: $0) }
        self.title = title; self.author = author; self.license = license; self.thumbnailUrl = thumbnailUrl
    }

    /// The file extension, lower-cased, for a file item.
    var fileExtension: String? {
        guard let filename else { return nil }
        let e = (filename as NSString).pathExtension.lowercased()
        return e.isEmpty ? nil : e
    }

    /// What to call it on screen: the page title or the filename, else the link.
    var displayName: String {
        if let t = title?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty { return t }
        if let filename { return filename }
        return url ?? "Model"
    }

    static func makeEncoder() -> JSONEncoder {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .millisecondsSince1970
        e.outputFormatting = [.sortedKeys]
        return e
    }
    static func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .millisecondsSince1970
        return d
    }
}

enum SourceSite {
    /// `makerworld.com` -> "MakerWorld", `printables.com` -> "Printables", anything else -> the bare
    /// host. Subdomains match on a whole-label boundary, so `evilmakerworld.com` stays itself.
    static func name(forHost rawHost: String) -> String {
        var host = rawHost.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
        if host.hasPrefix("www.") { host.removeFirst(4) }
        for (domain, label) in [("makerworld.com", "MakerWorld"), ("printables.com", "Printables"),
                                   ("thingiverse.com", "Thingiverse"), ("myminifactory.com", "MyMiniFactory")] {
            if host == domain || host.hasSuffix("." + domain) { return label }
        }
        return host
    }

    static func name(forURL string: String) -> String? {
        guard let host = URL(string: string)?.host, !host.isEmpty else { return nil }
        return name(forHost: host)
    }
}

/// File names that arrive from outside are never used as paths until they pass this.
enum SafeFilename {
    static let accepted: Set<String> = ["3mf", "stl", "step", "stp", "gcode", "zip"]

    /// Strict: returns the name unchanged if it is a plain single component, else nil.
    /// Rejects separators, `..`, hidden names, control characters and NUL.
    static func validated(_ name: String?) -> String? {
        guard let name, !name.isEmpty, name.count <= 200 else { return nil }
        if name.contains("/") || name.contains("\\") || name.contains("..") { return nil }
        if name.hasPrefix(".") || name != name.trimmingCharacters(in: .whitespaces) { return nil }
        if name.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) || $0.value == 0 }) { return nil }
        return name
    }

    /// Lenient, for names the OS hands the extension: keep the last path component, replace anything
    /// unsafe, then require the result to pass `validated`. Falls back to `fallback`.
    static func sanitised(_ raw: String?, fallback: String) -> String {
        let last = (raw ?? "").replacingOccurrences(of: "\\", with: "/").split(separator: "/").last.map(String.init) ?? ""
        var cleaned = String(last.unicodeScalars.map { CharacterSet.controlCharacters.contains($0) ? "_" : Character($0) })
        cleaned = cleaned.replacingOccurrences(of: "..", with: "_").trimmingCharacters(in: .whitespaces)
        while cleaned.hasPrefix(".") { cleaned.removeFirst() }
        if cleaned.count > 120 {
            let ext = (cleaned as NSString).pathExtension
            let stem = String((cleaned as NSString).deletingPathExtension.prefix(100))
            cleaned = ext.isEmpty ? stem : stem + "." + ext
        }
        return validated(cleaned) ?? fallback
    }

    static func isSupported(_ name: String) -> Bool {
        accepted.contains((name as NSString).pathExtension.lowercased())
    }
}
