import Combine
import XCTest
import SwiftUI
@testable import PrinterPilot

// Tests for the features carried over from the old app.

final class StatusRulesTests: XCTestCase {
    func testTemperatureColouringRules() {
        XCTAssertEqual(TempHealth.level(temp: 249, target: 250), .good, "within 2 degrees")
        XCTAssertEqual(TempHealth.level(temp: 252, target: 250), .good)
        XCTAssertEqual(TempHealth.level(temp: 256, target: 250), .hot, "more than 5 over")
        XCTAssertEqual(TempHealth.level(temp: 254, target: 250), .warm, "3-5 over is orange, not red")
        XCTAssertEqual(TempHealth.level(temp: 120, target: 250), .warm, "heating up")
        XCTAssertEqual(TempHealth.level(temp: 24, target: 0), .neutral)
        XCTAssertEqual(TempHealth.level(temp: 24, target: nil), .neutral)
    }

    func testSystemSensorThresholds() {
        XCTAssertFalse(TempHealth.mcuIsHot(70)); XCTAssertTrue(TempHealth.mcuIsHot(71))
        XCTAssertFalse(TempHealth.hostIsHot(75)); XCTAssertTrue(TempHealth.hostIsHot(76))
        XCTAssertFalse(TempHealth.chamberIsHot(55)); XCTAssertTrue(TempHealth.chamberIsHot(56))
    }

    func testEtaConfidenceFromLabelOrNumber() {
        XCTAssertEqual(EtaInfo.confidence("high"), .high)
        XCTAssertEqual(EtaInfo.confidence("Medium"), .medium)
        XCTAssertEqual(EtaInfo.confidence("0.8"), .high)
        XCTAssertEqual(EtaInfo.confidence("0.5"), .medium)
        XCTAssertEqual(EtaInfo.confidence("0.1"), .low)
        XCTAssertEqual(EtaInfo.confidence(nil), .unknown)
        XCTAssertEqual(EtaInfo.confidence("banana"), .unknown)
    }

    func testPaceEtaFallbackThresholds() {
        XCTAssertEqual(try XCTUnwrap(EtaInfo.paceRemaining(elapsedS: 3600, progress: 0.5)), 3600, accuracy: 0.001)
        XCTAssertNil(EtaInfo.paceRemaining(elapsedS: 3600, progress: 0.01), "needs at least 5 %")
        XCTAssertNil(EtaInfo.paceRemaining(elapsedS: 3600, progress: 0.049), "needs at least 5 %")
        XCTAssertNotNil(EtaInfo.paceRemaining(elapsedS: 3600, progress: 0.05))
        XCTAssertNil(EtaInfo.paceRemaining(elapsedS: 20, progress: 0.5), "needs more than 30 s")
        XCTAssertNil(EtaInfo.paceRemaining(elapsedS: nil, progress: 0.5))
    }

    func testEtaResolutionOrderHubThenRemainingThenPace() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        var job = Printer.Job(file: "a", startedAt: now.addingTimeInterval(-3600), progress: 0.5)
        let pace = EtaInfo.resolve(job: job, now: now)
        XCTAssertEqual(pace?.method, "pace", "no hub ETA: client pace")
        XCTAssertEqual(pace?.remaining ?? 0, 3600, accuracy: 1)

        job.remainingS = 120; job.etaMethod = "gcode"
        XCTAssertEqual(EtaInfo.resolve(job: job, now: now)?.method, "gcode")
        XCTAssertEqual(EtaInfo.resolve(job: job, now: now)?.remaining ?? 0, 120, accuracy: 1)

        job.etaAt = now.addingTimeInterval(500); job.etaMethod = nil
        XCTAssertEqual(EtaInfo.resolve(job: job, now: now)?.method, "unknown", "an ETA that names no method has an unknown source, not a guessed one")
        XCTAssertEqual(EtaInfo.resolve(job: job, now: now)?.remaining ?? 0, 500, accuracy: 1)

        let fresh = Printer.Job(file: "a", startedAt: now.addingTimeInterval(-5), progress: 0.001)
        XCTAssertNil(EtaInfo.resolve(job: fresh, now: now), "too early to say")
    }

    func testEtaDriftLabelsMatchTheOldChart() {
        func h(_ secs: [Double]) -> [EtaHistoryEntry] {
            secs.enumerated().map { EtaHistoryEntry(elapsedH: Double($0.offset), finishStr: "", finishTs: $0.element, progress: 0, remainingH: 0) }
        }
        XCTAssertEqual(EtaInfo.drift(h([1000, 1060]))?.label, "stable")
        XCTAssertEqual(EtaInfo.drift(h([0, 2400]))?.label, "40m late")
        XCTAssertEqual(EtaInfo.drift(h([5000, 2000]))?.label, "50m early")
        XCTAssertEqual(EtaInfo.drift(h([0, 5400]))?.label, "1h30m late")
        XCTAssertNil(EtaInfo.drift(h([0])))
    }

    func testRouteNames() {
        XCTAssertEqual(HubRoute.describe(url: URL(string: "http://mini.local:8095"), demo: false), .home)
        XCTAssertEqual(HubRoute.describe(url: URL(string: "http://my-mac-1.local:8095"), demo: false), .home)
        // A HAND-TYPED TAILSCALE ADDRESS IS JUST AN ADDRESS, and must not be labelled "Tailscale" to a customer. Both of
        // these used to return a `.tailscale` case that printed "Tailscale (away from home)" on the About and printer cards.
        // They now read as `.remote` ("Internet"), the existing name for any address that is not a private one.
        XCTAssertEqual(HubRoute.describe(url: URL(string: "http://100.64.10.20:8095"), demo: false), .remote)
        XCTAssertEqual(HubRoute.describe(url: URL(string: "http://my-mac-1.example-tailnet.ts.net:8095"), demo: false), .remote)
        // And no route the app can be in names it, whatever the saved address says.
        for r: HubRoute in [.demo, .home, .remote, .relay, .none] {
            XCTAssertFalse(r.title.lowercased().contains("tailscale"), r.title)
            XCTAssertFalse(r.short.lowercased().contains("tailscale"), r.short)
        }
        XCTAssertEqual(HubRoute.describe(url: URL(string: "https://hub.example.com"), demo: false), .remote)
        XCTAssertEqual(HubRoute.describe(url: nil, demo: false), .none)
        XCTAssertEqual(HubRoute.describe(url: URL(string: "http://192.168.50.1"), demo: true), .demo)
    }

    func testStateBadgeColoursAndIcons() {
        XCTAssertEqual(StatusChip.color(for: .printing), Theme.success)
        XCTAssertEqual(StatusChip.color(for: .paused), Theme.warning)
        XCTAssertEqual(StatusChip.color(for: .error), Theme.danger)
        XCTAssertEqual(StatusChip.color(for: .complete), Theme.muted, "complete is dim")
        XCTAssertEqual(StatusChip.color(for: .cancelled), Theme.external)
        XCTAssertEqual(StatusChip.icon(for: .printing), .printer)
        XCTAssertEqual(StatusChip.icon(for: .paused), .pause)
        XCTAssertEqual(StatusChip.icon(for: .error), .alert)
        XCTAssertEqual(StatusChip.icon(for: .complete), .check)
    }

    func testLegacyMigrationRemovesOldKeysIncludingThePlainTextAccessCode() {
        let d = UserDefaults(suiteName: "pp-mig-\(UUID().uuidString)")!
        d.set("192.168.87.5", forKey: "sv08Host")
        d.set("12345678", forKey: "a1AccessCode")
        d.set("x", forKey: "macMiniAuthToken")
        d.set("host", forKey: "serverHost")
        d.set("keep", forKey: "apnsDeviceToken")
        let removed = LegacyMigration.run(defaults: d)
        XCTAssertEqual(Set(removed), ["sv08Host", "a1AccessCode", "macMiniAuthToken", "serverHost"])
        XCTAssertNil(d.string(forKey: "a1AccessCode"))
        XCTAssertEqual(d.string(forKey: "apnsDeviceToken"), "keep", "push token is not a legacy key")
        d.set("again", forKey: "sv08Host")
        XCTAssertTrue(LegacyMigration.run(defaults: d).isEmpty, "runs once")
        XCTAssertEqual(d.string(forKey: "sv08Host"), "again")
    }
}

@MainActor
final class NotificationPrefsTests: XCTestCase {
    private func prefs() -> NotificationPrefs { NotificationPrefs(defaults: UserDefaults(suiteName: "pp-np-\(UUID().uuidString)")!) }

    func testDefaultsMatchTheOldApp() {
        let p = prefs()
        XCTAssertFalse(p.isOn(.printStarted))
        for e in NotificationPrefs.Event.allCases where e != .printStarted { XCTAssertTrue(p.isOn(e), "\(e)") }
        XCTAssertEqual(p.frequency(for: "anything"), 300)
    }

