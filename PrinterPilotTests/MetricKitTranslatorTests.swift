import XCTest
@testable import PrinterPilot

/// The parts of the MetricKit translation that can be tested.
///
/// `MXCrashDiagnostic` and friends have no public initialiser, so no test can make one — which is exactly why
/// every decision about what gets SENT lives in a plain-value function. What is left untested by construction
/// is only the field-reading itself (`crash.signal` into `report.signal`), and that is why `CrashReporter`
/// swallows failures there rather than trusting it.
final class MetricKitTranslatorTests: XCTestCase {

    // MARK: - Exit counters: the ONLY route to "iOS killed us"

    func testOnlyNonZeroExitCountersAreReported() throws {
        // MUTATION: return `all` instead of `all.filter { $0.value > 0 }`.
        //
        // The id is a content hash. A payload of twenty zeroes would hash to the SAME report every single
        // day and, worse, would read on the hub as a genuine report of nothing having gone wrong. An empty
        // dictionary is what makes `reports(from: MXMetricPayload)` return no report at all.
        let counts = MetricKitTranslator.exitCounts(
            watchdog: 2, memoryResourceLimit: 0, badAccess: 1, illegalInstruction: 0,
            abnormal: 0, cpuResourceLimit: 0, memoryPressure: 3)
        XCTAssertEqual(counts, ["watchdog": 2, "bad_access": 1, "memory_pressure": 3])
    }

    func testAllZeroesIsNoReportAtAll() {
        let counts = MetricKitTranslator.exitCounts(
            watchdog: 0, memoryResourceLimit: 0, badAccess: 0, illegalInstruction: 0,
            abnormal: 0, cpuResourceLimit: 0, memoryPressure: 0)
        XCTAssertTrue(counts.isEmpty, "nothing went wrong, so there is nothing to file")
    }

    func testTheExitCounterKeysAreTheOnesTheHubSummarises() {
        // `crashes.summarise` turns these exact keys into the readable line, so a rename here would silently
        // produce a row on the hub that says nothing. Watchdog is the one that matters most: it is the only
        // evidence MetricKit gives that iOS killed the app for being unresponsive, and it carries no stack.
        let counts = MetricKitTranslator.exitCounts(
            watchdog: 1, memoryResourceLimit: 1, badAccess: 1, illegalInstruction: 1,
            abnormal: 1, cpuResourceLimit: 1, memoryPressure: 1)
        XCTAssertEqual(Set(counts.keys), ["watchdog", "memory_resource_limit", "bad_access",
                                          "illegal_instruction", "abnormal", "cpu_resource_limit",
                                          "memory_pressure"])
    }

    // MARK: - Which build, which phone

    func testTheBuildAndPhoneBlockIsFilledFromTheDiagnosticsOwnMetadata() {
        // MUTATION: read `Bundle.main` / `UIDevice.current` instead of the payload's metadata.
        //
        // A MetricKit payload can span an app update — Apple's own header says each diagnostic "will contain
        // its own application version string ... should be inspected prior to processing". "Which build
        // crashed?" is the first question asked, and answering it with the build that happens to be installed
        // NOW would be confidently wrong on precisely the day a fix shipped.
        var r = CrashReport(kind: .crash)
        MetricKitTranslator.describe(&r, appVersion: "1.0", build: "12", osVersion: "26.1",
                                     device: "iPhone17,1", architecture: "arm64e",
                                     isTestFlight: true, lowPowerMode: false)
        XCTAssertEqual(r.appVersion, "1.0")
        XCTAssertEqual(r.build, "12")
        XCTAssertEqual(r.osVersion, "26.1")
        XCTAssertEqual(r.device, "iPhone17,1")
        XCTAssertEqual(r.architecture, "arm64e")
        XCTAssertEqual(r.isTestFlight, true)
        XCTAssertEqual(r.lowPowerMode, false)
    }

