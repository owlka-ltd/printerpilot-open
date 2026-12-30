import SwiftUI

/// The first tab. Exception-first: "Do I need to act?" before "what is every machine doing?".
/// Needs you, then On track, then Ready. Alerts have no tab: the strip is their content and the bell
/// opens the full list.
///
/// THERE IS NO CAMERAS SEGMENT ANY MORE. Each printing card carries its camera on the right and the camera's flagged timeline as its
/// progress bar; the full-screen camera (live, First problem, Jump to layer, the flags) opens from the card's camera.
struct PrintersView: View {
    /// True while the Printers tab is the selected tab (cameras only stream while visible).
    let isActive: Bool
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var arrivals: ArrivalsModel
    @EnvironmentObject private var alertsRead: AlertReadState
    @State private var showSettings = false
    @State private var settingsAdvanced = false
    @State private var showAdd = false
    @State private var showAlerts = false
    @State private var showManage = false
    /// The camera or Issues a card opened, held HERE so it survives the card (review B5).
    @State private var cardPresented: CardPresentation?
    /// Explicit, so an alert or a Live Activity can push a printer onto it. It used to be
    /// implicit (NavigationLink values only), which meant nothing outside the view could navigate.
    ///
    /// A plain array of printer ids, not a `NavigationPath`: a path cannot be read back, and the last id has to be kept
    /// so the page can be reopened after iOS ends the app in the background (see `OpenPrinterRestore`).
    @State private var path: [String] = []
    @SceneStorage("pp.openPrinter") private var openPrinterId = ""

    var body: some View {
        NavigationStack(path: $path) {
            statusContent
            .ppScreen()
            .ppTabToolbar(title: "Printers",
                          subtitle: subtitle,
                          alertCount: unreadAlerts,
                          onAlerts: { showAlerts = true },
                          onSettings: { showSettings = true })
            .navigationDestination(for: String.self) { id in
                PrinterDetailView(printerId: id)
            }
        }
        .modifier(CardPresentationHost(presented: $cardPresented, store: store))
        // KEYED ON BOTH, and that is two separate bugs avoided.
        //
        // A TabView builds a tab's content only when it is selected, so an alert tapped from the
        // Jobs tab switches the selection to Printers -- and this view first EXISTS at that
        // moment, too late to have observed the change. `.task` covers that.
        //
        // And at a cold launch from a notification the printers have not arrived yet, so there is
        // nothing to push onto; keying on the count re-runs it when they do.
        .task(id: "\(app.showPrinterId ?? "-")|\(store.printers.count)") { consumePendingPrinter(); restoreOpenPrinter() }
        .onChange(of: path) { _, now in openPrinterId = now.last ?? "" }
        .sheet(isPresented: $showSettings, onDismiss: { settingsAdvanced = false; arrivals.settingsDidDismiss() }) { SettingsView(openAdvanced: settingsAdvanced) }
        .sheet(isPresented: $showAdd) { AddPrinterFlowView() }
        .sheet(isPresented: $showManage) { ManagePrintersView(onAdd: { showManage = false; showAdd = true }) }
        .sheet(isPresented: $showAlerts) { AlertsView() }
        // THE FAILURE ALERT, ONE SCREEN (phone-05), from a "check needed" notification or card. If the hub no longer has the
        // card (it was dealt with meanwhile) the printer's page is shown instead, so a tap never lands nowhere.
        .fullScreenCover(item: Binding(get: { app.openAlert.flatMap { r in r.card(in: store.overviewState.overview).map { (r, $0) } }.map { OpenAlertCard(card: $0.1) } },
                                       set: { if $0 == nil { app.openAlert = nil } })) { open in
            if let hub = app.hub { FailureAlertView(card: open.card, store: store, hub: hub) }
        }
        .onChange(of: app.openAlert) { _, r in
            guard let r, r.card(in: store.overviewState.overview) == nil, store.overviewState.overview != nil else { return }
            app.openAlert = nil
            app.showPrinter(r.printerId)
        }
    }

