import SwiftUI

/// The four fixed sections of a printer's page, in order (phone-02..04b).
enum PrinterSection: String, CaseIterable, Identifiable, Hashable {
    case now, control, filament, more
    var id: String { rawValue }
    var title: String {
        switch self { case .now: "Now"; case .control: "Control"; case .filament: "Filament"; case .more: "More" }
    }
}

struct PrinterSectionRequest: Equatable {
    let printerId: String
    let section: PrinterSection
    var openSkip = false
}

/// "IT'S FINE" AND "DISMISS", WITH UNDO (phone-19). The answer is sent at once (`DELETE .../alerts?scope=live&id=`), and the
/// bell keeps a row for it with Undo for as long as the row is there: Undo asks the hub to show the alert again
/// (`POST .../alerts/{alert}/restore`), which it does only while the printer still reports it. When it no longer does, the row
/// says so plainly rather than pretending. Look again opens the printer.
@MainActor
final class FineUndo: ObservableObject {
    static let shared = FineUndo()

    struct Answered: Equatable, Identifiable {
        let cardId: String
        let printerId: String
        let alertId: String
        let title: String
        /// "It's fine" or "Dismiss": the words the row repeats.
        let said: String
        let at: Date
        var note: String? = nil
        var id: String { cardId }
    }

    /// Answers given on this phone, newest first. Their cards are hidden until the hub's next answer drops them.
    @Published private(set) var answered: [Answered] = []
    /// The DELETE and the restore. Swapped by tests.
    var send: (_ hub: HubAPI, _ printerId: String, _ alertId: String) async throws -> Void = { hub, pid, aid in
        try await hub.clearAlert(printerId: pid, alertId: aid)
    }
    var restore: (_ hub: HubAPI, _ printerId: String, _ alertId: String) async throws -> Bool = { hub, pid, aid in
        try await hub.restoreAlert(printerId: pid, alertId: aid)
    }

    /// Kept for callers that still say `pending`: the answered rows by card id.
    var pending: [String: Answered] { Dictionary(answered.map { ($0.cardId, $0) }, uniquingKeysWith: { a, _ in a }) }

    /// Returns a problem in words when the hub refused, else nil.
    @discardableResult
    func answer(card: OverviewCard, alertId: String, said: String, hub: @escaping @MainActor () -> HubAPI?,
                after: @escaping @MainActor () async -> Void) async -> String? {
        guard let pid = card.printerId, let h = hub() else { return "Not connected. Nothing was sent." }
        do { try await send(h, pid, alertId) } catch {
            if HubError.isCancellation(error) { return nil }
            return ClearAlertsWords.failed(error)
        }
        answered.removeAll { $0.cardId == card.id }
        answered.insert(Answered(cardId: card.id, printerId: pid, alertId: alertId, title: card.title, said: said, at: Date()), at: 0)
        await after()
        return nil
    }

    /// The old name, for It's fine taps that do not wait for the answer.
    func itsFine(card: OverviewCard, alertId: String, hub: @escaping @MainActor () -> HubAPI?, after: @escaping @MainActor () async -> Void) {
        Task { await answer(card: card, alertId: alertId, said: "It's fine", hub: hub, after: after) }
    }

    /// Undo: ask the hub to show it again. Only while the printer still reports it; otherwise the row says so.
    func undo(cardId: String, hub: @escaping @MainActor () -> HubAPI?, after: @escaping @MainActor () async -> Void) async {
        guard let i = answered.firstIndex(where: { $0.cardId == cardId }), let h = hub() else { return }
        let a = answered[i]
        do {
            if try await restore(h, a.printerId, a.alertId) {
                answered.removeAll { $0.cardId == cardId }
                await after()
            } else if let j = answered.firstIndex(where: { $0.cardId == cardId }) {
                answered[j].note = "The printer no longer reports this, so there is nothing to show again."
            }
        } catch where !HubError.isCancellation(error) {
            if let j = answered.firstIndex(where: { $0.cardId == cardId }) { answered[j].note = ClearAlertsWords.failed(error) }
        } catch {}
    }

    func isPending(_ cardId: String) -> Bool { answered.contains { $0.cardId == cardId } }

    /// The hub's answer no longer has the card AND the row is old: nothing to do. Rows stay for the session otherwise.
    func reset() { answered = [] }
}

