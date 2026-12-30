import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The step-by-step design screen's model against the demo Mac: the whole loop (add steps, cut, build, edit, rebuild), the hub's
/// refusals in the hub's words, and what happens to the customer's list when the Mac says no.
@MainActor
final class CadWorkbenchTests: XCTestCase {
    private func model(_ hub: MockHub) async -> CadWorkbenchModel {
        let m = CadWorkbenchModel(hub: { hub })
        await m.load()
        return m
    }

    private func add(_ m: CadWorkbenchModel, _ op: String) -> String {
        m.addStep(m.op(op)!)!
    }

    // MARK: Loading

    func testItLoadsTheHubsVocabularyAndNoOperationIsTypedIntoTheApp() async throws {
        let hub = MockHub()
        let m = await model(hub)
        // 22 since the logo, extrude + revolve and loft + sweep joined the demo vocabulary.
        XCTAssertEqual(m.vocabulary?.ops.count, 22)
        XCTAssertNotNil(m.catalogue)
        let calls = await hub.cadVocabularyCalls
        XCTAssertEqual(calls, 1)
        XCTAssertNil(m.loadProblem)
    }

    func testWithNoMacItSaysSoInsteadOfShowingAnEmptyList() async {
        let m = CadWorkbenchModel(hub: { nil })
        await m.load()
        XCTAssertEqual(m.loadProblem, "Connect your Mac first.")
        XCTAssertNil(m.vocabulary)
    }

    // MARK: Building

    func testBuildIsOffUntilItHasANameAndAStep() async {
        let m = await model(MockHub())
        XCTAssertEqual(m.cannotBuildBecause, "Give it a name.")
        m.draft.name = "Plug"
        XCTAssertEqual(m.cannotBuildBecause, "Add a first step.")
        _ = add(m, "box")
        XCTAssertNil(m.cannotBuildBecause)
        XCTAssertTrue(m.canBuild)
    }

    func testAddingStepsBuildingAndSeeingTheModel() async throws {
        let hub = MockHub()
        let m = await model(hub)
        m.draft.name = "Plug"
        let box = add(m, "box")
        m.draft.set("size", to: .array([.number(40), .number(40), .number(20)]), in: box)
        let hole = add(m, "cylinder")
        m.draft.set("mode", to: .string("cut"), in: hole)
        m.draft.set("diameter", to: .number(10), in: hole)
        m.draft.set("height", to: .number(30), in: hole)
        let rev = await m.build()
        XCTAssertEqual(rev?.name, "Plug")
        XCTAssertNil(m.buildProblem)
        XCTAssertEqual(rev?.sizeText, "40 × 40 × 20 mm", "the cut does not change the outside of the box")
        let parts = await hub.cadCreatedParts
        let ops = try XCTUnwrap(parts.first?["ops"] as? [[String: Any]])
        XCTAssertEqual(ops.map { $0["op"] as? String }, ["box", "cylinder"])
        XCTAssertEqual(ops[1]["mode"] as? String, "cut", "the cut reached the hub")
        XCTAssertEqual(m.designID, rev?.design)
    }

    /// The point of cut: the same two steps as an add leave MORE plastic than as a cut. If the cut were dropped on the way to the hub
    /// the volume would not change.
    func testACutTakesMaterialAwayFromTheModel() async throws {
        func volume(cut: Bool) async throws -> Double {
            let hub = MockHub()
            let m = await model(hub)
            m.draft.name = "V"
            let box = add(m, "box")
            m.draft.set("size", to: .array([.number(40), .number(40), .number(20)]), in: box)
            let c = add(m, "cylinder")
            m.draft.set("diameter", to: .number(20), in: c); m.draft.set("height", to: .number(30), in: c)
            if cut { m.draft.set("mode", to: .string("cut"), in: c) }
            let rev = await m.build()
            return try XCTUnwrap(rev?.volumeCm3)
        }
        let added = try await volume(cut: false), cut = try await volume(cut: true)
        XCTAssertLessThan(cut, added - 3, "a 20 mm hole through a 40 mm block removes about 6 cm3")
    }

    /// THE HUB'S WORDS, NOT THE APP'S. The first step cannot cut; the sentence on screen is the hub's, character for character.
    func testARefusalIsTheHubsSentenceAndTheListIsKept() async throws {
        let m = await model(MockHub())
        m.draft.name = "Bad"
        let c = add(m, "cylinder")
        m.draft.set("mode", to: .string("cut"), in: c)
        let rev = await m.build()
        XCTAssertNil(rev)
        XCTAssertEqual(m.buildProblem, "The first step has to make something solid; it cannot round, cut or letter a part that does not exist yet.")
        XCTAssertEqual(m.draft.steps.count, 1, "the customer's work is still there to fix")
        XCTAssertNil(m.designID)
        XCTAssertTrue(m.canBuild, "fixing it and trying again is possible")
    }

