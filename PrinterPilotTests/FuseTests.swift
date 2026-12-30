import XCTest
@testable import PrinterPilot

/// "Fix loose pieces" on the phone: the door to the hub's `/v1/fuse/inspect` and `/v1/fuse/apply` (hub `fuse/service.py`,
/// `fuse/report.py`; the JSON below is those modules' real shapes and sentences).
@MainActor
final class FuseTests: XCTestCase {
    // MARK: fixtures (real hub shapes)

    private static let neededJSON = """
    {"ok":true,"needed":true,"measured_all":true,
     "headline":"This model is built from many separate pieces that only touch at their edges. Models built this way are prone to splitting along those lines.",
     "details":["In Pixel heart, 64 pieces of one colour sit side by side with only 0.00 mm between them, in 3 groups. Nothing joins them.",null],
     "offer":"I can fuse the pieces of each colour into solid shapes. Pieces of different colours stay separate, so a multicolour model stays multicolour, and your original file is not changed.",
     "findings":{"objects":[{"anything":"the app does not read"}]}}
    """
    private static let notNeededJSON = """
    {"ok":true,"needed":false,"measured_all":true,"headline":"This model is not built from loose pieces that only touch at their edges, so there is nothing to fuse.","findings":{}}
    """
    private static let refusedJSON = """
    {"ok":false,"reason":"That 3MF has no model inside it that I can read.","findings":null}
    """
    private static let unverifiedJSON = """
    {"ok":true,"changed":true,"verified":false,"file":"/hub/fuse/out/Pixel heart-fused.3mf",
     "lines":["I fused the 64 loose pieces of one colour in Pixel heart into 1 solid shape, joining them wherever two touched or nearly touched.","The colours were not mixed: it still prints in 2 colours.","I did not slice it to check, so I cannot say yet that it fixed the problem."],
     "methods":[{"object_ids":["10"],"method":"fused","reason":""}]}
    """
    private static let verifiedJSON = """
    {"ok":true,"changed":true,"verified":true,"file":"/hub/fuse/out/Pixel heart-fused.3mf",
     "measured":{"before":9,"after":1,"layer":12},
     "lines":["I fused the 64 loose pieces of one colour in Pixel heart into 1 solid shape, joining them wherever two touched or nearly touched.","I checked it by slicing both versions: on a typical layer the plastic was in 9 separate patches before and is in 1 patch now."]}
    """
    private static let noImprovementJSON = """
    {"ok":true,"changed":true,"verified":true,"file":"/hub/fuse/out/x-fused.3mf","measured":{"before":3,"after":3,"layer":4},
     "lines":["I checked it by slicing both versions: on a typical layer the plastic was in 3 separate patches before and is in 3 patches now.","That did not improve, so I would not rely on this fix for this model."]}
    """
    private static let nothingJSON = """
    {"ok":true,"changed":false,"verified":false,"lines":["This model is not built from loose pieces that only touch at their edges, so there is nothing to fuse.","I changed nothing."],"file":null}
    """

    private func decode<T: Decodable>(_ t: T.Type, _ s: String) throws -> T { try HubCoding.decode(t, from: Data(s.utf8)) }

