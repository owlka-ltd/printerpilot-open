import XCTest
@testable import PrinterPilot

// The streamed AI search on the phone (AISearchLive.swift). Every test here names a behaviour the search promises; the mutation that turns
// each one red is recorded beside it, and was run, not imagined.

private func ev(_ o: [String: Any]) -> Data { try! JSONSerialization.data(withJSONObject: o) }

/// An item exactly as the hub's `card()` writes it (snake_case, with the extras `reason`/`score`/`query`).
private func cardJSON(_ id: String, _ title: String, site: String = "printables", extra: [String: Any] = [:]) -> [String: Any] {
    var d: [String: Any] = ["id": "\(site):\(id)", "site": site, "title": title, "url": "https://example.com/\(id)", "thumb_url": NSNull(),
                            "summary": "s", "category": "Toys", "designer": "alice", "likes": 10, "downloads": 200,
                            "time_note": "Print time not read yet. It is known once sliced for your printer.",
                            "reason": "Fits.", "score": 4, "query": "dragon"]
    for (k, v) in extra { d[k] = v }
    return d
}
private func find(_ id: String, _ title: String, site: String = "printables", n: Int = 1) -> Data {
    ev(["type": "find", "item": cardJSON(id, title, site: site), "n": n, "still_looking": true])
}
private func summary(_ ids: [String], of: Int, overview: String = "Best of the lot.") -> Data {
    ev(["type": "summary", "picks": ids.enumerated().map { cardJSON($1, "Pick \($1)", extra: ["rank": $0 + 1]) },
        "overview": overview, "ranked_by": "ai", "of": of, "still_looking": false])
}
private let started = ev(["type": "started", "sites": ["printables", "makerworld"],
                          "limits": ["max_searches": 20, "max_seconds": 180, "target_good": 14], "still_looking": true])
private let concluding = ev(["type": "concluding", "finds": 3, "reason": "exhausted", "still_looking": false])
private let done = ev(["type": "done", "stopped_because": "exhausted", "searches": 4, "requests_claimed": 4, "seconds": 41.2,
                       "finds": [], "site_notes": [:], "judge_failures": 0, "still_looking": false])

/// A hub whose stream the TEST drives, one event at a time, and which counts how many streams were closed on it.
private final class LiveHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private let lock = NSLock()
    private var cont: AsyncThrowingStream<Data, Error>.Continuation?
    private var _asked: [String] = [], _closed = 0
    var asked: [String] { lock.lock(); defer { lock.unlock() }; return _asked }
    /// Streams the phone ended (by cancelling or finishing iteration). THE test of "cancelling closes the stream".
    var closed: Int { lock.lock(); defer { lock.unlock() }; return _closed }
    var refusal: Error?

    func emit(_ d: Data) { lock.lock(); let c = cont; lock.unlock(); c?.yield(d) }
    func end(throwing e: Error? = nil) { lock.lock(); let c = cont; lock.unlock(); if let e { c?.finish(throwing: e) } else { c?.finish() } }

    func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error> {
        lock.lock(); _asked.append(description); let refuse = refusal; lock.unlock()
        return AsyncThrowingStream { c in
            if let refuse { c.finish(throwing: refuse); return }
            self.lock.lock(); self.cont = c; self.lock.unlock()
            c.onTermination = { _ in self.lock.lock(); self._closed += 1; self.lock.unlock() }
        }
    }

    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { throw HubError.notFound }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { throw HubError.notFound }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
    func askAISearch(description: String) async throws -> AISearchAnswer { throw HubError.notFound }
    var similar: Result<AISearchAnswer, Error> = .failure(HubError.notFound)
    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer { try similar.get() }

    // History, as the hub keeps it.
    var pastRows: [AISearchPast] = []
    var pastFull: [String: AISearchPastFull] = [:]
    var deleted: [String] = []
    func aiSearchHistory() async throws -> [AISearchPast] { pastRows }
    func aiSearchHistoryEntry(id: String) async throws -> AISearchPastFull {
        guard let f = pastFull[id] else { throw HubError.notFound }
        return f
    }
    func aiSearchHistoryDelete(id: String) async throws { deleted.append(id); pastRows.removeAll { $0.id == id } }
}

