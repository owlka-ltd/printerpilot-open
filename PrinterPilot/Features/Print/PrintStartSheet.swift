import SwiftUI

/// WHAT WILL HAPPEN WHEN HE PRESSES START, in one block: the printer, how long, how much plastic, the bed temperature, whether the
/// file is already on the printer, and which colours are not loaded. Every figure is the hub's; a figure the hub did not send is left
/// out, never guessed.
struct PrintStartFacts: Equatable {
    var printerName: String?
    var timeS: Int?
    var grams: Double?
    var bedC: Double?
    var loaded: QueueEntry.Loaded?
    var missingSentence: String?
    /// The bed floor (printer-safety rules): never under 50 °C. The hub refuses it anyway; the sheet says so first and offers no Start.
    static let bedFloorC: Double = 50

    init(entry: QueueEntry?, printerName: String?, tools: FileTools?) {
        self.printerName = printerName ?? entry?.plan?.printerName
        timeS = tools?.timeS ?? entry?.plan?.timeS
        grams = tools?.grams ?? entry?.plan?.grams
        bedC = tools?.bedC ?? entry?.plan?.bedC
        loaded = entry?.loaded
        missingSentence = tools?.missingSentence
            ?? (tools?.coloursConfirmed == false ? Self.notSure : nil)
            ?? Self.missing(from: entry?.plan?.colours?.rows ?? [])
    }

    /// What the sheet says when the printer cannot vouch for its reels' colours (untagged spools).
    static let notSure = "PrinterPilot isn't sure what's loaded, so check the printer."

    /// A bed figure of 0 (or none) is "not known", not a cold bed: the hub's own floor still decides at Start.
    var coldBed: Bool { guard let b = bedC, b > 0 else { return false }; return b < Self.bedFloorC }

    /// "15 h 42 m · 412 g · bed 55 °C"
    var line: String? {
        var bits: [String] = []
        if let s = timeS, s > 0 { bits.append(Format.duration(TimeInterval(s))) }
        if let g = grams, g > 0 { bits.append("\(Int(g.rounded())) g") }
        if let b = bedC, b > 0 { bits.append("bed \(Int(b.rounded()))°C") }
        return bits.isEmpty ? nil : bits.joined(separator: " · ")
    }

    /// The plan's rows whose loaded reel is not a match, by name: "Green and red are not loaded."
    static func missing(from rows: [EntryPlan.ColourRow]) -> String? {
        let good: Set<String> = ["identical", "same", "same_shade", "near"]
        if rows.contains(where: { $0.uncertain == true }) { return Self.notSure }
        let names = rows.filter { r in r.loaded == nil || !(good.contains(r.match?.band ?? "")) }
            .map { $0.need.name ?? "One colour" }
        guard !names.isEmpty else { return nil }
        let list = names.count == 1 ? names[0] : names.dropLast().joined(separator: ", ") + " and " + names.last!
        let first = list.prefix(1).uppercased() + list.dropFirst()
        return names.count == 1 ? "\(first) is not loaded." : "\(first) are not loaded."
    }
}

struct PrintStartFactsView: View {
    let facts: PrintStartFacts
    /// False where the screen says what is uncertain about the reels itself (the tray proposals' own note), so it is said once.
    var showMissing: Bool = true

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let p = facts.printerName {
                Text("On the \(p)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("startPrinter")
            }
            if let line = facts.line {
                Text(line).font(.ppBody).foregroundStyle(Theme.muted).accessibilityIdentifier("startFacts")
            }
            if let l = facts.loaded, let words = l.sentence, !words.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: l.isOnPrinter ? "checkmark.circle.fill" : (l.failed ? "exclamationmark.triangle" : "arrow.up.circle"))
                        .foregroundStyle(l.isOnPrinter ? Theme.success : (l.failed ? Theme.external : Theme.muted))
                        .accessibilityHidden(true)
                    Text(words).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("startLoaded")
            }
            if facts.coldBed, let b = facts.bedC {
                Text("This file sets the bed to \(Int(b.rounded()))°C. PrinterPilot never prints with the bed under 50°C, so prepare it again with a warmer bed.")
                    .font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("startColdBed")
            }
            if showMissing, let m = facts.missingSentence {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: "exclamationmark.circle").foregroundStyle(Theme.external).accessibilityHidden(true)
                    Text(m).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("startMissing")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// START IT ON THE PRINTER: the hub's steps, shown as what to do rather than as a refusal (beside a printer reading Ready was
