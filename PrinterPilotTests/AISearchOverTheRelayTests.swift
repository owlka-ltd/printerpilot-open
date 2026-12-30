import XCTest
@testable import PrinterPilot

// AI search over the relay. The relay carries one answer per request and cannot stream, so `RelayHubClient.aiSearchStream` asks the hub
// to run the REAL agentic search to the end (`POST /v1/ask/ai-search/run`) and replays the events it returns, so the screen needs only to
// know the results arrive together. These tests drive the REAL `RelayHubClient` over `FakeRelay`, and the real `AISearchModel` on top of
// it. The mutation each one was run against is beside it.

private func card(_ id: String, _ title: String, site: String = "printables") -> [String: Any] {
    ["id": "\(site):\(id)", "site": site, "title": title, "url": "https://example.com/\(id)", "thumb_url": NSNull(), "summary": "s",
     "category": "Toys", "designer": "alice", "likes": 10, "downloads": 200, "reason": "Fits.", "direction": "bendier",
     "time_note": "Print time not read yet. It is known once sliced for your printer."]
}

@MainActor
final class AISearchOverTheRelayTests: XCTestCase {
    private var relay = FakeRelay()
    private var transport: RelayTransport!
    private var client: RelayHubClient!

    override func setUp() async throws {
        let me = RelayIdentity()
        relay = FakeRelay()
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
    }
    override func tearDown() async throws { await transport.stop() }

    private static let run = "/v1/ask/ai-search/run"
    /// What `/run` answers: the stream's own events, in order, for a good run with `n` finds.
    private func curated(_ n: Int) -> [String: Any] {
        var ev: [[String: Any]] = [["type": "started", "sites": ["printables", "makerworld"], "still_looking": true]]
        for i in 1...n { ev.append(["type": "find", "item": card("\(i)", "Dragon \(i)"), "n": i, "still_looking": true]) }
        ev.append(["type": "concluding", "finds": n, "reason": "exhausted", "still_looking": false])
        ev.append(["type": "summary", "picks": (1...n).map { card("\($0)", "Dragon \($0)") }, "overview": "A spread of wyverns.",
                   "ranked_by": "ai", "of": n, "still_looking": false])
        ev.append(["type": "done", "stopped_because": "exhausted", "still_looking": false])
        return ["events": ev]
    }
    private func live(_ m: AISearchModel) -> AISearchLive? { if case .live(let l) = m.phase { return l }; return nil }

    // 1. A relay search returns real picks.
    // MUTATION: make `aiSearchStream` finish without calling askPost, or throw needsDirectConnection again, or point it back at
    // "/v1/ask/ai-search" (the saved index): no `/run` request is seen. Dropping `summary` events in `runEvents` leaves `summary` nil.
    func testARelaySearchReturnsRealPicks() async throws {
        relay.handler = { _, path, _, _ in path == Self.run ? (200, self.curated(3)) : (404, [String: Any]()) }
        let m = AISearchModel(hubProvider: { self.client })
        await m.runLive("a bendy dragon")
        let l = try XCTUnwrap(live(m))
        XCTAssertEqual(l.stage, .finished)
        XCTAssertEqual(l.summary?.picks.map(\.title), ["Dragon 1", "Dragon 2", "Dragon 3"])
        XCTAssertEqual(l.summary?.overview, "A spread of wyverns.")
        XCTAssertEqual(l.finds.count, 3, "the hub's own finds are kept, not only the summary")
        let seen = relay.requestsSeen.filter { $0.path == Self.run }
        XCTAssertEqual(seen.count, 1)
        XCTAssertEqual(seen.first?.method, "POST")
        XCTAssertTrue(relay.requestsSeen.allSatisfy { $0.path != "/v1/ask/ai-search" }, "never the saved-index search")
        XCTAssertNil(l.similar)
    }

    // 2. "More like this" works over the relay, through the existing similar route, with the chosen id.
    // MUTATION: make `runSimilarLive` skip the call (or point the relay `askAISearchSimilar` at another path): `similar` stays nil.
    func testMoreLikeThisWorksOverTheRelay() async throws {
        var similarBody: [String: Any] = [:]
        relay.handler = { _, path, _, body in
            if path == Self.run { return (200, self.curated(2)) }
            if path == "/v1/ask/ai-search/similar" {
                similarBody = (body as? [String: Any]) ?? [:]
                return (200, ["stage": 2, "curated": true, "reason": "", "overview": "Closer.", "picks": [card("9", "Tiny Dragon")]])
            }
            return (404, [String: Any]())
        }
        let m = AISearchModel(hubProvider: { self.client })
        await m.runLive("a bendy dragon")
        let first = try XCTUnwrap(live(m)).summary!.picks[0]
        await m.runSimilarLive(try XCTUnwrap(live(m)), first)
        let l = try XCTUnwrap(live(m))
        XCTAssertEqual(l.similar?.items.map(\.title), ["Tiny Dragon"])
        XCTAssertEqual(l.similar?.chosen.id, "printables:1")
        XCTAssertEqual(similarBody["id"] as? String, "printables:1")
        XCTAssertEqual(similarBody["description"] as? String, "a bendy dragon")
        XCTAssertNil(m.closeProblem)
    }

