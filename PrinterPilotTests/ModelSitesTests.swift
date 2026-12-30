import XCTest
import WebKit
@testable import PrinterPilot

/// MakerWorld and Printables in the in-app browser. No test here touches a live site: the web view is not
/// driven at all, and the hub is `MockHub`. What is pinned is the decision logic and the hand-off.
final class ModelSitesTests: XCTestCase {

    // MARK: which site owns an address

    /// MUTANT: match with `contains` instead of a whole-label suffix.
    func testSiteOwnershipIsAWholeLabelMatch() {
        XCTAssertEqual(ModelSite.owning(URL(string: "https://makerworld.com/en/models/1")), .makerworld)
        XCTAssertEqual(ModelSite.owning(URL(string: "https://www.printables.com/model/2")), .printables)
        XCTAssertEqual(ModelSite.owning(URL(string: "https://eu.makerworld.com/")), .makerworld)
        XCTAssertNil(ModelSite.owning(URL(string: "https://evilmakerworld.com/")))
        XCTAssertNil(ModelSite.owning(URL(string: "https://makerworld.com.evil.io/")))
        XCTAssertNil(ModelSite.owning(URL(string: "https://accounts.google.com/")), "a sign-in provider is neither site")
        XCTAssertNil(ModelSite.owning(nil))
    }

