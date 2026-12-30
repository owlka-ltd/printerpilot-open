import SwiftUI

// THE PRINTER PAGE IN FOUR FIXED SECTIONS (redesign 14-; phone-02, 03, 03b, 04, 04b, 20, 21, 22): one scroll, Now /
// Control / Filament / More in that order, a jump bar at the top, and Pause / Stop / Light pinned at the bottom while a
// print runs. Every card in it already existed; this file decides only where each one sits.

/// Which section is showing, from where each section's top has scrolled to. Pure, so the jump bar's highlight is testable.
enum SectionScroll {
    /// The last section whose top has reached `line` (points from the top of the scroll view).
    static func current(tops: [PrinterSection: CGFloat], line: CGFloat = 80) -> PrinterSection {
        PrinterSection.allCases.last { (tops[$0] ?? .infinity) <= line } ?? .now
    }
}

struct SectionTopKey: PreferenceKey {
    static let defaultValue: [PrinterSection: CGFloat] = [:]
    static func reduce(value: inout [PrinterSection: CGFloat], nextValue: () -> [PrinterSection: CGFloat]) {
        value.merge(nextValue()) { $1 }
    }
}

/// The status row under the title: the state pill, "● Updated just now" (counted here), and the network.
struct PrinterPageStatusRow: View {
    let printer: Printer
    let store: HubStore
    let route: HubRoute

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                TimelineView(.periodic(from: .now, by: 1)) { ctx in
                    if let p = Self.pill(printer, overview: store.overviewState.overview,
                                         behind: store.overviewState.isBehind(heardAt: heardAt, now: ctx.date)) {
                        RDPill(text: p.text, tone: p.tone).uiProbe("pagePill-\(p.text)")
                    }
                }
                Spacer(minLength: 4)
                Text(PageNetwork.words(route)).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    .accessibilityIdentifier("pageNetwork")
            }
            // ITS OWN FULL-WIDTH LINE: between the pill and the network it read "Not conne…" on a small iPhone.
            FreshDot(read: { [weak store] now in
                store?.overviewState.freshnessWords(heardAt: Freshness.heardAt(
                    printer: store?.printer(id: printer.id), row: store?.overviewState.overview?.row(printer.id)), now: now)
            })
            .frame(maxWidth: .infinity, alignment: .leading)
            .uiProbe("pageFreshness")
        }
        .uiProbe("pageStatusRow")
    }

    private var heardAt: Date? {
        Freshness.heardAt(printer: store.printer(id: printer.id), row: store.overviewState.overview?.row(printer.id))
    }

    /// What the pill says. NEVER A GREEN ONE WHILE THE NEWS IS BEHIND: "On track" beside "Not connecting" is a claim the phone
    /// cannot make, so there is no pill and the line below says it. "Paused", "Needs you" and the hub's own words stay.
    static func pill(_ printer: Printer, overview: HubOverview?, behind: Bool) -> (text: String, tone: RDPill.Tone)? {
        let group = overview?.row(printer.id)?.group
        let hubWords = overview?.cards(for: printer.id).compactMap(\.pill).first { !$0.isEmpty }
        if printer.isOffline { return ("Offline", .grey) }
        // The hub's own words, e.g. "Restarted for you · bed held at 65°C", as on the Mac.
        if let hubWords { return (hubWords, .warn) }
        if group == "needs_you" || printer.state == .error {
            return printer.state == .paused ? ("Paused", .warn) : ("Needs you", .bad)
        }
        if group == "check_needed" { return ("Check needed", .warn) }
        if DoneState.isDone(printer, row: overview?.row(printer.id)) { return ("Done, take it off", .warn) }
        if printer.state == .paused { return ("Paused", .warn) }
        // Home and the Mac say "Check needed" for the same printer; "On track" above a needs-you card contradicted it (H3C camera fault render).
        if printer.state == .printing, overview?.cards(for: printer.id).contains(where: { $0.severity != "info" }) ?? false {
            return ("Check needed", .warn)
        }
        if behind { return nil }
        return (printer.state == .printing ? "On track" : "Ready", .ok)
    }
}

/// The jump bar: four fixed sections, the one in view highlighted; a tap scrolls there.
struct SectionJumpBar: View {
    let current: PrinterSection
    let jump: (PrinterSection) -> Void

    var body: some View {
        HStack(spacing: 6) {
            ForEach(PrinterSection.allCases) { s in
                Button { jump(s) } label: {
                    Text(s.title).font(.pp(.semibold, 13.5, relativeTo: .subheadline))
                        .foregroundStyle(s == current ? Theme.text : Theme.muted)
                        .lineLimit(1).minimumScaleFactor(0.8)
                        .frame(maxWidth: .infinity).padding(.vertical, 8)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(s == current ? Theme.chip : Theme.surface))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("jump-\(s.rawValue)")
                .accessibilityAddTraits(s == current ? .isSelected : [])
            }
        }
        .uiProbe("sectionJumpBar")
    }
}

/// NOW: what needs you here (the hub's cards, or a green "Nothing needs you"), the render and the live camera, what is
/// printing, four numbers, the flagged timeline and Live layers. An idle printer: "Nothing printing" and Print something.
struct NowSection<Camera: View>: View {
    let printer: Printer
    let store: HubStore
    let hub: HubAPI
    let isTabRoot: Bool
    let camera: Camera
    let onOpenCamera: (Printer.Camera) -> Void
    let onPrintSomething: () -> Void

    @EnvironmentObject private var app: AppModel
    @State private var loader: PlaybackLoader?

    private var overviewState: OverviewState { store.overviewState }

    var body: some View {
        VStack(spacing: 12) {
            actionStrip
            if printer.state.isActiveJob, let job = printer.job {
                printCard(job)
                LiveLayersCard(printer: printer, hub: hub)
            } else {
                idleCard
                camera
            }
        }
        .task(id: "\(printer.state.isActiveJob)|\(printer.job?.file ?? "")") { await startTimeline() }
        .onDisappear { loader?.stop() }
    }

    private func startTimeline() async {
        guard printer.state.isActiveJob, printer.cameras.first != nil, let hub = app.hub else { loader?.stop(); return }
        let l = PlaybackLoader(hub: hub, hubProvider: { [weak app] in app?.hub }, printerId: printer.id, maxFrames: CardTimeline.maxFrames)
        loader?.stop()
        loader = l
        await l.load()
    }

