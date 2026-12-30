import XCTest
@testable import PrinterPilot

/// The three shape calls, over the LAN and over the relay, with the SAME hub answers: the screens must not be able to tell
/// the routes apart, and away from home used to be unable to design at all (the relay client had no design calls).
final class ShapeTransportTests: XCTestCase {
    private var me = RelayIdentity()
    private var relay = FakeRelay()
    private var transport: RelayTransport!
    private var client: RelayHubClient!

    override func setUp() async throws {
        me = RelayIdentity()
        relay = FakeRelay()
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
        StubURLProtocol.reset()
    }

    override func tearDown() async throws { await transport.stop() }

    private func http() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }
    private func object(_ data: Data) -> Any { try! JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]) }
    private var catalogueData: Data {
        try! Data(contentsOf: Bundle(for: ShapeTransportTests.self).url(forResource: "shape-catalogue", withExtension: "json")!)
    }
    private let box = MockShapes.extrude([(-20, -15), (20, -15), (20, 15), (-20, 15)], height: 20)

    // MARK: The catalogue

    func testTheCatalogueIsTheSameModelOverTheLANAndTheRelay() async throws {
        relay.handler = { _, _, _, _ in (200, self.object(self.catalogueData)) }
        StubURLProtocol.handler = { _, _ in .init(200, String(decoding: self.catalogueData, as: UTF8.self)) }
        let viaRelay = try await client.cadShapes()
        let viaHTTP = try await http().cadShapes()
        XCTAssertEqual(viaRelay, viaHTTP)
        XCTAssertGreaterThanOrEqual(viaRelay.shapes.count, 80)
        XCTAssertEqual(relay.requestsSeen.last?.path, "/v1/cad/shapes")
        XCTAssertEqual(StubURLProtocol.seen.last?.request.url?.path, "/v1/cad/shapes")
    }

    // MARK: Thumbnails

    func testThumbnailsAskForTheShapesWantedAndReadTheListShape() async throws {
        let body = #"{"version":"v1","pending":2,"failed":[{"id":"spur_gear","reason":"It could not be built."}],"thumbs":[{"id":"box","stl":"AAAA"}],"more":["cube"]}"#
        relay.handler = { _, _, query, _ in XCTAssertEqual(query["ids"], "box,cube,spur_gear"); return (200, self.object(Data(body.utf8))) }
        StubURLProtocol.handler = { req, _ in
            XCTAssertEqual(URLComponents(url: req.url!, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "ids" }?.value,
                           "box,cube,spur_gear")
            return .init(200, body)
        }
        let a = try await client.cadShapeThumbnails(ids: ["box", "cube", "spur_gear"])
        let b = try await http().cadShapeThumbnails(ids: ["box", "cube", "spur_gear"])
        XCTAssertEqual(a, b)
        XCTAssertEqual(a.pending, 2)
        XCTAssertEqual(a.more, ["cube"])
        XCTAssertEqual(a.thumbs.map(\.id), ["box"])
        XCTAssertEqual(a.failed.first?.id, "spur_gear", "the id survives: the list form is not rewritten the way a dictionary key would be")
        XCTAssertEqual(a.failed.first?.reason, "It could not be built.")
    }

    // MARK: Preview

    func testAPreviewPostsTheShapeAndItsSettingsAndReadsTheMeshBack() async throws {
        StubURLProtocol.handler = { req, body in
            XCTAssertEqual(req.httpMethod, "POST")
            XCTAssertEqual(req.url?.path, "/v1/cad/preview")
            let sent = StubURLProtocol.json(body)
            XCTAssertEqual(sent["kind"] as? String, "box")
            XCTAssertEqual((sent["params"] as? [String: Any])?["width"] as? Int, 40)
            var r = StubURLProtocol.Reply(200); r.body = self.box; return r
        }
        let p = try await http().cadPreview(kind: "box", params: ["width": 40, "depth": 30])
        XCTAssertEqual(p.sizeText, "40 × 30 × 20 mm")
    }

    func testAPreviewThroughTheRelayArrivesWrappedAndIsUnwrapped() async throws {
        relay.handler = { method, path, _, body in
            XCTAssertEqual(method, "POST"); XCTAssertEqual(path, "/v1/cad/preview")
            XCTAssertEqual((body as? [String: Any])?["kind"] as? String, "box")
            return (200, ["content_type": "model/stl", "data_b64": self.box.base64EncodedString()])
        }
        let p = try await client.cadPreview(kind: "box", params: ["width": 40])
        XCTAssertEqual(p.stl, box)
        XCTAssertEqual(p.sizeMm, [40, 30, 20], "the size is measured from the mesh, so it needs no response header (a relay carries none)")
    }

    func testARefusedPreviewIsTheHubsSentenceAloneOnBothRoutes() async throws {
        let body = #"{"reason":"The step 'body' (the box): the corner rounding (30 mm) is too big for a 40 x 30 mm box.","fix":"Change the setting named above."}"#
        relay.handler = { _, _, _, _ in (422, self.object(Data(body.utf8))) }
        StubURLProtocol.handler = { _, _ in .init(422, body) }
        var a: HubError?, b: HubError?
        do { _ = try await client.cadPreview(kind: "box", params: [:]) } catch { a = error as? HubError }
        do { _ = try await http().cadPreview(kind: "box", params: [:]) } catch { b = error as? HubError }
        XCTAssertEqual(a, b)
        guard case .server(let status, let message)? = a else { return XCTFail("\(String(describing: a))") }
        XCTAssertEqual(status, 422)
        XCTAssertTrue(message.hasPrefix("The step 'body' (the box)"))
        XCTAssertFalse(message.contains("Change the setting named above"), "only the reason: the fix sentence points at a place the phone does not show")
    }

    func testAMissingEngineIsNotReportedAsTheKillSwitch() async throws {
        let body = #"{"reason":"The design engine is not installed on this hub.","fix":"Install it."}"#
        StubURLProtocol.handler = { _, _ in .init(503, body) }
        do { _ = try await http().cadPreview(kind: "box", params: [:]); XCTFail() } catch {
            guard case HubError.server(503, let message)? = error as? HubError else { return XCTFail("\(error)") }
            XCTAssertEqual(message, "The design engine is not installed on this hub.")
        }
    }

    func testAPreviewThatIsNotAMeshIsAFailureNotABlankPicture() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, "<html>captive portal</html>") }
        do { _ = try await http().cadPreview(kind: "box", params: [:]); XCTFail() } catch {
            guard case HubError.decoding? = error as? HubError else { return XCTFail("\(error)") }
        }
    }

    // MARK: The design calls the relay did not have

    func testDesigningWorksAwayFromHomeToo() async throws {
        let rev = #"{"design":"d-1","revision":"r1","name":"Gear","dimensions_mm":[44,44,8],"volume_cm3":6.2,"ready":true,"summary":"ok","checks":[]}"#
        relay.handler = { method, path, _, _ in
            switch (method, path) {
            case ("GET", "/v1/cad/vocabulary"): return (200, ["schema": 1, "max_steps": 60])
            case ("GET", "/v1/cad/designs"): return (200, [["id": "d-1", "name": "Gear", "head": "r1", "revisions": 1]])
            case ("POST", "/v1/cad/designs"): return (201, self.object(Data(rev.utf8)))
            default: return (404, [String: Any]())
            }
        }
        let available = await client.cadIsAvailable()
        XCTAssertTrue(available, "the relay used to answer false here, so a customer away from home was told the Mac could not design")
        let designs = try await client.cadDesigns()
        XCTAssertEqual(designs.map(\.id), ["d-1"])
        let made = try await client.createCadDesign(part: ["schema": 1, "name": "Gear", "ops": []], intent: "x")
        XCTAssertEqual(made.sizeText, "44 × 44 × 8 mm")
    }
}
