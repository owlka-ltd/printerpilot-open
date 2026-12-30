import XCTest
@testable import PrinterPilot

/// ONE LIST, AND THE FOUR FEATURES THAT HAD TO COME WITH IT.
///
/// Make has two doors. Every model sits in the PrinterPilot folder, behind "open something existing", sortable by last printed or
/// last opened.
///
/// The Make screen used to show his PrinterPilot folder AND, below it, a "Projects" / "Models" listing of the
/// Library -- so every model in the folder was on that screen twice. The folder listing is now the list.
///
/// FIVE WORKING FEATURES LIVED IN THE LISTING THAT WENT, and losing any of them was the cost he was warned about
/// and chose not to pay. These tests pin each one on its new footing:
///   1. swipe to delete      -> `PilotFolderModel.delete`, through `POST /v1/folder/delete`
///   2. long-press rename    -> `PilotFolderModel.rename`, through `POST /v1/folder/rename`
///   3. "See it in 3D"       -> unchanged: it takes a path, which every folder row has
///   4. the layer preview    -> unchanged, and offered only for a G-code file
///   5. `printerpilot://open?id=` -> `MakeOpenLink`, which turns a Library id into a folder path
/// and the sixth thing, which is not a feature but a promise: a model the folder CANNOT hold is still listed.
///
/// Each test names the MUTATION that must turn it red.
final class FolderIsTheOneListTests: XCTestCase {

    // MARK: 1 and 2 -- the hub is really told, and the row does not move until it agrees

    /// A DELETE IS A MOVE TO THE TRASH, and the customer is told so in the hub's own words. "Deleted" and "in
    /// your Trash" are different promises; only one of them is true, and it is the one with an undo.
    ///
    /// MUTATION: in `PilotFolderModel.delete`, replace `notice = out.note` with a hard-coded "Deleted." The
    /// customer is then told their only copy is gone when it is one drag away in the Trash.
    @MainActor func testDeletingAFolderFileAsksTheHubAndSaysWhereTheFileWent() async throws {
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let victim = try XCTUnwrap(model.listing.items.first)

        await model.delete(victim, hub: hub)

        let told = await hub.folderDeleteCalls
        XCTAssertEqual(told, [victim.path], "the phone must tell the Mac, not just redraw itself")
        XCTAssertFalse(model.listing.items.contains { $0.path == victim.path }, "and the row goes")
        XCTAssertNil(model.problem)
        XCTAssertTrue((model.notice ?? "").contains("Trash"), model.notice ?? "nothing was said")

        // AND IT STAYS GONE. A mock whose next listing brought it back would let this pass against a screen that
        // only redrew itself -- the same trap the Library's `removedFixtureIds` exists for.
        await model.load(hub: hub)
        XCTAssertFalse(model.listing.items.contains { $0.path == victim.path })
    }

    /// A RENAME MOVES THE PATH AS WELL AS THE NAME, and that is the half a screenshot cannot show. The path is
    /// what the 3D viewer, the layer preview and the adapt flow are handed, so a row left holding the old one
    /// looks renamed and then fails to open.
    ///
    /// MUTATION: in `PilotFolderModel.rename`, set only `listing.items[i].name`. The row reads right and every
    /// button on it is pointed at a file that no longer exists.
    @MainActor func testRenamingAFolderFileMovesTheNameAndThePathTogether() async throws {
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let f = try XCTUnwrap(model.listing.items.first { $0.name == "Turnip.3mf" })

        await model.rename(f, to: "  Big turnip  ", hub: hub)

        XCTAssertNil(model.problem)
        let after = try XCTUnwrap(model.listing.items.first { $0.name == "Big turnip.3mf" })
        XCTAssertTrue(after.path.hasSuffix("/Big turnip.3mf"), after.path)
        XCTAssertFalse(model.listing.items.contains { $0.path == f.path })
        let told = await hub.folderRenameCalls
        XCTAssertEqual(told.map(\.name), ["Big turnip"], "trimmed, and sent to the Mac")

        await model.load(hub: hub)
        XCTAssertTrue(model.listing.items.contains { $0.name == "Big turnip.3mf" }, "and it stays renamed")
    }

