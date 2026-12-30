import Foundation

enum AppGroup {
    /// Registered under Owlka Ltd (team YOURTEAMID), along with both bundle ids. It lives in four places
    /// -- this constant and three entitlements files -- and `EntitlementsConsistencyTests` fails if any
    /// one of them drifts, because a half-renamed App Group fails SILENTLY: the extension writes to one
    /// container, the app reads another, and the customer simply never sees the file they shared.
    static let identifier = "group.com.owlkaltd.printerpilot"

    static func inboxRoot() -> URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: identifier)?
            .appendingPathComponent("Inbox", isDirectory: true)
    }
}

/// The hand-off between the share extension and the app, in the App Group container.
///
/// Layout: `Inbox/<id>/item.json` plus, for a file, `Inbox/<id>/<filename>`.
///
/// **An item is never lost.** It is written whole into `Inbox/.staging/<id>` and moved into place with
/// one rename, so a reader sees a complete item or nothing. Only `remove(id:)` ever deletes an item, and
/// the app calls it only after the hub has definitively accepted it. Everything else here is read-only
/// with respect to items already in the inbox.
final class InboxStore: @unchecked Sendable {
    let root: URL
    private let fm = FileManager.default
    private var staging: URL { root.appendingPathComponent(".staging", isDirectory: true) }

    init(root: URL) { self.root = root }

    /// The App Group inbox, or nil if the group container is unavailable.
    static func shared() -> InboxStore? { AppGroup.inboxRoot().map(InboxStore.init(root:)) }

    // MARK: Writing (extension and app)

    /// Stores `item`, copying `payload` in beside it for a file. Throws, leaving nothing half-written.
    @discardableResult
    func add(_ item: InboxItem, payload: URL? = nil) throws -> InboxItem {
        var item = item
        if item.kind == .file {
            guard let name = SafeFilename.validated(item.filename), payload != nil else { throw InboxError.badItem }
            item.filename = name
        } else {
            guard item.url != nil else { throw InboxError.badItem }
        }
        try fm.createDirectory(at: staging, withIntermediateDirectories: true)
        let work = staging.appendingPathComponent(item.id, isDirectory: true)
        try? fm.removeItem(at: work)
        try fm.createDirectory(at: work, withIntermediateDirectories: true)
        do {
            if let payload, let name = item.filename { try fm.copyItem(at: payload, to: work.appendingPathComponent(name)) }
            try InboxItem.makeEncoder().encode(item).write(to: work.appendingPathComponent("item.json"), options: .atomic)
            let final = root.appendingPathComponent(item.id, isDirectory: true)
            if fm.fileExists(atPath: final.path) { try fm.removeItem(at: work); return item }   // same id twice: already there
            try fm.moveItem(at: work, to: final)
        } catch {
            try? fm.removeItem(at: work)
            throw error
        }
        return item
    }

    // MARK: Reading (app)

    /// Every complete item, oldest first. A directory with no readable `item.json` is skipped, never deleted.
    func pending() -> [InboxItem] {
        let dirs = (try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles])) ?? []
        var out: [InboxItem] = []
        for dir in dirs {
            guard let data = try? Data(contentsOf: dir.appendingPathComponent("item.json")),
                  let item = try? InboxItem.makeDecoder().decode(InboxItem.self, from: data),
                  item.id == dir.lastPathComponent else { continue }
            if item.kind == .file, SafeFilename.validated(item.filename) == nil { continue }
            out.append(item)
        }
        return out.sorted { ($0.receivedAt, $0.id) < ($1.receivedAt, $1.id) }
    }

    /// Where a file item's bytes are, if they are really there and really inside the item's folder.
    func payloadURL(for item: InboxItem) -> URL? {
        guard item.kind == .file, let name = SafeFilename.validated(item.filename) else { return nil }
        let dir = root.appendingPathComponent(item.id, isDirectory: true)
        let url = dir.appendingPathComponent(name)
        guard url.standardizedFileURL.deletingLastPathComponent().path == dir.standardizedFileURL.path,
              fm.fileExists(atPath: url.path) else { return nil }
        return url
    }

    // MARK: Removing (app, only after the hub accepted)

    func remove(id: String) {
        guard SafeFilename.validated(id) != nil, !id.hasPrefix(".") else { return }
        try? fm.removeItem(at: root.appendingPathComponent(id, isDirectory: true))
    }

    /// Clears half-written staging folders left by an extension that was killed. Staged work is never
    /// visible to `pending()`, so only stale ones (older than `olderThan`) are removed.
    func sweepStaging(olderThan age: TimeInterval = 3600, now: Date = Date()) {
        let dirs = (try? fm.contentsOfDirectory(at: staging, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        for dir in dirs {
            let modified = (try? dir.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .distantPast
            if now.timeIntervalSince(modified) > age { try? fm.removeItem(at: dir) }
        }
    }
}

enum InboxError: Error { case badItem }
