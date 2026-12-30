import XCTest
@testable import PrinterPilot

/// The route by which a model reaches PrinterPilot: inbox, URL scheme, arrival model, hub calls.
/// Nothing here touches the network, a model site, or a printer.
final class ShareInboxPureTests: XCTestCase {
    // MARK: InboxItem

    func testInboxItemRoundTripsThroughJSON() throws {
        let when = Date(timeIntervalSince1970: 1_790_000_000)
        let item = InboxItem(id: "abc", receivedAt: when, kind: .link, url: "https://makerworld.com/en/models/1",
                             title: "Owl", author: "A. Maker", license: "CC BY", thumbnailUrl: "https://cdn.example.com/t.jpg")
        let back = try InboxItem.makeDecoder().decode(InboxItem.self, from: InboxItem.makeEncoder().encode(item))
        XCTAssertEqual(back, item)
        XCTAssertEqual(back.sourceSite, "MakerWorld", "the site is derived and survives the round trip")
        let file = InboxItem(id: "f", receivedAt: when, kind: .file, filename: "a.3mf")
        XCTAssertEqual(try InboxItem.makeDecoder().decode(InboxItem.self, from: InboxItem.makeEncoder().encode(file)), file)
    }

    func testSourceSiteDerivation() {
        XCTAssertEqual(SourceSite.name(forHost: "makerworld.com"), "MakerWorld")
        XCTAssertEqual(SourceSite.name(forHost: "www.makerworld.com"), "MakerWorld")
        XCTAssertEqual(SourceSite.name(forHost: "eu.makerworld.com"), "MakerWorld")
        XCTAssertEqual(SourceSite.name(forHost: "MakerWorld.COM"), "MakerWorld")
        XCTAssertEqual(SourceSite.name(forHost: "www.printables.com"), "Printables")
        // Thingiverse and MyMiniFactory are named sites; a site we do not offer stays the bare host.
        XCTAssertEqual(SourceSite.name(forHost: "www.thingiverse.com"), "Thingiverse")
        XCTAssertEqual(SourceSite.name(forHost: "myminifactory.com"), "MyMiniFactory")
        XCTAssertEqual(SourceSite.name(forHost: "cults3d.com"), "cults3d.com", "anything else is the bare host")
        XCTAssertEqual(SourceSite.name(forHost: "www.cults3d.com"), "cults3d.com")
        XCTAssertEqual(SourceSite.name(forHost: "evilmakerworld.com"), "evilmakerworld.com", "only a whole-label match counts")
        XCTAssertEqual(SourceSite.name(forHost: "makerworld.com.evil.io"), "makerworld.com.evil.io")
        XCTAssertEqual(SourceSite.name(forURL: "https://printables.com/model/1-x"), "Printables")
    }

    // MARK: Filenames

    func testTraversalFilenamesAreRejected() {
        for bad in ["../../etc/passwd", "a/b.stl", "..\\evil.3mf", "..", ".", ".hidden.3mf", "", "x\u{0}.stl", "tab\t.stl", " lead.stl"] {
            XCTAssertNil(SafeFilename.validated(bad), "\(bad.debugDescription) must be refused")
        }
        XCTAssertEqual(SafeFilename.validated("Owl nightlight L35.3mf"), "Owl nightlight L35.3mf")
    }

    func testSanitisedNamesKeepOnlyTheLastComponent() {
        XCTAssertEqual(SafeFilename.sanitised("../../evil.3mf", fallback: "model"), "evil.3mf")
        XCTAssertEqual(SafeFilename.sanitised("C:\\dir\\part.stl", fallback: "model"), "part.stl")
        XCTAssertEqual(SafeFilename.sanitised(nil, fallback: "model"), "model")
        XCTAssertNotNil(SafeFilename.validated(SafeFilename.sanitised("..", fallback: "model")), "whatever comes back is a safe name")
        XCTAssertNotEqual(SafeFilename.sanitised("..", fallback: "model"), "..")
    }

    func testSupportedExtensions() {
        for ok in ["a.3mf", "a.STL", "a.step", "a.stp", "a.gcode", "a.zip"] { XCTAssertTrue(SafeFilename.isSupported(ok), ok) }
        for no in ["a.pdf", "a.jpg", "a", "a.3mf.exe"] { XCTAssertFalse(SafeFilename.isSupported(no), no) }
    }

    // MARK: URL scheme

    private func parse(_ s: String) -> Result<ImportURLPolicy.Route, ImportURLPolicy.Rejection> { ImportURLPolicy.parse(URL(string: s)!) }

    func testValidImportURLIsAccepted() {
        let enc = "https%3A%2F%2Fmakerworld.com%2Fen%2Fmodels%2F123"
        XCTAssertEqual(try parse("printerpilot://import?url=\(enc)").get(), .importLink(URL(string: "https://makerworld.com/en/models/123")!))
    }

