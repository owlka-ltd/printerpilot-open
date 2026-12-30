import SwiftUI
import XCTest
@testable import PrinterPilot

/// The three asks end to end through the models, against the demo hub (`MockHubAsk.swift`), whose answers are written in the
/// real wire shapes. What is pinned here is what the customer SEES and CAN UNDO, and that a refusal is the hub's own sentence
/// and leaves everything as it was.
@MainActor
final class AskDesignFlowTests: XCTestCase {
    private func model(_ hub: MockHub) -> AskDesignModel { AskDesignModel(hub: { hub }) }

    /// MUTATION: make `askForOptions` set `showingOptions` without looking at `needsPrinter`, or drop the `didSet`.
    func testAFewToChooseFromAsksWhichPrinterFirstAndThenGoesOn() async {
        let m = model(MockHub(ticking: false))
        await m.loadPrinters()
        m.printerId = nil
        XCTAssertTrue(m.needsPrinter, "the demo hub has several printers")
        m.askForOptions()
        XCTAssertEqual(m.waitingForPrinter, .few)
        XCTAssertFalse(m.showingOptions)
        m.printerId = m.printers.first?.id
        XCTAssertNil(m.waitingForPrinter)
        XCTAssertTrue(m.showingOptions)
    }

    /// MUTATION: make `makeIt` call `submit` without looking at `needsPrinter`, or drop `submit` from the `didSet`.
    func testMakeItAsksWhichPrinterFirstAndThenBuildsOnce() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.loadPrinters()
        m.printerId = nil
        m.request = "a coaster"
        XCTAssertTrue(m.canSubmit, "Make it can be tapped with no printer chosen")
        await m.makeIt()
        XCTAssertEqual(m.waitingForPrinter, .one)
        var calls = await hub.askDesignCalls
        XCTAssertEqual(calls, [], "nothing is asked of the Mac yet")
        m.printerId = m.printers.first?.id
        for _ in 0..<100 where calls.isEmpty {
            try await Task.sleep(nanoseconds: 50_000_000)
            calls = await hub.askDesignCalls
        }
        XCTAssertEqual(calls, ["a coaster"])
        XCTAssertNil(m.waitingForPrinter)
    }

    /// MUTATION: make `UnsavedWork.question` offer a question while any holder has none.
    func testTheLeaveQuestionIsOfferedOnlyWhenEveryHolderHasOne() {
        let steps = UUID(), sort = UUID()
        defer { UnsavedWork.set(steps, holding: false); UnsavedWork.set(sort, holding: false) }
        UnsavedWork.set(steps, holding: true, question: CadWorkbenchView.leaveQuestion)
        XCTAssertEqual(UnsavedWork.question, CadWorkbenchView.leaveQuestion)
        UnsavedWork.set(sort, holding: true)
        XCTAssertNil(UnsavedWork.question)
    }

    /// Two screens with different questions: one sentence that is true of both. MUTATION: return `one` whatever the others ask.
    func testTwoDifferentQuestionsBecomeOneThatIsTrueOfBoth() {
        let steps = UUID(), settings = UUID()
        defer { UnsavedWork.set(steps, holding: false); UnsavedWork.set(settings, holding: false) }
        UnsavedWork.set(steps, holding: true, question: CadWorkbenchView.leaveQuestion)
        UnsavedWork.set(settings, holding: true, question: ModelPageView.leaveQuestion)
        XCTAssertEqual(UnsavedWork.question, .general)
    }

    /// While design steps are being built there is nothing to ask, so a sentence is said instead of nothing.
    /// MUTATION: return nil from `UnsavedWork.wait`, or drop `wait:` from `set`.
    func testAskingWhileADesignIsBuildingSaysToWait() {
        let steps = UUID()
        defer { UnsavedWork.set(steps, holding: false) }
        XCTAssertNil(UnsavedWork.wait)
        UnsavedWork.set(steps, holding: true, question: nil, wait: CadWorkbenchView.stillBuilding)
        XCTAssertNil(UnsavedWork.question)
        XCTAssertEqual(UnsavedWork.wait, "Your design is still building. Ask the chat when it's done.")
        UnsavedWork.set(steps, holding: true, question: CadWorkbenchView.leaveQuestion, wait: CadWorkbenchView.stillBuilding)
        XCTAssertNil(UnsavedWork.wait, "once it is built the user is asked instead")
    }

    /// Only the sheet on top can show a question. MUTATION: make `isTop` true for every open sheet.
    func testOnlyTheSheetOnTopAnswers() {
        let under = UUID(), top = UUID()
        defer { UnsavedWork.sheetClosed(under); UnsavedWork.sheetClosed(top) }
        UnsavedWork.sheetOpened(under); UnsavedWork.sheetOpened(top)
        XCTAssertFalse(UnsavedWork.isTop(under))
        XCTAssertTrue(UnsavedWork.isTop(top))
        UnsavedWork.sheetClosed(top)
        XCTAssertTrue(UnsavedWork.isTop(under))
    }

    /// MUTATION: make `UnsavedWork.any` always false.
    func testUnsavedWorkIsKnownWhileAScreenHoldsIt() {
        let id = UUID()
        UnsavedWork.set(id, holding: true)
        XCTAssertTrue(UnsavedWork.any)
        UnsavedWork.set(id, holding: false)
        XCTAssertFalse(UnsavedWork.any)
    }

    func testASentenceBecomesABuiltDesignWithWhatTheAIChose() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        m.request = "a round coaster 90 mm"
        await m.submit()
        guard case .made(let rev, let message) = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertEqual(rev.source, "ai")
        XCTAssertEqual(rev.shapeKind, "cylinder")
        XCTAssertEqual(rev.ai?.changes?.first?.sentence, "Width across: 30 to 90 mm (you said 90 mm)")
        XCTAssertEqual(message, "Made a cylinder.")
        let calls = await hub.askDesignCalls
        XCTAssertEqual(calls, ["a round coaster 90 mm"], "the customer's words go to the hub as typed")
        let made = await hub.cadCreated
        XCTAssertEqual(made.count, 1)
    }

    /// REVERT: let `submit` build something when the hub said `created: false` and a refusal looks like a success.
    func testARequestTheHubCannotMeetIsRefusedInItsOwnWordsAndMakesNothing() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        m.request = "a working clock"
        await m.submit()
        XCTAssertEqual(m.phase, .refused(MockAsk.noMatch))
        let made = await hub.cadCreated
        XCTAssertTrue(made.isEmpty)
    }

    func testNoAIIsTheHubsSentenceNotAnApologyOfOurs() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        m.request = "offline please"
        await m.submit()
        XCTAssertEqual(m.phase, .failed(MockAsk.noAI))
    }

    func testAnEmptyRequestIsNeverSent() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        m.request = "   \n "
        XCTAssertFalse(m.canSubmit)
        await m.submit()
        let calls = await hub.askDesignCalls
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(m.phase, .idle)
    }

    func testNoHubSaysToConnectTheMac() async {
        let m = AskDesignModel(hub: { nil })
        m.request = "a coaster"
        await m.submit()
        XCTAssertEqual(m.phase, .failed("Connect your Mac first."))
    }
}

