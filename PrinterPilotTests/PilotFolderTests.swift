import XCTest
@testable import PrinterPilot

/// The PrinterPilot folder screen: the list, its sorting, the words on every row, and the model icon.
///
/// WHAT WENT WRONG. The user had 24 models in ~/Documents/PrinterPilot and the app showed him ONE. The screen read `GET
/// /v1/folder/recents` -- a record of files OPENED THROUGH PRINTERPILOT -- and that record held one entry, because files
/// copied in with Finder were never "opened" and so were never recorded.
///
/// THE RULES THESE TESTS PIN, most important first (each test names the MUTATION that must turn it red):
///   * sorting by a sparse column must not HIDE the files that have no value in it -- a file with no print date
///     sinks to the bottom, it never disappears, because disappearing files is the entire complaint;
///   * a row never shows a dash: "Not printed yet" and "Not opened here yet" say WHICH, where "—" says nothing;
///   * a thumbnail address survives a `+` in a file name (really has `Robin+Coloured+17cm.3mf`);
///   * a file with no picture gets an icon for its kind, never a blank space;
///   * Save As never replaces a file, and a saved file is in the list straight afterwards.
final class PilotFolderLogicTests: XCTestCase {
    private func f(_ name: String, size: Int = 1000, changed: Double? = nil,
                   printed: Double? = nil, opened: Double? = nil, kind: String = "3mf") -> PilotFile {
        let base = Date(timeIntervalSince1970: 1_800_000_000)
        return PilotFile(path: "/Users/alex/Documents/PrinterPilot/\(name)", name: name, kind: kind,
                         kindWord: "3MF file", size: size, sizeText: "1 KB",
                         modified: changed.map { base.addingTimeInterval($0) },
                         lastOpened: opened.map { base.addingTimeInterval($0) },
                         lastPrinted: printed.map { base.addingTimeInterval($0) },
                         hasThumbnail: kind != "stl")
    }

    // MARK: sorting

    func testSortingByAnEmptyColumnSinksTheUndatedFilesAndHidesNone() {
        // THE PROPERTY THAT MATTERS MOST. On the real Mac only 1 of 24 files has a print the hub can attribute to
        // it, so "sort by last printed" is a sort by an almost-empty column. Every file must still be there.
        //
        // MUTATION: in `arranged`, `compactMap` the files that have no date for the chosen column, or treat a nil
        // date as `.distantPast` and then filter. 23 of his 24 files vanish and the original bug is back, now
        // triggered by a sort instead of by a short record.
        let items = [f("never.3mf"), f("printed.3mf", printed: 100), f("also_never.3mf"),
                     f("printed_later.3mf", printed: 500)]
        let out = PilotFolderLogic.arranged(items, sort: .lastPrinted, query: "")

        XCTAssertEqual(out.count, 4, "no file may be dropped by sorting")
        XCTAssertEqual(out.map(\.name), ["printed_later.3mf", "printed.3mf", "also_never.3mf", "never.3mf"])
    }

    func testEveryColumnSortsNewestFirst() {
        // MUTATION: flip any one comparison to `<`. "Last printed" then shows his oldest print at the top.
        let items = [f("old.3mf", changed: 0, printed: 0, opened: 0),
                     f("new.3mf", changed: 900, printed: 900, opened: 900)]
        for sort in [PilotFileSort.lastPrinted, .lastOpened, .modified] {
            XCTAssertEqual(PilotFolderLogic.arranged(items, sort: sort, query: "").first?.name, "new.3mf",
                           "\(sort.label) should put the newest first")
        }
    }

    func testTiesAndUndatedFilesFallBackToTheNameSoTheOrderNeverReshuffles() {
        // MUTATION: drop the `byName` fallback. Two loads of the same folder can then come back in different
        // orders, which on a phone reads as rows jumping about under the thumb.
        let items = [f("b.3mf"), f("a.3mf"), f("c.3mf")]
        XCTAssertEqual(PilotFolderLogic.arranged(items, sort: .lastPrinted, query: "").map(\.name),
                       ["a.3mf", "b.3mf", "c.3mf"])
        let same = [f("b.3mf", printed: 7), f("a.3mf", printed: 7)]
        XCTAssertEqual(PilotFolderLogic.arranged(same, sort: .lastPrinted, query: "").map(\.name),
                       ["a.3mf", "b.3mf"])
    }

