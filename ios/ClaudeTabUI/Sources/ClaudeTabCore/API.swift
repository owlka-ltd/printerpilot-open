import Foundation

/// How the package reaches the server. Each app conforms its own client (another app: APIClient over the LAN / Funnel;
/// PrinterPilot: HubClient or RelayHubClient) in a few lines. The package builds every `/v1/chat/*` call itself.
///
/// `json` is the request body, already encoded (nil for GET/DELETE). Throw `ChatHTTPError` for a non-2xx answer, or any
/// error and override `status(of:)` / `message(for:)` to read your own.
public protocol ChatTransport: Sendable {
    func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data
    /// The HTTP status behind an error, or nil when the server was not reached.
    func status(of error: Error) -> Int?
    /// The words to show for an error (the server's own message when it gave one).
    func message(for error: Error) -> String
}

/// A non-2xx answer, with the server's own `error` text.
public struct ChatHTTPError: Error, Sendable, LocalizedError {
    public var status: Int?
    public var message: String
    public init(status: Int?, message: String) { self.status = status; self.message = message }
    public var errorDescription: String? { message }
}

public extension ChatTransport {
    func status(of error: Error) -> Int? { (error as? ChatHTTPError)?.status }
    func message(for error: Error) -> String { ChatErrors.words(status: status(of: error), raw: (error as? ChatHTTPError)?.message ?? error.localizedDescription) }
}

public enum ChatErrors {
    /// 429 says it is a rate limit, not a bad login; otherwise the server's own words.
    public static func words(status: Int?, raw: String) -> String {
        if status == 429 { return "You're sending a lot of messages. Wait a moment and try again." }
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? "Something went wrong." : t
    }
}

/// claude_tab's `/v1/chat/*` calls over a transport.
public struct ChatAPI: Sendable {
    public let transport: any ChatTransport
    /// The wait between retries of one request (`ChatUploadRetry`). Tests pass one that does not sleep for real.
    let sleep: @Sendable (TimeInterval) async throws -> Void
    public init(_ transport: any ChatTransport, sleep: (@Sendable (TimeInterval) async throws -> Void)? = nil) {
        self.transport = transport
        self.sleep = sleep ?? { try await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }
    }

