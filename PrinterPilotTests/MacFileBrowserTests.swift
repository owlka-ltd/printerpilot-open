import XCTest
@testable import PrinterPilot

// Browsing the Mac's own folders through the hub (docs/HUB-API-CONTRACT.md, "Files"). What is pinned:
//  * a refusal for a folder is NOT "the pair token is bad" (the 403 trap), and arrives in the hub's words;
//  * the browser orders folders first, searches the current folder, and keeps a breadcrumb that follows the folder;
//  * an older hub with no file routes is said in words, never shown as an empty Mac;
//  * a G-code file chosen for the queue reaches the hub as a path plus the printer it was made for.

final class MacFileBrowserLogicTests: XCTestCase {
    private func cloud(_ id: String, _ name: String) -> FilePlace {
        FilePlace(id: id, name: name, kind: "cloud", path: "/Users/alex/\(name)")
    }

    /// Would fail if: the note is dropped when nothing was found (a vanished section reads as an empty Drive).
    func testNoCloudDriveFoundIsSaidInWordsAndPointsAtTheFilesRoute() {
        let note = MacFileBrowserLogic.missingCloudNote(places: [FilePlace(id: "home", name: "Home", kind: "folder", path: "/Users/alex")])
        XCTAssertEqual(note, "No cloud drive folder was found on your Mac. A drive shows up here only when its app is installed on the Mac and syncing. For Google Drive, install the Drive app and switch it on in Files.")
    }

    /// Would fail if: iCloud (or any one drive) is allowed to vanish silently while others are present.
    func testEachMissingDriveIsNamedWhileFoundOnesAreNot() {
        let note = MacFileBrowserLogic.missingCloudNote(places: [cloud("gdrive", "Google Drive"), cloud("dropbox", "Dropbox")]) ?? ""
        XCTAssertTrue(note.hasPrefix("No folder for OneDrive or iCloud Drive was found"), note)
        XCTAssertFalse(note.contains("Google Drive"), "a drive that was found must not be reported missing")
        XCTAssertFalse(note.contains("install the Drive app"), "the Drive hint belongs only when Drive is the one missing")
    }

    /// Would fail if: a second Drive account (id `gdrive-2`) stops counting as Drive being found.
    func testASecondAccountStillCountsAsFound() {
        let all = [cloud("gdrive", "Google Drive"), cloud("gdrive-2", "Google Drive (work)"), cloud("dropbox", "Dropbox"),
                   cloud("onedrive", "OneDrive"), cloud("icloud", "iCloud Drive")]
        XCTAssertNil(MacFileBrowserLogic.missingCloudNote(places: all))
        XCTAssertEqual(MacFileBrowserLogic.missingCloudNote(places: [cloud("gdrive-2", "Google Drive (work)")])?.contains("Google Drive"), false)
    }

    /// Would fail if: the copy promises Drive "will" appear, or the label stops naming Drive.
    func testPickerCopyTellsHimWhatToDoAndPromisesNothing() {
        XCTAssertEqual(MacFileBrowserLogic.phonePickerTitle, "Files on this iPhone, iCloud Drive and Google Drive")
        XCTAssertEqual(MacFileBrowserLogic.googleDrivePhoneHint, "For Google Drive, install the Drive app and switch it on in Files.")
    }

    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    private func e(_ name: String, dir: Bool = false, ago: TimeInterval = 0) -> FileEntry {
        FileEntry(name: name, path: "/Users/alex/Desktop/\(name)", isDir: dir, size: dir ? nil : 10,
                  modified: now.addingTimeInterval(-ago), isModel: !dir && name.hasSuffix(".stl"), kind: nil)
    }

    /// Would fail if: drop the `isDir` comparison and "zeta" folder sinks below "alpha.stl".
    func testFoldersComeFirstThenByName() {
        let out = MacFileBrowserLogic.arranged([e("b.stl"), e("zeta", dir: true), e("a.stl"), e("alpha", dir: true)],
                                               sort: .name, query: "")
        XCTAssertEqual(out.map(\.name), ["alpha", "zeta", "a.stl", "b.stl"])
    }

