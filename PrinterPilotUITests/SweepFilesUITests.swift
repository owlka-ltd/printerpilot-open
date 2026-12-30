import XCTest

/// UX SWEEP, Files: the printer's own Files sheet, File details, the PrinterPilot folder list and its file sheet, the Save
/// sheet and the Mac file browser. See SweepSupport.swift and SweepPrintersUITests.swift (the worked example).
///
/// THE MADE-UP WORKSHOP (tools/workshop): Library/folder files Borealis_dragon.3mf, Corkscrew_tree.3mf, Dragon_egg_hinged.3mf and
/// three G-code files; the SV08 Max (printing) holds four G-code files, the Voron (idle) holds Voron_cube_ABS.gcode (it printed
/// yesterday) and a G-code sliced for another printer. Nothing here touches a real printer.
///
/// THIS CLASS RUNS NO SLICE. The one row that needs a file the app has produced (`ios.files.save`) gets it from "Prepare or
/// change this file", which CONVERTS the 3MF and stops ("Prepared, not sliced": engine.py `do_slice` false); Slice is never tapped.
///
/// SOME TESTS ADD FILES to the workshop's own temp folders (`Workshop.dir/hub/folder`, `/hub/home`), so the list and the Mac file
/// browser have something to sort, search and open. They are removed again in tearDown (and the next test's reset reseeds anyway).
final class SweepFilesUITests: SweepCase {
    static let recentFolder = "user.make.recent-folder"
    static let namesFirst = "user.ui.printer-names-version-first"
    static let list = "ios.files.folder.list"
    static let actions = "ios.files.folder.actions"
    static let file = "ios.files.file"
    static let detail = "ios.files.detail"
    static let recent = "ios.files.recent"
    static let save = "ios.files.save"
    static let browse = "ios.macfiles.browse"
    static let rows = [recentFolder, namesFirst, list, actions, file, detail, recent, save, browse]

    // MARK: Workshop helpers

    private var hubFolder: String { Workshop.dir + "/hub/folder" }
    private var hubHome: String { Workshop.dir + "/hub/home" }
    private var hubTrash: String { Workshop.dir + "/hub/trash" }
    private var created: [String] = []
    private var lockedDirs: [String] = []

