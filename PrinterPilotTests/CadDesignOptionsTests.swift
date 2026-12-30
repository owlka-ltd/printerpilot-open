import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// "Show me a few to choose from" (`CadDesignOptionsView`): the hub's answer decoded as it comes, every option shown with its
/// picture and size, one chosen to start a design, or all thrown away; nothing left on the Mac that nobody chose.
@MainActor
final class CadDesignOptionsTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset() }

    private static let dot: UIImage = UIGraphicsImageRenderer(size: CGSize(width: 2, height: 2)).image { _ in }

    private func model(_ hub: MockHub, request: String = "a desk tidy") -> CadDesignOptionsModel {
        CadDesignOptionsModel(request: request, hub: { hub }, render: { _ in Self.dot })
    }

    // MARK: The wire

    /// The hub's real shape (`cad/service.py` `save_generated_options`), snake_case and all.
    func testTheHubsAnswerIsDecodedWithItsQuestions() throws {
        let json = #"""
        {"created": false, "message": "Here are 3 designs.", "option_set": "os-0123456789", "kind": "generated",
         "notes": ["I dropped 1 design that would not print."],
         "ai": {"route": "generated_options", "questions": ["How many pens?"],
                "question": "Is any of these close enough to start from?", "otherwise": "If none of them is close, what should I do differently?"},
         "options": [{"n": 1, "title": "Flat tray", "approach": "A shallow tray.", "pieces": 1, "dimensions_mm": [60.0, 40.0, 6.0],
                      "volume_cm3": 9.1, "ready": true, "summary": "Ready to print.", "checks": [], "metrics": {"size_mm": [60, 40, 6]}}]}
        """#
        let o = try HubCoding.decode(CadDesignOptions.self, from: Data(json.utf8))
        XCTAssertEqual(o.optionSet, "os-0123456789")
        XCTAssertEqual(o.options.first?.title, "Flat tray")
        XCTAssertEqual(o.options.first?.sizeText, "60 × 40 × 6 mm")
        XCTAssertEqual(o.options.first?.volumeCm3, 9.1)
        XCTAssertEqual(o.questions, ["How many pens?"])
        XCTAssertEqual(o.otherwise, "If none of them is close, what should I do differently?")
        XCTAssertEqual(o.notes.count, 1)
        let refused = try HubCoding.decode(CadDesignOptions.self, from: Data(#"{"created": false, "message": "None would print. Nothing was made.", "ai": {}}"#.utf8))
        XCTAssertNil(refused.optionSet); XCTAssertTrue(refused.options.isEmpty)
    }

    /// The picture is asked for at the hub's route and the bytes come back as they were sent.
    func testThePictureIsFetchedFromTheOptionsModelRoute() async throws {
        let stl = CadLiveEditingTests.stl([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [(0, 1, 2)])
        StubURLProtocol.handler = { _, _ in var r = StubURLProtocol.Reply(200); r.body = stl; return r }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
        let got = try await c.designOptionModel(optionSet: "os-0123456789", option: 2)
        XCTAssertEqual(got, stl)
        let req = try XCTUnwrap(StubURLProtocol.seen.first?.request)
        XCTAssertEqual(req.httpMethod, "GET")
        XCTAssertEqual(req.url?.path, "/v1/ask/design/options/os-0123456789/2/model")
    }

    // MARK: The screen's model

    /// MUTATION: skip `loadPictures()` after the answer and no option has a picture.
    func testEveryOptionComesWithItsPictureAndSize() async {
        let hub = MockHub()
        let m = model(hub)
        await m.ask()
        XCTAssertEqual(m.phase, .offered)
        XCTAssertEqual(m.offer?.options.map(\.title), ["A low tray", "A tall tower", "A wide block"])
        XCTAssertEqual(Set(m.pictures.keys), [1, 2, 3], "each option's picture arrived")
        XCTAssertEqual(m.offer?.options[1].sizeText, "50 × 50 × 110 mm", "the hub's own measurement, as shown on the card")
        let calls = await hub.designOptionCalls
        XCTAssertEqual(calls, ["a desk tidy"])
    }

    /// Choosing makes a design; a design the AI wrote as a program has no steps, so it does NOT open as an empty step list.
    func testChoosingStartsADesignAndAProgramDesignOpensOnItsResult() async throws {
        let hub = MockHub()
        let m = model(hub)
        await m.ask()
        await m.choose(2)
        let rev = try XCTUnwrap(m.chosen)
        XCTAssertEqual(rev.name, "A tall tower")
        XCTAssertFalse(CadDesignOptionsModel.opensInStepList(rev), "no steps to edit: the result screen, said why")
        XCTAssertNil(m.offer, "the set is spent")
        let chosen = await hub.designOptionsChosen
        XCTAssertEqual(chosen.map(\.option), [2])
        let designs = try await hub.cadDesigns()
        XCTAssertEqual(designs.map(\.name), ["A tall tower"], "exactly one design was stored")
    }

    func testADesignMadeOfStepsOpensInTheStepList() throws {
        let doc = CadValue(json: ["schema": 1, "name": "Box", "ops": [["id": "box", "op": "box", "size": [10, 10, 10]]]])
        let withSteps = try HubCoding.decode(CadRevision.self, from: JSONSerialization.data(withJSONObject:
            ["design": "d", "revision": "r1", "name": "Box", "part": doc.json as Any]))
        XCTAssertTrue(CadDesignOptionsModel.opensInStepList(withSteps))
    }

    /// "None of these" and leaving the screen both throw the held set away on the Mac.
    /// MUTATION: drop the `discardDesignOptions` call in `discardHeld` and the set is never discarded.
    func testNoneOfTheseAndLeavingThrowTheSetAway() async {
        let hub = MockHub()
        let m = model(hub)
        await m.ask()
        let first = m.offer?.optionSet
        await m.noneOfThese()
        XCTAssertEqual(m.phase, .idle)
        XCTAssertTrue(m.askedOnce, "the next ask offers 'what should be different?'")
        m.answers = "taller"
        await m.ask()
        let second = m.offer?.optionSet
        XCTAssertNotEqual(first, second)
        await m.discardHeld()
        let discarded = await hub.designOptionsDiscarded
        XCTAssertEqual(discarded, [first, second].compactMap { $0 })
    }

    func testARefusalAndAMacWithNoAIAreSaidInTheHubsWords() async {
        let hub = MockHub()
        let none = model(hub, request: "nothing will do")
        await none.ask()
        XCTAssertEqual(none.phase, .refused("None of the designs I wrote would print, so I am not showing any. Nothing was made."))
        let offline = model(hub, request: "offline")
        await offline.ask()
        guard case .failed(let why) = offline.phase else { return XCTFail("\(offline.phase)") }
        XCTAssertFalse(why.lowercased().contains("api key"), "never asks for a key")
        XCTAssertFalse(model(hub, request: "  ").canAsk, "nothing to ask about")
    }

    // MARK: Pixels

    /// The offered screen draws each option's picture, title and size in a real window.
    /// MUTATION: drop the `Image(uiImage:)` branch of the card and no picture pixels appear.
    func testTheOfferedScreenDrawsEachOptionsPicture() async throws {
        let hub = MockHub()
        let red = UIGraphicsImageRenderer(size: CGSize(width: 40, height: 40)).image { c in
            UIColor(red: 0.9, green: 0.1, blue: 0.1, alpha: 1).setFill(); c.fill(CGRect(x: 0, y: 0, width: 40, height: 40))
        }
        let m = CadDesignOptionsModel(request: "a desk tidy", hub: { hub }, render: { _ in red })
        await m.ask()
        let host = UIHostingController(rootView: NavigationStack { CadDesignOptionsView(hub: { hub }, model: m) })
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 1600)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        let img = UIGraphicsImageRenderer(size: window.bounds.size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        window.isHidden = true
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? img.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/cad-design-options-offered.png"))
        }
        let cg = try XCTUnwrap(img.cgImage)
        var data = [UInt8](repeating: 0, count: cg.width * cg.height * 4)
        let ctx = CGContext(data: &data, width: cg.width, height: cg.height, bitsPerComponent: 8, bytesPerRow: cg.width * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: cg.width, height: cg.height))
        var reds = 0
        for i in stride(from: 0, to: data.count, by: 4) where data[i] > 200 && data[i + 1] < 60 && data[i + 2] < 60 { reds += 1 }
        XCTAssertGreaterThan(reds, 2000, "the option pictures are drawn")
    }

    /// EVERY OPTION'S PICTURE OPENS WHEN TAPPED. The picture sits in no other tap ("Start from this one" is its own button), so each one
    /// carries the open-on-tap target.
    /// MUTATION: drop `.opensFullScreen` from the option card's `Image` -> no tap targets.
    func testEachOptionsPictureOpensWhenTapped() async throws {
        let hub = MockHub()
        let m = model(hub)
        await m.ask()
        let count = try XCTUnwrap(m.offer?.options.count)
        XCTAssertGreaterThan(count, 0)
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-opts-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in FakeRelay() },
                           lanProbe: { _ in true }, watchRoutes: false)
        let found = await HostedUI.identifiers(in: NavigationStack { CadDesignOptionsView(hub: { hub }, model: m) }.environmentObject(app),
                                               size: CGSize(width: 390, height: 600 * CGFloat(count) + 800), wait: 1.0)
        // A probe reports on every layout pass (the screen settles once under its title bar), so read the LAST pass: one tap
        // target per option, each in its own place.
        let probes = found.filter { $0.identifier == "picture-opens" }
        XCTAssertGreaterThanOrEqual(probes.count, count, "\(HostedUI.ids(found).sorted())")
        let last = Set(probes.suffix(count).map { "\($0.frame.integral)" })
        XCTAssertEqual(last.count, count, "\(last.sorted())")
    }
}
