import XCTest

/// UX SWEEP, the queue and lists (docs/ACTIONS.md ios.queue.*, ios.lists.*, user.queue.*, user.safe.bed-floor-50), on the
/// workshop: three queued jobs, a refused job at the head of the Voron's queue with one waiting behind it
/// (tools/workshop/seed_jobs.py), a Prusa-made file and a 45 C file in the Library, two lists. Every add, move and delete is
/// read back from the hub's own `/v1/queue` or `/v1/lists`.
final class SweepQueueUITests: SweepCase {

    private func openJobs() {
        launch()
        tab("Jobs")
        see(starting("jobsGroupCard-"), "the Jobs tab loaded its printers", 60)
    }

    /// A choice in the item's confirmation dialog. On the iPhone of iOS 26 it is a POPOVER near the top of the screen:
    /// `tap(_:_:)` would scroll first (the choices sit above the 190 pt band it keeps clear for the top bar), and a swipe
    /// outside the popover dismisses it, so the choice is tapped where it stands.
    private func pick(_ label: String) {
        let c = app.descendants(matching: .any).matching(NSPredicate(format: "label ==[c] %@", label)).firstMatch
        see(c, "the dialog offers \(label)", 15)
        c.tap()
    }

    private func queues() -> [[String: Any]] { (Hub.dict("/v1/queue")["queues"] as? [[String: Any]]) ?? [] }
    private func entries() -> [[String: Any]] { Hub.queue() }
    private func entryNames() -> [String] { entries().compactMap { ($0["name"] as? String) } }
    private func lists() -> [[String: Any]] {
        let d = Hub.get("/v1/lists")
        return (d as? [[String: Any]]) ?? ((d as? [String: Any])?["lists"] as? [[String: Any]]) ?? []
    }

    /// History screen (where Add a file and Manage queues live).
    private func openHistory() {
        let h = el("jobsHistory")
        for _ in 0..<10 where !h.exists { app.swipeUp(velocity: .slow) }   // the list builds its rows as they scroll in
        scrollTo(h)
        tap(h, "History")
        see(starting("print-"), "the History screen", 20)
        // Add a file and Manage queues are at the FOOT of the history list, built as it scrolls there.
        let add = el("queueAdd")
        for _ in 0..<15 where !add.exists { app.swipeUp(velocity: .fast) }
        see(add, "the History screen with Add a file", 10)
    }

    /// Add a file: Choose a file, then the PrinterPilot folder on the Mac, then the file whose name contains `name`.
    private func chooseLibraryFile(_ name: String) {
        tap(el("queueAdd"), "Add a file")
        tap(el("queueChooseFile"), "Choose a file")
        let place = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'place-' AND label CONTAINS[c] 'PrinterPilot'")).firstMatch
        if place.waitForExistence(timeout: 20) { place.tap() } else { dump("places"); tap(starting("place-"), "a place on the Mac") }
        let file = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'file-' AND label CONTAINS[c] %@", name)).firstMatch
        tap(file, "the file \(name)", 20)
    }

    // MARK: ios.queue.next-up

    func testNextUpShowsEachQueuedJobInOrderWithItsPrinterAndAnEmptyQueueSaysSo() {
        launch()
        tab("Printers")
        // An idle printer's card says what is next up for it: the head of its queue on the hub.
        let voron = el("printerCard-voron-bench")
        see(voron, "the Voron's card", 60)
        let head = entries().first { ($0["target_printer"] as? String) == "voron-bench" }?["name"] as? String ?? "?"
        eventually(20, "the Voron's card names its next job (\(head))") {
            self.allText(voron).contains("Ready to print: \(head)")
        }
        // The Voron's next job is the REFUSED one: the card says it cannot start, and promises no finish time.
        XCTAssertTrue(allText(voron).contains("can't start yet"), "a refused next job says it can't start: \(allText(voron).prefix(300))")
        XCTAssertFalse(allText(voron).contains("done by"), "and gives no finish time")
        shot("next-up-printers")
        // On Jobs, each printer's group lists its queue in order; a printer with nothing queued says so.
        tab("Jobs")
        let order = entries().filter { ($0["target_printer"] as? String) == "sv08-max" }.compactMap { $0["id"] as? String }
        let rows = order.map { el("queueEntry-\($0)") }
        for r in rows { see(r, "every SV08 Max job is listed") }
        if rows.count > 1 { XCTAssertLessThan(rows[0].frame.minY, rows[1].frame.minY, "in queue order") }
        let empty = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'jobsGroupEmpty-'")).firstMatch
        scrollTo(empty)
        see(empty, "a printer with an empty queue says so")
        XCTAssertFalse(empty.label.isEmpty)
        shot("next-up-jobs")
        covers("ios.queue.next-up")
    }