    func testNonHTTPSImportURLIsRejected() {
        XCTAssertEqual(parse("printerpilot://import?url=http%3A%2F%2Fmakerworld.com%2Fx"), .failure(.notHTTPS))
        XCTAssertEqual(parse("printerpilot://import?url=ftp%3A%2F%2Fexample.com%2Fx.3mf"), .failure(.notHTTPS))
        XCTAssertEqual(parse("printerpilot://import?url=javascript%3Aalert(1)"), .failure(.notHTTPS))
        XCTAssertEqual(parse("printerpilot://import?url=file%3A%2F%2F%2Fetc%2Fpasswd"), .failure(.notHTTPS))
        XCTAssertEqual(parse("printerpilot://import?url=printerpilot%3A%2F%2Fopen%3Fid%3D1"), .failure(.notHTTPS))
    }

    func testImportURLWithCredentialsOrPrivateHostIsRejected() {
        XCTAssertEqual(parse("printerpilot://import?url=https%3A%2F%2Fuser%3Apw%40example.com%2Fx"), .failure(.credentialsInURL))
        for host in ["localhost", "192.168.50.23", "10.0.0.1", "%5B%3A%3A1%5D", "printer.local", "intranet"] {
            XCTAssertEqual(parse("printerpilot://import?url=https%3A%2F%2F\(host)%2Fx"), .failure(.badHost), host)
        }
    }

    func testUnknownHostWrongSchemeAndMalformedLinksAreRejected() {
        XCTAssertEqual(parse("printerpilot://evil?url=https%3A%2F%2Fmakerworld.com%2Fx"), .failure(.unknownAction))
        XCTAssertEqual(parse("printerpilot://import/extra?url=https%3A%2F%2Fmakerworld.com%2Fx"), .failure(.unknownAction))
        XCTAssertEqual(parse("https://import?url=https%3A%2F%2Fmakerworld.com%2Fx"), .failure(.wrongScheme))
        XCTAssertEqual(parse("printerpilot://import"), .failure(.missingValue))
        XCTAssertEqual(parse("printerpilot://import?url="), .failure(.missingValue))
        XCTAssertEqual(parse("printerpilot://import?url=https%3A%2F%2Fa.com%2F1&url=https%3A%2F%2Fb.com%2F2"), .failure(.duplicateValue))
        XCTAssertEqual(parse("printerpilot://import?url=https%3A%2F%2Fa.com%2F" + String(repeating: "x", count: 2100)), .failure(.tooLong))
    }

    func testOpenRouteValidatesTheId() throws {
        XCTAssertEqual(try parse("printerpilot://open?id=model-benchy").get(), .open(id: "model-benchy"))
        for bad in ["..%2F..%2Fetc", "a%2Fb", "..", "a..b", "%2Fabs", "id%20with%20space", "-lead", "%E2%98%83"] {
            XCTAssertEqual(parse("printerpilot://open?id=\(bad)"), .failure(.badID), bad)
        }
        XCTAssertEqual(parse("printerpilot://open"), .failure(.missingValue))
    }

    // MARK: What the extension decides

    func testFileIntakeAcceptsOnlyModelFilesAndNeverTrustsTheName() {
        XCTAssertEqual(ShareIntake.fileItem(originalName: "Owl L35.3mf")?.filename, "Owl L35.3mf")
        XCTAssertEqual(ShareIntake.fileItem(originalName: "../../escape.stl")?.filename, "escape.stl")
        XCTAssertNil(ShareIntake.fileItem(originalName: "holiday.jpg"))
        XCTAssertNil(ShareIntake.fileItem(originalName: nil))
    }

    func testLinkIntakeFromTextAndURL() {
        XCTAssertEqual(ShareIntake.link(fromText: "Look at this https://www.printables.com/model/99-owl for the sale")?.host, "www.printables.com")
        XCTAssertNil(ShareIntake.link(fromText: "no link here"))
        XCTAssertNil(ShareIntake.link(fromText: "only http://makerworld.com/x"), "text links are https only too")
        XCTAssertNil(ShareIntake.link(fromURL: URL(string: "file:///tmp/a.3mf")!))
        XCTAssertNotNil(ShareIntake.link(fromURL: URL(string: "https://makerworld.com/en/models/1")!))
    }

    func testLinkItemDropsWhatItShouldNotCarry() {
        let url = URL(string: "https://makerworld.com/en/models/1")!
        let same = ShareIntake.linkItem(url: url, title: url.absoluteString)
        XCTAssertNil(same.title, "a title that is just the address is not a title")
        let item = ShareIntake.linkItem(url: url, title: "  Owl  ", thumbnail: "http://insecure.example.com/t.jpg")
        XCTAssertEqual(item.title, "Owl")
        XCTAssertNil(item.thumbnailUrl, "only an https picture is carried")
        XCTAssertEqual(ShareIntake.linkItem(url: url, title: nil, thumbnail: "https://cdn.example.com/t.jpg").thumbnailUrl, "https://cdn.example.com/t.jpg")
    }