    /// Show the printer something asked for: an alert row, a notification tap, a Live Activity or
    /// a widget. ONE PRINTER MEANS WE ARE ALREADY THERE -- `statusContent` collapses this tab INTO
    /// that printer's page, so pushing it would stack the same screen on itself.
    ///
    /// An id matching no printer is consumed and does nothing, which is the right answer for a
    /// notification about a printer that has since been removed.
    /// "Next up: <name>" for a printer's card, from the queue forecast. nil when the hub has nothing next for it.
    private func nextUpText(_ p: Printer) -> String? {
        queue.nextUp(for: p.id).map { QueueText.nextUp($0.entry, doneBy: $0.doneBy) }
    }

    private func consumePendingPrinter() {
        guard let id = app.showPrinterId else { return }
        #if DEBUG
        StallLog.screen("printersNav", "consume \(id): \(store.printers.count) printers, path \(path)")
        #endif
        // Hold it rather than spend it: the printers have not loaded yet, and consuming now would
        // land a notification tap on the list instead of the printer it was about.
        guard !store.printers.isEmpty else { return }
        if store.printers.count > 1, store.printers.contains(where: { $0.id == id }) {
            path = [id]
        }
        showAlerts = false
        showSettings = false; showAdd = false; showManage = false
        cardPresented = nil
        app.showPrinterId = nil
    }

    /// After iOS ended the app in the background: push the printer that was open, once the printers have loaded.
    private func restoreOpenPrinter() {
        let ids = store.printers.map(\.id)
        if path.isEmpty, let id = OpenPrinterRestore.idToReopen(stored: openPrinterId, printerIds: ids,
                                                                 pendingRequest: app.showPrinterId) {
            path = [id]
        } else if OpenPrinterRestore.shouldForget(stored: openPrinterId, printerIds: ids) {
            openPrinterId = ""
        }
    }

    /// THE BADGE IS UNREAD, NOT TOTAL. It used to be every alert the hub was holding, so the only
    /// way to clear it was Clear, which deletes them on the hub.
    private var unreadAlerts: Int {
        alertsRead.unreadCount(AlertFeed.items(printers: store.printers, droppedOffline: store.droppedOffline))
    }

    /// Short enough to sit beside the toolbar pill without clipping. What the customer acts on:
    /// how many printers need them, else how many there are. The refresh time and the route
    /// were dropped from here; the route is on each printer's page.
    private var subtitle: String {
        // The verdict line says it, in the hub's words, so the bar does not say it a second time.
        if hubOverview != nil { return "" }
        let total = store.printers.count
        guard total > 0 else { return "" }
        let needs = PrinterGroups.needsYou(printers: store.printers, droppedOffline: store.droppedOffline,
                                           dealtWith: store.dealtWith).count
        if needs > 0 { return needs == 1 ? "1 needs you" : "\(needs) need you" }
        return total == 1 ? "1 printer" : "\(total) printers"
    }

    // MARK: Status

    @ViewBuilder private var statusContent: some View {
        if app.isConfigured, store.printers.count == 1, let only = store.printers.first {
            // One printer: Printers IS that printer's page. Same tab, same words, nothing moves.
            // The add / manage buttons must stay reachable here too, or an owner of one printer has no
            // way to add a second one now that the bar no longer carries a plus.
            PrinterDetailView(printerId: only.id, isTabRoot: true)
                // The bar's refresh button is gone, so this is the only manual refresh a one-printer
                // owner has. The environment action reaches the detail page's own ScrollView.
                .refreshable { await store.refresh() }
                .safeAreaInset(edge: .bottom) {
                    PrinterListActions(onAdd: { showAdd = true }, onManage: { showManage = true })
                        .padding(.horizontal, Theme.pad).padding(.vertical, 6)
                }
        } else {
            ScrollView {
                VStack(spacing: 14) {
                    fleet
                    if app.isConfigured {
                        PrinterListActions(onAdd: { showAdd = true }, onManage: { showManage = true })
                            .padding(.top, 6)
                    }
                }
                    .padding(.horizontal, Theme.pad)
                    .padding(.bottom, 24)
            }
            .refreshable { await store.refresh() }
        }
    }

