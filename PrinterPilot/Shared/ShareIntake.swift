import Foundation

/// The decision the share extension makes about one attachment, kept apart from `NSItemProvider` so
/// it can be tested. `ShareViewController` only does the loading.
enum ShareIntake {
    /// A pasted or shared piece of text: take its first https link, if any.
    static func link(fromText text: String) -> URL? { ImportURLPolicy.firstHTTPSURL(in: text) }

    /// A web URL from a share. Must be https; a `file:` URL is a file, not a link.
    static func link(fromURL url: URL) -> URL? {
        if case .success(let ok) = ImportURLPolicy.validatedImportURL(url.absoluteString) { return ok }
        return nil
    }

    /// Builds the inbox item for a link, folding in whatever the page offered.
    static func linkItem(url: URL, title: String?, author: String? = nil, license: String? = nil,
                         thumbnail: String? = nil, now: Date = Date()) -> InboxItem {
        let cleanTitle = title.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.flatMap { $0.isEmpty || $0 == url.absoluteString ? nil : String($0.prefix(200)) }
        // A thumbnail is only ever an https address; anything else is dropped rather than carried.
        let thumb = thumbnail.flatMap { s -> String? in
            if case .success(let u) = ImportURLPolicy.validatedImportURL(s) { return u.absoluteString } else { return nil }
        }
        return InboxItem(receivedAt: now, kind: .link, url: url.absoluteString, title: cleanTitle,
                         author: author.map { String($0.prefix(120)) }, license: license.map { String($0.prefix(120)) }, thumbnailUrl: thumb)
    }

    /// The inbox item for a file the extension is about to copy in. nil when the type is not one we take.
    static func fileItem(originalName: String?, now: Date = Date()) -> InboxItem? {
        let name = SafeFilename.sanitised(originalName, fallback: "model")
        guard SafeFilename.isSupported(name) else { return nil }
        return InboxItem(receivedAt: now, kind: .file, filename: name)
    }
}
