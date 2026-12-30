import Foundation
import UserNotifications

// A PUSH WITH A PICTURE OF THE PRINT (wave 3, feature c). The hub freezes a JPEG at the moment of the event (a camera frame
// of the plate, or the model) and sends the push with `mutable-content: 1` and `notice_id`. The notification service
// extension (`PrinterPilotNotifications`) runs this: it fetches `/v1/notices/<id>/picture` from the Mac, on the home network
// first and through the relay otherwise, and attaches it.
//
// THE ONE RULE: A PUSH IS NEVER LOST OR HELD BACK BECAUSE THE PICTURE FAILED. No id, no route, a refusal, a timeout, a body
// that is not a picture, or iOS ending our time: the text is delivered exactly as the hub sent it. The picture is given at
// most 20 s, well inside the roughly 30 s iOS allows, and the content handler is called exactly once whatever happens.
//
// Compiled into the app as well as the extension, so its rules are unit tests in `PrinterPilotTests`.

/// What a push says about its picture. Nil when it has none.
struct NoticePush: Equatable {
    var noticeId: String
    /// "camera" | "model", as the hub said. Not used to decide anything; it is what the push claims.
    var picture: String?
    var printerId: String?

    init?(userInfo: [AnyHashable: Any]) {
        let raw: String?
        switch userInfo["notice_id"] {
        case let s as String: raw = s
        case let n as NSNumber: raw = n.stringValue
        default: raw = nil
        }
        guard let id = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty, id.count <= 128 else { return nil }
        noticeId = id
        picture = userInfo["picture"] as? String
        printerId = userInfo["printerId"] as? String
    }

    init(noticeId: String, picture: String? = nil, printerId: String? = nil) {
        self.noticeId = noticeId; self.picture = picture; self.printerId = printerId
    }

    /// The hub route, the id escaped so a strange one cannot reach another path.
    var path: String {
        let safe = noticeId.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-_."))) ?? ""
        return "/v1/notices/\(safe)/picture"
    }
}

enum NoticePictureError: Error, Equatable {
    /// The hub answered with no picture (a 404 with its sentence, or anything that is not 200).
    case notThere(Int)
    /// 200, but the bytes are not a JPEG or PNG, or are too big to be the frozen picture.
    case notAPicture
    case timedOut
}

/// One road to the Mac.
protocol NoticePictureRoute: Sendable {
    /// "home network" | "relay": for the log line, never shown.
    var name: String { get }
    func picture(path: String, timeout: TimeInterval) async throws -> Data
}

enum NoticePictureRules {
    /// The whole picture attempt, every road included.
    static let budget: TimeInterval = 20
    /// The home network is tried first but not allowed to eat the relay's time: away from home its private address either
    /// fails at once or never answers.
    static let lanShare: TimeInterval = 5
    /// The hub caps the frozen JPEG at 300 KB; anything far bigger is not that picture. Well under the extension's memory.
    static let maxBytes = 2_000_000

    /// A JPEG or PNG, by its first bytes. Nothing is decoded: the extension has about 24 MB.
    static func isPicture(_ d: Data) -> Bool {
        guard d.count >= 4, d.count <= maxBytes else { return false }
        let b = [UInt8](d.prefix(4))
        if b[0] == 0xFF && b[1] == 0xD8 && b[2] == 0xFF { return true }
        return b == [0x89, 0x50, 0x4E, 0x47]
    }

    /// The `.jpg` / `.png` iOS needs to recognise the attachment.
    static func fileExtension(_ d: Data) -> String { d.first == 0x89 ? "png" : "jpg" }
}

enum NoticePictureFetcher {
    /// Tries each road in order inside one budget. nil = no picture, and the caller delivers the text unchanged.
    static func fetch(_ push: NoticePush, routes: [NoticePictureRoute], budget: TimeInterval = NoticePictureRules.budget,
                      lanShare: TimeInterval = NoticePictureRules.lanShare,
                      now: @escaping @Sendable () -> Date = { Date() }) async -> Data? {
        let end = now().addingTimeInterval(budget)
        for (i, route) in routes.enumerated() {
            let left = end.timeIntervalSince(now())
            guard left > 0.2, !Task.isCancelled else { return nil }
            // The last road gets everything that is left; an earlier one only its share.
            let give = i == routes.count - 1 ? left : min(left, lanShare)
            if let d = try? await within(give, { try await route.picture(path: push.path, timeout: give) }),
               NoticePictureRules.isPicture(d) {
                return d
            }
        }
        return nil
    }

