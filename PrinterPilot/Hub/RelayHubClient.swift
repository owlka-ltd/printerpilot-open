import Foundation

/// `HubAPI` over the relay. The app's screens call `hub.printers()`, `hub.queue()` and so on and must not learn
/// there are two transports, so this implements the same protocol as `HTTPHubClient` and routes every call through
/// `RelayTransport` as the same v1 request the HTTP client would have made (same path, same JSON body, same query).
///
/// Status-to-error mapping is NOT repeated here: it calls the very functions `HTTPHubClient` uses, because the spec
/// requires that an error reads the same whichever route it arrived by.
///
/// What this does not carry yet, and says so in words rather than failing mysteriously:
///  * `importModel`, `preview3MF`, `downloadMacFile`: they move file bytes through hub routes that are multipart or
///    streamed, which the tunnel does not carry. That is a property of THOSE ROUTES, not of the relay: bytes cross it as
///    base64 inside the JSON body (`imageData`, `cadExport`, `liveFrames` read them, and `chatAttach` sends them, in
///    pieces that fit the 1 MiB frame). The fix for each is a JSON route on the hub, not a different transport. Each throws `HubError.needsDirectConnection` with a sentence
///    the screen shows as is. They are NOT answered "not found": that reads as "update your hub", which fixes nothing.
///
/// There is deliberately no default for any `HubAPI` member. Leave one out here and this file does not compile.
///  * `liveFrames`: a live MJPEG camera is a stream the hub's tunnel refuses to carry (501). Snapshots (`imageData`)
///    do work.
final class RelayHubClient: HubAPI, @unchecked Sendable {
    let transport: RelayTransport
    var isMock: Bool { false }

    init(transport: RelayTransport) { self.transport = transport }

    // MARK: Plumbing

    private func call(_ method: String, _ path: String, query: [String: String] = [:], body: Data? = nil,
                      timeout: TimeInterval = AskTimeouts.floor) async throws -> (data: Data, status: Int) {
        do {
            let r = try await transport.request(method: method, path: path, query: query, bodyJSON: body,
                                                timeout: AskTimeouts.clamped(timeout))
            return (r.body, r.status)
        } catch let f as RelayFailure {
            throw HubError.transport(method == "GET" ? f.readMessage : f.message)
        } catch where HubError.isCancellation(error) {
            throw HubError.cancelled
        }
    }

    private func get<T: Decodable>(_ type: T.Type, _ path: String, query: [String: String] = [:]) async throws -> T {
        let r = try await call("GET", path, query: query)
        try HTTPHubClient.check(status: r.status, data: r.data)
        return try HubCoding.decode(type, from: r.data)
    }

    /// The checked body of a GET, for a reply that must be read from its own bytes (`CadRevision.decode`).
    private func rawGet(_ path: String) async throws -> Data { try await checked("GET", path) }

    private func checked(_ method: String, _ path: String, query: [String: String] = [:], body: Data? = nil,
                         timeout: TimeInterval = AskTimeouts.floor) async throws -> Data {
        let r = try await call(method, path, query: query, body: body, timeout: timeout)
        try HTTPHubClient.check(status: r.status, data: r.data)
        return r.data
    }

    // MARK: Printers

    func printers() async throws -> [Printer] { try await get([Printer].self, "/v1/printers") }
    func setPrinterOrder(_ ids: [String]) async throws -> [String] {
        let body = try HubCoding.makeEncoder().encode(PrinterOrderBody(order: ids))
        return try HubCoding.decode(PrinterOrderBody.self, from: try await checked("PUT", "/v1/printers/order", body: body)).order
    }
    func printer(id: String) async throws -> Printer { try await get(Printer.self, "/v1/printers/\(id)") }

