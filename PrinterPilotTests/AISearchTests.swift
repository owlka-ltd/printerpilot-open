import XCTest
@testable import PrinterPilot

// AI search on the phone: what it asks the Mac, what it shows, and above all WHEN it is allowed to say "AI picked these".

private func item(_ id: String, _ title: String, reason: String? = "Fits.", direction: String? = nil) -> AISearchItem {
    AISearchItem(id: "printables:\(id)", site: "printables", title: title, url: "https://www.printables.com/model/\(id)-x",
                 thumbUrl: nil, summary: nil, category: nil, designer: "alice", likes: 1588, downloads: 16231,
                 reason: reason, direction: direction)
}

private final class SearchHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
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

    var stage1: Result<AISearchAnswer, Error> = .success(AISearchAnswer(
        stage: 1, curated: true, picks: [item("1", "Flexi Dragon", direction: "moves"), item("4", "Low Poly Dragon", direction: "static")],
        overview: "Moving wyverns and still ones.", question: "", terms: ["dragon"], reason: "", index: AISearchIndexInfo(items: 900, updatedAt: nil)))
    var stage2: Result<AISearchAnswer, Error> = .success(AISearchAnswer(
        stage: 2, curated: true, picks: [item("2", "Flexi Dragon Mini")], overview: "Same maker, same style.", question: nil, terms: nil,
        reason: "", index: nil))
    /// When true, stage 1 and 2 wait (cancellation-aware, like a real network call) until `release()`. No clock decides the
    /// outcome: tests wait on `started` / `exited`, which this class counts.
    var gated = false
    /// When true the gate keeps waiting even after its task is cancelled, then answers. This is how a real network call that
    /// was already in flight behaves when the customer leaves: the answer ARRIVES after the reset. Without it the stub's
    /// cancellation-aware gate may throw first and a stale-failure test would pass without ever reaching the guard.
    var ignoresCancellation = false
    private let lock = NSLock()
    private var _released = false, _started = 0, _exited = 0
    func release() { lock.lock(); _released = true; lock.unlock() }
    var started: Int { lock.lock(); defer { lock.unlock() }; return _started }
    var exited: Int { lock.lock(); defer { lock.unlock() }; return _exited }
    private func gate() async throws {
        lock.lock(); _started += 1; lock.unlock()
        defer { lock.lock(); _exited += 1; lock.unlock() }
        guard gated else { return }
        while true {
            lock.lock(); let go = _released; lock.unlock()
            if go { return }
            if ignoresCancellation {
                try? await Task.sleep(nanoseconds: 5_000_000)     // returns at once once cancelled: yield, never throw
                await Task.yield()
            } else {
                try Task.checkCancellation()
                try await Task.sleep(nanoseconds: 5_000_000)
            }
        }
    }
    private(set) var asked: [String] = []
    private(set) var similarAsked: [(String, String)] = []

    /// `start` now runs the streamed search; these tests pin start/cancel bookkeeping, which is the same gate.
    func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { c in
            let t = Task {
                self.asked.append(description)
                do { try await self.gate(); c.finish() } catch { c.finish(throwing: error) }
            }
            c.onTermination = { _ in t.cancel() }
        }
    }

    func askAISearch(description: String) async throws -> AISearchAnswer {
        asked.append(description)
        try await gate()
        return try stage1.get()
    }
    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer {
        similarAsked.append((description, id))
        try await gate()
        return try stage2.get()
    }
}

@MainActor
final class AISearchModelTests: XCTestCase {
    func testStageOneShowsTheSpreadWithTheAIsOverviewAndEachDirection() async {
        let hub = SearchHub()
        let m = AISearchModel(hubProvider: { hub })
        await m.run("a bendy dragon")
        guard case .spread(let s) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertEqual(s.items.map(\.title), ["Flexi Dragon", "Low Poly Dragon"])
        XCTAssertEqual(s.items.map(\.direction), ["moves", "static"])
        XCTAssertEqual(s.overview, "Moving wyverns and still ones.")
        XCTAssertEqual(hub.asked, ["a bendy dragon"])
    }

