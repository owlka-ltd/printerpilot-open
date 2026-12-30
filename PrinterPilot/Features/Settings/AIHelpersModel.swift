import Foundation

/// The AI helpers PrinterPilot names for the customer, and the ids the hub uses for them
/// (`hub/printerpilot_hub/llm/config.py`: `KIND_BY_ID`).
///
/// THE RULE: AI is subscription only, and a customer is NEVER asked for an API key. So the only helper that can be
/// switched on from this phone is Claude on the customer's own subscription. ChatGPT and Gemini only ever worked
/// through a pasted key, so they are listed as "not available yet" and nothing more: no field, no link to a provider's
/// key page, no button. The desktop app makes the same promise (`the_desktop_never_asks_for_an_ai_key`), and
/// `NoAIKeyAskedTests` pins this side.
struct KnownAIHelper: Identifiable, Equatable {
    let id: String
    let name: String
    let company: String
    /// What the hub is told to use the first time, and only the first time. Sonnet: good enough for the work this
    /// app asks of it, and the one whose cost does not surprise anyone. It stays a plain text field rather than a
    /// list, because a list of model names goes stale the week after it ships.
    let defaultModel: String
    /// True for the route that uses the customer's own signed-in Claude on the Mac running the hub. False means
    /// the helper only ever worked with a key, which this app does not take.
    let usesSubscription: Bool

    static let all: [KnownAIHelper] = [
        KnownAIHelper(id: "claude", name: "Claude", company: "On this Mac's own subscription",
                      defaultModel: "sonnet", usesSubscription: true),
        KnownAIHelper(id: "openai", name: "ChatGPT", company: "OpenAI", defaultModel: "gpt-4o",
                      usesSubscription: false),
        KnownAIHelper(id: "gemini", name: "Gemini", company: "Google", defaultModel: "gemini-2.5-pro",
                      usesSubscription: false),
    ]
}

/// One line on the AI helpers screen.
struct AIHelperRow: Identifiable, Equatable {
    enum State: Equatable {
        case notSetUp
        case needsKey
        case switchedOff
        case ready
        case inUse
    }

    let id: String
    let name: String
    let company: String
    let model: String
    let state: State
    /// The hub's own record, nil while nothing is set up for it.
    let provider: LLMProviderInfo?
    let known: KnownAIHelper?

    /// What this phone may do with the helper. Decided here, once, so a screen cannot offer more than the model
    /// would accept.
    enum Route: Equatable {
        /// Needs no key (the subscription Claude, or a local model): switched on, changed, tested and removed here.
        case keyless
        /// The hub already holds a helper that is billed by a key. Shown read-only, and it can be removed.
        case keyBilled
        /// Only ever worked with a key, and the hub has none. Said plainly, nothing to press.
        case notAvailableYet
    }

    var route: Route {
        if let p = provider {
            if p.needsKey == false || (p.capabilities?.local ?? false) { return .keyless }
            return .keyBilled
        }
        return known?.usesSubscription == false ? .notAvailableYet : .keyless
    }

    var canChange: Bool { route == .keyless }
    var canRemove: Bool { isSetUp }

    var statusText: String {
        switch route {
        case .notAvailableYet: return "Not available yet"
        case .keyBilled: return "Uses a key set up on your Mac"
        case .keyless: break
        }
        switch state {
        case .notSetUp: return "Not set up"
        case .needsKey: return "Needs a key"
        case .switchedOff: return "Switched off"
        case .ready: return "Ready"
        case .inUse: return "In use"
        }
    }

    var isSetUp: Bool { provider != nil }
}

/// What the customer is told after pressing a button.
struct AINotice: Equatable {
    var ok: Bool
    var text: String
}

/// What the customer is told when they try to change a helper that uses a key. Same words as the desktop's
/// `AI_NOT_HERE`.
let aiNotHereText = "That helper uses a key, and this app does not set up or change keys."

/// Reads and changes the hub's AI helpers. It never holds, sends or tests a key: there is no way to give it one.
@MainActor
final class AIHelpersModel: ObservableObject {
    enum Phase: Equatable {
        case loading
        case ready
        /// No hub is connected, so there is nothing to ask.
        case noHub
        /// The hub answered 404: an older hub with no AI helpers.
        case tooOld
        case failed(String)
    }

    @Published private(set) var phase: Phase = .loading
    @Published private(set) var providers: [LLMProviderInfo] = []
    /// Whether the Mac running the hub has a Claude that works with no key. nil means an older hub that
    /// was never asked -- which must read as "we do not know", not as "no".
    @Published private(set) var claudeOnThisMac: LLMProviderList.ClaudeAvailability?
    @Published private(set) var busyID: String?
    @Published private(set) var notices: [String: AINotice] = [:]

