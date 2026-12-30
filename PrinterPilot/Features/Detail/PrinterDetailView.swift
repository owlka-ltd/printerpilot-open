import SwiftUI

/// One row of the tools card, and THE CAPABILITY IT NEEDS. Pure, so "which rows does this printer
/// get" is answerable in a test without a screen.
///
/// WHY THIS TYPE EXISTS. The user, looking at a Bambu A1. Four rows opened and refused. It was the third
/// time he has had to say that the app must never answer "computer says no" about his own machine, so a
/// politer refusal was never the fix: a row is either something this printer can do, or it is NOT OFFERED.
///
/// The cause was not a wrong condition, it was a MISSING VOCABULARY. Bed mesh, macros and
/// skip-objects had no capability name in the hub's contract, so the screen had nothing to ask and
/// asked nothing -- it offered all three to every printer and let the driver refuse after the tap.
/// The control cards one section below had always gated on `can(...)` properly; this card was the
/// lone outlier. Giving each row a named capability is what makes the rule checkable, and
/// `offered(for:)` is the only place that decides.
enum PrinterToolRow: String, CaseIterable, Identifiable {
    case files, bedMesh, macros, skipObjects, console

    var id: String { rawValue }

    /// The hub capability the driver must declare. A driver declares one only when it overrides the
    /// method that serves it (`hub/tests/test_capabilities_are_servable.py` walks every driver
    /// against every capability, in both directions), so this is a promise the row can rely on.
    var capability: String {
        switch self {
        case .files: return "files"
        case .bedMesh: return "bed_mesh"
        case .macros: return "macros"
        case .skipObjects: return "skip_objects"
        case .console: return "gcode_console"
        }
    }

    var title: String {
        switch self {
        case .files: return "Files and recent prints"
        case .bedMesh: return "Bed mesh"
        case .macros: return "Macros and settings"
        case .skipObjects: return "Skip objects"
        case .console: return "Console"
        }
    }

    /// `printer` is passed because one subtitle depends on it: the files row used to promise
    /// "start a print" on every printer, and a Bambu cannot start one. A row that is offered must
    /// not describe something the printer cannot do, or it is the same broken promise one level down.
    func subtitle(for printer: Printer) -> String {
        switch self {
        case .files:
            return printer.can("start") ? "Browse, search and start a print" : "Browse and search what is on it"
        case .bedMesh: return "The shape of this bed, as it measured itself"
        case .macros: return "What this printer's own setup says it does"
        case .skipObjects: return "Drop objects from this plate"
        case .console: return "G-code through the hub's safety checks"
        }
    }

    var icon: IconName {
        switch self {
        case .files, .bedMesh: return .layers
        case .macros, .console: return .terminal
        case .skipObjects: return .plus
        }
    }

    var accessibilityIdentifier: String {
        switch self {
        case .files: return "openFiles"
        case .bedMesh: return "openBedMesh"
        case .macros: return "openPrinterSource"
        case .skipObjects: return "openSkip"
        case .console: return "openConsole"
        }
    }

    /// Every row this printer genuinely gets, in screen order.
    ///
    /// THE CAPABILITY IS THE ONLY GATE, deliberately. There is no second condition on tier: the hub
    /// strips every control capability from a watch-tier printer in `enforce_tier`, so checking the
    /// tier here as well would be a second source of truth for one fact, which is the bug class
    /// that produced this whole fault. `isOffline` is not a capability question -- an offline
    /// printer cannot answer anything -- and skipping needs a plate on the bed, which is a question
    /// about right now rather than about the machine.
    static func offered(for p: Printer) -> [PrinterToolRow] {
        guard !p.isOffline else { return [] }
        return allCases.filter { row in
            guard p.can(row.capability) else { return false }
            return row == .skipObjects ? p.state.isActiveJob : true
        }
    }
}