/// a dead end).
struct StartOnPrinterCallout: View {
    let text: String
    /// The hub's two parts: the steps, then, smaller, how to let PrinterPilot start it. An older hub sends only `text`,
    /// which is then shown whole.
    var steps: String? = nil
    var fromApp: String? = nil
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "hand.tap").font(.title3).foregroundStyle(Theme.markStrong).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text("Start it on the printer").font(.ppBodyMedium).foregroundStyle(Theme.text)
                Text(steps ?? text).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                if steps != nil, let fromApp {
                    Text(fromApp).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 2)
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.mark.opacity(0.12)))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("startOnPrinter")
    }
}

/// One colour the file needs, in words, with what it will print from. For the plain sheet (no trays to choose).
struct PrintStartColourRow: View {
    let row: EntryPlan.ColourRow
    var body: some View {
        HStack(spacing: 10) {
            ColourDot(hex: row.need.hex, size: 22)
            VStack(alignment: .leading, spacing: 1) {
                Text((row.need.name ?? row.need.hex ?? "Colour").firstCapital).font(.ppBodyMedium).foregroundStyle(Theme.text)
                let detail = [row.need.type, row.need.grams.map { "\(Int($0.rounded())) g" }].compactMap { $0 }.joined(separator: " · ")
                if !detail.isEmpty { Text(detail).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 1) {
                Text("Prints from").font(.ppCaption).foregroundStyle(Theme.muted)
                HStack(spacing: 6) {
                    ColourDot(hex: row.loaded?.hex, size: 18)
                    Text(row.uncertain == true ? "Check the printer" : (row.loaded.map { $0.name ?? $0.type ?? "Loaded reel" } ?? "Nothing loaded"))
                        .font(.ppCaption).foregroundStyle(row.loaded == nil ? Theme.danger : Theme.text)
                }
            }
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .combine)
    }
}

/// THE START SHEET for a printer with no trays to choose. Nothing starts until he presses Start.
struct PrintStartSheet: View {
    let ask: QueueModel.StartAsk
    let entry: QueueEntry?
    let printerName: String?
    let onStart: () async -> String?
    /// SEND ANYWAY, after the hub's pre-flight check stopped it: offered here too, so a start from the printer's page is
    /// not a dead end. nil: the refusal was not one the customer can overrule.
    var canSendAnyway: () -> Bool = { false }
    var onSendAnyway: () async -> Void = {}

    @Environment(\.dismiss) private var dismiss
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        let facts = PrintStartFacts(entry: entry, printerName: printerName, tools: ask.tools)
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(alignment: .top, spacing: 12) {
                        FilePicture(request: .queued(ask.entryId), width: 88, corner: 14)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(PrintName.of(file: entry?.name ?? ask.tools?.file ?? "").title)
                                .font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("startName")
                            Text("Ready to print").font(.ppCaptionSemi).foregroundStyle(Theme.success)
                        }
                    }
                    PrintStartFactsView(facts: facts)
                    let rows = entry?.plan?.colours?.rows ?? []
                    if !rows.isEmpty {
                        Card(padding: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(rows.count == 1 ? "Colour" : "\(rows.count) colours").font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                                ForEach(Array(rows.enumerated()), id: \.offset) { _, r in PrintStartColourRow(row: r) }
                            }
                        }
                    }
                    if let problem {
                        Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("startProblem")
                        if canSendAnyway() {
                            Button(working ? "Starting…" : "Send anyway") {
                                Task { working = true; await onSendAnyway(); working = false; dismiss() }
                            }
                            .ppSecondary()
                            .disabled(working)
                            .accessibilityIdentifier("startSendAnyway")
                        }
                    }
                    if let onScreen = entry?.startOnPrinter {
                        StartOnPrinterCallout(text: onScreen, steps: entry?.startOnPrinterSteps, fromApp: entry?.startFromApp)
                    } else if let why = ask.blocked {
                        Text("Can't start yet: \(why)").font(.ppCaption).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("startBlocked")
                    }
                    if entry?.startOnPrinter == nil {
                        Button(working ? "Starting…" : "Start printing") {
                            Task {
                                working = true
                                problem = await onStart()
                                working = false
                                if problem == nil { dismiss() }
                            }
                        }
                        .ppPrimary()
                        .disabled(working || ask.blocked != nil || facts.coldBed)
                        .accessibilityIdentifier("startPrint")
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Print")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
    }
}

/// Presents the start sheets a ready file's Print opens, on the screen that asked (`origin`) and nowhere else, so Jobs and a
/// printer's page can both carry it without two sheets fighting over one tap.
struct PrintStartSheets: ViewModifier {
    @ObservedObject var queue: QueueModel
    let origin: String
    let printerName: (String) -> String?