    // MARK: Which Claude sign-in (docs/HUB-API-CONTRACT.md, "AI sign-in")

    enum SignInStep: Equatable {
        case idle
        case starting(String)
        /// The Claude page is to be opened on this phone; it shows a code to paste back here.
        case waitingForCode(signIn: String, url: URL)
        case finishing
    }

    /// nil means an older hub with no sign-in routes, or one that could not be asked: the card is simply absent,
    /// never shown as "signed out", because not knowing is not the same as no.
    @Published private(set) var claude: ClaudeAccounts?
    @Published private(set) var signInStep: SignInStep = .idle
    @Published private(set) var claudeNotice: AINotice?
    @Published private(set) var switchingTo: String?

    /// Where the hub comes from. A view sets this once it can see the app's own state.
    var hubProvider: () -> HubAPI?

    init(hub: @escaping () -> HubAPI? = { nil }) { hubProvider = hub }

    // MARK: Reading

    /// The last answer this app run had, so Settings opens on it (the row is never "Checking…" twice) and is then
    /// refreshed. Sat on screen for seconds on every open. Kept per hub object, so a different Mac (or the demo
    /// hub) never opens on another one's helpers.
    static var lastKnown: (hub: ObjectIdentifier, providers: [LLMProviderInfo],
                           claudeOnThisMac: LLMProviderList.ClaudeAvailability?, claude: ClaudeAccounts?)?

    func load() async {
        guard let hub = hubProvider() else { phase = .noHub; providers = []; return }
        if phase == .loading, let seen = Self.lastKnown, seen.hub == ObjectIdentifier(hub) {
            providers = seen.providers
            claudeOnThisMac = seen.claudeOnThisMac
            claude = seen.claude
            phase = .ready
        }
        // BOTH ASKED AT ONCE. They used to be asked one after the other, and the row waited for the slower
        // second (`claude auth status` on the Mac, for every sign-in) before it said anything. The row needs only
        // the first, so it is shown as soon as that arrives and the sign-ins card fills in when its answer does.
        async let accounts: ClaudeAccounts? = try? hub.claudeAccounts()
        do {
            let list = try await hub.llmProviders()
            providers = list.providers
            claudeOnThisMac = list.claudeOnThisMac
            phase = .ready
            claude = await accounts
            Self.lastKnown = (ObjectIdentifier(hub), providers, claudeOnThisMac, claude)
        } catch HubError.notFound {
            phase = .tooOld
        } catch {
            phase = .failed(Self.words(error))
        }
    }

    /// The named helpers first, in a fixed order, then anything else the hub already has (a local model,
    /// say), so nothing the customer set up is hidden.
    var rows: [AIHelperRow] {
        var out: [AIHelperRow] = KnownAIHelper.all.map { k in
            Self.row(provider: providers.first { $0.id == k.id }, known: k, id: k.id, name: k.name, company: k.company,
                     fallbackModel: k.defaultModel)
        }
        let extras = providers.filter { p in !KnownAIHelper.all.contains { $0.id == p.id } }
        out += extras.map { Self.row(provider: $0, known: nil, id: $0.id, name: $0.id.capitalized, company: "", fallbackModel: $0.model) }
        return out
    }

    static func row(provider: LLMProviderInfo?, known: KnownAIHelper?, id: String, name: String, company: String,
                    fallbackModel: String) -> AIHelperRow {
        let state: AIHelperRow.State
        if let p = provider {
            if !p.enabled { state = .switchedOff }
            // ASK THE HUB whether a key is needed; do not infer it. The old test was "no key saved and
            // not a local model", which was right for every route that existed then and wrong the moment
            // Claude-on-your-own-subscription arrived -- that route has no key and is not local, so a
            // working AI was shown as "Needs a key" and the customer was sent to buy one.
            else if !p.hasKey && (p.needsKey ?? true) && !(p.capabilities?.local ?? false) { state = .needsKey }
            else { state = p.isDefault ? .inUse : .ready }
        } else {
            state = .notSetUp
        }
        return AIHelperRow(id: id, name: name, company: company, model: provider?.model ?? fallbackModel,
                           state: state, provider: provider, known: known)
    }

    // MARK: Changing

    /// Only a helper that needs no key can be changed from here. Anything else is refused in plain words, whatever
    /// asked, so a screen that forgot to hide a button still could not make this app handle a key.
    private func changeableRow(_ id: String) -> AIHelperRow? {
        if let r = rows.first(where: { $0.id == id }), r.canChange { return r }
        notices[id] = AINotice(ok: false, text: aiNotHereText)
        return nil
    }