@MainActor
final class DesignAskFlowTests: XCTestCase {
    private func madeDesign(_ hub: MockHub, _ request: String = "a box 50 mm") async throws -> (CadRevision, DesignAskModel) {
        let a = try await hub.askDesign(request: request)
        let rev = try XCTUnwrap(a.revision)
        return (rev, DesignAskModel(revision: rev, hub: { hub }))
    }

    func testAskingForAChangeShowsTheNewVersionAndWhatChanged() async throws {
        let hub = MockHub(ticking: false)
        let (first, m) = try await madeDesign(hub)
        XCTAssertEqual(m.undoLabel, "Discard this design", "a first version has nothing to go back to")
        m.request = "make it taller"
        await m.ask()
        XCTAssertNotEqual(m.revision.revision, first.revision)
        XCTAssertEqual(m.revision.previous, first.revision)
        XCTAssertEqual(m.revision.ai?.changes?.first?.sentence, "Height: 20 to 30 mm (taller, as asked)")
        XCTAssertEqual(m.undoLabel, "Undo this change")
        XCTAssertEqual(m.request, "", "the box clears once the change is shown")
    }

    /// REVERT: take the undo path out and the customer has no way back from something they did not like.
    func testUndoGoesBackToTheOlderStepsWithoutDeletingAnything() async throws {
        let hub = MockHub(ticking: false)
        let (first, m) = try await madeDesign(hub)
        m.request = "make it taller"
        await m.ask()
        let changed = m.revision
        await m.undo()
        XCTAssertEqual(m.revision.source, "customer", "an undo is a version of its own")
        XCTAssertEqual(m.revision.previous, changed.revision, "history is kept, not rewritten")
        XCTAssertEqual(m.revision.shapeParams, first.shapeParams, "the old sizes are back")
        XCTAssertNil(m.undoLabel, "nothing the AI did is left to undo")
        let reverts = await hub.askRevertCalls
        XCTAssertEqual(reverts.map { $0.to }, [first.revision])
    }

