import Foundation

/// THE DEMO HUB, ANSWERING WITH REPLIES THE SIZE OF THE USER'S REAL ONES. `--mockhub-owner-sized`, DEBUG only: a shipped build
/// cannot be told to do this.
///
/// WHY THIS EXISTS. The demo hub's answers are small on purpose (a 9 x 9 bed, two recorded prints, 30 settings, a 120-layer vase),
/// and a screen that is quick on them can still freeze on a real customer's. The responsiveness tour (`ResponsivenessTourUITests`)
/// has to be run against the sizes that froze, so these are read off the user's own hub, not guessed:
///   * the SV08 Max bed: the largest mesh in its ledger was 178 x 178 smoothed points over 60 x 60 probed ones (others were
///     166 x 175 over 56 x 59, and 109 x 91 over 37 x 31, the 1,147-point one);
///   * 50 recorded prints on the SV08 (the hub held 39 that day, 16 with a captured bed), each carrying commands and estimates;
///   * a 450-layer tower in the layer preview;
///   * 858 slicer settings (the real schema's count), with tooltips as long as Orca's;
///   * a conversation with 60 turns and 12 pictures;
///   * a 400,000-triangle model in the 3D viewer.
/// The heights, names and numbers are generated. Only the SIZES are his.
enum MockOwnerSized {
    static var on: Bool {
        #if DEBUG
        ProcessInfo.processInfo.arguments.contains("--mockhub-owner-sized")
        #else
        false
        #endif
    }

    static let meshSize = 178
    static let probedSize = 60
    static let attemptCount = 50
    static let layerCount = 450
    static let settingCount = 858
    static let chatTurns = 60
    static let chatPictures = 12

    /// A bed that is a gentle bowl with a tilt and a ripple, different for each `seed` so a comparison has a difference.
    static func mesh(seed: Int, size: Int = meshSize) -> BedMesh {
        func grid(_ n: Int) -> [[Double]] {
            (0..<n).map { y in
                (0..<n).map { x in
                    let fx = Double(x) / Double(n - 1) - 0.5, fy = Double(y) / Double(n - 1) - 0.5
                    let bowl = (fx * fx + fy * fy) * 0.4
                    let tilt = 0.06 * fx - 0.04 * fy + 0.01 * Double(seed % 5) * fy
                    let ripple = 0.015 * sin(fx * 9 + Double(seed)) * cos(fy * 7)
                    return ((bowl + tilt + ripple - 0.08) * 10_000).rounded() / 10_000
                }
            }
        }
        return BedMesh(heights: grid(size), minXY: [13, 15], maxXY: [475.56, 489.95], profileName: "default",
                       probed: grid(probedSize))
    }

    static func attemptId(_ i: Int) -> String { String(format: "01MOCKTIM%04d", i) }

    /// Fifty prints on the SV08 Max, one every half hour going back from the running one, each with the commands and
    /// estimates a real record carries. Every third has a captured bed.
    static func attempts(now: Date, keeping base: [LedgerAttempt]) -> [LedgerAttempt] {
        guard let template = base.first(where: { $0.attemptId == "01MOCKBENCHY" }) else { return base }
        var extra: [LedgerAttempt] = []
        for i in 0..<(attemptCount - base.count) { extra.append(generated(i, from: template, now: now)) }
        return (base + extra).sorted { $0.startedAt > $1.startedAt }
    }

    private static func generated(_ i: Int, from template: LedgerAttempt, now: Date) -> LedgerAttempt {
        var a = template
        a.attemptId = attemptId(i)
        let start = now.addingTimeInterval(-21_000 - Double(i) * 1_800)
        a.startedAt = start
        a.endedAt = start.addingTimeInterval(1_500)
        a.recordingId = nil
        a.printerFile = "Tower_part_\(i)_SV08Max_PLA_0.2.gcode"
        a.bedMeshStatus = i % 3 == 0 ? "captured" : "unsupported"
        a.outcome = i % 7 == 3 ? "failed" : "success"
        var commands: [LedgerAttempt.Command] = []
        for k in 0..<20 {
            let pct: JSONScalar = .number(Double(80 + k))
            commands.append(LedgerAttempt.Command(at: start.addingTimeInterval(Double(k) * 60), action: k % 2 == 0 ? "speed" : "fan",
                                                  args: ["pct": pct], stateBefore: "printing", result: "sent (200)"))
        }
        a.commands = commands
        var etas: [LedgerAttempt.EtaPrediction] = []
        for k in 0..<30 {
            etas.append(LedgerAttempt.EtaPrediction(at: start.addingTimeInterval(Double(k) * 50),
                                                    predictedFinish: start.addingTimeInterval(1_500 + Double(k)), method: "printer"))
        }
        a.etaPredictions = etas
        return a
    }

    static func isGenerated(_ attemptId: String) -> Bool { attemptId.hasPrefix("01MOCKTIM") }