    func testEmptyLetteringIsRefusedByTheHubWithItsOwnSentence() async {
        let m = await model(MockHub())
        m.draft.name = "Sign"
        _ = add(m, "box"); _ = add(m, "emboss_text")
        _ = await m.build()
        XCTAssertEqual(m.buildProblem, "The step 'emboss_text' (raised or engraved lettering): the lettering cannot be empty.")
    }

    func testTheOutlineOfAPrismIsBuiltFromTheCornerPoints() async throws {
        let m = await model(MockHub())
        m.draft.name = "Wedge"
        let p = add(m, "prism")
        m.draft.set("profile", to: CadProfile(kind: .polygon, points: [[0, 0], [60, 0], [0, 30]]).value, in: p)
        m.draft.set("height", to: .number(10), in: p)
        let rev = await m.build()
        XCTAssertEqual(try XCTUnwrap(rev?.dimensionsMm?.last), 10, accuracy: 1, "the demo draws on a grid, so within a millimetre")
        XCTAssertEqual(CadProfile(rev?.partDocument?.object?["ops"]?.array?.first?.object?["profile"])?.points.count, 3)
    }

    // MARK: Editing what was built

    private func built() async throws -> (CadWorkbenchModel, MockHub) {
        let hub = MockHub()
        let m = await model(hub)
        m.draft.name = "Cup"
        _ = add(m, "box"); _ = add(m, "cylinder")
        let first = await m.build()
        _ = try XCTUnwrap(first)
        return (m, hub)
    }