    override func tearDownWithError() throws {
        for d in lockedDirs { try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: d) }
        for p in created { try? FileManager.default.removeItem(atPath: p) }
        try super.tearDownWithError()
    }

    /// GET on the hub, read-only: the truth the screen is compared with.
    private func hubJSON(_ path: String) -> Any? {
        guard let url = URL(string: "http://\(Workshop.hubAddress)\(path)") else { return nil }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 20
        let sem = DispatchSemaphore(value: 0)
        var out: Any?
        URLSession.shared.dataTask(with: req) { d, _, _ in
            out = d.flatMap { try? JSONSerialization.jsonObject(with: $0) }; sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    /// Put a file (a copy of a seeded 3MF) into one of the workshop's folders, `days` old.
    @discardableResult
    private func put(_ dir: String, _ name: String, copying src: String = "Dragon_egg_hinged.3mf", days: Double = 0, bytes: Data? = nil) -> String {
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let path = dir + "/" + name
        let data = bytes ?? (FileManager.default.contents(atPath: hubFolder + "/" + src) ?? Data("x".utf8))
        FileManager.default.createFile(atPath: path, contents: data)
        try? FileManager.default.setAttributes([.modificationDate: Date().addingTimeInterval(-days * 86400)], ofItemAtPath: path)
        created.append(path)
        return path
    }

    private func exists(_ path: String) -> Bool { FileManager.default.fileExists(atPath: path) }
    private func printerDir(_ id: String) -> String { Workshop.dir + "/printers/\(id)/gcodes" }

    private func byName(_ a: String, _ b: String) -> Bool { a.localizedStandardCompare(b) == .orderedAscending }

    // MARK: Screen helpers

    private func homeEntry(_ id: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier == %@ OR identifier BEGINSWITH %@",
                                                             "printerCard-\(id)", "actionCard-\(id)|")).firstMatch
    }

    /// Printers tab, the printer's page, "Files on this printer": the Files sheet.
    private func openFiles(_ id: String) {
        launch()
        tab("Printers")
        let card = homeEntry(id)
        see(card, "\(id) is on the Printers tab",15)
        tap(card, "the \(id) card")
        see(el("printerPageBack"), "the printer's page opened")
        tap(el("openFiles"), "Files on this printer")
        see(app.navigationBars["Files"], "the Files sheet opened", 20)
    }

    /// The Make tab with the "Open something that exists" options and the PrinterPilot folder list under it.
    private func openFolder() {
        launch()
        tab("Make")
        if !el("makeSource-prepare").waitForExistence(timeout: 5) {
            let door = el("makeDoor-open").exists ? el("makeDoor-open") : el("makeFromAFile")
            tap(door, "the way into the PrinterPilot folder (Open something that exists / From a file)",15)
        }
        see(el("folderCount"), "the PrinterPilot folder list is under the door", 30)
    }

    /// The same door, then "Browse somewhere else": the Mac file browser at its list of places.
    private func openMacBrowser() {
        launch()
        tab("Make")
        if !el("makeSource-prepare").waitForExistence(timeout: 5) {
            let door = el("makeDoor-open").exists ? el("makeDoor-open") : el("makeFromAFile")
            tap(door, "the way into Open something that exists",15)
        }
        tap(el("makeSource-prepare"), "Browse somewhere else", 30)
        see(el("place-printerpilot"), "the browser lists the PrinterPilot folder as a place", 30)
    }

    /// Names in the order they sit on screen, top to bottom.
    private func screenOrder(_ names: [String], prefix: String) -> [String] {
        names.compactMap { n -> (String, CGFloat)? in
            let e = el(prefix + n)
            return e.exists ? (n, e.frame.minY) : nil
        }.sorted { $0.1 < $1.1 }.map { $0.0 }
    }

    /// A menu choice, whatever type the menu exposes it as (Picker rows are not always `Button`s).
    private func choose(_ label: String) {
        let items = app.menuItems.matching(NSPredicate(format: "label ==[c] %@", label)).firstMatch
        if items.waitForExistence(timeout: 3) { items.tap(); return }
        let all = app.descendants(matching: .any).matching(NSPredicate(format: "label ==[c] %@", label)).allElementsBoundByIndex
        guard let e = all.last(where: { $0.exists && $0.isHittable }) ?? all.last else { XCTFail("no menu choice '\(label)'"); return }
        e.tap()
    }

    /// Tap a control that sits inside a row's own Button: by its position, so the tap cannot be sent to another control of the row.
    private func tapAt(_ e: XCUIElement, _ why: String) {
        bringToMiddle(e, why)
        let f = e.frame
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY)).tap()
    }

    /// Swipe until the element's top part sits in the middle of the screen, clear of the tab bar, then let the scroll settle.
    private func bringToMiddle(_ e: XCUIElement, _ why: String) {
        see(e, why, 15)
        let screen = app.windows.firstMatch.frame
        for _ in 0..<25 {
            let y = e.frame.minY
            if y > screen.minY + 160 && y < screen.maxY - 330 { break }
            // BY THE DISTANCE LEFT, not a whole swipe: with tall rows a swipe carried the row from below the middle to above it
            // and back again, until the tries ran out.
            let by = max(-300, min(300, (screen.midY - 80) - y)), mid = app.coordinate(withNormalizedOffset: CGVector(dx: 0.03, dy: 0.5))
            mid.press(forDuration: 0.05, thenDragTo: mid.withOffset(CGVector(dx: 0, dy: by)), withVelocity: 600, thenHoldForDuration: 0.2)
            Thread.sleep(forTimeInterval: 0.6)
        }
        Thread.sleep(forTimeInterval: 1)
        if !(e.frame.minY > screen.minY + 100 && e.frame.minY < screen.maxY - 150) { shot("not-scrolled"); dump("not-scrolled") }
        XCTAssertTrue(e.frame.minY > screen.minY + 100 && e.frame.minY < screen.maxY - 150,
                      "\(why): could not scroll it into the middle of the screen (its top is at \(e.frame.minY) of \(screen.maxY))")
    }
    /// Tap a whole row by a point on its NAME line. XCUITest's own tap uses the row's activation point, which lands on the first
    /// control inside the row (the picture, now inert) or on a tools button in the middle of a folder row.
    private func tapRow(_ e: XCUIElement, _ why: String) {
        bringToMiddle(e, why)
        let f = e.frame
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.minX + f.width * 0.4, dy: f.minY + min(26, f.height / 2))).tap()
    }
    private func pressRow(_ e: XCUIElement) {
        bringToMiddle(e, "the row is listed")
        let f = e.frame
        let at = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.minX + f.width * 0.4, dy: f.minY + min(26, f.height / 2)))
        at.press(forDuration: 1.2)
        // On a busy computer the press can arrive as a tap, which opens the file instead: close it and press once more.
        if app.navigationBars["File"].waitForExistence(timeout: 2) {
            app.navigationBars["File"].buttons["Done"].tap()
            _ = gone(app.navigationBars["File"], 10)
            at.press(forDuration: 1.6)
        }
    }
    /// The biggest picture on screen: the hero picture of a detail sheet, not the 40 pt row picture in the list behind it.
    private func bigPicture() -> XCUIElement {
        let all = app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex.filter { $0.exists }
        return all.max { $0.frame.width < $1.frame.width } ?? el("filePicture")
    }

    /// A long-press menu's item, tapped where it is. The shared `tap` scrolls a control that sits low on the screen up into
    /// the middle first, and a swipe that starts on an open menu SELECTS the item under the finger: "Move to Trash" sat low,
    /// the swipe chose it, the confirmation came up, and the next look-up found and tapped the CONFIRMATION's "Move to
    /// Trash", so the file went without the test ever seeing the question. A menu never scrolls; tap it in place.
    private func menuTap(_ label: String) {
        let b = button(label)
        see(b, "the menu offers \(label)", 8)
        // Once the menu has finished opening; then by its position, as XCUITest sometimes calls a menu item that is on screen
        // "not hittable".
        _ = XCTWaiter.wait(for: [expectation(for: NSPredicate(format: "hittable == true"), evaluatedWith: b)], timeout: 3)
        let f = b.frame, screen = app.windows.firstMatch.frame
        XCTAssertTrue(screen.contains(CGPoint(x: f.midX, y: f.midY)), "the menu's \(label) is on screen: \(f)")
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY)).tap()
    }

    /// Tap something already on screen in a sheet, WITHOUT scrolling first. `tapAt` swipes the screen until the element's top
    /// is 160 pt down; a detail sheet's hero picture sits at about 158 pt, so it swiped DOWN, which closed the sheet, and the
    /// tap then landed on whatever row of the list was under that point (the Voron's coaster opened instead). If the sheet
    /// has been scrolled (opening the print history does), the picture is brought back down with SHORT drags that stop as
    /// soon as its top is clear of the sheet's title bar: a short drag on scrolled content scrolls it, and the loop never
    /// drags once the content is at its top, which is the drag that would close the sheet.
    private func tapInPlace(_ e: XCUIElement, _ why: String) {
        see(e, why, 15)
        for _ in 0..<8 where e.frame.minY < 130 {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45))
                .press(forDuration: 0.05, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.7)))
            Thread.sleep(forTimeInterval: 0.8)
        }
        XCTAssertGreaterThanOrEqual(e.frame.minY, 130, "\(why) is clear of the sheet's title bar")
        XCTAssertTrue(e.isHittable, "\(why) is on screen to be tapped")
        let f = e.frame
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY)).tap()
    }

    /// "Keep it" on a confirmation. On iOS 26 a confirmation dialog on the iPhone is a popover anchored to the button that
    /// opened it, and the system leaves its Cancel-role button ("Keep it") OFF the popover: tapping anywhere outside it is how
    /// you back out (as ForgetMacUITests and CadStepsUITests already do). The run failed looking for a "Keep it" that the OS no
    /// longer draws. If an OS does draw it, it is tapped; either way the question must be gone afterwards.
    private func keepIt(_ question: XCUIElement) {
        let keep = app.buttons.matching(NSPredicate(format: "label ==[c] %@", "Keep it")).allElementsBoundByIndex.last
        if let keep, keep.exists, keep.isHittable { keep.tap() } else {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.97)).tap()
        }
        XCTAssertTrue(gone(question, 10), "backing out of the question closes it")
    }

    /// The answer on a confirmation popover, tapped where it is. Its label can also be on the button that opened it (`opener`,
    /// an identifier), so the answer is the match that is NOT that button, waited for (their order in the tree is not fixed:
    /// "the last match" was the opener). The shared `tap` would scroll first, which dismissed the popover.
    private func confirm(_ label: String, opener: String? = nil) {
        let all = app.buttons.matching(NSPredicate(format: "label ==[c] %@", label))
        func answer() -> XCUIElement? {
            all.allElementsBoundByIndex.first { $0.exists && $0.identifier != (opener ?? "\u{0}") }
        }
        XCTAssertTrue(eventually(10, "the question offers \(label)") { answer() != nil })
        guard let b = answer() else { return }
        // By its position: XCUITest can call a button on an iOS 26 confirmation popover "not hittable" though it is on screen
        // and takes a finger.
        let f = b.frame, screen = app.windows.firstMatch.frame
        XCTAssertTrue(screen.contains(CGPoint(x: f.midX, y: f.midY)), "the question's \(label) is on screen: \(f)")
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY)).tap()
    }

    /// Close whatever sheet is on top: its own Done/Close if given, else drag the sheet down.
    private func closeSheet(_ ids: [String] = []) {
        for id in ids where el(id).exists && el(id).isHittable { el(id).tap(); return }
        let top = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.1))
        top.press(forDuration: 0.05, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.97)))
    }

    private func pullToRefresh() {
        let w = app.windows.firstMatch
        w.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.25))
            .press(forDuration: 0.1, thenDragTo: w.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.85)))
    }

    private func bedTargets(_ cmds: [[String: Any]]) -> [Double] {
        var out: [Double] = []
        for c in cmds {
            guard let line = c["line"] as? String else { continue }
            let u = line.uppercased()
            if u.hasPrefix("M140") || u.hasPrefix("M190"),
               let r = u.range(of: #"S(\d+(\.\d+)?)"#, options: .regularExpression), let v = Double(u[r].dropFirst()) { out.append(v) }
            if u.contains("HEATER_BED"), let r = u.range(of: #"TARGET=(\d+(\.\d+)?)"#, options: .regularExpression),
               let v = Double(u[r].dropFirst(7)) { out.append(v) }
        }
        return out
    }

    private func starts(_ cmds: [[String: Any]]) -> [[String: Any]] {
        cmds.filter { let d = "\($0)".uppercased(); return d.contains("PRINT/START") || d.contains("SDCARD_PRINT_FILE") }
    }

    // MARK: ios.files.folder.list  (the printer's own Files sheet: open, search, sort, refresh, look)

    func testPrinterFilesListSearchSortRefreshAndLook() {
        let id = "sv08-max"
        let hubFiles = (hubJSON("/v1/printers/\(id)/files") as? [[String: Any]]) ?? []
        XCTAssertEqual(hubFiles.count, 4, "the workshop's SV08 Max holds four files")
        let names = hubFiles.compactMap { $0["name"] as? String }
        openFiles(id)
        for n in names { see(el("file-\(n)"), "\(n) is listed", 30) }
        shot("list"); dump("list")

        // Every row has its picture (the model's, from the hub), and says the name from its FIRST characters.
        let newt = "Spring_newt_print_in_place_SV08Max.gcode"
        for n in names {
            let row = el("file-\(n)")
            let pic = row.descendants(matching: .any).matching(identifier: "filePicture").firstMatch
            XCTAssertTrue(pic.exists, "\(n) has a picture tile")
            eventually(20, "\(n)'s picture arrived") { pic.label == "Picture of the model" }
        }
        // look: the hub's note on a row (verdict), a name that starts with its leading words, size and date.
        let verdict = el("fileVerdict-\(newt)")
        see(verdict, "the hub's note is on the Spring newt row")
        XCTAssertTrue(verdict.label.contains("Takes about"), "the note reads as the hub said it: \(verdict.label)")
        let nameEl = app.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@", "Spring newt print in place")).firstMatch
        XCTAssertTrue(nameEl.exists, "the row's name starts with its leading words, not a squeezed fragment")
        XCTAssertGreaterThan(nameEl.frame.width, 120, "the name has room (is not squeezed to a few characters)")
        XCTAssertTrue(el("file-\(newt)").label.range(of: #"\d+(\.\d+)? ?[KM]B"#, options: .regularExpression) != nil
                      || text("KB").exists, "the row shows the file's size")
        covers("user.ui.printer-names-version-first")

        // sort: every order, against the hub's own data.
        func expected(_ sort: String) -> [String] {
            let rows = hubFiles.map { (n: $0["name"] as! String, m: $0["modified"] as? String ?? "", s: $0["size"] as? Int ?? 0) }
            switch sort {
            case "Newest first": return rows.sorted { $0.m > $1.m }.map(\.n)
            case "Oldest first": return rows.sorted { $0.m < $1.m }.map(\.n)
            case "Name": return rows.sorted { $0.n.localizedCaseInsensitiveCompare($1.n) == .orderedAscending }.map(\.n)
            default: return rows.sorted { $0.s > $1.s }.map(\.n)
            }
        }
        // ON PAPER, from tools/workshop/world.py and FilesView.swift's `FilesModel.visible` (newest/oldest: modified, newest first or
        // last; Name: localizedCaseInsensitiveCompare; Largest: size, descending). Files are written i=0.. with mtime now-(i+1)*1.5 days:
        //   Borealis dragon 1.5 d, Spring newt 3 d, Slinky slipper 4.5 d, Calibration cube 6 d;  sizes 84.6K > 39.4K > 29.7K > 29.5K.
        //   Newest first  = dragon, newt, slipper, cube
        //   Oldest first  = cube, slipper, newt, dragon
        //   Name          = Borealis, Calibration, Slinky, Spring = dragon, cube, slipper, newt
        //   Largest first = dragon, slipper, newt, cube
        // All four orders differ. The test drives all four controls (Name, Largest, Oldest after the default Newest).
        // (Each tap on this sheet's sort menu waited 60 s for the app to go idle, so fewer taps also keeps the test short.)
        let order: [String: [String]] = [
            "Newest first": ["Borealis_dragon_SV08Max_0.2mm.gcode", "Spring_newt_print_in_place_SV08Max.gcode",
                             "Slinky_slipper_v2_SV08Max.gcode", "Calibration_cube_SV08Max.gcode"],
            "Oldest first": ["Calibration_cube_SV08Max.gcode", "Slinky_slipper_v2_SV08Max.gcode",
                             "Spring_newt_print_in_place_SV08Max.gcode", "Borealis_dragon_SV08Max_0.2mm.gcode"],
            "Largest first": ["Borealis_dragon_SV08Max_0.2mm.gcode", "Slinky_slipper_v2_SV08Max.gcode",
                              "Spring_newt_print_in_place_SV08Max.gcode", "Calibration_cube_SV08Max.gcode"],
            "Name": ["Borealis_dragon_SV08Max_0.2mm.gcode", "Calibration_cube_SV08Max.gcode",
                     "Slinky_slipper_v2_SV08Max.gcode", "Spring_newt_print_in_place_SV08Max.gcode"],
        ]
        XCTAssertEqual(order["Newest first"], expected("Newest first"), "the hand-worked order agrees with the hub's data")
        XCTAssertEqual(order["Oldest first"], expected("Oldest first"))
        XCTAssertEqual(order["Name"], expected("Name"))
        XCTAssertEqual(order["Largest first"], expected("Largest first"))
        XCTAssertEqual(Set(order.values).count, 4)
        eventually(10, "the list opens Newest first: \(order["Newest first"]!), screen: \(self.screenOrder(names, prefix: "file-"))") {
            self.screenOrder(names, prefix: "file-") == order["Newest first"]!
        }
        // Name first (from Newest first), then Largest, then Oldest: each one visibly changes the order.
        for (sort, want) in [("Name", order["Name"]!), ("Largest first", order["Largest first"]!), ("Oldest first", order["Oldest first"]!)] {
            tap(button("Sort files"), "the sort menu")
            choose(sort)
            eventually(10, "\(sort) order \(want), screen: \(self.screenOrder(names, prefix: "file-"))") {
                self.screenOrder(names, prefix: "file-") == want
            }
            shot("sort-\(sort.replacingOccurrences(of: " ", with: "-"))")
        }

        // refresh: a file that appears on the printer shows up after a pull-down (and not before).
        let probe = "Refresh_probe_SV08Max.gcode"
        XCTAssertFalse(el("file-\(probe)").exists)
        let src = printerDir(id) + "/Calibration_cube_SV08Max.gcode"
        let dst = printerDir(id) + "/" + probe
        try? FileManager.default.copyItem(atPath: src, toPath: dst)
        created.append(dst)
        pullToRefresh()
        see(el("file-\(probe)"), "pulling down reloads the printer's files", 15)
        shot("refreshed")

        // a row opens File details (the picture on it does too: the row wins); Done closes it.
        let pic = el("file-\(newt)").descendants(matching: .any).matching(identifier: "filePicture").firstMatch
        tapAt(pic, "the picture on the newt row")
        see(app.navigationBars["File details"], "tapping the picture opened the file's details, not a viewer", 20)
        shot("detail-from-picture")
        tap(button("Done"), "Done on File details")
        XCTAssertTrue(gone(app.navigationBars["File details"]), "Done closes File details")
        tapRow(el("file-\(newt)"), "the newt row")
        see(app.navigationBars["File details"], "the row opens File details")
        tap(button("Done"), "Done")

        // search: filters as you type, and clearing brings the rest back.
        let field = app.searchFields.firstMatch
        tap(field, "the search field")
        field.typeText("newt")
        XCTAssertTrue(gone(el("file-Borealis_dragon_SV08Max_0.2mm.gcode")), "searching 'newt' hides the dragon")
        XCTAssertTrue(el("file-\(newt)").exists, "and keeps the newt")
        shot("search")
        if app.buttons["Clear text"].exists { app.buttons["Clear text"].tap() } else { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 6)) }
        see(el("file-Borealis_dragon_SV08Max_0.2mm.gcode"), "clearing the search brings the dragon back")
        // End the search: while it is open the bar, and its X, are hidden. A round "close" beside the field, or Cancel before iOS 26.
        let endSearch = app.buttons.matching(NSPredicate(format: "label == 'close' OR label == 'Cancel'")).firstMatch
        if endSearch.exists { endSearch.tap() }

        // close (X). By its bar: the search field has a "Close" of its own, which a search by name alone found first.
        tap(app.navigationBars["Files"].buttons["Close"], "the X at top left")
        XCTAssertTrue(gone(app.navigationBars["Files"]), "the X closes the Files sheet")
        see(el("printerPageBack"), "back on the printer's page")
        // NOT exercised here: a file's best-pick pill (no workshop file is the best pick) and the "Can't load files" card (the
        // only printer with no file list, the offline Prusa, offers no Files row).
        covers("ios.files.folder.list")
    }

    // MARK: ios.files.detail  (File details on a printing printer: facts, history, 3D, picture, no delete of the running file)

    func testFileDetailsShowFactsHistoryAndTheModel() {
        openFiles("sv08-max")
        let dragon = "Borealis_dragon_SV08Max_0.2mm.gcode"
        tapRow(el("file-\(dragon)"), "the dragon row")
        see(app.navigationBars["File details"], "File details opened")
        // facts from the printer's own metadata (made up in world.py: Orca, 0.2 mm, 310 layers, 14.2 h)
        for k in ["Size", "Modified", "Est. time", "Filament", "Layer height", "Object height", "Slicer"] {
            see(text(k), "File details shows \(k)",15)
        }
        XCTAssertTrue(text("OrcaSlicer").exists, "the slicer is named")
        XCTAssertTrue(text("0.20 mm").exists, "the layer height is the file's")
        XCTAssertTrue(text("14h").exists || text("14 h").exists, "the estimated time is the file's")
        shot("detail"); dump("detail")
        // the file being printed cannot be deleted from here
        XCTAssertFalse(el("deleteThisFile").exists, "Delete is not offered for the file that is printing")
        // history: this file was printed and cancelled three days ago; the newest print starts open and toggles
        let run = starting("fileRun-")
        see(run, "the file's print history card",15)
        XCTAssertEqual(run.value as? String, "expanded", "the newest print starts open")
        run.tap()
        XCTAssertTrue(eventually(5, "the card collapsed") { (self.starting("fileRun-").value as? String) == "collapsed" })
        shot("history-collapsed")
        starting("fileRun-").tap()
        XCTAssertTrue(eventually(5, "the card expanded again") { (self.starting("fileRun-").value as? String) == "expanded" })
        shot("history-expanded")
        XCTAssertFalse(el("fileHistoryEmpty").exists, "a file with a recorded print has no 'nothing recorded' line")

        // 3D view: the Library has the model this G-code was made from (name match), so both the button and the picture open the viewer
        tap(el("fileSeeModel"), "3D view")
        see(el("modelViewer"), "the 3D viewer opened on the model", 30)
        shot("viewer-from-button")
        closeSheet(["viewerDone"])
        XCTAssertTrue(gone(el("modelViewer"), 10), "the viewer closed")
        tapInPlace(bigPicture(), "the large picture")
        see(el("modelViewer"), "the picture opens the 3D viewer when the model is known", 30)
        shot("viewer-from-picture")
        closeSheet(["viewerDone"])
        XCTAssertTrue(gone(el("modelViewer"), 10))

        // the tools row on the file (what they do is proved with the Viewer file-tools rows)
        XCTAssertTrue(el("fileToolsSlicer").exists || el("fileToolsCad").exists || el("fileTools").exists || el("fileToolsSlicedWith").exists,
                      "the file's slicer/CAD tools are offered on File details")

        tap(button("Done"), "Done")
        XCTAssertTrue(gone(app.navigationBars["File details"]), "Done closes File details")
        // (history controls inside an expanded run are the ios.jobdetail rows; sampled by expanding it, not exercised)
    }

    func testFileDetailsWithoutAModelAndWithNoHistory() {
        openFiles("voron-bench")
        let newt = "Spring_newt_print_in_place_SV08Max.gcode"
        let cube = "Voron_cube_ABS.gcode"
        tapRow(el("file-\(newt)"), "the newt row on the Voron")
        see(app.navigationBars["File details"], "File details opened")
        // never printed on this printer: it says so
        see(el("fileHistoryEmpty"), "'Nothing recorded' when the hub has no print of this file", 30)
        XCTAssertFalse(el("fileSeeModel").exists, "no 3D view when no model is known")
        XCTAssertTrue(el("deleteThisFile").exists, "an idle printer's file can be deleted from here")
        shot("detail-no-history")
        // the picture opens full screen when there is no model to show
        tapInPlace(bigPicture(), "the picture")
        see(el("pictureViewer"), "the picture opened full screen", 20)
        shot("picture-full-screen")
        closeSheet(["pictureViewerClose"])
        XCTAssertTrue(gone(el("pictureViewer"), 15), "the full-screen picture closed")
        tap(button("Done"), "Done")
        // a file that was printed shows its run
        tapRow(el("file-\(cube)"), "the Voron cube row")
        see(starting("fileRun-"), "the cube's recorded print is listed", 30)
        XCTAssertFalse(el("fileHistoryEmpty").exists)
        shot("detail-with-history")
        tap(button("Done"), "Done")
    }

    // MARK: ios.files.recent  (Re-print asks, then sends once, on an idle printer)

    func testReprintAsksThenSendsOnce() {
        let id = "voron-bench"
        XCTAssertNotEqual(Workshop.printState(id), "printing", "the bench Voron starts idle")
        openFiles(id)
        let reprint = starting("reprint-")
        see(reprint, "a recent print offers Re-print",15)
        shot("recent"); dump("recent")
        var m = Workshop.mark()
        tap(reprint, "Re-print")
        let alert = app.alerts["Print again?"]
        see(alert, "Re-print asks first")
        XCTAssertTrue(alert.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "Voron_cube_ABS.gcode")).firstMatch.exists,
                      "the question names the file")
        shot("reprint-confirm")
        alert.buttons["Cancel"].tap()
        XCTAssertTrue(gone(alert), "Cancel closes it")
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(starts(Workshop.commands(since: m, printer: id)).count, 0, "Cancel sent nothing")
        XCTAssertNotEqual(Workshop.printState(id), "printing", "and the printer is still idle")

        m = Workshop.mark()
        tap(starting("reprint-"), "Re-print again")
        see(app.alerts["Print again?"], "it asks again")
        app.alerts["Print again?"].buttons["Print"].tap()
        see(el("filesBanner"), "the result banner says what happened (it clears itself after a few seconds)", 10)
        shot("reprint-banner")
        let started = eventually(20, "the printer itself started printing") { Workshop.printState(id) == "printing" }
        if !started { shot("not-started"); dump("not-started"); return }
        Thread.sleep(forTimeInterval: 3)
        let cmds = Workshop.commands(since: m, printer: id)
        XCTAssertEqual(starts(cmds).count, 1, "it was sent exactly once: \(cmds)")
        XCTAssertTrue("\(starts(cmds))".contains("Voron_cube_ABS.gcode"), "and it is the file that was asked for")
        let bed = (Workshop.state(id)["heater_bed"] as? [String: Any])?["target"] as? Double ?? 0
        XCTAssertGreaterThanOrEqual(bed, 50, "the bed target is never under 50 C (it is \(bed))")
        XCTAssertTrue(bedTargets(cmds).allSatisfy { $0 == 0 || $0 >= 50 }, "no command set a bed target under 50 C: \(bedTargets(cmds))")
        shot("reprint-sent")
        covers("ios.files.recent")
    }

    // MARK: ios.files.detail  (Print this file, Add to a queue, Delete)

    func testPrintQueueAndDeleteFromFileDetails() {
        let id = "voron-bench"
        let newt = "Spring_newt_print_in_place_SV08Max.gcode"
        let cube = "Voron_cube_ABS.gcode"
        openFiles(id)

        // Delete: asks, Keep it does nothing, Delete sends it and the list reloads. Checked on the printer's own folder.
        tapRow(el("file-\(newt)"), "the newt row")
        see(app.navigationBars["File details"], "File details opened")
        var m = Workshop.mark()
        tap(el("deleteThisFile"), "Delete from the Voron")
        see(text("cannot be undone"), "Delete asks first")
        XCTAssertTrue(text(newt).exists, "and names the file")
        shot("delete-confirm")
        keepIt(text("cannot be undone"))
        Thread.sleep(forTimeInterval: 3)
        XCTAssertTrue(exists(printerDir(id) + "/" + newt), "Keep it left the file on the printer")
        XCTAssertTrue(app.navigationBars["File details"].exists, "and File details is still open")
        XCTAssertEqual(Workshop.commands(since: m, printer: id).count, 0, "Keep it sent nothing")
        tap(el("deleteThisFile"), "Delete again")
        confirm("Delete from Voron 2.4 (bench)", opener: "deleteThisFile")
        see(el("filesBanner"), "the result banner shows (it clears itself after a few seconds)", 10)
        eventually(20, "the printer itself deleted the file") { !self.exists(self.printerDir(id) + "/" + newt) }
        XCTAssertTrue(Workshop.commands(since: m, printer: id).contains { "\($0)".contains(newt) && "\($0)".contains("deleted") },
                      "the printer's log shows the delete of that file")
        XCTAssertTrue(gone(app.navigationBars["File details"]), "the sheet closed")
        XCTAssertTrue(gone(el("file-\(newt)"), 15), "and the list reloaded without it")
        shot("deleted")
        XCTAssertTrue(exists(printerDir(id) + "/" + cube), "the other file is untouched")

        // Add to a queue: only queues that feed THIS printer; picking one adds it. Nothing starts.
        tapRow(el("file-\(cube)"), "the cube row")
        see(app.navigationBars["File details"], "File details opened")
        let before = ((hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]])?.count ?? 0
        tap(el("addFileToQueue"), "Add to a queue")
        let own = starting("queuePick-")
        see(own, "the queue picker lists queues", 20)
        let queues = ((hubJSON("/v1/queue") as? [String: Any])?["queues"] as? [[String: Any]]) ?? []
        let feeding = queues.filter { ($0["all_printers"] as? Bool == true) || (($0["printers"] as? [String])?.contains(id) == true) }
        let feedingIds = Set(feeding.compactMap { $0["id"] as? String })
        let notFeeding = queues.filter { !feedingIds.contains($0["id"] as? String ?? "") }
        for q in notFeeding { XCTAssertFalse(el("queuePick-\(q["id"] as! String)").exists, "a queue for another printer is not offered: \(q["name"] ?? "")") }
        let own1 = feeding.first { ($0["printers"] as? [String]) == [id] }
        let pick = el("queuePick-\(own1?["id"] as? String ?? "?")")
        shot("queue-picker")
        m = Workshop.mark()
        tap(pick, "the Voron's own queue")
        // "Added to <queue>. It will not start by itself." shows for 0.7 s and the picker closes itself (QueuePickerSheet.add).
        // XCUITest waits about a second for the app to go idle after a tap, so the line had come and gone before the first
        // look. What it proved is checked instead: the hub holds the one new entry, and the picker then closed BY ITSELF (only
        // a success closes it; a failure stays open with `queuePickerProblem`).
        eventually(15, "the hub holds the new queue entry") {
            (((self.hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]])?.count ?? 0) == before + 1
        }
        let entries = ((hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]]) ?? []
        XCTAssertTrue(entries.contains { ($0["queue_id"] as? String) == (own1?["id"] as? String) && "\($0)".contains(cube) },
                      "it is on the Voron's queue")
        XCTAssertEqual(starts(Workshop.commands(since: m, printer: id)).count, 0, "adding to a queue started nothing")
        XCTAssertFalse(el("queuePickerProblem").exists, "the picker reported no problem")
        XCTAssertTrue(gone(pick, 15), "the picker closes itself once it has added the file")

        // Print this file: asks naming file and printer; Cancel does nothing; Print starts it and closes the sheet.
        if !el("printThisFile").exists || !el("printThisFile").isHittable { dump("after-queue") }
        tap(el("printThisFile"), "Print this file")
        let alert = app.alerts["Start print?"]
        see(alert, "Print this file asks first")
        XCTAssertTrue(alert.staticTexts.matching(NSPredicate(format: "label CONTAINS %@ AND label CONTAINS %@", cube, "Voron 2.4 (bench)")).firstMatch.exists,
                      "it names the file and the printer")
        shot("print-confirm")
        m = Workshop.mark()
        alert.buttons["Cancel"].tap()
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(starts(Workshop.commands(since: m, printer: id)).count, 0, "Cancel sent nothing")
        tap(el("printThisFile"), "Print this file again")
        see(app.alerts["Start print?"], "it asks again")
        app.alerts["Start print?"].buttons["Print"].tap()
        XCTAssertTrue(gone(app.navigationBars["File details"], 10), "Print closed File details")
        see(el("filesBanner"), "the result banner shows (it clears itself after a few seconds)", 10)
        eventually(30, "the printer itself started printing") { Workshop.printState(id) == "printing" }
        Thread.sleep(forTimeInterval: 3)
        let cmds = Workshop.commands(since: m, printer: id)
        XCTAssertEqual(starts(cmds).count, 1, "it was sent exactly once: \(cmds)")
        let bed = (Workshop.state(id)["heater_bed"] as? [String: Any])?["target"] as? Double ?? 0
        XCTAssertGreaterThanOrEqual(bed, 50, "the bed target is never under 50 C (it is \(bed))")
        shot("printed")
        covers("ios.files.detail")
    }

    // MARK: PrinterPilot folder list: user.make.recent-folder, folder.list (the folder half), names-version-first

    func testFolderListShowsEverythingSortsSearchesAndRefreshes() {
        // The seed's own files, counted before this test adds its own (main's seed grows: a hard 9 broke when it added two).
        // Three are added at the top of the folder and ONE in a sub-folder. The hub lists only the top (folder.py `files`: "a
        // flat list of work, not a file browser") and COUNTS sub-folders instead, so the list and header grow by three, and the
        // sub-folder is the "1 folder" note checked below. (This said `+ 4`, counting the sub-folder's file as listed.)
        let seeded = (((hubJSON("/v1/folder/files") as? [String: Any])?["items"] as? [[String: Any]]) ?? []).count
        let total = seeded + 3
        for (i, n) in ["Extra_cube_a.3mf", "Extra_cube_b.3mf", "Extra_cube_c.3mf"].enumerated() { put(hubFolder, n, days: Double(i + 1)) }
        put(hubFolder + "/Spare parts", "Spare_part.3mf")
        openFolder()
        // READ AFTER THE SCREEN HAS LOADED: the hub fills in "last printed" (from its print ledger) on the first read of the folder,
        // so a read before the app's own load saw no printed dates.
        let items = ((hubJSON("/v1/folder/files") as? [String: Any])?["items"] as? [[String: Any]]) ?? []
        XCTAssertEqual(items.count, total, "the folder lists the seed's \(seeded) files and the three this test added at its top")
        XCTAssertFalse(items.contains { ($0["name"] as? String) == "Spare_part.3mf" }, "the sub-folder's file is not listed as one of the folder's own")
        XCTAssertTrue(items.contains { $0["last_printed"] is String }, "the workshop's print history gives some files a last-printed date")
        let names = items.compactMap { $0["name"] as? String }
        // the header says the real count, never a window of 20
        XCTAssertTrue(eventually(20, "the header counts every file") { self.el("folderCount").label.contains("\(total) files in your PrinterPilot folder") },
                      "count header: \(el("folderCount").label)")
        for n in names { see(el("folderFile-\(n)"), "\(n) is listed", 20) }
        // the subfolder is mentioned, not listed
        see(el("folderSubfolderNote"), "the subfolder note", 10)
        XCTAssertTrue(el("folderSubfolderNote").label.contains("1 folder"), "it says there is one folder inside: \(el("folderSubfolderNote").label)")
        shot("folder"); dump("folder")

        // look: the hub's note on a G-code row and a picture on every row
        let u1 = "Newt_four_colour_U1_6h12m.gcode"
        scrollTo(el("folderVerdict-\(u1)"))
        XCTAssertTrue(el("folderVerdict-\(u1)").label.contains("Sliced for your Snapmaker U1"), "the verdict row: \(el("folderVerdict-\(u1)").label)")
        for n in names.prefix(3) {
            XCTAssertTrue(el("folderFile-\(n)").descendants(matching: .any).matching(identifier: "filePicture").firstMatch.exists, "\(n) has a picture tile")
        }

        // sort: by last printed and last opened and the rest, against the hub's own dates
        struct Item { let n: String; let modified, printed, opened: String?; let size: Int }
        let rows = items.map { Item(n: $0["name"] as! String, modified: $0["modified"] as? String, printed: $0["last_printed"] as? String,
                                    opened: $0["last_opened"] as? String, size: $0["size"] as? Int ?? 0) }
        func newestFirst(_ d: @escaping (Item) -> String?) -> [String] {
            rows.sorted { a, b in
                switch (d(a), d(b)) {
                case let (x?, y?): return x == y ? self.byName(a.n, b.n) : x > y
                case (nil, _?): return false
                case (_?, nil): return true
                case (nil, nil): return self.byName(a.n, b.n)
                }
            }.map(\.n)
        }
        let orders: [(String, [String])] = [
            ("Last printed", newestFirst { $0.printed }), ("Last opened", newestFirst { $0.opened }),
            ("Last changed", newestFirst { $0.modified }), ("Name", rows.map(\.n).sorted(by: byName)),
            ("Largest first", rows.sorted { $0.size == $1.size ? self.byName($0.n, $1.n) : $0.size > $1.size }.map(\.n)),
        ]
        var seen = Set<[String]>()
        for (label, want) in orders {
            tap(el("folderSort"), "the folder's sort menu")
            choose(label)
            eventually(10, "the folder is in '\(label)' order: \(want), but the screen shows \(self.screenOrder(names, prefix: "folderFile-"))") { self.screenOrder(names, prefix: "folderFile-") == want }
            seen.insert(want)
            shot("sort-\(label.replacingOccurrences(of: " ", with: "-"))")
        }
        XCTAssertGreaterThanOrEqual(seen.count, 3, "the sorts really give different orders (the check can fail)")
        // under "Last printed" each row says when it was printed, in words
        tap(el("folderSort"), "sort"); choose("Last printed")
        XCTAssertTrue(text("Not printed yet").exists, "an unprinted file says 'Not printed yet', not a dash")
        covers("user.make.recent-folder")

        // search (shown because the folder is long): filters, says when nothing matches, X clears it
        let search = el("folderSearch")
        tap(search, "the search box")
        search.typeText("Extra")
        XCTAssertTrue(gone(el("folderFile-\(u1)")), "searching 'Extra' hides the newt")
        XCTAssertTrue(el("folderFile-Extra_cube_a.3mf").exists)
        shot("folder-search")
        search.typeText("zzz")
        see(el("folderEmpty"), "no match says so", 10)
        XCTAssertTrue(el("folderEmpty").label.contains("matches"), el("folderEmpty").label)
        shot("folder-search-none")
        tap(button("Clear the search"), "the X in the search box")
        see(el("folderFile-\(u1)"), "clearing the search brings everything back")
        XCTAssertFalse(el("folderEmpty").exists)

        // refresh: a file added on the Mac shows after a pull-down
        let late = "Late_arrival.3mf"
        put(hubFolder, late)
        XCTAssertFalse(el("folderFile-\(late)").exists)
        app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast)      // to the top of Make
        pullToRefresh()
        see(el("folderFile-\(late)"), "pulling down reloads the folder",15)
        shot("folder-refreshed")
        covers("ios.files.folder.list")
    }

    func testALongFileNameKeepsItsLeadingCharactersAfterARename() {
        openFolder()
        let old = "Borealis_dragon.3mf"
        let stem = "Borealis_dragon_v2.3_final_with_supports_and_extra_long_descriptive_suffix_for_the_charity_fair_batch_2026"
        let new = stem + ".3mf"
        let row = el("folderFile-\(old)")
        see(row, "the row is listed", 15)
        scrollTo(row)
        pressRow(row)
        menuTap("Rename")
        let field = el("renameField")
        see(field, "the rename sheet opened")
        shot("rename-sheet")
        // the ending is not in the field
        XCTAssertFalse((field.value as? String ?? "").hasSuffix(".3mf"), "the file's ending is kept out of the field")
        field.tap()
        let have = (field.value as? String ?? "").count
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: have + 2))
        field.typeText(stem)
        tap(el("renameSave"), "Save")
        eventually(30, "the Mac renamed the file") { self.exists(self.hubFolder + "/" + new) && !self.exists(self.hubFolder + "/" + old) }
        if app.alerts["Done"].waitForExistence(timeout: 3) { shot("rename-done-alert"); app.alerts["Done"].buttons["OK"].tap() }
        let renamed = el("folderFile-\(new)")
        see(renamed, "the row carries the new name", 20)
        scrollTo(renamed)
        // the leading characters of the name are what the row shows: the title starts "Borealis dragon v2.3 final"
        let title = app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH %@", "Borealis dragon v2.3 final")).firstMatch
        XCTAssertTrue(title.exists, "a long name keeps its leading words (the version prefix is not cut away)")
        shot("long-name")
        // NOT SQUEEZED: the name takes the WHOLE column between the row's picture and its 3D/Layers buttons, and nothing (the
        // pills) sits beside it. PilotFolderView's row puts the pills UNDER the name for exactly this. (This was a fixed "wider
        // than 150 pt", which the row has never been on the sweep's iPhone 17 Pro since the test was written: the column there
        // is about 137 pt, the same for every row, so the number measured the phone, not the name.)
        let pic = renamed.descendants(matching: .any).matching(identifier: "filePicture").firstMatch
        let see3D = el("folderSeeModel-\(new)")
        XCTAssertTrue(pic.exists && see3D.exists, "the renamed row has its picture and its 3D view button")
        let column = see3D.frame.minX - pic.frame.maxX
        // The row's three 12 pt gaps (picture | name | spacer | buttons) are the only room the name does not get.
        XCTAssertGreaterThanOrEqual(title.frame.width, column - 36 - 8,
                                    "the name fills the room beside the picture (\(title.frame.width) of \(column) pt), not a sliver of it")
        XCTAssertLessThanOrEqual(title.frame.maxX, see3D.frame.minX + 1, "the name does not run under the 3D view button")
        for pill in [el("justAddedPill-\(new)"), el("bestPickPill-\(new)")] where pill.exists {
            XCTAssertGreaterThanOrEqual(pill.frame.minY, title.frame.maxY - 1, "a pill sits under the name, never beside it")
        }
        covers("user.ui.printer-names-version-first")
        // renaming onto a name that is taken is refused in words
        let two = el("folderFile-Corkscrew_tree.3mf")
        see(two, "the row is listed", 15)
        scrollTo(two)
        pressRow(two)
        menuTap("Rename")
        see(el("renameField"), "the rename sheet")
        el("renameField").tap()
        let have2 = (el("renameField").value as? String ?? "").count
        el("renameField").typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: have2 + 2))
        el("renameField").typeText("Dragon_egg_hinged")
        tap(el("renameSave"), "Save")
        see(app.alerts["That didn't work"], "a taken name says why", 20)
        shot("rename-refused")
        app.alerts["That didn't work"].buttons["OK"].tap()
        XCTAssertTrue(exists(hubFolder + "/Corkscrew_tree.3mf"), "the refused rename changed nothing")
    }

    // MARK: ios.files.folder.actions (row buttons, context menu, swipe, trash)

    func testFolderRowButtonsContextMenuAndSwipeTrash() {
        let g = "Spring_newt_print_in_place_SV08Max.gcode"
        let egg = "Dragon_egg_hinged.3mf"
        let tree = "Corkscrew_tree.3mf"
        let dragon = "Borealis_dragon.3mf"
        openFolder()
        // 3D from the row
        tapAt(el("folderSeeModel-\(egg)"), "3D view on the egg row")
        see(el("modelViewer"), "the 3D viewer opened", 30)
        shot("row-3d")
        closeSheet(["viewerDone"])
        XCTAssertTrue(gone(el("modelViewer"), 10))
        // Layers (G-code only): the 3MF rows have none
        XCTAssertFalse(el("folderLayers-\(egg)").exists, "a 3MF row offers no Layers")
        // plain tap (as SweepMake's layers step does); a coordinate tap here opened nothing (evidence5). `layersDone` is what
        // the layer sheet always has; `layerViewer` only once the hub has drawn the layers.
        tap(el("folderLayers-\(g)"), "Layers on the newt G-code row")
        see(el("layersDone"), "the layer preview opened", 15)
        XCTAssertFalse(el("modelViewer").exists, "Layers did not open the 3D viewer")
        shot("row-layers")
        closeSheet(["layersDone"])
        XCTAssertTrue(gone(el("layersDone"), 10))
        // Fits line
        let fits = el("fitsSummaryCompact")
        see(fits, "a 3MF row says how many fit", 30)
        tapAt(fits, "the fits line")
        see(el("fitsSheet"), "the 'How many fit' sheet opened", 30)
        shot("row-fits")
        closeSheet()
        XCTAssertTrue(gone(el("fitsSheet"), 15))
        // tools on the row (their own behaviour is the Viewer file-tools rows)
        XCTAssertTrue(starting("fileTools").exists, "the compact slicer/CAD tools are on the row")

        // context menu: Rename, See it in 3D, Move to Trash
        let row = el("folderFile-\(tree)")
        see(row, "the row is listed", 15)
        scrollTo(row)
        pressRow(row)
        for b in ["Rename", "See it in 3D", "Move to Trash"] { see(button(b), "the menu offers \(b)", 8) }
        shot("context-menu")
        menuTap("See it in 3D")
        see(el("modelViewer"), "the menu's See it in 3D opened the viewer", 30)
        closeSheet(["viewerDone"])
        XCTAssertTrue(gone(el("modelViewer"), 10))
        // Rename from the menu, then Cancel
        see(row, "the row is listed", 15)
        scrollTo(row)
        pressRow(row)
        menuTap("Rename")
        see(el("renameField"), "the rename sheet")
        tap(el("renameCancel"), "Cancel")
        XCTAssertTrue(gone(el("renameField")), "Cancel closes the rename sheet")
        XCTAssertTrue(exists(hubFolder + "/" + tree), "and renamed nothing")

        // Trash from the menu: asks, Keep it does nothing
        see(row, "the row is listed", 15)
        scrollTo(row)
        pressRow(row)
        menuTap("Move to Trash")
        see(text("goes to your Mac's Trash"), "it asks first and says where it goes", 10)
        shot("trash-confirm")
        keepIt(text("goes to your Mac's Trash"))
        Thread.sleep(forTimeInterval: 2)
        XCTAssertTrue(exists(hubFolder + "/" + tree), "Keep it left the file")
        XCTAssertTrue(el("folderFile-\(tree)").exists)

        // Swipe left: Trash appears; tapping it asks; Move to Trash sends it to the Mac's Trash and says so
        let drow = el("folderFile-\(dragon)")
        see(drow, "the row is listed", 15)
        scrollTo(drow)
        // Swiped along its NAME line. `swipeLeft()` starts at the row's activation point, which is its CAD options button: the
        // swipe arrived as a tap there and opened CAD options over the revealed Trash, so Trash could not be tapped.
        bringToMiddle(drow, "the dragon row")
        let f = drow.frame, origin = app.coordinate(withNormalizedOffset: .zero)
        origin.withOffset(CGVector(dx: f.minX + f.width * 0.75, dy: f.minY + min(26, f.height / 2)))
            .press(forDuration: 0.05, thenDragTo: origin.withOffset(CGVector(dx: f.minX + f.width * 0.15, dy: f.minY + min(26, f.height / 2))))
        XCTAssertFalse(app.buttons["Change this model"].exists, "the swipe opened nothing on the row (not CAD options)")
        let trash = el("folderDelete-\(dragon)")
        see(trash, "swiping left reveals Trash", 5)
        shot("swipe-trash")
        trash.tap()
        see(text("goes to your Mac's Trash"), "Trash asks first", 10)
        confirm("Move to Trash")
        eventually(30, "the file left the PrinterPilot folder") { !self.exists(self.hubFolder + "/" + dragon) }
        XCTAssertTrue(((try? FileManager.default.contentsOfDirectory(atPath: hubTrash)) ?? []).contains { $0.contains("Borealis_dragon") },
                      "it is in the Mac's Trash (recoverable): \((try? FileManager.default.contentsOfDirectory(atPath: hubTrash)) ?? [])")
        see(app.alerts["Done"], "the screen says where it went", 15)
        XCTAssertTrue(app.alerts["Done"].staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "Trash")).firstMatch.exists,
                      "the notice names the Trash")
        shot("trashed")
        app.alerts["Done"].buttons["OK"].tap()
        XCTAssertTrue(gone(el("folderFile-\(dragon)"), 15), "the row went")
        covers("ios.files.folder.actions")
    }

    // MARK: ios.files.file  (the folder's File sheet)

    func testFileSheetLooksAddsAsksAndEdits() {
        let tree = "Corkscrew_tree.3mf"
        let g = "Spring_newt_print_in_place_SV08Max.gcode"
        let stranger = "Unregistered_cube.3mf"
        put(hubFolder, stranger)      // in the folder but never registered in the Library
        openFolder()

        // --- a 3MF
        let row = el("folderFile-\(tree)")
        tapRow(row, "the tree row")
        see(el("folderFileEdit"), "the File sheet opened")
        see(app.navigationBars["File"], "it is the File sheet")
        for k in ["Size", "Last printed", "Last opened", "Last changed", "Kind"] { XCTAssertTrue(text(k).exists, "File sheet shows \(k)") }
        XCTAssertTrue(text("3MF file").exists, "the kind is in words")
        XCTAssertTrue(starting("fileTools").exists, "the slicer / CAD tools are on the File sheet")
        see(el("fitsSummary"), "how many fit, on the sheet", 30)
        tap(el("fitsSummary"), "the fits line")
        see(el("fitsSheet"), "the 'How many fit' sheet", 30)
        shot("file-fits")
        // Its own X. A drag on this sheet (stacked on the File sheet) only scrolled its plate: it stayed open.
        tap(app.navigationBars["How many fit"].buttons["Close"], "the X on How many fit")
        XCTAssertTrue(gone(el("fitsSheet"), 15), "the X closes How many fit")
        see(el("folderFileEdit"), "and the File sheet is still there under it")
        shot("file-sheet"); dump("file-sheet")

        // Add to a list: the Library knows this model; it lands on the list
        let listsBefore = (hubJSON("/v1/lists") as? [String: Any])?["lists"] as? [[String: Any]] ?? []
        let toPrint = listsBefore.first { ($0["name"] as? String) == "To print" }
        XCTAssertEqual((toPrint?["items"] as? [Any])?.count, 0, "'To print' starts empty")
        tap(el("folderFileAddToList"), "Add to a list")
        let pick = el("listPick-\(toPrint?["id"] as? String ?? "?")")
        see(pick, "the lists are offered", 20)
        shot("add-to-list")
        tap(pick, "the 'To print' list")
        // "Added to To print." shows for 0.7 s and the sheet closes itself (AddToListSheet.finish, since #146). XCUITest waits
        // about a second for the app to go idle after every tap, so the line had come and gone before the first look and this
        // check could never pass. What it proved is checked here instead: the hub holds exactly that one item, on that list,
        // and the sheet then closed BY ITSELF (only a success closes it); the line's words are pinned by QueuesListsModelTests
        // ("Added to To print.").
        eventually(15, "the hub holds the new list item") {
            let ls = (self.hubJSON("/v1/lists") as? [String: Any])?["lists"] as? [[String: Any]] ?? []
            return ((ls.first { ($0["name"] as? String) == "To print" }?["items"] as? [Any])?.count ?? 0) == 1
        }
        XCTAssertTrue(gone(pick, 15), "the list sheet closes itself once it has added the model (a failure keeps it open)")
        XCTAssertFalse(el("listAddResult").exists, "and no result line is left behind")

        // Add to a queue (a non-G-code file): picker for the Library model
        let before = ((hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]])?.count ?? 0
        tap(el("folderFileAddToQueue"), "Add to a queue")
        let anyQueue = starting("queuePick-")
        see(anyQueue, "the queue picker opened", 20)
        shot("add-to-queue")
        anyQueue.tap()
        // "Added to <queue>. It will not start by itself." shows for 0.7 s and the picker closes itself (QueuePickerSheet.add).
        // XCUITest waits about a second for the app to go idle after a tap, so the line had come and gone before the first
        // look. What it proved is checked instead: the hub holds the one new entry, and the picker then closed BY ITSELF (only
        // a success closes it; a failure stays open with `queuePickerProblem`).
        eventually(15, "the hub holds the new queue entry") {
            (((self.hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]])?.count ?? 0) == before + 1
        }
        XCTAssertFalse(el("queuePickerProblem").exists, "the picker reported no problem")
        XCTAssertTrue(gone(starting("queuePick-"), 15), "the picker closes itself once it has added the file")

        // Done closes the sheet
        tap(button("Done"), "Done on the File sheet")
        XCTAssertTrue(gone(el("folderFileEdit")), "Done closes the File sheet")

        // --- a file the Library does not know: both adds say why
        let s = el("folderFile-\(stranger)")
        see(s, "the unregistered file is listed", 20)
        // (the folder list was read before the file existed on some runs: pull down first)
        tapRow(s, "the unregistered file")
        tap(el("folderFileAddToList"), "Add to a list")
        see(el("folderFileAddProblem"), "a file the Library does not know says so", 20)
        XCTAssertTrue(el("folderFileAddProblem").label.contains("does not know"), el("folderFileAddProblem").label)
        shot("add-problem")
        tap(button("Done"), "Done")

        // --- a G-code file: what it was sliced for, and the wrong-printer warnings, and Add to the queue
        tapRow(el("folderFile-\(g)"), "the newt G-code row")
        see(el("folderGcodeCard"), "the G-code card", 30)
        XCTAssertTrue(el("gcodeSlicedFor").label.contains("SV08"), "it says which printer it was sliced for: \(el("gcodeSlicedFor").label)")
        XCTAssertTrue(starting("gcodeWrongPrinter-").exists, "it warns about printers it does not suit")
        XCTAssertFalse(el("folderFileAddToQueue").exists, "a G-code file has 'Add to the queue', not the Library queue picker")
        shot("gcode-card")
        let beforeQ = ((hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]])?.count ?? 0
        tap(el("folderFileQueue"), "Add to the queue")
        let made = starting("gcodeMadeFor-")
        see(made, "the Which printer? screen",15)
        shot("which-printer")
        (el("gcodeMadeFor-sv08-max").exists ? el("gcodeMadeFor-sv08-max") : made).tap()
        eventually(30, "the hub holds the queued G-code") {
            (((self.hubJSON("/v1/queue") as? [String: Any])?["entries"] as? [[String: Any]])?.count ?? 0) == beforeQ + 1
        }
        shot("gcode-queued")
        if el("folderFileEdit").exists { tap(button("Done"), "Done") }

        // --- the picture opens the file in Make; Prepare opens the prepare flow; Ask starts a chat about the file
        tapRow(el("folderFile-\(tree)"), "the tree row")
        see(el("folderFileImage"), "the big picture")
        tap(el("folderFileImage"), "the big picture")
        see(el("adaptOffer"), "the picture opened the file in Make for preparing", 30)
        shot("picture-opens-in-make")
        tap(el("adaptLeaveButton"), "Leave it alone")
        XCTAssertTrue(gone(el("adaptOffer"), 15))
        tap(el("folderFileEdit"), "Prepare or change this file")
        see(el("adaptOffer"), "Prepare opens the prepare flow (and nothing is sliced)", 30)
        XCTAssertFalse(el("adaptSliceProblem").exists)
        tap(el("adaptLeaveButton"), "Leave it alone")
        XCTAssertTrue(gone(el("adaptOffer"), 15))
        XCTAssertTrue(el("folderFileAsk").exists)
        tap(el("folderFileAsk"), "Ask about this file")
        XCTAssertTrue(gone(el("folderFileAsk"), 10), "Ask closes the sheet")
        eventually(20, "the Chat tab opened") { self.app.tabBars.buttons["Chat"].isSelected }
        see(text(tree), "the chat has the file attached", 20)
        shot("ask-chat")
        covers("ios.files.file")
    }

    // MARK: ios.files.save  (Save your changes: replace, copy, name, problem, dismiss)

    /// The File sheet of Dragon_egg_hinged.3mf, "Prepare or change this file", prepare it for the first printer offered (CONVERT ONLY,
    /// never sliced), then drag the editor away: the Save sheet follows.
    private func reachSaveSheet() {
        let egg = "Dragon_egg_hinged.3mf"
        openFolder()
        tapRow(el("folderFile-\(egg)"), "the egg row")
        tap(el("folderFileEdit"), "Prepare or change this file")
        see(el("adaptOffer"), "the prepare flow opened", 30)
        let go = starting("adaptButton-")
        see(go, "the flow offers a printer to prepare for", 30)
        shot("adapt-offer"); dump("adapt-offer")
        go.tap()
        let plan = el("adaptPlanTitle")
        if !plan.waitForExistence(timeout: 45) {
            shot("adapt-no-plan"); dump("adapt-no-plan")
            XCTFail("the made-up 3MF did not come back as a prepared plan (refused: \(el("adaptRefusal").exists), failed: \(el("adaptFailed").exists))")
            return
        }
        // The plan opens at its title, on screen (it was hosted with no scroll view and cut off at the top until then).
        XCTAssertTrue(plan.isHittable && plan.frame.minY > app.windows.firstMatch.frame.minY,
                      "the prepared plan starts at its title, on screen: \(plan.frame)")
        XCTAssertTrue(el("adaptNotSlicedYet").exists, "the file is prepared and NOT sliced")
        shot("adapt-plan")
        // CLOSE THE PLAN BY DRAGGING IT DOWN, from its words, not from the top of the screen. The plan opens scrolled to its 3D
        // plate, which sits where `closeSheet` starts its drag (10% down): that drag turned the plate and the sheet stayed. A
        // drag from the plan's text first scrolls it back to the top, and the next one closes the sheet. Stops the moment the
        // plan has gone, so a drag never lands on the File sheet under it.
        for _ in 0..<8 where el("adaptPlanTitle").exists && !el("saveOverwrite").exists {
            let title = el("adaptPlanTitle")
            let from = title.exists && title.isHittable
                ? app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: title.frame.midX, dy: title.frame.midY))
                : app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.72))
            from.press(forDuration: 0.05, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.98)))
            _ = gone(el("adaptPlanTitle"), 3)
        }
        see(el("saveOverwrite"), "closing the prepared plan offers the Save sheet", 30)
    }

    func testSaveReplacesTheOriginalOnlyAfterAsking() {
        let egg = hubFolder + "/Dragon_egg_hinged.3mf"
        let original = FileManager.default.contents(atPath: egg)
        reachSaveSheet()
        shot("save-sheet"); dump("save-sheet")
        XCTAssertEqual(el("saveDismiss").label, "Cancel", "before saving, the sheet's button is Cancel")
        tap(el("saveOverwrite"), "Save")
        let alert = app.alerts["Replace Dragon_egg_hinged.3mf?"]
        see(alert, "Save asks before replacing, naming the file")
        shot("replace-confirm")
        alert.buttons["Cancel"].tap()
        XCTAssertTrue(gone(alert))
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(FileManager.default.contents(atPath: egg), original, "Cancel left the original byte for byte")
        tap(el("saveOverwrite"), "Save again")
        see(app.alerts["Replace Dragon_egg_hinged.3mf?"], "it asks again")
        app.alerts["Replace Dragon_egg_hinged.3mf?"].buttons["Replace"].tap()
        see(el("saveDone"), "the sheet says it saved", 30)
        XCTAssertTrue(el("saveDone").label.contains("Dragon_egg_hinged.3mf"), el("saveDone").label)
        XCTAssertNotEqual(FileManager.default.contents(atPath: egg), original, "Replace overwrote the original in the PrinterPilot folder")
        shot("replaced")
        XCTAssertEqual(el("saveDismiss").label, "Done", "after saving, the button reads Done")
        tap(el("saveDismiss"), "Done")
        XCTAssertTrue(gone(el("saveOverwrite")), "Done closes the sheet")
        XCTAssertTrue(gone(el("saveDone")))
    }

    func testSaveAsACopyNamesItAndSaysWhenItCannot() {
        let egg = hubFolder + "/Dragon_egg_hinged.3mf"
        let original = FileManager.default.contents(atPath: egg)
        reachSaveSheet()
        let name = el("saveAsName")
        see(name, "the copy's name field")
        XCTAssertEqual(name.value as? String, "Dragon_egg_hinged copy.3mf", "it offers the original's name with 'copy' before the ending")
        // blank: Save as a copy is off Into the field at its END: a plain tap lands in the middle of the name, and the deletes
        // then left its end behind, so the field was never blank.
        name.coordinate(withNormalizedOffset: CGVector(dx: 0.98, dy: 0.5)).tap()
        let have = (name.value as? String ?? "").count
        name.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: have + 2))
        XCTAssertNotEqual(name.value as? String, "Dragon_egg_hinged copy.3mf", "the name was cleared")
        XCTAssertFalse((name.value as? String ?? "").contains("copy"), "nothing of the old name is left: \(name.value ?? "")")
        XCTAssertFalse(el("saveAsCopy").isEnabled, "Save as a copy stays off while the name is blank")
        shot("name-blank")
        // a problem is said in words: the folder cannot be written
        name.typeText("Dragon_egg_for_the_fair.3mf")
        XCTAssertTrue(el("saveAsCopy").isEnabled)
        lockedDirs.append(hubFolder)
        try? FileManager.default.setAttributes([.posixPermissions: 0o500], ofItemAtPath: hubFolder)
        app.keyboards.buttons["Return"].tapIfThere()
        tap(el("saveAsCopy"), "Save as a copy (into a folder the Mac cannot write)")
        see(el("saveProblem"), "a failed save says why", 30)
        XCTAssertFalse(el("saveDone").exists, "and does not claim it saved")
        shot("save-problem")
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: hubFolder)
        // and it works once the folder can be written: a new file beside the original, the original untouched
        tap(el("saveAsCopy"), "Save as a copy")
        see(el("saveDone"), "the copy saved", 30)
        XCTAssertTrue(el("saveDone").label.contains("Dragon_egg_for_the_fair.3mf"), el("saveDone").label)
        XCTAssertTrue(exists(hubFolder + "/Dragon_egg_for_the_fair.3mf"), "the copy is in the PrinterPilot folder")
        created.append(hubFolder + "/Dragon_egg_for_the_fair.3mf")
        XCTAssertEqual(FileManager.default.contents(atPath: egg), original, "the original is exactly as it was")
        shot("copy-saved")
        tap(el("saveDismiss"), "Done")
        XCTAssertTrue(gone(el("saveAsName")), "Done closes the sheet")
        see(el("folderFile-Dragon_egg_for_the_fair.3mf"), "the copy is in the list without a refresh", 20)
    }

    func testSaveCancelClosesWithoutSaving() {
        let egg = hubFolder + "/Dragon_egg_hinged.3mf"
        let original = FileManager.default.contents(atPath: egg)
        let before = (try? FileManager.default.contentsOfDirectory(atPath: hubFolder)) ?? []
        reachSaveSheet()
        tap(el("saveDismiss"), "Cancel")
        XCTAssertTrue(gone(el("saveOverwrite")), "Cancel closes the Save sheet")
        shot("save-cancelled")
        XCTAssertEqual(FileManager.default.contents(atPath: egg), original)
        XCTAssertEqual(Set((try? FileManager.default.contentsOfDirectory(atPath: hubFolder)) ?? []), Set(before), "nothing was added or removed")
        // The three save tests together prove the Save sheet: replace asks and replaces, a copy is named and a failure is said, Cancel closes.
        covers("ios.files.save")
    }

    // MARK: ios.macfiles.browse

    private func makeBrowserFiles() {
        let day = 86400.0
        put(hubHome, "Alpha_cube.3mf", days: 9)
        put(hubHome, "Zulu_cube.3mf", days: 1)
        put(hubHome, "Notes.txt", days: 20, bytes: Data("not a model".utf8))
        put(hubHome + "/Projects", "Nested_cube.3mf", days: 3)
        put(hubHome + "/Projects/Deep", "Deep_cube.3mf", days: 2)
        _ = day
    }

    func testPlacesFoldersCrumbsSortAndBack() {
        makeBrowserFiles()
        openMacBrowser()
        // places: the PrinterPilot folder first with its note; the Mac's home; cloud drives are missing in the workshop, and say so
        see(el("place-home"), "the Mac's home is a place")
        XCTAssertTrue(el("printerPilotFolderNote").exists, "the PrinterPilot folder carries its note")
        XCTAssertTrue(el("cloudDrivesMissingNote").exists, "no cloud drive found is said in words")
        XCTAssertTrue(el("placePhone").exists && el("placePhoneHint").exists, "'On this iPhone' is one of the places")
        shot("places"); dump("places")
        // the PrinterPilot folder lists its files and its subfolders
        tap(el("place-printerpilot"), "the PrinterPilot folder")
        see(el("file-Corkscrew_tree.3mf"), "its files are listed", 30)
        shot("place-printerpilot")
        tap(el("crumb-places"), "the Places crumb")
        see(el("place-home"), "the Places crumb goes back to the list of places")
        // home: folders first, then files by name; Notes.txt is dimmed and cannot be opened
        tap(el("place-home"), "Home")
        see(el("file-Projects"), "the Projects folder is listed", 30)
        shot("home-by-name")
        XCTAssertEqual(screenOrder(["Projects", "Alpha_cube.3mf", "Notes.txt", "Zulu_cube.3mf"], prefix: "file-"),
                       ["Projects", "Alpha_cube.3mf", "Notes.txt", "Zulu_cube.3mf"], "folders first, then by name")
        XCTAssertFalse(el("file-Notes.txt").isEnabled, "a file that is not a model is dimmed and disabled")
        XCTAssertTrue(el("file-Alpha_cube.3mf").isEnabled)
        // sort by date: newest first among the files (folders still first)
        tap(el("fileBrowserSort"), "the sort menu")
        choose("Date modified")
        eventually(10, "date order: newest first") {
            self.screenOrder(["Projects", "Zulu_cube.3mf", "Alpha_cube.3mf", "Notes.txt"], prefix: "file-") == ["Projects", "Zulu_cube.3mf", "Alpha_cube.3mf", "Notes.txt"]
        }
        shot("home-by-date")
        tap(el("fileBrowserSort"), "the sort menu"); choose("Name")
        eventually(10, "name order again (Alpha before Zulu); screen: \(self.screenOrder(["Alpha_cube.3mf", "Zulu_cube.3mf"], prefix: "file-"))") { self.screenOrder(["Alpha_cube.3mf", "Zulu_cube.3mf"], prefix: "file-").first == "Alpha_cube.3mf" }
        shot("home-by-name-again"); dump("home-by-name-again")
        // folders: open adds a crumb; Back goes up one; a crumb jumps to that folder
        tapRow(el("file-Projects"), "Projects")
        see(el("file-Deep"), "Projects lists its subfolder", 20)
        XCTAssertTrue(el("file-Nested_cube.3mf").exists)
        tapRow(el("file-Deep"), "Deep")
        see(el("file-Deep_cube.3mf"), "Deep lists its file", 20)
        let crumbs = el("fileBrowserCrumbs")
        XCTAssertTrue(crumbs.exists, "there is a breadcrumb trail")
        XCTAssertTrue(crumbs.descendants(matching: .any).matching(NSPredicate(format: "label == 'Projects'")).firstMatch.exists, "the trail names Projects")
        shot("deep")
        tap(el("fileBrowserBack"), "Back")
        see(el("file-Nested_cube.3mf"), "Back goes up one folder", 20)
        XCTAssertFalse(el("file-Deep_cube.3mf").exists)
        tapRow(el("file-Deep"), "Deep again")
        see(el("file-Deep_cube.3mf"), "Deep again")
        let projectsCrumb = crumbs.descendants(matching: .any).matching(NSPredicate(format: "label == 'Projects'")).firstMatch
        tap(projectsCrumb, "the Projects crumb")
        see(el("file-Nested_cube.3mf"), "the crumb jumps to that folder", 20)
        XCTAssertFalse(el("file-Deep_cube.3mf").exists)
        tap(el("fileBrowserBack"), "Back")
        see(el("file-Alpha_cube.3mf"), "back at the top of Home", 20)
        tap(el("fileBrowserBack"), "Back from the top of a place")
        see(el("place-home"), "from the top of a place, Back lists the places", 20)
        // the sheet's close X
        tap(button("Close"), "the sheet's close X")
        XCTAssertTrue(gone(el("place-home")), "the X dismisses the sheet")
        // NOT exercised: the cloud-drive places (none exist in the workshop) and the unreachable-Mac states (`fileBrowserUnavailable`,
        // "Try again"): the workshop's hub is always reachable.
        covers("ios.macfiles.browse")
    }

    func testOpeningAFileOutsideTheFolderAsksWhereItShouldLive() {
        put(hubHome, "Move_me.3mf", days: 4)
        put(hubHome, "Copy_me.3mf", days: 4)
        put(hubHome, "Leave_me.3mf", days: 4)
        put(hubHome, "Corkscrew_tree.3mf", days: 4)        // the same name as one already in the folder: a clash
        openMacBrowser()
        tap(el("place-home"), "Home")
        // a file already in the PrinterPilot folder goes straight on, with no question
        tap(el("crumb-places"), "Places")
        tap(el("place-printerpilot"), "the PrinterPilot folder")
        tapRow(el("file-Borealis_dragon.3mf"), "a file inside the folder")
        see(el("preparePicked"), "a file in the folder is picked with no question", 30)
        XCTAssertFalse(el("folderChoice-move").exists, "no question for a file already in the folder")
        shot("in-folder-picked")
        tap(el("chooseFileButton"), "Choose a different file")
        see(el("place-home"), "back at the places", 20)

        // outside the folder: the question, with each answer's consequence, and Not now moves nothing
        tap(el("place-home"), "Home")
        tapRow(el("file-Leave_me.3mf"), "Leave_me")
        see(el("folderChoice-leave"), "the question appears",15)
        for c in ["move", "copy", "leave"] { XCTAssertTrue(el("folderChoice-\(c)").exists, "the \(c) answer is offered") }
        XCTAssertGreaterThan(el("folderChoice-move").label.count, 25, "each answer says what it will do: \(el("folderChoice-move").label)")
        shot("question"); dump("question")
        tap(el("folderQuestionNotNow"), "Not now")
        XCTAssertTrue(gone(el("folderChoice-leave")), "Not now closes it")
        XCTAssertTrue(exists(hubHome + "/Leave_me.3mf") && !exists(hubFolder + "/Leave_me.3mf"), "nothing was moved or copied")

        // Leave it: picks the file where it is
        tapRow(el("file-Leave_me.3mf"), "Leave_me again")
        tap(el("folderChoice-leave"), "Leave it where it is")
        if el("folderQuestionContinue").waitForExistence(timeout: 3) { tap(el("folderQuestionContinue"), "Continue") }
        see(el("preparePicked"), "the file was picked", 30)
        XCTAssertTrue(exists(hubHome + "/Leave_me.3mf") && !exists(hubFolder + "/Leave_me.3mf"), "Leave it moved nothing")
        tap(el("chooseFileButton"), "Choose a different file")
        tap(el("place-home"), "Home")

        // Copy: a copy lands in the PrinterPilot folder, the original stays
        tapRow(el("file-Copy_me.3mf"), "Copy_me")
        tap(el("folderChoice-copy"), "Copy")
        if el("folderQuestionContinue").waitForExistence(timeout: 3) { tap(el("folderQuestionContinue"), "Continue") }
        see(el("preparePicked"), "the copy was picked", 30)
        XCTAssertTrue(exists(hubHome + "/Copy_me.3mf"), "the original stays")
        eventually(15, "a copy is in the PrinterPilot folder") { self.exists(self.hubFolder + "/Copy_me.3mf") }
        created.append(hubFolder + "/Copy_me.3mf")
        tap(el("chooseFileButton"), "Choose a different file")
        tap(el("place-home"), "Home")

        // Move: it leaves home and lives in the folder
        tapRow(el("file-Move_me.3mf"), "Move_me")
        tap(el("folderChoice-move"), "Move")
        if el("folderQuestionContinue").waitForExistence(timeout: 3) { tap(el("folderQuestionContinue"), "Continue") }
        see(el("preparePicked"), "the moved file was picked", 30)
        eventually(15, "the file moved into the PrinterPilot folder") { self.exists(self.hubFolder + "/Move_me.3mf") && !self.exists(self.hubHome + "/Move_me.3mf") }
        created.append(hubFolder + "/Move_me.3mf")
        tap(el("chooseFileButton"), "Choose a different file")
        tap(el("place-home"), "Home")

        // A clash: the name is taken, so the next free one is used, nothing is replaced, and the note says so before Continue
        let taken = FileManager.default.contents(atPath: hubFolder + "/Corkscrew_tree.3mf")
        tapRow(el("file-Corkscrew_tree.3mf"), "the clashing file")
        tap(el("folderChoice-copy"), "Copy")
        see(el("folderQuestionNote"), "a name clash is said before moving on",15)
        shot("clash-note")
        XCTAssertEqual(FileManager.default.contents(atPath: hubFolder + "/Corkscrew_tree.3mf"), taken, "the folder's own Corkscrew tree was not replaced")
        tap(el("folderQuestionContinue"), "Continue")
        see(el("preparePicked"), "Continue picked the file", 30)
        // (the folder question is the ios.macfiles.browse row's "chooses a file to add"; this test is part of what covers that row)
    }

    func testThisPhoneOpensTheSystemFilePicker() {
        openMacBrowser()
        tap(el("placePhone"), "On this iPhone")
        // the iOS file picker is out-of-process: its Cancel button is how it is dismissed
        let cancel = app.buttons["Cancel"]
        see(cancel, "the system file picker opened", 20)
        shot("phone-picker"); dump("phone-picker")
        cancel.tap()
        see(el("placePhone"), "cancelling the picker returns to the places", 20)
    }
}

private extension XCUIElement {
    func tapIfThere() { if exists { tap() } }
}
