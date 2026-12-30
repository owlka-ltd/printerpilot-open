import Foundation

/// THE ONE ANSWER TO "WHAT IS PRINTING, HOW FAR THROUGH, AND WHEN WILL IT BE DONE".
///
/// Read by all four surfaces: the lock-screen Live Activity, the home-screen widget, a watch
/// complication, and the app's own screens. Written in exactly one place — `PrintBoardStore.write`,
/// called from `PrintActivityController.sync`, which is itself driven off `HubStore.printers`.
///
/// WHY A FILE AND NOT FOUR CALLS TO THE HUB. A competitor's own release notes admit their Live
/// Activity percentage disagrees with their dashboard because the two poll separately. A widget
/// cannot share the app's memory and must not hold the hub's credentials, so the only way to get
/// one number everywhere is for the app to write down what it has and for every other surface to
/// read that. The widget therefore NEVER talks to the hub and never sees a token.
struct PrintBoard: Codable, Hashable, Sendable {
    /// Every running print, soonest finish first. Empty is a legitimate answer ("nothing is
    /// printing") and is different from never having been written.
    var prints: [PrintSnapshot]
    /// When the app last heard from the hub. The whole honesty mechanism: a reader compares this
    /// with now and says how old the figures are rather than showing them as live.
    var updatedAt: Date
    /// How many printers the app knows about at all, so a widget can tell "nothing printing" from
    /// "no printers set up yet" without guessing.
    var printerCount: Int

    static let empty = PrintBoard(prints: [], updatedAt: .distantPast, printerCount: 0)

    /// After this, the figures are shown with their age attached. Fifteen minutes is the same
    /// threshold the Live Activity uses for `staleDate`, so the two cannot disagree about whether
    /// a card is fresh.
    static let staleAfter: TimeInterval = 15 * 60

    func isStale(now: Date = Date()) -> Bool { now.timeIntervalSince(updatedAt) > Self.staleAfter }

    /// True when nothing has ever been written — a widget added before the app has run once.
    var neverWritten: Bool { updatedAt == .distantPast }

    var running: [PrintSnapshot] { prints.filter { $0.outcome == nil } }

    /// The one print a small widget should show: the next one to need the customer.
    /// `prints` is already in soonest-finish order, so this is the first with a finish time, and
    /// failing that simply the first — a print with no estimate still deserves to be shown.
    var mostUrgent: PrintSnapshot? {
        running.first { $0.eta.at != nil } ?? running.first
    }
}

/// Reads and writes the board in the App Group container, which is the only storage the app and
/// its extensions can both reach.
///
/// NOTHING SECRET GOES IN HERE. The board holds printer names, file names, percentages and times.
/// No hub address, no token, no account. That is deliberate: an App Group file is readable by
/// every extension in the group, so it is the wrong place for a credential and the right place
/// for a display snapshot. Credentials stay in the Keychain, where they already are.
enum PrintBoardStore {
    static let appGroup = "group.com.owlkaltd.printerpilot"
    static let fileName = "print-board.json"

    /// nil when the App Group is not reachable (an extension built without the entitlement, or a
    /// misconfigured group). Callers treat that as "no board", never as a crash.
    static func url(groupId: String = appGroup) -> URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: groupId)?
            .appendingPathComponent(fileName)
    }

    static func read(from url: URL? = url()) -> PrintBoard {
        guard let url, let data = try? Data(contentsOf: url) else { return .empty }
        return (try? decoder.decode(PrintBoard.self, from: data)) ?? .empty
    }

    /// Returns whether anything changed, so the caller only wakes the widgets when it matters —
    /// `reloadAllTimelines` on every 30-second poll would spend the refresh budget on nothing.
    /// `updatedAt` is excluded from that comparison for exactly the same reason.
    @discardableResult
    static func write(_ board: PrintBoard, to url: URL? = url()) -> Bool {
        guard let url, let data = try? encoder.encode(board) else { return false }
        var previous = read(from: url)
        previous.updatedAt = board.updatedAt
        if previous == board, (try? Data(contentsOf: url)) != nil { return false }
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            // Atomic, so a widget reading while the app writes never sees half a file.
            try data.write(to: url, options: .atomic)
            return true
        } catch {
            return false
        }
    }

    /// Called when the customer signs out or deletes their account: a stranger's home screen must
    /// not still carry the last owner's file names.
    static func clear(at url: URL? = url()) {
        guard let url else { return }
        try? FileManager.default.removeItem(at: url)
    }

    private static var encoder: JSONEncoder {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .iso8601
        return e
    }

    private static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .iso8601
        return d
    }
}
