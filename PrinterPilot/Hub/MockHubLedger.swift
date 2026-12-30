import Foundation

/// What the demo hub says its print ledger holds. Shaped like a real hub's records, including the awkward ones:
///  * `sv08-0931` is a fully recorded finished print: nozzle, filament, estimate, a captured bed reading.
///  * `u1-0416` is a print that failed: pauses, a stop, approvals, and a bed the hub could not read at the start.
///  * `a1-0210` has NO attempt, like most of a real customer's history, which predates the ledger entirely.
///  * the two running prints have open attempts (no ending yet).
/// The numbers are invented for the demo; the SHAPE (which fields exist, which are absent) is the hub's own.
extension MockHub {
    static func fixtureAttempts(now: Date) -> [String: [LedgerAttempt]] {
        func at(_ job: String, _ offset: TimeInterval) -> Date {
            now.addingTimeInterval(-(jobs[job]?.startedAgo ?? 0) + offset)
        }
        let benchy = LedgerAttempt(
            attemptId: "01MOCKBENCHY", printerId: "sv08-max", startedAt: at("sv08-0931", 0), endedAt: at("sv08-0931", 5_400),
            outcome: "success", source: "imported_gcode", brand: "Sovol", model: "SV08 Max", firmwareVersion: "Klipper v0.12.0",
            nozzleDiameter: 0.4, nozzleType: "hardened steel", chamberTempAtStart: 34, recordingId: "sv08-0931",
            bedMeshStatus: "captured", settingsSha256: "9f2c4ab1", settingsStatus: "captured", orcaVersion: "2.3.1", interventions: 0, interventionLog: [],
            materials: [.init(slot: "0", type: "PETG", brand: "Polymaker", colour: "#E8E8EC", spoolId: nil)],
            commands: [.init(at: at("sv08-0931", 1_900), action: "speed", args: ["pct": .number(90)],
                             stateBefore: "printing", result: "sent (200)")],
            etaPredictions: [.init(at: at("sv08-0931", 30), predictedFinish: at("sv08-0931", 4_800), method: "printer"),
                             .init(at: at("sv08-0931", 3_000), predictedFinish: at("sv08-0931", 5_250), method: "printer")])
        let stand = LedgerAttempt(
            attemptId: "01MOCKSTAND", printerId: "u1", startedAt: at("u1-0416", 0), endedAt: at("u1-0416", 7_800),
            outcome: "failed", brand: "Snapmaker", model: "U1", nozzleDiameter: 0.4, nozzleType: "brass",
            chamberTempAtStart: 31, failureClass: "adhesion", failedAtLayer: 156, failedAtHeightMm: 31.2,
            recordingId: "u1-0416", bedMeshStatus: "unreachable", interventions: 2,
            interventionLog: [.init(at: at("u1-0416", 5_100), kind: "approval"), .init(at: at("u1-0416", 7_700), kind: "approval")],
            materials: [.init(slot: "0", type: "PLA", brand: nil, colour: "#FFFFFF", spoolId: nil),
                        .init(slot: "1", type: "PLA", brand: nil, colour: "#E04848", spoolId: nil)],
            commands: [.init(at: at("u1-0416", 4_800), action: "pause", args: nil, stateBefore: "printing", result: "sent (200)"),
                       .init(at: at("u1-0416", 5_000), action: "speed", args: ["pct": .number(70)], stateBefore: "paused",
                             result: "confirm_required (428)"),
                       .init(at: at("u1-0416", 5_100), action: "speed", args: ["pct": .number(70)], stateBefore: "paused",
                             result: "sent (200)"),
                       .init(at: at("u1-0416", 7_700), action: "stop", args: nil, stateBefore: "paused", result: "sent (200)")],
            etaPredictions: [.init(at: at("u1-0416", 20), predictedFinish: at("u1-0416", 9_000), method: "printer")])
        let sv08Running = LedgerAttempt(
            attemptId: "01MOCKRUN1", printerId: "sv08-max", startedAt: at("sv08-0932", 0), brand: "Sovol", model: "SV08 Max",
            nozzleDiameter: 0.4, nozzleType: "hardened steel", bedMeshStatus: "unsupported",
            materials: [.init(slot: "0", type: "PLA", brand: nil, colour: "#4FD8E2", spoolId: nil)],
            etaPredictions: [.init(at: at("sv08-0932", 60), predictedFinish: now.addingTimeInterval(14_400), method: "printer")])
        let u1Running = LedgerAttempt(
            attemptId: "01MOCKRUN2", printerId: "u1", startedAt: at("u1-0417", 0), brand: "Snapmaker", model: "U1",
            // Four extruders that are not all the same: the real hub records `ambiguous`, not a nozzle and not nothing.
            nozzleStatus: "ambiguous", bedMeshStatus: "not_recorded",
            materials: [.init(slot: "0", type: "PLA", brand: nil, colour: "#FF7FB0", spoolId: nil),
                        .init(slot: "1", type: "PLA", brand: nil, colour: "#1A1A1F", spoolId: nil),
                        .init(slot: "2", type: "PLA", brand: nil, colour: "#F2CF52", spoolId: nil),
                        .init(slot: "3", type: "PLA", brand: nil, colour: "#4FD17E", spoolId: nil)])
        return ["sv08-max": [sv08Running, benchy], "u1": [u1Running, stand]]
    }