    func body(content: Content) -> some View {
        content
            .sheet(item: Binding(get: { queue.startAsk?.origin == origin ? queue.startAsk : nil },
                                 set: { if $0 == nil, queue.startAsk?.origin == origin { queue.startAsk = nil } })) { ask in
                PrintStartSheet(ask: ask, entry: queue.entries.first { $0.id == ask.entryId },
                                printerName: printerName(ask.printerId),
                                onStart: { await queue.startFromSheet(ask) },
                                canSendAnyway: { queue.blockedBy[ask.entryId] != nil },
                                onSendAnyway: { await queue.start(ask.entryId, on: ask.printerId, sendAnyway: true) })
            }
            .sheet(item: Binding(get: { queue.trayAsk?.origin == origin ? queue.trayAsk : nil },
                                 set: { if $0 == nil, queue.trayAsk?.origin == origin { queue.trayAsk = nil } })) { ask in
                let entry = queue.entries.first { $0.id == ask.entryId }
                ColourMapSheet(trayTools: ask.tools, trays: ask.trays, fileName: entry.map { PrintName.of(file: $0.name).title },
                               picture: .queued(ask.entryId),
                               facts: PrintStartFacts(entry: entry, printerName: printerName(ask.printerId), tools: ask.tools),
                               blocked: ask.blocked, startOnPrinter: entry?.startOnPrinter,
                               startOnPrinterSteps: entry?.startOnPrinterSteps, startFromApp: entry?.startFromApp) { trays, allowColourMismatch in
                    await queue.startMapped(ask, trays: trays, allowColourMismatch: allowColourMismatch)
                }
            }
    }
}

extension View {
    func printStartSheets(queue: QueueModel, origin: String, printerName: @escaping (String) -> String?) -> some View {
        modifier(PrintStartSheets(queue: queue, origin: origin, printerName: printerName))
    }
}

/// READY TO PRINT ON THIS PRINTER, on its own page (a prepared file must show "where the user looks: that printer's page and Jobs"). Each
/// row opens the same start sheet as Jobs; nothing here starts a print by itself.
struct PrinterReadyToPrint: View {
    let printer: Printer
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore

    var body: some View {
        let groups = JobsByPrinter.groups(printers: [printer], entries: queue.entries, queues: queue.queues, running: [])
        let files = (groups.first { $0.printerId == printer.id }?.next ?? []).filter { $0.startable && !$0.needsPreparing && $0.stuck == nil }
        Group {
            if !files.isEmpty {
                Card(padding: 14) {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(files.count == 1 ? "Ready to print" : "Ready to print · \(files.count)")
                            .font(.pp(.semibold, 17)).foregroundStyle(Theme.text)
                            .accessibilityAddTraits(.isHeader)
                            .padding(.bottom, 8)
                        ForEach(Array(files.enumerated()), id: \.element.id) { i, e in
                            if i > 0 { Divider().padding(.leading, 58) }
                            row(e)
                        }
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("printerReady-\(printer.id)")
            }
        }
        .printStartSheets(queue: queue, origin: "printer-\(printer.id)") { [weak store] id in store?.printer(id: id)?.name }
    }

    private func row(_ e: QueueEntry) -> some View {
        let state = JobsByPrinter.readyState(e, printer: printer, ahead: nil)
        let blocked: String? = { if case .readyLater(let why) = state { return why }; return nil }()
        let origin = "printer-\(printer.id)"
        return HStack(spacing: 12) {
            FilePicture(request: .queued(e.id), width: 46, corner: 12)
            VStack(alignment: .leading, spacing: 3) {
                Text(PrintName.of(file: e.name).title).font(.pp(.semibold, 15)).foregroundStyle(Theme.text).lineLimit(2)
                if let line = QueueText.timeAndWeight({ var p = e.plan; p?.printerName = nil; return p }()) {
                    Text(line).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                if let rows = e.plan?.colours?.rows, rows.count > 1 {
                    HStack(spacing: 4) { ForEach(Array(rows.enumerated()), id: \.offset) { _, r in ColourDot(hex: r.need.hex, size: 12) } }
                        .accessibilityHidden(true)
                }
                if let blocked {
                    Text(blocked).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                } else if let words = e.loaded?.sentence, !words.isEmpty {
                    Text(words).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 6)
            if blocked == nil {
                Button { Task { await queue.openStart(e.id, on: printer.id, origin: origin) } } label: {
                    Label(queue.starting.contains(e.id) ? "Opening…" : "Print", systemImage: "play")
                }
                .ppSmall(tint: Theme.mark)
                .accessibilityIdentifier("printerReadyPrint-\(e.id)")
            }
        }
        .padding(.vertical, 8)
        .contentShape(Rectangle())
        .onTapGesture { Task { await queue.openStart(e.id, on: printer.id, origin: origin, blocked: blocked) } }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("printerReadyRow-\(e.id)")
    }
}

extension String {
    /// "light blue" -> "Light blue".
    var firstCapital: String { prefix(1).uppercased() + dropFirst() }
}
