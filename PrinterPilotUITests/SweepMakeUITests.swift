import XCTest

/// UX SWEEP, the Make tab (docs/ACTIONS.md): every row naming SweepMakeUITests that can be proved on the made-up workshop.
///
/// SLICE BUDGET: ZERO. No test in this class starts a slice. Every test ends with `assertNoSlicerRan`, which reads the
/// workshop's own log of every process the hub started (`spawned.jsonl`) and fails if a slicer was among them.
///
/// WHAT THE SITE ROWS RUN ON. The native site screens get their data through the HUB, which the workshop points at made-up
/// MakerWorld and Printables catalogues (tools/workshop/made_up_sites.py). The in-app BROWSER is a real web view; under
/// `--uitesting` the app (SiteWebTestBase, SiteBrowserModel.swift) points it at the workshop's made-up pages (`/web/<site>/...`,
/// base address in env PP_TEST_SITE_WEB_BASE), and the app's offline session fetcher answers 401. Nothing reaches a real site.
/// NOT PROVED (row ios.site.mine, external): the person's own Mine and collections, which need a real signed-in account.
final class SweepMakeUITests: SweepCase {
    /// The in-app browser opens the workshop's made-up site pages (never a real site): the workshop's picture server is one port
    /// below its control port. The app honours the address only under --uitesting (SiteWebTestBase).
    override func launch(_ extra: [String] = [], env: [String: String] = [:], tickers: Bool = false) {
        var env = env
        if let port = Workshop.controlPort { env["PP_TEST_SITE_WEB_BASE"] = "http://127.0.0.1:\(port - 1)" }
        super.launch(extra, env: env, tickers: tickers)
    }

    static let twoDoors = "user.make.two-doors"
    static let deleteSwipeRename = "user.make.delete-swipe-rename"
    static let home = "ios.make.home"
    static let fromAFile = "ios.make.from-a-file"
    static let sources = "ios.make.sources"
    static let libraryRow = "ios.make.library.row"
    static let prepare = "ios.make.prepare"
    static let design = "ios.make.design"
    static let aiSearch = "ios.aisearch.run"

    // MARK: Workshop evidence (read-only)

    private var spawnedFile: String { Workshop.dir + "/spawned.jsonl" }
    private var hubLog: String { Workshop.dir + "/hub.log" }
    private var folder: String { Workshop.dir + "/hub/folder" }

    private func lines(_ path: String) -> [String] {
        ((try? String(contentsOfFile: path, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
    }
    /// How many requests the hub has logged whose line contains `fragment` (e.g. `GET /v1/sites/makerworld/models`).
    private func hubRequests(_ fragment: String) -> Int { lines(hubLog).filter { $0.contains(fragment) }.count }
    private func spawnedCount() -> Int { lines(spawnedFile).count }
    /// A slice of the customer's model: a slicer process that is NOT the hub's own settings lookup. The hub runs OrcaSlicer once
    /// on a 20 mm cube per printer+preset to read Orca's defaults (work dir `.../slicer/jobs/defaults-<hex>`, no model in argv);
    /// that is not a slice of anything of his and is not counted. Nor is `slicer.plan_check`: it READS an already sliced file.
    /// THE ONE HELPER every test here uses.
    private func slicerSpawns(since mark: Int) -> [String] {
        lines(spawnedFile).dropFirst(mark).filter {
            let l = $0.lowercased()
            if l.contains("/jobs/defaults-") || l.contains("printerpilot_hub.slicer.plan_check") { return false }
            return l.contains("--slice") || l.contains("orcaslicer") || l.contains("orca-slicer") || l.contains("bambustudio")
                || l.contains("bambu studio") || l.contains("printerpilot_hub.slicer")
        }
    }
    private func assertNoSlicerRan(since mark: Int, _ why: String = "") {
        XCTAssertEqual(slicerSpawns(since: mark), [], "this class must never slice \(why)")
    }

    /// A GET on the workshop's hub (the workshop is the test's own; read-only here).
    private func hubGet(_ path: String) -> Any? {
        guard let url = URL(string: "http://\(Workshop.hubAddress)\(path)") else { return nil }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 15
        let sem = DispatchSemaphore(value: 0)
        var out: Any?
        URLSession.shared.dataTask(with: req) { d, _, _ in
            out = d.flatMap { try? JSONSerialization.jsonObject(with: $0) }; sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    private func onDisk(_ name: String) -> Bool { FileManager.default.fileExists(atPath: folder + "/" + name) }

    // MARK: Navigation

    private func openMake(_ extra: [String] = []) {
        launch(extra)
        tab("Make")
        // The search is at the top. The tiles are part-way down, and drawn only as they come near the screen: whether From a
        // file was in the tree used to depend on how many models and results had already pushed it down.
        see(el("makeSearch"), "Make opened on its home (its search is at the top)", 60)
    }

    /// The "From a file" door: the way in plus the PrinterPilot folder list.
    private func openDoor() {
        tap(el("makeFromAFile"), "From a file")
        see(el("makeDoorBack"), "the door opened (its way back is on screen)")
    }

    /// The identifiers on screen that start with `prefix`.
    private func ids(startingWith prefix: String) -> Set<String> {
        Set(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", prefix))
            .allElementsBoundByIndex.map(\.identifier))
    }

    private func folderRow(_ name: String) -> XCUIElement { el("folderFile-\(name)") }

    private func swipeLeft(_ e: XCUIElement) {
        let a = e.coordinate(withNormalizedOffset: CGVector(dx: 0.85, dy: 0.5))
        let b = e.coordinate(withNormalizedOffset: CGVector(dx: 0.15, dy: 0.5))
        a.press(forDuration: 0.1, thenDragTo: b, withVelocity: .slow, thenHoldForDuration: 0.3)
    }
    /// Drags the page in its left margin, clear of the rows, until the row's middle is well on screen. `scrollTo`'s
    /// `app.swipeUp`/`swipeDown` stopped moving this page once the folder was open (seen: twelve swipes, the row did not
    /// move a point), and a swipe on an off-screen row fails with "visible frame is empty". A drag that starts in the
    /// margin cannot be read as a tap on a row or the start of a row's own swipe.
    private func marginScroll(_ row: XCUIElement) {
        let win = app.windows.firstMatch
        let screen = win.frame
        for _ in 0..<12 {
            let y = row.frame.midY
            if y >= screen.minY + 220, y < screen.maxY - 200 { return }
            let (a, b): (CGFloat, CGFloat) = y < screen.minY + 220 ? (0.35, 0.7) : (0.7, 0.35)
            win.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: a))
                .press(forDuration: 0.05, thenDragTo: win.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: b)),
                       withVelocity: .slow, thenHoldForDuration: 0.3)
        }
    }

    /// Swipes a row until its delete button shows (a row-level swipe, then the drag again): the row may be coasting after a scroll.
    /// The row's own swipe first (a quick flick, as a thumb does); the slow drag only if the row is not hittable. The slow
    /// press-and-drag on its own could read as a tap on the row's name, which opens the file's sheet over the list. Picks `item`
    /// from the SwiftUI menu `opener` opens, and returns once `done` holds. The item is tapped where it is (a scroll, which `tap`
    /// does to bring a control clear of the tab bar, closes a menu). On this simulator a menu item's tap is now and then dropped
    /// (Add to list and a profile pick both did nothing, the menu still open, in a run where both had passed before), so a pick
    /// that changed nothing is made again, up to three times, reopening the menu if it closed. Every caller still asserts the
    /// outcome itself afterwards.
    private func pickFromMenu(_ opener: XCUIElement, _ item: XCUIElement, _ why: String, reading words: String? = nil,
                              until done: () -> Bool) {
        tap(opener, "the menu for \(why)")
        for attempt in 0..<3 {
            if !item.waitForExistence(timeout: 3) { opener.tap() }
            see(item, why, 10)
            if let words { XCTAssertTrue(item.label.localizedCaseInsensitiveContains(words), "in those words: \(item.label)") }
            item.tap()
            let deadline = Date().addingTimeInterval(5)
            while Date() < deadline { if done() { return }; Thread.sleep(forTimeInterval: 0.3) }
            shot("menu-pick-missed-\(attempt)")
        }
    }

    private func revealDelete(_ row: XCUIElement, _ id: String) -> XCUIElement {
        for attempt in 0..<3 {
            marginScroll(row)
            Thread.sleep(forTimeInterval: 0.6)
            if row.isHittable { row.swipeLeft(velocity: attempt == 0 ? .default : .slow) } else { swipeLeft(row) }
            if el(id).waitForExistence(timeout: 3) { return el(id) }
            shot("swipe-missed-\(attempt)"); dump("swipe-missed-\(attempt)")
        }
        return el(id)
    }

    // MARK: user.make.two-doors, ios.make.from-a-file, ios.make.sources

    /// Make's top is the search, the chips, your models, the sites and "Bring your own"; From a file is its one live door and Shapes,
    /// Sketch, Describe it are greyed LATER (redesign, which replaced the older two-door top). Behind From a file are exactly three ways
    /// in plus the folder; there is no Recent door and no desk-tidy anywhere.
    func testMakeTopAndTheFromAFileDoorAndItsThreeWaysIn() {
        let mark = spawnedCount()
        openMake()
        shot("make-home"); dump("make-home")
        reveal(el("makeTile-Describe it"))
        // Shapes, Sketch and Describe it are LIVE tiles beside From a file (nothing working is ever greyed).
        for name in ["Shapes", "Sketch", "Describe it"] {
            let t = el("makeTile-\(name)")
            see(t, "\(name) is a tile on Make")
            XCTAssertFalse(t.label.localizedCaseInsensitiveContains("later"), "\(name) is not marked Later: \(t.label)")
            XCTAssertTrue(t.isEnabled, "\(name) is enabled")
            XCTAssertFalse(el("makeLater-\(name)").exists, "and no greyed Later tile is left")
        }
        // Meshy has its tile when the hub reports Meshy (the workshop's hub does); it is hidden when it does not (next tests).
        see(el("makeTile-Meshy"), "the Meshy tile is on Make when the hub has Meshy", 15)
        XCTAssertFalse(el("makeTile-Meshy").label.localizedCaseInsensitiveContains("later"), "and it is live")
        XCTAssertFalse(el("makeDoor-new").exists, "there is no Build-something-new door on Make's top")
        XCTAssertFalse(el("makeDoor-recent").exists, "there is no Recent door")
        XCTAssertFalse(text("desk tidy").exists, "no desk-tidy anywhere on Make")

        // From a file opens the door: exactly three ways in, then the folder.
        openDoor()
        shot("door-open"); dump("door-open")
        let ways = ids(startingWith: "makeSource-")
        XCTAssertEqual(ways, ["makeSource-prepare", "makeSource-online", "makeSource-findboth"],
                       "the door offers exactly Browse somewhere else, Browse online models and AI search")
        see(folderRow("Borealis_dragon.3mf"), "the PrinterPilot folder is listed under the door")
        XCTAssertFalse(text("Recent files").exists, "no Recent files list")
        XCTAssertFalse(el("makeDoor-recent").exists)
        covers("user.make.two-doors")

        // Back to the home sections.
        tap(el("makeDoorBack"), "the door's way back")
        see(el("makeSearch"), "back on Make home: the search box")
        XCTAssertFalse(el("makeDoorBack").exists, "the door is closed")
        openDoor()
        covers("ios.make.from-a-file")       // opened with the two ways in plus the folder list, and Back returned to home

        // Each source row opens its screen.
        tap(el("makeSource-findboth"), "AI search")
        see(el("aiSearchField"), "AI search opened on its form")
        shot("source-ai-search")
        tap(el("aiSearchClose"), "Close AI search")
        see(el("makeSource-findboth"), "back on the door")

        tap(el("makeSource-online"), "Browse online models")
        // The native site home is a page pushed onto Make (title "Online models"); the workshop's hub cannot show real models.
        see(app.navigationBars["Online models"], "the native site home opened (Online models)", 30)
        shot("source-online"); dump("source-online")
        back()
        see(el("makeSource-online"), "back on the door from the site home")

        tap(el("makeSource-prepare"), "Browse somewhere else")
        let close = app.buttons["Close"].firstMatch
        see(close, "the Mac file browser sheet opened (it has a Close)")
        shot("source-prepare"); dump("source-prepare")
        close.tap()
        see(el("makeSource-prepare"), "back on the door")
        covers("ios.make.sources")
        assertNoSlicerRan(since: mark)
    }

    // MARK: ios.make.home

    func testMakeHomeSearchChipsRefreshAndSiteRetry() {
        let mark = spawnedCount()
        openMake()
        // Your models, most recently printed or opened first, two of them on All. The workshop's history has the tree and the
        // dragon printed most recently, so those two lead; the dragon egg is third and is not shown on All.
        see(el("makeModel-Corkscrew_tree.3mf"), "the most recent model is on Make home")
        XCTAssertTrue(el("makeModel-Borealis_dragon.3mf").exists, "and the next one")
        XCTAssertFalse(el("makeModel-Dragon_egg_hinged.3mf").exists, "All shows only two of his models")
        XCTAssertFalse(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "makeModel-Spring")).firstMatch.exists,
                       "G-code is not listed among his models")
        // The hub serves the workshop's made-up MakerWorld and Printables, so each site's results are on Make home, one tile from
        // each (All shows two), with no problem card.
        see(starting("makeSiteResult-makerworld-"), "a MakerWorld result is on Make home", 20)
        see(starting("makeSiteResult-printables-"), "a Printables result is on Make home", 20)
        XCTAssertFalse(el("makeSiteProblem-makerworld").exists || el("makeSiteProblem-printables").exists, "neither site reports a problem")
        shot("home-all"); dump("home-all")