/// What a printer can and cannot do, in plain English, READ OFF ITS OWN CAPABILITIES.
///
/// About the chip on a Bambu A1 that reads "Control", and about the word itself
///
/// Both are the same complaint. `CapabilityTier` already carries a `summary` for each tier, but it
/// is shown exactly once, on the pairing screen, and never again -- and worse, it is WRONG for his
/// printer: the `full` summary claims files, the `control` summary does not mention them, and the
/// A1 is `control` AND has files. A static sentence per tier cannot describe a machine, because the
/// tier is a three-way bucket and the capabilities are the facts.
///
/// So the explanation is built from the capabilities instead. That makes it true for every printer,
/// drops the jargon out of the body text, and uses the same single source of truth as the rows.
enum PrinterAbilities {
    /// Plain-English phrase per capability, in the order a customer would care about. `status` is
    /// deliberately absent: every printer has it, so naming it says nothing.
    private static let phrases: [(cap: String, text: String)] = [
        ("camera", "see its camera"),
        ("pause", "pause a print"),
        ("resume", "resume a print"),
        ("stop", "stop a print"),
        ("temps", "change the nozzle and bed heat"),
        ("speed", "change how fast it prints"),
        ("fans", "control its fans"),
        ("light", "turn its light on and off"),
        ("files", "browse the files on it"),
        ("start", "start a print from a file on it"),
        ("jog", "move the head"),
        ("extrude", "load and unload filament"),
        ("calibrate", "run its calibrations"),
        ("gcode_console", "send G-code"),
        ("bed_mesh", "see the shape of its bed"),
        ("macros", "read its own settings and macros"),
        ("skip_objects", "drop objects from a running plate"),
    ]

    /// Only the absences a customer would go looking for. Deliberately NOT every missing capability: a
    /// list of seventeen things a printer cannot do is a wall, and `jog`/`console`/`calibrate` are not
    /// things anyone taps a chip to ask about. The user's own question was about what he CAN do.
    private static let notable = ["camera", "files", "start", "bed_mesh", "macros", "skip_objects"]

    static func can(_ p: Printer) -> [String] { phrases.filter { p.can($0.cap) }.map { $0.text } }

    static func cannot(_ p: Printer) -> [String] {
        phrases.filter { notable.contains($0.cap) && !p.can($0.cap) }.map { $0.text }
    }

    /// "See its camera, pause a print and stop a print." -- a sentence, not a bullet list, because
    /// it is read on a phone.
    static func sentence(_ items: [String]) -> String {
        guard !items.isEmpty else { return "" }
        let joined: String
        if items.count == 1 {
            joined = items[0]
        } else {
            joined = items.dropLast().joined(separator: ", ") + " and " + items[items.count - 1]
        }
        return joined.prefix(1).uppercased() + String(joined.dropFirst()) + "."
    }
}

/// A printer's page: live view, full status, the controls that make sense right now (every
/// one routed through the hub's state-bound `commands` endpoint), files, skip objects,
/// console, analytics charts, settings, and Remove printer.
struct PrinterDetailView: View {
    let printerId: String
    /// True when this page IS the Printers tab (one printer), so the tab's own bar -- title, Alerts, Settings -- is
    /// already full and this page must not add an icon to it. See the comment on the toolbar below.
    var isTabRoot = false
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore

    /// When the printer went missing from the store, if it has. "Not found" is shown only once it has STAYED missing
    /// for `PrinterPageLogic.missingGrace` with the hub answering: a refresh, a route switch or a reconnect can drop it
    /// for a moment, and flashing an error for that is a lie (the SV08 page did).
    @State private var missingSince: Date?
    @State private var now = Date()

    var body: some View {
        let present = store.printer(id: printerId) != nil
        Group {
            if let hub = app.hub, present {
                PrinterDetailContent(printerId: printerId, hub: hub, store: store, isTabRoot: isTabRoot)
            } else if PrinterPageLogic.showsNotFound(missingSince: missingSince, now: now, storeReady: store.phase == .ready) {
                VStack(spacing: 12) {
                    MessageCard(icon: .printer, title: "Printer not found", message: "It may have been removed.")
                }
                .padding(Theme.pad)
                .frame(maxHeight: .infinity, alignment: .top)
                .ppScreen()
            } else {
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, maxHeight: .infinity).ppScreen()
                    .accessibilityIdentifier("printerPageReconnecting")
            }
        }
        .task(id: present) {
            guard !present else { missingSince = nil; return }
            if missingSince == nil { missingSince = Date() }
            while !Task.isCancelled && store.printer(id: printerId) == nil {
                now = Date()
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
        .stallProbe("printerDetail")
    }
}

/// The printer page is built in three turns of the main thread rather than one (`PrinterDetailContent.stage`).
enum PrinterPageStages {
    static let initial = 0
    /// The print controls and the printer's panels (temperatures, bed, files, macros).
    static let controls = 1
    /// The tools, the charts, the alerts and the settings at the foot of the page.
    static let everything = 2
    /// Between stages: about two frames, so each stage is drawn before the next is built.
    static let pause: UInt64 = 30_000_000
}

/// The printer page's one rule about a missing printer, pure so a test can hold it.
enum PrinterPageLogic {
    /// Long enough to outlast a refresh or a route switch (one look at the hub), short enough that a printer that really was
    /// removed says so.
    static let missingGrace: TimeInterval = 8