    func testEveryChangeIsPushedToTheHub() {
        let p = prefs()
        var seen: [NotificationPrefsPayload] = []
        p.onChange = { seen.append($0) }
        p.printerIdsProvider = { ["sv08-max", "a1"] }
        p.set(.printStarted, true)
        p.setFrequency(900, for: "a1")
        XCTAssertEqual(seen.count, 2)
        XCTAssertEqual(seen[0].events["print_started"], true)
        XCTAssertNil(seen[1].aiCheckIntervalS, "the hub owns the camera check; the whole copy carries events only")
        XCTAssertEqual(seen[1].events["print_started"], true)
    }

    func testPrefsPersist() {
        let name = "pp-np-\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        let a = NotificationPrefs(defaults: d)
        a.set(.printComplete, false)
        a.setFrequency(60, for: "u1")
        let b = NotificationPrefs(defaults: UserDefaults(suiteName: name)!)
        XCTAssertFalse(b.isOn(.printComplete))
        XCTAssertEqual(b.frequency(for: "u1"), 60)
    }

    func testForegroundFilterAppliesToEveryPrinterAndFailsOpenOnUnknownEvents() {
        let p = prefs()
        XCTAssertFalse(p.shouldPresent(userInfo: ["event": "print_started", "printer_id": "a1"]), "started is off by default, for the A1 too")
        p.set(.printStarted, true)
        XCTAssertTrue(p.shouldPresent(userInfo: ["event": "print_started", "printer_id": "a1"]))
        p.set(.printError, false)
        XCTAssertFalse(p.shouldPresent(userInfo: ["event": "print_error"]))
        XCTAssertFalse(p.shouldPresent(userInfo: ["event": "print_failed"]))
        p.set(.connection, false)
        XCTAssertFalse(p.shouldPresent(userInfo: ["event": "connection_lost"]))
        XCTAssertFalse(p.shouldPresent(userInfo: ["event": "connection_restored"]))
        p.set(.customWatches, false)
        XCTAssertFalse(p.shouldPresent(userInfo: ["event": "watch_triggered"]))
        XCTAssertTrue(p.shouldPresent(userInfo: ["event": "something_new"]), "never swallow what we do not understand")
        XCTAssertTrue(p.shouldPresent(userInfo: [:]))
    }

    func testPayloadEncodesWithContractKeys() throws {
        let p = prefs()
        let data = try HubCoding.makeEncoder().encode(p.payload(printerIds: ["u1"]))
        let obj = StubURLProtocol.json(data)
        XCTAssertNotNil(obj["events"] as? [String: Any])
        XCTAssertNil(obj["ai_check_interval_s"], "no intervals in the whole copy")
    }

    func testAppModelPushesPrefsToTheHub() async throws {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        app.prefs.set(.printCancelled, false)
        try await Task.sleep(nanoseconds: 300_000_000)
        let last = await hub.lastNotificationPrefs
        XCTAssertEqual(last?.events["print_cancelled"], false)
    }
}

final class ObjectSkipTests: XCTestCase {
    private func objects() -> [PrintObject] {
        let r = PrintObjectsResponse(
            bed: .init(width: 500, height: 500), currentObject: "b_ID_1_copy_0", excluded: ["c_ID_2_copy_0"],
            objects: [
                .init(name: "a_ID_0_copy_0", center: [100, 100], polygon: [[90, 90], [110, 90], [110, 110], [90, 110]]),
                .init(name: "b_ID_1_copy_0", center: [250, 250], polygon: []),
                .init(name: "c_ID_2_copy_0", center: [400, 400], polygon: [[390, 390], [410, 390], [410, 410]]),
                .init(name: "bad", center: [1], polygon: []),
            ])
        return PrintObject.from(r)
    }

    func testResponseBecomesObjectsWithFlags() {
        let o = objects()
        XCTAssertEqual(o.map(\.name), ["a_ID_0_copy_0", "b_ID_1_copy_0", "c_ID_2_copy_0"], "malformed centre is dropped")
        XCTAssertTrue(o[2].isExcluded)
        XCTAssertTrue(o[1].isCurrentlyPrinting)
        XCTAssertFalse(o[0].isExcluded || o[0].isCurrentlyPrinting)
    }

    func testShortNames() {
        XCTAssertEqual(PrintObject(name: "arm_ID_3_copy_0", center: .zero, polygon: [], isExcluded: false, isCurrentlyPrinting: false).shortName, "Object 4")
        XCTAssertEqual(PrintObject(name: "left_ear_big_thing", center: .zero, polygon: [], isExcluded: false, isCurrentlyPrinting: false).shortName, "ear big thing")
        XCTAssertEqual(PrintObject(name: "cube", center: .zero, polygon: [], isExcluded: false, isCurrentlyPrinting: false).shortName, "cube")
    }

    func testTapPicksTheNearestUnskippedObjectWithinRange() {
        let map = CGSize(width: 500, height: 500)   // 1 point = 1 mm, y flipped
        let near = BedMap.nearest(to: CGPoint(x: 105, y: 500 - 105), objects: objects(), mapSize: map, bed: (500, 500))
        XCTAssertEqual(near, "a_ID_0_copy_0")
        XCTAssertNil(BedMap.nearest(to: CGPoint(x: 400, y: 100), objects: objects(), mapSize: map, bed: (500, 500)),
                     "the skipped object cannot be selected")
        XCTAssertNil(BedMap.nearest(to: CGPoint(x: 10, y: 10), objects: objects(), mapSize: map, bed: (500, 500)), "too far from anything")
    }

    func testBedScalesToTheView() {
        let near = BedMap.nearest(to: CGPoint(x: 50, y: 250 - 50), objects: objects(), mapSize: CGSize(width: 250, height: 250), bed: (500, 500))
        XCTAssertEqual(near, "a_ID_0_copy_0")
    }

    func testObjectsEndpointDecodes() throws {
        let json = """
        {"bed":{"width":271,"height":335},"current_object":"x","excluded":["y"],
         "objects":[{"name":"x","center":[10,20],"polygon":[[0,0],[1,0],[1,1]]}]}
        """
        let r = try HubCoding.decode(PrintObjectsResponse.self, from: Data(json.utf8))
        XCTAssertEqual(r.bed?.height, 335)
        XCTAssertEqual(r.objects[0].polygon.count, 3)
    }

    @MainActor
    func testSkippingGoesThroughOneCardThenExcludes() async throws {
        let hub = MockHub(ticking: false)
        let before = try await hub.objects(printerId: "sv08-max")
        XCTAssertEqual(before.objects.count, 9)
        XCTAssertTrue(before.excluded.isEmpty)
        let sv = try await hub.printer(id: "sv08-max")
        let m = PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: { sv })
        let names = ["arm_ID_0_copy_0", "arm_ID_4_copy_0"]
        await m.run("exclude_object", args: ["names": .array(names.map { .string($0) })])
        XCTAssertNotNil(m.pending, "mid-print exclude is off the allowlist, so it shows a card")
        XCTAssertEqual(m.pending?.card.title, "Skip objects for the rest of this print")
        await m.approve()
        let after = try await hub.objects(printerId: "sv08-max")
        XCTAssertEqual(Set(after.excluded), Set(names))
    }
}

