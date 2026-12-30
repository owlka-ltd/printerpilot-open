import Foundation

/// The mock hub's queue: the same rules as the real one (hub/printerpilot_hub/print_queue.py), small enough to read.
/// A printer is offered a job when it is online and idle / done / cancelled and the job was prepared for the same
/// brand and model (or names that printer). Start refuses a file that does not fit, in the hub's own words, and
/// leaves the entry where it was.
extension MockHub {
    static let mockFreeBytes = 380_000_000

    /// The queues. `rich` is the demo: every printer has its own, plus a "Christmas batch" linked to two printers and one for
    /// All printers. The plain set is what the older tests were written against: the same per-printer queues, with only the
    /// two original jobs in them.
    static func fixtureQueues(rich: Bool = false) -> [QueueInfo] {
        var q: [QueueInfo] = []
        if rich { q.append(QueueInfo(id: "q-christmas", name: "Christmas batch", printers: ["sv08-max", "u1"])) }
        q += [
            QueueInfo(id: "queue-sv08-max", name: "SV08 Max", printers: ["sv08-max"], implicit: true),
            QueueInfo(id: "queue-u1", name: "Snapmaker U1", printers: ["u1"], implicit: true),
            QueueInfo(id: "queue-core-one", name: "Prusa Core One", printers: ["core-one"], implicit: true),
            QueueInfo(id: "queue-k1-max", name: "Creality K1 Max", printers: ["k1-max"], implicit: true),
            QueueInfo(id: "queue-a1", name: "Bambu A1", printers: ["a1"], implicit: true),
            QueueInfo(id: "queue-all", name: "All printers", allPrinters: true, implicit: true),
        ]
        return q
    }

