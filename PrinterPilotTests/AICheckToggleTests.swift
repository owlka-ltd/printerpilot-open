import XCTest
@testable import PrinterPilot

// The camera check is an Off/On switch the HUB owns (hub #341). These tests pin what the phone sends and shows:
// the whole-copy PUT no longer carries intervals, the toggle PUTs `{on}` for one printer, the GET decides what the
// switch shows, a refusal puts it back with the hub's sentence, and an older hub (404 on the GET) still gets the phone's
// local value, with a stored minutes value read as On. Nothing here touches a real hub or the relay: HTTP goes through
// `StubURLProtocol`, the relay path through `FakeRelay`. The mutation each test was run against is beside it.

@MainActor
final class AICheckToggleTests: XCTestCase {
    private func prefs() -> NotificationPrefs { NotificationPrefs(defaults: UserDefaults(suiteName: "pp-aic-\(UUID().uuidString)")!) }
    private func http() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }
    private func hubReply(_ on: [String: Bool]) -> StubURLProtocol.Reply {
        let json = try! JSONSerialization.data(withJSONObject: ["events": [String: Bool](), "ai_check_interval_s": [String: Int](),
                                                                 "ai_check_on": on])
        return .init(200, String(decoding: json, as: UTF8.self))
    }

    // 1. The whole-copy body carries events and NO intervals.
    // MUTATION: make `payload` always build the interval dictionary (drop the `guard legacyHub`), or give
    // `NotificationPrefsPayload.aiCheckIntervalS` a non-nil default: `ai_check_interval_s` is back in the body.
    func testWholeCopyBodyHasNoIntervals() async throws {
        let p = prefs()
        p.setFrequency(900, for: "u1")       // a stored minutes value must not leak into the body
        let c = http()
        StubURLProtocol.handler = { _, _ in .init(200) }
        try await c.updateNotificationPrefs(p.payload(printerIds: ["u1", "a1"]))
        let body = StubURLProtocol.json(try XCTUnwrap(StubURLProtocol.seen[0].body))
        XCTAssertNil(body["ai_check_interval_s"], "the hub owns the camera check; the whole copy must not override it")
        XCTAssertEqual((body["events"] as? [String: Any])?["ai_failure"] as? Bool, true, "events still travel")
    }

    // 2. The toggle's PUT, over HTTP.
    // MUTATION: send `{"seconds": 300}`, send `on: true` whatever was asked, or PUT to /v1/notification-prefs.
    func testTogglePutsOnForOnePrinterOverHTTP() async throws {
        let c = http()
        StubURLProtocol.handler = { _, _ in self.hubReply(["u1": false]) }
        let got = try await c.setAICheck(printerId: "u1", on: false)
        let seen = StubURLProtocol.seen[0]
        XCTAssertEqual(seen.request.httpMethod, "PUT")
        XCTAssertEqual(seen.request.url!.path, "/v1/notification-prefs/ai-check/u1")
        let body = StubURLProtocol.json(try XCTUnwrap(seen.body))
        XCTAssertEqual(body as NSDictionary, ["on": false] as NSDictionary)
        XCTAssertEqual(got.aiCheckOn, ["u1": false])
    }

    // 2b. The same two routes over the relay.
    // MUTATION: make `RelayHubClient.setAICheck` / `notificationPrefs` throw, or use another path: nothing reaches the hub.
    func testBothRoutesWorkOverTheRelay() async throws {
        let me = RelayIdentity()
        let relay = FakeRelay()
        nonisolated(unsafe) var putBodies: [Any] = []
        relay.handler = { method, path, _, body in
            if method == "GET", path == "/v1/notification-prefs" {
                return (200, ["events": [String: Bool](), "ai_check_interval_s": ["u1": 0], "ai_check_on": ["u1": false]])
            }
            if method == "PUT", path == "/v1/notification-prefs/ai-check/u1" {
                putBodies.append(body)
                return (200, ["events": [String: Bool](), "ai_check_interval_s": ["u1": 300], "ai_check_on": ["u1": true]])
            }
            return (404, [String: Any]())
        }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let client = RelayHubClient(transport: transport)
        let read = try await client.notificationPrefs()
        XCTAssertEqual(read.aiCheckOn, ["u1": false])
        let set = try await client.setAICheck(printerId: "u1", on: true)
        XCTAssertEqual(set.aiCheckOn, ["u1": true])
        XCTAssertEqual((putBodies.first as? [String: Any])?["on"] as? Bool, true)
        await transport.stop()
    }

    // 3. GET -> what the switch shows. The hub's word beats the phone's stored value; an unlisted printer is On.
    // MUTATION: ignore `aiCheckOn` in `refreshFromHub` (or in `isAICheckOn`): u1 reads On from the local default.
    func testTheHubsAnswerDecidesWhatTheSwitchShows() async {
        let p = prefs()
        p.setFrequency(900, for: "u2")        // local says On; the hub says Off
        p.fetchFromHub = { HubNotificationPrefs(aiCheckOn: ["u1": false, "u2": false]) }
        await p.refreshFromHub()
        XCTAssertFalse(p.isAICheckOn("u1"))
        XCTAssertFalse(p.isAICheckOn("u2"), "the hub is the source of truth, not the stored minutes")
        XCTAssertTrue(p.isAICheckOn("a1"), "a printer the hub does not list is On")
    }

    func testGETDecodesTheHubsShape() async throws {
        let c = http()
        StubURLProtocol.handler = { _, _ in
            .init(200, #"{"events":{"ai_failure":true},"ai_check_interval_s":{"u1":0,"a1":300},"ai_check_on":{"u1":false,"a1":true}}"#)
        }
        let got = try await c.notificationPrefs()
        XCTAssertEqual(StubURLProtocol.seen[0].request.httpMethod, "GET")
        XCTAssertEqual(StubURLProtocol.seen[0].request.url!.path, "/v1/notification-prefs")
        XCTAssertEqual(got.aiCheckOn, ["u1": false, "a1": true])
        XCTAssertEqual(got.aiCheckIntervalS["a1"], 300)
    }

    // 4. A refusal puts the switch back and shows the hub's sentence.
    // MUTATION: drop the restore in the `catch` of `setAICheck` (the switch stays moved), or replace the message with
    // generic text.
    func testARefusedToggleRevertsAndShowsTheHubsSentence() async {
        let p = prefs()
        p.fetchFromHub = { HubNotificationPrefs(aiCheckOn: ["u1": true]) }
        await p.refreshFromHub()
        p.sendAICheck = { _, _ in throw HubError.server(status: 422, message: "on must be true or false. Send {\"on\": true}.") }
        await p.setAICheck(false, for: "u1")
        XCTAssertTrue(p.isAICheckOn("u1"), "it goes back")
        XCTAssertEqual(p.aiCheckError, "on must be true or false. Send {\"on\": true}.")
        p.sendAICheck = { _, on in HubNotificationPrefs(aiCheckOn: ["u1": on]) }
        await p.setAICheck(false, for: "u1")
        XCTAssertFalse(p.isAICheckOn("u1"))
        XCTAssertNil(p.aiCheckError, "the next attempt clears the old sentence")
    }

    func testTheSwitchMovesBeforeTheHubAnswers() async {
        let p = prefs()
        p.fetchFromHub = { HubNotificationPrefs(aiCheckOn: ["u1": true]) }
        await p.refreshFromHub()
        let seenWhileWaiting = Box<Bool?>(nil)
        p.sendAICheck = { [unowned p] _, on in
            seenWhileWaiting.value = await MainActor.run { p.isAICheckOn("u1") }
            return HubNotificationPrefs(aiCheckOn: ["u1": on])
        }
        await p.setAICheck(false, for: "u1")
        XCTAssertEqual(seenWhileWaiting.value, false, "optimistic: already Off while the hub is still being asked")
    }

    func testTheHubsOwnRefusalSentenceReachesTheUserOverHTTP() async {
        let c = http()
        StubURLProtocol.handler = { _, _ in .init(404, #"{"reason":"No such printer.","fix":"Check the printer id and try again."}"#) }
        do { _ = try await c.setAICheck(printerId: "zz", on: true); XCTFail("should throw") }
        catch { XCTAssertEqual((error as? HubError)?.message, "No such printer. Check the printer id and try again.") }
    }

    // 5. An older hub: the GET is a 404, so the local value goes with the whole copy and the toggle sets it.
    // MUTATION: treat the 404 as "unknown" (do not set `legacyHub`): the intervals are never sent and the toggle does nothing.
    func testAnOlderHubStillGetsTheLocalValueWithTheWholeCopy() async {
        let p = prefs()
        p.setFrequency(900, for: "u1")
        p.fetchFromHub = { throw HubError.notFound }
        var sent: [NotificationPrefsPayload] = []
        p.onChange = { sent.append($0) }
        var asked = false
        p.sendAICheck = { _, _ in asked = true; return HubNotificationPrefs() }
        await p.refreshFromHub()
        XCTAssertEqual(p.payload(printerIds: ["u1", "a1"]).aiCheckIntervalS, ["u1": 900, "a1": 300])
        await p.setAICheck(false, for: "u1")
        XCTAssertFalse(asked, "an older hub has no per-printer route")
        XCTAssertEqual(sent.last?.aiCheckIntervalS?["u1"], 0, "Off is 0 in the whole copy, as before")
        XCTAssertFalse(p.isAICheckOn("u1"))
        await p.setAICheck(true, for: "u1")
        XCTAssertEqual(sent.last?.aiCheckIntervalS?["u1"], 300)
        XCTAssertTrue(p.isAICheckOn("u1"))
    }

    func testAnUnreachableHubIsNotTakenForAnOlderOne() async {
        let p = prefs()
        p.fetchFromHub = { throw HubError.transport("offline") }
        await p.refreshFromHub()
        XCTAssertNil(p.payload().aiCheckIntervalS, "a dropped connection must not make the phone start overriding the hub")
    }

    // 6. A stored minutes value reads as On, 0 as Off.
    // MUTATION: `return frequency(for:) == 300` (only the default counts as On) or `> 300`.
    func testStoredMinutesMapToOnAndZeroToOff() {
        let p = prefs()
        for seconds in [60, 300, 900, 3600] {
            p.setFrequency(seconds, for: "u1")
            XCTAssertTrue(p.isAICheckOn("u1"), "\(seconds)s was a choice to have it on")
        }
        p.setFrequency(0, for: "u1")
        XCTAssertFalse(p.isAICheckOn("u1"))
        XCTAssertTrue(p.isAICheckOn("never-set"), "default is On")
    }

    // 7. The wording does not claim general AI failure detection.
    // MUTATION: restore "AI failure check" / "thinks a print is failing".
    func testTheAlertRowDoesNotOverclaim() {
        let e = NotificationPrefs.Event.aiFailure
        XCTAssertEqual(e.rawValue, "ai_failure", "the wire name does not change")
        XCTAssertEqual(e.title, "Camera check: plate looks empty")
        XCTAssertFalse((e.title + e.detail).lowercased().contains("failing"))
        XCTAssertFalse(e.title.contains("AI"))
    }

    // 8. The app is wired: a toggle reaches the hub, and connecting reads it back.
    // MUTATION: drop the `sendAICheck` / `fetchFromHub` assignments in `AppModel.wirePrefs`.
    func testTheAppWiresTheToggleToTheHub() async throws {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.prefs.setAICheck(false, for: "sv08")
        let stored = try await hub.notificationPrefs()
        XCTAssertEqual(stored.aiCheckOn["sv08"], false)
        await app.prefs.refreshFromHub()
        XCTAssertFalse(app.prefs.isAICheckOn("sv08"))
    }
}

private final class Box<T>: @unchecked Sendable { var value: T; init(_ v: T) { value = v } }