    func testNameAndSizeSortsWorkAndAreTellableApart() {
        // The two orders must DISAGREE on this input, or a name sort that secretly sorts by size would pass.
        // (An earlier version used "big"/"small", where alphabetical and largest-first happen to agree, so it
        // proved nothing about the name case.)
        //
        // MUTATION: make `.name` fall through to `.largest`. The second assertion goes red.
        let items = [f("zebra.3mf", size: 9_000), f("ant.3mf", size: 10)]
        XCTAssertEqual(PilotFolderLogic.arranged(items, sort: .largest, query: "").map(\.name),
                       ["zebra.3mf", "ant.3mf"], "largest first")
        XCTAssertEqual(PilotFolderLogic.arranged(items, sort: .name, query: "").map(\.name),
                       ["ant.3mf", "zebra.3mf"], "alphabetical, which is the opposite order here")
    }

    func testSearchMatchesPartOfTheNameAndIgnoresCase() {
        // MUTATION: make the filter case-sensitive or anchored. Searching "robin" then finds nothing in a folder
        // that has four Robins.
        let items = [f("Robin_SUPPORTS_v3.3mf"), f("Turnip.3mf")]
        XCTAssertEqual(PilotFolderLogic.arranged(items, sort: .name, query: "robin").map(\.name),
                       ["Robin_SUPPORTS_v3.3mf"])
        XCTAssertEqual(PilotFolderLogic.arranged(items, sort: .name, query: "   ").count, 2)
    }

    // MARK: the words on a row

    func testARowNeverShowsADashForADateItDoesNotHave() {
        // The user reads this on a phone. "—" cannot tell him whether the app forgot or he never printed it; the words can.
        // The brief is explicit: NOT "—", something a person can read.
        //
        // MUTATION: return "—" (or "") from either function. This goes red, and the screen starts lying by
        // omission about the one column he asked for.
        let bare = f("never.3mf")
        XCTAssertEqual(PilotFolderLogic.printedText(bare), "Not printed yet")
        XCTAssertEqual(PilotFolderLogic.openedText(bare), "Not opened here yet")
        for text in [PilotFolderLogic.printedText(bare), PilotFolderLogic.openedText(bare)] {
            XCTAssertFalse(text.contains("—"))
            XCTAssertFalse(text.isEmpty)
        }
    }

    func testARowWithADateSaysSo() {
        let printed = f("done.3mf", printed: 0, opened: 0)
        XCTAssertTrue(PilotFolderLogic.printedText(printed).hasPrefix("Printed "))
        XCTAssertTrue(PilotFolderLogic.openedText(printed).hasPrefix("Opened "))
    }

    func testTheRowShowsTheDateForTheColumnItIsSortedBy() {
        // MUTATION: always show `modified`. He sorts by "last printed" and every row still shows when it changed,
        // so the ordering looks arbitrary and unexplained.
        let item = f("x.3mf", changed: 0, printed: 0, opened: 0)
        XCTAssertTrue(PilotFolderLogic.detail(item, sort: .lastPrinted).contains("Printed"))
        XCTAssertTrue(PilotFolderLogic.detail(item, sort: .lastOpened).contains("Opened"))
        XCTAssertTrue(PilotFolderLogic.detail(item, sort: .modified).contains("Changed"))
        XCTAssertTrue(PilotFolderLogic.detail(item, sort: .lastPrinted).contains("1 KB"))
    }

    func testSubFoldersAreSaidOutLoudRatherThanLeftInvisible() {
        // MUTATION: return nil always. A customer with models one level down is shown fewer files than they have
        // and nothing says why.
        XCTAssertNil(PilotFolderLogic.folderNote(.empty))
        var one = PilotFolder.empty; one.folders = 1
        XCTAssertEqual(PilotFolderLogic.folderNote(one), "There is also 1 folder inside, which isn't listed here.")
        var three = PilotFolder.empty; three.folders = 3
        XCTAssertEqual(PilotFolderLogic.folderNote(three), "There are also 3 folders inside, which aren't listed here.")
    }