    static func showsNotFound(missingSince: Date?, now: Date, storeReady: Bool) -> Bool {
        guard storeReady, let since = missingSince else { return false }
        return now.timeIntervalSince(since) >= missingGrace
    }
}

private struct PrinterDetailContent: View {
    let printerId: String
    let store: HubStore
    let hub: HubAPI
    let isTabRoot: Bool
    @EnvironmentObject private var app: AppModel
    @Environment(\.dismiss) private var dismiss

    @State private var showRemove = false
    @State private var showSettings = false
    @State private var showFiles = false
    @State private var showSkip = false
    @State private var showConsole = false
    @State private var showBedMesh = false
    @State private var showSource = false
    @State private var showAbilities = false
    /// The camera screen to open, and the recording it opens on (the last print's, when opened from its last picture; nil
    /// opens it live). ONE item, so the cover is handed both together: a separate `@State` for the job was read stale by the
    /// cover's content and opened live (caught by `CameraCardLastPrintUITests`).
    @State private var fullScreenCamera: CameraOpening?
    /// The last print's final picture, shown on the camera card while nothing is printing (`LastPrintShot`).
    @State private var lastShot: LastPrintShot?
    /// The customer pressed "Live" on that picture. Reset when a newer print's picture arrives.
    @State private var wantsLiveCamera = false
    @State private var analytics: PrinterAnalytics?
    /// Reels in this printer's slots. `nil` until asked; an empty slot list once asked and there is nothing --
    /// which is the ORDINARY answer for a printer whose reels the customer has not set up, and for a hub too old
    /// to have the route at all. Neither is an error and neither says anything on screen.
    @State private var filament: PrinterFilament?
    @State private var correcting: PrinterFilament.Slot?
    /// What the printer answers to: the Macros section's buttons and the Z offset's Save. Asked once per printer.
    @State private var catalog: CommandCatalog?
    @State private var catalogAsked = false
    /// HOW MUCH OF THE PAGE IS BUILT YET (responsiveness audit). The page is some thirty cards, and building every one in the same
    /// main-thread turn as the tap held the main thread for 375-512 ms on an SV08. So the part he sees first (the header,
    /// reels, camera, status) is built with the tap, and the cards below it in two later turns, one frame apart, each well under
    /// the 250 ms the responsiveness tour allows. Everything is still there a moment later, in the same order; nothing is left
    /// out. See `PrinterPageStages`.
    @State private var stage = PrinterPageStages.initial

    init(printerId: String, hub: HubAPI, store: HubStore, isTabRoot: Bool) {
        self.printerId = printerId
        self.isTabRoot = isTabRoot
        self.store = store
        self.hub = hub
    }

    private var printer: Printer? { store.printer(id: printerId) }

    @State private var tops: [PrinterSection: CGFloat] = [:]
    @State private var current: PrinterSection = .now
    @State private var toast: String?
    @State private var more: MoreSection.Row?
    @State private var showBell = false
    @State private var showAppSettings = false

