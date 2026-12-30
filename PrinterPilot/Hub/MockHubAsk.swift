import Foundation

/// The demo Mac's answers to the three asks, written as the JSON the REAL hub sends (`hub/printerpilot_hub/ask/`) and decoded
/// through the same `HubCoding`, so the screens are exercised against the real wire shapes.
///
/// It is a script, not an AI: a few words in the request choose what comes back, and a request it does not understand is
/// REFUSED in the hub's own sentence, which is the behaviour the screens most need to show. Words that matter:
///   design   "star" / "coaster", "round" / "box", "tray" -> a shape (a number followed by mm sizes it); anything else is refused.
///   change   "taller", "longer", "bigger" -> a version with 10 mm more height; anything else changes nothing.
///   slice    "strong" -> wall count and infill up; "faster" -> speed up; "less filament" -> infill down; "metal" is refused.
///   anything containing "offline" -> the hub's "no AI is set up" sentence, the failure a customer meets first.
enum MockAsk {
    /// UI-TEST SEAM, nothing a customer reaches: `--mock-chat-proposal` makes the demo hub hold one conversation whose last answer
    /// carries a proposal, so a real tap on "Do it" can be driven end to end (an in-process test cannot synthesise the tap).
    static var seededProposal: Bool { ProcessInfo.processInfo.arguments.contains("--mock-chat-proposal") }
    /// A new id every launch, so what a previous run decided (kept on the phone by id) cannot leak into the next.
    static let seededThreadId = "seed-proposal-\(UUID().uuidString.prefix(8))"
    static let seededTurns: [ChatTurnRecord] = [
        ChatTurnRecord(role: "customer", text: "Can the nozzle go hotter?"),
        ChatTurnRecord(role: "assistant", text: "Yes. I cannot change it myself, but you can.", kind: "answer", proposals: [
            ChatProposal(printerId: "sv08-max", action: "temp", args: ["heater": .string("nozzle"), "target": .number(215)], state: .printing,
                         title: "Change a heater during a print",
                         whatHappens: "SV08 Max will be told to heat to a new temperature while it is printing.",
                         whyRisky: "A wrong temperature mid-print can ruin the part or clog the nozzle. It cannot be undone once the plastic has been laid down.")])]
    /// UI-TEST AND PREVIEW SEAM, nothing a customer reaches: `--mock-chat-devd` makes the demo hub hold one conversation in which
    /// PrinterPilot's developer (devd) has reported progress with a screenshot and asked the release question, as the real hub
    /// files them (`ChatService.add_note`): so the Release / Not yet buttons and the inline picture can be seen and tapped.
    static var seededDevd: Bool { ProcessInfo.processInfo.arguments.contains("--mock-chat-devd") }
    static let seededDevdThreadId = "seed-devd-\(UUID().uuidString.prefix(8))"
    static let seededDevdImageId = "devdshot1"
    static let seededDevdTurns: [ChatTurnRecord] = decodeList([
        ["role": "customer", "text": "Make the queue screen show how long is left on each print."],
        ["role": "assistant", "text": "Built it and tested it on your printers. Here is the queue screen on the simulator.",
         "payload": ["kind": "progress", "source": "devd", "job_id": "1022-abc123",
                     "image": ["attachment_id": seededDevdImageId, "name": "queue-screen.jpg", "kind": "image"]]],
        ["role": "assistant", "text": "The change is ready. Release it in the next TestFlight build?",
         "payload": ["kind": "question", "source": "devd", "job_id": "1022-abc123",
                     "question": "Release it in the next TestFlight build?", "options": ["Release", "Not yet"]]]])
    /// The screenshot the seeded devd turn carries, made once so every piece is cut from the same bytes.
    static let seededDevdImage: Data = MockImages.jpeg(forMockURL: "mock://devd/queue-screen", size: CGSize(width: 390, height: 640))

    static let noAI = "No AI is set up on this hub, so I cannot work that out from a description. Sign in to Claude on the Mac running the hub, or add an AI under Settings. Everything can still be done from the menus."
    static let noMatch = "I could not match that to one of the shapes I can build, and I would rather say so than make something different. Nothing was made."
    static let noChange = "I could not turn that into a change to the existing sizes. Nothing was changed."