    // 3a. The first thing the customer's screen is told is that this is not live, BEFORE the wait, not after it.
    // MUTATION: yield `answered_at_once` after the request (or not at all): the first event is `summary`/nothing, test goes red.
    func testTheStreamSaysItIsNotLiveBeforeTheWait() async throws {
        relay.handler = { _, _, _, _ in (200, self.curated(1)) }
        var events: [AISearchEvent] = []
        for try await d in client.aiSearchStream(description: "x") { events.append(AISearchEvent.parse(d)) }
        XCTAssertEqual(events.first, .answeredAtOnce)
        XCTAssertTrue(events.contains { if case .summary = $0 { return true }; return false }, "the hub's own summary arrives")
        XCTAssertEqual(events.compactMap { e -> String? in if case .find(let i, _) = e { return i.title }; return nil }, ["Dragon 1"])
    }

    // 3b. The screen's words never claim to be looking when the results are not arriving one at a time, in any stage.
    // MUTATION: delete the `arrivesAllAtOnce` branch of `headline` (.looking): "Looking… nothing good yet." comes back and the
    // first assertion fails. Delete the `.finished` branch: "Finished. The best 2 of 2." has no "Here are", failing the second.
    func testTheScreenDoesNotClaimToBeStillLookingWhenItIsNotStreaming() throws {
        var l = AISearchLive(description: "x")
        l.apply(.answeredAtOnce)
        XCTAssertEqual(l.headline, "Searching…")
        XCTAssertEqual(l.stopLabel, "Stop")
        XCTAssertFalse(l.headline.lowercased().contains("looking"))
        XCTAssertFalse(l.findsTitle.lowercased().contains("looking"))
        let sentence = l.allAtOnceSentence ?? ""
        XCTAssertTrue(sentence.contains("Wi-Fi") && sentence.contains("together") && sentence.contains("not one at a time"), sentence)
        XCTAssertFalse(sentence.lowercased().contains("relay"))
        XCTAssertFalse(sentence.lowercased().contains("live"))
        for e in try AISearchEvent.runEvents(from: JSONSerialization.data(withJSONObject: curated(2))) { l.apply(AISearchEvent.parse(e)) }
        XCTAssertEqual(l.headline, "Here are the best 2 of 2.")
        XCTAssertFalse(l.showsSpinner)
        XCTAssertFalse(l.headline.contains("Still looking"))
    }

    // 3c. An AI that ran out part-way, a run that found nothing, a refusal and an AI that is not set up are each SAID, and none is
    // dressed up as a clean result. These are the relay's version of "plain matches are not passed off as the AI's picks".
    // MUTATION: in `runEvents` drop `summary` events (the overview with the exhausted words vanishes); drop `error` events (the
    // failure becomes a blank "Searching…"); delete `!s.picks.isEmpty` in the atOnce headline ("Here are the best 0 of 0").
    func testARunThatRanOutOrFoundNothingIsSaidAndNotPassedOffAsAClearResult() async throws {
        let m = AISearchModel(hubProvider: { self.client })
        relay.handler = { _, _, _, _ in
            (200, ["events": [
                ["type": "started", "sites": ["printables"]],
                ["type": "find", "item": card("1", "Dragon 1"), "n": 1],
                ["type": "ai_exhausted", "reason": "The AI has used its allowance.", "fix": "It works again at 2am.", "finds": 1],
                ["type": "summary", "picks": [card("1", "Dragon 1")], "ranked_by": "judge_score", "of": 1,
                 "overview": "The AI has used its allowance. I stopped part-way through, so these are only what I had checked so far."],
                ["type": "done", "stopped_because": "ai_exhausted"]]])
        }
        await m.runLive("dragon")
        var l = try XCTUnwrap(live(m))
        XCTAssertTrue(l.summary?.overview.contains("stopped part-way") == true, "the hub's own words about running out are shown")
        XCTAssertEqual(l.summary?.rankedBy, "judge_score")

        relay.handler = { _, _, _, _ in
            (200, ["events": [["type": "started", "sites": ["printables"]],
                              ["type": "summary", "picks": [], "overview": "I searched and nothing I found was a good match.", "of": 0],
                              ["type": "done", "stopped_because": "exhausted"]]])
        }
        await m.runLive("dragon")
        l = try XCTUnwrap(live(m))
        XCTAssertEqual(l.headline, "The search is over. Read below.")
        XCTAssertFalse(l.headline.contains("best 0"))

        relay.handler = { _, _, _, _ in (200, ["events": [["type": "error", "reason": "The AI did not answer.", "fix": "Try later."]]]) }
        await m.runLive("dragon")
        l = try XCTUnwrap(live(m))
        XCTAssertEqual(l.stage, .failed("The AI did not answer. Try later."))

        relay.handler = { _, _, _, _ in (429, ["reason": "A search is already running.", "fix": "Wait."]) }
        await m.runLive("dragon")
        l = try XCTUnwrap(live(m))
        XCTAssertEqual(l.stage, .failed("A search is already running on your Mac. Wait for it to finish, then search again."))
    }