/// ONE ACTION CARD with its buttons, the same card wherever it is drawn (Printers, the top of a printer's page, the bell,
/// the failure alert). Every button goes through a path the app already had (`CardAction`).
struct ActionCardView: View {
    enum Style { case home, page, bell }
    let card: OverviewCard
    var style: Style = .home
    let store: HubStore
    let hub: HubAPI
    /// The hub is unreachable: a tap sends nothing and says so.
    var hubReachable: @MainActor () -> Bool = { true }
    /// This card is a STRIP under the printer's own printing card (Home). That card already carries Pause / Resume / Stop, so the
    /// strip does not repeat them (the Mac's strips drop them too); "Check before resuming" and the rest stay.
    var beneathPrintingCard = false

    @EnvironmentObject private var app: AppModel
    @Environment(\.cardPresenter) private var presenter
    @StateObject private var commands: PrinterCommandModel
    @ObservedObject private var fine = FineUndo.shared
    @State private var stopAsk: StopAsk?
    @State private var heaterAsk = false
    @State private var planResume = false
    @State private var seeError = false
    @State private var killHelp = false
    @State private var settingsFor: Printer?
    @State private var notifications = false
    @State private var camera: Printer.Camera?
    @State private var problem: String?
    /// The run-out card's own Load: loading, loaded, or nothing yet (`RunoutLoad`).
    @State private var runoutLoad: RunoutLoad.Step = .ready
    /// Off-screen cameras pause: the card's still is asked for only while the card is on screen.
    @State private var onScreen = false

    struct StopAsk: Identifiable { let id = UUID(); let message: String? }

    init(card: OverviewCard, style: Style = .home, store: HubStore, hub: HubAPI,
         beneathPrintingCard: Bool = false,
         hubReachable: @escaping @MainActor () -> Bool = { true }) {
        self.beneathPrintingCard = beneathPrintingCard
        self.card = card
        self.style = style
        self.store = store
        self.hub = hub
        self.hubReachable = hubReachable
        let id = card.printerId ?? ""
        let model = PrinterCommandModel(hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
                                        printerProvider: { [weak store] in store?.printer(id: id) },
                                        onChanged: { [weak store] in await store?.reload(id: id) })
        model.hubReachable = hubReachable
        _commands = StateObject(wrappedValue: model)
    }

    private var printer: Printer? { card.printerId.flatMap { store.printer(id: $0) } }

    var body: some View {
        content
            .rdConfirm($stopAsk) { ask in
                RDConfirmDialog(title: "Stop this print?", message: Text(ask.message ?? StopWords.body(printer)),
                                note: StopWords.notSure(printer), confirmTitle: "Stop print", confirmIcon: .stop,
                                cancelTitle: "Keep printing",
                                onConfirm: { stopAsk = nil; Task { await commands.runTracked("stop", alreadyConfirmed: true) } },
                                onCancel: { stopAsk = nil })
            }
            .sheet(isPresented: $heaterAsk) {
                HeaterRestartSheet(printerName: card.printerName ?? "this printer",
                                   onApprove: { heaterAsk = false; Task { await commands.runConfirmed("gcode", args: ["line": .string("FIRMWARE_RESTART")]) } },
                                   onLeave: { heaterAsk = false })
                    .presentationDetents([.height(440)])
            }
            .sheet(item: $commands.pending) { approval in
                ApprovalCardView(approval: approval, printerName: card.printerName ?? "",
                                 onApprove: { Task { await commands.approve() } }, onDecline: { commands.decline() })
                    .presentationDetents([.fraction(0.82), .large])
            }
            .sheet(isPresented: $planResume) {
                PlanResumeSheet(printerName: card.printerName ?? "the printer").presentationDetents([.medium, .large])
            }
            .sheet(item: $settingsFor) { PrinterSettingsView(printer: $0) }
            .sheet(isPresented: $notifications) { NavigationStack { NotificationSettingsView() } }
            .fullScreenCover(item: $camera) { cam in
                if let p = printer { CameraFullScreenView(printer: p, camera: cam) }
            }
            .alert(card.title, isPresented: $seeError) { Button("OK", role: .cancel) {} } message: { Text(errorWords) }
            .alert("How to turn it back on", isPresented: $killHelp) { Button("OK", role: .cancel) {} } message: {
                Text(CardAction.killSwitchHelpText)
            }
            // A container, so each button keeps its own `cardButton-<action>` id (see BellCardRow).
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("actionCard-\(card.id)")
    }

    @ViewBuilder private var content: some View {
        switch style {
        case .home: homeCard
        case .page: pageStrip
        case .bell: bellButtons
        }
    }

    // MARK: Layouts