    static func decodeList(_ rows: [[String: Any]]) -> [ChatTurnRecord] {
        do { return try HubCoding.decode([ChatTurnRecord].self, from: try JSONSerialization.data(withJSONObject: rows)) }
        catch { preconditionFailure("MockAsk fixture does not decode as turns: \(error)") }
    }

    static func decode<T: Decodable>(_ type: T.Type, _ obj: [String: Any]) -> T {
        do { return try HubCoding.decode(type, from: try JSONSerialization.data(withJSONObject: obj)) }
        catch { preconditionFailure("MockAsk fixture does not decode as \(T.self): \(error)") }
    }

    static let capabilities: AskCapabilities = decode(AskCapabilities.self, [
        "ai_ready": true, "ai_note": "",
        "design": ["can": "Pick one of 85 ready-made shapes and set its sizes, then build and check it.",
                   "cannot": ["Combine several shapes into one part.", "Draw a free-form outline."]],
        "slice": ["can": "Change any setting you can change on the All settings screen, and slice again so you see what changed.",
                  "cannot": ["Change a setting you have locked."]],
        "why": ["can": "Explain a print, a check, a slice result or a setting from what this hub has recorded.", "cannot": []]])

    /// (shape id, name, the one size a number in the request sets, its label)
    static func pick(_ request: String) -> (kind: String, name: String, sizeKey: String, sizeLabel: String)? {
        let l = request.lowercased()
        if l.contains("star") { return ("star", "Star", "diameter", "width across the points") }
        if l.contains("coaster") || l.contains("round") || l.contains("pot") { return ("cylinder", "Cylinder", "diameter", "width across") }
        if l.contains("box") || l.contains("tray") || l.contains("tidy") { return ("box", "Box", "width", "width (left to right)") }
        return nil
    }