    static func seg(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(.init(charactersIn: "/"))) ?? s
    }
    static func json(_ body: [String: Any]) -> Data? { try? JSONSerialization.data(withJSONObject: body) }

    func get(_ path: String, timeout: TimeInterval = 30) async throws -> Data {
        try await transport.send("GET", path, json: nil, timeout: timeout)
    }
    func post(_ path: String, _ body: Data?, timeout: TimeInterval = 30) async throws -> Data {
        try await transport.send("POST", path, json: body ?? Data("{}".utf8), timeout: timeout)
    }

    public func threads() async throws -> ChatThreadsResponse {
        try ChatCodec.decode(ChatThreadsResponse.self, await get("/v1/chat/threads"))
    }

    public func newThread(title: String? = nil) async throws -> ChatThreadSummary {
        var body: [String: Any] = [:]
        if let title, !title.isEmpty { body["title"] = title }
        let data = try await post("/v1/chat/threads", Self.json(body))
        // the thread may arrive bare or wrapped as {"thread": {...}}
        if let wrapped = try? ChatCodec.decode(Wrapped.self, data), let t = wrapped.thread { return t }
        return try ChatCodec.decode(ChatThreadSummary.self, data)
    }

    /// One PAGE of a thread, from turn `from`. ALWAYS PAGED (`paged=1`): over the relay an answer bigger than about 1 MiB
    /// sealed is refused, and a long tab gets there (four big file reads are enough). A paging server answers with
    /// `next_from` when more turns remain and `ClaudeTabStore.loadRest` walks them; a server that does not page ignores
    /// `paged` and answers the turns from `from` whole, exactly as before.
    public func thread(_ id: String, from: Int? = nil) async throws -> ChatThreadDetail {
        let q = Self.threadQuery(from: from)
        return try ChatCodec.decode(ChatThreadDetail.self, await get("/v1/chat/threads/\(Self.seg(id))\(q)"))
    }

    /// `?paged=1&from=<n>`, `n` never below 0.
    public static func threadQuery(from: Int?) -> String { "?paged=1&from=\(max(0, from ?? 0))" }

    public func delete(_ id: String) async throws {
        _ = try await transport.send("DELETE", "/v1/chat/threads/\(Self.seg(id))", json: nil, timeout: 30)
    }

    /// Rename a tab. `PATCH /v1/chat/threads/<id>` {"title"}.
    public func rename(_ id: String, title: String) async throws {
        _ = try await transport.send("PATCH", "/v1/chat/threads/\(Self.seg(id))", json: Self.json(["title": title]), timeout: 30)
    }

    /// 202 + a job. A follow-up while a job runs joins it, so this is always allowed. Several files go as `files` and the
    /// first also as `file`, so a server that knows only one still gets it.
    @discardableResult
    public func send(_ id: String, message: String, clientId: String, attachmentIds: [String] = [],
                     extra: [String: any Sendable] = [:]) async throws -> ChatJob? {
        var body: [String: Any] = ["message": message, "client_id": clientId]
        for (k, v) in extra where body[k] == nil { body[k] = v }
        if let first = attachmentIds.first {
            body["file"] = ["attachment_id": first]
            body["files"] = attachmentIds.map { ["attachment_id": $0] }
        }
        let d = try await post("/v1/chat/threads/\(Self.seg(id))/turns", Self.json(body))
        return try? ChatCodec.decode(ChatJob.self, d)
    }

    @discardableResult
    public func stop(_ id: String) async throws -> ChatJob? {
        try? ChatCodec.decode(ChatJob.self, await post("/v1/chat/threads/\(Self.seg(id))/stop", nil))
    }

    /// "Send again" on a stalled job card: the SAME request is asked about again; the server never makes a second job of it.
    public func resendOwlkaJob(thread: String, job: String) async throws {
        _ = try await post("/v1/chat/threads/\(Self.seg(thread))/owlka-jobs/\(Self.seg(job))/resend", nil)
    }

    public func job(_ id: String) async throws -> ChatJob {
        try ChatCodec.decode(ChatJob.self, await get("/v1/chat/jobs/\(Self.seg(id))"))
    }

    /// Upload in order, `progress` 0...1. Throws with the server's own words when it refuses. Each request is tried again
    /// on a dropped connection or a server error (`ChatUploadRetry`, about 30 s of no progress before it gives up), never
    /// on a refusal: a video is hundreds of pieces and one hiccup must not lose it.
    public func attach(thread: String, name: String, data: Data, progress: (@Sendable (Double) -> Void)? = nil) async throws -> ChatAttachmentRef {
        let base = "/v1/chat/threads/\(Self.seg(thread))/attachments"
        let start = try ChatCodec.decode(ChatAttachmentStart.self, try await retrying {
            try await self.post(base, Self.json(["name": name, "size_bytes": data.count]))
        })
        let plan = ChatAttachmentPlan(totalBytes: data.count, chunkBytes: start.chunkBytes)
        let aid = Self.seg(start.attachmentId)
        for ch in plan.chunks {
            try Task.checkCancellation()
            let body = Self.json(["index": ch.index, "data_b64": data.subdata(in: ch.offset..<(ch.offset + ch.length)).base64EncodedString()])
            _ = try await retrying { try await self.post("\(base)/\(aid)/chunks", body, timeout: 60) }
            progress?(Double(ch.offset + ch.length) / Double(max(data.count, 1)))
        }
        return try ChatCodec.decode(ChatAttachedFile.self, try await retrying {
            try await self.post("\(base)/\(aid)/complete", nil, timeout: 60)
        })
    }

    private func retrying(_ call: () async throws -> Data) async throws -> Data {
        var attempt = 0
        while true {
            attempt += 1
            do { return try await call() } catch {
                if error is CancellationError { throw error }
                guard let wait = ChatUploadRetry.delay(afterFailedAttempt: attempt, status: transport.status(of: error)) else { throw error }
                try await sleep(wait)
            }
        }
    }

    /// A whole picture read back piece by piece (a turn sent from the other phone, or after a reinstall).
    public func attachmentData(thread: String, attachment: String) async throws -> Data {
        var out = Data()
        var offset = 0
        while true {
            let q = "?offset=\(offset)&length=\(ChatAttachmentPlan.defaultChunkBytes)"
            let piece = try ChatCodec.decode(ChatAttachmentPiece.self, await get("/v1/chat/threads/\(Self.seg(thread))/attachments/\(Self.seg(attachment))\(q)", timeout: 60))
            guard let d = Data(base64Encoded: piece.dataB64) else { throw ChatHTTPError(status: nil, message: "The picture came back unreadable.") }
            out.append(d)
            offset += d.count
            if piece.done || d.isEmpty { return out }
        }
    }

    /// A whole attachment read back piece by piece STRAIGHT TO A FILE (a video: up to tens of MB, never held whole in
    /// memory). Written to `<url>.part` and moved into place only when complete, so a half download is never taken for a
    /// video. Throws (and leaves nothing) if a piece cannot be had or written, or the task is cancelled.
    public func downloadAttachment(thread: String, attachment: String, to url: URL) async throws {
        let fm = FileManager.default
        let part = url.appendingPathExtension("part")
        if fm.fileExists(atPath: part.path) { try fm.removeItem(at: part) }
        guard fm.createFile(atPath: part.path, contents: nil) else {
            throw ChatHTTPError(status: nil, message: "Could not make \(part.lastPathComponent) to save the file into.")
        }
        do {
            let h = try FileHandle(forWritingTo: part)
            var offset = 0
            do {
                while true {
                    try Task.checkCancellation()
                    let q = "?offset=\(offset)&length=\(ChatAttachmentPlan.defaultChunkBytes)"
                    let piece = try ChatCodec.decode(ChatAttachmentPiece.self, await get("/v1/chat/threads/\(Self.seg(thread))/attachments/\(Self.seg(attachment))\(q)", timeout: 60))
                    guard let d = Data(base64Encoded: piece.dataB64) else { throw ChatHTTPError(status: nil, message: "The file came back unreadable.") }
                    try h.write(contentsOf: d)
                    offset += d.count
                    if piece.done || d.isEmpty { break }
                }
                try h.close()
            } catch { try? h.close(); throw error }
            guard offset > 0 else { throw ChatHTTPError(status: nil, message: "The file came back empty.") }
            if fm.fileExists(atPath: url.path) { try fm.removeItem(at: url) }
            try fm.moveItem(at: part, to: url)
        } catch {
            try? fm.removeItem(at: part)      // the error itself is thrown; a leftover part is only tidied
            throw error
        }
    }

    private struct Wrapped: Decodable { var thread: ChatThreadSummary? }
}