    /// phone-01 top card: a 5 pt amber (or red) edge, the camera on the left, the words, then the buttons.
    private var homeCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 12) {
                if let p = printer, let cam = p.cameras.first {
                    Button { open(cam) } label: {
                        CardCamera(camera: cam, isActive: onScreen, recorded: nil, short: true)
                            .frame(width: 84, height: 66)
                            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Open the camera")
                }
                if card.severity == "check", let pid = card.printerId {
                    // A "check needed" card opens its one-screen alert (phone-05): the frame, since when, and the buttons.
                    Button { app.openAlert = AlertOpenRequest(printerId: pid, alertId: card.alertId) } label: { words }
                        .buttonStyle(.plain).accessibilityIdentifier("openFailureAlert")
                } else if let pid = card.printerId {
                    // EVERY OTHER CARD OPENS ITS PRINTER (every alert row opens its detail). A printer that needs you has no printing
                    // card above it, so these words were the only way to its page, and they were not a button: the Ender's heater-fault
                    // page could not be reached from Printers at all (UX sweep). A reel card (AMS damp, reel runs out) opens the Filament
                    // section it is about (wave 3).
                    Button {
                        if let section = NoticeCardRules.opens(card) { app.showPrinter(pid, at: section) } else { app.showPrinter(pid) }
                    } label: { words }
                        .buttonStyle(.plain)
                        .accessibilityHint("Opens \(card.printerName ?? "the printer")")
                        .accessibilityIdentifier("printerCard-\(pid)")
                } else {
                    words
                }
                picture
            }
            buttons(size: .normal)
            endingAndProblem
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(edged)
        .onAppear { onScreen = true }
        .onDisappear { onScreen = false }
        .uiProbe("actionCard-\(card.kind)")
    }

    /// The top of a printer's page: the same words and buttons, without the camera (it is just below).
    private var pageStrip: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 10) {
                if let pid = card.printerId, let section = NoticeCardRules.opens(card) {
                    Button { app.showPrinter(pid, at: section) } label: { words }
                        .buttonStyle(.plain)
                        .accessibilityHint("Opens the \(section.title) section of \(card.printerName ?? "the printer")")
                        .accessibilityIdentifier("stripOpens-\(card.kind)")
                        .uiProbe("stripOpens-\(card.kind)")
                } else if card.severity == "check", let pid = card.printerId {
                    // A "check needed" strip opens its one-screen alert (phone-05), as the full card does. A check about a
                    // printing printer is drawn as this strip under its printing card, and its words had stopped opening
                    // anything, so the frame, since-when and the alert's buttons were out of reach (UX sweep).
                    Button { app.openAlert = AlertOpenRequest(printerId: pid, alertId: card.alertId) } label: { words }
                        .buttonStyle(.plain).accessibilityIdentifier("openFailureAlert")
                } else {
                    words
                }
                picture
            }
            buttons(size: .normal)
            endingAndProblem
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(edged)
        .uiProbe("pageActionCard-\(card.kind)")
    }

    /// A bell row's buttons (the row draws its own words).
    private var bellButtons: some View {
        VStack(alignment: .leading, spacing: 8) {
            buttons(size: .sm)
            endingAndProblem
        }
    }

    /// The picture frozen with the push this card came from (wave 3), beside the words. Nothing when there is none.
    @ViewBuilder private var picture: some View {
        if let url = NoticeCardRules.picture(card) {
            NoticeThumbnail(url: url, label: NoticeCardRules.pictureLabel(printerName: card.printerName), id: card.id,
                            title: card.printerName, place: style == .home ? "home" : "strip")
        }
    }

    private var edged: some View {
        ZStack(alignment: .leading) {
            RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(card.isFault ? Theme.danger : RD.warnMark)
            RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface).padding(.leading, 5)
        }
        .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(card.title).font(.pp(.bold, 15, relativeTo: .headline)).foregroundStyle(Theme.text)
                .fixedSize(horizontal: false, vertical: true)
            if let body = card.body, !body.isEmpty {
                // A card with no button that can act says the real way out: drawn as plainly as the title.
                Text(body).font(.pp(card.printerOnly == true ? .semibold : .regular, 13.5, relativeTo: .subheadline))
                    .foregroundStyle(card.printerOnly == true ? Theme.text : Theme.darkGrey)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func buttons(size: RDButtonStyle.Size) -> some View {
        let drawn = CardAction.drawable(card, printer: printer, beneathPrintingCard: beneathPrintingCard)
        let main = drawn.filter { if case .restartAnyway = $0.1 { return false }; return true }
        let anyway = drawn.first { if case .restartAnyway = $0.1 { return true }; return false }
        if !main.isEmpty {
            // Up to three share one row, as drawn (words shrink a little before they would wrap); four or more stack, so a
            // long label such as "Restart and reheat the bed" is never broken mid-word.
            if main.count <= 3 && size != .sm {
                // Side by side when every label fits whole; otherwise stacked, so no label is cut ("Res..." on the U1's strip).
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        // The first (the hub's main button, "Load filament") keeps its whole label; the others share the rest.
                        ForEach(Array(main.enumerated()), id: \.offset) { i, d in
                            if i == 0 && main.count > 1 {
                                button(d.0, d.1, size: size, wide: false).fixedSize(horizontal: true, vertical: false)
                            } else {
                                button(d.0, d.1, size: size, wide: true)
                            }
                        }
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(Array(main.enumerated()), id: \.offset) { _, d in button(d.0, d.1, size: size, wide: true) }
                    }
                }
            } else if size == .sm {
                FlowRow(spacing: 8) { ForEach(Array(main.enumerated()), id: \.offset) { _, d in button(d.0, d.1, size: size, wide: false) } }
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(main.enumerated()), id: \.offset) { _, d in button(d.0, d.1, size: size, wide: true) }
                }
            }
        }
        if let anyway {
            // phone-22: its own full-width line, saying it asks first. PrinterPilot is a product: it never names a person.
            Button { tap(anyway.0, anyway.1) } label: { Text("\(anyway.0.label)… (asks for your approval first)") }
                .rdButton(.sec, size, wide: true)
                .accessibilityIdentifier("cardButton-restart_anyway")
                .uiProbe("cardButton-restart_anyway")
        }
    }

    private func button(_ b: OverviewCard.Button, _ a: CardAction, size: RDButtonStyle.Size, wide: Bool) -> some View {
        let sending = commands.ending?.isSending == true && commands.trackedAction == a.command?.action
        let kind: RDButtonStyle.Kind = { if case .stop = a { return .stop }; return RDButtonStyle.kind(forHubStyle: b.style) }()
        return Button { tap(b, a) } label: {
            RDLabel(title: sending ? "Sending…" : b.label, icon: nil, spinning: sending,
                    iconColor: kind == .stop ? Theme.dangerStrong : Theme.onMark)
        }
        .rdButton(kind, size, wide: wide && size != .sm)
        .disabled(commands.isBusy && a.command != nil)
        .accessibilityIdentifier("cardButton-\(b.action)")
        .uiProbe("cardButton-\(b.action)")
    }

    private func icon(_ a: CardAction) -> IconName? {
        switch a {
        case .pause: return .pause
        case .resume: return .play
        case .stop: return .stop
        case .loadFilament: return .layers
        case .openCamera: return .camera
        default: return nil
        }
    }

    @ViewBuilder private var endingAndProblem: some View {
        if let words = RunoutLoad.words(runoutLoad) {
            HStack(alignment: .top, spacing: 10) {
                if runoutLoad == .loading { ProgressView().controlSize(.small) }
                else { LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.success) }
                Text(words).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("runoutLoadEnding")
        }
        if let e = commands.ending, !e.isSending {
            SendEndingView(ending: e, onOpenCamera: printer?.cameras.first.map { c in { open(c) } },
                           onAskAgain: { Task { await commands.askAgain() } })
        }
        if let problem {
            Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
        }
    }

    private var errorWords: String {
        let live = printer?.alerts.first { $0.id.value == card.alertId }
        return [card.body, live?.text].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: "\n\n").nonEmpty
            ?? "The printer gave no more detail than this."
    }

    // MARK: Acting

    private func open(_ cam: Printer.Camera) {
        guard let p = printer else { return }
        if let presenter { presenter(CardPresentation(printer: p, what: .camera(cam, atProblem: false))) } else { camera = cam }
    }

    private func tap(_ b: OverviewCard.Button, _ a: CardAction) {
        problem = nil
        let pid = card.printerId ?? ""
        switch a {
        case .pause, .resume:
            Task { await commands.runTracked(a.command!.action) }
        case .stop:
            stopAsk = StopAsk(message: b.confirm)
        case .loadFilament:
            // LOAD MEANS LOAD (maker test): on a one-nozzle printer paused for a run-out, the printer's own LOAD_FILAMENT is sent
            // from the card (allowed unasked in a run-out pause, as the Mac's RunoutLoad), then Resume is offered. Anything else
            // (several heads, no load macro) still opens the Filament section, where each head has its Load.
            Task { await loadForRunout(pid) }
        case .openCamera:
            if let c = printer?.cameras.first { open(c) }
        case .skipObject:
            app.showPrinter(pid, at: .control, openSkip: true)
        case .clearOne(let aid):
            guard let aid else { clearAll(); return }
            // It's fine and Dismiss are answered the same way, and both can be undone from the bell.
            _ = pid
            Task {
                problem = await fine.answer(card: card, alertId: aid, said: b.label, hub: { [weak store] in store?.hub },
                                            after: { [weak store] in await store?.refresh() })
            }
        case .clearAll:
            clearAll()
        case .dealtWith:
            store.markDealtWith(id: pid)
        case .restart, .restartAndReheat:
            // FIRMWARE_RESTART through the hub's own approval card, exactly as the old Needs-you row sent it.
            Task { await commands.run("gcode", args: ["line": .string("FIRMWARE_RESTART")]) }
        case .restartAnyway:
            heaterAsk = true
        case .planResume:
            planResume = true
        case .seeError:
            seeError = true
        case .findAgain:
            settingsFor = printer
        case .checkNotifications:
            notifications = true
        case .killSwitchHelp:
            killHelp = true
        }
    }

    private func loadForRunout(_ pid: String) async {
        guard runoutLoad != .loading else { return }       // a second tap while it loads sends nothing
        guard let p = printer else { app.showPrinter(pid, at: .filament); return }
        guard RunoutLoad.mayOffer(p) else { app.showPrinter(pid, at: .filament); return }
        runoutLoad = .loading
        let catalog = try? await (store.hub ?? hub).commandCatalog(printerId: pid)
        guard let line = RunoutLoad.line(p, catalog: catalog) else { runoutLoad = .ready; app.showPrinter(pid, at: .filament); return }
        await commands.run("gcode", args: ["line": .string(line)])
        if commands.pending != nil { runoutLoad = .ready; return }     // the hub asked first: its card is on screen
        if let r = commands.lastResult, r.request.args["line"] == .string(line), r.error == nil {
            runoutLoad = .loaded
        } else {
            runoutLoad = .ready
            problem = "Not loaded. " + (commands.lastResult?.error ?? "The hub did not answer.")
        }
    }

    private func clearAll() {
        let pid = card.printerId ?? ""
        Task {
            do { try await (store.hub ?? hub).clearAlerts(printerId: pid, scope: .live) }
            catch where !HubError.isCancellation(error) { problem = ClearAlertsWords.failed(error) }
            catch {}
            await store.refresh()
        }
    }
}