    /// A shallow bowl across a 500 mm bed: higher at the edges, lowest near the middle.
    static func fixtureMesh() -> BedMesh {
        let n = 9
        let rows: [[Double]] = (0..<n).map { y in
            (0..<n).map { x in
                let dx = Double(x) / Double(n - 1) - 0.5, dy = Double(y) / Double(n - 1) - 0.5
                return (dx * dx + dy * dy) * 0.5 - 0.05 + 0.012 * Double(x - y) / Double(n)
            }
        }
        return BedMesh(heights: rows, minXY: [0, 0], maxXY: [500, 500], profileName: "default")
    }

    func ledgerAttempts(printerId: String) async throws -> [LedgerAttempt] {
        var list = MockHub.fixtureAttempts(now: now)[printerId] ?? []
        if MockOwnerSized.on, printerId == "sv08-max" { list = MockOwnerSized.attempts(now: now, keeping: list) }
        return list.map(applyingAnswer)
    }

    private func applyingAnswer(_ a: LedgerAttempt) -> LedgerAttempt {
        guard let ans = usableAnswers[a.attemptId] else { return a }
        var b = a; b.usableObjects = ans.usable; b.attemptedObjects = ans.attempted
        return b
    }

    func setUsableParts(attemptId: String, usable: Int, attempted: Int) async throws -> LedgerAttempt {
        guard var a = MockHub.fixtureAttempts(now: now).values.flatMap({ $0 }).first(where: { $0.attemptId == attemptId })
        else { throw HubError.notFound }
        guard attempted >= 1, usable >= 0, usable <= attempted else {
            throw HubError.unprocessable(PairingFailure(reason: "Usable cannot be more than attempted.", fix: "Send whole numbers."))
        }
        usableAnswers[attemptId] = (usable, attempted)
        a.usableObjects = usable; a.attemptedObjects = attempted
        return a
    }

    /// What a real A1 print was sliced with, trimmed to the keys a person recognises. Only the finished SV08 print has any.
    static var fixtureSettings: [String: Any] { [
        "layer_height": "0.2", "initial_layer_print_height": "0.2", "wall_loops": 3, "sparse_infill_density": "15%",
        "sparse_infill_pattern": "gyroid", "top_shell_layers": 5, "bottom_shell_layers": 4, "enable_support": 0,
        "brim_type": "no_brim", "nozzle_temperature": [220], "hot_plate_temp": [60], "outer_wall_speed": 120,
        "sparse_infill_speed": 200, "enable_prime_tower": false, "seam_position": "aligned",
    ] }

    func ledgerSettings(attemptId: String) async throws -> PrintSettingsRecord {
        guard attemptId == "01MOCKBENCHY" else { throw HubError.notFound }
        let data = try JSONSerialization.data(withJSONObject: ["attempt_id": attemptId, "settings": MockHub.fixtureSettings,
                                                               "count": MockHub.fixtureSettings.count])
        return try PrintSettingsRecord.parse(data)
    }

    func ledgerBedMesh(attemptId: String) async throws -> BedMeshRecord {
        if MockOwnerSized.on, MockOwnerSized.isGenerated(attemptId) {
            let i = Int(attemptId.dropFirst("01MOCKTIM".count)) ?? 0
            return BedMeshRecord(status: i % 3 == 0 ? "captured" : "unsupported", mesh: i % 3 == 0 ? MockOwnerSized.mesh(seed: i + 1) : nil)
        }
        let all = MockHub.fixtureAttempts(now: now).values.flatMap { $0 }
        guard let a = all.first(where: { $0.attemptId == attemptId }) else { throw HubError.notFound }
        let status = a.bedMeshStatus ?? "not_recorded"
        return BedMeshRecord(status: status, mesh: status != "captured" ? nil : MockOwnerSized.on ? MockOwnerSized.mesh(seed: 9) : MockHub.fixtureMesh())
    }
}
