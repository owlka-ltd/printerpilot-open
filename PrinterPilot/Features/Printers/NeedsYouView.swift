import SwiftUI

/// The "Needs you" strip. Present only when something is true; the caller never renders it
/// empty. Every row is an action: what happened, then one or two buttons that do the thing.
/// It reads the same hub data as the bell's full list (`Printer.alerts` and `Printer.state`).
struct NeedsYouStrip: View {
    let items: [NeedsYouItem]
    let hub: HubAPI
    let store: HubStore
    /// False on the printer's own page (review C3): the row is already ON that page, so tapping it must not push the page again.
    var opensPrinter = true

    var body: some View {
        VStack(spacing: 10) {
            SectionLabel("Needs you")
                .accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier("needsYouHeader")
            ForEach(items) { item in
                NeedsYouRow(item: item, hub: hub, store: store, opensPrinter: opensPrinter)
            }
        }
    }
}

/// THE SAME ROW ON THE PRINTER'S OWN PAGE (review C3, C4, C37). "Open PrinterPilot to restart it and reheat the bed" opened a
/// page with no restart button, and a one-printer owner never saw the list strip at all (the Printers tab IS that page). This
/// is the list's own row, actions and all, for this one printer. Absent when nothing needs the customer.
struct PrinterPageNeedsYou: View {
    let printerId: String
    let hub: HubAPI
    @ObservedObject var store: HubStore

    static func items(printerId: String, store: HubStore) -> [NeedsYouItem] {
        // `printer(id:)`, not the whole list: this page must redraw only for ITS printer (the per-printer cells, review A2).
        PrinterGroups.needsYou(printers: store.printer(id: printerId).map { [$0] } ?? [],
                               droppedOffline: store.droppedOffline, dealtWith: store.dealtWith)
    }

    var body: some View {
        let items = Self.items(printerId: printerId, store: store)
        if !items.isEmpty {
            NeedsYouStrip(items: items, hub: hub, store: store, opensPrinter: false)
                .uiProbe("printerPageNeedsYou")
        }
    }
}

/// The drawn size of every action button, by action name. Read by `NeedsYouButtonLayoutTests`; nothing in the app uses it.
struct NeedsYouButtonSizes: PreferenceKey {
    static let defaultValue: [String: CGSize] = [:]
    static func reduce(value: inout [String: CGSize], nextValue: () -> [String: CGSize]) { value.merge(nextValue()) { $1 } }
}

private struct NeedsYouRow: View {
    let item: NeedsYouItem
    let store: HubStore
    let hub: HubAPI
    let opensPrinter: Bool
    @StateObject private var commands: PrinterCommandModel
    @State private var camera: Printer.Camera?
    @State private var clearing = false
    @State private var clearProblem: String?
    @State private var planningResume = false