@MainActor
final class AISearchLiveTests: XCTestCase {
    /// Waits for a condition the TEST's own events cause. The bound exists only so a broken build fails instead of hanging.
    private func until(_ what: String, _ ok: @MainActor () -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
        for _ in 0..<2000 {
            if ok() { return }
            try? await Task.sleep(nanoseconds: 2_000_000)
        }
        XCTFail("never became true: \(what)", file: file, line: line)
    }

    private func live(_ m: AISearchModel) -> AISearchLive? {
        if case .live(let l) = m.phase { return l }
        return nil
    }

    // MARK: 1. a find is shown before the run ends

    func testAFindIsOnScreenBeforeTheRunEnds() async {
        // MUTATION: in runLive, collect events and apply them only after the loop (or only on `done`). The find then never
        // shows while the stream is open, and the wait below fails.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("a bendy dragon")
        await until("stream opened") { hub.asked.count == 1 }
        hub.emit(started)
        hub.emit(find("1", "Flexi Dragon"))
        await until("first find displayed") { self.live(m)?.finds.map(\.title) == ["Flexi Dragon"] }
        // The stream is STILL OPEN: nothing has concluded, nothing has finished.
        XCTAssertEqual(hub.closed, 0)
        XCTAssertEqual(live(m)?.stage, .looking)
        hub.emit(find("2", "Low Poly Dragon", n: 2))
        await until("second find displayed") { self.live(m)?.finds.count == 2 }
        XCTAssertEqual(live(m)?.stage, .looking)
        m.reset()
    }

    // MARK: 2. still looking is visibly distinct from finished

    func testStillLookingLooksDifferentFromFinished() async {
        // MUTATION: make `headline` ignore the stage (or `showsSpinner` return false while running): the first assertions fail.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(started)
        hub.emit(find("1", "Flexi Dragon"))
        await until("find") { self.live(m)?.finds.count == 1 }
        let looking = try! XCTUnwrap(live(m))
        XCTAssertTrue(looking.showsSpinner)
        XCTAssertTrue(looking.headline.contains("Still looking"), looking.headline)
        XCTAssertTrue(looking.findsTitle.contains("still looking"), looking.findsTitle)

        hub.emit(concluding)
        await until("choosing") { self.live(m)?.stage == .choosing }
        XCTAssertTrue(live(m)!.showsSpinner, "searching is over but the best-of list has not arrived: still not the answer")
        XCTAssertFalse(live(m)!.headline.contains("Finished"))

        hub.emit(summary(["1"], of: 1))
        hub.emit(done)
        hub.end()
        await until("finished") { self.live(m)?.stage == .finished }
        let finished = try! XCTUnwrap(live(m))
        XCTAssertFalse(finished.showsSpinner)
        XCTAssertTrue(finished.headline.hasPrefix("Finished"), finished.headline)
        XCTAssertFalse(finished.headline.contains("Still looking"))
        XCTAssertNotEqual(looking.headline, finished.headline)
    }

    // MARK: 3. a six-item summary shows six

    func testASixItemSummaryShowsSixAndNotTen() async {
        // MUTATION: in `apply(.summary)` pad `picks` from `finds` up to 10. With 14 finds in hand, ten rows would be shown.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(started)
        for n in 1...14 { hub.emit(find("\(n)", "Find \(n)", n: n)) }
        hub.emit(concluding)
        hub.emit(summary(["1", "2", "3", "4", "5", "6"], of: 14))
        hub.emit(done)
        hub.end()
        await until("finished") { self.live(m)?.stage == .finished }
        let l = try! XCTUnwrap(live(m))
        XCTAssertEqual(l.summary?.picks.count, 6)
        XCTAssertEqual(l.headline, "Finished. The best 6 of 14.")
        XCTAssertEqual(l.otherFinds.count, 8, "the 8 finds the summary did not pick stay visible below it, none dropped")
        XCTAssertEqual(l.finds.count, 14)
    }