    static func fixtureQueue(now: Date, rich: Bool = false) -> [QueueEntry] {
        let core = QueueEntry.PreparedFor(printerId: "core-one", name: "Prusa Core One", brand: "Prusa", model: "Core One")
        // The big plate is FIRST, so the Core One is offered it: Start on it shows the "does not fit" refusal, and
        // removing it makes the cable organiser the next job.
        var out = [
            QueueEntry(id: "q-dragon", name: "Dragon, full plate", sizeBytes: 412_000_000, targetPrinter: "core-one",
                       preparedFor: core, adaptJob: "adapt-dragon", addedAt: now.addingTimeInterval(-3_600),
                       queueId: "queue-core-one"),
            QueueEntry(id: "q-cable", name: "Cable organiser", sizeBytes: 3_100_000, targetPrinter: nil, preparedFor: core,
                       adaptJob: "adapt-cable", addedAt: now.addingTimeInterval(-1_800), queueId: "queue-all"),
        ]
        guard rich else { return out }
        let sv08 = QueueEntry.PreparedFor(printerId: "sv08-max", name: "SV08 Max", brand: "Sovol", model: "SV08 Max")
        let u1 = QueueEntry.PreparedFor(printerId: "u1", name: "Snapmaker U1", brand: "Snapmaker", model: "U1")
        func colours(_ rows: [(String, String)], loaded: [(String, String, String)?], warning: String? = nil) -> EntryPlan.Colours {
            EntryPlan.Colours(rows: zip(rows, loaded).enumerated().map { i, pair in
                EntryPlan.ColourRow(need: .init(hex: pair.0.0, type: pair.0.1), slot: pair.1 == nil ? nil : i,
                                    loaded: pair.1.map { .init(hex: $0.0, type: $0.1, name: $0.2) },
                                    match: .init(band: pair.1 == nil ? "look" : "good"))
            }, warning: warning)
        }
        out[0].plan = EntryPlan(printerId: "core-one", printerName: "Prusa Core One", timeS: 31_800, timeBasis: "The slicer's estimate.",
                                grams: 612, startsAt: now.addingTimeInterval(600), doneAt: now.addingTimeInterval(32_400))
        out[1].plan = EntryPlan(printerId: "core-one", printerName: "Prusa Core One", timeS: 4_200, timeBasis: "The slicer's estimate.",
                                grams: 38, startsAt: now.addingTimeInterval(32_400), doneAt: now.addingTimeInterval(36_600))
        out += [
            QueueEntry(id: "q-tree", name: "Christmas tree", sizeBytes: 5_400_000, preparedFor: sv08, adaptJob: "adapt-tree",
                       addedAt: now.addingTimeInterval(-900), queueId: "q-christmas",
                       plan: EntryPlan(printerId: "sv08-max", printerName: "SV08 Max", timeS: 7_800,
                                       timeBasis: "Corrected for how SV08 Max really runs against the slicer's estimate.", grams: 148,
                                       startsAt: now.addingTimeInterval(300), doneAt: now.addingTimeInterval(8_100),
                                       colours: colours([("#1E7B3C", "PLA"), ("#C8102E", "PLA")],
                                                        loaded: [("#1B6B38", "PLA", "Polymaker PLA Green"), nil],
                                                        warning: "Needs 2 colours; SV08 Max has 1 loaded."),
                                       warnings: ["Needs 2 colours; SV08 Max has 1 loaded."])),
            QueueEntry(id: "q-snowflakes", name: "Snowflake coasters", sizeBytes: 0, kind: .model, queueId: "q-christmas",
                       libraryId: "model-gridfinity",
                       plan: EntryPlan(printerId: "sv08-max", printerName: "SV08 Max",
                                       needs: "Needs preparing for SV08 Max or Snapmaker U1 first.")),
            QueueEntry(id: "q-lamp", name: "Lithophane lamp.gcode", sizeBytes: 9_800_000, preparedFor: u1, kind: .printerFile,
                       queueId: "queue-u1", printerPath: "gcodes/Lithophane lamp.gcode",
                       plan: EntryPlan(printerId: "u1", printerName: "Snapmaker U1", timeS: 14_400,
                                       timeBasis: "The slicer's estimate.", grams: 96,
                                       startsAt: now.addingTimeInterval(120), doneAt: now.addingTimeInterval(14_520))),
            QueueEntry(id: "q-stand", name: "Phone stand", sizeBytes: 2_400_000, preparedFor: sv08, adaptJob: "adapt-stand-q",
                       addedAt: now.addingTimeInterval(-300), queueId: "queue-sv08-max",
                       plan: EntryPlan(printerId: "sv08-max", printerName: "SV08 Max", timeS: 3_300,
                                       timeBasis: "The slicer's estimate.", grams: 41)),
            QueueEntry(id: "q-link", name: "Articulated dragon", sizeBytes: 0, kind: .link, queueId: "queue-all",
                       url: "https://makerworld.com/en/models/12345", site: "makerworld",
                       plan: EntryPlan(needs: "Needs downloading and preparing for a printer first.")),
        ]
        return out
    }

    static let fixtureQueueCandidates: [QueueCandidate] = [
        QueueCandidate(adaptJob: "adapt-badge", name: "PTA badge", printerId: "core-one", printerName: "Prusa Core One",
                       sizeBytes: 1_200_000),
        QueueCandidate(adaptJob: "adapt-stand", name: "Phone stand", printerId: "sv08-max", printerName: "SV08 Max",
                       sizeBytes: 2_400_000),
    ]

    private func queueGuard() throws { if !queueAvailable { throw HubError.notFound } }

    private func isFree(_ p: Printer) -> Bool {
        !p.isOffline && p.capabilities.contains("start") && (p.state == .idle || p.state == .complete || p.state == .cancelled)
    }

    private func queueDef(of e: QueueEntry) -> QueueInfo? {
        mockQueues.first { $0.id == e.queueId } ?? mockQueues.first { $0.allPrinters }
    }
    private func linked(_ q: QueueInfo?, _ p: Printer) -> Bool { q.map { $0.allPrinters || $0.printers.contains(p.id) } ?? true }