    /// A phone with no relay pairing cannot reach a Mac from anywhere but its Wi-Fi, and "check your Mac is on" would
    /// send the customer to look at a machine that is fine. So say what is true, and offer the way in.
    /// NOTE: "has to happen on the same Wi-Fi" is true TODAY and stops being true when pairing by account lands;
    /// that change must rewrite this sentence in the same commit.
    @ViewBuilder private var notConnectedYet: some View {
        // A measured fact about this phone (Local Network switched off, an unopenable saved address, a damaged
        // pairing) comes first: it names the one thing the customer can change, and "same Wi-Fi" would not help them.
        if let measured = HubRouting.measuredProblem(relayProblem: app.connectionProblem,
                                                     localNetworkDenied: app.localNetworkDenied,
                                                     savedAddressRefused: app.savedAddressRefused) {
            MessageCard(icon: .wifi, title: "Something on this iPhone is stopping the connection",
                        message: measured, actionTitle: "Try again") { Task { await store.refresh() } }
        }
        MessageCard(icon: .wifi, title: "PrinterPilot isn't connected to your Mac yet",
                    message: "The first connection has to happen on the same Wi-Fi as your Mac. Once that's done, it works from anywhere.",
                    actionTitle: "Look for my Mac") { showSettings = true }
        EnterPairCodeCard(onDone: { Task { await store.refresh() } }, firstConnect: true)
    }

    /// What to say while there are no printers: connecting, or a settled failure. See `ConnectionDisplay`.
    private var connectionDisplay: ConnectionDisplay? {
        let measured = HubRouting.measuredProblem(relayProblem: app.connectionProblem,
                                                  localNetworkDenied: app.localNetworkDenied,
                                                  savedAddressRefused: app.savedAddressRefused) != nil
        return ConnectionDisplay.resolve(
            phase: store.phase, hasPrinters: !store.printers.isEmpty,
            failureMayBeShown: store.failureMayBeShown,
            confirmed: ConnectionDisplay.isConfirmed(error: store.lastError, relayPaired: app.relayPaired,
                                                     measuredProblem: measured))
    }

    /// The hub's answer, when there is one to draw (live, or kept from last launch while the hub has not answered yet).
    /// Nil from a hub too old to serve it: then the screen below works "Needs you" out itself, as it always did.
    private var hubOverview: HubOverview? {
        let s = store.overviewState
        guard app.isConfigured, !s.unsupported, let o = s.overview else { return nil }
        return (store.printers.isEmpty && s.lastKnownPrinters.isEmpty) ? nil : o
    }

    @ViewBuilder private var fleet: some View {
        if let o = hubOverview {
            PrintersHome(isActive: isActive, store: store, overview: o,
                         onOpenPrint: { arrivals.openPrint = $0 }, nextUp: { nextUpText($0) })
        } else {
            legacyFleet
        }
    }