        // Chips: Mine shows all of his models and no sites; a site chip shows only that site.
        tap(el("makeFilter-mine"), "the Mine chip")
        XCTAssertTrue(el("makeFilter-mine").isSelected, "Mine is highlighted")
        see(el("makeModel-Dragon_egg_hinged.3mf"), "Mine shows all his models, the third one too")
        XCTAssertTrue(el("makeModel-Borealis_dragon.3mf").exists)
        XCTAssertFalse(el("makeBrowse-makerworld").exists, "Mine shows no site")
        shot("home-mine")
        tap(el("makeFilter-makerworld"), "the MakerWorld chip")
        XCTAssertTrue(el("makeFilter-makerworld").isSelected)
        see(el("makeBrowse-makerworld"), "the MakerWorld chip shows MakerWorld")
        XCTAssertFalse(el("makeBrowse-printables").exists, "and not Printables")
        XCTAssertFalse(el("makeModel-Corkscrew_tree.3mf").exists, "and none of his models")
        shot("home-makerworld")
        tap(el("makeFilter-printables"), "the Printables chip")
        see(el("makeBrowse-printables"), "the Printables chip shows Printables")
        XCTAssertFalse(el("makeBrowse-makerworld").exists)
        tap(el("makeFilter-all"), "the All chip")
        XCTAssertTrue(el("makeFilter-all").isSelected)
        see(el("makeModel-Corkscrew_tree.3mf"), "All is back")

        // Typing searches his models and both sites; the X empties it.
        let search = el("makeSearch")
        search.tap()
        let mwBefore = hubRequests("/v1/sites/makerworld/models"), prBefore = hubRequests("/v1/sites/printables/models")
        search.typeText("tree")
        see(text("Your models · 1 match"), "typing filters his models to the one match")
        XCTAssertTrue(el("makeModel-Corkscrew_tree.3mf").exists)
        XCTAssertFalse(el("makeModel-Borealis_dragon.3mf").exists)
        eventually(20, "typing searched both sites") {
            self.hubRequests("/v1/sites/makerworld/models") > mwBefore && self.hubRequests("/v1/sites/printables/models") > prBefore
        }
        shot("home-typed")
        XCTAssertTrue(el("makeSearchClear").exists, "the X is drawn once there is text")
        search.clearText()
        search.typeText("zzzz")
        see(text("None of your models match"), "a search nothing matches says so")
        shot("home-nomatch")
        tap(el("makeSearchClear"), "the X")
        XCTAssertTrue(gone(el("makeSearchClear")), "the X goes when the box is empty")
        see(el("makeModel-Borealis_dragon.3mf"), "clearing brings his models back")
        XCTAssertFalse(text("None of your models match").exists)

        // A site that fails says so itself, with its own Try again; the other site and his models stay. The workshop's hub fails ONE
        // site while `site_fail` names it (tools/workshop/made_up_sites.py).
        let flag = Workshop.dir + "/site_fail"
        defer { try? FileManager.default.removeItem(atPath: flag) }
        try? "makerworld\n".write(toFile: flag, atomically: true, encoding: .utf8)
        search.tap()
        search.typeText("dragon")
        see(el("makeSiteProblem-makerworld"), "MakerWorld says it did not answer", 20)
        see(el("makeSiteRetry-makerworld"), "and offers its own Try again")
        XCTAssertFalse(el("makeSiteProblem-printables").exists, "Printables is unaffected")
        XCTAssertTrue(starting("makeSiteResult-printables-").exists, "and its results stay on screen")
        shot("home-site-failed")
        try? FileManager.default.removeItem(atPath: flag)                     // MakerWorld is back
        let mw = hubRequests("/v1/sites/makerworld/models"), pr = hubRequests("/v1/sites/printables/models")
        tap(el("makeSiteRetry-makerworld"), "MakerWorld's Try again")
        eventually(20, "Try again searched MakerWorld again") { self.hubRequests("/v1/sites/makerworld/models") > mw }
        XCTAssertEqual(hubRequests("/v1/sites/printables/models"), pr, "and did not search Printables")
        see(starting("makeSiteResult-makerworld-"), "MakerWorld's results arrived", 20)
        XCTAssertTrue(gone(el("makeSiteProblem-makerworld"), 10), "and its problem card cleared")
        shot("home-site-recovered")

