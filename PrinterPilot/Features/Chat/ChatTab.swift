import ClaudeTabCore
import ClaudeTabUI
import SwiftUI

// THE CHAT TAB IS OWLKA'S CHAT, from the shared package (`ios/ClaudeTabUI`), the same code another app runs. The package draws the
// tab strip (numbered, Haiku-named tabs with status dots, always one open), the YOU / CLAUDE transcript, Owlka's status block,
// inline safety-check cards and the composer. What is PrinterPilot's own is only this file: how the package reaches the hub
// (`PPChatTransport`), the colours and fonts, and the things drawn under a CLAUDE block that only PrinterPilot's hub sends (printer
// proposals, devd's Release / Not yet, devd's screenshot, a refusal's fix sentence, a question's options).

// MARK: Reaching the hub

/// A hub client that can carry one `/v1/chat/*` request exactly as the package built it. Separate from `HubAPI` so the many
/// test doubles of `HubAPI` are untouched.
protocol ChatRawCarrier: Sendable {
    func chatRaw(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data
}

extension HTTPHubClient: ChatRawCarrier {}
extension RelayHubClient: ChatRawCarrier {}
extension MockHub: ChatRawCarrier {
    nonisolated func chatRaw(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
        try await MockChatBackend.shared.handle(method, path, json: json)
    }
}

/// "/v1/chat/threads/x?from=3&a=b" -> ("/v1/chat/threads/x", [("from","3"), ("a","b")]). Values are percent-decoded once,
/// because both clients encode the query again.
enum ChatRawPath {
    static func split(_ path: String) -> (String, [(String, String)]) {
        guard let q = path.firstIndex(of: "?") else { return (path, []) }
        let items = path[path.index(after: q)...].split(separator: "&").compactMap { pair -> (String, String)? in
            let kv = pair.split(separator: "=", maxSplits: 1).map { String($0).removingPercentEncoding ?? String($0) }
            guard let k = kv.first, !k.isEmpty else { return nil }
            return (k, kv.count > 1 ? kv[1] : "")
        }
        return (String(path[..<q]), items)
    }
}

/// The package's transport: the app's current hub (LAN, relay or the demo), asked at every call so a re-pair takes effect.
struct PPChatTransport: ChatTransport {
    let hub: @MainActor @Sendable () -> HubAPI?

    func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
        guard let carrier = await hub() as? ChatRawCarrier else {
            throw ChatHTTPError(status: nil, message: "PrinterPilot is not connected to your Mac yet. Pair it in Settings.")
        }
        do {
            return try await carrier.chatRaw(method, path, json: json, timeout: timeout)
        } catch let e as HubError {
            throw ChatHTTPError(status: Self.status(e), message: e.message)
        }
    }

    static func status(_ e: HubError) -> Int? {
        switch e {
        case .server(let status, _): return status
        case .notFound: return 404
        case .unauthorized: return 401
        case .killSwitch: return 503
        default: return nil
        }
    }
}

// MARK: How it looks

enum PPChatTheme {
    @MainActor static let theme = ClaudeTabTheme(
        productName: "PrinterPilot",
        body: .pp(.regular, 16, relativeTo: .body), speaker: .pp(.bold, 13, relativeTo: .caption),
        caption: .pp(.medium, 12, relativeTo: .caption), headline: .pp(.semibold, 16, relativeTo: .headline),
        tabNumber: .pp(.bold, 14, relativeTo: .caption), tabTitle: .pp(.medium, 14, relativeTo: .caption),
        tabTitleSelected: .pp(.semibold, 14, relativeTo: .caption),
        mono: .system(size: 13, weight: .regular, design: .monospaced), composer: .pp(.regular, 16, relativeTo: .body),
        background: Theme.bg, surface: Theme.surface, text: Theme.text, muted: Theme.muted, border: Theme.border,
        accent: Theme.mark, onAccent: Theme.onMark, tabActive: Theme.accentSoft, tabActiveText: Theme.darkGrey,
        tabInactive: Theme.tabInactive, tabInactiveText: .white, danger: Theme.danger, attention: Theme.external,
        working: Theme.mint, inputBackground: Theme.surface, personColour: { _ in Theme.info },
        viewerCloseInk: Theme.markStrong)
}