    static func millimetres(in request: String) -> Double? {
        guard let r = request.range(of: #"\d+(\.\d+)?\s*mm"#, options: .regularExpression) else { return nil }
        return Double(request[r].replacingOccurrences(of: "mm", with: "").trimmingCharacters(in: .whitespaces))
    }

    static func defaults(_ kind: String) -> [String: Double] {
        switch kind {
        case "star": return ["points": 5, "diameter": 60, "thickness": 5]
        case "cylinder": return ["diameter": 30, "height": 20]
        default: return ["width": 40, "depth": 30, "height": 20]
        }
    }

    static func heightKey(_ kind: String) -> String { kind == "star" ? "thickness" : "height" }

    /// A revision as the hub's revision view, with the mock geometry's real size and volume.
    static func revision(design: String, id: String, kind: String, name: String, params: [String: Double], previous: String?,
                         source: String, intent: String, ai: [String: Any]?) throws -> CadRevision {
        let stl = try MockShapes.mesh(kind: kind, params: params)
        let stats = STLStats(binary: stl)
        let part: [String: Any] = ["schema": 1, "name": name,
                                   "ops": [["id": "body", "op": "shape", "kind": kind, "params": params]]]
        var obj = (try? JSONSerialization.jsonObject(with: MockShapes.revisionJSON(
            design: design, name: name, size: stats?.size ?? [], volumeCm3: (stats?.volumeMm3 ?? 0) / 1000, part: part))) as? [String: Any] ?? [:]
        obj["revision"] = id
        obj["source"] = source
        obj["intent"] = intent
        obj["previous"] = previous as Any? ?? NSNull()
        if let ai { obj["ai"] = ai }
        return decode(CadRevision.self, obj)
    }

    // MARK: slice

    struct Effect { var seconds: Double; var grams: Double }

    /// What one accepted edit does to time and filament in the mock. A table, because the mock has no slicer.
    static func effect(key: String, value: String) -> Effect {
        switch key {
        case "wall_loops": return Effect(seconds: 1500, grams: 8)
        case "sparse_infill_density": return value.hasPrefix("1") && value.count <= 3 ? Effect(seconds: -900, grams: -14) : Effect(seconds: 1200, grams: 10)
        case "outer_wall_speed": return Effect(seconds: -3000, grams: 0)
        default: return Effect(seconds: 0, grams: 0)
        }
    }

    static func edits(for request: String) -> (edits: [AskEdit], refused: String?, message: String?) {
        let l = request.lowercased()
        if l.contains("metal") { return ([], "That needs a different printer or material, not a print setting.", nil) }
        var out: [AskEdit] = []
        if l.contains("strong") {
            out.append(AskEdit(key: "wall_loops", value: .string("4"), why: "more outlines make thin parts stronger"))
            out.append(AskEdit(key: "sparse_infill_density", value: .string("40%"), why: "denser inside"))
        }
        if l.contains("faster") { out.append(AskEdit(key: "outer_wall_speed", value: .string("120"), why: "a faster outer wall")) }
        if l.contains("less filament") { out.append(AskEdit(key: "sparse_infill_density", value: .string("10%"), why: "less infill uses less plastic")) }
        return (out, nil, out.isEmpty ? "I could not find a change I am allowed to make for that. Nothing was changed." : nil)
    }

    static let labels = ["wall_loops": "Wall count", "sparse_infill_density": "Sparse infill density", "outer_wall_speed": "Outer wall speed"]
    static let before: [String: JSONValue] = ["wall_loops": .number(2), "sparse_infill_density": .string("15%"), "outer_wall_speed": .number(60)]

    static func hm(_ s: Double) -> String { let m = Int((s / 60).rounded()); return "\(m / 60) h \(m % 60) min" }

    /// Applies an ask (a new request and/or replayed edits) to a finished mock result, the way the hub's engine does.
    static func apply(_ request: AdaptApplyRequest, to result: inout AdaptResult) {
        let fresh = request.request.map { edits(for: $0) }
        var all = (request.asked ?? []).filter { e in !(fresh?.edits.contains { $0.key == e.key } ?? false) }
        all += fresh?.edits ?? []
        var changes: [AskChange] = []
        var secs = result.numbers?.timeS ?? 0, grams = result.numbers?.filamentG ?? 0
        for e in all {
            let v = AskChange.show(e.value)
            let fx = effect(key: e.key, value: v)
            secs += fx.seconds; grams += fx.grams
            changes.append(AskChange(key: e.key, label: labels[e.key], from: before[e.key], to: e.value, unit: nil, why: e.why))
        }
        if !changes.isEmpty {
            result.numbers?.timeS = secs
            result.numbers?.timeText = hm(secs)
            result.numbers?.filamentG = grams
            let text = "changed " + changes.map { "\(($0.label ?? $0.key).lowercased()) \($0.from.map(AskChange.show) ?? "unset") to \($0.to.map(AskChange.show) ?? "")" }.joined(separator: ", ") + " as you asked"
            result.changes = (result.changes ?? []) + [AdaptChange(kind: "asked", weight: 85, text: text)]
        }
        var info = result.ai ?? AdaptAIInfo()
        info.asked = AdaptAsked(request: request.request, rationale: nil, refused: fresh?.refused, message: fresh?.message ?? (all.isEmpty ? "No changes are being made." : nil),
                                changes: changes, refusedEdits: [], edits: all)
        result.ai = info
        result.sliceJobId = "mock-slice-1"
    }
}

extension MockHub {
    func askCapabilities() async throws -> AskCapabilities { MockAsk.capabilities }

    func askDesign(request: String) async throws -> AskedDesign {
        askDesignCalls.append(request)
        if request.lowercased().contains("offline") { throw HubError.server(status: 422, message: MockAsk.noAI) }
        guard let pick = MockAsk.pick(request) else { return AskedDesign(created: false, message: MockAsk.noMatch) }
        var params = MockAsk.defaults(pick.kind)
        var changes: [[String: Any]] = []
        if let mm = MockAsk.millimetres(in: request) {
            changes.append(["key": "body.params.\(pick.sizeKey)", "label": pick.sizeLabel, "unit": "mm",
                            "from": params[pick.sizeKey] ?? 0, "to": mm, "why": "you said \(Int(mm)) mm"])
            params[pick.sizeKey] = mm
        }
        let id = "mock-\(cadCreatedCount + 1)"
        let info: [String: Any] = ["shape": pick.kind, "shape_name": pick.name, "rationale": "The \(pick.name.lowercased()) is the closest match to what you described.",
                                   "changes": changes]
        let rev = try MockAsk.revision(design: id, id: "\(id)-r1", kind: pick.kind, name: pick.name, params: params, previous: nil,
                                       source: "ai", intent: request, ai: info)
        askedDesignRevisions[id] = [rev]
        recordCreated(CadDesignSummary(id: id, name: pick.name, head: rev.revision, revisions: 1), part: ["name": pick.name])
        return AskedDesign(created: true, message: "Made a \(pick.name.lowercased()).",
                           info: rev.ai, revision: rev)
    }