private extension String {
    var nonEmpty: String? { isEmpty ? nil : self }
}

/// LOAD FILAMENT IN A RUN-OUT PAUSE, FROM THE CARD (the Mac's `RunoutLoad.tsx`, the same rule). Pure, so tests pin it.
enum RunoutLoad {
    enum Step: Equatable { case ready, loading, loaded }

    /// Worth asking the hub for the printer's commands: paused for a run-out, one nozzle, and it takes typed commands.
    static func mayOffer(_ p: Printer) -> Bool {
        p.state == .paused && (p.pauseReason?.isRunout ?? false) && p.materials.count <= 1 && p.can("gcode_console")
    }

    /// The one line to send, or nil when the app should not send one (then the Filament section opens instead). A printer with
    /// several heads is never offered this: which head to load is not known here, and loading the wrong one is worse.
    static func line(_ p: Printer, catalog: CommandCatalog?) -> String? {
        guard mayOffer(p), let catalog, catalog.commands.contains(where: { $0.name == "LOAD_FILAMENT" }) else { return nil }
        return "LOAD_FILAMENT"
    }

    static func words(_ step: Step) -> String? {
        switch step {
        case .ready: return nil
        case .loading: return "Loading. The printer heats the nozzle and feeds the new filament through."
        case .loaded: return "Loaded. When it comes out of the nozzle clean, press Resume."
        }
    }
}