    func testTheAIsQuestionIsCarriedThroughForAnAmbiguousRequest() async {
        let hub = SearchHub()
        hub.stage1 = .success(AISearchAnswer(stage: 1, curated: true, picks: [item("1", "x")], overview: "Two camps.",
                                             question: "Do you want it to move?", terms: nil, reason: nil, index: nil))
        let m = AISearchModel(hubProvider: { hub })
        await m.run("dragon")
        guard case .spread(let s) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertEqual(s.question, "Do you want it to move?")
    }

    func testAnUncuratedAnswerIsNeverShownAsAShortlistEvenIfItCarriesPicks() async {
        // MUTATION: drop `a.curated` from the guard in `run` and picks of an answer that says it is not curated are shown.
        let hub = SearchHub()
        hub.stage1 = .success(AISearchAnswer(stage: 1, curated: false, picks: [item("1", "x")], overview: nil, question: nil,
                                             terms: nil, reason: "The AI found nothing that matches.", index: nil))
        let m = AISearchModel(hubProvider: { hub })
        await m.run("dragon")
        XCTAssertEqual(m.phase, .plain(PlainResults(terms: "dragon", reason: "The AI found nothing that matches.")))
    }

    func testNoAIFallsBackToPlainResultsWithTheHubsOwnSentence() async {
        let hub = SearchHub()
        hub.stage1 = .failure(HubError.server(status: 422, message: "No AI is set up on this hub."))
        let m = AISearchModel(hubProvider: { hub })
        await m.run("a dragon")
        XCTAssertEqual(m.phase, .plain(PlainResults(terms: "dragon", reason: "No AI is set up on this hub.")))
        // Changed: it was the raw "a dragon". A sentence in a site's keyword box finds nothing; subject words only.
    }

    func testAnEmptyIndexFallsBackAndSaysSo() async {
        let hub = SearchHub()
        hub.stage1 = .success(AISearchAnswer(stage: 1, curated: false, picks: [], overview: nil, question: nil, terms: [],
                                             reason: "The search index has not been built on this Mac yet.", index: nil))
        let m = AISearchModel(hubProvider: { hub })
        await m.run("dragon")
        guard case .plain(let p) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertTrue(p.reason.contains("not been built"))
    }

    func testNoHubIsAPlainFallbackNotACrash() async {
        let m = AISearchModel(hubProvider: { nil })
        await m.run("dragon")
        guard case .plain = m.phase else { return XCTFail("\(m.phase)") }
    }

    // MARK: - no AI: the index, never the raw sentence

    private static let weekly = "You have used all of your Claude weekly limit."

    private func keywordAnswer(items: [AISearchItem], searched: [String]) -> AISearchAnswer {
        AISearchAnswer(stage: 1, curated: false, picks: items, overview: nil, question: nil, terms: ["small", "glance"],
                       reason: Self.weekly, index: AISearchIndexInfo(items: 574, updatedAt: nil), keyword: true, searched: searched)
    }

    func testKeywordAnswerFromTheHubIsShownAsIndexResultsAndNeverAsAShortlist() async {
        // MUTATION: drop the `a.keyword == true` branch in `run` and this lands in .plain, the site boxes again.
        let hub = SearchHub()
        hub.stage1 = .success(keywordAnswer(items: [item("1", "Tiny Gnome", reason: nil)], searched: ["makerworld"]))
        let m = AISearchModel(hubProvider: { hub })
        await m.run("I want to find small things we can see at a glance")
        guard case .keyword(let k) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertEqual(k.items.map(\.title), ["Tiny Gnome"])
        XCTAssertEqual(k.terms, ["small", "glance"])
        XCTAssertEqual(k.reason, Self.weekly)
    }