    /// Status is PUSHED over the relay (an `ev` frame on the `printers` topic), not polled and not SSE. Each pushed
    /// snapshot is the whole printer list, so this yields the one printer asked for, as the same JSON `printer(id:)`
    /// returns. Unlike the HTTP stream it does not end when the connection drops: the transport reconnects underneath.
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> {
        let transport = self.transport
        return AsyncThrowingStream { continuation in
            let task = Task {
                let events = await transport.subscribe(topic: "printers")
                for await body in events {
                    guard let list = (try? JSONSerialization.jsonObject(with: body)) as? [[String: Any]],
                          let mine = list.first(where: { $0["id"] as? String == printerId }),
                          let data = try? JSONSerialization.data(withJSONObject: mine) else { continue }
                    continuation.yield(data)
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: Pairing a printer

    func discover() async throws -> [DiscoveredPrinter] {
        try HubCoding.decode([DiscoveredPrinter].self, from: try await checked("GET", "/v1/discover", timeout: 20))
    }

    func catalogue() async throws -> Catalogue { try await get(Catalogue.self, "/v1/catalogue") }

    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer {
        let body = try HubCoding.makeEncoder().encode(request)
        return try HubCoding.decode(Printer.self, from: try await checked("POST", "/v1/printers", body: body, timeout: 40))
    }

    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer {
        let body = try HubCoding.makeEncoder().encode(patch)
        return try HubCoding.decode(Printer.self, from: try await checked("PATCH", "/v1/printers/\(id)", body: body))
    }

    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport {
        let data = try await checked("DELETE", "/v1/printers/\(id)", query: ["keep_history": keepHistory ? "true" : "false"])
        return (try? HubCoding.decode(DeleteReport.self, from: data)) ?? DeleteReport()
    }

    // MARK: Commands

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome {
        let body = try HubCoding.makeEncoder().encode(command)
        let r = try await call("POST", "/v1/printers/\(printerId)/commands", body: body)
        return try HTTPHubClient.commandOutcome(status: r.status, data: r.data)
    }

    // MARK: Recordings

    func recordings(printerId: String) async throws -> [Recording] {
        var list = try await get([Recording].self, "/v1/printers/\(printerId)/recordings")
        for i in list.indices { list[i].printerId = printerId }
        return list
    }

    func prints(printerId: String) async throws -> [PrintRun] {
        try await printsOrRecordings(fetch: {
            var list = try await self.get([PrintRun].self, "/v1/printers/\(printerId)/prints")
            for i in list.indices { list[i].printerId = printerId }
            return list
        }, recordings: { try await self.recordings(printerId: printerId) })
    }

    /// THE WHOLE RECORDING, IN PAGES. One answer holding every picture of a long print cannot cross the relay: an entry is about
    /// 205 bytes of JSON and 274 sealed, the relay refuses a frame over 1 MiB (the hub stops at 1,040,384 bytes), so the ceiling is
    /// about 3,800 pictures and a 14,364-picture print weighs 3.95 MB. The user saw "Can't load the recording" for exactly that. So
    /// this walks the index `RecordingPaging.pageSize` pictures at a time, each answer starting where the last stopped, and puts
    /// them back together: the same list the home network returns in one go.
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { try await pagedIndex(jobId: jobId, since: nil) }

    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] { try await pagedIndex(jobId: jobId, since: since) }

    private func pagedIndex(jobId: String, since: Date?) async throws -> [IndexEntry] {
        let path = "/v1/recordings/\(jobId)/index"
        do {
            return try await RecordingPaging.collect(since: since, pageSize: RecordingPaging.pageSize) { from, limit in
                var q = ["limit": String(limit)]
                if let from { q["from"] = from }
                return try await self.get([IndexEntry].self, path, query: q)
            }
        } catch HubError.server(let status, _) where status == 413 {
            // A hub that predates `limit` ignores it and sends everything, which for a long print is over the ceiling.
            // Thinned is the only answer it can give that fits; a hub that has `limit` never reaches this line.
            var q = ["max": String(RecordingPaging.fallbackThinnedTo)]
            if let since { q["from"] = RecordingPaging.fromParameter(since) }
            return try await get([IndexEntry].self, path, query: q)
        }
    }

    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] {
        try await get([IndexEntry].self, "/v1/recordings/\(jobId)/index", query: ["max": String(maxFrames)])
    }

    // MARK: Pictures

    /// The hub's tunnel wraps a non-JSON answer as `{"content_type":..., "data_b64":...}` (an envelope body is JSON).
    func imageData(urlString: String) async throws -> Data {
        guard let (path, query) = Self.pathAndQuery(urlString) else { throw HubError.transport("Bad image address.") }
        let r = try await call("GET", path, query: query, timeout: 20)
        if r.status == 202 { throw HTTPHubClient.notReady(r.data) }
        guard (200..<300).contains(r.status) else { throw HTTPHubClient.cameraFailure(status: r.status, data: r.data) }
        guard let obj = (try? JSONSerialization.jsonObject(with: r.data)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64)
        else { throw HubError.decoding("The picture came back in a form the app did not expect.") }
        return bytes
    }

    func savedCameraPicture(liveUrl: String) async throws -> SavedCameraPicture {
        guard let url = SavedCameraPicture.address(liveUrl: liveUrl), let (path, _) = Self.pathAndQuery(url)
        else { throw HubError.notFound }
        return try await get(SavedCameraPicture.self, path)
    }

    func printPicture(urlString: String) async throws -> HubPicture {
        guard let (path, query) = Self.pathAndQuery(urlString) else { throw HubError.transport("Bad image address.") }
        let r = try await call("GET", path, query: query, timeout: 20)
        if r.status == 202 { throw HTTPHubClient.notReady(r.data) }
        if r.status == 404, let missing = PictureWire.missing(from: r.data) { throw missing }
        guard (200..<300).contains(r.status) else { throw HTTPHubClient.cameraFailure(status: r.status, data: r.data) }
        guard let obj = (try? JSONSerialization.jsonObject(with: r.data)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64)
        else { throw HubError.decoding("The picture came back in a form the app did not expect.") }
        return HubPicture(data: bytes, source: (obj["picture_source"] as? String).flatMap(HubPicture.Source.init))
    }

    /// Whatever the hub put in the JSON, reduced to what the hub is asked for: an absolute URL's address is dropped,
    /// because over the relay there is exactly one hub and it is the one paired.
    static func pathAndQuery(_ urlString: String) -> (String, [String: String])? {
        guard let c = URLComponents(string: urlString), c.path.hasPrefix("/") else { return nil }
        var q: [String: String] = [:]
        for item in c.queryItems ?? [] { q[item.name] = item.value ?? "" }
        return (c.path, q)
    }

    /// Pictures from a camera, through the relay, as discrete sealed frames.
    ///
    /// WHAT THIS IS NOT. It is not MJPEG and it is not live video. `GET /v1/cameras/<id>/live` is a response
    /// that never ends, so it cannot be one sealed request/response pair, and it answers 501 through the relay
    /// -- correctly, and still. This subscribes to the hub's `camera:<id>` topic instead, which pushes one
    /// sealed envelope per picture at about two a second. Everything that carried the stream before this
    /// existed (the envelope, the per-frame nonce, the relay's inability to read either) is unchanged.
    ///
    /// WHY TWO A SECOND AND NOT MORE. The cap is in the hub, next to the measurements that chose it
    /// (`CAMERA_*` in `relay_client.py`). Briefly: at the SV08's native 6.1 fps one watcher needs 8.1 Mbit/s
    /// of the CUSTOMER'S OWN UPLOAD, about four fifths of an ordinary uplink, which it shares with this very
    /// relay connection. An ordinary 4G link sustains about 1.5 fps anyway.
    ///
    /// The refusal this replaced said "Live video can't travel through PrinterPilot's relay". That was true
    /// and useless: it described the road and then left the screen empty. Pictures now arrive on that road.
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        guard let cameraId = Self.cameraId(fromLiveUrl: urlString) else {
            return AsyncThrowingStream {
                $0.finish(throwing: HubError.cameraUnavailable(
                    reason: "PrinterPilot could not work out which camera this is.",
                    fix: "Pull down to refresh the printer, then open the camera again."))
            }
        }
        // Only the newest picture waits for the reader (see `MJPEGLoader.bufferingPolicy`).
        return AsyncThrowingStream(bufferingPolicy: MJPEGLoader.bufferingPolicy) { continuation in
            let task = Task {
                for await body in await transport.subscribe(topic: "camera:\(cameraId)") {
                    if Task.isCancelled { break }
                    guard let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] else { continue }
                    if let problem = obj["problem"] as? [String: Any] {
                        // The hub's words for a person, passed through rather than re-worded here. Finishing
                        // the stream is what puts them on screen: `LiveCameraLoader` shows a refusal's reason
                        // and fix instead of "Connecting".
                        continuation.finish(throwing: HubError.cameraUnavailable(
                            reason: problem["reason"] as? String ?? "The camera is not sending pictures.",
                            fix: problem["fix"] as? String ?? "The printer's camera service may be switched off."))
                        return
                    }
                    if let b64 = obj["jpeg_b64"] as? String, let bytes = Data(base64Encoded: b64) {
                        continuation.yield(bytes)
                    }
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    /// `/v1/cameras/<id>/live` -> `<id>`. The hub gives the app this path and nothing else identifying the
    /// camera, so the topic name is derived from it rather than stored twice.
    static func cameraId(fromLiveUrl urlString: String) -> String? {
        guard let path = URLComponents(string: urlString)?.path else { return nil }
        let parts = path.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
        guard parts.count == 4, parts[0] == "v1", parts[1] == "cameras", parts[3] == "live",
              !parts[2].isEmpty else { return nil }
        return parts[2]
    }

    // MARK: Health and parity additions

    func health() async throws -> HubHealth {
        try HubCoding.decode(HubHealth.self, from: try await checked("GET", "/v1/health", timeout: AskTimeouts.liveness))
    }

    func analytics(printerId: String) async throws -> PrinterAnalytics {
        try await get(PrinterAnalytics.self, "/v1/printers/\(printerId)/analytics")
    }
    func objects(printerId: String) async throws -> PrintObjectsResponse {
        let r = try await call("GET", "/v1/printers/\(printerId)/objects", query: [:])
        try HTTPHubClient.checkObjects(status: r.status, data: r.data)
        return try HubCoding.decode(PrintObjectsResponse.self, from: r.data)
    }
    func files(printerId: String) async throws -> [HubFile] {
        try await get([HubFile].self, "/v1/printers/\(printerId)/files")
    }
    func fileMetadata(printerId: String, path: String) async throws -> FileMetadata {
        try await get(FileMetadata.self, "/v1/printers/\(printerId)/files/metadata", query: ["path": path])
    }
    func fileTools(printerId: String, path: String) async throws -> FileTools {
        try await get(FileTools.self, "/v1/printers/\(printerId)/files/tools", query: ["path": path])
    }
    func recentJobs(printerId: String) async throws -> [JobSummary] {
        try await get([JobSummary].self, "/v1/printers/\(printerId)/jobs")
    }
    func clearAlerts(printerId: String, scope: AlertClearScope) async throws {
        _ = try await checked("DELETE", "/v1/printers/\(printerId)/alerts", query: ["scope": scope.rawValue])
    }
    func clearAlert(printerId: String, alertId: String) async throws {
        _ = try await checked("DELETE", "/v1/printers/\(printerId)/alerts",
                              query: ["scope": AlertClearScope.live.rawValue, "id": alertId])
    }
    func overview() async throws -> HubOverview { try await get(HubOverview.self, "/v1/overview") }
    func restoreAlert(printerId: String, alertId: String) async throws -> Bool {
        let path = "/v1/printers/\(printerId)/alerts/\(alertId)/restore"
        let data = try await checked("POST", path)
        return (try? HubCoding.decode(RestoreAnswer.self, from: data))?.restored ?? false
    }
    func plateCleared(printerId: String) async throws {
        _ = try await checked("POST", "/v1/printers/\(printerId)/plate_cleared")
    }
    func retryControls(printerId: String) async throws -> ControlsRetryAnswer {
        let data = try await checked("POST", "/v1/printers/\(printerId)/controls/retry")
        return try HubCoding.decode(ControlsRetryAnswer.self, from: data)
    }
    func library() async throws -> [LibraryItem] {
        try await get(LibraryResponse.self, "/v1/library").items
    }
    func deleteModel(id: String) async throws {
        _ = try await checked("DELETE", "/v1/library/models/\(id)")
    }
    func renameModel(id: String, to name: String) async throws -> LibraryItem {
        let body = try HubCoding.makeEncoder().encode(["name": name])
        let data = try await checked("PATCH", "/v1/library/models/\(id)", body: body)
        return try HubCoding.decode(LibraryItem.self, from: data)
    }
    func updateNotificationPrefs(_ prefs: NotificationPrefsPayload) async throws {
        let body = try HubCoding.makeEncoder().encode(prefs)
        _ = try await checked("PUT", "/v1/notification-prefs", body: body)
    }
    func notificationPrefs() async throws -> HubNotificationPrefs {
        let data = try await checked("GET", "/v1/notification-prefs")
        return try HubCoding.decode(HubNotificationPrefs.self, from: data)
    }
    func setAICheck(printerId: String, on: Bool) async throws -> HubNotificationPrefs {
        let body = try JSONSerialization.data(withJSONObject: ["on": on])
        let r = try await call("PUT", "/v1/notification-prefs/ai-check/\(printerId)", body: body)
        try HTTPHubClient.checkAICheck(status: r.status, data: r.data)
        return try HubCoding.decode(HubNotificationPrefs.self, from: r.data)
    }
    /// OVER THE RELAY TOO, not only on the home network. A Live Activity is most useful when the
    /// customer is out of the house, which is exactly when the hub is reached this way.
    func registerLiveActivity(printerId: String, token: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["printer_id": printerId, "token": token])
        _ = try await checked("POST", "/v1/live-activity-token", body: body)
    }
    func registerLiveActivity(printerId: String, token: String, activityId: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["printer_id": printerId, "token": token,
                                                               "activity_id": activityId])
        _ = try await checked("POST", "/v1/live-activity-token", body: body)
    }
    func registerLiveActivityStartToken(_ token: String, device: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: LiveActivityChannelWire.startTokenBody(token, device: device))
        _ = try await checked("POST", "/v1/live-activity-start-token", body: body)
    }
    func liveActivityChannel() async throws -> String? {
        let body = try JSONSerialization.data(withJSONObject: LiveActivityChannelWire.channelBody())
        return LiveActivityChannelWire.channel(from: try await checked("POST", "/v1/live-activity-channel", body: body))
    }
    func reportLiveActivityChannelCard(channelId: String, startedAt: Date?) async throws -> Bool {
        let body = try JSONSerialization.data(withJSONObject: LiveActivityChannelWire.cardBody(channelId, startedAt: startedAt))
        return LiveActivityChannelWire.accepted(try await checked("POST", "/v1/live-activity-channel-card", body: body))
    }

    // MARK: Designs made on the Mac
    //
    // Away from home these used to fall through to the protocol's "not available" defaults, so a customer on the relay
    // was told the Mac could not design at all. Same paths and bodies as `HTTPHubClient`, through the relay.

    func cadIsAvailable() async -> Bool {
        (try? await get(CadVocabulary.self, "/v1/cad/vocabulary")) != nil
    }
    func cadDesigns() async throws -> [CadDesignSummary] { try await get([CadDesignSummary].self, "/v1/cad/designs") }
    func cadRevision(design: String, revision: String) async throws -> CadRevision {
        try CadRevision.decode(try await rawGet("/v1/cad/designs/\(design)/revisions/\(revision)"))
    }
    func createCadDesign(part: [String: Any], intent: String) async throws -> CadRevision {
        let body = try JSONSerialization.data(withJSONObject: ["part": part, "intent": intent])
        let r = try await call("POST", "/v1/cad/designs", body: body, timeout: AskTimeouts.prepare)
        try HTTPHubClient.check(status: r.status, data: r.data)
        return try CadRevision.decode(r.data)
    }

    func createCadDesign(fromModel modelId: String) async throws -> CadRevision {
        let body = try JSONSerialization.data(withJSONObject: CadFromModel.body(modelId: modelId))
        let r = try await call("POST", "/v1/cad/designs", body: body, timeout: AskTimeouts.prepare)
        try HTTPHubClient.check(status: r.status, data: r.data)
        return try CadRevision.decode(r.data)
    }

    // MARK: Designs, step by step (same paths and bodies as `HTTPHubClient`)

    func cadVocabulary() async throws -> CadVocabularyDoc {
        let r = try await call("GET", "/v1/cad/vocabulary", timeout: 30)
        try HTTPHubClient.cadCheck(status: r.status, data: r.data)
        return try HTTPHubClient.vocabulary(data: r.data)
    }
    func cadDesign(id: String) async throws -> CadDesignDetail { try await get(CadDesignDetail.self, "/v1/cad/designs/\(id)") }
    func changeCadDesign(design: String, parent: String?, change: CadChange, intent: String?) async throws -> CadRevision {
        var body: [String: Any] = ["change": change.json]
        if let parent { body["parent"] = parent }
        if let intent { body["intent"] = intent }
        return try CadRevision.decode(try await askPost("/v1/cad/designs/\(design)/revisions", body, timeout: 120))
    }
    func addCadAsset(design: String, data: Data) async throws -> CadAsset {
        // These hub routes are multipart, which a single sealed JSON relay request cannot carry; `chatAttach` shows the pattern that can.
        throw HubError.needsDirectConnection("Adding a picture to a design needs a direct connection to your Mac. Join the same Wi-Fi as your Mac and try again.")
    }
    func cadExport(design: String, revision: String, format: String) async throws -> Data {
        let r = try await call("GET", "/v1/cad/designs/\(design)/revisions/\(revision)/export", query: ["format": format], timeout: 90)
        // The hub sends a model as a streamed file, which its relay tunnel cannot carry (it answers 502). That is a limit of the
        // route, not a failure to retry, so it is said the way every other file the relay cannot carry is.
        if r.status == 502 {
            throw HubError.needsDirectConnection("Downloading a design's model needs a direct connection to your Mac. Join the same Wi-Fi as your Mac and try again.")
        }
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        guard let obj = (try? JSONSerialization.jsonObject(with: r.data)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64)
        else { throw HubError.decoding("The model came back in a form the app did not expect.") }
        return bytes
    }
    func cadPrintTime(design: String, revision: String) async throws -> CadJobInfo {
        try HubCoding.decode(CadJobInfo.self, from: try await askPost("/v1/cad/designs/\(design)/revisions/\(revision)/print-time", [:], timeout: 30))
    }
    func cadJob(id: String) async throws -> CadJobInfo { try await get(CadJobInfo.self, "/v1/cad/jobs/\(id)") }

    /// The shared chat's door (`ChatRawCarrier`), over the relay: the same request the HTTP client makes.
    func chatRaw(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
        let (p, q) = ChatRawPath.split(path)
        let r = try await call(method, p, query: Dictionary(q, uniquingKeysWith: { _, b in b }), body: json, timeout: timeout)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        return r.data
    }

    // MARK: Ask for anything (same paths and bodies as `HTTPHubClient`)

    private func askPost(_ path: String, _ json: [String: Any], timeout: TimeInterval) async throws -> Data {
        let body = try JSONSerialization.data(withJSONObject: json)
        let r = try await call("POST", path, body: body, timeout: timeout)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        return r.data
    }
    func askCapabilities() async throws -> AskCapabilities { try await get(AskCapabilities.self, "/v1/ask") }
    func askDesign(request: String) async throws -> AskedDesign { try await askDesign(request: request, printer: nil) }

    func askDesign(request: String, printer: String?) async throws -> AskedDesign {
        var json: [String: Any] = ["request": request]
        if let printer { json["printer"] = printer }
        return try HubCoding.decode(AskedDesign.self, from: try await askPost("/v1/ask/design", json, timeout: AskTimeouts.design))
    }

    /// `POST /v1/ask/design/options`. See `AskTimeouts` for why the limit is what it is.
    ///
    /// UNVERIFIED OVER THE RELAY. `RelayTransport` only ever RAISES a caller's timeout (`max(timeout,
    /// minimumTimeout)`), so nothing on the phone cuts this short. What is NOT checked from this repo is whether the
    /// relay service and the NGINX in front of it will hold a request open for ten minutes; that lives in
    /// the relay. The LAN route is the one measured.
    func askDesignOptions(request: String, printer: String? = nil, count: Int? = nil,
                          answers: String? = nil) async throws -> CadDesignOptions {
        var body: [String: Any] = ["request": request]
        if let printer { body["printer"] = printer }
        if let count { body["count"] = count }
        if let answers, !answers.isEmpty { body["answers"] = answers }
        return try HubCoding.decode(CadDesignOptions.self,
                                    from: try await askPost("/v1/ask/design/options", body, timeout: AskTimeouts.designOptions))
    }

    /// The hub answers this one with a whole body (not a streamed file), so the tunnel carries it as `data_b64`.
    func designOptionModel(optionSet: String, option: Int) async throws -> Data {
        let r = try await call("GET", "/v1/ask/design/options/\(optionSet)/\(option)/model", timeout: 90)
        if r.status == 502 {
            throw HubError.needsDirectConnection("This design's picture is too big to send through the internet link. Join the same Wi-Fi as your Mac to see it.")
        }
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        guard let obj = (try? JSONSerialization.jsonObject(with: r.data)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64)
        else { throw HubError.decoding("The design's picture came back in a form the app did not expect.") }
        return bytes
    }

    func chooseDesignOption(optionSet: String, option: Int) async throws -> CadRevision {
        try CadRevision.decode(try await askPost("/v1/ask/design/options/\(optionSet)/choose", ["option": option],
                                                 timeout: AskTimeouts.quick))
    }

    func discardDesignOptions(optionSet: String) async throws {
        _ = try await askPost("/v1/ask/design/options/\(optionSet)/discard", [:], timeout: 30)
    }
    func discardAskedDesign(id: String) async throws { _ = try await askPost("/v1/ask/design/\(id)/discard", [:], timeout: 30) }
    func reviseCadDesign(design: String, instruction: String) async throws -> CadRevisionChange {
        try HubCoding.decode(CadRevisionChange.self, from: try await askPost("/v1/cad/designs/\(design)/revisions",
                                                                              ["instruction": instruction], timeout: AskTimeouts.quick))
    }
    func revertCadDesign(design: String, to revision: String) async throws -> CadRevision {
        try CadRevision.decode(try await askPost("/v1/cad/designs/\(design)/revert", ["to": revision], timeout: 120))
    }
    func askWhy(question: String, subject: AskWhySubject) async throws -> AskWhyAnswer {
        try HubCoding.decode(AskWhyAnswer.self, from: try await askPost("/v1/ask/why",
                                                                         ["question": question, "subject": subject.json], timeout: 120))
    }
    func chatNewThread() async throws -> ChatThreadRef {
        try HubCoding.decode(ChatThreadRef.self, from: try await askPost("/v1/chat/threads", [:], timeout: 30))
    }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        var body: [String: Any] = ["message": message]
        if let filePath { body["file"] = ["path": filePath] }
        if let attachmentId { body["file"] = ["attachment_id": attachmentId] }
        return try HubCoding.decode(ChatTurnTicket.self, from: try await askPost("/v1/chat/threads/\(thread)/turns", body, timeout: 30))
    }
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef {
        try await ChatAttachmentUpload.run(thread: thread, name: name, data: data) { path, json in
            try await self.askPost(path, json, timeout: 60)
        }
    }
    func chatJob(id: String) async throws -> ChatJobStatus { try await get(ChatJobStatus.self, "/v1/chat/jobs/\(id)") }
    func chatStop(thread: String) async throws { _ = try await askPost("/v1/chat/threads/\(thread)/stop", [:], timeout: 30) }
    func chatAttachmentPiece(thread: String, attachment: String, offset: Int, length: Int) async throws -> ChatAttachmentPiece {
        let q = Dictionary(uniqueKeysWithValues: ChatAttachmentDownload.query(offset: offset, length: length).map { ($0.name, $0.value) })
        return try await get(ChatAttachmentPiece.self, ChatAttachmentDownload.path(thread: thread, attachment: attachment), query: q)
    }
    func chatThreads() async throws -> [ChatThreadSummary] {
        try await get(ChatThreadList.self, ChatThreadPaging.listPath).threads
    }
    func chatDeleteThread(id: String) async throws {
        let r = try await call("DELETE", ChatThreadPaging.path(id), timeout: 30)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
    }
    func chatMemory() async throws -> ChatMemoryList { try await get(ChatMemoryList.self, "/v1/chat/memory") }
    func modelInspect(modelId: String) async throws -> ModelInspection {
        try HubCoding.decode(ModelInspection.self, from: try await askPost("/v1/cad/model/inspect", ["base": ["model": modelId]], timeout: 300))
    }
    func modelEdit(_ request: ModelEditRequest) async throws -> ModelEditResult {
        try HubCoding.decode(ModelEditResult.self, from: try await askPost("/v1/cad/model/edit", request.body, timeout: 300))
    }
    /// Mesh work runs in the same sandbox under the same lock, up to 120 s, behind any other model job.
    func meshCombine(_ request: MeshCombineRequest) async throws -> MeshCombineResult {
        try HubCoding.decode(MeshCombineResult.self, from: try await askPost("/v1/cad/mesh", request.body, timeout: 300))
    }
    func modelMeasure(_ request: ModelMeasureRequest) async throws -> ModelMeasurement {
        try HubCoding.decode(ModelMeasurement.self, from: try await askPost("/v1/cad/model/measure", request.body, timeout: 300))
    }
    func modelFromStep(modelId: String, name: String?) async throws -> MeshCombineResult {
        try HubCoding.decode(MeshCombineResult.self, from: try await askPost("/v1/cad/model/from-step", ModelWorkWire.fromStepBody(modelId: modelId, name: name), timeout: 300))
    }
    func fuseInspect(path: String) async throws -> FuseInspection {
        try HubCoding.decode(FuseInspection.self, from: try await askPost("/v1/fuse/inspect", ["path": path], timeout: 300))
    }
    func fuseApply(path: String, slice: SliceRequest?) async throws -> FuseResult {
        try HubCoding.decode(FuseResult.self, from: try await askPost("/v1/fuse/apply", try FuseWire.applyBody(path: path, slice: slice), timeout: 600))
    }
    func chatForgetMemory(id: Int) async throws {
        let r = try await call("DELETE", "/v1/chat/memory/\(id)", timeout: 30)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
    }
    func chatForgetAllMemory() async throws -> Int {
        let r = try await call("DELETE", "/v1/chat/memory", timeout: 30)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        return (try? HubCoding.decode(ChatMemoryForgotAll.self, from: r.data))?.deleted ?? 0
    }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage {
        let q = Dictionary(uniqueKeysWithValues: ChatThreadPaging.query(from: from, measuredFrom: measuredFrom).map { ($0.name, $0.value) })
        return try await get(ChatThreadPage.self, ChatThreadPaging.path(id), query: q)
    }

