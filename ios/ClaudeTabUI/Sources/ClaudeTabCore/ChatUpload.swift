import Foundation

/// A video in the chat (a video said "Didn't send" in PrinterPilot while photos went). Pure, so tested.
///
/// A VIDEO IS NOT HELD TO THE PHONE'S FILE LIMIT. The composer's `maxAttachmentBytes` (4 GB) is for files; a video is compressed on
/// the phone first (VideoPrep, the reference app's encoder) and the SERVER's `begin` says what it takes (PrinterPilot's hub: 200 MB
/// for the owner's videos). Holding a video to 8 MB on the phone was the failure: the 8 MB check ran before a byte was sent, so the
/// hub never saw the video at all.
public enum ChatVideo {
    /// What the servers' `sniff` recognises as a video: ISO BMFF (mov, mp4, m4v, 3gp) and Matroska (mkv, webm).
    public static let extensions: Set<String> = ["mov", "mp4", "m4v", "3gp", "mkv", "webm"]
    public static func looksLikeVideo(_ name: String) -> Bool {
        extensions.contains((name as NSString).pathExtension.lowercased())
    }
    /// The size problem for a file about to be staged or sent, nil = fine. A video only has to be non-empty here.
    public static func problem(name: String, size: Int, maxNonVideo: Int) -> String? {
        if looksLikeVideo(name) { return size <= 0 ? "That video is empty." : nil }
        return ChatAttachmentPlan.problem(size: size, max: maxNonVideo)
    }

    /// A VIDEO ON A SENT MESSAGE SHOWS AS A PICTURE (a screen recording in another app's chat showed as a plain file icon and its
    /// name). The transcript draws its first frame with a play mark, as Photos and Messages do. The frame comes from the video
    /// itself (the servers store the bytes, no separate thumbnail), so a video up to this size is fetched for its picture by itself;
    /// a bigger one shows the play tile and loads on a tap, so scrolling past a long clip never costs its whole download over a
    /// phone's connection.
    public static let posterFetchMaxBytes = 60 * 1024 * 1024
    public static func fetchesPosterByItself(sizeBytes: Int) -> Bool { sizeBytes <= posterFetchMaxBytes }
    /// How many videos are read back for their pictures at once: a screen of video tiles queues, it does not download all.
    public static let posterFetchesAtOnce = 2
    /// After a video's picture could not be had, a tile waits this long before trying again (a tap tries at once).
    public static let posterRetryAfter: TimeInterval = 300
    public static func mayRetryPoster(failedAt: Date, now: Date) -> Bool { now.timeIntervalSince(failedAt) >= posterRetryAfter }
    /// The extension a video's cached copy is saved under: AVFoundation goes by it, and the servers keep the bytes as
    /// `.bin`. The name's own when it is a video one, else `mov` (what the phone sends when the name has none).
    public static func cacheExtension(for name: String) -> String {
        let ext = (name as NSString).pathExtension.lowercased()
        return extensions.contains(ext) ? ext : "mov"
    }
}

/// When a failed upload request is tried again, as the reference app's sender does (#711: fail an attachment only on a
/// STRETCH of no progress, not on the first hiccup). A video is hundreds of pieces over a phone's uplink, often through
/// the relay; one dropped request must not throw the whole video away. The hub takes a repeated piece as a no-op, so a
/// retry is safe.
public enum ChatUploadRetry {
    /// Waits before attempts 2, 3, ... (about 30 s of no progress in all before the piece is given up).
    public static let delays: [TimeInterval] = [1, 2, 4, 8, 15]
    /// nil = do not try again: the server answered and refused (a 4xx other than a timeout or "too many"), or the
    /// attempts are used up.
    public static func delay(afterFailedAttempt attempt: Int, status: Int?) -> TimeInterval? {
        if let s = status, (400..<500).contains(s), s != 408, s != 429 { return nil }
        guard attempt >= 1, attempt <= delays.count else { return nil }
        return delays[attempt - 1]
    }
}

/// AFTER `ChatUploadRetry` HAS GIVEN UP (about 30 s), a photo or a message is not left at "Didn't send" / "Not sent" for the person
/// to notice: it tries again BY ITSELF, after these waits (then every 30 s), for as long as it is still there (the photo in the
/// composer, the message in the unsent list). A photo once stayed at "Didn't send" after a server restart had finished. A REFUSAL DOES NOT STOP IT EITHER, it only slows it
/// (`refusedDelays`: 1, 2, 5, then every 15 min, so a refusal that does not lift costs little), and the chip says "Didn't send"
/// with the server's words meanwhile. A refusal is the server's answer NOW, not for ever (a limit can be lifted). Sending the same message twice is safe: the server keeps one message per client
/// id (`claude_tab.service.duplicate`).
public enum ChatAutoRetry {
    public static let delays: [TimeInterval] = [5, 10, 20, 30]
    /// How long after each refusal before asking the server again (then every 15 min).
    public static let refusedDelays: [TimeInterval] = [60, 120, 300, 900]
    /// The server answered and said no (a 4xx other than a timeout or "too many"): shown as "Didn't send", retried slowly.
    public static func isRefusal(_ status: Int?) -> Bool {
        guard let s = status else { return false }
        return (400..<500).contains(s) && s != 408 && s != 429
    }
    /// The wait before trying again by itself; nil only before the first failure. `round` counts failed rounds, from 1.
    public static func delay(afterFailedRound round: Int, status: Int?) -> TimeInterval? {
        guard round >= 1 else { return nil }
        if isRefusal(status) { return refusedDelays[min(round, refusedDelays.count) - 1] }
        return delays[min(round, delays.count) - 1]
    }
}