    /// RENAMED, NOT DELETED. This was `testTheThirdDoorPromisesTheFolderAndNotARecencyWindow` and read the third door's
    /// own title and blurb. **There is no third door** -- the user withdrew it after allowing it the day before -- so a
    /// test named for it would have had to be deleted or re-pointed, and deleting it would have thrown away a guarantee
    /// that still matters.
    ///
    /// The guarantee is unchanged and is now wider: **nothing on this screen may promise a recency window over
    /// a full folder listing.** Leaving "Recent files / The last 20 you worked on" above that list is worse than
    /// the bug it replaced, because he would read "the last 20" and count 24. It checks EVERY door rather than
    /// one, which is the version that survives the next reshuffle.
    ///
    /// The words themselves moved onto the "open" door's blurb, which is the card he reads before tapping and
    /// is where the listing now lives. They were briefly parked in statics instead; that was wrong, because a
    /// promise nothing renders is not a promise and a test asserting one pins nothing.
    ///
    /// MUTATION: put either old string back, into the statics or into any door's title or blurb. This goes red.
    func testNothingOnTheMakeTabPromisesARecencyWindowOverTheFolder() throws {
        let doors = MakeSource.doors(cadReady: true, meshyReady: true)

        // THE NEGATIVE HALF, across EVERY door rather than one. This is the part the old version could not do:
        // it looked up a single door by id, so a recency promise appearing on a different door was invisible
        // to it.
        for door in doors {
            XCTAssertFalse(door.title.localizedCaseInsensitiveContains("recent"), door.title)
            XCTAssertFalse(door.blurb.localizedCaseInsensitiveContains("recent"), door.blurb)
            XCTAssertFalse(door.blurb.contains("\(MakeDoor.recentCount)"),
                           "no door may promise a count: the list shows however many files are in the folder")
            XCTAssertFalse(door.blurb.localizedCaseInsensitiveContains("last 20"), door.blurb)
        }

        // THE POSITIVE HALF, on the door that actually holds the listing. Asserted on a door and not on a
        // constant, deliberately: this is text a customer reads on the card before tapping, and a promise
        // parked in a static that nothing renders would be a test that pins nothing.
        let open = try XCTUnwrap(doors.first { $0.id == MakeDoor.openId })
        XCTAssertTrue(open.blurb.localizedCaseInsensitiveContains("PrinterPilot folder"), open.blurb)
        XCTAssertTrue(open.blurb.localizedCaseInsensitiveContains("printed"), open.blurb)
        XCTAssertTrue(open.blurb.localizedCaseInsensitiveContains("opened"), open.blurb)
        XCTAssertTrue(open.blurb.localizedCaseInsensitiveContains("sort"), open.blurb)
    }

    func testTheCountIsReadBackSoNothingLooksMissing() {
        // MUTATION: drop the count from the header. The one number that tells him at a glance that his 24 files
        // are all there stops being on screen.
        var listing = PilotFolder.empty
        listing.items = (0..<24).map { f("m\($0).3mf") }
        XCTAssertEqual(PilotFolderLogic.countText(listing), "24 files in your PrinterPilot folder")
        listing.items = [f("only.3mf")]
        XCTAssertEqual(PilotFolderLogic.countText(listing), "1 file in your PrinterPilot folder")
    }

    func testAFolderTooLargeToListIsSaidOutLoudToo() {
        // MUTATION: ignore `truncated`. A customer with more files than the hub's 5,000-entry cap is shown fewer
        // files than they have and nothing says so -- the same silent shortfall this screen exists to fix, just
        // at the other end of the scale.
        var big = PilotFolder.empty; big.truncated = true
        XCTAssertTrue(PilotFolderLogic.folderNote(big)?.contains("more files than the hub will list") ?? false)
        var both = PilotFolder.empty; both.folders = 2; both.truncated = true
        let note = PilotFolderLogic.folderNote(both)
        XCTAssertTrue(note?.contains("2 folders inside") ?? false)
        XCTAssertTrue(note?.contains("more files than the hub will list") ?? false)
    }

    // MARK: the model icon

    func testAThumbnailAddressSurvivesAPlusInTheFileName() {
        // The user really has `Robin+Coloured+17cm.3mf`. A `+` left raw in a query value is read as a SPACE by many
        // servers, so that one file would ask the hub for a path that does not exist and show no icon.
        //
        // MUTATION: use `.urlQueryAllowed` (which permits `+` and `/`) instead of `pilotQueryValue`. This goes
        // red for exactly the files whose names contain a `+` or a `/`.
        let url = ModelThumbnailURL.make(path: "/Users/alex/Documents/PrinterPilot/Robin+Coloured+17cm.3mf")
        XCTAssertNotNil(url)
        XCTAssertFalse(url!.contains("+"), "a raw + in a query value is read as a space")
        XCTAssertTrue(url!.contains("%2B"))
        XCTAssertFalse(url!.contains("/Users"), "the path separators must be encoded, not left raw")
        XCTAssertTrue(url!.hasPrefix("/v1/files/thumbnail?path="))
    }

    func testTheThumbnailAddressAsksForTheSmallPictureForAListAndTheFullOneForADetail() {
        // MUTATION: drop the `size` parameter. Every list row then pulls the full render -- measured on the user's
        // folder, 1,110 KB instead of 211 KB, over the relay from his phone.
        XCTAssertTrue(ModelThumbnailURL.make(path: "/a/b.3mf", small: true)!.contains("size=small"))
        XCTAssertTrue(ModelThumbnailURL.make(path: "/a/b.3mf", small: false)!.contains("size=large"))
    }

    func testThereIsNoThumbnailAddressWithoutAPath() {
        XCTAssertNil(ModelThumbnailURL.make(path: nil))
        XCTAssertNil(ModelThumbnailURL.make(path: ""))
    }

