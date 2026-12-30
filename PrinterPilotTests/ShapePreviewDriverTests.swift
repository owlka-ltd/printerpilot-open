import XCTest
@testable import PrinterPilot

/// The live preview's behaviour while a number is being dragged.
@MainActor
final class ShapePreviewDriverTests: XCTestCase {
    private let spec = MockShapes.catalogue().spec("box")!

    private func driver(_ hub: MockHub?, debounce: UInt64 = 30_000_000) -> ShapePreviewDriver {
        ShapePreviewDriver(hub: { hub }, debounce: debounce)
    }

    private func settle(_ d: ShapePreviewDriver, timeout: TimeInterval = 5) async {
        let end = Date().addingTimeInterval(timeout)
        while d.state == .working, Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    func testTheFirstRequestGoesAtOnceAndGivesAModel() async throws {
        let hub = MockHub()
        let d = driver(hub, debounce: 5_000_000_000)                    // a delay this long would time the test out
        d.request(ShapeDraft(spec: spec), immediately: true)
        XCTAssertEqual(d.state, .working)
        await settle(d)
        XCTAssertEqual(d.state, .ready)
        XCTAssertEqual(d.current?.sizeText, "40 × 30 × 20 mm")
        let calls = await hub.cadPreviewCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls.first?.kind, "box")
    }

    /// A slider emits dozens of values. MUTATION: remove the cancel, and each one costs the Mac a build.
    func testADragIsOneRequestForTheValueItSettlesOn() async throws {
        let hub = MockHub()
        let d = driver(hub)
        var draft = ShapeDraft(spec: spec)
        let w = try XCTUnwrap(spec.params.first { $0.name == "width" })
        for x in stride(from: 41.0, through: 60.0, by: 1) {
            draft.setNumber(w, x)
            d.request(draft)
        }
        await settle(d)
        let calls = await hub.cadPreviewCalls
        XCTAssertEqual(calls.count, 1, "twenty values, one request")
        XCTAssertEqual((calls.first?.params["width"] as? NSNumber)?.intValue, 60)
        XCTAssertEqual(d.current?.sizeMm.first, 60)
    }

    func testGoingBackToASizeAlreadySeenIsInstantAndAsksNothing() async throws {
        let hub = MockHub()
        let d = driver(hub)
        var draft = ShapeDraft(spec: spec)
        let w = try XCTUnwrap(spec.params.first { $0.name == "width" })
        d.request(draft, immediately: true); await settle(d)
        draft.setNumber(w, 80); d.request(draft, immediately: true); await settle(d)
        draft.setNumber(w, 40); d.request(draft)                      // back to where it started
        XCTAssertEqual(d.state, .ready, "no waiting: it was remembered")
        XCTAssertEqual(d.current?.sizeMm.first, 40)
        let calls = await hub.cadPreviewCalls
        XCTAssertEqual(calls.count, 2)
        XCTAssertTrue(d.isShowing(draft))
    }

    /// THE POINT OF THE DESIGN. MUTATION: clear `current` on a refusal, and the model blinks out every time a drag crosses an
    /// impossible combination.
    func testARefusalIsTheHubsSentenceAndTheLastGoodModelStaysOnScreen() async throws {
        let hub = MockHub()
        let d = driver(hub)
        var draft = ShapeDraft(spec: spec)
        d.request(draft, immediately: true); await settle(d)
        let good = try XCTUnwrap(d.current)
        draft.setNumber(try XCTUnwrap(spec.params.first { $0.name == "corner_radius" }), 30)   // 2 x 30 > the 30 mm depth
        d.request(draft); await settle(d)
        guard case .refused(let why) = d.state else { return XCTFail("\(d.state)") }
        XCTAssertTrue(why.contains("corner rounding"), why)
        XCTAssertEqual(d.current, good, "the model did not go away")
        XCTAssertFalse(d.isShowing(draft), "and it is not claimed to be the model for these settings")
        draft.setNumber(try XCTUnwrap(spec.params.first { $0.name == "corner_radius" }), 10)
        d.request(draft); await settle(d)
        XCTAssertEqual(d.state, .ready)
    }

    func testNoHubIsAPlainSentenceNotASpinnerForever() async throws {
        let d = driver(nil)
        d.request(ShapeDraft(spec: spec), immediately: true)
        await settle(d)
        XCTAssertEqual(d.state, .failed("Connect your Mac first."))
        XCTAssertNil(d.current)
    }

    func testAnEngineFailureKeepsTheModelAndIsNotARefusal() async throws {
        let hub = MockHub()
        let d = driver(hub)
        d.request(ShapeDraft(spec: spec), immediately: true); await settle(d)
        let star = try XCTUnwrap(MockShapes.catalogue().spec("star"))
        var s = ShapeDraft(spec: star)
        s = ShapeDraft(spec: ShapeSpec(like: star, id: "missing_shape"))   // the hub answers 404 for a shape it does not know
        d.request(s); await settle(d)
        guard case .failed = d.state else { return XCTFail("a 404 is not a refusal: \(d.state)") }
        XCTAssertNotNil(d.current)
    }

    func testABuiltDesignIsDrawnFromItsOwnShapeAndSettings() async throws {
        let hub = MockHub()
        let d = driver(hub)
        d.load(kind: "box", params: ["width": 55, "depth": 30, "height": 20])
        await settle(d)
        XCTAssertEqual(d.state, .ready)
        XCTAssertEqual(d.current?.sizeMm.first, 55)
        d.load(kind: "box", params: ["width": 55, "depth": 30, "height": 20])
        let calls = await hub.cadPreviewCalls
        XCTAssertEqual(calls.count, 1, "the second look at the same design was remembered")
    }

    /// A result screen with no hub must say so, not spin "Building a preview…" for ever.
    func testABuiltDesignWithNoHubFailsInWordsInsteadOfSpinning() async throws {
        let d = driver(nil)
        d.load(kind: "box", params: [:])
        await settle(d)
        XCTAssertEqual(d.state, .failed("Connect your Mac first."))
    }

    func testTheKeyIsTheSameForTheSameSettingsAndDifferentOtherwise() throws {
        var a = ShapeDraft(spec: spec), b = ShapeDraft(spec: spec)
        XCTAssertEqual(ShapePreviewDriver.key(for: a), ShapePreviewDriver.key(for: b))
        b.setNumber(try XCTUnwrap(spec.params.first { $0.name == "height" }), 21)
        XCTAssertNotEqual(ShapePreviewDriver.key(for: a), ShapePreviewDriver.key(for: b))
        a = ShapeDraft(spec: MockShapes.catalogue().spec("cylinder")!)
        XCTAssertNotEqual(ShapePreviewDriver.key(for: a), ShapePreviewDriver.key(for: ShapeDraft(spec: spec)))
    }
}

extension ShapeSpec {
    /// The same shape under another id: for a test of what happens when the hub does not know it.
    init(like s: ShapeSpec, id kind: String) {
        self = ShapeSpec(id: kind, name: s.name, category: s.category, blurb: s.blurb, keywords: s.keywords, params: s.params)
    }
}