    func testDiscardingAnUntouchedAIDesignRemovesItAndClosesTheScreen() async throws {
        let hub = MockHub(ticking: false)
        let (rev, m) = try await madeDesign(hub)
        await m.undo()
        XCTAssertTrue(m.discarded)
        let gone = await hub.askDiscarded
        XCTAssertEqual(gone, [rev.design])
        let left = await hub.cadCreated
        XCTAssertTrue(left.isEmpty)
    }

    func testAnInstructionTheHubCannotActOnChangesNothingAndSaysWhy() async throws {
        let hub = MockHub(ticking: false)
        let (first, m) = try await madeDesign(hub)
        m.request = "add a clip"
        await m.ask()
        XCTAssertEqual(m.revision.revision, first.revision)
        XCTAssertEqual(m.notice, MockAsk.noChange)
        XCTAssertFalse(m.noticeIsProblem)
        XCTAssertEqual(m.request, "add a clip", "what they typed is kept so they can adjust it")
    }

    func testAFailureIsTheHubsSentenceInRed() async throws {
        let hub = MockHub(ticking: false)
        let (_, m) = try await madeDesign(hub)
        m.request = "offline taller"
        await m.ask()
        XCTAssertEqual(m.notice, MockAsk.noAI)
        XCTAssertTrue(m.noticeIsProblem)
    }

    func testOnlyADesignTheAIMadeOffersAnUndo() throws {
        let mine = CadRevision(design: "d", revision: "r", name: "Mine")
        let m = DesignAskModel(revision: mine, hub: { nil })
        XCTAssertFalse(m.madeByAI)
        XCTAssertNil(m.undoLabel)
    }
}

@MainActor
final class SliceAskFlowTests: XCTestCase {
    private func planned(_ hub: MockHub) async throws -> AdaptFlowModel {
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await f.start()
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertTrue(f.phase.askIsPlan, "phase is \(f.phase)")
        // The numbers an ask is compared with exist only for a file he has SLICED, so he asks from a sliced plan.
        await f.sliceNow()
        XCTAssertTrue(f.phase.askPlan?.isReady == true, "phase is \(f.phase)")
        return f
    }

    /// "Ask the chat" on a page opened from here puts this question; without one Chat opened unseen under the page.
    /// MUTATION: drop `question:` from `AdaptFlowView`'s `holdsUnsavedWork`.
    func testAnAdaptedFileOnScreenHasALeaveQuestion() async throws {
        let hub = MockHub(ticking: false), app = AppModel(hub: hub)
        let f = try await planned(hub)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.rootViewController = UIHostingController(rootView: AdaptFlowView(model: f, onLeave: {})
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue))
        window.makeKeyAndVisible()
        for _ in 0..<60 where !UnsavedWork.any { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertTrue(UnsavedWork.any, "the sliced file is only here")
        XCTAssertEqual(UnsavedWork.question, AdaptFlowView.leaveQuestion)
        window.rootViewController = UIViewController()          // the view goes, and with it what it was holding
        for _ in 0..<60 where UnsavedWork.any { try await Task.sleep(nanoseconds: 50_000_000) }
        window.isHidden = true
        XCTAssertFalse(UnsavedWork.any)
    }