    func discardAskedDesign(id: String) async throws {
        guard let revs = askedDesignRevisions[id] else { throw HubError.notFound }
        guard revs.count == 1, revs[0].source == "ai" else {
            throw HubError.server(status: 409, message: "That design is not an untouched AI design any more, so I will not delete it from here. Delete it from your Library if you no longer want it.")
        }
        askedDesignRevisions[id] = nil
        askDiscarded.append(id)
        cadCreated.removeAll { $0.id == id }
    }

    func reviseCadDesign(design: String, instruction: String) async throws -> CadRevisionChange {
        askReviseCalls.append((design, instruction))
        guard let head = askedDesignRevisions[design]?.last, let kind = head.shapeKind else { throw HubError.notFound }
        if instruction.lowercased().contains("offline") { throw HubError.server(status: 422, message: MockAsk.noAI) }
        let l = instruction.lowercased()
        guard l.contains("taller") || l.contains("longer") || l.contains("bigger") else {
            return CadRevisionChange(changed: false, message: MockAsk.noChange)
        }
        var params = head.shapeParams.compactMapValues { v -> Double? in if case .number(let n) = v { return n } else { return nil } }
        let key = MockAsk.heightKey(kind)
        let was = params[key] ?? 20
        params[key] = was + 10
        let n = (askedDesignRevisions[design]?.count ?? 1) + 1
        let info: [String: Any] = ["rationale": "Ten millimetres more, as asked.",
                                   "changes": [["key": "body.params.\(key)", "label": "height", "unit": "mm", "from": was, "to": was + 10, "why": "taller, as asked"]]]
        let rev = try MockAsk.revision(design: design, id: "\(design)-r\(n)", kind: kind, name: head.name, params: params,
                                       previous: head.revision, source: "ai", intent: instruction, ai: info)
        askedDesignRevisions[design, default: []].append(rev)
        return CadRevisionChange(changed: true, message: "", revision: rev)
    }

    func revertCadDesign(design: String, to revision: String) async throws -> CadRevision {
        askRevertCalls.append((design, revision))
        if askedDesignRevisions[design] == nil, let i = cadCreated.firstIndex(where: { $0.id == design }) {
            // A design built step by step: a NEW version carrying the older one's steps, as the hub does. Nothing is deleted.
            guard let parts = cadVersionParts[design], let seq = Int(revision.dropFirst()), parts.indices.contains(seq - 1)
            else { throw HubError.notFound }
            let part = parts[seq - 1]
            let stl = try mockBuild(part)
            let next = (cadVersionLog[design]?.count ?? 1) + 1
            cadCreatedParts[i] = part
            cadVersionParts[design, default: []].append(part)
            cadHeadMesh[design] = stl
            cadVersionLog[design, default: []].append(mockVersionRecord(seq: next, intent: "Went back to an earlier version.",
                                                                         name: cadCreated[i].name, stl: stl))
            cadCreated[i] = CadDesignSummary(id: design, name: cadCreated[i].name, head: "r\(next)", revisions: next)
            return try mockRevision(design: design)
        }
        guard let revs = askedDesignRevisions[design], let old = revs.first(where: { $0.revision == revision }), let kind = old.shapeKind,
              let head = revs.last else { throw HubError.notFound }
        let params = old.shapeParams.compactMapValues { v -> Double? in if case .number(let n) = v { return n } else { return nil } }
        let rev = try MockAsk.revision(design: design, id: "\(design)-r\(revs.count + 1)", kind: kind, name: old.name, params: params,
                                       previous: head.revision, source: "customer", intent: "Went back to an earlier version.", ai: nil)
        askedDesignRevisions[design, default: []].append(rev)
        return rev
    }