    /// The printer's hub cards. From an older hub (no overview) the app's own Needs-you row, as before.
    @ViewBuilder private var actionStrip: some View {
        if overviewState.unsupported || overviewState.overview == nil {
            PrinterPageNeedsYou(printerId: printer.id, hub: hub, store: store)
        } else {
            let cards = (overviewState.overview?.cards(for: printer.id) ?? []).filter {
                !FineUndo.shared.isPending($0.id) && !($0.buttons.contains { $0.action == "dealt_with" } && store.dealtWith.contains(printer.id))
            }
            if cards.isEmpty {
                HStack(spacing: 12) {
                    ZStack {
                        Circle().fill(Theme.success).frame(width: 26, height: 26)
                        LineIcon(name: .check, size: 15, stroke: 3, color: .white)
                    }
                    Text("Nothing needs you on this printer").font(.pp(.medium, 14, relativeTo: .body)).foregroundStyle(Theme.text)
                    Spacer(minLength: 0)
                }
                .padding(.vertical, 10).padding(.horizontal, 14)
                .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(RD.okWash))
                .accessibilityIdentifier("nothingNeedsYou")
                .uiProbe("nothingNeedsYou")
            } else {
                ForEach(cards) { c in
                    ActionCardView(card: c, style: .page, store: store, hub: hub,
                                   // The pinned bar at the bottom of this page already has the print's Resume / Stop.
                                   beneathPrintingCard: printer.state.isActiveJob,
                                   hubReachable: { [weak store] in !(store?.overviewState.hubUnreachable(now: Date(), staleAfter: 30) ?? false) })
                }
            }
        }
    }

    private func printCard(_ job: Printer.Job) -> some View {
        let name = PrintName.of(job)
        let figures = PrintFigures.finish(job)
        return Card {
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .top, spacing: 10) {
                    Button { app.arrivalsOpenPrint(PrintRenderRequest(printerId: printer.id, file: job.file)) } label: {
                        FilePicture(request: .currentJob(printerId: printer.id, file: job.file, startedAt: job.startedAt, large: true),
                                    width: 112, height: 118, corner: 14, opens: false)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Model being printed. See this print")
                    if let cam = printer.cameras.first {
                        Button { onOpenCamera(cam) } label: {
                            CardCamera(camera: cam, isActive: true, recorded: loader.flatMap { CardTimeline.recordedFrame($0) })
                                .frame(height: 118).frame(maxWidth: .infinity)
                                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                                .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))   // tap area = the visible tile (the still overflows it)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("nowCamera")
                    }
                }
                Text(name.title).font(.ppHeadline).foregroundStyle(Theme.text).padding(.top, 12).lineLimit(2)
                Text(detailLine(job, name.detail)).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                HStack(alignment: .top, spacing: 0) {
                    RDStat(value: Format.percent(job.progress), label: PrintCardStage.words(job, state: printer.state) ?? "done")
                    Spacer(minLength: 6)
                    RDStat(value: LayerWords.short(job) ?? "–", label: "layer")
                    Spacer(minLength: 6)
                    RDStat(value: figures.left, label: figures.unknown ? "working it out" : "left")
                    if let column = PrintFigures.columns(figures, greyed: false).column {
                        Spacer(minLength: 6)
                        RDStat(value: column.value, label: column.label)
                    }
                }
                .padding(.top, 12)
                if let line = PrintFigures.columns(figures, greyed: false).line {
                    RDFinishLine(words: line).padding(.top, 8)
                        .accessibilityIdentifier("pageFinishLine")
                }
                pageNotes(job)
                Text("TIMELINE · DRAG TO REWIND THE CAMERA").font(.ppMicro).kerning(0.6).foregroundStyle(Theme.muted).padding(.top, 12)
                timeline(job)
            }
        }
        .uiProbe("nowPrintCard")
    }

    /// How long it has been paused and what is hot, the hub's reason, and the next planned pause (a colour change). From the
    /// hub's job; nothing here guesses.
    @ViewBuilder private func pageNotes(_ job: Printer.Job) -> some View {
        let held = PauseWords.line(printer, now: Date(), skew: store.overviewState.skew)
        let reason = PauseWords.reasonNotRepeated(job.paused, cardTexts: (store.overviewState.overview?.cards(for: printer.id) ?? []).flatMap { [$0.title, $0.body] })
        let next = printer.state == .printing ? NextPauseWords.line(job.nextPause) : nil
        if held != nil || next != nil {
            VStack(alignment: .leading, spacing: 3) {
                if let held {
                    Text(held).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(RD.warnInk)
                    if let reason { Text(reason).font(.ppCaption).foregroundStyle(Theme.muted) }
                }
                if let next {
                    Text(next).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("pageNextPause")
                }
            }
            .padding(.top, 10)
        }
    }

    private func detailLine(_ job: Printer.Job, _ detail: String?) -> String {
        let m = PrintSubtitle.material(printer) ?? ""
        let started = job.startedAt.map { "started \(Format.clock($0))" }
        return [m.isEmpty ? nil : m, detail, started].compactMap { $0 }.joined(separator: " · ")
    }

    /// The flagged timeline (phone-02): ticks from the camera's recording, start and finish under it, the newest flag's words.
    private func timeline(_ job: Printer.Job) -> some View {
        FlagTimeline(job: job, loader: loader.flatMap { CardTimeline.showsTimeline($0) ? $0 : nil }, labels: true)
            .padding(.top, 6)
            .accessibilityIdentifier("nowTimeline")
    }

    private var idleCard: some View {
        Card {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(printer.isOffline ? "Not reachable" : "Nothing printing").font(.ppHeadline).foregroundStyle(Theme.text)
                    if DoneState.isDone(printer, row: overviewState.overview?.row(printer.id)) {
                        Text(DoneState.line(printer)).font(.ppCaptionSemi).foregroundStyle(RD.okInk)
                        Text(DoneState.instruction).font(.ppCaption).foregroundStyle(Theme.muted)
                        PlateClearedButton(printerId: printer.id, hub: hub, store: store).padding(.top, 6)
                    } else if let last = printer.lastPrintLine() {
                        Text(last).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                Spacer(minLength: 6)
                if !printer.isOffline {
                    Button("Print something", action: onPrintSomething).rdButton(.primary, .sm)
                        .accessibilityIdentifier("pagePrintSomething")
                }
            }
        }
        .uiProbe("nowIdle")
    }
}