    var body: some View {
        ScrollViewReader { proxy in
            VStack(spacing: 0) {
                if let p = printer {
                    VStack(spacing: 10) {
                        PrinterPageStatusRow(printer: p, store: store, route: app.currentRouteKind)
                        SectionJumpBar(current: current) { s in
                            current = s
                            withAnimation(.easeInOut(duration: 0.25)) { proxy.scrollTo("section-\(s.rawValue)", anchor: .top) }
                        }
                    }
                    .padding(.horizontal, Theme.pad).padding(.top, 4).padding(.bottom, 8)
                }
                ScrollView {
                    if let p = printer { sections(p) }
                }
                .coordinateSpace(name: "printerPage")
                .onPreferenceChange(SectionTopKey.self) { t in
                    tops = t
                    let c = SectionScroll.current(tops: t, line: 40)
                    if c != current { current = c }
                }
            }
            .onAppear { consumeSectionRequest(proxy) }
            .onChange(of: app.openSection) { _, _ in consumeSectionRequest(proxy) }
        }
        // PAUSE / STOP / LIGHT PINNED at the bottom while a print runs (phone-02), above the tab bar.
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if let p = printer, p.state.isActiveJob, p.tier != .watch {
                PrintBar(printerId: printerId, store: store, hub: hub,
                         hubReachable: { [weak store] in !(store?.overviewState.hubUnreachable(now: Date(), staleAfter: 30) ?? false) },
                         onNotConnected: { t in toast = t })
                    .padding(.horizontal, Theme.pad).padding(.top, 10).padding(.bottom, 8)
                    .background(Theme.bg.ignoresSafeArea(edges: .bottom).overlay(alignment: .top) { Rectangle().fill(Theme.border).frame(height: 1) })
                    .uiProbe("pinnedPrintBar")
            }
        }
        .overlay(alignment: .bottom) {
            if let toast {
                RDToast(text: toast).padding(.bottom, 90)
                    .task { try? await Task.sleep(nanoseconds: 4_000_000_000); self.toast = nil }
            }
        }
        .sheet(item: $more) { row in moreSheet(row) }
        .ppScreen()
        .task {
            // One stage per frame: a short sleep lets the frame with the previous stage reach the screen first.
            while stage < PrinterPageStages.everything {
                try? await Task.sleep(nanoseconds: PrinterPageStages.pause)
                if Task.isCancelled { return }
                stage += 1
            }
        }
        // THE SAME TOP BAR AS THE MOCKUP (phone-02): back, the printer's name, the bell and the gear. A pushed page owns its bar;
        // with one printer this page IS the Printers tab, whose bar is already drawn by the tab. "Ask about this printer" moved
        // into More, where it has room.
        .modifier(PrinterPageBar(enabled: !isTabRoot, title: printer?.name ?? "Printer", alertsRead: app.alertsRead, store: store,
                                 onBack: { stallMark("pageBack"); dismiss() }, onAlerts: { showBell = true }, onSettings: { showAppSettings = true }))
        .sheet(isPresented: $showBell) { AlertsView() }
        .sheet(isPresented: $showAppSettings) { SettingsView(openAdvanced: false) }
        .sheet(isPresented: $showRemove) {
            if let p = printer { RemovePrinterView(printer: p) { dismiss() } }
        }
        .sheet(isPresented: $showSettings) { if let p = printer { PrinterSettingsView(printer: p) } }
        .sheet(isPresented: $showAbilities) {
            if let p = printer {
                PrinterAbilitiesSheet(printer: p).presentationDetents([.medium])
            }
        }
        .sheet(isPresented: $showFiles) { if let p = printer { FilesView(printer: p, hub: hub, store: store) } }
        .sheet(isPresented: $showSkip) {
            // The plate map (phone-03b); a crowded plate opens the full skip screen from inside it.
            if let p = printer { SkipObjectSheet(printer: p, hub: hub, store: store).presentationDetents([.large]) }
        }
        .sheet(isPresented: $showConsole) { ConsoleView(printerId: printerId) }
        .sheet(isPresented: $showBedMesh) {
            if let p = printer {
                // Every sheet has a Close: a swipe down on a long scrolled list scrolls it instead of closing it.
                NavigationStack {
                    BedMeshScreen(printerId: p.id, printerName: p.name)
                        .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { showBedMesh = false } } }
                }
            }
        }
        .sheet(isPresented: $showSource) {
            if let p = printer {
                NavigationStack {
                    PrinterSourceScreen(printerId: p.id, printerName: p.name, hub: { [weak app] in app?.hub })
                        .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { showSource = false } } }
                }
            }
        }
        .fullScreenCover(item: $fullScreenCamera) { open in
            if let p = printer { CameraFullScreenView(printer: p, camera: open.camera, jobId: open.jobId) }
        }
        .sheet(item: $correcting) { slot in
            FilamentCorrectSheet(slot: slot, printerId: printerId,
                                 showSlotLabel: filament?.showsSlotLabels ?? false, hub: hub) {
                Task { await loadFilament() }
            }
            .presentationDetents([.medium, .large])
        }
        .task { await store.reload(id: printerId) }
        .task(id: printerId) {
            guard printer?.can("gcode_console") == true else { catalogAsked = true; return }
            catalog = try? await hub.commandCatalog(printerId: printerId)
            catalogAsked = true
        }
        // Keyed on the printer's state so both are re-asked when a print starts or ends. A print ending is
        // exactly when a reel's figure changes, because the hub settles the finished print before it answers.
        // Keyed on the state too: a print ending is when there is a new last picture to show.
        .task(id: printer?.state) {
            guard let p = printer, !p.state.isActiveJob, !p.cameras.isEmpty else { return }
            var shot = await LastPrintShot.load(hub: hub, printerId: p.id)
            // THE HUB CLOSES THE RECORDING ON ITS NEXT TICK, a few seconds after the print ends, so a page that was open
            // when the print ended asked too early, got nothing, and never asked again (UX sweep). Ask again for a short
            // while.
            var tries = 0
            while shot == nil, tries < 8, !Task.isCancelled, await LastPrintShot.closing(hub: hub, printerId: p.id) {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                tries += 1
                shot = await LastPrintShot.load(hub: hub, printerId: p.id)
            }
            guard !Task.isCancelled else { return }
            if shot?.recording.jobId != lastShot?.recording.jobId { wantsLiveCamera = false }
            lastShot = shot
        }
        .task(id: printer?.state) {
            await loadFilament()
            guard let p = printer, p.state.isActiveJob else { analytics = nil; return }
            analytics = try? await hub.analytics(printerId: p.id)
        }
    }

    /// The four sections, in order, each tagged so the jump bar can find it and tell which one is in view.
    @ViewBuilder private func sections(_ p: Printer) -> some View {
        // A VStack, not lazy: the jump bar must be able to scroll to a section that is not on screen yet. The page is
        // still built in stages (`PrinterPageStages`), which is what keeps the first frame quick.
        VStack(alignment: .leading, spacing: 12) {
            sectionAnchor(.now)
            NowSection(printer: p, store: store, hub: hub, isTabRoot: isTabRoot,
                       camera: Group { if let cam = p.cameras.first, PrinterCameraCard.showsLive(for: p) { cameraCard(cam, printer: p) } },
                       onOpenCamera: { cam in fullScreenCamera = CameraOpening(camera: cam, jobId: nil) },
                       onPrintSomething: { app.arrivals.openMakeTab = true })
            PrinterReadyToPrint(printer: p)
            if stage < PrinterPageStages.controls {
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.vertical, 20)
                    .accessibilityIdentifier("printerPageBuilding")
            } else {
                sectionHeader(.control)
                ControlSection(printer: p, store: store, hub: hub, zOffsetSave: catalog?.zOffsetSave, openSkip: { showSkip = true })
                sectionHeader(.filament)
                FilamentSection(printer: p, store: store, hub: hub, catalog: catalog, filament: filament,
                                onFilamentChanged: { await loadFilament() }) { filamentCard(p) }
            }
            if stage >= PrinterPageStages.everything {
                sectionHeader(.more)
                MoreSection(printer: p, filesCount: nil) { row in openMore(row, p) }
            }
        }
        .padding(.horizontal, Theme.pad)
        .padding(.bottom, 30)
    }

    private func sectionAnchor(_ s: PrinterSection) -> some View {
        Color.clear.frame(height: 0).id("section-\(s.rawValue)")
            .background(GeometryReader { g in
                Color.clear.preference(key: SectionTopKey.self, value: [s: g.frame(in: .named("printerPage")).minY])
            })
    }

    private func sectionHeader(_ s: PrinterSection) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            sectionAnchor(s)
            Text(s.title.uppercased()).font(.pp(.semibold, 12, relativeTo: .caption)).kerning(0.6).foregroundStyle(Theme.muted)
                .padding(.top, 14).padding(.horizontal, 4)
                .accessibilityAddTraits(.isHeader)
        }
    }

    private func openMore(_ row: MoreSection.Row, _ p: Printer) {
        switch row {
        case .files: showFiles = true
        case .bedMesh: showBedMesh = true
        case .console: showConsole = true
        case .settings: showSettings = true
        case .remove: showRemove = true
        case .macros: showSource = true
        case .ask: AskAbout.post(.printer(name: p.name))
        case .calibration, .charts, .config: more = row
        }
    }

    @ViewBuilder private func moreSheet(_ row: MoreSection.Row) -> some View {
        if let p = printer {
            NavigationStack {
                ScrollView {
                    VStack(spacing: 14) {
                        switch row {
                        case .calibration: CalibrationEntryCard(printer: p)
                        case .charts:
                            PrinterStatusSection(printer: p, route: app.currentRouteKind,
                                                 retryControls: { [hub, store] in
                                                     await ControlsRetry.run(printerId: p.id, hub: hub, store: store)
                                                 })
                            if p.can("temps") { TempGraphCard(printer: p, hub: hub) }
                            PrinterAnalyticsSection(printer: p, analytics: analytics)
                        case .config:
                            PrinterPanels(printerId: printerId, hub: hub, store: store, catalog: catalog, catalogAsked: catalogAsked,
                                          openConsole: { more = nil; showConsole = true }, openSource: { more = nil; showSource = true })
                        default: EmptyView()
                        }
                    }
                    .padding(Theme.pad)
                }
                .ppScreen()
                .navigationTitle(row == .charts ? "Charts" : (row == .config ? "Config" : "Calibration"))
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { more = nil } } }
            }
        }
    }

    /// A card asked for a section of THIS page (Load filament -> Filament, Skip that object -> the plate map).
    private func consumeSectionRequest(_ proxy: ScrollViewProxy) {
        guard let r = app.openSection, r.printerId == printerId else { return }
        app.openSection = nil
        // The later sections are built a frame or two after the page; jump once they exist.
        Task { @MainActor in
            while stage < PrinterPageStages.everything { try? await Task.sleep(nanoseconds: PrinterPageStages.pause) }
            try? await Task.sleep(nanoseconds: PrinterPageStages.pause * 2)      // let the last section be laid out first
            current = r.section
            withAnimation { proxy.scrollTo("section-\(r.section.rawValue)", anchor: .top) }
            if r.openSkip { showSkip = true }
        }
    }

    /// `try?` on purpose. A hub without the filament route answers 404, and a customer with no reels set up gets
    /// an empty slot list; both mean "there is nothing to show here", and neither is worth a word on screen. What
    /// it must never do is leave a stale figure up, so a failure clears to nil rather than keeping the last one.
    private func loadFilament() async {
        filament = try? await hub.printerFilament(printerId: printerId)
    }

    // MARK: Sections

    /// The loaded-filament card: the swatches the printer reports, and under them what is left on each reel.
    ///
    /// OUR RECORDS DRIVE THE ROWS, not the printer's slot report. The rows appear whenever the hub ANSWERED,
    /// which is what makes this work on a printer that names no slots at all: a real Sovol SV08 Max reports
    /// `print_task_config` and `filament_detect` as `{}`, so it has no swatches and no slots, and the hub still
    /// tracks its filament to 0.0008% of the slicer's plan. Hanging the rows off the slot report would have given
    /// the feature only to printers that already half-do it themselves.
    ///
    /// `filament == nil` means the hub never answered -- an old hub without the route -- and then nothing is
    /// offered, because an edit that cannot work is worse than no edit.
    private func filamentCard(_ p: Printer) -> some View {
        Group {
            // The swatches are the Filament section's slot rows now; this card keeps what is left on each reel.
            if filament != nil {
                Card(padding: 12) {
                    VStack(alignment: .leading, spacing: 0) {
                        if let filament {
                            FilamentLeftRows(filament: filament, onCorrect: { correcting = $0 }, onFullness: { slot, fraction in
                                // The hub answers with the updated slot row: put it in place of the old one.
                                let updated = try await hub.setFullness(printerId: printerId, slot: slot.slot, fraction: fraction)
                                if var f = self.filament, let i = f.slots.firstIndex(where: { $0.slot == updated.slot }) {
                                    f.slots[i] = updated
                                    self.filament = f
                                }
                            })
                            // The customer's Spoolman spools, only on a printer the hub says has Spoolman (most never will).
                            if filament.spoolman?.available == true {
                                SpoolmanSpoolsSection(printerId: printerId, hub: { [hub] in hub })
                            }
                        }
                    }
                }
            }
        }
    }

    private func header(_ p: Printer) -> some View {
        Card {
            HStack(spacing: 14) {
                PrinterSlot(printer: p, width: 84, height: 63)
                VStack(alignment: .leading, spacing: 6) {
                    Text("\(p.brand) \(p.model)").font(.ppCaption).foregroundStyle(Theme.muted)
                    HStack(spacing: 8) {
                        StatusChip(state: p.isOffline ? .offline : p.state)
                        // TAPPING IT NOW EXPLAINS IT. It was a bare label, and the user tapped it twice and got nothing A
                        // chip that looks tappable and is inert is worse than either a working control or plain text, so it
                        // became the control it already looked like.
                        Button { showAbilities = true } label: { TierChip(tier: p.tier) }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("openTierExplanation")
                            .accessibilityLabel("\(p.tier.title) pairing. What this printer can do.")
                    }
                }
                Spacer(minLength: 0)
            }
        }
    }

    @ViewBuilder private func cameraCard(_ cam: Printer.Camera, printer p: Printer) -> some View {
        if let shot = lastShot, PrinterCameraCard.showsLastShot(for: p, shot: shot, wantsLive: wantsLiveCamera) {
            lastShotCard(cam, shot: shot)
        } else {
            Button { fullScreenCamera = CameraOpening(camera: cam, jobId: nil) } label: {
                LiveCameraView(camera: cam, active: true, opens: false)      // inside the button that opens the camera screen
                    .frame(height: 200)
                    .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                    .overlay(alignment: .bottomTrailing) {
                        Pill(text: "Live and playback", icon: .play, color: .white, style: .glass).padding(10)
                    }
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Open camera \(cam.name)")
        }
    }

    /// The last print's final picture (`LastPrintShot`). Tapping it opens the camera screen on that print, at its end, to
    /// scrub back through; "Live" switches the card to the live camera.
    private func lastShotCard(_ cam: Printer.Camera, shot: LastPrintShot) -> some View {
        Button { fullScreenCamera = CameraOpening(camera: cam, jobId: shot.recording.jobId) } label: {
            HubImage(url: shot.entry.frameUrl, contentMode: .fill, cropAnchor: cam.cropAnchor, placeholder: .camera, opens: false)
                .frame(height: 200)
                .frame(maxWidth: .infinity)
                .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                .overlay(alignment: .topLeading) {
                    Pill(text: "\(shot.title) · \(shot.ended())", icon: .history, color: .white, style: .glass).padding(10)
                }
                .overlay(alignment: .bottomTrailing) {
                    Pill(text: "Playback", icon: .play, color: .white, style: .glass).padding(10)
                }
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Last print, \(shot.title), \(shot.ended()). Open its playback.")
        .accessibilityIdentifier("lastPrintShot")
        .overlay(alignment: .bottomLeading) {
            Button { wantsLiveCamera = true } label: {
                Pill(text: "Live", icon: .camera, color: .white, style: .glass)
            }
            .buttonStyle(.plain)
            .padding(10)
            .accessibilityLabel("Show the live camera")
            .accessibilityIdentifier("cameraCardLive")
        }
    }

    private var watchOnlyNote: some View {
        Card {
            HStack(alignment: .top, spacing: 12) {
                LineIcon(name: .eye, size: 22, stroke: 1.8, color: Theme.infoBlue)
                VStack(alignment: .leading, spacing: 4) {
                    Text("Watch only").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text("This printer is paired for status and camera only, so there are no controls.")
                        .font(.ppBody).foregroundStyle(Theme.muted)
                }
            }
        }
    }

    /// THE BED MESH ONCE HAD NO DOOR. `BedMeshView` was in the app, finished, with nothing opening it
    /// That was fixed by offering the row to
    /// every printer, which traded a missing door for a dead one: on a Bambu A1 all four of these opened and
    /// refused. Both faults have the same shape and the same fix, which is that the rows a printer gets
    /// are decided from what its driver declares it can serve. `PrinterToolRow.offered(for:)` is now the
    /// single place that decides, and it is pure so a test can hold it to that.
    @ViewBuilder private func tools(_ p: Printer) -> some View {
        // Files, the bed mesh, the macros and the console are sections of the page now (`PrinterPanels`), each with its
        // full screen one tap in; a row here as well would be the same door twice. A watch-only printer has no panels, so
        // it keeps the read-only rows it is offered.
        let rows = PrinterToolRow.offered(for: p).filter { p.tier == .watch || $0 == .skipObjects }
        if !rows.isEmpty {
            Card(padding: 4) {
                VStack(spacing: 0) {
                    ForEach(rows) { row in
                        toolRow(row.title, row.subtitle(for: p), row.icon,
                                id: row.accessibilityIdentifier) { open(row) }
                    }
                }
            }
        }
    }

    private func open(_ row: PrinterToolRow) {
        switch row {
        case .files: showFiles = true
        case .bedMesh: showBedMesh = true
        case .macros: showSource = true
        case .skipObjects: showSkip = true
        case .console: showConsole = true
        }
    }

    private func toolRow(_ title: String, _ subtitle: String, _ icon: IconName, id: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                ZStack { Circle().fill(Theme.tintMark).frame(width: 40, height: 40); LineIcon(name: icon, size: 19, stroke: 1.8, color: Theme.mark) }
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
            .padding(12)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(id)
    }

    private func alertsCard(_ p: Printer) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                SectionLabel("Alerts")
                ForEach(p.alerts.reversed()) { a in
                    HStack(alignment: .top, spacing: 10) {
                        Circle().fill(a.level == .error ? Theme.danger : (a.level == .warn ? Theme.warning : Theme.info))
                            .frame(width: 8, height: 8).padding(.top, 6)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(a.text).font(.ppBody).foregroundStyle(Theme.text)
                            Text(Format.relative(a.at)).font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                }
            }
        }
    }

    private func settingsAndRemove(_ p: Printer) -> some View {
        VStack(spacing: 10) {
            Button { showSettings = true } label: {
                HStack(spacing: 8) { LineIcon(name: .settings, size: 18, stroke: 1.9, color: Theme.text); Text("Printer settings").font(.ppHeadline) }
                    .frame(maxWidth: .infinity)
            }
            .ppControl().controlSize(.large).accessibilityIdentifier("openPrinterSettings")
            Button { showRemove = true } label: {
                HStack(spacing: 8) { LineIcon(name: .trash, size: 18, stroke: 1.9, color: Theme.danger); Text("Remove printer").font(.ppHeadline).foregroundStyle(Theme.danger) }
                    .frame(maxWidth: .infinity)
            }
            .ppControl().controlSize(.large).accessibilityIdentifier("removePrinterButton")
        }
        .padding(.top, 8)
    }
}

