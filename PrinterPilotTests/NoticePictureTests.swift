import UserNotifications
import XCTest
@testable import PrinterPilot

/// A road to the Mac that answers what it is told to, after a delay, and counts the times it was asked.
final class FakePictureRoute: NoticePictureRoute, @unchecked Sendable {
    enum Answer { case picture(Data), fails, hangs, bytes(Data) }
    let name: String
    let answer: Answer
    let delay: TimeInterval
    private let lock = NSLock()
    private var _asked: [String] = []
    var asked: [String] { lock.lock(); defer { lock.unlock() }; return _asked }

    private func record(_ path: String) { lock.lock(); _asked.append(path); lock.unlock() }

    init(_ name: String, _ answer: Answer, delay: TimeInterval = 0) {
        self.name = name; self.answer = answer; self.delay = delay
    }

    func picture(path: String, timeout: TimeInterval) async throws -> Data {
        record(path)
        if delay > 0 { try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
        switch answer {
        case .picture(let d), .bytes(let d): return d
        case .fails: throw NoticePictureError.notThere(404)
        case .hangs:
            try await Task.sleep(nanoseconds: 60_000_000_000)
            throw NoticePictureError.timedOut
        }
    }
}

final class NoticePictureTests: XCTestCase {
    static let jpeg: Data = MockImages.jpeg(forMockURL: "mock://snapshot/a1", size: CGSize(width: 32, height: 24))
    let push = NoticePush(noticeId: "n-123", picture: "camera", printerId: "a1")

    // MARK: The push

    func testAPushNamesItsPictureOnlyWithANoticeId() {
        XCTAssertEqual(NoticePush(userInfo: ["notice_id": "abc", "picture": "camera", "printerId": "a1"]),
                       NoticePush(noticeId: "abc", picture: "camera", printerId: "a1"))
        XCTAssertEqual(NoticePush(userInfo: ["notice_id": 42])?.noticeId, "42")
        XCTAssertNil(NoticePush(userInfo: ["event": "print_complete"]), "an ordinary push has no picture to fetch")
        XCTAssertNil(NoticePush(userInfo: ["notice_id": "  "]))
        XCTAssertEqual(NoticePush(noticeId: "../../v1/printers").path, "/v1/notices/..%2F..%2Fv1%2Fprinters/picture",
                       "a strange id cannot reach another route")
        XCTAssertEqual(NoticePush(noticeId: "pn_01HX-a.b").path, "/v1/notices/pn_01HX-a.b/picture")
    }