        // Pull down re-reads the folder.
        let folderReads = hubRequests("GET /v1/folder/files")
        app.swipeDown(); app.swipeDown()                                   // to the very top first: a refresh needs the top
        Thread.sleep(forTimeInterval: 1)
        let win = app.windows.firstMatch
        win.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.3))
            .press(forDuration: 0.05, thenDragTo: win.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.85)),
                   withVelocity: .slow, thenHoldForDuration: 0.5)
        eventually(20, "pulling down re-read the folder") { self.hubRequests("GET /v1/folder/files") > folderReads }
        shot("home-refreshed")
        // "A slow hub shows loading then retry": the loading skeleton gives way to results or a site's own Try again card (both
        // seen above); the workshop cannot slow its hub, so the skeleton itself is not asserted.
        covers("ios.make.home")
        assertNoSlicerRan(since: mark)
    }

    // MARK: user.make.delete-swipe-rename and ios.make.library.row (folder rows, which is where Make keeps them now)

    func testLongPressRenamesAndSwipeAsksThenTrashes() {
        let mark = spawnedCount()
        openMake(); openDoor()
        let tree = folderRow("Corkscrew_tree.3mf")
        see(tree, "the tree is in the folder list")
        scrollTo(tree)
        tree.press(forDuration: 1.2)
        let rename = button("Rename")
        see(rename, "long-press offers Rename")
        XCTAssertTrue(button("See it in 3D").exists, "and See it in 3D")
        XCTAssertTrue(button("Move to Trash").exists, "and the delete (it is called Move to Trash)")
        shot("context-menu"); dump("context-menu")
        rename.tap()
        // FAIL FAST: if the app never goes idle after the sheet opens, every query waits 60 s. Time one cheap query and stop.
        let t0 = Date()
        let field = see(el("renameField"), "Rename opened its field")
        let took = Date().timeIntervalSince(t0)
        let top = (app.navigationBars.allElementsBoundByIndex.map(\.identifier) + app.sheets.allElementsBoundByIndex.map(\.identifier)).joined(separator: ", ")
        XCTAssertLessThan(took, 20, "the app did not settle after Rename opened (took \(Int(took)) s; on top: nav bars/sheets [\(top)]; "
                          + "rename field present: \(el("renameField").exists), Make door back: \(el("makeDoorBack").exists))")
        XCTAssertTrue((field.value as? String ?? "").contains("Corkscrew_tree"), "the field holds the current name: \(String(describing: field.value))")
        XCTAssertTrue(el("renameSave").exists)
        shot("rename-sheet")
        field.tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 14) + "Corkscrew_pine")
        tap(el("renameSave"), "Save the new name")
        see(folderRow("Corkscrew_pine.3mf"), "the row now carries the new name", 30)
        XCTAssertTrue(onDisk("Corkscrew_pine.3mf"), "the file on the Mac was renamed")
        XCTAssertFalse(onDisk("Corkscrew_tree.3mf"), "and the old name is gone from the folder")
        shot("renamed")

        // Swipe left, the confirmation names the file, and Keep it changes nothing.
        let egg = folderRow("Dragon_egg_hinged.3mf")
        let trash = revealDelete(egg, "folderDelete-Dragon_egg_hinged.3mf")
        see(trash, "swiping left reveals the delete button", 3)
        shot("swiped")
        trash.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()   // by point: a tall row's button can sit under the top bar
        see(text("Delete Dragon_egg_hinged.3mf?"), "the confirmation names the file")
        XCTAssertTrue(onDisk("Dragon_egg_hinged.3mf"), "nothing is deleted before the answer")
        shot("delete-confirm")
        // KEEP IT. The app offers "Keep it" (the dialog's cancel). On iOS 26 a confirmation dialog shows as a popover over the row
        // and the system draws no cancel button in it: Keep it is a tap outside the popover. Either way the customer must have a way
        // out that deletes nothing, and the next three lines prove that way deletes nothing.
        let keep = button("Keep it")
        if keep.waitForExistence(timeout: 3) {
            keep.tap()
        } else {
            let outside = app.otherElements["PopoverDismissRegion"]
            see(outside, "Keep it is offered (as a tap outside the iOS 26 popover)").tap()
        }
        XCTAssertTrue(gone(text("Delete Dragon_egg_hinged.3mf?")), "the dialog closed")
        XCTAssertTrue(onDisk("Dragon_egg_hinged.3mf"), "Keep it deleted nothing")
        XCTAssertTrue(folderRow("Dragon_egg_hinged.3mf").exists, "and its row is still there")

        // Again, and this time say yes: the file leaves the folder (it goes to the Mac's Trash).
        see(revealDelete(egg, "folderDelete-Dragon_egg_hinged.3mf"), "the delete button again", 3)
            .coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        see(text("Delete Dragon_egg_hinged.3mf?"), "asked again")
        XCTAssertTrue(text("Trash").exists, "the message says where it goes")
        see(button("Move to Trash"), "Move to Trash is offered").tap()
        eventually(30, "the file left the folder") { !self.onDisk("Dragon_egg_hinged.3mf") }
        XCTAssertTrue(gone(folderRow("Dragon_egg_hinged.3mf"), 20), "and its row went")
        XCTAssertTrue(folderRow("Borealis_dragon.3mf").exists, "the other models are untouched")
        shot("trashed")
        covers("user.make.delete-swipe-rename")
        assertNoSlicerRan(since: mark)
    }

    func testFolderRowSeeIn3DLayersAndAddToListAndQueue() {
        let mark = spawnedCount()
        openMake(); openDoor()
        // See it in 3D on a model row opens the viewer.
        let see3d = el("folderSeeModel-Borealis_dragon.3mf")
        tap(see3d, "See the model on the dragon's row")
        see(el("viewerDone"), "the 3D viewer opened", 30)
        shot("viewer"); dump("viewer")
        el("viewerDone").tap()
        see(folderRow("Borealis_dragon.3mf"), "back on the folder list")

        // Layers on a G-code row opens the layer view, with no slicing.
        let layers = el("folderLayers-Spring_newt_print_in_place_SV08Max.gcode")
        XCTAssertFalse(el("folderLayers-Borealis_dragon.3mf").exists, "a 3MF row does not offer Layers")
        tap(layers, "Layers on the spring newt's G-code row")
        see(el("layersDone"), "the layer view opened", 30)
        shot("layers"); dump("layers")
        el("layersDone").tap()
        see(folderRow("Borealis_dragon.3mf"), "back on the folder list from the layer view")

        // The file's own sheet: Add to a list.
        let dragonRow = folderRow("Borealis_dragon.3mf")
        scrollTo(dragonRow)
        // The row's middle is its "how many fit" line, which opens the 3D viewer; the name at the top opens the file sheet.
        dragonRow.coordinate(withNormalizedOffset: CGVector(dx: 0.45, dy: 0.12)).tap()
        see(el("folderFileAddToList"), "the file sheet opened")
        shot("file-sheet"); dump("file-sheet")
        let fairBefore = listItemCount("Christmas fair")
        tap(el("folderFileAddToList"), "Add to a list")
        let pick = see(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "listPick-", "Christmas fair")).firstMatch,
                       "the Add-to-list sheet offers Christmas fair")
        shot("add-to-list")
        pick.tap()
        // The sheet's "Added to ..." line is on screen for 0.7 s and then the sheet closes itself, which is faster than a test
        // can look: so the proof is the hub's own list and the sheet closing, not the sentence.
        eventually(20, "the dragon is on the Christmas fair list on the hub") { self.listItemCount("Christmas fair") == fairBefore + 1 }
        XCTAssertTrue(gone(el("listNewName"), 10), "the Add-to-list sheet closed itself once it was added")
        see(el("folderFileAddToList"), "back on the file sheet")
        shot("added-to-list")

        // Add to a queue: nothing prints.
        let m = Workshop.mark()
        let before = queueEntryCount("SV08 Max")
        tap(el("folderFileAddToQueue"), "Add to a queue")
        let q = see(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "queuePick-", "SV08 Max")).firstMatch,
                    "the queue picker offers the SV08 Max's queue")
        shot("queue-picker")
        q.tap()
        // As with lists, "Added to ... It will not start by itself." shows for 0.7 s then the picker closes: proved by the hub.
        eventually(20, "the dragon is in the SV08 Max's queue on the hub") { self.queueEntryCount("SV08 Max") == before + 1 }
        XCTAssertEqual(Workshop.printState("sv08-max"), "printing", "the SV08 Max's print was not disturbed")
        XCTAssertEqual(Workshop.commands(since: m).filter { ($0["kind"] as? String) == "gcode" && "\($0)".contains("START") }.count, 0,
                       "adding to a queue sent no start to any printer")
        shot("queued")
        covers("ios.make.library.row")
        assertNoSlicerRan(since: mark)
    }

    private func listItemCount(_ name: String) -> Int {
        let lists = (hubGet("/v1/lists") as? [String: Any])?["lists"] as? [[String: Any]] ?? []
        return (lists.first { ($0["name"] as? String) == name }?["items"] as? [Any])?.count ?? -1
    }
    private func queueEntryCount(_ name: String) -> Int {
        let qs = (hubGet("/v1/queue") as? [String: Any])?["queues"] as? [[String: Any]] ?? []
        return (qs.first { ($0["name"] as? String) == name }?["entry_ids"] as? [Any])?.count ?? -1
    }

    // MARK: ios.make.prepare

    func testOpeningAModelFromMakeShowsItsPageAndNeverSlices() {
        let mark = spawnedCount()
        openMake()
        tap(el("makeModel-Corkscrew_tree.3mf"), "the tree's tile on Make home")
        let title = see(el("modelPageTitle"), "the model page opened in Make", 30)
        XCTAssertTrue(title.label.localizedCaseInsensitiveContains("Corkscrew"), "it is the tree's page: \(title.label)")
        shot("model-page"); dump("model-page")
        // Give anything that would slice on open time to start, then prove none did.
        Thread.sleep(forTimeInterval: 3)
        assertNoSlicerRan(since: mark, "when a model is opened")
        XCTAssertFalse(el("modelSliceProblem").exists, "no slice has failed")
        shot("model-page-still-unsliced")
        let closer = el("modelPageClose")
        if closer.exists { closer.tap() } else { back() }
        reveal(el("makeSearch")); see(el("makeSearch"), "back on Make home")
        covers("ios.make.prepare")
    }

    // MARK: ios.make.design

    func testDesignsBuildAShapeSeeItInTheListAndItsChecks() {
        let mark = spawnedCount()
        openMake(["-viewer.lastPrinterId", "none"]); openDoor()      // no remembered printer, so the user has to say which
        tap(el("makeDesigns"), "Reopen a design to change it")
        see(el("designsClose"), "the Designs sheet opened")
        see(el("designEmpty"), "no designs yet", 30)
        shot("designs-empty"); dump("designs-empty")
        for b in ["askDesignButton", "stepDesignButton", "newDesignButton"] { XCTAssertTrue(el(b).exists, "\(b) is on the Designs sheet") }

        tap(el("newDesignButton"), "Start a new design")
        see(el("shapePicker"), "the shape picker opened", 30)
        shot("shape-picker")
        tap(app.buttons["shapeTile-box"].firstMatch, "the box")
        see(el("shapeEditor"), "the box's editor opened", 30)
        let build = see(el("buildDesignButton"), "the Build button")
        shot("shape-editor"); dump("shape-editor")
        eventually(30, "the Mac measured the box so building is offered") { build.isEnabled }
        build.tap()
        let done = see(el("designResultDone"), "the built design's result opened", 30)
        shot("design-result"); dump("design-result")
        XCTAssertTrue(el("designSummary").exists, "the result carries the Mac's checks")
        done.tap()
        // Done closed the result, and the list shows the new design.
        let row = see(ids0("design-"), "the new design is in the list", 30)
        shot("designs-list")
        row.tap()
        see(el("designSummary"), "the design's own page shows its checks")
        XCTAssertTrue(ids(startingWith: "check-").count > 0, "each check is listed")
        shot("design-detail")
        back()
        // Describe a design: the stand-in AI writes a real build123d script and the hub builds and checks it. With seven printers
        // the sheet asks which one the design is checked against (the hub makes nothing without one), then a design is built.
        tap(el("askDesignButton"), "Describe a design")
        let field = see(el("askDesignField"), "the Describe sheet opened")
        XCTAssertFalse(el("askDesignSubmit").isEnabled, "Make it is off until there are words")
        field.tap()
        field.typeText("a small box with a hole")
        see(el("askDesignPrinter"), "the sheet asks which printer (there are seven)")
        shot("describe-typed"); dump("describe-typed")
        // Make it with no printer chosen: the user is told to choose one, nothing is asked yet, and choosing carries on.
        let asked = {
            ((try? String(contentsOfFile: Workshop.dir + "/hub.log", encoding: .utf8)) ?? "")
                .components(separatedBy: "\"POST /v1/ask/design HTTP").count - 1
        }
        let before = asked()
        XCTAssertTrue(el("askDesignSubmit").isEnabled, "Make it can be tapped once there are words")
        tap(el("askDesignSubmit"), "Make it")
        see(el("askDesignChoosePrinter"), "told to choose a printer first")
        XCTAssertEqual(asked(), before, "nothing is asked of the Mac yet")
        tap(el("askDesignPrinter"), "the printer menu")
        see(button("SV08 Max"), "the printers are offered by name").tap()
        see(el("askDesignWorking"), "progress is shown while it builds", 10)
        see(el("askMadeByAI"), "the design was built and says the AI made it", 45)       // a real CAD build on the Mac
        shot("describe-built"); dump("describe-built")
        XCTAssertEqual(asked() - before, 1, "the design was asked for once")
        XCTAssertTrue(el("designSummary").exists, "with the Mac's checks")
        XCTAssertTrue(button("Discard this design").exists, "and a way back")
        tap(el("designResultDone"), "Done")
        see(el("designsClose"), "Done returned to the Designs sheet")
        see(ids0("design-"), "the Designs list is showing", 20)
        XCTAssertGreaterThanOrEqual(ids(startingWith: "design-").count, 2, "the described design joined the shape-built one in the list")
        shot("designs-after-describe")
        tap(el("designsClose"), "Close the Designs sheet")
        see(el("makeDesigns"), "back on the door")
        covers("ios.make.design")
        assertNoSlicerRan(since: mark)
    }

    private func ids0(_ prefix: String) -> XCUIElement { starting(prefix) }

    // MARK: ios.aisearch.run

    func testAISearchRecentShortlistPickSimilarAndSearchAgain() {
        let mark = spawnedCount()
        openMake(); openDoor()
        tap(el("makeSource-findboth"), "AI search")
        see(el("aiSearchField"), "AI search form")
        XCTAssertFalse(el("aiSearchGo").isEnabled, "Find is off until there are words")
        see(el("aiSearchRecent"), "recent searches are listed", 30)
        for words in ["articulated dragon for my desk", "print in place newt", "christmas slipper for the fair"] {
            XCTAssertTrue(text(words).exists, "the recent search '\(words)' is listed")
        }
        shot("ai-form"); dump("ai-form")

        // Delete one recent search by swiping it.
        let slipper = text("christmas slipper for the fair")
        swipeLeft(slipper)
        see(app.buttons["Delete"].firstMatch, "swiping a recent search offers Delete").tap()
        XCTAssertTrue(gone(text("christmas slipper for the fair")), "the deleted search left the list")
        XCTAssertTrue(text("articulated dragon for my desk").exists, "the others stay")
        shot("ai-recent-deleted")

        // Reopen one: its shortlist.
        tap(text("articulated dragon for my desk"), "the dragon search")
        see(el("aiSearchShortlist").exists ? el("aiSearchShortlist") : el("aiSearchLive"), "its finds opened", 15)
        let pick = see(starting("aiSearchPick-"), "a find with its card", 30)
        shot("ai-shortlist"); dump("ai-shortlist")
        XCTAssertTrue(el("aiSearchSeeAll").exists || starting("aiSearchSimilar-").exists, "the shortlist offers more")

        // A find opens its model page in a sheet with its own Close (the workshop's made-up page, never a real site).
        tap(pick, "the first find")
        see(el("aiSearchSiteClose"), "the model's page opened in a sheet with its own Close", 30)
        shot("ai-pick-page"); dump("ai-pick-page")
        tap(el("aiSearchSiteClose"), "Close the model's page")
        see(el("aiSearchField").exists ? el("aiSearchField") : starting("aiSearchPick-"), "back on AI search")
        XCTAssertTrue(starting("aiSearchPick-").exists || el("aiSearchField").exists)

        // More like this: the workshop's search index holds the made-up finds, so the hub answers with close-to results.
        let similar = starting("aiSearchSimilar-")
        see(similar, "the shortlist offers More like this")
        similar.tap()
        see(el("aiSearchCloseLabel"), "close-to results are labelled", 20)
        XCTAssertTrue(starting("aiSearchPick-").exists, "and there are close-to finds to open")
        shot("ai-similar")
        // The close-to list sits under the first one when a past search is reopened, so "Back to the first list" (which only the
        // separate close-to screen has) is pressed only if it is there; otherwise the first list is still on screen above.
        if el("aiSearchBack").waitForExistence(timeout: 3) { el("aiSearchBack").tap() }
        see(starting("aiSearchPick-"), "the first list is back")

        // Search again returns to the form.
        tap(el("aiSearchAgain"), "Search again")
        see(el("aiSearchField"), "the form is back")
        // A new search: words, Find, then finds with pictures, answered by the workshop's stand-in AI.
        let llm = lines(Workshop.dir + "/llm_calls.jsonl").count
        let field = el("aiSearchField")
        field.tap()
        field.typeText("a spring newt")
        XCTAssertTrue(el("aiSearchGo").isEnabled, "Find is on once there are words")
        el("aiSearchGo").tap()
        see(starting("aiSearchPick-"), "the new search found models", 30)
        XCTAssertGreaterThan(lines(Workshop.dir + "/llm_calls.jsonl").count, llm, "the stand-in AI answered it")
        shot("ai-new-search")
        tap(el("aiSearchClose"), "Close AI search")
        see(el("makeSource-findboth"), "back on the door")
        assertNoSlicerRan(since: mark)
    }

    /// A search the stand-in AI takes 20 s over (any request containing "slowly"): Cancel stops it, shows the form again and
    /// the hub never records a finished search. The shortlist and the rest are proved above.
    func testAISearchCancelStopsASlowSearch() {
        let mark = spawnedCount()
        openMake(); openDoor()
        tap(el("makeSource-findboth"), "AI search")
        let field = see(el("aiSearchField"), "AI search form")
        field.tap()
        field.typeText("a dragon slowly")
        tap(el("aiSearchGo"), "Find")
        let cancel = see(el("aiSearchCancel"), "a search in progress offers Cancel", 10)
        shot("ai-running"); dump("ai-running")
        XCTAssertTrue(el("aiSearchStage").exists || el("aiSearchLive").exists, "and says what it is doing")
        cancel.tap()
        see(el("aiSearchField"), "Cancel returned to the form", 10)
        XCTAssertTrue(gone(el("aiSearchCancel"), 5), "nothing is still running")
        XCTAssertFalse(starting("aiSearchPick-").exists, "and no finds were shown")
        shot("ai-cancelled")
        // The hub never finished it: no completed search in its history for those words, and the AI was asked only the first
        // question (the plan), never the judging or the conclusion.
        Thread.sleep(forTimeInterval: 3)
        let rows = (hubGet("/v1/ask/ai-search/history") as? [String: Any])?["searches"] as? [[String: Any]] ?? []
        XCTAssertFalse(rows.contains { ($0["description"] as? String ?? "").contains("slowly") && ($0["finished"] as? Bool) == true },
                       "the hub has no finished search for the slow request")
        let later = lines(Workshop.dir + "/llm_calls.jsonl").filter { $0.contains("slowly") && ($0.contains("\"good\"") || $0.contains("\"picks\"")) }
        XCTAssertEqual(later, [], "the AI was never asked to judge or conclude a cancelled search")
        assertNoSlicerRan(since: mark)
    }

    /// AI off through the app's OWN Settings (AI helpers, Remove the helper), then AI search. NO AI, NO SEARCH (when the search became the
    /// streamed, agentic one): the hub refuses before searching and says why and how to set an AI up, the phone shows those words with no
    /// finds and no stand-in shortlist, and offers "See everything on both sites" (the sites' own search for his words) and Search again.
    /// The stand-in AI is never asked.
    func testAISearchWithTheAIOffSaysWhyAndOffersBothSites() {
        let mark = spawnedCount()
        openMake()
        tap(el("settingsButton"), "Settings")
        tap(el("openAIHelpers"), "AI helpers")
        shot("ai-helpers"); dump("ai-helpers")
        // The list holds Claude, ChatGPT, Gemini (none set up) and the workshop's own helper, "In use": that is the one to remove.
        let helper = see(app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@", "Workshop")).firstMatch, "the workshop's AI is listed", 15)
        helper.tap()
        let remove = see(el("aiRemove"), "its page offers Remove", 10)
        remove.tap()
        see(button("Remove it"), "asked to confirm").tap()
        eventually(20, "the hub has no AI helper left") {
            ((self.hubGet("/v1/llm/providers") as? [String: Any])?["providers"] as? [Any] ?? [1]).isEmpty
        }
        shot("ai-removed")
        // Out of Settings: whichever way this build closes it.
        for label in ["Done", "Close"] where button(label).exists { button(label).tap(); break }
        if el("settingsButton").exists == false || !el("settingsButton").isHittable { app.swipeDown(velocity: .fast) }
        reveal(el("makeSearch")); see(el("makeSearch"), "back on Make", 15)
        openDoor()
        tap(el("makeSource-findboth"), "AI search")
        let field = see(el("aiSearchField"), "AI search form")
        let llm = lines(Workshop.dir + "/llm_calls.jsonl").count
        field.tap()
        field.typeText("dragon")
        tap(el("aiSearchGo"), "Find")
        let failure = see(el("aiSearchFailure"), "with the AI off it says it cannot search and why", 30)
        XCTAssertTrue(failure.label.contains("No AI is set up"), "in the hub's words: \(failure.label)")
        XCTAssertTrue(failure.label.contains("Settings"), "and how to set one up: \(failure.label)")
        XCTAssertFalse(starting("aiSearchPick-").exists, "no finds are shown")
        XCTAssertFalse(el("aiSearchCancel").exists, "nothing is still running")
        XCTAssertEqual(lines(Workshop.dir + "/llm_calls.jsonl").count, llm, "no AI was asked")
        XCTAssertTrue(el("aiSearchAgain").exists, "Search again is offered")
        shot("ai-off"); dump("ai-off")
        // "See everything on both sites" opens Search both (in the workshop its pages are blank: the app opens no real site).
        tap(el("aiSearchSeeAll"), "See everything on both sites")
        see(el("searchBothPicker"), "Search both opened", 10)
        shot("search-both")
        tap(el("searchBothClose"), "Close Search both")
        covers("ios.aisearch.run")
        assertNoSlicerRan(since: mark)
    }

    // MARK: the Shapes, Sketch and Describe it tiles (ios.make.later-tiles, which is now a live row)

    /// Each of the three tiles opens its real screen. Describe it builds a design end to end (the stand-in AI writes a real
    /// build123d script; the hub builds and checks it for real: no slice).
    func testShapesSketchAndDescribeItTilesOpenTheirScreens() {
        let mark = spawnedCount()
        openMake()
        // Shapes: the shape library.
        tap(el("makeTile-Shapes"), "the Shapes tile")
        see(el("shapePicker"), "the shape library opened", 30)
        XCTAssertTrue(app.buttons["shapeTile-box"].firstMatch.waitForExistence(timeout: 20), "with its shapes")
        shot("tile-shapes")
        tap(el("newDesignClose"), "Close the shape library")
        see(el("makeTile-Shapes"), "back on Make home")
        // Sketch: the step-by-step workbench, where the sketch pad lives.
        tap(el("makeTile-Sketch"), "the Sketch tile")
        see(el("cadWorkbenchClose"), "the workbench opened", 30)
        see(el("cadAddStep"), "with Add a step")
        shot("tile-sketch"); dump("tile-sketch")
        tap(el("cadWorkbenchClose"), "Close the workbench")
        see(el("makeTile-Sketch"), "back on Make home")
        // Describe it: the Describe-a-design sheet, with the printer menu, building a design.
        tap(el("makeTile-Describe it"), "the Describe it tile")
        let field = see(el("askDesignField"), "the Describe sheet opened")
        XCTAssertFalse(el("askDesignSubmit").isEnabled, "Make it is off until there are words")
        field.tap()
        field.typeText("a small box with a hole")
        see(el("askDesignPrinter"), "the sheet asks which printer")
        tap(el("askDesignPrinter"), "the printer menu")
        see(button("SV08 Max"), "the printers are offered by name").tap()
        tap(el("askDesignSubmit"), "Make it")
        see(el("askMadeByAI"), "a design was built and says the AI made it", 45)      // a real CAD build on the Mac
        XCTAssertTrue(el("designSummary").exists, "with the Mac's checks")
        shot("tile-describe-built")
        tap(el("designResultDone"), "Done")
        see(el("makeTile-Describe it"), "Done returned to Make home")
        assertNoSlicerRan(since: mark)
    }

    // MARK: the native site screens, served by the workshop hub's made-up MakerWorld and Printables

    func testNativeSiteHomeSwitchChipsSearchAndModelPage() {
        let mark = spawnedCount()
        openMake()
        tap(el("makeBrowse-makerworld"), "All of MakerWorld")
        see(app.navigationBars["Online models"], "the native site home opened", 20)
        see(el("siteSearch"), "with its search box")
        let flexi = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "siteCard-", "Flexi Dragon")).firstMatch
        see(flexi, "MakerWorld's made-up models are listed", 20)
        shot("site-home"); dump("site-home")

        // Interest chips refine: the chosen chip is selected.
        let chip = see(starting("siteChip-category"), "interest chips are shown", 15)
        tap(chip, "a category chip")
        XCTAssertTrue(eventually(10, "the chosen chip is selected") { chip.isSelected })
        shot("site-chip")

        // Search narrows the list; clearing restores it.
        let box = el("siteSearch")
        tap(box, "the site's search box")
        box.typeText("newt\n")
        see(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "siteCard-", "Gecko")).firstMatch,
            "searching for newt finds the newt set", 20)
        XCTAssertTrue(gone(flexi, 10), "and the dragon is no longer listed")
        shot("site-search")
        tap(button("Clear search"), "the search's X")
        see(flexi, "clearing the search brings the default feed back", 20)

        // Switch changes the site: Printables' own made-up models.
        tap(button("Printables"), "the site switch: Printables")
        let art = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "siteCard-", "Articulated Dragon")).firstMatch
        see(art, "Printables' made-up models are listed", 20)
        shot("site-printables")
        covers("ios.site.home")

        // A card opens the model's native page (through the hub, never a website).
        tap(art, "the Printables dragon")
        see(el("sitePrintThis"), "the native model page opened (it has Print this)", 20)
        XCTAssertTrue(text("Articulated Dragon").exists, "it is that model's page")
        shot("site-model"); dump("site-model")
        // The page's menu adds it to a list: the hub's own list grows. Nothing prints and nothing downloads.
        let before = listItemCount("Christmas fair")
        let pickPredicate = NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "listPick-", "Christmas fair")
        pickFromMenu(el("siteModelMore"), el("siteModelAddToList"), "the page's ... menu offers Add to list", reading: "Add to list") {
            self.app.buttons.matching(pickPredicate).firstMatch.exists
        }
        let pick = see(app.buttons.matching(pickPredicate).firstMatch,
                       "the Add-to-list sheet offers Christmas fair")
        pick.tap()
        eventually(20, "the model is on the Christmas fair list on the hub") { self.listItemCount("Christmas fair") == before + 1 }
        // Comments: the made-up comment.
        let more = text("All comments")
        scrollTo(more)
        if more.exists { more.tap(); see(text("made-up comment"), "the comments page shows the made-up comment", 15); shot("site-comments") }
        assertNoSlicerRan(since: mark)
    }

    // MARK: ios.site.search-filter, ios.site.cards (the parts the made-up sites can show), ios.site.model

    private func siteCard(_ title: String) -> XCUIElement {
        app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "siteCard-", title)).firstMatch
    }
    /// The newest hub request lines for a site's model list: how the app's sort, filter and search reach the hub.
    private func siteRequests(_ site: String) -> [String] { lines(hubLog).filter { $0.contains("GET /v1/sites/\(site)/models?") } }
    private func lastSiteRequest(_ site: String) -> String { siteRequests(site).last ?? "(no request yet)" }
    private func openSiteHome(_ site: String) {
        openMake()
        tap(el("makeBrowse-\(site)"), "All of \(site)")
        see(el("siteSearch"), "the native site home opened", 20)
    }

    func testSiteSearchSortAndFilterReachTheHubAndClearingRestores() {
        let mark = spawnedCount()
        openSiteHome("makerworld")
        see(siteCard("Flexi Dragon"), "the feed is listed", 20)
        // Sort: the sheet lists the site's sorts; choosing one reloads sorted (the request carries it).
        let n0 = siteRequests("makerworld").count
        tap(el("siteSort"), "the sort button")
        see(text("Sort by"), "the sort sheet opened")
        shot("site-sort-sheet")
        tap(button("Newest"), "Newest")
        eventually(15, "choosing a sort reloaded the feed sorted: \(lastSiteRequest("makerworld"))") {
            self.siteRequests("makerworld").count > n0 && self.lastSiteRequest("makerworld").contains("sort=newUploads")
        }
        XCTAssertTrue(el("siteSort").label.contains("Newest"), "the button says what it is sorted by: \(el("siteSort").label)")
        // Filters: choose a nozzle, Confirm: the badge counts it and the request carries it.
        let n1 = siteRequests("makerworld").count
        tap(el("siteFilters"), "the filter button")
        see(el("siteFilterConfirm"), "the filter sheet opened")
        shot("site-filter-sheet"); dump("site-filter-sheet")
        tap(button("0.4 mm"), "the 0.4 mm nozzle chip")
        tap(el("siteFilterConfirm"), "Confirm")
        eventually(15, "Confirm reloaded the feed with the filter: \(lastSiteRequest("makerworld"))") {
            self.siteRequests("makerworld").count > n1 && self.lastSiteRequest("makerworld").lowercased().contains("nozzle")
        }
        XCTAssertTrue(el("siteFilters").label.contains("1 on"), "the filter button counts it: \(el("siteFilters").label)")
        // Search narrows the set, keeping the sort and filter; the request carries the words.
        let box = el("siteSearch")
        tap(box, "the search box")
        box.typeText("newt\n")
        see(siteCard("Gecko"), "the search found the newt set", 20)
        XCTAssertTrue(gone(siteCard("Flexi Dragon"), 10), "and left the dragon out")
        XCTAssertTrue(lastSiteRequest("makerworld").contains("newt"), "the request carries the words: \(lastSiteRequest("makerworld"))")
        shot("site-search-filtered")
        // Clearing restores: the X empties the search, Reset clears the filters.
        tap(button("Clear search"), "the search's X")
        see(siteCard("Flexi Dragon"), "the dragon is back", 20)
        tap(el("siteFilters"), "the filter button again")
        tap(el("siteFilterReset"), "Reset")
        tap(el("siteFilterConfirm"), "Confirm")
        eventually(15, "the filter went from the request: \(lastSiteRequest("makerworld"))") { !self.lastSiteRequest("makerworld").lowercased().contains("nozzle") }
        XCTAssertEqual(el("siteFilters").label, "Filters", "and the count is gone")
        shot("site-restored")
        covers("ios.site.search-filter")
        assertNoSlicerRan(since: mark)
    }

    func testSiteCardMenuOffersTheAddsAndAFailedFeedShowsRetry() {
        let mark = spawnedCount()
        // MakerWorld is failing BEFORE Make opens. A site's first page is kept once it has been shown, and a feed with a
        // kept page answers a failure with "Showing the last results" above that page (Online models opens instantly). A failed feed
        // with nothing kept is the one that says why and offers Try again. (`site_fail`: made_up_sites.py; Printables is
        // unaffected.)
        let flag = Workshop.dir + "/site_fail"
        defer { try? FileManager.default.removeItem(atPath: flag) }
        try? "makerworld\n".write(toFile: flag, atomically: true, encoding: .utf8)
        openSiteHome("printables")
        let card = siteCard("Articulated Dragon")
        see(card, "Printables' feed is listed", 20)
        card.press(forDuration: 1.2)
        see(starting("siteCardAddToList-"), "the card's menu offers Add to list")
        XCTAssertTrue(starting("siteCardAddToQueue-").exists, "and Add to queue")
        XCTAssertTrue(starting("siteCardAddToLibrary-").exists, "and Add to Library")
        shot("site-card-menu"); dump("site-card-menu")
        // Add to Library downloads the made-up file into the hub's folder (a real STL), and offers Open.
        // Tapped where it is: `tap(_:)` scrolls first, and a swipe over an open context menu can leave the tap doing nothing.
        see(button("Add to Library"), "Add to Library is in the menu").tap()
        eventually(30, "the model reached the hub's Library: \(lines(hubLog).filter { $0.contains("/add") }.suffix(2))") {
            let names = ((((self.hubGet("/v1/library") as? [String: Any])?["items"] as? [[String: Any]]) ?? []).compactMap { $0["name"] as? String })
            return names.contains { $0.localizedCaseInsensitiveContains("Articulated") } || self.onDisk("dragon.stl")
        }
        shot("site-card-added")
        // A feed that fails says why and offers Try again; it recovers when the site does.
        back()
        see(el("makeBrowse-makerworld"), "back on Make home", 15)
        tap(el("makeBrowse-makerworld"), "All of MakerWorld")
        let retry = see(app.buttons["Try again"].firstMatch, "a failed feed offers Try again", 20)
        shot("site-feed-failed"); dump("site-feed-failed")
        try? FileManager.default.removeItem(atPath: flag)
        retry.tap()
        see(siteCard("Flexi Dragon"), "Try again loaded the feed", 20)
        shot("site-feed-recovered")
        // A card opens that model's native page.
        tap(siteCard("Flexi Dragon"), "the dragon's card")
        see(el("sitePrintThis"), "a card opens the model's native page", 20)
        back()
        // And a result tile on Make home opens the same native page.
        back()
        reveal(el("makeSearch")); see(el("makeSearch"), "back on Make home", 15)
        tap(starting("makeSiteResult-"), "a site result tile on Make home")
        see(el("sitePrintThis"), "an online result opens that model's native page", 20)
        shot("site-result-opened")
        // Mine and collections are the person's own account data: row ios.site.mine, external (docs/ACTIONS.md).
        covers("ios.site.cards")
        assertNoSlicerRan(since: mark)
    }

    func testSiteModelPageSectionsAndPrintThisLandsOnTheModelPage() {
        let mark = spawnedCount()
        // MakerWorld: two print profiles (the made-up page has two), the picture, the designer, the comments and the share.
        openSiteHome("makerworld")
        tap(siteCard("Flexi Dragon"), "the MakerWorld dragon")
        see(el("sitePrintThis"), "the native model page opened", 20)
        shot("model-mw"); dump("model-mw")
        // Gallery: tapping a picture opens the full-screen zoom, which closes.
        let pic = app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH %@", "Picture 1 of")).firstMatch
        see(pic, "the page has a picture to tap").tap()
        shot("model-zoom")
        let closer = ["Close", "xmark"].map { app.buttons[$0] }.first { $0.waitForExistence(timeout: 3) } ?? app.buttons.firstMatch
        closer.tap()
        see(el("sitePrintThis"), "the zoom closed", 10)
        // Profiles: the chosen one is named in the bar and Change picks the other.
        let profile = see(starting("siteProfile-"), "the profiles are listed")
        XCTAssertTrue(text("Prints:").exists, "the bar says which profile Print this uses")
        let before = text("Prints:").label
        let other = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@", "draft")).firstMatch
        pickFromMenu(el("siteChange"), other, "the other profile") { self.text("Prints:").label.contains("draft") }
        eventually(10, "the bar names the other profile (was: \(before))") { self.text("Prints:").label.contains("draft") }
        XCTAssertNotNil(profile)
        // MakerWorld gives its files only to a signed-in account, so its primary button sends him to the site (not tapped here).
        // The made-up page's profile is a plain file (nothing needs the person's sign-in), so the button reads Print this; it reads
        // "Download on MakerWorld" only for a file that does.
        XCTAssertEqual(el("sitePrintThis").label, "Print this", "the primary button for a plain file")
        // Designer and comments open their own pages.
        let designer = text("See their models")
        tap(designer, "the designer row")
        XCTAssertTrue(gone(el("sitePrintThis"), 10), "the designer's page replaced the model page")
        shot("model-designer")
        back()
        see(el("sitePrintThis"), "back on the model page", 10)
        let comments = text("All comments")
        scrollTo(comments)
        tap(comments, "All comments")
        see(text("made-up comment"), "the comments page shows the made-up comment", 15)
        shot("model-comments")
        back()
        // Share is on the page.
        XCTAssertTrue(button("Share").exists, "the page has Share")
        back()                                                          // to the site home

        // Printables: the description folds, and Print this downloads the made-up STL and lands on the model page in Make.
        tap(button("Printables"), "the site switch: Printables")
        tap(siteCard("Articulated Dragon"), "the Printables dragon")
        see(el("sitePrintThis"), "Printables' model page opened", 20)
        let more = button("Show more")
        scrollTo(more)
        tap(more, "Show more")
        see(button("Show less"), "the description unfolded and offers Show less")
        // Brought clear of the bottom bar first: unfolded, Show less can sit under Print this, where a tap lands on the bar.
        tap(button("Show less"), "Show less")
        see(button("Show more"), "and folds again")
        XCTAssertEqual(el("sitePrintThis").label, "Print this", "Printables' button is Print this")
        let m = Workshop.mark()
        tap(el("sitePrintThis"), "Print this")
        let title = see(el("modelPageTitle"), "Print this landed on the model page in Make", 45)
        XCTAssertTrue(title.label.localizedCaseInsensitiveContains("dragon"), "with the model loaded: \(title.label)")
        XCTAssertTrue(onDisk("dragon.stl"), "the model is in the PrinterPilot folder")
        shot("model-print-this"); dump("model-print-this")
        Thread.sleep(forTimeInterval: 3)
        assertNoSlicerRan(since: mark, "when Print this opened the model page")
        XCTAssertEqual(Workshop.commands(since: m).filter { ($0["kind"] as? String) == "gcode" && "\($0)".contains("START") }.count, 0,
                       "nothing was sent to any printer")
        // NOT PROVED: "Change printer" is not a control of the site page (the page's Change is the profile, tested above); the
        // printer is chosen on the model page that Print this opens.
        covers("ios.site.model")
    }

    // MARK: ios.make.ready (the workshop starts with ONE finished, unqueued file: tools/workshop/hub_runner.py `_seed_ready_file`)

    func testReadyToPrintCardSeeModelToolsAddToQueueAndThePrintRenderSheet() {
        let mark = spawnedCount()
        openMake()
        let card = see(el("makeReady-ready-seed"), "the Ready to print card for the finished file is on Make", 20)
        scrollTo(card)
        XCTAssertTrue(text("Prepared for SV08 Max", in: card).exists, "it says which printer the file was prepared for")
        shot("ready-card"); dump("ready-card")
        // See model: the model it was made from (never the G-code), in the 3D viewer.
        tap(el("makeSeeModel-ready-seed"), "See the model")
        see(el("viewerDone"), "the 3D viewer opened on the model", 30)
        shot("ready-see-model")
        el("viewerDone").tap()
        see(el("makeReady-ready-seed"), "back on Make with the card still there")
        // Tools: Slicer settings and CAD options open on the model; opening never slices.
        let slicer = card.descendants(matching: .any).matching(identifier: "fileToolsSlicer").firstMatch
        tap(slicer, "Slicer settings on the card")
        shot("ready-slicer-settings"); dump("ready-slicer-settings")
        XCTAssertFalse(el("makeReady-ready-seed").isHittable, "a settings screen opened over Make")
        for label in ["Done", "Close"] where button(label).exists { button(label).tap(); break }
        if !el("makeReady-ready-seed").waitForExistence(timeout: 5) || !el("makeReady-ready-seed").isHittable { app.swipeDown(velocity: .fast) }
        see(el("makeReady-ready-seed"), "back on Make from the settings", 10)
        let cad = card.descendants(matching: .any).matching(identifier: "fileToolsCad").firstMatch
        XCTAssertTrue(cad.exists, "CAD options is on the card too")
        assertNoSlicerRan(since: mark, "when the settings were opened")
        // Add to queue: the hub's queue for that printer gains the entry and the card goes. Nothing prints.
        let before = queueEntryCount("SV08 Max")
        let m = Workshop.mark()
        tap(el("makeAddToQueue-ready-seed"), "Add to queue")
        shot("ready-add-to-queue")
        tap(el("queueAddConfirm"), "Add to the queue")
        eventually(20, "the hub's SV08 Max queue gained the file") { self.queueEntryCount("SV08 Max") == before + 1 }
        XCTAssertTrue(gone(el("makeReady-ready-seed"), 15), "and the card is gone (it is queued now)")
        XCTAssertEqual(Workshop.printState("sv08-max"), "printing", "the SV08 Max's own print was not disturbed")
        XCTAssertEqual(Workshop.commands(since: m).filter { ($0["kind"] as? String) == "gcode" && "\($0)".contains("START") }.count, 0,
                       "adding to the queue sent no start to any printer")
        shot("ready-queued")

        // The Print render sheet (a printing card's picture): the model's render first; the layers only after the explicit button.
        tab("Printers")
        // The SV08 Max's card sits below the fold ("Needs you" and the other printers' cards come first): scroll as a person would.
        let render = el("cardRender-sv08-max")
        reveal(render)
        see(render, "the printing card's picture", 30)
        scrollTo(render)
        render.tap()
        let picture = see(el("printRenderPicture"), "the sheet opened on the print's picture", 30)
        XCTAssertNotNil(picture)
        XCTAssertFalse(el("layerViewer").exists, "no layer picture before the explicit button")
        XCTAssertFalse(el("layersDone").exists, "the layer view is not open")
        shot("print-render"); dump("print-render")
        // The SV08 Max's print has its G-code kept by the hub (the workshop's file is in the Library), so the sheet offers See it in 3D,
        // Layers and the queue, all as explicit buttons. (It may take the hub a moment to copy the file: wait for them.)
        let layers = see(el("printRenderLayers"), "the kept G-code offers Layers as its own button", 30)
        XCTAssertTrue(el("printRenderSee3D").exists, "and See it in 3D")
        XCTAssertTrue(el("printRenderQueue").exists, "and Add to the queue")
        XCTAssertFalse(el("layerViewer").exists, "still no layer picture until Layers is pressed")
        // See it in 3D: the model's viewer, or (when the hub only holds the G-code) the layer view.
        tap(el("printRenderSee3D"), "See it in 3D")
        let opened = app.descendants(matching: .any).matching(NSPredicate(format: "identifier IN %@", ["viewerDone", "layersDone"])).firstMatch
        see(opened, "See it in 3D opened a viewer", 30)
        shot("print-render-3d")
        opened.tap()
        see(el("printRenderPicture"), "back on the print's picture", 10)
        tap(layers, "Layers (the explicit button)")
        see(el("layersDone"), "the layer view opened only now", 30)
        shot("print-render-layers")
        el("layersDone").tap()
        // Add to the queue opens the queue sheet for that G-code (nothing is added here).
        tap(el("printRenderQueue"), "Add to the queue")
        see(text("Which printer?"), "the queue sheet asks which printer", 15)
        shot("print-render-queue")
        for label in ["Close", "Cancel", "Done"] where button(label).exists { button(label).tap(); break }
        if !el("printRenderDone").waitForExistence(timeout: 5) { app.swipeDown(velocity: .fast) }
        tap(el("printRenderDone"), "Done")
        covers("ios.make.ready")
        assertNoSlicerRan(since: mark)
    }

    // MARK: Meshy (the workshop's hub runs its own MeshyService against a made-up Meshy: tools/workshop/hub_runner.py)

    func testMeshyTileIsHiddenWhenTheHubHasNoMeshy() {
        let off = Workshop.dir + "/meshy_off"
        defer { try? FileManager.default.removeItem(atPath: off) }
        try? "off\n".write(toFile: off, atomically: true, encoding: .utf8)
        openMake()
        reveal(el("makeTile-Describe it"))                     // the tiles are drawn as they come near: get there before looking
        see(el("makeTile-Describe it"), "Make is loaded (its other tiles are there)")
        Thread.sleep(forTimeInterval: 3)                       // the hub's answer about Meshy has had time to arrive
        XCTAssertFalse(el("makeTile-Meshy").exists, "with no Meshy on the hub there is no Meshy tile (and no key prompt)")
        shot("meshy-hidden")
    }

    func testMeshyMakesAModelShowsProgressAndAFailedOneSaysSoWithAWayBack() {
        let mark = spawnedCount()
        try? FileManager.default.removeItem(atPath: Workshop.dir + "/meshy_off")
        openMake()
        tap(el("makeTile-Meshy"), "the Meshy tile")
        let prompt = see(el("meshyPrompt"), "the Meshy sheet opened on its form", 15)
        XCTAssertFalse(el("meshySubmit").isEnabled, "Make it is off for an empty description")
        XCTAssertTrue(el("meshyPrinter").exists, "with several printers it asks which one to check against")
        shot("meshy-form"); dump("meshy-form")
        prompt.tap()
        prompt.typeText("a small dragon")
        XCTAssertTrue(el("meshySubmit").isEnabled, "and on once there are words")
        tap(el("meshySubmit"), "Make it")
        see(el("meshyRunning"), "the sheet shows the job running", 15)
        shot("meshy-running"); dump("meshy-running")
        see(el("meshyDone"), "the model is done and in the Library", 45)
        shot("meshy-done"); dump("meshy-done")
        XCTAssertTrue(el("meshyCredits").exists && el("meshyCredits").label.contains("5"), "it says what Meshy used")
        let items = (hubGet("/v1/library") as? [String: Any])?["items"] as? [[String: Any]] ?? []
        XCTAssertTrue(items.contains { ($0["name"] as? String ?? "").localizedCaseInsensitiveContains("dragon") && ($0["name"] as? String ?? "").contains("small") },
                      "the made model is in the hub's Library: \(items.compactMap { $0["name"] })")
        tap(el("meshyClose"), "Done")
        see(el("makeTile-Meshy"), "back on Make")

        // A description Meshy cannot make: the sheet says so in Meshy's words, and Change the description returns to the form.
        tap(el("makeTile-Meshy"), "the Meshy tile again")
        let again = see(el("meshyPrompt"), "a fresh form", 15)
        again.tap()
        again.typeText("make it fail")
        tap(el("meshySubmit"), "Make it")
        see(el("meshyFailed"), "the failed job says so", 45)
        XCTAssertTrue(el("meshyFailReason").exists, "with the hub's sentence")
        XCTAssertTrue(el("meshySaid").label.contains("Made-up Meshy"), "and Meshy's own words: \(el("meshySaid").label)")
        shot("meshy-failed")
        tap(el("meshyAgain"), "Change the description")
        let form = see(el("meshyPrompt"), "back on the form", 10)
        XCTAssertTrue((form.value as? String ?? "").contains("fail"), "with the description kept: \(String(describing: form.value))")
        tap(el("meshyClose"), "Close")
        assertNoSlicerRan(since: mark)
    }

    /// Losing touch without stopping the hub: while `meshy_unreachable` exists the hub answers 503 about that job (the job itself
    /// carries on, slowly: tools/workshop/hub_runner.py). After eight failed asks in a row the phone says it lost touch; reopening
    /// the sheet picks the still-running job up again and follows it to done. (The sheet has no button for this by design: its
    /// words tell him to open Meshy again.) THIS TEST HOLDS THE COVERS for ios.meshy.design, the failure half being the test above.
    func testMeshyLosingTouchSaysSoAndReopeningFollowsTheJobToTheEnd() {
        let flag = Workshop.dir + "/meshy_unreachable"
        defer { try? FileManager.default.removeItem(atPath: flag) }
        try? FileManager.default.removeItem(atPath: Workshop.dir + "/meshy_off")
        openMake()
        tap(el("makeTile-Meshy"), "the Meshy tile")
        let prompt = see(el("meshyPrompt"), "the Meshy sheet", 15)
        prompt.tap()
        prompt.typeText("please lose me")
        tap(el("meshySubmit"), "Make it")
        see(el("meshyRunning"), "the job is running", 15)
        try? "unreachable\n".write(toFile: flag, atomically: true, encoding: .utf8)
        see(el("meshyTrouble"), "a failed ask shows a passing trouble line, not a failure", 20)
        XCTAssertFalse(el("meshyFailed").exists, "the job is not reported failed")
        shot("meshy-trouble")
        let lost = see(el("meshyLostTouch"), "after eight failed asks the sheet says it lost touch", 60)    // 8 asks, 3 s apart
        XCTAssertTrue(text("Lost touch with your Mac").exists, "in those words")
        XCTAssertTrue(lost.label.contains("please lose me") || text("please lose me").exists, "naming the description")
        shot("meshy-lost-touch"); dump("meshy-lost-touch")
        try? FileManager.default.removeItem(atPath: flag)                          // the Mac answers again
        tap(el("meshyClose"), "Close")
        see(el("makeTile-Meshy"), "back on Make")
        tap(el("makeTile-Meshy"), "the Meshy tile again")
        see(el("meshyRunning"), "reopening picks the still-running job up", 20)
        shot("meshy-resumed")
        see(el("meshyDone"), "and follows it to done", 60)
        XCTAssertFalse(el("meshyLostTouch").exists, "no lost-touch card any more")
        shot("meshy-recovered")
        covers("ios.meshy.design")
    }

    // MARK: the in-app browser, on the workshop's made-up site pages (tools/workshop/made_up_sites.py web_routes)

    private var page: XCUIElement { app.webViews.firstMatch }
    /// Opens the in-app browser on a made-up site's front page from the native site home.
    private func openBrowser(_ site: String = "makerworld") {
        openSiteHome(site)
        tap(el("siteOpenInBrowser"), "Open in browser")
        let name = site == "makerworld" ? "MakerWorld (made-up)" : "Printables (made-up)"
        see(page.staticTexts[name], "the in-app browser shows the workshop's made-up \(site) page", 30)
        shot("browser-home"); dump("browser-home")
    }
    private func webLink(_ label: String) -> XCUIElement { page.links[label].firstMatch }

    func testBrowserNavigationAndHandyLinksGoNowhereAndNoTwoControlsShareALabel() {
        let mark = spawnedCount()
        openBrowser()
        // Navigation: a link, then Back, Forward and Home.
        tap(webLink("Flexi Dragon (multi-colour)"), "a model link on the page")
        see(page.staticTexts["Flexi Dragon (multi-colour)"], "the model's made-up page opened", 20)
        shot("browser-model")
        tap(el("chevron.backward"), "Back (the browser's own bar, not the navigation bar's)")
        see(page.staticTexts["MakerWorld (made-up)"], "Back returned to the front page", 15)
        tap(el("chevron.forward"), "Forward")
        see(page.staticTexts["Flexi Dragon (multi-colour)"], "Forward returned to the model page", 15)
        tap(el("house"), "Home")
        see(page.staticTexts["MakerWorld (made-up)"], "Home loaded the front page", 15)
        tap(webLink("Flexi Dragon (multi-colour)"), "the model link again")
        see(page.staticTexts["Flexi Dragon (multi-colour)"], "on the model page")

        // No two controls carry the same label: every link and button on the page, and the bar under it.
        let labels = (page.links.allElementsBoundByIndex + page.buttons.allElementsBoundByIndex).map(\.label).filter { !$0.isEmpty }
        XCTAssertEqual(labels.count, Set(labels).count, "two controls on the page share a label: \(labels)")
        let bar = app.toolbars.firstMatch.buttons.allElementsBoundByIndex.map(\.label).filter { !$0.isEmpty }
        XCTAssertEqual(bar.count, Set(bar).count, "two controls in the bar share a label: \(bar)")

        // The made-up page carries two Bambu Handy links (a bambulab:// deep link and "Get the Bambu Handy app"). The app's page rule
        // (SitePromoSuppression) takes both: a Handy control becomes "Send to Make", and because this page has its own real download link
        // that stand-in is hidden rather than shown twice. So none is reachable: no control on the page names Handy, and the page and the
        // app stay where they are.
        for handy in ["Open in Bambu Handy", "Get the Bambu Handy app"] {
            XCTAssertFalse(webLink(handy).exists, "the Handy link '\(handy)' is not on the page for a customer to tap")
        }
        let handyControls = (page.links.allElementsBoundByIndex + page.buttons.allElementsBoundByIndex)
            .map(\.label).filter { $0.localizedCaseInsensitiveContains("handy") }
        XCTAssertEqual(handyControls, [], "no control on the page names Bambu Handy")
        XCTAssertTrue(webLink("Download STL file").exists, "the page's real download control is untouched")
        XCTAssertEqual(app.state, .runningForeground, "the customer is still in PrinterPilot")
        XCTAssertTrue(page.staticTexts["Flexi Dragon (multi-colour)"].exists, "and the browser is still on the model page")
        shot("browser-no-handy")
        // The add menu names what it needs when no model is open (the made-up address is not a MakerWorld model page).
        pickFromMenu(el("siteAddMenu"), el("siteAddToList"), "Add to list") { self.app.alerts["Open a model first"].exists }
        see(app.alerts["Open a model first"], "with no model open the add menu says Open a model first", 10)
        shot("browser-add-alert")
        app.alerts["Open a model first"].buttons["OK"].tap()
        covers("user.make.no-handy-no-dup-label")
        assertNoSlicerRan(since: mark)
    }

    func testBrowserSearchFieldLoadsTheSitesSearchAndSignInPopupCompletesInsideTheApp() {
        let mark = spawnedCount()
        openBrowser("printables")
        // A search field loads the site's search.
        let search = page.searchFields["Search models"].firstMatch
        let field = search.waitForExistence(timeout: 10) ? search : page.textFields["Search models"].firstMatch
        see(field, "the page's search field", 10)
        field.tap()
        field.typeText("newt")
        tap(page.buttons["Search"].firstMatch, "the page's Search button")
        see(page.staticTexts["Results for newt"], "the site's search page loaded for those words", 20)
        see(webLink("Spring Newt, flexi print in place"), "with the matching model", 10)
        shot("browser-search")
        tap(el("house"), "Home")
        see(page.staticTexts["Printables (made-up)"], "the front page again", 15)
        // Sign in: the page's own sign-in, including the OAuth-style pop-up, completes inside the app.
        tap(webLink("Sign in"), "Sign in")
        let cont = see(page.buttons["Continue with Google"], "the made-up sign-in page", 15)
        shot("browser-login")
        cont.tap()
        see(el("sitePopupCancel"), "the pop-up opened in the app (a sheet with Cancel), not outside it", 15)
        shot("browser-popup"); dump("browser-popup")
        XCTAssertTrue(gone(el("sitePopupCancel"), 20), "the page closed its own pop-up when the sign-in finished")
        see(page.staticTexts["Signed in as Madeup Maker"], "the page behind it now shows the sign-in", 15)
        shot("browser-signed-in")
        XCTAssertFalse(text("API key").exists, "and nobody was asked for an API key")
        covers("user.make.site-login-search")
        assertNoSlicerRan(since: mark)
    }

    func testBrowserDownloadClosesTheBrowserAndOpensMakeOnTheModelPage() {
        let mark = spawnedCount()
        let before = (((hubGet("/v1/library") as? [String: Any])?["items"] as? [Any]) ?? []).count
        openBrowser()
        tap(webLink("Flexi Dragon (multi-colour)"), "a model link")
        see(page.staticTexts["Flexi Dragon (multi-colour)"], "the model's page")
        tap(webLink("Download STL file"), "the page's download control")
        // The file goes to the hub's Library, the browser closes and Make opens the model's page.
        let title = see(el("modelPageTitle"), "Make opened on the model page with the model loaded", 60)
        XCTAssertTrue(title.label.localizedCaseInsensitiveContains("Flexi") || title.label.localizedCaseInsensitiveContains("Made_up"),
                      "it is the downloaded model: \(title.label)")
        XCTAssertFalse(page.exists, "the browser closed")
        eventually(20, "the model is in the hub's Library") {
            ((((self.hubGet("/v1/library") as? [String: Any])?["items"] as? [Any]) ?? []).count) > before
        }
        shot("browser-download-model-page"); dump("browser-download-model-page")
        // Several printers: the model page asks which one (its printer step).
        XCTAssertTrue(text("printer").exists, "the page has its printer step")
        Thread.sleep(forTimeInterval: 3)
        assertNoSlicerRan(since: mark, "when the browser handed the model to Make")
        covers("user.make.send-to-make")
    }

    func testBrowserZipListsItsModelsAndSaveACopyIsOffered() {
        let mark = spawnedCount()
        openBrowser()
        tap(webLink("Flexi Dragon (multi-colour)"), "a model link")
        see(page.staticTexts["Flexi Dragon (multi-colour)"], "the model's page")
        tap(webLink("Download all model files (zip)"), "the zip download")
        let first = see(el("siteZipChoice"), "a zip with two models offers them as a list", 45)
        XCTAssertEqual(app.buttons.matching(identifier: "siteZipChoice").count, 2, "one row per model in the zip")
        shot("browser-zip"); dump("browser-zip")
        first.tap()
        see(el("siteStatus"), "adding a model from the zip is said", 30)
        eventually(30, "the chosen model reached the Library") {
            // The Library names it by the page's title; the file inside the zip is in its path.
            let items = (((self.hubGet("/v1/library") as? [String: Any])?["items"] as? [[String: Any]]) ?? [])
            return items.contains { (($0["path"] as? String) ?? "").lowercased().contains("cube_") }
        }
        // The list stays so another can follow, and a copy can be saved elsewhere.
        let save = see(el("siteSaveCopy"), "Save a copy is offered for the held file", 20)
        save.tap()
        let item = app.buttons["Save to Files, iCloud Drive or Google Drive"].firstMatch
        see(item.waitForExistence(timeout: 5) ? item : text("Save to Files"), "the save menu offers Save to Files", 10)
        shot("browser-save-copy")
        app.swipeDown()
        assertNoSlicerRan(since: mark)
        covers("ios.site.web")
    }
}

private extension XCUIElement {
    /// Empty a text field by selecting nothing clever: one delete per character.
    func clearText() {
        guard let s = value as? String, !s.isEmpty else { return }
        typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: s.count))
    }
}