@MainActor
final class FilesAndConsoleTests: XCTestCase {
    func testFilesSortSearchAndRecentLimit() async throws {
        let m = FilesModel(hub: MockHub(ticking: false), printerId: "sv08-max")
        await m.load()
        XCTAssertFalse(m.loading)
        XCTAssertEqual(m.files.count, 8)
        XCTAssertEqual(m.visible.first?.name, m.files.max { $0.modified < $1.modified }?.name, "newest first by default")
        m.sort = .oldest
        XCTAssertEqual(m.visible.first?.name, m.files.min { $0.modified < $1.modified }?.name)
        m.sort = .name
        XCTAssertEqual(m.visible.map(\.name), m.visible.map(\.name).sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending })
        m.sort = .size
        XCTAssertEqual(m.visible.first?.size, m.files.map(\.size).max())
        m.search = "benchy"
        XCTAssertEqual(m.visible.map(\.name), ["benchy_petg.gcode"])
        XCTAssertLessThanOrEqual(m.jobs.count, 20)
        XCTAssertEqual(m.jobs.first?.status, "completed")
        XCTAssertEqual(FilesModel.statusColor("error"), Theme.danger)
        XCTAssertEqual(FilesModel.statusColor("cancelled"), Theme.external)
        let meta = await m.metadata(for: m.files[0])
        XCTAssertEqual(meta?.layerHeight, 0.2)
    }

    func testFilesFailureIsAnErrorNotACrash() async {
        let m = FilesModel(hub: ScriptedHub([]), printerId: "x")   // ScriptedHub has no file endpoints
        await m.load()
        XCTAssertNotNil(m.error)
        XCTAssertTrue(m.files.isEmpty)
    }

    private func console(_ hub: MockHub, id: String = "sv08-max") async throws -> ConsoleModel {
        let p = try await hub.printer(id: id)
        return ConsoleModel(commands: PrinterCommandModel(hub: hub, printerId: id, printerProvider: { p }))
    }

    func testConsoleShowsThePrintersActualReply() async throws {
        let c = try await console(MockHub(ticking: false))
        await c.send("M117 hello")        // on the allowlist mid-print
        XCTAssertEqual(c.entries.count, 1)
        XCTAssertEqual(c.entries[0].command, "M117 hello")
        XCTAssertEqual(c.entries[0].response, "ok")
        XCTAssertFalse(c.entries[0].isError)
    }

    func testConsoleOffAllowlistMidPrintAsksThenLogsTheReply() async throws {
        let c = try await console(MockHub(ticking: false))
        await c.send("GET_POSITION")
        XCTAssertNotNil(c.commands.pending, "off the allowlist mid-print")
        XCTAssertTrue(c.entries.isEmpty, "nothing logged until it is answered")
        await c.commands.approve()
        XCTAssertEqual(c.entries.count, 1)
        XCTAssertTrue(c.entries[0].response.contains("toolhead"), "the real Klipper reply, not 'ok'")
    }

    func testDecliningALoggedAsNotSent() async throws {
        let c = try await console(MockHub(ticking: false))
        await c.send("FIRMWARE_RESTART")
        XCTAssertNotNil(c.commands.pending)
        c.commands.decline()
        XCTAssertEqual(c.entries.last?.isError, true)
        XCTAssertTrue(c.entries.last?.response.contains("Nothing was sent") ?? false)
    }

    func testQuickButtonsAreTheOldSevenAndRestartsAskFirst() {
        XCTAssertEqual(ConsoleModel.quickCommands.map(\.label),
                       ["G28", "M220 S100", "M112", "STATUS", "GET_POSITION", "QUERY_ENDSTOPS", "FIRMWARE_RESTART"])
        XCTAssertEqual(ConsoleModel.quickCommands.filter(\.asksFirst).map(\.label), ["M112", "FIRMWARE_RESTART"])
    }

    func testM112AndRestartAlwaysShowACardEvenWhenIdle() async throws {
        let hub = MockHub(ticking: false)
        let added = try await hub.addPrinter(AddPrinterRequest(family: .moonraker, host: "192.0.2.9", credentials: [:], name: "Idle", colour: "#FF6BA0"))
        let c = try await console(hub, id: added.id)
        await c.send("M112")
        XCTAssertEqual(c.commands.pending?.card.title, "Emergency stop")
        c.commands.decline()
        await c.send("FIRMWARE_RESTART")
        XCTAssertEqual(c.commands.pending?.card.title, "Restart the printer firmware")
        c.commands.decline()
        await c.send("STATUS")
        XCTAssertNil(c.commands.pending, "an idle read-only macro goes straight through")
        XCTAssertEqual(c.entries.last?.response, "// Klipper state: Ready")
    }

    func testBlankCommandsAreIgnored() async throws {
        let c = try await console(MockHub(ticking: false))
        await c.send("   ")
        XCTAssertTrue(c.entries.isEmpty)
    }

    func testConsoleResponseTextComesBackOverHTTP() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, "{\"response\":\"// Klipper state: Ready\"}") }
        let client = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let outcome = try await client.send(CommandRequest(action: "gcode", args: ["line": .string("STATUS")], expectState: .idle), to: "p")
        XCTAssertEqual(outcome, .sentWithResponse("// Klipper state: Ready"))
        StubURLProtocol.handler = { _, _ in .init(200, "{}") }
        let plain = try await client.send(CommandRequest(action: "pause", expectState: .printing), to: "p")
        XCTAssertEqual(plain, .sent)
    }
}

@MainActor
final class ControlRulesTests: XCTestCase {
    private func sv08(_ hub: MockHub) async throws -> (Printer, PrinterCommandModel) {
        let p = try await hub.printer(id: "sv08-max")
        return (p, PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: { p }))
    }

    func testSpeedInsideTheAllowlistGoesStraightThroughOutsideAsks() async throws {
        let hub = MockHub(ticking: false)
        let (_, m) = try await sv08(hub)
        await m.run("speed", args: ["pct": .number(150)])
        XCTAssertNil(m.pending, "150 is the top of the allowlist")
        await m.run("speed", args: ["pct": .number(200)])
        XCTAssertNotNil(m.pending, "the old slider's 50-250 range: above 150 needs a card")
        m.decline()
        await m.run("flow", args: ["pct": .number(125)])
        XCTAssertNotNil(m.pending, "flow above 120 asks")
        m.decline()
        await m.run("flow", args: ["pct": .number(100)])
        XCTAssertNil(m.pending)
    }

    func testIdleOnlyActionsAskMidPrint() async throws {
        let hub = MockHub(ticking: false)
        let (_, m) = try await sv08(hub)
        for action in ["jog", "home", "extrude", "calibrate"] {
            await m.run(action, args: ["axis": .string("X"), "distance": .number(10)])
            XCTAssertNotNil(m.pending, "\(action) mid-print must ask")
            m.decline()
        }
    }

    func testIdlePrinterMovesWithoutACard() async throws {
        let hub = MockHub(ticking: false)
        let added = try await hub.addPrinter(AddPrinterRequest(family: .moonraker, host: "192.0.2.9", credentials: [:], name: "Idle", colour: "#FF6BA0"))
        let m = PrinterCommandModel(hub: hub, printerId: added.id, printerProvider: { added })
        await m.run("jog", args: ["axis": .string("X"), "distance": .number(10)])
        XCTAssertNil(m.pending)
        XCTAssertEqual(m.banner?.kind, .success)
        await m.run("home", args: ["axes": .string("ALL")])
        await m.run("extrude", args: ["length": .number(-5), "speed": .number(3)])
        let log = await hub.sentLog.map(\.command.action)
        XCTAssertEqual(log, ["jog", "home", "extrude"])
    }

    func testFanCommandUpdatesTheFan() async throws {
        let hub = MockHub(ticking: false)
        let (_, m) = try await sv08(hub)
        await m.run("fan", args: ["name": .string("fan2"), "pct": .number(80)])
        let after = try await hub.printer(id: "sv08-max")
        XCTAssertEqual(after.fans.first { $0.name == "fan2" }?.pct, 80)
        XCTAssertEqual(after.fans.count, 6)
        XCTAssertEqual(after.fans.filter { !$0.controllable }.map(\.name), ["hotend_fan", "bed_fan"])
    }

    func testTemperatureLimits() {
        var other = Fixtures.printer(); other.model = "U1"
        XCTAssertEqual(PrinterRules.maxNozzle(other), 300)
        var svMax = other; svMax.model = "SV08 Max"
        XCTAssertEqual(PrinterRules.maxNozzle(svMax), 310)
        XCTAssertEqual(PrinterRules.maxBed(svMax), 110)
        XCTAssertEqual(PrinterRules.maxBed(other), 110)
    }

    func testIdleStates() {
        for s in [PrinterState.idle, .complete, .cancelled, .error] { XCTAssertTrue(PrinterRules.isIdle(s)) }
        for s in [PrinterState.printing, .paused, .offline] { XCTAssertFalse(PrinterRules.isIdle(s)) }
    }

    func testBannerClearsItself() async throws {
        let hub = ScriptedHub([.sent])
        let m = PrinterCommandModel(hub: hub, printerId: "p", printerProvider: { Fixtures.printer() })
        await m.run("pause")
        XCTAssertNotNil(m.banner)
        try await Task.sleep(nanoseconds: 4_600_000_000)
        XCTAssertNil(m.banner, "result banners auto-dismiss")
    }
}