/// CONTROL: speed, flow, Z offset, temperatures, fans, skip an object; move / home / extrude only when idle. While printing
/// those are LOCKED behind one row whose Unlock lets ONE chosen command through ONCE (phone-21).
struct ControlSection: View {
    let printer: Printer
    let store: HubStore
    let hub: HubAPI
    let zOffsetSave: String?
    let openSkip: () -> Void

    @StateObject private var commands: PrinterCommandModel
    @State private var tempEditor: TempTarget?
    @State private var unlock = UnlockOnce()
    @State private var choosing = false
    /// The Stop confirm being shown, held as ONE value: a getter that built a new `StopAsk` (a new id) on every render
    /// re-presented the confirm whenever the view redrew, and "Keep printing" could leave it on screen (UX sweep).
    @State private var stopAsk: ActionCardView.StopAsk?
    @State private var estopAsk: EmergencyStop.Ask?

    init(printer: Printer, store: HubStore, hub: HubAPI, zOffsetSave: String?, openSkip: @escaping () -> Void) {
        self.printer = printer
        self.store = store
        self.hub = hub
        self.zOffsetSave = zOffsetSave
        self.openSkip = openSkip
        let id = printer.id
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) }))
    }

    private var run: CommandRunner { { action, args in Task { await commands.run(action, args: args) } } }
    private var locked: Bool { printer.state.isActiveJob }

    var body: some View {
        VStack(spacing: 12) {
            if let banner = commands.banner { CommandBannerView(banner: banner) }
            if printer.tier == .watch {
                Card { Text("This printer is paired for status and camera only, so there are no controls.").font(.ppBody).foregroundStyle(Theme.muted) }
                    .accessibilityIdentifier("watchOnlyNote")
                    .uiProbe("watchOnlyNote")
            } else {
                // Pause / Stop / Light are pinned at the foot of the page while a print runs (phone-02/03). THE EMERGENCY STOP
                // OPENS THE SECTION while printing (maker test: it was the last row, below the speed, flow, Z offset, heat and
                // fan sliders, so reaching it meant scrolling past them). Still two taps: this button, then the instant confirm.
                // Never a card.
                if !printer.state.isActiveJob {
                    PrintControlsCard(printer: printer, run: run, confirmStop: { stopAsk = .init(message: nil) },
                                      confirmEmergency: { estopAsk = EmergencyStop.Ask() })
                        .rdConfirm($estopAsk) { _ in estopDialog }
                } else if ControlLogic.emergencyFirst(printer) {
                    emergencyRow
                }
                TuningCard(printer: printer, run: run)
                ZOffsetCard(printer: printer, run: run, saveCommand: zOffsetSave)
                HeatCard(printer: printer, run: run) { heater, tool, title, current, max in
                    tempEditor = TempTarget(heater: heater, tool: tool, title: title, current: current, max: max,
                                            printing: printer.state.isActiveJob)
                }
                // ON THE CARD THAT OPENS IT, not stacked with the section's other sheets: the third `.sheet` on one view never
                // presented, so tapping Nozzle or Bed did nothing at all (UX sweep).
                .sheet(item: $tempEditor) { t in
                    TemperatureSheet(target: t) { value in
                        var args: [String: JSONValue] = ["heater": .string(t.heater), "target": .number(value)]
                        if let tool = t.tool { args["tool"] = .string(tool) }
                        Task { await commands.run("temp", args: args) }
                    }
                    .presentationDetents([.height(380)])
                }
                FansCard(printer: printer, run: run)
                if !printer.state.isActiveJob { LightCard(printer: printer, run: run) }
                if ControlLogic.offersSkip(printer) { skipRow }
                else if let why = ControlLogic.skipUnavailableReason(printer) { skipUnavailableRow(why) }
                if locked {
                    if ControlLogic.hasLockedCommands(printer) { lockRow }
                } else {
                    MovementCard(printer: printer, run: run)
                    ExtrusionCard(printer: printer, run: run)
                    CalibrationCard(printer: printer, run: run)
                }
            }
        }
        .disabled(commands.isBusy)
        .task(id: unlock.unlocked) {
            // Re-locks on its own after 15 minutes unused.
            guard let at = unlock.unlockedAt else { return }
            let left = UnlockOnce.window - Date().timeIntervalSince(at)
            if left > 0 { try? await Task.sleep(nanoseconds: UInt64(left * 1_000_000_000)) }
            if !Task.isCancelled { unlock.expireIfDue(now: Date()) }
        }
        .sheet(item: $commands.pending) { approval in
            ApprovalCardView(approval: approval, printerName: printer.name,
                             onApprove: { Task { await commands.approve() } }, onDecline: { commands.decline() })
                .presentationDetents([.fraction(0.82), .large])
        }
        .rdConfirm($stopAsk) { _ in
            RDConfirmDialog(title: "Stop this print?", message: Text(StopWords.body(printer)), note: StopWords.notSure(printer),
                            confirmTitle: "Stop print", confirmIcon: .stop, cancelTitle: "Keep printing",
                            onConfirm: { stopAsk = nil; Task { await commands.runConfirmed("stop") } },
                            onCancel: { stopAsk = nil })
        }
    }

    private var emergencyRow: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Emergency stop").font(.ppHeadline).foregroundStyle(Theme.text)
                Text("Always asks you first. Afterwards the printer needs a restart.").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            Spacer(minLength: 6)
            Button { estopAsk = EmergencyStop.Ask() } label: { RDLabel(title: "Stop now", icon: .bolt, iconColor: Theme.dangerStrong) }
                .rdButton(.stop, .sm).accessibilityIdentifier("emergencyStop").uiProbe("emergencyStop")
        }
        .padding(Theme.pad)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .rdConfirm($estopAsk) { _ in estopDialog }
    }

    /// Emergency stop's question (EmergencyStop): the second tap sends M112 at once; Cancel sends nothing.
    private var estopDialog: RDConfirmDialog {
        EmergencyStop.dialog(printer.name,
                             onConfirm: { estopAsk = nil; Task { await commands.emergencyStop() } },
                             onCancel: { estopAsk = nil })
    }

    private func skipUnavailableRow(_ why: String) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 2) {
                Text("Skip an object").font(.ppHeadline).foregroundStyle(Theme.text)
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("skipUnavailable")
    }

    private var skipRow: some View {
        Card {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Skip an object").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(ControlLogic.skipLine(printer)).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 6)
                Button("Choose", action: openSkip).rdButton(.sec, .sm).accessibilityIdentifier("chooseSkip")
            }
        }
        .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
        .accessibilityIdentifier("liveSkipObjects")
        .uiProbe("liveSkipObjects")
    }

    @ViewBuilder private var lockRow: some View {
        if let c = unlock.unlocked, unlock.allows(c, now: Date()) {
            HStack(spacing: 10) {
                LineIcon(name: .lock, size: 18, stroke: 1.9, color: RD.warnInk)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Unlocked once: \(c.title)").font(.pp(.semibold, 13, relativeTo: .subheadline)).foregroundStyle(Theme.text)
                    Text("Locks again after it is sent, or in 15 minutes.").font(.ppCaption).foregroundStyle(Theme.darkGrey)
                }
                Spacer(minLength: 4)
                Button("Send it") { sendUnlocked(c) }.rdButton(.primary, .sm).accessibilityIdentifier("sendUnlocked")
                Button("Lock") { unlock.relock() }.rdButton(.sec, .sm).accessibilityIdentifier("relock")
            }
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(RD.warnWash))
            .uiProbe("unlockedRow")
        } else {
            HStack(spacing: 10) {
                LineIcon(name: .lock, size: 20, stroke: 1.9, color: Theme.darkGrey)
                (Text("Move, home, extrude: locked.").font(.pp(.semibold, 13, relativeTo: .subheadline))
                 + Text(" Unlock lets one command through, once.").font(.pp(.regular, 13, relativeTo: .subheadline)))
                    .foregroundStyle(Theme.darkGrey).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Button("Unlock one") { choosing = true }.rdButton(.sec, .sm).accessibilityIdentifier("unlockOne")
            }
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(RD.lockWash))
            .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
            .accessibilityIdentifier("lockRow")
            // On the row that opens it (see the temperature sheet above).
            .sheet(isPresented: $choosing) {
                UnlockSheet(printerName: printer.name, offered: ControlLogic.unlockable(printer)) { c in
                    unlock.unlock(c, at: Date())
                    choosing = false
                } onCancel: { choosing = false }
                .presentationDetents([.height(640), .large])
            }
            .uiProbe("lockRow")
        }
    }

    /// The one pass: consumed here, so it locks again whatever the hub answers. The command still goes the ordinary way
    /// (`PrinterCommandModel.run`), which may show the hub's own approval card.
    private func sendUnlocked(_ c: UnlockOnce.Command) {
        guard unlock.consume(c, now: Date()) else { return }
        let r = c.request
        Task { await commands.run(r.action, args: r.args) }
    }
}