/// The unsent list on disk (`ClaudeTabStore.savePending`). THE WORDS ALWAYS SURVIVE; big bytes the server already has do
/// not go to disk. Review of #445: writing a 150 MB video's bytes as JSON on every send, failure and retry took 0.41 s on
/// the main thread and took memory from 156 to 706 MB. An attachment that is uploaded (`uploaded` set) and over
/// `maxInlineBytes` is written as its reference only (empty bytes): a Retry sends the reference, and if the server has
/// since lost it the message says to attach it again. Anything not yet uploaded keeps its bytes, so nothing is lost.
public enum PendingStore {
    /// The most of one file's bytes written into the unsent list's JSON. Bigger ones are kept as their server reference
    /// (uploaded) or their outbox path (`localPath`), never as gigabytes of base64.
    public static let inlineBytes = 8 * 1024 * 1024
    public static func slimmed(_ all: [PendingSend], maxInlineBytes: Int) -> [PendingSend] {
        all.map { p in
            var p = p
            p.attachments = p.attachments.map { a in
                guard a.data.count > maxInlineBytes, a.uploaded != nil || a.localPath != nil else { return a }
                var a = a; a.data = Data(); return a
            }
            return p
        }
    }

    public static func encode(_ all: [PendingSend], maxInlineBytes: Int) throws -> Data {
        try JSONEncoder().encode(slimmed(all, maxInlineBytes: maxInlineBytes))
    }

    /// Writes (or removes, when empty). Call OFF the main thread, on one serial queue so saves land in order.
    public static func write(_ all: [PendingSend], to url: URL, maxInlineBytes: Int) {
        if all.isEmpty { try? FileManager.default.removeItem(at: url); return }
        guard let d = try? encode(all, maxInlineBytes: maxInlineBytes) else { return }
        #if os(iOS)
        try? d.write(to: url, options: [.atomic, .completeFileProtection])
        #else
        try? d.write(to: url, options: [.atomic])
        #endif
    }

    public static func read(from url: URL) -> [PendingSend] {
        guard let d = try? Data(contentsOf: url), let all = try? JSONDecoder().decode([PendingSend].self, from: d) else { return [] }
        return all
    }

    /// What a Retry says when an attachment's bytes were not kept (see above) and the server no longer has the upload.
    public static let notKeptWords = "That file was not kept on this phone after the app closed. Attach it again, or send the words without it."
}

/// A FILE PICKED FROM FILES, KEPT BY THE APP (any file, up to gigabytes). The picker's URL is only readable while its
/// security scope is open, so the file is copied into the app's own `ChatOutbox` folder and MAPPED from there
/// (`Data(contentsOf:options: .alwaysMapped)`): the upload reads one 384 KB piece at a time and the phone never holds the
/// whole file in memory. The unsent list stores the path, so a Retry after the app closed still has it. Copies older than
/// `keepFor` are removed when the chat starts and every time the app comes back (a multi-GB copy must not sit on the phone
/// for long; by then the server has the file, and a message still unsent after a day says to attach it again).
public enum ChatOutbox {
    public static let keepFor: TimeInterval = 24 * 3600

    public static func folder() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let d = base.appendingPathComponent("claude-tab-outbox", isDirectory: true)
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    /// Copies `source` into its own folder in the outbox, under its own name. Call OFF the main thread (a big file).
    public static func keep(_ source: URL, in root: URL = folder()) throws -> URL {
        var name = source.lastPathComponent.replacingOccurrences(of: "/", with: "-")
        while name.hasPrefix(".") { name.removeFirst() }
        if name.isEmpty { name = "file" }
        let dir = root.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dest = dir.appendingPathComponent(name)
        try FileManager.default.copyItem(at: source, to: dest)
        return dest
    }

    /// The kept file's bytes, mapped (not read): what is uploaded.
    public static func map(_ url: URL) throws -> Data { try Data(contentsOf: url, options: .alwaysMapped) }

    /// An unsent message's big files mapped back from their outbox path after the app reopened (its bytes were not written
    /// to the unsent list). One that is gone stays empty, and the message then says to attach it again.
    public static func rehydrate(_ p: PendingSend) -> PendingSend {
        var p = p
        p.attachments = p.attachments.map { a in
            guard a.data.isEmpty, a.uploaded == nil, let path = a.localPath, let d = try? map(URL(fileURLWithPath: path)) else { return a }
            var a = a; a.data = d; return a
        }
        return p
    }

    /// Removes kept copies older than `keepFor`.
    public static func sweep(in root: URL = folder(), now: Date = Date()) {
        let fm = FileManager.default
        guard let dirs = try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: [.contentModificationDateKey]) else { return }
        for d in dirs {
            let at = (try? d.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? now
            if now.timeIntervalSince(at) > keepFor { try? fm.removeItem(at: d) }
        }
    }
}

/// At most `limit` pieces of work at a time; the rest wait their turn, first come first served. `leave()` after each
/// `enter()`. On the main actor (the store's), so `leave` can run from a `defer`.
@MainActor
public final class FetchGate {
    public let limit: Int
    public private(set) var running = 0
    private var waiting: [CheckedContinuation<Void, Never>] = []
    public init(limit: Int) { self.limit = max(1, limit) }
    public var queued: Int { waiting.count }
    public func enter() async {
        if running < limit { running += 1; return }
        await withCheckedContinuation { waiting.append($0) }     // the leaver hands its place straight over
    }
    public func leave() {
        if waiting.isEmpty { running = max(0, running - 1) } else { waiting.removeFirst().resume() }
    }
}
