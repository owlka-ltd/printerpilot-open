import SwiftUI

/// THE ROWS AND CARDS EVERY GLANCEABLE SURFACE DRAWS. The lock screen, the Dynamic Island and the
/// home-screen widget all use these, so "what a print looks like" is written once. A watch
/// complication would read the same `PrintSnapshot` and reuse `PrintActivityText`.
///
/// They take a `PrintSnapshot` and nothing else — no hub, no app model, no environment — which is
/// why they work identically in an extension that has none of those things.

/// One print, as a line: colour dot, printer, percent, file, bar, done-by.
struct PrintRowView: View {
    let print: PrintSnapshot
    let now: Date
    /// Lock screens are dark whatever the phone's appearance, so the Live Activity passes true and
    /// the home-screen widget passes false and inherits the system's colours.
    var onDark = false
    var showFile = true

    private var primary: Color { onDark ? .white : .primary }
    private var secondary: Color { onDark ? .white.opacity(0.65) : .secondary }
    /// The PRINTER's colour, which is how the customer tells his three apart. It stays the printer's
    /// even when the print has stopped — the dot is identity, not status.
    private var tint: Color { PrintActivityColour.from(print.colourHex) }
    /// Status, which is a different question from identity, so it gets a different mark: the
    /// percentage and the bar go amber when this print has STOPPED rather than merely slowed.
    private var statusTint: Color { print.needsAttention ? PrintActivityColour.attention : tint }

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Circle().fill(tint).frame(width: 7, height: 7)
                Text(print.printerName)
                    .font(.caption).fontWeight(.semibold).foregroundStyle(primary).lineLimit(1)
                Spacer(minLength: 4)
                Text(PrintSurfaceText.headline(print))
                    .font(.caption).fontWeight(.semibold).monospacedDigit()
                    .foregroundStyle(print.needsAttention ? PrintActivityColour.attention : primary)
            }
            if showFile {
                Text(print.fileName).font(.caption2).foregroundStyle(secondary).lineLimit(1)
            }
            if let outcome = print.outcome {
                Text(outcome.detail).font(.caption2).foregroundStyle(secondary).lineLimit(2)
            } else {
                ProgressView(value: print.progress).tint(statusTint)
                HStack(spacing: 6) {
                    Text(PrintActivityText.eta(print.eta, now: now))
                        .font(.caption2).monospacedDigit()
                        .foregroundStyle(print.eta.quality == .estimating ? secondary : primary)
                    if let caveat = PrintActivityText.etaCaveat(print.eta) {
                        Text(caveat).font(.caption2).foregroundStyle(secondary)
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }
}

/// The small surfaces: one print, big enough to read at arm's length. "Answer one question well"
/// rather than three printers in a square an inch across.
struct PrintTileView: View {
    let print: PrintSnapshot
    let now: Date
    var onDark = false

    private var tint: Color { PrintActivityColour.from(print.colourHex) }
    private var statusTint: Color { print.needsAttention ? PrintActivityColour.attention : tint }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                Circle().fill(tint).frame(width: 8, height: 8)
                Text(print.printerName)
                    .font(.caption2).fontWeight(.semibold).textCase(.uppercase)
                    .foregroundStyle(onDark ? .white.opacity(0.8) : .secondary).lineLimit(1)
            }
            Text(PrintSurfaceText.headline(print))
                .font(.title2).fontWeight(.bold).monospacedDigit()
                .foregroundStyle(print.needsAttention ? PrintActivityColour.attention
                                                      : (onDark ? .white : .primary))
            if print.outcome == nil {
                ProgressView(value: print.progress).tint(statusTint)
            }
            Text(PrintSurfaceText.whenDone(print, now: now))
                .font(.caption2).monospacedDigit()
                .foregroundStyle(onDark ? .white.opacity(0.75) : .secondary)
                .lineLimit(2)
            Text(print.fileName)
                .font(.caption2).foregroundStyle(onDark ? .white.opacity(0.6) : .secondary).lineLimit(1)
        }
    }
}