    func testKeywordNoticeSaysNoAIKeepsTheReasonAndNamesOnlyTheSiteInTheIndex() {
        // MUTATION: say "both sites" or drop the `missing` sentence and the first and last assertions fail.
        let k = KeywordResults(terms: ["small", "glance"], items: [item("1", "Tiny Gnome")], reason: Self.weekly, searched: ["makerworld"])
        let n = AISearchSheet.keywordNotice(k)
        XCTAssertTrue(n.hasPrefix("AI search could not choose a shortlist. \(Self.weekly)"), n)
        XCTAssertTrue(n.contains("plain keyword matches for small, glance from the index on your Mac, not an AI shortlist"), n)
        XCTAssertTrue(n.contains("The index only covers MakerWorld so far, so Printables was not searched."), n)
        XCTAssertFalse(n.contains("both sites"), n)
    }

    func testKeywordNoticeWhenTheIndexHoldsBothSitesDoesNotClaimAGap() {
        let k = KeywordResults(terms: ["gnome"], items: [item("1", "Tiny Gnome")], reason: "r", searched: ["makerworld", "printables"])
        let n = AISearchSheet.keywordNotice(k)
        XCTAssertTrue(n.contains("The index covers MakerWorld and Printables."), n)
        XCTAssertFalse(n.contains("not searched"), n)
    }

    func testKeywordNoticeWhenNothingMatchesSaysSoPlainly() {
        // MUTATION: show the "plain keyword matches" sentence for an empty list and this fails.
        let k = KeywordResults(terms: ["zeppelin"], items: [], reason: Self.weekly, searched: ["makerworld"])
        let n = AISearchSheet.keywordNotice(k)
        XCTAssertTrue(n.contains("I looked in the index on your Mac for zeppelin and found nothing."), n)
        XCTAssertFalse(n.contains("These are"), n)
        XCTAssertTrue(n.contains("Printables was not searched"), n)
    }

    func testAnOldHubOrNoHubFallsBackToSubjectWordsNotTheSentence() async {
        // MUTATION: revert `fallback` to PlainResults(terms: description, ...) and the sentence goes to the sites again.
        let sentence = "I want to find small things we can see at a glance"
        let m = AISearchModel(hubProvider: { nil })
        await m.run(sentence)
        guard case .plain(let p) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertEqual(p.terms, "small glance")
    }

    func testKeywordsDropFillerAndMatchTheHubsSampleSentence() {
        // The hub test pins the same pair in test_a_sentence_becomes_its_subject_words_and_not_the_sentence.
        XCTAssertEqual(SearchKeywords.extract("I want to find small things we can see at a glance"), ["small", "glance"])
        XCTAssertEqual(SearchKeywords.extract("a bendy dragon for my desk, a DRAGON"), ["bendy", "dragon", "desk"])
        XCTAssertEqual(SearchKeywords.terms("the of and"), "the of and", "all filler: search what they typed rather than nothing")
    }

    func testAnUncuratedAnswerWithoutTheKeywordFlagIsStillPlain() async {
        let hub = SearchHub()
        hub.stage1 = .success(AISearchAnswer(stage: 1, curated: false, picks: [], overview: nil, question: nil, terms: [],
                                             reason: "not built", index: nil))
        let m = AISearchModel(hubProvider: { hub })
        await m.run("small dragon")
        XCTAssertEqual(m.phase, .plain(PlainResults(terms: "small dragon", reason: "not built")))
    }

    func testStageTwoAsksForTheChosenIdWithTheOriginalWordsAndKeepsTheSpread() async {
        let hub = SearchHub()
        let m = AISearchModel(hubProvider: { hub })
        await m.run("a bendy dragon")
        guard case .spread(let s) = m.phase else { return XCTFail("\(m.phase)") }
        await m.runSimilar(s, s.items[0])
        XCTAssertEqual(hub.similarAsked.first?.0, "a bendy dragon")
        XCTAssertEqual(hub.similarAsked.first?.1, "printables:1")
        guard case .close(let kept, let close) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertEqual(kept, s, "the first list is still there to go back to")
        XCTAssertEqual(close.items.map(\.title), ["Flexi Dragon Mini"])
        XCTAssertEqual(close.overview, "Same maker, same style.")
        m.backToSpread()
        XCTAssertEqual(m.phase, .spread(s))
    }