    // MARK: Honesty of the sheet

    func testStlSheetSaysPlainlyThatThereIsNoOriginToRead() {
        let stl = InboxItem(kind: .file, filename: "benchy.stl")
        let unknown = ArrivalCopy.unknown(for: stl).joined(separator: " ")
        XCTAssertTrue(unknown.contains("nothing for me to read"))
        XCTAssertFalse(ArrivalCopy.known(for: stl).joined().contains("prepared for"), "an STL must not imply we know where it was prepared")
        let mf = InboxItem(kind: .file, filename: "a.3mf")
        XCTAssertTrue(ArrivalCopy.known(for: mf).joined().contains("which printer they were prepared for"))
    }

    /// Renamed from `testLinkSheetSaysNothingWasDownloaded`, because the NAME asserted the
    /// false claim too. The sheet fetches the page's thumbnail to display it, so "nothing
    /// has been downloaded" was untrue the moment the picture appeared. Two tests and a
    /// test name were all pinning it, which is how a wrong sentence stays wrong.
    func testLinkSheetIsHonestAboutWhatItDidAndDidNotDownload() {
        let link = InboxItem(kind: .link, url: "https://makerworld.com/en/models/1")
        let copy = ArrivalCopy.known(for: link).joined()
        XCTAssertTrue(copy.contains("No model file has been downloaded"),
                      "it must say which KIND of thing was not downloaded, because a picture was")
        XCTAssertFalse(copy.contains("Nothing has been downloaded"),
                       "the overstated claim must not come back")
        XCTAssertTrue(copy.contains("Not a copy of the page"),
                      "and the bookmark-not-a-copy promise stays: it is the licence position")
    }

    /// The picture is only claimed when there is one. MUTANT: restore the unconditional "only the picture above"
    /// and the no-thumbnail assertions fail.
    func testLinkSheetOnlyMentionsAPictureWhenThereIsOne() {
        let bare = InboxItem(kind: .link, url: "https://makerworld.com/en/models/1")
        let bareCopy = ArrivalCopy.known(for: bare).joined(separator: " ")
        XCTAssertFalse(bareCopy.contains("picture"), "no thumbnail, so no picture is claimed: \(bareCopy)")
        XCTAssertTrue(bareCopy.contains("No model file has been downloaded."))
        let pictured = InboxItem(kind: .link, url: "https://makerworld.com/en/models/1", thumbnailUrl: "https://example.com/t.jpg")
        let picturedCopy = ArrivalCopy.known(for: pictured).joined(separator: " ")
        XCTAssertTrue(picturedCopy.contains("only the picture above"))
        XCTAssertTrue(picturedCopy.contains("licence and picture"))
    }
}

