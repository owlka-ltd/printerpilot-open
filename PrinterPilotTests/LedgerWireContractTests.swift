import XCTest
@testable import PrinterPilot

/// "Declared but never populated" cannot hide here. A field on a Swift type proves nothing about anything filling it:
/// `LedgerAttempt.family` was declared, left out of `CodingKeys`, never assigned in `init(from:)`, and read by a caveat
/// that therefore could never appear. This test decodes a REAL hub answer and asserts that **every key on the wire either
/// lands on a populated property or is on `ignoredKeys` below, with a reason**. The next key the hub adds fails here until
/// somebody decides, instead of being silently thrown away for months.
///
/// WHERE THE KEYS COME FROM. `Fixtures/ledger-attempts-wire.json` is produced by the hub's own `Ledger`
/// (`hub/tests/ledger_wire_fixture.py`) and the hub fails a test if it goes stale or if any key in it is empty, so the
/// expected key set is never typed here and this file cannot agree with its own invention.
///
/// WHAT IT CANNOT SEE: a key whose property exists, is populated, and is then never READ by any screen (that is a
/// consumer question, not a decoding one); and the memberwise `init`, which hand-built test values use (the family bug
/// was in that too). It reflects with `Mirror`, so it needs the property name to be the camelCase of the wire key.
final class LedgerWireContractTests: XCTestCase {

    /// Keys the hub sends and the phone deliberately does not decode. Each is a recorded decision.
    static let ignoredKeys: [String: String] = [
        // ---- identity of the model and file: only meaningful once the CAD/project path opens attempts ----
        "project_revision": "no screen shows which project revision printed; the hub's CAD path does not open attempts yet",
        "model_ref": "no screen links a print to its model; the hub never fills it (162 of 162 null on 2025-07-20)",
        "cad_engine": "no screen shows the CAD engine; the hub does not fill it",
        "gcode_sha256": "a content hash for matching files; no screen shows a hash",
        "bed_mesh_sha256": "key into the mesh blob; the phone reads the mesh through /bed-mesh, and `bed_mesh_status` says whether there is one",
        "supersedes": "the previous version of a corrected row; the phone sees only current rows and `superseded_by`",
        // ---- timeline and print-side detail the Jobs screen derives from the recording instead ----
        "printer_job_id": "the printer's own job id, used by the hub to fold pieces together",
        "observed_from": "whether the hub watched the print begin; shown nowhere yet",
        "printer_started_at": "the printer's own start time; the screen uses `started_at`",
        "fragments": "ids of earlier pieces of the same print, already folded in by the hub",
        "events": "pause and unreachable spells; pauses now come through `pause_log`, the rest from the recording's flags",
        "restarts": "count of hub restarts during the print; shown nowhere yet",
        "unreachable_spells": "count of spells the hub could not see the printer; shown nowhere yet",
        "unreachable_s": "seconds the hub could not see the printer; shown nowhere yet",
        "wall_s": "wall-clock seconds; the screen computes duration from started/ended",
        "printing_s": "the printer's own printing seconds; the screen computes duration from started/ended",
        "printing_s_source": "says whether `printing_s` is the printer's or derived",
        // ---- nested ----
        "blessed_tuple.profiles_version": "slicer-profile version; only `orca_version` is shown",
        "blessed_tuple.schema_version": "internal schema version",
        "blessed_tuple.intent_map_version": "internal intent-map version",
        "pause_log[].ended_at": "when each pause ended; the summary row uses the hub's total `paused_s`, and the timeline marks the resume from the recording",
        "pause_log[].duration_s": "how long each pause lasted; the summary row uses the hub's total `paused_s`",
        "pause_log[].unwatched_s": "the blind-spot share of each pause; the hub rolls it up into `paused_unwatched_s` and `paused_has_blind_spot`",
        "commands[].approval_card_id": "which approval card allowed the command; the phone shows what was sent, not the card",
    ]

    /// Wire key -> Swift property, where it is not the plain camelCase.
    private static let renamed: [String: String] = ["blessed_tuple.orca_version": "orcaVersion"]

    private func rows() throws -> (raw: [[String: Any]], decoded: [LedgerAttempt]) {
        let url = try XCTUnwrap(Bundle(for: LedgerWireContractTests.self).url(forResource: "ledger-attempts-wire", withExtension: "json"),
                                "ledger-attempts-wire.json is not in the test bundle")
        let data = try Data(contentsOf: url)
        let raw = try XCTUnwrap(try JSONSerialization.jsonObject(with: data) as? [[String: Any]])
        return (raw, try HubCoding.decode([LedgerAttempt].self, from: data))
    }