    func testChangingANumberIsANewVersionNotANewDesign() async throws {
        let (m, hub) = try await built()
        m.draft.set("height", to: .number(44), in: "cylinder")
        let rev = await m.build()
        XCTAssertEqual(rev?.revision, "r2")
        let calls = await hub.cadChangeCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].change["type"] as? String, "set")
        XCTAssertEqual((calls[0].change["values"] as? [String: Any])?["cylinder.height"] as? Int, 44)
        XCTAssertEqual(calls[0].parent, "r1")
        let designs = await hub.cadCreated
        XCTAssertEqual(designs.count, 1, "no second design")
        XCTAssertEqual(m.buildNote, "Saved as a new version of this design.")
    }

    /// MUTATION: make `build()` catch with `words(error)` instead of `buildWords(error)` and the first three go red.
    func testAnOldHubThatDoesNotKnowTheChangeTypeIsSaidPlainly() async throws {
        let said = "Your Mac needs a PrinterPilot update to save this kind of change. Nothing was lost."
        for failure in [HubError.notFound, HubError.server(status: 404, message: "Not Found"),
                        HubError.server(status: 422, message: "change.type must be one of set, add, remove, move")] {
            let (m, hub) = try await built()
            await hub.setCadChangeFailure(failure)
            m.draft.set("height", to: .number(44), in: "cylinder")
            let rev = await m.build()
            XCTAssertNil(rev)
            XCTAssertEqual(m.buildProblem, said, "\(failure)")
            XCTAssertEqual(m.draft.steps.count, 2, "the customer's work is still there")
        }
        // Any OTHER refusal stays the hub's own words.
        let (m, hub) = try await built()
        await hub.setCadChangeFailure(HubError.server(status: 422, message: "The height has to be above zero."))
        m.draft.set("height", to: .number(44), in: "cylinder")
        _ = await m.build()
        XCTAssertEqual(m.buildProblem, "The height has to be above zero.")
    }

    func testDeletingAStepSendsARemove() async throws {
        let (m, hub) = try await built()
        m.draft.remove(id: "cylinder")
        _ = await m.build()
        let calls = await hub.cadChangeCalls
        XCTAssertEqual(calls.first?.change["type"] as? String, "remove")
        XCTAssertEqual(calls.first?.change["ids"] as? [String], ["cylinder"])
    }

    func testAddingAStepSendsAnAddAtTheEnd() async throws {
        let (m, hub) = try await built()
        _ = add(m, "pot")
        _ = await m.build()
        let calls = await hub.cadChangeCalls
        XCTAssertEqual(calls.first?.change["type"] as? String, "add")
        XCTAssertEqual(m.draft.steps.map(\.id), ["box", "cylinder", "pot"])
    }

    /// Reordering used to fork a NEW design. It is now a version of the same one, sent as the whole list (`replace`).
    /// MUTATION: make `plan(against:)` return `.newDesign` for a reorder and this fails (two designs, no change call).
    func testReorderingIsANewVersionOfTheSameDesign() async throws {
        let (m, hub) = try await built()
        m.draft.moveUp(id: "cylinder")
        let rev = await m.build()
        XCTAssertEqual(rev?.revision, "r2")
        let designs = await hub.cadCreated
        XCTAssertEqual(designs.count, 1, "no second design")
        let calls = await hub.cadChangeCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].change["type"] as? String, "replace")
        XCTAssertEqual((calls[0].change["ops"] as? [[String: Any]])?.map { $0["id"] as? String }, ["cylinder", "box"])
        XCTAssertEqual(calls[0].parent, "r1")
        XCTAssertTrue(try XCTUnwrap(m.buildNote).hasPrefix("Saved as a new version of this design."))
        let d = try await hub.cadDesign(id: "mock-1")
        XCTAssertEqual(d.revisions.last?.intent, "Put the steps in a new order.")
    }

    func testInsertingInTheMiddleIsANewVersionToo() async throws {
        let (m, hub) = try await built()
        m.draft.add(m.draft.newStep(m.op("pot")!), after: 0)
        _ = await m.build()
        let calls = await hub.cadChangeCalls
        XCTAssertEqual(calls.first?.change["type"] as? String, "replace")
        XCTAssertEqual(m.designID, "mock-1")
        XCTAssertNil(m.pendingNewDesignReason, "nothing to warn about: it is the same design")
    }

    func testNothingChangedCannotBeBuiltAgain() async throws {
        let (m, _) = try await built()
        XCTAssertEqual(m.cannotBuildBecause, "Nothing has changed since the last build.")
        XCTAssertFalse(m.changedSinceBuild)
        m.draft.set("height", to: .number(44), in: "cylinder")
        XCTAssertTrue(m.changedSinceBuild)
        XCTAssertTrue(m.canBuild)
    }

    func testARefusedChangeKeepsTheDraftAndTheHubsWords() async throws {
        let (m, _) = try await built()
        m.draft.remove(id: "box")
        _ = add(m, "pot")                     // a remove AND an add: two kinds, so a new design from a part whose first step is a pot: fine
        m.draft.set("mode", to: .string("cut"), in: "cylinder")
        m.draft.moveUp(id: "cylinder")        // the cut cylinder is now first
        let rev = await m.build()
        XCTAssertNil(rev)
        XCTAssertEqual(m.buildProblem?.hasPrefix("The first step has to make something solid"), true)
        XCTAssertEqual(m.designID, "mock-1", "still working on the same design")
        XCTAssertEqual(m.draft.steps.map(\.id), ["cylinder", "pot"], "the customer's list is exactly as they left it")
        XCTAssertTrue(m.draft.step("cylinder")?.cuts == true)
    }

    // MARK: Not losing work

    func testClosingNeedsConfirmingWhileThereIsWorkNotYetBuilt() async throws {
        let m = await model(MockHub())
        XCTAssertFalse(m.hasUnsavedWork, "an empty screen can be closed freely")
        _ = add(m, "box")
        XCTAssertTrue(m.hasUnsavedWork, "steps with nothing built from them")
        m.draft.name = "Cup"
        let r = await m.build()
        XCTAssertNotNil(r)
        XCTAssertFalse(m.hasUnsavedWork, "built: nothing to lose")
        m.draft.set("mode", to: .string("cut"), in: "box")
        XCTAssertTrue(m.hasUnsavedWork, "an edit since the build")
    }

    func testANameAloneIsWorkWorthConfirming() async {
        let m = await model(MockHub())
        m.draft.name = "Cup"
        XCTAssertTrue(m.hasUnsavedWork)
    }

    func testNoEditTheScreenCanMakeWarnsOfANewDesign() async throws {
        let (m, _) = try await built()
        m.draft.set("height", to: .number(44), in: "cylinder")
        XCTAssertNil(m.pendingNewDesignReason)
        m.draft.moveUp(id: "cylinder")
        XCTAssertNil(m.pendingNewDesignReason)
        m.draft.name = "Mug"
        XCTAssertNil(m.pendingNewDesignReason)
    }

    func testOpeningABuiltDesignGivesItsStepsBack() async throws {
        let (m, hub) = try await built()
        let rev = try XCTUnwrap(m.built)
        let again = CadWorkbenchModel(hub: { hub }, opening: rev)
        await again.load()
        XCTAssertEqual(again.draft.steps.map(\.id), ["box", "cylinder"])
        XCTAssertEqual(again.draft.name, "Cup")
        XCTAssertTrue(again.isEditingExisting)
        XCTAssertEqual(again.cannotBuildBecause, "Nothing has changed since the last build.")
    }

    func testTheStepLimitIsTheHubs() async {
        let m = await model(MockHub())
        for _ in 0..<(m.vocabulary?.maxSteps ?? 0) { _ = add(m, "box") }
        XCTAssertTrue(m.atStepLimit)
        XCTAssertNil(m.addStep(m.op("box")!))
        XCTAssertEqual(m.draft.steps.count, 60)
    }

    func testChangingTheShapeOfAShapeStepResetsItsSettings() async throws {
        let m = await model(MockHub())
        let box = MockShapes.catalogue().spec("box")!, star = MockShapes.catalogue().spec("star")!
        let id = m.addStep(m.op("shape")!, shape: box)!
        XCTAssertEqual(m.draft.step(id)?.values["params"]?.object?["width"], .number(40))
        m.changeShape(of: id, to: star)
        XCTAssertEqual(m.draft.step(id)?.values["kind"], .string("star"))
        XCTAssertEqual(m.draft.step(id)?.values["params"]?.object?["points"], .number(5))
        XCTAssertNil(m.draft.step(id)?.values["params"]?.object?["width"])
    }

    // MARK: Several shapes in one design

    /// **SHAPES HAD TO BECOME MULTI-SHAPE.** opens `NewDesignSheet`, which picks ONE shape, edits that shape's settings
    /// and builds it -- there was no second shape to be had.
    ///
    /// The fix reuses CAD rather than writing a second importer, because a design here already IS a list of
    /// steps and a step can be a catalogue shape. This is the guarantee that made the reuse worth it: the same
    /// `addStep` takes a second and a third shape into one draft, each keeping its own settings.
    ///
    /// MUTANT: have `addStep` replace the shape step instead of appending, or share one `params` dictionary
    /// between steps.
    func testSeveralShapesGoIntoOneDesignEachKeepingItsOwnSettings() async throws {
        let m = await model(MockHub())
        let cat = MockShapes.catalogue()
        let box = try XCTUnwrap(cat.spec("box")), star = try XCTUnwrap(cat.spec("star"))
        let op = try XCTUnwrap(m.shapeOp)

        let first = try XCTUnwrap(m.addStep(op, shape: box))
        let second = try XCTUnwrap(m.addStep(op, shape: star))
        let third = try XCTUnwrap(m.addStep(op, shape: box))

        XCTAssertEqual(m.draft.steps.count, 3, "a second shape must ADD, never replace the first")
        XCTAssertEqual(m.draft.steps.map(\.id), [first, second, third], "and in the order they were brought in")
        XCTAssertEqual(m.draft.step(first)?.values["kind"], .string("box"))
        XCTAssertEqual(m.draft.step(second)?.values["kind"], .string("star"))
        // Each shape's own settings, not one dictionary shared between them: editing the second must not move
        // the first, which is the whole difference between several shapes and one shape shown three times.
        XCTAssertEqual(m.draft.step(first)?.values["params"]?.object?["width"], .number(40))
        XCTAssertEqual(m.draft.step(second)?.values["params"]?.object?["points"], .number(5))
        XCTAssertNil(m.draft.step(second)?.values["params"]?.object?["width"])
        m.changeShape(of: second, to: box)
        XCTAssertEqual(m.draft.step(first)?.values["kind"], .string("box"))
        XCTAssertEqual(m.draft.steps.count, 3, "changing one shape does not add or lose a step")
    }

    /// **MOVING THE DOOR MUST NOT ADD FRICTION TO IT.** Build is off without a name ("Give it a name."), and the
    /// one-shape editor that "Start from a basic shape" used to open pre-filled the name from the shape
    /// (`ShapeEditorModel.init`: `name = spec.name`). Routing that door at the step list would otherwise have
    /// meant: pick a box, then be refused a build until you type something -- a regression introduced by the
    /// move and by no decision anyone took.
    ///
    /// And it only ever fills a BLANK: a name the customer typed is theirs.
    /// MUTANT: drop the seeding, or let it overwrite a name that is already there.
    func testTheFirstShapeProposesTheNameAndNeverOverwritesOne() async throws {
        let cat = MockShapes.catalogue()
        let box = try XCTUnwrap(cat.spec("box")), star = try XCTUnwrap(cat.spec("star"))

        let fresh = await model(MockHub())
        let op = try XCTUnwrap(fresh.shapeOp)
        XCTAssertTrue(fresh.trimmedName.isEmpty, "a new design starts unnamed")
        fresh.addStep(op, shape: box)
        XCTAssertEqual(fresh.draft.name, box.name, "the shape names the design, so Build is on straight away")
        XCTAssertNil(fresh.cannotBuildBecause, "one shape and nothing typed must be buildable")
        fresh.addStep(op, shape: star)
        XCTAssertEqual(fresh.draft.name, box.name, "the second shape must not rename the design")

        let typed = await model(MockHub())
        typed.draft.name = "Broom hook"
        typed.addStep(try XCTUnwrap(typed.shapeOp), shape: box)
        XCTAssertEqual(typed.draft.name, "Broom hook", "a name the customer typed is theirs")

        // A step that is NOT a shape names nothing: there is no shape to take a name from.
        let plain = await model(MockHub())
        plain.addStep(try XCTUnwrap(plain.op("fillet")))
        XCTAssertTrue(plain.trimmedName.isEmpty)
    }

    /// **"ADD ANOTHER SHAPE" MUST NOT QUIETLY RESET THE SIZES THEY JUST CHOSE.** That button hands the shape
    /// from the one-shape screen into the step list, and the whole reason the one-shape screen exists is that
    /// you size a shape there against a live preview. Handing over the SHAPE and not its SETTINGS would throw
    /// that away at the moment of pressing a button labelled "add", which is worse than having no button.
    ///
    /// It goes through `ShapeDraft(spec:params:)` either way, so a handed-over value is vetted exactly as a
    /// freshly picked one is: out of range is moved inside the range, and a setting the shape does not have is
    /// dropped rather than carried into a build that would refuse it.
    ///
    /// MUTANT: ignore `settings` in `addStep`, or pass the handed-over dictionary straight through without
    /// `ShapeDraft`.
    func testAHandedOverShapeKeepsItsSettingsAndIsStillVetted() async throws {
        let m = await model(MockHub())
        let op = try XCTUnwrap(m.shapeOp)
        let box = try XCTUnwrap(MockShapes.catalogue().spec("box"))

        // The defaults, for comparison: this is what a fresh pick gives.
        let fresh = try XCTUnwrap(m.addStep(op, shape: box))
        XCTAssertEqual(m.draft.step(fresh)?.values["params"]?.object?["width"], .number(40))

        // Now a shape the customer has already sized.
        let sized = try XCTUnwrap(m.addStep(op, shape: box, settings: ["width": 123.0, "depth": 45.0]))
        XCTAssertEqual(m.draft.step(sized)?.values["params"]?.object?["width"], .number(123),
                       "the width they chose must survive the hand-over")
        XCTAssertEqual(m.draft.step(sized)?.values["params"]?.object?["depth"], .number(45))
        XCTAssertEqual(m.draft.step(fresh)?.values["params"]?.object?["width"], .number(40),
                       "and must not reach back into the step that was already there")

        // STILL VETTED. A width far outside the shape's range is moved inside it, not carried through.
        let silly = try XCTUnwrap(m.addStep(op, shape: box, settings: ["width": 999_999.0]))
        let w = try XCTUnwrap(m.draft.step(silly)?.values["params"]?.object?["width"]?.number)
        XCTAssertLessThan(w, 999_999, "an out-of-range size must be snapped, or the next build just refuses it")
        // And a setting this shape does not have is dropped rather than sent to the Mac.
        let bogus = try XCTUnwrap(m.addStep(op, shape: box, settings: ["not_a_setting": 7.0]))
        XCTAssertNil(m.draft.step(bogus)?.values["params"]?.object?["not_a_setting"])
    }

    /// The seed is what "Add another shape" actually hands over, and it is equal by what it DESCRIBES rather
    /// than by its identity -- the identity is fresh each time so the sheet presents again on a second press
    /// instead of being swallowed as "the same item".
    /// MUTANT: make `==` compare `id`, or drop `settings` from the comparison.
    func testTheHandOverIsEqualByWhatItDescribesAndNotByItsIdentity() throws {
        let box = try XCTUnwrap(MockShapes.catalogue().spec("box"))
        let a = CadShapeSeed(spec: box, settings: ["width": 40.0], name: "Box")
        let b = CadShapeSeed(spec: box, settings: ["width": 40.0], name: "Box")
        XCTAssertEqual(a, b, "two hand-overs of the same sized shape are the same hand-over")
        XCTAssertNotEqual(a.id, b.id, "but each press is its own presentation")
        XCTAssertNotEqual(a, CadShapeSeed(spec: box, settings: ["width": 41.0], name: "Box"))
        XCTAssertNotEqual(a, CadShapeSeed(spec: box, settings: ["width": 40.0], name: "Other"))
    }

    /// `shapeOp` is how BOTH routes to a shape find the catalogue operation -- the shapes door, which opens on
    /// it, and the add-step picker, which jumps straight to the shapes for it. It is found by the SHAPE of the
    /// operation's fields and never by its name, because nothing in this app names an operation: the hub's
    /// vocabulary does. One definition means the two routes cannot disagree about which operation that is.
    ///
    /// MUTANT: hard-code `op("shape")`, or return the first operation in the vocabulary.
    func testTheShapeOperationIsFoundByItsFieldsAndIsTheOneTheAddStepPickerUses() async throws {
        let m = await model(MockHub())
        let op = try XCTUnwrap(m.shapeOp, "the hub's vocabulary offers a catalogue operation")
        XCTAssertTrue(op.fields.contains { $0.kind == .params },
                      "it is the operation whose settings ARE a shape's settings")
        XCTAssertEqual(op.id, m.op(op.id)?.id, "it is an operation the vocabulary really has")
        XCTAssertEqual(try XCTUnwrap(m.vocabulary).ops.filter { $0.fields.contains { $0.kind == .params } }.count, 1,
                       "exactly one, so 'the shape operation' is not ambiguous")

        // And with no Mac there is no vocabulary, so there is no shape operation either: the shapes door then
        // shows the workbench's own "Connect your Mac first" rather than a picker that can add nothing. Folded
        // in here rather than standing as its own test, because on its own it only asserts that nil comes out
        // of nil -- a test no honest mutation can kill.
        let noMac = CadWorkbenchModel(hub: { nil })
        await noMac.load()
        XCTAssertNil(noMac.shapeOp)
    }

    // MARK: The model, the files, the print time

    func testTheBuiltModelIsFetchedFromTheExport() async throws {
        let (m, hub) = try await built()
        let loader = CadMeshLoader(hub: { hub })
        await loader.load(design: m.designID!, revision: m.headRevision!)
        XCTAssertEqual(loader.state, .ready)
        XCTAssertEqual(loader.mesh?.sizeText.isEmpty, false)
        let calls = await hub.cadExportCalls
        XCTAssertEqual(calls.last?.format, "stl")
        await loader.load(design: m.designID!, revision: m.headRevision!)
        let after = await hub.cadExportCalls
        XCTAssertEqual(after.count, calls.count, "the same version is not fetched twice")
    }

    func testAnExportTheMacCannotMakeIsTheMacsWords() async {
        let loader = CadMeshLoader(hub: { MockHub() })
        await loader.load(design: "nope", revision: "r1")
        XCTAssertEqual(loader.state, .failed(HubError.notFound.message))
    }

    func testPrintTimeIsAskedOfTheSlicerAndPolled() async throws {
        let (m, hub) = try await built()
        let t = CadPrintTimeModel(hub: { hub }, pause: { _ in })
        await t.measure(design: m.designID!, revision: m.headRevision!)
        XCTAssertEqual(t.state, .done("The slicer says it will take 1 h 12 min."), "the hub's sentence, as it came")
        let polls = await hub.cadJobPolls
        XCTAssertGreaterThanOrEqual(polls, 2)
    }

    func testVersionsComeFromTheDesignRoute() async throws {
        let (m, hub) = try await built()
        m.draft.set("height", to: .number(44), in: "cylinder")
        _ = await m.build()
        let d = try await hub.cadDesign(id: m.designID!)
        XCTAssertEqual(d.revisions.map(\.id), ["r1", "r2"])
        XCTAssertEqual(d.revisions.last?.intent, "Changed cylinder.height.")
        XCTAssertNotNil(d.revisions.last?.sizeText)
    }

    func testAPictureIsUploadedToTheDesignAndTheHubsRefusalIsShown() async throws {
        let (m, hub) = try await built()
        let a = try await hub.addCadAsset(design: m.designID!, data: Data([0x89, 0x50, 0x4E, 0x47, 1, 2, 3]))
        XCTAssertEqual(a.asset.count, 64); XCTAssertEqual(a.kind, "png")
        do { _ = try await hub.addCadAsset(design: m.designID!, data: Data(count: 2_000_000)); XCTFail() }
        catch { XCTAssertEqual(CadWorkbenchModel.words(error), "That picture is over 1 MB. Use a smaller picture, or an SVG.") }
        XCTAssertEqual(CadAssetPrep.acceptable(Data([0x89, 0x50, 0x4E, 0x47, 9])), Data([0x89, 0x50, 0x4E, 0x47, 9]))
        XCTAssertEqual(CadAssetPrep.acceptable(Data("<svg xmlns='x'/>".utf8)), Data("<svg xmlns='x'/>".utf8))
    }

    // MARK: The wire

    /// THE SNAKE_CASE TRAP, for a whole part: `HubCoding` turns `rotate_z` into `rotateZ` and the document the editor writes back must
    /// have the hub's spelling.
    func testAPartReadThroughHubCodingKeepsTheHubsKeyNames() throws {
        let json = #"{"design":"d","revision":"r1","name":"n","ready":true,"checks":[],"part":{"schema":1,"name":"n","ops":[{"id":"body","op":"box","size":[1,2,3],"at":[0,0,0],"rotate_z":0,"corner_radius":1,"mode":"add"}]},"files":{"stl":"/x","3mf":"/y"}}"#
        let rev = try HubCoding.decode(CadRevision.self, from: Data(json.utf8))
        let step = try XCTUnwrap(CadPartDraft(partDocument: rev.partDocument)?.steps.first)
        XCTAssertEqual(Set(step.values.keys), ["size", "at", "rotate_z", "corner_radius", "mode"])
        XCTAssertEqual(rev.exportFormats, ["3mf", "stl"])
    }

    func testAChangeIsWrittenTheWayTheHubReadsIt() {
        XCTAssertEqual(CadChange.remove(ids: ["a"]).json["type"] as? String, "remove")
        let set = CadChange.set(values: ["a.height": .number(5)]).json
        XCTAssertEqual(set["type"] as? String, "set")
        XCTAssertEqual((set["values"] as? [String: Any])?["a.height"] as? Int, 5)
        let add = CadChange.add(ops: [["id": .string("x"), "op": .string("box")]]).json
        XCTAssertEqual((add["ops"] as? [[String: Any]])?.first?["op"] as? String, "box")
    }
}


