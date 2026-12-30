import XCTest

/// UX SWEEP, the model page, the 3D viewer, how-many-fit and the layer view (docs/ACTIONS.md rows naming
/// SweepModelPageUITests). See SweepSupport.swift and SweepPrintersUITests.swift (the worked example).
///
/// THE WORKSHOP'S MODELS are three small boxes (Borealis_dragon, Corkscrew_tree, Dragon_egg_hinged); the tests that need a
/// model the workshop does not have (too big for any bed, two loose pieces, one that cannot be read) write it into the hub's
/// own PrinterPilot folder before launching (`Fixture`). The workshop is reset before every test, so nothing leaks.
///
/// SLICING. The real OrcaSlicer runs inside the workshop hub and costs gigabytes, so this class slices exactly TWICE in
/// total, never in parallel: `testSliceIsGated...` slices Dragon_egg_hinged.3mf once (and goes on to print it), and
/// nothing else here presses Slice. ONE other test, `testCopiesFitsAndTheSizeTable`, opens the size table, and the HUB
/// then runs up to two background ONE-PIECE slices for the table's time estimate (adapt/size-estimate); that is the hub's
/// own behaviour on opening the table and cannot be switched off from the app.
///
/// WHAT IS NOT PROVED HERE, and why (each also stated at the `covers` it would have gated):
///   * a deliberately failed slice (`ios.modelpage.settings`: "Slicing failed", Open that setting): no setting in the workshop
///     makes Orca refuse, and forcing one costs another Orca launch;
///   * a slice with the bed under 50 (`ios.modelpage.bottom`: cold bed): the hub's own bed floor refuses to slice it, so the
///     page can never be handed one;
///   * "Cancel slicing" being PRESSED (`ios.modelpage.bottom`): a cancelled slice would be a third Orca launch;
///   * two-finger pan (XCUITest cannot make a two-finger drag);
///   * anything that needs the real MakerWorld or Printables site.
final class SweepModelPageUITests: SweepCase {
    static let opensInMake = "user.prep.opens-in-make"
    static let neverSlices = "user.prep.never-slices-unasked"
    static let slicerEverywhere = "user.prep.slicer-access-everywhere"
    static let sliceGated = "user.prep.slice-gated-on-printer-colours"
    static let plateColours = "user.view.3d-plate-colours"
    static let layersAnyGcode = "user.view.layers-on-any-gcode"
    static let survivesKill = "user.status.state-survives-kill"
    static let chrome = "ios.modelpage.chrome"
    static let preview = "ios.modelpage.preview"
    static let printerRow = "ios.modelpage.printer"
    static let coloursRow = "ios.modelpage.colours"
    static let settings = "ios.modelpage.settings"
    static let bottom = "ios.modelpage.bottom"
    static let tools = "ios.modelpage.tools"
    static let printRow = "ios.modelpage.print"
    static let orbit = "ios.viewer.orbit"
    static let viewerColours = "ios.viewer.colours"
    static let copies = "ios.viewer.copies"
    static let viewerTools = "ios.viewer.tools"
    static let fitsSheet = "ios.fits.sheet"
    static let layersView = "ios.layers.view"

    static let egg = "Dragon_egg_hinged.3mf"
    static let u1 = "snapmaker-u1"
    static let allPrinters = ["sv08-max", "snapmaker-u1", "sv08-garage", "voron-bench", "ender-loft", "prusa-shed", "bambu-a1"]

    /// The commands in `list` that start a print or put a file on the printer.
    private static func sends(_ list: [[String: Any]]) -> [[String: Any]] {
        list.filter {
            let s = "\($0)".lowercased()
            return s.contains("print/start") || s.contains("sdcard_print_file") || s.contains("files/upload")
        }
    }

    /// The commands in `list` that start a print. A queued file is put ON its printer straight away (ready means loaded), so
    /// an upload after "Add to the queue" is right; a start is not.
    private static func starts(_ list: [[String: Any]]) -> [[String: Any]] {
        sends(list).filter {
            let s = "\($0)".lowercased()
            return s.contains("print/start") || s.contains("sdcard_print_file")
        }
    }

    // MARK: Reaching things

    /// Launch with the viewer's remembered printer forgotten (it asks which printer, as a first-time customer is asked).
    private func launchFresh(_ extra: [String] = []) { launch(["-viewer.lastPrinterId", "none"] + extra) }

    /// The model page, reached the way the Make tab's "Your models" reaches it: tap the model's tile. The first open of the
    /// page is timed (the app's own log, nothing held to 100 ms here: SweepResponsiveness holds that).
    @discardableResult
    private func openModelPage(_ file: String = egg) -> SweepCase.Latency {
        launchFresh()
        tab("Make")
        // Mine lists every model (All lists only the two newest).
        tap(el("makeFilter-mine"), "the Mine chip", 60)
        let tile = el("makeModel-\(file)")
        see(tile, "\(file) is among Your models on the Make tab", 60)
        return tapLatency(tile, opens: "modelPage", showing: el("modelPageTitle"), limitMs: nil)
    }

    /// The Make tab's "From a file" door: the way in plus the PrinterPilot folder list (Make's home shows only the two newest
    /// models under All, so a test that needs a particular file reaches it here or under the Mine chip).
    private func openFolder() {
        tab("Make")
        tap(el("makeFromAFile"), "From a file", 60)
        see(el("makeDoorBack"), "the door opened (its way back is on screen)")
    }

    /// A model written straight into the hub's folder is not in the Library (so it has no Make tile), but it is in the folder
    /// list, and that row's Slicer settings button opens the model page in a sheet.
    private func openPageFromFolder(_ file: String) {
        openFolder()
        let row = el("folderFile-\(file)")
        see(row, "\(file) is in the folder list", 30)
        scrollTo(row)
        let slicer = row.descendants(matching: .any).matching(identifier: "fileToolsSlicer").firstMatch
        see(slicer, "its row offers Slicer settings", 10)
        slicer.tap()
    }

    private func goToStep(_ step: String) {
        tap(el("modelStep-\(step)"), "the \(step) step")
        XCTAssertTrue(eventually(10, "the \(step) step is selected") { self.el("modelStep-\(step)").isSelected })
    }

    private func choosePrinter(_ id: String) {
        tap(el("modelChangePrinter"), "Change next to the printer")
        see(el("modelPrinter-\(id)"), "Which printer? lists \(id)")
        tap(el("modelPrinter-\(id)"), "\(id) in Which printer?")
        XCTAssertTrue(gone(el("modelPrinter-\(id)"), 10), "choosing a printer closes the Which printer? sheet")
    }

    private func confirmPrinterAndColours() {
        tap(el("modelConfirm"), "These are right: confirm printer and colours")
        see(el("modelConfirmed"), "the green confirmed line appears")
    }