    func askAISearch(description: String) async throws -> AISearchAnswer {
        try HubCoding.decode(AISearchAnswer.self, from: try await askPost("/v1/ask/ai-search", ["description": description],
                                                                          timeout: AskTimeouts.aiSearch))
    }
    /// The relay carries one answer per request and cannot hold a stream open, so a find cannot arrive as it is judged. That is
    /// NOT "cannot search": this asks the hub to run the same agentic search the stream runs, to the end, in ONE request
    /// (`/v1/ask/ai-search/run`), and replays its events. `answered_at_once` goes first, before the wait, so the screen makes no
    /// claim to be still looking. See `AISearchEvent.runEvents`. Cancelling the iteration cancels the request on the phone; the hub
    /// finishes its bounded run (the relay cannot tell it to stop).
    func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    // Said before the wait, so the screen is honest from the first frame and not only once the answer lands.
                    continuation.yield(try JSONSerialization.data(withJSONObject: ["type": "answered_at_once"]))
                    let body = try await self.askPost("/v1/ask/ai-search/run", ["description": description], timeout: AskTimeouts.aiSearch)
                    for e in try AISearchEvent.runEvents(from: body) { continuation.yield(e) }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer {
        try HubCoding.decode(AISearchAnswer.self, from: try await askPost("/v1/ask/ai-search/similar",
                                                                          ["description": description, "id": id],
                                                                          timeout: AskTimeouts.aiSearch))
    }