    func testOnlyAJpegOrPngOfASaneSizeCountsAsThePicture() {
        XCTAssertTrue(NoticePictureRules.isPicture(Self.jpeg))
        XCTAssertTrue(NoticePictureRules.isPicture(Data([0x89, 0x50, 0x4E, 0x47, 0x0D])))
        XCTAssertFalse(NoticePictureRules.isPicture(Data(#"{"error":"no picture"}"#.utf8)))
        XCTAssertFalse(NoticePictureRules.isPicture(Data()))
        XCTAssertFalse(NoticePictureRules.isPicture(Data([0xFF, 0xD8, 0xFF]) + Data(count: NoticePictureRules.maxBytes)))
    }

    // MARK: The roads, in order, inside one budget

    func testTheHomeNetworkIsTriedFirstAndTheRelayIsNotAskedWhenItAnswers() async {
        let lan = FakePictureRoute("home network", .picture(Self.jpeg))
        let relay = FakePictureRoute("relay", .picture(Data([0x89, 0x50, 0x4E, 0x47])))
        let got = await NoticePictureFetcher.fetch(push, routes: [lan, relay])
        XCTAssertEqual(got, Self.jpeg)
        XCTAssertEqual(lan.asked, ["/v1/notices/n-123/picture"])
        XCTAssertTrue(relay.asked.isEmpty)
    }

    func testHomeNetworkDownThenTheRelayAnswers() async {
        let lan = FakePictureRoute("home network", .fails)
        let relay = FakePictureRoute("relay", .picture(Self.jpeg))
        let got = await NoticePictureFetcher.fetch(push, routes: [lan, relay])
        XCTAssertEqual(got, Self.jpeg)
        XCTAssertEqual(relay.asked.count, 1)
    }

    func testAHomeNetworkThatNeverAnswersDoesNotEatTheRelaysTime() async {
        let lan = FakePictureRoute("home network", .hangs)
        let relay = FakePictureRoute("relay", .picture(Self.jpeg))
        let started = Date()
        let got = await NoticePictureFetcher.fetch(push, routes: [lan, relay], budget: 3, lanShare: 0.3)
        XCTAssertEqual(got, Self.jpeg)
        XCTAssertLessThan(Date().timeIntervalSince(started), 2, "the home network gets its share, not the whole budget")
    }

    func testAnAnswerThatIsNotAPictureIsAFailureAndTheNextRoadIsTried() async {
        let lan = FakePictureRoute("home network", .bytes(Data(#"{"detail":"not found"}"#.utf8)))
        let relay = FakePictureRoute("relay", .picture(Self.jpeg))
        let got = await NoticePictureFetcher.fetch(push, routes: [lan, relay])
        XCTAssertEqual(got, Self.jpeg)
    }

    func testBothDownMeansNoPictureAndTheWholeTryStaysInsideTheBudget() async {
        let started = Date()
        let got = await NoticePictureFetcher.fetch(push, routes: [FakePictureRoute("home network", .hangs),
                                                                  FakePictureRoute("relay", .hangs)],
                                                   budget: 1.0, lanShare: 0.3)
        XCTAssertNil(got)
        XCTAssertLessThan(Date().timeIntervalSince(started), 1.8, "the picture is given up on at the budget")
        let none = await NoticePictureFetcher.fetch(push, routes: [])
        XCTAssertNil(none, "a phone with no road at all gets no picture, and no error")
    }

    func testTheRelaysTunnelAnswerIsUnwrapped() throws {
        let body = try JSONSerialization.data(withJSONObject: ["content_type": "image/jpeg",
                                                               "data_b64": Self.jpeg.base64EncodedString()])
        XCTAssertEqual(try RelayPictureRoute.unwrap(RelayResponse(status: 200, body: body)), Self.jpeg)
        XCTAssertThrowsError(try RelayPictureRoute.unwrap(RelayResponse(status: 404, body: Data(#"{"detail":"gone"}"#.utf8)))) {
            XCTAssertEqual($0 as? NoticePictureError, .notThere(404))
        }
        XCTAssertThrowsError(try RelayPictureRoute.unwrap(RelayResponse(status: 200, body: Data("{}".utf8))))
    }

    // MARK: Which roads this phone has

    func testTheRoadsComeFromTheSharedSignInAndNothingIsCreated() throws {
        let me = RelayIdentity()
        let identity = MemoryRelayIdentityStore(me.encoded())
        let paired = SecretPairedHubStore(secrets: MemorySecretStore())
        try paired.save(PairedHub(relayURL: "https://relay.example", hubRouting: "h", hubBox: "b",
                                  phoneRouting: me.routingPublicKeyB64))
        let both = NoticeRoutes.current(door: NotificationDoor(url: "mini.local", token: "t"), identityStore: identity,
                                        pairedStore: paired)
        XCTAssertEqual(both.map(\.name), ["home network", "relay"], "home network first, then the relay")
        XCTAssertEqual((both.first as? LANPictureRoute)?.base.absoluteString, "http://mini.local:8095")

        XCTAssertEqual(NoticeRoutes.current(door: nil, identityStore: identity, pairedStore: paired).map(\.name), ["relay"])

        let empty = MemoryRelayIdentityStore()
        XCTAssertTrue(NoticeRoutes.current(door: nil, identityStore: empty, pairedStore: paired).isEmpty)
        XCTAssertNil(empty.data, "the extension never mints a relay key: a new key would be a different phone")
        XCTAssertTrue(NoticeRoutes.current(door: NotificationDoor(url: "mini.local", token: ""), identityStore: empty,
                                           pairedStore: paired).isEmpty, "a door with no token is no road")
    }

    // MARK: The service: the text ALWAYS arrives, exactly once

    private func content(userInfo: [AnyHashable: Any]) -> UNNotificationContent {
        let c = UNMutableNotificationContent()
        c.title = "A1: first layer down"
        c.body = "Have a look before you leave it."
        c.userInfo = userInfo
        return c
    }

    private final class Delivered: @unchecked Sendable {
        let lock = NSLock()
        var items: [UNNotificationContent] = []
        func add(_ c: UNNotificationContent) { lock.lock(); items.append(c); lock.unlock() }
        var all: [UNNotificationContent] { lock.lock(); defer { lock.unlock() }; return items }
    }

    private func run(_ service: NoticeService, _ c: UNNotificationContent, expireAfter: TimeInterval? = nil,
                     settle: TimeInterval = 1.0) async -> [UNNotificationContent] {
        let delivered = Delivered()
        service.didReceive(c) { delivered.add($0) }
        if let expireAfter {
            try? await Task.sleep(nanoseconds: UInt64(expireAfter * 1_000_000_000))
            service.timeWillExpire()
        }
        let end = Date().addingTimeInterval(settle)
        while Date() < end { try? await Task.sleep(nanoseconds: 50_000_000) }
        return delivered.all
    }

    private var folder: URL { FileManager.default.temporaryDirectory.appendingPathComponent("np-\(UUID().uuidString)") }

    func testAPictureIsAttachedAndTheWordsAreUnchanged() async {
        let route = FakePictureRoute("home network", .picture(Self.jpeg))
        let service = NoticeService(routes: { [route] }, budget: 5, folder: folder)
        let out = await run(service, content(userInfo: ["notice_id": "n-1", "picture": "camera"]))
        XCTAssertEqual(out.count, 1, "delivered exactly once")
        XCTAssertEqual(out.first?.attachments.count, 1)
        XCTAssertEqual(out.first?.title, "A1: first layer down")
        XCTAssertEqual(out.first?.body, "Have a look before you leave it.")
    }

    func testBothRoadsDownDeliversTheTextUnchanged() async {
        let service = NoticeService(routes: { [FakePictureRoute("home network", .fails), FakePictureRoute("relay", .fails)] },
                                    budget: 2, folder: folder)
        let out = await run(service, content(userInfo: ["notice_id": "n-2"]))
        XCTAssertEqual(out.count, 1)
        XCTAssertEqual(out.first?.attachments.count, 0)
        XCTAssertEqual(out.first?.title, "A1: first layer down")
        XCTAssertEqual(out.first?.body, "Have a look before you leave it.")
    }

    func testAPushWithNoPictureIsDeliveredAtOnceAndNoRoadIsAsked() async {
        let route = FakePictureRoute("home network", .picture(Self.jpeg))
        let service = NoticeService(routes: { [route] }, budget: 5, folder: folder)
        let delivered = Delivered()
        service.didReceive(content(userInfo: ["event": "print_started"])) { delivered.add($0) }
        XCTAssertEqual(delivered.all.count, 1, "delivered synchronously, nothing waited for")
        XCTAssertTrue(route.asked.isEmpty)
    }

    func testWhenIOSEndsOurTimeTheTextGoesBeforeWeReturnAndALatePictureDeliversNothingMore() async {
        let slow = FakePictureRoute("relay", .picture(Self.jpeg), delay: 1.0)
        let service = NoticeService(routes: { [slow] }, budget: 5, folder: folder)
        let delivered = Delivered()
        service.didReceive(content(userInfo: ["notice_id": "n-3"])) { delivered.add($0) }
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertTrue(delivered.all.isEmpty, "still fetching")
        service.timeWillExpire()
        XCTAssertEqual(delivered.all.count, 1, "iOS is given the text BEFORE timeWillExpire returns, not some time later")
        XCTAssertEqual(delivered.all.first?.attachments.count, 0, "the text, as the hub sent it")
        XCTAssertEqual(delivered.all.first?.title, "A1: first layer down")
        try? await Task.sleep(nanoseconds: 1_500_000_000)
        XCTAssertEqual(delivered.all.count, 1, "never twice")
    }

    func testAPictureThatCannotBeWrittenStillDeliversTheText() async {
        // A file where the folder should be: the attachment cannot be made.
        let blocked = FileManager.default.temporaryDirectory.appendingPathComponent("np-blocked-\(UUID().uuidString)")
        FileManager.default.createFile(atPath: blocked.path, contents: Data("x".utf8))
        defer { try? FileManager.default.removeItem(at: blocked) }
        let service = NoticeService(routes: { [FakePictureRoute("home network", .picture(Self.jpeg))] }, budget: 5, folder: blocked)
        let out = await run(service, content(userInfo: ["notice_id": "n-4"]))
        XCTAssertEqual(out.count, 1)
        XCTAssertEqual(out.first?.attachments.count, 0)
    }
}
