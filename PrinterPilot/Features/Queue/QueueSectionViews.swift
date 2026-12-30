import SwiftUI

/// The header over one queue on the Jobs tab: its name, which printers it feeds, and when everything in it would be done.
struct QueueSectionHeader: View {
    let section: QueueSection
    let printers: [Printer]
    let forecast: QueueForecast?

    var body: some View {
        let q = section.queue
        VStack(alignment: .leading, spacing: 2) {
            Text(q.name).font(.ppHeadline).foregroundStyle(Theme.text)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityAddTraits(.isHeader)
                .uiProbe("queueHeader-\(q.id)")
            if let feeds = QueueText.feedsLine(q, printers: printers) {
                Text(feeds).font(.ppCaption).foregroundStyle(Theme.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .uiProbe("queueFeeds-\(q.id)")
            }
            if let done = QueueText.doneBy(queue: q, forecast: forecast) {
                Text(done).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .uiProbe("queueDone-\(q.id)")
            }
        }
        .padding(.top, 8)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("queueSection-\(q.id)")
    }
}

/// One colour dot: the colour itself, or an empty ring when nothing is loaded for it.
struct ColourDot: View {
    let hex: String?
    var size: CGFloat = 14
    var body: some View {
        if let hex, !hex.isEmpty {
            Circle().fill(Color(hex: hex)).frame(width: size, height: size)
                .overlay(Circle().stroke(Theme.border, lineWidth: 1))
        } else {
            Circle().strokeBorder(Theme.muted, style: StrokeStyle(lineWidth: 1, dash: [2, 2])).frame(width: size, height: size)
        }
    }
}

/// What a job needs against what is loaded where it would print: one small column per colour, the colour the file wants on top
/// and the reel the hub matched to it underneath, so each pair is read straight down. The two labels sit once at the start and
/// never shrink: in build 76 "Needs" was crushed into a column of single letters beside sixteen dots in one row. The columns wrap
/// onto a second line rather than squeeze, so any number of colours fits a phone.
struct ColourNeeds: View {
    let rows: [EntryPlan.ColourRow]
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Needs").frame(height: 14)
                Text("Loaded").frame(height: 14)
            }
            .font(.ppCaption).foregroundStyle(Theme.muted)
            .fixedSize()
            FlowLayout(spacing: 5) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, r in
                    VStack(spacing: 4) {
                        ColourDot(hex: r.need.hex)
                        LoadedDot(row: r)
                    }
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Self.spoken(rows))
        .uiProbe("queueColours")
    }

    static func spoken(_ rows: [EntryPlan.ColourRow]) -> String {
        rows.enumerated().map { i, r in
            let need = r.need.name ?? r.need.type ?? "colour"
            let have = r.loaded.map { $0.name ?? $0.type ?? "a reel" } ?? "nothing loaded"
            return "Colour \(i + 1): needs \(need), \(have)\(r.uncertain == true ? ", unconfirmed" : "")"
        }.joined(separator: ". ")
    }
}

/// The reel matched to one colour. A reel whose colour the printer cannot vouch for (an untagged spool) is drawn in the
/// colour it reports with a small "?" on it: a proposal to check, never a confident dot, and never a bare "?" that hides
/// which reel was meant.
struct LoadedDot: View {
    let row: EntryPlan.ColourRow
    var size: CGFloat = 14
    var body: some View {
        ZStack {
            ColourDot(hex: row.loaded?.hex, size: size)
            if row.uncertain == true {
                Image(systemName: "questionmark")
                    .font(.system(size: size * 0.55, weight: .bold))
                    .foregroundStyle(Self.ink(on: row.loaded?.hex))
            }
        }
        .frame(width: size, height: size)
    }

    /// Dark ink on a light reel, light ink on a dark one, so the "?" is legible on any colour.
    static func ink(on hex: String?) -> Color {
        guard let hex, let v = Int(hex.trimmingCharacters(in: CharacterSet(charactersIn: "#")).prefix(6), radix: 16) else {
            return Theme.muted
        }
        let r = Double((v >> 16) & 0xFF), g = Double((v >> 8) & 0xFF), b = Double(v & 0xFF)
        return (0.299 * r + 0.587 * g + 0.114 * b) > 150 ? Color.black.opacity(0.7) : Color.white.opacity(0.9)
    }
}