    /// Replace the infill density with `pct` from the model page's own Infill row.
    private func setInfill(_ pct: String) {
        let row = el("modelSetting-sparse_infill_density")
        tap(row, "the Infill row on the model page", 60)
        var field = el("settingField-0")
        if !field.waitForExistence(timeout: 10) {
            // The screen opened on its list with the setting focused rather than on its editor: open it.
            dump("settings-list")
            tap(el("setting-sparse_infill_density"), "the infill density setting in the settings list")
            field = see(el("settingField-0"), "the infill density's editor", 20)
        }
        field.tap()
        let current = (field.value as? String) ?? ""
        if !current.isEmpty { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2)) }
        field.typeText(pct)
        shot("infill-typed")
        back()
        if !el("modelSetting-sparse_infill_density").waitForExistence(timeout: 5) { back() }
        see(el("modelSetting-sparse_infill_density"), "back on the model page", 20)
    }

    /// Turn a SwiftUI switch by tapping the switch itself: the element's centre is its label, and a tap there does nothing.
    private func flip(_ toggle: XCUIElement) {
        see(toggle, "the switch")
        toggle.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).tap()
    }

    /// Back out of the settings screens (a focused search takes one Back to close) until the model page is showing.
    private func backToModelPage() {
        for _ in 0..<3 where !el("modelStep-settings").exists { back() }
        see(el("modelStep-settings"), "back on the model page", 10)
    }

    /// Swipe a sheet away by its top edge: a medium sheet's top is about half way down, a large one's is near the top.
    private func dismissSheet(medium: Bool = true) {
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: medium ? 0.52 : 0.075))
            .press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.99)))
    }

    /// Tap a folder row on its title side, clear of the Slicer settings and CAD buttons the row carries.
    private func tapRowTitle(_ row: XCUIElement) {
        // A tall row (copies on every printer) can have its title under the floating bar while its middle is on screen.
        let top = app.windows.firstMatch.frame.minY + 170
        for _ in 0..<6 where row.frame.minY < top {
            let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.03, dy: 0.5))
            from.press(forDuration: 0.05, thenDragTo: from.withOffset(CGVector(dx: 0, dy: min(300, top + 40 - row.frame.minY))),
                       withVelocity: 600, thenHoldForDuration: 0.2)
            Thread.sleep(forTimeInterval: 0.5)
        }
        row.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.15)).tap()
    }

    /// The viewer opened from the PrinterPilot folder (the Make tab's "Open something that exists"), on any file in it.
    private func openViewerFromFolder(_ file: String) {
        if !el("makeDoorBack").exists { openFolder() }
        let row = el("folderSeeModel-\(file)")
        see(row, "\(file) has a 3D view button in the folder", 30)
        scrollTo(row, tries: 30)
        row.tap()
        see(el("modelViewer"), "the 3D viewer opened on \(file)", 60)
    }

    /// Tap the system Back chevron and hold the screen it returns to to 100 ms, from the app's own log (the same method as
    /// `tapLatency`, with no query inside the measured window; `tapLatency` itself would scroll the page looking for the chevron).
    private func timedBack(to screen: String, showing: XCUIElement, limitMs: Double = 100) {
        let chevron = app.navigationBars.buttons.element(boundBy: 0)
        see(chevron, "the Back chevron")
        let f = chevron.frame
        Thread.sleep(forTimeInterval: 1.5)
        let t0 = Date().timeIntervalSince1970
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY)).tap()
        var up: Double?, frame: Double?
        let deadline = Date().addingTimeInterval(8)
        while Date() < deadline && frame == nil {
            (up, _, frame) = Self.latencyEvents(stallLog, screen: screen, after: t0)
            if frame == nil { Thread.sleep(forTimeInterval: 0.05) }
        }
        see(showing, "Back returned to \(screen)", 20)
        guard let up, let frame else { XCTFail("could not measure Back into \(screen): the app logged no frame after the touch (\(stallLog))"); return }
        let ms = (frame - up) * 1000
        NSLog("PPSWEEP back into %@: %.0f ms", screen, ms)
        XCTAssertLessThanOrEqual(ms, limitMs, "Back returned to \(screen) in \(Int(ms)) ms (limit \(Int(limitMs)))")
    }

    private func viewerPicture() -> Data { el("modelViewer").screenshot().pngRepresentation }

    // MARK: user.prep.opens-in-make

    func testPrepareOpensTheModelPageShowingTheRenderAndNothingIsSlicedYet() {
        let opened = openModelPage()
        XCTAssertNotNil(opened.inAppMs, "the page's first frame was measured (the app's own log)")
        dump("model-step")
        shot("model-step")
        // It ended on the model page, on the Model step: the model's name, its picture, its facts and the one button.
        XCTAssertFalse(el("modelPageTitle").label.isEmpty, "the page names the model")
        XCTAssertTrue(el("modelStep-model").isSelected, "the page opens on the Model step")
        see(el("modelPicture"), "the model's own picture is on the page")
        XCTAssertEqual(el("modelPageButton").label, "Next: printer and colours", "the bottom button is Next, never Slice")
        // It is not a finished result: no slicing card, no sliced-result words, no layer picture anywhere.
        for id in ["modelSlicing", "layerViewer", "modelLayers", "modelMetrics", "sliceDone"] {
            XCTAssertFalse(el(id).exists, "\(id) must not be on a freshly opened page")
        }
        see(text("Size of one"), "the size row")
        see(text("on the plate"), "the copies row")
        // Give every load the page starts (model, colour question, how many fit, the slicer's settings) time to finish.
        see(text("\u{00D7}"), "the model's size arrives (50 \u{00D7} 50 \u{00D7} 70 mm)", 60)
        Thread.sleep(forTimeInterval: 3)

        // THE HUB: nothing was sliced. The hub spawns the slicer for a slice only (`--slice`); loading presets and
        // settings spawns it without that flag. No slice job is kept on the page either.
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 0, "opening the page started no slice on the hub")
        let path = ModelPageHub.folderPath(Self.egg)
        XCTAssertNil(ModelPageHub.keptPage(path)?["slice_job"], "the hub holds no slice job for this page")

        // Walking through the other two steps slices nothing either.
        goToStep("settings")
        see(el("modelChangePrinter"), "the Settings step shows the printer")
        dump("settings-step")
        shot("settings-step")
        goToStep("preview")
        see(el("modelPreviewEmpty"), "the Preview step says nothing is sliced yet")
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 0, "visiting every step still started no slice")
        covers("user.prep.opens-in-make")
    }

    // MARK: user.prep.slicer-access-everywhere

    func testSlicerSettingsAndCadOptionsAreOneTapFromEveryViewThatShowsAFile() {
        launchFresh()
        // SAMPLED (one of each kind, the others use the same FileToolsBar): a folder row, the folder's File sheet, the 3D
        // viewer. The Library row, the Ready-to-print card and the print-render sheet build the same bar.
        openFolder()
        let sheetRow = el("folderFile-\(Self.egg)")
        see(sheetRow, "the egg is in the folder list", 60)
        scrollTo(sheetRow)
        // 1. The folder row itself.
        see(el("fileToolsSlicer"), "a folder row offers Slicer settings", 30)
        see(el("fileToolsCad"), "a folder row offers CAD options")
        shot("folder-row-tools")
        // 2. The File sheet.
        tapRowTitle(sheetRow)
        see(el("folderFileEdit"), "the File sheet opened")
        see(el("fileToolsSlicer"), "the File sheet offers Slicer settings")
        see(el("fileToolsCad"), "the File sheet offers CAD options")
        shot("file-sheet-tools")
        // One tap on Slicer settings: the model page in a sheet, on its first step, slicing nothing.
        tap(el("fileToolsSlicer"), "Slicer settings on the File sheet")
        see(el("modelPageTitle"), "Slicer settings opened the model page", 60)
        see(el("modelPageClose"), "the model page sheet has a Close X")
        XCTAssertEqual(el("modelPageButton").label, "Next: printer and colours", "it opened ready to choose, not sliced")
        shot("slicer-settings-sheet")
        tap(el("modelPageClose"), "Close on the model page sheet")
        XCTAssertTrue(gone(el("modelPageTitle"), 10), "Close closes the model page sheet")
        // One tap on CAD options: the four options.
        tap(el("fileToolsCad"), "CAD options on the File sheet")
        for id in ["cadOptionChange", "cadOptionLookInside", "cadOptionBuild", "cadOptionFuse"] {
            see(el(id), "CAD options offers \(id)", 20)
        }
        dump("cad-options")
        shot("cad-options")
        dismissSheet()
        XCTAssertTrue(gone(el("cadOptionBuild"), 10), "the CAD options sheet closes")
        if el("folderFileEdit").exists { tap(button("Done"), "Done on the File sheet") }

        // 3. The 3D viewer.
        openViewerFromFolder(Self.egg)
        see(el("fileToolsSlicer"), "the viewer offers Slicer settings", 20)
        see(el("fileToolsCad"), "the viewer offers CAD options", 20)
        shot("viewer-tools")
        tap(el("fileToolsSlicer"), "Slicer settings in the viewer")
        see(el("modelPageTitle"), "the viewer's Slicer settings opened the model page", 60)
        tap(el("modelPageClose"), "Close")
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 0, "opening the slicer settings from three views sliced nothing")
        covers("user.prep.slicer-access-everywhere")
    }

    // MARK: ios.modelpage.chrome, ios.modelpage.tools

    func testModelPageChromeToolsAndTheModelThatCannotBeOpened() {
        // A model the hub cannot read, for the "failed model says why" card.
        ModelPageFixture.write("Broken_model.3mf", Data("this is not a 3mf file".utf8))
        let opened = openModelPage()
        NSLog("PPSWEEP model page open: in app %@ ms", "\(opened.inAppMs ?? -1)")
        dump("page")
        // The model render shows first: the page's picture is the model's, and a tap on it opens the 3D viewer.
        let picture = see(el("modelPicture"), "the model picture")
        XCTAssertFalse(el("layerViewer").exists, "no layer (rainbow G-code) picture on the model page's first step")
        shot("page")
        picture.tap()
        see(el("modelViewer"), "tapping the picture opens the 3D viewer", 60)
        shot("picture-opens-viewer")
        tap(el("viewerDone"), "Done on the viewer")
        XCTAssertTrue(gone(el("modelViewer"), 10), "Done closes the viewer")

        // Steps: finished ones carry a tick.
        goToStep("settings")
        XCTAssertTrue(el("modelStep-model").label.hasPrefix("\u{2713}"), "the Model step shows a tick once he has moved on: \(el("modelStep-model").label)")
        goToStep("preview")
        see(el("modelPreviewEmpty"), "an unsliced Preview says nothing is sliced yet")
        // The SV08 Max does not say what it holds and the model is one colour, so there is nothing to confirm.
        // Confirming first, on a printer that does say, is `testSliceIsGated...`.
        see(text("Press Slice below"), "and says to press Slice, with nothing to confirm")
        shot("preview-empty")
        goToStep("model")

        // THE TOOLS. Lay flat and Change it open the CAD options; Size, Copies and Fill plate open Size and copies.
        for id in ["modelTool-layFlat", "modelTool-change"] {
            tap(el(id), id)
            see(el("cadOptionBuild"), "\(id) opened the CAD options", 20)
            shot("tool-\(id)")
            dismissSheet()
            XCTAssertTrue(gone(el("cadOptionBuild"), 10), "the CAD options closed")
        }
        for id in ["modelTool-size", "modelTool-fill", "modelTool-copies"] {
            tap(el(id), id)
            see(el("copiesControl"), "\(id) opened Size and copies", 60)
            shot("tool-\(id)")
            if id != "modelTool-copies" { tap(button("Done"), "Done on Size and copies"); XCTAssertTrue(gone(el("copiesControl"), 10)) }
        }
        // Still in Size and copies from Copies: raise the count, then Done keeps it as the model's plate.
        let stepper = app.steppers["copiesStepper"]
        see(stepper, "the copies stepper", 30)
        el("copiesStepper-Increment").tap()
        Thread.sleep(forTimeInterval: 3)
        eventually(120, "the two copies were laid out on the plate") { !self.el("copiesWorking").exists }
        shot("copies-two")
        tap(button("Done"), "Done on Size and copies")
        XCTAssertTrue(gone(el("copiesControl"), 10), "Done closes the sheet")
        see(text("2 on the plate"), "the copies row follows the plate chosen there (Done keeps it)", 30)
        shot("copies-kept")
        covers("ios.modelpage.tools")

        // BACK returns at once (held to 100 ms by the app's own log), to the Make tab that opened the page.
        timedBack(to: "makeHome", showing: el("makeModel-\(Self.egg)"))
        shot("back")

        // A model that cannot be read says why and offers a way forward.
        app.terminate()
        launchFresh()
        openPageFromFolder("Broken_model.3mf")
        // Either the page's own card or the slicer-settings alert says it cannot be opened: both are in words.
        let said = text("open this model").exists || text("Can't open").exists
        XCTAssertTrue(said || text("open this model").waitForExistence(timeout: 20) || text("Can't open").waitForExistence(timeout: 5),
                      "an unreadable model says it cannot be opened")
        shot("model-failed-first")
        if text("Can't open").exists, button("OK").exists { dump("cannot-open-alert"); button("OK").tap() }
        let ask = button("Ask the chat")
        see(ask, "and offers Ask the chat", 10)
        shot("model-failed")
        ask.tap()
        Thread.sleep(forTimeInterval: 2)
        shot("ask-the-chat")
        dump("ask-the-chat")
        XCTAssertFalse(el("modelPageTitle").isHittable && el("modelPageButton").isHittable, "Ask the chat left the model page for a conversation")
        // NOT PROVED: that Close on a model-page SHEET returns in 100 ms (only the Back chevron has a destination probe).
        covers("ios.modelpage.chrome")
    }

    // MARK: ios.modelpage.printer, ios.modelpage.colours

    func testPrinterColoursConfirmationAndTheSettingsRows() {
        openModelPage()
        goToStep("settings")
        see(el("modelChangePrinter"), "the printer card", 30)
        dump("settings-sv08")
        // The first printer is the SV08 Max, which reports no filament: there is nothing to
        // confirm for a one-colour model, the page says so, and Slice is there.
        XCTAssertTrue(text("SV08 Max").exists, "the page starts on the SV08 Max")
        see(el("modelNothingToConfirm"), "the page says there is nothing to match", 30)
        XCTAssertTrue(el("modelNothingToConfirm").label.contains("say what filament is loaded"), el("modelNothingToConfirm").label)
        XCTAssertFalse(el("modelConfirm").exists, "so there is no confirm to press")
        XCTAssertFalse(el("modelConfirmProblem").exists, "and nothing in red")
        XCTAssertTrue(eventually(20, "Slice is offered") { self.el("modelPageButton").label.hasPrefix("Slice for") }, el("modelPageButton").label)
        shot("sv08-nothing-to-confirm")
        // An override made on this printer, to see what Change printer keeps.
        let svPreset = el("modelPreset")
        see(svPreset, "the Preset row", 60)
        let svPresetLabel = svPreset.label
        setInfill("25")
        XCTAssertTrue(el("modelSetting-sparse_infill_density").label.contains("25"), "the infill change shows on its row: \(el("modelSetting-sparse_infill_density").label)")

        // Change printer: every printer is listed; choosing the U1 switches the page to it.
        tap(el("modelChangePrinter"), "Change")
        for id in Self.allPrinters {
            let row = el("modelPrinter-\(id)")
            if !row.exists { app.swipeUp() }      // the sheet is a List: rows below the fold are not in the tree
            see(row, "Which printer? lists \(id)", 10)
        }
        shot("which-printer")
        tap(el("modelPrinter-\(Self.u1)"), "the Snapmaker U1")
        XCTAssertTrue(gone(el("modelPrinter-\(Self.u1)"), 10), "the sheet closes")
        see(el("modelReportSentence"), "the page says what the U1 reports loaded", 30)
        XCTAssertTrue(el("modelReportSentence").label.contains("U1 reports"), el("modelReportSentence").label)
        shot("u1-chosen")
        // The presets follow the printer (the fits line follows on the Model step).
        eventually(60, "the presets changed to the U1's") { self.el("modelPreset").exists && self.el("modelPreset").label != svPresetLabel }
        XCTAssertTrue(el("modelPreset").label.contains("U1") || el("modelPreset").label != svPresetLabel, el("modelPreset").label)
        // What still applies is kept: the infill the customer set is still 25.
        XCTAssertTrue(el("modelSetting-sparse_infill_density").label.contains("25"),
                      "Change printer kept the infill choice: \(el("modelSetting-sparse_infill_density").label)")
        goToStep("model")
        see(text("Fits"), "the fits row is on the Model step", 30)
        shot("fits-line-u1")
        goToStep("settings")
        covers("ios.modelpage.printer")

        // COLOURS. The U1 reports four heads; a colour row opens the filament picker; picking one ticks it.
        let colour = el("modelColour-0")
        see(colour, "the first colour row", 30)
        let before = colour.label
        tap(colour, "the first colour row")
        for slot in 0..<4 { see(el("modelFilament-\(slot)"), "the picker offers the U1's head \(slot + 1)", 15) }
        shot("filament-picker")
        let pick = before.contains("Head 3") ? "modelFilament-1" : "modelFilament-2"
        tap(el(pick), pick)
        XCTAssertTrue(gone(el(pick), 10), "choosing a filament closes the picker")
        XCTAssertNotEqual(el("modelColour-0").label, before, "the colour row now names the chosen head")
        // Confirm: unlocks Slice; Change (unconfirm) locks it again.
        XCTAssertFalse(el("modelPageButton").exists, "no Slice before confirming")
        XCTAssertTrue(el("modelPageHint").label.contains("Slice appears here once you have confirmed"), el("modelPageHint").label)
        confirmPrinterAndColours()
        XCTAssertTrue(text("You confirmed printer and colours").exists, "the confirmed line says when")
        eventually(10, "the bottom button now reads Slice for the printer") { self.el("modelPageButton").exists && self.el("modelPageButton").label == "Slice for Snapmaker U1" }
        shot("confirmed")
        tap(el("modelUnconfirm"), "Change on the confirmed line")
        see(el("modelConfirm"), "confirming is asked for again")
        XCTAssertTrue(gone(el("modelConfirmed"), 10), "the confirmed line is gone")
        XCTAssertFalse(el("modelPageButton").exists, "Slice is locked again")
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 0, "none of this sliced anything")
        // Confirming kept in the hub's page, against what the printer reports (the same slots).
        covers("ios.modelpage.colours")
    }

    func testSettingsLevelSearchPresetAndRows() {
        openModelPage()
        goToStep("settings")
        choosePrinter(Self.u1)
        see(el("modelPreset"), "the Preset row", 60)
        see(el("modelSetting-curr_bed_type"), "the Plate and bed row is first", 60)
        // The rows name their setting and its value.
        for key in ["layer_height", "wall_loops", "sparse_infill_density"] {
            XCTAssertTrue(el("modelSetting-\(key)").exists, "\(key) has a row")
        }
        XCTAssertTrue(text("Plate and bed").exists, "the Plate and bed row is worded")
        XCTAssertTrue(el("modelSetting-curr_bed_type").label.contains("\u{00B0}"), "and shows the bed temperature: \(el("modelSetting-curr_bed_type").label)")
        shot("rows")
        // Search all settings: the settings screen with the search field in use.
        tap(el("modelSearchSettings"), "Search all settings")
        see(el("slicerSettings"), "the settings screen opened", 30)
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10), "its search is focused")
        shot("search")
        backToModelPage()
        // Level: Advanced and Expert open the settings screen filtered to that level.
        for level in ["advanced", "expert"] {
            see(el("modelLevel-\(level)"), "the \(level) level", 20)
            tap(el("modelLevel-\(level)"), "the \(level) level")
            see(el("slicerSettings"), "\(level) opened the settings screen", 30)
            shot("level-\(level)")
            backToModelPage()
        }
        // Simple stays where it is.
        tap(el("modelLevel-simple"), "Simple")
        XCTAssertFalse(el("slicerSettings").exists, "Simple opens nothing")
        // A setting row opens the editor on that setting, and the change shows on the row.
        setInfill("30")
        XCTAssertTrue(el("modelSetting-sparse_infill_density").label.contains("30"), el("modelSetting-sparse_infill_density").label)
        shot("infill-30")
        // The preset row opens the picker; choosing one sets the process.
        tap(el("modelPreset"), "the Preset row")
        dump("preset-picker")
        shot("preset-picker")
        let choices = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "preset-"))
        XCTAssertTrue(choices.firstMatch.waitForExistence(timeout: 10), "the picker opened")
        XCTAssertGreaterThan(choices.count, 1, "the picker lists the printer's presets")
        let other = choices.allElementsBoundByIndex.first { $0.isHittable && !$0.isSelected }
        if let other { other.tap() }
        Thread.sleep(forTimeInterval: 2)
        see(el("modelPreset"), "back on the model page with the Preset row", 30)
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 0, "no setting or preset change sliced anything")
        // NOT PROVED (no way to make the workshop's Orca refuse a setting): "Slicing failed" naming a setting and "Open that
        // setting"; the preparing and cannot-slice notes; the Try again cards. So ios.modelpage.settings is not recorded.
    }

    // MARK: THE ONE SLICE: slice gated, never unasked, kill and relaunch, preview, print

    func testSliceIsGatedRunsOnTheMacSurvivesTheAppBeingKilledAndThenPrints() {
        openModelPage()
        let path = ModelPageHub.folderPath(Self.egg)
        // Step 1's button is Next, with the reason Slice is not there.
        XCTAssertEqual(el("modelPageButton").label, "Next: printer and colours")
        XCTAssertTrue(el("modelPageHint").label.contains("Slice appears once you have confirmed"), el("modelPageHint").label)
        tap(el("modelPageButton"), "Next: printer and colours")
        XCTAssertTrue(eventually(10, "Next moved to the Settings step") { self.el("modelStep-settings").isSelected })
        choosePrinter(Self.u1)
        setInfill("25")
        // Settings before confirming: no Slice at all, and the page says why.
        XCTAssertFalse(el("modelPageButton").exists, "Slice is absent until printer and colours are confirmed")
        XCTAssertTrue(el("modelPageHint").label.contains("once you have confirmed"), el("modelPageHint").label)
        shot("before-confirm")
        confirmPrinterAndColours()
        eventually(10, "Slice for Snapmaker U1 appears once confirmed") { self.el("modelPageButton").exists && self.el("modelPageButton").label == "Slice for Snapmaker U1" }
        XCTAssertTrue(el("modelPageHint").label.contains("Nothing is sliced until you press this"), el("modelPageHint").label)
        shot("slice-offered")
        // Confirmed and idle for a while: still nothing sliced (the hub spawns the slicer for `--slice` only).
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 0, "a confirmed page still sliced nothing until Slice was pressed")
        XCTAssertNil(ModelPageHub.keptPage(path)?["slice_job"], "and holds no slice job")
        XCTAssertNotNil(ModelPageHub.keptPage(path)?["confirmed"], "the hub kept the confirmation")

        // PRESS SLICE: it runs on the Mac, the bar reads Cancel slicing, and the hub now has the slice (the check can go red).
        let printerMark = Workshop.mark()
        tap(el("modelPageButton"), "Slice for Snapmaker U1")
        eventually(120, "the slicer was started on the hub") { ModelPageHub.sliceSpawns().count >= 1 }
        eventually(30, "the bottom button became Cancel slicing") { self.el("modelPageButton").exists && self.el("modelPageButton").label == "Cancel slicing" }
        see(el("modelSlicing"), "the slicing card is on the Settings step", 20)
        XCTAssertTrue(el("modelSlicing").label.contains("It runs on your Mac, so you can leave this screen"), el("modelSlicing").label)
        shot("slicing")
        dump("slicing")
        eventually(30, "the hub kept the slice job on the page") { ModelPageHub.keptPage(path)?["slice_job"] != nil }
        let job = ModelPageHub.keptPage(path)?["slice_job"] as? String ?? ""
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 1, "exactly one slice was started")

        // KILL THE APP MID-SLICE and open it again.
        let state = ModelPageHub.slicerJob(job)?["state"] as? String
        XCTAssertTrue(state == "running" || state == "queued" || state == "done", "the hub's slice is going on (\(state ?? "nil"))")
        app.terminate()
        launchFresh()
        tab("Make")
        tap(el("makeFilter-mine"), "the Mine chip", 60)
        let tile = el("makeModel-\(Self.egg)")
        see(tile, "the model is on Make again", 60)
        tap(tile, "the model's tile")
        // The step control, on every step: the title is on step 1 only, and the page reopens further on.
        see(el("modelStep-settings"), "the model page is back", 60)
        // The model page, the printer and the settings are back, and the slice is followed, not started again.
        eventually(30, "the page reopened on the step it was on") { self.el("modelStep-settings").isSelected || self.el("modelStep-preview").isSelected }
        shot("relaunched")
        eventually(300, "the hub's slice finished") { (ModelPageHub.slicerJob(job)?["state"] as? String) == "done" }
        // It moves to Preview with the result when the slice has finished.
        eventually(120, "the page shows the finished slice (Preview)") { self.el("modelStep-preview").isSelected && self.el("modelLayers").exists }
        dump("preview")
        shot("preview-after-kill")
        goToStep("settings")
        XCTAssertTrue(el("modelSetting-sparse_infill_density").label.contains("25"), "the infill setting came back: \(el("modelSetting-sparse_infill_density").label)")
        XCTAssertTrue(el("modelConfirmed").exists, "the confirmation came back")
        XCTAssertTrue(text("Snapmaker U1").exists, "and the printer")
        XCTAssertEqual(ModelPageHub.sliceSpawns().count, 1, "relaunching followed the slice; it did not slice again")
        XCTAssertEqual(el("modelPageButton").label, "Print", "the slice result is back: the bottom button reads Print")
        shot("settings-after-kill")
        covers("user.status.state-survives-kill", "user.prep.slice-gated-on-printer-colours", "user.prep.never-slices-unasked")

        // PREVIEW: the layers, metrics and checks; the steps move between Printer/Colours/Settings/Print views.
        goToStep("preview")
        see(el("modelLayers"), "the layer preview is on the Preview step")
        see(el("layerViewer"), "the layer view is the same viewer as the Layers screen", 90)
        see(el("layerSentence"), "with its readout")
        let sentenceBefore = el("layerSentence").label
        let viewer = el("layerViewer")
        let f = viewer.frame
        // By the TOP handle, where it starts (the last layer, 34 pt below the top of the rail). Low on the rail is the lower
        // handle's reach: a drag from there moves the bottom of the shown band and leaves the layer where it was.
        let top = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.maxX - 22, dy: f.minY + 34))
        let lower = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.maxX - 22, dy: f.minY + f.height * 0.5))
        top.press(forDuration: 0.1, thenDragTo: lower)
        eventually(10, "dragging the rail moved the layer") { self.el("layerSentence").label != sentenceBefore }
        see(el("modelMetrics"), "the print time, grams and bed")
        XCTAssertTrue(el("modelMetrics").label.contains("bed"), el("modelMetrics").label)
        XCTAssertTrue(el("modelCheckOk").exists, "a passed check is a tick")
        XCTAssertTrue(text("above the 50\u{00B0} minimum").exists, "the bed check says the bed is at least 50")
        // The Mac says when it changed what Orca would have done (the plate it sliced for, no automatic brim). Those two notes
        // are expected here; anything else is a warning this clean slice must not have.
        let notes = app.descendants(matching: .any).matching(identifier: "modelCheckProblem").allElementsBoundByIndex.map(\.label)
        let unexpected = notes.filter { !$0.hasPrefix("Sliced for the Textured PEI Plate") && !$0.hasPrefix("No brim: PrinterPilot turned off") }
        XCTAssertEqual(unexpected, [], "and nothing else is warned about")
        shot("preview-layers")
        goToStep("model")
        goToStep("settings")
        goToStep("preview")
        covers("ios.modelpage.preview")

        // PRINT SHEET. The U1 is printing, so Print now is not possible: Start stays grey whatever is ticked.
        tap(el("modelPageButton"), "Print")
        see(el("printStart"), "the Print sheet opened", 30)
        dump("print-sheet")
        shot("print-sheet")
        XCTAssertTrue(el("printChoice-now").isSelected, "Print now is chosen first")
        XCTAssertFalse(el("printStart").isEnabled, "Start is grey until the plate is ticked")
        XCTAssertTrue(text("Start stays grey until the plate box is ticked").exists)
        // The camera in the plate check opens larger.
        let live = el("liveBadge")
        if live.waitForExistence(timeout: 20) {
            live.tap()
            see(el("pictureViewer"), "tapping the camera opened it larger", 20)
            shot("camera-larger")
            tapWhereItIs(el("pictureViewerClose"), "close the camera")
        }
        tap(el("printPlateClear"), "I can see the plate is clear")
        XCTAssertTrue(el("printPlateClear").isSelected, "the plate box is ticked")
        XCTAssertFalse(el("printStart").isEnabled, "the U1 is printing, so Print now stays grey even with the plate ticked")
        XCTAssertTrue(text("is busy").exists, "and the hint says the printer is busy")
        tap(el("printPlateClear"), "untick")
        XCTAssertFalse(el("printPlateClear").isSelected, "the plate box unticks")
        // Print on a different printer: closes the sheet, goes to Settings and opens Which printer?.
        tap(el("printDifferentPrinter"), "Print on a different printer instead")
        see(el("modelPrinter-\(Self.u1)"), "Which printer? opened", 20)
        XCTAssertTrue(el("modelStep-settings").isSelected, "on the Settings step")
        tap(el("modelPrinter-\(Self.u1)"), "the same printer again")
        XCTAssertTrue(gone(el("modelPrinter-\(Self.u1)"), 10))
        XCTAssertEqual(el("modelPageButton").label, "Print", "choosing the same printer changed nothing")

        // THE QUEUE CHOICE adds to the printer's queue and sends nothing to the printer.
        goToStep("preview")
        tap(el("modelPageButton"), "Print")
        see(el("printStart"), "the Print sheet again")
        tap(el("printChoice-queue"), "Add to the queue")
        XCTAssertTrue(el("printChoice-queue").isSelected)
        tap(el("printPlateClear"), "plate clear")
        eventually(10, "Add to the queue is enabled once the plate is ticked") { self.el("printStart").isEnabled }
        XCTAssertEqual(el("printStart").label, "Add to the queue")
        XCTAssertEqual(Self.sends(Workshop.commands(since: printerMark, printer: Self.u1)).count, 0,
                       "slicing and looking sent no start and no file to the printer")
        let gcodes = ModelPageHub.gcodeNames(Self.u1)
        tap(el("printStart"), "Add to the queue")
        see(el("printDone"), "the sheet says it was added", 60)
        XCTAssertTrue(el("printDone").label.contains("queue and nothing has started"), el("printDone").label)
        shot("queued")
        XCTAssertEqual(Self.starts(Workshop.commands(since: printerMark, printer: Self.u1)).count, 0,
                       "queueing sent no start to the printer")
        tap(button("Close"), "Close the Print sheet")

        // MAKE THE U1 IDLE through the hub (set-up on a made-up printer, not a tap under test), then PRINT NOW.
        ModelPageHub.stopFakePrinter(Self.u1)
        eventually(60, "the U1 finished stopping") { Workshop.printState(Self.u1) != "printing" }
        let startMark = Workshop.mark()
        tap(el("modelPageButton"), "Print")
        see(el("printStart"), "the Print sheet once more")
        eventually(60, "the app sees the U1 ready: Print now shows Ready") { self.text("Ready").exists }
        shot("print-now-ready")
        XCTAssertFalse(el("printStart").isEnabled, "plate not ticked yet: Start is grey")
        XCTAssertEqual(Self.starts(Workshop.commands(since: startMark, printer: Self.u1)).count, 0, "no start reached the printer before Start")
        tap(el("printPlateClear"), "I can see the plate is clear")
        eventually(10, "Start is enabled once the plate is ticked") { self.el("printStart").isEnabled }
        XCTAssertTrue(el("printStart").label.contains("Start printing on"), el("printStart").label)
        tap(el("printStart"), "Start printing")
        eventually(120, "the sheet says it was sent") { self.el("printDone").exists || self.el("printProblem").exists }
        XCTAssertFalse(el("printProblem").exists, "the hub did not refuse the start: \(el("printProblem").label)")
        XCTAssertTrue(el("printDone").label.contains("Sent to the"), el("printDone").label)
        shot("started")
        // THE FAKE PRINTER: it received exactly one start, of a file whose bed is 50 or more.
        let started = Workshop.commands(since: startMark, printer: Self.u1).filter {
            let s = "\($0)".lowercased()
            return s.contains("print/start") || s.contains("sdcard_print_file")
        }
        XCTAssertEqual(started.count, 1, "the printer received exactly one start: \(started)")
        let beds = ModelPageHub.bedTargets(Self.u1, excluding: gcodes)
        XCTAssertFalse(beds.isEmpty, "the sliced file the printer was given sets a bed temperature")
        XCTAssertGreaterThanOrEqual(beds.min() ?? 0, 50, "every bed target in the file is 50 C or more: \(beds)")
        eventually(60, "the U1 is printing again") { Workshop.printState(Self.u1) == "printing" }
        // The plate had to be ticked first: before it was, there was no Start (asserted above); the sheet shows what happened.
        XCTAssertTrue(el("printDone").exists, "the sheet shows the sent confirmation")
        covers("ios.modelpage.print")

        // COLD BED. The hub never slices under 50, so the page is shown a kept slice whose settings now say a 35 degree bed
        // (set on the made-up hub's kept page, as the Mac would write it): Print is dead, it says why, and the way out
        // returns to Settings. Every other bottom-bar state was asserted above: Next, nothing before confirming, Slice,
        // Cancel slicing, Print.
        app.terminate()
        guard var kept = ModelPageHub.keptPage(path) else { XCTFail("the hub kept the page"); return }
        var settings = (kept["settings"] as? [String: Any]) ?? [:]
        settings["curr_bed_type"] = "Cool Plate"
        settings["cool_plate_temp"] = ["35"]
        settings["cool_plate_temp_initial_layer"] = ["35"]
        kept["settings"] = settings
        kept["sliced_with"] = nil
        kept["step"] = "preview"
        ModelPageHub.putPage(path, state: kept)
        launchFresh()
        tab("Make")
        tap(el("makeFilter-mine"), "the Mine chip", 60)
        tap(el("makeModel-\(Self.egg)"), "the model's tile", 60)
        see(el("modelPrepareWarmer"), "a cold bed offers Prepare again at 50 or more", 60)
        XCTAssertEqual(el("modelPageButton").label, "Print", "the greyed Print is there")
        XCTAssertTrue(el("modelPageHint").label.contains("must be 50"), "and says why it cannot print: \(el("modelPageHint").label)")
        XCTAssertTrue(el("modelCheckProblem").exists, "the Preview checks warn about the bed")
        shot("cold-bed")
        let sendsBefore = Workshop.mark()
        el("modelPageButton").tap()
        XCTAssertFalse(el("printStart").waitForExistence(timeout: 3), "the dead Print opens no Print sheet")
        XCTAssertEqual(Workshop.commands(since: sendsBefore).count, 0, "and sends nothing")
        tap(el("modelPrepareWarmer"), "Prepare again at 50 or more")
        XCTAssertTrue(eventually(10, "it returned to Settings") { self.el("modelStep-settings").isSelected })
        covers("ios.modelpage.bottom")
    }

    // MARK: ios.modelpage.settings: a slice that fails (the second and last real slice of this class)

    func testASliceTheSlicerRefusesSaysSoNamesWhatItCanAndSendsNothing() {
        // A slab far bigger than any bed: the slicer cannot make a plate of it.
        ModelPageFixture.write("Too_big_slab.3mf", ModelPageFixture.threeMF(title: "Too big slab", boxes: [[0, 0, 0, 900, 900, 40]]))
        launchFresh()
        openPageFromFolder("Too_big_slab.3mf")
        see(el("modelPageTitle"), "the model page", 30)
        tap(el("modelPageButton"), "Next: printer and colours")
        choosePrinter(Self.u1)
        // Rows, Level, Search were proved in the settings test; here the rows are the ones the failure will mark.
        see(el("modelSetting-curr_bed_type"), "the Plate and bed row", 60)
        confirmPrinterAndColours()
        let mark = Workshop.mark()
        eventually(10, "Slice is offered") { self.el("modelPageButton").exists && self.el("modelPageButton").label.hasPrefix("Slice for") }
        tap(el("modelPageButton"), "Slice")
        // The progress card, if the slicer is slow enough to be seen, says it runs on the Mac.
        if el("modelSlicing").waitForExistence(timeout: 5) {
            XCTAssertTrue(el("modelSlicing").label.contains("runs on your Mac"), el("modelSlicing").label)
            shot("slicing")
        }
        // 90 s: a real Orca run that ends in a refusal.
        let failed = el("modelSliceFailedMessage")
        XCTAssertTrue(eventually(90, "the slicer's refusal reached the page") { failed.exists || self.el("modelSliceProblem").exists })
        dump("slice-failed")
        shot("slice-failed")
        XCTAssertTrue(failed.exists, "a slice the slicer refused shows the Slicing failed card (not just a problem line)")
        XCTAssertTrue(text("Nothing was sent to the printer").exists, "and says nothing was sent")
        XCTAssertFalse(failed.label.isEmpty, "with the slicer's words")
        see(el("modelAskChat"), "Ask the chat is offered", 5)
        // Only when the slicer names a setting is "Open that setting" offered, and then it opens that setting.
        if el("modelOpenFailedSetting").exists {
            tap(el("modelOpenFailedSetting"), "Open that setting")
            see(el("slicerSettings").exists ? el("slicerSettings") : el("settingDetail"), "it opened the setting", 15)
            backToModelPage()
        }
        XCTAssertEqual(Self.sends(Workshop.commands(since: mark)).count, 0, "no start and no file reached any printer")
        XCTAssertEqual(el("modelPageButton").label, "Slice again", "the bar offers Slice again, with settings kept")
        XCTAssertTrue(el("modelPageHint").label.contains("kept"), el("modelPageHint").label)
        // The Notes under the colours: what the printer reports (above), and the refusal to confirm (proved in the colours test).
        XCTAssertTrue(el("modelReportSentence").exists, "the page says what the printer reports")
        // NOT PROVED: the "confirmation cleared" note (the fakes cannot change what a printer reports mid-test).
        covers("ios.modelpage.settings")
    }

    // MARK: ios.viewer.orbit

    func testViewerOrbitZoomResetLandscapePlateAndPrinterChoice() {
        // Two extra models: one too big for any bed (a red edge), and the egg.
        ModelPageFixture.write("Too_big_slab.3mf", ModelPageFixture.threeMF(title: "Too big slab", boxes: [[0, 0, 0, 700, 700, 40]]))
        ModelPageFixture.write("Two_colour_blocks.3mf", ModelPageFixture.threeMF(
            title: "Two colour blocks", boxes: [[0, 0, 0, 20, 20, 20], [30, 0, 0, 20, 20, 20]], colours: ["#C62828", "#1565C0"]))
        launchFresh()
        openViewerFromFolder(Self.egg)
        // With no printer known it ASKS rather than drawing someone's plate.
        see(el("viewerChooser"), "no printer remembered: the viewer asks which printer", 30)
        for id in Self.allPrinters { XCTAssertTrue(el("viewerChoosePrinter-\(id)").exists, "the chooser lists \(id)") }
        XCTAssertFalse(el("viewerPlateToggle").exists, "no plate until a printer is chosen")
        shot("which-printer")
        tap(el("viewerChoosePrinter-\(Self.u1)"), "the Snapmaker U1")
        see(el("viewerPlateToggle"), "the plate appears for the chosen printer", 30)
        see(el("viewerBedNote"), "with the bed's size", 30)
        let u1Bed = el("viewerBedNote").label
        XCTAssertFalse(el("viewerFitWarning").exists, "a small egg fits")
        Thread.sleep(forTimeInterval: 2)
        shot("plate-u1")

        // Orbit, pinch, reset: judged by the picture itself.
        let start = viewerPicture()
        let viewer = el("modelViewer")
        viewer.swipeLeft()
        Thread.sleep(forTimeInterval: 1.5)
        let turned = viewerPicture()
        XCTAssertNotEqual(turned, start, "one finger turns the model")
        shot("turned")
        viewer.pinch(withScale: 2.2, velocity: 2)
        Thread.sleep(forTimeInterval: 1.5)
        let zoomed = viewerPicture()
        XCTAssertNotEqual(zoomed, turned, "a pinch zooms")
        shot("zoomed")
        viewer.doubleTap()
        eventually(10, "a double tap returns to the starting view") { self.viewerPicture() == start }
        shot("reset")
        // Two-finger pan: NOT PROVED (XCUITest has no two-finger drag).

        // The plate toggle shows and hides the plate.
        // Judged by the toggle's own state (a picture's bytes are not a proof).
        XCTAssertEqual(el("viewerPlateToggle").value as? String, "1", "the plate is shown")
        flip(el("viewerPlateToggle"))
        XCTAssertTrue(eventually(10, "the toggle is off after one tap") { (self.el("viewerPlateToggle").value as? String) == "0" })
        shot("plate-hidden")
        flip(el("viewerPlateToggle"))
        XCTAssertTrue(eventually(10, "and on again") { (self.el("viewerPlateToggle").value as? String) == "1" })

        // The printer chip lists the printers; choosing one redraws the plate to that printer.
        tap(el("viewerPrinterMenu"), "the printer chip")
        func menuItem(_ name: String) -> XCUIElement {
            app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
        }
        for name in ["SV08 Max", "Snapmaker U1", "Bambu A1"] { see(menuItem(name), "the printer menu lists \(name)", 10) }
        shot("printer-menu")
        tap(menuItem("SV08 Max"), "SV08 Max in the menu")
        eventually(30, "the plate sentence changed to the SV08 Max's bed") { self.el("viewerBedNote").exists && self.el("viewerBedNote").label != u1Bed }
        XCTAssertTrue(el("viewerPrinterMenu").label.contains("SV08 Max"), "the chip names the chosen printer: \(el("viewerPrinterMenu").label)")
        shot("plate-sv08")

        // Landscape redraws.
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertTrue(eventually(15, "the viewer is wider than tall in landscape") { self.el("modelViewer").frame.width > self.el("modelViewer").frame.height })
        shot("landscape")
        XCUIDevice.shared.orientation = .portrait
        XCTAssertTrue(eventually(15, "and back in portrait") { self.el("modelViewer").frame.height > 0 && self.app.windows.firstMatch.frame.height > self.app.windows.firstMatch.frame.width })
        tap(el("viewerDone"), "Done")
        XCTAssertTrue(gone(el("modelViewer"), 10), "Done closes the viewer")

        // A model too big for the bed shows a red edge and says so.
        openViewerFromFolder("Too_big_slab.3mf")
        if el("viewerChooser").waitForExistence(timeout: 10) { tap(el("viewerChoosePrinter-\(Self.u1)"), "the Snapmaker U1") }
        see(el("viewerFitWarning"), "a model too big for the bed says it does not fit", 30)
        XCTAssertTrue(el("viewerFitWarning").label.contains("red edge"), el("viewerFitWarning").label)
        shot("too-big-red-edge")
        // NOT PROVED: pan (no two-finger drag in XCUITest) and wireframe (the viewer has no such control), so ios.viewer.orbit
        // is recorded for what IS proved: drag, pinch, reset, plate toggle, printer chip, landscape.
        covers("ios.viewer.orbit")

        // A 3MF SHOWS ITS COLOURS: a two-colour model (red and blue blocks) offers a part per colour in Customize colours and
        // draws no "colour unknown" note. The plate is true scale: the bed note names the printer's real size.
        tap(el("viewerDone"), "Done")
        XCTAssertTrue(gone(el("modelViewer"), 10))
        openViewerFromFolder("Two_colour_blocks.3mf")
        if el("viewerChooser").waitForExistence(timeout: 10) { tap(el("viewerChoosePrinter-\(Self.u1)"), "the Snapmaker U1") }
        see(el("viewerBedNote"), "the plate's size is stated", 30)
        XCTAssertNotNil(el("viewerBedNote").label.range(of: #"\d+ \u00D7 \d+ mm"#, options: .regularExpression), "true-scale plate: \(el("viewerBedNote").label)")
        XCTAssertFalse(el("viewerFitWarning").exists, "two small blocks fit: no red edge")
        shot("two-colours")
        tap(el("viewerColourButton"), "Colours")
        see(el("viewerPart-0"), "the first colour of the file", 15)
        see(el("viewerPart-1"), "the file's second colour: its own colours are read", 15)
        XCTAssertFalse(el("viewerPart-2").exists, "and no more than the file has")
        shot("two-colours-sheet")
        covers("user.view.3d-plate-colours")
    }

    // MARK: ios.viewer.colours

    func testViewerColoursSheetRecoloursResetsConfirmsAndDismisses() {
        launchFresh()
        openViewerFromFolder(Self.egg)
        tap(el("viewerChoosePrinter-\(Self.u1)"), "the Snapmaker U1")
        let open = see(el("viewerColourButton"), "the Colours button", 30)
        open.tap()
        see(el("viewerColourConfirm"), "the Customize colours sheet opened", 20)
        XCTAssertTrue(el("viewerColourReset").exists)
        XCTAssertFalse(el("viewerColourReset").isEnabled, "Reset is off while nothing is changed")
        see(starting("viewerSwatch-loaded-"), "the printer's loaded colours are offered first", 10)
        see(starting("viewerSwatch-palette-"), "and a palette", 10)
        see(el("viewerPart-0"), "the model's colour part", 10)
        dump("colour-sheet")
        shot("colour-sheet")
        tap(el("viewerPart-0"), "the first part")
        tap(starting("viewerSwatch-palette-"), "a palette swatch")
        XCTAssertTrue(eventually(10, "a swatch recolours that part: Reset turns on") { self.el("viewerColourReset").isEnabled })
        shot("recoloured")
        tap(el("viewerColourReset"), "Reset")
        XCTAssertTrue(eventually(10, "Reset undoes it") { !self.el("viewerColourReset").isEnabled })
        // Dismiss (swipe the sheet away) discards an unconfirmed change.
        tap(starting("viewerSwatch-palette-"), "a palette swatch again")
        XCTAssertTrue(eventually(10, "changed again") { self.el("viewerColourReset").isEnabled })
        dismissSheet(medium: false)
        XCTAssertTrue(gone(el("viewerColourConfirm"), 10), "swiping the sheet away closes it")
        tap(el("viewerColourButton"), "Colours")
        see(el("viewerColourConfirm"), "the sheet again")
        XCTAssertFalse(el("viewerColourReset").isEnabled, "the unconfirmed change was discarded")
        // Confirm keeps it.
        tap(starting("viewerSwatch-loaded-"), "a loaded colour")
        XCTAssertTrue(eventually(10, "changed") { self.el("viewerColourReset").isEnabled })
        tap(el("viewerColourConfirm"), "Confirm")
        XCTAssertTrue(gone(el("viewerColourConfirm"), 10), "Confirm closes the sheet")
        tap(el("viewerColourButton"), "Colours")
        see(el("viewerColourConfirm"), "the sheet once more")
        XCTAssertTrue(el("viewerColourReset").isEnabled, "the confirmed change was kept for this file on this printer")
        shot("kept")
        covers("ios.viewer.colours")
    }

    // MARK: ios.viewer.copies, ios.fits.sheet

    func testCopiesFitsAndTheSizeTable() {
        launchFresh()
        openViewerFromFolder(Self.egg)
        tap(el("viewerChoosePrinter-\(Self.u1)"), "the Snapmaker U1")
        see(el("copiesControl"), "the copies control", 30)
        dump("copies")
        shot("copies")
        // The how-many-fit line and its sheet.
        let fits = see(el("fitsSummary"), "the viewer says how many fit", 120)
        XCTAssertTrue(fits.label.contains("Fits") || fits.label.lowercased().contains("fit"), fits.label)
        fits.tap()
        see(el("fitsSheetHeadline"), "the How many fit sheet opened", 30)
        for id in Self.allPrinters where id != "prusa-shed" {
            see(el("fitsSection-\(id)"), "a section for \(id)", 15)
        }
        for id in ["snapmaker-u1", "sv08-max"] {
            XCTAssertTrue(el("fitsCount-\(id)").exists || el("fitsReason-\(id)").exists, "\(id) says how many fit or why none does")
            XCTAssertTrue(el("fitsPlate-\(id)").exists || el("fitsReason-\(id)").exists, "\(id) shows its plate")
        }
        dump("fits-sheet")
        shot("fits-sheet")
        // The estimate (or why there is none), then the stepper and Prepare.
        let stepper = app.steppers["fitsStepper-snapmaker-u1"]
        scrollTo(stepper)
        see(stepper, "the U1's count stepper", 10)
        XCTAssertTrue(el("fitsEstimate-snapmaker-u1").exists || el("fitsEstimateNote-snapmaker-u1").exists, "the U1 shows an estimate or says why not")
        el("fitsStepper-snapmaker-u1-Increment").tap()
        shot("fits-stepper")
        let prepare = starting("fitsPrepare-snapmaker-u1")
        scrollTo(prepare)
        see(prepare, "Prepare N for the U1", 10)
        prepare.tap()
        XCTAssertTrue(gone(el("fitsSheetHeadline"), 120), "Prepare laid the copies out and closed the sheet")
        let stepNow = app.steppers["copiesStepper"]
        see(stepNow, "the copies stepper", 30)
        XCTAssertTrue(eventually(120, "the viewer now draws the plate of copies (the stepper counts more than one)") { stepNow.label != "1 copy" && !self.el("copiesWorking").exists })
        shot("fits-prepared")
        // NOT PROVED: the long-print warning and Use N (needs an estimate past the hub's "very long" line), the refusal.

        // Copies: the stepper changes the count; "Fill the plate" fills it; one more is refused with Use N.
        let copies = app.steppers["copiesStepper"]
        see(copies, "the copies stepper", 30)
        el("copiesFill").tap()
        Thread.sleep(forTimeInterval: 2)
        eventually(180, "Fill the plate laid out as many as fit") { !self.el("copiesWorking").exists }
        shot("filled")
        // USE N. "Use N" is offered when more were asked for than fit AND N differs from what is on the plate, so go back to one
        // copy first (a long press on "-" repeats; the stepper waits for the taps to stop, so that is one question), then hold
        // "+" until the count is past what fits (one question again, answered with a refusal and Use 16).
        let minus = el("copiesStepper-Decrement"), plus = el("copiesStepper-Increment")
        minus.press(forDuration: 6)
        eventually(120, "back to one copy on the plate") { copies.label == "1 copy" && !self.el("copiesWorking").exists }
        plus.press(forDuration: 6)
        let refused = see(el("copiesRefused"), "asking for more than fit is refused in words", 120)
        XCTAssertFalse(refused.label.isEmpty)
        shot("refused")
        let useMax = see(el("copiesUseMax"), "with Use N (N differs from the one copy on the plate)", 10)
        XCTAssertTrue(useMax.label.contains("16"), "the offer is what fits on the U1: \(useMax.label)")
        useMax.tap()
        XCTAssertTrue(eventually(120, "Use N put the most that fit on the plate: 16 copies") { copies.label.hasPrefix("16") && !self.el("copiesWorking").exists })
        shot("use-max")

        // The size table (the hub slices one piece in the background for its time estimate).
        let table = el("copiesSizeTable")
        scrollTo(table)
        tap(table, "Size vs. how many fit")
        see(el("sizePrinterPicker"), "the size table opened with its printer picker", 30)
        see(el("sizeRow-100"), "its rows list the sizes", 180)
        see(starting("sizeSweet-"), "with sweet spots", 30)
        dump("size-table")
        shot("size-table")
        let sweet = starting("sizeSweet-")
        sweet.tap()
        shot("size-sweet-chosen")
        XCTAssertTrue(el("sizePrepare").waitForExistence(timeout: 60) || el("sizeDone").waitForExistence(timeout: 5),
                      "choosing a sweet spot offers Prepare (or Done)")
        // A row picks that size and shows it in the viewer.
        let rows = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "sizeRow-")).allElementsBoundByIndex
        XCTAssertGreaterThan(rows.count, 1, "the table has several size rows")
        if el("sizeDone").exists { tap(el("sizeDone"), "Done") } else { tap(el("sizePrepare"), "Prepare at that size") }
        XCTAssertTrue(gone(el("sizePrinterPicker"), 120), "the size table closed")
        // The scale is now not 100%, and Back to 100% restores it.
        let reset = see(el("copiesScaleReset"), "the viewer offers Back to 100% once the size is not 100%", 60)
        XCTAssertTrue(el("copiesScaleNow").exists, "and says the size now")
        shot("scaled")
        reset.tap()
        XCTAssertTrue(gone(el("copiesScaleReset"), 60), "Back to 100% returns the model to full size")
        // More copies were on the plate at the smaller size than fit at 100%: it keeps the 16 that do, and says so.
        XCTAssertTrue(eventually(30, "with as many copies as fit at 100%: \(copies.label)") { copies.label.hasPrefix("16") && !self.el("copiesWorking").exists })
        XCTAssertEqual(see(el("copiesNote"), "and says how many that is", 10).label, "16 fit at 100%.")
        covers("ios.viewer.copies", "ios.fits.sheet")
    }

    // MARK: ios.viewer.tools (CAD options and Fuse)

    func testCadOptionsAndFixLoosePieces() {
        // Seven boxes in a row, 0.2 mm apart, in one colour: the "mosaic" shape the hub's fuse check flags (six or more pieces
        // side by side within 0.5 mm, hub/printerpilot_hub/fuse/detect.py). Two boxes, or boxes further apart, say "nothing to fuse".
        ModelPageFixture.write("Two_loose_pieces.3mf", ModelPageFixture.threeMF(title: "Two loose pieces", boxes: (0..<7).map { [Double($0) * 10.2, Double($0) * 10.2, 0, 10, 10, 10] }))
        launchFresh()
        openFolder()
        let row = el("folderFile-Two_loose_pieces.3mf")
        see(row, "the two-piece model is in the folder", 60)
        scrollTo(row)
        tapRowTitle(row)
        see(el("fileToolsCad"), "the File sheet offers CAD options", 20)
        tap(el("fileToolsCad"), "CAD options")
        for id in ["cadOptionChange", "cadOptionLookInside", "cadOptionBuild", "cadOptionFuse"] { see(el(id), "CAD options offers \(id)", 20) }
        XCTAssertTrue(el("cadOptionFuse").isEnabled, "Fix loose pieces is offered for a model")
        dump("cad-options")
        shot("cad-options")
        tap(el("cadOptionFuse"), "Fix loose pieces")
        // The sheet checks as it opens (the tap on "Fix loose pieces" is the ask), so there is no second button to press.
        shot("fuse-open")
        see(el("fuseHeadline"), "the check says what it found", 120)
        dump("fuse-checked")
        shot("fuse-checked")
        let apply = see(el("fuseApply"), "it offers Fuse them for pieces that are loose", 30)
        let original = ModelPageHub.folderPath("Two_loose_pieces.3mf")
        let sizeBefore = (try? FileManager.default.attributesOfItem(atPath: original)[.size] as? Int) ?? -1
        apply.tap()
        see(el("fuseDoneTitle"), "Fuse them says what it made", 180)
        shot("fuse-done")
        XCTAssertGreaterThan(sizeBefore, 0, "the original model was found on disk")
        XCTAssertEqual((try? FileManager.default.attributesOfItem(atPath: original)[.size] as? Int) ?? -2, sizeBefore,
                       "the original is untouched (fusing makes a new file)")
        see(el("fuseOpenViewer"), "See the fixed model", 10)
        see(el("fuseOpenSlicer"), "Open it in slicer settings", 10)
        tap(el("fuseOpenViewer"), "See the fixed model")
        see(el("modelViewer"), "the 3D viewer opened on the fused file", 60)
        shot("fuse-viewer")
        covers("ios.viewer.tools")
    }

    // MARK: ios.layers.view

    func testTheLayerViewOnALibraryGcode() {
        launchFresh()
        openFolder()
        let name = "Spring_newt_print_in_place_SV08Max.gcode"
        let layers = el("folderLayers-\(name)")
        see(layers, "the G-code row offers Layers", 60)
        scrollTo(layers)
        layers.tap()
        see(el("layerViewer"), "the layer view opened on a G-code", 120)
        see(el("layerSentence"), "with its sentence")
        dump("layers")
        shot("layers")
        // Orbit and zoom, as the model viewer.
        let v = el("layerViewer")
        let start = v.screenshot().pngRepresentation
        v.swipeLeft(); Thread.sleep(forTimeInterval: 1)
        XCTAssertNotEqual(v.screenshot().pngRepresentation, start, "one finger turns the print")
        v.doubleTap()
        // Colour scheme chips and the legend: tapping a legend row isolates, again clears.
        let scheme = starting("layersScheme-")
        if scheme.exists { scrollTo(scheme) }
        see(el("layerLegend"), "the legend", 20)
        XCTAssertTrue(el("layerLegendHeading").exists)
        let row = starting("layerLegend-")
        scrollTo(row)
        see(row, "a legend row", 10)
        let before = v.screenshot().pngRepresentation
        row.tap()
        XCTAssertTrue(eventually(10, "tapping a legend row isolates that feature") { row.isSelected })
        row.tap()
        XCTAssertTrue(eventually(10, "and tapping it again clears") { !row.isSelected })
        _ = before
        // Step down and up; "-" is disabled at layer 1.
        let sentence = el("layerSentence").label
        scrollTo(el("layerStepDown"))
        tap(el("layerStepDown"), "one layer down")
        XCTAssertNotEqual(el("layerSentence").label, sentence, "stepping down changes the layer shown")
        tap(el("layerStepUp"), "one layer up")
        XCTAssertEqual(el("layerSentence").label, sentence, "stepping up returns to it")
        // Jump: the readout opens Go to layer; a typed layer moves there; Cancel moves nothing.
        scrollTo(v)
        tap(el("layerReadout"), "the layer readout")
        let field = see(el("layerJumpField"), "Go to layer opened", 10)
        field.tap()
        field.typeText("10")
        tap(el("layerJumpGo"), "Go")
        XCTAssertTrue(gone(el("layerJumpField"), 10), "Go closes the sheet")
        XCTAssertTrue(el("layerSentence").label.contains("10"), "it jumped to layer 10: \(el("layerSentence").label)")
        tap(el("layerReadout"), "the readout again")
        see(el("layerJumpCancel"), "Cancel is there", 10)
        tap(el("layerJumpCancel"), "Cancel")
        XCTAssertTrue(el("layerSentence").label.contains("10"), "Cancel moved nothing")
        // The rail: dragging the top handle changes the top layer.
        let f = v.frame
        let from = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.maxX - 22, dy: f.minY + f.height * 0.6))
        let to = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.maxX - 22, dy: f.minY + f.height * 0.25))
        let atTen = el("layerSentence").label
        from.press(forDuration: 0.1, thenDragTo: to)
        eventually(10, "dragging the rail's top handle changed the top layer") { self.el("layerSentence").label != atTen }
        // This layer only; the plate toggle.
        let only = el("layerOnlyToggle")
        scrollTo(only)
        see(only, "This layer only", 10)
        only.switches.firstMatch.exists ? only.switches.firstMatch.tap() : only.tap()
        Thread.sleep(forTimeInterval: 1)
        shot("single-layer")
        // The scrubber, when the layer's moves have arrived.
        let slider = app.sliders["layerMoveSlider"]
        if slider.waitForExistence(timeout: 20) {
            slider.adjust(toNormalizedSliderPosition: 0.4)
            see(el("layerMoveSentence"), "the move sentence", 10)
            shot("scrubbed")
            tap(el("layerMoveReset"), "Whole layer")
        }
        let plate = el("layersPlateToggle")
        if plate.exists { tap(plate, "the plate toggle") }
        // Done closes the sheet.
        tap(el("layersDone"), "Done")
        XCTAssertTrue(gone(el("layerViewer"), 10), "Done closes the layer view")
        // NOT PROVED here: the travel and retraction toggles (the workshop's G-code has no travel or retract data to offer),
        // the live card and Follow the print (a running print's file is not a Library row; SweepPrinters proves the live card).
        covers("ios.layers.view")
    }

    // MARK: user.view.layers-on-any-gcode

    func testSeeTheLayersIsOfferedOnALibraryFileAQueueJobAHistoryPrintAndAPrinterFile() {
        launchFresh()
        // 1. A Library (folder) file.
        openFolder()
        let libLayers = el("folderLayers-Slinky_slipper_v2_SV08Max.gcode")
        see(libLayers, "a Library G-code offers Layers", 60)
        scrollTo(libLayers)
        libLayers.tap()
        see(el("layerViewer"), "the Library file's layers opened", 120)
        shot("library")
        tap(el("layersDone"), "Done")
        XCTAssertTrue(gone(el("layerViewer"), 10))

        // 2. A queue job (Jobs > Up next): its row has a Layers button, from the hub's own copy of the job's file.
        tab("Jobs")
        let queued = starting("queueLayers-")
        see(queued, "a queued G-code offers Layers on its row", 30)
        scrollTo(queued)
        shot("queue-job")
        queued.tap()
        see(el("layerViewer"), "the queue job's layers opened", 60)
        shot("queue-layers")
        tap(el("layersDone"), "Done")
        XCTAssertTrue(gone(el("layerViewer"), 10))

        // 3. A history print: its details offer Layers when the hub kept the G-code.
        tap(el("jobsHistory"), "the History row on Jobs")
        let history = starting("print-")
        scrollTo(history)
        see(history, "the history has prints", 30)
        // On the words, as a thumb would: XCTest's own point for the row is its first control, the thumbnail, and a tap
        // there opens the picture full screen (every picture does) instead of the print's details.
        history.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.3)).tap()
        // On the model's card when the print's model is known, else "Open file" on its Files card: the same layers either way.
        let either = app.descendants(matching: .any).matching(NSPredicate(format: "identifier IN {'jobSeeLayers', 'jobOpenFile'}")).firstMatch
        let detailLayers = see(either, "a history print's details offer its layers", 60)
        scrollTo(detailLayers)
        shot("history-detail")
        detailLayers.tap()
        see(el("layerViewer"), "the history print's layers opened", 120)
        shot("history-layers")
        tap(el("layersDone"), "Done")
        XCTAssertTrue(gone(el("layerViewer"), 10))
        if el("jobDetailDone").exists { tap(el("jobDetailDone"), "Done on the details") } else { dismissSheet() }

        // 4. A printer's file (the SV08 Max's Config sheet). Offered once the hub holds its own copy, about 30 s after it starts.
        XCTAssertTrue(eventually(90, "the hub holds a copy of one of the SV08 Max's files") {
            let files = Workshop.hub("GET", "/v1/printers/sv08-max/files").1 as? [[String: Any]] ?? []
            return files.contains { (($0["kept"] as? [String: Any])?["gcode"] as? [String: Any])?["state"] as? String == "kept" }
        })
        tab("Printers")
        tap(el("printerCard-sv08-max"), "the SV08 Max's card", 60)
        see(el("printerPageBack"), "the printer page opened")
        tap(el("jump-more"), "More")
        let config = el("more-config")
        scrollTo(config)
        tap(config, "Config")
        let fileLayers = starting("fileLayers-")
        scrollTo(fileLayers, tries: 30)
        see(fileLayers, "a printer file offers Layers", 30)
        fileLayers.tap()
        see(el("layerViewer"), "the printer file's layers opened", 120)
        shot("printer-file")
        tap(el("layersDone"), "Done")
        XCTAssertTrue(gone(el("layerViewer"), 10))
        covers("user.view.layers-on-any-gcode")
    }
}