    /// A job only prints on a printer its queue is linked to AND that its file suits. A model or link suits none: it has to be
    /// prepared first, and is never offered.
    private func fits(_ e: QueueEntry, _ p: Printer) -> Bool {
        guard e.startable, linked(queueDef(of: e), p) else { return false }
        if e.kind == .printerFile { return e.preparedFor?.printerId == p.id }
        if let t = e.targetPrinter, t != p.id { return false }
        guard let pf = e.preparedFor else { return e.targetPrinter == p.id }
        return pf.printerId == p.id || (!pf.brand.isEmpty && pf.brand == p.brand && pf.model == p.model)
    }

    /// The printer a queue prints on when it has exactly one (what older apps read as `target_printer`).
    private func sole(_ q: QueueInfo?) -> String? { q.flatMap { !$0.allPrinters && $0.printers.count == 1 ? $0.printers[0] : nil } }

    private func forecast() -> QueueForecast {
        var cursor: [String: Date] = [:]
        var perPrinter: [String: [String]] = [:]
        var endOf: [String: Date] = [:]
        var unknownIn: [String: Int] = [:]
        let order = mockQueues.flatMap { q in queueEntries.filter { $0.queueId == q.id } }
        for p in db { cursor[p.id] = now }
        for e in order {
            let q = e.queueId
            guard let p = db.first(where: { fits(e, $0) }), let secs = e.plan?.timeS else {
                unknownIn[q, default: 0] += 1
                continue
            }
            let start = cursor[p.id] ?? now
            let end = start.addingTimeInterval(TimeInterval(secs))
            cursor[p.id] = end
            perPrinter[p.id, default: []].append(e.id)
            if endOf[q].map({ end > $0 }) ?? true { endOf[q] = end }
        }
        let queues = mockQueues.map { q -> QueueForecast.PerQueue in
            let unk = unknownIn[q.id] ?? 0
            return QueueForecast.PerQueue(queueId: q.id, doneBy: unk == 0 ? endOf[q.id] : nil, unknown: unk,
                                          note: unk > 0 ? "\(unk) job\(unk == 1 ? " has" : "s have") no time yet, so the finish is not known." : nil)
        }
        let printers = db.map { p -> QueueForecast.PerPrinter in
            let ids = perPrinter[p.id] ?? []
            return QueueForecast.PerPrinter(printerId: p.id, entryIds: ids, nextEntryId: ids.first,
                                            doneBy: ids.isEmpty ? nil : cursor[p.id])
        }
        return QueueForecast(queues: queues, printers: printers,
                             basis: "Times assume each job starts the moment the one before it finishes, and that every printer is free when its turn comes.",
                             asOf: now)
    }

    private func snapshot() -> QueueSnapshot {
        var used = Set<String>()
        var ready: [QueueReady] = []
        let busy = Set(queueTransfers.values.filter(\.isActive).map(\.entryId))
        for q in mockQueues {
            // DECISION 3b, as the hub does it (`print_queue.ready_prompts`): a queue with a stuck job waits behind it, so
            // neither the stuck job nor anything after it is offered a printer.
            let inQueue = queueEntries.filter { $0.queueId == q.id }
            let firstStuck = inQueue.firstIndex { $0.stuck != nil } ?? inQueue.count
            for e in inQueue.prefix(firstStuck) where !busy.contains(e.id) {
                guard let p = db.first(where: { isFree($0) && !used.contains($0.id) && fits(e, $0) }) else { continue }
                used.insert(p.id)
                ready.append(QueueReady(printerId: p.id, printerName: p.name, entryId: e.id, entryName: e.name,
                                        message: "\(p.name) is free. Start \(e.name)?", queueId: q.id, queueName: q.name))
            }
        }
        var entries = queueEntries
        for i in entries.indices {
            entries[i].transfer = queueTransfers[entries[i].id]
            entries[i].targetPrinter = sole(queueDef(of: entries[i])) ?? entries[i].targetPrinter
        }
        var queues = mockQueues
        for i in queues.indices { queues[i].entryIds = queueEntries.filter { $0.queueId == queues[i].id }.map(\.id) }
        return QueueSnapshot(entries: entries, ready: ready, queues: showsNamedQueues ? queues : [],
                             forecast: showsNamedQueues ? forecast() : nil)
    }