    // MARK: user.queue.row-says-why

    func testAQueuedJobForAPausedOrOfflinePrinterSaysWhyOnTheRow() {
        // Queue the slipper for the paused garage SV08 and for the offline Prusa, on the hub.
        let path: String? = Hub.libraryFile("slipper")
        for pid in ["sv08-garage", "prusa-shed"] {
            let (c, _, b) = Hub.call("POST", "/v1/queue", json: ["path": path ?? "", "prepared_for": pid, "printer": pid, "name": "Why test \(pid)"])
            XCTAssertTrue((200..<300).contains(c), "queued for \(pid): \(String(decoding: b, as: UTF8.self))")
        }
        openJobs()
        for (pid, word) in [("sv08-garage", "paus"), ("prusa-shed", "off")] {
            let e = entries().first { ($0["name"] as? String) == "Why test \(pid)" }
            let row = el("queueEntry-\(e?["id"] as? String ?? "?")")
            scrollTo(row)
            see(row, "the job queued for \(pid) is on its printer's group")
            XCTAssertTrue(allText(row).localizedCaseInsensitiveContains(word), "the row says why it cannot start (\(word)): \(allText(row))")
            XCTAssertFalse(row.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'queueStart-'")).firstMatch.exists,
                           "no Start while it cannot start")
            shot("why-\(pid)")
        }
        covers("user.queue.row-says-why")
    }

    // MARK: user.queue.never-skips

    func testARefusedHeadBlocksTheRestAndShowsItsReasonWithFixAndRemove() {
        let stuck = Hub.seeded("stuck_entry_id") ?? "?", behind = Hub.seeded("behind_entry_id") ?? "?"
        openJobs()
        let head = el("queueEntry-\(stuck)")
        scrollTo(head)
        see(head, "the refused job is on the Voron's group")
        XCTAssertTrue(el("queueStuckRetry-\(stuck)").exists || el("queueStuckFix-\(stuck)").exists, "the refused row has its fix button")
        XCTAssertTrue(el("queueStuckRemove-\(stuck)").exists, "the refused row has Remove")
        let reason = (entries().first { $0["id"] as? String == stuck }?["problem"] as? [String: Any])?["reason"] as? String ?? ""
        XCTAssertFalse(reason.isEmpty, "the hub holds the reason")
        XCTAssertTrue(allText(head).contains(String(reason.prefix(20))), "the row shows the hub's reason: \(allText(head))")
        let next = el("queueEntry-\(behind)")
        scrollTo(next)
        // NO QUEUE, ONLY JOBS: the job behind a refused one is ready to print on its own.
        XCTAssertTrue(allText(next).localizedCaseInsensitiveContains("ready to print"), "the job behind is its own ready job: \(allText(next))")
        shot("stuck-head")
        // Remove is one tap WITH Undo: the row goes at once, Undo brings it back and the hub never lost it.
        tap(el("queueStuckRemove-\(stuck)"), "Remove on the refused row")
        XCTAssertTrue(gone(head, 3), "one tap: the row went at once")
        let undo = see(el("queueUndoRemove"), "Remove offers Undo", 5)
        shot("removed-undo")
        undo.tap()
        see(el("queueEntry-\(stuck)"), "Undo brought the job back", 10)
        XCTAssertTrue(entries().contains { $0["id"] as? String == stuck }, "the hub still has it after Undo")
        // Removed for good: gone from the hub once the Undo window closes, and it stays gone.
        tap(el("queueStuckRemove-\(stuck)"), "Remove again")
        eventually(20, "the hub removed the refused job") { !self.entries().contains { $0["id"] as? String == stuck } }
        XCTAssertTrue(gone(el("queueUndoRemove"), 15), "the Undo offer closes")
        pullToRefresh()
        Thread.sleep(forTimeInterval: 2)
        XCTAssertFalse(el("queueEntry-\(stuck)").exists, "it stays gone")
        shot("stuck-removed")
        covers("user.queue.never-skips", "user.alert.row-closable")
    }

