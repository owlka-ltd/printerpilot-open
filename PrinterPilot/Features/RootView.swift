import ClaudeTabUI
import SwiftUI
import UIKit

enum AppTab: Int, CaseIterable {
    case printers, make, jobs, chat

    var title: String {
        switch self {
        case .printers: return "Printers"
        case .make: return "Make"
        case .jobs: return "Jobs"
        case .chat: return "Chat"
        }
    }
    /// The drawn icon, or nil for a tab that uses a system symbol (`systemSymbol`).
    var icon: IconName? {
        switch self {
        case .printers: return .printer
        case .make: return .workbench
        case .jobs: return .queue
        // It was the ONLY tab falling through to `systemSymbol`, and the fallback fills on selection (`+ ".fill"`),
        // so it read as a different family from the three drawn, stroked icons beside it. `IconName.chat` already
        // existed and is a single stroked path with no fills.
        case .chat: return .chat
        }
    }
    /// Kept as the fallback for any tab with no drawn icon. Every tab has one today, so nothing uses it.
    var systemSymbol: String { "bubble.left" }
}

/// The four tabs: Printers, Make, Jobs, Chat. Four is the ceiling. Jobs is the queue and the history as one timeline through now. Cameras is a
/// segment inside Printers and Alerts is the "Needs you" strip plus a bell, so neither costs a tab. Chat is the conversation with the assistant
/// (a fourth tab, and the floating speech bubble removed).
struct RootView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var arrivals: ArrivalsModel
    @EnvironmentObject private var queue: QueueModel
    @Environment(\.scenePhase) private var scenePhase
    /// SCENE STORAGE, NOT @State: iOS ends a suspended app whenever the phone is short of memory (reports: 7 to 14 times a day,
    /// all `memory_pressure`), and the next launch restores scene storage, so he comes back to the tab he was on instead of to
    /// Printers. A force-quit from the app switcher does not restore it, which is the right answer to someone who has just said
    /// "start again".
    @SceneStorage("pp.selectedTab") private var selection: AppTab = .printers
    /// Lives here, not in the Chat tab, because a TabView builds a tab only when it is first selected and an "Ask about ..." from
    /// another tab must have somewhere to put its subject before that. The reference app's chat (the shared ClaudeTabUI package):
    /// the tabs, the open conversation and the composer.
    @State private var chatStore: ClaudeTabStore
    @StateObject private var chatSubject = AskAboutSubject()
    @StateObject private var chatProposals: ChatProposalController
    @State private var chatPictures: ChatPictureStore

    /// How the chat finds the hub: the app model is only known once the view is on screen, so the sender asks this box.
    private final class HubBox { weak var app: AppModel? }
    @State private var hubBox: HubBox

    init() {
        let box = HubBox()
        _hubBox = State(initialValue: box)
        let store = ClaudeTabStore(transport: PPChatTransport(hub: { box.app?.hub }), draftsKey: "pp.chat.drafts.v2")
        store.maxAttachmentBytes = ChatAttachmentLimits.maxBytes
        _chatStore = State(initialValue: store)
        _chatProposals = StateObject(wrappedValue: ChatProposalController(hub: { box.app?.hub }, decisions: .standard))
        _chatPictures = State(initialValue: ChatPictureStore(fetch: { thread, aid in
            try await store.api.attachmentData(thread: thread, attachment: aid)
        }))
    }

    var body: some View {
        // The system TabView and bars adopt Liquid Glass on their own. Nothing here paints
        // over the tab bar or the navigation bars.
        TabView(selection: $selection) {
            // Built from AppTab.allCases, so the tab bar and the enum cannot disagree.
            ForEach(AppTab.allCases, id: \.self) { tab in
                Tab(value: tab) { content(for: tab).stallProbe("tab-\(String(describing: tab))") } label: { tabLabel(tab) }
            }
        }
        // Owlka Ltd's shared design system in PrinterPilot's colours (Design/Theme.swift): the top bar, the controls, and
        // the brand blue as the tint (the selected tab).
        .appTheme(Theme.appTheme)
        // A tap anywhere off a text field puts the keyboard away, on every tab and sheet. One window-level tap that never takes the
        // touch: cards and buttons still work.
        .dismissesKeyboardOnTapOutside()
        #if DEBUG
        .modifier(SiteZoomGalleryTestHarness())        // UI tests only: PP_TEST_PHOTO_GALLERY=1 opens the photo viewer
        #endif
        .task {
            hubBox.app = app
            // "Open in Make" on a chat card that says a model needs preparing: the Library deep link that already moves the tab to Make.
            chatProposals.openInMake = { [arrivals] id in arrivals.openLibraryID = id }
            chatStore.extraSendBody = { [chatSubject] _ in chatSubject.sendBody() }
            await bootstrap()
        }
        // "Ask about this printer" / "Ask about this file" from any screen: Chat opens on a new conversation with that subject
        // already attached. Posted by `AskAbout.post`.
        .onReceive(NotificationCenter.default.publisher(for: .askAbout)) { note in
            hubBox.app = app
            if AskAbout.needsLeave(note) {          // the sheet on top asks, or says why not yet
                NotificationCenter.default.post(name: .askNeedsLeave, object: nil, userInfo: note.userInfo)
                return
            }
            guard chatSubject.receive(note, store: chatStore) else { return }
            selection = .chat
            AskAbout.closeSheets()
        }
        // A model arriving from the share sheet or a printerpilot:// link. The sheet only describes it
        // and asks the customer; nothing is fetched here.
        .sheet(item: Binding(get: { arrivals.presented }, set: { if $0 == nil { arrivals.sheetClosed() } })) { item in
            ArrivalSheet(item: item).environmentObject(arrivals)
        }
        // THREE ROUTES THROUGH ONE ENTRY POINT, in order of specificity:
        //
        // 1. a pairing link, which `handlePairLink` claims and consumes;
        // 2. `printerpilot://printer?id=` -- a Live Activity tap or a notification tap, which is
        //    NAVIGATION and must never reach the inbox, because the inbox would refuse it and show
        //    "Link ignored" for the customer's own notification;
        // 3. anything else, which is a model arriving and is the inbox's business.
        .onOpenURL { url in
            if app.handlePairLink(url) { return }
            if case .success(.printer(let id)) = ImportURLPolicy.parse(url) { app.showPrinter(id) }
            else { arrivals.handle(url: url) }
        }
        // Anything that asked for a printer: an alert row, a notification tap, a Live Activity.
        // Printers is the only tab that can show one, so the tab moves with it.
        .onChange(of: app.showPrinterId) { _, id in if id != nil { selection = .printers } }
        // A devd notification tap: Chat, on that conversation. `.task(id:)` rather than `onChange` so a tap that cold-launched
        // the app (the id set before this view existed) is honoured too.
        .task(id: app.showChatThreadId) {
            guard let id = app.showChatThreadId else { return }
            hubBox.app = app
            selection = .chat
            app.showChatThreadId = nil
            await chatStore.open(threadId: id)
        }
        .onChange(of: arrivals.openLibraryID) { _, id in if id != nil { selection = .make } }
        // A print's render ("This print") opens ON TOP OF THE TAB THE CUSTOMER IS ON and closes back to it (closing it took him to Make). Only
        // a model handed over from a site inside it moves to Make, via `handoffReady`, once it has closed.
        .onChange(of: arrivals.openMakeTab) { _, go in if go { selection = .make; arrivals.openMakeTab = false } }
        // A model downloaded from the sites screen in Settings is opened in Make.
        .onChange(of: arrivals.handoffReady) { _, ready in if ready { selection = .make } }
        .sheet(item: $arrivals.openPrint, onDismiss: { arrivals.settingsDidDismiss() }) { r in
            PrintRenderSheet(request: r, hubProvider: { [weak app] in app?.hub })
                .environmentObject(app).environmentObject(store).environmentObject(queue).environmentObject(arrivals)
        }
        .alert("Link ignored", isPresented: Binding(get: { arrivals.notice != nil }, set: { if !$0 { arrivals.notice = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(arrivals.notice ?? "") }
        .onChange(of: scenePhase) { _, phase in
            MemoryFootprint.note("scene \(String(describing: phase))")
            if phase == .active { arrivals.refresh(); app.appBecameActive() }
            if phase == .active { Task { await store.refresh(); store.startStreaming() } }
            else if phase == .background { store.stopStreaming() }
            // Back in the app: the chat re-reads its tabs and re-attaches to a running turn itself (ClaudeTabScreen's own
            // scene-phase handling).
        }
    }

    @ViewBuilder private func content(for tab: AppTab) -> some View {
        switch tab {
        case .printers: PrintersView(isActive: selection == .printers)
        case .make: MakeView()
        case .jobs: JobsView()
        case .chat: ChatView(store: chatStore, subject: chatSubject, proposals: chatProposals, pictures: chatPictures)
        }
    }

    private func tabLabel(_ tab: AppTab) -> some View {
        let selected = selection == tab
        return Label {
            Text(tab.title)
        } icon: {
            if let icon = tab.icon {
                Image(uiImage: icon.templateImage(size: 25, stroke: selected ? 1.9 : 1.7))
            } else {
                Image(systemName: selected ? tab.systemSymbol + ".fill" : tab.systemSymbol)
            }
        }
    }

    private func bootstrap() async {
        arrivals.refresh()
        await store.refresh()
        store.startStreaming()
        app.syncPrefs()
        #if DEBUG
        await testNotificationAction()
        #endif
    }

    #if DEBUG
    /// UI TESTS ONLY: `--uitesting` with `PP_TEST_NOTIFICATION_ACTION=<button id>:<printer id>` (e.g. `PP_STOP:sv08-max`) runs
    /// a notification button through the SAME handler a real notification's tap reaches (`NotificationActions.perform`), with
    /// the same payload, once that printer has loaded. Only iOS delivering the tap is skipped: a simulator test cannot press
    /// a lock-screen button. Used by the UX sweep for "the same Stop confirm shows from a notification".
    private func testNotificationAction() async {
        guard ProcessInfo.processInfo.arguments.contains("--uitesting"),
              let spec = ProcessInfo.processInfo.environment["PP_TEST_NOTIFICATION_ACTION"],
              let colon = spec.firstIndex(of: ":") else { return }
        let action = String(spec[..<colon]), pid = String(spec[spec.index(after: colon)...])
        // `PP_TEST_NOTIFICATION_INFO` (JSON) adds the rest of a real push's payload (alert_id, aps.category, event...);
        // `PP_TEST_NOTIFICATION_DELAY` (seconds) waits first, so a test can have a sheet open when the tap arrives.
        // `DEFAULT` as the action is the plain tap on the notification (UNNotificationDefaultActionIdentifier).
        var info: [AnyHashable: Any] = ["printer_id": pid]
        if let raw = ProcessInfo.processInfo.environment["PP_TEST_NOTIFICATION_INFO"],
           let extra = (try? JSONSerialization.jsonObject(with: Data(raw.utf8))) as? [String: Any] {
            for (k, v) in extra { info[k] = v }
        }
        let delay = ProcessInfo.processInfo.environment["PP_TEST_NOTIFICATION_DELAY"].flatMap(Double.init) ?? 0
        // Its OWN task, not this view's: a delay slept inside `.task` ends at once if SwiftUI cancels that task, and the
        // tap then arrived before the test had opened the sheet it is meant to land on.
        let app = self.app, store = self.store, payload = info
        StallLog.screen("notificationSeam", "scheduled \(action):\(pid) after \(delay) s")
        // `PP_TEST_NOTIFICATION_ON_RETURN=1`: fire when the app next comes back to the foreground after leaving it, which is
        // what a real notification tap does. The test sets the screen up, presses Home and reopens the app: no timing.
        let onReturn = ProcessInfo.processInfo.environment["PP_TEST_NOTIFICATION_ON_RETURN"] == "1"
        Task { @MainActor in
            for _ in 0..<60 where store.printer(id: pid) == nil { try? await Task.sleep(nanoseconds: 500_000_000) }
            if onReturn {
                for await _ in NotificationCenter.default.notifications(named: UIApplication.didEnterBackgroundNotification) { break }
                for await _ in NotificationCenter.default.notifications(named: UIApplication.didBecomeActiveNotification) { break }
            }
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            StallLog.screen("notificationSeam", "firing \(action):\(pid), printer known: \(store.printer(id: pid) != nil)")
            if action == "DEFAULT" {
                NotificationTap.handle(payload, app: app)       // exactly what AppDelegate does for a plain tap
            } else {
                await NotificationActions.perform(action: action, info: payload, app: app)
            }
            StallLog.screen("notificationSeam", "handled \(action):\(pid), showPrinterId \(app.showPrinterId ?? "nil")")
        }
    }
    #endif
}