    func testAFileWithNoPictureStillGetsAnIconForItsKind() {
        // "Show something sensible when a file has no thumbnail rather than a blank space." Two of the user's own 24
        // models carry no picture, and no STL ever can.
        //
        // MUTATION: return a blank/placeholder-less icon for an unknown kind. Those rows show a gap, which reads
        // as a broken app rather than as "a model I haven't sliced".
        XCTAssertEqual(ModelThumbnail.icon(for: "gcode"), .layers)
        XCTAssertEqual(ModelThumbnail.icon(for: "stl"), .workbench)
        XCTAssertEqual(ModelThumbnail.icon(for: "3mf"), .workbench)
        XCTAssertEqual(ModelThumbnail.icon(for: nil), .workbench)
        XCTAssertEqual(ModelThumbnail.icon(for: "wat"), .workbench)
    }

    // MARK: Save As

    func testSaveAsSuggestsACopyNameThatKeepsTheExtension() {
        // MUTATION: append " copy" to the whole name. The suggestion becomes "Owl_Beacon.3mf copy", which is a
        // file nothing on the Mac will open.
        XCTAssertEqual(FileEdit(source: "/tmp/new", originalPath: "/f/Owl_Beacon.3mf",
                                originalName: "Owl_Beacon.3mf").suggestedName, "Owl_Beacon copy.3mf")
        XCTAssertEqual(FileEdit(source: "/tmp/new", originalPath: "/f/noext",
                                originalName: "noext").suggestedName, "noext copy")
    }

    // MARK: the wire

    func testTheHubsAnswerDecodesIncludingTheSnakeCasedDates() throws {
        // MUTATION: rename any field on `PilotFile` without its snake-cased counterpart (`last_printed`,
        // `has_thumbnail`, `size_text`). The whole listing then fails to decode and the screen shows nothing --
        // which is indistinguishable, from the sofa, from the bug this all started with.
        let json = """
        {"path":"/f","name":"PrinterPilot","folders":1,"truncated":false,
         "items":[{"path":"/f/Owl_Beacon.3mf","name":"Owl_Beacon.3mf","kind":"3mf","kind_word":"3MF file",
                   "size":1981965,"size_text":"2 MB","modified":"2025-04-11T18:03:14Z",
                   "last_opened":"2025-04-14T13:24:44Z","last_printed":"2025-04-14T13:44:33Z",
                   "has_thumbnail":true},
                  {"path":"/f/owl.stl","name":"owl.stl","kind":"stl","kind_word":"STL file","size":300000,
                   "size_text":"300 kB","modified":"2025-04-14T07:00:00Z","last_opened":null,
                   "last_printed":null,"has_thumbnail":false}]}
        """
        let out = try HubCoding.decode(PilotFolder.self, from: Data(json.utf8))
        XCTAssertEqual(out.items.count, 2)
        XCTAssertEqual(out.folders, 1)
        XCTAssertEqual(out.items[0].sizeText, "2 MB")
        XCTAssertNotNil(out.items[0].lastPrinted)
        XCTAssertTrue(out.items[0].hasThumbnail)
        XCTAssertNil(out.items[1].lastPrinted)
        XCTAssertNil(out.items[1].lastOpened)
        XCTAssertFalse(out.items[1].hasThumbnail)
    }
}

/// The same screen against the mock hub, which behaves like `folder.py` including its words.
@MainActor
final class PilotFolderModelTests: XCTestCase {
    func testTheFolderListsMoreFilesThanTheOpenRecordNames() async throws {
        // THE BUG SHAPE, pinned against the mock: the folder holds files the recents record has never heard of.
        // That is deliberate in the fixture, because a mock whose folder and recents agree would pass whether or
        // not the screen reads the right one.
        //
        // MUTATION: point `PilotFolderModel.load` at `hub.recentFiles()`. The count drops to the recents list and
        // this goes red.
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)

