import XCTest
@testable import PrinterPilot

/// Which Claude sign-in is in use, and signing in from the phone (docs/HUB-API-CONTRACT.md, "AI sign-in").
@MainActor
final class ClaudeSignInModelTests: XCTestCase {
    private func model(_ hub: HubAPI?) -> AIHelpersModel { AIHelpersModel(hub: { hub }) }

    /// THE COMPLAINT: the sign-in in use is not the standard one and nobody said so. The account is named by
    /// email, and the hub's plain-words notice is carried to the screen.
    /// MUTANT: stop assigning `claude` in `load()`.
    func testTheAccountIsShownByEmailAndANonStandardSignInIsCalledOut() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        let c = try! XCTUnwrap(m.claude)
        XCTAssertEqual(c.headline, "Signed in as alex@example.com (Max plan)")
        XCTAssertTrue(c.notice?.contains("different sign-in") == true)
        XCTAssertTrue(c.signIns.first { $0.isStandard }?.signedIn == false)
        XCTAssertNil(c.signIns.first { $0.isStandard }?.email, "a signed-out sign-in names no account")
    }

    /// An older hub has no such route. The card must be ABSENT, not "signed out".
    /// MUTANT: default `claude` to a signed-out value when the call throws.
    func testAnOlderHubShowsNoCardRatherThanSignedOut() async {
        let hub = MockHub(ticking: false)
        await hub.setLLMAvailable(false)
        let m = model(hub)
        await m.load()
        XCTAssertNil(m.claude)
    }

    /// Start, open the page, paste the code, and the account comes back signed in and in use.
    func testPhoneSignInEndToEnd() async throws {
        let m = model(MockHub(ticking: false))
        await m.load()
        let standard = try XCTUnwrap(m.claude?.signIns.first { $0.isStandard }).id
        await m.startSignIn(id: standard)
        guard case .waitingForCode(_, let url) = m.signInStep else { return XCTFail("expected a page to open: \(m.signInStep)") }
        XCTAssertEqual(url.scheme, "https")
        let ok = await m.finishSignIn(code: "  good-code  ")
        XCTAssertTrue(ok)
        XCTAssertEqual(m.signInStep, .idle)
        XCTAssertEqual(m.claude?.inUse, standard)
        XCTAssertTrue(m.claude?.headline.contains("new@example.com") == true)
        XCTAssertNil(m.claude?.notice, "the standard sign-in is now in use, so there is nothing to be surprised by")
    }

    /// A wrong code says so in the hub's words and leaves nothing half-done.
    func testAWrongCodeIsRefusedInPlainWords() async throws {
        let m = model(MockHub(ticking: false))
        await m.load()
        await m.startSignIn(id: try XCTUnwrap(m.claude?.signIns.first { $0.isStandard }).id)
        let ok = await m.finishSignIn(code: "nope")
        XCTAssertFalse(ok)
        XCTAssertEqual(m.signInStep, .idle)
        XCTAssertEqual(m.claudeNotice?.ok, false)
        XCTAssertTrue(m.claudeNotice?.text.contains("did not complete") == true)
    }

    /// Only an https page is ever opened from a hub's reply.
    /// MUTANT: drop the `url.scheme == "https"` guard in `startSignIn`.
    func testANonHTTPSLinkIsNeverOpened() async {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"status":"started","url":"http://evil.example/x"}"#) }
        let m = model(HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session()))
        await m.startSignIn(id: nil)
        XCTAssertEqual(m.signInStep, .idle)
        XCTAssertEqual(m.claudeNotice?.ok, false)
    }

    func testSwitchingMovesTheInUseMarker() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.load()
        await m.startSignIn(id: "/Users/me/.claude")
        _ = await m.finishSignIn(code: "good")
        await m.useSignIn(id: "default")
        XCTAssertEqual(m.claude?.inUse, "default")
        XCTAssertNotNil(m.claude?.notice)
    }
}

/// The exact shapes hub/printerpilot_hub/llm/claude_login.py produces, over HTTP.
final class ClaudeSignInHTTPTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }
    private func client() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "secret", session: StubURLProtocol.session())
    }

    /// MUTANT: drop `case location = "where"` from `ClaudeSignIn.CodingKeys`, or rename `signedIn`/`inUse`.
    func testTheAccountsPayloadDecodes() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, """
        {"installed":true,"in_use":"default","headline":"Signed in as alex@example.org (Max plan)","notice":null,
         "sign_in_pending":false,"sign_ins":[{"id":"default","where":"Claude Code's standard sign-in on this Mac",
         "folder":"~/.claude","is_standard":true,"in_use":true,"signed_in":true,"readable":true,
         "email":"alex@example.org","plan":"Max plan","auth_method":"claude.ai","label":"alex@example.org"}]}
        """) }
        let a = try await client().claudeAccounts()
        XCTAssertEqual(a.headline, "Signed in as alex@example.org (Max plan)")
        XCTAssertNil(a.notice)
        let s = try XCTUnwrap(a.signIns.first)
        XCTAssertEqual(s.location, "Claude Code's standard sign-in on this Mac")
        XCTAssertTrue(s.isStandard && s.inUse && s.signedIn)
        XCTAssertEqual(s.email, "alex@example.org")
        XCTAssertEqual(StubURLProtocol.seen.first?.request.url?.path, "/v1/llm/claude/accounts")
    }

    func testStartAndCompleteGoToTheRightRoutesWithTheRightBodies() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, #"{"status":"started","url":"https://claude.com/cai/oauth/authorize?x=1"}"#) }
        let r = try await client().startClaudeLogin(signIn: "/Users/me/.claude")
        XCTAssertEqual(r.url, "https://claude.com/cai/oauth/authorize?x=1")
        var seen = try XCTUnwrap(StubURLProtocol.seen.last)
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertEqual(seen.request.url?.path, "/v1/llm/claude/login/start")
        XCTAssertEqual(StubURLProtocol.json(seen.body)["sign_in"] as? String, "/Users/me/.claude")

        StubURLProtocol.handler = { _, _ in .init(200, #"{"installed":true,"in_use":"default","headline":"h","notice":null,"sign_in_pending":false,"sign_ins":[]}"#) }
        _ = try await client().completeClaudeLogin(code: "abc-123")
        seen = try XCTUnwrap(StubURLProtocol.seen.last)
        XCTAssertEqual(seen.request.url?.path, "/v1/llm/claude/login/complete")
        XCTAssertEqual(StubURLProtocol.json(seen.body)["code"] as? String, "abc-123")
    }

    /// A refused code arrives as the hub's own words.
    func testARefusedCodeCarriesTheHubsWords() async {
        StubURLProtocol.handler = { _, _ in .init(422, #"{"ok":false,"error":"That code did not complete the sign-in.","reason":"That code did not complete the sign-in.","fix":"Tap Sign in to start again."}"#) }
        do {
            _ = try await client().completeClaudeLogin(code: "x")
            XCTFail("should have thrown")
        } catch {
            XCTAssertTrue((error as? HubError)?.message.contains("That code did not complete the sign-in.") == true)
        }
    }
}