    // 4. The direct, streamed experience is untouched: same words, same button, no note, and the HTTP client still streams.
    // MUTATION: set `arrivesAllAtOnce` true by default: headline/stopLabel/note assertions fail. Change HTTP `aiSearchStream`'s path
    // to "/v1/ask/ai-search": the path assertion fails.
    func testTheDirectStreamingPathIsUnchanged() async throws {
        var l = AISearchLive(description: "x")
        XCTAssertEqual(l.headline, "Looking… nothing good yet.")
        XCTAssertEqual(l.stopLabel, "Stop looking")
        XCTAssertNil(l.allAtOnceSentence)
        XCTAssertTrue(l.showsSpinner)
        l.apply(.started(sites: ["printables"]))
        XCTAssertFalse(l.arrivesAllAtOnce)
        StubURLProtocol.reset()
        defer { StubURLProtocol.reset() }
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(200, "") }
        let http = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "tok", session: StubURLProtocol.session())
        for try await _ in http.aiSearchStream(description: "x") {}
        XCTAssertEqual(StubURLProtocol.seen.first?.request.url?.path, "/v1/ask/ai-search/stream")
        // And a streamed run over a direct hub never carries the not-live event.
        XCTAssertEqual(AISearchEvent.parse(try JSONSerialization.data(withJSONObject: ["type": "started", "sites": []])), .started(sites: []))
    }

    // 5. The relay search is given a genuinely long timeout, read off the deadline the transport actually armed.
    // MUTATION A: `AskTimeouts.aiSearch = 120`: the funnel lifts it to 900, so only the budget assertion goes red.
    // MUTATION B: `aiSearch = 120` AND `AskTimeouts.clamped` returning its argument: every assertion here goes red.
    func testTheRelaySearchTimeoutIsLongEnough() async throws {
        relay.handler = { _, _, _, _ in (200, self.curated(1)) }
        for try await _ in client.aiSearchStream(description: "x") {}
        _ = try? await client.askAISearchSimilar(description: "x", id: "printables:1")
        let limits = await transport.limitsByPath
        for path in [Self.run, "/v1/ask/ai-search/similar"] {
            let armed = try XCTUnwrap(limits[path], "no deadline armed for \(path)")
            XCTAssertGreaterThanOrEqual(armed, AskTimeouts.floor, path)
            XCTAssertGreaterThanOrEqual(armed, 900, path)
            XCTAssertGreaterThan(armed, AskTimeouts.hubBudgetAISearch, "\(path) hangs up before the Mac is allowed to finish")
            XCTAssertGreaterThanOrEqual(armed, 2400, "\(path) must outlast the hub tunnel's own backstop so the hub speaks first")
        }
        XCTAssertLessThanOrEqual(AskTimeouts.aiSearch, AskTimeouts.transportCeiling)
    }

    // 6. Cancelling the screen's task cancels the request instead of leaving it to run.
    // MUTATION: delete `continuation.onTermination` in the relay `aiSearchStream`: the request stays pending on the transport.
    func testLeavingTheSearchStopsWaiting() async throws {
        relay.neverAnswers = true
        let m = AISearchModel(hubProvider: { self.client })
        m.start("dragon")
        for _ in 0..<500 where relay.requestsSeen.isEmpty { try await Task.sleep(nanoseconds: 4_000_000) }
        XCTAssertFalse(relay.requestsSeen.isEmpty)
        m.reset()
        for _ in 0..<500 where m.finishedCount == 0 { try await Task.sleep(nanoseconds: 4_000_000) }
        XCTAssertEqual(m.finishedCount, 1, "the search task ended once the customer left")
        XCTAssertEqual(m.phase, .idle)
        // THE POINT: the request itself is gone from the transport, not merely ignored. Without `onTermination` the detached
        // request task keeps waiting (up to `AskTimeouts.aiSearch`) for an answer nobody wants.
        var left = await transport.pendingIDs
        for _ in 0..<250 where !left.isEmpty { try await Task.sleep(nanoseconds: 4_000_000); left = await transport.pendingIDs }
        XCTAssertEqual(left, [], "the request is still waiting on the relay after the customer left")
    }
}