    func testNamesSortTheWayAPersonCounts() {
        let out = MacFileBrowserLogic.arranged([e("part10.stl"), e("part2.stl")], sort: .name, query: "")
        XCTAssertEqual(out.map(\.name), ["part2.stl", "part10.stl"])
    }

    /// Would fail if: sort oldest first.
    func testDateSortPutsTheNewestFirstButStillFoldersFirst() {
        let out = MacFileBrowserLogic.arranged([e("old.stl", ago: 900), e("new.stl", ago: 10), e("dir", dir: true, ago: 9_999)],
                                               sort: .date, query: "")
        XCTAssertEqual(out.map(\.name), ["dir", "new.stl", "old.stl"])
    }

    /// Would fail if: make the match case-sensitive, or ignore the query.
    func testSearchFiltersTheCurrentFolderIgnoringCase() {
        let out = MacFileBrowserLogic.arranged([e("Benchy.stl"), e("gear.stl"), e("BENCH.stl")], sort: .name, query: " bench ")
        XCTAssertEqual(out.map(\.name), ["BENCH.stl", "Benchy.stl"])
        XCTAssertTrue(MacFileBrowserLogic.arranged([e("a.stl")], sort: .name, query: "zzz").isEmpty)
    }

    func testBreadcrumbRunsFromThePlaceDownToTheFolder() {
        let c = MacFileBrowserLogic.breadcrumb(placeName: "Desktop", placePath: "/Users/alex/Desktop",
                                               current: "/Users/alex/Desktop/Prints/2026")
        XCTAssertEqual(c.map(\.name), ["Desktop", "Prints", "2026"])
        XCTAssertEqual(c.last?.path, "/Users/alex/Desktop/Prints/2026")
        XCTAssertEqual(MacFileBrowserLogic.breadcrumb(placeName: "Desktop", placePath: "/Users/alex/Desktop",
                                                      current: "/Users/alex/Desktop").map(\.name), ["Desktop"])
    }

    /// A folder next door whose name merely STARTS with the place's path is not inside it.
    /// Would fail if: compare with `hasPrefix(root)` and no separator.
    func testBreadcrumbRefusesAFolderThatOnlySharesAPrefix() {
        XCTAssertTrue(MacFileBrowserLogic.breadcrumb(placeName: "Desktop", placePath: "/Users/alex/Desktop",
                                                     current: "/Users/alex/Desktop-old/x").isEmpty)
    }

    func testTheMostSpecificPlaceWins() {
        let places = MockHub.fixturePlaces()
        XCTAssertEqual(MacFileBrowserLogic.place(containing: "/Users/alex/Desktop/Prints", in: places)?.id, "desktop")
        XCTAssertEqual(MacFileBrowserLogic.place(containing: "/Users/alex/Library/CloudStorage/GoogleDrive-alex@example.com/My Drive",
                                                 in: places)?.id, "gdrive")
        XCTAssertNil(MacFileBrowserLogic.place(containing: "/etc", in: places))
    }
}

