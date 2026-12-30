import ActivityKit
import Foundation

// THE LIVE-ACTIVITY-ONLY HALF. Separated from `PrintSnapshot.swift` because ActivityKit is iOS
// only; keep anything a watch complication might need out of this file.

/// WHICH SHAPE OF LIVE ACTIVITY THE APP CREATES.
///
/// **`fleet` IS WHAT SHIPS, SINCE.** The user, looking at his own phone with three printers running
///
/// THE ARGUMENT FOR `perPrint` USED TO LIVE HERE AND ONE OF ITS CLAIMS WAS SIMPLY FALSE. It said each print
/// got "its own Dynamic Island compact state". **iOS renders the compact presentation only when exactly ONE
/// Live Activity is active.** With two or more it shows two of them in their `minimal` presentation — two
/// pills either side of the camera, each a bare percentage, and only two however many are running. So with
/// the user's three prints the carefully written compact leading and trailing views were never drawn at all,
/// and a third print could not be seen from the Island by any means. That is the whole of what he reported,
/// and no amount of work inside a `perPrint` renderer could have fixed it.
///
/// WHAT `fleet` COSTS, STATED RATHER THAN DISCOVERED LATER. One tile for several prints means a
/// print that ends while others are still running does not get its own "Finished — take the plate
/// off" card for half an hour. It keeps its row, carrying its outcome, for one update — the hub's
/// terminal push does that deliberately so it does not vanish on the very push that announces it —
/// and then the next update drops it, because only running prints have rows. It is NOT a silent
/// loss even then: the hub sends a
/// print-finished notification of its own for exactly that transition (`recorder._ask_how_it_went`,
/// with the "how was it?" prompt attached), and when the LAST print ends the tile itself still ends
/// on the outcome card, unchanged. A banner is harder to miss than a card he was not holding the
/// phone to see.
///
/// `perPrint` is kept, not deleted: it is the right shape for a single printer and both shapes carry
/// the same `[PrintSnapshot]` payload, so the choice stays one constant.
enum PrintActivityShape: String, Codable, Hashable, Sendable {
    /// One activity per running print.
    case perPrint
    /// One activity carrying every running print.
    case fleet

    /// What the app uses. A single constant on purpose: this is an engineering choice with a
    /// written argument above, not a setting for the customer to find and get wrong.
    static let current: PrintActivityShape = .fleet

    /// Most prints a fleet activity CARRIES. Eight when the user asked for up to eight printers on the lock
    /// screen; the card draws as many as fit (`LockScreenLayout`) and counts the rest. `FLEET_ROW_LIMIT` in
    /// `hub/printerpilot_hub/print_notices.py` must match, and a hub test reads this line to check. Eight
    /// snapshots are about 2 KB, inside APNs' 4 KB payload limit.
    static let fleetRowLimit = 8

    /// THE PRINTER ID A FLEET ACTIVITY'S PUSH TOKEN IS FILED UNDER.
    ///
    /// A fleet activity is about every printer and therefore about no single one, but the hub's
    /// token registry is keyed on a printer and `POST /v1/live-activity-token` REFUSES an id that is
    /// not a printer it knows (404). So the id is reserved on both sides rather than invented here:
    /// `FLEET_ACTIVITY_ID` in `hub/printerpilot_hub/state.py` is the same string, and
    /// `testTheFleetActivityIdIsTheSameStringTheHubReserves` reads that file to check it. Get this
    /// wrong and the handover 404s, the hub has nothing to push to, and the tile silently stops
    /// updating whenever the app is not running — which is the only state that matters for a print
    /// that finishes overnight.
    static let fleetActivityId = "__fleet__"
}

/// WHAT THE DYNAMIC ISLAND'S COMPACT REGIONS HAVE ROOM FOR. Numbers rather than opinions, because
/// "it looked fine on my simulator" is how a name clips on his phone.
enum PrintIslandMetrics {
    /// The width one compact region is allowed to ask for, in points.
    ///
    /// **THIS IS A CONSERVATIVE FIGURE, NOT AN APPLE-PUBLISHED ONE**, and saying so is the honest
    /// part: Apple documents the compact presentation as sitting either side of the sensor housing
    /// and does not publish a width. 44 pt is at the low end of what the leading region is measured
    /// to give on a Pro-sized phone, so content that fits here fits everywhere. `IslandCompactPair`
    /// clamps itself to it, which means OUR truncation decides what is lost rather than the system
    /// clipping a glyph in half, and `PrintIslandLayoutTests` measures every string this app can put
    /// there against it.
    static let compactWidth: CGFloat = 44

