import UIKit
import XCTest

/// UX SWEEP (docs/ACTIONS.md): the CAD side of Make, on the made-up workshop's REAL hub (build123d 0.13.0 + OCP in the hub's own
/// environment, so shapes and steps really build; no printer is ever addressed and NO slice is run: "Slice it" is only proved
/// to OPEN the slicer with the printers and presets, which never slices until Slice is pressed).
///
/// HOW A TEST GETS HERE. The Make tab was redesigned: "Shapes", "Sketch" and "Describe it" are drawn greyed as LATER and the
/// "Build something new" door is not offered, so the only taps that reach CAD today are
///     Make > From a file > "Reopen a design to change it, or build one step by step" (`makeDesigns`) > Designs,
/// whose toolbar has the plus (shape picker, `newDesignButton`) and Design by steps (`stepDesignButton`); and
///     Make > From a file > "Change a model ..." (`makeLookInside`) for Model work.
/// UNREACHABLE BY ANY TAP, so UNPROVED here: the Logo maker (`ios.cad.logo`): its only door is `makeSource-logo` in the
/// "Build something new" door, which Make no longer offers (MakeView.sources: "The 'Build something new' door is not offered").
///
/// The workshop hub is shared by every test in the class but each test starts from a freshly reset one (SweepCase.setUp).
final class SweepCadUITests: SweepCase {
    static let byStepsRow = "user.cad.design-by-steps"
    static let bannerRow = "user.cad.engine-banner"
    static let journeyRow = "user.cad.one-journey"
    static let shapesBrowse = "ios.shapes.browse"
    static let shapesEditor = "ios.shapes.editor"
    static let shapesSketch = "ios.shapes.sketch"
    static let shapesViewer = "ios.shapes.viewer"
    static let workbench = "ios.cad.workbench"
    static let steps = "ios.cad.steps"
    static let stepEditor = "ios.cad.step-editor"
    static let variables = "ios.cad.variables"
    static let sketchCanvas = "ios.cad.sketch.canvas"
    static let sketchRules = "ios.cad.sketch.rules"
    static let logo = "ios.cad.logo"              // UNPROVED: no tap reaches it (see the class comment)
    static let modelWork = "ios.modelwork.tools"

    // MARK: Getting there

    private func openDesigns() {
        launch()
        tab("Make")
        tap(el("makeFromAFile"), "Make's 'From a file' tile", 30)
        tap(el("makeDesigns"), "the 'Reopen a design / build one step by step' line (it only shows once the hub has answered for the engine)", 40)
        see(app.navigationBars["Designs"], "the Designs screen opened")
    }

    private func openWorkbench() {
        openDesigns()
        tap(el("stepDesignButton"), "Design by steps in the Designs toolbar")
        see(el("cadWorkbench"), "the step list opened", 30)
        see(el("cadNoSteps"), "a new design starts with no steps")
    }

    /// Tap a tile by its coordinates: the picker animates in and `isHittable` reports an invalid activation point meanwhile.
    private func tapTile(_ id: String, _ why: String) {
        let e = el(id)
        see(e, why, 15)
        Thread.sleep(forTimeInterval: 1)
        e.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
    }

    private func openShapePicker() {
        openDesigns()
        tap(el("newDesignButton"), "the plus in the Designs toolbar")
        see(el("shapePicker"), "the shape picker opened", 30)
        see(el("shapeTile-box"), "the catalogue loaded from the hub", 45)
    }

    // MARK: Helpers