    func queue() async throws -> QueueSnapshot { try await hangIfAsked(); try queueGuard(); return snapshot() }

    func queueCandidates() async throws -> [QueueCandidate] {
        try queueGuard()
        let queued = Set(queueEntries.compactMap(\.adaptJob))
        return queueCandidatesList.filter { !queued.contains($0.adaptJob) }
    }

    private func newId() -> String { "q-\(UUID().uuidString.prefix(8))" }

    /// The queue a request means: `queue`, else the older `printer` (that printer's own queue), else All printers.
    private func queueId(for r: AddToQueueRequest) throws -> String {
        if let q = r.queue {
            guard mockQueues.contains(where: { $0.id == q }) else {
                throw QueueFailure(status: 404, reason: "No such queue.", fix: "Pull down to refresh your queues.")
            }
            return q
        }
        if let p = r.printer, let q = mockQueues.first(where: { !$0.allPrinters && $0.printers == [p] }) { return q.id }
        return mockQueues.first(where: \.allPrinters)?.id ?? "queue-all"
    }

    func addToQueue(_ request: AddToQueueRequest) async throws -> QueueEntry {
        try queueGuard()
        let qid = try queueId(for: request)
        var made: QueueEntry
        if request.adaptJob == nil, let lib = request.libraryId {
            guard let item = try await library().first(where: { $0.id == lib }) else {
                throw QueueFailure(status: 404, reason: "That model is not in your Library any more.", fix: "Pick another.")
            }
            let isGcode = (item.path ?? item.name).lowercased().hasSuffix(".gcode")
            made = QueueEntry(id: newId(), name: request.name ?? item.name, sizeBytes: 0, addedAt: Date(),
                              kind: isGcode ? .file : .model, queueId: qid, libraryId: lib)
            if !isGcode { made.plan = EntryPlan(needs: "Needs preparing for a printer first.") }
        } else if let pf = request.printerFile {
            guard let p = db.first(where: { $0.id == pf.printer }) else {
                throw QueueFailure(status: 404, reason: "No such printer.", fix: "Pick one of your printers.")
            }
            let dest = request.queue == nil ? (mockQueues.first(where: { !$0.allPrinters && $0.printers == [p.id] })?.id ?? qid) : qid
            made = QueueEntry(id: newId(), name: request.name ?? (pf.path as NSString).lastPathComponent, sizeBytes: 1_000_000,
                              preparedFor: .init(printerId: p.id, name: p.name, brand: p.brand, model: p.model), addedAt: Date(),
                              kind: .printerFile, queueId: dest, printerPath: pf.path)
        } else if let url = request.url {
            made = QueueEntry(id: newId(), name: request.title ?? request.name ?? url, sizeBytes: 0, addedAt: Date(), kind: .link,
                              queueId: qid, url: url, site: url.contains("printables") ? "printables" : "makerworld",
                              thumbnailUrl: request.thumbnailUrl,
                              plan: EntryPlan(needs: "Needs downloading and preparing for a printer first."))
        } else if request.adaptJob == nil, let path = request.path {
            guard let madeFor = request.preparedFor, let p = db.first(where: { $0.id == madeFor }) else {
                throw QueueFailure(status: 422, reason: "prepared_for is required.",
                                   fix: "Say which of your printers this file was prepared for.")
            }
            let pf = QueueEntry.PreparedFor(printerId: p.id, name: p.name, brand: p.brand, model: p.model)
            made = QueueEntry(id: newId(), name: request.name ?? (path as NSString).lastPathComponent,
                              sizeBytes: 1_000_000, targetPrinter: request.printer, preparedFor: pf, adaptJob: nil,
                              addedAt: Date(), queueId: qid)
        } else {
            guard let c = queueCandidatesList.first(where: { $0.adaptJob == request.adaptJob }) else {
                throw QueueFailure(status: 404, reason: "That prepared file is not available any more.",
                                   fix: "Prepare it again, then add it to the queue.")
            }
            let p = db.first { $0.id == c.printerId }
            let pf = QueueEntry.PreparedFor(printerId: c.printerId, name: c.printerName, brand: p?.brand ?? "", model: p?.model ?? "")
            made = QueueEntry(id: newId(), name: request.name ?? c.name, sizeBytes: c.sizeBytes,
                              targetPrinter: request.printer, preparedFor: pf, adaptJob: c.adaptJob, addedAt: Date(), queueId: qid)
        }
        // A just-prepared file takes the place of the model row it came from: same queue, same position.
        if let old = request.replaces, let i = queueEntries.firstIndex(where: { $0.id == old }) {
            made.queueId = queueEntries[i].queueId
            queueEntries[i] = made
            replacedLog.append(old)
        } else {
            queueEntries.append(made)
        }
        return made
    }