    private static func camel(_ s: String) -> String {
        let p = s.split(separator: "_").map(String.init)
        return (p.first ?? "") + p.dropFirst().map { $0.prefix(1).uppercased() + $0.dropFirst() }.joined()
    }
    private static func unwrap(_ v: Any) -> Any? {
        let m = Mirror(reflecting: v)
        if m.displayStyle == .optional { return m.children.first?.value }
        return v
    }
    /// Populated: present, and not an empty collection.
    private static func populated(_ v: Any?) -> Bool {
        guard let v, let u = unwrap(v) else { return false }
        let m = Mirror(reflecting: u)
        if m.displayStyle == .collection || m.displayStyle == .dictionary { return m.children.count > 0 }
        return true
    }
    private static func rawPopulated(_ v: Any?) -> Bool {
        guard let v, !(v is NSNull) else { return false }
        if let a = v as? [Any] { return !a.isEmpty }
        if let d = v as? [String: Any] { return !d.isEmpty }
        if let s = v as? String { return !s.isEmpty }
        return true
    }
    private static func property(_ named: String, of value: Any) -> Any? {
        Mirror(reflecting: value).children.first { $0.label == named }?.value
    }

    /// Every (path, landed?) over all rows: a key lands if SOME row carries a real value and the decoded property is populated.
    private func audit() throws -> (landed: Set<String>, seen: Set<String>) {
        let (raw, decoded) = try rows()
        var landed = Set<String>(), seen = Set<String>()
        func visit(_ rawObj: [String: Any], _ value: Any, prefix: String) {
            for (k, rv) in rawObj {
                let path = prefix + k
                if Self.rawPopulated(rv) { seen.insert(path) }
                guard Self.rawPopulated(rv) else { continue }
                // nested record lists
                if let list = rv as? [[String: Any]] {
                    if let swiftList = Self.property(Self.camel(k), of: value).flatMap(Self.unwrap).map({ Mirror(reflecting: $0).children.map(\.value) }) {
                        if !swiftList.isEmpty { landed.insert(path) }
                        for (re, se) in zip(list, swiftList) { visit(re, se, prefix: path + "[].") }
                    }
                    continue
                }
                if k == "blessed_tuple", let obj = rv as? [String: Any] {
                    for (nk, nv) in obj where Self.rawPopulated(nv) {
                        let np = "blessed_tuple.\(nk)"
                        seen.insert(np)
                        let prop = Self.renamed[np] ?? Self.camel(nk)
                        if Self.populated(Self.property(prop, of: value)) { landed.insert(np) }
                    }
                    seen.remove("blessed_tuple"); continue
                }
                if Self.populated(Self.property(Self.renamed[path] ?? Self.camel(k), of: value)) { landed.insert(path) }
            }
        }
        for (r, d) in zip(raw, decoded) { visit(r, d, prefix: "") }
        return (landed, seen)
    }

    /// Fails with the NAME of each key that arrives and is dropped, and says what to do about it.
    /// REVERT: take any field out of `LedgerAttempt.CodingKeys` (or stop assigning it in `init(from:)`) and it is named here.
    func testEveryKeyTheHubSendsEitherLandsOrIsDeliberatelyIgnored() throws {
        let (landed, seen) = try audit()
        let dropped = seen.subtracting(landed).subtracting(Self.ignoredKeys.keys).sorted()
        XCTAssertTrue(dropped.isEmpty,
                      "the hub sends \(dropped) and the phone decodes nothing from it. Decode it, or add it to LedgerWireContractTests.ignoredKeys with a reason")
    }

    /// The ignore list must not rot: an entry that now lands (someone decoded it) or no longer exists on the wire is a
    /// stale decision, and a stale decision is how a list stops being read.
    func testTheIgnoreListHasNoStaleEntries() throws {
        let (landed, seen) = try audit()
        let nowDecoded = Self.ignoredKeys.keys.filter { landed.contains($0) }.sorted()
        XCTAssertTrue(nowDecoded.isEmpty, "\(nowDecoded) are on the ignore list but the phone now decodes them: remove them from the list")
        let gone = Self.ignoredKeys.keys.filter { !seen.contains($0) }.sorted()
        XCTAssertTrue(gone.isEmpty, "\(gone) are on the ignore list but the hub no longer sends them: remove them")
    }

    /// Guards the guard: the fixture has to be rich enough that the checks above mean something.
    func testTheFixtureIsNotVacuous() throws {
        let (landed, seen) = try audit()
        XCTAssertGreaterThan(seen.count, 60, "the hub's fixture has gone sparse")
        XCTAssertTrue(landed.contains("family"), "family must land: it is the field this test exists for")
        XCTAssertTrue(landed.contains("firmware_version"))
        XCTAssertTrue(landed.contains("materials[].spool_id"))
        XCTAssertTrue(landed.contains("blessed_tuple.orca_version"))
    }
}