final class InboxStoreTests: XCTestCase {
    var dir: URL!
    var store: InboxStore!

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-inbox-test-\(UUID().uuidString)")
        store = InboxStore(root: dir)
    }
    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    func payload(_ text: String = "bytes") -> URL {
        let u = FileManager.default.temporaryDirectory.appendingPathComponent("pp-payload-\(UUID().uuidString).bin")
        try? Data(text.utf8).write(to: u)
        return u
    }

    func testFileItemIsStoredWithItsPayload() throws {
        let src = payload("hello")
        let item = try store.add(InboxItem(kind: .file, filename: "a.3mf"), payload: src)
        XCTAssertEqual(store.pending(), [item])
        let url = try XCTUnwrap(store.payloadURL(for: item))
        XCTAssertEqual(try String(contentsOf: url), "hello")
        XCTAssertTrue(FileManager.default.fileExists(atPath: src.path), "the extension copies, it does not take the original")
    }

    func testTraversalFilenameCannotBeStored() {
        XCTAssertThrowsError(try store.add(InboxItem(kind: .file, filename: "../../x.stl"), payload: payload()))
        XCTAssertThrowsError(try store.add(InboxItem(kind: .file, filename: nil), payload: payload()))
        XCTAssertThrowsError(try store.add(InboxItem(kind: .file, filename: "a.stl"), payload: nil))
        XCTAssertTrue(store.pending().isEmpty)
        let outside = dir.deletingLastPathComponent().appendingPathComponent("x.stl")
        XCTAssertFalse(FileManager.default.fileExists(atPath: outside.path))
    }

    func testTamperedItemWithTraversalNameIsIgnoredOnRead() throws {
        let item = try store.add(InboxItem(id: "t1", kind: .file, filename: "ok.stl"), payload: payload())
        var bad = item; bad.filename = "../ok.stl"
        try InboxItem.makeEncoder().encode(bad).write(to: dir.appendingPathComponent("t1/item.json"))
        XCTAssertTrue(store.pending().isEmpty)
        XCTAssertNil(store.payloadURL(for: bad))
    }

    func testPendingIsOldestFirstAndHalfWrittenWorkIsInvisible() throws {
        let t0 = Date(timeIntervalSince1970: 1_790_000_000)
        _ = try store.add(InboxItem(id: "b", receivedAt: t0.addingTimeInterval(10), kind: .link, url: "https://a.example.com/b"))
        _ = try store.add(InboxItem(id: "a", receivedAt: t0, kind: .link, url: "https://a.example.com/a"))
        // A killed extension leaves a staging folder and, worse, a folder with no item.json.
        try FileManager.default.createDirectory(at: dir.appendingPathComponent(".staging/half"), withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: dir.appendingPathComponent("nojson"), withIntermediateDirectories: true)
        XCTAssertEqual(store.pending().map(\.id), ["a", "b"])
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir.appendingPathComponent("nojson").path), "reading never deletes")
    }

    func testSweepRemovesOnlyStaleStaging() throws {
        let item = try store.add(InboxItem(kind: .link, url: "https://a.example.com/a"))
        try FileManager.default.createDirectory(at: dir.appendingPathComponent(".staging/half"), withIntermediateDirectories: true)
        store.sweepStaging(olderThan: 3600)
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir.appendingPathComponent(".staging/half").path), "fresh staging may be a live write")
        store.sweepStaging(olderThan: 3600, now: Date().addingTimeInterval(7200))
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir.appendingPathComponent(".staging/half").path))
        XCTAssertEqual(store.pending(), [item], "a real item is never swept")
    }

    func testRemoveCannotEscapeTheInbox() throws {
        let outside = dir.deletingLastPathComponent().appendingPathComponent("pp-keep-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: outside) }
        store.remove(id: "../" + outside.lastPathComponent)
        XCTAssertTrue(FileManager.default.fileExists(atPath: outside.path))
    }
}

// MARK: - Arrival: the drain and the hub

