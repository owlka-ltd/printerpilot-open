import Foundation

// The hub's AI helpers: `GET /v1/llm/providers`, `PUT /v1/llm/providers/{id}`, `DELETE /v1/llm/providers/{id}`, `POST
// /v1/llm/probe/{id}`. Shapes are copied from hub/printerpilot_hub/llm/config.py (`summary`, `put`) and
// hub/printerpilot_hub/server.py (`llm_probe`). THE PHONE NEVER ASKS FOR, SENDS OR TESTS AN AI KEY (AI is subscription
// only, never ask a customer for an API key). A hub may still hold a key-billed helper someone set up before this rule;
// the phone shows it read-only and can remove it, and `hasKey` is all it ever learns.

struct LLMProviderInfo: Codable, Hashable, Identifiable, Sendable {
    var id: String
    var kind: String
    var model: String
    var baseUrl: String
    var enabled: Bool
    var isDefault: Bool
    var hasKey: Bool
    /// Does this route need an API key AT ALL?
    ///
    /// Stated by the hub rather than worked out here. The app used to infer it -- "no key saved, and not
    /// a local model, therefore it needs a key" -- which was true of every route that existed at the
    /// time and became WRONG the moment Claude-on-your-own-subscription arrived: that route has no key
    /// and is not local, so a perfectly working AI was labelled "Needs a key".
    ///
    /// DEFAULTS TO TRUE so an older hub, which does not send the field, behaves exactly as before.
    var needsKey: Bool? = true
    /// Whether the route has a web address at all. The subscription route has none, so the settings
    /// screen must not show an empty address box that can never be filled in usefully.
    var needsEndpoint: Bool? = true
    var capabilities: Capabilities?

    /// What the hub asks for when nothing was chosen. Shown so the screen can say what it will use
    /// before anything is set up, instead of showing a blank model field.
    var defaultModel: String?

    struct Capabilities: Codable, Hashable, Sendable {
        var vision: Bool
        var structuredOutput: Bool
        var toolCalls: Bool
        var local: Bool
    }
}

struct LLMProviderList: Codable, Hashable, Sendable {
    /// The provider the hub uses. Named `default` on the wire.
    var `default`: String?
    var providers: [LLMProviderInfo]
    /// Whether the Mac running the hub has a Claude that could be used with NO key, and if not, why.
    ///
    /// Optional because an older hub does not send it. Absent means "this hub cannot tell us", which the
    /// screen must present as not knowing rather than as a no -- claiming there is no Claude when we
    /// simply did not ask would send the customer off to buy an API key they do not need.
    var claudeOnThisMac: ClaudeAvailability?

    struct ClaudeAvailability: Codable, Hashable, Sendable {
        var usable: Bool
        var reason: String
        var fix: String
    }
}

/// What the hub answered when asked to make one cheap real call with the saved key.
struct LLMProbeResult: Codable, Hashable, Sendable {
    var ok: Bool
    var model: String?
    var latencyMs: Int?
    var error: String?
}

/// The body of `PUT /v1/llm/providers/{id}`. Every field is optional because the hub keeps what is not sent.
/// There is deliberately NO `key` field: this phone cannot send an AI key to the hub, by construction.
struct LLMProviderSave: Encodable, Sendable {
    var model: String?
    var enabled: Bool?
    /// Sent as `default: true` to make this the provider PrinterPilot uses.
    var makeDefault: Bool?

    enum CodingKeys: String, CodingKey { case model, enabled, makeDefault = "default" }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(model, forKey: .model)
        try c.encodeIfPresent(enabled, forKey: .enabled)
        try c.encodeIfPresent(makeDefault, forKey: .makeDefault)
    }
}

// MARK: - Which Claude sign-in is in use, and signing in from the phone
//
// `GET /v1/llm/claude/accounts`, `POST /v1/llm/claude/login/start`, `POST /v1/llm/claude/login/complete`,
// `POST /v1/llm/claude/use` (docs/HUB-API-CONTRACT.md, "AI sign-in"). Ported on the hub side from Owlka's
// `claude_login.rs`. The identity is the account's EMAIL as the Claude command reports it, and the words that
// describe a sign-in are written by the hub, so this phone shows them rather than composing its own.

/// One Claude sign-in the hub could use. A Mac can hold several: Claude keeps one per config folder.
struct ClaudeSignIn: Codable, Hashable, Identifiable, Sendable {
    var id: String
    /// Plain words for where it lives ("Claude Code's standard sign-in on this Mac"). `where` on the wire.
    var location: String
    var folder: String
    var isStandard: Bool
    var inUse: Bool
    var signedIn: Bool
    /// False means the hub could not ASK this one, which is not the same as signed out.
    var readable: Bool
    /// nil when signed out, or when the account has none (a Console account). Never invented.
    var email: String?
    var plan: String?
    var label: String

    enum CodingKeys: String, CodingKey {
        case id, location = "where", folder, isStandard, inUse, signedIn, readable, email, plan, label
    }
}

struct ClaudeAccounts: Codable, Hashable, Sendable {
    var installed: Bool
    var inUse: String?
    /// Ready to show: "Signed in as alex@example.org (Max plan)".
    var headline: String
    /// Set when something needs saying in words: the sign-in in use is not the standard one, or none works.
    var notice: String?
    var signInPending: Bool
    var signIns: [ClaudeSignIn]
}

/// What starting a sign-in produced: a page to open on this phone, or "already signed in".
struct ClaudeLoginStart: Codable, Hashable, Sendable {
    var status: String
    /// The Claude sign-in page. A secret in the sense that it is for this one sign-in; it is opened, never shown or kept.
    var url: String?
}