/// What the tier chip says when you tap it. Built from the printer's capabilities, so it is true for
/// this machine rather than true for a bucket -- see `PrinterAbilities`.
///
/// The tier WORD is the title and nothing else leans on it. The body never uses it.
private struct PrinterAbilitiesSheet: View {
    let printer: Printer
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let can = PrinterAbilities.can(printer)
        let cannot = PrinterAbilities.cannot(printer)
        return ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(printer.name).font(.ppTitle).foregroundStyle(Theme.text)
                    Text("Paired for \(printer.tier.title.lowercased())").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                if !can.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel("What you can do from here")
                        Text(PrinterAbilities.sentence(can)).font(.ppBody).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("abilitiesCan")
                    }
                }
                if !cannot.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel("Not on this printer")
                        Text(PrinterAbilities.sentence(cannot)).font(.ppBody).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("abilitiesCannot")
                        // The reason, not an apology. A customer who knows WHY stops looking for a
                        // setting that was never there.
                        Text("This is what the printer itself lets PrinterPilot do. Nothing is switched off at this end.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                Button("Done") { dismiss() }.ppPrimary().accessibilityIdentifier("abilitiesDone")
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(Theme.pad + 4)
        }
        .ppScreen()
    }
}

/// WHETHER THE PRINTER'S PAGE DRAWS A LIVE CAMERA CARD. An offline printer has no live picture, and a card that looks live
/// (a frame, a "Live and playback" pill) over a machine that is switched off is a small lie. The camera stays one tap away in
/// the Cameras tab, where an offline printer is drawn as offline.
/// What the printer page's camera card opens: which camera, and on which recording (nil = live).
struct CameraOpening: Identifiable {
    let camera: Printer.Camera
    let jobId: String?
    var id: String { "\(camera.id)|\(jobId ?? "live")" }
}

