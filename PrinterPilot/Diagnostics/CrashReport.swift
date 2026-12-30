import Foundation
import CryptoKit

/// One crash, hang or abnormal exit, in the shape the hub stores it.
///
/// NOTHING HERE TOUCHES MetricKit. That is deliberate and it is the only way any of this can be tested: an
/// `MXCrashDiagnostic` has no public initialiser, so a test cannot make one. `MetricKitTranslator` reads the
/// MetricKit objects and fills this in; everything that decides WHAT IS SENT -- including every redaction --
/// is a pure function over plain values and is tested directly.
///
/// THE KEYS ARE snake_case ON PURPOSE. They are the hub's wire format (`hub/printerpilot_hub/crashes.py`),
/// not Swift's. Written out longhand rather than via a key-encoding strategy because the hub's validator
/// names these exact strings and a strategy change elsewhere must not be able to rename them.
struct CrashReport: Codable, Equatable, Sendable {

    /// What kind of report this is. `exitCounts` is not a diagnostic: watchdog terminations and
    /// out-of-memory kills exist in MetricKit only as COUNTERS on `MXAppExitMetric`, with no call stack at
    /// all, so they travel as their own kind rather than as a crash with an empty stack.
    enum Kind: String, Codable, Sendable, CaseIterable {
        case crash
        case hang
        case launchHang = "launch_hang"
        case cpuException = "cpu_exception"
        case diskWriteException = "disk_write_exception"
        case exitCounts = "exit_counts"
        /// Not MetricKit: a close button tapped again more than a second after its first tap, with the screen still open
        /// (`CloseTapWatch`). Carries `breadcrumbs`. Added after the user's recording of a camera X that ignored him.
        case ignoredTap = "ignored_tap"
    }

    /// A tree bigger than this is reduced and `callStackTruncated` is set. The hub refuses a report over
    /// 512 KB, so a stack that would breach that must be cut HERE: under the sender's hold-everything rule a
    /// refused report is never delivered AND never dropped, so it would sit in the outbox for ever.
    ///
    /// What survives is ONE call stack -- the attributed thread where the payload identifies one, see
    /// `keepingOnlyTheAttributedCallStack`. It is only a bare byte count when even that one will not fit.
    static let maxStackBytes = 192 * 1024

    // MARK: Identity

    /// A content hash of everything else in the report. Two things depend on it:
    ///
    /// 1. **Retrying is safe.** The hub's primary key is this id, so a delivery whose 2xx answer was lost can
    ///    be retried and stored once.
    /// 2. **Re-reading MetricKit is safe.** `MXMetricManager.pastDiagnosticPayloads` still contains a payload
    ///    on the NEXT launch, so draining it every launch would report the same crash for ever. Identical
    ///    input gives an identical id, which the outbox already knows it has sent.
    ///
    /// Hex, with no prefix, so it is also a safe file name.
    var id: String = ""

    var kind: Kind
    /// When the diagnostic payload's window ended (ISO 8601). MetricKit gives a 24-hour window, not a moment.
    var occurredAt: String?

    // MARK: Which build, which phone
    //
    // Taken from the diagnostic's OWN `MXMetaData` wherever there is one, never from the running app. A
    // payload can span an app update, and "which build crashed" is the first question asked -- answering it
    // with the build that happens to be installed now would be confidently wrong.

    var appVersion: String?
    var build: String?
    var osVersion: String?
    var device: String?
    var architecture: String?
    var isTestFlight: Bool?
    var lowPowerMode: Bool?

    // MARK: Crash detail

    var exceptionType: Int?
    var exceptionCode: Int?
    var signal: Int?
    var terminationReason: String?
    var virtualMemoryRegionInfo: String?

    /// The safe half of `MXCrashDiagnosticObjectiveCExceptionReason`. See `redactedExceptionReason`.
    var exceptionName: String?
    var exceptionClassName: String?
    var exceptionReasonType: String?
    var exceptionFormatString: String?

    // MARK: Hangs, launches, exits

