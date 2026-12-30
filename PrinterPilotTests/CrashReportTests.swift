import XCTest
@testable import PrinterPilot

/// What goes in a crash report, and -- the part that matters -- what provably does not.
final class CrashReportTests: XCTestCase {

    private func encodedString(_ r: CrashReport) throws -> String {
        String(decoding: try r.encoded(), as: UTF8.self)
    }

    // MARK: - No secrets in a payload

    func testTheSubstitutedExceptionMessageAndItsArgumentsNeverReachTheWire() throws {
        // MUTATION: return `composedMessage` or `arguments` from `redactedExceptionReason`.
        //
        // Apple's header only promises a reason object "MAY have SOME pieces redacted". `arguments` IS the
        // runtime values substituted into an exception message, and `composedMessage` is that message with
        // them already in it. An exception thrown while handling a hub token would carry it.
        //
        // The secrets below are the real shapes this product has: the hub pair token, a Bambu access code
        // and a path inside the customer's own Documents.
        let token = "pp_live_SECRETTOKEN123"
        let accessCode = "12345678"
        let path = "/Users/someone/Documents/PrinterPilot/private-model.3mf"

        let safe = CrashReport.redactedExceptionReason(
            className: "NSException",
            exceptionName: "NSInvalidArgumentException",
            exceptionType: "NSException",
            formatString: "Bad token %@ for printer at %@ opening %@",
            composedMessage: "Bad token \(token) for printer at \(accessCode) opening \(path)",
            arguments: [token, accessCode, path])

        var report = CrashReport(kind: .crash)
        report.exceptionName = safe.name
        report.exceptionClassName = safe.className
        report.exceptionReasonType = safe.type
        report.exceptionFormatString = safe.formatString
        let json = try encodedString(report.finalised())

        for secret in [token, accessCode, path] {
            XCTAssertFalse(json.contains(secret), "a secret reached the crash payload: \(secret)")
        }
        // And the safe half IS there, or the redaction would be "send nothing", which identifies no crash.
        XCTAssertTrue(json.contains("Bad token %@ for printer at %@ opening %@"),
                      "the unsubstituted format string is the throw site and must survive")
        XCTAssertTrue(json.contains("NSInvalidArgumentException"))
    }

    func testTheRedactionKeepsOnlyTheFourSafeFields() {
        let safe = CrashReport.redactedExceptionReason(
            className: "MyClass", exceptionName: "MyName", exceptionType: "MyType",
            formatString: "literal %@", composedMessage: "literal SECRET", arguments: ["SECRET"])
        XCTAssertEqual(safe.className, "MyClass")
        XCTAssertEqual(safe.name, "MyName")
        XCTAssertEqual(safe.type, "MyType")
        XCTAssertEqual(safe.formatString, "literal %@")
    }

    func testBlankExceptionFieldsBecomeNilRatherThanEmptyStrings() throws {
        // "" reads as "we looked and there was nothing", which is a different claim from "we did not look".
        let safe = CrashReport.redactedExceptionReason(
            className: "   ", exceptionName: "", exceptionType: nil,
            formatString: "\n", composedMessage: nil, arguments: nil)
        XCTAssertNil(safe.className)
        XCTAssertNil(safe.name)
        XCTAssertNil(safe.type)
        XCTAssertNil(safe.formatString)
    }

    // MARK: - The id, which is what makes retrying and re-reading safe

    func testTwoIdenticalReportsGetTheSameIDSoARebuildIsNotASecondCrash() {
        // MUTATION: hash a UUID, a Date, or the report WITHOUT clearing `id` first.
        //
        // `MXMetricManager.pastDiagnosticPayloads` still holds the payload on the next launch, so the same
        // crash is rebuilt every launch for ever. Equal content must give an equal id or the outbox cannot
        // tell "seen it" from "new", and one crash becomes one report per launch.
        var a = CrashReport(kind: .crash); a.signal = 11; a.build = "12"
        var b = CrashReport(kind: .crash); b.signal = 11; b.build = "12"
        XCTAssertEqual(a.finalised().id, b.finalised().id)
        XCTAssertFalse(a.finalised().id.isEmpty)
    }

    func testFinalisingTwiceDoesNotChangeTheID() {
        // The hash is taken with `id` cleared, so it cannot depend on itself.
        var r = CrashReport(kind: .hang); r.hangDurationMs = 3000
        let once = r.finalised()
        XCTAssertEqual(once.id, once.finalised().id)
    }