    /// The answer, or `timedOut` after `seconds`, whichever is first. The loser is cancelled.
    static func within<T: Sendable>(_ seconds: TimeInterval, _ work: @escaping @Sendable () async throws -> T) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask { try await work() }
            group.addTask {
                try await Task.sleep(nanoseconds: UInt64(max(0, seconds) * 1_000_000_000))
                throw NoticePictureError.timedOut
            }
            defer { group.cancelAll() }
            guard let first = try await group.next() else { throw NoticePictureError.timedOut }
            return first
        }
    }
}

// MARK: - The two roads

/// The Mac on the home network, with the token the app last used there (`NotificationDoor`).
struct LANPictureRoute: NoticePictureRoute {
    /// The Mac's plain address; `tls` says which door to use there.
    let base: URL
    let token: String
    var session: URLSession = .hub
    var tls: HubTLS = .shared
    var name: String { "home network" }

    /// The encrypted door if this phone knows one. If that does not answer, the Mac is asked, over a fresh signed question,
    /// as the app does: its door may have moved, or it may sign that it has none right now. That permission is used for this
    /// one picture and dropped, so the extension, which iOS keeps alive between pushes, never holds on to it.
    func picture(path: String, timeout: TimeInterval) async throws -> Data {
        do { return try await fetch(tls.secured(base), path: path, timeout: timeout) }
        catch let answered as NoticePictureError { throw answered }
        catch {
            guard !Task.isCancelled, tls.door(for: base) != nil else { throw error }
            defer { tls.endPlain(base) }
            switch await tls.check(base, expecting: nil, session: session) {
            case .secure, .plain: return try await fetch(tls.secured(base), path: path, timeout: timeout)
            case .lostDoor, .refused: throw error
            }
        }
    }

    private func fetch(_ base: URL, path: String, timeout: TimeInterval) async throws -> Data {
        var r = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())), timeoutInterval: max(1, timeout))
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        r.setValue("image/jpeg", forHTTPHeaderField: "Accept")
        let (data, resp) = try await session.data(for: r)
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else { throw NoticePictureError.notThere(status) }
        return data
    }
}

/// Through the relay, sealed end to end, exactly as the app talks to the Mac away from home. A non-JSON answer crosses
/// the hub's tunnel as `{"content_type": ..., "data_b64": ...}`.
struct RelayPictureRoute: NoticePictureRoute {
    let identity: RelayIdentity
    let hub: PairedHub
    var makeLink: @Sendable (URL) -> RelayLink = { URLSessionRelayLink(baseURL: $0) }
    var name: String { "relay" }

    /// Short waits: a Mac that is asleep cannot answer inside a push's few seconds, so this does not wait for it to wake.
    static var config: RelayTransport.Config {
        var c = RelayTransport.Config()
        c.offlineGrace = 6
        c.requestTimeout = 15
        c.helloTimeout = 8
        return c
    }

    func picture(path: String, timeout: TimeInterval) async throws -> Data {
        guard let url = URL(string: hub.relayURL) else { throw NoticePictureError.notThere(0) }
        let t = RelayTransport(identity: identity, hub: hub, link: makeLink(url), config: Self.config)
        await t.start()
        do {
            let r = try await t.request(method: "GET", path: path, timeout: timeout)
            await t.stop()
            return try Self.unwrap(r)
        } catch {
            await t.stop()
            throw error
        }
    }

    static func unwrap(_ r: RelayResponse) throws -> Data {
        guard r.status == 200 else { throw NoticePictureError.notThere(r.status) }
        guard let obj = (try? JSONSerialization.jsonObject(with: r.body)) as? [String: Any],
              let b64 = obj["data_b64"] as? String, let bytes = Data(base64Encoded: b64) else {
            throw NoticePictureError.notAPicture
        }
        return bytes
    }
}