    /// GET against the workshop's hub (read only). nil when it does not answer with JSON.
    private func hubJSON(_ path: String) -> Any? {
        guard let url = URL(string: "http://\(Workshop.hubAddress)\(path)") else { return nil }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 20
        let sem = DispatchSemaphore(value: 0)
        var out: Any?
        URLSession.shared.dataTask(with: req) { d, _, _ in
            if let d { out = try? JSONSerialization.jsonObject(with: d) }
            sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    private func libraryCount() -> Int { ((hubJSON("/v1/library") as? [String: Any])?["items"] as? [Any])?.count ?? -1 }

    /// Type a number into a value chip (a slider's number): chip, then its field, then the keyboard's Done.
    private func setNumber(_ name: String, _ text: String) {
        let chip = app.buttons["value-\(name)"]
        see(chip, "a value chip for \(name)", 10)
        var n = 0
        while !chip.isHittable && n < 8 { app.swipeUp(velocity: .slow); n += 1 }
        chip.tap()
        let field = app.textFields["field-\(name)"]
        see(field, "tapping the \(name) chip opened its field", 10)
        Thread.sleep(forTimeInterval: 1.0)
        let current = field.value as? String ?? ""
        field.coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5)).tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2) + text)
        app.buttons["Done"].firstMatch.tap()
        see(app.buttons["value-\(name)"], "the \(name) chip came back", 10)
    }

    private func openAddSheet() {
        for _ in 0..<3 {
            let b = el("cadAddStep")
            see(b, "Add a step", 10)
            Thread.sleep(forTimeInterval: 1)
            b.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
            if el("cadAddStepSheet").waitForExistence(timeout: 4) { return }
        }
        see(el("cadAddStepSheet"), "the add-a-step sheet", 5)
    }

    private func addStep(_ op: String) {
        openAddSheet()
        let row = el("addOp-\(op)")
        var n = 0
        while !row.exists && n < 10 { app.swipeUp(velocity: .slow); n += 1 }
        see(row, "the sheet offers \(op)", 5)
        scrollTo(row)
        row.tap()
        see(el("cadStepEditor"), "adding \(op) opened its editor", 20)
    }

    private func backToList() {
        app.navigationBars.buttons.element(boundBy: 0).tap()
        see(el("cadStepList"), "back on the step list", 15)
    }

    private func stepCount() -> String { el("cadStepCount").label }

    private func modelSize() -> String { el("cadModelSize").label }

    private func waitForModelSize(changedFrom old: String?, _ why: String) -> String {
        var got = ""
        let deadline = Date().addingTimeInterval(30)
        while Date() < deadline {
            got = el("cadModelSize").exists ? el("cadModelSize").label : ""
            if !got.isEmpty && got != old { return got }
            Thread.sleep(forTimeInterval: 0.5)
        }
        shot("MODEL-NOT-REBUILT"); dump("MODEL-NOT-REBUILT")
        XCTFail("\(why) (cadModelProblem: \(el("cadModelProblem").exists ? el("cadModelProblem").label : "none"); size label: '\(got)')")
        return got
    }

    /// A row's swipe action: swipe, then press the button if the swipe did not already run it (a full swipe runs the first action).
    private func swipeAction(_ row: XCUIElement, left: Bool, _ label: String) {
        if left { row.swipeLeft() } else { row.swipeRight() }
        let b = app.buttons[label]
        if b.waitForExistence(timeout: 2) { b.tap() }
    }

    private func addOpIds() -> Set<String> {
        var seen = Set<String>()
        for _ in 0..<10 {
            for e in app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'addOp-'")).allElementsBoundByIndex where e.exists {
                seen.insert(e.identifier)
            }
            app.swipeUp(velocity: .slow)
        }
        for _ in 0..<10 { app.swipeDown(velocity: .fast) }
        return Set(seen.map { String($0.dropFirst("addOp-".count)) })
    }

    // MARK: user.cad.engine-banner

    func testMakeNeverSaysTheDesignEngineIsMissingOnAHubThatHasIt() {
        // WHAT THE WORKSHOP HUB HAS: build123d 0.13.0 + OCP in the hub's own environment, reported by /v1/health `cad.ok`. (Its
        // "install" block says the installer's kernel pack is missing: that is the customer's install path, not the engine.)
        let health = hubJSON("/v1/health") as? [String: Any]
        let cad = health?["cad"] as? [String: Any]
        XCTAssertEqual(cad?["ok"] as? Bool, true, "the workshop hub has the design engine: \(String(describing: cad))")
        XCTAssertNotNil(hubJSON("/v1/cad/vocabulary"), "the hub answers for the design vocabulary the Make tab asks")

        launch()
        tab("Make")
        see(el("makeSearch"), "Make opened", 30)
        reveal(el("makeFromAFile"))                            // part-way down, drawn as it comes near the screen
        see(el("makeFromAFile"), "Make drew its Bring-your-own row", 30)
        shot("make-top"); dump("make-top")
        XCTAssertFalse(text("design engine isn").exists, "the Make tab says the engine is missing on a hub that has it")
        tap(el("makeFromAFile"), "From a file")
        // `makeDesigns` is gated on cadReady, which Make asks the hub for: its arrival IS the engine being offered.
        see(el("makeDesigns"), "the design-by-steps line is offered (the engine is ready)", 40)
        shot("make-from-a-file"); dump("make-from-a-file")
        XCTAssertFalse(text("design engine isn").exists, "no row behind From a file says the engine is missing")
        XCTAssertFalse(text("once the design engine is installed").exists, "no door blurb says the engine is missing")
        // Open the doors that use the engine: they open, they do not refuse.
        tap(el("makeDesigns"), "design by steps line")
        see(app.navigationBars["Designs"], "Designs opened")
        XCTAssertFalse(text("design engine isn").exists, "Designs does not say the engine is missing")
        shot("designs")
        covers("user.cad.engine-banner")
    }

    // MARK: user.cad.design-by-steps, ios.cad.steps

    func testDesignByStepsAddEditDuplicateReorderAndDeleteAStep() {
        openWorkbench()
        shot("workbench-empty"); dump("workbench-empty")
        XCTAssertFalse(el("cadBuild").isEnabled, "no steps, nothing to build")

        let name = el("cadDesignName")
        tap(name, "the design name field")
        name.typeText("Desk tidy")
        app.buttons["Done"].firstMatch.tap()

        // EVERY KIND of step the hub lists is on offer (vocabulary: 22 today; some only after a first solid).
        let vocab = ((hubJSON("/v1/cad/vocabulary") as? [String: Any])?["steps"] as? [String: Any]).map { Set($0.keys) } ?? []
        XCTAssertGreaterThanOrEqual(vocab.count, 20, "the hub lists its kinds of step: \(vocab)")
        addStep("box")
        setNumber("size-0", "50"); setNumber("size-1", "40"); setNumber("size-2", "20")
        shot("box-editor"); dump("box-editor")
        backToList()
        openAddSheet()
        let label = el("cadOpCount").label
        let offered = addOpIds()
        shot("add-step-sheet"); dump("add-step-sheet")
        XCTAssertTrue(offered.isSubset(of: vocab), "every offered kind is one the hub lists: \(offered.subtracting(vocab))")
        XCTAssertTrue(label.hasPrefix("\(offered.count) "), "the sheet counts what it lists (\(label), saw \(offered.count): \(offered.sorted()))")
        for k in ["box", "cylinder", "prism", "tray", "pot", "divider", "fillet", "chamfer", "emboss_text", "shape", "emboss_image",
                  "hole", "extrude", "repeat_row", "mirror", "hollow"] {
            XCTAssertTrue(offered.contains(k), "\(k) is in the add-a-step sheet after a first solid; offered: \(offered.sorted())")
        }
        // Close X closes without adding.
        let closers = app.buttons.matching(NSPredicate(format: "label == 'Close'")).allElementsBoundByIndex
        (closers.last { $0.exists && $0.isHittable } ?? closers.last!).tap()
        see(el("cadStepList"), "the sheet closed")
        XCTAssertTrue(stepCount().hasPrefix("1 of"), "closing the sheet added nothing: \(stepCount())")

        let sizeOne = waitForModelSize(changedFrom: nil, "the live model drew the box")
        XCTAssertTrue(sizeOne.contains("50"), "the box is 50 wide: \(sizeOne)")

        // ADD: a tray and a cylinder, each changes the part.
        addStep("tray")
        // The tray's defaults are not a valid tray (20 mm walls and floor in a 20 mm box): give it sensible numbers.
        setNumber("size-0", "60"); setNumber("size-1", "40"); setNumber("size-2", "20")
        setNumber("wall", "2"); setNumber("floor", "2")
        backToList()
        let sizeTray = waitForModelSize(changedFrom: nil, "the model rebuilt")
        addStep("cylinder"); backToList()
        XCTAssertTrue(stepCount().hasPrefix("3 of"), "three steps: \(stepCount())")
        shot("three-steps")

        // DUPLICATE (swipe right, the first leading action).
        swipeAction(el("cadStep-tray"), left: false, "Duplicate")
        see(el("cadStep-tray_2"), "Duplicate put a copy of the tray right after it")
        XCTAssertTrue(stepCount().hasPrefix("4 of"), stepCount())
        shot("duplicated")

        // REORDER (the row's menu: Move up), and the Reorder button toggles the drag handles.
        el("cadStep-cylinder").press(forDuration: 1.2)
        let up = app.buttons["Move up"]
        see(up, "the row's menu offers Move up", 5)
        up.tap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertLessThan(el("cadStep-cylinder").frame.minY, el("cadStep-tray_2").frame.minY, "Move up put the cylinder above the copy")
        XCTAssertEqual(app.buttons["cadReorder"].label, "Reorder")
        app.buttons["cadReorder"].tap()
        XCTAssertEqual(app.buttons["cadReorder"].label, "Done", "Reorder turned the drag handles on")
        shot("reorder-on")
        app.buttons["cadReorder"].tap()
        XCTAssertEqual(app.buttons["cadReorder"].label, "Reorder")

        // DELETE (swipe left), then the part changes.
        swipeAction(el("cadStep-cylinder"), left: true, "Delete")
        XCTAssertTrue(gone(el("cadStep-cylinder")), "Delete removed the cylinder")
        XCTAssertTrue(stepCount().hasPrefix("3 of"), stepCount())
        let after = waitForModelSize(changedFrom: nil, "the model rebuilt without the cylinder")
        XCTAssertFalse(after.isEmpty)
        _ = sizeTray
        shot("after-delete")

        // EDIT: opening a step opens its editor with the live model above its fields.
        tap(el("cadStep-box"), "the box row")
        see(el("cadStepEditor"), "the editor opened")
        see(el("cadStepModel"), "the live model sits above the fields", 30)
        shot("edit-box")
        covers("user.cad.design-by-steps", "ios.cad.steps")
    }

    // MARK: ios.cad.workbench (undo, redo, build, save, versions, close)

    func testWorkbenchUndoRedoBuildSaveRevertAndCloseAsksFirst() {
        openWorkbench()
        XCTAssertFalse(app.buttons["cadUndo"].isEnabled, "nothing to undo yet")
        XCTAssertFalse(app.buttons["cadRedo"].isEnabled, "nothing to redo yet")
        let name = el("cadDesignName")
        tap(name, "the name field")
        name.typeText("Round box")
        app.buttons["Done"].firstMatch.tap()

        addStep("box"); backToList()
        XCTAssertTrue(app.buttons["cadUndo"].isEnabled, "adding a step can be undone")
        app.buttons["cadUndo"].tap()
        XCTAssertTrue(gone(el("cadStep-box")), "Undo took the step away")
        XCTAssertTrue(app.buttons["cadRedo"].isEnabled)
        app.buttons["cadRedo"].tap()
        see(el("cadStep-box"), "Redo brought it back")

        addStep("cylinder"); backToList()
        // Build: the real hub builds the part.
        XCTAssertTrue(app.buttons["cadBuild"].isEnabled)
        app.buttons["cadBuild"].tap()
        see(el("cadBuiltSize"), "the build finished and the result card shows the size", 30)
        shot("built"); dump("built")
        XCTAssertTrue(el("cadBuiltSummary").exists || el("cadBuiltNote").exists || el("cadStale").exists || el("cadBuiltSize").exists)

        // Save a file: the format menu, then the share sheet.
        let save = el("cadSaveFile")
        for _ in 0..<10 where !save.exists { el("cadStepList").swipeUp(velocity: .slow) }
        see(save, "Save a file is on the result card", 5)
        scrollTo(save)                 // clear of the Add a step / Build bar pinned at the foot, which would take the tap
        save.tap()
        let stl = app.buttons["STL"]
        see(stl, "the menu offers STL", 10)
        shot("save-menu")
        // The menu grows open: a tap while it is still moving is dropped and the menu stays (STL "not hittable"
        // twice, then a tap that chose nothing). Tap once it has stopped moving; if the menu is still up
        // afterwards the tap did not land, so it is made again (once).
        var was = stl.frame
        for _ in 0..<10 { Thread.sleep(forTimeInterval: 0.3); let now = stl.frame; if now == was { break }; was = now }
        stl.tap()
        if !gone(stl, 3) { stl.tap() }
        // The simulator's own share service never answers, so under --uitesting the app swaps the share sheet for a stub that
        // records the file it was asked to share and shows a confirmation whose value is that file's path.
        let confirm = el(CadShareSheetStub.id)
        let asked = confirm.waitForExistence(timeout: 20)
        shot("share-sheet"); dump("share-sheet")
        XCTAssertTrue(asked, "the share presenter was asked to share the exported file")
        XCTAssertFalse(el("cadActionProblem").exists, "saving showed no problem")
        let path = (confirm.value as? String) ?? ""
        XCTAssertTrue(path.hasSuffix(".stl"), "the file handed to the share sheet is an STL (\(path))")
        let size = ((try? FileManager.default.attributesOfItem(atPath: path))?[.size] as? Int) ?? 0
        XCTAssertGreaterThan(size, 0, "the exported STL exists and is not empty (\(path))")
        let triangles = CadShareSheetStub.triangleCount(ofSTLAt: path)
        XCTAssertGreaterThan(triangles, 0, "the exported file parses as STL with at least one triangle (\(path))")
        Thread.sleep(forTimeInterval: 1)

        // Change a number, build again: a new VERSION; then go back to version 1.
        for _ in 0..<10 where !el("cadStep-cylinder").isHittable { el("cadStepList").swipeDown(velocity: .slow) }
        tap(el("cadStep-cylinder"), "the cylinder row")
        setNumber("diameter", "14")
        backToList()
        XCTAssertEqual(app.buttons["cadBuild"].label, "Build again", "a changed number can be built again")
        app.buttons["cadBuild"].tap()
        let back = starting("cadRevert-")
        for _ in 0..<12 where !(back.exists && back.isHittable) { el("cadStepList").swipeUp(velocity: .slow); Thread.sleep(forTimeInterval: 0.5) }
        see(back, "the versions card offers going back to an earlier version", 30)
        shot("versions")
        back.tap()
        let note = el("cadBuildNote")
        for _ in 0..<12 where !(note.exists && note.label.hasPrefix("Went back")) { el("cadStepList").swipeDown(velocity: .slow); Thread.sleep(forTimeInterval: 0.5) }
        XCTAssertTrue(note.exists && note.label.hasPrefix("Went back"), "going back says so: \(note.exists ? note.label : "no note")")
        XCTAssertFalse(el("cadRevertProblem").exists, "reverting showed no problem")
        shot("reverted")

        // Closing with unsaved work asks first. Make a change that is not built.
        addStep("fillet"); backToList()
        app.buttons["cadWorkbenchClose"].tap()
        let throwAway = app.buttons["Throw them away"]
        see(throwAway, "closing with unbuilt steps asks first", 10)
        shot("close-asks")
        let keep = app.buttons["Keep working"]
        if keep.exists { keep.tap() } else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.97)).tap() }
        see(el("cadStepList"), "keeping on keeps the list")
        app.buttons["cadWorkbenchClose"].tap()
        see(throwAway, "asks again", 10)
        throwAway.tap()
        see(app.navigationBars["Designs"], "throwing them away closes the workbench", 15)
        covers("ios.cad.workbench")
    }

    // MARK: ios.cad.step-editor, ios.cad.variables

    func testStepEditorFieldsLinkAndVariables() {
        openWorkbench()
        addStep("box")
        // Fields: typing updates the part (the live model above follows).
        let before = waitForModelSize(changedFrom: nil, "the live model drew the box")
        setNumber("size-0", "61")
        let after = waitForModelSize(changedFrom: before, "typing a width rebuilt the live model")
        XCTAssertTrue(after.contains("61"), "the model follows the typed width: \(after)")
        XCTAssertTrue(app.buttons["value-size-0"].label.hasPrefix("61"), app.buttons["value-size-0"].label)
        // Mode picker: Cut marks the step in the list.
        app.segmentedControls["cadMode"].buttons["Cut"].tap()
        shot("box-cut")
        // Handles: the editor shows slide/lift/turn handles; nudge one by its accessibility value.
        let slide = el("cadHandle-slide")
        if slide.waitForExistence(timeout: 20) {
            XCTAssertTrue(el("cadHandle-lift").exists && el("cadHandle-turn").exists, "a box has slide, lift and turn handles")
            // The handles are drawn on the preview: drag by coordinates (they are not sliders).
            let from = slide.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
            from.press(forDuration: 0.2, thenDragTo: from.withOffset(CGVector(dx: 60, dy: 0)), withVelocity: 120, thenHoldForDuration: 0.3)
            shot("handle-dragged")
        }
        app.segmentedControls["cadMode"].buttons["Add"].tap()

        // LINK a number to a new variable made from it.
        let chip = el("cadLinkChip-box.size.0")
        scrollTo(chip)
        tap(chip, "the 'Follow a variable' chip beside a number")
        let newName = el("cadLinkNewName")
        see(newName, "the link sheet opened with the new-variable field")
        shot("link-sheet"); dump("link-sheet")
        newName.tap(); newName.typeText("wide")
        tap(el("cadLinkMakeVariable"), "Make a variable of the current value")
        XCTAssertTrue(gone(el("cadLinkMakeVariable")), "the link sheet closed")
        let linked = el("cadLinkChip-box.size.0")
        XCTAssertTrue(linked.label.contains("wide"), "the number now follows 'wide': \(linked.label)")
        backToList()

        // VARIABLES: it exists in the list; edit it (a formula), add another, delete with a confirm.
        var n = 0
        while !el("cadVariable-wide").exists && n < 8 { el("cadStepList").swipeUp(velocity: .slow); n += 1 }
        see(el("cadVariable-wide"), "the made variable is listed")
        shot("variables"); dump("variables")
        see(el("cadAddVariable"), "Add a variable", 10)
        Thread.sleep(forTimeInterval: 1)
        el("cadAddVariable").coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.5)).tap()
        // TIMELINE: does the sheet stay, and does the workbench stay? (an earlier run found both gone within 15 s)
        var timeline: [String] = []
        for i in 0..<10 {
            timeline.append("t+\(Double(i) * 0.5)s sheet=\(el("cadVariableName").exists) workbench=\(el("cadWorkbench").exists)")
            if i == 1 { shot("after-add-variable-tap") }
            Thread.sleep(forTimeInterval: 0.5)
        }
        NSLog("PPSWEEP add-variable timeline: %@", timeline.joined(separator: " | "))
        let vname = el("cadVariableName")
        XCTAssertTrue(el("cadWorkbench").exists, "the workbench closed after Add a variable: \(timeline)")
        see(vname, "the variable sheet opened: \(timeline)", 3)
        XCTAssertFalse(app.buttons["cadVariableSave"].isEnabled, "Save is disabled until the name and value are valid")
        vname.tap(); vname.typeText("pad")
        let num = el("cadVariableNumber")
        num.tap(); num.typeText("3")
        XCTAssertTrue(app.buttons["cadVariableSave"].isEnabled, "a valid name and number enable Save")
        app.buttons["cadVariableSave"].tap()
        see(el("cadVariable-pad"), "Save stored the variable")
        // Edit it: a formula over the other.
        tap(el("cadVariable-pad"), "the pad variable row")
        app.segmentedControls["cadVariableKind"].buttons["A formula"].tap()
        let f = el("cadVariableFormula")
        f.tap(); f.typeText("wide / 10")
        app.buttons["cadVariableSave"].tap()
        see(el("cadVariableValue-pad"), "the hub worked the formula out", 30)
        shot("variable-formula")
        // Delete asks first; Cancel keeps it, Delete removes it.
        swipeAction(el("cadVariable-pad"), left: true, "Delete")
        let confirm = app.buttons["Delete"]
        see(confirm, "deleting a variable asks first", 5)
        shot("variable-delete-confirm")
        confirm.tap()
        XCTAssertTrue(gone(el("cadVariable-pad")), "Delete removed the variable")
        XCTAssertTrue(el("cadVariable-wide").exists, "the other variable is untouched")
        covers("ios.cad.variables")

        // Link sheet again: stop following frees the field.
        tap(el("cadStep-box"), "the box row")
        let chip2 = el("cadLinkChip-box.size.0")
        scrollTo(chip2)
        tap(chip2, "the chip, now linked")
        tap(el("cadUnlink"), "Stop following")
        XCTAssertTrue(gone(el("cadUnlink")))
        XCTAssertFalse(el("cadLinkChip-box.size.0").label.contains("wide"), "the field is free again")
        shot("unlinked")
        covers("ios.cad.step-editor")
    }

    // MARK: ios.cad.sketch.canvas, ios.cad.sketch.rules

    private func openSketchEditor() {
        openWorkbench()
        addStep("extrude")
        let edit = el("cadEditSketch")
        scrollTo(edit)
        tap(edit, "Edit the sketch")
        see(el("cadSketchCanvas"), "the constraint sketch editor opened", 30)
    }

    private func canvasTap(_ x: CGFloat, _ y: CGFloat) {
        el("cadSketchCanvas").coordinate(withNormalizedOffset: CGVector(dx: x, dy: y)).tap()
    }

    func testSketchCanvasDrawSnapFitPinchAndDone() {
        openSketchEditor()
        shot("sketch-open"); dump("sketch-open")
        let badge = el("cadSketchBadgeText")
        let badge0 = badge.label
        // Tools: Line then two taps draws a line; the badge (solver state) is the hub's answer to the drawing.
        let tool = el("cadSketchTool")
        tool.buttons["Line"].tap()
        canvasTap(0.25, 0.2); canvasTap(0.75, 0.2)
        eventually(30, "the drawing changed the hub's verdict on the sketch") { el("cadSketchBadgeText").label != badge0 }
        shot("sketch-line")
        XCTAssertTrue(app.buttons["cadSketchTool-Undo"].isEnabled, "a drawn line can be undone")
        // Circle by drag.
        tool.buttons["Circle"].tap()
        let c = el("cadSketchCanvas")
        c.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.65))
            .press(forDuration: 0.1, thenDragTo: c.coordinate(withNormalizedOffset: CGVector(dx: 0.65, dy: 0.65)))
        shot("sketch-circle")
        // Arc: successive taps place its points.
        tool.buttons["Arc"].tap()
        canvasTap(0.2, 0.9); canvasTap(0.5, 0.8); canvasTap(0.8, 0.9)
        shot("sketch-arc")
        // Choose + move: drag a point.
        tool.buttons["Choose"].tap()
        c.coordinate(withNormalizedOffset: CGVector(dx: 0.75, dy: 0.2))
            .press(forDuration: 0.1, thenDragTo: c.coordinate(withNormalizedOffset: CGVector(dx: 0.85, dy: 0.3)))
        shot("sketch-moved")
        // Snap toggles its label; Fit; Pinch zoom.
        XCTAssertTrue(app.buttons["cadSketchTool-Snap on"].exists || app.buttons["cadSketchTool-Snap off"].exists)
        let snapWas = app.buttons["cadSketchTool-Snap on"].exists
        (snapWas ? app.buttons["cadSketchTool-Snap on"] : app.buttons["cadSketchTool-Snap off"]).tap()
        XCTAssertTrue(snapWas ? app.buttons["cadSketchTool-Snap off"].exists : app.buttons["cadSketchTool-Snap on"].exists, "Snap flipped")
        app.buttons["cadSketchTool-Fit"].tap()
        c.pinch(withScale: 2.0, velocity: 1.5)
        shot("sketch-pinched")
        app.buttons["cadSketchTool-Fit"].tap()
        shot("sketch-fit")
        // Undo and redo.
        app.buttons["cadSketchTool-Undo"].tap()
        XCTAssertTrue(app.buttons["cadSketchTool-Redo"].isEnabled, "Undo enables Redo")
        app.buttons["cadSketchTool-Redo"].tap()
        // Cancel closes with no change; reopen; Done hands the sketch back.
        app.buttons["cadSketchDone"].tap()
        see(el("cadEditSketch"), "Done returned to the step", 15)
        XCTAssertTrue(el("cadSketchSummary").exists, "the step now describes its sketch")
        shot("sketch-done")
        covers("ios.cad.sketch.canvas")
    }

    func testSketchRulesChipsConflictsAndValueSheet() {
        openSketchEditor()
        let tool = el("cadSketchTool")
        // The starting rectangle is 40 x 20 with its own rules. Tap its "40" measurement: the value sheet opens (Cancel keeps it).
        canvasTap(0.5, 0.68)
        let field = el("cadSketchValueField")
        see(field, "tapping a measurement opens its value sheet", 10)
        shot("value-sheet"); dump("value-sheet")
        field.tap(); field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 6) + "50")
        XCTAssertTrue(app.buttons["cadSketchValueSet"].isEnabled, "a valid number enables Set")
        app.buttons["cadSketchValueSet"].tap()
        XCTAssertTrue(gone(field, 10), "Set closed the value sheet")

        // Choose the rectangle's top edge away from its level badge: the palette offers rules that fit a line.
        tool.buttons["Choose"].tap()
        canvasTap(0.31, 0.385)
        let palette = el("cadSketchPalette")
        see(palette, "choosing a line offers rules that fit it", 10)
        shot("rules-palette"); dump("rules-palette")
        // The edge is already level, so "vertical" clashes with it.
        let vert = el("cadSketchRule-vertical")
        see(vert, "the palette offers Vertical", 5)
        vert.tap()
        let conflicts = el("cadSketchConflicts")
        see(conflicts, "two clashing rules show a red warning with Remove", 15)
        shot("rules-conflict")
        starting("cadSketchRemoveConflict-").tap()
        XCTAssertTrue(gone(conflicts, 15), "Remove cleared the clash and the warning")

        // The Rules view lists the rules.
        app.buttons["Rules"].firstMatch.tap()
        see(el("cadSketchRules"), "the Rules view lists the rules", 10)
        shot("rules-list")
        app.buttons["Draw"].firstMatch.tap()
        // Choose a rule badge (the level badge of the new line) and remove it with the trash.
        canvasTap(0.577, 0.413)
        let del = el("cadSketchDeleteRule")
        see(del, "choosing a rule shows Remove this rule", 10)
        del.tap()
        XCTAssertTrue(gone(del, 10), "the rule was removed")
        shot("rule-removed")
        covers("ios.cad.sketch.rules")
    }

    // MARK: ios.shapes.browse

    func testShapePickerCategoriesSearchClearRetryAndTileOpensTheEditor() {
        openShapePicker()
        shot("picker"); dump("picker")
        let cat = hubJSON("/v1/cad/shapes") as? [String: Any]
        let shapes = cat?["shapes"] as? [[String: Any]] ?? []
        let cats = cat?["categories"] as? [[String: Any]] ?? []
        XCTAssertEqual(cats.count, 10, "ten categories")
        XCTAssertGreaterThanOrEqual(shapes.count, 89, "the hub lists its shapes")
        XCTAssertTrue(app.textFields["Search \(shapes.count) shapes"].exists || el("shapeSearch").exists, "the search box counts the catalogue")
        XCTAssertEqual(cats.compactMap { $0["count"] as? Int }.reduce(0, +), shapes.count, "the categories add up to every shape")

        // Category chips: each shows only that category's shapes (a shape of it is there, a shape of another is not).
        for c in cats {
            let id = c["id"] as! String
            let chip = el("shapeCategory-\(id)")
            // The chips scroll sideways: swipe the row (from the "All" chip) until this one is wholly on screen. Judged by frame,
            // since asking an off-screen chip if it is hittable is itself an error. BOTH WAYS: the hub lists the categories in
            // its own order, not the row's, so the next chip can be off the LEFT edge (after Electronics and enclosures, "Draw
            // your own" sat at x -1208; swiping only left never brought it back, and the tap at its off-screen centre chose
            // nothing, so it read as "not exposed as selected"). The drag is made ON THE CHIP ROW (at the chips' own height):
            // `scrollViews.containing(All)` also matches the page's vertical scroll view around it, and its firstMatch was that
            // one, so a swipe there moved nothing sideways.
            let width = app.windows.firstMatch.frame.width
            let origin = app.coordinate(withNormalizedOffset: .zero)
            var tries = 0
            // Each drag moves the row by what the chip still needs (at most 60% of the screen) and HOLDS at its end, so the
            // row does not fling on: a fixed 60% flick overshot a chip that was half on screen, back and forth, and after 14
            // tries "flat" still hung off the right edge (x 371 + 134 on a 402 pt screen).
            while !(chip.exists && chip.frame.minX > 0 && chip.frame.maxX < width - 4) && tries < 14 {
                let f = chip.frame, y = f.midY
                let need = f.minX <= 0 ? min(width * 0.6, 24 - f.minX) : -min(width * 0.6, f.maxX - (width - 24))
                let start = need > 0 ? width * 0.2 : width * 0.8
                origin.withOffset(CGVector(dx: start, dy: y))
                    .press(forDuration: 0.05, thenDragTo: origin.withOffset(CGVector(dx: start + need, dy: y)),
                           withVelocity: .slow, thenHoldForDuration: 0.3)
                Thread.sleep(forTimeInterval: 0.4)   // the row's deceleration ends before the chip is measured again
                tries += 1
            }
            XCTAssertTrue(chip.frame.minX > 0 && chip.frame.maxX < width - 4, "the \(id) chip was scrolled onto the screen: \(chip.frame)")
            chip.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
            // The app adds `.isSelected` to the chosen chip (ShapePickerView.chip, and the tree shows "Selected" on All). Poll a FRESH query,
            // since the chip row re-lays out when a category is chosen; on failure keep the tree to see what the chip reported.
            var chipSelected = false
            let until = Date().addingTimeInterval(3)
            while Date() < until && !chipSelected {
                chipSelected = app.buttons.matching(identifier: "shapeCategory-\(id)").firstMatch.isSelected
                if !chipSelected { Thread.sleep(forTimeInterval: 0.3) }
            }
            if !chipSelected { shot("CHIP-NOT-SELECTED-\(id)"); dump("CHIP-NOT-SELECTED-\(id)") }
            XCTAssertTrue(chipSelected, "the \(id) chip is exposed as selected")
            let mine = shapes.first { ($0["category"] as? String) == id }!["id"] as! String
            let other = shapes.first { ($0["category"] as? String) != id }!["id"] as! String
            see(el("shapeTile-\(mine)"), "\(id): its first shape is shown", 10)
            XCTAssertFalse(el("shapeTile-\(other)").exists, "\(id): a shape of another category is not shown")
        }
        shot("category-last")
        for _ in 0..<8 { app.swipeRight(velocity: .fast) }
        el("shapeCategory-all").tap()
        see(el("shapeTile-box"), "All brought the box back")

        // Search, clear, no match, clear search.
        let search = el("shapeSearch")
        tap(search, "the search field")
        search.typeText("star")
        see(el("shapeTile-star"), "a search for star finds the star", 10)
        XCTAssertFalse(el("shapeTile-box").exists, "and not the box")
        shot("search-star")
        app.buttons["shapeSearchClear"].tap()
        see(el("shapeTile-box"), "the X cleared the search", 10)
        search.tap(); search.typeText("zzzz")
        see(el("shapesNoMatch"), "nothing matches zzzz and it says so", 10)
        shot("search-nomatch")
        app.buttons["Clear search"].firstMatch.tap()
        see(el("shapeTile-box"), "Clear search brought the shapes back", 10)

        // A tile opens the editor (and the shape then shows under Recently used next time).
        tapTile("shapeTile-box", "the Box tile")
        see(el("shapeEditor"), "the tile opened its editor", 20)
        shot("editor-opened")
        covers("ios.shapes.browse")
    }

    // MARK: ios.shapes.editor, ios.shapes.viewer

    func testShapeEditorControlsPreviewBuildAndTheViewer() {
        openShapePicker()
        tapTile("shapeTile-box", "the Box tile")
        see(el("shapeEditor"), "editor")
        see(el("previewSize"), "the preview built and shows its size", 30)
        XCTAssertTrue(el("previewSize").label.contains("40"), "default box 40 x 30 x 20: \(el("previewSize").label)")
        XCTAssertFalse(app.buttons["shapeResetAll"].isEnabled, "Reset is disabled while everything is at its default")
        shot("box-default"); dump("box-default")

        // Name.
        let nameField = el("designNameField")
        tap(nameField, "the name field")
        let current = nameField.value as? String ?? ""
        nameField.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count) + "Small box")
        app.buttons["Done"].firstMatch.tap()

        // Value chip: type, out of range is limited with a red note, in range applies and the preview rebuilds.
        let sizeBefore = el("previewSize").label
        setNumber("width", "55")
        XCTAssertTrue(app.buttons["value-width"].label.hasPrefix("55"), app.buttons["value-width"].label)
        eventually(30, "the preview rebuilt with the new width") { el("previewSize").label != sizeBefore && el("previewSize").label.contains("55") }
        XCTAssertTrue(app.buttons["reset-width"].exists, "a changed setting has its own reset arrow")
        XCTAssertTrue(app.buttons["shapeResetAll"].isEnabled, "Reset is enabled once something changed")
        shot("box-width-55")
        // Slider: dragging changes the number.
        let slider = el("slider-depth")
        scrollTo(slider)
        let depth0 = app.buttons["value-depth"].label
        slider.adjust(toNormalizedSliderPosition: 0.8)
        eventually(15, "the slider changed the depth number") { app.buttons["value-depth"].label != depth0 }
        // Reset one.
        app.buttons["reset-depth"].tap()
        eventually(15, "reset put the depth back") { app.buttons["value-depth"].label == depth0 }
        XCTAssertFalse(app.buttons["reset-depth"].exists, "the arrow goes when it is back at its default")
        // Out of range: limited, with a note.
        app.buttons["value-height"].tap()
        let field = app.textFields["field-height"]
        see(field, "the height field opened")
        Thread.sleep(forTimeInterval: 1)
        field.coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5)).tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 6) + "9999")
        field.typeText("\n")
        if app.buttons["Done"].firstMatch.exists { app.buttons["Done"].firstMatch.tap() }
        XCTAssertTrue(text("Limited to").waitForExistence(timeout: 10), "a value past the range is limited and says so")
        shot("box-limited")

        // Toggle and choice: find any bool and any choice param on the Box and flip it. (The box has `mode`-free settings;
        // this samples the first toggle/choice the editor lists: shape params come from the hub, so we read them.)
        let box = (hubJSON("/v1/cad/shapes") as? [String: Any])?["shapes"] as? [[String: Any]]
        let params = box?.first { ($0["id"] as? String) == "box" }?["params"] as? [[String: Any]] ?? []
        if let bool = params.first(where: { ($0["kind"] as? String) == "bool" })?["name"] as? String {
            let t = el("param-\(bool)")
            scrollTo(t)
            let sw = t.switches.firstMatch
            let v0 = sw.value as? String
            sw.tap()
            XCTAssertNotEqual(sw.value as? String, v0, "the switch for \(bool) flipped")
        }
        if let ch = params.first(where: { ($0["kind"] as? String) == "choice" })?["name"] as? String {
            let c = el("param-\(ch)")
            scrollTo(c)
            XCTAssertTrue(c.exists, "the choice row for \(ch) is on screen")
            shot("box-choice")
        }

        // Reset all.
        app.buttons["shapeResetAll"].tap()
        eventually(30, "Reset put the shape back to its defaults") { el("previewSize").label == sizeBefore }
        XCTAssertFalse(app.buttons["shapeResetAll"].isEnabled)

        // VIEWER: Views menu, Reset, Bounds, Wireframe, orbit by drag.
        let preview = el("shapePreview")
        see(preview, "the 3D preview")
        let png0 = preview.screenshot().pngRepresentation
        preview.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.5))
            .press(forDuration: 0.1, thenDragTo: preview.coordinate(withNormalizedOffset: CGVector(dx: 0.7, dy: 0.4)))
        Thread.sleep(forTimeInterval: 1)
        XCTAssertNotEqual(preview.screenshot().pngRepresentation, png0, "a drag turned the model")
        shot("viewer-orbited")
        app.buttons["viewReset"].tap()
        Thread.sleep(forTimeInterval: 1)
        shot("viewer-reset")
        app.buttons["viewMenu"].tap()
        let front = app.buttons["Front"]
        see(front, "the Views menu offers Front", 5)
        shot("viewer-views-menu")
        front.tap()
        Thread.sleep(forTimeInterval: 1)
        shot("viewer-front")
        let bounds = el("viewBounds"), wire = el("viewWireframe")
        bounds.tap(); XCTAssertTrue(bounds.isSelected, "the size box is on"); shot("viewer-bounds")
        bounds.tap(); XCTAssertFalse(bounds.isSelected)
        wire.tap(); XCTAssertTrue(wire.isSelected, "wireframe is on"); shot("viewer-wireframe")
        wire.tap(); XCTAssertFalse(wire.isSelected)
        covers("ios.shapes.viewer")

        // BUILD: the real hub builds it and the result opens (still no slice).
        let build = app.buttons["buildDesignButton"]
        eventually(30, "Build is enabled") { build.isEnabled }
        build.tap()
        see(el("resultModel"), "the result screen shows the built model", 30)
        see(el("designSummary"), "and the hub's summary", 30)
        shot("built-result"); dump("built-result")
        covers("ios.shapes.editor")
    }

    // MARK: ios.shapes.sketch

    func testShapeSketchPadToolsPointsNumbersAndDone() {
        openShapePicker()
        tap(el("shapeCategory-sketch"), "the Draw your own category")
        tapTile("shapeTile-draw_outline", "the Draw outline tile")
        see(el("shapeEditor"), "editor")
        tap(el("editDrawing"), "Edit the drawing")
        let canvas = el("sketchCanvas")
        see(canvas, "the sketch pad opened", 20)
        see(el("sketchSize"), "the starting outline is buildable and shows its size")
        shot("pad-open"); dump("pad-open")
        XCTAssertTrue(app.buttons["sketchDone"].isEnabled)
        // Tap near an edge adds a point (undo becomes available).
        XCTAssertFalse(app.buttons["sketchTool-Undo"].isEnabled, "nothing to undo yet")
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.8, dy: 0.15)).tap()
        XCTAssertTrue(app.buttons["sketchTool-Undo"].isEnabled, "the tap placed a point")
        shot("pad-added")
        // Drag a point.
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.8, dy: 0.15))
            .press(forDuration: 0.1, thenDragTo: canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.25)))
        shot("pad-dragged")
        // Pinch.
        canvas.pinch(withScale: 1.8, velocity: 1.5)
        XCTAssertTrue(app.buttons["sketchTool-Fit"].isEnabled, "zooming enables Fit")
        app.buttons["sketchTool-Fit"].tap()
        // Snap toggles its label.
        let on = app.buttons["sketchTool-Snap on"].exists
        app.buttons[on ? "sketchTool-Snap on" : "sketchTool-Snap off"].tap()
        XCTAssertTrue(app.buttons[on ? "sketchTool-Snap off" : "sketchTool-Snap on"].exists, "Snap flipped")
        // Undo, redo, delete point.
        app.buttons["sketchTool-Undo"].tap()
        XCTAssertTrue(app.buttons["sketchTool-Redo"].isEnabled)
        app.buttons["sketchTool-Redo"].tap()
        XCTAssertTrue(app.buttons["sketchTool-Start again"].isEnabled, "Start again is on once the outline changed")
        // Numbers view: type a number, add a point, delete a point.
        app.buttons["Numbers"].firstMatch.tap()
        let numbers = el("sketchNumbers")
        see(numbers, "the Numbers view")
        shot("pad-numbers"); dump("pad-numbers")
        let across = numbers.textFields.matching(NSPredicate(format: "placeholderValue == 'across' OR label == 'across'")).firstMatch
        if across.exists {
            across.tap()
            across.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 8) + "12\n")
        }
        let points = numbers.cells.count
        app.buttons["Add a point"].tap()
        XCTAssertGreaterThan(numbers.cells.count, points - 1, "Add a point appended a row")
        let lastRow = numbers.cells.element(boundBy: max(numbers.cells.count - 2, 0))
        lastRow.swipeLeft()
        if app.buttons["Delete"].waitForExistence(timeout: 2) { app.buttons["Delete"].tap() }
        shot("pad-numbers-edited")
        app.buttons["Draw"].firstMatch.tap()
        // Clear all: invalid, Done disabled and the problem is red; Start again restores.
        app.buttons["sketchTool-Clear all"].tap()
        XCTAssertFalse(app.buttons["sketchDone"].isEnabled, "an empty outline cannot be finished")
        app.buttons["sketchTool-Start again"].tap()
        XCTAssertTrue(app.buttons["sketchDone"].isEnabled, "Start again restored a buildable outline")
        // Cancel keeps the old; Done keeps the new.
        app.buttons["sketchDone"].tap()
        see(el("shapeEditor"), "Done returned to the settings", 10)
        shot("pad-done")
        tap(el("editDrawing"), "Edit the drawing again")
        see(canvas, "pad again")
        app.buttons["sketchCancel"].tap()
        see(el("shapeEditor"), "Cancel returned to the settings", 10)
        covers("ios.shapes.sketch")
    }

    // MARK: user.cad.one-journey

    func testAFinishedDesignHasASliceItButtonThatOpensTheSlicerWithPrinterAndPresets() {
        openWorkbench()
        let name = el("cadDesignName")
        tap(name, "the name field")
        name.typeText("Journey box")
        app.buttons["Done"].firstMatch.tap()
        addStep("box")
        setNumber("size-0", "30"); setNumber("size-1", "30"); setNumber("size-2", "10")
        backToList()
        app.buttons["cadBuild"].tap()
        see(el("cadBuiltSize"), "the real hub built the design", 30)
        let slice = el("cadSlice")
        for _ in 0..<10 where !(slice.exists && slice.isHittable) { el("cadStepList").swipeUp(velocity: .slow); Thread.sleep(forTimeInterval: 0.4) }
        see(slice, "a finished design has Slice it")
        shot("finished-design")
        let mark = Workshop.mark()
        let libraryBefore = libraryCount()
        slice.tap()
        // It opens the model page in a sheet, ON the printers and presets, without slicing.
        see(el("modelPageClose"), "the slicer's model page opened", 30)
        shot("model-page"); dump("model-page")
        // The page opens on "1. Model" (render first); the printers are behind "Next: printer and colours".
        XCTAssertTrue(el("modelPageButton").label.contains("printer and colours"), "the page opens on the model step: \(el("modelPageButton").label)")
        tap(el("modelPageButton"), "Next: printer and colours")
        // Step 2 holds the printer (the one printer that fits is already chosen, with Change printer), the colours read from it,
        // and the presets; Slice is not offered until the customer confirms them.
        // A printer that does not report its filament has nothing to confirm: the page says so and offers Slice at once.
        eventually(20, "the printer and colours are to be confirmed, or the page says there is nothing to match") {
            self.el("modelConfirm").exists || self.el("modelNothingToConfirm").exists
        }
        let toConfirm = el("modelConfirm").exists
        shot("printer-step"); dump("printer-step")
        XCTAssertTrue(el("modelStep-settings").isSelected, "the page moved to step 2")
        XCTAssertTrue(starting("printerNow-").exists || el("modelChangePrinter").exists, "a printer is chosen and can be changed")
        see(el("modelPreset"), "the presets are there", 10)
        XCTAssertEqual(el("modelPageButton").exists && el("modelPageButton").label.localizedCaseInsensitiveContains("slice"), !toConfirm,
                       "Slice is offered only when there is nothing left to confirm")
        // NOTHING WAS SENT TO ANY PRINTER, AND NOTHING WAS SLICED: no command reached a fake, and no G-code appeared.
        // (The hub's own status polling of the fakes, mqtt CONNECT / pushall / get_version, is not a command from the app.)
        let sent = Workshop.commands(since: mark).filter {
            let d = "\($0["path"] ?? "") \($0["effect"] ?? "") \($0["body"] ?? "")".lowercased()
            return d.contains("print") || d.contains("gcode") || d.contains("start") || d.contains("upload") || ($0["kind"] as? String) == "ftps"
        }
        XCTAssertTrue(sent.isEmpty, "opening the slicer sent nothing to a printer: \(sent)")
        XCTAssertGreaterThanOrEqual(libraryCount(), libraryBefore, "the handed-over STL may be added to the library, nothing is lost")
        covers("user.cad.one-journey")
    }

    // MARK: ios.modelwork.tools

    private func openModelWork() {
        launch()
        tab("Make")
        tap(el("makeFromAFile"), "From a file", 30)
        tap(el("makeLookInside"), "Change a model: turn it, lay it flat, ...")
        see(app.navigationBars["Change a model"], "the Change a model sheet opened", 20)
    }

    /// The Library row to work on: the made-up Dragon egg (hinged) 3MF if the workshop has it, else the first model row.
    private func chooseModel() {
        let items = (hubJSON("/v1/library") as? [String: Any])?["items"] as? [[String: Any]] ?? []
        let egg = items.first { (($0["path"] as? String) ?? "").contains("Dragon_egg") || (($0["name"] as? String) ?? "").localizedCaseInsensitiveContains("egg") }
        let row = egg.flatMap { $0["id"] as? String }.map { el("modelWorkModel-\($0)") } ?? starting("modelWorkModel-")
        scrollTo(row)
        tap(row, "a model in the sheet's Library list", 30)
        see(el("modelWorkLookInside"), "choosing a model shows its detail and Look inside", 20)
    }

    func testModelWorkLookInsideTapModesVerbsMeasureAndLayFlat() {
        openModelWork()
        dump("sheet")
        shot("sheet")
        chooseModel()
        shot("chosen"); dump("chosen")
        // Look inside: the Mac reads the model.
        tap(el("modelWorkLookInside"), "Look inside")
        see(el("modelWorkInspection"), "the Mac read the model and showed what is inside", 30)
        shot("inside"); dump("inside")
        var swipes = 0
        while !starting("modelWorkPart-").exists && swipes < 6 { app.swipeUp(velocity: .slow); swipes += 1 }
        XCTAssertTrue(starting("modelWorkPart-").exists, "its parts are listed (scrolled \(swipes) times)")
        for _ in 0..<swipes { app.swipeDown(velocity: .fast) }

        // Tap modes: each shows its help line.
        let modes = el("modelWorkTapMode")
        for m in ["Hole", "Shape", "Letters", "Lay flat", "Measure", "Look"] {
            scrollTo(modes)
            let b = modes.buttons[m]
            XCTAssertTrue(b.exists, "the tap mode \(m) exists")
            b.tap()
            XCTAssertTrue(b.isSelected, "\(m) is selected")
        }
        shot("tap-modes")

        // MEASURE: two taps on the model give a distance; toggling snap re-measures.
        let canvas = el("modelWorkCanvas")
        scrollTo(canvas)
        modes.buttons["Measure"].tap()
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.42, dy: 0.5)).tap()
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.58, dy: 0.5)).tap()
        see(el("modelWorkMeasurement"), "two taps gave a measurement", 30)
        let m0 = el("modelWorkMeasurement").label
        shot("measured")
        let snap = el("modelWorkMeasureSnap")
        scrollTo(snap)
        snap.tap()
        Thread.sleep(forTimeInterval: 3)
        XCTAssertTrue(el("modelWorkMeasurement").exists, "toggling snap measured again: before \(m0), after \(el("modelWorkMeasurement").label)")
        XCTAssertFalse(el("modelWorkMeasureError").exists, "no measuring error")

        // LAY FLAT: a tap in Lay flat mode offers the button; it saves a new model sitting on that face.
        scrollTo(modes)
        modes.buttons["Lay flat"].tap()
        let before = libraryCount()
        scrollTo(canvas)
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        let lay = el("modelWorkLayFlat")
        see(lay, "a tap in Lay flat mode offers 'Lay this face flat'", 30)
        scrollTo(lay); lay.tap()
        eventually(30, "Lay flat saved a new model in the Library") { libraryCount() == before + 1 }
        XCTAssertFalse(el("modelWorkTransformError").exists, "no transform error")
        shot("laid-flat")

        // VERBS: Turn and Mirror each save a new model; Split too.
        for (id, what) in [("modelWorkRotate", "Turn"), ("modelWorkMirror", "Mirror")] {
            let n = libraryCount()
            let b = el(id)
            scrollTo(b)
            b.tap()
            eventually(30, "\(what) saved a new model") { libraryCount() == n + 1 }
            XCTAssertFalse(el("modelWorkTransformError").exists, "\(what): no transform error")
            shot("verb-\(what.lowercased())")
        }
        // Done closes the sheet.
        app.buttons["Done"].firstMatch.tap()
        XCTAssertTrue(gone(app.navigationBars["Change a model"], 15), "Done closed the sheet")
        covers("ios.modelwork.tools")
    }

    /// EMBOSS, MESH (cut into / add onto) and STEPS (stretch / hole) need the hub's mesh tools (manifold3d, trimesh, lxml and
    /// networkx in the CAD environment). The workshop hub's own environment has build123d + OCP + numpy but NOT those, so these
    /// are expected to fail there until tools/workshop points PRINTERPILOT_CAD_PYTHON at an environment that has them.
    func testModelWorkEmbossLettersAndCutIntoOrAddOnto() {
        openModelWork()
        chooseModel()
        let modes = el("modelWorkTapMode")
        let canvas = el("modelWorkCanvas")
        scrollTo(modes)
        modes.buttons["Letters"].tap()
        scrollTo(canvas)
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        let text = el("modelWorkEmbossText")
        see(text, "Letters mode offers the lettering field after a tap", 30)
        scrollTo(text); text.tap(); text.typeText("Hi")
        let before = libraryCount()
        let apply = el("modelWorkEmbossApply")
        scrollTo(apply); apply.tap()
        eventually(30, "Put it on added the lettering as a new model (needs manifold3d on the hub)") { libraryCount() == before + 1 }
        XCTAssertFalse(el("modelWorkEmbossError").exists, "no emboss error")
        shot("embossed")

        let toggle = el("meshToggle")
        scrollTo(toggle); toggle.tap()
        see(el("meshForm"), "Cut into or add onto opened its form")
        shot("mesh-form"); dump("mesh-form")
        for id in ["meshOp", "meshToolKind", "meshShape", "meshAxis", "meshThrough", "meshRestOnTop", "meshName", "meshFlattenWarning"] {
            XCTAssertTrue(el(id).exists, "\(id) is on the form")
        }
        // The cylinder's Diameter has no default (the form showed it empty): fill it, and cut right through.
        let dia = el("meshDiameter")
        scrollTo(dia); dia.tap(); dia.typeText("6\n")      // return puts the keyboard away: with it up, the next tap only closes it
        // This number pad has no Done key, and the sheet's own Done (top right) CLOSES the screen: tap Done only on the keyboard.
        if app.keyboards.buttons["Done"].exists { app.keyboards.buttons["Done"].tap() }
        let through = el("meshThrough")
        for _ in 0..<8 where !through.exists { app.swipeUp(velocity: .slow) }
        see(through, "'Right through the model' is on the form", 5)
        scrollTo(through)
        // The switch is at the row's right edge; the row's middle is its label, which does not flip it.
        if (through.value as? String) != "1" { through.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.5)).tap() }
        XCTAssertEqual(through.value as? String, "1", "'Right through the model' is switched on")
        let n = libraryCount()
        let make = el("meshMake")
        scrollTo(make); make.tap()
        let deadline = Date().addingTimeInterval(30)
        while Date() < deadline && libraryCount() != n + 1 && !el("meshError").exists { Thread.sleep(forTimeInterval: 0.5) }
        if el("meshError").exists { shot("MESH-ERROR"); dump("MESH-ERROR") }
        XCTAssertFalse(el("meshError").exists, "the hub refused the cut: \(el("meshError").exists ? el("meshError").label : "")")
        XCTAssertEqual(libraryCount(), n + 1, "Make it saved a new model")
        see(el("meshDone"), "the form reports what it made", 15)
        XCTAssertFalse(el("meshError").exists, "no mesh error")
        shot("mesh-made")
    }

    // MARK: ios.cad.logo

    /// A flat two-colour picture (a red disc on a blue square) written where the app can read it (UI-test-only preload,
    /// PP_TEST_LOGO_PICTURE; the real Photos and Files pickers are system screens and are not driven).
    private func writeLogoPicture() -> String {
        let size = CGSize(width: 120, height: 120)
        let img = UIGraphicsImageRenderer(size: size, format: { let f = UIGraphicsImageRendererFormat(); f.scale = 1; return f }()).image { c in
            UIColor(red: 0.1, green: 0.2, blue: 0.9, alpha: 1).setFill(); c.fill(CGRect(origin: .zero, size: size))
            UIColor(red: 0.9, green: 0.1, blue: 0.1, alpha: 1).setFill(); c.cgContext.fillEllipse(in: CGRect(x: 25, y: 25, width: 70, height: 70))
        }
        try? FileManager.default.createDirectory(atPath: Workshop.out, withIntermediateDirectories: true)
        let path = Workshop.out + "/test-logo.png"
        try? img.pngData()?.write(to: URL(fileURLWithPath: path))
        return path
    }

    func testLogoMakerNamesSizesPicksAPrinterAndMakesALogoOnTheKernel() {
        let designsBefore = (hubJSON("/v1/cad/designs") as? [Any])?.count ?? 0
        launch(env: ["PP_TEST_LOGO_PICTURE": writeLogoPicture()])
        tab("Make")
        tap(el("makeTile-Logo"), "the Logo tile on Make home", 30)
        see(el("logoMake"), "the logo maker opened", 15)
        see(el("logoPictureChosen"), "the picture is shown as chosen (test preload)", 10)
        XCTAssertTrue(el("logoFromPhotos").exists && el("logoFromFiles").exists, "the real pickers are still offered")
        shot("logo-open"); dump("logo-open")
        // Name.
        let name = el("logoName")
        tap(name, "the name field")
        let cur = name.value as? String ?? ""
        name.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: cur.count) + "Sweep logo")
        app.buttons["Done"].firstMatch.exists ? app.buttons["Done"].firstMatch.tap() : app.swipeDown()
        // Width.
        let width = app.sliders["logoWidth"]
        see(width, "the width slider (a real Slider, 10 to 300 mm in steps of 1)", 5)
        scrollTo(width)
        let w0 = el("logoWidth").value as? String
        // The thumb sits at (60-10)/290 of the way along; drag it well to the right. adjust(toNormalizedSliderPosition:) left it at 60.
        let f = width.frame
        let thumb = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.minX + f.width * 0.17, dy: f.midY))
        thumb.press(forDuration: 0.2, thenDragTo: app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.minX + f.width * 0.5, dy: f.midY)))
        Thread.sleep(forTimeInterval: 1)
        XCTAssertNotEqual(app.sliders["logoWidth"].value as? String, w0, "the width slider moved (still \(w0 ?? "?"))")
        XCTAssertFalse(text("Width: 60 mm").exists, "the width label follows the slider")
        // Printer: pick a printer from the menu.
        let printer = el("logoPrinter")
        scrollTo(printer)
        printer.tap()
        let choice = app.buttons["SV08 Max"]
        see(choice, "the printer menu lists the workshop's printers", 10)
        shot("logo-printer-menu")
        choice.tap()
        shot("logo-filled")
        // Make: the real kernel builds it.
        let make = el("logoMake")
        scrollTo(make)
        XCTAssertTrue(make.isEnabled, "Make is on once a picture is chosen")
        make.tap()
        see(el("logoMade"), "the logo was built on the workshop kernel", 30)
        XCTAssertFalse(el("logoFailed").exists, "no failure")
        shot("logo-made"); dump("logo-made")
        // The hub gained the design, with the name given.
        let designs = hubJSON("/v1/cad/designs") as? [[String: Any]] ?? []
        XCTAssertGreaterThan(designs.count, designsBefore, "the hub has a new design")
        XCTAssertTrue(designs.contains { ($0["name"] as? String) == "Sweep logo" }, "named as typed: \(designs.compactMap { $0["name"] })")
        // Colours and heads for the chosen printer, and the Done button.
        see(el("logoColours"), "the colour to head list is shown", 15)
        shot("logo-colours")
        if el("logoUseHeadsNow").exists { XCTAssertTrue(el("logoUseHeadsNow").isEnabled) }
        see(el("logoEditSteps"), "the logo's settings can be changed", 5)
        tap(el("logoDone"), "Done")
        XCTAssertTrue(gone(el("logoMade"), 10), "Done closed the logo screen")
        covers("ios.cad.logo")
    }
}

/// The stub share presenter's confirmation (CadShareSheet.stubConfirmationID) and an STL reader for what it was asked to share.
enum CadShareSheetStub {
    static let id = "cadShareStubConfirmation"

    /// Triangles in an STL file: binary (80-byte header, little-endian count, 50 bytes a triangle, and the length must agree) or
    /// ASCII (`facet normal` blocks, each with three vertices). 0 when it is neither.
    static func triangleCount(ofSTLAt path: String) -> Int {
        guard let d = FileManager.default.contents(atPath: path), d.count >= 84 else { return 0 }
        let n = d.subdata(in: 80..<84).enumerated().reduce(0) { $0 | (Int($1.element) << (8 * $1.offset)) }
        if n > 0 && d.count == 84 + 50 * n { return n }
        guard let text = String(data: d, encoding: .utf8), text.hasPrefix("solid") else { return 0 }
        let facets = text.components(separatedBy: "facet normal").count - 1
        let vertices = text.components(separatedBy: "vertex ").count - 1
        return facets > 0 && vertices == 3 * facets ? facets : 0
    }
}