    func aiSearchHistory() async throws -> [AISearchPast] {
        try await get(AISearchPastList.self, "/v1/ask/ai-search/history").searches
    }
    func aiSearchHistoryEntry(id: String) async throws -> AISearchPastFull {
        let r = try await call("GET", "/v1/ask/ai-search/history/\(HTTPHubClient.pathSegment(id))", timeout: 60)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        return try AISearchPastFull.decode(r.data)
    }
    func aiSearchHistoryDelete(id: String) async throws {
        let r = try await call("DELETE", "/v1/ask/ai-search/history/\(HTTPHubClient.pathSegment(id))")
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
    }

    func cadShapes() async throws -> ShapeCatalogue { try await get(ShapeCatalogue.self, "/v1/cad/shapes") }
    func cadShapeThumbnails(ids: [String]) async throws -> ShapeThumbnailsPage {
        try await get(ShapeThumbnailsPage.self, "/v1/cad/shapes/thumbnails",
                      query: ids.isEmpty ? [:] : ["ids": ids.joined(separator: ",")])
    }
    func cadPreview(kind: String, params: [String: Any]) async throws -> ShapePreview {
        let body = try JSONSerialization.data(withJSONObject: ["kind": kind, "params": params])
        let r = try await call("POST", "/v1/cad/preview", body: body, timeout: 60)
        try HTTPHubClient.cadCheck(status: r.status, data: r.data)
        // An answer that is not JSON arrives wrapped as {"content_type", "data_b64"}, as a camera picture does.
        guard let obj = (try? JSONSerialization.jsonObject(with: r.data)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64)
        else { throw HubError.decoding("The preview came back in a form the app did not expect.") }
        return try HTTPHubClient.shapePreview(data: bytes)
    }

    func cadPreviewPart(part: [String: Any], design: String?) async throws -> ShapePreview {
        let body = try JSONSerialization.data(withJSONObject: HTTPHubClient.partPreviewBody(part: part, design: design))
        let r = try await call("POST", "/v1/cad/preview", body: body, timeout: 60)
        try HTTPHubClient.partPreviewCheck(status: r.status, data: r.data, part: part)
        guard let obj = (try? JSONSerialization.jsonObject(with: r.data)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64)
        else { throw HubError.decoding("The preview came back in a form the app did not expect.") }
        return try HTTPHubClient.shapePreview(data: bytes)
    }

    func cadSketchSolve(sketch: [String: Any]) async throws -> CadSketchSolution {
        let body = try JSONSerialization.data(withJSONObject: ["sketch": sketch])
        let r = try await call("POST", "/v1/cad/sketch/solve", body: body, timeout: 30)
        try HTTPHubClient.cadCheck(status: r.status, data: r.data)
        return try CadSketchSolution.parse(r.data)
    }

    func importModel(fileURL: URL?, origin: ModelOrigin) async throws -> LibraryItem {
        throw HubError.needsDirectConnection("Adding a file from this phone needs a direct connection to your Mac. Join the same Wi-Fi as your Mac and try again.")
    }

    func inspectAdapt(path: String) async throws -> AdaptInspection {
        let body = try HubCoding.makeEncoder().encode(["path": path])
        return try HubCoding.decode(AdaptInspection.self, from: try await checked("POST", "/v1/adapt/inspect", body: body, timeout: AskTimeouts.prepare))
    }
    func applyAdapt(_ request: AdaptApplyRequest) async throws -> AdaptJob {
        let body = try HubCoding.makeEncoder().encode(request)
        return try HubCoding.decode(AdaptJob.self, from: try await checked("POST", "/v1/adapt/apply", body: body, timeout: AskTimeouts.prepare))
    }
    func addCopies(_ request: CopiesRequest) async throws -> CopiesResult {
        let body = try HubCoding.makeEncoder().encode(request)
        let r = try await call("POST", "/v1/adapt/copies", body: body, timeout: AskTimeouts.prepare)
        return try HubCoding.decode(CopiesResult.self, from: try HTTPHubClient.copiesResult(status: r.status, data: r.data))
    }
    func copiesFit(_ request: FitsRequest) async throws -> FitsAnswer {
        let body = try HubCoding.makeEncoder().encode(request)
        let r = try await call("POST", "/v1/adapt/fits", body: body, timeout: AskTimeouts.prepare)
        return try HubCoding.decode(FitsAnswer.self, from: try HTTPHubClient.fitsResult(status: r.status, data: r.data))
    }
    func sizeTable(_ request: SizeTableRequest) async throws -> SizeTableAnswer {
        let body = try HubCoding.makeEncoder().encode(request)
        let r = try await call("POST", "/v1/adapt/size-table", body: body, timeout: AskTimeouts.prepare)
        return try HubCoding.decode(SizeTableAnswer.self, from: try HTTPHubClient.fitsResult(status: r.status, data: r.data))
    }
    func sizeEstimate(_ request: SizeEstimateRequest) async throws -> SizeEstimateAnswer {
        let body = try HubCoding.makeEncoder().encode(request)
        let r = try await call("POST", "/v1/adapt/size-estimate", body: body, timeout: AskTimeouts.prepare)
        return try HubCoding.decode(SizeEstimateAnswer.self, from: try HTTPHubClient.fitsResult(status: r.status, data: r.data))
    }
    func sliceAdaptJob(id: String) async throws -> AdaptJob {
        try HubCoding.decode(AdaptJob.self, from: try await checked("POST", "/v1/adapt/jobs/\(id)/slice", body: Data("{}".utf8), timeout: AskTimeouts.prepare))
    }
    func adaptJob(id: String) async throws -> AdaptJob {
        let r = try await call("GET", "/v1/adapt/jobs/\(id)", timeout: AskTimeouts.prepare)
        try HTTPHubClient.check(status: r.status, data: r.data)
        return try HubCoding.decode(AdaptJob.self, from: r.data)
    }

    // MARK: Queue

    private func queueCall(_ method: String, _ path: String, body: Data? = nil) async throws -> Data {
        let r = try await call(method, path, body: body, timeout: 30)
        return try HTTPHubClient.queueResult(status: r.status, data: r.data)
    }