    var hangDurationMs: Double?
    var launchDurationMs: Double?
    var exitCounts: [String: Int]?
    /// The OS's own memory figures for the same 24 hours, in MiB (the unit `footprint(1)` and jetsam use), on an
    /// `exit_counts` report only. `peakMemoryMb` is the most the app ever held; `suspendedMemoryMb` is the average
    /// it held WHILE SUSPENDED, which is the number iOS weighs when it picks a background app to end. Added after
    /// 14 `memory_pressure` exits in a day arrived with nothing to say how big the app had been.
    var peakMemoryMb: Double?
    var suspendedMemoryMb: Double?
    /// What the on-device probe measured over the same window: footprint at each trip to the background, the settled
    /// figure two seconds later, and the headroom iOS reported. See `MemorySample`.
    var backgroundMemory: BackgroundMemorySummary?

    // MARK: An ignored tap (`ignored_tap` only)

    /// Which control, as a fixed name from the code ("camera.close").
    var ignoredControl: String?
    /// How long the first tap had gone unanswered when the next one arrived.
    var ignoredForMs: Int?
    /// The interface's recent steps (`UIBreadcrumbs`): event names and monotonic milliseconds, nothing else.
    var breadcrumbs: [Breadcrumb]?

    // MARK: The stack

    /// `MXCallStackTree.JSONRepresentation()`, parsed, so the hub stores structured JSON rather than a string
    /// with JSON inside it. Carries binary image names, UUIDs and offsets for off-device symbolication.
    var callStack: JSONValue?
    var callStackTruncated: Bool?

    enum CodingKeys: String, CodingKey {
        case id, kind
        case occurredAt = "occurred_at"
        case appVersion = "app_version"
        case build
        case osVersion = "os_version"
        case device
        case architecture
        case isTestFlight = "is_testflight"
        case lowPowerMode = "low_power_mode"
        case exceptionType = "exception_type"
        case exceptionCode = "exception_code"
        case signal
        case terminationReason = "termination_reason"
        case virtualMemoryRegionInfo = "virtual_memory_region_info"
        case exceptionName = "exception_name"
        case exceptionClassName = "exception_class_name"
        case exceptionReasonType = "exception_reason_type"
        case exceptionFormatString = "exception_format_string"
        case hangDurationMs = "hang_duration_ms"
        case launchDurationMs = "launch_duration_ms"
        case exitCounts = "exit_counts"
        case peakMemoryMb = "peak_memory_mb"
        case suspendedMemoryMb = "suspended_memory_mb"
        case backgroundMemory = "background_memory"
        case ignoredControl = "ignored_control"
        case ignoredForMs = "ignored_for_ms"
        case breadcrumbs
        case callStack = "call_stack"
        case callStackTruncated = "call_stack_truncated"
    }

    init(kind: Kind) { self.kind = kind }

    // MARK: - Redaction

    /// The ONLY part of an Objective-C exception reason that may be sent, and the reason this is a function
    /// rather than four assignments at the call site.
    ///
    /// **`arguments` and `composedMessage` are dropped and must stay dropped.** Apple's own header says a
    /// reason object "**may** have some pieces redacted to avoid exposing sensitive user data" -- *may* and
    /// *some*, which is not a guarantee, and this product's crash path must not rely on one. `arguments` is
    /// documented as the values substituted into the message, and `composedMessage` is that same message with
    /// those values already in it. An exception thrown while handling a hub token, a printer access code or a
    /// file path in the customer's Documents would carry it in one or both.
    ///
    /// `formatString` is the message BEFORE substitution, so it is the developer's own literal and carries no
    /// runtime value. That is what gets sent, and it is enough to identify the throw site.
    ///
    /// Takes the dangerous fields as parameters even though it discards them, so that a test can pass a
    /// secret in and prove it does not come out. A function that never saw them could not prove anything.
    static func redactedExceptionReason(
        className: String?, exceptionName: String?, exceptionType: String?,
        formatString: String?, composedMessage: String?, arguments: [String]?
    ) -> (name: String?, className: String?, type: String?, formatString: String?) {
        _ = composedMessage      // deliberately discarded: carries substituted argument values
        _ = arguments            // deliberately discarded: IS the argument values
        return (exceptionName.nonEmpty, className.nonEmpty, exceptionType.nonEmpty, formatString.nonEmpty)
    }