    func testDifferentCrashesGetDifferentIDs() {
        var a = CrashReport(kind: .crash); a.signal = 11
        var b = CrashReport(kind: .crash); b.signal = 6
        XCTAssertNotEqual(a.finalised().id, b.finalised().id)

        var c = CrashReport(kind: .crash); c.signal = 11
        var d = CrashReport(kind: .hang); d.signal = 11
        XCTAssertNotEqual(c.finalised().id, d.finalised().id, "the kind is part of what a report IS")
    }

    func testTheIDIsHexSoItIsAlsoASafeFileName() {
        // The outbox names a file `<id>.json`. A colon or a slash in there would be a different bug entirely.
        let id = CrashReport(kind: .crash).finalised().id
        XCTAssertEqual(id.count, 64)
        XCTAssertTrue(id.allSatisfy { $0.isHexDigit }, id)
    }

    // MARK: - The wire format is the hub's, not Swift's

    func testTheKeysAreTheHubsSnakeCaseNames() throws {
        // MUTATION: drop a CodingKey, or swap the explicit keys for a key-encoding strategy.
        //
        // These exact strings are what `hub/printerpilot_hub/crashes.py` validates and stores. A rename here
        // is silent: the hub keeps every field it does not recognise, so the report would still be accepted
        // and would simply stop saying which build crashed.
        var r = CrashReport(kind: .crash)
        r.occurredAt = "2026-10-05T09:00:00Z"
        r.appVersion = "1.0"; r.build = "12"; r.osVersion = "26.1"; r.device = "iPhone17,1"
        r.terminationReason = "SIGSEGV"; r.hangDurationMs = 1; r.launchDurationMs = 2
        r.exitCounts = ["watchdog": 1]; r.exceptionFormatString = "x"
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.finalised().encoded()) as? [String: Any])

        for key in ["id", "kind", "occurred_at", "app_version", "build", "os_version", "device",
                    "termination_reason", "hang_duration_ms", "launch_duration_ms", "exit_counts",
                    "exception_format_string"] {
            XCTAssertNotNil(obj[key], "the hub expects the key `\(key)`")
        }
        XCTAssertEqual(obj["kind"] as? String, "crash")
    }

    func testEveryKindSpellsItselfTheWayTheHubExpects() {
        // The hub refuses an unknown `kind` with a 422, which under the sender's hold-everything rule means
        // the report sits in the outbox for ever. So the two lists must agree exactly.
        XCTAssertEqual(Set(CrashReport.Kind.allCases.map(\.rawValue)),
                       ["crash", "hang", "launch_hang", "cpu_exception", "disk_write_exception", "exit_counts", "ignored_tap"])
    }

    // MARK: - Call stacks

    func testAStackIsCarriedAsStructuredJSONNotAStringOfJSON() throws {
        let tree = Data(#"{"callStacks":[{"threadAttributed":true,"callStackRootFrames":[{"binaryName":"PrinterPilot","offsetIntoBinaryTextSegment":12345}]}]}"#.utf8)
        let parsed = CrashReport.stack(fromJSON: tree)
        XCTAssertFalse(parsed.truncated)

        var r = CrashReport(kind: .crash)
        r.callStack = parsed.stack
        let bytes = try r.encoded()
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: bytes) as? [String: Any])
        let stack = try XCTUnwrap(obj["call_stack"] as? [String: Any])
        let stacks = try XCTUnwrap(stack["callStacks"] as? [[String: Any]])
        let frames = try XCTUnwrap(stacks.first?["callStackRootFrames"] as? [[String: Any]])
        XCTAssertEqual(frames.first?["binaryName"] as? String, "PrinterPilot")
        let text = String(decoding: bytes, as: UTF8.self)
        XCTAssertTrue(text.contains("\"offsetIntoBinaryTextSegment\":12345"), text)

        // NOT a test of the integer path, and an earlier version of this claimed to be one. A SMALL whole
        // number survives a trip through `Double` unchanged — Swift's `JSONEncoder` writes `Double(12345)`
        // as `12345`, not `12345.0` — so no assertion here can tell the two encodings apart.
        // `testASixtyFourBitStackAddressSurvivesExactly` is the test that actually pins it, because its
        // fixture is outside the range `Double` represents exactly. This one pins the SHAPE: that a stack
        // arrives as structured JSON rather than a string with JSON inside it.
    }

    func testASixtyFourBitStackAddressSurvivesExactly() throws {
        // MUTATION: in `CrashReport.JSONValue.encode`, send the `.int` case through `Double` — or decode Double before
        // Int64 in `init(from:)`.
        //
        // A `Double` holds integers exactly only below 2^53. A stack frame's `address` is a full 64-bit
        // value, so routed through Double its low bits are silently rounded away and the frame symbolicates
        // to the WRONG line. That is worse than having no stack at all: it is a wrong answer that looks like
        // a right one, and the entire point of this feature is being able to trust the answer.
        let address: Int64 = 6_171_354_063_148_654_593        // > 2^53, and odd, so rounding is visible
        XCTAssertNotEqual(Int64(Double(address)), address, "the fixture must be outside Double's exact range")

        let tree = Data(#"{"callStacks":[{"callStackRootFrames":[{"address":6171354063148654593}]}]}"#.utf8)
        var r = CrashReport(kind: .crash)
        r.callStack = CrashReport.stack(fromJSON: tree).stack
        let text = String(decoding: try r.encoded(), as: UTF8.self)
        XCTAssertTrue(text.contains("\"address\":6171354063148654593"), text)
    }

    func testAnEnormousStackIsTruncatedRatherThanLettingTheHubRefuseTheWholeReport() {
        // MUTATION: remove the `maxStackBytes` check.
        //
        // The hub refuses anything over 512 KB. Under the sender's hold-everything rule a refused report is
        // never delivered and never dropped — so it would sit in the outbox for ever. Cutting the stack here
        // keeps a report that says what crashed.
        //
        // This fixture has no `callStacks` array, so it is the fall-back case: a bare marker.
        let huge = Data((#"{"blob":""# + String(repeating: "x", count: CrashReport.maxStackBytes) + #""}"#).utf8)
        let parsed = CrashReport.stack(fromJSON: huge)
        XCTAssertTrue(parsed.truncated)
        XCTAssertNotNil(parsed.stack, "a truncated stack still leaves a marker, not nothing")
    }

    /// An oversized tree whose ATTRIBUTED thread is deliberately not the first one.
    private func oversizedTreeWithAttributedThreadSecond() -> Data {
        let padding = String(repeating: #"{"binaryName":"UIKitCore","address":1}, "#,
                             count: CrashReport.maxStackBytes / 40)
        return Data((#"{"callStacks":[{"callStackRootFrames":["# + padding
                     + #"{"binaryName":"innocent","address":2}]},"#
                     + #"{"threadAttributed":true,"callStackRootFrames":["#
                     + #"{"binaryName":"PrinterPilot","address":4370567168}]}]}"#).utf8)
    }

    func testAnOversizedTreeKeepsTheATTRIBUTEDThreadNotWhicheverCameFirst() throws {
        // MUTATION: in `keepingOnlyTheAttributedCallStack`, take `stacks.first` instead of searching for
        // `threadAttributed`.
        //
        // TWO FALSE COMMENTS DIED HERE. The first version replaced an oversized tree with
        // `{"truncated_bytes": N}` while claiming "the top frames [are] intact" — a byte count names no
        // crash, so the report would arrive and still be unreadable, the exact state this feature exists to
        // end. The second version kept `callStacks[0]` and claimed MetricKit puts the crashing thread first.
        // **THE SDK DOES NOT SAY THAT.** `MXCallStackTree.h` documents no order at all, and
        // `threadAttributed` appears in no header.
        //
        // So the fixture puts the attributed thread SECOND, behind enough padding to breach the cap. Keeping
        // the wrong thread is not a cosmetic error: it leaves a report that arrives, looks complete, and
        // describes something that did not crash.
        let tree = oversizedTreeWithAttributedThreadSecond()
        XCTAssertGreaterThan(tree.count, CrashReport.maxStackBytes, "the fixture must exceed the cap")

        let parsed = CrashReport.stack(fromJSON: tree)
        XCTAssertTrue(parsed.truncated)

        var r = CrashReport(kind: .crash)
        r.callStack = parsed.stack
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.encoded()) as? [String: Any])
        let stack = try XCTUnwrap(obj["call_stack"] as? [String: Any])
        let stacks = try XCTUnwrap(stack["callStacks"] as? [[String: Any]])

        XCTAssertEqual(stacks.count, 1, "one stack kept, the rest dropped")
        XCTAssertEqual(stacks[0]["threadAttributed"] as? Bool, true, "and it is the ATTRIBUTED thread")
        let frames = try XCTUnwrap(stacks[0]["callStackRootFrames"] as? [[String: Any]])
        XCTAssertEqual(frames.first?["binaryName"] as? String, "PrinterPilot",
                       "the innocent thread must not be the one kept")
        XCTAssertEqual(stack["call_stacks_dropped"] as? Int, 1, "and it says what it dropped")
        XCTAssertEqual(stack["kept_attributed_thread"] as? Bool, true, "and whether it found the right one")
        XCTAssertNil(stack["truncated_bytes"], "a kept stack is not the bare-marker case")
    }

    func testWithNoAttributedThreadItSaysSoRatherThanImplyingItFoundOne() throws {
        // MUTATION: hard-code `kept_attributed_thread` to true.
        //
        // `threadAttributed` is not an API, so a payload may not carry it. Falling back to the first stack is
        // the right behaviour — but the report must SAY the thread is a guess, or a reader trusts a stack
        // that was picked by position.
        let padding = String(repeating: #"{"binaryName":"UIKitCore","address":1}, "#,
                             count: CrashReport.maxStackBytes / 40)
        let tree = Data((#"{"callStacks":[{"callStackRootFrames":[{"binaryName":"guessed","address":9}]},"#
                         + #"{"callStackRootFrames":["# + padding
                         + #"{"binaryName":"other","address":2}]}]}"#).utf8)
        XCTAssertGreaterThan(tree.count, CrashReport.maxStackBytes)

        var r = CrashReport(kind: .crash)
        r.callStack = CrashReport.stack(fromJSON: tree).stack
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.encoded()) as? [String: Any])
        let stack = try XCTUnwrap(obj["call_stack"] as? [String: Any])
        XCTAssertEqual(stack["kept_attributed_thread"] as? Bool, false,
                       "no attributed thread was found, and the report must not pretend otherwise")
        let stacks = try XCTUnwrap(stack["callStacks"] as? [[String: Any]])
        let frames = try XCTUnwrap(stacks[0]["callStackRootFrames"] as? [[String: Any]])
        XCTAssertEqual(frames.first?["binaryName"] as? String, "guessed", "it falls back to the first")
    }

    func testAnAbsurdlyLargeTreeIsNotEvenParsed() {
        // A sanity ceiling well above `maxStackBytes`: a refusal to do absurd work, not the size policy.
        // Asserted via the marker, which is the only observable difference.
        let absurd = Data((#"{"callStacks":[{"x":""# + String(repeating: "y", count: CrashReport.maxStackBytes * 17) + #""}]}"#).utf8)
        let parsed = CrashReport.stack(fromJSON: absurd)
        XCTAssertTrue(parsed.truncated)
        XCTAssertNotNil(parsed.stack, "even then a marker goes, so the report still names its build and signal")
    }

    func testNoStackAtAllIsNil() {
        XCTAssertNil(CrashReport.stack(fromJSON: nil).stack)
        XCTAssertNil(CrashReport.stack(fromJSON: Data()).stack)
        XCTAssertNil(CrashReport.stack(fromJSON: Data("not json".utf8)).stack)
    }

    func testAStackShapeNobodyExpectedIsKeptWholeRatherThanDropped() throws {
        // Apple documents the tree's shape in prose and may change it. Decoding into a fixed model would mean
        // the one crash whose stack we most need — the one in the unexpected shape — arrives empty.
        let odd = Data(#"{"brandNew":[1,2.5,null,true,"s",{"deep":{"deeper":[]}}]}"#.utf8)
        let parsed = CrashReport.stack(fromJSON: odd)
        var r = CrashReport(kind: .crash)
        r.callStack = parsed.stack
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: r.encoded()) as? [String: Any])
        let kept = try XCTUnwrap(obj["call_stack"] as? [String: Any])
        XCTAssertEqual((kept["brandNew"] as? [Any])?.count, 6)
    }

    func testAReportRoundTripsThroughDiskEncoding() throws {
        // The outbox writes with `encoded()` and reads with a plain decoder; a field that encodes but does not
        // decode would be a report that can be queued and never sent.
        var r = CrashReport(kind: .crash)
        r.signal = 11; r.exceptionType = 1; r.build = "12"; r.isTestFlight = true
        r.exitCounts = ["watchdog": 3]
        r.callStack = CrashReport.stack(fromJSON: Data(#"{"a":[1]}"#.utf8)).stack
        let finalised = r.finalised()
        let back = try JSONDecoder().decode(CrashReport.self, from: try finalised.encoded())
        XCTAssertEqual(back, finalised)
    }
}
