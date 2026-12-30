import Foundation

/// The mock hub's AI helpers: the same shapes and refusals as hub/printerpilot_hub/llm/config.py, small enough to
/// read. Claude starts set up and in use, so the first look at the screen shows a working row and two empty ones.
/// The mock has no way to receive a key, as the phone has none to send; `seedKeyBilledHelper` plants one the way an
/// older setup would have left it.
extension MockHub {
    /// CLAUDE ON THE SUBSCRIPTION, because that is what a real hub auto-configures when it finds a
    /// signed-in Claude Code, and a mock that showed a key-billed row instead would have the screen
    /// exercised in a state most customers never see. No key, no address.
    static let fixtureLLM: [LLMProviderInfo] = [
        LLMProviderInfo(id: "claude", kind: "claude_cli", model: "sonnet", baseUrl: "",
                        enabled: true, isDefault: true, hasKey: false, needsKey: false, needsEndpoint: false,
                        capabilities: .init(vision: true, structuredOutput: true, toolCalls: true, local: false),
                        defaultModel: "sonnet"),
    ]

    private func llmGuard() throws { if !llmAvailable { throw HubError.notFound } }

    /// A key-billed helper left on the hub by an older setup. The phone can show and remove it, never add one.
    func seedKeyBilledHelper(id: String, model: String) {
        let kinds = ["anthropic": "anthropic", "gemini": "gemini"]
        llmEntries.removeAll { $0.id == id }
        llmEntries.append(LLMProviderInfo(id: id, kind: kinds[id] ?? "openai_compatible", model: model, baseUrl: "",
                                          enabled: true, isDefault: false, hasKey: true, needsKey: true, needsEndpoint: true,
                                          capabilities: .init(vision: true, structuredOutput: true, toolCalls: true, local: false),
                                          defaultModel: nil))
    }

    func setLLMAvailable(_ on: Bool) { llmAvailable = on }

    func llmProviders() async throws -> LLMProviderList {
        try llmGuard()
        return LLMProviderList(default: llmEntries.first(where: { $0.isDefault && $0.enabled })?.id,
                               providers: llmEntries,
                               claudeOnThisMac: .init(usable: true, reason: "", fix: ""))
    }

    func saveLLMProvider(id: String, _ save: LLMProviderSave) async throws -> LLMProviderInfo {
        try llmGuard()
        let kinds = ["anthropic": "anthropic", "gemini": "gemini", "claude": "claude_cli"]
        let bases = ["anthropic": "https://api.anthropic.com", "gemini": "https://generativelanguage.googleapis.com",
                     "openai": "https://api.openai.com/v1"]
        let old = llmEntries.first { $0.id == id }
        let model = (save.model ?? old?.model)?.trimmingCharacters(in: .whitespaces) ?? ""
        if model.isEmpty {
            throw HubError.unprocessable(PairingFailure(reason: "A model name is required.", fix: "Enter the model you want to use."))
        }
        let kind = kinds[id] ?? "openai_compatible"
        let keyless = kind == "claude_cli"
        var entry = old ?? LLMProviderInfo(id: id, kind: kind, model: model,
                                           baseUrl: keyless ? "" : (bases[id] ?? ""), enabled: true, isDefault: false,
                                           hasKey: false, needsKey: !keyless, needsEndpoint: !keyless,
                                           capabilities: .init(vision: true, structuredOutput: true, toolCalls: true, local: false),
                                           defaultModel: keyless ? "sonnet" : nil)
        entry.model = model
        if let e = save.enabled { entry.enabled = e }
        let firstOne = !llmEntries.contains { $0.isDefault }
        if save.makeDefault == true || (old == nil && firstOne) {
            for i in llmEntries.indices { llmEntries[i].isDefault = false }
            entry.isDefault = true
        }
        if let i = llmEntries.firstIndex(where: { $0.id == id }) { llmEntries[i] = entry } else { llmEntries.append(entry) }
        return entry
    }

    func removeLLMProvider(id: String) async throws {
        try llmGuard()
        guard llmEntries.contains(where: { $0.id == id }) else { throw HubError.notFound }
        llmEntries.removeAll { $0.id == id }
    }

    func probeLLMProvider(id: String) async throws -> LLMProbeResult {
        try llmGuard()
        guard let e = llmEntries.first(where: { $0.id == id }) else { throw HubError.notFound }
        if !e.hasKey && e.needsKey != false { return LLMProbeResult(ok: false, model: e.model, latencyMs: 1, error: "This helper needs a key, and PrinterPilot does not set up keys.") }
        return LLMProbeResult(ok: true, model: e.model, latencyMs: 240, error: nil)
    }
}