    func testAnEmptySummaryIsNotInventedIntoPicks() async {
        // The hub sends picks: [] with an overview when nothing was worth showing. Nothing is invented.
        var l = AISearchLive(description: "x")
        l.apply(.concluding(finds: 0, reason: "exhausted"))
        l.apply(AISearchEvent.parse(ev(["type": "summary", "picks": [], "overview": "I searched and nothing I found was a good match for what you described.",
                                        "ranked_by": "none", "of": 0, "still_looking": false])))
        XCTAssertEqual(l.summary?.picks.count, 0)
        // The headline must not give a verdict the overview may contradict (for example "cannot tell": the allowance ran out).
        // MUTATION: restore the old `if s.picks.isEmpty { return "Finished. I found nothing worth showing." }`.
        XCTAssertFalse(l.headline.contains("nothing worth showing"), l.headline)
        XCTAssertFalse(l.headline.hasPrefix("Finished"), l.headline)
        XCTAssertEqual(l.summary?.overview, "I searched and nothing I found was a good match for what you described.")
    }

    // MARK: 4. one site failing keeps the other's results

    func testOneSiteFailingStillShowsTheOtherSitesResults() async {
        // MUTATION: in `apply(.siteUnavailable)` also set `stage = .failed(reason)` (fail the whole search). The finds and the
        // summary below are then lost or the stage is wrong.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(started)
        hub.emit(ev(["type": "site_unavailable", "site": "makerworld", "reason": "MakerWorld showed a check page that needs a person.",
                     "kind": "challenge", "still_looking": true]))
        hub.emit(find("7", "Printables Dragon", site: "printables"))
        // MID-RUN, before any summary can overwrite the stage: the other site's find is shown and the search is still going.
        await until("find shown after the site failed") { self.live(m)?.finds.count == 1 }
        XCTAssertEqual(live(m)?.stage, .looking)
        XCTAssertEqual(live(m)?.siteSentences.count, 1)
        hub.emit(concluding)
        hub.emit(summary(["7"], of: 1))
        hub.emit(done)
        hub.end()
        await until("finished") { self.live(m)?.stage == .finished }
        let l = try! XCTUnwrap(live(m))
        XCTAssertEqual(l.summary?.picks.map(\.title), ["Pick 7"])
        XCTAssertEqual(l.finds.map(\.title), ["Printables Dragon"])
        XCTAssertEqual(l.siteSentences, ["MakerWorld did not answer. MakerWorld showed a check page that needs a person."])
        XCTAssertEqual(l.stage, .finished)
    }

    func testASiteThatFailsFirstDoesNotHideTheWorkingSitesFindsWhileStillLooking() async {
        var l = AISearchLive(description: "x")
        l.apply(.siteUnavailable(site: "makerworld", reason: "No browser.", kind: "absent"))
        l.apply(AISearchEvent.parse(find("1", "Only Printables")))
        XCTAssertEqual(l.stage, .looking)
        XCTAssertEqual(l.finds.count, 1)
        XCTAssertEqual(l.siteSentences, ["MakerWorld did not answer. No browser."])
    }

    // MARK: refusals

    func testClaudeOutOfAllowanceShowsTheHubsMessageVerbatim() async {
        // MUTATION: in `refusal`, return any wording of our own for a non-429 server error.
        let words = "Claude has no allowance left until Sunday 19 October. Try again then."
        let hub = LiveHub()
        hub.refusal = HubError.server(status: 422, message: words)
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("failed") { if case .failed? = self.live(m)?.stage { return true } else { return false } }
        XCTAssertEqual(live(m)?.headline, words)
        XCTAssertTrue(live(m)!.finds.isEmpty)
    }

    func testAnErrorEventShowsItsFixToo_WhereTheResetTimeLives() async {
        // MUTATION: parse `.error` with `fix: ""` (or drop `fix` from the failed text): the reset time is not shown.
        var l = AISearchLive(description: "x")
        l.apply(AISearchEvent.parse(ev(["type": "error", "reason": "Claude has used up this Mac's allowance for now.",
                                        "fix": "It will work again tomorrow at 2am.", "still_looking": false])))
        XCTAssertEqual(l.headline, "Claude has used up this Mac's allowance for now. It will work again tomorrow at 2am.")
    }