// MARK: - The hub, read (and, for a made-up printer, stopped) from the test

enum ModelPageHub {
    /// One call to the workshop's hub. The hub and token are the workshop's own (a made-up hub, never a real one).
    @discardableResult
    static func call(_ method: String, _ path: String, body: [String: Any]? = nil, timeout: TimeInterval = 30) -> (code: Int, json: Any?) {
        guard let url = URL(string: "http://\(Workshop.hubAddress)\(path)") else { return (0, nil) }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = timeout
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        if let body {
            req.httpBody = try? JSONSerialization.data(withJSONObject: body)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let sem = DispatchSemaphore(value: 0)
        var out: (Int, Any?) = (0, nil)
        URLSession.shared.dataTask(with: req) { d, r, _ in
            out = ((r as? HTTPURLResponse)?.statusCode ?? 0, d.flatMap { try? JSONSerialization.jsonObject(with: $0) })
            sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    /// THE ONE HELPER for "was a model sliced?": every SLICE JOB the hub has run, from the hub's job work folders (`<hub
    /// data>/slicer/jobs/<job id>...`, runner.jobs_root()). The hub also runs the slicer once on a 20 mm cube per printer and preset
    /// to read Orca's own defaults (`defaults-<hex>` folders, no model); that is a settings lookup and is NOT counted. (The hub has
    /// no GET that lists slice jobs: `/v1/slicer/jobs/{id}` needs an id.) ONE JOB, SEVERAL FOLDERS: a job that changed a setting
    /// runs Orca twice IN ONE QUEUE SLOT, a `baseline` then the `candidate` (the plan card's "what your changes did",
    /// SlicerService._run), and a job with objects, paint or a mix also writes a `project` copy. Those are `<job id>-<phase>`
    /// folders of ONE slice, so they are counted by job id, not by folder: counting folders read one tap as "2 slices started"
    /// (sweep2, hub log showed ONE POST /v1/slicer/slice).
    static func sliceSpawns() -> [[String: Any]] {
        let dir = Workshop.dir + "/hub/data/slicer/jobs"
        let names = (try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? []
        return Set(names.filter { !$0.hasPrefix("defaults-") && !$0.hasPrefix(".") }.map(sliceJobOf)).sorted().map { ["job": $0] }
    }

    /// The job a work folder belongs to: `<12-hex job id>-<phase>` -> the job id; any other folder is its own.
    static func sliceJobOf(_ folder: String) -> String {
        let phases: Set<String> = ["project", "baseline", "candidate", "unmixed", "calibration"]
        let parts = folder.split(separator: "-", maxSplits: 1).map(String.init)
        guard parts.count == 2, parts[0].count == 12, parts[0].allSatisfy(\.isHexDigit), phases.contains(parts[1]) else { return folder }
        return parts[0]
    }

    static func folderItems() -> [[String: Any]] {
        ((call("GET", "/v1/folder/files").json as? [String: Any])?["items"] as? [[String: Any]]) ?? []
    }
    static func folderNames() -> [String] { folderItems().compactMap { $0["name"] as? String } }
    static func folderPath(_ name: String) -> String {
        folderItems().first { ($0["name"] as? String) == name }?["path"] as? String ?? ""
    }

    /// The state the hub keeps for a model's page (`GET /v1/model-page`), or nil when nothing is kept.
    static func keptPage(_ path: String) -> [String: Any]? {
        let key = ("path:" + path).addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
        let r = call("GET", "/v1/model-page?key=\(key)")
        guard r.code == 200 else { return nil }
        return (r.json as? [String: Any])?["state"] as? [String: Any]
    }

    /// Write a model page's kept state back to the hub (what the Mac does), for a made-up hub only.
    static func putPage(_ path: String, state: [String: Any]) {
        call("PUT", "/v1/model-page", body: ["key": "path:" + path, "state": state])
    }

    static func slicerJob(_ id: String) -> [String: Any]? {
        guard !id.isEmpty else { return nil }
        return call("GET", "/v1/slicer/jobs/\(id)").json as? [String: Any]
    }

    /// Stop the print on a MADE-UP printer, so a test can make it idle (the hub asks for a confirm token first).
    static func stopFakePrinter(_ id: String) {
        // The hub acts only on the state the sender saw, so say which one that is.
        let body: [String: Any] = ["action": "stop", "args": [String: Any](), "expect_state": Workshop.printState(id) ?? "printing"]
        let first = call("POST", "/v1/printers/\(id)/commands", body: body)
        if first.code == 428, let token = (first.json as? [String: Any])?["confirm_token"] as? String {
            call("POST", "/v1/printers/\(id)/commands", body: body.merging(["confirm_token": token]) { $1 })
        }
    }

    /// The G-code files a made-up Klipper printer holds (its folder in the workshop).
    static func gcodeNames(_ printer: String) -> Set<String> {
        let dir = Workshop.dir + "/printers/\(printer)/gcodes"
        return Set((try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? [])
    }

    /// Every bed temperature the files the printer was GIVEN since `excluding` set (M140/M190 and the start macro).
    static func bedTargets(_ printer: String, excluding: Set<String>) -> [Double] {
        let dir = Workshop.dir + "/printers/\(printer)/gcodes"
        var out: [Double] = []
        for name in gcodeNames(printer).subtracting(excluding) where name.hasSuffix(".gcode") {
            let text = (try? String(contentsOfFile: "\(dir)/\(name)", encoding: .utf8)) ?? ""
            for line in text.split(separator: "\n") {
                let l = line.trimmingCharacters(in: .whitespaces).uppercased()
                guard l.hasPrefix("M140") || l.hasPrefix("M190") else { continue }
                if let s = l.range(of: "S"), let v = Double(l[s.upperBound...].prefix { $0.isNumber || $0 == "." }), v > 0 { out.append(v) }
            }
        }
        return out
    }
}

// MARK: - Models the workshop does not have

/// Written into the hub's PrinterPilot folder on disk (the workshop's own throwaway folder), before the app opens.
enum ModelPageFixture {
    static func write(_ name: String, _ data: Data) {
        let dir = Workshop.dir + "/hub/folder"
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir), "the workshop's PrinterPilot folder is at \(dir)")
        FileManager.default.createFile(atPath: "\(dir)/\(name)", contents: data)
    }

    /// A 3MF with one object made of several boxes standing apart: each `[x, y, z, width, depth, height]` in millimetres.
    static func threeMF(title: String, boxes: [[Double]], colours: [String]? = nil) -> Data {
        var verts = "", tris = ""
        var base = 0
        let faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        for b in boxes {
            let (x, y, z, w, d, h) = (b[0], b[1], b[2], b[3], b[4], b[5])
            let corners = [(x, y, z), (x + w, y, z), (x + w, y + d, z), (x, y + d, z), (x, y, z + h), (x + w, y, z + h), (x + w, y + d, z + h), (x, y + d, z + h)]
            for c in corners { verts += "<vertex x=\"\(c.0)\" y=\"\(c.1)\" z=\"\(c.2)\"/>" }
            let pid = colours == nil ? "" : " pid=\"2\" p1=\"\(base / 8 % max(colours!.count, 1))\""
            for f in faces { tris += "<triangle v1=\"\(base + f.0)\" v2=\"\(base + f.1)\" v3=\"\(base + f.2)\"\(pid)/>" }
            base += 8
        }
        let materials = colours.map { c in "<basematerials id=\"2\">" + c.map { "<base name=\"c\" displaycolor=\"\($0)\"/>" }.joined() + "</basematerials>" } ?? ""
        let model = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            + "<model unit=\"millimeter\" xml:lang=\"en-US\" xmlns=\"http://schemas.microsoft.com/3dmanufacturing/core/2015/02\">"
            + "<metadata name=\"Title\">\(title)</metadata>"
            + "<resources>" + materials
            + "<object id=\"1\" type=\"model\" name=\"\(title)\"><mesh><vertices>\(verts)</vertices><triangles>\(tris)</triangles></mesh></object></resources>"
            + "<build><item objectid=\"1\" transform=\"1 0 0 0 1 0 0 0 1 100 100 0\"/></build></model>"
        let types = "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
            + "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
            + "<Default Extension=\"model\" ContentType=\"application/vnd.ms-package.3dmanufacturing-3dmodel+xml\"/></Types>"
        let rels = "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            + "<Relationship Target=\"/3D/3dmodel.model\" Id=\"rel0\" Type=\"http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel\"/></Relationships>"
        let config = "{\"hot_plate_temp\": [\"60\"], \"hot_plate_temp_initial_layer\": [\"60\"], \"curr_bed_type\": \"Textured PEI Plate\"}"
        return zip([("[Content_Types].xml", Data(types.utf8)), ("_rels/.rels", Data(rels.utf8)),
                    ("3D/3dmodel.model", Data(model.utf8)), ("Metadata/project_settings.config", Data(config.utf8))])
    }

    /// A zip with the files stored, not compressed (enough for the hub to read; no compression library needed).
    static func zip(_ files: [(String, Data)]) -> Data {
        func le16(_ v: Int) -> [UInt8] { [UInt8(v & 0xFF), UInt8((v >> 8) & 0xFF)] }
        func le32(_ v: UInt32) -> [UInt8] { [UInt8(v & 0xFF), UInt8((v >> 8) & 0xFF), UInt8((v >> 16) & 0xFF), UInt8((v >> 24) & 0xFF)] }
        var out = [UInt8](), central = [UInt8]()
        for (name, data) in files {
            let n = Array(name.utf8), d = [UInt8](data), crc = crc32(d), offset = UInt32(out.count), size = UInt32(d.count)
            var local = [UInt8]()
            local += le32(0x04034b50); local += le16(20); local += le16(0); local += le16(0); local += le16(0); local += le16(0x21)
            local += le32(crc); local += le32(size); local += le32(size); local += le16(n.count); local += le16(0)
            out += local; out += n; out += d
            var cd = [UInt8]()
            cd += le32(0x02014b50); cd += le16(20); cd += le16(20); cd += le16(0); cd += le16(0); cd += le16(0); cd += le16(0x21)
            cd += le32(crc); cd += le32(size); cd += le32(size); cd += le16(n.count); cd += le16(0); cd += le16(0)
            cd += le16(0); cd += le16(0); cd += le32(0); cd += le32(offset)
            central += cd; central += n
        }
        let cdOffset = UInt32(out.count)
        out += central
        out += le32(0x06054b50); out += le16(0); out += le16(0); out += le16(files.count); out += le16(files.count)
        out += le32(UInt32(central.count)); out += le32(cdOffset); out += le16(0)
        return Data(out)
    }

    static func crc32(_ bytes: [UInt8]) -> UInt32 {
        var table = [UInt32](repeating: 0, count: 256)
        for i in 0..<256 {
            var c = UInt32(i)
            for _ in 0..<8 { c = (c & 1) != 0 ? (0xEDB88320 ^ (c >> 1)) : (c >> 1) }
            table[i] = c
        }
        var crc: UInt32 = 0xFFFFFFFF
        for b in bytes { crc = table[Int((crc ^ UInt32(b)) & 0xFF)] ^ (crc >> 8) }
        return crc ^ 0xFFFFFFFF
    }
}