/// The roads this phone has, from the Keychain group it shares with the app. READ-ONLY: an identity is never created here.
enum NoticeRoutes {
    static func current(door: NotificationDoor? = NotificationDoor.load(),
                        identityStore: RelayIdentityStore = KeychainRelayIdentityStore(),
                        pairedStore: PairedHubStore = SecretPairedHubStore()) -> [NoticePictureRoute] {
        var out: [NoticePictureRoute] = []
        HubTLS.shared.reload()
        if let door, !door.token.isEmpty, let url = HubAddress.baseURL(from: door.url) {
            out.append(LANPictureRoute(base: url, token: door.token))
        }
        if let data = try? identityStore.load(), let identity = try? RelayIdentity.decode(data),
           let hub = pairedStore.load(for: identity) {
            out.append(RelayPictureRoute(identity: identity, hub: hub))
        }
        return out
    }
}

/// `HubSettings.baseURL(from:)`'s rule, for code that cannot see `HubSettings` (the extension).
enum HubAddress {
    static func baseURL(from raw: String, defaultPort: Int = 8095) -> URL? {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return nil }
        if !s.contains("://") { s = "http://" + s }
        guard var comps = URLComponents(string: s), let host = comps.host, !host.isEmpty else { return nil }
        if comps.port == nil && comps.scheme == "http" { comps.port = defaultPort }
        comps.path = ""
        return comps.url
    }
}

// MARK: - The service, minus iOS

/// Calls the content handler exactly once, whoever gets there first: the picture, a failure, or iOS's time running out.
final class DeliverOnce: @unchecked Sendable {
    private let lock = NSLock()
    private var handler: ((UNNotificationContent) -> Void)?
    init(_ handler: @escaping (UNNotificationContent) -> Void) { self.handler = handler }

    /// True when this call delivered; false when something already had.
    @discardableResult
    func deliver(_ content: UNNotificationContent) -> Bool {
        lock.lock()
        let h = handler
        handler = nil
        lock.unlock()
        guard let h else { return false }
        h(content)
        return true
    }
}

/// What `UNNotificationServiceExtension` does, in a form a test can drive with fake roads.
final class NoticeService: @unchecked Sendable {
    private let routes: @Sendable () -> [NoticePictureRoute]
    private let budget: TimeInterval
    private let folder: URL
    private var once: DeliverOnce?
    private var original: UNNotificationContent?
    private var work: Task<Void, Never>?

    init(routes: @escaping @Sendable () -> [NoticePictureRoute] = { NoticeRoutes.current() },
         budget: TimeInterval = NoticePictureRules.budget,
         folder: URL = FileManager.default.temporaryDirectory.appendingPathComponent("notice-pictures", isDirectory: true)) {
        self.routes = routes
        self.budget = budget
        self.folder = folder
    }

    func didReceive(_ content: UNNotificationContent, deliver: @escaping (UNNotificationContent) -> Void) {
        let once = DeliverOnce(deliver)
        self.once = once
        original = content
        guard let push = NoticePush(userInfo: content.userInfo) else { once.deliver(content); return }
        let routes = self.routes
        let budget = self.budget
        let folder = self.folder
        work = Task {
            let data = await NoticePictureFetcher.fetch(push, routes: routes(), budget: budget)
            guard let data, let attachment = Self.attachment(data, id: push.noticeId, folder: folder),
                  let better = content.mutableCopy() as? UNMutableNotificationContent else {
                once.deliver(content)
                return
            }
            better.attachments = [attachment]
            once.deliver(better)
        }
    }

    /// iOS is about to end our time: the text goes now, as it came.
    func timeWillExpire() {
        work?.cancel()
        if let original { once?.deliver(original) }
    }

    /// The bytes written to a file iOS then moves into its own store. Nil = no attachment (the text still goes).
    static func attachment(_ data: Data, id: String, folder: URL) -> UNNotificationAttachment? {
        let safe = String(id.unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) || $0 == "-" || $0 == "_" }.prefix(64))
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let file = folder.appendingPathComponent("\(safe.isEmpty ? "notice" : safe)-\(UUID().uuidString.prefix(8))."
                                                     + NoticePictureRules.fileExtension(data))
            try data.write(to: file, options: .atomic)
            return try UNNotificationAttachment(identifier: "picture", url: file, options: nil)
        } catch {
            return nil
        }
    }
}