// MARK: - Which Claude sign-in is in use, and signing in from the phone
extension MockHub {
    /// THE REAL SHAPE ON THE MAC THIS WAS BUILT FOR: the standard sign-in is signed out and a separate one,
    /// kept by another app, is the one answering. That is exactly the case the screen must say out loud.
    static let fixtureClaudeSignIns: [ClaudeSignIn] = [
        ClaudeSignIn(id: "default", location: "A separate sign-in kept by another app (com.example.app)",
                     folder: "~/Library/Application Support/com.example.app/claude-config", isStandard: false,
                     inUse: true, signedIn: true, readable: true, email: "alex@example.com", plan: "Max plan",
                     label: "alex@example.com"),
        ClaudeSignIn(id: "/Users/me/.claude", location: "Claude Code's standard sign-in on this Mac", folder: "~/.claude",
                     isStandard: true, inUse: false, signedIn: false, readable: true, email: nil, plan: nil,
                     label: "Signed out"),
    ]

    private func claudeSnapshot() -> ClaudeAccounts {
        let using = claudeSignIns.first { $0.inUse && $0.signedIn }
        var notice: String?
        if using == nil {
            notice = "No Claude sign-in on this Mac is working. Sign in below and AI will start working."
        } else if let u = using, !u.isStandard {
            let std = claudeSignIns.first { $0.isStandard }
            let state = std.map { $0.signedIn ? "signed in as \($0.label)" : "signed out" } ?? "could not be checked"
            notice = "PrinterPilot is using a different sign-in from this Mac's standard Claude one. It is using "
                + "\(u.location.lowercased()), signed in as \(u.label). This Mac's standard Claude sign-in is \(state)."
        }
        let headline = using.map { "Signed in as \($0.label)" + ($0.plan.map { " (\($0))" } ?? "") } ?? "Not signed in to Claude"
        return ClaudeAccounts(installed: true, inUse: using?.id, headline: headline, notice: notice,
                              signInPending: claudeLoginPending != nil, signIns: claudeSignIns)
    }

    func claudeAccounts() async throws -> ClaudeAccounts {
        try llmGuard()
        return claudeSnapshot()
    }

    func startClaudeLogin(signIn: String?) async throws -> ClaudeLoginStart {
        try llmGuard()
        let id = signIn ?? "default"
        guard claudeSignIns.contains(where: { $0.id == id }) else {
            throw HubError.unprocessable(PairingFailure(reason: "That is not a sign-in this Mac knows about.", fix: "Pick one from the list."))
        }
        if claudeSignIns.first(where: { $0.id == id })?.signedIn == true { return ClaudeLoginStart(status: "already_signed_in", url: nil) }
        claudeLoginPending = id
        return ClaudeLoginStart(status: "started", url: "https://claude.com/cai/oauth/authorize?code=true&state=mock")
    }

    /// Any code containing "good" works, so a screenshot or UI test can drive both outcomes.
    func completeClaudeLogin(code: String) async throws -> ClaudeAccounts {
        try llmGuard()
        guard let id = claudeLoginPending else {
            throw HubError.unprocessable(PairingFailure(reason: "No Claude sign-in is in progress. Tap Sign in and try again.", fix: ""))
        }
        guard code.lowercased().contains("good") else {
            throw HubError.unprocessable(PairingFailure(reason: "That code did not complete the sign-in. Tap Sign in to try again.", fix: ""))
        }
        claudeLoginPending = nil
        for i in claudeSignIns.indices {
            claudeSignIns[i].inUse = claudeSignIns[i].id == id
            if claudeSignIns[i].id == id {
                claudeSignIns[i].signedIn = true; claudeSignIns[i].email = "new@example.com"
                claudeSignIns[i].plan = "Pro plan"; claudeSignIns[i].label = "new@example.com"
            }
        }
        return claudeSnapshot()
    }

    func useClaudeSignIn(id: String) async throws -> ClaudeAccounts {
        try llmGuard()
        guard let target = claudeSignIns.first(where: { $0.id == id }) else {
            throw HubError.unprocessable(PairingFailure(reason: "That is not a sign-in this Mac knows about.", fix: "Pick one from the list."))
        }
        guard target.signedIn else { throw HubError.server(status: 409, message: "That sign-in is signed out.") }
        for i in claudeSignIns.indices { claudeSignIns[i].inUse = claudeSignIns[i].id == id }
        return claudeSnapshot()
    }
}