    /// Switches a no-key helper on, or changes its model, or makes it the one in use. Returns true when the hub
    /// accepted the save.
    @discardableResult
    func save(id: String, model: String?, makeDefault: Bool = false) async -> Bool {
        guard changeableRow(id) != nil else { return false }
        guard let hub = hubProvider() else { phase = .noHub; return false }
        busyID = id
        defer { busyID = nil }
        let body = LLMProviderSave(model: model, enabled: nil, makeDefault: makeDefault ? true : nil)
        do {
            _ = try await hub.saveLLMProvider(id: id, body)
        } catch {
            notices[id] = AINotice(ok: false, text: Self.words(error))
            return false
        }
        await load()
        notices[id] = AINotice(ok: true, text: "Saved.")
        return true
    }

    func test(id: String) async {
        guard changeableRow(id) != nil else { return }
        guard let hub = hubProvider() else { phase = .noHub; return }
        busyID = id
        defer { busyID = nil }
        do {
            let r = try await hub.probeLLMProvider(id: id)
            notices[id] = r.ok ? AINotice(ok: true, text: "It works.")
                               : AINotice(ok: false, text: r.error ?? "The test did not go through.")
        } catch {
            notices[id] = AINotice(ok: false, text: Self.words(error))
        }
    }

    func makeDefault(id: String) async { await save(id: id, model: nil, makeDefault: true) }

    /// Takes the helper (and any key the hub holds for it) off the hub. This is the one thing allowed on a key helper. A hub that says it was already gone is the outcome asked for.
    func remove(id: String) async {
        guard let hub = hubProvider() else { phase = .noHub; return }
        busyID = id
        defer { busyID = nil }
        do {
            try await hub.removeLLMProvider(id: id)
        } catch HubError.notFound {
            // already gone
        } catch {
            notices[id] = AINotice(ok: false, text: Self.words(error))
            return
        }
        notices[id] = nil
        await load()
    }

    // MARK: Signing in to Claude from the phone

    /// Step 1. The hub starts the sign-in and hands back the Claude page; the customer approves in this phone's
    /// browser and Claude shows a code. Nothing is typed on the Mac and no terminal is involved.
    func startSignIn(id: String?) async {
        guard let hub = hubProvider() else { phase = .noHub; return }
        claudeNotice = nil
        signInStep = .starting(id ?? "default")
        do {
            let r = try await hub.startClaudeLogin(signIn: id)
            if r.status == "already_signed_in" {
                signInStep = .idle
                claudeNotice = AINotice(ok: true, text: "That sign-in is already signed in.")
                await load()
                return
            }
            // Only an https page is ever opened from a hub's reply.
            guard let s = r.url, let url = URL(string: s), url.scheme == "https" else {
                signInStep = .idle
                claudeNotice = AINotice(ok: false, text: "The Mac did not give a sign-in page. Try again.")
                return
            }
            signInStep = .waitingForCode(signIn: id ?? "default", url: url)
        } catch {
            signInStep = .idle
            claudeNotice = AINotice(ok: false, text: Self.words(error))
        }
    }

    /// Step 2. The pasted code goes to the hub, which finishes the sign-in and reads back who is signed in.
    @discardableResult
    func finishSignIn(code: String) async -> Bool {
        guard let hub = hubProvider() else { phase = .noHub; return false }
        let trimmed = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        signInStep = .finishing
        do {
            let accounts = try await hub.completeClaudeLogin(code: trimmed)
            claude = accounts
            signInStep = .idle
            claudeNotice = AINotice(ok: true, text: accounts.headline + ".")
            await load()
            return true
        } catch {
            // The hub spends the parked sign-in on any real attempt, so the way forward is a fresh start.
            signInStep = .idle
            claudeNotice = AINotice(ok: false, text: Self.words(error))
            return false
        }
    }

    func cancelSignIn() { signInStep = .idle }

    func useSignIn(id: String) async {
        guard let hub = hubProvider() else { phase = .noHub; return }
        switchingTo = id
        defer { switchingTo = nil }
        claudeNotice = nil
        do {
            claude = try await hub.useClaudeSignIn(id: id)
            claudeNotice = AINotice(ok: true, text: (claude?.headline ?? "Switched") + ".")
            await load()
        } catch {
            claudeNotice = AINotice(ok: false, text: Self.words(error))
        }
    }

    static func words(_ error: Error) -> String { (error as? HubError)?.message ?? error.localizedDescription }
}
