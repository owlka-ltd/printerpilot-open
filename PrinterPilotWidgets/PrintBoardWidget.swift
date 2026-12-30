import SwiftUI
import WidgetKit

/// THE RUNNING PRINTS ON THE HOME SCREEN, in three sizes.
///
/// WHAT IT READS. `PrintBoardStore`, the App Group file the app writes on every hub update. The
/// widget NEVER talks to the hub and never sees a token: it cannot, because the credential lives
/// in the Keychain and the board carries display data only. That is also how the number here is
/// guaranteed to be the same number as the lock screen's and the app's — there is one writer.
///
/// WHAT THE REFRESH BUDGET ACTUALLY IS, because it decides the design:
///
/// * While the app is running, `WidgetCenter.reloadAllTimelines()` refreshes this within seconds,
///   and the app calls it only when the board CHANGED (see `PrintBoardStore.write`).
/// * While the app is not running, iOS decides. The documented budget for a widget on screen is in
///   the region of 40-70 reloads a day, which is a reload every 20-35 minutes, and iOS may give
///   fewer. **So the worst-case staleness with the app closed is tens of minutes, and on a phone
///   that has not opened PrinterPilot all day it is the whole day.**
/// * **Nothing can push a HOME-SCREEN WIDGET.** The hub can push the Live Activity and ordinary
///   alerts (`hub/printerpilot_hub/push.py`), but neither reloads a widget timeline; only the app
///   calling `reloadAllTimelines` or iOS's own budget does.
///
/// WHICH IS WHY EVERY SURFACE SHOWS A CLOCK TIME AND NONE SHOWS A COUNTDOWN. "done 21:40" is still
/// true an hour after the last refresh; "2h 14m left" is wrong a minute later. The percentage and
/// "is it still running" DO go stale, so past `PrintBoard.staleAfter` the tile says when it last
/// heard. The timeline below is built from that one fact: later entries carry the SAME board with a
/// later `now`, so the tile correctly ages itself instead of inventing progress it cannot know.
struct PrintBoardWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "PrinterPilotPrints", provider: PrintBoardProvider()) { entry in
            PrintBoardView(entry: entry)
                .containerBackground(.fill.tertiary, for: .widget)
        }
        .configurationDisplayName("Prints")
        .description("What your printers are making, and when each one is done.")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge])
    }
}

struct PrintBoardEntry: TimelineEntry {
    let date: Date
    let board: PrintBoard
}

struct PrintBoardProvider: TimelineProvider {
    /// How far apart the self-ageing entries are, and how many. Twenty minutes matches the
    /// realistic end of the reload budget, and six of them covers two hours — past that iOS will
    /// have asked for a new timeline anyway, and if it has not, the last entry is still honest
    /// because it says how old it is.
    static let step: TimeInterval = 20 * 60
    static let entries = 6

    func placeholder(in context: Context) -> PrintBoardEntry {
        PrintBoardEntry(date: Date(), board: .empty)
    }

    func getSnapshot(in context: Context, completion: @escaping (PrintBoardEntry) -> Void) {
        completion(PrintBoardEntry(date: Date(), board: PrintBoardStore.read()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<PrintBoardEntry>) -> Void) {
        let board = PrintBoardStore.read()
        let now = Date()
        let dates = (0..<Self.entries).map { now.addingTimeInterval(Double($0) * Self.step) }
        // Every entry carries the same board. Nothing is projected forward: the clock-time ETA is
        // still correct and the percentage is shown with its age. Reloading is asked for at the
        // end rather than waited for, because the app will usually beat it.
        completion(Timeline(entries: dates.map { PrintBoardEntry(date: $0, board: board) },
                            policy: .after(now.addingTimeInterval(Double(Self.entries) * Self.step))))
    }
}

struct PrintBoardView: View {
    @Environment(\.widgetFamily) private var family
    let entry: PrintBoardEntry

    private var board: PrintBoard { entry.board }
    private var stale: Bool { board.isStale(now: entry.date) }

    /// How many rows each size can read comfortably. The small family gets ONE, deliberately: it
    /// is an inch square, and three printers in it is three unreadable slivers.
    private var rowLimit: Int {
        switch family {
        case .systemSmall: return 1
        case .systemMedium: return 3
        // Five full rows, as before this change. Deliberately NOT `fleetRowLimit`, which became eight for the
        // lock screen's one-line rows; eight of these taller rows do not fit a large widget.
        default: return 5
        }
    }

    var body: some View {
        Group {
            if board.neverWritten {
                EmptyBoardView(message: "Open PrinterPilot once and your prints appear here.")
            } else if board.printerCount == 0 {
                EmptyBoardView(message: "No printers yet. Add one in PrinterPilot.")
            } else if board.running.isEmpty {
                EmptyBoardView(message: board.printerCount == 1 ? "Your printer is idle."
                                                                : "All \(board.printerCount) printers are idle.")
            } else if family == .systemSmall {
                small
            } else {
                list
            }
        }
        .widgetURL(tapTarget)
    }

    /// One print, large. The soonest to finish, because that is the one the customer acts on next.
    @ViewBuilder private var small: some View {
        if let one = board.mostUrgent {
            VStack(alignment: .leading, spacing: 4) {
                PrintTileView(print: one, now: entry.date)
                Spacer(minLength: 0)
                if stale { PrintStalenessNote(updatedAt: board.updatedAt) }
                else if board.running.count > 1 {
                    Text("+\(board.running.count - 1) more printing")
                        .font(.caption2).foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
    }

    @ViewBuilder private var list: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(PrintActivityText.fleetSummary(board.prints, now: entry.date))
                .font(.caption).fontWeight(.bold).foregroundStyle(.primary).lineLimit(1)
            ForEach(board.running.prefix(rowLimit)) { p in
                PrintRowView(print: p, now: entry.date, showFile: family != .systemMedium || rowLimit <= 2)
            }
            if board.running.count > rowLimit {
                Text("+\(board.running.count - rowLimit) more printing")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            if stale { PrintStalenessNote(updatedAt: board.updatedAt) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    /// The small family has one print, so a tap means that printer. The bigger families have
    /// several, so a tap means the app.
    private var tapTarget: URL? {
        guard family == .systemSmall, let one = board.mostUrgent else { return nil }
        return PrintActivityLink.url(printerId: one.printerId)
    }
}

private struct EmptyBoardView: View {
    let message: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("PrinterPilot").font(.caption).fontWeight(.bold).foregroundStyle(.secondary)
            Text(message).font(.caption2).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}