    func testAnErrorAfterSomeFindsLabelsTheFindsStillShown() async {
        // MUTATION: make `findsTitle` return "" for `.failed` again.
        var l = AISearchLive(description: "x")
        l.apply(AISearchEvent.parse(find("1", "Flexi Dragon")))
        l.apply(AISearchEvent.parse(ev(["type": "error", "reason": "The AI stopped.", "still_looking": false])))
        XCTAssertEqual(l.finds.count, 1)
        XCTAssertEqual(l.otherFinds.count, 1)
        XCTAssertFalse(l.findsTitle.isEmpty)
    }

    func testAnErrorEventShowsItsReasonVerbatimToo() async {
        var l = AISearchLive(description: "x")
        l.apply(AISearchEvent.parse(ev(["type": "error", "reason": "Claude is out of allowance until Monday.", "still_looking": false])))
        XCTAssertEqual(l.headline, "Claude is out of allowance until Monday.")
        XCTAssertFalse(l.showsSpinner)
    }

    func testASearchAlreadyRunningIsSaidInWordsNotANumber() async {
        // MUTATION: delete the `status == 429` line in `AISearchModel.refusal`: the hub's raw text or code reaches the screen
        // and the assertion on the sentence fails.
        let hub = LiveHub()
        hub.refusal = HubError.server(status: 429, message: "429")
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("failed") { if case .failed? = self.live(m)?.stage { return true } else { return false } }
        let h = live(m)!.headline
        XCTAssertTrue(h.contains("already running"), h)
        XCTAssertFalse(h.contains("429"), h)
    }

    func testJudgingFailuresAreNotReportedAsNothingMatched() async {
        // If the AI cannot judge (for example it ran out of allowance mid-run), the hub sends `warning`s and then "nothing good".
        // The phone says the sets were not looked at.
        var l = AISearchLive(description: "x")
        for _ in 0..<3 { l.apply(.warning("The AI could not judge one set of results, so that set was skipped.")) }
        XCTAssertEqual(l.unjudgedSentence, "The AI could not judge one set of results, so that set was skipped. (3 sets in all.)")
        l.apply(.concluding(finds: 0, reason: "exhausted"))
        XCTAssertNotNil(l.unjudgedSentence)
    }

    // MARK: more like this

    private func finishedRun(_ hub: LiveHub, _ m: AISearchModel) async {
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(find("1", "Flexi Dragon"))
        hub.emit(concluding)
        hub.emit(summary(["1"], of: 1))
        hub.emit(done)
        hub.end()
        await until("finished") { self.live(m)?.stage == .finished }
    }

    func testMoreLikeThisOnAStreamedResultAddsASetAndKeepsTheResults() async {
        // MUTATION: make findSimilar ignore `.live` (delete its first `if case .live` block): nothing is asked, `similar` stays nil.
        let hub = LiveHub()
        hub.similar = .success(AISearchAnswer(stage: 2, curated: true, picks: [AISearchItem(id: "printables:2", site: "printables", title: "Mini Dragon", url: "https://x", reason: "Same maker.")],
                                              overview: "Same style.", question: nil, terms: nil, reason: "", index: nil))
        let m = AISearchModel(hubProvider: { hub })
        await finishedRun(hub, m)
        m.findSimilar(to: live(m)!.finds[0])
        await until("similar shown") { self.live(m)?.similar != nil }
        XCTAssertEqual(live(m)?.similar?.items.map(\.title), ["Mini Dragon"])
        XCTAssertEqual(live(m)?.summary?.picks.count, 1, "the results stay")
    }

    func testAMoreLikeThisThatIsNotFoundSaysSoKindlyAndKeepsTheResults() async {
        // MUTATION: in runSimilarLive's catch, replace the 404 branch with `closeProblem = Self.sentence(error)` (the hub's raw
        // "no longer in the index" text), or blank the phase: the assertions fail.
        let hub = LiveHub()
        hub.similar = .failure(HubError.server(status: 404, message: "That one is no longer in the search index."))
        let m = AISearchModel(hubProvider: { hub })
        await finishedRun(hub, m)
        m.findSimilar(to: live(m)!.finds[0])
        await until("problem shown") { m.closeProblem != nil }
        XCTAssertEqual(m.closeProblem, AISearchModel.noSimilar)
        XCTAssertFalse(m.closeProblem!.contains("no longer"))
        XCTAssertEqual(live(m)?.stage, .finished)
        XCTAssertEqual(live(m)?.summary?.picks.count, 1)
        XCTAssertEqual(live(m)?.finds.count, 1)
    }