    func removeFromQueue(id: String) async throws {
        try queueGuard()
        guard queueEntries.contains(where: { $0.id == id }) else {
            throw QueueFailure(status: 404, reason: "That job is not in the queue.", fix: "Pull down to refresh the queue.")
        }
        if queueTransfers[id]?.isActive == true {
            throw QueueFailure(status: 409, reason: "That job is being sent to a printer right now.", fix: "Wait for it to finish.")
        }
        queueEntries.removeAll { $0.id == id }
        queueTransfers[id] = nil
    }

    func reorderQueue(_ order: [String]) async throws -> QueueSnapshot {
        try queueGuard()
        guard order.count == queueEntries.count, Set(order) == Set(queueEntries.map(\.id)) else {
            throw QueueFailure(status: 409, reason: "The queue changed while you were reordering it.",
                               fix: "Pull down to refresh the queue, then drag again. Nothing was changed.")
        }
        let by = Dictionary(uniqueKeysWithValues: queueEntries.map { ($0.id, $0) })
        queueEntries = order.compactMap { by[$0] }
        return snapshot()
    }

    func reorderQueue(_ order: [String], queueId: String) async throws -> QueueSnapshot {
        try queueGuard()
        let slots = queueEntries.indices.filter { queueEntries[$0].queueId == queueId }
        guard order.count == slots.count, Set(order) == Set(slots.map { queueEntries[$0].id }) else {
            throw QueueFailure(status: 409, reason: "That queue changed while you were reordering it.",
                               fix: "Pull down to refresh the queue, then drag again. Nothing was changed.")
        }
        let by = Dictionary(uniqueKeysWithValues: slots.map { (queueEntries[$0].id, queueEntries[$0]) })
        for (slot, id) in zip(slots, order) { queueEntries[slot] = by[id]! }
        return snapshot()
    }

    func editQueueEntry(id: String, _ edit: QueueEntryEdit) async throws -> QueueSnapshot {
        try queueGuard()
        guard let i = queueEntries.firstIndex(where: { $0.id == id }) else {
            throw QueueFailure(status: 404, reason: "That job is not in the queue.", fix: "Pull down to refresh the queue.")
        }
        if let name = edit.name { queueEntries[i].name = name }
        if let dest = edit.queue {
            guard let q = mockQueues.first(where: { $0.id == dest }) else {
                throw QueueFailure(status: 404, reason: "No such queue.", fix: "Pull down to refresh your queues.")
            }
            let e = queueEntries[i]
            // Refused, nothing changed, when none of that queue's printers could print the file.
            if e.startable, !db.contains(where: { p in
                var moved = e; moved.queueId = dest
                _ = q
                return fits(moved, p)
            }) {
                throw QueueFailure(status: 422, reason: "\(e.name) was prepared for another printer, and none of \(q.name)'s printers is one.",
                                   fix: "Prepare it again in Make for a printer in that queue, or pick a queue with that printer.")
            }
            var moved = queueEntries.remove(at: i)
            moved.queueId = dest
            queueEntries.append(moved)               // last in the new queue
        }
        return snapshot()
    }