    /// The demo hub has no AI: it says so, as a real hub with none set up does, so the screen shows its honest fallback.
    /// The demo hub has no AI, so a conversation is refused in the hub's own words rather than faked.
    func chatNewThread() async throws -> ChatThreadRef { throw HubError.server(status: 422, message: MockAsk.noAI) }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        throw HubError.server(status: 422, message: MockAsk.noAI)
    }
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef {
        throw HubError.server(status: 422, message: MockAsk.noAI)
    }
    func chatJob(id: String) async throws -> ChatJobStatus { throw HubError.notFound }
    func chatStop(thread: String) async throws { throw HubError.server(status: 409, message: "Nothing is running.") }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage {
        if MockOwnerSized.on, id == MockOwnerSized.chatThreadId {
            let all = MockOwnerSized.chatTurnsRecords
            let turns = Array(all.dropFirst(min(from, all.count)))
            return ChatThreadPage(threadId: id, status: "idle", transcript: turns, transcriptTotal: all.count,
                                  from: from, nextFrom: nil, nextMeasuredFrom: nil)
        }
        if MockAsk.seededDevd, id == MockAsk.seededDevdThreadId {
            let turns = Array(MockAsk.seededDevdTurns.dropFirst(min(from, MockAsk.seededDevdTurns.count)))
            return ChatThreadPage(threadId: id, status: "needs_answer", transcript: turns, transcriptTotal: MockAsk.seededDevdTurns.count,
                                  from: from, nextFrom: nil, nextMeasuredFrom: nil)
        }
        guard MockAsk.seededProposal, id == MockAsk.seededThreadId else { throw HubError.notFound }
        return ChatThreadPage(threadId: id, status: "idle", transcript: MockAsk.seededTurns, transcriptTotal: MockAsk.seededTurns.count,
                              from: 0, nextFrom: nil, nextMeasuredFrom: nil)
    }
    func chatThreads() async throws -> [ChatThreadSummary] {
        var out: [ChatThreadSummary] = []
        if MockOwnerSized.on {
            out.append(ChatThreadSummary(threadId: MockOwnerSized.chatThreadId, title: "How is the tower doing?", status: "idle",
                                         turns: MockOwnerSized.chatTurns, updated: nil))
        }
        if MockAsk.seededDevd {
            out.append(ChatThreadSummary(threadId: MockAsk.seededDevdThreadId, title: "Queue time left", status: "needs_answer",
                                         turns: MockAsk.seededDevdTurns.count, updated: nil))
        }
        if MockAsk.seededProposal {
            out.append(ChatThreadSummary(threadId: MockAsk.seededThreadId, title: "Hotter nozzle?", status: "idle", turns: 2, updated: nil))
        }
        return out
    }
    /// The same pieces the real hub cuts (`ChatAttachmentDownload.pieceBytes` at most), so the walk is exercised for real.
    func chatAttachmentPiece(thread: String, attachment: String, offset: Int, length: Int) async throws -> ChatAttachmentPiece {
        let ownerSized = MockOwnerSized.on && thread == MockOwnerSized.chatThreadId && attachment.hasPrefix("ownerpic")
        guard ownerSized || (MockAsk.seededDevd && thread == MockAsk.seededDevdThreadId && attachment == MockAsk.seededDevdImageId)
        else { throw HubError.notFound }
        let all = ownerSized ? MockOwnerSized.pictureBytes : MockAsk.seededDevdImage
        let start = min(max(0, offset), all.count)
        let end = min(start + max(1, min(length, 4096)), all.count)    // small pieces, so a preview walks several
        return ChatAttachmentPiece(attachmentId: attachment, name: "queue-screen.jpg", kind: "image", sizeBytes: all.count, offset: start,
                                   length: end - start, dataB64: all.subdata(in: start..<end).base64EncodedString(), done: end >= all.count)
    }
    func chatDeleteThread(id: String) async throws { throw HubError.notFound }