/// The age line. Shown ONLY once the figures are old, because a timestamp on fresh data is noise
/// and a timestamp on stale data is the difference between honest and confident.
struct PrintStalenessNote: View {
    let updatedAt: Date
    var onDark = false
    /// One line, for the lock-screen card's header slot when it is carrying several prints.
    var short = false

    var body: some View {
        Text(short ? "Last heard \(PrintActivityText.clock(updatedAt)). Open PrinterPilot."
                   : "Last heard \(PrintActivityText.clock(updatedAt)). Open PrinterPilot for the latest.")
            .font(short ? .caption : .caption2).fontWeight(short ? .bold : .regular)
            .foregroundStyle(onDark ? .white.opacity(short ? 0.75 : 0.55) : .secondary)
            .lineLimit(short ? 1 : 2)
    }
}

// MARK: - The Dynamic Island
//
// EVERY REGION IS A PLAIN `View` AND LIVES HERE, NOT IN `PrintLiveActivity.swift`, FOR ONE REASON:
// a `DynamicIsland` builder cannot be rendered outside a widget extension, so anything written
// inside it is untestable by construction. These take a `[PrintSnapshot]` and some numbers, so
// `PrintIslandLayoutTests` hosts them in a real `UIWindow`, measures them and reads their pixels.
// That is how "it fits at the largest text size" and "it is actually blue" became facts rather
// than claims.

/// THE COMPACT PAIR'S LEADING REGION: which printer, and how many are printing.
///
/// The user asked for the name here, and truncation is the system's job rather than a character count of mine:
/// the count is `fixedSize` so it can never be the thing that is lost, the name takes whatever is left and
/// truncates at the tail, and the whole thing is clamped to `PrintIslandMetrics.compactWidth` so OUR
/// truncation happens instead of the hardware cutting a glyph in half.
struct IslandCompactLeading: View {
    let prints: [PrintSnapshot]
    let printerCount: Int
    let runningCount: Int

    private var lead: PrintSnapshot? { PrintSurfaceText.islandLead(prints) }
    private var count: String? {
        PrintSurfaceText.islandCount(running: max(runningCount, prints.count), printerCount: printerCount)
    }

    var body: some View {
        HStack(spacing: 3) {
            if let lead {
                Text(lead.printerName)
                    .font(.system(size: PrintIslandMetrics.compactFontSize, weight: .semibold))
                    .lineLimit(1).truncationMode(.tail)
                    .foregroundStyle(PrintActivityColour.status(lead))
            }
            if let count {
                Text(count)
                    .font(.system(size: PrintIslandMetrics.compactFontSize, weight: .semibold))
                    .monospacedDigit().lineLimit(1).fixedSize()
                    .foregroundStyle(PrintActivityColour.fleetStatus(prints).opacity(0.85))
            }
        }
        .frame(maxWidth: PrintIslandMetrics.compactWidth, alignment: .leading)
    }
}

/// THE COMPACT PAIR'S TRAILING REGION: when the lead print is done, or what is wrong with it.
struct IslandCompactTrailing: View {
    let prints: [PrintSnapshot]

    private var lead: PrintSnapshot? { PrintSurfaceText.islandLead(prints) }

    var body: some View {
        if let lead {
            let words = PrintSurfaceText.islandTrailing(lead)
            let twoLines = words.contains("\n")
            Text(words)
                .font(.system(size: twoLines ? PrintIslandMetrics.compactTwoLineFontSize : PrintIslandMetrics.compactFontSize,
                              weight: .semibold))
                .monospacedDigit().lineLimit(twoLines ? 2 : 1).multilineTextAlignment(.trailing).fixedSize()
                .accessibilityLabel(FinishWords.spoken(words.replacingOccurrences(of: "\n", with: " ")))
                // A rough estimate is dimmed rather than annotated: there is no room for the word
                // "rough" and `etaIsland` already prefixes it with a tilde.
                .foregroundStyle(lead.needsAttention ? PrintActivityColour.attention
                                 : (lead.eta.quality == .estimating ? .secondary : .primary))
                .frame(maxWidth: PrintIslandMetrics.compactWidth, alignment: .trailing)
        }
    }
}