    // MARK: leaving

    func testLeavingMidSearchClosesTheStream() async {
        // MUTATION: make `reset()`/`cancel()` not cancel the task (delete `task?.cancel()`): `closed` stays 0.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(started)
        XCTAssertEqual(hub.closed, 0)
        m.cancel()                              // what the sheet does when it disappears
        await until("stream closed") { hub.closed == 1 }
    }

    func testStopLookingKeepsWhatWasFoundMarksItPartialAndClosesTheStream() async {
        // MUTATION: in `stop()`, set the stage to `.finished` instead of `.interrupted`: the headline assertion fails.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(find("1", "Flexi Dragon"))
        await until("find") { self.live(m)?.finds.count == 1 }
        m.stop()
        await until("stream closed") { hub.closed == 1 }
        let l = try! XCTUnwrap(live(m))
        XCTAssertEqual(l.finds.count, 1)
        XCTAssertFalse(l.showsSpinner)
        XCTAssertTrue(l.headline.contains("did not finish"), l.headline)
        XCTAssertTrue(l.headline.contains("only part"), l.headline)
    }

    func testAConnectionThatDropsMidSearchIsNeverPresentedAsFinished() async {
        // MUTATION: delete the `live.streamEnded(...)` call after the loop in runLive: the stage stays `.looking` forever.
        let hub = LiveHub()
        let m = AISearchModel(hubProvider: { hub })
        m.start("dragon")
        await until("open") { hub.asked.count == 1 }
        hub.emit(find("1", "Flexi Dragon"))
        await until("find") { self.live(m)?.finds.count == 1 }
        hub.end()                                   // the stream closes with no `summary` and no `done`
        await until("interrupted") { if case .interrupted? = self.live(m)?.stage { return true } else { return false } }
        let l = live(m)!
        XCTAssertFalse(l.showsSpinner)
        XCTAssertTrue(l.headline.contains("only part"), l.headline)
        XCTAssertEqual(l.finds.count, 1)
    }

    // MARK: the wire

    func testEveryEventTheHubSendsParses() {
        XCTAssertEqual(AISearchEvent.parse(started), .started(sites: ["printables", "makerworld"]))
        XCTAssertEqual(AISearchEvent.parse(ev(["type": "plan", "round": 1, "queries": ["flexi dragon"], "still_looking": true])),
                       .plan(round: 1, queries: ["flexi dragon"]))
        if case .find(let item, let n) = AISearchEvent.parse(find("9", "Nine", site: "makerworld", n: 4)) {
            XCTAssertEqual(item.id, "makerworld:9"); XCTAssertEqual(item.title, "Nine"); XCTAssertEqual(n, 4)
            XCTAssertEqual(item.downloads, 200); XCTAssertNil(item.thumbUrl)
            XCTAssertTrue(item.timeNote?.hasPrefix("Print time not read yet") == true)
        } else { XCTFail("find did not parse") }
        XCTAssertEqual(AISearchEvent.parse(ev(["type": "searched", "query": "q", "site": "printables", "returned": 20, "new": 20, "good": 3,
                                               "searches_done": 2, "finds": 3, "still_looking": true])),
                       .searched(query: "q", site: "printables", searchesDone: 2, finds: 3))
        XCTAssertEqual(AISearchEvent.parse(concluding), .concluding(finds: 3, reason: "exhausted"))
        XCTAssertEqual(AISearchEvent.parse(done), .done(stoppedBecause: "exhausted"))
        XCTAssertEqual(AISearchEvent.parse(ev(["type": "something_new"])), .unknown)
        XCTAssertEqual(AISearchEvent.parse(Data("not json".utf8)), .unknown)
    }