    func askAISearch(description: String) async throws -> AISearchAnswer {
        throw HubError.server(status: 422, message: MockAsk.noAI)
    }

    nonisolated func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { $0.finish(throwing: HubError.server(status: 422, message: MockAsk.noAI)) }
    }

    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer {
        throw HubError.server(status: 422, message: MockAsk.noAI)
    }

    // The demo Mac has no AI, so it has run no searches: an empty history, and nothing to open.
    func aiSearchHistory() async throws -> [AISearchPast] { [] }
    func aiSearchHistoryEntry(id: String) async throws -> AISearchPastFull { throw HubError.notFound }
    func aiSearchHistoryDelete(id: String) async throws { throw HubError.notFound }

    func askWhy(question: String, subject: AskWhySubject) async throws -> AskWhyAnswer {
        askWhyCalls.append((question, subject))
        if question.lowercased().contains("offline") { throw HubError.server(status: 422, message: MockAsk.noAI) }
        let facts: [[String: Any]]
        switch subject {
        case .check: facts = [["label": "summary", "value": "It should print well."], ["label": "checks", "value": [["check": "solid"]]]]
        case .slice: facts = [["label": "state", "value": "done"], ["label": "settings that changed", "value": [["setting": "Wall count"]]]]
        default: facts = []
        }
        if case .printer = subject {
            // The demo has no model. It names the macros it would show a real one, so the screen's wording can be checked.
            return MockAsk.decode(AskWhyAnswer.self, [
                "answered": true,
                "answer": "Your resume macro calls _toolhead_park_pause_cancel and then G28 Z, so it homes Z before it carries on. That is what the macro says; this demo has no AI, so this is a stand-in.",
                "based_on": ["macros read from the printer (these are the ONLY macros you may describe)", "macro resume", "macro _toolhead_park_pause_cancel"],
                "facts": ["subject": "printer", "title": "A printer's own configuration", "facts": [
                    ["label": "macro resume", "value": "your RESUME macro"], ["label": "macro _toolhead_park_pause_cancel", "value": "park"]]]])
        }
        if case .setting(let key) = subject {
            // The real hub answers "what does this setting do" from the model's general knowledge in two labelled halves.
            // This stand-in has no model, so it says plainly that it is a stand-in rather than pretending to explain.
            return MockAsk.decode(AskWhyAnswer.self, [
                "answered": true,
                "answer": "In general: (the demo Mac has no AI, so this is a stand-in for the explanation of \(key)).\nOn your setup: nothing is recorded in the demo.",
                "based_on": ["general knowledge of OrcaSlicer", "name in the slicer"],
                "facts": ["subject": "setting", "title": key, "facts": [["label": "name in the slicer", "value": key]]]])
        }
        if case .print(let attempt) = subject,
           let a = MockHub.fixtureAttempts(now: now).values.flatMap({ $0 }).first(where: { $0.attemptId == attempt }) {
            // An attempt the demo does not hold falls through to "nothing recorded" below, so a wrong id never gets an answer.
            var recorded: [[String: Any]] = [["label": "outcome", "value": a.outcome ?? "not recorded (the print may still be running)"]]
            var sentence = "The hub recorded this print as \(a.outcome ?? "not finished")"
            if let l = a.failedAtLayer { recorded.append(["label": "failed at layer", "value": l]); sentence += ", stopping at layer \(l)" }
            if let c = a.failureClass { recorded.append(["label": "failure class", "value": c]); sentence += ", and noted the kind of failure as \(c)" }
            sentence += ". That is all it recorded about why, so I can't say more than that."
            return MockAsk.decode(AskWhyAnswer.self, [
                "answered": true, "answer": sentence, "based_on": recorded.compactMap { $0["label"] },
                "facts": ["subject": "print", "title": "A print attempt", "facts": recorded]])
        }
        guard !facts.isEmpty else {
            return MockAsk.decode(AskWhyAnswer.self, ["answered": false, "answer": "I have nothing recorded about that, so anything I said would be a guess. Ask again about a print, a design check, a slice result or a setting I can look up.", "based_on": [], "facts": [:]])
        }
        return MockAsk.decode(AskWhyAnswer.self, [
            "answered": true, "answer": "Every check passed, so it should print as it is. The summary the hub recorded says: it should print well.",
            "based_on": facts.compactMap { $0["label"] }, "facts": ["subject": "check", "title": "Facts", "facts": facts]])
    }
}