// MARK: - "Change this model": the step list with the file as its first step (hub)

@MainActor
final class CadStartFromModelTests: XCTestCase {
    /// MUTATION: send `part` instead of `from_model`, or open the workbench empty -> the first step is not the model.
    func testChangeThisModelOpensTheStepsWithTheFileFirstAndAHoleIsANewVersion() async throws {
        let hub = MockHub()
        let library = try await hub.library()
        let c = try XCTUnwrap(ModelWork.libraryView(library).models.first { $0.id == "model-gridfinity" })
        let rev = try await CadFromModel.start(hub: hub, model: c).get()
        let m = CadWorkbenchModel(hub: { hub }, opening: rev)
        await m.load()
        let first = try XCTUnwrap(m.draft.steps.first)
        XCTAssertEqual(first.op, "mesh")
        XCTAssertEqual(m.title(of: first), "Start from Gridfinity bin 4x2")
        XCTAssertTrue(m.isEditingExisting)
        let offered = try XCTUnwrap(m.vocabulary).addable(after: m.draft.steps).map(\.id)
        XCTAssertFalse(offered.contains("mesh")); XCTAssertFalse(offered.contains("fillet"))
        let hole = try XCTUnwrap(m.addStep(try XCTUnwrap(m.op("cylinder"))))
        m.draft.set("mode", to: .string("cut"), in: hole)
        let v2 = await m.build()
        XCTAssertNotNil(v2, m.buildProblem ?? "")
        XCTAssertEqual(m.buildNote, "Saved as a new version of this design.")
        XCTAssertEqual(v2?.design, rev.design)
    }