    /// After "Leave it" on a model sheet, "Ask the chat" on a printer page opens Chat at once: a closed screen holds nothing.
    /// MUTATION: drop `.onDisappear` from `HoldsUnsavedWork`, or `&& sheetIsUp` from `AskAbout.needsLeave` (the second check).
    func testAfterLeavingAModelSheetAskingFromAPrinterPageOpensChat() async throws {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let f = try await planned(hub)
        let flow = SliceFlowModel(path: "/x/cube.3mf", name: "Cube", hubProvider: { nil }, printersProvider: { [] }, preferredPrinter: nil)
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        let root = UIViewController()
        window.rootViewController = root
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        let plan = UIHostingController(rootView: AdaptFlowView(model: f, onLeave: {})
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue))
        root.present(plan, animated: false)
        for _ in 0..<100 where !UnsavedWork.any { try await Task.sleep(nanoseconds: 50_000_000) }
        plan.present(UIHostingController(rootView: ModelPageSheet(flow: flow).environmentObject(app).environmentObject(app.store)), animated: false)
        for _ in 0..<100 where plan.presentedViewController?.viewIfLoaded?.window == nil { try await Task.sleep(nanoseconds: 50_000_000) }

        let fromTheSheet = Notification(name: .askAbout, userInfo: ["subject": ChatSubject.file(path: "/x/cube.3mf", name: "Cube"), "leaving": false])
        XCTAssertTrue(AskAbout.needsLeave(fromTheSheet), "the sliced file is only on the screen underneath")
        XCTAssertEqual(UnsavedWork.question, .general)
        let leaveIt = Notification(name: .askAbout, userInfo: ["subject": ChatSubject.file(path: "/x/cube.3mf", name: "Cube"), "leaving": true])
        XCTAssertFalse(AskAbout.needsLeave(leaveIt), "already answered")
        AskAbout.closeSheets()
        for _ in 0..<100 where AskAbout.sheetIsUp || UnsavedWork.any { try await Task.sleep(nanoseconds: 50_000_000) }

        XCTAssertFalse(AskAbout.sheetIsUp)
        XCTAssertFalse(UnsavedWork.any, "a closed screen still holds its work")
        let fromAPrinter = Notification(name: .askAbout, userInfo: ["subject": ChatSubject.printer(name: "Snapmaker U1"), "leaving": false])
        XCTAssertFalse(AskAbout.needsLeave(fromAPrinter), "Chat opens")

