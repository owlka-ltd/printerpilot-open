import SwiftUI

/// THE PRINTERS HOME, AS REDESIGNED ON 14-15 NOVEMBER 2026 (phone-01, phone-13, phone-14, phone-22).
///
///   * One line at the top answers "is my print OK?" in the hub's words, with an age the app counts itself.
///   * ONE card per printer, never two. A printer with a hub card is drawn AS that card, with its buttons.
///   * A printing printer keeps the preferred layout: photo and model render left, live camera right, the flagged
///     timeline, Pause / Stop / Light.
///   * An idle printer is one line and "Print something". A switched-off one is not flagged.
///   * Stale news greys its card; an unreachable hub greys them all and says what time they show.
///
/// The hub decides every word and button; nothing here works out whether a printer needs you.
struct PrintersHome: View {
    let isActive: Bool
    @ObservedObject var store: HubStore
    let overview: HubOverview
    var onOpenPrint: (PrintRenderRequest) -> Void = { _ in }
    var nextUp: (Printer) -> String? = { _ in nil }

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var arrivals: ArrivalsModel
    @ObservedObject private var fine = FineUndo.shared
    @State private var showConnection = false
    @State private var now = Date()
    /// THE ORDER HOLDS STILL UNDER THE FINGER (maker test): Pause on one card moved that printer to another group, so the
    /// next card slid into the same spot and a second tap paused the WRONG printer. Any tap on a card freezes the order the
    /// person is looking at for a few seconds; it settles once they stop touching.
    @State private var hold = HomeOrderHold()

    private var state: OverviewState { store.overviewState }

    /// The printers to draw: live ones, or the ones kept from last time while the hub has not answered.
    private var printers: [Printer] { store.printers.isEmpty ? state.lastKnownPrinters : store.printers }

    /// The cards are greyed with their time whenever what is on screen is not the hub's current answer.
    private var behind: Bool { state.link(now: now) != .current }