    /// Thingiverse is the third site: its address, host matching, search and model pages. MUTATION: remove the `.thingiverse` case or
    /// its `domain`, or detect model pages by `contains("thing")`.
    func testThingiverseIsRecognisedAndItsModelPagesDetected() {
        XCTAssertEqual(ModelSite.standard.map(\.rawValue), ["makerworld", "printables", "thingiverse", "myminifactory"])
        XCTAssertEqual(ModelSite.owning(URL(string: "https://www.thingiverse.com/thing:123")), .thingiverse)
        XCTAssertNil(ModelSite.owning(URL(string: "https://notthingiverse.com/thing:123")))
        XCTAssertNil(ModelSite.owning(URL(string: "https://thingiverse.com.evil.io/")))
        XCTAssertEqual(ModelSite.thingiverse.homeURL.absoluteString, "https://www.thingiverse.com/")
        XCTAssertEqual(ModelSite.thingiverse.signInURL.absoluteString, "https://www.thingiverse.com/login")
        XCTAssertEqual(ModelSite.thingiverse.searchURL("  benchy ")?.absoluteString, "https://www.thingiverse.com/search?q=benchy&type=things")
        XCTAssertNil(ModelSite.thingiverse.searchURL("   "))
        XCTAssertTrue(SitePageInfo.isModelPage(URL(string: "https://www.thingiverse.com/thing:123")))
        XCTAssertTrue(SitePageInfo.isModelPage(URL(string: "https://www.thingiverse.com/thing:123/files")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://www.thingiverse.com/")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://www.thingiverse.com/search?q=a&type=things")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://www.thingiverse.com/thing:")))
        XCTAssertTrue(ModelSite.thingiverse.ownsRecord(named: ".thingiverse.com"))
        XCTAssertFalse(ModelSite.thingiverse.ownsRecord(named: "printables.com"))
    }

    /// MyMiniFactory: address, search, model pages (short and long form) and host matching, and that a download from its host is
    /// the site's own (the web view's capture keeps it). MUTATION: drop the `.myminifactory` case or its `object` rule.
    func testMyMiniFactoryIsRecognisedAndItsModelPagesDetected() {
        let s = ModelSite.myminifactory
        XCTAssertEqual(s.title, "MyMiniFactory")
        XCTAssertEqual(ModelSite.owning(URL(string: "https://www.myminifactory.com/object/3d-print-knight-586928")), s)
        XCTAssertEqual(ModelSite.owning(URL(string: "https://cdn.myminifactory.com/x.stl")), s)
        XCTAssertNil(ModelSite.owning(URL(string: "https://evilmyminifactory.com/")))
        XCTAssertEqual(s.homeURL.absoluteString, "https://www.myminifactory.com/")
        XCTAssertEqual(s.signInURL.absoluteString, "https://www.myminifactory.com/login")
        XCTAssertEqual(s.searchURL(" dragon ")?.absoluteString, "https://www.myminifactory.com/search/?query=dragon")
        XCTAssertTrue(SitePageInfo.isModelPage(URL(string: "https://www.myminifactory.com/object/586928")))
        XCTAssertTrue(SitePageInfo.isModelPage(URL(string: "https://www.myminifactory.com/object/3d-print-knight-bust-586928")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://www.myminifactory.com/")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://www.myminifactory.com/object")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://www.myminifactory.com/search/?query=a")))
        XCTAssertTrue(s.downloadsOnTheSite)
        XCTAssertFalse(ModelSite.thingiverse.downloadsOnTheSite)
        XCTAssertFalse(s.hasAccountLists)
        XCTAssertFalse(ModelSite.aiSearched.contains(s))
        XCTAssertEqual(SourceSite.name(forHost: "www.myminifactory.com"), "MyMiniFactory")
        // A file from the site's host with a model suffix is kept by the same download rule every site uses.
        let t = SiteDownloadTracker<Int>(site: s)
        if case .save = t.decide(1, suggestedFilename: "knight.stl", url: URL(string: "https://www.myminifactory.com/download/1")) {} else { XCTFail("an STL from the site is kept") }
        t.cancelAll()
    }

    /// AI search covers only MakerWorld and Printables, so its notices never say Thingiverse "was not searched".
    /// MUTATION: use `ModelSite.allCases` in `keywordNotice` again.
    func testAISearchStaysOnTheTwoIndexedSites() {
        XCTAssertEqual(ModelSite.aiSearched, [.makerworld, .printables])
        let k = KeywordResults(terms: ["dragon"], items: [], reason: "x", searched: ["makerworld", "printables"])
        XCTAssertFalse(AISearchSheet.keywordNotice(k).contains("Thingiverse"))
    }

    // MARK: sign out clears the right records

    /// MUTANT: `hasSuffix(domain)` with no dot boundary, or only the site's own domain.
    func testSignOutOwnsTheSitesAccountDomainsOnAWholeLabelBoundary() {
        XCTAssertTrue(ModelSite.makerworld.ownsRecord(named: "makerworld.com"))
        XCTAssertTrue(ModelSite.makerworld.ownsRecord(named: "bambulab.com"), "Bambu's account domain is part of the sign-in")
        XCTAssertTrue(ModelSite.makerworld.ownsRecord(named: ".Account.BambuLab.com"))
        XCTAssertTrue(ModelSite.printables.ownsRecord(named: "prusa3d.com"))
        XCTAssertFalse(ModelSite.makerworld.ownsRecord(named: "notmakerworld.com"))
        XCTAssertFalse(ModelSite.makerworld.ownsRecord(named: "bambulab.com.evil.io"))
        XCTAssertFalse(ModelSite.makerworld.ownsRecord(named: "printables.com"), "the other site stays signed in")
        XCTAssertFalse(ModelSite.printables.ownsRecord(named: "makerworld.com"))
        XCTAssertFalse(ModelSite.printables.ownsRecord(named: "cloudflare.com"), "a shared bot-check record is neither site's")
    }

    // MARK: what a download is

    /// MUTANT: drop a suffix, or let an unknown download through as a model.
    func testModelFilesAreRecognisedByTheirSuffix() {
        for n in ["Benchy.3mf", "benchy.STL", "plate.gcode", "x.gco", "parametric-laptop-stand.shapr.step", "Part.STP", "bunny.obj"] {
            XCTAssertEqual(SiteDownload.classify(url: nil, suggestedFilename: n, isAttachment: true, canShow: false),
                           .model(filename: n))
        }
    }

    /// A zip is unpacked, never uploaded as one file; an archive we cannot open is refused BEFORE it is sent,
    /// in words that say what to tap.
    /// MUTANT: classify a zip as a model, or a 7z as openable.
    func testAZipIsUnpackedAndOtherArchivesAreRefusedInWords() {
        XCTAssertEqual(SiteDownload.classify(url: nil, suggestedFilename: "ALL MODEL FILES.zip", isAttachment: true, canShow: false),
                       .archive(filename: "ALL MODEL FILES.zip"))
        XCTAssertEqual(SiteDownload.classify(url: nil, suggestedFilename: "pack.7z", isAttachment: true, canShow: false),
                       .unsupported(filename: "pack.7z"))
        let said = SiteDownload.refusal(forUnsupported: "pack.7z", site: .printables)
        XCTAssertTrue(said.contains("pack.7z") && said.contains("Printables") && said.contains("STEP") && said.contains("tap"), said)
    }

    /// An ordinary page, image or script must be SHOWN, not turned into a download.
    /// MUTANT: treat everything as a download.
    func testOrdinaryPagesAreNotDownloads() {
        let u = URL(string: "https://makerworld.com/en/models/1")
        XCTAssertEqual(SiteDownload.classify(url: u, suggestedFilename: "1", isAttachment: false, canShow: true), .page)
        XCTAssertEqual(SiteDownload.classify(url: URL(string: "https://x.io/a.png"), suggestedFilename: "a.png",
                                             isAttachment: false, canShow: true), .page)
    }

    /// An unnamed attachment (an opaque token URL) is a download but not one the Library can take.
    func testAnUnnamedAttachmentIsNotGuessedToBeAModel() {
        XCTAssertEqual(SiteDownload.classify(url: URL(string: "https://cdn.x.io/dl?t=abc"), suggestedFilename: nil,
                                             isAttachment: true, canShow: false),
                       .unsupported(filename: "dl"))
    }

    func testFilenamesLoseFoldersQuotesAndBreaks() {
        XCTAssertEqual(SiteDownload.cleanFilename("../../etc/evil\"name\r\n.3mf"), "evilname.3mf")
        XCTAssertEqual(SiteDownload.cleanFilename("a\\b\\c.stl"), "c.stl")
        XCTAssertEqual(SiteDownload.cleanFilename(""), "")
    }

    // MARK: titles

    func testPageTitlesKeepOnlyTheModelName() {
        XCTAssertEqual(SiteBrowserModel.cleanTitle("Benchy - Free 3D print model | Printables.com", site: .printables), "Benchy")
        XCTAssertEqual(SiteBrowserModel.cleanTitle("Gridfinity bin | MakerWorld", site: .makerworld), "Gridfinity bin")
        XCTAssertNil(SiteBrowserModel.cleanTitle("MakerWorld", site: .makerworld), "the site's own name is not a model")
        XCTAssertNil(SiteBrowserModel.cleanTitle("  ", site: .makerworld))
        XCTAssertNil(SiteBrowserModel.cleanTitle(nil, site: .makerworld))
    }

    // MARK: the hand-off to the hub (MockHub; no network)

    private func tempFile(_ name: String, bytes: Int = 64) throws -> URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-test-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let f = dir.appendingPathComponent(name)
        try Data(repeating: 7, count: bytes).write(to: f)
        return f
    }

    @MainActor func testADownloadedModelReachesTheHubWithItsAttribution() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .printables, hubProvider: { hub })
        let f = try tempFile("Benchy.stl", bytes: 123)
        await model.captured(file: f, filename: "Benchy.stl",
                             pageURL: URL(string: "https://www.printables.com/model/321643-benchy"),
                             pageTitle: "Benchy - Free 3D print model | Printables.com")
        let calls = await hub.importCalls
        XCTAssertEqual(calls.count, 1)
        let call = try XCTUnwrap(calls.first)
        XCTAssertEqual(call.origin.kind, "file", "a download is a file, not a bookmark")
        XCTAssertEqual(call.origin.sourceSite, "Printables")
        XCTAssertEqual(call.origin.sourceUrl, "https://www.printables.com/model/321643-benchy")
        XCTAssertEqual(call.origin.title, "Benchy")
        XCTAssertEqual(call.origin.filename, "Benchy.stl")
        XCTAssertEqual(call.fileBytes, 123)
        XCTAssertEqual(model.phase, .added(name: "Benchy"))
        XCTAssertEqual(model.added.count, 1)
        // The import is the primary path and needed no choice. The file is KEPT so "Save a copy" has something to
        // save -- and it is HANDED OVER with the model rather than dying with the browser, because the browser now
        // closes the moment a model reaches Make. The receiver owns it from there.
        XCTAssertNil(model.heldCopy, "ownership moved; the browser must not still claim the file")
        let handed = try XCTUnwrap(model.handoff?.file, "the file travels with the model")
        XCTAssertEqual(handed, f)
        XCTAssertTrue(FileManager.default.fileExists(atPath: f.path))
        model.cleanUp()
        XCTAssertTrue(FileManager.default.fileExists(atPath: f.path),
                      "the sheet closing must NOT delete a file it has handed to Make")
    }

    /// AND WHEN IT IS NOT HANDED OVER, the browser still cleans up after itself. A hub with no adapt engine keeps
    /// the customer on the page, so the browser keeps the file -- and must drop it when the sheet closes.
    /// MUTANT: stop deleting in `cleanUp`, and a temp file leaks on every download.
    @MainActor func testAFileTheBrowserKeepsIsRemovedWhenTheSheetCloses() async throws {
        let hub = MockHub(adaptUnavailable: true)
        let model = SiteBrowserModel(site: .printables, hubProvider: { hub })
        let f = try tempFile("Benchy.stl", bytes: 123)
        await model.captured(file: f, filename: "Benchy.stl", pageURL: nil, pageTitle: nil)
        XCTAssertNil(model.handoff, "nothing to open, so nothing is handed over")
        XCTAssertEqual(model.heldCopy, f)
        model.cleanUp()
        XCTAssertNil(model.heldCopy)
        XCTAssertFalse(FileManager.default.fileExists(atPath: f.path), "closing the sheet removes the copy")
        XCTAssertFalse(FileManager.default.fileExists(atPath: f.deletingLastPathComponent().path))
    }

    /// It must now reach the hub like any model.
    /// MUTANT: drop "step" from `modelSuffixes`.
    @MainActor func testAStepFileGoesStraightToTheHub() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .printables, hubProvider: { hub })
        let f = try tempFile("parametric-laptop-stand.shapr.step", bytes: 500)
        await model.captured(file: f, filename: "parametric-laptop-stand.shapr.step", pageURL: nil, pageTitle: nil)
        let calls = await hub.importCalls
        XCTAssertEqual(calls.first?.origin.filename, "parametric-laptop-stand.shapr.step")
        XCTAssertEqual(calls.first?.fileBytes, 500)
        model.cleanUp()
    }

    /// A kind we do not take never reaches the hub, and leaves nothing behind.
    /// MUTANT: skip the suffix check and upload anyway.
    @MainActor func testAnUnsupportedFileNeverReachesTheHub() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let f = try tempFile("photo.png")
        await model.captured(file: f, filename: "photo.png", pageURL: nil, pageTitle: nil)
        let calls = await hub.importCalls
        XCTAssertTrue(calls.isEmpty)
        guard case .failed(let why) = model.phase else { return XCTFail("expected a refusal, got \(model.phase)") }
        XCTAssertTrue(why.contains("photo.png"), why)
        XCTAssertFalse(FileManager.default.fileExists(atPath: f.path))
    }

    /// No hub: say so, and still keep the file so it can be saved to Files instead of being lost.
    @MainActor func testNoHubSaysSoInPlainEnglishAndStillOffersTheFile() async throws {
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { nil })
        let f = try tempFile("a.3mf")
        await model.captured(file: f, filename: "a.3mf", pageURL: nil, pageTitle: nil)
        guard case .failed(let why) = model.phase else { return XCTFail("\(model.phase)") }
        XCTAssertTrue(why.contains("hub"), why)
        XCTAssertEqual(model.heldCopy, f, "the download is not lost because the hub is away")
        model.cleanUp()
        XCTAssertFalse(FileManager.default.fileExists(atPath: f.path))
    }

    @MainActor func testAHubWithoutImportIsSaidInWordsNotAnErrorCode() async throws {
        let hub = MockHub(importUnavailable: true)
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        await model.captured(file: try tempFile("a.3mf"), filename: "a.3mf", pageURL: nil, pageTitle: nil)
        guard case .failed(let why) = model.phase else { return XCTFail("\(model.phase)") }
        XCTAssertFalse(why.contains("404") || why.contains("HubError"), why)
        XCTAssertTrue(why.contains("hub"), why)
    }

    @MainActor func testAFailureIsDismissibleAndBrowsingResumes() async throws {
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { nil })
        await model.captured(file: try tempFile("a.3mf"), filename: "a.3mf", pageURL: nil, pageTitle: nil)
        XCTAssertNotNil(model.statusSentence)
        model.dismissStatus()
        XCTAssertEqual(model.phase, .browsing)
        XCTAssertNil(model.statusSentence)
    }

    // MARK: download bookkeeping (the logic the web-view delegate relies on)

    private func tracker() -> (SiteDownloadTracker<Int>, URL) {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("pp-tracker-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return (SiteDownloadTracker<Int>(site: .printables, tempRoot: root), root)
    }

    private func tempFolders(in root: URL) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? []).filter { $0.hasPrefix("pp-site-") }
    }

    /// The refusal fires a cancel, and a cancel reports a failure. That failure must say nothing, or the
    /// "this is a bundle" sentence is replaced by "check your connection".
    /// MUTANT: drop the cancelled-by-us set.
    func testACancelWeCausedDoesNotBecomeAConnectionError() {
        let (t, _) = tracker()
        t.begin(1, page: nil, title: nil)
        guard case .refuse(let why) = t.decide(1, suggestedFilename: "pack.7z", url: nil) else { return XCTFail() }
        XCTAssertTrue(why.contains("pack.7z"), why)
        let cancelled = NSError(domain: NSURLErrorDomain, code: NSURLErrorCancelled)
        XCTAssertNil(t.failed(1, error: cancelled), "our own cancel must not produce a second message")
    }

    /// A real failure still says so, and the half-written file's folder goes.
    /// MUTANT: swallow every failure.
    func testARealFailureIsReportedAndCleanedUp() {
        let (t, root) = tracker()
        t.begin(2, page: nil, title: nil)
        guard case .save = t.decide(2, suggestedFilename: "a.3mf", url: nil) else { return XCTFail() }
        XCTAssertEqual(tempFolders(in: root).count, 1)
        let lost = NSError(domain: NSURLErrorDomain, code: NSURLErrorNetworkConnectionLost)
        XCTAssertNotNil(t.failed(2, error: lost))
        XCTAssertEqual(tempFolders(in: root).count, 0)
    }

    /// A zip is saved (to be unpacked), not refused.
    func testAZipDownloadIsSavedSoItCanBeUnpacked() {
        let (t, root) = tracker()
        t.begin(9, page: nil, title: nil)
        guard case .save(let dest) = t.decide(9, suggestedFilename: "ALL MODEL FILES.zip", url: nil) else { return XCTFail() }
        XCTAssertEqual(dest.lastPathComponent, "ALL MODEL FILES.zip")
        XCTAssertEqual(tempFolders(in: root).count, 1)
    }

    /// A download of a kind the Library does not take is refused with a sentence naming the file, and
    /// leaves no folder behind.
    func testAnUnknownKindOfDownloadIsRefusedInWordsAndWritesNothing() {
        let (t, root) = tracker()
        t.begin(3, page: nil, title: nil)
        guard case .refuse(let why) = t.decide(3, suggestedFilename: "photo.png", url: nil) else { return XCTFail() }
        XCTAssertTrue(why.contains("photo.png"), why)
        XCTAssertEqual(tempFolders(in: root).count, 0)
    }

    /// Closing the sheet mid-download removes the temp folder and reports the running keys to cancel.
    /// MUTANT: forget to remove the folder on dismiss.
    func testClosingTheSheetMidDownloadLeavesNothingBehind() {
        let (t, root) = tracker()
        t.begin(4, page: nil, title: nil)
        _ = t.decide(4, suggestedFilename: "big.3mf", url: nil)
        XCTAssertEqual(tempFolders(in: root).count, 1)
        XCTAssertEqual(t.cancelAll(), [4])
        XCTAssertEqual(tempFolders(in: root).count, 0)
        // The cancel that follows is ours and silent.
        XCTAssertNil(t.failed(4, error: NSError(domain: NSURLErrorDomain, code: NSURLErrorCancelled)))
        XCTAssertNil(t.finished(4), "nothing may be handed to the hub after the sheet closed")
    }

    func testAFinishedDownloadIsHandedOverOnceWithItsPage() {
        let (t, _) = tracker()
        let page = URL(string: "https://www.printables.com/model/1")
        t.begin(5, page: page, title: "Benchy")
        guard case .save(let dest) = t.decide(5, suggestedFilename: "x/../Benchy.stl", url: nil) else { return XCTFail() }
        XCTAssertEqual(dest.lastPathComponent, "Benchy.stl", "the name is reduced to a plain file name")
        let e = t.finished(5)
        XCTAssertEqual(e?.file, dest)
        XCTAssertEqual(e?.page, page)
        XCTAssertEqual(e?.title, "Benchy")
        XCTAssertNil(t.finished(5))
    }

    // MARK: zip bundles

    private func zipData(_ b64: String) -> Data { Data(base64Encoded: b64)! }
    private let manyZip = "UEsDBBQAAAAIANmdQ10AAAAAAgAAAAAAAAAGAAAATW9kZWwvAwBQSwMEFAAAAAgA2Z1DXdS7ejYrAAAADAMAAA4AAABNb2RlbC9jdWJlLnN0bCvOz8lMUUguTUrlSktMTi1RyMsvyk3MUTAAQsNRoVGh4S+UmpdSDMoFXABQSwMEFAAAAAgA2Z1DXZLl/rwVAAAApAEAABAAAABNb2RlbC9zdGFuZC5zdGVw8wz21zU0MDYw1jUytObyHOUNQh4AUEsDBBQAAAAIANmdQ12GphA2BwAAAAUAAAAKAAAAcmVhZG1lLnR4dMtIzcnJBwBQSwMEFAAAAAgA2Z1DXYMW3IwDAAAAAQAAABkAAABfX01BQ09TWC9Nb2RlbC8uX2N1YmUuc3RsqwAAUEsBAhQDFAAAAAgA2Z1DXQAAAAACAAAAAAAAAAYAAAAAAAAAAAAQAP1BAAAAAE1vZGVsL1BLAQIUAxQAAAAIANmdQ13Uu3o2KwAAAAwDAAAOAAAAAAAAAAAAAACAASYAAABNb2RlbC9jdWJlLnN0bFBLAQIUAxQAAAAIANmdQ12S5f68FQAAAKQBAAAQAAAAAAAAAAAAAACAAX0AAABNb2RlbC9zdGFuZC5zdGVwUEsBAhQDFAAAAAgA2Z1DXYamEDYHAAAABQAAAAoAAAAAAAAAAAAAAIABwAAAAHJlYWRtZS50eHRQSwECFAMUAAAACADZnUNdgxbcjAMAAAABAAAAGQAAAAAAAAAAAAAAgAHvAAAAX19NQUNPU1gvTW9kZWwvLl9jdWJlLnN0bFBLBQYAAAAABQAFAC0BAAApAQAAAAA="
    private let oneZip = "UEsDBBQAAAAIANmdQ13Bj+nbCQAAAPYBAAAIAAAAb25seS4zbWYL8E4cBSMOAABQSwECFAMUAAAACADZnUNdwY/p2wkAAAD2AQAACAAAAAAAAAAAAAAAgAEAAAAAb25seS4zbWZQSwUGAAAAAAEAAQA2AAAALwAAAAAA"
    private let noneZip = "UEsDBBQAAAAIANmdQ12GphA2BwAAAAUAAAAKAAAAcmVhZG1lLnR4dMtIzcnJBwBQSwMEFAAAAAgA2Z1DXQOKYqwGAAAAMgAAAAkAAABwaG90by5wbmerqCAVAABQSwECFAMUAAAACADZnUNdhqYQNgcAAAAFAAAACgAAAAAAAAAAAAAAgAEAAAAAcmVhZG1lLnR4dFBLAQIUAxQAAAAIANmdQ10DimKsBgAAADIAAAAJAAAAAAAAAAAAAACAAS8AAABwaG90by5wbmdQSwUGAAAAAAIAAgBvAAAAXAAAAAAA"

    /// A zip written by a real tool (Python's zipfile, deflate) reads back byte for byte.
    /// MUTANT: skip inflate, or read the wrong offset.
    func testARealZipListsAndExtractsItsModels() throws {
        let zip = try ZipArchive(data: zipData(manyZip))
        XCTAssertEqual(zip.models.map(\.fileName).sorted(), ["cube.stl", "stand.step"],
                       "folders, Mac metadata and non-models are not offered")
        let cube = try XCTUnwrap(zip.models.first { $0.fileName == "cube.stl" })
        let bytes = try zip.extract(cube)
        XCTAssertEqual(String(data: bytes, encoding: .utf8)?.hasPrefix("solid cube\nfacet normal 0 0 1\n"), true)
        XCTAssertEqual(bytes.count, cube.size)
    }

    func testADamagedOrForeignFileIsRefusedNotCrashed() {
        XCTAssertThrowsError(try ZipArchive(data: Data(repeating: 7, count: 400)))
        XCTAssertThrowsError(try ZipArchive(data: Data()))
        // A real zip with its tail cut off has no directory.
        let d = zipData(manyZip)
        XCTAssertThrowsError(try ZipArchive(data: d.prefix(d.count - 30)))
    }

    /// An entry whose bytes are damaged throws; it never returns short data as if it were the model.
    func testACorruptEntryThrows() throws {
        var d = zipData(oneZip)
        // Local header is 30 + name length (8) bytes; flip the compressed bytes after it.
        for i in 38..<(38 + 6) { d[i] = d[i] ^ 0xFF }
        let zip = try ZipArchive(data: d)
        XCTAssertThrowsError(try zip.extract(zip.entries[0]))
    }

    /// A header that declares 90 MB for a 9-byte entry is wrong, and is refused before anything is allocated.
    /// MUTANT: remove the ratio guard in `ZipArchive.extract`.
    func testAnAbsurdDeclaredSizeIsRefusedByTheRatioGuard() throws {
        var d = zipData(oneZip)
        // Central-directory entry: signature 0x02014b50, uncompressed size at +24.
        let sig = Data([0x50, 0x4b, 0x01, 0x02])
        let at = try XCTUnwrap(d.range(of: sig)).lowerBound
        let declared: UInt32 = 90_000_000
        for i in 0..<4 { d[at + 24 + i] = UInt8((declared >> (8 * UInt32(i))) & 0xFF) }
        let zip = try ZipArchive(data: d)
        XCTAssertEqual(zip.entries[0].size, 90_000_000)
        XCTAssertThrowsError(try zip.extract(zip.entries[0])) { XCTAssertEqual($0 as? ZipArchive.ZipError, .implausible) }
    }

    func testTheEntrySizeCapIs100MB() throws {
        XCTAssertEqual(ZipArchive.maxEntryBytes, 100 * 1024 * 1024)
    }

    @MainActor func testAZipWithOneModelIsAddedWithoutAsking() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let f = try tempFile("ALL MODEL FILES.zip"); try zipData(oneZip).write(to: f)
        await model.captured(file: f, filename: "ALL MODEL FILES.zip", pageURL: nil, pageTitle: "Thing | MakerWorld")
        let calls = await hub.importCalls
        XCTAssertEqual(calls.map { $0.origin.filename }, ["only.3mf"])
        XCTAssertTrue(model.choices.isEmpty, "nothing to choose between")
        model.cleanUp()
    }

    @MainActor func testAZipWithSeveralModelsOffersThemAndAddsTheOneTapped() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let f = try tempFile("ALL MODEL FILES.zip"); try zipData(manyZip).write(to: f)
        await model.captured(file: f, filename: "ALL MODEL FILES.zip", pageURL: nil, pageTitle: nil)
        XCTAssertEqual(model.phase, .choosing(archive: "ALL MODEL FILES.zip"))
        XCTAssertEqual(model.choices.map(\.fileName).sorted(), ["cube.stl", "stand.step"])
        let before = await hub.importCalls
        XCTAssertTrue(before.isEmpty, "nothing is uploaded until the customer chooses")
        let step = try XCTUnwrap(model.choices.first { $0.fileName == "stand.step" })
        await model.addFromArchive(step)
        let calls = await hub.importCalls
        XCTAssertEqual(calls.map { $0.origin.filename }, ["stand.step"])
        XCTAssertEqual(model.choices.count, 2, "the list stays so another model can be added")
        model.dismissStatus()
        XCTAssertTrue(model.choices.isEmpty)
        model.cleanUp()
    }

    /// Two quick taps on one zip row import ONE model. MUTANT: leave the phase alone while inflating.
    @MainActor func testADoubleTapOnAZipRowImportsOnce() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let f = try tempFile("z.zip"); try zipData(manyZip).write(to: f)
        await model.captured(file: f, filename: "z.zip", pageURL: nil, pageTitle: nil)
        let entry = try XCTUnwrap(model.choices.first { $0.fileName == "cube.stl" })
        async let a: Void = model.addFromArchive(entry)
        async let b: Void = model.addFromArchive(entry)
        _ = await (a, b)
        let calls = await hub.importCalls
        XCTAssertEqual(calls.count, 1, "the second tap found the first still running")
        model.cleanUp()
    }

    /// Done tapped while a zip entry inflates: nothing is uploaded and nothing is left behind.
    /// MUTANT: drop the `archive != nil` check after the await.
    @MainActor func testClosingTheSheetMidInflateUploadsNothing() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let f = try tempFile("z.zip"); try zipData(manyZip).write(to: f)
        await model.captured(file: f, filename: "z.zip", pageURL: nil, pageTitle: nil)
        let entry = try XCTUnwrap(model.choices.first)
        // `async let` would not start the work until the first await, so cleanUp would run BEFORE it and the test
        // would pass with the guard removed (mutation-checked). Start it as a Task and yield until it is inflating.
        let running = Task { await model.addFromArchive(entry) }
        await Task.yield()
        if case .adding = model.phase {} else { XCTFail("expected the entry to be mid-inflate, got \(model.phase)") }
        model.cleanUp()
        await running.value
        let calls = await hub.importCalls
        XCTAssertTrue(calls.isEmpty)
        XCTAssertNil(model.heldCopy)
    }

    /// Only a tap in the main frame diverts; iframes, redirects and scripts are just cancelled.
    func testOnlyARealTapInTheMainFrameStartsADownload() {
        typealias P = SiteNavigationPolicy
        XCTAssertTrue(P.shouldDivert(isLinkTap: true, isMainFrame: true))
        XCTAssertFalse(P.shouldDivert(isLinkTap: false, isMainFrame: true), "a redirect or scripted location change")
        XCTAssertFalse(P.shouldDivert(isLinkTap: true, isMainFrame: false), "a subframe")
        XCTAssertFalse(P.shouldDivert(isLinkTap: false, isMainFrame: false))
    }

    @MainActor func testAZipWithNoModelsSaysWhatToTap() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .printables, hubProvider: { hub })
        let f = try tempFile("x.zip"); try zipData(noneZip).write(to: f)
        await model.captured(file: f, filename: "x.zip", pageURL: nil, pageTitle: nil)
        guard case .failed(let why) = model.phase else { return XCTFail("\(model.phase)") }
        XCTAssertTrue(why.contains("Files list") && why.contains("Printables"), why)
        let calls = await hub.importCalls
        XCTAssertTrue(calls.isEmpty)
        XCTAssertFalse(FileManager.default.fileExists(atPath: f.path))
    }

    @MainActor func testAFileThatIsNotReallyAZipIsSaidInWords() async throws {
        let model = SiteBrowserModel(site: .printables, hubProvider: { MockHub() })
        let f = try tempFile("bad.zip")
        await model.captured(file: f, filename: "bad.zip", pageURL: nil, pageTitle: nil)
        guard case .failed(let why) = model.phase else { return XCTFail("\(model.phase)") }
        XCTAssertTrue(why.contains("bad.zip"), why)
    }

    // MARK: staying inside the app

    /// MUTANT: allow any scheme, or forget the App Store hosts.
    func testNavigationNeverLeavesTheApp() {
        for ok in ["https://makerworld.com/en", "http://x.io/", "about:blank", "blob:https://makerworld.com/abc"] {
            XCTAssertTrue(SiteNavigationPolicy.allows(URL(string: ok)), ok)
        }
        for bad in ["bambulab://open", "bblp://model/1", "itms-apps://apps.apple.com/app/id1", "mailto:a@b.c", "tel:123",
                    "https://apps.apple.com/gb/app/bambu-handy/id1", "https://itunes.apple.com/app/x",
                    "https://play.google.com/store/apps/details?id=x"] {
            XCTAssertFalse(SiteNavigationPolicy.allows(URL(string: bad)), bad)
        }
    }

    // MARK: the Bambu Handy promo

    /// Loads `html` in a real web view carrying the suppression script, waits, and returns it.
    @MainActor private func web(_ html: String) async throws -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.addUserScript(SitePromoSuppression.userScript())
        let w = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: cfg)
        let waiter = LoadWaiter(); w.navigationDelegate = waiter
        w.loadHTMLString(html, baseURL: URL(string: "https://makerworld.com/"))
        await waiter.finished()
        try await Task.sleep(nanoseconds: 400_000_000)
        return w
    }

    /// Visibility of whatever a CSS selector picks. `visible(_:_:)` takes an id, and the element the rule acts on
    /// is not always the one the fixture gives an id to: a diverted control is the `<a>`, while the `<li>` around
    /// it is just the fixture's scaffolding.
    @MainActor private func shown(_ w: WKWebView, selector: String) async throws -> Bool {
        let js = "(function(){var e=document.querySelector('\(selector)');return !!e && e.getClientRects().length > 0;})()"
        return try await w.evaluateJavaScript(js) as? Bool ?? false
    }

    @MainActor private func visible(_ w: WKWebView, _ id: String) async throws -> Bool {
        let js = "(function(){var e=document.getElementById('\(id)');return !!e && e.getClientRects().length > 0;})()"
        return try await w.evaluateJavaScript(js) as? Bool ?? false
    }

    private let modal = """
    <div id="wrap" style="position:fixed;inset:0;z-index:99"><div style="position:absolute;inset:0;background:#0008"></div>
    <div id="promo" role="dialog" style="position:fixed;top:100px;left:20px;background:#fff">
    <h2>Get the full app experience</h2><p>Faster and with more features.</p><a href="bambulab://x">Open in Bambu Handy</a></div></div>
    """

    /// THE PREDICATE. The promo modal is hidden when it is there at load; the page behind it and everything else
    /// stays.
    /// MUTANT: hide by phrase alone (the model description below disappears), or never hide.
    @MainActor func testThePromoModalIsHiddenAndTheSiteIsNot() async throws {
        let w = try await web("""
        <body style="overflow:hidden"><header id="head" style="position:fixed;top:0">MakerWorld  Models  Sign in</header>
        <main id="desc"><h1>Gridfinity bin</h1><p>Works with the Bambu Handy app too, says the author. Print it in PLA.</p></main>
        <div id="cookie" style="position:fixed;bottom:0">We use cookies. <a href="/privacy">Privacy</a></div>
        \(modal)</body>
        """)
        let promoShown = try await visible(w, "promo"), wrapShown = try await visible(w, "wrap")
        XCTAssertFalse(promoShown); XCTAssertFalse(wrapShown, "the backdrop goes with it, or the page stays greyed out")
        let others = [try await visible(w, "head"), try await visible(w, "desc"), try await visible(w, "cookie")]
        XCTAssertEqual(others, [true, true, true], "only the promo is hidden")
        let locked = try await w.evaluateJavaScript("document.body.style.overflow") as? String
        XCTAssertEqual(locked, "", "the modal's scroll lock is released")
    }

    /// The modal is drawn by the site's own script AFTER load, which is the real case.
    /// MUTANT: remove the MutationObserver.
    @MainActor func testAPromoRenderedLaterIsHiddenToo() async throws {
        let w = try await web("<body><main id='desc'>Models</main></body>")
        _ = try await w.evaluateJavaScript("""
        setTimeout(function(){ var d=document.createElement('div'); d.id='late'; d.setAttribute('aria-modal','true');
        d.style.cssText='position:fixed;top:50px'; d.innerHTML='<h2>Get the full app experience</h2><b>Open in Bambu Handy</b>'; document.body.appendChild(d); }, 50); 1
        """)
        try await Task.sleep(nanoseconds: 700_000_000)
        let lateShown = try await visible(w, "late"), descShown = try await visible(w, "desc")
        XCTAssertFalse(lateShown); XCTAssertTrue(descShown)
    }

    /// A long overlay that merely mentions the phrase (a big fixed app shell) is not a promo.
    @MainActor func testAHugeFixedShellIsNotMistakenForThePromo() async throws {
        let filler = String(repeating: "Model card text. ", count: 80)
        let w = try await web("<body><div id='shell' style='position:fixed;inset:0'><p>Bambu Handy is mentioned once.</p>\(filler)</div></body>")
        let shellShown = try await visible(w, "shell")
        XCTAssertTrue(shellShown)
    }

    private let menuHTML = """
    <button id="dl" onclick="window.hits=(window.hits||[]).concat('dl')"><span>Download 3MF</span></button>
    <ul id="menu" style="position:fixed;top:80px"><li id="handy"><a href="bambulab://x"><span>Open in Bambu Handy</span></a></li>
    <li id="stl"><button id="stlbtn" onclick="window.hits=(window.hits||[]).concat('stl')">Download STL/CAD Files</button></li></ul>
    """

    private func text(_ w: WKWebView, _ id: String) async throws -> String {
        try await w.evaluateJavaScript("document.getElementById('\(id)').textContent.trim()") as? String ?? ""
    }

    /// LAYER 2: the dropdown's Handy ROW is DIVERTED and then, because a real download control is on screen beside
    /// it, HIDDEN -- it would otherwise be a second row reading exactly "Send to Make" and doing exactly the same
    /// thing. The user photographed that pair. Its sibling and the menu survive and still work. LAYER 3: the
    /// download buttons read in our words, and the two name the file kind so they are not twins.
    /// MUTANT: climb to the whole menu (the STL row vanishes), leave the row's wording alone, or drop `dedupe`.
    @MainActor func testTheHandyMenuRowGoesAndTheSiblingSurvivesRelabelledAndUsable() async throws {
        let w = try await web("<body>\(menuHTML)</body>")
        // The CONTROL is the `<a>`; the `<li>` is the fixture's own scaffolding and stays as an empty row. On the
        // real page the diverted control IS the menu row, so hiding it removes the row outright.
        let handyControl = try await shown(w, selector: "#handy a")
        let stl = try await visible(w, "stl"), menu = try await visible(w, "menu")
        XCTAssertFalse(handyControl, "a stand-in that duplicates a real control is hidden, not shown twice")
        XCTAssertTrue(stl); XCTAssertTrue(menu)
        let row = try await text(w, "handy"), primary = try await text(w, "dl"), secondary = try await text(w, "stlbtn")
        XCTAssertEqual(row, "Send to Make", "no mention of Bambu Handy stays in the page, visible or not")
        XCTAssertEqual(primary, "Send 3MF to Make"); XCTAssertEqual(secondary, "Send STL/CAD to Make")
        XCTAssertNotEqual(primary, secondary, "the two download rows must not read identically")
        _ = try await w.evaluateJavaScript("document.getElementById('stlbtn').click(); document.getElementById('dl').click(); 1")
        var hits = try await w.evaluateJavaScript("(window.hits||[]).join(',')") as? String
        XCTAssertEqual(hits, "stl,dl", "relabelling must not disturb the real buttons' behaviour")
        // Tapping the diverted row still starts the page's own download instead of opening the app.
        _ = try await w.evaluateJavaScript("window.hits=[]; document.querySelector('#handy a').click(); 1")
        hits = try await w.evaluateJavaScript("(window.hits||[]).join(',')") as? String
        XCTAssertEqual(hits, "dl", "the Handy row did the Send-to-Make action")
    }

    // MARK: MakerWorld's real markup (measured on the live page)

    /// WHAT THE LIVE PAGE ACTUALLY IS. Not one of MakerWorld's download controls is an `a` or a `button`, and none
    /// carries `role`, `tabindex` or an `onclick` ATTRIBUTE -- the whole page has zero elements matching
    /// `[onclick]`. The primary is a bare `<span class="primaryButton">` whose only handler is a React property.
    /// There is also a HIDDEN DUPLICATE of the split button at 0x0, FIRST in document order.
    private let makerworldHTML = """
    <div id="ghost" style="position:absolute;width:0;height:0;overflow:hidden">
      <div style="cursor:pointer"><span class="primaryButton"><span>Download STL/CAD Files</span></span></div>
    </div>
    <div id="split" style="cursor:pointer">
      <span id="primary" class="primaryButton"><div><span>Download STL/CAD Files</span></div></span>
      <div id="chev">v</div>
    </div>
    <div id="pop" style="position:absolute;top:120px">
      <div id="row3mf"><span>Download 3MF</span></div>
      <div id="rowhandy" style="cursor:pointer"><span>Open in Bambu Handy</span></div>
    </div>
    """

    /// A tap on MakerWorld's own primary download button REACHES THE PAGE. It used to be swallowed: nothing on that page
    /// matches `INTERACTIVE`, so the climb ran past the button and a diverted Handy affordance above it claimed the tap
    /// -- `preventDefault` fired, the page's handler never ran, and the user saw a button that did nothing.
    /// MUTANT: remove the button-shaped stop from `controlUnder` (the climb runs on and the tap is swallowed).
    @MainActor func testATapOnMakerWorldsOwnPrimaryButtonReachesThePage() async throws {
        let w = try await web("<body>\(makerworldHTML)</body>")
        _ = try await w.evaluateJavaScript("""
        window.hits=[];
        ['primary','row3mf'].forEach(function(id){
          document.getElementById(id).addEventListener('click', function(){ window.hits.push(id); });
        });
        1
        """)
        _ = try await w.evaluateJavaScript("document.getElementById('primary').click(); 1")
        let hits = try await w.evaluateJavaScript("window.hits.join(',')") as? String
        XCTAssertEqual(hits, "primary", "the page's own download handler must run")
    }

    /// The hidden duplicate must never be the thing we click. `send()` picked the first `[data-pp-send]` in document
    /// order, which on the live page is the 0x0 copy, so a diverted tap clicked nothing and said nothing.
    /// MUTANT: drop the visibility filter in `pick`.
    @MainActor func testTheHiddenDuplicateIsNeverTheControlWeClick() async throws {
        let w = try await web("<body>\(makerworldHTML)</body>")
        _ = try await w.evaluateJavaScript("""
        window.hits=[];
        document.querySelectorAll('[data-pp-send]').forEach(function(e,i){
          e.addEventListener('click', function(){ window.hits.push(e.getClientRects().length ? 'visible' : 'hidden'); });
        });
        window.__ppPromo.send();
        1
        """)
        let hits = try await w.evaluateJavaScript("window.hits.join(',')") as? String
        XCTAssertEqual(hits, "visible", "the 0x0 copy comes first in the document and must be skipped")
    }

    /// A REAL DIALOG IS NOT THE PROMO. An overlay that holds a Handy row AND the customer's actual download buttons
    /// is the page's own dialog; hiding it wholesale is a tap that opens nothing, with nothing said. Only the promo's
    /// own headline, or an overlay with nothing in it but the app pitch, is hidden.
    /// MUTANT: go back to "any overlay containing one Handy control is the promo".
    @MainActor func testAnOverlayWithRealDownloadsIsNotTreatedAsThePromo() async throws {
        let w = try await web("""
        <body><div id="dialog" role="dialog" style="position:fixed;top:40px;left:10px;background:#fff">
        <p>Choose a file. You can also open this model in the Bambu Handy app if you prefer that.</p>
        <button id="d3mf" onclick="window.hits='3mf'">Download 3MF</button>
        <a id="hrow" href="bambulab://x">Open in Bambu Handy</a></div></body>
        """)
        let dialogShown = try await visible(w, "dialog"), downloadShown = try await visible(w, "d3mf")
        let handyRow = try await text(w, "hrow")
        XCTAssertTrue(dialogShown, "the customer's own dialog stays")
        XCTAssertTrue(downloadShown, "and so do the downloads in it")
        XCTAssertEqual(handyRow, SitePromoSuppression.sendLabel, "the Handy row alone is dealt with")
    }

    /// And the promo itself, named by its headline, still goes.
    /// MUTANT: require a real download control to be absent before hiding (the promo would survive).
    @MainActor func testThePromoModalNamedByItsHeadlineStillGoes() async throws {
        let w = try await web("<body><main id=\"m\">Models</main>\(modal)</body>")
        let promoShown = try await visible(w, "promo"), pageShown = try await visible(w, "m")
        XCTAssertFalse(promoShown, "the headline is enough on its own")
        XCTAssertTrue(pageShown)
    }

    /// The same menu drawn later by the site's own script.
    @MainActor func testALateRenderedMenuIsHandledToo() async throws {
        let w = try await web("<body><main>Models</main></body>")
        let html = menuHTML.replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "'", with: "\\'")
        _ = try await w.evaluateJavaScript("setTimeout(function(){var d=document.createElement('div');d.innerHTML='\(html)';document.body.appendChild(d);},50);1")
        try await Task.sleep(nanoseconds: 700_000_000)
        let handyControl = try await shown(w, selector: "#handy a"), stl = try await visible(w, "stl")
        let row = try await text(w, "handy")
        XCTAssertFalse(handyControl, "the duplicate stand-in is hidden here too")
        XCTAssertEqual(row, "Send to Make"); XCTAssertTrue(stl)
        let primary = try await text(w, "dl")
        XCTAssertEqual(primary, "Send 3MF to Make")
    }

    /// LAYER 3 MUST DEGRADE SILENTLY. A button the relabel does not recognise keeps its own words, stays visible,
    /// and still works; the import never depended on the label (it happens in the native download delegate, which
    /// `testADownloadedModelReachesTheHubWithItsAttribution` and `testAStepFileGoesStraightToTheHub` pin).
    /// MUTANT: hide or disable unmatched buttons, or rewrite every button.
    @MainActor func testAButtonTheRelabelDoesNotRecogniseIsLeftAloneAndStillWorks() async throws {
        let w = try await web("""
        <body><button id="odd" onclick="window.hits='odd'">Grab the file</button>
        <button id="other">Download</button></body>
        """)
        let oddText = try await text(w, "odd"), otherText = try await text(w, "other")
        XCTAssertEqual(oddText, "Grab the file"); XCTAssertEqual(otherText, "Download")
        let oddShown = try await visible(w, "odd")
        XCTAssertTrue(oddShown)
        _ = try await w.evaluateJavaScript("document.getElementById('odd').click(); 1")
        let hit = try await w.evaluateJavaScript("window.hits") as? String
        XCTAssertEqual(hit, "odd")
    }

    /// Receives the page's "I found nothing to download" message.
    private final class MessageSink: NSObject, WKScriptMessageHandler {
        var got: [String] = []
        func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) { got.append("\(m.body)") }
    }

    /// THE UNRESOLVABLE CASE. A Handy row on a page with no download control anywhere: the tap must SAY so (a message
    /// reaches the native side, which shows `SiteDivert.notFoundSentence`), never do nothing.
    /// MUTANT: drop the `postMessage`, or let `send()` throw.
    @MainActor func testADivertedTapWithNothingToDownloadSaysSo() async throws {
        let cfg = WKWebViewConfiguration()
        let sink = MessageSink()
        cfg.userContentController.add(sink, name: SitePromoSuppression.messageName)
        cfg.userContentController.addUserScript(SitePromoSuppression.userScript())
        let w = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: cfg)
        let waiter = LoadWaiter(); w.navigationDelegate = waiter
        w.loadHTMLString("<body><ul><li id='handy'><a href='bambulab://x'>Open in Bambu Handy</a></li></ul><button id='b'>Share</button></body>",
                         baseURL: URL(string: "https://makerworld.com/"))
        await waiter.finished()
        try await Task.sleep(nanoseconds: 400_000_000)
        _ = try await w.evaluateJavaScript("document.querySelector('#handy a').click(); 1")
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(sink.got, ["notfound"])
        let said = SiteDivert.notFoundSentence(site: .makerworld)
        XCTAssertTrue(said.contains("Download button") && said.contains("MakerWorld") && !said.lowercased().contains("handy"), said)
    }

    /// A Handy control we CANNOT relabel is HIDDEN, never left with their wording, but ONLY when the control really is
    /// the Handy button: a link with no words whose address is a Handy target. A link to anything else keeps its
    /// thumbnail, and a bare alt on a non-control is left alone. What the rule leaves, the tripwire reports.
    /// MUTANT: hide any textless link whose label names the app, or strip alts from non-controls.
    @MainActor func testOnlyARealHandyLinkIsHiddenAndAThumbnailLinkIsKept() async throws {
        let w = try await web("""
        <body>
        <a id="icon" href="bambulab://open"><img alt="Bambu Handy logo" src="data:,"></a>
        <a id="thumb" href="/en/models/5-pencil-holder" style="display:block;width:60px;height:60px"><img id="im" alt="Bambu Handy promo" width="50" height="50" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"></a>
        <img id="pic" alt="Bambu Handy promo" src="data:,">
        <button id="odd" onclick="window.hits='odd'">Grab the file</button>
        </body>
        """)
        let icon = try await visible(w, "icon")
        XCTAssertFalse(icon, "a link whose ADDRESS opens the app, with no words to relabel, is hidden")
        let thumb = try await visible(w, "thumb")
        XCTAssertTrue(thumb, "a model's thumbnail link is not the Handy button just because its alt names the app")
        let href = try await w.evaluateJavaScript("document.getElementById('thumb').getAttribute('href')") as? String
        XCTAssertEqual(href, "/en/models/5-pencil-holder")
        let alt = try await w.evaluateJavaScript("document.getElementById('pic').getAttribute('alt')") as? String
        XCTAssertEqual(alt, "Bambu Handy promo", "a bare alt on a non-control is left alone")
        let r = try await report(w)
        XCTAssertGreaterThanOrEqual(r.missed, 1, "what the rule leaves visible is REPORTED: \(r)")
        let oddText = try await text(w, "odd")
        XCTAssertEqual(oddText, "Grab the file")
    }

    /// WHOLE WORDS. Model titles that merely begin like the app's name are strangers' content: untouched, not reported,
    /// and tapping one reaches the model, not a download.
    /// MUTANT: go back to substring matching on squeezed text ("handyapple" contains "handyapp").
    @MainActor func testModelTitlesThatLookLikeTheAppNameAreNotRewrittenOrDiverted() async throws {
        let titles = ["Handy Apple Pencil Holder", "Handy Appliance Stand", "Bambu Apparel hanger", "Bambu Lab Appliance"]
        let links = titles.enumerated().map { "<a id=\"t\($0.offset)\" href=\"/en/models/\($0.offset)-x\" onclick=\"window.hits='t\($0.offset)';return false\">\($0.element)</a>" }.joined()
        let w = try await web("<body>\(links)<button id=\"dl\" onclick=\"window.hits='dl'\">Download 3MF</button></body>")
        for (i, title) in titles.enumerated() {
            let t = try await text(w, "t\(i)")
            XCTAssertEqual(t, title)
        }
        _ = try await w.evaluateJavaScript("document.getElementById('t0').click(); 1")
        let hits = try await w.evaluateJavaScript("window.hits") as? String
        XCTAssertEqual(hits, "t0", "the tap opened the model")
        let r = try await report(w)
        XCTAssertEqual(r, PromoReport(handled: 0, missed: 0, samples: []), "\(r)")
    }

    /// A bare call to action that is NOT a control is left alone (it could be anyone's text) but REPORTED, so a Handy
    /// row built in a way the rule cannot see is loud, not silent.
    /// MUTANT: drop `ctaText` from the tripwire.
    @MainActor func testABareCallToActionTheRuleCannotActOnIsReported() async throws {
        let w = try await web("<body><p id=\"x\">Open in Bambu Handy</p></body>")
        let t = try await text(w, "x")
        XCTAssertEqual(t, "Open in Bambu Handy")
        let r = try await report(w)
        XCTAssertEqual(r.missed, 1, "\(r)")
    }

    /// A comment inside a dialog is not a promo modal: only a container holding the headline or an app-opening control
    /// is hidden.
    /// MUTANT: hide any short fixed container whose text names the app.
    @MainActor func testACommentDialogIsNotHiddenButThePromoModalIs() async throws {
        let w = try await web("""
        <body><div id="dlg" role="dialog" style="position:fixed;top:10px"><p>Comment by sam: I use Bambu Handy every day and it works really well with my printer.</p></div>
        \(modal)</body>
        """)
        let dlg = try await visible(w, "dlg"), promo = try await visible(w, "promo")
        XCTAssertTrue(dlg); XCTAssertFalse(promo)
    }

    /// The single rule the native layer uses for "this opens Bambu Handy".
    /// MUTANT: treat every App Store page as Handy, or no deep link as Handy.
    func testHandyLinksAreDivertedAndOtherLeavingLinksAreOnlyRefused() {
        typealias P = SiteNavigationPolicy
        for h in ["bambulab://open?model=1", "bblp://x", "BambuHandy://x", "https://apps.apple.com/gb/app/bambu-handy/id1"] {
            XCTAssertEqual(P.decide(URL(string: h)), .divertToMake, h)
        }
        for c in ["itms-apps://x", "mailto:a@b.c", "https://apps.apple.com/gb/app/some-game/id9", "https://play.google.com/store/apps/x"] {
            XCTAssertEqual(P.decide(URL(string: c)), .cancel, c)
        }
        XCTAssertEqual(P.decide(URL(string: "https://makerworld.com/en/models/1")), .allow)
        XCTAssertEqual(P.decide(nil), .allow)
    }

    // MARK: the Handy rule matches intent and structure

    @MainActor private func report(_ w: WKWebView) async throws -> PromoReport {
        let raw = try await w.evaluateJavaScript(SitePromoSuppression.reportJS)
        return try XCTUnwrap(PromoReport.parse(raw), "the page's script should answer")
    }

    /// CASING AND PUNCTUATION do not matter, and neither does the control being split across elements or being a div
    /// with no link in it at all.
    /// MUTANT: compare the page's text without `squeeze` (exact lower-case phrases, the old rule).
    @MainActor func testAHandyControlWithDifferentCasingAndPunctuationIsCaught() async throws {
        let w = try await web("""
        <body><a id="a" href="/x"><span>OPEN IN BAMBU-HANDY</span></a>
        <div id="b" role="button">bAmBu    hAnDy</div>
        <button id="c">Open in <b>Bambu</b> <b>H&aacute;ndy</b></button>
        <button id="dl" onclick="window.hits='dl'">Download 3MF</button></body>
        """)
        for id in ["a", "b", "c"] {
            let t = try await text(w, id)
            XCTAssertEqual(t, SitePromoSuppression.sendLabel, id)
        }
        let r = try await report(w)
        XCTAssertEqual(r.missed, 0, "\(r.samples)")
        XCTAssertGreaterThanOrEqual(r.handled, 3)
    }

    /// REWORDED TEXT: the words change, the target does not (or the words are a different way of saying it).
    /// MUTANT: drop the address check (`hasHandyURL`) or the "handyapp"/"bambuapp" phrases.
    @MainActor func testARewordedHandyControlIsCaught() async throws {
        let w = try await web("""
        <body><a id="r" href="bambulab://open?x=1">Continue on your phone</a>
        <a id="s" href="https://apps.apple.com/gb/app/bambu-handy/id1"><img alt="" src="data:,"></a>
        <a id="t" href="https://bambulab.com/en/handy/download">Get it</a>
        <a id="u" href="/x">Get the Handy app</a>
        <button id="v">Try the Bambu app</button></body>
        """)
        let relabelled = [try await text(w, "r"), try await text(w, "t"), try await text(w, "u"), try await text(w, "v")]
        XCTAssertEqual(relabelled, Array(repeating: SitePromoSuppression.sendLabel, count: 4))
        let storeBadge = try await visible(w, "s")
        XCTAssertFalse(storeBadge, "a store link with no words is hidden")
        let r = try await report(w)
        XCTAssertEqual(r.missed, 0, "\(r.samples)")
    }

    /// A control drawn a moment ago, before any scan, is still diverted by the tap rule.
    /// MUTANT: remove the document-level click listener.
    @MainActor func testATapOnAControlTheScanHasNotSeenYetIsDiverted() async throws {
        let w = try await web("<body><main>Models</main></body>")
        let hits = try await w.evaluateJavaScript("""
        (function(){ var d=document.createElement('div');
          d.innerHTML='<button id="n">Bambu Handy</button><button id="m">Download 3MF</button>';
          document.body.appendChild(d);
          document.getElementById('n').onclick=function(){window.hits='handy'};
          document.getElementById('m').onclick=function(){window.hits='dl'};
          document.getElementById('n').click(); return window.hits; })()
        """) as? String
        XCTAssertEqual(hits, "dl", "the site's own handler never ran; the download did")
    }

    /// A link or button that has nothing to do with Handy is not touched, and the tripwire does not cry wolf.
    /// MUTANT: match on "handy" or "bambu" alone.
    @MainActor func testUnrelatedLinksAreLeftAloneAndNotReported() async throws {
        let w = try await web("""
        <body><a id="a" href="/en/models/12-handy-hook">Handy hook for nightlight</a>
        <a id="b" href="https://bambulab.com/en/store">Bambu Lab store</a>
        <a id="c" href="https://wiki.bambulab.com/en/a1">Bambu Lab A1 wiki</a>
        <a id="d" href="/en/models/9-phone-stand">Phone stand for a desk</a>
        <button id="e" onclick="window.hits='e'">Download</button>
        <p id="f">I printed this on my A1 and it was really handy for the bench.</p></body>
        """)
        let texts = [try await text(w, "a"), try await text(w, "b"), try await text(w, "c"), try await text(w, "d"),
                     try await text(w, "e"), try await text(w, "f")]
        XCTAssertEqual(texts, ["Handy hook for nightlight", "Bambu Lab store", "Bambu Lab A1 wiki", "Phone stand for a desk",
                               "Download", "I printed this on my A1 and it was really handy for the bench."])
        let hrefs = try await w.evaluateJavaScript("['a','b','c'].map(function(i){return document.getElementById(i).getAttribute('href')}).join(',')") as? String
        XCTAssertEqual(hrefs, "/en/models/12-handy-hook,https://bambulab.com/en/store,https://wiki.bambulab.com/en/a1")
        let r = try await report(w)
        XCTAssertEqual(r, PromoReport(handled: 0, missed: 0, samples: []))
    }

    /// USER CONTENT IS NEVER REWRITTEN. A comment or description that names the app is the author's own words on a
    /// page we only display: left exactly as written, not reported by the tripwire, and a tap on it is not taken.
    /// The shapes that look like controls and are not: a plain paragraph, a div with tabindex="-1" (focus by script
    /// only), and a comment or span inside a cursor:pointer wrapper (the cursor is inherited).
    /// A div that says it is tappable itself (role=button) IS a control.
    /// MUTANT: widen `controlOf` (treat tabindex=-1 or a pointer cursor as a control).
    @MainActor func testUserCommentsAreLeftUntouchedInEveryShapeThatLooksLikeAControl() async throws {
        let w = try await web("""
        <body><div class="comments"><p id="c1">Bambu Handy is great</p>
        <div id="c2" tabindex="-1">Bambu Handy is great</div>
        <div style="cursor:pointer"><p id="c3">Bambu Handy is great</p></div>
        <div style="cursor:pointer"><span id="c4">Bambu Handy is great</span></div>
        <div><span id="c5">I use the Handy app daily</span> <a id="reply" href="/reply">Reply</a></div></div>
        <div id="row" role="button">Open in Bambu Handy</div>
        <div style="cursor:pointer"><span class="primaryButton"><span id="live">Open in Bambu Handy</span></span></div>
        <div style="cursor:pointer"><span id="cta">Get the Handy app</span></div>
        <button id="dl" onclick="window.hits='dl'">Download 3MF</button></body>
        """)
        // MakerWorld's real Handy menu row is a role-less pointer-cursor div with a button-class span (measured live).
        let live = try await text(w, "live"), cta = try await text(w, "cta")
        XCTAssertEqual(live, SitePromoSuppression.sendLabel); XCTAssertEqual(cta, SitePromoSuppression.sendLabel)
        for id in ["c1", "c2", "c3", "c4"] {
            let t = try await text(w, id)
            XCTAssertEqual(t, "Bambu Handy is great", id)
        }
        let c5 = try await text(w, "c5"), reply = try await text(w, "reply")
        XCTAssertEqual(c5, "I use the Handy app daily"); XCTAssertEqual(reply, "Reply")
        let rowText = try await text(w, "row")
        XCTAssertEqual(rowText, SitePromoSuppression.sendLabel, "a div that says it is a button is a control")
        let r = try await report(w)
        XCTAssertEqual(r, PromoReport(handled: 3, missed: 0, samples: []), "the comments are neither touched nor reported: \(r)")
        for id in ["c1", "c2", "c3", "c4"] {
            _ = try await w.evaluateJavaScript("window.hits=''; var e=document.getElementById('\(id)'); e.onclick=function(){window.hits='comment'}; e.click(); 1")
            let hits = try await w.evaluateJavaScript("window.hits") as? String
            XCTAssertEqual(hits, "comment", "a tap on \(id) is left to the page")
        }
    }

    /// OUR WORDS are the ones the user agreed, and the ordinary download buttons carry them too.
    /// MUTANT: change either label.
    func testTheReplacementWordsAreOwnersAgreedWording() {
        XCTAssertEqual(SitePromoSuppression.sendLabel, "Send to Make")
        XCTAssertEqual(SitePromoSuppression.sendStlLabel, "Send STL/CAD to Make")
    }

    /// FAILING TO MATCH IS DETECTABLE. A Handy affordance worded in a way the rule does not know is left on screen
    /// and REPORTED by the tripwire, with a sample, instead of being silently missed.
    /// MUTANT: make `audit` return nothing.
    @MainActor func testSomethingTheRuleMissesIsReportedNotSilent() async throws {
        let w = try await web("""
        <body><button id="odd">Handy by Bambu Lab</button><a id="deep" href="someotherapp://open">Open</a>
        <img id="pic" alt="Handy app badge" src="data:,"></body>
        """)
        let oddText = try await text(w, "odd")
        XCTAssertEqual(oddText, "Handy by Bambu Lab", "the rule did not know this wording")
        let r = try await report(w)
        XCTAssertGreaterThanOrEqual(r.missed, 2, "\(r)")
        XCTAssertTrue(r.samples.contains { $0.contains("Handy by Bambu Lab") } || r.samples.contains { $0.contains("someotherapp") }, "\(r.samples)")
        let health = PromoHealth.from(report: r)
        XCTAssertTrue(health.needsAttention)
        let said = try XCTUnwrap(health.warning)
        XCTAssertFalse(said.lowercased().contains("clean"))
    }

    /// The report reaches the app on its own as the page changes, not only when asked.
    /// MUTANT: remove `post()` from the debounced pass.
    @MainActor func testTheReportIsPostedWhenTheSiteDrawsSomethingLate() async throws {
        let cfg = WKWebViewConfiguration()
        let sink = MessageSink()
        cfg.userContentController.add(sink, name: SitePromoSuppression.reportMessageName)
        cfg.userContentController.addUserScript(SitePromoSuppression.userScript())
        let w = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: cfg)
        let waiter = LoadWaiter(); w.navigationDelegate = waiter
        w.loadHTMLString("<body><main>Models</main></body>", baseURL: URL(string: "https://makerworld.com/"))
        await waiter.finished()
        _ = try await w.evaluateJavaScript("setTimeout(function(){var b=document.createElement('button');b.textContent='Handy by Bambu Lab';document.body.appendChild(b);},50);1")
        try await Task.sleep(nanoseconds: 900_000_000)
        XCTAssertTrue(sink.got.contains { $0.contains("missed = 1") }, "\(sink.got)")
    }

    /// A page where the script is not running answers nothing, and nothing is read as the check not having run, never
    /// as all-clear.
    /// MUTANT: map a nil report to `.reported(handled: 0, missed: 0, ...)`.
    @MainActor func testNoAnswerFromThePageIsTheCheckNotRunning() async throws {
        let cfg = WKWebViewConfiguration()      // no user script at all
        let w = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: cfg)
        let waiter = LoadWaiter(); w.navigationDelegate = waiter
        w.loadHTMLString("<body><button>Bambu Handy</button></body>", baseURL: URL(string: "https://makerworld.com/"))
        await waiter.finished()
        let raw = try await w.evaluateJavaScript(SitePromoSuppression.reportJS)
        XCTAssertNil(PromoReport.parse(raw))
        XCTAssertEqual(PromoHealth.from(report: PromoReport.parse(raw)), .scriptSilent)
        XCTAssertNotNil(PromoHealth.scriptSilent.warning)
        XCTAssertNil(PromoReport.parse(["handled": "x"]), "a malformed answer is not a report")
    }

    /// The model logs and counts a sighting once, ignores Printables (no promo there), and never produces a warning
    /// for a page that reported nothing missed.
    /// MUTANT: skip `promoStore.record`, or judge Printables too.
    @MainActor func testTheModelCountsASightingOnceAndOnlyForMakerWorld() {
        let d = UserDefaults(suiteName: "pp-promo-\(UUID().uuidString)")!
        let store = PromoHealthStore(defaults: d)
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { nil }, promoStore: store)
        let bad = PromoReport(handled: 1, missed: 1, samples: ["<button> text Handy by Bambu Lab"])
        model.promoReport(bad); model.promoReport(bad)
        model.promoReport(PromoReport(handled: 5, missed: 1, samples: bad.samples))   // same sighting, more handled
        XCTAssertEqual(store.snapshot.uncaughtSightings, 1, "keyed on what was missed, not on how much was handled")
        XCTAssertNotNil(model.promo.warning)
        model.promoReport(nil)
        XCTAssertEqual(store.snapshot.checksThatDidNotRun, 1)
        model.promoReport(PromoReport(handled: 2, missed: 0, samples: []))
        XCTAssertNil(model.promo.warning)
        let pr = SiteBrowserModel(site: .printables, hubProvider: { nil }, promoStore: store)
        pr.promoReport(nil)
        XCTAssertEqual(pr.promo, .notChecked); XCTAssertEqual(store.snapshot.checksThatDidNotRun, 1)
    }

    /// The native rule shares the target logic: Bambu Lab's own Handy page and smart links, not model slugs.
    /// MUTANT: treat every bambulab.com path as Handy, or ignore the host.
    func testNativeRuleRecognisesHandyByTarget() {
        typealias P = SiteNavigationPolicy
        for h in ["https://bambulab.com/en/handy", "https://wiki.bambulab.com/en/bambu-handy/setup",
                  "https://bambulab.onelink.me/abcd?pid=x", "https://apps.apple.com/gb/app/handy-by-bambu/id9"] {
            XCTAssertEqual(P.decide(URL(string: h)), .divertToMake, h)
        }
        for k in ["https://makerworld.com/en/models/1-handy-hook", "https://bambulab.com/en/store", "https://wiki.bambulab.com/en/a1"] {
            XCTAssertEqual(P.decide(URL(string: k)), .allow, k)
        }
    }

    // MARK: sign-in popups

    /// The popup must share the opener's website data, or a sign-in finished in it does nothing for the browser.
    /// MUTANT: build the popup with a fresh configuration.
    @MainActor func testThePopupSharesTheOpenersWebsiteData() {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        var closed = false
        let popup = SitePopup(configuration: cfg) { closed = true }
        XCTAssertTrue(popup.web.configuration.websiteDataStore === cfg.websiteDataStore)
        XCTAssertTrue(popup.web.uiDelegate === popup, "webViewDidClose must reach us")
        popup.webViewDidClose(popup.web)
        XCTAssertTrue(closed, "window.close() from the provider dismisses the popup")
    }

    // MARK: a site switched off on the hub

    private func overview(_ ids: [String]) -> SitesOverview {
        SitesOverview(sites: ids.map { SiteInfo(site: $0, title: $0, native: true, whyNot: nil, signedIn: nil, webUrl: nil) },
                      myPrinters: [], myFilaments: [])
    }

    /// A site the hub does not list (switched off with `model_sites_off`) is not offered; a hub that has not answered shows all
    /// four. MUTATION: return `standard` from `visible(in:)`, or drop the empty check -> red.
    @MainActor func testASiteTheHubDoesNotListIsNotShown() {
        XCTAssertEqual(ModelSite.visible(in: nil), ModelSite.standard)
        XCTAssertEqual(ModelSite.visible(in: overview([])), ModelSite.standard)
        XCTAssertEqual(ModelSite.visible(in: overview(["thingiverse", "printables"])), [.printables, .thingiverse])
        XCTAssertEqual(MakeHomeModel.sites(in: overview(["thingiverse", "printables"])), [.printables, .thingiverse])
    }

    /// MakerWorld and Printables are asked only by something the person does. MUTATION: add either to `prefetched` -> red.
    func testMakerWorldAndPrintablesAreNeverPrefetched() {
        XCTAssertEqual(ModelSite.prefetched, [.thingiverse, .myminifactory])
    }
}