    private func http(_ handler: @escaping (URLRequest, Data?) -> StubURLProtocol.Reply) -> HTTPHubClient {
        StubURLProtocol.reset()
        StubURLProtocol.handler = handler
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    // MARK: decoding

    /// MUTATION: in `FuseInspection.init(from:)` decode `measuredAll` with the key `.needed`, or `details` as `[String]` instead of `LossyList<String>`
    /// (a null among the details then fails the whole answer).
    func testTheHubsInspectShapeDecodesAndANullDetailDoesNotSpoilIt() throws {
        let i = try decode(FuseInspection.self, Self.neededJSON)
        XCTAssertTrue(i.ok && i.needed && i.measuredAll)
        XCTAssertEqual(i.details, ["In Pixel heart, 64 pieces of one colour sit side by side with only 0.00 mm between them, in 3 groups. Nothing joins them."])
        XCTAssertTrue(try XCTUnwrap(i.offer).hasPrefix("I can fuse the pieces of each colour"))
        let n = try decode(FuseInspection.self, Self.notNeededJSON)
        XCTAssertTrue(n.ok && !n.needed)
    }

    /// MUTATION: in `FuseResult.init(from:)` default `verified` to `true` when the key is missing.
    func testAnAnswerMissingVerifiedIsNotVerified() throws {
        let r = try decode(FuseResult.self, #"{"ok":true,"changed":true,"lines":["x"],"file":"/a/b-fused.3mf"}"#)
        XCTAssertFalse(r.verified)
        XCTAssertEqual(FuseWork.check(r), .notChecked)
        let v = try decode(FuseResult.self, Self.verifiedJSON)
        XCTAssertEqual(v.measured, FuseMeasured(before: 9, after: 1, layer: 12))
    }

    // MARK: wording

    /// MUTATION: in `FuseWork.check` return `.improved` whenever `changed` is true (drop the `verified` guard).
    func testAnUnverifiedFixIsNeverCalledChecked() throws {
        let d = try FuseWork.done(try decode(FuseResult.self, Self.unverifiedJSON)).get()
        XCTAssertEqual(d.check, .notChecked)
        XCTAssertEqual(d.title, "Fused, but not checked")
        XCTAssertFalse(d.title.lowercased().contains("and checked"))
        XCTAssertEqual(d.lines.last, "I did not slice it to check, so I cannot say yet that it fixed the problem.", "the hub's own words, verbatim")
        XCTAssertEqual(d.file?.path, "/hub/fuse/out/Pixel heart-fused.3mf")
        XCTAssertEqual(d.file?.name, "Pixel heart-fused.3mf")
    }

    /// MUTATION: in `FuseWork.check` compare `a <= b` instead of `a < b`, so no improvement reads as improved.
    func testVerifiedSaysCheckedOnlyWhenThePatchesWentDown() throws {
        let good = try FuseWork.done(try decode(FuseResult.self, Self.verifiedJSON)).get()
        XCTAssertEqual(good.title, "Fused, and checked")
        XCTAssertEqual(good.check, .improved)
        let same = try FuseWork.done(try decode(FuseResult.self, Self.noImprovementJSON)).get()
        XCTAssertEqual(same.check, .noImprovement)
        XCTAssertEqual(same.title, "Fused, but the check showed no improvement")
        XCTAssertEqual(same.lines.last, "That did not improve, so I would not rely on this fix for this model.")
    }

    /// MUTATION: in `FuseWork.done` set `file` even when `changed` is false.
    func testNothingChangedOffersNoFileToOpen() throws {
        let d = try FuseWork.done(try decode(FuseResult.self, Self.nothingJSON)).get()
        XCTAssertEqual(d.check, .nothingChanged)
        XCTAssertNil(d.file)
        XCTAssertNil(d.footnote)
        XCTAssertEqual(d.lines.last, "I changed nothing.")
    }

    /// MUTATION: in `FuseWork.verdict` pass `canFuse: true` for every path.
    func testAnSTLIsInspectedButNeverOffersApplyAndSaysWhy() throws {
        let i = try decode(FuseInspection.self, Self.neededJSON)
        guard case .needed(_, _, _, let can, let why) = FuseWork.verdict(i, path: "/lib/pixel.STL") else { return XCTFail("needed") }
        XCTAssertFalse(can)
        XCTAssertEqual(why, FuseWork.stlNoApply)
        guard case .needed(_, _, _, let can3, let why3) = FuseWork.verdict(i, path: "/lib/pixel.3mf") else { return XCTFail("needed") }
        XCTAssertTrue(can3); XCTAssertNil(why3)
    }

    /// MUTATION: in `FuseModel.fuse` drop the `case .checked(.needed(_, _, _, true, _))` guard.
    func testFuseCannotRunOnAnSTLEvenIfAskedTo() async throws {
        let hub = MockHub()
        let m = FuseModel(hub: { hub }, path: "/lib/pixel.stl", name: "pixel")
        await m.check()
        await m.fuse()
        let reqs = await hub.fuseApplyRequests
        XCTAssertTrue(reqs.isEmpty, "the hub accepts a 3MF only for apply; the phone must not send an STL")
    }

    /// MUTATION: in `FuseWork.verdict` build the refusal from `fix` only, or add a prefix to the hub's reason.
    func testARefusalIsTheHubsWordsReasonThenFix() throws {
        let i = try decode(FuseInspection.self, Self.refusedJSON)
        XCTAssertEqual(FuseWork.verdict(i, path: "/a.3mf"), .refused("That 3MF has no model inside it that I can read."))
        XCTAssertEqual(FuseWork.refusal(reason: "Use one of: .3mf.", fix: "Pick a 3MF."), "Use one of: .3mf. Pick a 3MF.")
    }

    // MARK: the real client

    /// MUTATION: in `HTTPHubClient.fuseApply` post to `/v1/fuse/inspect`, or send the key `file` instead of `path`.
    func testTheHTTPClientHitsTheTwoRoutesWithTheBodiesTheHubTakes() async throws {
        let c = http { req, _ in
            req.url?.path == "/v1/fuse/inspect" ? .init(200, Self.neededJSON) : .init(200, Self.verifiedJSON)
        }
        let i = try await c.fuseInspect(path: "/lib/Pixel heart.3mf")
        XCTAssertTrue(i.needed)
        let r = try await c.fuseApply(path: "/lib/Pixel heart.3mf", slice: nil)
        XCTAssertTrue(r.verified)
        let seen = StubURLProtocol.seen
        XCTAssertEqual(seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")" }, ["POST /v1/fuse/inspect", "POST /v1/fuse/apply"])
        XCTAssertEqual(StubURLProtocol.json(seen[0].body)["path"] as? String, "/lib/Pixel heart.3mf")
        let applyBody = StubURLProtocol.json(seen[1].body)
        XCTAssertEqual(applyBody["path"] as? String, "/lib/Pixel heart.3mf")
        XCTAssertNil(applyBody["slice"], "no slicing request means the hub says plainly it did not check")
        XCTAssertGreaterThanOrEqual(seen[1].request.timeoutInterval, 600)
        XCTAssertEqual(seen[1].request.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    }

    /// MUTATION: in `FuseWire.applyBody` stop removing `model_path` from the slice, or drop the `slice` key.
    func testASliceRequestTravelsWithoutItsModelPath() throws {
        let s = SliceRequest(modelPath: "/x.3mf", printerId: "p1", vendor: nil, machine: "M", process: "P", filament: "F", overrides: [:])
        let b = try FuseWire.applyBody(path: "/a.3mf", slice: s)
        let slice = try XCTUnwrap(b["slice"] as? [String: Any])
        XCTAssertNil(slice["model_path"])
        XCTAssertEqual(slice["printer"] as? String, "p1")
    }

    /// MUTATION: in `HTTPHubClient.askCheck` (or `FuseWork.words`) replace the hub's message with a canned one.
    func testTheHubsRouteRefusalIsShownWordForWord() async throws {
        let c = http { _, _ in .init(422, #"{"reason":"Pixel.obj is not a file the hub can read here.","fix":"Use one of: .3mf."}"#) }
        do { _ = try await c.fuseInspect(path: "/a/Pixel.obj"); XCTFail("should throw") }
        catch { XCTAssertEqual(FuseWork.words(error), "Pixel.obj is not a file the hub can read here. Use one of: .3mf.") }
        let c2 = http { _, _ in .init(422, #"{"ok":false,"changed":false,"reason":"That file has no readable model."}"#) }
        do { _ = try await c2.fuseApply(path: "/a/b.3mf", slice: nil); XCTFail("should throw") }
        catch { XCTAssertEqual(FuseWork.words(error), "That file has no readable model.") }
    }

    // MARK: the flow

    /// MUTATION: in `FuseModel.init` call `Task { await check() }`.
    func testNothingRunsBeforeTheTap() async throws {
        let hub = MockHub()
        let m = FuseModel(hub: { hub }, path: "/lib/pixel.3mf", name: "pixel")
        XCTAssertEqual(m.phase, .idle)
        let sheetLookup = await CadOptionsSheet.resolve(source: .hubPath("/lib/pixel.3mf", name: "pixel"), name: "pixel") { try await hub.library() }
        _ = sheetLookup
        let calls = await hub.fuseInspectCalls
        let applies = await hub.fuseApplyRequests
        XCTAssertTrue(calls.isEmpty && applies.isEmpty, "opening CAD options and building the flow ask the hub nothing about fusing")
    }

    /// MUTATION: in `FuseModel.check` skip `hub.fuseInspect`, or have `fuse()` run without a prior `.checked(.needed)`.
    func testTheTapChecksThenFuseAppliesAndHandsBackTheNewFile() async throws {
        let hub = MockHub()
        let m = FuseModel(hub: { hub }, path: "/lib/pixel.3mf", name: "pixel")
        await m.check()
        guard case .checked(.needed(_, _, _, true, _)) = m.phase else { return XCTFail("a pixel model needs it: \(m.phase)") }
        await m.fuse()
        guard case .done(let d) = m.phase else { return XCTFail("done expected: \(m.phase)") }
        XCTAssertEqual(d.check, .notChecked)
        XCTAssertEqual(d.file?.name, "pixel-fused.3mf")
        let calls = await hub.fuseInspectCalls, applies = await hub.fuseApplyRequests
        XCTAssertEqual(calls, ["/lib/pixel.3mf"])
        XCTAssertEqual(applies.map(\.path), ["/lib/pixel.3mf"])
        XCTAssertNil(applies[0].slice)
    }

    /// MUTATION: in `FuseWork.target` accept any path, not only .3mf/.stl.
    func testOnlyAHubModelFileGetsTheOption() {
        XCTAssertEqual(FuseWork.target(.hubPath("/a/b.3mf", name: "B"))?.path, "/a/b.3mf")
        XCTAssertNotNil(FuseWork.target(.hubPath("/a/b.STL", name: "")))
        XCTAssertNil(FuseWork.target(.hubPath("/a/b.gcode", name: "B")))
        XCTAssertNil(FuseWork.target(nil))
    }

    /// MUTATION: in `FuseWork.words` map `HubError.notFound` to the generic describe text.
    func testAnOldHubSaysSoInWords() async {
        let hub = MockHub()
        await hub.setFuseError(.notFound)
        let m = FuseModel(hub: { hub }, path: "/lib/pixel.3mf", name: "pixel")
        await m.check()
        XCTAssertEqual(m.phase, .failed(FuseWork.tooOld))
    }
}