        // Even if something were left holding, with no sheet up nothing would be closed, so there is nothing to ask.
        let left = UUID()
        UnsavedWork.set(left, holding: true)
        defer { UnsavedWork.set(left, holding: false) }
        XCTAssertFalse(AskAbout.needsLeave(fromAPrinter))
    }

    /// In the queue the slice is safe, so leaving asks nothing; a slice the hub did not take is still only here.
    /// MUTATION: set `queuedJobId` whatever `add` answers, or ignore `inTheQueue` in `holdsUnsavedWork`.
    func testASliceInTheQueueIsNoLongerHeldAndOneThatWasNotAddedIs() async throws {
        let f = try await planned(MockHub(ticking: false))
        XCTAssertTrue(f.holdsUnsavedWork)
        await f.addToQueue { _ in "Your hub did not answer." }
        XCTAssertNil(f.queuedJobId)
        XCTAssertEqual(f.queueProblem, "Your hub did not answer.")
        XCTAssertTrue(f.holdsUnsavedWork)
        await f.addToQueue { _ in nil }
        XCTAssertEqual(f.queuedJobId, f.slicedJobId)
        XCTAssertNil(f.queueProblem)
        XCTAssertFalse(f.holdsUnsavedWork)
        let asked = await f.ask("make this stronger")
        XCTAssertTrue(asked)
        XCTAssertNotEqual(f.queuedJobId, f.slicedJobId, "a new slice")
        XCTAssertTrue(f.holdsUnsavedWork, "the new slice is only here")
    }

    /// Asking on a file he has NOT sliced prepares it again with the change and does not slice it.
    /// REVERT: send `slice: true` from `reslice` unconditionally and `preparedSliceCalls`-style slicing happens: the result is `ready`.
    func testAskingOnAPreparedFileChangesItButDoesNotSliceIt() async throws {
        let hub = MockHub(ticking: false)
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await f.start()
        await f.adapt(f.offerRows[0].actions[0])
        let ok = await f.ask("make this stronger")
        XCTAssertTrue(ok)
        let plan = try XCTUnwrap(f.phase.askPlan)
        XCTAssertTrue(plan.isPrepared, "still not sliced")
        XCTAssertNil(plan.numbers)
        XCTAssertNotNil(plan.ai?.asked?.changes, "but the change is made and shown")
        let sent = await hub.applyCalls
        XCTAssertEqual(sent.last?.slice, false)
    }

    /// REVERT: do not send `request` and the hub never hears the customer's words.
    func testAskingSendsTheWordsAndShowsWhatChangedAndWhatItDidToTimeAndFilament() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        let before = try XCTUnwrap(f.phase.askPlan?.numbers)
        let ok = await f.ask("make this stronger")
        XCTAssertTrue(ok)
        let plan = try XCTUnwrap(f.phase.askPlan)
        let asked = try XCTUnwrap(plan.ai?.asked)
        XCTAssertEqual(asked.changes?.map(\.key), ["wall_loops", "sparse_infill_density"])
        XCTAssertEqual(asked.changes?.first?.sentence, "Wall count: 2 to 4 (more outlines make thin parts stronger)")
        XCTAssertEqual(f.askedEdits.map(\.key), ["wall_loops", "sparse_infill_density"])
        XCTAssertEqual(f.numbersBeforeAsk, before)
        let lines = AskDelta.lines(before: f.numbersBeforeAsk, after: plan.numbers)
        XCTAssertEqual(lines.count, 2)
        XCTAssertTrue(lines[0].hasSuffix("longer."), lines[0])
        let sent = await hub.applyCalls
        XCTAssertEqual(sent.last?.request, "make this stronger")
        XCTAssertEqual(sent.last?.asked, [], "nothing had been asked before")
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty, "asking sends nothing to any printer")
    }

    /// REVERT: undo by editing the shown plan instead of re-running and the numbers stop being a real slice.
    func testUndoingOneChangeReplaysTheOthersWithNoAI() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        await f.ask("make this stronger")
        let ok = await f.undo(key: "wall_loops")
        XCTAssertTrue(ok)
        XCTAssertEqual(f.askedEdits.map(\.key), ["sparse_infill_density"])
        let sent = await hub.applyCalls
        XCTAssertNil(sent.last?.request, "an undo asks nobody")
        XCTAssertEqual(sent.last?.asked?.map(\.key), ["sparse_infill_density"], "the edits go back as the hub gave them")
    }

    func testUndoEverythingGivesTheOriginalPlanBack() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        let original = f.phase.askPlan?.numbers
        await f.ask("make this stronger")
        await f.undoAll()
        XCTAssertEqual(f.askedEdits, [])
        XCTAssertEqual(f.phase.askPlan?.numbers, original, "the same slice as before anything was asked")
        XCTAssertNil(f.phase.askPlan?.ai?.asked?.changes?.first)
    }

    func testASecondAskAddsToTheFirstAndKeepsItsEdits() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        await f.ask("make this stronger")
        await f.ask("print it faster")
        XCTAssertEqual(Set(f.askedEdits.map(\.key)), ["wall_loops", "sparse_infill_density", "outer_wall_speed"])
        let sent = await hub.applyCalls
        XCTAssertEqual(sent.last?.asked?.count, 2, "the first ask's edits ride along")
    }

    /// The plan the customer was looking at must survive a failed ask, and the sentence is the hub's.
    /// REVERT: set `phase = .failed` on a failed ask and the plan is lost to a retry screen.
    func testAFailedAskLeavesThePlanAndShowsTheHubsSentence() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        await f.ask("make this stronger")
        let before = f.phase.askPlan
        let ok = await f.ask("offline please")
        XCTAssertFalse(ok)
        XCTAssertEqual(f.phase.askPlan, before)
        XCTAssertEqual(f.askProblem, MockAsk.noAI)
        XCTAssertEqual(f.askedEdits.map(\.key), ["wall_loops", "sparse_infill_density"], "nothing was lost")
    }

    func testADeclinedAskChangesNothingAndSaysWhy() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        let ok = await f.ask("print it in metal")
        XCTAssertTrue(ok, "the hub made a slice; it just changed nothing")
        XCTAssertEqual(f.askedEdits, [])
        XCTAssertEqual(f.phase.askPlan?.ai?.asked?.refused, "That needs a different printer or material, not a print setting.")
    }

    func testAnEmptyAskIsNotSent() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        let n = await hub.applyCalls.count
        let ok = await f.ask("  ")
        XCTAssertFalse(ok)
        XCTAssertEqual(f.askProblem, "Say what you want changed.")
        let after = await hub.applyCalls.count
        XCTAssertEqual(after, n)
    }

    func testAFreshAdaptationForgetsWhatWasAsked() async throws {
        let hub = MockHub(ticking: false)
        let f = try await planned(hub)
        await f.ask("make this stronger")
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertEqual(f.askedEdits, [])
        XCTAssertNil(f.numbersBeforeAsk)
    }
}