        let recents = try await hub.recentFiles()
        XCTAssertGreaterThan(model.listing.items.count, recents.count)
        XCTAssertTrue(model.listing.items.contains { $0.name == "Turnip.3mf" })
        XCTAssertNil(model.note)
    }

    func testTheMockFolderIsBigEnoughToReachTheSearchBox() async {
        // The search box only appears above `searchWorthwhileAbove`, so a smaller fixture would leave it
        // unreachable in the simulator and in every UI test: built, shipped, and never once looked at.
        //
        // MUTATION: trim `fixtureFolderFiles` back to five entries. This goes red.
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        XCTAssertGreaterThan(model.listing.items.count, PilotFolderLogic.searchWorthwhileAbove)

        // And it must actually narrow: four of the real models begin "Robin".
        model.search = "robin"
        XCTAssertGreaterThan(model.visible.count, 1)
        XCTAssertLessThan(model.visible.count, model.listing.items.count)
        XCTAssertTrue(model.visible.allSatisfy { $0.name.localizedCaseInsensitiveContains("robin") })
    }

    func testAFileWhoseNameHasAPlusInItStillAsksForTheRightThumbnail() async {
        // `Robin+Coloured+17cm.3mf` is a real file of the user's and is in the fixture for this reason: a `+` left raw
        // in a query value is read as a SPACE, so this one row would ask for a path that does not exist.
        //
        // MUTATION: use `.urlQueryAllowed` in `ModelThumbnailURL`. This goes red.
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        let plus = try! XCTUnwrap(model.listing.items.first { $0.name.contains("+") })
        let url = try! XCTUnwrap(ModelThumbnailURL.make(path: plus.path))
        XCTAssertFalse(url.contains("+"))
        XCTAssertTrue(url.contains("%2B"))
    }

    // THE TWO `await`s BELOW ARE NOT MY TESTS. `MockHub` is an `actor`, so `setFoldersAvailable` and
    // `setFolderFilesFails` cannot be called from outside it without awaiting, and without them the whole
    // PrinterPilotTests target fails to compile — which means NOTHING in this project could be tested from
    // the merged `files/the-folder-not-the-last-twenty` head (02c61ab). Added by
    // `jobs/say-what-the-flags-mean` purely to get a compiling tree; the Files owner should fold them in.
    func testAnOlderHubIsToldAboutInWordsRatherThanShowingAnEmptyFolder() async {
        // MUTATION: swallow `HubError.notFound` and leave `note` nil. The screen then shows "your folder is
        // empty" to a customer whose folder is full -- the same false message, from a new cause.
        let hub = MockHub()
        // `await`: `MockHub` is an `actor`, and was one on this branch's own base. Without it this file did not
        // compile at all -- found by type-checking the merge, not by the merge conflicting.
        await hub.setFoldersAvailable(false)
        let model = PilotFolderModel()
        await model.load(hub: hub)

        XCTAssertTrue(model.listing.items.isEmpty)
        XCTAssertEqual(model.note, "Your hub can't list your PrinterPilot folder yet. Update the PrinterPilot hub on your Mac.")
    }

    func testARefusalShowsTheHubsOwnWords() async {
        let hub = MockHub()
        await hub.setFolderFilesFails(FilesFailure(status: 403, reason: "That folder is not one the hub shares.",
                                                  fix: "Allow it in System Settings."))
        let model = PilotFolderModel()
        await model.load(hub: hub)
        XCTAssertEqual(model.note, "That folder is not one the hub shares. Allow it in System Settings.")
    }

    func testWithNoHubTheScreenSaysToConnectOneRatherThanLookingEmpty() async {
        let model = PilotFolderModel()
        await model.load(hub: nil)
        XCTAssertEqual(model.note, "Connect your hub in Settings to see your files.")
    }

    func testAnEmptyFolderAndAnEmptySearchSayDifferentThings() async {
        // MUTATION: use one message for both. A search that matched nothing then reads as "your folder is empty",
        // which is the kind of false emptiness this whole screen exists to stop.
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        XCTAssertNil(model.emptyText, "the fixture folder is not empty")

        model.search = "nothing matches this"
        XCTAssertEqual(model.emptyText, "No file in your PrinterPilot folder matches \"nothing matches this\".")
    }

    func testReloadingAfterASaveBringsTheNewFileIntoTheList() async throws {
        // "Both must appear in the list afterwards without the customer doing anything to refresh it." This pins
        // the RELOAD half of that: once a save has happened, a reload shows the new file.
        //
        // It does NOT pin that `SaveFileSheet` performs the reload -- that is a view calling its own closure, and
        // an earlier version of this test claimed to catch a sheet that skipped it, which it could not. The
        // sheet's `await onSaved()` before dismissal is unpinned, and is called out as such in the report.
        //
        // MUTATION: have `PilotFolderModel.load` keep its previous `listing` on success. The new file never
        // appears and this goes red.
        let hub = MockHub()
        let model = PilotFolderModel()
        await model.load(hub: hub)
        XCTAssertFalse(model.listing.items.contains { $0.name == "brand new.3mf" })

        _ = try await hub.saveFileAs(source: "/tmp/adapted.3mf", name: "brand new.3mf")
        await model.load(hub: hub)

        XCTAssertTrue(model.listing.items.contains { $0.name == "brand new.3mf" })
    }

    func testTheMockMimicsTheHubsNeverReplaceBehaviourSoTheSheetCanBeWalked() async throws {
        // NAMED FOR WHAT IT IS: a test of the MOCK, so the Save As wording can be exercised in the simulator and
        // in these tests. It is NOT the guarantee -- the guarantee that a customer's file is never replaced is
        // `safe_files.publish`, pinned in hub/tests/test_folder_files_and_save.py
        // (`test_save_as_never_replaces_a_file_that_is_already_there`, revert-checked).
        //
        // MUTATION: have the mock return the same name with `renamed: false`. The simulator then stops
        // demonstrating the clash wording, and a screenshot review would never see it.
        let hub = MockHub()
        let out = try await hub.saveFileAs(source: "/tmp/adapted.3mf", name: "Turnip.3mf")

        XCTAssertTrue(out.renamed)
        XCTAssertEqual(out.name, "Turnip 2.3mf")
        XCTAssertTrue(out.notes?.contains { $0.contains("Nothing was replaced") } ?? false)
    }
}

