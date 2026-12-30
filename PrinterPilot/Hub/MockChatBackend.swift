import Foundation

/// THE DEMO MAC'S CHAT, for `--mockhub`: the hub's `/v1/chat/*` routes as the shared chat package (ClaudeTabUI) calls them,
/// in memory, answering in the REAL wire shapes (`hub/claude_tab`: threads with `activity`, jobs, attachments, cards). It is a
/// script, not an AI: every message gets the same short answer after a moment's "work", so the tab strip, the transcript,
/// Owlka's status block and the composer can be seen and UI-tested without a Mac.
///
/// Seeds (UI-test and screenshot seams, nothing a customer reaches): `--mock-chat-proposal` (a printer proposal under an
/// answer), `--mock-chat-devd` (devd's screenshot and Release / Not yet), `--mock-chat-status` (a tab with a background agent
/// still running after the reply, as the reference app's status block shows it).
actor MockChatBackend {
    static let shared = MockChatBackend()

    private struct Thread {
        var id: String
        var title: String
        var created: Double
        var updated: Double
        var status = "idle"
        var turns: [[String: Any]] = []
        var jobId: String?
        var activity: [String: Any] = [:]
    }

    private var threads: [String: Thread] = [:]
    private var jobs: [String: [String: Any]] = [:]
    private var uploads: [String: (thread: String, name: String, size: Int)] = [:]
    private var seeded = false
    static let answerDelay: Double = ProcessInfo.processInfo.arguments.contains("--uitesting") ? 1.5 : 2.5
    static let mainModel = "claude-opus-5-5"
    static let summarySeedId = "seed-summary"

    private static func now() -> Double { Date().timeIntervalSince1970 }
    private static func newId() -> String { String(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(12)).lowercased() }

    /// The demo Mac's conversations outlive the app, as a real hub's do (a relaunch must find the tab a draft belongs to).
    /// `--reset-ui-state` starts empty.
    private static let saveKey = "pp.mock.chat.threads"

    private func save() {
        let rows: [[String: Any]] = threads.values.filter { !$0.id.hasPrefix("seed-") }.map {   // seeds are made fresh, with a new id, every launch
            ["id": $0.id, "title": $0.title, "created": $0.created, "updated": $0.updated, "turns": $0.turns]
        }
        if let d = try? JSONSerialization.data(withJSONObject: rows) { UserDefaults.standard.set(d, forKey: Self.saveKey) }
    }

    private func load() {
        let args = ProcessInfo.processInfo.arguments
        if args.contains("--reset-ui-state") { UserDefaults.standard.removeObject(forKey: Self.saveKey); return }
        guard let d = UserDefaults.standard.data(forKey: Self.saveKey),
              let rows = (try? JSONSerialization.jsonObject(with: d)) as? [[String: Any]] else { return }
        for r in rows {
            guard let id = r["id"] as? String else { continue }
            var t = Thread(id: id, title: r["title"] as? String ?? "", created: r["created"] as? Double ?? 0,
                           updated: r["updated"] as? Double ?? 0)
            t.turns = r["turns"] as? [[String: Any]] ?? []
            threads[id] = t
        }
    }

    private func seed() {
        guard !seeded else { return }
        seeded = true
        load()
        let args = ProcessInfo.processInfo.arguments
        let t0 = Self.now() - 3600
        if args.contains("--mock-chat-proposal") {
            var t = Thread(id: MockAsk.seededThreadId, title: "Hotter nozzle?", created: t0, updated: t0 + 60)
            t.turns = [["role": "customer", "at": t0, "text": "Can the nozzle go hotter?"],
                       ["role": "assistant", "at": t0 + 60, "text": "Yes. I cannot change it myself, but you can.",
                        "payload": ["kind": "answer", "proposals": [[
                            "printer_id": "sv08-max", "action": "temp", "args": ["heater": "nozzle", "target": 215], "state": "printing",
                            "title": "Change a heater during a print",
                            "what_happens": "SV08 Max will be told to heat to a new temperature while it is printing.",
                            "why_risky": "A wrong temperature mid-print can ruin the part or clog the nozzle. It cannot be undone once the plastic has been laid down."]]]]]
            t.activity = ["working": false, "last_reply_at": t0 + 60, "last_sent_at": t0, "model": Self.mainModel]
            threads[t.id] = t
        }
        if args.contains("--mock-chat-devd") {
            var t = Thread(id: MockAsk.seededDevdThreadId, title: "Queue time left", created: t0 + 100, updated: t0 + 400)
            t.status = "needs_answer"
            t.turns = [["role": "customer", "at": t0 + 100, "text": "Make the queue screen show how long is left on each print."],
                       ["role": "assistant", "at": t0 + 300, "text": "Built it and tested it on your printers. Here is the queue screen on the simulator.",
                        "payload": ["kind": "progress", "source": "devd", "image": ["attachment_id": MockAsk.seededDevdImageId, "name": "queue-screen.jpg", "kind": "image"]]],
                       ["role": "assistant", "at": t0 + 400, "text": "The change is ready. Release it in the next TestFlight build?",
                        "payload": ["kind": "question", "source": "devd", "question": "Release it in the next TestFlight build?",
                                    "options": ["Release", "Not yet"]]]]
            t.activity = ["working": false, "last_reply_at": t0 + 400, "last_sent_at": t0 + 100, "model": Self.mainModel]
            threads[t.id] = t
        }
        if MockOwnerSized.on {
            var t = Thread(id: MockOwnerSized.chatThreadId, title: "How is the tower doing?", created: t0 - 7200, updated: t0 - 60)
            t.turns = MockOwnerSized.chatRows.enumerated().map { n, row in row.merging(["at": t0 - 7200 + Double(n) * 60]) { a, _ in a } }
            t.activity = ["working": false, "last_reply_at": t0 - 60, "last_sent_at": t0 - 120, "model": Self.mainModel]
            threads[t.id] = t
        }
        if args.contains("--mock-chat-summary") {
            // The Summary comparison shot: one tab holding everything Owlka's Summary draws at once: his message, a reply
            // with a picture, a reply still being worked on (the working row and the status card), and an step waiting for
            // the user in Owlka.
            let n = Self.now()
            var t = Thread(id: Self.summarySeedId, title: "SV08 first layer check", created: n - 900, updated: n - 200)
            t.status = "running"
            t.turns = [["role": "customer", "at": n - 600, "text": "Is the first layer on the SV08 sticking? Check the camera."],
                       ["role": "assistant", "at": n - 560, "text": "Here is the camera now. The lines are even and the corners are down.",
                        "payload": ["kind": "progress", "image": ["attachment_id": MockAsk.seededDevdImageId, "name": "camera.jpg", "kind": "image"]]],
                       ["role": "customer", "at": n - 300, "text": "Great. Compare the bed mesh with last week's and turn the bed up if it needs it."],
                       ["role": "assistant", "at": n - 200, "text": "The mesh has drifted **0.04 mm** at the back left since last week. A hotter bed would help the corners hold; I need your OK to change it while it prints."]]
            t.activity = ["working": true, "turn_started_at": n - 295, "last_reply_at": n - 200, "last_sent_at": n - 300,
                          "tasks": 1, "agents": 1, "model": Self.mainModel,
                          "agents_detail": [["description": "Compare bed meshes", "model": "claude-sonnet-5", "started_at": n - 280]],
                          "owlka_waiting": [["id": "seed-summary-card", "title": "Turn the SV08 bed up to 65°C while it prints", "delivered": true]]]
            threads[t.id] = t
        }
        if args.contains("--mock-chat-status") {
            let n = Self.now()
            var t = Thread(id: "seed-status", title: "SV08 first layer check", created: n - 600, updated: n - 280)
            t.status = "running"
            t.turns = [["role": "customer", "at": n - 290, "text": "Is the first layer on the SV08 sticking? Check the camera and the bed mesh."],
                       ["role": "tool", "at": n - 285, "text": "Ran: Read printer state", "tool": "printer_state", "payload": ["ok": true]],
                       ["role": "assistant", "at": n - 277, "text": "The first layer looks good on the camera: lines are even and the corners are down. I have started a helper to compare tonight's **bed mesh** with last week's; I will tell you if it has drifted."]]
            t.activity = ["working": true, "turn_started_at": n - 288, "last_reply_at": n - 277, "last_sent_at": n - 290,
                          "tasks": 1, "agents": 1, "model": Self.mainModel,
                          "agents_detail": [["description": "Compare bed meshes", "model": "claude-sonnet-5", "started_at": n - 280]]]
            threads[t.id] = t
        }
    }

    // MARK: routes

    func handle(_ method: String, _ path: String, json: Data?) async throws -> Data {
        seed()
        defer { if method != "GET" { save() } }
        let (p, query) = ChatRawPath.split(path)
        let body = json.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        let parts = p.split(separator: "/").map(String.init)      // v1 chat threads {id} ...
        guard parts.count >= 3, parts[0] == "v1", parts[1] == "chat" else { throw HubError.notFound }
        let rest = Array(parts.dropFirst(2))
        func at(_ m: String, _ pat: String) -> [String]? {
            let want = pat.split(separator: "/").map(String.init)
            guard m == method, want.count == rest.count else { return nil }
            var caps: [String] = []
            for (w, r) in zip(want, rest) { if w == "*" { caps.append(r) } else if w != r { return nil } }
            return caps
        }
        if at("GET", "threads") != nil {
            let rows = threads.values.sorted { $0.updated > $1.updated }.map { summary($0) }
            return try out(["threads": rows])
        }
        if at("POST", "threads") != nil {
            let n = Self.now()
            let t = Thread(id: Self.newId(), title: (body["title"] as? String) ?? "", created: n, updated: n)
            threads[t.id] = t
            return try out(summary(t))
        }
        if let c = at("GET", "threads/*") {
            let id = c[0]
            guard let t = threads[id] else { throw HubError.notFound }
            let from = Int(query.first(where: { $0.0 == "from" })?.1 ?? "0") ?? 0
            var d = summary(t)
            d["transcript"] = Array(t.turns.dropFirst(min(from, t.turns.count)))
            d["from"] = from
            d["next_from"] = NSNull()
            return try out(d)
        }
        if let c = at("PATCH", "threads/*") {
            let id = c[0]
            guard threads[id] != nil else { throw HubError.notFound }
            threads[id]?.title = (body["title"] as? String) ?? ""
            return try out(summary(threads[id]!))
        }
        if let c = at("DELETE", "threads/*") {
            let id = c[0]
            if threads[id]?.status == "running" {
                throw HubError.server(status: 409, message: "I am still working in this conversation. Stop it first, then close it.")
            }
            threads[id] = nil
            return try out(["deleted": id])
        }
        if let c = at("POST", "threads/*/turns") {
            let id = c[0]
            return try out(try turn(id, body))
        }
        if let c = at("POST", "threads/*/stop") {
            let id = c[0]
            guard let jid = threads[id]?.jobId, jobs[jid]?["state"] as? String == "running" else {
                throw HubError.server(status: 409, message: "Nothing is running.")
            }
            finish(id, jid, text: "Stopped, as you asked.")
            return try out(jobs[jid] ?? [:])
        }
        if let c = at("GET", "jobs/*") {
            let jid = c[0]
            guard var j = jobs[jid] else { throw HubError.notFound }
            if let tid = j["thread_id"] as? String, let t = threads[tid] { j["activity"] = t.activity }
            return try out(j)
        }
        if let c = at("POST", "threads/*/attachments") {
            let id = c[0]
            guard threads[id] != nil else { throw HubError.notFound }
            let aid = "att" + Self.newId()
            uploads[aid] = (id, (body["name"] as? String) ?? "file", (body["size_bytes"] as? Int) ?? 0)
            return try out(["attachment_id": aid, "chunk_bytes": 512 * 1024, "max_bytes": 40 * 1024 * 1024])
        }
        if let c = at("POST", "threads/*/attachments/*/chunks") {
            return try out(["ok": true])
        }
        if let c = at("POST", "threads/*/attachments/*/complete") {
            let aid = c[1]
            guard let u = uploads[aid] else { throw HubError.notFound }
            let lower = u.name.lowercased()
            let kind = [".jpg", ".jpeg", ".png", ".heic"].contains(where: lower.hasSuffix) ? "image" : "text"
            return try out(["attachment_id": aid, "name": u.name, "kind": kind, "size_bytes": u.size])
        }
        if let c = at("GET", "threads/*/attachments/*") {
            let id = c[0]
            let aid = c[1]
            let devd = (id == MockAsk.seededDevdThreadId || id == Self.summarySeedId) && aid == MockAsk.seededDevdImageId
            let owner = id == MockOwnerSized.chatThreadId && aid.hasPrefix("ownerpic")
            guard devd || owner else { throw HubError.notFound }
            let all = devd ? MockAsk.seededDevdImage : MockOwnerSized.pictureBytes
            let off = min(Int(query.first(where: { $0.0 == "offset" })?.1 ?? "0") ?? 0, all.count)
            let len = min(Int(query.first(where: { $0.0 == "length" })?.1 ?? "65536") ?? 65536, all.count - off)
            return try out(["attachment_id": aid, "name": "queue-screen.jpg", "kind": "image", "size_bytes": all.count,
                            "offset": off, "length": len, "data_b64": all.subdata(in: off..<(off + len)).base64EncodedString(),
                            "done": off + len >= all.count])
        }
        throw HubError.notFound
    }

    private func turn(_ id: String, _ body: [String: Any]) throws -> [String: Any] {
        guard threads[id] != nil else { throw HubError.server(status: 404, message: "That conversation is no longer on this hub.") }
        let text = ((body["message"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw HubError.server(status: 422, message: "Say something first.") }
        let n = Self.now()
        var payload: [String: Any] = [:]
        if let files = body["files"] as? [[String: Any]], !files.isEmpty {
            let described = files.compactMap { f -> [String: Any]? in
                guard let aid = f["attachment_id"] as? String, let u = uploads[aid] else { return nil }
                return ["attachment_id": aid, "name": u.name, "from_phone": true]
            }
            if let first = described.first { payload["attached_file"] = first }
            if described.count > 1 { payload["attached_files"] = described }
        }
        var turn: [String: Any] = ["role": "customer", "at": n, "text": text]
        if !payload.isEmpty { turn["payload"] = payload }
        threads[id]?.turns.append(turn)
        if threads[id]?.title.isEmpty ?? false { threads[id]?.title = String(String(text.split(separator: "\n").first ?? "").prefix(40)) }
        threads[id]?.updated = n
        if let running = threads[id]?.jobId, jobs[running]?["state"] as? String == "running" {
            return jobs[running] ?? [:]                     // a follow-up joins the running job, as a real tab does
        }
        let jid = Self.newId()
        jobs[jid] = ["job_id": jid, "thread_id": id, "state": "running", "note": "Thinking about what you asked.", "elapsed_s": 0,
                     "steps": []]
        threads[id]?.jobId = jid
        threads[id]?.status = "running"
        let lastReply = threads[id]?.activity["last_reply_at"] ?? NSNull()
        threads[id]?.activity = ["working": true, "turn_started_at": n, "last_sent_at": n,
                                 "last_reply_at": lastReply, "tasks": 1, "agents": 0, "model": Self.mainModel]
        let delay = Self.answerDelay
        Task {
            try? await Task.sleep(for: .seconds(delay))
            await self.finish(id, jid, text: "This is PrinterPilot's demo Mac, so this answer is scripted. On your own Mac, Claude would look at your printers and answer properly.")
        }
        return jobs[jid] ?? [:]
    }

    private func finish(_ id: String, _ jid: String, text: String) {
        guard jobs[jid]?["state"] as? String == "running" else { return }
        let n = Self.now()
        threads[id]?.turns.append(["role": "tool", "at": n - 0.5, "text": "Ran: Read printer state", "tool": "printer_state",
                                   "payload": ["ok": true]])
        threads[id]?.turns.append(["role": "assistant", "at": n, "text": text, "payload": ["kind": "answer", "text": text]])
        threads[id]?.status = "idle"
        threads[id]?.updated = n
        threads[id]?.jobId = nil
        let lastSent = threads[id]?.activity["last_sent_at"] ?? n
        threads[id]?.activity = ["working": false, "last_reply_at": n, "last_sent_at": lastSent,
                                 "tasks": 0, "agents": 0, "model": Self.mainModel]
        jobs[jid]?["state"] = "done"
        save()
        jobs[jid]?["result"] = ["kind": "answer", "text": text]
    }

    private func summary(_ t: Thread) -> [String: Any] {
        var d: [String: Any] = ["thread_id": t.id, "title": t.title, "created": t.created, "updated": t.updated, "status": t.status,
                                "turns": t.turns.count, "activity": t.activity]
        if let j = t.jobId { d["job_id"] = j }
        return d
    }

    private func out(_ obj: Any) throws -> Data { try JSONSerialization.data(withJSONObject: obj) }
}