    /// A call stack tree's JSON, parsed and size-capped. `nil` when there is nothing usable.
    static func stack(fromJSON data: Data?) -> (stack: JSONValue?, truncated: Bool) {
        guard let data, !data.isEmpty else { return (nil, false) }
        // A sanity ceiling before the parse, so a pathological tree is never decoded just to be thrown away.
        // Deliberately far above `maxStackBytes`: this is a refusal to do absurd work, not the size policy.
        guard data.count <= maxStackBytes * 16 else {
            return (.object(["truncated_bytes": .int(Int64(data.count))]), true)
        }
        guard let value = try? JSONDecoder().decode(JSONValue.self, from: data) else { return (nil, false) }
        if data.count <= maxStackBytes { return (value, false) }

        // Over the cap: keep ONE call stack and drop the rest, because a stack that names the crash is worth
        // far more than a byte count. Only if even that one will not fit does this fall back to a bare
        // marker; a tree with no `callStacks` array lands there too.
        //
        // It never cuts the BYTES: a half-cut JSON document does not parse, and a report the hub refuses for
        // size is a report nobody ever reads.
        if let trimmed = keepingOnlyTheAttributedCallStack(value),
           let size = try? JSONEncoder().encode(trimmed).count, size <= maxStackBytes {
            return (trimmed, true)
        }
        return (.object(["truncated_bytes": .int(Int64(data.count))]), true)
    }

    /// The tree reduced to the ONE call stack worth keeping, or `nil` when there is no `callStacks` array to
    /// reduce. Every other top-level key is kept: they are small, and they are the tree's own description of
    /// itself. `call_stacks_dropped` and `kept_attributed_thread` record what was done, so a reader is never
    /// guessing whether they are looking at the right thread.
    ///
    /// WHICH STACK, AND WHY THIS IS NOT "THE FIRST ONE". An earlier version took `callStacks[0]` and said
    /// MetricKit puts the crashing thread first. **The SDK does not promise that.** `MXCallStackTree.h` says
    /// only that a tree is "organized into individual groups of call stacks" which "can be organized into a
    /// single callstack for the entire application, or broken up into callstacks associated with individual
    /// threads" -- nothing about order. `threadAttributed` is a field observed in the JSON and is named in no
    /// header at all, so it is not an API either.
    ///
    /// So this LOOKS for `threadAttributed == true` and uses position only as a fallback. Being wrong here is
    /// not cosmetic: keeping the wrong thread on an oversized crash leaves a report that arrives, looks
    /// complete, and describes something that did not crash.
    private static func keepingOnlyTheAttributedCallStack(_ value: JSONValue) -> JSONValue? {
        guard case .object(var fields) = value,
              case .array(let stacks)? = fields["callStacks"],
              stacks.count > 1 else { return nil }

        let attributed = stacks.first { stack in
            guard case .object(let s) = stack, case .bool(true)? = s["threadAttributed"] else { return false }
            return true
        }
        guard let kept = attributed ?? stacks.first else { return nil }
        fields["callStacks"] = .array([kept])
        fields["call_stacks_dropped"] = .int(Int64(stacks.count - 1))
        fields["kept_attributed_thread"] = .bool(attributed != nil)
        return .object(fields)
    }

    // MARK: - Finalising

    /// The report with `id` set to the hash of its own contents. Call this exactly once, last.
    ///
    /// The hash is taken over a canonical encoding with `id` cleared, so it cannot depend on itself and does
    /// not change when the same report is rebuilt on a later launch.
    func finalised() -> CrashReport {
        var copy = self
        copy.id = ""
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let bytes = (try? encoder.encode(copy)) ?? Data(String(describing: self).utf8)
        copy.id = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        return copy
    }