    func testAnOlderMacIsToldInWordsAndNoMacIsSaid() async throws {
        let c = ModelWork.Choice(id: "x", name: "X", format: "3MF", detail: "")
        guard case .failure(let none) = await CadFromModel.start(hub: nil, model: c) else { return XCTFail("no Mac") }
        XCTAssertEqual(none.message, "Connect your Mac first. The design is made there.")
        XCTAssertEqual(CadFromModel.words(HubError.notFound), CadFromModel.needsHubUpdate)
        XCTAssertEqual(CadFromModel.words(HubError.server(status: 422, message: "Say what to start from: an option (option_set and option) or a part.")),
                       CadFromModel.needsHubUpdate)
        XCTAssertEqual(CadFromModel.words(HubError.server(status: 404, message: "I cannot find the model to start from in your Library.")),
                       "I cannot find the model to start from in your Library.")
        XCTAssertEqual(CadFromModel.body(modelId: "m1") as? [String: String], ["from_model": "m1"])
    }

    // MARK: Drawn

    // Tall enough that a step editor's Delete row is on screen. 1500 was, until #307 put the 220pt live model card at the top of
    // the editor: a box's Delete row then started at ~1490 and its frame fell outside the window, so the probe was filtered out.
    private let size = CGSize(width: 390, height: 2000)

