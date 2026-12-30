import XCTest
import UIKit
@testable import PrinterPilot

/// The picker's data: the catalogue kept on the phone, and a picture of every shape drawn here from the Mac's light meshes.
@MainActor
final class ShapeLibraryTests: XCTestCase {
    private var dir: URL!

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("shape-library-\(UUID().uuidString)")
        StubURLProtocol.reset()
    }
    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    private let tinyImage: @MainActor (Data) -> UIImage? = { _ in
        UIGraphicsImageRenderer(size: CGSize(width: 4, height: 4)).image { c in UIColor.red.setFill(); c.fill(CGRect(x: 0, y: 0, width: 4, height: 4)) }
    }

    private func library(_ hub: HubAPI?, render: (@MainActor (Data) -> UIImage?)? = nil) -> ShapeLibrary {
        ShapeLibrary(hub: { hub }, directory: dir, render: render ?? tinyImage, pause: { _ in })
    }

    private func http() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private func b64(_ id: String) -> String {
        let spec = MockShapes.catalogue().spec(id)!
        return try! MockShapes.mesh(kind: id, params: ShapeDraft(spec: spec).params).base64EncodedString()
    }

    // MARK: The happy path

    func testItLoadsTheCatalogueAndDrawsAPictureForEveryShape() async throws {
        let lib = library(MockHub())
        await lib.load()
        XCTAssertEqual(lib.phase, .ready)
        XCTAssertEqual(lib.catalogue?.shapes.count, 4)
        XCTAssertEqual(lib.picturesPending, 0)
        for s in try XCTUnwrap(lib.catalogue).shapes { XCTAssertNotNil(lib.image(for: s.id), s.id) }
        XCTAssertTrue(lib.pictureFailures.isEmpty)
    }

    /// MUTATION: skip the disk cache and the picker is empty until the Mac answers, every single time.
    func testTheSecondOpeningNeedsNoMacAtAll() async throws {
        let first = library(MockHub())
        await first.load()
        let again = library(nil)                                         // no connection
        await again.load()
        XCTAssertEqual(again.catalogue?.shapes.count, 4, "the catalogue was kept")
        XCTAssertEqual(again.phase, .ready, "and the picker is not told it is broken")
        XCTAssertNotNil(again.image(for: "box"), "and so are the pictures")
    }

    func testWithNoMacAndNothingKeptItSaysSo() async {
        let lib = library(nil)
        await lib.load()
        XCTAssertEqual(lib.phase, .failed("Connect your Mac first."))
        XCTAssertNil(lib.catalogue)
    }

    func testAChangedCatalogueThrowsOutPicturesDrawnForTheOldOne() async throws {
        let stale = dir.appendingPathComponent("old-version", isDirectory: true)
        try FileManager.default.createDirectory(at: stale, withIntermediateDirectories: true)
        try Data([1]).write(to: stale.appendingPathComponent("box.png"))
        let lib = library(MockHub())
        await lib.load()
        XCTAssertFalse(FileManager.default.fileExists(atPath: stale.path), "pictures for a catalogue that has gone are not trusted")
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir.appendingPathComponent("mock-0001/box.png").path))
    }

    // MARK: When the Mac cannot help

    func testAMacWithoutAShapeLibraryIsAnUpdateToMakeNotAnError() async {
        StubURLProtocol.handler = { _, _ in .init(404, "{}") }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(lib.phase, .outOfDate)
    }

    func testAnyOtherFailureCarriesTheHubsWords() async {
        StubURLProtocol.handler = { _, _ in .init(500, #"{"reason":"The design engine crashed."}"#) }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(lib.phase, .failed("The design engine crashed."))
    }

    func testAKeptCatalogueIsNotThrownAwayBecauseTheMacSaidNo() async throws {
        await library(MockHub()).load()
        StubURLProtocol.handler = { _, _ in .init(500, #"{"reason":"The design engine crashed."}"#) }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(lib.phase, .ready, "a customer with a working copy keeps working")
        XCTAssertEqual(lib.catalogue?.shapes.count, 4)
    }

    // MARK: Pictures arrive in pieces

    private func serve(thumbnails: @escaping (_ call: Int, _ ids: [String]) -> (Int, String)) {
        var call = 0
        StubURLProtocol.handler = { req, _ in
            if req.url?.path == "/v1/cad/shapes" { return .init(200, MockShapes.catalogueJSON) }
            call += 1
            let ids = (URLComponents(url: req.url!, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "ids" }?.value ?? "")
                .split(separator: ",").map(String.init)
            let (status, body) = thumbnails(call, ids)
            return .init(status, body)
        }
    }

    func testItKeepsAskingWhileTheMacIsStillDrawingAndStopsWhenItIsDone() async throws {
        var asked: [[String]] = []
        let box = b64("box"), cyl = b64("cylinder"), star = b64("star"), sketch = b64("draw_outline")
        serve { call, ids in
            asked.append(ids)
            switch call {
            case 1: return (200, #"{"version":"mock-0001","pending":4,"failed":[],"thumbs":[],"more":[]}"#)
            case 2: return (200, #"{"version":"mock-0001","pending":2,"failed":[],"thumbs":[{"id":"box","stl":"\#(box)"},{"id":"cylinder","stl":"\#(cyl)"}],"more":[]}"#)
            default: return (200, #"{"version":"mock-0001","pending":0,"failed":[],"thumbs":[{"id":"star","stl":"\#(star)"},{"id":"draw_outline","stl":"\#(sketch)"}],"more":[]}"#)
            }
        }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(asked.count, 3)
        XCTAssertEqual(asked[0], ["box", "cylinder", "star", "draw_outline"], "it asks for everything it lacks")
        XCTAssertEqual(asked[2], ["star", "draw_outline"], "and only what is still missing")
        XCTAssertEqual(lib.picturesPending, 0)
        for id in ["box", "cylinder", "star", "draw_outline"] { XCTAssertNotNil(lib.image(for: id), id) }
    }

    func testAnAnswerThatDidNotFitTheRelayIsFollowedByAnotherAskAtOnce() async throws {
        let box = b64("box"), cyl = b64("cylinder"), star = b64("star"), sketch = b64("draw_outline")
        var calls = 0
        serve { call, _ in
            calls += 1
            if call == 1 { return (200, #"{"version":"mock-0001","pending":0,"failed":[],"thumbs":[{"id":"box","stl":"\#(box)"}],"more":["cylinder","star","draw_outline"]}"#) }
            return (200, #"{"version":"mock-0001","pending":0,"failed":[],"thumbs":[{"id":"cylinder","stl":"\#(cyl)"},{"id":"star","stl":"\#(star)"},{"id":"draw_outline","stl":"\#(sketch)"}],"more":[]}"#)
        }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(calls, 2, "it did not wait for the Mac to be 'still drawing': the rest was ready, there just was not room")
        XCTAssertNotNil(lib.image(for: "box")); XCTAssertNotNil(lib.image(for: "cylinder"))
    }

    func testAShapeTheMacCouldNotDrawIsReportedAndDoesNotHoldUpTheRest() async throws {
        let box = b64("box"), cyl = b64("cylinder"), sketch = b64("draw_outline")
        var calls = 0
        serve { _, _ in
            calls += 1
            return (200, #"{"version":"mock-0001","pending":0,"failed":[{"id":"star","reason":"The thing could not be built."}],"thumbs":[{"id":"box","stl":"\#(box)"},{"id":"cylinder","stl":"\#(cyl)"},{"id":"draw_outline","stl":"\#(sketch)"}],"more":[]}"#)
        }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(calls, 1, "a failed shape is not asked for again for ever")
        XCTAssertEqual(lib.pictureFailures["star"], "The thing could not be built.")
        XCTAssertEqual(lib.picturesPending, 0)
        XCTAssertNil(lib.image(for: "star"), "the tile falls back to its category symbol")
    }

    func testALostConnectionStopsQuietlyAndTheNextOpeningCarriesOn() async throws {
        let box = b64("box"), cyl = b64("cylinder"), star = b64("star"), sketch = b64("draw_outline")
        var dropped = true
        serve { call, _ in
            if call == 1 { return (200, #"{"version":"mock-0001","pending":3,"failed":[],"thumbs":[{"id":"box","stl":"\#(box)"}],"more":[]}"#) }
            if dropped { return (500, "{}") }
            return (200, #"{"version":"mock-0001","pending":0,"failed":[],"thumbs":[{"id":"cylinder","stl":"\#(cyl)"},{"id":"star","stl":"\#(star)"},{"id":"draw_outline","stl":"\#(sketch)"}],"more":[]}"#)
        }
        let lib = library(http())
        await lib.load()
        XCTAssertEqual(lib.phase, .ready, "a drop while drawing pictures is not an error on the picker")
        XCTAssertEqual(lib.picturesPending, 3)
        XCTAssertNotNil(lib.image(for: "box"), "what arrived is kept")
        dropped = false
        await lib.drawMissingPictures()
        XCTAssertEqual(lib.picturesPending, 0)
    }

    func testAPictureThatCannotBeDrawnIsReportedNotRetriedForEver() async throws {
        let lib = library(MockHub(), render: { _ in nil })
        await lib.load()
        XCTAssertEqual(Set(lib.pictureFailures.keys), ["box", "cylinder", "star", "draw_outline"])
        XCTAssertEqual(lib.picturesPending, 0)
    }

    // MARK: Recents

    func testTheShapesUsedLatelyAreRememberedNewestFirstAndCapped() {
        let suite = UserDefaults(suiteName: "recent-\(UUID().uuidString)")!
        let r = RecentShapes(defaults: suite)
        XCTAssertEqual(r.ids, [])
        for id in ["a", "b", "c", "a", "d", "e", "f", "g"] { r.add(id) }
        XCTAssertEqual(r.ids, ["g", "f", "e", "d", "a", "c"], "a repeat moves to the front rather than appearing twice; six at most")
    }
}