    /// The bytes to POST. Encoded here so the sender has one job.
    func encoded() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(self)
    }

    // MARK: - JSON passthrough

    /// Just enough JSON to carry a call stack tree through `Codable` without inventing a schema for it.
    ///
    /// MetricKit hands the tree over as JSON bytes whose shape Apple documents only in prose and is free to
    /// change. Decoding it into a fixed Swift model would mean a tree in an unexpected shape is DROPPED, and
    /// the one crash whose stack we most need is the one in the shape nobody expected. This keeps whatever
    /// arrives.
    ///
    /// NESTED INSIDE `CrashReport`, AND THAT IS NOT TIDINESS. It was a top-level `JSONValue`, and
    /// `PrinterPilot/Hub/HubModels.swift` has declared a top-level `JSONValue` since long before this
    /// feature. Two top-level types of one name in one module make EVERY use of the name ambiguous, so the
    /// app target stopped type-checking — in `HubModels` and `PrinterCommandModel` and `ConsoleView`, none of
    /// which this feature touches. `HubModels`' is the older name and is used across the hub client, the
    /// console and the command model; this one is an implementation detail of the crash payload and is the
    /// one that had to move.
    ///
    /// The wire format is UNAFFECTED: `encode(to:)` writes into a `singleValueContainer`, so no type name has
    /// ever appeared in the JSON, and the hub's stored shape does not move.
    ///
    /// **A per-file `swiftc -typecheck` cannot catch this class of defect** and it is how this got through:
    /// a collision only exists relative to the other files in the module, so the check has to compile the
    /// whole target's source list. `docs/HUB-API-CONTRACT.md` is not the place for that; the command is in
    /// `scripts/typecheck_app_target.sh`.
    enum JSONValue: Codable, Equatable, Sendable {
        case null
        case bool(Bool)
        /// Integers get their OWN case, and it is not pedantry — see `encode(to:)`.
        case int(Int64)
        case number(Double)
        case string(String)
        case array([JSONValue])
        case object([String: JSONValue])

        init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            if c.decodeNil() { self = .null; return }
            if let v = try? c.decode(Bool.self) { self = .bool(v); return }
            // Int64 BEFORE Double, deliberately. A 64-bit stack address does not fit exactly in a Double,
            // and this is the one field a crash report exists to carry accurately.
            if let v = try? c.decode(Int64.self) { self = .int(v); return }
            if let v = try? c.decode(Double.self) { self = .number(v); return }
            if let v = try? c.decode(String.self) { self = .string(v); return }
            if let v = try? c.decode([JSONValue].self) { self = .array(v); return }
            if let v = try? c.decode([String: JSONValue].self) { self = .object(v); return }
            throw DecodingError.dataCorruptedError(in: c, debugDescription: "Unsupported JSON value.")
        }

        func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            switch self {
            case .null: try c.encodeNil()
            case .bool(let v): try c.encode(v)
            case .int(let v):
                // AN ADDRESS MUST SURVIVE EXACTLY. `Double` holds integers exactly only below 2^53, and a
                // stack frame's `address` is a full 64-bit value — 0x00000001045a8000 is already 4.4 billion
                // and real addresses run far higher. Routed through Double the low bits are silently rounded
                // away and the frame symbolicates to the wrong line, which is worse than having no stack: it
                // is a wrong answer that looks like a right one.
                try c.encode(v)
            case .number(let v):
                // A genuine fractional number. Whole values that arrived as Doubles are still written as
                // integers so a count does not read as `3.0` on the hub.
                if v == v.rounded(), abs(v) < 9_007_199_254_740_992 { try c.encode(Int64(v)) } else { try c.encode(v) }
            case .string(let v): try c.encode(v)
            case .array(let v): try c.encode(v)
            case .object(let v): try c.encode(v)
            }
        }
    }
}

private extension Optional where Wrapped == String {
    /// Trimmed, or nil when there is nothing there. An empty string in a report reads as "we looked and found
    /// nothing", which is a different claim from "we did not look".
    var nonEmpty: String? {
        guard let s = self?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty else { return nil }
        return s
    }
}