final class ParityDecodingTests: XCTestCase {
    func testPrinterParityFieldsDecodeAndAreOptional() throws {
        let json = Fixtures.printerJSON.replacingOccurrences(of: "\"capabilities\"", with: """
        "speed_factor": 1.25, "live_velocity": 148.2, "mcu_temp": 41, "host_temp": 58, "speed_level": "Sport", "alpha": 0.21,
        "host": "192.0.2.5", "connection": "hub",
        "fans": [{"name":"fan2","label":"Auxiliary","pct":35,"controllable":true}],
        "capabilities"
        """)
        let p = try HubCoding.decode(Printer.self, from: Data(json.utf8))
        XCTAssertEqual(p.speedFactor, 1.25)
        XCTAssertEqual(p.mcuTemp, 41)
        XCTAssertEqual(p.speedLevel, "Sport")
        XCTAssertEqual(p.fans.first?.label, "Auxiliary")
        let plain = try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8))
        XCTAssertNil(plain.speedFactor)
        XCTAssertTrue(plain.fans.isEmpty)
    }

    func testJobEtaFieldsDecode() throws {
        let json = Fixtures.printerJSON.replacingOccurrences(of: "\"tools_used\": [0]", with:
            "\"tools_used\": [0], \"elapsed_s\": 3600, \"remaining_s\": 1800, \"eta_method\": \"gcode\", \"eta_str\": \"Fri 04:04\"")
        let p = try HubCoding.decode(Printer.self, from: Data(json.utf8))
        XCTAssertEqual(p.job?.elapsedS, 3600)
        XCTAssertEqual(p.job?.etaMethod, "gcode")
        XCTAssertEqual(p.job?.etaStr, "Fri 04:04")
    }

    func testAnalyticsFilesJobsDecode() throws {
        let a = try HubCoding.decode(PrinterAnalytics.self, from: Data("""
        {"speed_graph":[{"layer":1,"alpha":0.8,"optimal_pct":100,"status":"past"}],
         "eta_history":[{"elapsed_h":0.5,"finish_str":"Fri 04:06","finish_ts":1755526400,"progress":5,"remaining_h":9.5}]}
        """.utf8))
        XCTAssertEqual(a.speedGraph[0].optimalPct, 100)
        XCTAssertEqual(a.etaHistory[0].finishStr, "Fri 04:06")
        XCTAssertTrue(try HubCoding.decode(PrinterAnalytics.self, from: Data("{}".utf8)).isEmpty)

        let f = try HubCoding.decode([HubFile].self, from: Data("""
        [{"path":"a/b.gcode","name":"b.gcode","size":2048,"modified":"2025-08-28T10:00:00Z"}]
        """.utf8))
        XCTAssertEqual(f[0].sizeString, "2.0 KB")
        let j = try HubCoding.decode([JobSummary].self, from: Data("""
        [{"job_id":"1","file":"b.gcode","status":"completed","started_at":"2025-08-28T10:00:00Z","ended_at":"2025-08-28T12:00:00Z","duration_s":7200}]
        """.utf8))
        XCTAssertEqual(j[0].durationS, 7200)
        let m = try HubCoding.decode(FileMetadata.self, from: Data("{\"estimated_time_s\":60,\"thumbnail_url\":\"/t.png\"}".utf8))
        XCTAssertEqual(m.thumbnailUrl, "/t.png")
        XCTAssertNil(m.slicer)
    }

    func testExtensionEndpointsHitTheDocumentedPaths() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { req, _ in
            let path = req.url!.path
            if path.hasSuffix("/analytics") { return .init(200, "{}") }
            if path.hasSuffix("/objects") { return .init(200, "{\"objects\":[]}") }
            if path.hasSuffix("/files/metadata") { return .init(200, "{}") }
            if path.hasSuffix("/files") || path.hasSuffix("/jobs") { return .init(200, "[]") }
            return .init(200, "{}")
        }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        _ = try await c.analytics(printerId: "p")
        _ = try await c.objects(printerId: "p")
        _ = try await c.files(printerId: "p")
        _ = try await c.fileMetadata(printerId: "p", path: "a b.gcode")
        _ = try await c.recentJobs(printerId: "p")
        try await c.clearAlerts(printerId: "p", scope: .live)
        try await c.updateNotificationPrefs(NotificationPrefsPayload(events: ["print_started": true], aiCheckIntervalS: ["p": 60]))  // an older hub is still sent them
        let urls = StubURLProtocol.seen.map { "\($0.request.httpMethod!) \($0.request.url!.path)" }
        XCTAssertEqual(urls, ["GET /v1/printers/p/analytics", "GET /v1/printers/p/objects", "GET /v1/printers/p/files",
                              "GET /v1/printers/p/files/metadata", "GET /v1/printers/p/jobs",
                              "DELETE /v1/printers/p/alerts", "PUT /v1/notification-prefs"])
        XCTAssertTrue(StubURLProtocol.seen[3].request.url!.query!.contains("path=a%20b.gcode"))
        XCTAssertEqual(StubURLProtocol.seen[5].request.url!.query, "scope=live", "the hub is told WHICH Clear this was")
        let putBody = StubURLProtocol.json(StubURLProtocol.seen[6].body)
        XCTAssertEqual((putBody["ai_check_interval_s"] as? [String: Any])?["p"] as? Int, 60)
    }

    func testMissingExtensionsDegradeInsteadOfBreaking() async {
        let hub = ScriptedHub([])   // implements none of the extension endpoints
        do { _ = try await hub.analytics(printerId: "x"); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
        do { _ = try await hub.objects(printerId: "x"); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    func testSettingsPatchSendsOnlyWhatChanged() {
        var p = Fixtures.printer(); p.name = "SV08"; p.host = "192.0.2.5"; p.colour = "#FF6BA0"
        let none = PrinterSettingsView.patch(for: p, name: "SV08", colour: "#ff6ba0", host: "192.0.2.5", cameraPort: "", serial: "", accessCode: "")
        XCTAssertEqual(none, PrinterPatch())
        let some = PrinterSettingsView.patch(for: p, name: "Shop", colour: "#3DC8D2", host: "192.0.2.77", cameraPort: "8082", serial: " S1 ", accessCode: "12345678")
        XCTAssertEqual(some.name, "Shop")
        XCTAssertEqual(some.host, "192.0.2.77")
        XCTAssertEqual(some.cameraPort, 8082)
        XCTAssertEqual(some.credentials, ["serial": "S1", "access_code": "12345678"])
    }

    /// UPDATED when the bell became a notification centre: `AlertsView.rows(from:)` became
    /// `AlertFeed.items(printers:droppedOffline:now:)`, and the feed now also DERIVES a row for a
    /// printer that is not answering -- which the hub deliberately does not store
    /// (`hub/printerpilot_hub/state.py:19`). The mock fixture includes an offline Bambu A1, so
    /// that third row is the new behaviour and not a leak.
    func testAlertsAggregateNewestFirstAcrossPrinters() async throws {
        let ps = try await MockHub(ticking: false).printers()
        let rows = AlertFeed.items(printers: ps)

        let fromHub = rows.filter { !$0.derived }
        XCTAssertEqual(fromHub.count, 2)
        XCTAssertEqual(fromHub.first?.printerName, "Creality K1 Max", "newest first")
        XCTAssertEqual(fromHub.last?.printerName, "Snapmaker U1")

        let derived = rows.filter(\.derived)
        XCTAssertEqual(derived.map(\.printerName), ["Bambu A1"],
                       "the offline printer gets the row the hub never stored")
        XCTAssertEqual(derived.first?.category, .printerOffline)

        var more = ps
        more[0].alerts = [PrinterAlert(id: FlexString("z"), at: Date().addingTimeInterval(60), level: .error, text: "newer")]
        XCTAssertEqual(AlertFeed.items(printers: more).filter { !$0.derived }.map(\.text).first, "newer")
    }

    func testMockCommandsOnTheA1LightFlash() async throws {
        let hub = MockHub(ticking: false)
        let a1 = try await hub.addPrinter(AddPrinterRequest(family: .bambu, host: "192.0.2.4", credentials: ["access_code": "12345678"], name: "Bambu", colour: "#4FD17E"))
        let out = try await hub.send(CommandRequest(action: "light", args: ["on": .bool(true), "mode": .string("flashing")], expectState: .idle), to: a1.id)
        XCTAssertEqual(out, .sent)
        let sent = await hub.sentLog.last?.command
        XCTAssertEqual(sent?.args["mode"], .string("flashing"))
    }
}

// Plain English: no internal token (pace, gcode, daemon, prior, blend, high, medium, low) reaches the
// screen, and the speed card tells a live reading from a starting point.
//
// `slicer` is deliberately NOT a token: it is the customer's own word for the program that made the file,
// and the hub's own `eta_basis` sentences say "the slicer's estimate". `prior` and `blend` ARE internal and
// must never appear -- they arrived as method names when Moonraker's `eta_blend` landed.
final class PlainEnglishTests: XCTestCase {
    private let tokens = ["pace", "gcode", "daemon", "prior", "blend", "high", "medium", "low"]

    private func assertNoToken(_ text: String, file: StaticString = #filePath, line: UInt = #line) {
        let words = text.lowercased().split { !$0.isLetter }.map(String.init)
        for t in tokens { XCTAssertFalse(words.contains(t), "\"\(text)\" shows the internal token \(t)", file: file, line: line) }
    }

    func testConfidenceWordsAreHumanAndOnePerLevel() {
        XCTAssertEqual(EtaInfo.confidenceWord(.high), "Reliable")
        XCTAssertEqual(EtaInfo.confidenceWord(.medium), "Fairly sure")
        XCTAssertEqual(EtaInfo.confidenceWord(.low), "Rough guess")
        XCTAssertNil(EtaInfo.confidenceWord(.unknown), "no confidence from the hub means nothing is claimed")
        for c in [EtaInfo.Confidence.high, .medium, .low] {
            assertNoToken(EtaInfo.confidenceWord(c) ?? "")
            assertNoToken(EtaInfo.confidenceSentence(c) ?? "")
        }
        XCTAssertNil(EtaInfo.confidenceSentence(.unknown))
    }

    func testMethodSentencesAreHumanIncludingUnknownTokens() {
        XCTAssertEqual(EtaInfo.methodSentence("pace"), "Worked out from how fast the print has gone so far.")
        XCTAssertEqual(EtaInfo.methodSentence("gcode"), "Calculated from the print file.")
        XCTAssertEqual(EtaInfo.methodSentence("daemon"), "Worked out by PrinterPilot from the print's progress so far.")
        XCTAssertEqual(EtaInfo.methodSentence("something-new"), "Estimated by the app.", "an unrecognised token is never echoed")
        for m in ["pace", "gcode", "daemon", "something-new"] { assertNoToken(EtaInfo.methodSentence(m)) }
    }

    /// ASSERTION: every method token the hub can emit has its own sentence, and none of them falls through
    /// to "Estimated by the app."
    ///
    /// THE MEASURED GAP. `methodSentence` knew `daemon`, `gcode` and `pace`. The Moonraker driver -- which is the SV08
    /// Max, the Snapmaker U1 and the K1 Max, i.e. every printer the user owns -- emits `prior`, `slicer`,
    /// `prior+slicer`, `blend` and `pace` (`eta_blend.blend`, `drivers/moonraker.py` `eta_method`). So four of five
    /// shrugged: the finish time was right and the line underneath it said nothing.
    ///
    /// The generic sentence is still here for an unknown token, and is still right for one -- but it must not
    /// be reachable by a token the hub is shipping today.
    func testEveryMethodTheHubCanSendHasItsOwnSentence() {
        let generic = "Estimated by the app."
        // Moonraker's `eta_blend.Blend.method`, Bambu's `gcode`, and the speed daemon's overlay.
        let shipped = ["prior", "slicer", "prior+slicer", "blend", "pace", "gcode", "daemon"]
        var seen = Set<String>()
        for m in shipped {
            let s = EtaInfo.methodSentence(m)
            XCTAssertNotEqual(s, generic, "\(m) falls through to the generic shrug")
            XCTAssertTrue(s.hasSuffix("."), "\(m): a sentence, not a fragment")
            XCTAssertTrue(seen.insert(s).inserted, "\(m) reuses another method's sentence")
            assertNoToken(s)
        }
        XCTAssertEqual(EtaInfo.methodSentence("unknown"), generic, "a method the app has never heard of still shrugs")
    }

    /// ASSERTION: the four sentences that were missing name their instrument, and `prior+slicer` does NOT
    /// claim the two agree.
    ///
    /// A lone basis is capped at 0.60 confidence in `eta_blend` (`CONF_LONE_BASIS_CAP`) exactly so that
    /// "Reliable" means two instruments agreeing. A sentence that sounds corroborated when only one
    /// instrument is in the number would hand back the confidence the cap just took away. And
    /// `prior+slicer` is used whenever BOTH exist, agreeing or not -- `eta_blend` adds its own "your history
    /// and the slicer do not agree about this file" caveat, which lives in `eta_basis` and cannot fit in a
    /// token -- so this sentence may say the number rests on both and must not say they agree.
    func testTheFourNewSentencesNameTheirInstrumentWithoutClaimingAgreement() {
        XCTAssertEqual(EtaInfo.methodSentence("prior"), "Worked out from your own past runs of this file.")
        XCTAssertEqual(EtaInfo.methodSentence("slicer"), "Calculated from the slicer's estimate for this file.")
        XCTAssertEqual(EtaInfo.methodSentence("prior+slicer"),
                       "Worked out from your own past runs of this file and the slicer's estimate.")
        XCTAssertEqual(EtaInfo.methodSentence("blend"),
                       "Worked out from the earlier estimate for this file and how fast the print has gone so far.")
        for m in ["prior", "slicer", "prior+slicer", "blend"] {
            let s = EtaInfo.methodSentence(m).lowercased()
            for claim in ["agree", "confirm", "corrobo", "both say", "match"] {
                XCTAssertFalse(s.contains(claim), "\(m): \"\(claim)\" claims corroboration a token cannot support")
            }
        }
        // A LONE basis must not name a second instrument at all.
        XCTAssertFalse(EtaInfo.methodSentence("prior").lowercased().contains("slicer"))
        XCTAssertFalse(EtaInfo.methodSentence("slicer").lowercased().contains("past runs"))
    }

    /// ASSERTION: when the hub sends `eta_basis`, that is what the page shows; when it does not, the page
    /// shows `methodSentence`. The hub's sentence is never merged with, appended to or overridden by one
    /// built here.
    ///
    /// WHY THE HUB OWNS IT. `eta_basis` carries the weights ("82% / 18%"), the corroborating instrument
    /// ("the layer count (the last 20 layers) agrees with it") and the caveats ("running at 300% speed,
    /// which your history does not record"). None of that is recoverable from a single method token, so the
    /// component that computed the weights is the one that describes them. Two owners of one sentence is how
    /// they drift.
    func testTheHubsOwnBasisSentenceWinsAndIsNeverRewritten() {
        let hubs = "Based on your last 3 runs of this file (82%) and how the print is actually going (18%). " +
                   "The layer count (the last 20 layers) agrees with it."
        var job = Printer.Job(file: "a.gcode", startedAt: nil, progress: 0.5)
        job.remainingS = 1800          // the hub supplied the number, so its sentence describes it
        job.etaMethod = "blend"
        XCTAssertEqual(EtaInfo.basisSentence(job: job, method: "blend"), EtaInfo.methodSentence("blend"),
                       "no basis from the hub: the app's own sentence for the method")
        job.etaBasis = hubs
        XCTAssertEqual(EtaInfo.basisSentence(job: job, method: "blend"), hubs, "verbatim, not summarised")
        // An old hub, a Bambu, or a daemon overlay that dropped the basis: all three arrive as absent or
        // blank, and all three must fall back rather than print an empty line under the finish time.
        for empty in [nil, "", "   ", "\n"] as [String?] {
            job.etaBasis = empty
            XCTAssertEqual(EtaInfo.basisSentence(job: job, method: "prior"), EtaInfo.methodSentence("prior"),
                           "etaBasis \(String(describing: empty)) must not reach the screen")
        }
    }

    /// ASSERTION: a finish time the APP worked out never carries the HUB's sentence.
    ///
    /// `resolve` falls back to `elapsed / progress - elapsed` when the hub sends neither `eta_at` nor
    /// `remaining_s`. A basis from the hub describes the hub's arithmetic, so printing it under the app's own
    /// number would be the same defect as the speed-daemon overlay leaving a stale basis behind: a sentence
    /// outliving the number it describes.
    func testTheAppsOwnPaceEstimateNeverBorrowsTheHubsSentence() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        var job = Printer.Job(file: "a.gcode", startedAt: now.addingTimeInterval(-3600), progress: 0.5)
        job.etaBasis = "Based on your last 3 runs of this file (82%)."
        XCTAssertNil(job.etaAt); XCTAssertNil(job.remainingS)
        let r = try! XCTUnwrap(EtaInfo.resolve(job: job, now: now))
        XCTAssertEqual(r.method, "pace", "the app computed this one")
        XCTAssertEqual(EtaInfo.basisSentence(job: job, method: r.method), EtaInfo.methodSentence("pace"))
        // The same job once the hub DOES supply the number: now the hub's sentence is the right one.
        job.remainingS = 3600
        XCTAssertEqual(EtaInfo.basisSentence(job: job, method: "prior+slicer"),
                       "Based on your last 3 runs of this file (82%).")
    }

    /// ASSERTION: `eta_basis` decodes off the wire as `etaBasis`, and a payload without it still decodes.
    /// A field the app cannot receive is the gap this change closed: the hub has been sending this key and
    /// the decoder was dropping it on the floor.
    func testEtaBasisDecodesAndItsAbsenceIsNotAFailure() throws {
        let basis = "Based on your last 3 runs of this file (82%) and how the print is actually going (18%)."
        let json = Fixtures.printerJSON.replacingOccurrences(of: "\"tools_used\": [0]", with:
            "\"tools_used\": [0], \"eta_method\": \"prior+slicer\", \"eta_basis\": \"\(basis)\", " +
            "\"eta_sources\": [\"prior\", \"slicer\"]")
        let p = try HubCoding.decode(Printer.self, from: Data(json.utf8))
        XCTAssertEqual(p.job?.etaBasis, basis, "the hub has been sending this key; the decoder now keeps it")
        XCTAssertEqual(p.job?.etaMethod, "prior+slicer")
        XCTAssertEqual(EtaInfo.basisSentence(job: try XCTUnwrap(p.job), method: "prior+slicer"), basis)
        // `eta_sources` is deliberately NOT decoded: the sentence is what the customer reads, and a second
        // field saying the same thing in tokens is a second thing to keep in step. Its absence from the
        // model must not stop the payload decoding.
        let plain = try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8))
        XCTAssertNil(plain.job?.etaBasis, "a hub that sends no basis still decodes")
        XCTAssertEqual(EtaInfo.basisSentence(job: try XCTUnwrap(plain.job), method: "gcode"),
                       "Calculated from the print file.")
    }

    func testAnEtaWithNoMethodNeverClaimsThePrinterSaidIt() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        var job = Printer.Job(file: "a", startedAt: now.addingTimeInterval(-3600), progress: 0.5)
        job.etaAt = now.addingTimeInterval(500); job.etaMethod = nil
        let viaAt = try! XCTUnwrap(EtaInfo.resolve(job: job, now: now))
        job.etaAt = nil; job.remainingS = 120
        let viaRemaining = try! XCTUnwrap(EtaInfo.resolve(job: job, now: now))
        for r in [viaAt, viaRemaining] {
            XCTAssertEqual(EtaInfo.methodSentence(r.method), "Estimated by the app.")
            XCTAssertFalse(EtaInfo.methodSentence(r.method).lowercased().contains("the printer"), "must not say the printer produced it")
        }
        XCTAssertFalse(EtaInfo.methodSentence("daemon").lowercased().contains("the printer"), "the hub works the daemon figure out, not the printer")
    }

    func testSpeedStartsAtTheLiveReadingNotTheDefault() {
        XCTAssertEqual(TuningLogic.start(live: 50, range: 50...250), 50)
        XCTAssertEqual(TuningLogic.start(live: 125, range: 50...250), 125)
        XCTAssertEqual(TuningLogic.start(live: 30, range: 50...250), 50, "clamped into the slider's range")
        XCTAssertEqual(TuningLogic.start(live: nil, range: 50...250), 100, "no reading: a starting point")
    }

    func testApplyIsInertWhileSliderEqualsTheLiveValue() {
        XCTAssertFalse(TuningLogic.canApply(value: 50, live: 50))
        XCTAssertFalse(TuningLogic.canApply(value: 50, live: 50.4), "live 0.504 reads as 50%")
        XCTAssertTrue(TuningLogic.canApply(value: 60, live: 50))
        XCTAssertTrue(TuningLogic.canApply(value: 100, live: nil), "no reading: cannot tell, so it stays available")
        XCTAssertEqual(TuningLogic.applyTitle(value: 50, live: 50), "Already 50%")
        XCTAssertEqual(TuningLogic.applyTitle(value: 60, live: 50), "Apply 60%")
    }

    func testLiveReadingLooksDifferentFromNoReading() {
        XCTAssertEqual(TuningLogic.liveLine(0.5 * 100, noReading: "none"), "Printer is at 50% right now")
        XCTAssertEqual(TuningLogic.liveLine(nil, noReading: "none"), "none")
        XCTAssertNotEqual(TuningLogic.liveLine(100, noReading: "none"), TuningLogic.liveLine(nil, noReading: "none"))
    }
}