/// The small "● Live" tag on a camera picture.
struct LiveTag: View {
    let text: String
    var live = true
    var body: some View {
        HStack(spacing: 4) {
            Circle().fill(live ? Color(red: 1, green: 0.3, blue: 0.3) : Color(white: 0.73)).frame(width: 6, height: 6)
            Text(text).font(.pp(.semibold, 10, relativeTo: .caption2)).foregroundStyle(.white).lineLimit(1)
        }
        .padding(.horizontal, 6).padding(.vertical, 2)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Color.black.opacity(0.6)))
    }
}

/// How a tap ended (phone-13): Done (green tick), Refused (red cross, its reason), Can't tell (amber, with Open camera and
/// Ask the printer again), or Not connected.
struct SendEndingView: View {
    let ending: SendEnding
    var onOpenCamera: (() -> Void)?
    let onAskAgain: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            switch ending {
            case .sending:
                EmptyView()
            case .done(let text):
                LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.success)
                Text(text).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(Theme.text)
            case .refused(let title, let reason):
                LineIcon(name: .x, size: 18, stroke: 2.2, color: Theme.danger)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(Theme.text)
                    Text(reason).font(.pp(.medium, 12.5, relativeTo: .caption)).foregroundStyle(Theme.muted)
                }
            case .cantTell(let text):
                LineIcon(name: .alert, size: 18, stroke: 2, color: RD.warnMark)
                VStack(alignment: .leading, spacing: 6) {
                    Text(text).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(Theme.text)
                    Text("Asking again never sends a second command.").font(.pp(.medium, 12.5, relativeTo: .caption))
                        .foregroundStyle(Theme.muted)
                    HStack(spacing: 8) {
                        if let onOpenCamera {
                            Button("Open camera", action: onOpenCamera).rdButton(.sec, .sm).accessibilityIdentifier("endingOpenCamera")
                        }
                        Button("Ask the printer again", action: onAskAgain).rdButton(.primary, .sm)
                            .accessibilityIdentifier("endingAskAgain").uiProbe("endingAskAgain")
                    }
                }
            case .notConnected(let text):
                LineIcon(name: .wifi, size: 18, stroke: 2, color: Theme.muted)
                Text(text).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(Theme.text)
            }
            Spacer(minLength: 0)
        }
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sendEnding")
        .uiProbe("sendEnding")
    }
}