    func createQueue(name: String, printers: QueueLinks) async throws -> QueueSnapshot {
        try queueGuard()
        guard !name.trimmingCharacters(in: .whitespaces).isEmpty else {
            throw QueueFailure(status: 422, reason: "A queue needs a name.", fix: "Give it a short name, like Christmas batch.")
        }
        var q = QueueInfo(id: "q-\(UUID().uuidString.prefix(6))", name: name)
        switch printers { case .all: q.allPrinters = true; case .printers(let ids): q.printers = ids }
        mockQueues.append(q)
        var s = snapshot(); s.created = q.id
        return s
    }

    func editQueue(id: String, name: String?, printers: QueueLinks?) async throws -> QueueSnapshot {
        try queueGuard()
        guard let i = mockQueues.firstIndex(where: { $0.id == id }) else {
            throw QueueFailure(status: 404, reason: "No such queue.", fix: "Pull down to refresh your queues.")
        }
        if let name { mockQueues[i].name = name }
        if let printers {
            switch printers {
            case .all: mockQueues[i].allPrinters = true; mockQueues[i].printers = []
            case .printers(let ids): mockQueues[i].allPrinters = false; mockQueues[i].printers = ids
            }
        }
        return snapshot()
    }

    func deleteQueue(id: String, moveTo: String?) async throws -> QueueSnapshot {
        try queueGuard()
        guard mockQueues.contains(where: { $0.id == id }) else {
            throw QueueFailure(status: 404, reason: "No such queue.", fix: "Pull down to refresh your queues.")
        }
        let mine = queueEntries.filter { $0.queueId == id }
        if !mine.isEmpty {
            guard let dest = moveTo, dest != id, mockQueues.contains(where: { $0.id == dest }) else {
                throw QueueFailure(status: 409, reason: "That queue still has \(mine.count) job\(mine.count == 1 ? "" : "s") in it.",
                                   fix: "Choose a queue to move them to. No file is deleted.")
            }
            var rest = queueEntries.filter { $0.queueId != id }
            rest += mine.map { var e = $0; e.queueId = dest; return e }
            queueEntries = rest
        }
        mockQueues.removeAll { $0.id == id }
        return snapshot()
    }

    func orderQueues(_ order: [String]) async throws -> QueueSnapshot {
        try queueGuard()
        guard order.count == mockQueues.count, Set(order) == Set(mockQueues.map(\.id)) else {
            throw QueueFailure(status: 409, reason: "Your queues changed while you were reordering them.",
                               fix: "Pull down to refresh, then drag again. Nothing was changed.")
        }
        mockQueues = order.compactMap { id in mockQueues.first { $0.id == id } }
        return snapshot()
    }

    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer {
        try queueGuard()
        startCalls.append(id)
        if let refusal = plainStartRefusal { plainStartRefusal = nil; throw refusal }
        guard let e = queueEntries.first(where: { $0.id == id }) else {
            throw QueueFailure(status: 404, reason: "That job is not in the queue any more.", fix: "Pull down to refresh the queue.")
        }
        guard e.startable else {
            throw QueueFailure(status: 409, reason: "\(e.name) has not been prepared yet, so it cannot start.", fix: "Press Prepare on it first.")
        }
        guard let p = db.first(where: { $0.id == (printerId ?? e.targetPrinter ?? snapshot().ready.first { $0.entryId == id }?.printerId) }),
              fits(e, p) else {
            throw QueueFailure(status: 409, reason: "No printer that can print \(e.name) is free right now.",
                               fix: "Wait for one to finish and clear its bed, then try again.")
        }
        guard isFree(p) else {
            throw QueueFailure(status: 409, reason: "\(p.name) is \(p.state.label.lowercased()) right now, so it cannot take a new job.",
                               fix: "Wait until it has finished and its bed is clear.")
        }
        // THE FREE-SPACE RULE: refuse before sending anything, say the sizes, leave the entry where it was.
        if e.sizeBytes + 64_000_000 > MockHub.mockFreeBytes {
            let reason = "\(e.name) is \(QueueText.size(e.sizeBytes)), but \(p.name) has only \(QueueText.size(MockHub.mockFreeBytes)) free."
            let fix = "Free some space on the printer (delete old files from its file list), then try again. Nothing was sent and nothing was deleted."
            let i = queueEntries.firstIndex { $0.id == id }!
            queueEntries[i].problem = .init(reason: reason, fix: fix)
            queueTransfers[id] = QueueTransfer(entryId: id, printerId: p.id, printerName: p.name, fileName: e.name,
                                               state: .refused, totalBytes: e.sizeBytes, freeBytes: MockHub.mockFreeBytes,
                                               reason: reason, fix: fix)
            throw QueueFailure(status: 507, reason: reason, fix: fix)
        }
        let t = QueueTransfer(entryId: id, printerId: p.id, printerName: p.name, fileName: e.name, state: .uploading,
                              sentBytes: 0, totalBytes: e.sizeBytes)
        queueTransfers[id] = t
        queueTransferPolls[id] = 0
        if let i = queueEntries.firstIndex(where: { $0.id == id }) { queueEntries[i].problem = nil }
        return t
    }