/// The Control section's rules, pure.
enum ControlLogic {
    /// While a print runs, the emergency stop is the FIRST row of Control (a Bambu has no M112 route, so it has none).
    static func emergencyFirst(_ p: Printer) -> Bool { p.state.isActiveJob && p.tier != .watch && p.can("stop") && p.family != .bambu }
    /// Skip an object is offered while printing on a printer that can skip. A Klipper printer reports its labelled objects on
    /// the job (`job.objects`, from `exclude_object`), so there it is offered only when the file names some: a file with none
    /// cannot skip. A BAMBU NEVER REPORTS `job.objects` (the hub reads its plate from the kept copy of the file, on the plate
    /// map itself), so there a missing count means "not known here", not "none": the row is offered and the plate map says what
    /// it found. Requiring the count everywhere hid Skip on every Bambu.
    ///
    /// THE HUB'S `job.skip` IS THE ONE ANSWER when it sends one: `{available, reason}`, with Bambu-correct reasons. This phone,
    /// the printer page and the live controls all read it here. A hub that predates it sends none, and the rule above applies
    /// unchanged.
    static func offersSkip(_ p: Printer) -> Bool {
        guard LiveControlsLogic.canSkipBase(p) else { return false }
        if let rule = p.job?.skip { return rule.available }
        if let o = p.job?.objects { return o.total > 0 }
        return p.family != .moonraker
    }

    /// WHY SKIPPING IS NOT OFFERED, in the hub's words, while a print runs and the hub says it cannot ("This print was started
    /// from the printer's own screen, so the printer did not send its object list"). Nil when it is offered, when the hub gave
    /// no reason, or when nothing is printing. Replaces the Klipper-only wording a Bambu used to be shown.
    static func skipUnavailableReason(_ p: Printer) -> String? {
        guard p.state.isActiveJob, !p.isOffline, let rule = p.job?.skip, !rule.available,
              let r = rule.reason, !r.isEmpty else { return nil }
        return r
    }

    static func skipLine(_ p: Printer) -> String {
        guard let o = p.job?.objects, o.total > 0 else { return "Pick it on a plate map" }
        return "\(o.total - o.skipped) on the plate · pick it on a plate map"
    }

    /// What Unlock can let through on this printer: only commands it can actually take.
    static func unlockable(_ p: Printer) -> [UnlockOnce.Command] {
        UnlockOnce.Command.allCases.filter { c in
            switch c {
            case .homeAll, .raiseHead: return p.can("jog")
            case .extrude: return p.can("extrude")
            case .restart: return p.can("gcode_console") && p.family == .moonraker
            }
        }
    }

    static func hasLockedCommands(_ p: Printer) -> Bool { !unlockable(p).isEmpty }
}

/// phone-21: pick the ONE command to let through.
struct UnlockSheet: View {
    let printerName: String
    let offered: [UnlockOnce.Command]
    let onUnlock: (UnlockOnce.Command) -> Void
    let onCancel: () -> Void
    @State private var picked: UnlockOnce.Command?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Unlock one command").font(.ppTitle).foregroundStyle(Theme.text)
            Text("\(printerName) is printing. Pick the one thing to let through.").font(.ppCaption).foregroundStyle(Theme.muted)
                .padding(.top, 2)
            VStack(spacing: 0) {
                ForEach(Array(offered.enumerated()), id: \.element) { i, c in
                    Button { picked = c } label: {
                        HStack(spacing: 14) {
                            ZStack {
                                Circle().stroke(picked == c ? Theme.markStrong : Theme.border, lineWidth: 2).frame(width: 22, height: 22)
                                if picked == c { Circle().fill(Theme.markStrong).frame(width: 12, height: 12) }
                            }
                            VStack(alignment: .leading, spacing: 1) {
                                Text(c.title).font(.pp(.semibold, 14.5, relativeTo: .body)).foregroundStyle(Theme.text)
                                Text(c.risk).font(.pp(.medium, 12.5, relativeTo: .caption)).foregroundStyle(Theme.muted)
                            }
                            Spacer(minLength: 0)
                        }
                        .padding(.vertical, 12).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("unlockPick-\(c.rawValue)")
                    if i < offered.count - 1 { Divider().overlay(Theme.border) }
                }
            }
            .padding(.horizontal, 14)
            .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
            .padding(.top, 12)
            if let c = picked {
                (Text(UnlockOnce.promise(c)).bold() + Text(" It locks again straight after, or in 15 minutes if you do not use it."))
                    .font(.pp(.regular, 13, relativeTo: .subheadline)).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 10).padding(.horizontal, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(RD.warnWash))
                    .padding(.top, 10)
            }
            HStack(spacing: 8) {
                Button("Cancel", action: onCancel).rdButton(.sec, .big, wide: true)
                Button { if let picked { onUnlock(picked) } } label: { RDLabel(title: "Unlock this once", icon: .lock) }
                    .rdButton(.primary, .big, wide: true).disabled(picked == nil)
                    .accessibilityIdentifier("unlockThisOnce")
            }
            .padding(.top, 14)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, Theme.pad).padding(.top, 22)
        .background(Theme.bg)
        .uiProbe("unlockSheet")
    }
}