@MainActor
final class WhyFlowTests: XCTestCase {
    func testAnAnswerShowsWhatItRestsOnAndOnlyAsksTheHubWithTheRightSubject() async {
        let hub = MockHub(ticking: false)
        let m = AskWhyModel(subject: .check(design: "d", revision: "r"), hub: { hub })
        await m.ask("Why will this not print?")
        guard case .answered(let a) = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertTrue(a.answered)
        XCTAssertEqual(a.basedOn, ["summary", "checks"])
        let calls = await hub.askWhyCalls
        XCTAssertEqual(calls.map { $0.question }, ["Why will this not print?"])
        XCTAssertEqual(calls.first?.subject, .check(design: "d", revision: "r"))
    }

    func testNothingRecordedIsShownAsThatNotAsAnAnswer() async {
        let hub = MockHub(ticking: false)
        let m = AskWhyModel(subject: .print(attempt: "x"), hub: { hub })
        await m.ask("why did it fail?")
        guard case .answered(let a) = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertFalse(a.answered)
        XCTAssertTrue(a.answer.contains("nothing recorded"))
    }

    func testAFailureIsTheHubsSentence() async {
        let hub = MockHub(ticking: false)
        let m = AskWhyModel(subject: .slice(job: "j"), hub: { hub })
        await m.ask("offline why")
        XCTAssertEqual(m.phase, .failed(MockAsk.noAI))
    }

    func testABlankQuestionIsNotAsked() async {
        let hub = MockHub(ticking: false)
        let m = AskWhyModel(subject: .slice(job: "j"), hub: { hub })
        await m.ask("   ")
        XCTAssertEqual(m.phase, .idle)
        let calls = await hub.askWhyCalls
        XCTAssertTrue(calls.isEmpty)
    }
}

private extension AdaptFlowModel.Phase {
    var askIsPlan: Bool { if case .plan = self { return true }; return false }
    var askPlan: AdaptResult? { if case .plan(let r) = self { return r }; return nil }
}