    func testTheClientReadsTheSSEFramingAndIgnoresKeepAlives() async throws {
        // Drives the REAL HTTPHubClient over a URLProtocol stub: the request, the framing, the keep-alive comment.
        // MUTATION: change the path in `aiSearchStream` to "/v1/ask/ai-search" or drop the PrinterStream.payload filter.
        StubURLProtocol.reset()
        defer { StubURLProtocol.reset() }
        let frames = [started, find("1", "Flexi Dragon"), summary(["1"], of: 1)].map { "data: " + String(decoding: $0, as: UTF8.self) + "\n\n" }
        let text = frames[0] + ": keep-alive\n\n" + frames[1] + frames[2]
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(200, text) }
        let client = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "tok", session: StubURLProtocol.session())
        var got: [AISearchEvent] = []
        for try await d in client.aiSearchStream(description: "a dragon") { got.append(AISearchEvent.parse(d)) }
        XCTAssertEqual(got.count, 3, "the keep-alive comment is not an event")
        let req = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(req.request.url?.path, "/v1/ask/ai-search/stream")
        XCTAssertEqual(req.request.httpMethod, "POST")
        XCTAssertEqual(StubURLProtocol.json(req.body)["description"] as? String, "a dragon")
        XCTAssertEqual(req.request.value(forHTTPHeaderField: "Authorization"), "Bearer tok")
    }

    func testTheSearchRequestNeverGivesUpBeforeFifteenMinutes() async throws {
        // No timeout under 15 minutes. The agentic search is the longest ask, and a client that gives up mid-stream throws away finds the
        // customer could already see. This pins what actually reaches the wire (`AskTimeouts.clamped` applied), not the literal in the
        // source. A keep-alive every 15 s is a liveness signal, not a deadline.
        // MUTATION (run both ways): the request literal set to 120 stays green, because `clamped` lifts it, which is the point;
        // the literal at 120 AND `AskTimeouts.floor` at 60 goes red.
        StubURLProtocol.reset()
        defer { StubURLProtocol.reset() }
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(200, "") }
        let client = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "tok", session: StubURLProtocol.session())
        for try await _ in client.aiSearchStream(description: "x") {}
        let req = try XCTUnwrap(StubURLProtocol.seen.first).request
        XCTAssertGreaterThanOrEqual(req.timeoutInterval, 900)
    }

    func testTheClientTurnsAnHTTP429IntoAnErrorBeforeAnyEvent() async throws {
        // MUTATION: delete the non-2xx branch in `aiSearchStream`: the 429 body is then parsed as an (ignored) line, the stream
        // finishes with NO error, and `thrown` stays nil.
        StubURLProtocol.reset()
        defer { StubURLProtocol.reset() }
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(429, #"{"reason":"A search is already running.","fix":"Wait for it to finish."}"#) }
        let client = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "tok", session: StubURLProtocol.session())
        var thrown: Error?
        do { for try await _ in client.aiSearchStream(description: "x") {} } catch { thrown = error }
        XCTAssertEqual(thrown as? HubError, .server(status: 429, message: "A search is already running. Wait for it to finish."))
    }

    // MARK: History: a stored search replays into the same screen

    private func pastRow(_ id: String, finished: Bool = true, finds: Int = 2) -> AISearchPast {
        AISearchPast(id: id, description: "a bendy dragon", startedAt: Date(timeIntervalSince1970: 1_800_000_000), findCount: finds, finished: finished)
    }

    func testReplayingStoredEventsGivesTheSameScreenAsTheLiveStream() async {
        // MUTATION: make `replay` skip `apply` for `.find` (or return a fresh AISearchLive): the equality fails.
        let events = [started, find("1", "Flexi Dragon"), find("2", "Low Poly Dragon", n: 2), concluding, summary(["printables:1"], of: 2), done]
        var streamed = AISearchLive(description: "a bendy dragon")
        for e in events { streamed.apply(AISearchEvent.parse(e)) }
        let replayed = AISearchLive.replay(description: "a bendy dragon", events: events, finished: true)
        XCTAssertEqual(replayed, streamed)
        XCTAssertEqual(replayed.stage, .finished)
        XCTAssertEqual(replayed.finds.map(\.title), ["Flexi Dragon", "Low Poly Dragon"])
        XCTAssertEqual(replayed.finds.first?.link?.absoluteString, "https://example.com/1")
    }

    func testARunCutShortReplaysAsPartialAndSaysSo() {
        // MUTATION: drop `streamEnded` from `replay`: the stage stays `.looking` and the screen claims to be still searching.
        let l = AISearchLive.replay(description: "d", events: [started, find("1", "Flexi Dragon")], finished: false)
        guard case .interrupted(let why) = l.stage else { return XCTFail("a cut-short search must not read as running or finished") }
        XCTAssertTrue(why.contains("cut short"))
        XCTAssertEqual(l.finds.count, 1)
    }

    func testOpeningAPastSearchShowsItsResultsAndMoreLikeThisStillWorks() async {
        // MUTATION: openPast sets no phase (or never reads the entry): the wait fails.
        let hub = LiveHub()
        let events = [started, find("1", "Flexi Dragon"), concluding, summary(["printables:1"], of: 1), done]
        hub.pastRows = [pastRow("a")]
        hub.pastFull["a"] = AISearchPastFull(past: pastRow("a"), events: events)
        hub.similar = .success(AISearchAnswer(stage: 2, curated: true, picks: [AISearchItem(id: "printables:9", site: "printables", title: "Mini Dragon", url: "https://x", reason: "Same maker.")], overview: "o"))
        let m = AISearchModel(hubProvider: { hub })
        await m.loadPast()
        XCTAssertEqual(m.past.map(\.id), ["a"])
        m.openPast("a")
        await until("opened") { self.live(m)?.stage == .finished }
        XCTAssertEqual(live(m)?.finds.map(\.title), ["Flexi Dragon"])
        m.findSimilar(to: live(m)!.finds[0])
        await until("similar shown") { self.live(m)?.similar?.items.map(\.title) == ["Mini Dragon"] }
    }

    func testAPastSearchTheMacNoLongerHasIsSaidAndDropped() async {
        let hub = LiveHub()
        hub.pastRows = [pastRow("gone")]
        let m = AISearchModel(hubProvider: { hub })
        await m.loadPast()
        await m.runOpenPast("gone")
        XCTAssertEqual(m.phase, .idle)
        XCTAssertNotNil(m.pastProblem)
        XCTAssertTrue(m.past.isEmpty)
    }

    func testDeletingAPastSearchRemovesItHereAndOnTheMac() async {
        // MUTATION: deletePast only edits the local list: `hub.deleted` stays empty.
        let hub = LiveHub()
        hub.pastRows = [pastRow("a"), pastRow("b")]
        let m = AISearchModel(hubProvider: { hub })
        await m.loadPast()
        m.deletePast("a")
        XCTAssertEqual(m.past.map(\.id), ["b"])
        await until("hub told") { hub.deleted == ["a"] }
    }

    func testTheRowSaysHowManyFindsAndWhetherItWasCutShort() {
        let now = Date(timeIntervalSince1970: 1_800_000_000 + 7200)
        XCTAssertEqual(AISearchSheet.pastSubtitle(pastRow("a", finds: 1), now: now), "1 find · 2 hours ago")
        XCTAssertTrue(AISearchSheet.pastSubtitle(pastRow("a", finished: false, finds: 3), now: now).hasPrefix("3 finds so far"))
    }

    func testTheStoredEntryDecodesFromTheHubsWireForm() throws {
        let body = #"{"id":"x1","description":"d","started_at":"2026-11-09T10:00:00Z","find_count":1,"finished":true,"events":[{"type":"started","sites":["printables"]},{"type":"done","stopped_because":"enough"}]}"#
        let full = try AISearchPastFull.decode(Data(body.utf8))
        XCTAssertEqual(full.past.id, "x1"); XCTAssertEqual(full.events.count, 2)
        XCTAssertEqual(AISearchEvent.parse(full.events[1]), .done(stoppedBecause: "enough"))
        let list = try HubCoding.decode(AISearchPastList.self, from: Data(#"{"searches":[{"id":"x1","description":"d","started_at":"2026-11-09T10:00:00Z","find_count":1,"finished":false}]}"#.utf8))
        XCTAssertEqual(list.searches.first?.finished, false)
    }
}