    /// THE OLD PRINTERS LIST, kept only for a hub that predates `GET /v1/overview` (and until the first answer arrives on a
    /// first launch). It works out "Needs you" in the app (`PrinterGroups.needsYou`).
    @ViewBuilder private var legacyFleet: some View {
        if !app.isConfigured {
            // First launch with no hub: signing in is right here, not behind a button and a settings page.
            ConnectAccountCard(onAdvanced: { settingsAdvanced = true; showSettings = true })
        } else if let display = connectionDisplay {
            switch display {
            case .connecting:
                ConnectingCard()
            case .failed(let message):
                if app.relayPaired {
                    // The heading says "Can't reach the hub" only here, once the failure is settled (confirmed, or 60 s
                    // of trying). The body is unchanged: it explains why a saved address could not be used.
                    MessageCard(icon: .wifi, title: "Can't reach the hub",
                                message: [message, HubRouting.failureHint(route: app.route, relayPaired: app.relayPaired,
                                                                          relayProblem: app.connectionProblem,
                                                                          localNetworkDenied: app.localNetworkDenied,
                                                                          savedAddressRefused: app.savedAddressRefused)]
                                    .filter { !$0.isEmpty }.joined(separator: " "),
                                actionTitle: "Try again") { Task { await store.refresh() } }
                } else {
                    notConnectedYet
                }
                if store.retrying {
                    Text("Checking again…").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        } else if store.printers.isEmpty {
            MessageCard(icon: .printer, title: "No printers yet",
                        message: "Add your first printer. We will look for it on your Wi-Fi.",
                        actionTitle: "Add printer") { showAdd = true }
        } else {
            let needs = PrinterGroups.needsYou(printers: store.printers, droppedOffline: store.droppedOffline,
                                               dealtWith: store.dealtWith)
            StaleNote(store: store)
            let onTrack = PrinterGroups.onTrack(store.printers)
            let ready = PrinterGroups.ready(store.printers)
            let offline = PrinterGroups.offline(store.printers)
            if !needs.isEmpty, let hub = app.hub {
                NeedsYouStrip(items: needs, hub: hub, store: store)
            }
            // Stopped prints keep their Needs you row (the alert, Resume) and get the full card under it, with no new heading.
            let stopped = PrinterGroups.stoppedWithJob(store.printers)
            if !stopped.isEmpty {
                VStack(spacing: 10) {
                    ForEach(stopped) { p in
                        OnTrackCard(printer: p, isActive: isActive,
                                    onOpenPrint: { arrivals.openPrint = $0 }, nextUp: nextUpText(p))
                    }
                }
            }
            if !onTrack.isEmpty {
                VStack(spacing: 10) {
                    SectionLabel("On track").accessibilityAddTraits(.isHeader)
                    // The card holds its own links: the name and the printer photo open the printer's page, the render opens
                    // the model in Make, the camera opens the full-screen camera, and the timeline is dragged, so the
                    // card cannot be one big link any more.
                    ForEach(onTrack) { p in
                        OnTrackCard(printer: p, isActive: isActive,
                                    onOpenPrint: { arrivals.openPrint = $0 }, nextUp: nextUpText(p))
                    }
                }
            }
            if !ready.isEmpty || !offline.isEmpty {
                VStack(spacing: 8) {
                    SectionLabel("Ready").accessibilityAddTraits(.isHeader)
                    ForEach(ready) { p in
                        NavigationLink(value: p.id) { ReadyRow(printer: p, nextUp: nextUpText(p)) }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("printerCard-\(p.id)")
                    }
                    ForEach(offline) { p in
                        NavigationLink(value: p.id) { OfflineBar(printer: p) }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("printerCard-\(p.id)")
                    }
                }
            }
        }
    }
}

/// The card the failure-alert screen is showing.
struct OpenAlertCard: Identifiable { let card: OverviewCard; var id: String { card.id } }

/// Shown while the app is still trying to reach the hub. Not an error: a quiet spinner, no warning icon, and no Try
/// again button, because it is already trying.
struct ConnectingCard: View {
    var body: some View {
        Card {
            VStack(spacing: 12) {
                ProgressView().tint(Theme.mark).controlSize(.large)
                Text("Connecting to your hub").font(.ppTitle).foregroundStyle(Theme.text).multilineTextAlignment(.center)
                Text("This can take a moment on a slow connection.").font(.ppBody).foregroundStyle(Theme.muted)
                    .multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("connectingToHub")
    }
}

/// ONE button in the body of the Printers screen: "Manage printers". It replaced the plus in the top bar.
///
/// ADDING LIVES INSIDE MANAGE, AND ONLY THERE. The first cut offered "Add a printer" here AND again inside
/// Manage printers, and the user caught it on build 7 Two doors to one action is a choice the customer has to
/// think about for no gain, and it makes the screen look like the two buttons do different things. Manage is
/// where you add, rename, reconnect and remove — one place for all four.
///
/// `onAdd` is kept on the type because the one-printer layout pins these same actions to the bottom of
/// the detail page, and that path still needs a way through to adding. It is not drawn here.
struct PrinterListActions: View {
    let onAdd: () -> Void
    let onManage: () -> Void

    var body: some View {
        Button(action: onManage) { Text("Manage printers") }
            .ppPrimary()
            .accessibilityIdentifier("managePrintersButton")
    }
}

/// Add, rename, reconnect and remove, for any number of printers, including twenty that are the same model.
///
/// * Every row carries its own identity line (address and a short id), so twins are never ambiguous.
/// * The order is the shared hub order (the one the customer drags into on Printers and Jobs), which does not move when a
///   printer's state changes.
/// * **Rename is two taps from the Printers screen**: Manage printers, then the row.
/// * Reconnect opens the printer's settings, whose "Apply and reconnect" is the real reconnect.
/// * Remove opens the existing removal screen, which says exactly what will be deleted.
struct ManagePrintersView: View {
    let onAdd: () -> Void
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss

    @State private var renaming: Printer?
    @State private var draft = ""
    @State private var problem: String?
    @State private var settingsFor: Printer?
    @State private var removing: Printer?

    var body: some View {
        NavigationStack {
            List {
                if let problem {
                    Text(problem).font(.ppBody).foregroundStyle(Theme.danger)
                        .listRowBackground(Color.clear)
                        .accessibilityIdentifier("manageProblem")
                }
                ForEach(store.printers) { p in
                    row(p)
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets(top: 5, leading: Theme.pad, bottom: 5, trailing: Theme.pad))
                        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                            Button { removing = p } label: { Label("Remove", systemImage: "trash") }.tint(Theme.danger)     // not .destructive: see AskFirstSwipeTests
                            Button { beginRename(p) } label: { Label("Rename", systemImage: "pencil") }.tint(Theme.mark)
                        }
                }
                Button("Add a printer") { onAdd() }
                    .ppSecondary()
                    .listRowBackground(Color.clear)
                    .accessibilityIdentifier("manageAddPrinter")
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
            .ppScreen()
            .navigationTitle("Manage printers")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { dismiss() } } }
            .alert("Rename printer", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
                TextField("Name", text: $draft).accessibilityIdentifier("renameField")
                // Captured SYNCHRONOUSLY: the alert's setter clears `renaming` in the same pass as this
                // action, so a task that read it later could see nil and drop the rename without a word.
                Button("Save") { let t = renaming, d = draft; Task { await commitRename(t, to: d) } }
                Button("Cancel", role: .cancel) { renaming = nil }
            } message: {
                if let r = renaming { Text("This is \(PrinterRoster.identity(r, among: store.printers)). Pick a name that tells it apart from the others.") }
            }
            .sheet(item: $settingsFor) { PrinterSettingsView(printer: $0) }
            .sheet(item: $removing) { p in RemovePrinterView(printer: p) { } }
        }
    }

    private func row(_ p: Printer) -> some View {
        HStack(spacing: 12) {
            // The whole left side is the rename button: one tap from the list.
            Button { beginRename(p) } label: {
                HStack(spacing: 12) {
                    Circle().fill(p.isOffline ? Theme.muted : Theme.success).frame(width: 10, height: 10)
                    VStack(alignment: .leading, spacing: 2) {
                        MarqueeText(text: p.name, font: .ppHeadline, colour: Theme.text)
                        MarqueeText(text: PrinterRoster.identity(p, among: store.printers) + " · " + (p.isOffline ? "Offline" : p.state.label))
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            // The state is on screen, so it is in the label too: VoiceOver (and the UX sweep) used to hear the name only.
            .accessibilityLabel("Rename \(p.name), \(PrinterRoster.identity(p, among: store.printers)), \(p.isOffline ? "Offline" : p.state.label)")
            .accessibilityIdentifier("manageRow-\(p.id)")

            Menu {
                Button { beginRename(p) } label: { Label("Rename", systemImage: "pencil") }
                Button { settingsFor = p } label: { Label("Reconnect or edit connection", systemImage: "arrow.triangle.2.circlepath") }
                Button(role: .destructive) { removing = p } label: { Label("Remove", systemImage: "trash") }
            } label: {
                Image(systemName: "ellipsis.circle").font(.system(size: 22)).foregroundStyle(Theme.muted)
                    .frame(width: 44, height: 44).contentShape(Rectangle())
            }
            .accessibilityLabel("More for \(p.name), \(PrinterRoster.identity(p, among: store.printers))")
            .accessibilityIdentifier("manageMenu-\(p.id)")
        }
    }

    private func beginRename(_ p: Printer) {
        problem = nil
        draft = p.name
        renaming = p
    }

    private func commitRename(_ target: Printer?, to draft: String) async {
        renaming = nil
        guard let target else { problem = "Could not tell which printer to rename. Try again."; return }
        guard let hub = app.hub else { problem = "Not connected to your Mac, so the rename was not saved."; return }
        switch PrinterRoster.checkName(draft, for: target.id, among: store.printers) {
        case .ok(let name):
            guard name != target.name else { return }
            do {
                let updated = try await hub.updatePrinter(id: target.id, patch: PrinterPatch(name: name))
                store.upsert(updated)
                problem = nil
            } catch { problem = (error as? HubError)?.message ?? error.localizedDescription }
        case let other:
            problem = other.message
        }
    }
}