    func queue() async throws -> QueueSnapshot {
        try HubCoding.decode(QueueSnapshot.self, from: try await queueCall("GET", "/v1/queue"))
    }
    func queueCandidates() async throws -> [QueueCandidate] {
        try HubCoding.decode([QueueCandidate].self, from: try await queueCall("GET", "/v1/queue/candidates"))
    }
    func addToQueue(_ request: AddToQueueRequest) async throws -> QueueEntry {
        let body = try HubCoding.makeEncoder().encode(request)
        return try HubCoding.decode(QueueEntry.self, from: try await queueCall("POST", "/v1/queue", body: body))
    }
    func removeFromQueue(id: String) async throws {
        _ = try await queueCall("DELETE", "/v1/queue/\(id)")
    }
    func reorderQueue(_ order: [String]) async throws -> QueueSnapshot {
        let body = try HubCoding.makeEncoder().encode(QueueOrderRequest(order: order))
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueCall("PUT", "/v1/queue/order", body: body))
    }
    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer {
        let body = try HubCoding.makeEncoder().encode(QueueStartRequest(printer: printerId, sendAnyway: sendAnyway))
        return try HubCoding.decode(QueueTransfer.self, from: try await queueCall("POST", "/v1/queue/\(id)/start", body: body))
    }
    func queueTransfer(id: String) async throws -> QueueTransfer {
        try HubCoding.decode(QueueTransfer.self, from: try await queueCall("GET", "/v1/queue/\(id)/transfer"))
    }
    func queueTools(id: String, printerId: String) async throws -> FileTools {
        try await get(FileTools.self, "/v1/queue/\(id)/tools", query: ["printer": printerId])
    }
    func printerTrays(printerId: String) async throws -> [LoadedTray] {
        try await get(LoadedTrays.self, "/v1/printers/\(printerId)/trays").trays
    }
    func startQueuedMapped(id: String, _ request: QueueStartRequest) async throws -> QueueTransfer {
        let body = try HubCoding.makeEncoder().encode(request)
        return try HubCoding.decode(QueueTransfer.self, from: try await queueCall("POST", "/v1/queue/\(id)/start", body: body))
    }

    // MARK: Named queues and lists
    //
    // The same wire code serves the direct and the relay client: both build (method, path, body) and decode the answer.
    func editQueueEntry(id: String, _ edit: QueueEntryEdit) async throws -> QueueSnapshot {
        let spec = QueueRoutes.editEntry(id: id, edit)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(spec))
    }
    func reorderQueue(_ order: [String], queueId: String) async throws -> QueueSnapshot {
        let spec = QueueRoutes.reorder(order, queueId: queueId)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(spec))
    }
    func createQueue(name: String, printers: QueueLinks) async throws -> QueueSnapshot {
        let spec = QueueRoutes.createQueue(name: name, printers: printers)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(spec))
    }
    func editQueue(id: String, name: String?, printers: QueueLinks?) async throws -> QueueSnapshot {
        let spec = QueueRoutes.editQueue(id: id, name: name, printers: printers)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(spec))
    }
    func deleteQueue(id: String, moveTo: String?) async throws -> QueueSnapshot {
        let spec = QueueRoutes.deleteQueue(id: id, moveTo: moveTo)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(spec))
    }
    func orderQueues(_ order: [String]) async throws -> QueueSnapshot {
        let spec = QueueRoutes.orderQueues(order)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(spec))
    }
    func lists() async throws -> ListsSnapshot { try await listCall(ListRoutes.all()) }
    func createList(name: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.create(name: name)) }
    func renameList(id: String, name: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.rename(id: id, name: name)) }
    func deleteList(id: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.delete(id: id)) }
    func orderLists(_ order: [String]) async throws -> ListsSnapshot { try await listCall(ListRoutes.order(order)) }
    func addToList(id: String, _ request: ListAddRequest) async throws -> ListsSnapshot { try await listCall(ListRoutes.add(id: id, request)) }
    func removeFromList(id: String, item: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.remove(id: id, item: item)) }
    func moveListItem(id: String, item: String, to list: String) async throws -> ListsSnapshot {
        try await listCall(ListRoutes.move(id: id, item: item, to: list))
    }
    func orderListItems(id: String, _ order: [String]) async throws -> ListsSnapshot { try await listCall(ListRoutes.orderItems(id: id, order)) }

    private func queueRoute(_ spec: HubCall) async throws -> Data {
        let r = try await self.call(spec.method, spec.path, query: spec.query, body: spec.body, timeout: 30)
        return try HTTPHubClient.queueResult(status: r.status, data: r.data)
    }

    private func listCall(_ spec: HubCall) async throws -> ListsSnapshot {
        let r = try await self.call(spec.method, spec.path, query: spec.query, body: spec.body, timeout: 30)
        return try HubCoding.decode(ListsSnapshot.self, from: try HTTPHubClient.listResult(status: r.status, data: r.data))
    }


    func gcodeInfo(path: String) async throws -> GcodeInfo {
        let r = try await call("GET", "/v1/files/gcode", query: ["path": path], timeout: 30)
        return try HubCoding.decode(GcodeInfo.self, from: try FilesWire.result(status: r.status, data: r.data))
    }
    func gcodeCheck(path: String, printerId: String) async throws -> Preflight {
        let r = try await call("GET", "/v1/files/gcode/check", query: ["path": path, "printer": printerId], timeout: 180)
        return try HubCoding.decode(Preflight.self, from: try FilesWire.result(status: r.status, data: r.data))
    }

    func printFiles(printerId: String, file: String, startedAt: Date?) async throws -> PrintFiles {
        let r = try await call("GET", "/v1/print-files",
                               query: PrintFilesQuery.items(printerId: printerId, file: file, startedAt: startedAt), timeout: 30)
        return try HubCoding.decode(PrintFiles.self, from: try FilesWire.result(status: r.status, data: r.data))
    }

    func printTimelapse(printId: String, retry: Bool) async throws -> PrintTimelapse {
        let r = try await call("GET", "/v1/prints/\(PrintTimelapseWire.escaped(printId))/timelapse",
                               query: retry ? ["retry": "1"] : [:], timeout: 20)
        return try HubCoding.decode(PrintTimelapse.self, from: try FilesWire.result(status: r.status, data: r.data))
    }

    func printFacts(printId: String) async throws -> PrintFacts {
        let r = try await call("GET", "/v1/prints/\(PrintTimelapseWire.escaped(printId))/facts", timeout: 30)
        return try HubCoding.decode(PrintFacts.self, from: try FilesWire.result(status: r.status, data: r.data))
    }

    /// AWAY FROM HOME THE VIDEO COMES IN PIECES. The relay carries JSON only, one frame under 1 MiB, so the hub keeps a relay-sized
    /// version (720 p, about 4 MB for 50 s) and sends it as JSON pieces that each fit a frame; this puts them back together in a
    /// file. Words, never "update your hub", when the hub offers none (a printer's own big video is direct-only).
    func downloadPrintTimelapse(printId: String) async throws -> URL {
        let dest = PrintTimelapseWire.localFile(printId: printId, relay: true)
        if PrintTimelapseWire.isUsable(dest) { return dest }
        let id = PrintTimelapseWire.escaped(printId)
        do {
            try await TimelapseRelay.assemble(dest: dest) { offset in
                let r = try await self.call("GET", "/v1/prints/\(id)/timelapse/part",
                                            query: ["offset": String(offset), "length": String(TimelapseRelay.chunk)], timeout: 60)
                if r.status == 404 || r.status == 501 {
                    throw HubError.needsDirectConnection("This timelapse is too big to send from outside your home. Join the same Wi-Fi as your Mac to watch it.")
                }
                return try HubCoding.decode(TimelapsePart.self, from: try FilesWire.result(status: r.status, data: r.data))
            }
        } catch let e as HubError { throw e }
        catch { if HubError.isCancellation(error) { throw HubError.cancelled }; throw error }
        return dest
    }

    func printElsewhere(printerId: String, file: String, startedAt: Date?) async throws -> PrintElsewhere {
        let r = try await call("GET", "/v1/print-elsewhere",
                               query: PrintFilesQuery.items(printerId: printerId, file: file, startedAt: startedAt), timeout: 45)
        return try HubCoding.decode(PrintElsewhere.self, from: try FilesWire.result(status: r.status, data: r.data))
    }

    func plateLayout(printerId: String, file: String, startedAt: Date?) async throws -> PlateLayout {
        let r = try await call("GET", "/v1/print-files/plate",
                               query: PrintFilesQuery.items(printerId: printerId, file: file, startedAt: startedAt), timeout: 30)
        return try HubCoding.decode(PlateLayout.self, from: try FilesWire.result(status: r.status, data: r.data))
    }

    func findOriginal(printerId: String, file: String, online: Bool) async throws -> FindOriginalResult {
        let body = try PrintFilesBody.findOriginal(printerId: printerId, file: file, online: online)
        let r = try await call("POST", "/v1/print-files/find-original", body: body, timeout: 150)
        return try HubCoding.decode(FindOriginalResult.self, from: try FilesWire.result(status: r.status, data: r.data))
    }
    func linkPrintFile(printerId: String, file: String, path: String?, libraryId: String?, scale: Double?) async throws -> PrintFiles {
        let body = try PrintFilesBody.link(printerId: printerId, file: file, path: path, libraryId: libraryId, scale: scale)
        let r = try await call("POST", "/v1/print-files/link", body: body, timeout: 30)
        return try HubCoding.decode(PrintFiles.self, from: try FilesWire.result(status: r.status, data: r.data))
    }
    func gcodeSettings(path: String) async throws -> PrintSettingsRecord {
        let r = try await call("GET", "/v1/files/gcode/settings", query: ["path": path], timeout: 30)
        return try PrintSettingsRecord.parse(try FilesWire.result(status: r.status, data: r.data))
    }

    // MARK: Model sites, native (JSON only, so every route travels the relay as it is)

    private func sitesCall(_ method: String, _ path: String, query: [(String, String)] = [], body: Data? = nil,
                           timeout: TimeInterval = 60) async throws -> Data {
        let r = try await call(method, path, query: Dictionary(query, uniquingKeysWith: { a, _ in a }), body: body, timeout: timeout)
        return try SitesWire.result(status: r.status, data: r.data)
    }
    private func cursorQuery(_ cursor: String?) -> [(String, String)] { cursor.map { [("cursor", $0)] } ?? [] }

    func sitesOverview() async throws -> SitesOverview {
        try HubCoding.decode(SitesOverview.self, from: try await sitesCall("GET", "/v1/sites"))
    }
    func siteHome(site: String) async throws -> SiteHome {
        try HubCoding.decode(SiteHome.self, from: try await sitesCall("GET", SitesWire.path(site, "/browse")))
    }
    func siteModels(site: String, query: SiteQuery) async throws -> SiteCardPage {
        try HubCoding.decode(SiteCardPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/models"), query: query.items))
    }
    func siteModel(site: String, id: String) async throws -> SiteModelPage {
        try HubCoding.decode(SiteModelPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/models/\(SitesWire.seg(id))")))
    }
    func siteFits(site: String, id: String) async throws -> SiteFits {
        try HubCoding.decode(SiteFits.self, from: try await sitesCall("GET", SitesWire.path(site, "/models/\(SitesWire.seg(id))/fits")))
    }
    func siteComments(site: String, id: String, cursor: String?) async throws -> SiteCommentPage {
        try HubCoding.decode(SiteCommentPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/models/\(SitesWire.seg(id))/comments"),
                                                                            query: cursorQuery(cursor)))
    }
    func siteDesigner(site: String, id: String, cursor: String?) async throws -> SiteDesignerPage {
        try HubCoding.decode(SiteDesignerPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/designers/\(SitesWire.seg(id))"),
                                                                             query: cursorQuery(cursor)))
    }
    func siteMine(site: String, kind: SiteMineKind, cursor: String?, collection: String?) async throws -> SiteCardPage {
        try HubCoding.decode(SiteCardPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/mine/\(kind.rawValue)"),
                                                                         query: cursorQuery(cursor) + (collection.map { [("collection", $0)] } ?? [])))
    }
    func siteNormalise(site: String, kind: SiteNormaliseKind, payload: Data, context: Data) async throws -> Data {
        try await sitesCall("POST", SitesWire.path(site, "/normalise"),
                            body: try SitesWire.normaliseBody(kind: kind, payload: payload, context: context))
    }
    func siteRecent() async throws -> [SiteCard] {
        try HubCoding.decode(SiteCardPage.self, from: try await sitesCall("GET", "/v1/sites/recent")).items
    }
    func siteAdd(site: String, id: String, request: SiteAddRequest) async throws -> LibraryItem {
        try SitesWire.addedItem(try await sitesCall("POST", SitesWire.path(site, "/models/\(SitesWire.seg(id))/add"),
                                                    body: try JSONSerialization.data(withJSONObject: request.json), timeout: 600))
    }
    func siteMeasure(site: String, id: String, request: SiteAddRequest) async throws -> SiteMeasured {
        try HubCoding.decode(SiteMeasured.self, from: try await sitesCall("POST", SitesWire.path(site, "/models/\(SitesWire.seg(id))/measure"),
                                                                           body: try JSONSerialization.data(withJSONObject: request.json), timeout: 600))
    }

    // MARK: Files on the Mac

    private func filesCall(_ path: String, query: [String: String] = [:]) async throws -> Data {
        let r = try await call("GET", path, query: query, timeout: 30)
        return try FilesWire.result(status: r.status, data: r.data)
    }

    func filePlaces() async throws -> [FilePlace] {
        try HubCoding.decode(FilePlacesResponse.self, from: try await filesCall("/v1/files/places")).places
    }
    func listFolder(path: String) async throws -> FileListing {
        try HubCoding.decode(FileListing.self, from: try await filesCall("/v1/files/list", query: ["path": path]))
    }
    // MARK: The PrinterPilot folder (JSON only, so it travels the relay like any other call)

    private func folderCall(_ method: String, _ path: String, body: Data? = nil) async throws -> Data {
        let r = try await call(method, path, body: body, timeout: 600)
        return try FilesWire.result(status: r.status, data: r.data)
    }

    func openInFolder(path: String) async throws -> FolderOpenAnswer {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: nil))
        return try HubCoding.decode(FolderOpenAnswer.self, from: try await folderCall("POST", "/v1/folder/open", body: body))
    }
    func chooseForFile(path: String, choice: FolderChoice) async throws -> FolderChosen {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: choice.rawValue))
        return try HubCoding.decode(FolderChosen.self, from: try await folderCall("POST", "/v1/folder/choose", body: body))
    }
    func forgetFolderChoice(path: String) async throws {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: nil))
        _ = try await folderCall("POST", "/v1/folder/forget", body: body)
    }

    func modelPage(key: String) async throws -> ModelPageDoc? {
        let r = try await call("GET", "/v1/model-page", query: ["key": key])
        return try ModelPageWire.doc(status: r.status, data: r.data)
    }
    func saveModelPage(key: String, state: ModelPageState) async throws {
        let body = try HubCoding.makeEncoder().encode(ModelPagePut(key: key, state: state))
        _ = try await folderCall("PUT", "/v1/model-page", body: body)
    }
    func forgetModelPage(key: String) async throws {
        let r = try await call("DELETE", "/v1/model-page", query: ["key": key])
        _ = try FilesWire.result(status: r.status, data: r.data)
    }
    func recentFiles() async throws -> [RecentFile] {
        try HubCoding.decode(RecentFilesResponse.self, from: try await folderCall("GET", "/v1/folder/recents")).items
    }
    // All three are JSON over the same `folderCall`, so they work over the relay unchanged. The thumbnail route
    // is NOT here: it returns image bytes and goes through `imageData`, like every other hub picture.
    func folderFiles() async throws -> PilotFolder {
        try HubCoding.decode(PilotFolder.self, from: try await folderCall("GET", "/v1/folder/files"))
    }
    func saveFile(source: String, target: String) async throws -> FileSaved {
        let body = try HubCoding.makeEncoder().encode(FileSaveRequest(source: source, target: target, name: nil))
        return try HubCoding.decode(FileSaved.self, from: try await folderCall("POST", "/v1/folder/save", body: body))
    }
    func saveFileAs(source: String, name: String) async throws -> FileSaved {
        let body = try HubCoding.makeEncoder().encode(FileSaveRequest(source: source, target: nil, name: name))
        return try HubCoding.decode(FileSaved.self, from: try await folderCall("POST", "/v1/folder/save-as", body: body))
    }
    func renameFolderFile(path: String, to name: String) async throws -> FileRenamed {
        let body = try HubCoding.makeEncoder().encode(FileRenameRequest(path: path, name: name))
        return try HubCoding.decode(FileRenamed.self, from: try await folderCall("POST", "/v1/folder/rename", body: body))
    }
    func deleteFolderFile(path: String) async throws -> FileTrashed {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: nil))
        return try HubCoding.decode(FileTrashed.self, from: try await folderCall("POST", "/v1/folder/delete", body: body))
    }

    /// The relay envelope carries JSON only, so a file's bytes cannot come this way. Choosing a file does not need
    /// them (the hub reads it on the Mac); only the preview is lost.
    func downloadMacFile(path: String, name: String) async throws -> URL {
        throw HubError.needsDirectConnection("A preview of this file needs a direct connection to your Mac. Join the same Wi-Fi as your Mac to see it. You can still choose the file.")
    }

    /// The 3MF is sent to the hub as the request body, which over the relay must be JSON.
    func preview3MF(fileURL: URL) async throws -> ModelPreview3MF {
        throw HubError.needsDirectConnection("Previewing a 3MF file needs a direct connection to your Mac. Join the same Wi-Fi as your Mac to see it.")
    }

    /// Plain JSON in and out, so it travels the relay like any other call. A full-size preview (~2.8 MB for a 2-million-
    /// triangle model) does NOT fit the relay's 1 MiB frame, so this asks for `relayMaxTriangles`; the hub also measures the
    /// reply and simplifies further until it fits (hub/tests/test_preview_heavy.py). A hub older than that ignores the
    /// field, and a detailed model then still comes back as the relay's 413 in words.
    func previewModel(path: String?, adaptJob: String?) async throws -> ModelPreview3MF {
        try await previewModel(path: path, adaptJob: adaptJob, plate: nil)
    }

    func previewModel(path: String?, adaptJob: String?, plate: Int?) async throws -> ModelPreview3MF {
        let body = try HubCoding.makeEncoder().encode(PreviewModelRequest(path: path, adaptJob: adaptJob,
                                                                          maxTriangles: PreviewModelRequest.relayMaxTriangles, plate: plate))
        let r = try await call("POST", "/v1/preview/model", body: body, timeout: 120)
        try HTTPHubClient.checkPreview(status: r.status, data: r.data)
        return try HubCoding.decode(ModelPreview3MF.self, from: r.data)
    }

    /// FULL DETAIL OVER THE RELAY: each chunk is one sealed frame under the relay's 1 MiB (the hub sizes them, 500 KB before
    /// base64), and the packed mesh is joined here. See `PackedPreview`.
    func previewModelFull(path: String?, adaptJob: String?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? {
        try await previewModelFull(path: path, adaptJob: adaptJob, plate: nil, progress: progress)
    }

    func previewModelFull(path: String?, adaptJob: String?, plate: Int?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? {
        try await PackedPreview.load(progress: progress) { i in
            let body = try HubCoding.makeEncoder().encode(PreviewModelRequest(path: path, adaptJob: adaptJob,
                                                                              maxTriangles: PreviewModelRequest.fullDetail, chunk: i, plate: plate))
            let r = try await call("POST", "/v1/preview/model", body: body, timeout: 300)
            try HTTPHubClient.checkPreview(status: r.status, data: r.data)
            return r.data
        }
    }

    /// Plain JSON both ways, and sized for this transport: the hub sends a window of layers at a time so no reply passes
    /// the relay's 1 MiB frame (hub/printerpilot_hub/slicer/toolpaths.py, `WINDOW_JSON_BYTES`).
    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary {
        try await toolpathCall(ToolpathRequest(job: job, path: path, wait: false))
    }

    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        try await toolpathCall(ToolpathRequest(job: job, path: path, from: from, count: count, travel: travel ? true : nil,
                                               scalars: true, wait: false))
    }

    func toolpathLayerPart(job: String?, path: String?, from: Int, part: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        try await toolpathCall(ToolpathRequest(job: job, path: path, from: from, count: count, travel: travel ? true : nil,
                                               scalars: true, wait: false, parts: true, part: part > 0 ? part : nil))
    }

    /// As `HTTPHubClient.toolpathCall`: a 202 (the hub still reading a big file) is thrown as `ToolpathParsing`.
    private func toolpathCall<T: Decodable>(_ request: ToolpathRequest) async throws -> T {
        let body = try HubCoding.makeEncoder().encode(request)
        let r = try await call("POST", "/v1/preview/toolpaths", body: body, timeout: 120)
        if let parsing = ToolpathParsing.from(status: r.status, data: r.data) { throw parsing }
        try HTTPHubClient.checkPreview(status: r.status, data: r.data)
        return try HubCoding.decode(T.self, from: r.data)
    }

    func bedSize(printerId: String) async throws -> BedSize {
        try await get(BedSize.self, "/v1/printers/\(printerId)/bed")
    }

    // MARK: Designs (CAD)

    func bedMesh(printerId: String) async throws -> BedMesh {
        try await get(BedMesh.self, "/v1/printers/\(printerId)/bed-mesh")
    }

    func printerMacros(printerId: String, includeSecrets: Bool) async throws -> PrinterMacros {
        try await get(PrinterMacros.self, "/v1/printers/\(printerId)/config/macros",
                      query: includeSecrets ? ["include_secrets": "1"] : [:])
    }

    // MARK: The printer page's panels (read-only; the same routes, carried over the relay)

    func consoleLog(printerId: String, count: Int) async throws -> ConsoleLog {
        try await get(ConsoleLog.self, "/v1/printers/\(printerId)/console", query: ["count": "\(count)"])
    }
    func commandCatalog(printerId: String) async throws -> CommandCatalog {
        try await get(CommandCatalog.self, "/v1/printers/\(printerId)/commands/catalog")
    }
    func tempHistory(printerId: String, seconds: Int) async throws -> TempHistory {
        try await get(TempHistory.self, "/v1/printers/\(printerId)/temps/history", query: ["seconds": "\(seconds)"])
    }
    func printerSystem(printerId: String) async throws -> PrinterSystem {
        try await get(PrinterSystem.self, "/v1/printers/\(printerId)/system")
    }
    func meshProfiles(printerId: String) async throws -> MeshProfiles {
        try await get(MeshProfiles.self, "/v1/printers/\(printerId)/bed-mesh/profiles")
    }
    func endstops(printerId: String) async throws -> EndstopReading {
        try await get(EndstopReading.self, "/v1/printers/\(printerId)/endstops")
    }
    func printerConfigFiles(printerId: String) async throws -> PrinterConfigFiles {
        try await get(PrinterConfigFiles.self, "/v1/printers/\(printerId)/config")
    }
    func printerConfigFile(printerId: String, path: String, includeSecrets: Bool) async throws -> PrinterConfigText {
        var q = ["path": path]
        if includeSecrets { q["include_secrets"] = "1" }
        return try await get(PrinterConfigText.self, "/v1/printers/\(printerId)/config/file", query: q)
    }
    func vendorSource(printerId: String) async throws -> VendorSourceList {
        try await get(VendorSourceList.self, "/v1/printers/\(printerId)/source")
    }
    func fetchVendorSource(printerId: String, repo: String, path: String) async throws -> VendorSourceFile {
        try HubCoding.decode(VendorSourceFile.self, from: try await askPost("/v1/printers/\(printerId)/source/fetch",
                                                                          ["repo": repo, "path": path], timeout: 60))
    }

    func ledgerAttempts(printerId: String) async throws -> [LedgerAttempt] {
        try await get(LossyList<LedgerAttempt>.self, "/v1/ledger/attempts",
                      query: ["printer_id": printerId, "limit": "200"]).items
    }

    func ledgerAttempts(printerId: String, limit: Int, before: String?) async throws -> [LedgerAttempt] {
        try await get(LossyList<LedgerAttempt>.self, "/v1/ledger/attempts",
                      query: Dictionary(uniqueKeysWithValues: JobDetailLedgerPaging.query(printerId: printerId, limit: limit,
                                                                                          before: before))).items
    }

    func ledgerMeshIndex(printerId: String) async throws -> [LedgerMeshEntry] {
        try await get(LossyList<LedgerMeshEntry>.self, "/v1/ledger/attempts",
                      query: ["printer_id": printerId, "limit": "200"]).items
    }

    // MARK: How was the print? (same paths and bodies as `HTTPHubClient`)

    func printAsks(limit: Int) async throws -> PrintAsksPage {
        try await get(PrintAsksPage.self, "/v1/prints/asks", query: ["order": "newest", "limit": String(limit)])
    }

    func answerPrintAsk(key: String, rating: String, note: String?) async throws -> PrintAskAnswer {
        var json: [String: Any] = ["rating": rating]
        if let note, !note.isEmpty { json["note"] = note }
        let body = try JSONSerialization.data(withJSONObject: json)
        let r = try await call("POST", "/v1/prints/\(HTTPHubClient.pathKey(key))/answer", body: body, timeout: 30)
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        return try HubCoding.decode(PrintAskAnswer.self, from: r.data)
    }

    func dismissOlderAsks(olderThanDays: Int) async throws -> DismissOlderResult {
        let body = try JSONSerialization.data(withJSONObject: ["older_than_days": olderThanDays])
        let r = try await call("POST", "/v1/prints/asks/dismiss-older", body: body, timeout: 30)
        if r.status == 404 { throw HubError.notFound }
        try HTTPHubClient.askCheck(status: r.status, data: r.data)
        return try HubCoding.decode(DismissOlderResult.self, from: r.data)
    }

    func addPrintAskPhoto(key: String, jpeg: Data) async throws {
        // Multipart, which a single sealed JSON relay request cannot carry.
        throw HubError.needsDirectConnection("Sending a photo of the print needs a direct connection to your Mac. Join the same Wi-Fi as your Mac and try again. Your answer is already saved without it.")
    }

    func diagnosePrint(key: String, question: String?) async throws -> PrintDiagnosis {
        var json: [String: Any] = [:]
        if let question, !question.isEmpty { json["question"] = question }
        return try HubCoding.decode(PrintDiagnosis.self,
                                    from: try await askPost("/v1/prints/\(HTTPHubClient.pathKey(key))/diagnose", json, timeout: 240))
    }

    // MARK: Filament -- how much is left on a reel

    func printerFilament(printerId: String) async throws -> PrinterFilament {
        // See the HTTP client: this route settles finished prints first, so it asks the printer for its history.
        let data = try await checked("GET", "/v1/printers/\(printerId)/filament", timeout: 30)
        return try HubCoding.decode(PrinterFilament.self, from: data)
    }

    func weighReel(id: String, _ weighIn: FilamentWeighIn) async throws -> FilamentReel {
        let body = try HubCoding.makeEncoder().encode(weighIn)
        return try HubCoding.decode(FilamentReel.self,
                                    from: try await checked("POST", "/v1/filament/reels/\(id)/weigh", body: body))
    }

    func setReelColour(printerId: String, slot: Int, hex: String) async throws -> FilamentReel {
        let body = try JSONSerialization.data(withJSONObject: ["colour_hex": hex])
        let r = try await call("PUT", "/v1/printers/\(printerId)/filament/\(slot)", body: body)
        try HTTPHubClient.checkColourSave(status: r.status, data: r.data)
        return try HubCoding.decode(FilamentReel.self, from: r.data)
    }

    func createReel(_ reel: FilamentNewReel) async throws -> FilamentReel {
        let body = try HubCoding.makeEncoder().encode(reel)
        return try HubCoding.decode(FilamentReel.self,
                                    from: try await checked("POST", "/v1/filament/reels", body: body))
    }

    func setFullness(printerId: String, slot: Int, fraction: Double) async throws -> PrinterFilament.Slot {
        let body = try HubCoding.makeEncoder().encode(FilamentFullness(fraction: fraction))
        let r = try await call("PUT", "/v1/printers/\(printerId)/filament/\(slot)/fullness", query: [:], body: body,
                               timeout: AskTimeouts.floor)
        try HTTPHubClient.checkFullness(status: r.status, data: r.data)
        return try HubCoding.decode(PrinterFilament.Slot.self, from: r.data)
    }

    func ledgerBedMesh(attemptId: String) async throws -> BedMeshRecord {
        try await get(BedMeshRecord.self, "/v1/ledger/attempts/\(attemptId)/bed-mesh")
    }

    func ledgerSettings(attemptId: String) async throws -> PrintSettingsRecord {
        try PrintSettingsRecord.parse(try await checked("GET", "/v1/ledger/attempts/\(attemptId)/settings"))
    }

    func setUsableParts(attemptId: String, usable: Int, attempted: Int) async throws -> LedgerAttempt {
        let body = try JSONSerialization.data(withJSONObject: ["usable": usable, "attempted": attempted])
        return try HubCoding.decode(LedgerAttempt.self,
                                    from: try await checked("POST", "/v1/ledger/attempts/\(attemptId)/usable", body: body))
    }

    // MARK: AI helpers

    func llmProviders() async throws -> LLMProviderList {
        try HubCoding.decode(LLMProviderList.self, from: try await checked("GET", "/v1/llm/providers", timeout: 30))
    }
    func saveLLMProvider(id: String, _ save: LLMProviderSave) async throws -> LLMProviderInfo {
        let body = try HubCoding.makeEncoder().encode(save)
        return try HubCoding.decode(LLMProviderInfo.self, from: try await checked("PUT", "/v1/llm/providers/\(id)", body: body, timeout: 30))
    }
    func removeLLMProvider(id: String) async throws {
        _ = try await checked("DELETE", "/v1/llm/providers/\(id)", timeout: 30)
    }
    func probeLLMProvider(id: String) async throws -> LLMProbeResult {
        try HubCoding.decode(LLMProbeResult.self, from: try await checked("POST", "/v1/llm/probe/\(id)", timeout: 30))
    }

    // MARK: Slicer

    /// The relay carries JSON, which is all the slicer routes speak, so every one of them works from outside the home
    /// network. The one limit is size: the relay refuses a frame over about 1 MiB, and the settings list (about 350 KB)
    /// is the biggest answer the app asks for. A hub that answers 413 says so in its own words, and `SlicerWire` keeps them.
    private func slicerCall(_ method: String, _ path: String, query: [String: String] = [:], body: Data? = nil,
                            timeout: TimeInterval = 30) async throws -> Data {
        let r = try await call(method, path, query: query, body: body, timeout: timeout)
        return try SlicerWire.result(status: r.status, data: r.data)
    }

    func slicerSchema() async throws -> SlicerSchema {
        try SlicerWire.schema(from: try await slicerCall("GET", "/v1/slicer/schema", timeout: 60))
    }
    func slicerPresets(printerId: String) async throws -> SlicerPresets {
        try SlicerWire.presets(from: try await slicerCall("GET", "/v1/slicer/presets", query: ["printer": printerId]))
    }
    func slicerPresetValues(printerId: String, machine: String, process: String, filament: String) async throws -> SlicerPresetValues {
        try SlicerWire.presetValues(from: try await slicerCall(
            "GET", "/v1/slicer/preset",
            query: ["printer": printerId, "machine": machine, "process": process, "filament": filament],
            timeout: 60))                       // the first look asks Orca itself: about a second, but not instant
    }
    func startSlice(_ request: SliceRequest) async throws -> SlicerJob {
        try SlicerWire.job(from: try await slicerCall("POST", "/v1/slicer/slice", body: try request.body()))
    }
    func askSlice(_ request: SliceRequest) async throws -> AskSliceAnswer {
        try SlicerWire.askAnswer(from: try await slicerCall("POST", "/v1/ask/slice", body: try request.body(),
                                                            timeout: AskTimeouts.askSlice))
    }
    func sliceJob(id: String) async throws -> SlicerJob {
        try SlicerWire.job(from: try await slicerCall("GET", "/v1/slicer/jobs/\(id)"))
    }
    func cancelSlice(jobId: String) async throws {
        _ = try await slicerCall("POST", "/v1/slicer/jobs/\(jobId)/cancel")
    }
    func slicePlan(jobId: String) async throws -> SlicePlan {
        try SlicerWire.plan(from: try await slicerCall("GET", "/v1/slicer/jobs/\(jobId)/plan"))
    }
    func myPresets(printerId: String) async throws -> [MyPreset] {
        try SlicerWire.myPresets(from: try await slicerCall("GET", "/v1/slicer/my-presets", query: ["printer": printerId]))
    }
    func createMyPreset(_ draft: MyPresetDraft) async throws -> MyPreset {
        try SlicerWire.myPresetReply(from: try await slicerCall("POST", "/v1/slicer/my-presets", body: try draft.body()))
    }
    func updateMyPreset(id: String, _ draft: MyPresetDraft) async throws -> MyPreset {
        try SlicerWire.myPresetReply(from: try await slicerCall("PUT", "/v1/slicer/my-presets/\(HTTPHubClient.pathSegment(id))", body: try draft.body()))
    }
    func deleteMyPreset(id: String) async throws {
        _ = try await slicerCall("DELETE", "/v1/slicer/my-presets/\(HTTPHubClient.pathSegment(id))")
    }
    func sliceObjects(modelPath: String, plate: Int?, presets: SliceObjectsPresets?) async throws -> SliceObjects {
        try SlicerWire.sliceObjects(from: try await slicerCall("POST", "/v1/slicer/objects",
                                                               body: try sliceObjectsBody(modelPath, plate, presets),
                                                               timeout: 120))
    }
    func calibrations(printerId: String, filament: String?) async throws -> CalibrationList {
        var q = ["printer": printerId]
        if let filament { q["filament"] = filament }
        return try SlicerWire.calibrations(from: try await slicerCall("GET", "/v1/slicer/calibrations", query: q, timeout: 60))
    }
    func startCalibration(test: String, body: Data) async throws -> SlicerJob {
        let t = test.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-_"))) ?? test
        return try SlicerWire.job(from: try await slicerCall("POST", "/v1/slicer/calibrations/\(t)", body: body, timeout: 120))
    }

    // The version check, the 2.5 preview, mixing, a preset from a spool, a logo's colours: all JSON, so all of them work over
    // the relay. The preview settings list is about 450 KB, under the relay's 1 MiB frame.
    func slicerVersion() async throws -> SlicerVersionInfo {
        try OrcaMixWire.version(from: try await slicerCall("GET", "/v1/slicer/version", timeout: 60))
    }
    func slicerVersion(printerId: String?) async throws -> SlicerVersionInfo {
        guard let p = printerId, !p.isEmpty else { return try await slicerVersion() }
        return try OrcaMixWire.version(from: try await slicerCall("GET", "/v1/slicer/version", query: ["printer": p], timeout: 60))
    }
    func slicerPreviewSchema() async throws -> PreviewSchema {
        try OrcaMixWire.previewSchema(from: try await slicerCall("GET", "/v1/slicer/schema", query: ["orca": "preview"], timeout: 60))
    }
    func startCompare(_ request: SliceRequest) async throws -> CompareStatus {
        try OrcaMixWire.compare(from: try await slicerCall("POST", "/v1/slicer/compare", body: try request.body()))
    }
    func compareStatus(id: String) async throws -> CompareStatus {
        try OrcaMixWire.compare(from: try await slicerCall("GET", "/v1/slicer/compare/\(HTTPHubClient.pathSegment(id))"))
    }
    func mixSuggest(_ query: MixSuggestQuery) async throws -> MixSuggestAnswer {
        try OrcaMixWire.suggest(from: try await slicerCall("POST", "/v1/slicer/mix/suggest", body: try query.body()))
    }
    func mixEstimate(_ query: MixEstimateQuery) async throws -> MixEstimate {
        try OrcaMixWire.estimate(from: try await slicerCall("POST", "/v1/slicer/mix/estimate", body: try query.body(), timeout: 60))
    }
    func spoolmanSpools(printerId: String) async throws -> SpoolmanList {
        try OrcaMixWire.spoolman(from: try await slicerCall("GET", "/v1/printers/\(HTTPHubClient.pathSegment(printerId))/filament/spoolman"))
    }
    func presetFromSpool(printerId: String, spoolId: Int) async throws -> SpoolPresetResult {
        let body = try JSONSerialization.data(withJSONObject: ["printer": printerId, "spool_id": spoolId] as [String: Any])
        return try OrcaMixWire.spoolPreset(from: try await slicerCall("POST", "/v1/slicer/my-presets/from-spool", body: body, timeout: 60))
    }
    func filamentProfileSearch(query: String, printerId: String?, limit: Int) async throws -> FilamentProfileSearch {
        var q = ["q": query, "limit": String(limit)]
        if let printerId { q["printer"] = printerId }
        return try OrcaMixWire.profileSearch(from: try await slicerCall("GET", "/v1/slicer/filament-profiles/search", query: q, timeout: 60))
    }
    func presetFromProfile(printerId: String, profile: String, vendor: String?) async throws -> ProfilePresetResult {
        var o: [String: Any] = ["printer": printerId, "profile": profile]
        if let vendor { o["vendor"] = vendor }
        return try OrcaMixWire.profilePreset(from: try await slicerCall("POST", "/v1/slicer/my-presets/from-profile",
                                                                       body: try JSONSerialization.data(withJSONObject: o), timeout: 60))
    }
    func logoColours(design: String, revision: String, printerId: String?) async throws -> LogoColours {
        try OrcaMixWire.logoColours(from: try await slicerCall(
            "GET", "/v1/cad/designs/\(HTTPHubClient.pathSegment(design))/revisions/\(HTTPHubClient.pathSegment(revision))/colours",
            query: printerId.map { ["printer": $0] } ?? [:]))
    }

    // MARK: Claude sign-in
    //
    // BOTH SIDES OF THIS MERGE BELONG. The slicer block above and these four methods were added to the end of
    // the same class on two branches, so git called it a conflict; taking either side alone silently deletes a
    // working feature. Appending to a list is the shape of conflict this repo keeps hitting -- the same thing
    // dropped four `CodingKeys` in `HubModelsCad.swift` while leaving the lines that decode them.

    func claudeAccounts() async throws -> ClaudeAccounts {
        try HubCoding.decode(ClaudeAccounts.self, from: try await checked("GET", "/v1/llm/claude/accounts", timeout: 30))
    }
    func startClaudeLogin(signIn: String?) async throws -> ClaudeLoginStart {
        let body = try JSONSerialization.data(withJSONObject: signIn.map { ["sign_in": $0] } ?? [:])
        return try HubCoding.decode(ClaudeLoginStart.self, from: try await checked("POST", "/v1/llm/claude/login/start", body: body, timeout: 30))
    }
    func completeClaudeLogin(code: String) async throws -> ClaudeAccounts {
        let body = try JSONSerialization.data(withJSONObject: ["code": code])
        return try HubCoding.decode(ClaudeAccounts.self, from: try await checked("POST", "/v1/llm/claude/login/complete", body: body, timeout: 60))
    }
    func useClaudeSignIn(id: String) async throws -> ClaudeAccounts {
        let body = try JSONSerialization.data(withJSONObject: ["sign_in": id])
        return try HubCoding.decode(ClaudeAccounts.self, from: try await checked("POST", "/v1/llm/claude/use", body: body, timeout: 30))
    }

    // MARK: Meshy
    //
    // Every call is small JSON, so all of them cross the relay. None carries a key: the phone never sends one (HubClient.swift,
    // the Meshy section of `HubAPI`).

    private func meshyCall(_ method: String, _ path: String, body: Data? = nil, timeout: TimeInterval = 30) async throws -> Data {
        let r = try await call(method, path, body: body, timeout: timeout)
        return try MeshyWire.result(status: r.status, data: r.data)
    }

    func meshyKeyStored() async throws -> Bool {
        try MeshyWire.stored(from: try await meshyCall("GET", "/v1/meshy/key"))
    }
    func meshyJobsAvailable() async throws -> Bool? {
        try MeshyWire.available(from: try await meshyCall("GET", "/v1/meshy/jobs"))
    }
    func startMeshy(prompt: String, printerId: String?) async throws -> MeshyJob {
        var obj: [String: Any] = ["prompt": prompt]
        if let printerId { obj["printer"] = printerId }
        let body = try JSONSerialization.data(withJSONObject: obj)
        return try HubCoding.decode(MeshyJob.self, from: try await meshyCall("POST", "/v1/meshy/generate", body: body))
    }
    func meshyJob(id: String) async throws -> MeshyJob {
        try HubCoding.decode(MeshyJob.self, from: try await meshyCall("GET", "/v1/meshy/jobs/\(id)"))
    }
    func meshyJobs() async throws -> [MeshyJob] {
        struct Body: Decodable { var jobs: [MeshyJob] }
        return try HubCoding.decode(Body.self, from: try await meshyCall("GET", "/v1/meshy/jobs")).jobs
    }
}