/// Resolves when a web view finishes (or fails) its first load.
@MainActor
private final class LoadWaiter: NSObject, WKNavigationDelegate {
    private var cont: CheckedContinuation<Void, Never>?
    func finished() async { await withCheckedContinuation { cont = $0 } }
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { cont?.resume(); cont = nil }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { cont?.resume(); cont = nil }

    /// The "Browse online models" row must name every site it opens. MUTATION: drop one site from the blurb.
    func testTheOnlineModelsRowNamesEverySite() {
        for site in ModelSite.standard { XCTAssertTrue(OnlineModelsCopy.blurb.contains(site.title), site.title) }
        XCTAssertLessThan(OnlineModelsCopy.blurb.count, 90, "short enough for two lines")
    }


}

/// THE CONNECTIONS LIST and the sign-in addresses.
final class ConnectionsTests: XCTestCase {
    private func answer(_ status: Int, _ body: String, _ type: String = "application/json") -> SiteClientAnswer {
        SiteClientAnswer(status: status, body: Data(body.utf8), contentType: type)
    }

    /// MakerWorld's old sign-in address was MakerWorld's own "404" (measured). MUTATION: put `makerworld.com/en/sign-in` back.
    func testMakerWorldSignInIsTheBambuLabAccountPageWithAReturnTicket() {
        let u = ModelSite.makerworld.signInURL
        XCTAssertEqual(u.host, "bambulab.com")
        XCTAssertEqual(u.path, "/en/sign-in")
        XCTAssertTrue(u.absoluteString.contains("ticket=1&to=https%3A%2F%2Fmakerworld.com%2Fapi%2Fsign-in%2Fticket"))
        XCTAssertTrue(ModelSite.makerworld.ownsRecord(named: "bambulab.com"), "the sign-in host is one the browser keeps the session for")
        XCTAssertEqual(ModelSite.printables.signInURL.absoluteString, "https://www.printables.com/", "its /login is only a return address")
    }