// MARK: The tab

/// What "Ask about this printer / file" leaves for the next message in a new tab: a removable chip above the box. A printer
/// is said in words (the message is prefilled); a Mac file travels as `file: {path}` on the first send, never uploaded.
@MainActor final class AskAboutSubject: ObservableObject {
    @Published var macFile: (path: String, name: String)?

    /// Handles the notification "Ask about ..." posts: a NEW tab, the subject attached. False when it carries none.
    func receive(_ note: Notification, store: ClaudeTabStore) -> Bool {
        guard let subject = AskAbout.subject(from: note) else { return false }
        switch subject {
        case .printer(let name):
            guard let line = ComposerContext.printer(name: name).line else { return false }
            Task { await store.newTab(); store.prefill("Asking \(line): ") }
        case .file(let path, let name):
            guard !path.isEmpty else { return false }
            macFile = (path, name.isEmpty ? (path as NSString).lastPathComponent : name)
            Task { await store.newTab() }
        }
        return true
    }

    /// Extra keys for the next send: the Mac file, once.
    func sendBody() -> [String: any Sendable] {
        guard let f = macFile else { return [:] }
        macFile = nil
        return ["file": ["path": f.path]]
    }
}

/// What sits above the composer's field: the Mac file the next message is about, and the hub's promise about a photo or file
/// from the phone. Its own view so a unit test can draw it (`ComposerPromiseOnScreenTests`).
struct ChatComposerAccessory: View {
    let phoneFilesStaged: Bool
    let macFile: (path: String, name: String)?
    let onClearFile: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let f = macFile {
                HStack(spacing: 8) {
                    FilePicture(request: .file(path: f.path, kind: (f.path as NSString).pathExtension.lowercased()), width: 36)
                    Button { onClearFile() } label: { Label("about \(f.name)", systemImage: "xmark.circle.fill").font(.ppCaptionSemi) }
                        .ppControl()
                        .accessibilityHint("Removes this file")
                        .accessibilityIdentifier("composerContextLine")
                }
            }
            // THE HUB'S PROMISE about a photo or file from the phone, word for word (`ChatAttachmentLimits.promise`).
            if ChatView.showsPromise(phoneFilesStaged: phoneFilesStaged) {
                Text(ChatAttachmentLimits.promise).font(.ppCaption).foregroundStyle(.secondary)
                    .accessibilityIdentifier("composerAttachmentPromise")
            }
        }
    }
}

struct ChatView: View {
    let store: ClaudeTabStore
    @ObservedObject var subject: AskAboutSubject
    @ObservedObject var proposals: ChatProposalController
    let pictures: ChatPictureStore
    @EnvironmentObject private var hub: HubStore
    @EnvironmentObject private var alertsRead: AlertReadState
    @EnvironmentObject private var arrivals: ArrivalsModel
    @State private var showAlerts = false
    @State private var showSettings = false

    var body: some View {
        ClaudeTabScreen(store: store,
                        claudeFooter: { turn, isLatest in footer(turn, isLatest: isLatest) },
                        composerAccessory: accessory)
            .environment(\.claudeTabTheme, PPChatTheme.theme)
            // The same top bar as every other tab (and another app, and the reference app): mark left, square chips
            // right. The reference app's chat has its tab strip directly under it, exactly as here. A bar (soft Liquid
            // Glass edge), not an opaque inset.
            .appTopEdgeBar {
                AppTopBar(title: "Chat", items: PPTopBar.items(
                    alertCount: alertsRead.unreadCount(ids: hub.alertFeedIds),
                    onAlerts: { showAlerts = true }, onSettings: { showSettings = true })) { PPTopBar.Mark() }
                    .environment(\.appChromeStyle, PPTopBar.style)
            }
            .background(Theme.bg.ignoresSafeArea())
            // The UX sweep times Send to the frame the new turn is in the transcript (user.resp.chat-send-100ms).
            // The message is in the transcript the moment it is queued (a pending bubble, `Transcript`'s `s.pending`), long
            // before the hub echoes it back as a turn: the probe marks that, the first frame the person sees their words. It
            // used to mark only the echo, so the sweep timed the hub's round trip (2.1 s on a busy runner), not the app.
            .onChange(of: store.state.pending.count) { old, new in if new > old { stallMark("chatSent") } }
            .onChange(of: store.state.turns.count) { old, new in if new > old { stallMark("chatSent") } }
            .sheet(isPresented: $showAlerts) { AlertsView() }
            .sheet(isPresented: $showSettings, onDismiss: { arrivals.settingsDidDismiss() }) { SettingsView() }
    }