/// THE SKIP MAP WITH MANY OBJECTS. Numbers, labels, zoomed hit-testing, and what Skip says and refuses.
final class ObjectSkipManyTests: XCTestCase {
    private let bed500: (width: CGFloat, height: CGFloat) = (500, 500)
    private let map500 = CGSize(width: 500, height: 500)   // 1 point = 1 mm at zoom 1, y flipped

    private func square(_ name: String, _ cx: Double, _ cy: Double, half: Double = 10, label: String? = nil, number: Int? = nil)
        -> PrintObjectsResponse.Object {
        .init(name: name, center: [cx, cy], polygon: [[cx - half, cy - half], [cx + half, cy - half], [cx + half, cy + half], [cx - half, cy + half]],
              label: label, number: number)
    }

    private func response(_ objs: [PrintObjectsResponse.Object], excluded: [String] = [], current: String? = nil) -> PrintObjectsResponse {
        PrintObjectsResponse(bed: .init(width: 500, height: 500), currentObject: current, excluded: excluded, objects: objs)
    }

    private func plate(count: Int, excluded: [String] = []) -> [PrintObject] {
        PrintObject.from(response(MockHub.manyObjects(count: count, bed: .init(width: 500, height: 500)), excluded: excluded))
    }

    // MARK: decoding