    /// "Signed in" needs an answer that proves an account. MUTATION: make `classify` return `.signedIn` for any 2xx.
    func testStatusIsMeasuredNeverGuessed() {
        XCTAssertEqual(ConnectionsModel.classify(.makerworld, answer(200, #"{"list":[]}"#)), .signedIn)
        XCTAssertEqual(ConnectionsModel.classify(.makerworld, answer(401, "")), .notSignedIn)
        XCTAssertEqual(ConnectionsModel.classify(.makerworld, answer(403, "<html>", "text/html")), .notSignedIn)
        XCTAssertEqual(ConnectionsModel.classify(.makerworld, answer(200, "<html>check</html>", "text/html")), .notSignedIn)
        XCTAssertEqual(ConnectionsModel.classify(.makerworld, answer(503, "")), .couldntCheck)
        XCTAssertEqual(ConnectionsModel.classify(.printables, answer(401, "user_is_not_authenticated", "text/plain")), .notSignedIn)
        XCTAssertEqual(ConnectionsModel.classify(.printables, answer(200, #"{"data":{"me":null}}"#)), .notSignedIn)
        XCTAssertEqual(ConnectionsModel.classify(.printables, answer(200, #"{"data":{"me":{"id":"42"}}}"#)), .signedIn)
        XCTAssertEqual(ConnectionsModel.classify(.printables, answer(200, #"{"data":{}}"#)), .couldntCheck)
        XCTAssertNil(ConnectionsModel.probe(for: .thingiverse))
        XCTAssertNotNil(ConnectionsModel.probe(for: .makerworld))
    }

    private final class Throwing: SiteClientFetching {
        func fetch(_ request: SiteClientFetch) async throws -> SiteClientAnswer { throw SiteFetchError.couldNotLoad("offline") }
    }

    /// A network failure is "Couldn't check", never "Not signed in" and never "Signed in".
    @MainActor func testANetworkFailureIsCouldntCheck() async {
        let m = ConnectionsModel(session: SiteSession(hubProvider: { nil }, fetcher: Throwing(), defaults: UserDefaults(suiteName: "ct-1")!))
        await m.check(.makerworld)
        XCTAssertEqual(m.status[.makerworld], .couldntCheck)
        await m.check(.thingiverse)
        XCTAssertEqual(m.status[.thingiverse], .noCheck)
    }

    /// A lapsed MakerWorld sign-in says downloads will fail, and that the assistant uses the Mac's sign-in.
    @MainActor func testALapsedMakerWorldSignInIsWarnedAbout() async {
        let d = UserDefaults(suiteName: "ct-2")!
        d.set(true, forKey: "siteSessionWorked.makerworld")
        let f = MockSiteSessionFetcher(); f.answers = [answer(401, "")]
        let m = ConnectionsModel(session: SiteSession(hubProvider: { nil }, fetcher: f, defaults: d))
        await m.check(.makerworld)
        let note = m.note(for: .makerworld) ?? ""
        XCTAssertTrue(note.contains("lapsed"), note)
        XCTAssertTrue(note.contains("Downloads"), note)
        XCTAssertTrue(note.contains("Mac app"), note)
    }
}