enum PrinterCameraCard {
    static func showsLive(for printer: Printer) -> Bool { !printer.isOffline }

    /// Whether the card shows the last print's final picture rather than the live camera (`LastPrintShot`): only when
    /// nothing is printing or paused, there is a finished print to show, and the customer has not asked for live.
    static func showsLastShot(for printer: Printer, shot: LastPrintShot?, wantsLive: Bool) -> Bool {
        !printer.state.isActiveJob && shot != nil && !wantsLive
    }
}

/// The printer page's own top bar: a back chip where the mark sits on a tab, the name, the bell and the gear (phone-02).
private struct PrinterPageBar: ViewModifier {
    let enabled: Bool
    let title: String
    /// Observed here (not required from the environment), so the bell's count updates and a page hosted on its own still draws.
    @ObservedObject var alertsRead: AlertReadState
    let store: HubStore
    let onBack: () -> Void
    let onAlerts: () -> Void
    let onSettings: () -> Void

    func body(content: Content) -> some View {
        if enabled {
            content
                .appTopBar(title: title, items: PPTopBar.items(alertCount: alertsRead.unreadCount(AlertFeed.items(printers: store.printers, droppedOffline: store.droppedOffline)), onAlerts: onAlerts, onSettings: onSettings)) {
                    Button(action: onBack) {
                        LineIcon(name: .back, size: 20, stroke: 2, color: Theme.text)
                            .frame(width: 38, height: 38)
                            .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(RD.secFill))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Back")
                    .accessibilityIdentifier("printerPageBack")
                }
                .environment(\.appChromeStyle, PPTopBar.style)
        } else {
            content
        }
    }
}