    func testDecodesWithTheNewFieldsAndWithout() throws {
        let with = #"{"objects":[{"name":"a","center":[1,2],"polygon":[],"label":"Dragon 3","number":3}]}"#
        let a = try HubCoding.decode(PrintObjectsResponse.self, from: Data(with.utf8))
        XCTAssertEqual(a.objects[0].label, "Dragon 3")
        XCTAssertEqual(a.objects[0].number, 3)
        let without = #"{"objects":[{"name":"a","center":[1,2],"polygon":[]}]}"#
        let b = try HubCoding.decode(PrintObjectsResponse.self, from: Data(without.utf8))
        XCTAssertNil(b.objects[0].label); XCTAssertNil(b.objects[0].number)
        let nulls = #"{"objects":[{"name":"a","center":[1,2],"label":null,"number":null}]}"#
        XCTAssertNil(try HubCoding.decode(PrintObjectsResponse.self, from: Data(nulls.utf8)).objects[0].number)
        // A number of the wrong shape costs the number, never the plate.
        let odd = #"{"objects":[{"name":"a","center":[1,2],"label":"  ","number":"three"}]}"#
        let c = try HubCoding.decode(PrintObjectsResponse.self, from: Data(odd.utf8))
        XCTAssertEqual(c.objects.count, 1); XCTAssertNil(c.objects[0].label); XCTAssertNil(c.objects[0].number)
    }

    // MARK: numbers and labels

    /// MUTANT: in `plateOrder` sort by x before y, or drop the row tolerance -> the jittered row below zig-zags.
    func testWithoutHubNumbersThePlateIsNumberedFrontRowFirstLeftToRight() {
        // Back row listed first, front row jittered by 1 mm in y, so a plain sort on y alone would interleave it.
        let objs = [square("back_R", 400, 300), square("back_L", 100, 300),
                    square("front_R", 400, 100), square("front_M", 250, 101), square("front_L", 100, 100.5)]
        let o = PrintObject.from(response(objs))
        XCTAssertEqual(o.map(\.name), ["front_L", "front_M", "front_R", "back_L", "back_R"])
        XCTAssertEqual(o.map(\.number), [1, 2, 3, 4, 5])
    }

    /// MUTANT: use `shortName` when a label exists -> red.
    func testLabelWinsAndShortNameIsTheFallback() {
        let o = PrintObject.from(response([square("arm_ID_3_copy_0", 100, 100, label: "Dragon 3"), square("arm_ID_4_copy_0", 200, 100)]))
        XCTAssertEqual(o[0].displayName, "Dragon 3")
        XCTAssertEqual(o[1].displayName, "Object 5", "no label: today's shortName")
    }

    /// MUTANT: skip the uniqueness / all-present check -> a half-numbered plate gets two badges numbered alike.
    func testHubNumbersAreUsedOnlyWhenEveryObjectHasOneAndNoneRepeats() {
        let all = PrintObject.from(response([square("a", 100, 100, number: 2), square("b", 200, 100, number: 1)]))
        XCTAssertEqual(all.map(\.name), ["b", "a"], "listed by the hub's number")
        XCTAssertEqual(all.map(\.number), [1, 2])
        let partial = PrintObject.from(response([square("a", 100, 100, number: 7), square("b", 200, 100)]))
        XCTAssertEqual(partial.map(\.number), [1, 2], "one missing -> plate order for all")
        let dup = PrintObject.from(response([square("a", 100, 100, number: 1), square("b", 200, 100, number: 1)]))
        XCTAssertEqual(dup.map(\.number), [1, 2], "a repeat -> plate order for all")
        let zero = PrintObject.from(response([square("a", 100, 100, number: 0), square("b", 200, 100, number: 1)]))
        XCTAssertEqual(zero.map(\.number), [1, 2], "a number of 0 is not a number: plate order for all")
    }

