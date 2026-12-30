import XCTest

/// Named queues and lists, reached the way a customer reaches them, against the demo hub seeded with a queue per printer, a
/// "Christmas batch" queue linked to two printers, and the lists "To print" and "Christmas" (`--mockhub-rich-queues`).
/// Also writes the screenshots in `shots` (set `PP_QL_SHOTS` to move them).
final class QueuesListsUITests: XCTestCase {
    private let shots = ProcessInfo.processInfo.environment["PP_QL_SHOTS"] ?? "/Users/alex/.claude/worktrees/shots/queues-lists-ios"
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-rich-queues", "--reset-ui-state"]
        app.launch()
    }
    override func tearDownWithError() throws { app.terminate() }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func shot(_ name: String) {
        try? FileManager.default.createDirectory(atPath: shots, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 1.2)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(shots)/\(name).png"))
    }
    private func scrollTo(_ e: XCUIElement, max: Int = 12) {
        var n = 0
        while !e.isHittable && n < max { app.swipeUp(); n += 1 }
    }

    func testThePrintersTabSaysWhatIsNextUp() {
        XCTAssertTrue(el("nextUp-sv08-max").waitForExistence(timeout: 20), "the SV08 Max card carries its next job")
        XCTAssertTrue(el("nextUp-sv08-max").label.hasPrefix("Ready to print: Christmas tree"), el("nextUp-sv08-max").label)
        shot("05-printers-next-up")
    }

    func testJobsIsOneSectionPerQueueAndManageQueuesOpens() {
        app.tabBars.buttons["Jobs"].tap()
        XCTAssertTrue(el("queueSection-q-christmas").waitForExistence(timeout: 20), "a section for the Christmas batch queue")
        XCTAssertTrue(el("queueEntry-q-tree").exists)
        shot("01-jobs-per-queue")
        app.swipeUp()
        shot("01b-jobs-per-queue-more")
        scrollTo(el("queueManage"))
        XCTAssertTrue(el("queueManage").waitForExistence(timeout: 5))
        el("queueManage").tap()
        XCTAssertTrue(el("manageQueuesAdd").waitForExistence(timeout: 10))
        XCTAssertTrue(el("manageQueue-q-christmas").exists)
        shot("02-manage-queues")
        el("manageQueue-q-christmas").tap()
        XCTAssertTrue(el("queueEditorName").waitForExistence(timeout: 10))
        shot("02b-edit-queue")
    }

    func testMakeShowsListsAndOneOpensAsAGrid() {
        app.tabBars.buttons["Make"].tap()
        XCTAssertTrue(el("listRow-list-christmas").waitForExistence(timeout: 20))
        scrollTo(el("listRow-list-christmas"), max: 4)
        shot("03-make-lists")
        el("listRow-list-to-print").tap()
        XCTAssertTrue(el("listItem-li-lighthouse").waitForExistence(timeout: 10))
        shot("04-list-grid")
        el("listItem-li-lighthouse").tap()
        XCTAssertTrue(app.buttons["Queue this"].waitForExistence(timeout: 5), "an item can be queued from the list")
        shot("04b-list-item-actions")
    }

    func testAddToListFromTheLibrary() {
        app.tabBars.buttons["Make"].tap()
        let add = app.modelRow("libraryAddToList-model-benchy")
        XCTAssertTrue(add.exists)
        add.tap()
        XCTAssertTrue(el("listPick-list-to-print").waitForExistence(timeout: 10))
        shot("06-add-to-list-sheet")
        el("listPick-list-christmas").tap()
        // The sheet confirms for a moment and then closes itself; either the confirmation was seen or the sheet is already gone.
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: el("listPick-list-christmas"))
        waitForExpectations(timeout: 10)
    }
}