/// Walking a recording's index in pages. Pure apart from the `fetch` it is handed, so the tests drive it with a fake.
enum RecordingPaging {
    /// Pictures per answer over the relay: 2,000 x 274 sealed bytes is about 548 KB, a little over half the ceiling.
    static let pageSize = 2000
    /// What a hub too old to page is asked to thin to: 3,000 x 274 is about 823 KB, under the 1,040,384-byte ceiling.
    static let fallbackThinnedTo = 3000
    /// A runaway guard, not a limit anyone meets: 200 pages is 400,000 pictures and the hub keeps 20 prints.
    static let maxPages = 200

    /// The hub's `from` takes epoch milliseconds.
    static func fromParameter(_ d: Date) -> String { String(Int64((d.timeIntervalSince1970 * 1000).rounded())) }

    /// Each page is asked for `from` the last picture received (inclusive, so that picture comes back once more and is
    /// dropped). Pictures are ordered by time and the hub names them to the second, so "newer than the last I hold" is
    /// the test for new. A hub that ignores `limit` answers with everything from `from`, which is simply a short walk.
    static func collect(since: Date?, pageSize: Int, maxPages: Int = RecordingPaging.maxPages,
                        fetch: (_ from: String?, _ limit: Int) async throws -> [IndexEntry]) async throws -> [IndexEntry] {
        var all: [IndexEntry] = []
        var from = since.map(fromParameter)
        for _ in 0..<maxPages {
            let page = try await fetch(from, pageSize)
            let floor = all.last?.at
            let fresh = floor.map { f in page.filter { $0.at > f } } ?? page
            if fresh.isEmpty { break }
            all += fresh
            if page.count < pageSize { break }
            from = fromParameter(all[all.count - 1].at)
        }
        return all
    }
}