    func testThirtyObjectFixtureIsNumberedOneToThirtyWithLabels() {
        let o = plate(count: 30)
        XCTAssertEqual(o.count, 30)
        XCTAssertEqual(o.map(\.number), Array(1...30))
        XCTAssertEqual(o[0].displayName, "Dragon 1"); XCTAssertEqual(o[29].displayName, "Dragon 30")
        XCTAssertNotEqual(o.map(\.name), o.map(\.name).sorted(), "ids run down the columns, so plate order is not id order")
    }

    func testSearchFindsByNumberOrLabel() {
        let o = plate(count: 30)
        XCTAssertEqual(o.filter { $0.matches("dragon 7") }.map(\.number), [7])
        XCTAssertEqual(o.filter { $0.matches("12") }.first?.number, 12)
        XCTAssertEqual(o.filter { $0.matches("  ") }.count, 30)
        XCTAssertTrue(o.filter { $0.matches("zebra") }.isEmpty)
    }

    // MARK: hit-testing

    /// MUTANT: make `contains` always false -> the tap falls to nearest centre and picks the small neighbour, red.
    func testTapInsideAnOutlinePicksThatObjectNotTheNearerCentre() {
        // A is a long bar whose centre is far from the tap; B is a small square whose centre is nearer.
        let bar = PrintObjectsResponse.Object(name: "bar", center: [100, 100], polygon: [[50, 90], [250, 90], [250, 110], [50, 110]])
        let near = square("near", 230, 122, half: 5)
        let objs = PrintObject.from(response([bar, near]))
        let tap = CGPoint(x: 232, y: 500 - 108)
        XCTAssertEqual(BedMap.pick(at: tap, objects: objs, map: map500, bed: bed500), "bar")
        XCTAssertEqual(BedMap.nearest(to: tap, objects: objs, mapSize: map500, bed: bed500), "near", "centre-only would have got this wrong")
    }

    /// MUTANT: apply the viewport to the polygons but not to the tap (or the reverse) -> the zoomed tap lands elsewhere.
    func testHitTestingFollowsTheZoomAndPan() {
        let objs = PrintObject.from(response([square("a", 100, 100, half: 5), square("b", 110, 100, half: 5)]))
        let vp = BedViewport().zoomed(to: 5, around: CGPoint(x: 105, y: 500 - 100), in: map500)
        // Zoomed about a far corner, the picture is shifted a long way, so a tap inside an outline but beyond the
        // centre fallback's reach can only be found by undoing the viewport first.
        let far = BedViewport().zoomed(to: 5, around: CGPoint(x: 20, y: 20), in: map500)
        let big = PrintObject.from(response([square("big", 100, 100, half: 12)]))
        let edge = BedMap.screenPoint(CGPoint(x: 100 + 10, y: 100), map: map500, bed: bed500, viewport: far)   // 50 pt from centre
        XCTAssertEqual(BedMap.pick(at: edge, objects: big, map: map500, bed: bed500, viewport: far), "big")
        for o in objs {
            let s = BedMap.screenPoint(o.center, map: map500, bed: bed500, viewport: vp)
            XCTAssertEqual(BedMap.pick(at: s, objects: objs, map: map500, bed: bed500, viewport: vp), o.name)
            let back = BedMap.bedPoint(s, map: map500, bed: bed500, viewport: vp)
            XCTAssertEqual(back.x, o.center.x, accuracy: 0.001); XCTAssertEqual(back.y, o.center.y, accuracy: 0.001)
        }
        // Two objects 10 mm apart cannot be told apart at zoom 1 by a fixed-size finger, and can at zoom 5.
        XCTAssertGreaterThan(BedMap.screenPoint(objs[1].center, map: map500, bed: bed500, viewport: vp).x
                             - BedMap.screenPoint(objs[0].center, map: map500, bed: bed500, viewport: vp).x, 40)
    }

    /// MUTANT: scale the radius by zoom in the wrong direction (or drop it) -> a far tap still picks something.
    func testNearestFallbackRadiusIsInScreenPointsSoZoomingTightensIt() {
        let objs = PrintObject.from(response([square("a", 100, 100, half: 2)]))
        let tapMM = CGPoint(x: 100 + 15, y: 500 - 100)        // 15 mm to the right of the centre, outside the 2 mm outline
        XCTAssertEqual(BedMap.pick(at: tapMM, objects: objs, map: map500, bed: bed500), "a", "15 pt away at zoom 1: within 28 pt")
        let vp = BedViewport().zoomed(to: 4, around: CGPoint(x: 100, y: 400), in: map500)
        let tapZ = CGPoint(x: BedMap.screenPoint(CGPoint(x: 115, y: 100), map: map500, bed: bed500, viewport: vp).x,
                           y: BedMap.screenPoint(CGPoint(x: 115, y: 100), map: map500, bed: bed500, viewport: vp).y)
        XCTAssertNil(BedMap.pick(at: tapZ, objects: objs, map: map500, bed: bed500, viewport: vp), "the same 15 mm is 60 pt at zoom 4")
    }

    /// MUTANT: drop the `isExcluded` check on the inside hit -> a skipped object becomes pickable again.
    func testASkippedObjectIsNotPickableAndDoesNotHandItsTapToANeighbour() {
        let objs = PrintObject.from(response([square("skipped", 100, 100, half: 20), square("live", 130, 100, half: 5)], excluded: ["skipped"]))
        XCTAssertNil(BedMap.pick(at: CGPoint(x: 105, y: 400), objects: objs, map: map500, bed: bed500))
        XCTAssertEqual(BedMap.pick(at: CGPoint(x: 130, y: 400), objects: objs, map: map500, bed: bed500), "live")
    }

    func testViewportNeverLeavesTheBedOrExceedsMaxZoom() {
        let vp = BedViewport(zoom: 50, offset: CGPoint(x: 900, y: -9000)).clamped(map500)
        XCTAssertEqual(vp.zoom, BedViewport.maxZoom)
        XCTAssertEqual(vp.offset.x, 0); XCTAssertEqual(vp.offset.y, 500 * (1 - BedViewport.maxZoom))
        XCTAssertEqual(BedViewport().zoomed(to: 0.2, around: .zero, in: map500).zoom, 1)
        // The point under the anchor stays put.
        let anchor = CGPoint(x: 300, y: 200)
        let before = BedMap.bedPoint(anchor, map: map500, bed: bed500, viewport: BedViewport())
        let after = BedMap.bedPoint(anchor, map: map500, bed: bed500, viewport: BedViewport().zoomed(to: 3, around: anchor, in: map500))
        XCTAssertEqual(before.x, after.x, accuracy: 0.001); XCTAssertEqual(before.y, after.y, accuracy: 0.001)
    }

    // MARK: badges

    func testCrowdedPlateShowsFewerNumbersUntilYouZoomButAlwaysTheSelectedOne() {
        let o = plate(count: 100)
        let small = CGSize(width: 150, height: 150)
        let flat = BedMap.visibleBadges(o, selected: [], map: small, bed: bed500, viewport: BedViewport())
        XCTAssertLessThan(flat.count, 100, "100 badges of 20 pt cannot all fit on 150 pt")
        XCTAssertGreaterThan(flat.count, 0)
        let pickedOne = o[57].name
        XCTAssertTrue(BedMap.visibleBadges(o, selected: [pickedOne], map: small, bed: bed500, viewport: BedViewport()).contains(pickedOne),
                      "a picked object always keeps its number")
        let zoomed = BedViewport().zoomed(to: 4, around: BedMap.screenPoint(o[0].center, map: small, bed: bed500), in: small)
        let near = o.filter { CGRect(origin: .zero, size: small).contains(BedMap.screenPoint($0.center, map: small, bed: bed500, viewport: zoomed)) }
        let shown = BedMap.visibleBadges(near, selected: [], map: small, bed: bed500, viewport: zoomed)
        XCTAssertGreaterThan(near.count, 1)
        XCTAssertEqual(shown.count, near.count, "zoomed in, every object on screen has its number")
    }

    func testLabelsAppearOnlyWhenZoomedAndNeverOverlapABadge() {
        let o = plate(count: 30)
        let map = CGSize(width: 360, height: 360)
        let b = BedMap.visibleBadges(o, selected: [], map: map, bed: bed500, viewport: BedViewport())
        XCTAssertTrue(BedMap.visibleLabels(o, selected: [], map: map, bed: bed500, viewport: BedViewport(), badges: b).isEmpty)
        let vp = BedViewport().zoomed(to: 3, around: CGPoint(x: 180, y: 180), in: map)
        let b3 = BedMap.visibleBadges(o, selected: [], map: map, bed: bed500, viewport: vp)
        XCTAssertFalse(BedMap.visibleLabels(o, selected: [], map: map, bed: bed500, viewport: vp, badges: b3).isEmpty)
    }