    // MARK: user.queue.upload-to-busy-printer (and a clean file costs one tap)

    func testAddingACleanFileToABusyPrintersQueueIsOneTapWithNoWarning() {
        XCTAssertEqual(Workshop.printState("sv08-max"), "printing", "the SV08 Max is busy")
        let before = entries().count
        openJobs()
        openHistory()
        chooseLibraryFile("Spring_newt")   // the SV08 Max file: the Library also holds a four-colour U1 newt
        let pick = see(el("gcodeMadeFor-sv08-max"), "Which printer? offers the SV08 Max", 30)
        shot("which-printer")
        let m = Workshop.mark()
        pick.tap()
        eventually(30, "one tap queued it on the hub") { self.entries().count == before + 1 }
        for w in ["idle", "busy", "is printing", "doesn't match", "does not match"] {
            XCTAssertFalse(says(w), "no '\(w)' warning when queuing for a busy printer")
        }
        XCTAssertEqual(Workshop.commands(since: m, printer: "sv08-max").count, 0, "queuing sent nothing to the printer")
        XCTAssertEqual(Workshop.printState("sv08-max"), "printing")
        shot("queued-busy")
        covers("user.queue.upload-to-busy-printer")
    }

    // MARK: ios.queue.gcode + user.queue.check-before-send + the queue half of user.safe.bed-floor-50

    func testAFileForAnotherMakeNeedsAddAnywayAndAColdFileCannotBeQueued() {
        let before = entries().count
        openJobs()
        openHistory()
        chooseLibraryFile("Prusa")
        tap(el("gcodeMadeFor-sv08-max"), "the SV08 Max for the Prusa file", 30)
        let review = see(el("gcodeReviewHeadline"), "a file made for another make stops at a check", 60)
        XCTAssertFalse(review.label.isEmpty)
        see(el("gcodeAddAnyway"), "Add it anyway is offered")
        shot("stop-check")
        XCTAssertEqual(entries().count, before, "nothing queued before the explicit tap")
        tap(el("gcodeChooseAnother"), "Choose another printer")
        see(el("gcodeMadeFor-sv08-max"), "back on the printer choice")
        tap(el("gcodeMadeFor-sv08-max"), "the SV08 Max again")
        tap(el("gcodeAddAnyway"), "Add it anyway", 60)
        eventually(30, "Add anyway queued it") { self.entries().count == before + 1 }
        shot("added-anyway")

        // The 45 C file: refused in words, with the way forward, and nothing queued.
        let n = entries().count
        if !el("queueAdd").exists { openHistory() }
        chooseLibraryFile("Cold")
        // The file's own header names the Voron, the one printer of the customer's it was made for, so it is checked against
        // the Voron with no "Which printer?" question (GcodeChoiceModel.start) and the refusal comes straight up.
        let problem = see(el("gcodeProblem"), "a bed under 50 C cannot be queued", 60)
        XCTAssertFalse(el("gcodeMadeFor-voron-bench").exists, "a file that names its printer is not asked which printer it was for")
        XCTAssertTrue(problem.label.contains("50") || text("50°C or more").exists, "it says 50 or more: \(problem.label)")
        see(text("Prepare the model again"), "it offers preparing again at 50 or more")
        shot("bed-floor-queue")
        tap(el("gcodeBedFloorClose"), "Close")
        XCTAssertEqual(entries().count, n, "the cold file was not queued")
        if el("gcodeSkipCheck").exists { NSLog("PPSWEEP gcodeSkipCheck was visible") }
        covers("ios.queue.gcode", "user.queue.check-before-send")
    }