    func queueTransfer(id: String) async throws -> QueueTransfer {
        try queueGuard()
        guard var t = queueTransfers[id] else {
            throw QueueFailure(status: 404, reason: "Nothing has been sent for that job.", fix: "")
        }
        guard t.isActive else { return t }
        let n = (queueTransferPolls[id] ?? 0) + 1
        queueTransferPolls[id] = n
        if n == 1 {
            t.sentBytes = t.totalBytes / 2
        } else {
            t.sentBytes = t.totalBytes
            t.state = .started
            if let i = db.firstIndex(where: { $0.id == t.printerId }) { db[i].state = .printing }
            queueEntries.removeAll { $0.id == id }
        }
        queueTransfers[id] = t
        return t
    }

    // MARK: The tray-mapped start (a multi-tool Bambu)

    /// No mock printer is tray-mapped, so the answer is "no mapping needed" unless a test set one.
    func queueTools(id: String, printerId: String) async throws -> FileTools {
        try queueGuard()
        queueToolsCalls.append(id)
        if let t = queueToolsOverride[id] { return t }
        let name = queueEntries.first { $0.id == id }?.name ?? id
        return FileTools(file: name, toolCount: 1, headCount: 1, needsMapping: false)
    }

    /// As the hub answers for a printer that reports no trays.
    func printerTrays(printerId: String) async throws -> [LoadedTray] {
        if let t = traysOverride[printerId] { return t }
        throw QueueFailure(status: 422, reason: "This printer does not report trays.", fix: "")
    }

    func startQueuedMapped(id: String, _ request: QueueStartRequest) async throws -> QueueTransfer {
        try queueGuard()
        mappedStartCalls.append((id, request))
        if !mappedStartRefusals.isEmpty { throw mappedStartRefusals.removeFirst() }
        return try await startQueued(id: id, printerId: request.printer, sendAnyway: request.sendAnyway)
    }

    /// TEST SEAM: make one queued job ask for trays on one printer. Nothing a customer reaches.
    func setTrayMappingForTest(entry: String, tools: FileTools?, printerId: String, trays: [LoadedTray]?) {
        queueToolsOverride[entry] = tools
        traysOverride[printerId] = trays
    }
    func setMappedStartRefusalsForTest(_ r: [QueueFailure]) { mappedStartRefusals = r }
    func setPlainStartRefusalForTest(_ r: QueueFailure?) { plainStartRefusal = r }
    /// Replace the whole queue (the redesign's Jobs tests build their own per-printer fixtures).
    func setQueueEntriesForTest(_ entries: [QueueEntry]) { queueEntries = entries }
}