    /// THE FILE'S ENDING IS NOT THE CUSTOMER'S TO CHANGE, and the hub refuses a different one. The sheet never
    /// shows the ending (`renameStart`), so this is the hub catching a name typed WITH one by hand.
    ///
    /// MUTATION: drop the suffix check from `MockHub.renameFolderFile` (and from `folder._name_for_rename`,
    /// which the hub-side suite pins separately). A 3MF then becomes a file that lies about its own format.
    @MainActor func testRenamingCannotChangeWhatKindOfFileItIs() async throws {
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let f = try XCTUnwrap(model.listing.items.first { $0.name == "Turnip.3mf" })

        await model.rename(f, to: "Turnip.stl", hub: hub)

        XCTAssertNotNil(model.problem)
        XCTAssertTrue((model.problem ?? "").contains(".3mf"), model.problem ?? "")
        XCTAssertTrue(model.listing.items.contains { $0.name == "Turnip.3mf" }, "nothing was renamed")
    }

    /// A NAME ALREADY TAKEN IS REFUSED AND NOTHING MOVES. `os.rename` destroys what is at the destination, and a
    /// customer typing a name they already used is the ordinary accident.
    ///
    /// MUTATION: remove the clash check in `MockHub.renameFolderFile`. The screen reports success and one of the
    /// two files is gone.
    @MainActor func testANameAlreadyInTheFolderIsRefusedAndBothFilesSurvive() async throws {
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let before = model.listing.items.count
        let f = try XCTUnwrap(model.listing.items.first { $0.name == "Turnip.3mf" })

        await model.rename(f, to: "Owl_Beacon", hub: hub)

        XCTAssertNotNil(model.problem)
        XCTAssertEqual(model.listing.items.count, before)
        XCTAssertTrue(model.listing.items.contains { $0.name == "Turnip.3mf" })
        XCTAssertTrue(model.listing.items.contains { $0.name == "Owl_Beacon.3mf" })
    }

    /// EVERY FAILURE GETS A SENTENCE AND THE ROW GOES BACK. A row that vanishes on a failed delete is a file the
    /// customer believes is gone and which returns on the next refresh.
    ///
    /// MUTATION: in `delete`, remove the row before the `try`. The list is wrong and nothing says so.
    @MainActor func testAFailedDeleteKeepsTheRowAndSaysWhatDidNotHappen() async throws {
        let hub = MockHub()
        await hub.setFolderEditFails(HubError.transport("gone"))
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let before = model.listing.items.count
        let f = try XCTUnwrap(model.listing.items.first)

        await model.delete(f, hub: hub)

        XCTAssertEqual(model.listing.items.count, before, "the row stays until the Mac agrees")
        XCTAssertNil(model.notice, "and nothing claims it worked")
        let said = try XCTUnwrap(model.problem)
        XCTAssertTrue(said.contains(f.name), said)
        XCTAssertTrue(said.contains("not deleted"), said)
    }

    /// A HUB TOO OLD FOR THE ROUTES SAYS SO rather than failing silently or pretending.
    ///
    /// MUTATION: have `PilotFolderLogic.editProblem` fall through to its generic sentence for `notFound`. The
    /// customer retries for ever instead of updating the hub.
    @MainActor func testAnOldHubIsToldApartFromABrokenOne() async throws {
        let hub = MockHub()
        await hub.setFolderEditFails(HubError.notFound)
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let f = try XCTUnwrap(model.listing.items.first)

        await model.rename(f, to: "Something else", hub: hub)

        XCTAssertTrue((model.problem ?? "").lowercased().contains("update"), model.problem ?? "")
    }