// MARK: - Several designs to choose from

extension MockHub {
    /// Three made-up approaches to any brief, each a real mesh the 3D view can draw: a low tray, a tall tower, a wide block.
    static let mockOptionShapes: [(title: String, approach: String, size: [Double])] = [
        ("A low tray", "Everything sits in one shallow tray with a raised rim.", [120, 80, 20]),
        ("A tall tower", "The pieces stand upright in one narrow tower, so it takes little desk.", [50, 50, 110]),
        ("A wide block", "One solid block with the spaces cut into its top.", [140, 60, 40]),
    ]

    func askDesignOptions(request: String, printer: String?, count: Int?, answers: String?) async throws -> CadDesignOptions {
        designOptionCalls.append(request)
        if request.lowercased().contains("offline") { throw HubError.server(status: 422, message: MockAsk.noAI) }
        if request.lowercased().contains("nothing") {
            return CadDesignOptions(optionSet: nil, message: "None of the designs I wrote would print, so I am not showing any. Nothing was made.",
                                    options: [])
        }
        let sid = "os-\(String(format: "%010x", designOptionCalls.count))"          // one fresh set per ask
        var held: [(option: CadDesignOption, stl: Data)] = []
        for (i, s) in Self.mockOptionShapes.prefix(count ?? 3).enumerated() {
            let part: [String: Any] = ["schema": 1, "name": s.title,
                                       "ops": [["id": "body", "op": "box", "size": s.size, "at": [0, 0, 0]]]]
            let stl = try MockCadEngine.build(part: part)
            let o = CadDesignOption(n: i + 1, title: s.title, approach: s.approach, pieces: 1, dimensionsMm: s.size,
                                    volumeCm3: s.size.reduce(1, *) / 1000, ready: true,
                                    summary: "Ready to print on your printer: every check passed.")
            held.append((o, stl))
        }
        designOptionSets[sid] = held
        return CadDesignOptions(optionSet: sid, message: "Here are three different ways to make it.", options: held.map(\.option),
                                notes: [], questions: ["How many pens should it hold?"],
                                question: "Is any of these close enough to start from? Tell me which one and what to change.",
                                otherwise: "If none of them is close, what should I do differently?")
    }

    func designOptionModel(optionSet: String, option: Int) async throws -> Data {
        guard let held = designOptionSets[optionSet] else {
            throw HubError.server(status: 409, message: "That option has already been used or cleared away, so I no longer have its model.")
        }
        guard let o = held.first(where: { $0.option.n == option }) else { throw HubError.notFound }
        return o.stl
    }

    func chooseDesignOption(optionSet: String, option: Int) async throws -> CadRevision {
        guard let held = designOptionSets[optionSet], let o = held.first(where: { $0.option.n == option }) else {
            throw HubError.server(status: 409, message: "That option has already been used or cleared away, so I no longer have the exact part you were shown. Ask for designs again.")
        }
        designOptionsChosen.append((optionSet, option))
        designOptionSets[optionSet] = nil
        let id = "mock-\(cadCreatedCount + 1)"
        // A chosen option is a design the AI WROTE: no steps, the script it ran (as on the real hub).
        let part: [String: Any] = ["schema": 1, "name": o.option.title, "ops": [] as [Any],
                                   "generated": ["script": "result = Box(...)", "pieces": 1]]
        recordCreated(CadDesignSummary(id: id, name: o.option.title, head: "r1", revisions: 1), part: part)
        cadHeadMesh[id] = o.stl
        cadVersionLog[id] = [mockVersionRecord(seq: 1, intent: designOptionCalls.last ?? "", name: o.option.title, stl: o.stl)]
        cadVersionParts[id] = [part]
        return try mockRevision(design: id)
    }

    func discardDesignOptions(optionSet: String) async throws {
        designOptionsDiscarded.append(optionSet)
        designOptionSets[optionSet] = nil
    }
}