    func testStageTwoThatFindsNothingKeepsTheSpreadAndSaysWhy() async {
        // MUTATION: replace the guard's `closeProblem = ...` with `phase = .close(...)` and an empty "AI picked these" list appears.
        let hub = SearchHub()
        let m = AISearchModel(hubProvider: { hub })
        await m.run("dragon")
        guard case .spread(let s) = m.phase else { return XCTFail() }
        hub.stage2 = .success(AISearchAnswer(stage: 2, curated: false, picks: [], overview: nil, question: nil, terms: nil,
                                             reason: "The AI did not find anything in the index close to that one.", index: nil))
        await m.runSimilar(s, s.items[0])
        XCTAssertEqual(m.phase, .spread(s))
        XCTAssertEqual(m.closeProblem, "The AI did not find anything in the index close to that one.")
        XCTAssertNil(m.closingTitle)
    }

    /// Polls a condition on the main actor, up to 20 s. A timeout is a FAILURE with a name, never a silent pass.
    private func until(_ what: String, file: StaticString = #filePath, line: UInt = #line, _ cond: () -> Bool) async {
        let deadline = Date().addingTimeInterval(20)
        while !cond() {
            if Date() > deadline { return XCTFail("timed out waiting for: \(what)", file: file, line: line) }
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
    }

    func testASearchStartedAfterAResetCanStillBeCancelled() async {
        // MUTATION: make `finish(_:)` clear `task` unconditionally and the cancelled first search's tail wipes the second
        // search's handle, so `cancel()` cancels nothing and the second search finishes and shows a list anyway.
        let hub = SearchHub()
        hub.gated = true
        let m = AISearchModel(hubProvider: { hub })
        m.start("one")
        await until("first search reached the hub") { hub.started == 1 }
        m.reset()
        m.start("two")
        await until("second search reached the hub") { hub.started == 2 }
        await until("the cancelled first search has fully wound up") { m.finishedCount == 1 }
        m.cancel()
        await until("the second search has wound up") { m.finishedCount == 2 }
        hub.release()
        if case .spread = m.phase { XCTFail("the second search was cancelled but still delivered a list") }
        XCTAssertEqual(hub.exited, 2)
    }

    func testASecondStartWhileOneIsRunningIsIgnoredNotDoubled() async {
        let hub = SearchHub()
        hub.gated = true
        let m = AISearchModel(hubProvider: { hub })
        m.start("one")
        m.start("two")
        await until("the search reached the hub") { hub.started == 1 }
        hub.release()
        await until("the search finished") { m.finishedCount == 1 }
        XCTAssertEqual(hub.asked, ["one"])
    }

    func testAStageTwoFailureThatArrivesAfterAResetIsNotShownOnTheNextScreen() async {
        // MUTATION: remove `|| Task.isCancelled` from runSimilar's catch and the stale failure lands in `closeProblem`.
        let hub = SearchHub()
        let m = AISearchModel(hubProvider: { hub })
        await m.run("dragon")
        guard case .spread(let s) = m.phase else { return XCTFail("\(m.phase)") }
        hub.gated = true
        hub.ignoresCancellation = true              // the failure must ARRIVE after the reset, every time, not sometimes
        hub.stage2 = .failure(HubError.server(status: 502, message: "Claude is not signed in on this Mac."))
        m.findSimilar(to: s.items[0])
        await until("stage two reached the hub") { hub.started == 2 }
        m.reset()
        hub.release()                                   // the gate, then the stage-2 failure, arrive AFTER the reset
        await until("the stale stage two has wound up") { m.finishedCount == 1 }
        XCTAssertNil(m.closeProblem, "a stale failure must not appear on a screen the customer has left")
        XCTAssertEqual(m.phase, .idle)
    }

    func testStageTwoFailingDoesNotLoseTheFirstList() async {
        let hub = SearchHub()
        let m = AISearchModel(hubProvider: { hub })
        await m.run("dragon")
        guard case .spread(let s) = m.phase else { return XCTFail() }
        hub.stage2 = .failure(HubError.server(status: 502, message: "Claude is not signed in on this Mac."))
        await m.runSimilar(s, s.items[0])
        XCTAssertEqual(m.phase, .spread(s))
        XCTAssertEqual(m.closeProblem, "Claude is not signed in on this Mac.")
    }
}

final class AISearchWireTests: XCTestCase {
    func testTheHubsStageOneAnswerDecodes() throws {
        let json = #"""
        {"stage":1,"curated":true,"terms":["flexi dragon"],"reason":"","overview":"Two camps.","question":"",
         "index":{"items":900,"updated_at":"2026-10-13T10:00:00+00:00","sources":["printables"]},
         "picks":[{"id":"printables:1","site":"printables","title":"Flexi Dragon","url":"https://www.printables.com/model/1-x",
                   "thumb_url":"https://media.printables.com/a.jpg","summary":"s","category":"Toys","designer":"alice",
                   "likes":1588,"downloads":16231,"reason":"Fits.","direction":"moves",
                   "listed_hours":9.81,"listed_for":"MK3S","time_note":"Listed as 9.8 h for MK3S. Your printer may differ; the real time comes from slicing."},
                  {"id":"printables:2","site":"printables","title":"No Time","url":"https://www.printables.com/model/2-x",
                   "likes":1,"downloads":2,"listed_hours":null,"listed_for":"","time_note":"No print time listed. It is known once sliced for your printer."}]}
        """#
        let a = try HubCoding.decode(AISearchAnswer.self, from: Data(json.utf8))
        XCTAssertTrue(a.curated)
        XCTAssertEqual(a.picks?.first?.thumbUrl, "https://media.printables.com/a.jpg")
        XCTAssertEqual(a.picks?.first?.figures, "1.6K likes · 16.2K downloads")
        XCTAssertEqual(a.index?.updatedAt, "2026-10-13T10:00:00+00:00")
        XCTAssertEqual(a.picks?[0].listedHours, 9.81)
        XCTAssertEqual(a.picks?[0].listedFor, "MK3S")
        // A model with no listed time still decodes, still has a sentence, and is NOT dropped: absence is stated, not hidden.
        XCTAssertNil(a.picks?[1].listedHours)
        XCTAssertEqual(a.picks?[1].timeNote, "No print time listed. It is known once sliced for your printer.")
        XCTAssertEqual(a.picks?.count, 2)
    }

    func testAnUncuratedAnswerDecodesWithoutPicks() throws {
        let a = try HubCoding.decode(AISearchAnswer.self, from: Data(#"{"stage":1,"curated":false,"picks":[],"terms":[],"reason":"r","index":{"items":0}}"#.utf8))
        XCTAssertFalse(a.curated)
        XCTAssertEqual(a.reason, "r")
    }
}

final class AISearchWordsTests: XCTestCase {
    func testTheRowIsCalledAISearchWithOwnersSubtitleAndKeepsItsId() throws {
        let row = try XCTUnwrap(MakeSource.doors(cadReady: true, meshyReady: false).flatMap(\.options).first { $0.id == "findboth" })
        XCTAssertEqual(row.title, "AI search")
        XCTAssertEqual(row.blurb, "Describe what you want and let AI curate a shortlist for you to review")
        XCTAssertEqual(AISearchSheet.title, "AI search")
    }

    func testTheFallbackNoticeSaysTheAIDidNotChoose() {
        let n = AISearchSheet.plainNotice("No AI is set up on this hub.")
        XCTAssertTrue(n.hasPrefix("AI search could not choose a shortlist."))
        XCTAssertTrue(n.contains("No AI is set up on this hub."))
        XCTAssertFalse(n.contains("AI picked these"))
    }
}