/// THE EXPANDED ISLAND: every running print, one row each. The compact pair is the teaser and this is the list.
///
/// The rows are the lock screen's one-line ring rows (`PrintRingRowView`) at every count, because the
/// expanded region is no taller than the lock-screen card and the user asked for up to eight printers to
/// fit. Prints past `PrintIslandMetrics.expandedRowLimit` become one "+N more · all done by …" line, which
/// is the same rule `LockScreenCard` uses.
struct IslandExpandedRows: View {
    let prints: [PrintSnapshot]
    let now: Date
    let runningCount: Int

    private var running: Int { max(runningCount, prints.count) }
    private var shown: [PrintSnapshot] {
        Array(prints.prefix(LockScreenLayout.rowsShown(running: running, limit: PrintIslandMetrics.expandedRowLimit)))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: LockScreenLayout.ringRowSpacing) {
            ForEach(shown) { p in
                PrintRingRowView(print: p, now: now, onDark: true)
            }
            if let more = PrintSurfaceText.fleetOverflow(prints, shown: shown.count, running: running, now: now) {
                Text(more).font(.caption2).foregroundStyle(.white.opacity(0.65)).lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// ONE PRINT ON ONE LINE: a small progress ring, the printer's name, the finish time, the
/// percentage. What the lock screen and the expanded Island draw for three printers or more.
///
/// After the SV08 Max's bar fell off the bottom of a three-printer lock screen and he asked how eight would
/// fit: one row per printer, a ring instead of a bar, NO print name, the printer's name in bold and never
/// truncated, the finish time and the percentage at the right.
///
/// THE RING IS COLOURED BY STATE, as he specified: blue while it prints, amber when it has stopped
/// and is waiting for a person, red when it has failed or we have lost track of it. The name says
/// which printer, so the colour is free to say how it is.
struct PrintRingRowView: View {
    let print: PrintSnapshot
    let now: Date
    var onDark = false

    private var primary: Color { onDark ? .white : .primary }
    private var secondary: Color { onDark ? .white.opacity(0.65) : .secondary }

    /// Nil where a clock time would be a lie: paused (the headline says "Paused") or ended.
    private var when: String? {
        guard print.outcome == nil, !print.paused else { return nil }
        return PrintActivityText.etaRow(print.eta, now: now)
    }

    var body: some View {
        HStack(alignment: .center, spacing: 7) {
            PrintProgressRing(progress: print.outcome == .finished ? 1 : print.progress,
                              colour: PrintActivityColour.ring(print), onDark: onDark)
            Text(print.printerName)
                .font(.caption).fontWeight(.bold).foregroundStyle(primary)
                .lineLimit(1)
                // Never truncated in practice: everything else on the line is short and fixed, so
                // the name gets all the rest. Only a name longer than the whole line gives way.
                .layoutPriority(1)
            Spacer(minLength: 4)
            if let when {
                Text(when)
                    .font(.caption2).monospacedDigit().lineLimit(1).fixedSize()
                    .foregroundStyle(print.eta.quality == .exact ? primary : secondary)
            }
            Text(PrintSurfaceText.headline(print))
                .font(.caption).fontWeight(.semibold).monospacedDigit().lineLimit(1).fixedSize()
                .foregroundStyle(print.needsAttention ? PrintActivityColour.attention : primary)
                .frame(minWidth: 30, alignment: .trailing)
        }
    }
}

/// A filled arc on a faint track. Fixed size, so a ring is the same in every row and at every text
/// size; the row's height comes from its text.
struct PrintProgressRing: View {
    let progress: Double
    let colour: Color
    var onDark = false
    static let diameter: CGFloat = 15
    static let lineWidth: CGFloat = 3

    var body: some View {
        ZStack {
            Circle().stroke((onDark ? Color.white : Color.primary).opacity(0.2), lineWidth: Self.lineWidth)
            Circle().trim(from: 0, to: min(max(progress, 0), 1))
                .stroke(colour, style: StrokeStyle(lineWidth: Self.lineWidth, lineCap: .round))
                .rotationEffect(.degrees(-90))
        }
        .frame(width: Self.diameter, height: Self.diameter)
        .padding(Self.lineWidth / 2)
    }
}

/// ONE PRINT ON TWO SHORT LINES, for when the lock screen has more printers than room.
///
/// Three printers printing. iOS caps the lock-screen Live Activity at `LockScreenLayout.maxHeight` and
/// clips anything taller, from BOTH ends — the fleet summary went off the top and the SV08's bar and
/// finish time off the bottom.
///
/// HIS LAYOUT, AND HIS PRIORITY ORDER: printer name (always), progress bar (always), then finish
/// time, then the print's name. Line one is all the text — printer name in bold and never
/// truncated, the print's name truncated with "…" as needed, the finish time, the percentage; line
/// two is the bar. He suggested the print name and finish time scroll sideways; a Live Activity is
/// a static snapshot with no run loop, so nothing on it can scroll or run a marquee, and truncating
/// the print name is the honest substitute. When there is not even room for a meaningful fragment of
/// it, `PrintLineLayout` drops it altogether rather than shrinking the finish time.
struct PrintCompactRowView: View {
    let print: PrintSnapshot
    let now: Date
    var onDark = false

    private var primary: Color { onDark ? .white : .primary }
    private var secondary: Color { onDark ? .white.opacity(0.65) : .secondary }
    private var tint: Color { PrintActivityColour.from(print.colourHex) }
    private var statusTint: Color { print.needsAttention ? PrintActivityColour.attention : tint }

    /// The finish time, or nil where a clock time would be a lie: a paused print (the clock drifts a
    /// minute a minute; the headline already says "Paused") and an ended one (the headline says how).
    private var when: String? {
        guard print.outcome == nil, !print.paused else { return nil }
        return PrintActivityText.etaRow(print.eta, now: now)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            PrintLineLayout(spacing: 6) {
                Circle().fill(tint).frame(width: 7, height: 7)
                Text(print.printerName)
                    .font(.caption).fontWeight(.bold).foregroundStyle(primary).lineLimit(1)
                Text(print.fileName)
                    .font(.caption2).foregroundStyle(secondary).lineLimit(1).truncationMode(.tail)
                Text(when ?? "")
                    .font(.caption2).monospacedDigit().lineLimit(1)
                    .foregroundStyle(print.eta.quality == .exact ? primary : secondary)
                Text(PrintSurfaceText.headline(print))
                    .font(.caption).fontWeight(.semibold).monospacedDigit().lineLimit(1)
                    .foregroundStyle(print.needsAttention ? PrintActivityColour.attention : primary)
            }
            if print.outcome == nil {
                ProgressView(value: print.progress).tint(statusTint)
            }
        }
    }
}

/// THE ONE-LINE ROW'S PRIORITY RULE, AS A LAYOUT: five subviews — dot, printer name, print name,
/// finish time, percentage — and only the third ever gives way.
///
/// Every other subview gets its ideal width, so the printer name, the finish time and the
/// percentage are never truncated. The print name gets what is left, truncating with "…", and if
/// what is left is under `minFileWidth` it gets NOTHING: a lone "…" or "Du…" tells him nothing and
/// costs the room the rest of the line needs. A subview with no text (an empty finish time on a
/// paused print) takes no width and no spacing.
///
/// A `Layout` rather than `ViewThatFits`, because `ViewThatFits` measures a text at its IDEAL width,
/// so it would drop the print name whenever the WHOLE name did not fit — almost always — instead of
/// truncating it.
struct PrintLineLayout: Layout {
    var spacing: CGFloat = 6
    /// Narrower than this and the print name is dropped. About five characters at caption-2 size.
    static let minFileWidth: CGFloat = 36

    private static let fileIndex = 2

    private func widths(_ subviews: Subviews, available: CGFloat) -> [CGFloat] {
        Self.columnWidths(ideal: subviews.map { $0.sizeThatFits(.unspecified).width },
                          available: available, spacing: spacing)
    }

    /// THE RULE, AS ARITHMETIC, so a test can check it without a renderer: given each subview's ideal
    /// width, the width each one is given. Index 1 is the printer name, index 2 the print name.
    static func columnWidths(ideal: [CGFloat], available: CGFloat, spacing: CGFloat) -> [CGFloat] {
        var w = ideal
        let present = w.enumerated().filter { $0.element > 0.5 }.map(\.offset)
        let fixed = present.filter { $0 != fileIndex }.reduce(0) { $0 + w[$1] }
        let gaps = CGFloat(max(present.count - 1, 0)) * spacing
        if w.count > fileIndex, w[fileIndex] > 0.5 {
            let room = available - fixed - gaps
            if room >= minFileWidth {
                w[fileIndex] = min(w[fileIndex], room)
            } else {
                w[fileIndex] = 0
            }
        }
        // THE LAST RESORT, for a name longer than the whole line (a 60-character nickname at the
        // largest text size): the printer name is clamped to what the line has, rather than drawing
        // past the card's edge where the system would cut it mid-glyph. Never reached by a normal name.
        let nameIndex = 1
        if w.count > nameIndex, available.isFinite {
            let others = w.enumerated().filter { $0.offset != nameIndex && $0.element > 0.5 }
            let used = others.reduce(0) { $0 + $1.element } + CGFloat(others.count) * spacing
            w[nameIndex] = max(0, min(w[nameIndex], available - used))
        }
        return w
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let available = proposal.width ?? .infinity
        let w = widths(subviews, available: available)
        let present = w.filter { $0 > 0.5 }
        let total = present.reduce(0, +) + CGFloat(max(present.count - 1, 0)) * spacing
        let height = subviews.enumerated().map { i, s in
            w[i] > 0.5 ? s.sizeThatFits(ProposedViewSize(width: w[i], height: nil)).height : 0
        }.max() ?? 0
        return CGSize(width: proposal.width.map { max($0, 0) } ?? total, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let w = widths(subviews, available: bounds.width)
        let last = subviews.count - 1
        // Name and print name sit at the left; finish time and percentage are pushed to the right
        // edge, so the columns line up from row to row.
        var x = bounds.minX
        for i in 0..<min(Self.fileIndex + 1, subviews.count) where w[i] > 0.5 {
            subviews[i].place(at: CGPoint(x: x, y: bounds.midY), anchor: .leading,
                              proposal: ProposedViewSize(width: w[i], height: nil))
            x += w[i] + spacing
        }
        var right = bounds.maxX
        for i in stride(from: last, to: Self.fileIndex, by: -1) {
            guard w[i] > 0.5 else {
                subviews[i].place(at: CGPoint(x: right, y: bounds.midY), anchor: .trailing,
                                  proposal: ProposedViewSize(width: 0, height: 0))
                continue
            }
            subviews[i].place(at: CGPoint(x: right, y: bounds.midY), anchor: .trailing,
                              proposal: ProposedViewSize(width: w[i], height: nil))
            right -= w[i] + spacing
        }
        for i in 0...min(Self.fileIndex, last) where w[i] <= 0.5 {
            subviews[i].place(at: CGPoint(x: bounds.minX, y: bounds.midY), anchor: .leading,
                              proposal: ProposedViewSize(width: 0, height: 0))
        }
    }
}

/// WHAT THE LOCK-SCREEN CARD HAS ROOM FOR, decided by how many prints it carries.
///
/// A rule rather than `ViewThatFits`, so a test can measure exactly the layout the phone will draw
/// at each count and fail when it is taller than iOS allows. `PrintIslandTests` renders every count
/// from one to eight against `maxHeight`.
enum LockScreenLayout {
    /// APPLE'S CEILING FOR A LOCK-SCREEN LIVE ACTIVITY, in points: "The height of a Live Activity on
    /// the Lock Screen is limited to 160 points" (ActivityKit documentation). Anything taller is
    /// clipped, from the top and the bottom, which is the bug this exists to stop.
    static let maxHeight: CGFloat = 160

    /// One-line ring rows the card draws with the summary line above them. Measured in
    /// `PrintIslandTests` at the default text size: header + 5 rows fits in 160 pt, header + 6 does
    /// not.
    static let ringRowsWithHeader = 5
    /// Lines the card draws with NO summary line: six. Above six printers that is five rows and a
    /// "+N more · all done by …" line, so the summary is never lost, only moved.
    static let ringLines = 6

    static let ringRowSpacing: CGFloat = 5

    enum Style: Equatable {
        /// The user's two-line row: printer name, print name, finish time, percentage; then the bar.
        case twoLine
        /// One line: ring, printer name, finish time, percentage.
        case ring
    }

    struct Plan: Equatable {
        /// The "3 printing, all done by Thu 14:01" line on top.
        var header: Bool
        var style: Style
        /// How many prints get a row. The rest are counted on the overflow line.
        var rows: Int
    }

    static func plan(count: Int) -> Plan {
        switch count {
        case ...1: return Plan(header: false, style: .twoLine, rows: max(count, 0))
        case 2: return Plan(header: true, style: .twoLine, rows: 2)
        case 3...ringRowsWithHeader: return Plan(header: true, style: .ring, rows: count)
        default: return Plan(header: false, style: .ring, rows: rowsShown(running: count, limit: ringLines))
        }
    }

    /// Rows to draw for `running` prints in `limit` lines: all of them if they fit, otherwise one
    /// line fewer, so the last line can say how many more there are and when they are all done.
    static func rowsShown(running: Int, limit: Int) -> Int {
        running <= limit ? running : max(limit - 1, 0)
    }
}

/// The lock-screen and StandBy card: the fleet's headline, then a row per print.
struct LockScreenCard: View {
    let prints: [PrintSnapshot]
    let now: Date
    let runningCount: Int
    /// iOS sets this once `staleDate` has passed. Pushes can reach this card
    /// (`hub/printerpilot_hub/print_notices.py`), but one can be dropped, the hub can be asleep and
    /// the customer may have no Apple key set up — so a stale card says WHEN it last heard rather
    /// than pretending.
    let stale: Bool

    private var running: Int { max(runningCount, prints.count) }
    private var plan: LockScreenLayout.Plan { LockScreenLayout.plan(count: running) }
    private var shown: [PrintSnapshot] { Array(prints.prefix(plan.rows)) }

    var body: some View {
        VStack(alignment: .leading, spacing: plan.style == .ring ? LockScreenLayout.ringRowSpacing : 8) {
            // A STALE CARD SAYS SO IN THE SUMMARY'S PLACE rather than on a line of its own: "all done
            // by" from figures that are old is the confident claim staleness exists to stop, and a
            // separate line would cost the room the rows need.
            if plan.header {
                if stale {
                    PrintStalenessNote(updatedAt: now, onDark: true, short: true)
                } else {
                    Text(PrintActivityText.fleetSummary(prints, now: now))
                        .font(.caption).fontWeight(.bold).foregroundStyle(.white).lineLimit(1)
                }
            }
            ForEach(shown) { p in
                switch plan.style {
                case .twoLine: PrintCompactRowView(print: p, now: now, onDark: true)
                case .ring: PrintRingRowView(print: p, now: now, onDark: true)
                }
            }
            if let more = PrintSurfaceText.fleetOverflow(prints, shown: shown.count, running: running,
                                                         now: now, stale: stale) {
                Text(more).font(.caption).fontWeight(.semibold)
                    .foregroundStyle(.white.opacity(0.75)).lineLimit(1)
            }
            if stale && !plan.header && plan.rows <= 1 { PrintStalenessNote(updatedAt: now, onDark: true) }
            // PAUSE / STOP… ON THE CARD (phone-18), for the one print it shows. Stop… opens the app at the confirm; it never
            // stops a print from the lock screen. A fleet card has no single printer to mean, so it has no buttons.
            if prints.count == 1, let p = prints.first, p.outcome == nil {
                HStack(spacing: 8) {
                    if p.paused {
                        Button(intent: ResumePrintIntent(printerId: p.printerId)) { LockButtonLabel(title: "Resume", symbol: "play.fill") }
                            .buttonStyle(.plain)
                    } else {
                        Button(intent: PausePrintIntent(printerId: p.printerId)) { LockButtonLabel(title: "Pause", symbol: "pause.fill") }
                            .buttonStyle(.plain)
                    }
                    Button(intent: StopPrintIntent(printerId: p.printerId)) { LockButtonLabel(title: "Stop…", symbol: "stop") }
                        .buttonStyle(.plain)
                }
                .padding(.top, 4)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, plan.style == .ring ? 10 : 14)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// One lock-screen button: a dark pill with white words (phone-18).
struct LockButtonLabel: View {
    let title: String
    let symbol: String
    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: symbol).font(.caption.weight(.semibold))
            Text(title).font(.subheadline.weight(.semibold))
        }
        .foregroundStyle(.white)
        .frame(maxWidth: .infinity, minHeight: 32)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(.white.opacity(0.16)))
    }
}

/// The printer's colour. The app's own `Color(hex:)` lives in `Theme.swift`, which is not in this
/// extension (it pulls in the whole design system), so this is a deliberately tiny copy of the one
/// thing these views need.
enum PrintActivityColour {
    /// The brand mark, for a printer the hub gave no colour for.
    ///
    /// IT WAS AN ORANGE, AND IT CALLED ITSELF "PrinterPilot's orange" — a colour the app has never used. That is
    /// the third place today where a colour was invented locally instead of taken from the brand: the hub's
    /// fallback was a purple (`#C77DFF`) absent from the eight the app offers, every printer added without a
    /// choice got it, and all three of the user's ended up identical, which is what he saw on the lock screen and
    /// the Dynamic Island.
    ///
    /// This extension genuinely cannot import `Theme.swift` — that pulls the whole design system into
    /// a widget — so the value is duplicated here ON PURPOSE. It must be kept equal to `Theme.mark`
    /// light, `#3D9BFF`; a test pins the two together so a future hue change cannot move one and not
    /// the other.
    static let fallback = Color(red: 0x3D / 255, green: 0x9B / 255, blue: 0xFF / 255)

    /// AMBER, FOR A PRINT THAT HAS STOPPED. a print that is behind because something went wrong must not
    /// read the same as one that is simply slow.
    ///
    /// Duplicated here for the same reason as `fallback` — this extension cannot import the design
    /// system — and kept equal to `Theme.warning` light, `#F2C433`, by `BrandColourTests`. It is the
    /// app's own amber and not a new colour: that is the whole point, after three invented colours
    /// in one day reached his lock screen.
    static let attention = Color(red: 0xF2 / 255, green: 0xC4 / 255, blue: 0x33 / 255)

    /// RED, FOR A PRINT THAT HAS FAILED or that we have lost track of — the progress ring only.
    /// Kept equal to `Theme.dangerLightHex` by `BrandColourTests`, like the two above.
    static let failed = Color(red: 0xE0 / 255, green: 0x48 / 255, blue: 0x48 / 255)

    /// THE RING'S COLOUR, BY STATE: blue while printing, amber when it has stopped and wants a person, red when
    /// it failed or went silent, grey once cancelled.
    static func ring(_ p: PrintSnapshot) -> Color {
        switch p.outcome {
        case .failed?, .lostTrack?: return failed
        case .cancelled?: return Color.gray
        case .finished?: return fallback
        case nil: return p.paused ? attention : fallback
        }
    }

    /// One print's colour, by status: amber when it wants something, otherwise its printer's own.
    static func status(_ p: PrintSnapshot) -> Color {
        p.needsAttention ? attention : from(p.colourHex)
    }

    /// THE WHOLE TILE'S COLOUR, for the keyline and the compact count — the places where there is
    /// exactly one colour and several prints.
    ///
    /// Amber if ANY carried print wants something, because the keyline is a health light and a
    /// stopped printer is the thing worth interrupting a glance for. It agrees with the name in the
    /// compact leading region by construction: `islandLead` picks a needs-attention print first, so
    /// when the tile is amber it is naming the printer that caused it.
    static func fleetStatus(_ prints: [PrintSnapshot]) -> Color {
        if prints.contains(where: \.needsAttention) { return attention }
        return from(PrintSurfaceText.islandLead(prints)?.colourHex ?? "")
    }

    static func from(_ hex: String) -> Color {
        var s = hex.trimmingCharacters(in: .whitespaces)
        if s.hasPrefix("#") { s.removeFirst() }
        guard s.count == 6, let v = UInt32(s, radix: 16) else { return fallback }
        return Color(red: Double((v >> 16) & 0xFF) / 255,
                     green: Double((v >> 8) & 0xFF) / 255,
                     blue: Double(v & 0xFF) / 255)
    }
}