    // MARK: Skip wording and the last-object guard

    /// MUTANT: change the single-object title to the count form -> red.
    func testSkipButtonSaysExactlyWhatItWillSkip() {
        let o = plate(count: 30)
        XCTAssertEqual(SkipPlan.buttonTitle(SkipPlan.targets(selected: [o[2].name], objects: o)), "Skip Dragon 3")
        let four = Set(o.prefix(4).map(\.name))
        XCTAssertEqual(SkipPlan.buttonTitle(SkipPlan.targets(selected: four, objects: o)), "Skip 4 objects")
        XCTAssertEqual(SkipPlan.alertTitle(SkipPlan.targets(selected: [o[2].name], objects: o)), "Skip Dragon 3?")
    }

    /// MUTANT: drop "cannot be undone" or the names from the message -> red.
    func testConfirmNamesTheObjectsAndSaysItCannotBeUndone() {
        let o = plate(count: 30)
        let msg = SkipPlan.alertMessage(SkipPlan.targets(selected: [o[2].name, o[6].name], objects: o))
        XCTAssertTrue(msg.contains("#3 Dragon 3") && msg.contains("#7 Dragon 7"), msg)
        XCTAssertTrue(msg.contains("cannot be undone for this print"), msg)
        let many = SkipPlan.alertMessage(SkipPlan.targets(selected: Set(o.prefix(12).map(\.name)), objects: o))
        XCTAssertTrue(many.contains("and 4 more"), many)
    }

    /// MUTANT: drop the `clogCheck` branch of `alertMessage` -> red. The SV08's clog check is switched off by the skip, so the sheet says so.
    func testConfirmSaysTheClogCheckIsSwitchedOffOnlyWhenThePrinterHasOne() {
        let o = plate(count: 30)
        let t = SkipPlan.targets(selected: [o[2].name], objects: o)
        XCTAssertTrue(SkipPlan.alertMessage(t, clogCheck: true).contains("clog check is switched off for the rest of this print"))
        XCTAssertFalse(SkipPlan.alertMessage(t).contains("clog check"))
    }

    /// MUTANT: `>=` -> `>` in `verdict`: the last remaining object becomes skippable, red.
    func testNeverSkipTheLastRemainingObjectAndNeverASkippedOne() {
        let all = plate(count: 5, excluded: [])
        XCTAssertEqual(SkipPlan.verdict(selected: Set(all.map(\.name)), objects: all), .wouldEndPrint)
        XCTAssertEqual(SkipPlan.verdict(selected: Set(all.prefix(4).map(\.name)), objects: all), .ok)
        let names = all.map(\.name)
        let oneLeft = plate(count: 5, excluded: Array(names.prefix(4)))
        XCTAssertEqual(SkipPlan.verdict(selected: [oneLeft.first { !$0.isExcluded }!.name], objects: oneLeft), .wouldEndPrint)
        // An already-skipped object picked alongside is not a target, and picking only skipped ones is nothing.
        let skippedName = oneLeft.first { $0.isExcluded }!.name
        XCTAssertEqual(SkipPlan.verdict(selected: [skippedName], objects: oneLeft), .nothingPicked)
        XCTAssertFalse(SkipPlan.targets(selected: [skippedName], objects: oneLeft).contains { $0.name == skippedName })
        XCTAssertEqual(SkipPlan.verdict(selected: [], objects: all), .nothingPicked)
    }

    @MainActor
    func testMockHubServesThirtyAndSkipsGoThroughUnchanged() async throws {
        let hub = MockHub(ticking: false, plateObjects: 30)
        let r = try await hub.objects(printerId: "sv08-max")
        XCTAssertEqual(r.objects.count, 30)
        XCTAssertEqual(r.excluded.count, 2)
        XCTAssertEqual(r.objects.compactMap(\.number).count, 30)
        let old = try await MockHub(ticking: false).objects(printerId: "sv08-max")
        XCTAssertEqual(old.objects.count, 9); XCTAssertNil(old.objects[0].label)
    }
}

// MARK: - The printer's Files sheet, pulled down


/// The printer's Files sheet, pulled down. Sweep (`SweepFilesUITests.testPrinterFilesListSearchSortRefreshAndLook`): a file
/// copied onto the printer never appeared after a pull. The hub answered with it, but the reload had blanked the list to a
/// spinner, SwiftUI cancelled the pull's task, and the answer was dropped as a cancellation.
@MainActor
final class FilesRefreshTests: XCTestCase {
    /// A hub whose printer holds `names`, and which behaves as a URLSession does in a cancelled task: it refuses.
    final class FilesHub: HubAPI, @unchecked Sendable {
        var isMock: Bool { true }
        var names: [String]
        private(set) var jobAsks = 0
        init(_ names: [String]) { self.names = names }

        func files(printerId: String) async throws -> [HubFile] {
            try Task.checkCancellation()
            return names.enumerated().map { i, n in
                HubFile(path: n, name: n, size: 1000 + i, modified: Date(timeIntervalSince1970: 1_700_000_000 + Double(i)))
            }
        }
        func recentJobs(printerId: String) async throws -> [JobSummary] {
            try Task.checkCancellation()
            jobAsks += 1
            return []
        }

        func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
        func printers() async throws -> [Printer] { [] }
        func printer(id: String) async throws -> Printer { throw HubError.notFound }
        func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
        func discover() async throws -> [DiscoveredPrinter] { [] }
        func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
        func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
        func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
        func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
        func recordings(printerId: String) async throws -> [Recording] { [] }
        func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
        func imageData(urlString: String) async throws -> Data { Data() }
        func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
        func health() async throws -> HubHealth { throw HubError.notFound }
    }

    func testAPullThatSwiftUICancelsStillShowsTheNewFile() async {
        let hub = FilesHub(["cube.gcode"])
        let m = FilesModel(hub: hub, printerId: "p")
        await m.load()
        XCTAssertEqual(m.files.map(\.name), ["cube.gcode"])

        hub.names = ["cube.gcode", "probe.gcode"]          // a file arrives on the printer
        let pull = Task { await m.refresh() }
        pull.cancel()                                        // what SwiftUI does to the pull when the screen under it changes
        await pull.value
        XCTAssertEqual(Set(m.files.map(\.name)), ["cube.gcode", "probe.gcode"], "the pull reloaded the list though its task was cancelled")
        XCTAssertNil(m.error, "and a cancelled pull is not reported as a failure")
        XCTAssertEqual(hub.jobAsks, 2, "recent prints were reloaded too")
    }

    func testAPullKeepsTheListOnScreenInsteadOfASpinner() async {
        let hub = FilesHub(["cube.gcode"])
        let m = FilesModel(hub: hub, printerId: "p")
        XCTAssertTrue(m.loading, "the first load shows the spinner")
        await m.load()
        XCTAssertFalse(m.loading)

        var seen: [Bool] = []
        let watch = m.$loading.dropFirst().sink { seen.append($0) }
        hub.names = ["cube.gcode", "probe.gcode"]
        await m.refresh()
        watch.cancel()
        XCTAssertFalse(seen.contains(true), "a refresh never swaps the list for 'Loading files': \(seen)")
        XCTAssertEqual(m.files.count, 2)
    }
}

// MARK: - The folder's File sheet: "Prepare or change this file" shows the whole plan

/// Sweep (`SweepFilesUITests` save tests): the prepared plan opened from the PrinterPilot folder's File sheet was hosted with no
/// scroll view. It is taller than the phone, so it was centred and cut off at both ends: its title and "Not sliced yet" sat above
/// the top of the screen and the plan could not be scrolled or dragged away to the Save sheet.
/// REVERT: make `PilotFileSheet.editingStep` return the bare `AdaptFlowWithTools` and the title is laid out off the screen.
@MainActor
final class PilotFolderEditStepTests: XCTestCase {
    func testThePreparedPlanStartsAtItsTitleOnAPhoneSizedSheet() async throws {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        let hub = try XCTUnwrap(a.hub as? MockHub, "--mockhub gives a MockHub")
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await f.start()
        await f.adapt(f.offerRows[0].actions[0])
        guard case .plan = f.phase else { return XCTFail("the flow is on its prepared plan: \(f.phase)") }

        let step = PilotFileSheet.editingStep(f, onLeave: {})
            .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        // A sheet at about half an iPhone's height (the plan with its 3D plate is far taller than that, as it is taller than a
        // whole phone with real data), so the test cannot pass merely because the mock's plan happens to fit.
        let found = await HostedUI.identifiers(in: step, size: CGSize(width: 402, height: 480), wait: 1.5)
        XCTAssertTrue(HostedUI.ids(found).contains("adaptPlanTitle"),
                      "the plan's title is on the sheet, not cut off above it: \(found.map(\.identifier).sorted())")
    }
}