/// HOW LONG A GENERATION IS GIVEN BEFORE THE PHONE GIVES UP.
///
/// The failure these pin is a build-12 blocker that was measured, not imagined: `/v1/ask/design` was wired to the real
/// generator, generation takes 19-294 s depending on what was asked for, and every ask call had a 180 s ceiling from
/// when that route only picked a catalogue shape. Shipping that means the customer taps "Describe it", waits three
/// minutes, and is told it failed — on the very feature built to answer "horrific failure on the first attempt at AI".
///
/// These assert the limit that actually reaches the wire, read back off the `URLRequest`, not merely that a constant
/// has a value. A constant nobody passes is worth nothing.
final class AskTimeoutTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset() }

    private var client: HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
    }

    /// Enough room over the slowest run measured that a slow day is not a failed day.
    private let headroom: Double = 1.4

    /// The limit that actually reached the wire for `path`.
    private func wireTimeout(forPath path: String, reply: String,
                             _ call: (HTTPHubClient) async -> Void) async throws -> TimeInterval {
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(200, reply) }
        await call(client)
        let req = try XCTUnwrap(StubURLProtocol.seen.first(where: { $0.request.url?.path == path })?.request,
                                "no request was made to \(path)")
        return req.timeoutInterval
    }

    // MARK: the two generation calls

    func testTheOptionsCallIsGivenMoreTimeThanTheSlowestGenerationEverMeasured() async throws {
        let recorded = try await wireTimeout(forPath: "/v1/ask/design/options", reply: "{}") { c in
            _ = try? await c.askDesignOptions(request: "a desk tidy")
        }
        XCTAssertGreaterThan(recorded, AskTimeouts.measuredWorstOptions * headroom,
                             """
                             Asking for several designs took \(AskTimeouts.measuredWorstOptions) s at its slowest on a \
                             real measurement, and each one is a sandbox run plus a printability check. A limit at or \
                             near that number fails on a slow day, which is the day the customer remembers. If you are \
                             lowering this, take a new measurement first and move measuredWorstOptions with it.
                             """)
        XCTAssertEqual(recorded, AskTimeouts.designOptions, "the call must use the documented limit, not its own number")
    }

    func testOneDesignIsGivenRoomForBothAttemptsAndTheCatalogueFallback() async throws {
        let recorded = try await wireTimeout(forPath: "/v1/ask/design",
                                             reply: #"{"created": false, "message": "no"}"#) { c in
            _ = try? await c.askDesign(request: "a hook")
        }
        // The route may spend both generation attempts AND then the catalogue's two calls, so one worst case is not
        // the budget: twice it is, plus the fallback.
        XCTAssertGreaterThan(recorded, AskTimeouts.measuredWorstSingle * 2 * headroom,
                             """
                             /v1/ask/design designs first and only falls back to a catalogue shape when it cannot get \
                             one through the checks, so the slow path is two generations and then the fallback. The \
                             slowest single generation measured \(AskTimeouts.measuredWorstSingle) s.
                             """)
        XCTAssertEqual(recorded, AskTimeouts.design)
    }

    // MARK: the rest of the ask calls, which share one ceiling

    func testChoosingAnAlreadyCheckedOptionIsNotGivenGenerationTime() async throws {
        // Choosing publishes geometry that already exists. It does no model work at all, so generation's budget would
        // only mean waiting half an hour to be told about a failure that happened at once.
        let recorded = try await wireTimeout(forPath: "/v1/ask/design/options/os-0123456789/choose",
                                             reply: #"{"design": "d"}"#) { c in
            _ = try? await c.chooseDesignOption(optionSet: "os-0123456789", option: 2)
        }
        XCTAssertEqual(recorded, AskTimeouts.quick,
                       "equal, not merely below: `<=` would also pass if someone cut this to five seconds")
    }

    func testTheAsksThatAreNotGenerationShareOneCeilingAndItIsNotGenerationsBudget() async throws {
        let recorded = try await wireTimeout(forPath: "/v1/cad/designs/d/revisions",
                                             reply: #"{"changed": false, "message": "no"}"#) { c in
            _ = try? await c.reviseCadDesign(design: "d", instruction: "longer")
        }
        XCTAssertEqual(recorded, AskTimeouts.quick,
                       "changing the NUMBERS of an existing design is two typed model calls and was never generation")
        XCTAssertLessThan(AskTimeouts.quick, AskTimeouts.design,
                          "a call that does no generation must not be given generation's budget")
    }

    func testTheMeasuredNumbersAreRecordedAsEvidenceAndAreNotThemselvesTheLimits() {
        // A limit equal to its own evidence is a limit that was never reasoned about.
        XCTAssertGreaterThan(AskTimeouts.design, AskTimeouts.measuredWorstSingle)
        XCTAssertGreaterThan(AskTimeouts.designOptions, AskTimeouts.measuredWorstOptions)
        XCTAssertGreaterThan(AskTimeouts.designOptions, AskTimeouts.design,
                             "several designs cost roughly their number in sandbox runs; one design cannot cost more")
    }

    // MARK: the timeout the user hit on the Make screen

    /// **THE BUG WAS ARITHMETIC, NOT TASTE.** The user, of the Make screen The app's ceiling for `POST /v1/ask/design` was 300
    /// s while the hub is permitted up to 1,680 s on the same request -- two generation attempts at (model 300 s + sandbox 60
    /// s + measure 180 s), then the catalogue fallback's TWO 300 s model calls (`choose_shape`, then `propose`). A single
    /// attempt may take 540 s, so the phone hung up before even the FIRST try had to finish, and no amount of waiting by the
    /// customer could change the outcome.
    ///
    /// **THE WORSE HALF OF THE SAME BUG WAS IN THE HUB, and it is not this file's to fix**: the relay tunnel cut
    /// EVERY relayed call at 55 s (`hub/printerpilot_hub/tunnel.py`), under the slowest measured generation, so
    /// over the relay no app-side ceiling could have helped. Pinned there by
    /// `test_the_tunnels_backstop_is_not_shorter_than_the_longest_wait_the_phone_will_sit_through`.
    ///
    /// This is the assertion that would have caught the app half, and it is a RELATION between the two sides rather
    /// than a number someone liked. `hubBudgetSingle` carries the hub's figure with every constant named in
    /// `AskTimeouts`' own doc comment, so lowering one half without the other turns this red.
    ///
    /// MUTANT: set `design` back to 300 (or to anything at or below `hubBudgetSingle`).
    func testOneDesignOutlastsTheHubsOwnBudgetForTheSameRequest() {
        XCTAssertGreaterThan(AskTimeouts.design, AskTimeouts.hubBudgetSingle,
                             """
                             The phone must not give up on work the Mac is still allowed to be doing. The hub's \
                             budget for one /v1/ask/design is \(AskTimeouts.hubBudgetSingle) s \
                             (GEN_ATTEMPTS=2 x (claude_cli.TIMEOUT_S=300 + sandbox.DEFAULT_WALL_S=60 + \
                             worker.DEFAULT_TIMEOUT_S=180) + the catalogue fallback's TWO 300 s model calls, \
                             choose_shape then propose).
                             """)
    }

    /// Emphatic and standing Every one of these was under that floor; the slicer, the one slow path somebody
    /// checked, already had 900 s.
    ///
    /// MUTANT: lower any of the three below 900.
    func testNoAskTimeoutIsUnderOwnersFifteenMinuteFloor() {
        XCTAssertEqual(AskTimeouts.floor, 900, "fifteen minutes, in seconds")
        for (name, value) in [("design", AskTimeouts.design), ("designOptions", AskTimeouts.designOptions),
                              ("quick", AskTimeouts.quick)] {
            XCTAssertGreaterThanOrEqual(value, AskTimeouts.floor,
                                        "\(name) is \(value) s, under the user's 15-minute floor")
        }
    }

    /// A ceiling the network never honours is a worse lie than a short one, because it reads as generous. The relay's
    /// nginx carries `proxy_read_timeout 3600` (measured), so nothing may exceed it.
    ///
    /// MUTANT: raise either generation limit above 3600.
    func testNoAskTimeoutClaimsMoreThanTheTransportCanCarry() {
        XCTAssertEqual(AskTimeouts.transportCeiling, 3600)
        for value in [AskTimeouts.design, AskTimeouts.designOptions, AskTimeouts.quick] {
            XCTAssertLessThanOrEqual(value, AskTimeouts.transportCeiling,
                                     "the relay's nginx closes the connection at \(AskTimeouts.transportCeiling) s")
        }
    }
}