/// The exact bytes the app puts on the wire, through the real `HTTPHubClient` and a stubbed transport.
///
/// This is where a swapped `source`/`target` is actually caught. Driving `MockHub` directly cannot catch it: the
/// mock records whatever it is handed, so a client that swaps the two records the swap and agrees with itself.
final class PilotFolderWireTests: XCTestCase {
    private func client() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok",
                             session: StubURLProtocol.session())
    }

    func testSavePutsTheEditInSourceAndTheFileBeingReplacedInTarget() async throws {
        // MUTATION: swap the arguments in `HTTPHubClient.saveFile`'s `FileSaveRequest`. The hub would then be
        // told to overwrite the customer's EDIT with their old file -- a save that destroys the change it was
        // asked to keep. This is the one swap that loses the customer's work, and it goes red here.
        let hub = client()
        StubURLProtocol.handler = { _, _ in
            .init(200, #"{"saved":true,"path":"/f/Owl_Beacon.3mf","name":"Owl_Beacon.3mf","renamed":false,"notes":[]}"#)
        }
        let out = try await hub.saveFile(source: "/data/adapt/ab12/edited.3mf", target: "/f/Owl_Beacon.3mf")

        let req = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(req.request.url?.path, "/v1/folder/save")
        XCTAssertEqual(req.request.httpMethod, "POST")
        let body = StubURLProtocol.json(req.body)
        XCTAssertEqual(body["source"] as? String, "/data/adapt/ab12/edited.3mf")
        XCTAssertEqual(body["target"] as? String, "/f/Owl_Beacon.3mf")
        // Swift's synthesized `Encodable` uses `encodeIfPresent` for optionals, so a nil is OMITTED rather than
        // sent as null. This assertion is what checks that rather than assuming it: were a null sent instead,
        // `body["name"]` would be `NSNull` and this would go red. (It would be harmless either way -- the hub
        // reads `body.get("name")` and treats a null as missing -- but the wire shape should be known, not hoped.)
        XCTAssertNil(body["name"], "Save sends no name; only Save As does")
        XCTAssertTrue(out.saved)
        XCTAssertFalse(out.renamed)
    }

    func testSaveAsSendsTheNameAndNoTargetSoItCanNeverBeReadAsAnOverwrite() async throws {
        // MUTATION: have `saveFileAs` also send `target`. The hub's save-as route ignores it today, so this
        // would be silent now and would become an overwrite the first time anyone read it.
        let hub = client()
        StubURLProtocol.handler = { _, _ in
            .init(200, #"{"saved":true,"path":"/f/copy 2.3mf","name":"copy 2.3mf","renamed":true,"notes":["Nothing was replaced."]}"#)
        }
        let out = try await hub.saveFileAs(source: "/data/adapt/ab12/edited.3mf", name: "copy.3mf")

        let req = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(req.request.url?.path, "/v1/folder/save-as")
        let body = StubURLProtocol.json(req.body)
        XCTAssertEqual(body["source"] as? String, "/data/adapt/ab12/edited.3mf")
        XCTAssertEqual(body["name"] as? String, "copy.3mf")
        XCTAssertNil(body["target"])
        XCTAssertTrue(out.renamed)
        XCTAssertEqual(out.notes, ["Nothing was replaced."])
    }

    func testTheFolderListingIsFetchedFromTheFolderRouteAndNotTheRecentsRoute() async throws {
        // THE BUG, pinned at the wire. The old screen called `/v1/folder/recents`; this one must call
        // `/v1/folder/files`.
        //
        // MUTATION: point `folderFiles()` at "/v1/folder/recents". It goes red here, and on a real Mac the
        // screen is back to showing one file out of twenty-four.
        let hub = client()
        StubURLProtocol.handler = { _, _ in
            .init(200, #"{"path":"/f","name":"PrinterPilot","folders":0,"truncated":false,"items":[]}"#)
        }
        _ = try await hub.folderFiles()
        XCTAssertEqual(StubURLProtocol.seen.first?.request.url?.path, "/v1/folder/files")
    }

    func testAnOlderHubsRefusalReachesTheScreenAsTheHubsOwnWords() async throws {
        // MUTATION: have `folderCall` swallow the hub's `reason`/`fix`. The screen then has nothing to say and
        // shows an empty folder, which is the false emptiness this whole change exists to remove.
        let hub = client()
        StubURLProtocol.handler = { _, _ in
            .init(403, #"{"reason":"That folder is not one the hub shares.","fix":"Allow it in System Settings."}"#)
        }
        do {
            _ = try await hub.folderFiles()
            XCTFail("a 403 must throw")
        } catch let f as FilesFailure {
            XCTAssertEqual(f.message, "That folder is not one the hub shares. Allow it in System Settings.")
        }
    }
}

/// WHICH FILE IS THE GOOD ONE. He printed the wrong paddle off a list of near-identical names, so the hub now sends a
/// plain-English note per file (`file_verdict.py`) and the row shows it.
///
/// THE RULES THESE TESTS PIN:
///   * a note is shown only when the hub sent one: no verdict, no line, never a reassuring default;
///   * NOTHING IS HIDDEN OR REORDERED because of a note: a file with a bad note is in every sort and every search;
///   * "Best pick" is on exactly the file the hub marked, and only that one;
///   * an older hub that sends no verdict, and a newer one that sends a tone this app has never heard of, both
///     still decode and draw.
final class FileVerdictTests: XCTestCase {
    private func file(_ name: String, verdict: FileVerdict? = nil) -> PilotFile {
        PilotFile(path: "/Users/alex/Documents/PrinterPilot/\(name)", name: name, kind: "gcode", kindWord: "G-code file",
                  size: 10, sizeText: "10 B", modified: nil, lastOpened: nil, lastPrinted: nil, hasThumbnail: true,
                  verdict: verdict)
    }

    private func verdict(_ text: String, tone: String = "warn", best: Bool = false, fix: String? = "Use the other one.") -> FileVerdict {
        FileVerdict(headline: text, tone: tone, best: best, facts: [FileFact(kind: "k", text: text, tone: tone, fix: fix)])
    }

    /// REVERT: have `verdictLine` return a default string when there is no verdict, and this goes red.
    func testAFileTheHubKnowsNothingAboutGetsNoLine() {
        XCTAssertNil(PilotFolderLogic.verdictLine(file("mystery.stl")))
        XCTAssertFalse(PilotFolderLogic.isBestPick(file("mystery.stl")))
    }

    /// REVERT: drop the empty-text guard in `verdictLine` and a blank note becomes an empty coloured line.
    func testABlankNoteIsNoNote() {
        XCTAssertNil(PilotFolderLogic.verdictLine(file("a.gcode", verdict: verdict("   "))))
    }

    func testTheLineIsTheHubsOwnWordsWithItsTone() throws {
        let line = try XCTUnwrap(PilotFolderLogic.verdictLine(file("a.gcode", verdict: verdict("Failed at layer 57.", tone: "bad"))))
        XCTAssertEqual(line.text, "Failed at layer 57.")
        XCTAssertEqual(line.tone, .bad)
    }

    /// REVERT: make `tone(_:)` return `.bad` for anything it does not recognise, and a newer hub's new tone makes rows alarming.
    func testATonePastThisAppIsTheQuietestNotTheLoudest() {
        XCTAssertEqual(PilotFolderLogic.tone("something-new"), .info)
        XCTAssertEqual(PilotFolderLogic.tone("good"), .good)
        XCTAssertEqual(PilotFolderLogic.tone("warn"), .warn)
        XCTAssertEqual(PilotFolderLogic.tone("bad"), .bad)
    }

    /// REVERT: let `isBestPick` return true for `tone == "good"` instead of the hub's `best` flag.
    func testBestPickIsExactlyWhatTheHubMarked() {
        let best = file("v4.gcode", verdict: verdict("Newest version (v4).", tone: "good", best: true))
        let goodButNotBest = file("v3.gcode", verdict: verdict("Printed successfully.", tone: "good", best: false))
        XCTAssertTrue(PilotFolderLogic.isBestPick(best))
        XCTAssertFalse(PilotFolderLogic.isBestPick(goodButNotBest))
    }

    /// THE PROPERTY THAT MATTERS: a note never removes or moves a file.
    /// REVERT: filter `items` by `verdict?.tone != "bad"` (or sort by tone) in `arranged`; a file with a bad note
    /// vanishes from the list, which is the exact complaint ("never lose a file from view").
    func testAFileWithABadNoteIsStillInEverySortAndEverySearch() {
        let items = [file("fine_v1.gcode"),
                     file("cannot_print_v2.gcode", verdict: verdict("Sliced for a Prusa MK4.", tone: "bad")),
                     file("older_v3.gcode", verdict: verdict("An older version.", tone: "warn"))]
        for sort in PilotFileSort.allCases {
            XCTAssertEqual(Set(PilotFolderLogic.arranged(items, sort: sort, query: "").map(\.name)),
                           Set(items.map(\.name)), "\(sort) must keep every file")
        }
        XCTAssertEqual(PilotFolderLogic.arranged(items, sort: .name, query: "cannot").map(\.name), ["cannot_print_v2.gcode"])
    }

    /// REVERT: make `verdict` non-optional on `PilotFile` and an older hub's listing stops decoding.
    func testAListingWithNoVerdictStillDecodes() throws {
        let json = #"{"path":"/a/b.gcode","name":"b.gcode","kind":"gcode","kind_word":"G-code file","size":5,"size_text":"5 B","modified":null,"last_opened":null,"last_printed":null,"has_thumbnail":true}"#
        let f = try HubCoding.decode(PilotFile.self, from: Data(json.utf8))
        XCTAssertNil(f.verdict)
    }

    /// REVERT: rename a key in `FileVerdict`/`FileFact` and the whole note is dropped on the floor.
    func testTheHubsVerdictShapeDecodes() throws {
        let json = #"""
        {"path":"/a/b.gcode","name":"b.gcode","kind":"gcode","kind_word":"G-code file","size":5,"size_text":"5 B","modified":null,"last_opened":null,"last_printed":null,"has_thumbnail":true,
         "verdict":{"headline":"Newest version (v4) of this model. The one before it (v3) failed at layer 57.","tone":"good","best":true,
                    "facts":[{"kind":"newest","text":"Newest version (v4) of this model. The one before it (v3) failed at layer 57.","tone":"good"},
                             {"kind":"wrong_printer","text":"Sliced for a Prusa MK4.","tone":"bad","fix":"Make a version for your printer."}]}}
        """#
        let f = try HubCoding.decode(PilotFile.self, from: Data(json.utf8))
        XCTAssertEqual(f.verdict?.best, true)
        XCTAssertEqual(f.verdict?.facts.count, 2)
        XCTAssertNil(f.verdict?.facts[0].fix)
        XCTAssertEqual(f.verdict?.facts[1].fix, "Make a version for your printer.")
    }

    /// The demo hub shows both sides of a version pair, so the simulator walks the real thing.
    /// REVERT: drop the verdicts from `fixtureFolderFiles` and the screen cannot be seen working without a hub.
    func testTheDemoFolderShowsAnOlderAndANewestVersion() {
        let files = MockHub.fixtureFolderFiles()
        let v2 = files.first { $0.name == "Robin_SUPPORTS_v2.3mf" }
        let v3 = files.first { $0.name == "Robin_SUPPORTS_v3.3mf" }
        XCTAssertEqual(v2.flatMap(PilotFolderLogic.verdictLine)?.tone, .warn)
        XCTAssertTrue(v3.map(PilotFolderLogic.isBestPick) ?? false)
        XCTAssertEqual(files.filter(PilotFolderLogic.isBestPick).count, 1, "exactly one file is the obvious pick")
    }
}

/// The same note on the list of files stored ON a printer, which is where the wrong paddle was actually picked.
final class PrinterFileVerdictTests: XCTestCase {
    /// REVERT: drop `verdict` from `HubFile` and the printer's list loses the note while still decoding.
    func testAPrintersFileCarriesTheHubsNote() throws {
        let json = #"""
        {"path":"Paddle_FUSED_v4.gcode","name":"Paddle_FUSED_v4.gcode","size":9,"modified":"2025-04-20T10:00:00Z",
         "verdict":{"headline":"Newest version (v4) of this model.","tone":"good","best":true,
                    "facts":[{"kind":"newest","text":"Newest version (v4) of this model.","tone":"good"}]}}
        """#
        let f = try HubCoding.decode(HubFile.self, from: Data(json.utf8))
        XCTAssertEqual(PilotFolderLogic.line(f.verdict)?.text, "Newest version (v4) of this model.")
        XCTAssertEqual(f.verdict?.best, true)
    }

    /// REVERT: make `verdict` required on `HubFile` and an older hub's file list stops decoding.
    func testAnOlderHubsFileListStillDecodesAndSaysNothing() throws {
        let json = #"{"path":"a.gcode","name":"a.gcode","size":9,"modified":"2025-04-20T10:00:00Z"}"#
        let f = try HubCoding.decode(HubFile.self, from: Data(json.utf8))
        XCTAssertNil(PilotFolderLogic.line(f.verdict))
    }

    func testTheDemoPrinterListShowsOneBestPick() async throws {
        let files = try await MockHub(ticking: false).files(printerId: "u1")
        XCTAssertEqual(files.filter { $0.verdict?.best == true }.count, 1)
        XCTAssertEqual(files.count, 8, "nothing is dropped")
    }
}