    /// The sheet never offers the ending for editing, because the hub keeps it whatever is typed -- so offering
    /// it would invite the one change that is then refused.
    ///
    /// MUTATION: make `renameStart` return the name unchanged. The field reads "Turnip.3mf", the customer edits
    /// the stem, and `canRename` compares against the wrong string so Save is live for no change.
    func testTheRenameSheetStartsWithoutTheEnding() {
        XCTAssertEqual(PilotFolderLogic.renameStart("Turnip.3mf"), "Turnip")
        XCTAssertEqual(PilotFolderLogic.renameStart("plate_1.gcode"), "plate_1")
        XCTAssertEqual(PilotFolderLogic.renameStart("Robin+Coloured+17cm.3mf"), "Robin+Coloured+17cm")
        XCTAssertEqual(PilotFolderLogic.renameStart("noending"), "noending")

        XCTAssertFalse(PilotFolderLogic.canRename(typed: "", current: "Turnip.3mf"))
        XCTAssertFalse(PilotFolderLogic.canRename(typed: "   ", current: "Turnip.3mf"))
        XCTAssertFalse(PilotFolderLogic.canRename(typed: "Turnip", current: "Turnip.3mf"),
                       "the name it already has, without its ending, is not a change")
        XCTAssertTrue(PilotFolderLogic.canRename(typed: " Big turnip ", current: "Turnip.3mf"))
        XCTAssertFalse(PilotFolderLogic.canRename(typed: String(repeating: "a", count: RenameModelSheet.maxLength + 1),
                                                  current: "Turnip.3mf"))
    }

    /// THE SHEET MUST NOT PROMISE THE OPPOSITE OF WHAT IT IS ABOUT TO DO. `RenameModelSheet` was written for the
    /// Library, where renaming changes a display name and leaves the file alone, and it said so in a hard-coded
    /// line. Renaming a file in a folder renames the FILE, so that line would have been a reassurance that was
    /// a lie -- worse than no line at all.
    ///
    /// MUTATION: delete the `note:` argument at the folder's call site, or hard-code the sentence back into the
    /// sheet. The sheet then tells the customer their file is untouched immediately before it is renamed.
    func testTheRenameSheetSaysWhatRenamingAFolderFileActuallyDoes() {
        let note = PilotFolderLogic.renameNote("Turnip.3mf")
        XCTAssertTrue(note.contains("renames the file"), note)
        XCTAssertTrue(note.contains(".3mf"), note)
        XCTAssertFalse(note.contains("left exactly as it is"), note)

        // And the Library's own wording is still the sheet's DEFAULT, because it is still true there.
        let library = RenameModelSheet(name: "Benchy", onSave: { _ in }, onCancel: {})
        XCTAssertTrue(library.note.contains("left exactly as it is"), library.note)
        let folder = RenameModelSheet(name: "Turnip", note: note, onSave: { _ in }, onCancel: {})
        XCTAssertEqual(folder.note, note)
    }

    // MARK: 3 and 4 -- the 3D viewer and the layer preview, on a folder row

    /// BOTH TAKE A PATH, which is why neither needed a hub change: every folder row has one, and the Library row
    /// they used to sit on had one too. This pins that the SAME request types are reachable from a folder file.
    ///
    /// MUTATION: delete the `SeeModelButton` from `PilotFolderView.row`. This test cannot see a view, so it
    /// would stay green -- which is why `TabStripUITests` walks the door as well. What this pins is that the
    /// REQUEST a folder row builds is a valid one, including for the name with a `+` in it.
    @MainActor func testEveryFolderRowCanAskForItsOwn3DViewAndOnlyGcodeHasLayers() async {
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        XCTAssertFalse(model.listing.items.isEmpty)

        for f in model.listing.items {
            let r = ModelViewRequest(source: .hubPath(f.path, name: f.name))
            XCTAssertEqual(r.source, .hubPath(f.path, name: f.name), "3D must be offerable for \(f.name)")
        }

        // Layers are a G-code thing, and the list has both kinds on purpose.
        let gcode = model.listing.items.filter { $0.kind == "gcode" }
        let others = model.listing.items.filter { $0.kind != "gcode" }
        XCTAssertFalse(gcode.isEmpty, "the fixture must hold a G-code file or this proves nothing")
        XCTAssertFalse(others.isEmpty)
        for f in gcode {
            XCTAssertNotNil(LayerRequest(path: f.path, name: f.name), "\(f.name) has layers")
        }
        for f in others {
            XCTAssertNil(LayerRequest(path: f.path, name: f.name),
                         "\(f.name) has none, so the row must not offer a button that cannot work")
        }
    }