/// Everything under a row's title: time and weight on the printer that would take it, the colour match, the hub's warnings in
/// plain text, and, for a model or link, what has to happen first with the button that does it.
struct QueueEntryDetails: View {
    let entry: QueueEntry
    var onPrepare: () -> Void = {}
    /// Opens the Prepare flow for the model this file was made from, when the app can find it (review C7, C25). nil: none found.
    var onPrepareAgain: (() -> Void)? = nil
    /// The words of the last refused Start, if any (`QueueModel.startProblems`).
    var startProblem: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            // WHY IT IS NOT STARTING (review C9), when the hub says.
            if let why = entry.blockedReason {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    LineIcon(name: .clock, size: 12, stroke: 1.8, color: Theme.muted)
                    Text("Can't start yet: \(why)").font(.ppCaption).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
                .uiProbe("queueBlocked-\(entry.id)")
            }
            if let line = QueueText.timeAndWeight(entry.plan) {
                Text(line).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("queueTime-\(entry.id)")
                    .uiProbe("queueTime-\(entry.id)")
            }
            if let rows = entry.plan?.colours?.rows, !rows.isEmpty { ColourNeeds(rows: rows) }
            // SAID ONCE ("isn't sure what's loaded" sat twice on one row): the note is shown only when no warning
            // already says it.
            if let note = QueueText.colourNoteToShow(entry.plan) {
                Text(note).font(.ppCaption).foregroundStyle(Theme.muted)
            }
            ForEach(entry.plan?.allWarnings ?? [], id: \.self) { w in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    LineIcon(name: .alert, size: 12, stroke: 1.8, color: Theme.external)
                    Text(w).font(.ppCaption).foregroundStyle(Theme.external).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
                .uiProbe("queueWarning-\(entry.id)")
            }
            if entry.needsPreparing {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Needs preparing").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        .uiProbe("queueNeedsPreparing-\(entry.id)")
                    if let why = QueueText.whatItNeeds(entry) {
                        Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Button("Prepare", action: onPrepare)
                        .ppSecondary()
                        .accessibilityIdentifier("queuePrepare-\(entry.id)")
                        .uiProbe("queuePrepare-\(entry.id)")
                }
            }
            // "SLICE IT AGAIN" COMES WITH THE WAY TO DO IT (review C7, C25).
            if !entry.needsPreparing, PrepareAgainText.asks(entry: entry, startProblem: startProblem) {
                if let onPrepareAgain {
                    Button("Prepare again", action: onPrepareAgain)
                        .ppSecondary()
                        .accessibilityIdentifier("queuePrepareAgain-\(entry.id)")
                        .uiProbe("queuePrepareAgain-\(entry.id)")
                } else {
                    Text("The model this was made from is not in your Library, so prepare it again from Make, then remove this one.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .uiProbe("queuePrepareAgainFromMake-\(entry.id)")
                }
            }
        }
    }
}

/// The compact line an empty queue shows. NOT the big "Nothing lined up yet" card: with a queue per printer most are empty.
struct QueueEmptyLine: View {
    let queue: QueueInfo
    var body: some View {
        Text("Nothing in this queue.").font(.ppCaption).foregroundStyle(Theme.muted)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 2)
            .accessibilityIdentifier("queueEmpty-\(queue.id)")
            .uiProbe("queueEmpty-\(queue.id)")
    }
}

/// "Next up: Christmas tree" on a printer's card. Nothing when the printer has nothing next.
struct NextUpLine: View {
    let printerId: String
    let text: String?
    var body: some View {
        if let text {
            Text(text).font(.ppCaption).foregroundStyle(Theme.muted)
                .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityIdentifier("nextUp-\(printerId)")
                .uiProbe("nextUp-\(printerId)")
        }
    }
}