/// FILAMENT: each slot's colour, material, how much is left, and Load / Retract where this printer can take them. Load is
/// open during a run-out pause.
struct FilamentSection<Reels: View>: View {
    let printer: Printer
    let store: HubStore
    let hub: HubAPI
    let catalog: CommandCatalog?
    let reels: Reels

    @StateObject private var commands: PrinterCommandModel
    /// Wave 3 (a): a colour tapped and not yet confirmed by the printer's own report, per slot.
    @StateObject private var colours = SlotColourModel()
    @State private var colouring: Printer.Material?
    /// True from the moment he taps "Do it" until the card has gone, so its dismissal is not read as a swipe-away.
    @State private var approvingColour = false
    /// The hub's reels for this printer (`GET /v1/printers/{id}/filament`). Where it says a colour is saved in PrinterPilot, the
    /// colour sheet saves there instead of sending the printer a command (wave 3 (a), SV08 Max).
    private let filament: PrinterFilament?
    /// Read the reels again after a hub colour save, so the row shows the colour the hub now holds.
    private let onFilamentChanged: () async -> Void

    init(printer: Printer, store: HubStore, hub: HubAPI, catalog: CommandCatalog?, filament: PrinterFilament? = nil,
         onFilamentChanged: @escaping () async -> Void = {}, @ViewBuilder reels: () -> Reels) {
        self.filament = filament
        self.onFilamentChanged = onFilamentChanged
        self.printer = printer
        self.store = store
        self.hub = hub
        self.catalog = catalog
        self.reels = reels()
        let id = printer.id
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) }))
    }

    var body: some View {
        VStack(spacing: 12) {
            if let banner = commands.banner { CommandBannerView(banner: banner) }
            if !printer.materials.isEmpty {
                // An AMS with no row of its own to sit above (its slots not named) still gets its line, first.
                ForEach(FilamentLogic.orphanAms(printer), id: \.unit) { u in amsHeader(u) }
                Card {
                    VStack(spacing: 0) {
                        ForEach(Array(printer.materials.enumerated()), id: \.element.id) { i, m in
                            if let u = FilamentLogic.amsStarting(at: m, in: printer) { amsHeader(u).padding(.top, i == 0 ? 0 : 6) }
                            slotRow(m)
                            if i < printer.materials.count - 1 { Divider().overlay(Theme.border).padding(.vertical, 2) }
                        }
                    }
                }
                .uiProbe("filamentSlots")
                if let note = FilamentLogic.footnote(printer) {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 4)
                }
                if let note = FilamentLogic.amsLiteNote(printer) {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 4).accessibilityIdentifier("amsLiteNote")
                }
            }
            if printer.materials.isEmpty, let sole = FilamentLogic.soleNozzle(printer, catalog: catalog) {
                // A printer that reports no slots (a plain Klipper SV08) still has its own load / unload macros, and its
                // run-out card sends the user here to load: so it gets one row for its one nozzle, under the same locks.
                Card { slotRow(sole, sole: true) }
            }
            if !printer.tools.isEmpty { PrintToolsCard(printer: printer) }
            reels
        }
        .sheet(item: $commands.pending, onDismiss: {
            // Swiped down: neither button fired. Whatever colour was waiting on that card goes back, with no error.
            if !approvingColour { colours.cancelUnsent() }
            approvingColour = false
        }) { approval in
            ApprovalCardView(approval: approval, printerName: printer.name,
                             onApprove: {
                                 approvingColour = true
                                 Task {
                                     let before = commands.lastResult?.id
                                     await commands.approve()
                                     settleColourSends(before: before)
                                 }
                             },
                             onDecline: {
                                 commands.decline()
                                 // A colour he declined goes back to the old one, with no failure shown.
                                 colours.cancelUnsent()
                             })
                .presentationDetents([.fraction(0.82), .large])
        }
        .sheet(item: $colouring) { m in
            SlotColourSheet(title: SlotColourLogic.sheetTitle(printer, m), nowLine: SlotColourLogic.nowLine(m),
                            currentHex: colours.tracker.shownHex(for: m),
                            others: SlotColourPalette.loadedElsewhere(printers: store.printers, current: printer, excluding: m.id),
                            note: SlotColourLogic.hubSave(filament, printer: printer, material: m)?.note,
                            onPick: { hex in chooseColour(m, hex: hex) })
                .presentationDetents([.large])
        }
        .onChange(of: printer.materials) { _, now in colours.observe(now) }
    }

    // MARK: Colour sends (wave 3 (a))

    /// The row shows the new colour AT ONCE ("Saving…"); the send follows. The printer's next report is the only confirmation.
    private func chooseColour(_ m: Printer.Material, hex: String) {
        guard let send = SlotColourLogic.request(m, hub: SlotColourLogic.hubSave(filament, printer: printer, material: m), hex: hex) else { return }
        colours.begin(slot: m.id, hex: hex, old: m.colourHex)
        switch send {
        case .printerCommand(let args):
            Task {
                let before = commands.lastResult?.id
                await commands.run("slot_colour", args: args)
                settleColourSends(before: before)
            }
        case .hubSave(let slot, let hex):
            // The hub keeps this colour: its answer IS the proof, so there is no ten-second wait for the printer and no confirm card.
            Task {
                if let refusal = await SlotColourLogic.saveOnHub(hub, printerId: printer.id, slot: slot, hex: hex) {
                    colours.fail(slot: m.id, message: refusal)
                } else {
                    await onFilamentChanged()
                    colours.cancel(slot: m.id)
                }
            }
        }
    }

    /// After a send or an approval: a refusal ends the saving with the hub's own sentence; a confirm card still on screen waits
    /// (no clock runs while he reads it); otherwise the printer has 10 seconds to say it took.
    private func settleColourSends(before: UUID?) {
        let unsent = colours.tracker.saving.filter { $0.value.sentAt == nil }.map(\.key)
        guard !unsent.isEmpty, commands.pending == nil else { return }
        let refusal = commands.lastResult.flatMap { r -> String? in
            (r.id != before && r.request.action == "slot_colour") ? r.error : nil
        }
        for slot in unsent {
            if let refusal { colours.fail(slot: slot, message: refusal) } else { colours.sent(slot: slot) }
        }
    }

    private func amsHeader(_ u: Printer.AmsUnit) -> some View {
        Group {
            if let line = FilamentLogic.amsLine(u, in: printer) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(line.text).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                        if line.damp { Text("damp").font(.ppCaptionSemi).foregroundStyle(RD.warnInk) }
                    }
                    if let d = line.drying { Text(d).font(.ppCaption).foregroundStyle(Theme.muted) }
                    if let n = line.note { Text(n).font(.ppMicro).foregroundStyle(Theme.muted) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 4)
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("amsLine-\(u.unit)")
            }
        }
    }

    private func slotRow(_ row: Printer.Material, sole: Bool = false) -> some View {
        // A colour the hub keeps (the SV08 Max stores none): the dot is the hub's reel colour and the row may be tapped.
        let hubSave = SlotColourLogic.hubSave(filament, printer: printer, material: row)
        var m = row
        if let hubSave { m.colourHex = hubSave.hex ?? m.colourHex }
        let lines = FilamentLogic.lines(printer, slot: m, catalog: catalog)
        let offer = (sole && hubSave == nil) ? SlotColourLogic.Offer.none : SlotColourLogic.offer(printer, m, hub: hubSave)
        let saving = colours.tracker.isSaving(m.id)
        let dot = ReelDot(hex: colours.tracker.shownHex(for: m) ?? Theme.unknownFilamentHex, typedIn: m.colourIsTypedIn)
            .frame(width: 42, height: 42)
            .overlay(Circle().stroke(.white, lineWidth: 3))
            .overlay(Circle().stroke(Theme.border, lineWidth: 1).padding(-1))
            .overlay { if saving { ProgressView().controlSize(.small).tint(.white) } }
        return HStack(spacing: 14) {
            if offer == .button {
                // The whole left 56 pt square is the tap target.
                Button { colouring = m } label: { dot.frame(width: 56, height: 56).contentShape(Rectangle()) }
                    .buttonStyle(.plain)
                    .accessibilityLabel(SlotColourLogic.accessibility(printer, m, offer: offer))
                    .accessibilityIdentifier("slotColourDot-\(m.id)")
            } else {
                dot.accessibilityLabel(SlotColourLogic.accessibility(printer, m, offer: offer))
            }
            VStack(alignment: .leading, spacing: 6) {
                Text(sole ? "Filament" : FilamentLogic.title(printer, m)).font(.ppHeadline).foregroundStyle(Theme.text).lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                if sole {
                    Text(FilamentLogic.soleNote(printer)).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let pct = m.shownRemainingPct {
                    HStack(spacing: 8) {
                        ThinProgress(progress: pct / 100, tint: Color(hex: m.colourHex ?? Theme.unknownFilamentHex)).frame(height: 6)
                        Text("\(Int(pct))% left").font(.ppCaption).foregroundStyle(Theme.muted).fixedSize()
                    }
                }
                if let run = FilamentLogic.runsOutLine(m) {
                    Text(run).font(.ppCaption).foregroundStyle(RD.warnInk).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("runsOut-\(m.id)")
                }
                if saving {
                    Text("Saving…").font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("colourSaving-\(m.id)")
                } else if let f = colours.tracker.failed[m.id] {
                    Text(f.message).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("colourFailed-\(m.id)")
                    Button("Try again") { chooseColour(m, hex: f.hex) }.rdButton(.sec, .sm)
                        .accessibilityIdentifier("colourTryAgain-\(m.id)")
                }
                if m.colourIsTypedIn {
                    Text("Colour typed in, not read from the reel").font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("colourTypedIn-\(m.id)")
                }
                if case .reason(let why) = offer {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("colourWhyNot-\(m.id)")
                }
                if !sole {
                    let chip = FilamentLogic.chip(printer, m)
                    RDPill(text: chip.text, tone: chip.tone, dot: false)
                }
            }
            Spacer(minLength: 4)
            if lines.load != nil || lines.retract != nil {
                VStack(spacing: 8) {
                    if let l = lines.load {
                        Button("Load") { Task { await commands.run("gcode", args: ["line": .string(l)]) } }
                            .rdButton(.sec, .sm).disabled(!FilamentLogic.canLoad(printer, m))
                            .opacity(FilamentLogic.canLoad(printer, m) ? 1 : 0.45)
                            .accessibilityIdentifier("slotLoad-\(m.id)")
                    }
                    if let r = lines.retract {
                        Button("Retract") { Task { await commands.run("gcode", args: ["line": .string(r)]) } }
                            .rdButton(.sec, .sm).disabled(!FilamentLogic.canRetract(printer, m))
                            .opacity(FilamentLogic.canRetract(printer, m) ? 1 : 0.45)
                            .accessibilityIdentifier("slotRetract-\(m.id)")
                    }
                }
            }
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("slot-\(m.id)")
    }
}

/// The Filament section's rules, pure.
enum FilamentLogic {
    static func title(_ p: Printer, _ m: Printer.Material) -> String {
        let place = m.label ?? (p.materials.count > 1 ? "Slot \((Int(m.slot.value) ?? 0) + 1)" : "Loaded")
        let what = [m.name, m.type].compactMap { $0 }.first { !$0.isEmpty }
        return "\(place) · \(what ?? "Empty")"
    }

    static func chip(_ p: Printer, _ m: Printer.Material) -> (text: String, tone: RDPill.Tone) {
        if m.active && p.state.isActiveJob { return ("Printing from this", .blue) }
        if m.unverified == true { return ("Not confirmed yet", .grey) }
        if m.type == nil && m.name == nil { return ("Nothing loaded", .grey) }
        if let pct = m.shownRemainingPct, pct < 15 { return ("Low", .grey) }
        return ("Loaded", .grey)
    }

    /// The printer's own load / unload commands for one slot, only when it has them (never a button that refuses).
    static func lines(_ p: Printer, slot m: Printer.Material, catalog: CommandCatalog?) -> (load: String?, retract: String?) {
        guard p.can("gcode_console"), let catalog else { return (nil, nil) }
        let names = Set(catalog.commands.map(\.name))
        let tool = m.tool.map { " TOOL=\($0)" } ?? ""
        return (names.contains("LOAD_FILAMENT") ? "LOAD_FILAMENT\(tool)" : nil,
                names.contains("UNLOAD_FILAMENT") ? "UNLOAD_FILAMENT\(tool)" : nil)
    }

    /// The one nozzle of a printer that reports no slots, when it has its own load or unload macro: treated as the slot
    /// in use, so it locks mid-print and opens in a run-out pause like any other.
    static func soleNozzle(_ p: Printer, catalog: CommandCatalog?) -> Printer.Material? {
        let m = Printer.Material(slot: FlexString("nozzle"), tool: nil, colourHex: nil, type: nil, name: nil,
                                 remainingPct: nil, active: true)
        let l = lines(p, slot: m, catalog: catalog)
        return (l.load != nil || l.retract != nil) ? m : nil
    }

    static func soleNote(_ p: Printer) -> String {
        if p.state == .paused && (p.pauseReason?.isRunout ?? false) { return "Paused for a run-out: load more, then resume." }
        if p.state.isActiveJob { return "Load and Retract unlock when the print ends." }
        return "Uses the printer's own load and unload commands."
    }

    /// The slot in use waits while printing; every slot is open during a run-out pause (decision 1a) and when idle.
    static func canLoad(_ p: Printer, _ m: Printer.Material) -> Bool {
        if p.isOffline { return false }
        if p.state == .paused && (p.pauseReason?.isRunout ?? false) { return true }
        if p.state.isActiveJob { return !m.active }
        return true
    }

    static func canRetract(_ p: Printer, _ m: Printer.Material) -> Bool {
        if p.isOffline { return false }
        if p.state.isActiveJob { return !m.active }
        return true
    }

    // MARK: AMS humidity (wave 3 (b)) and the run-out line (wave 3 (d))

    struct AmsLine: Equatable {
        var text: String
        var damp: Bool
        var drying: String?
        var note: String?
    }

    /// Materials that sensitive: Bambu's guidance, ASSUMED rather than measured (spec (b)). The hub's own `damp` wins when it sends one.
    private static func dampLimit(_ type: String?) -> Int {
        let t = (type ?? "").uppercased()
        let sensitive = ["TPU", "PA", "PVA", "PET-CF"].contains { t == $0 || t.hasPrefix($0 + "-") } || t.contains("-CF") || t.contains("-GF")
        return sensitive ? 25 : 40
    }

    /// The materials sitting in one AMS, by the printer's own slot names ("AMS 1, slot 3").
    static func materials(of u: Printer.AmsUnit, in p: Printer) -> [Printer.Material] {
        p.materials.filter { m in !u.label.isEmpty && (m.label ?? "").hasPrefix(u.label + ",") }
    }

    /// "AMS 1 · 38% humidity · 27°C", or "AMS 1 · 38% / 41% (two zones)". Nil for an AMS with no sensor (the AMS lite) or no reading:
    /// nothing is drawn for it, not even "not available".
    static func amsLine(_ u: Printer.AmsUnit, in p: Printer) -> AmsLine? {
        if u.sensor == false || u.kind == "ams_lite" { return nil }
        let name = u.label.isEmpty ? "AMS \(u.unit)" : u.label
        let zones = (u.zones ?? []).compactMap(\.humidityPct)
        var text: String
        var worst: Int
        if (u.zones ?? []).count == 2, zones.count == 2 {
            text = "\(name) · \(zones[0])% / \(zones[1])% (two zones)"
            worst = zones.max() ?? 0
        } else if let h = u.humidityPct ?? zones.max() {
            text = "\(name) · \(h)% humidity"
            if let t = u.tempC { text += " · \(Int(t.rounded()))°C" }
            worst = h
        } else { return nil }
        let loaded = materials(of: u, in: p)
        let limit = loaded.map { dampLimit($0.type) }.min() ?? 40
        var line = AmsLine(text: text, damp: u.damp ?? (worst > limit), drying: nil, note: nil)
        if let d = u.drying, d.active == true {
            line.drying = d.remainingMin.map { "Drying: \(left($0)) left" } ?? "Drying"
        }
        if u.unverified == true { line.note = "(not yet checked against your printer)" }
        return line
    }

    static func left(_ minutes: Int) -> String {
        minutes >= 60 ? (minutes % 60 == 0 ? "\(minutes / 60) h" : "\(minutes / 60) h \(minutes % 60) m") : "\(max(minutes, 1)) m"
    }

    /// The AMS whose header goes directly above this row: the first row of that AMS.
    static func amsStarting(at m: Printer.Material, in p: Printer) -> Printer.AmsUnit? {
        p.amsUnits.first { u in materials(of: u, in: p).first?.id == m.id && amsLine(u, in: p) != nil }
    }

    /// AMS units whose slots the printer did not name in a way that matches: their line still shows, above the slots.
    static func orphanAms(_ p: Printer) -> [Printer.AmsUnit] {
        p.amsUnits.filter { materials(of: $0, in: p).isEmpty && amsLine($0, in: p) != nil }
    }

    /// Said once when the printer has an AMS lite, which has no humidity sensor.
    static func amsLiteNote(_ p: Printer) -> String? {
        p.amsUnits.contains { $0.kind == "ams_lite" || $0.sensor == false } ? "The AMS lite has no humidity sensor." : nil
    }

    /// "Runs out during this print (around 03:40)", for the reel the hub says will not last. Nothing when it is fine or unknown.
    static func runsOutLine(_ m: Printer.Material, timeZone: TimeZone = .current) -> String? {
        guard let r = m.runsOut, r.duringThisPrint == true, r.verdict != "fine", r.verdict != "unknown" else { return nil }
        let lead = r.verdict == "tight" ? "May run out during this print" : "Runs out during this print"
        guard let at = r.at else { return lead }
        let f = DateFormatter()
        f.dateFormat = "HH:mm"; f.timeZone = timeZone
        return "\(lead) (around \(f.string(from: at)))"
    }

    /// "About 2 weeks at your usual rate (3 prints)", or nil: never "0 days", never a rate from under 3 prints.
    static func usualLine(_ f: PrinterFilament.Slot.Forecast?) -> String? {
        guard let u = f?.usual, let d = u.days, d.isFinite, d > 0 else { return nil }
        if let n = u.prints, n < 3 { return nil }
        let span: String
        if d < 1.5 { span = "a day" }
        else if d < 10 { span = "\(Int(d.rounded())) days" }
        else if d < 60 { let w = Int((d / 7).rounded()); span = w <= 1 ? "a week" : "\(w) weeks" }
        else { span = "\(Int((d / 30).rounded())) months" }
        return "About \(span) at your usual rate" + (u.prints.map { " (\($0) prints)" } ?? "")
    }

    static func footnote(_ p: Printer) -> String? {
        guard p.state.isActiveJob, let active = p.materials.first(where: \.active) else { return nil }
        if p.state == .paused && (p.pauseReason?.isRunout ?? false) {
            // "Resume from the top of the page" is only true when this page HAS a Resume (a status-only printer has none).
            return p.can("resume") ? "Paused for a run-out: load more filament, then resume from the top of the page."
                                   : "Paused for a run-out: load more filament, then resume on the printer."
        }
        let place = active.label ?? (p.materials.count > 1 ? "Slot \((Int(active.slot.value) ?? 0) + 1)" : "The filament in use")
        return "\(place) unlocks when the print is paused or finished. \(p.materials.count > 1 ? "The others can be loaded now, one at a time." : "")".trimmingCharacters(in: .whitespaces)
    }
}

/// MORE: the rest of the printer, each one tap in. Locked rows say so.
struct MoreSection: View {
    enum Row: String, CaseIterable, Identifiable {
        case files, bedMesh, calibration, macros, console, charts, config, ask, settings, remove
        var id: String { rawValue }
    }
    let printer: Printer
    let filesCount: Int?
    let open: (Row) -> Void

    static func rows(for p: Printer) -> [Row] {
        Row.allCases.filter { r in
            switch r {
            case .files: return p.can("files")
            case .bedMesh: return p.can("bed_mesh")
            case .calibration: return p.can("calibrate") || p.family == .moonraker
            case .macros: return p.can("macros") || p.can("gcode_console")
            case .console: return p.can("gcode_console")
            case .charts, .settings, .remove, .ask: return true
            case .config: return p.can("macros") || p.can("gcode_console")
            }
        }
    }

    static func locked(_ r: Row, _ p: Printer) -> Bool { p.state.isActiveJob && (r == .calibration || r == .config) }

    var body: some View {
        Card(padding: 16) {
            VStack(spacing: 0) {
                let rows = Self.rows(for: printer)
                ForEach(Array(rows.enumerated()), id: \.element) { i, r in
                    row(r)
                    if i < rows.count - 1 { Divider().overlay(Theme.border) }
                }
            }
        }
        .uiProbe("moreList")
    }

    private func row(_ r: Row) -> some View {
        let lock = Self.locked(r, printer) && r == .calibration
        return Button { open(r) } label: {
            HStack(spacing: 14) {
                LineIcon(name: icon(r), size: 19, stroke: 1.8, color: Theme.text)
                    .frame(width: 34, height: 34)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(RD.secFill))
                VStack(alignment: .leading, spacing: 2) {
                    Text(title(r)).font(.ppHeadline).foregroundStyle(r == .remove ? Theme.dangerStrong : Theme.text)
                    if let s = subtitle(r) { Text(s).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1) }
                }
                Spacer(minLength: 4)
                LineIcon(name: Self.locked(r, printer) ? .lock : .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
            .padding(.vertical, 11)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(lock)
        .accessibilityIdentifier(identifier(r))
    }

    private func identifier(_ r: Row) -> String {
        switch r {
        case .settings: return "openPrinterSettings"
        case .remove: return "removePrinterButton"
        case .files: return "openFiles"
        case .bedMesh: return "openBedMesh"
        case .console: return "openConsole"
        case .macros: return "openPrinterSource"
        case .ask: return "askAboutPrinter"
        default: return "more-\(r.rawValue)"
        }
    }

    private func title(_ r: Row) -> String {
        switch r {
        case .files: return "Files on this printer"
        case .bedMesh: return "Bed mesh"
        case .calibration: return "Calibration"
        case .macros: return "Macros"
        case .console: return "Console"
        case .charts: return "Charts"
        case .config: return "Config"
        case .settings: return "Printer settings"
        case .ask: return "Ask about this printer"
        case .remove: return "Remove this printer"
        }
    }

    private func subtitle(_ r: Row) -> String? {
        switch r {
        case .files: return filesCount.map { "\($0) files" } ?? "Browse, search and print"
        case .bedMesh: return "The shape of the bed, as it measured itself"
        case .calibration: return Self.locked(r, printer) ? "Locked while printing" : "Orca's calibration prints"
        case .macros: return "What this printer's own setup says it does"
        case .console: return "Send a command yourself"
        case .charts: return "Temperatures and speed"
        case .config: return Self.locked(r, printer) ? "View · saving is locked while printing" : "System, macros and settings"
        case .settings: return "Name, colour, cameras, alerts"
        case .ask: return "A chat about it, with its state attached"
        case .remove: return nil
        }
    }

    private func icon(_ r: Row) -> IconName {
        switch r {
        case .files: return .layers
        case .bedMesh: return .floor
        case .calibration: return .thermometer
        case .macros: return .bolt
        case .console: return .terminal
        case .charts: return .history
        case .config: return .settings
        case .settings: return .settings
        case .ask: return .chat
        case .remove: return .trash
        }
    }
}

extension AppModel {
    /// Opens "This print" over the tabs (the render's door), the same request the Printers card makes.
    func arrivalsOpenPrint(_ r: PrintRenderRequest) { arrivals.openPrint = r }
}

/// The network row's words (phone-02): "Home Wi-Fi" on the home network, "Away" through the relay or the internet.
enum PageNetwork {
    static func words(_ r: HubRoute) -> String {
        switch r {
        case .home: return "Home Wi-Fi"
        case .relay, .remote: return "Away"
        case .demo: return "Demo"
        case .none: return "Not connected"
        }
    }
}