    private func render<V: View>(_ name: String, _ content: V) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.6))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    /// The danger tint of "Delete step": its pale red face (`ppSecondary(tint: Theme.danger)`, the red at 18% on the page,
    /// about #F0DCD8; it carries dark words, never red ones). This used to count STRONGLY red pixels, which the button never
    /// had: what it counted was the unthemed segmented control above it (SwiftUI's `.pink`, drawn when no `.appTheme` is set),
    /// so it passed for the wrong reason and broke when that default became pale.
    private func red(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) {
            let r = Int(data[i]), g = Int(data[i + 1]), b = Int(data[i + 2])
            if r > 225 && r - g >= 12 && r - b >= 14 && abs(g - b) <= 10 { n += 1 }      // a pale warm red, not the page or a card
        }
        return n
    }

    /// THE START STEP AS DRAWN: "Start from <name>" on screen, and no red Delete; a box's editor has its Delete. MUTATION: drop the
    /// `startsFromModel` branch in `CadStepEditorView` -> the start step gets a Delete button (red pixels) and no title card.
    func testTheStartStepIsDrawnReadOnlyWithNoDelete() async throws {
        let hub = MockHub()
        let library = try await hub.library()
        let c = try XCTUnwrap(ModelWork.libraryView(library).models.first { $0.id == "model-gridfinity" })
        let rev = try await CadFromModel.start(hub: hub, model: c).get()
        let m = CadWorkbenchModel(hub: { hub }, opening: rev)
        await m.load()
        let start = try XCTUnwrap(m.draft.steps.first?.id)
        let box = try XCTUnwrap(m.addStep(try XCTUnwrap(m.op("box"))))
        func editor(_ id: String) -> some View {
            NavigationStack { CadStepEditorView(model: m, stepID: id, hub: { hub }) }
        }
        let startIDs = HostedUI.ids(await HostedUI.identifiers(in: editor(start), size: size, wait: 1.0))
        XCTAssertTrue(startIDs.contains("cadStartFrom"), "\(startIDs.sorted())")
        XCTAssertFalse(startIDs.contains("cadDeleteStep"), "\(startIDs.sorted())")
        let boxIDs = HostedUI.ids(await HostedUI.identifiers(in: editor(box), size: size, wait: 1.0))
        XCTAssertTrue(boxIDs.contains("cadDeleteStep"), "\(boxIDs.sorted())")
        let startRed = red(render("cad-start-from-model-step", editor(start)))
        let boxRed = red(render("cad-box-step", editor(box)))
        XCTAssertLessThan(startRed, 40, "no red Delete on the model a design starts from: \(startRed)")
        XCTAssertGreaterThan(boxRed, startRed + 150, "a box's editor draws its red Delete: box \(boxRed), start \(startRed)")
    }
}

/// The share sheet is the system's on a phone; only a UI-test launch swaps it for the sweep's stub (the simulator's share
/// service never answers). A shipped build is launched with none of the test arguments.
final class CadShareSheetPresenterTests: XCTestCase {
    func testAShippedLaunchGetsTheRealShareSheet() {
        XCTAssertEqual(CadShareSheet.presenter(arguments: []), .system)
        XCTAssertEqual(CadShareSheet.presenter(arguments: ["PrinterPilot"]), .system)
        XCTAssertEqual(CadShareSheet.presenter(arguments: ["--mockhub", "--reset-ui-state", "--seed-live-hub"]), .system)
    }

    func testOnlyTheUITestArgumentSelectsTheStub() {
        XCTAssertEqual(CadShareSheet.presenter(arguments: ["--uitesting"]), .testStub)
        XCTAssertEqual(CadShareSheet.presenter(arguments: ["--uitesting", "--seed-live-hub", "--reset-ui-state"]), .testStub)
        XCTAssertEqual(CadShareSheet.uiTestArgument, "--uitesting")
    }
}