    /// The compact regions use a FIXED type size and do not grow with Dynamic Type.
    ///
    /// Deliberate, and the one accessibility concession in this change. The Dynamic Island is a
    /// hardware cutout: its width does not change when the customer turns text up, so type that
    /// scaled would be clipped by the hardware rather than reflowed. Everything with room to grow —
    /// the expanded Island, the lock-screen card, the home-screen widget — honours Dynamic Type in
    /// full, which is where the figures are actually read at the largest sizes.
    static let compactFontSize: CGFloat = 11

    /// For a finish on another day, drawn as two short lines: "Wed 30th" is 53 pt at 11, and the widest weekday
    /// and date need 8.5 to stay inside `compactWidth`.
    static let compactTwoLineFontSize: CGFloat = 8.5

    /// Rows the expanded Island draws before it starts counting the rest. The expanded region is
    /// taller than the lock screen's card is allowed to be, but not unbounded.
    static let expandedRowLimit = 6
}

/// The Live Activity's contract.
struct PrintActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        /// One entry for `perPrint`, several for `fleet`. Never empty: an activity with nothing
        /// to show is ended rather than updated.
        var prints: [PrintSnapshot]
        /// When the app last heard from the hub. Shown once iOS marks the activity stale, because
        /// the alternative is a percentage with no age on it.
        var updatedAt: Date
        /// How many printers the customer has at all, so the Island can say "2/3" — two of your
        /// three are printing — rather than a bare count that cannot tell a quiet printer from a
        /// printer that is not there. Same meaning and same name as `PrintBoard.printerCount`.
        var printerCount: Int = 0
        /// How many prints are ACTUALLY running, which is not `prints.count` once the row cap bites.
        /// `fleetContent` carries at most `fleetRowLimit` rows; a renderer that counted the rows
        /// would under-report a sixth printer, and a count that is wrong is worse than no count.
        var runningCount: Int = 0
        /// THE HUB'S BROADCAST CHANNEL this card listens on, set by the hub on a card it started on a channel. Lets
        /// the app tell the hub "your card is on my lock screen" (`PrintActivityController`), which is how the hub
        /// knows a start landed. Nil on a card the app started (it knows its own channel) and from an older hub.
        /// Never drawn.
        var channelId: String?

        var first: PrintSnapshot? { prints.first }

        init(prints: [PrintSnapshot], updatedAt: Date, printerCount: Int = 0, runningCount: Int = 0) {
            self.prints = prints
            self.updatedAt = updatedAt
            self.printerCount = printerCount
            self.runningCount = runningCount
        }

        /// THE TWO COUNTS DECODE TO ZERO WHEN THEY ARE ABSENT, AND THAT IS NOT LAZINESS.
        ///
        /// A pushed update is decoded BY ACTIVITYKIT ON THE PHONE, and a missing key makes the whole
        /// update fail to decode there — silently, with nothing said on the hub, leaving the card on
        /// its old contents (point 3 of `hub/printerpilot_hub/print_notices.py`'s docstring). A hub
        /// one version behind the app would do exactly that to every push. Defaulted, an old hub
        /// costs the "2/3" and nothing else: `islandCount` returns nil for an unknown printer count
        /// and the region shows the name alone.
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            prints = try c.decode([PrintSnapshot].self, forKey: .prints)
            updatedAt = try c.decode(Date.self, forKey: .updatedAt)
            printerCount = try c.decodeIfPresent(Int.self, forKey: .printerCount) ?? 0
            runningCount = try c.decodeIfPresent(Int.self, forKey: .runningCount) ?? 0
            channelId = try c.decodeIfPresent(String.self, forKey: .channelId)
        }
    }

    var shape: PrintActivityShape
    /// The printer this activity belongs to, for `perPrint`. Empty for `fleet`. It is on the
    /// STATIC half so ActivityKit's own identity for the activity is the printer, which is what
    /// makes "end this printer's activity and leave the others alone" possible.
    var printerId: String
}