@MainActor
final class ArrivalsModelTests: XCTestCase {
    var dir: URL!
    var store: InboxStore!

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-arrivals-test-\(UUID().uuidString)")
        store = InboxStore(root: dir)
    }
    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    private func seedFile(_ name: String = "owl.3mf", id: String = UUID().uuidString) throws -> InboxItem {
        let src = FileManager.default.temporaryDirectory.appendingPathComponent("pp-src-\(UUID().uuidString)")
        try Data("model bytes".utf8).write(to: src)
        return try store.add(InboxItem(id: id, kind: .file, filename: name), payload: src)
    }
    private func seedLink(id: String = UUID().uuidString) throws -> InboxItem {
        try store.add(ShareIntake.linkItem(url: URL(string: "https://makerworld.com/en/models/9")!, title: "Owl").with(id: id))
    }
    private func model(_ hub: MockHub?) -> ArrivalsModel { ArrivalsModel(store: store, hubProvider: { hub }) }

    func testRefreshPresentsTheOldestAndIsIdempotent() throws {
        let a = try seedLink(id: "a")
        _ = try seedLink(id: "b")
        let m = model(MockHub(ticking: false))
        m.refresh(); m.refresh(); m.refresh()
        XCTAssertEqual(m.presented?.id, a.id)
        XCTAssertEqual(m.pending.map(\.id).sorted(), ["a", "b"], "draining twice does not duplicate or lose anything")
        XCTAssertEqual(store.pending().count, 2)
    }

    /// SWIPING THE SHEET AWAY IS NOT DELETING IT — and this is the path most customers
    /// take, because dismissing a sheet by swiping is more natural than finding a button.
    ///
    /// MUTATION: add `store?.remove(id:)` to the `default:` branch of `sheetClosed()`.
    /// The independent review did exactly that and EVERY test passed: `notNow()` was
    /// pinned and `sheetClosed()` was not, so the commonest dismissal could have started
    /// destroying a customer's inbound model without a single test noticing. The code was
    /// correct; the property was unguarded, which is a different thing and the reason this
    /// was a blocking finding.
    func testSwipingTheSheetAwayLeavesTheItemInTheInbox() throws {
        let item = try seedFile()
        let m = model(MockHub(ticking: false))
        m.refresh()
        XCTAssertEqual(m.presented?.id, item.id)

        m.sheetClosed()                                  // the swipe, not the button

        XCTAssertNil(m.presented)
        XCTAssertEqual(store.pending().map(\.id), [item.id], "a swipe is not a delete")
        XCTAssertEqual(m.waitingCount, 1)

        // and a fresh launch still finds it
        let relaunched = model(MockHub(ticking: false)); relaunched.refresh()
        XCTAssertEqual(relaunched.presented?.id, item.id, "it survives a restart")
    }

    /// With no hub at all the add fails, and swiping the sheet away after that still keeps the item.
    /// (This is NOT the mid-upload case; that is `testSwipingAwayMidUploadKeepsTheItemUntilTheHubAccepts`.)
    func testSwipingAwayWhenTheHubIsMissingKeepsTheItem() async throws {
        let item = try seedFile()
        let hubless = ArrivalsModel(store: store, hubProvider: { nil })
        hubless.refresh()
        await hubless.add(item)                          // no hub -> .failed, nothing removed
        hubless.sheetClosed()

        XCTAssertEqual(store.pending().map(\.id), [item.id],
                       "no hub means nothing was accepted, so nothing may be removed")
    }

    /// Dismissing MID-UPLOAD must not cancel the customer's intent: the upload carries on and the item stays
    /// until the hub actually accepts it. The stub's `importModel` suspends until released, so the model is
    /// genuinely in `.adding` when the sheet is swiped away.
    ///
    /// MUTANT: put `store?.remove(id: item.id)` in the `.adding` branch of `sheetClosed()` and the first
    /// inbox assertion fails. The final assertions stop this passing by never removing anything.
    func testSwipingAwayMidUploadKeepsTheItemUntilTheHubAccepts() async throws {
        let item = try seedFile()
        let hub = GatedImportHub()
        let m = ArrivalsModel(store: store, hubProvider: { hub })
        m.refresh()
        let upload = Task { await m.add(item) }
        for _ in 0..<500 where !hub.entered { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertTrue(hub.entered, "the upload reached the hub")
        XCTAssertEqual(m.phase, .adding)

        m.sheetClosed()                                  // the swipe, mid-upload

        XCTAssertEqual(m.phase, .adding, "the upload carries on")
        XCTAssertEqual(store.pending().map(\.id), [item.id], "the item stays until the hub accepts it")
        XCTAssertNil(m.presented)

        hub.release()
        await upload.value
        guard case .added = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertTrue(store.pending().isEmpty, "and once the hub has accepted it, the inbox lets go")
        XCTAssertEqual(m.justAdded.count, 1)
    }

    /// The INVERSE, so the tests above cannot be satisfied by never removing anything:
    /// once the hub has accepted it, it really does leave the inbox.
    func testOnceTheHubAcceptsItTheInboxIsEmptied() async throws {
        _ = try seedFile()
        let m = model(MockHub(ticking: false))
        m.refresh()
        guard let presented = m.presented else { return XCTFail("nothing presented") }
        await m.add(presented)
        XCTAssertTrue(store.pending().isEmpty, "an accepted item must not linger and be offered twice")
    }

    func testNotNowLeavesTheItemInTheInbox() throws {
        let item = try seedFile()
        let m = model(MockHub(ticking: false))
        m.refresh()
        m.notNow()
        XCTAssertNil(m.presented)
        XCTAssertEqual(store.pending().map(\.id), [item.id], "Not now is not Delete")
        XCTAssertEqual(m.waitingCount, 1)
        m.refresh()
        XCTAssertNil(m.presented, "it does not nag again within the same launch")
        m.presentWaiting()
        XCTAssertEqual(m.presented?.id, item.id, "but Make can bring it back")
        // and a fresh launch finds it
        let relaunched = model(MockHub(ticking: false)); relaunched.refresh()
        XCTAssertEqual(relaunched.presented?.id, item.id)
    }

    func testAddingAFileUploadsItAndOnlyThenReleasesTheInbox() async throws {
        let hub = MockHub(ticking: false)
        let item = try seedFile("Owl nightlight.3mf")
        let m = model(hub); m.refresh()
        await m.add(item)
        let calls = await hub.importCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].origin.clientId, item.id)
        XCTAssertEqual(calls[0].origin.kind, "file")
        XCTAssertEqual(calls[0].fileBytes, "model bytes".utf8.count, "the real bytes were sent")
        XCTAssertTrue(store.pending().isEmpty, "accepted, so released")
        XCTAssertEqual(m.justAdded.count, 1)
        guard case .added = m.phase else { return XCTFail("phase is \(m.phase)") }
    }

    func testAFailedUploadLosesNothingAndASecondTryWorks() async throws {
        let hub = MockHub(ticking: false, importFailsOnce: true)
        let item = try seedFile()
        let m = model(hub); m.refresh()
        await m.add(item)
        guard case .failed = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertEqual(store.pending().map(\.id), [item.id], "a failed upload must leave the file in the inbox")
        XCTAssertNotNil(store.payloadURL(for: item), "payload included")
        XCTAssertTrue(m.justAdded.isEmpty)
        await m.add(item)
        guard case .added = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertTrue(store.pending().isEmpty)
    }

    func testAKilledAppResumesWithoutDuplicatingOrLosing() async throws {
        let hub = MockHub(ticking: false)
        let item = try seedFile(id: "kill-me-1234")
        // The app uploaded the file and was killed before it could release the inbox item.
        let origin = ModelOrigin(clientId: item.id, kind: "file", filename: item.filename)
        _ = try await hub.importModel(fileURL: store.payloadURL(for: item), origin: origin)
        // Next launch: a new model on the same inbox finds the item still there ...
        let relaunched = model(hub); relaunched.refresh()
        XCTAssertEqual(relaunched.presented?.id, item.id)
        // ... finishes the job, and the hub does not end up with it twice.
        await relaunched.add(item)
        let imported = await hub.imported
        XCTAssertEqual(imported.count, 1, "the inbox id is the idempotency key")
        XCTAssertTrue(store.pending().isEmpty)
    }

    func testBookmarkImportSendsNoFileAndStoresOnlyTheBookmark() async throws {
        let hub = MockHub(ticking: false)
        let item = try seedLink()
        let m = model(hub); m.refresh()
        await m.add(item)
        let calls = await hub.importCalls
        XCTAssertNil(calls[0].fileBytes)
        XCTAssertEqual(calls[0].origin.kind, "bookmark")
        XCTAssertEqual(calls[0].origin.sourceSite, "MakerWorld")
        XCTAssertEqual(calls[0].origin.sourceUrl, "https://makerworld.com/en/models/9")
        let entry = try XCTUnwrap(m.justAdded.first)
        XCTAssertTrue(entry.isBookmark)
        XCTAssertNil(entry.path, "a bookmark has no stored file")
        let inspects = await hub.inspectCalls
        XCTAssertTrue(inspects.isEmpty, "there is nothing to inspect yet")
    }

    func testInspectAnswerIsShownWhenTheHubOffersIt() async throws {
        let hub = MockHub(ticking: false)
        let item = try seedFile()
        let m = model(hub); m.refresh()
        await m.add(item)
        guard case .added(let line) = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertEqual(line, "This was prepared for a Bambu Lab A1. You have a Snapmaker U1 and an SV08 Max.")
        let inspects = await hub.inspectCalls
        XCTAssertEqual(inspects.count, 1)
    }

    func testAnOlderHubThatAnswers404ToInspectStillGetsTheLibraryAdd() async throws {
        let hub = MockHub(ticking: false, adaptUnavailable: true)
        let item = try seedFile()
        let m = model(hub); m.refresh()
        await m.add(item)
        guard case .added(let line) = m.phase else { return XCTFail("a 404 from inspect must not fail the add; phase is \(m.phase)") }
        XCTAssertNil(line, "and says nothing it does not know")
        XCTAssertTrue(store.pending().isEmpty)
        XCTAssertEqual(m.justAdded.count, 1)
    }

    func testAHubWithNoImportKeepsTheItemAndSaysSo() async throws {
        let item = try seedFile()
        let m = model(MockHub(ticking: false, importUnavailable: true)); m.refresh()
        await m.add(item)
        guard case .failed(let msg) = m.phase else { return XCTFail() }
        XCTAssertTrue(msg.contains("can't take models yet"))
        XCTAssertEqual(store.pending().count, 1)
    }

    func testNoHubKeepsTheItem() async throws {
        let item = try seedFile()
        let m = model(nil); m.refresh()
        await m.add(item)
        guard case .failed(let msg) = m.phase else { return XCTFail() }
        XCTAssertTrue(msg.contains("Settings"))
        XCTAssertEqual(store.pending().count, 1)
    }

    // MARK: printerpilot://

    func testImportLinkGoesToTheInboxAndIsNotFetched() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        m.handle(url: URL(string: "printerpilot://import?url=https%3A%2F%2Fwww.printables.com%2Fmodel%2F5-owl")!)
        XCTAssertEqual(m.presented?.url, "https://www.printables.com/model/5-owl")
        XCTAssertEqual(m.presented?.sourceSite, "Printables")
        XCTAssertEqual(store.pending().count, 1, "queued for the customer to see")
        let calls = await hub.importCalls
        XCTAssertTrue(calls.isEmpty, "a URL scheme never causes a fetch or an upload by itself")
        // The same link again does not pile up copies.
        m.handle(url: URL(string: "printerpilot://import?url=https%3A%2F%2Fwww.printables.com%2Fmodel%2F5-owl")!)
        XCTAssertEqual(store.pending().count, 1)
    }

    func testBadSchemeLinksAreIgnoredWithANotice() {
        let m = model(MockHub(ticking: false))
        m.handle(url: URL(string: "printerpilot://import?url=http%3A%2F%2Fmakerworld.com%2Fx")!)
        XCTAssertNotNil(m.notice)
        XCTAssertNil(m.presented)
        XCTAssertTrue(store.pending().isEmpty)
        m.notice = nil
        m.handle(url: URL(string: "printerpilot://evil?url=https%3A%2F%2Fmakerworld.com%2Fx")!)
        XCTAssertNotNil(m.notice)
    }

    func testOpenRouteSetsTheLibraryId() {
        let m = model(MockHub(ticking: false))
        m.handle(url: URL(string: "printerpilot://open?id=model-benchy")!)
        XCTAssertEqual(m.openLibraryID, "model-benchy")
        m.openLibraryID = nil
        m.handle(url: URL(string: "printerpilot://open?id=..%2F..%2Fx")!)
        XCTAssertNil(m.openLibraryID)
        XCTAssertNotNil(m.notice)
    }
}