/// phone-22: Restart after a heater fault. The confirm names who approves it and what it covers.
struct HeaterRestartSheet: View {
    let printerName: String
    let onApprove: () -> Void
    let onLeave: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Restart after a heater fault?").font(.ppTitle).foregroundStyle(Theme.text)
            Text("Restarting lets the bed heat again. Look at the printer and its wiring first.")
                .font(.ppBody).foregroundStyle(Theme.darkGrey).fixedSize(horizontal: false, vertical: true).padding(.top, 8)
            VStack(alignment: .leading, spacing: 2) {
                Text("NEEDS THE OWNER’S OK").font(.ppMicro).kerning(0.6).foregroundStyle(Theme.muted)
                Text("You approve this yourself").font(.pp(.semibold, 14.5, relativeTo: .body)).foregroundStyle(Theme.text)
                Text("Covers one restart of the \(VerdictLine.shortName(printerName)), once. The nozzle stays cold. The app will never do this by itself.")
                    .font(.pp(.medium, 12.5, relativeTo: .caption)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
            .padding(.top, 14)
            HStack(spacing: 8) {
                Button("Leave it off", action: onLeave).rdButton(.sec, .big, wide: true).accessibilityIdentifier("heaterLeaveOff")
                Button("Approve one restart", action: onApprove).rdButton(.stop, .big, wide: true).accessibilityIdentifier("heaterApprove")
            }
            .padding(.top, 14)
        }
        .padding(.horizontal, Theme.pad).padding(.top, 22).padding(.bottom, 12)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(Theme.bg)
        .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
        .accessibilityIdentifier("heaterRestartSheet")
        .uiProbe("heaterRestartSheet")
    }
}

/// Lays its children left to right and wraps to a new line when the next one would not fit (the bell's small buttons).
struct FlowRow: Layout {
    var spacing: CGFloat = 8
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxW = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, row: CGFloat = 0, widest: CGFloat = 0
        for v in subviews {
            let s = v.sizeThatFits(.unspecified)
            if x > 0 && x + s.width > maxW { y += row + spacing; x = 0; row = 0 }
            x += s.width + spacing; row = max(row, s.height); widest = max(widest, x - spacing)
        }
        return CGSize(width: min(widest, maxW), height: y + row)
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, row: CGFloat = 0
        for v in subviews {
            let s = v.sizeThatFits(.unspecified)
            if x > bounds.minX && x + s.width > bounds.maxX { y += row + spacing; x = bounds.minX; row = 0 }
            v.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(s))
            x += s.width + spacing; row = max(row, s.height)
        }
    }
}