    var body: some View {
        ScrollViewReader { proxy in
            VStack(spacing: 10) {
                HomeVerdictBanner(store: store, overview: overview,
                                  onTap: { id in withAnimation { proxy.scrollTo("home-\(id)", anchor: .top) } },
                                  onTryAgain: { Task { await store.refresh() } },
                                  onCheckConnection: { showConnection = true })
                PrinterOrderNotice(store: store)
                // A printer that NEEDS YOU stays pinned at the top (worst first), as on the Mac. Everything else is in YOUR
                // order, inside its group: printing, ready, off. Drag a card's grip to move it.
                ForEach(shown, id: \.id) { p in
                    card(for: p).id("home-\(p.id)").printerReorderable(id: p.id, store: store)
                        .simultaneousGesture(TapGesture().onEnded { hold.hold(shown.map(\.id), now: Date()) })
                }
                ForEach(overview.cards.filter { $0.printerId == nil }, id: \.id) { c in
                    if let hub = app.hub { ActionCardView(card: c, style: .home, store: store, hub: hub) }
                }
            }
        }
        .task(id: isActive) {
            // The unreachable check only flips on a clock; once a second is plenty and touches nothing else.
            while !Task.isCancelled && isActive {
                let n = Date()
                if state.link(now: n) != state.link(now: now) { now = n }
                if hold.ids != nil, !hold.isHeld(now: n) { hold.release() }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
        .sheet(isPresented: $showConnection) { SettingsView(openAdvanced: true) }
    }

    /// What is drawn: `ordered`, unless a tap a moment ago froze the order (see `hold`).
    var shown: [Printer] { hold.apply(ordered, now: Date()) }

    /// Needs-you printers first (the hub's rank), then printing, then ready, then off. Inside each group the order is the shared
    /// printer order (`printers` arrives in it), so a drag moves a printer within its group and can never sink one that needs you.
    var ordered: [Printer] {
        PrintersHomeOrder.arrange(printers, rank: { p in
            let row = overview.row(p.id)
            switch row?.group {
            case "needs_you", "check_needed": return (0, row?.rank ?? 9)
            case "done": return (0, 50)      // a finished print with the part still on the plate: the user's hand, below the alarms
            case "on_track": return (1, 0)
            case "off": return (3, 0)
            default: return p.isOffline ? (3, 0) : (p.state.isActiveJob ? (1, 0) : (2, 0))
            }
        })
    }

    private func visibleCards(_ p: Printer) -> [OverviewCard] {
        overview.cards(for: p.id).filter { c in
            !fine.isPending(c.id) && !(c.buttons.contains { $0.action == "dealt_with" } && store.dealtWith.contains(p.id))
        }
    }

    @ViewBuilder private func card(for p: Printer) -> some View {
        let printing = p.state.isActiveJob && p.job != nil
        let all = visibleCards(p)
        let replacing = all.filter { HomeCardChoice.replacesPrinter($0, printing: printing) }
        // A PROBLEM SITS BESIDE THE PRINT, NEVER IN PLACE OF IT: while it prints, every card about the printer is a strip under
        // the printing card. The recorder fault that hid the H3C's progress for a day is the case this is for.
        let beside = printing ? all.filter { !HomeCardChoice.replacesPrinter($0, printing: true) } : []
        if let top = replacing.first, let hub = app.hub {
            // ONE CARD PER PRINTER: the printer that needs you IS its needs-you card.
            ActionCardView(card: top, style: .home, store: store, hub: hub,
                           hubReachable: { [weak store] in !(store?.overviewState.hubUnreachable(now: Date(), staleAfter: 30) ?? false) })
                .opacity(behind ? 0.6 : 1)
                .saturation(behind ? 0 : 1)
        } else if overview.row(p.id)?.group == "off" || (p.isOffline && !p.state.isActiveJob) {
            OffPrinterRow(printer: p)
        } else if p.state.isActiveJob, p.job != nil {
            VStack(spacing: 8) {
                HomePrintingCard(printer: p, store: store, isActive: isActive, row: overview.row(p.id),
                                 hubDown: behind, besideCount: beside.filter { $0.severity != "info" }.count, onOpenPrint: onOpenPrint)
                if let hub = app.hub {
                    ForEach(beside, id: \.id) { c in
                        ActionCardView(card: c, style: .page, store: store, hub: hub, beneathPrintingCard: true,
                                       hubReachable: { [weak store] in !(store?.overviewState.hubUnreachable(now: Date(), staleAfter: 30) ?? false) })
                            .opacity(behind ? 0.6 : 1)
                            .saturation(behind ? 0 : 1)
                    }
                }
            }
        } else if DoneState.isDone(p, row: overview.row(p.id)), let hub = app.hub {
            HomeDoneRow(printer: p, hub: hub, store: store, greyed: behind)
        } else {
            HomeIdleRow(printer: p, nextUp: nextUp(p), greyed: behind, store: store) { arrivals.openMakeTab = true }
        }
    }
}

/// THE VERDICT LINE (section 2). Ticks once a second on its own; reads nothing else, so it redraws nothing else.
struct HomeVerdictBanner: View {
    let store: HubStore
    let overview: HubOverview
    let onTap: (String) -> Void
    let onTryAgain: () -> Void
    let onCheckConnection: () -> Void

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { ctx in
            let line = Self.line(store: store, overview: overview, now: ctx.date)
            banner(line)
        }
    }

    @MainActor static func line(store: HubStore, overview: HubOverview, now: Date) -> VerdictLine {
        store.overviewState.verdictLine(overview, now: now) { row in
            Freshness.heardAt(printer: store.printer(id: row.id), row: row)
        }
    }

    @ViewBuilder private func banner(_ line: VerdictLine) -> some View {
        let wash: Color = line.tone == .needs ? RD.warnWash : (line.tone == .fine || line.tone == .empty ? RD.okWash : RD.greyWash)
        let mark: Color = line.tone == .needs ? RD.warnMark : (line.tone == .fine || line.tone == .empty ? Theme.success : Color(white: 0.5))
        let icon: IconName = line.tone == .needs ? .alert : (line.tone == .offline ? .wifi : (line.tone == .unknown ? .clock : .check))
        Button { if let id = line.firstPrinter { onTap(id) } } label: {
            HStack(alignment: .center, spacing: 12) {
                ZStack {
                    Circle().fill(mark).frame(width: 36, height: 36)
                    LineIcon(name: icon, size: 20, stroke: 1.9, color: .white)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(line.headline).font(.pp(.bold, 16, relativeTo: .headline)).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("verdictHeadline")
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        if let d = line.detail {
                            Text(d).font(.ppCaption).foregroundStyle(line.tone == .needs ? RD.warnInk : Theme.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 4)
                        if let u = line.updated {
                            HStack(spacing: 5) {
                                Circle().fill(line.freshness == .fresh ? Theme.success : Theme.muted)
                                    .frame(width: 7, height: 7)
                                Text(u).font(.ppCaption).foregroundStyle(Theme.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            // First call on the width, but never more than there is: held at one line it pushed the whole page
                            // wider than a 320-point screen at the accessibility text sizes.
                            .layoutPriority(1)
                            .accessibilityIdentifier("verdictUpdated")
                        }
                    }
                    if line.tone == .offline {
                        HStack(spacing: 8) {
                            Button("Try again", action: onTryAgain).rdButton(.primary, .sm).accessibilityIdentifier("verdictTryAgain")
                            Button("Check connection", action: onCheckConnection).rdButton(.ghost, .sm)
                                .foregroundStyle(Theme.text)
                                .accessibilityIdentifier("verdictCheckConnection")
                        }
                        .padding(.top, 6)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.vertical, 14).padding(.horizontal, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(line.tone == .needs ? RD.warnMark : wash)
                    RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(wash)
                        .padding(.leading, line.tone == .needs ? 5 : 0)
                }
                .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("verdictLine")
        .uiProbe("verdictLine-\(line.tone)")
    }
}

/// THE PRINTING CARD (phone-01 middle, phone-13 stale): the preferred layout. Photo and model render on the left, the live
/// camera on the right, four numbers, the flagged timeline, Pause / Stop / Light. Grey and "at 21:41" when stale.
struct HomePrintingCard: View {
    let printer: Printer
    let store: HubStore
    let isActive: Bool
    let row: HubOverview.Row?
    var hubDown = false
    /// How many hub cards are drawn as strips under this card. The pill says so rather than "On track".
    var besideCount = 0
    var onOpenPrint: (PrintRenderRequest) -> Void = { _ in }

    @EnvironmentObject private var app: AppModel
    @Environment(\.cardPresenter) private var presenter
    @State private var stale = false
    @State private var heardAt: Date?
    @State private var onScreen = false
    @State private var loader: PlaybackLoader?

    private var greyed: Bool { stale || hubDown }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            pictures
            heldNotes
            stats
            timeline
            if let hub = app.hub {
                PrintBar(printerId: printer.id, store: store, hub: hub,
                         hubReachable: { [weak store] in !(store?.overviewState.hubUnreachable(now: Date(), staleAfter: 30) ?? false) })
            }
            controlsDoor
        }
        .padding(Theme.pad)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .onAppear { onScreen = true }
        .onDisappear { onScreen = false; loader?.stop() }
        .task(id: "\(printer.id)|\(isActive)") { await watchFreshness() }
        .task(id: "\(isActive && onScreen)|\(printer.job?.file ?? "")") { await startTimeline() }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("homePrinting-\(printer.id)")
        .uiProbe("homePrinting-\(printer.id)")
    }

    /// Re-reads the age once a second and only assigns when the stale flag flips, so the card redraws twice per episode.
    private func watchFreshness() async {
        while !Task.isCancelled {
            let heard = Freshness.heardAt(printer: store.printer(id: printer.id), row: row)
            let age = store.overviewState.ageAtAnswer(heardAt: heard, now: Date())
            let s = Freshness.of(age: age) == .stale
            if s != stale { stale = s }
            if heard != heardAt { heardAt = heard }
            try? await Task.sleep(nanoseconds: 1_000_000_000)
        }
    }

    private func startTimeline() async {
        guard isActive, onScreen, printer.cameras.first != nil, printer.job != nil, let hub = app.hub else { loader?.stop(); return }
        let l = PlaybackLoader(hub: hub, hubProvider: { [weak app] in app?.hub }, printerId: printer.id, maxFrames: CardTimeline.maxFrames)
        loader?.stop()
        loader = l
        await l.load()
    }

    private var header: some View {
        NavigationLink(value: printer.id) {
            HStack(alignment: .center, spacing: 10) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(printer.name).font(.ppHeadline).foregroundStyle(Theme.text).lineLimit(1)
                    // The whole line when it fits; else the print's name alone, so the material never cuts the name short.
                    ViewThatFits(in: .horizontal) {
                        Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1).fixedSize()
                        Text(printer.job.map { PrintName.of($0).title } ?? "").font(.ppCaption).foregroundStyle(Theme.muted)
                            .lineLimit(1).minimumScaleFactor(0.85)
                    }
                    // Its own line, not a pill: the sentence is too long to sit beside the name on a small iPhone.
                    if greyed {
                        TimelineView(.periodic(from: .now, by: 1)) { ctx in
                            Text(store.overviewState.freshnessWords(heardAt: heardAt, now: ctx.date).words)
                                .font(.ppCaptionSemi).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                Spacer(minLength: 6)
                if greyed {
                    EmptyView()
                } else if printer.state == .paused {
                    RDPill(text: "Paused", tone: .warn)
                } else if besideCount > 0 {
                    RDPill(text: "Check needed", tone: .warn)
                } else {
                    RDPill(text: "On track", tone: .ok)
                }
                // The name opens the printer's page; the chevron says so (nothing on the card looked tappable).
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("printerCard-\(printer.id)")
    }

    /// THE DOOR TO THE CONTROLS. They were on the printer's page all along, but nothing on this card said so: the camera, the biggest
    /// thing on it, opens the camera. This row opens the page AT its Control section. Hidden for a watch-only printer, which has no
    /// controls.
    @ViewBuilder private var controlsDoor: some View {
        if let words = HomeControlsDoor.words(printer) {
            Button { app.showPrinter(printer.id, at: .control) } label: {
                HStack(spacing: 8) {
                    LineIcon(name: .settings, size: 17, stroke: 1.9, color: Theme.text)
                    Text(words).font(.pp(.semibold, 14, relativeTo: .subheadline)).foregroundStyle(Theme.text)
                        .lineLimit(1).minimumScaleFactor(0.8)
                    Spacer(minLength: 4)
                    LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                }
                .padding(.vertical, 11).padding(.horizontal, 14)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chip))
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("homeControls-\(printer.id)")
            .uiProbe("homeControls-\(printer.id)")
        }
    }

    private var subtitle: String {
        guard let job = printer.job else { return "" }
        let name = PrintName.of(job).title
        guard let matWords = PrintSubtitle.material(printer), !matWords.isEmpty else { return name }
        return "\(name) · \(matWords)"
    }

    private var pictures: some View {
        HStack(alignment: .top, spacing: 10) {
            VStack(spacing: 8) {
                NavigationLink(value: printer.id) {
                    PrinterThumb(printer: printer, lineWidth: 2.2)
                        .frame(width: 70, height: 46)
                        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("\(printer.name). Open this printer")
                Button { if let j = printer.job { onOpenPrint(PrintRenderRequest(printerId: printer.id, file: j.file)) } } label: {
                    FilePicture(request: .currentJob(printerId: printer.id, file: printer.job?.file, startedAt: printer.job?.startedAt), width: 70, height: 46,
                                corner: 14, opens: false)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Model being printed. See this print")
                // The same name the old card's model picture had: the redesign dropped it, so nothing could find the one door
                // to "This print" from the Printers tab (UX sweep).
                .accessibilityIdentifier("cardRender-\(printer.id)")
                .uiProbe("cardRender-\(printer.id)")
            }
            .frame(width: 70)
            cameraSlot
        }
        .saturation(greyed ? 0 : 1)
        .opacity(greyed ? 0.75 : 1)
    }

    @ViewBuilder private var cameraSlot: some View {
        if let cam = printer.cameras.first {
            Button {
                if let presenter { presenter(CardPresentation(printer: printer, what: .camera(cam, atProblem: false))) }
            } label: {
                // OFF-SCREEN CAMERAS PAUSE: the still is only asked for while this card is on screen and the tab showing.
                CardCamera(camera: cam, isActive: isActive && onScreen,
                           recorded: loader.flatMap { CardTimeline.recordedFrame($0) }, connected: !greyed)
                    .frame(height: 100).frame(maxWidth: .infinity)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    // THE TAP AREA IS THE TILE YOU SEE (UX sweep). The still fills the tile and overflows it; the clip
                    // hides the overflow but SwiftUI still hit-tested it, about 47 pt above and below, so tapping the
                    // printer's name, "On track" or the chevron opened the camera instead of the printer's page.
                    .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("cardCamera-\(printer.id)")
        } else {
            Text("No camera on this printer.").font(.ppCaption).foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity, minHeight: 100)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(RD.greyWash))
        }
    }

    /// WHAT THE PRINT IS WAITING FOR OR HEADING FOR: how long it has been paused and what is still hot, and the next planned
    /// pause (a colour change) when there is one. Both come from the hub's job (`paused`, `next_pause`); nothing here guesses.
    @ViewBuilder private var heldNotes: some View {
        let held = PauseWords.line(printer, now: Date(), skew: store.overviewState.skew)
        // The same row the strips under this card are drawn from.
        let cardTexts = (row?.cards ?? []).flatMap { [$0.title, $0.body] }
        let reason = PauseWords.reasonNotRepeated(printer.job?.paused, cardTexts: cardTexts)
        let next = printer.state == .printing ? NextPauseWords.line(printer.job?.nextPause) : nil
        if held != nil || next != nil {
            VStack(alignment: .leading, spacing: 3) {
                if let held {
                    Text(held).font(.pp(.semibold, 13.5, relativeTo: .subheadline)).foregroundStyle(RD.warnInk)
                    if let reason { Text(reason).font(.ppCaption).foregroundStyle(Theme.muted) }
                }
                if let next {
                    HStack(spacing: 6) {
                        LineIcon(name: .clock, size: 13, stroke: 1.8, color: Theme.muted)
                        Text(next).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityIdentifier("homeNextPause-\(printer.id)")
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
        }
    }

    private var stats: some View {
        let job = printer.job
        let at = heardAt.map { Format.clock($0) } ?? ""
        let pct = job.map { Format.percent($0.progress) } ?? "–"
        let layer = job.flatMap { LayerWords.of($0) }
        // ONE SOURCE FOR THE FINISH: when the hub says the finish time cannot be trusted yet, no clock time is drawn.
        let figures = PrintFigures.finish(job)
        let unknownFinish = figures.unknown
        let left = figures.left
        let finish = PrintFigures.columns(figures, greyed: greyed)
        let stage = job.flatMap { PrintCardStage.words($0, state: printer.state) }
        let bed = printer.temps?.bed.map { Int($0.current.rounded()) }
        let noz = printer.temps?.activeNozzle.map { Int($0.current.rounded()) }
        let temps = [bed, noz].map { $0.map { "\($0)°" } ?? "–" }.joined(separator: " / ")
        var stats: [(value: String, label: String)] = [(value: pct, label: greyed ? "at \(at)" : (stage ?? layer ?? "done")),
                     (value: left, label: greyed ? "left at \(at)" : (unknownFinish ? "working it out" : "left"))]
        if let column = finish.column { stats.append(column) }
        stats.append((value: temps, label: greyed ? "at \(at)" : "bed / nozzle"))
        return VStack(alignment: .leading, spacing: 8) {
            RDStatRow(stats: stats)
                .accessibilityIdentifier("homeStats-\(printer.id)")
            if let line = finish.line {
                RDFinishLine(words: line)
                    .accessibilityIdentifier("homeFinishLine-\(printer.id)")
                    .uiProbe("homeFinishLine-\(printer.id)")
            }
        }
        .opacity(greyed ? 0.7 : 1)
    }

    static func hm(_ s: TimeInterval) -> String { PrintFigures.hm(s) }

    /// The flagged timeline in place of a progress bar (the preferred layout): ticks from the camera's flags, drag to rewind.
    @ViewBuilder private var timeline: some View {
        if let job = printer.job {
            FlagTimeline(job: job, loader: loader.flatMap { CardTimeline.showsTimeline($0) ? $0 : nil }, greyed: greyed)
                .saturation(greyed ? 0 : 1)
        }
    }
}

/// What the home card's controls row says, or nil when the printer has no controls (watch-only, or offline). Pure.
enum HomeControlsDoor {
    @MainActor static func words(_ p: Printer) -> String? {
        guard p.tier != .watch, !p.isOffline else { return nil }
        var parts: [String] = []
        if p.can("speed") { parts.append("speed") }
        if p.can("temps") { parts.append("temperatures") }
        if p.can("fans") { parts.append("fans") }
        if ControlLogic.offersSkip(p) { parts.append("skip") }
        guard !parts.isEmpty else { return "Controls" }
        return "Controls: " + parts.joined(separator: ", ")
    }
}

/// "layer 50 of 443". A file that does not report its layers (the hub sends 0 of 0, e.g. a short calibration print) says
/// nothing rather than "layer 0 of 0". Pure.
enum LayerWords {
    static func of(_ j: Printer.Job) -> String? {
        let total = (j.totalLayers ?? 0) > 0 ? j.totalLayers : nil
        guard let l = j.layer, l > 0 || total != nil else { return nil }
        if let t = total { return "layer \(l) of \(t)" }
        return "layer \(l)"
    }
    /// The printer page's short form: "50 / 443", or nil.
    static func short(_ j: Printer.Job) -> String? {
        let total = (j.totalLayers ?? 0) > 0 ? j.totalLayers : nil
        guard let l = j.layer, l > 0 || total != nil else { return nil }
        return total.map { "\(l) / \($0)" } ?? "\(l)"
    }
}

/// Lets a view redraw as a `PlaybackLoader` moves without owning it as a `@StateObject`.
struct ObservingLoaderView<Content: View>: View {
    @ObservedObject var loader: PlaybackLoader
    @ViewBuilder let content: (PlaybackLoader) -> Content
    var body: some View { content(loader) }
}

/// PAUSE / STOP / LIGHT, the same three everywhere a print is shown (home card, pinned on the printer page). Pause never
/// asks; Stop always does, naming what is lost; a tap ends as Done, Refused or Can't tell.
struct PrintBar: View {
    let printerId: String
    @ObservedObject var store: HubStore
    let hub: HubAPI
    var hubReachable: @MainActor () -> Bool = { true }
    /// Shown as a toast by the screen when the hub cannot be reached ("Not connected. Pause was not sent.").
    var onNotConnected: ((String) -> Void)? = nil

    @StateObject private var commands: PrinterCommandModel
    @State private var stopAsk: ActionCardView.StopAsk?
    @State private var camera: Printer.Camera?
    /// On screen now. The bar is on the Printers card AND pinned on the printer's page; only the one the person can see may
    /// answer a notification's Stop… (below).
    @State private var visible = false
    @EnvironmentObject private var app: AppModel

    init(printerId: String, store: HubStore, hub: HubAPI, hubReachable: @escaping @MainActor () -> Bool = { true },
         onNotConnected: ((String) -> Void)? = nil) {
        self.printerId = printerId
        self.store = store
        self.hub = hub
        self.hubReachable = hubReachable
        self.onNotConnected = onNotConnected
        let m = PrinterCommandModel(hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: printerId,
                                    printerProvider: { [weak store] in store?.printer(id: printerId) },
                                    onChanged: { [weak store] in await store?.reload(id: printerId) })
        m.hubReachable = hubReachable
        _commands = StateObject(wrappedValue: m)
    }

    private var printer: Printer? { store.printer(id: printerId) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                if let p = printer {
                    let paused = p.state == .paused
                    let action = paused ? "resume" : "pause"
                    if p.can(action) {
                        let sending = commands.ending?.isSending == true && ["pause", "resume"].contains(commands.trackedAction ?? "")
                        Button { Task { await commands.runTracked(action) } } label: {
                            RDLabel(title: sending ? "Sending…" : (paused ? "Resume" : "Pause"), icon: paused ? .play : .pause, spinning: sending)
                                // The UX sweep times the tap to the first frame showing "Sending…" (user.resp.pause-tap-100ms).
                                .background { if sending { Color.clear.stallProbe("pauseSending") } }
                        }
                        .rdButton(.primary, .big, wide: true)
                        .disabled(commands.isBusy)
                        .accessibilityIdentifier(paused ? "barResume" : "barPause").uiProbe(paused ? "barResume" : "barPause")
                    }
                    if p.can("stop") && p.state.isActiveJob {
                        Button { stopAsk = .init(message: nil) } label: { RDLabel(title: "Stop", icon: .stop, iconColor: Theme.dangerStrong) }
                            .rdButton(.stop, .big, wide: true)
                            .disabled(commands.isBusy)
                            .accessibilityIdentifier("barStop").uiProbe("barStop")
                    }
                    if p.can("light") && p.tier != .watch {
                        Button { Task { await commands.runTracked("light", args: ["on": .bool(!(p.lightOn ?? false))]) } } label: {
                            RDLabel(title: "Light", icon: .bulb)
                        }
                        .rdButton(.sec, .big, wide: true)
                        .disabled(commands.isBusy)
                        .accessibilityIdentifier("barLight").uiProbe("barLight")
                    }
                }
            }
            if let e = commands.ending, !e.isSending {
                SendEndingView(ending: e, onOpenCamera: printer?.cameras.first.map { c in { camera = c } },
                               onAskAgain: { Task { await commands.askAgain() } })
            }
        }
        .onChange(of: commands.ending) { _, e in
            if case .notConnected(let text)? = e { onNotConnected?(text) }
        }
        .onReceive(NotificationCenter.default.publisher(for: .ppConfirmStop)) { note in
            if (note.object as? String) == printerId { stopAsk = .init(message: nil) }
        }
        // A notification's Stop… opens the app AT THE CONFIRM (never stops from the lock screen). KEYED ON THE PRINTER'S ARRIVAL
        // TOO (review): on a cold launch from the notification the request is set before the printer has loaded, so a task keyed
        // on the request alone ran once, found no printer and never asked. ONLY A BAR ON SCREEN ANSWERS IT (UX sweep): the
        // Printers card's bar, covered by the page the notification had just opened, claimed the request and presented the
        // confirm from a hidden view, so "Stop this print?" never appeared. If this bar is covered during the short wait, it
        // hands the request back for the page's bar to ask.
        .onAppear { visible = true }
        .onDisappear { visible = false }
        .task(id: StopFromNotification.key(requested: app.confirmStopPrinterId, active: printer?.state.isActiveJob) + "|\(visible)") {
            guard visible, StopFromNotification.shouldAsk(requested: app.confirmStopPrinterId, printerId: printerId,
                                                          active: printer?.state.isActiveJob) else { return }
            app.confirmStopPrinterId = nil
            try? await Task.sleep(nanoseconds: 400_000_000)
            guard visible else { app.confirmStopPrinterId = printerId; return }
            stopAsk = .init(message: nil)
        }
        .rdConfirm($stopAsk) { _ in
            RDConfirmDialog(title: "Stop this print?", message: Text(StopWords.body(printer)), note: StopWords.notSure(printer),
                            confirmTitle: "Stop print", confirmIcon: .stop, cancelTitle: "Keep printing",
                            onConfirm: { stopAsk = nil; Task { await commands.runTracked("stop", alreadyConfirmed: true) } },
                            onCancel: { stopAsk = nil })
        }
        .sheet(item: $commands.pending) { approval in
            ApprovalCardView(approval: approval, printerName: printer?.name ?? "",
                             onApprove: { Task { await commands.approve() } }, onDecline: { commands.decline() })
                .presentationDetents([.fraction(0.82), .large])
        }
        .fullScreenCover(item: $camera) { cam in
            if let p = printer { CameraFullScreenView(printer: p, camera: cam) }
        }
    }
}

extension Notification.Name {
    /// A notification's Stop asked to open the Stop confirm for a printer (`object` is the printer id).
    static let ppConfirmStop = Notification.Name("pp.confirmStop")
}

/// IDLE: one line and "Print something" (phone-01 bottom).
struct HomeIdleRow: View {
    let printer: Printer
    var nextUp: String? = nil
    var greyed = false
    let store: HubStore
    let onPrintSomething: () -> Void

    var body: some View {
        // Ticks on its own, as the verdict line does, so "Ready" goes the moment the headline says it isn't connecting.
        TimelineView(.periodic(from: .now, by: 1)) { ctx in
            row(words: Self.notNow(printer, store: store, now: ctx.date))
        }
    }

    /// Nil while its news is current ("● Ready"); else the printing card's own words, "Not connecting · last heard 35 s ago".
    @MainActor static func notNow(_ p: Printer, store: HubStore, now: Date) -> String? {
        let state = store.overviewState
        let heard = Freshness.heardAt(printer: store.printer(id: p.id) ?? p, row: state.overview?.row(p.id))
        return state.isBehind(heardAt: heard, now: now) ? state.freshnessWords(heardAt: heard, now: now).words : nil
    }

    private func row(words: String?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            ready(words == nil)
            // Its own full-width line: beside the button a small iPhone has about 50 points left for it.
            if let words {
                Text(words).font(.ppCaptionSemi).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("idleNotNow-\(printer.id)").uiProbe("idleNotNow-\(printer.id)")
            }
        }
        .padding(Theme.pad)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .saturation(greyed ? 0 : 1)
        .opacity(greyed ? 0.7 : 1)
        .uiProbe("homeIdle-\(printer.id)")
    }

    private func ready(_ isReady: Bool) -> some View {
        HStack(spacing: 12) {
            NavigationLink(value: printer.id) {
                HStack(spacing: 12) {
                    PrinterThumb(printer: printer, lineWidth: 2.2)
                        .frame(width: 58, height: 52)
                        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(printer.name).font(.ppHeadline).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.8)
                        if isReady {
                            Text("● Ready").foregroundColor(RD.okInk).font(.ppCaptionSemi).lineLimit(1).uiProbe("idleReady-\(printer.id)")
                        }
                        // Its own line (two if it must): "Ready · last…" was cut off beside the button.
                        if let second {
                            Text(second).foregroundColor(Theme.muted).font(.ppCaption).lineLimit(3).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("printerCard-\(printer.id)")
            Spacer(minLength: 6)
            Button("Print something", action: onPrintSomething).rdButton(.primary, .sm)
                .accessibilityIdentifier("printSomething-\(printer.id)").uiProbe("printSomething-\(printer.id)")
        }
    }

    private var second: String? {
        if let n = nextUp { return n }
        return printer.lastPrintLine().map { $0.prefix(1).lowercased() + $0.dropFirst() }
    }
}

/// DONE, TAKE IT OFF. The print finished and the part is still on the plate, so the next print would land on it. Counts as needing
/// the user's hand ("A1 is done, take the part off"), not as an alarm: calm colours, one button. "Plate cleared" tells the hub only
/// (nothing is sent to the printer); the row goes back to Ready.
struct HomeDoneRow: View {
    let printer: Printer
    let hub: HubAPI
    @ObservedObject var store: HubStore
    var greyed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            NavigationLink(value: printer.id) {
                HStack(spacing: 12) {
                    PrinterThumb(printer: printer, lineWidth: 2.2)
                        .frame(width: 58, height: 52)
                        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(printer.name).font(.ppHeadline).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.8)
                        Text(DoneState.line(printer)).font(.ppCaptionSemi).foregroundStyle(RD.okInk).lineLimit(2)
                        Text(DoneState.instruction).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("printerCard-\(printer.id)")
            PlateClearedButton(printerId: printer.id, hub: hub, store: store)
        }
        .padding(Theme.pad)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .saturation(greyed ? 0 : 1)
        .opacity(greyed ? 0.7 : 1)
        .uiProbe("homeDone-\(printer.id)")
    }
}

/// "Plate cleared": tells the hub the part is off. Nothing is sent to the printer. An older hub says so in words.
struct PlateClearedButton: View {
    let printerId: String
    let hub: HubAPI
    @ObservedObject var store: HubStore
    @State private var sending = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button {
                guard !sending else { return }
                sending = true; problem = nil
                Task {
                    do { try await (store.hub ?? hub).plateCleared(printerId: printerId); await store.refresh() }
                    catch where !HubError.isCancellation(error) { problem = DoneState.notUpdatedWords(error) }
                    catch {}
                    sending = false
                }
            } label: { Text(sending ? "Sending…" : "Plate cleared") }
                .rdButton(.primary, .normal, wide: true)
                .disabled(sending)
                .accessibilityIdentifier("plateCleared-\(printerId)")
                .uiProbe("plateCleared-\(printerId)")
            if let problem { Text(problem).font(.ppCaption).foregroundStyle(Theme.danger) }
        }
    }
}

/// SWITCHED OFF: not flagged (settled question 2). "○ Off since 19:10 · not flagged" and Find it.
struct OffPrinterRow: View {
    let printer: Printer
    @State private var settings = false

    var body: some View {
        HStack(spacing: 12) {
            NavigationLink(value: printer.id) {
                HStack(spacing: 12) {
                    PrinterThumb(printer: printer, lineWidth: 2.2)
                        .frame(width: 58, height: 52)
                        .saturation(0).opacity(0.7)
                        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(printer.name).font(.ppHeadline).foregroundStyle(Theme.text).lineLimit(1)
                        Text(offLine).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("printerCard-\(printer.id)")
            Spacer(minLength: 6)
            Button("Find it") { settings = true }.rdButton(.sec, .sm).accessibilityIdentifier("findIt-\(printer.id)")
        }
        .padding(Theme.pad)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .sheet(isPresented: $settings) { PrinterSettingsView(printer: printer) }
        .uiProbe("homeOff-\(printer.id)")
    }

    private var offLine: String {
        if let h = printer.heardAt { return "○ Off since \(Format.clock(h)) · not flagged" }
        return "○ Off · not flagged"
    }
}


/// A notification's "Stop…" opens the Stop confirm once the printer it names has loaded and is printing or paused. Pure, so the
/// cold-launch case is pinned (the request arrives before the printer does).
enum StopFromNotification {
    static func key(requested: String?, active: Bool?) -> String { "\(requested ?? "-")|\(active.map { $0 ? "1" : "0" } ?? "?")" }
    static func shouldAsk(requested: String?, printerId: String, active: Bool?) -> Bool { requested == printerId && active == true }
}

// MARK: Drag to reorder (one shared order, kept on the hub)

/// The grip on a printer's tile, and the ONLY thing that starts a reorder: press it, hold, drag the tile onto another. The tile
/// itself is not draggable, so its timeline scrub, camera, Pause / Stop / Light and taps are never held up by, or mistaken for,
/// a reorder. System drag and drop, so scrolling is untouched too.
struct PrinterDragHandle: View {
    let id: String
    let store: HubStore
    var height: CGFloat = 44
    /// Tapped, the grip says what it is for: it looks like a menu, and a tap used to do nothing.
    static let hint = "Hold, then drag to reposition"
    static let hintSeconds: TimeInterval = 2.5
    @State private var hintUntil: Date?
    var body: some View {
        Image(systemName: "line.3.horizontal")
            .font(.system(size: 15, weight: .semibold))
            .foregroundStyle(Theme.muted)
            .frame(width: 44, height: height)
            .contentShape(Rectangle())
            .draggable(PrinterOrder.payload(id)) {
                Text(store.printer(id: id)?.name ?? "Printer")
                    .font(.ppBodyMedium).padding(.horizontal, 16).padding(.vertical, 10)
                    .background(Theme.mark.opacity(0.15), in: Capsule())
            }
            .accessibilityLabel("Move \(store.printer(id: id)?.name ?? "printer"). Press and hold, then drag onto another printer.")
            // The label above is the grip's own; the words below keep theirs.
            .onTapGesture { hintUntil = Date().addingTimeInterval(Self.hintSeconds) }
            .overlay(alignment: .trailing) {
                if hintUntil != nil {
                    Text(Self.hint)
                        .font(.ppCaptionSemi).foregroundStyle(Theme.surface).lineLimit(1).fixedSize()
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(Theme.text, in: Capsule())
                        .offset(x: -42)                 // beside the grip, never under the finger
                        .allowsHitTesting(false)        // a card's buttons still work while it shows
                        .transition(.opacity)
                        .accessibilityIdentifier("reorderHint-\(id)")
                }
            }
            .animation(.easeOut(duration: 0.15), value: hintUntil != nil)
            // A second tap starts the time again; it goes by itself.
            .task(id: hintUntil) {
                guard let until = hintUntil else { return }
                try? await Task.sleep(for: .seconds(max(0, until.timeIntervalSinceNow)))
                if !Task.isCancelled { hintUntil = nil }
            }
            .uiProbe("reorderHandle-\(id)")
    }
}

/// Makes the whole tile a place to drop another printer (the dragged one takes this one's place).
struct PrinterDropTarget: ViewModifier {
    let id: String
    let store: HubStore
    @State private var targeted = false

    func body(content: Content) -> some View {
        content
            .overlay {
                if targeted {
                    RoundedRectangle(cornerRadius: 18).stroke(Theme.mark, lineWidth: 3).allowsHitTesting(false)
                }
            }
            .dropDestination(for: String.self) { items, _ in
                guard let dragged = items.compactMap(PrinterOrder.id(fromPayload:)).first else { return false }
                store.movePrinter(dragged, onto: id)
                return true
            } isTargeted: { targeted = $0 }
    }
}

extension View {
    /// A tile that can be dropped on, with the grip at its top right. See `PrinterDragHandle`.
    func printerReorderable(id: String, store: HubStore) -> some View {
        // The grip has a strip of its own ABOVE the tile, so it never sits on the name, a chip, the timeline or a button.
        VStack(spacing: 0) {
            HStack { Spacer(minLength: 0); PrinterDragHandle(id: id, store: store, height: 26) }
            self
        }
        .modifier(PrinterDropTarget(id: id, store: store))
    }
    /// A tile that can be dropped on; the caller draws the grip itself (the Jobs header).
    func printerDropTarget(id: String, store: HubStore) -> some View { modifier(PrinterDropTarget(id: id, store: store)) }
}

/// Said when the new order could not be saved to the Mac. Draws nothing otherwise.
struct PrinterOrderNotice: View {
    @ObservedObject var store: HubStore
    var body: some View {
        if let why = store.orderSaveProblem {
            VStack(alignment: .leading, spacing: 8) {
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger)
                Button("Try again") { store.retryOrderSave() }.ppSecondary()
                    .accessibilityIdentifier("printerOrderRetry")
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
            .accessibilityIdentifier("printerOrderNotice")
        }
    }
}

/// Keeps the cards where they were for `seconds` after a tap, so a state change (Pause moves a printer from "printing" to
/// "needs you") never slides another printer's buttons under the finger. Printers that appear meanwhile go after the held
/// ones in their live order; ones that left are dropped. Pure, so it is tested without a screen.
struct HomeOrderHold: Equatable {
    static let seconds: TimeInterval = 6
    private(set) var ids: [String]?
    private(set) var until: Date = .distantPast

    mutating func hold(_ order: [String], now: Date) {
        if ids == nil || !isHeld(now: now) { ids = order }   // keep the FIRST frozen order through a run of taps
        until = now.addingTimeInterval(Self.seconds)
    }
    mutating func release() { ids = nil }
    func isHeld(now: Date) -> Bool { ids != nil && now < until }

    func apply(_ live: [Printer], now: Date) -> [Printer] {
        guard isHeld(now: now), let ids else { return live }
        let byId = Dictionary(live.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        let kept = ids.compactMap { byId[$0] }
        let held = Set(ids)
        return kept + live.filter { !held.contains($0.id) }
    }
}

/// The Printers home's order: pinned groups first, the shared order inside each. Pure, so it is tested without a screen.
enum PrintersHomeOrder {
    static func arrange(_ printers: [Printer], rank: (Printer) -> (Int, Int)) -> [Printer] {
        printers.enumerated().sorted { a, b in
            let ra = rank(a.element), rb = rank(b.element)
            return ra != rb ? ra < rb : a.offset < b.offset
        }.map(\.element)
    }
}