private extension InboxItem {
    func with(id: String) -> InboxItem { var c = self; c.id = id; return c }
}

// MARK: - HTTP

final class ImportHTTPTests: XCTestCase {
    private func client() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
    }

    func testFileImportIsMultipartWithMetadataAndTheBytes() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(201, #"{"id":"imp-1","name":"Owl","kind":"model","path":"library/models/x/owl.3mf"}"#) }
        let src = FileManager.default.temporaryDirectory.appendingPathComponent("pp-http-\(UUID().uuidString).3mf")
        try Data("PK-model-bytes".utf8).write(to: src)
        defer { try? FileManager.default.removeItem(at: src) }
        let origin = ModelOrigin(clientId: "cid-1", kind: "file", filename: "owl.3mf", sourceUrl: "https://makerworld.com/x", sourceSite: "MakerWorld")
        let entry = try await c.importModel(fileURL: src, origin: origin)
        XCTAssertEqual(entry.path, "library/models/x/owl.3mf")
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertEqual(seen.request.url?.path, "/v1/library/models")
        XCTAssertEqual(seen.request.value(forHTTPHeaderField: "Authorization"), "Bearer tok")
        XCTAssertTrue(seen.request.value(forHTTPHeaderField: "Content-Type")!.hasPrefix("multipart/form-data; boundary="))
        let body = String(decoding: try XCTUnwrap(seen.body), as: UTF8.self)
        XCTAssertTrue(body.contains("name=\"metadata\""))
        XCTAssertTrue(body.contains("\"client_id\":\"cid-1\""), "snake_case on the wire")
        XCTAssertTrue(body.contains("\"source_site\":\"MakerWorld\""))
        XCTAssertTrue(body.contains("name=\"file\"; filename=\"owl.3mf\""))
        XCTAssertTrue(body.contains("PK-model-bytes"))
    }

    func testBookmarkImportHasNoFilePart() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"id":"imp-2","name":"Owl","kind":"model","bookmark":true}"#) }
        let entry = try await c.importModel(fileURL: nil, origin: ModelOrigin(clientId: "c2", kind: "bookmark", sourceUrl: "https://www.printables.com/model/1", sourceSite: "Printables"))
        XCTAssertTrue(entry.isBookmark)
        let body = String(decoding: try XCTUnwrap(StubURLProtocol.seen.first?.body), as: UTF8.self)
        XCTAssertFalse(body.contains("name=\"file\""))
        XCTAssertTrue(body.contains("\"kind\":\"bookmark\""))
    }

    func testImportOn404IsNotFound() async {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(404) }
        do { _ = try await c.importModel(fileURL: nil, origin: ModelOrigin(clientId: "c", kind: "bookmark")); XCTFail() }
        catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    func testInspectPostsThePathAndReadsTheSentence() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"source_printer":"Sovol SV08 MAX"}"#) }
        let r = try await c.inspectAdapt(path: "library/models/x/owl.3mf")
        XCTAssertEqual(r.sentence, "This was prepared for Sovol SV08 MAX.")
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.path, "/v1/adapt/inspect")
        XCTAssertEqual(StubURLProtocol.json(seen.body)["path"] as? String, "library/models/x/owl.3mf")
    }

    /// The shape the real hub returns (`adapt/engine.py` `inspect`): a `sentence`, an `origin`, per-printer
    /// `printers`, none of which the app models beyond the sentence. Unknown fields must be ignored.
    func testInspectReadsTheRealHubsSentenceAndIgnoresTheRest() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(200, #"""
            {"path":"/lib/owl.3mf","name":"owl.3mf","kind":"3mf","origin_known":true,"why_no_origin":null,
             "origin":{"printer_model":"Bambu Lab A1","slicer":"BambuStudio","bed_polygon":[[0,0],[256,0]],"bed_size_mm":[256,256]},
             "model":{"objects":1,"tallest_mm":35.3,"widest_mm":90.0},
             "sentence":"Made for a Bambu Lab A1 in Bambu Studio. You have a Snapmaker U1 and an SV08 Max.",
             "printers":[{"id":"u1","name":"Snapmaker U1","status":"ready_to_adapt","reason":null,"already_native":false}]}
            """#) }
        let r = try await c.inspectAdapt(path: "/lib/owl.3mf")
        XCTAssertEqual(r.sentence, "Made for a Bambu Lab A1 in Bambu Studio. You have a Snapmaker U1 and an SV08 Max.")
    }

    func testInspect404IsNotFoundAndTheDefaultHubDoesNotOfferIt() async {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(404) }
        do { _ = try await c.inspectAdapt(path: "p"); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    func testLibraryItemDecodesOldAndNewShapes() throws {
        let old = try HubCoding.decode(LibraryItem.self, from: Data(#"{"id":"a","name":"A","kind":"model"}"#.utf8))
        XCTAssertNil(old.path); XCTAssertFalse(old.isBookmark)
        let new = try HubCoding.decode(LibraryItem.self, from: Data(#"{"id":"a","name":"A","bookmark":true,"source_url":"https://x.example.com/","license":"CC0"}"#.utf8))
        XCTAssertTrue(new.isBookmark); XCTAssertEqual(new.license, "CC0")
    }
}


/// A hub whose `importModel` suspends until `release()`, so a test can act while an upload is genuinely in flight.
/// Everything else is unavailable.
final class GatedImportHub: HubAPI, @unchecked Sendable {
    private let lock = NSLock()
    private var gate: CheckedContinuation<Void, Never>?
    private var released = false
    private var _entered = false
    var isMock: Bool { true }
    var entered: Bool { lock.withLock { _entered } }

    func release() {
        lock.withLock { released = true; let g = gate; gate = nil; return g }?.resume()
    }

    func importModel(fileURL: URL?, origin: ModelOrigin) async throws -> PrinterPilot.LibraryItem {
        lock.withLock { _entered = true }
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            let go = lock.withLock { () -> Bool in if released { return true }; gate = c; return false }
            if go { c.resume() }
        }
        return PrinterPilot.LibraryItem(id: "imp-gated", name: origin.filename ?? "Model", kind: "model", path: "library/models/\(origin.clientId)/x.3mf")
    }

    func printers() async throws -> [Printer] { throw HubError.notFound }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { throw HubError.notFound }
    func catalogue() async throws -> Catalogue { throw HubError.notFound }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { throw HubError.notFound }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { throw HubError.notFound }
    func recordings(printerId: String) async throws -> [Recording] { throw HubError.notFound }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { throw HubError.notFound }
    func imageData(urlString: String) async throws -> Data { throw HubError.notFound }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}


/// The app and its share extension must name the SAME App Group, or the extension writes one container and the app
/// reads another and the customer never sees what they shared. Also pins the push environment per configuration.
final class EntitlementsConsistencyTests: XCTestCase {
    private var root: URL { URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent() }

    private func plist(_ path: String) throws -> [String: Any] {
        let data = try Data(contentsOf: root.appendingPathComponent(path))
        return try XCTUnwrap(PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any], path)
    }

    private func groups(_ path: String) throws -> [String] {
        try XCTUnwrap(plist(path)["com.apple.security.application-groups"] as? [String], path)
    }

    /// MUTANT: change the group in one entitlements file, or in `InboxStore.identifier`, and this fails.
    func testTheAppAndTheExtensionNameTheSameAppGroup() throws {
        let app = try groups("PrinterPilot/PrinterPilot.entitlements")
        let release = try groups("PrinterPilot/PrinterPilotRelease.entitlements")
        let ext = try groups("PrinterPilotShare/PrinterPilotShare.entitlements")
        XCTAssertEqual(app, ext, "app and extension must share one App Group")
        XCTAssertEqual(release, app, "Release must not name a different group from Debug")
        XCTAssertEqual(app, [AppGroup.identifier], "and the code must read the group the entitlements grant")
    }

    /// A TestFlight build talks to Apple's PRODUCTION push service. MUTANT: set Debug to production, Release to
    /// development, or point Release back at the shared file, and this fails.
    func testPushEnvironmentIsProductionInReleaseAndDevelopmentInDebug() throws {
        XCTAssertEqual(try plist("PrinterPilot/PrinterPilot.entitlements")["aps-environment"] as? String, "development")
        XCTAssertEqual(try plist("PrinterPilot/PrinterPilotRelease.entitlements")["aps-environment"] as? String, "production")
        let proj = try String(contentsOf: root.appendingPathComponent("PrinterPilot.xcodeproj/project.pbxproj"), encoding: .utf8)
        func count(_ needle: String) -> Int { proj.components(separatedBy: needle).count - 1 }
        XCTAssertEqual(count("CODE_SIGN_ENTITLEMENTS = PrinterPilot/PrinterPilotRelease.entitlements;"), 1, "exactly the Release configuration")
        XCTAssertEqual(count("CODE_SIGN_ENTITLEMENTS = PrinterPilot/PrinterPilot.entitlements;"), 1, "exactly the Debug configuration")
    }
}