final class FilesWireTests: XCTestCase {
    /// THE TRAP. The app's general error mapping turns every 403 into "The hub rejected the pair token", which
    /// would tell someone a folder is off limits means their pairing broke. MUTATION: route 403 through
    /// `HubError.unauthorized`.
    func testAFolderRefusalIsNotATokenProblemAndKeepsTheHubsWords() {
        let body = Data(#"{"reason":"That folder is not one the hub shares.","fix":"Only your home folder can be browsed."}"#.utf8)
        XCTAssertThrowsError(try FilesWire.result(status: 403, data: body)) { error in
            guard let f = error as? FilesFailure else { return XCTFail("got \(error)") }
            XCTAssertEqual(f.status, 403)
            XCTAssertEqual(f.message, "That folder is not one the hub shares. Only your home folder can be browsed.")
        }
    }

    func testNotSignedInIsStillNotSignedIn() {
        XCTAssertThrowsError(try FilesWire.result(status: 401, data: Data("{}".utf8))) {
            XCTAssertEqual($0 as? HubError, .unauthorized)
        }
    }

    /// An older hub answers 404 with no words: that is "no file routes", not "that folder is gone". A 404 WITH
    /// words is the hub saying the folder is gone.
    func testNoWordsMeansAnOlderHubAndWordsMeanAGoneFolder() {
        XCTAssertThrowsError(try FilesWire.result(status: 404, data: Data("404: Not Found".utf8))) {
            XCTAssertEqual($0 as? HubError, .notFound)
        }
        XCTAssertThrowsError(try FilesWire.result(status: 404, data: Data(#"{"reason":"That folder is not there any more.","fix":"Go back."}"#.utf8))) {
            XCTAssertEqual(($0 as? FilesFailure)?.reason, "That folder is not there any more.")
        }
    }
}

final class FilesHTTPClientTests: XCTestCase {
    private func client() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    func testListAsksForTheFolderByPathAndDecodesTheHubsShape() async throws {
        let c = client()
        StubURLProtocol.handler = { req, _ in
            switch req.url?.path ?? "" {
            case "/v1/files/places":
                return .init(200, #"{"places":[{"id":"desktop","name":"Desktop","kind":"folder","path":"/Users/alex/Desktop"}]}"#)
            case "/v1/files/list":
                return .init(200, #"{"path":"/Users/alex/Desktop","name":"Desktop","parent":null,"truncated":false,"entries":[{"name":"benchy.3mf","path":"/Users/alex/Desktop/benchy.3mf","is_dir":false,"size":5,"modified":"2026-10-03T10:00:00Z","is_model":true,"kind":"3mf"},{"name":"sub","path":"/Users/alex/Desktop/sub","is_dir":true,"modified":"2026-10-03T09:00:00Z","is_model":false}]}"#)
            default: return .init(500)
            }
        }
        let places = try await c.filePlaces()
        XCTAssertEqual(places.map(\.id), ["desktop"])
        let l = try await c.listFolder(path: "/Users/alex/Desktop")
        let q = URLComponents(url: StubURLProtocol.seen.last!.request.url!, resolvingAgainstBaseURL: false)?.queryItems
        XCTAssertEqual(q?.first(where: { $0.name == "path" })?.value, "/Users/alex/Desktop")
        XCTAssertEqual(StubURLProtocol.seen.last?.request.value(forHTTPHeaderField: "Authorization"), "Bearer t")
        XCTAssertNil(l.parent)
        XCTAssertEqual(l.entries.map(\.name), ["benchy.3mf", "sub"])
        XCTAssertTrue(l.entries[0].isModel); XCTAssertEqual(l.entries[0].kind, "3mf"); XCTAssertEqual(l.entries[0].size, 5)
        XCTAssertTrue(l.entries[1].isDir); XCTAssertNil(l.entries[1].size)
    }

    func testAForbiddenFolderSurfacesAsAFilesFailure() async {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(403, #"{"reason":"Hidden files and folders are not shared.","fix":""}"#) }
        do { _ = try await c.listFolder(path: "/Users/alex/.ssh"); XCTFail("should refuse") }
        catch { XCTAssertEqual((error as? FilesFailure)?.status, 403) }
    }

    func testAddingGcodeFromTheMacSendsAPathAndThePrinterItWasMadeFor() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(201, #"{"id":"1","name":"stand","size_bytes":5}"#) }
        _ = try await c.addToQueue(AddToQueueRequest(adaptJob: nil, printer: nil, name: "stand", path: "/Users/alex/Desktop/stand.gcode",
                                                     preparedFor: "sv08-max"))
        let body = StubURLProtocol.json(StubURLProtocol.seen.last?.body)
        XCTAssertEqual(body["path"] as? String, "/Users/alex/Desktop/stand.gcode")
        XCTAssertEqual(body["prepared_for"] as? String, "sv08-max")
        XCTAssertNil(body["adapt_job"], "a file chosen by path is not an adapt job")
    }
}

@MainActor
final class MacFileBrowserModelTests: XCTestCase {
    private func model(_ hub: HubAPI?) -> MacFileBrowserModel { MacFileBrowserModel(hubProvider: { hub }) }

    func testPlacesLoadAndAFolderOpensWithItsBreadcrumb() async {
        let m = model(MockHub(ticking: false))
        await m.loadPlaces()
        XCTAssertEqual(m.phase, .ready)
        XCTAssertEqual(m.places.map(\.id), ["printerpilot", "desktop", "downloads", "documents", "home", "gdrive"],
                       "the PrinterPilot folder is the first place, above Desktop, Downloads and the cloud drives")
        await m.open(place: m.place("desktop"))
        XCTAssertEqual(m.listing?.path, "/Users/alex/Desktop")
        XCTAssertEqual(m.entries.map(\.name), ["Prints", "benchy.3mf", "notes.txt"])
        await m.open(folder: m.entries[0])
        XCTAssertEqual(m.crumbs.map(\.name), ["Desktop", "Prints"])
    }

    func testBackGoesUpOneFolderThenToThePlaces() async {
        let m = model(MockHub(ticking: false))
        await m.loadPlaces()
        await m.open(place: m.place("desktop"))
        await m.open(folder: m.entries[0])
        await m.up()
        XCTAssertEqual(m.listing?.path, "/Users/alex/Desktop")
        await m.up()
        XCTAssertNil(m.listing, "from the top of a place, Back returns to the list of places")
    }

    func testSearchFiltersAndIsClearedWhenAnotherFolderOpens() async {
        let m = model(MockHub(ticking: false))
        await m.loadPlaces()
        await m.open(place: m.place("desktop"))
        m.search = "bench"
        XCTAssertEqual(m.entries.map(\.name), ["benchy.3mf"])
        await m.open(folder: FileEntry(name: "Prints", path: "/Users/alex/Desktop/Prints", isDir: true, size: nil, modified: nil,
                                       isModel: false, kind: nil))
        XCTAssertEqual(m.search, "")
    }

    /// The refusal reaches the screen in the hub's words and the folder already on screen stays.
    func testARefusedFolderShowsTheHubsWordsAndKeepsTheCurrentFolder() async {
        let m = model(MockHub(ticking: false))
        await m.loadPlaces()
        await m.open(place: m.place("desktop"))
        await m.open(path: "/Users/alex/.ssh")
        XCTAssertEqual(m.problem, "That folder is not one the hub shares. Only your home folder and your cloud-sync folders can be browsed.")
        XCTAssertEqual(m.listing?.path, "/Users/alex/Desktop")
    }

    /// Would fail if: map `notFound` to an empty places list. The customer would be told their Mac has no folders.
    func testAnOlderHubIsSaidInWordsNotShownAsAnEmptyMac() async {
        let hub = MockHub(ticking: false)
        await hub.setFilesAvailable(false)
        let m = model(hub)
        await m.loadPlaces()
        guard case .unavailable(let why) = m.phase else { return XCTFail("should be unavailable, got \(m.phase)") }
        XCTAssertTrue(why.contains("Update the hub"))
        XCTAssertTrue(m.places.isEmpty)
    }

    func testNoHubIsSaidInWords() async {
        let m = model(nil)
        await m.loadPlaces()
        XCTAssertEqual(m.phase, .unavailable("Connect a hub in Settings first."))
    }

    func testAnEmptyFolderListsNothingWithoutFailing() async {
        let m = model(MockHub(ticking: false))
        await m.loadPlaces()
        await m.open(place: m.place("documents"))
        XCTAssertNil(m.problem)
        XCTAssertTrue(m.entries.isEmpty)
    }
}

@MainActor
final class QueueAddFileTests: XCTestCase {
    private func model(_ hub: HubAPI) -> QueueModel {
        let m = QueueModel(notifier: ReadyNotifier(post: { _, _ in }), pollIntervalNanos: 1_000_000)
        m.configure(hub: hub)
        return m
    }

    /// The Jobs bug: there was no way to add a file that had not already been prepared. A G-code file chosen on
    /// the Mac must end up in the queue, named for the printer it was made for.
    func testAGcodeFileChosenOnTheMacIsQueuedForThePrinterItWasMadeFor() async {
        let m = model(MockHub(ticking: false))
        await m.refresh()
        let before = m.entries.count
        let ok = await m.addFile(path: "/Users/alex/Desktop/Prints/phone-stand.gcode", name: "phone-stand.gcode", madeFor: "core-one")
        XCTAssertTrue(ok)
        XCTAssertEqual(m.entries.count, before + 1)
        XCTAssertEqual(m.entries.last?.name, "phone-stand.gcode")
        XCTAssertEqual(m.entries.last?.preparedFor?.printerId, "core-one")
    }

    func testAnUnknownPrinterIsRefusedInTheHubsWordsAndNothingIsQueued() async {
        let m = model(MockHub(ticking: false))
        await m.refresh()
        let before = m.entries.count
        let ok = await m.addFile(path: "/Users/alex/x.gcode", name: "x.gcode", madeFor: "no-such-printer")
        XCTAssertFalse(ok)
        XCTAssertEqual(m.entries.count, before)
        XCTAssertNotNil(m.notice)
    }
}

final class FileChoiceTests: XCTestCase {
    func testGcodeIsRecognisedForMacAndPhoneFiles() {
        let g = FileEntry(name: "a.gcode", path: "/a.gcode", isDir: false, size: 1, modified: nil, isModel: true, kind: "gcode")
        let s = FileEntry(name: "a.stl", path: "/a.stl", isDir: false, size: 1, modified: nil, isModel: true, kind: "stl")
        XCTAssertTrue(FileChoice.mac(g).isGcode)
        XCTAssertFalse(FileChoice.mac(s).isGcode)
        XCTAssertTrue(FileChoice.phone(URL(fileURLWithPath: "/tmp/B.GCO")).isGcode)
        XCTAssertFalse(FileChoice.phone(URL(fileURLWithPath: "/tmp/b.3mf")).isGcode)
    }
}

extension MacFileBrowserModel {
    /// A place by id, so a test does not depend on where in the list it sits.
    func place(_ id: String) -> FilePlace { places.first { $0.id == id }! }
}

// The PrinterPilot folder and the move / copy / leave question (docs/HUB-API-CONTRACT.md, "The PrinterPilot folder").
// What is pinned:
//  * the folder is the first place and is drawn above every other;
//  * opening a file from anywhere else ASKS and moves nothing; only an answer carries anything out;
//  * a file already in the folder, or answered before, opens without asking, at the place the hub names;
//  * each answer's consequence arrives from the hub BEFORE the choice, and a failed move says the original is untouched;
//  * a name clash is reported to the customer, never swallowed;
//  * an older hub with no folder routes behaves exactly as before.
@MainActor
final class PrinterPilotFolderBrowserTests: XCTestCase {
    private func model(_ hub: HubAPI?) -> MacFileBrowserModel { MacFileBrowserModel(hubProvider: { hub }) }
    private let benchy = FileEntry(name: "benchy.3mf", path: "/Users/alex/Desktop/benchy.3mf", isDir: false, size: 5,
                                   modified: nil, isModel: true, kind: "3mf")

    /// Would fail if: the mock (and so the screen) lists the folder after Desktop, or `folderPlaceId` drifts from the hub's id.
    func testTheFolderIsTheFirstPlace() async {
        let m = model(MockHub(ticking: false))
        await m.loadPlaces()
        XCTAssertEqual(m.places.first?.id, MacFileBrowserLogic.folderPlaceId)
        XCTAssertEqual(MacFileBrowserLogic.folderPlaceId, "printerpilot")
    }

    /// Would fail if: `resolve` called `chooseForFile` (moving or copying on open). The hub must see an open and
    /// NO choose, and the customer is handed the three options with their consequences.
    func testOpeningAFileFromElsewhereAsksAndChoosesNothing() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        let r = await m.resolve(benchy)
        guard case .ask(let q) = r else { return XCTFail("should ask, got \(r)") }
        XCTAssertEqual(q.options.map(\.choice), ["move", "copy", "leave"])
        XCTAssertTrue(q.options.allSatisfy { !$0.consequence.isEmpty }, "every answer says what it does BEFORE it is chosen")
        XCTAssertTrue(q.options[1].consequence.contains("untouched"))
        let opens = await hub.folderOpenCalls
        let chooses = await hub.folderChooseCalls
        XCTAssertEqual(opens, [benchy.path])
        XCTAssertTrue(chooses.isEmpty)
    }

    func testAFileInTheFolderOpensWithoutAsking() async {
        let hub = MockHub(ticking: false)
        let inside = benchy.relocated(to: MockHub.mockFolder + "/owl.stl", name: "owl.stl")
        let r = await model(hub).resolve(inside)
        XCTAssertEqual(r, .use(inside))
    }

    /// Would fail if: the answer is not applied to the path handed on (the adapt flow would open the OLD file).
    func testAnAnswerHandsOnThePathTheHubSaysToWorkOn() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        guard case .ask(let q) = await m.resolve(benchy) else { return XCTFail("should ask") }
        let out = await m.answer(q, .copy)
        guard case .done(let entry, let notes) = out else { return XCTFail("got \(out)") }
        XCTAssertEqual(entry.path, MockHub.mockFolder + "/benchy.3mf")
        XCTAssertEqual(entry.size, 5, "the file's own size is kept")
        XCTAssertTrue(notes.isEmpty)
        let chooses = await hub.folderChooseCalls
        XCTAssertEqual(chooses.map(\.choice), [.copy])
    }

    /// Would fail if: the second open asks again. Remembered per file.
    func testTheSameFileOpenedTwiceAsksOnce() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        guard case .ask(let q) = await m.resolve(benchy) else { return XCTFail("should ask") }
        _ = await m.answer(q, .move)
        let again = await m.resolve(benchy)
        XCTAssertEqual(again, .use(benchy.relocated(to: MockHub.mockFolder + "/benchy.3mf", name: "benchy.3mf")))
        let chooses = await hub.folderChooseCalls
        XCTAssertEqual(chooses.count, 1)
    }

    /// Would fail if: "leave it where it is" is turned into a copy, or the path handed on changes.
    func testLeavingAFileWhereItIsKeepsItsPath() async {
        let m = model(MockHub(ticking: false))
        guard case .ask(let q) = await m.resolve(benchy) else { return XCTFail("should ask") }
        guard case .done(let entry, _) = await m.answer(q, .leave) else { return XCTFail("should be done") }
        XCTAssertEqual(entry.path, benchy.path)
    }

    /// Would fail if: the hub's note about a name clash is dropped. The customer must read that nothing was replaced.
    func testANameClashIsReportedNotSwallowed() async {
        let hub = MockHub(ticking: false)
        await hub.setFolderChooseRenames(true)
        let m = model(hub)
        guard case .ask(let q) = await m.resolve(benchy) else { return XCTFail("should ask") }
        guard case .done(let entry, let notes) = await m.answer(q, .copy) else { return XCTFail("should be done") }
        XCTAssertEqual(entry.name, "benchy 2.3mf")
        XCTAssertEqual(notes.count, 1)
        XCTAssertTrue(notes.first?.contains("Nothing was replaced") == true)
    }

    /// Would fail if: a failed move is shown as a success, or loses the hub's words ("your original is untouched").
    func testAFailedMoveSaysSoInTheHubsWordsAndHandsOnNothing() async {
        let hub = MockHub(ticking: false)
        await hub.setFolderChooseFails(FilesFailure(status: 500, reason: "The file could not be copied, so nothing was moved. Your original is untouched.",
                                                    fix: "The Mac's disk is full. Free some space and try again."))
        let m = model(hub)
        guard case .ask(let q) = await m.resolve(benchy) else { return XCTFail("should ask") }
        let out = await m.answer(q, .move)
        XCTAssertEqual(out, .failed("The file could not be copied, so nothing was moved. Your original is untouched. The Mac's disk is full. Free some space and try again."))
    }

    /// Would fail if: `notFound` stops meaning "an older hub": opening a file would then fail outright on a hub
    /// that has no folder, instead of behaving as it did before.
    func testAnOlderHubWithNoFolderOpensTheFileAsBefore() async {
        let hub = MockHub(ticking: false)
        await hub.setFoldersAvailable(false)
        let r = await model(hub).resolve(benchy)
        XCTAssertEqual(r, .use(benchy))
    }

    func testNoHubOpensTheFileAsBefore() async {
        let r = await model(nil).resolve(benchy)
        XCTAssertEqual(r, .use(benchy))
    }

    func testChangingYourMindForgetsTheAnswerSoItAsksAgain() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        guard case .ask(let q) = await m.resolve(benchy) else { return XCTFail("should ask") }
        _ = await m.answer(q, .copy)
        try await hub.forgetFolderChoice(path: MockHub.mockFolder + "/benchy.3mf")      // by where it lives now
        if case .ask = await m.resolve(benchy) {} else { XCTFail("should ask again after the answer was forgotten") }
    }

    /// Would fail if: the recents list stops being newest first, or is not capped at the door's promise of 20.
    func testRecentFilesAreTheRealRecordNewestFirstAndCapped() async throws {
        let hub = MockHub(ticking: false)
        for i in 0..<25 {
            let p = "/Users/alex/Desktop/part\(i).stl"
            _ = try await hub.chooseForFile(path: p, choice: .leave)
        }
        let recents = try await hub.recentFiles()
        XCTAssertEqual(recents.count, MakeDoor.recentCount)
        XCTAssertEqual(recents.first?.name, "part24.stl")
        XCTAssertEqual(recents.last?.name, "part5.stl")
    }
}

final class FolderWireTests: XCTestCase {
    /// Would fail if: a key is renamed on either side. These are the exact bytes the hub's `folder.py` sends.
    func testTheHubsJSONDecodes() throws {
        let ask = Data(#"{"decision":"ask","path":"/Users/alex/Desktop/benchy.3mf","name":"benchy.3mf","options":[{"choice":"move","title":"Move it to your PrinterPilot folder","consequence":"The file leaves Desktop.","result_name":"benchy 2.3mf"}],"notes":[],"note":"You chose before."}"#.utf8)
        let a = try HubCoding.decode(FolderOpenAnswer.self, from: ask)
        XCTAssertTrue(a.needsAnswer)
        XCTAssertEqual(a.options?.first?.resultName, "benchy 2.3mf")
        XCTAssertEqual(a.note, "You chose before.")
        let chosen = Data(#"{"decision":"chosen","choice":"copy","path":"/h/PrinterPilot/benchy 2.3mf","name":"benchy 2.3mf","renamed":true,"library":null,"notes":["Nothing was replaced."]}"#.utf8)
        let c = try HubCoding.decode(FolderChosen.self, from: chosen)
        XCTAssertTrue(c.renamed); XCTAssertEqual(c.notes, ["Nothing was replaced."])
        let recents = Data(#"{"items":[{"path":"/h/a.stl","name":"a.stl","opened_at":"2026-10-04T10:00:00Z","in_folder":true,"detail":"STL file, 1 KB. In your PrinterPilot folder."}]}"#.utf8)
        let r = try HubCoding.decode(RecentFilesResponse.self, from: recents).items
        XCTAssertEqual(r.first?.inFolder, true); XCTAssertNotNil(r.first?.openedAt)
    }

    /// Would fail if: `location` is not parsed, so the delete confirmation cannot tell which files it would delete.
    func testALibraryItemKnowsWhetherRemovingItKeepsTheFile() throws {
        func item(_ loc: String?) throws -> PrinterPilot.LibraryItem {
            let l = loc.map { #","location":"\#($0)""# } ?? ""
            return try HubCoding.decode(PrinterPilot.LibraryItem.self, from: Data(#"{"id":"m-1","name":"x","kind":"model"\#(l)}"#.utf8))
        }
        XCTAssertFalse(try item("stored").keepsFile)
        XCTAssertFalse(try item(nil).keepsFile, "an older hub only ever had the hub's own copy")
        XCTAssertTrue(try item("folder").keepsFile)
        XCTAssertTrue(try item("in_place").keepsFile)
    }
}

// A row that can be opened must LOOK like one that can (his `_dragon` folder of G-code). What is pinned is the RULE that decides
// how a row is dressed, in `MacFileBrowserLogic.row`. What rests on looking at it is whether full strength plus a chevron plus a
// picture reads as tappable; that is judged from the simulator screenshot, not asserted here.
final class FileRowLookTests: XCTestCase {
    private func file(_ name: String, kind: String?, model: Bool = true) -> FileEntry {
        FileEntry(name: name, path: "/f/\(name)", isDir: false, size: 400_000_000, modified: nil, isModel: model, kind: kind)
    }

    /// Would fail if: `row` dimmed or disabled a file the screen accepts.
    func testAFileTheScreenAcceptsIsNeverDimmedAndIsTappable() {
        for kind in ["gcode", "3mf", "stl"] {
            let r = MacFileBrowserLogic.row(for: file("a.\(kind)", kind: kind), accepts: { $0.isModel })
            XCTAssertTrue(r.tappable, kind)
            XCTAssertFalse(r.dimmed, kind)
        }
    }

    /// Would fail if: a refused file stopped being dimmed (so a file that cannot be opened looked like one that can).
    func testAFileTheScreenRefusesIsDimmedAndNotTappable() {
        let r = MacFileBrowserLogic.row(for: file("borealis.json", kind: nil, model: false), accepts: { $0.isModel })
        XCTAssertFalse(r.tappable)
        XCTAssertTrue(r.dimmed)
        XCTAssertFalse(r.wantsPicture)
    }

    /// Shows what made G-code grey: under the old rule `isModel && !isGcode` the row is refused, under the new it is not.
    func testTheOldRefusalOfGcodeIsWhatMadeItGreyAndTheRuleShowsIt() {
        let g = file("DRAGON.gcode", kind: "gcode")
        XCTAssertTrue(MacFileBrowserLogic.row(for: g, accepts: { $0.isModel && !$0.isGcode }).dimmed)
        XCTAssertFalse(MacFileBrowserLogic.row(for: g, accepts: { $0.isModel }).dimmed)
    }

    /// Would fail if: a folder were ever dimmed, or asked for a picture.
    func testAFolderIsAlwaysTappableAndHasNoPicture() {
        let d = FileEntry(name: "_dragon", path: "/f/_dragon", isDir: true, size: nil, modified: nil, isModel: false, kind: nil)
        let r = MacFileBrowserLogic.row(for: d, accepts: { _ in false })
        XCTAssertTrue(r.tappable)
        XCTAssertFalse(r.dimmed)
        XCTAssertFalse(r.wantsPicture)
    }

    /// Would fail if: model files stopped asking for their picture (the column of identical cubes comes back).
    func testEveryModelFileAsksForItsPicture() {
        for kind in ["gcode", "3mf", "stl"] {
            XCTAssertTrue(MacFileBrowserLogic.row(for: file("a.\(kind)", kind: kind), accepts: { $0.isModel }).wantsPicture, kind)
        }
    }
}