    /// 858 settings in all: the demo's own, then generated ones spread over Orca's categories and levels, with tooltips as
    /// long as the real ones.
    static func schemaKeys(adding base: [String: [String: Any]]) -> [String: [String: Any]] {
        var out = base
        let cats = ["Quality", "Strength", "Speed", "Support", "Others", "Machine limits", nil]
        let levels = ["simple", "advanced", "expert"]
        let types = ["coFloat", "coInt", "coBool", "coPercent", "coFloats", "coString"]
        let words = "This setting controls how the slicer lays down plastic for this part of the print. A higher value makes the "
            + "result stronger and slower, a lower one quicker and weaker. It is measured from the nozzle's own path and applies "
            + "to every layer unless a modifier on an object says otherwise."
        var i = 0
        while out.count < settingCount {
            var d: [String: Any] = ["key": "owner_sized_setting_\(i)", "type": types[i % types.count], "label": "Generated setting \(i)",
                                    "tooltip": words, "level": levels[i % levels.count], "settable": true, "confident": true,
                                    "editable": true, "confidence": "high", "origin": "source"]
            if let c = cats[i % cats.count] { d["category"] = c }
            if i % 3 == 0 { d["sidetext"] = "mm"; d["min"] = 0; d["max"] = 1000 }
            if i % 4 == 0 { d["scope"] = ["process", "machine", "filament"][i % 3] }
            out["owner_sized_setting_\(i)"] = d
            i += 1
        }
        return out
    }

    /// Sixty turns, the last twelve answers each carrying a picture, as a long conversation about a print does.
    static let chatThreadId = "seed-ownersized-\(UUID().uuidString.prefix(8))"
    static func pictureId(_ k: Int) -> String { "ownerpic\(k)" }
    static let chatTurnsRecords: [ChatTurnRecord] = MockAsk.decodeList(chatRows)
    /// The same sixty turns as the hub's JSON, for the shared chat's demo backend (`MockChatBackend`).
    static let chatRows: [[String: Any]] = (0..<chatTurns).map { n in
        if n % 2 == 0 {
            return ["role": "customer", "text": "Question \(n / 2 + 1): how is the tower doing, and is the first layer still sticking?"]
        }
        var row: [String: Any] = ["role": "assistant",
                                  "text": "It is at layer \(n * 7) of 450. The first layer is holding and the corners have not lifted. "
                                      + "The nozzle is at 215 C and the bed at 60 C, both steady for the last ten minutes."]
        // The pictures are in the LAST twelve answers, so the conversation opens (at its end) with pictures on screen.
        let k = (n - (chatTurns - 2 * chatPictures)) / 2
        if n >= chatTurns - 2 * chatPictures {
            row["payload"] = ["kind": "progress", "source": "devd", "job_id": "owner-\(n)",
                              "image": ["attachment_id": pictureId(k), "name": "tower-\(k).jpg", "kind": "image"]]
        }
        return row
    }
    static let pictureBytes: Data = MockImages.jpeg(forMockURL: "mock://ownersized/tower", size: CGSize(width: 1170, height: 2532))
}

extension MockOwnerSized {
    /// A model the size of a real one: a ribbed tower of 400,000 triangles in one part, about what the user's Robin owl is at full
    /// detail (the phone asks for up to 3 million). Generated: a lathe of 400 rings of 500 points.
    static let modelTriangles = 400_000
    static func model() -> ModelPreview3MF {
        let rings = 400, seg = 500
        var v: [Float] = []; v.reserveCapacity(rings * seg * 3)
        for r in 0..<rings {
            let z = Float(r) * 0.45
            for k in 0..<seg {
                let a = Float(k) / Float(seg) * 2 * .pi
                let radius: Float = 30 + 4 * sin(Float(r) * 0.15) + 1.2 * sin(a * 24)
                v += [135 + radius * cos(a), 135 + radius * sin(a), z]
            }
        }
        var idx: [UInt32] = []; idx.reserveCapacity((rings - 1) * seg * 6)
        for r in 0..<(rings - 1) {
            for k in 0..<seg {
                let a = UInt32(r * seg + k), b = UInt32(r * seg + (k + 1) % seg)
                let c = a + UInt32(seg), d = b + UInt32(seg)
                idx += [a, b, d, a, d, c]
            }
        }
        let part = ModelPreview3MF.Part(colour: "#E8E8EC", vertexCount: rings * seg, triangleCount: idx.count / 3,
                                        vertices: v.withUnsafeBufferPointer { Data(buffer: $0) },
                                        indices: idx.withUnsafeBufferPointer { Data(buffer: $0) })
        return ModelPreview3MF(coloured: false, colours: ["#E8E8EC"], triangleCount: idx.count / 3, parts: [part],
                               bounds: .init(min: [100, 100, 0], max: [170, 170, Double(rings - 1) * 0.45]))
    }
}

extension MockHub {
    /// The SV08's live bed (DEBUG, `--mockhub-owner-sized`): the plain demo hub has none, which is what an older hub says.
    func ownerSizedBedMesh(printerId: String) throws -> BedMesh {
        guard MockOwnerSized.on, printerId == "sv08-max" else { throw HubError.notFound }
        return MockOwnerSized.mesh(seed: 0)
    }
}