    func testTheCustomersLocaleIsNotPartOfACrashReport() throws {
        // `MXMetaData.regionFormat` is available and is deliberately not carried: it says nothing about a
        // crash, and the rule for this payload is that it holds only what a diagnosis needs. `describe` has
        // no parameter for it, so this asserts the encoded report has no such key.
        var r = CrashReport(kind: .crash)
        MetricKitTranslator.describe(&r, appVersion: "1.0", build: "12", osVersion: "26.1",
                                     device: "iPhone17,1", architecture: "arm64e",
                                     isTestFlight: false, lowPowerMode: false)
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.finalised().encoded()) as? [String: Any])
        XCTAssertNil(obj["region_format"])
        XCTAssertNil(obj["regionFormat"])
    }

    func testMissingMetadataLeavesFieldsAbsentRatherThanInventingThem() throws {
        // `MXMetricPayload.metaData` is nullable in the SDK, so every field here can genuinely be nil. An
        // invented "unknown" would read as a fact.
        var r = CrashReport(kind: .exitCounts)
        MetricKitTranslator.describe(&r, appVersion: nil, build: nil, osVersion: nil, device: nil,
                                     architecture: nil, isTestFlight: nil, lowPowerMode: nil)
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.finalised().encoded()) as? [String: Any])
        for key in ["app_version", "build", "os_version", "device", "architecture"] {
            XCTAssertNil(obj[key], "`\(key)` should be absent, not guessed")
        }
        XCTAssertNotNil(obj["kind"], "the report is still a report")
    }

    // MARK: - Timestamps

    func testTheTimestampIsISO8601SoTheHubCanSortIt() {
        // The hub stores `occurred_at` as text and orders on it. A locale-formatted date would sort wrongly
        // and would differ between customers.
        let when = MetricKitTranslator.iso.string(from: Date(timeIntervalSince1970: 1_790_000_000))
        XCTAssertTrue(when.hasSuffix("Z"), when)
        XCTAssertEqual(when.count, 20, when)      // 2025-08-18T14:13:20Z
        XCTAssertNotNil(MetricKitTranslator.iso.date(from: when))
    }

    // MARK: - Memory figures

    func testMemoryFiguresAreWholeMebibytesAndZeroMeansNotMeasured() {
        // MUTATION: divide by 1_000_000 and 1 GiB reads as 1074 MB, which no longer matches `footprint(1)`.
        XCTAssertEqual(MetricKitTranslator.megabytes(fromBytes: 1_073_741_824), 1024)
        XCTAssertEqual(MetricKitTranslator.megabytes(fromBytes: 150.4 * 1_048_576), 150)
        XCTAssertNil(MetricKitTranslator.megabytes(fromBytes: 0), "the OS did not measure; that is not a tiny app")
        XCTAssertNil(MetricKitTranslator.megabytes(fromBytes: nil))
    }

    func testAQuietDayWithASmallAppFilesNothing() {
        XCTAssertFalse(MetricKitTranslator.earnsReport(counts: [:], peakMB: 250))
        XCTAssertFalse(MetricKitTranslator.earnsReport(counts: [:], peakMB: nil))
    }

    func testAnExitAlwaysEarnsAReportAndSoDoesAHugePeak() {
        XCTAssertTrue(MetricKitTranslator.earnsReport(counts: ["memory_pressure": 1], peakMB: 80))
        XCTAssertTrue(MetricKitTranslator.earnsReport(counts: [:], peakMB: MetricKitTranslator.memoryAlarmMB),
                      "the early sight of the next kill: heavy, not yet killed")
    }

    func testTheMemoryFiguresTravelUnderTheHubsNames() throws {
        var r = CrashReport(kind: .exitCounts)
        r.exitCounts = ["memory_pressure": 14]; r.peakMemoryMb = 312; r.suspendedMemoryMb = 143
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.finalised().encoded()) as? [String: Any])
        XCTAssertEqual(obj["peak_memory_mb"] as? Double, 312)
        XCTAssertEqual(obj["suspended_memory_mb"] as? Double, 143)
    }

    // MARK: - The on-device memory probe

    private func sample(_ at: Double, _ event: String = "background", fp: Int, settled: Int? = nil, room: Int = 0) -> MemorySample {
        MemorySample(at: at, event: event, footprintMB: fp, settledMB: settled, headroomMB: room)
    }

    /// MUTATION: drop the `$0.at >= from` / `<= to` filter and a sample from yesterday's window joins today's report.
    func testOnlyReadingsInsideTheReportsWindowAreSummarised() throws {
        let s = [sample(50, fp: 999), sample(150, fp: 100, settled: 90, room: 3000), sample(160, fp: 120, settled: 110, room: 2800),
                 sample(170, fp: 140, settled: 100, room: 2900), sample(900, fp: 999)]
        let sum = try XCTUnwrap(BackgroundMemorySummary.summarise(s, from: Date(timeIntervalSince1970: 100),
                                                                  to: Date(timeIntervalSince1970: 200)))
        XCTAssertEqual(sum.backgroundings, 3)
        XCTAssertEqual(sum.footprintMb, MemorySpread([100, 120, 140]))
        XCTAssertEqual(sum.footprintMb?.max, 140, "the 999 MB readings are outside the window")
        XCTAssertEqual(sum.settledMb?.median, 100)
        XCTAssertEqual(sum.minHeadroomMb, 2800)
    }

    /// The simulator, and any reading iOS declined to make, reports 0 headroom. 0 means NOT MEASURED: reading it as
    /// "no room" would call every simulator run a phone about to be killed.
    /// MUTATION: remove `.filter { $0 > 0 }` on the headrooms.
    func testZeroHeadroomIsNotMeasuredNotNoRoom() throws {
        let sum = try XCTUnwrap(BackgroundMemorySummary.summarise([sample(10, fp: 80, room: 0)], from: Date(timeIntervalSince1970: 0),
                                                                  to: Date(timeIntervalSince1970: 20)))
        XCTAssertNil(sum.minHeadroomMb)
    }

    /// MUTATION: count warnings as backgroundings (drop the `event == "background"` filter).
    func testWarningsAreCountedApartFromBackgroundings() throws {
        let sum = try XCTUnwrap(BackgroundMemorySummary.summarise(
            [sample(10, fp: 80), sample(11, "warning", fp: 200), sample(12, "warning", fp: 210)],
            from: Date(timeIntervalSince1970: 0), to: Date(timeIntervalSince1970: 20)))
        XCTAssertEqual(sum.backgroundings, 1)
        XCTAssertEqual(sum.warnings, 2)
        XCTAssertEqual(sum.footprintMb?.max, 80, "a foreground warning is not a suspended footprint")
    }

    func testNoReadingsInTheWindowMeansNoSummary() {
        XCTAssertNil(BackgroundMemorySummary.summarise([sample(5, fp: 80)], from: Date(timeIntervalSince1970: 100),
                                                       to: Date(timeIntervalSince1970: 200)))
    }

    /// MUTATION: drop `|| probe != nil` and a day with readings but no exit files nothing, so the quiet-day half of
    /// the comparison never reaches the hub.
    func testADayWithReadingsEarnsAReportEvenWithNoExit() {
        let probe = BackgroundMemorySummary(backgroundings: 4, warnings: 0, footprintMb: MemorySpread([90]),
                                            settledMb: nil, minHeadroomMb: nil)
        XCTAssertTrue(MetricKitTranslator.earnsReport(counts: [:], peakMB: 120, probe: probe))
        XCTAssertFalse(MetricKitTranslator.earnsReport(counts: [:], peakMB: 120, probe: nil), "a quiet day with no readings stays quiet")
    }

    /// The hub keeps unknown fields whole in `body`; these are the exact names anything reading it will look for.
    /// MUTATION: rename a CodingKey.
    func testTheProbeTravelsUnderTheseNames() throws {
        var r = CrashReport(kind: .exitCounts)
        r.backgroundMemory = BackgroundMemorySummary(backgroundings: 2, warnings: 1, footprintMb: MemorySpread([90, 100]),
                                                     settledMb: MemorySpread([80]), minHeadroomMb: 2500)
        let json = try XCTUnwrap(String(data: r.encoded(), encoding: .utf8))
        for key in ["background_memory", "footprint_mb", "settled_mb", "min_headroom_mb", "backgroundings", "warnings"] {
            XCTAssertTrue(json.contains("\"\(key)\""), "missing \(key) in \(json)")
        }
    }

    /// Readings survive the process ending (the whole point: the app is gone before MetricKit reports) and the log
    /// never grows without bound. MUTATION: drop the `removeFirst` trim, or write only in memory.
    func testTheLogSurvivesARelaunchAndIsBounded() {
        let name = "pp-memlog-\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        d.removePersistentDomain(forName: name)
        let log = MemorySampleLog(defaults: d)
        for i in 0..<(MemorySampleLog.cap + 20) { log.append(sample(Double(i), fp: i)) }
        let again = MemorySampleLog(defaults: d).all()
        XCTAssertEqual(again.count, MemorySampleLog.cap)
        XCTAssertEqual(again.last?.footprintMB, MemorySampleLog.cap + 19)
        XCTAssertEqual(again.first?.footprintMB, 20, "the oldest are the ones dropped")
        log.settleLast(77, after: Double(MemorySampleLog.cap + 19))
        XCTAssertEqual(MemorySampleLog(defaults: d).all().last?.settledMB, 77)
    }
}