    init(item: NeedsYouItem, hub: HubAPI, store: HubStore, opensPrinter: Bool = true) {
        self.item = item
        self.hub = hub
        self.store = store
        self.opensPrinter = opensPrinter
        let id = item.printerId
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) }))
    }

    private var tint: Color {
        switch item.kind {
        case .error: return Theme.danger
        case .paused, .alert: return Theme.warning
        case .wentOffline: return Theme.muted
        }
    }

    private var printer: Printer? { store.printer(id: item.printerId) }

    var body: some View {
        Card(padding: 14, fill: tint.opacity(0.10)) {
            VStack(alignment: .leading, spacing: 12) {
                opening {
                    HStack(alignment: .top, spacing: 12) {
                        ZStack {
                            Circle().fill(tint.opacity(0.18)).frame(width: 36, height: 36)
                            LineIcon(name: icon, size: 18, stroke: 1.9, color: tint)
                        }
                        // A paused or stopped print is still a print: the picture of what it was making. (A printer that
                        // went offline or has a plain alert has no print to show.)
                        if item.kind == .paused || item.kind == .error {
                            FilePicture(request: .currentJob(printerId: item.printerId, file: printer?.job?.file,
                                                              startedAt: printer?.job?.startedAt),
                                        width: 48, corner: 10)
                        }
                        VStack(alignment: .leading, spacing: 3) {
                            Text(item.printerName).font(.ppHeadline).foregroundStyle(Theme.text)
                            Text(item.message).font(.ppBody).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                            if let note = item.progressNote {
                                Text(note.replacingOccurrences(of: " . ", with: " · ")).font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                        Spacer(minLength: 0)
                    }
                    .contentShape(Rectangle())
                }

                if !item.actions.isEmpty {
                    // Side by side at the default size; stacked, one full-width button per line, when
                    // large text leaves no room (otherwise "Open camera" squashed into a circle).
                    // THREE OR MORE ACTIONS NEVER SHARE A ROW. Build 38's shutdown card had four, and four capsules side by side on a
                    // phone were each about 60 pt wide, so "Restart and reheat the bed" broke one fragment per line ("Rest / art /
                    // and / rehe..."). That is the button that matters most on that card. With three or more, every action gets
                    // its own full-width row, the primary one first. One or two still sit side by side exactly as before.
                    if item.actions.count >= 3 {
                        VStack(alignment: .leading, spacing: 10) {
                            ForEach(Array(item.actions.enumerated()), id: \.offset) { index, action in
                                button(for: action, primary: index == 0)
                            }
                        }
                    } else {
                        BigTextStack(hSpacing: 10, vSpacing: 10) {
                            ForEach(Array(item.actions.enumerated()), id: \.offset) { index, action in
                                button(for: action, primary: index == 0)
                            }
                        }
                    }
                }
                if let banner = commands.banner {
                    Text(banner.text).font(.ppCaption)
                        .foregroundStyle(banner.kind == .error ? Theme.danger : Theme.muted)
                }
                if let clearProblem {
                    Text(clearProblem).font(.ppCaption).foregroundStyle(Theme.danger)
                        .uiProbe("needsYouClearProblem-\(item.printerId)")
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("needsYou-\(item.printerId)")
        .sheet(item: $commands.pending) { approval in
            ApprovalCardView(approval: approval, printerName: item.printerName,
                             onApprove: { Task { await commands.approve() } },
                             onDecline: { commands.decline() })
                .presentationDetents([.fraction(0.82), .large])
        }
        .sheet(isPresented: $planningResume) {
            PlanResumeSheet(printerName: item.printerName)
                .presentationDetents([.medium, .large])
        }
        .fullScreenCover(item: $camera) { cam in
            if let p = printer { CameraFullScreenView(printer: p, camera: cam) }
        }
    }

    /// On the list the top of the row opens the printer's page; on that page it is plain content.
    @ViewBuilder private func opening<C: View>(@ViewBuilder _ content: () -> C) -> some View {
        if opensPrinter {
            NavigationLink(value: item.printerId) { content() }
                .buttonStyle(.plain)
                .accessibilityIdentifier("needsYouOpen-\(item.printerId)")
        } else {
            content()
        }
    }

    private var icon: IconName {
        switch item.kind {
        case .error: return .alert
        case .paused: return .pause
        case .wentOffline: return .plug
        case .alert: return .bell
        }
    }

    @ViewBuilder private func button(for action: NeedsYouItem.Action, primary: Bool) -> some View {
        switch action {
        case .resume:
            styled(Button("Resume") { Task { await commands.run("resume") } }
                .disabled(commands.isBusy), action: action, primary: primary)
                .accessibilityIdentifier("needsYouResume-\(item.printerId)")
        case .openCamera:
            styled(Button("Open camera") { camera = printer?.cameras.first }, action: action, primary: primary)
                .accessibilityIdentifier("needsYouCamera-\(item.printerId)")
        case .restartAndReheat:
            // The restart goes through the ordinary approval card (the hub always asks for FIRMWARE_RESTART). The hub, not this
            // screen, sets the bed back once Klipper is ready, so closing the app cannot lose the reheat. Nothing here moves
            // anything, and nothing here restarts without that card.
            styled(Button("Restart and reheat the bed") { Task { await commands.run("gcode", args: ["line": .string("FIRMWARE_RESTART")]) } }
                .disabled(commands.isBusy), action: action, primary: primary)
                .accessibilityIdentifier("needsYouRestartReheat-\(item.printerId)")
        case .restart:
            // The same FIRMWARE_RESTART, through the same approval card, as "Restart and reheat the bed" above. Nothing was
            // printing, so there is no bed to bring back and the button does not promise one.
            styled(Button("Restart the printer") { Task { await commands.run("gcode", args: ["line": .string("FIRMWARE_RESTART")]) } }
                .disabled(commands.isBusy), action: action, primary: primary)
                .accessibilityIdentifier("needsYouRestart-\(item.printerId)")
                .uiProbe("needsYouRestart-\(item.printerId)")
        case .dealtWith:
            styled(Button("Mark as dealt with") { store.markDealtWith(id: item.printerId) }, action: action, primary: primary)
                .accessibilityIdentifier("needsYouDealtWith-\(item.printerId)")
                .uiProbe("needsYouDealtWith-\(item.printerId)")
        case .planResume:
            styled(Button("Plan a resume") { planningResume = true }, action: action, primary: primary)
                .accessibilityIdentifier("needsYouPlanResume-\(item.printerId)")
        case .clearAlerts:
            styled(Button("Dismiss") { Task { await clear() } }.disabled(clearing), action: action, primary: primary)
                .accessibilityIdentifier("needsYouClear-\(item.printerId)")
        case .retry:
            styled(Button("Try again") { Task { await store.refresh() } }, action: action, primary: primary)
                .accessibilityIdentifier("needsYouRetry-\(item.printerId)")
        case .dismiss:
            styled(Button("Dismiss") { store.dismissOffline(id: item.printerId) }, action: action, primary: primary)
                .accessibilityIdentifier("needsYouDismiss-\(item.printerId)")
        }
    }

    /// COLOUR IS CHOSEN PER ACTION, NOT INHERITED FROM THE ROW'S SEVERITY.
    ///
    /// It used to be `tint` — the row's severity colour — so on an `.error` row whichever action happened
    /// to be FIRST came out filled red. In practice that was "Open camera", which is a READ. Red is this
    /// design's destructive colour, and spending it on a read-only action is how the signal stops meaning
    /// anything; it also contradicts the project's rule that reading is never treated as dangerous. The
    /// paused row only looked right by accident: its warning tint was remapped to pink and `Resume`
    /// happened to be first, so a paused printer without a resume capability would have shown a pink "Open
    /// camera" as the primary. (Review of the IA reshape.)
    ///
    /// Severity still colours the card fill and the icon, which is where it
    /// belongs: it describes the SITUATION, not what the button will do.
    private func tintFor(_ action: NeedsYouItem.Action) -> Color {
        switch action {
        case .resume, .retry, .restartAndReheat, .restart:
            return Theme.chip          // the one that changes something: the chip tier (dark words never on the vivid blue)
        case .openCamera, .clearAlerts, .dismiss, .planResume, .dealtWith:
            return Theme.muted         // reads and dismissals are never dressed as consequential
        }
    }

    private static func changesSomething(_ action: NeedsYouItem.Action) -> Bool {
        switch action {
        case .resume, .retry, .restartAndReheat, .restart: true
        case .openCamera, .clearAlerts, .dismiss, .planResume, .dealtWith: false
        }
    }

    @ViewBuilder private func styled<B: View>(_ b: B, action: NeedsYouItem.Action, primary: Bool) -> some View {
        // Design pass: a "muted" primary is drawn as the secondary button, because dark ink on the grey fill would fail AA;
        // the consequential one keeps the solid blue.
        Group { if primary && Self.changesSomething(action) { b.ppPrimary(tint: tintFor(action)) } else { b.ppSecondary() } }
            // Reports how big each action really is drawn, so a layout test can fail a button that breaks mid-word.
            .background(GeometryReader { g in Color.clear.preference(key: NeedsYouButtonSizes.self, value: ["\(action)": g.size]) })
    }

    private func clear() async {
        clearing = true
        clearProblem = nil
        // `.live`: dismissing a standing problem must not sweep the resolved notes in the bell.
        // A REFUSED CLEAR SAYS SO (review B10): it was `try?`, so a hub that said no left the row up with no word why.
        do { try await (store.hub ?? hub).clearAlerts(printerId: item.printerId, scope: .live) }
        catch where !HubError.isCancellation(error) { clearProblem = ClearAlertsWords.failed(error) }
        catch {}
        await store.refresh()
        clearing = false
    }
}

/// WHAT "PLAN A RESUME" DOES FOR NOW: it explains. Resuming a print after a controller shutdown is a careful, per-print job
/// (find the exact resume point in the printer's log, rebuild a recovery file, home without touching the parts) that has
/// worked once, by hand, with Claude in chat using the SV08 recovery runbook. It is deliberately NOT automated: a wrong
/// number drives the head into the part. Pure text, no buttons that touch a printer.
struct PlanResumeSheet: View {
    let printerName: String
    @Environment(\.dismiss) private var dismiss

    static let steps = [
        "Keep the bed hot. If it has gone cold, the parts will have let go and there is nothing to resume.",
        "Do not use the printer's own reprint page, and do not home the printer. Both can drive the head into the print.",
        "Open a chat with Claude and say you want to plan a resume for this printer. It follows the proven recovery runbook: it reads the exact stopping point from the printer's saved log, builds a recovery file, and shows you the plan before anything runs.",
    ]

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Resuming \(printerName) is done with Claude in chat")
                        .font(.ppHeadline).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("PrinterPilot does not resume a print by itself. A wrong number would drive the print head into the part, so each resume is planned with you first.")
                        .font(.ppBody).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(Self.steps.enumerated()), id: \.offset) { index, step in
                        HStack(alignment: .top, spacing: 10) {
                            Text("\(index + 1).").font(.ppBody).foregroundStyle(Theme.muted)
                            Text(step).font(.ppBody).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    Text("The bed reheat from \"Restart and reheat the bed\" is what keeps this possible.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(20)
            }
            .navigationTitle("Plan a resume")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .accessibilityIdentifier("planResumeSheet")
    }
}

/// "Last heard from your Mac 3 minutes ago" when the hub has gone quiet (review B4). Re-read on its own ten-second clock and
/// deliberately not observing the store, so it adds no redraws to a screen that is already busy. Absent while data is fresh.
struct StaleNote: View {
    let lastHeard: () -> Date?
    let hasPrinters: () -> Bool

    init(store: HubStore) {
        lastHeard = { [weak store] in store?.lastHeard }
        // The phase, not the printer list: reading the list here would redraw this note on every printer tick.
        hasPrinters = { [weak store] in store?.phase == .ready }
    }

    init(lastHeard: @escaping () -> Date?, hasPrinters: @escaping () -> Bool) {
        self.lastHeard = lastHeard
        self.hasPrinters = hasPrinters
    }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 10)) { context in
            if let note = Staleness.note(lastHeard: lastHeard(), now: context.date, hasPrinters: hasPrinters()) {
                HStack(alignment: .top, spacing: 8) {
                    LineIcon(name: .wifi, size: 15, stroke: 1.9, color: Theme.warning)
                    Text(note).font(.ppCaption).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                }
                .padding(10)
                .background(Theme.warning.opacity(0.12), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("staleNote")
                .uiProbe("staleNote")
            }
        }
    }
}