    private var accessory: AnyView? {
        let staged = !(store.staged[store.state.openThreadId ?? ""] ?? []).isEmpty
        let file = subject.macFile
        guard Self.showsPromise(phoneFilesStaged: staged) || file != nil else { return nil }
        return AnyView(ChatComposerAccessory(phoneFilesStaged: staged, macFile: file, onClearFile: { subject.macFile = nil }))
    }

    /// Only a photo or file from the PHONE is uploaded, so only then is the promise about it said. A Mac file is not.
    static func showsPromise(phoneFilesStaged: Bool) -> Bool { phoneFilesStaged }

    /// PrinterPilot's own things under a CLAUDE block, read from the hub's payload with the app's own model.
    private func footer(_ turn: ClaudeTabCore.ChatTurn, isLatest: Bool) -> AnyView? {
        guard let rec = Self.record(turn) else { return nil }
        let thread = store.state.openThreadId ?? ""
        let index = store.state.turns.firstIndex(of: turn) ?? 0
        let parts = Self.footerParts(rec, isLatest: isLatest, threadStatus: store.state.status)
        guard !parts.isEmpty else { return nil }
        return AnyView(VStack(alignment: .leading, spacing: 8) {
            ForEach(parts.indices, id: \.self) { n in
                switch parts[n] {
                case .fix(let words):
                    Text(words).font(.ppBody).foregroundStyle(Theme.muted)
                case .buttons(let options):
                    ChatChoiceButtons(options: options, enabled: true) { word in Task { await store.send(word) } }
                case .options(let options):
                    Text(options.map { "\u{2022} \($0)" }.joined(separator: "\n")).font(.ppBody)
                case .picture(let image):
                    if !thread.isEmpty { ChatPictureRow(thread: thread, image: image, store: pictures) }
                case .proposal(let k, let p):
                    ChatProposalRow(id: "\(thread)|p\(index).\(k)", proposal: p, actionable: isLatest, controller: proposals)
                }
            }
        }
        .padding(.top, 4))
    }

    enum FooterPart {
        case fix(String)
        case buttons([String])          // devd's Release / Not yet: tapping sends the words
        case options([String])          // any other question's options, as text
        case picture(ChatTurnImage)
        case proposal(Int, ChatProposal)
    }

    /// What goes under one CLAUDE block. devd's options are buttons only on its LATEST question while the tab waits on an
    /// answer (APP-CONTRACT-1C); every proposal is ours.
    static func footerParts(_ rec: ChatTurnRecord, isLatest: Bool, threadStatus: String) -> [FooterPart] {
        var out: [FooterPart] = []
        if rec.kind == "refusal", let fix = rec.fix, !fix.isEmpty { out.append(.fix(fix)) }
        if rec.kind == "question" {
            let options = (rec.options ?? []).filter { !$0.isEmpty }
            if rec.isDevd, isLatest, threadStatus == "needs_answer", !options.isEmpty { out.append(.buttons(options)) }
            else if !options.isEmpty { out.append(.options(options)) }
        }
        if let image = rec.image { out.append(.picture(image)) }
        for (n, p) in rec.proposals.enumerated() {
            out.append(.proposal(n, p))
        }
        return out
    }

    /// The package's turn as PrinterPilot's own record, decoded by the same `HubCoding` the rest of the app uses.
    static func record(_ turn: ClaudeTabCore.ChatTurn) -> ChatTurnRecord? {
        guard let payload = turn.payloadJSON,
              let p = try? JSONEncoder().encode(payload),
              let obj = try? JSONSerialization.jsonObject(with: p) else { return nil }
        let row: [String: Any] = ["role": turn.role, "text": turn.text, "payload": obj]
        guard let data = try? JSONSerialization.data(withJSONObject: row) else { return nil }
        return try? HubCoding.decode(ChatTurnRecord.self, from: data)
    }
}