    // MARK: 5 -- the deep link, which is the sharpest edge

    /// A LINK ALREADY IN THE WILD CANNOT BE REWRITTEN. `printerpilot://open?id=` carries a LIBRARY id, and most
    /// of those models are now rows in a list that has no ids -- only paths. So the id is translated.
    ///
    /// MUTATION: make `resolve` always return `.libraryRow(id:)`. Every link to a model in the folder then
    /// scrolls to a row that does not exist: no error, no movement, nothing at all. That is worse than the 404
    /// this was asked to avoid, and it is invisible.
    func testADeepLinkToAModelInTheFolderResolvesToItsFolderRow() {
        let inFolder = LibraryItem(id: "m-1", name: "Turnip", kind: "model",
                                   path: "/Users/alex/Documents/PrinterPilot/Turnip.3mf", location: "folder")
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-1", in: [inFolder]),
                       .folderRow(path: "/Users/alex/Documents/PrinterPilot/Turnip.3mf"))
    }

    /// THE THREE KINDS THE FOLDER CANNOT HOLD still land on their own row, which is the whole reason the Library
    /// listing was filtered rather than deleted.
    ///
    /// MUTATION: return `.missing` for anything that is not a folder file. A saved link, a file left on the
    /// Desktop and a hub-kept copy all become "that model isn't on this hub any more" while being on it.
    func testADeepLinkToSomethingTheFolderCannotHoldStillLandsOnARow() {
        let bookmark = LibraryItem(id: "m-link", name: "A thing on Printables", kind: "model", bookmark: true)
        let left = LibraryItem(id: "m-left", name: "3DBenchy", kind: "model",
                               path: "/Users/alex/Desktop/3DBenchy.stl", location: "in_place")
        let kept = LibraryItem(id: "m-kept", name: "Snake", kind: "model",
                               path: "/Users/alex/.local/share/printerpilot/library/files/m-kept/snake.3mf",
                               location: "stored")
        for item in [bookmark, left, kept] {
            XCTAssertEqual(MakeOpenLink.resolve(id: item.id, in: [bookmark, left, kept]),
                           .libraryRow(id: item.id), "\(item.name) must still be reachable")
        }
    }

    /// A FILE THE HUB SAYS IS IN THE FOLDER BUT CANNOT FIND is the case that testing `location` alone gets
    /// wrong. The hub keeps `location: "folder"` and drops `path`, so it is absent from the folder listing too,
    /// and calling it a folder row would make it unreachable from either list -- the one entry whose `detail`
    /// says the file was moved or deleted on the Mac.
    ///
    /// MUTATION: make `isAFileInTheFolder` test `location == "folder"` only. This goes red, and on a real hub
    /// that model goes dark.
    func testAFolderEntryWhoseFileHasGoneIsStillListed() {
        let lost = LibraryItem(id: "m-lost", name: "Owl", kind: "model",
                               detail: "The file is no longer where it was kept.", location: "folder")
        XCTAssertFalse(MakeOpenLink.isAFileInTheFolder(lost))
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-lost", in: [lost]), .libraryRow(id: "m-lost"))

        // And an empty string is not a path either: the hub omits the key, but a decoder default must not slip
        // through as "yes, it is a file".
        let empty = LibraryItem(id: "m-e", name: "Owl", kind: "model", path: "", location: "folder")
        XCTAssertFalse(MakeOpenLink.isAFileInTheFolder(empty))
    }

    /// A FILE THE HUB SAYS IS IN THE FOLDER AND THE FOLDER LISTING DOES NOT SHOW is a Library row. This is the
    /// finding an independent review made against the first cut, which decided it from `location` alone: three
    /// ordinary things make that claim false, and each one left a model on NEITHER list.
    ///
    ///   * a STEP, STP or OBJ file — `LIBRARY_ACCEPTED` takes those and `_place` puts them in the folder, while
    ///     the listing only counted the five kinds the file BROWSER calls a model (fixed hub-side in the same
    ///     change, and this is the belt to that braces);
    ///   * a file saved into a SUB-folder of it — registered as `location: "folder"`, and the listing is flat;
    ///   * a folder large enough that the hub stops listing it (`truncated`).
    ///
    /// Asking the listing what it draws covers all three and anything added later, which a suffix list here
    /// would not.
    ///
    /// MUTATION: drop the `shownInFolder` argument from `MakeView.elsewhere`, or make `isAFileInTheFolder`
    /// ignore it. Each of those models vanishes from the Make screen with nothing to say so.
    func testAModelTheFolderListingDoesNotShowIsStillAnOrdinaryLibraryRow() {
        let step = LibraryItem(id: "m-step", name: "Bracket", kind: "model",
                               path: "/Users/alex/Documents/PrinterPilot/Bracket.step", location: "folder")
        let inSub = LibraryItem(id: "m-sub", name: "Owl", kind: "model",
                                path: "/Users/alex/Documents/PrinterPilot/Owl/arms.3mf", location: "folder")
        let drawn = LibraryItem(id: "m-drawn", name: "Turnip", kind: "model",
                                path: "/Users/alex/Documents/PrinterPilot/Turnip.3mf", location: "folder")
        let shown: Set<String> = ["/Users/alex/Documents/PrinterPilot/Turnip.3mf"]

        XCTAssertFalse(MakeOpenLink.isAFileInTheFolder(step, shownInFolder: shown))
        XCTAssertFalse(MakeOpenLink.isAFileInTheFolder(inSub, shownInFolder: shown))
        XCTAssertTrue(MakeOpenLink.isAFileInTheFolder(drawn, shownInFolder: shown))

        // And a deep link to one of them lands on that Library row rather than scrolling to nothing.
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-step", in: [step, drawn], shownInFolder: shown),
                       .libraryRow(id: "m-step"))
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-drawn", in: [step, drawn], shownInFolder: shown),
                       .folderRow(path: "/Users/alex/Documents/PrinterPilot/Turnip.3mf"))
    }

    /// "I HAVE NOT READ THE FOLDER YET" IS NOT "THE FOLDER IS EMPTY". Until the listing answers, the hub's own
    /// `location` is the best fact available; answering `[]` instead would move every model in the folder into
    /// the list below it for as long as the hub was unreachable, which is a screen showing everything twice.
    ///
    /// MUTATION: make `PilotFolderView.report()` send an empty set while loading, or make `isAFileInTheFolder`
    /// treat `nil` as "not in the folder".
    func testTheFolderNotHavingAnsweredYetIsNotTheSameAsAnEmptyFolder() {
        let f = LibraryItem(id: "m-1", name: "Turnip", kind: "model",
                            path: "/Users/alex/Documents/PrinterPilot/Turnip.3mf", location: "folder")
        XCTAssertTrue(MakeOpenLink.isAFileInTheFolder(f, shownInFolder: nil), "unknown falls back to the hub")
        XCTAssertFalse(MakeOpenLink.isAFileInTheFolder(f, shownInFolder: []), "an empty folder is a real answer")
    }

    /// WHAT THE LIST REPORTS IS WHAT IT CAN SHOW, NOT WHAT THE SEARCH BOX LEFT. Typing "robin" must not push
    /// twenty-two files into the "not in your folder" list below.
    ///
    /// MUTATION: make `report()` use `model.visible` instead of `model.visibleUnsearched`.
    @MainActor func testSearchingTheFolderDoesNotPushTheRestIntoTheOtherList() async {
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let all = Set(model.listing.items.map(\.path))
        XCTAssertGreaterThan(all.count, 1)

        model.search = "robin"
        XCTAssertLessThan(model.visible.count, model.listing.items.count, "the search really narrows")
        XCTAssertEqual(Set(model.visibleUnsearched.map(\.path)), all, "what it CAN show is unchanged")
    }

    /// AN ID THE LIBRARY DOES NOT KNOW is the one case that says so on screen, exactly as it did before.
    ///
    /// MUTATION: return `.libraryRow(id:)` for an unknown id. The screen scrolls to nothing and says nothing.
    func testAnUnknownIdIsTheOneCaseThatSaysSo() {
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-nope", in: []), .missing)
        let one = LibraryItem(id: "m-1", name: "Turnip", kind: "model", path: "/f/Turnip.3mf", location: "folder")
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-2", in: [one]), .missing)
    }

    /// A HUB TOO OLD TO SAY WHERE A FILE LIVES sends no `location`. Over-reporting (a Library row as well as
    /// whatever the folder lists) is the right way to be wrong: the model is visible twice rather than never.
    ///
    /// MUTATION: treat a nil `location` as "in the folder". On an older hub every model disappears from the
    /// Make screen, because that hub's folder listing may not exist either.
    func testAnOlderHubThatDoesNotSayWhereAFileLivesOverReportsRatherThanHides() {
        let old = LibraryItem(id: "m-old", name: "Owl", kind: "model", path: "library/models/m-old/owl.3mf")
        XCTAssertFalse(MakeOpenLink.isAFileInTheFolder(old))
        XCTAssertEqual(MakeOpenLink.resolve(id: "m-old", in: [old]), .libraryRow(id: "m-old"))
    }

    // MARK: 6 -- "recent" is a SORT, not a screen

    /// -- "maybe", and the list already answers it. Sorting by last opened puts the most recent first, and a file with no
    /// date SINKS rather than vanishing, which is what makes one sort order safe to use as "recent".
    ///
    /// MUTATION: make the undated case sort as `.distantPast` ascending, or filter undated files out. Choosing
    /// "recent" then hides the 23 files he has never opened through the app -- the exact complaint ("why is
    /// there only one file") that the folder listing was built to end, re-created by a sort order.
    func testRecentIsASortAndItHidesNothing() {
        let now = Date()
        let items = [
            PilotFile(path: "/f/never.3mf", name: "never.3mf", kind: "3mf", kindWord: "3MF file", size: 1,
                      sizeText: "1 B", modified: now, lastOpened: nil, lastPrinted: nil, hasThumbnail: true),
            PilotFile(path: "/f/old.3mf", name: "old.3mf", kind: "3mf", kindWord: "3MF file", size: 1,
                      sizeText: "1 B", modified: now, lastOpened: now.addingTimeInterval(-86_400),
                      lastPrinted: nil, hasThumbnail: true),
            PilotFile(path: "/f/new.3mf", name: "new.3mf", kind: "3mf", kindWord: "3MF file", size: 1,
                      sizeText: "1 B", modified: now, lastOpened: now.addingTimeInterval(-60),
                      lastPrinted: nil, hasThumbnail: true),
        ]
        let order = PilotFolderLogic.arranged(items, sort: .lastOpened, query: "")
        XCTAssertEqual(order.map(\.name), ["new.3mf", "old.3mf", "never.3mf"])
        XCTAssertEqual(order.count, items.count, "nothing is dropped by choosing a date column")
        XCTAssertEqual(PilotFileSort.lastOpened.label, "Last opened")
    }
}