    func testTheBedCannotBeSetUnder50WhilePrintingAndAColdFileCannotStart() {
        launch()
        tab("Printers")
        openPrinterPage("sv08-max")
        tap(el("jump-control"), "Control")
        tapSettled(el("bedRow"), "the bed temperature")
        see(el("tempSet"), "the bed sheet")
        let cooler = app.buttons["Five degrees cooler"]
        for _ in 0..<12 { cooler.tap() }
        see(text("50°"), "the bed stops at 50 while printing")
        XCTAssertTrue(text("50° or more").exists, "the sheet says 50 or more")
        el("tempSlider").adjust(toNormalizedSliderPosition: 0)
        XCTAssertTrue(el("tempSet").label.contains("50"), "the slider cannot go under 50: \(el("tempSet").label)")
        shot("bed-floor-slider")
        let m = Workshop.mark()
        el("tempSet").tap()
        eventually(20, "the printer got 50") {
            (Workshop.state("sv08-max")["heater_bed"] as? [String: Any])?["target"] as? Double == 50
        }
        let sent = Workshop.commands(since: m, printer: "sv08-max").map { "\($0)" }.joined()
        XCTAssertNil(sent.range(of: #"S([1-4]\d|[1-9])\b|TARGET=([1-4]\d|[1-9])\b"#, options: .regularExpression), "no bed target under 50 was sent: \(sent)")
        back()

        // A 45 C file on the Voron's own storage cannot be started: the hub refuses it in words and nothing is sent.
        tab("Printers")
        openPrinterPage("voron-bench")
        tap(el("jump-more"), "More")
        tap(el("openFiles"), "Files")
        let file = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'file-' AND label CONTAINS[c] 'Cold'")).firstMatch
        tap(file, "the 45 C file", 20)
        tap(el("printThisFile"), "Print this file")
        let m2 = Workshop.mark()
        tap(app.alerts.buttons["Print"], "Print in the confirm")
        let refusal = app.staticTexts.matching(NSPredicate(format: "label CONTAINS '50'")).firstMatch
        see(refusal, "the start is refused, saying 50 or more", 30)
        shot("bed-floor-start")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertFalse(Workshop.commands(since: m2, printer: "voron-bench").contains { "\($0)".contains("Cold") }, "nothing was sent")
        XCTAssertNotEqual(Workshop.printState("voron-bench"), "printing")
        covers("user.safe.bed-floor-50")
    }

    // MARK: ios.queue.add.source + ios.queue.add.confirm

    func testAddListsPreparedFilesWithPicturesAndConfirmAddsIt() {
        let adapt = Hub.seeded("candidate_adapt_job") ?? "?"
        let before = entries().count
        openJobs()
        openHistory()
        tap(el("queueAdd"), "Add a file")
        let cand = see(el("queueCandidate-\(adapt)"), "the prepared file is listed", 30)
        XCTAssertTrue(allText(cand).contains("Prepared for"), "it says what it was prepared for: \(allText(cand))")
        XCTAssertTrue(cand.descendants(matching: .image).count > 0 || cand.images.count > 0, "with its picture")
        see(el("queueChooseFile"), "Choose a file is offered too")
        shot("add-source")
        cand.tap()
        let target = see(starting("queueTarget-"), "the confirm screen lists where it can go", 20)
        XCTAssertTrue(app.images.count > 0, "the confirm screen shows the file's picture")
        shot("add-confirm")
        target.tap()
        tap(el("queueAddConfirm"), "Add to the queue")
        eventually(30, "the hub queued it") { self.entries().count == before + 1 }
        shot("added")
        // Close leaves the sheet with nothing added.
        tap(el("queueAdd"), "Add a file again")
        tap(button("Close"), "Close")
        XCTAssertTrue(gone(el("queueChooseFile")), "Close leaves")
        XCTAssertEqual(entries().count, before + 1)
        covers("ios.queue.add.source", "ios.queue.add.confirm")
    }

    // MARK: ios.queue.manage + ios.queue.edit + ios.queue.delete

    func testManageQueuesAddEditReorderDeleteAndMove() {
        let startQueues = queues()
        openJobs()
        openHistory()
        tap(el("queueManage"), "Manage queues")
        for q in startQueues { see(el("manageQueue-\(q["id"] as? String ?? "?")"), "queue \(q["name"] ?? "") is listed") }
        shot("manage")

        // Add a queue for the Voron.
        tap(el("manageQueuesAdd"), "Add a queue")
        let name = see(el("queueEditorName"), "the new-queue editor")
        name.tap(); name.typeText("Sweep queue")
        if (el("queueEditorAll").value as? String) == "1" { el("queueEditorAll").switches.firstMatch.tap() }
        tap(el("queueEditorPrinter-voron-bench"), "feed the Voron")
        shot("new-queue")
        tap(el("queueEditorSave"), "Save")
        eventually(20, "the hub has the new queue") { self.queues().contains { $0["name"] as? String == "Sweep queue" } }
        let newId = queues().first { $0["name"] as? String == "Sweep queue" }?["id"] as? String ?? "?"
        see(el("manageQueue-\(newId)"), "it is listed")

        // Edit: Cancel changes nothing; Save renames it.
        tap(el("manageQueue-\(newId)"), "open the new queue")
        replaceText(see(el("queueEditorName"), "the editor"), "Renamed but cancelled")
        tap(button("Cancel"), "Cancel")
        XCTAssertTrue(queues().contains { $0["name"] as? String == "Sweep queue" }, "Cancel left the name")
        tap(el("manageQueue-\(newId)"), "open it again")
        replaceText(see(el("queueEditorName"), "the editor"), "Voron extras")
        tap(el("queueEditorSave"), "Save")
        eventually(20, "Save renamed it on the hub") { self.queues().contains { $0["name"] as? String == "Voron extras" } }
        shot("edited")

        // Reorder: move the new queue to the top and the hub keeps the order.
        tap(el("manageQueuesReorder"), "Edit order")
        Thread.sleep(forTimeInterval: 1.5)
        shot("edit-mode")
        // Drag the new queue (the last row) to the top. The handles are read from the sheet's own rows: `app.cells` also
        // holds the History list behind the sheet, whose first cell is not on the screen at all.
        let handles = app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Reorder'"))
        let firstQueue = startQueues.first?["id"] as? String ?? "?"
        let target = el("manageQueue-\(firstQueue)")
        if let handle = handles.allElementsBoundByIndex.last {
            handle.press(forDuration: 0.8, thenDragTo: target)
        } else {
            // No handle in the tree: the reorder grip is at the right edge of the row.
            el("manageQueue-\(newId)").coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5))
                .press(forDuration: 0.8, thenDragTo: target.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.1)))
        }
        // Edit's own button reads "Done" while editing: the sheet's Done (which would close it) is the other one.
        tap(el("manageQueuesReorder"), "finish editing the order")
        eventually(20, "the hub has the new order") { self.queues().first?["id"] as? String == newId }
        shot("reordered")

        // Delete an EMPTY queue: gone at once. Then a queue WITH jobs asks where they go; Cancel keeps it; Move moves them.
        let empty = el("manageQueue-\(newId)")
        empty.swipeLeft()
        tap(button("Delete"), "Delete")
        eventually(20, "the empty queue is gone from the hub") { !self.queues().contains { $0["id"] as? String == newId } }
        let full = queues().first { (($0["entry_ids"] as? [Any]) ?? ($0["entryIds"] as? [Any]) ?? []).count > 0 }
        let fullId = full?["id"] as? String ?? "?"
        let jobs = ((full?["entry_ids"] as? [String]) ?? (full?["entryIds"] as? [String]) ?? [])
        el("manageQueue-\(fullId)").swipeLeft()
        tap(button("Delete"), "Delete a queue with jobs")
        let moveTo = see(starting("deleteQueueMoveTo-"), "it asks where its jobs go", 10)
        shot("delete-asks")
        tap(button("Cancel"), "Cancel")
        XCTAssertTrue(queues().contains { $0["id"] as? String == fullId }, "Cancel kept the queue")
        el("manageQueue-\(fullId)").swipeLeft()
        tap(button("Delete"), "Delete again")
        let dest = String(see(moveTo, "the move choices").identifier.dropFirst("deleteQueueMoveTo-".count))
        moveTo.tap()
        eventually(20, "the queue is gone and its jobs moved") {
            let qs = self.queues()
            let d = qs.first { $0["id"] as? String == dest }
            let ids = (d?["entry_ids"] as? [String]) ?? (d?["entryIds"] as? [String]) ?? []
            return !qs.contains { $0["id"] as? String == fullId } && jobs.allSatisfy { ids.contains($0) }
        }
        shot("deleted-moved")
        tap(button("Done"), "Done")
        XCTAssertTrue(gone(el("manageQueuesAdd")), "Done closes Manage queues")
        covers("ios.queue.manage", "ios.queue.edit", "ios.queue.delete")
    }

    // MARK: ios.lists.index + ios.lists.item

    func testListsNewRenameDeleteAndItemsQueueMoveReorderRemove() {
        launch()
        tab("Make")
        let fair = lists().first { $0["name"] as? String == "Christmas fair" }
        let fairId = fair?["id"] as? String ?? "?"
        let row = el("listRow-\(fairId)")
        scrollTo(row)
        see(row, "the Christmas fair list is on Make", 30)
        XCTAssertTrue(allText(row).contains("Christmas fair"), "the row names the list: \(allText(row))")
        shot("lists")

        // New list.
        tap(el("listsNew"), "New list")
        app.alerts.textFields.firstMatch.typeText("Sweep list")
        tap(app.alerts.buttons["Make it"], "Make it")
        eventually(20, "the hub has the new list") { self.lists().contains { $0["name"] as? String == "Sweep list" } }
        pullToRefresh()
        let sweepId = lists().first { $0["name"] as? String == "Sweep list" }?["id"] as? String ?? "?"
        see(el("listRow-\(sweepId)"), "the new list is shown")

        // An item: Queue this, Move to another list, Remove.
        tapRow(row, "the Christmas fair list")
        let items = (fair?["items"] as? [[String: Any]]) ?? []
        let first = items.first?["id"].map { "\($0)" } ?? "?"
        let second = items.dropFirst().first?["id"].map { "\($0)" } ?? "?"
        tapRow(el("listItem-\(first)"), "the first item", dx: 0.4, dy: 0.85)
        let before = entries().count
        pick("Queue this")
        tap(starting("queuePick-"), "a queue")
        eventually(30, "the item was queued on the hub") { self.entries().count == before + 1 }
        shot("item-queued")
        if button("Close").exists { button("Close").tap() }
        tapRow(el("listItem-\(second)"), "the second item", dx: 0.4, dy: 0.85)
        pick("Move to another list")
        tap(el("moveItemTo-\(sweepId)"), "to the Sweep list")
        eventually(20, "the item moved on the hub") {
            ((self.lists().first { $0["id"] as? String == sweepId }?["items"] as? [Any]) ?? []).count == 1
        }
        shot("item-moved")
        tapRow(el("listItem-\(first)"), "the first item again", dx: 0.4, dy: 0.85)
        pick("Remove from this list")
        eventually(20, "the item is gone from the list") {
            !"\(self.lists().first { $0["id"] as? String == fairId } ?? [:])".contains("\"\(first)\"")
                && ((self.lists().first { $0["id"] as? String == fairId }?["items"] as? [Any]) ?? []).count == items.count - 2
        }
        shot("item-removed")

        // Reorder needs two items: check with the For the kids list.
        back()
        let kids = lists().first { $0["name"] as? String == "For the kids" }
        let kidsId = kids?["id"] as? String ?? "?"
        let kidsItems = ((kids?["items"] as? [[String: Any]]) ?? []).compactMap { $0["id"].map { "\($0)" } }
        tapRow(el("listRow-\(kidsId)"), "For the kids")
        tap(el("listMenu"), "the list menu")
        pick("Reorder")
        let handles = app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Reorder'"))
        if handles.count >= 2 { handles.element(boundBy: handles.count - 1).press(forDuration: 0.6, thenDragTo: handles.element(boundBy: 0)) }
        tap(button("Done"), "Done")
        eventually(20, "the hub kept the new order") {
            let now = ((self.lists().first { $0["id"] as? String == kidsId }?["items"] as? [[String: Any]]) ?? []).compactMap { $0["id"].map { "\($0)" } }
            return now.first == kidsItems.last
        }
        shot("reordered")

        // The menu renames and deletes a list.
        back()
        tapRow(el("listRow-\(sweepId)"), "the Sweep list")
        tap(el("listMenu"), "the list menu")
        pick("Rename")
        let tf = app.alerts.textFields.firstMatch
        replaceText(tf, "Sweep list renamed")
        app.alerts.buttons["Save"].tap()
        eventually(20, "renamed on the hub") { self.lists().contains { $0["name"] as? String == "Sweep list renamed" } }
        tap(el("listMenu"), "the list menu again")
        pick("Delete list")
        tap(app.alerts.buttons["Delete list"], "confirm Delete list")
        eventually(20, "deleted on the hub") { !self.lists().contains { $0["id"] as? String == sweepId } }
        shot("list-deleted")
        covers("ios.lists.index", "ios.lists.item")
    }
}
