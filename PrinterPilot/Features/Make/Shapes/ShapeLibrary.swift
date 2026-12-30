import SwiftUI
import UIKit

/// The shape picker's data: the catalogue, and a picture of every shape.
///
/// THE CATALOGUE COMES FROM THE MAC and is kept on the phone, so the picker opens at once the second time and still opens
/// with no connection. It is replaced whenever the Mac says it has changed (`version`), and the pictures are keyed to that
/// version, so a shape that is redrawn gets a new picture and one that is removed leaves none behind.
///
/// THE PICTURES ARE DRAWN HERE, on the phone, from a light mesh the Mac builds once per shape and caches. That means they
/// are the same lighting and the same look as the live preview, they work in the dark and the light, and they cost the
/// Mac nothing after the first ask. They are fetched in small answers because a phone away from home reaches the Mac
/// through a relay that drops a connection on an answer over a megabyte.
@MainActor
final class ShapeLibrary: ObservableObject {
    enum Phase: Equatable {
        case idle
        case loading
        case ready
        /// The hub answered that it has no shape library. Not an error to retry; an update to make.
        case outOfDate
        case failed(String)
    }

    @Published private(set) var catalogue: ShapeCatalogue?
    @Published private(set) var phase: Phase = .idle
    /// Changes whenever a picture arrives, so a tile that was a placeholder redraws.
    @Published private(set) var pictureCount = 0
    /// Shapes whose picture has not arrived. Zero when every one is drawn or has failed.
    @Published private(set) var picturesPending = 0
    /// A shape the Mac could not draw, with its reason. The tile still works; it just shows the category symbol.
    @Published private(set) var pictureFailures: [String: String] = [:]

    private let hub: () -> HubAPI?
    private let directory: URL
    private let render: @MainActor (Data) -> UIImage?
    private let memory = NSCache<NSString, UIImage>()
    private let pause: @Sendable (UInt64) async -> Void

    init(hub: @escaping () -> HubAPI?,
         directory: URL = ShapeLibrary.defaultDirectory,
         render: @escaping @MainActor (Data) -> UIImage? = { ShapeThumbnailRenderer.image(stl: $0) },
         pause: @escaping @Sendable (UInt64) async -> Void = { try? await Task.sleep(nanoseconds: $0) }) {
        self.hub = hub
        self.directory = directory
        self.render = render
        self.pause = pause
        memory.countLimit = 120
    }

    nonisolated static var defaultDirectory: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("shapes", isDirectory: true)
    }

    private var catalogueFile: URL { directory.appendingPathComponent("catalogue.json") }
    private func pictureDirectory(_ version: String) -> URL { directory.appendingPathComponent(version, isDirectory: true) }
    private func pictureFile(_ id: String, _ version: String) -> URL { pictureDirectory(version).appendingPathComponent("\(id).png") }

    // MARK: Loading

    /// Show what we have, ask the Mac what is current, and draw whatever pictures are missing. Safe to call every time the
    /// picker appears: with everything cached it makes one small request and returns.
    func load() async {
        if catalogue == nil, let cached = readCachedCatalogue() {
            catalogue = cached
            phase = .ready
        } else if catalogue == nil {
            phase = .loading
        }
        guard let h = hub() else {
            if catalogue == nil { phase = .failed("Connect your Mac first.") }
            return
        }
        do {
            let fresh = try await h.cadShapes()
            adopt(fresh)
        } catch let e as HubError {
            if catalogue != nil { /* the copy on the phone is good enough to work from */ }
            else if e == .notFound { phase = .outOfDate }
            else { phase = .failed(e.message) }
        } catch {
            if catalogue == nil { phase = .failed(error.localizedDescription) }
        }
        await drawMissingPictures()
    }

    private func adopt(_ fresh: ShapeCatalogue) {
        if catalogue?.version != fresh.version {
            // A new catalogue: the old pictures are for shapes that may have changed, and are not trusted.
            memory.removeAllObjects()
            pictureFailures = [:]
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            if let old = try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil) {
                for u in old where u.lastPathComponent != "catalogue.json" && u.lastPathComponent != fresh.version {
                    try? FileManager.default.removeItem(at: u)
                }
            }
            if let data = try? JSONEncoder().encode(CachedCatalogue(fresh)) { try? data.write(to: catalogueFile, options: .atomic) }
        }
        catalogue = fresh
        phase = .ready
        pictureCount += 1
    }

    // MARK: Pictures

    /// The picture for a shape, or nil while it has none. Reads the disk once and remembers it.
    func image(for id: String) -> UIImage? {
        guard let version = catalogue?.version else { return nil }
        let key = "\(version)/\(id)" as NSString
        if let m = memory.object(forKey: key) { return m }
        guard let data = try? Data(contentsOf: pictureFile(id, version)), let img = UIImage(data: data) else { return nil }
        memory.setObject(img, forKey: key)
        return img
    }

    private func hasPicture(_ id: String, _ version: String) -> Bool {
        FileManager.default.fileExists(atPath: pictureFile(id, version).path)
    }

    /// Ask for the pictures the phone does not have, in answers small enough for the relay, until every shape has one or the
    /// Mac says it could not draw it. Stops quietly when the connection drops: the tiles keep their symbols and the next
    /// time the picker opens it carries on from where it was.
    func drawMissingPictures(maxAttempts: Int = 150) async {
        guard let cat = catalogue, let h = hub() else { return }
        let version = cat.version
        try? FileManager.default.createDirectory(at: pictureDirectory(version), withIntermediateDirectories: true)
        func missing() -> [String] { cat.shapes.map(\.id).filter { !hasPicture($0, version) && pictureFailures[$0] == nil } }
        var todo = missing()
        picturesPending = todo.count
        var waits = 0
        while !todo.isEmpty, !Task.isCancelled, waits < maxAttempts {
            let page: ShapeThumbnailsPage
            do { page = try await h.cadShapeThumbnails(ids: Array(todo.prefix(24))) } catch { return }
            if page.version != version {                              // the Mac's catalogue changed under us: start over
                if let fresh = try? await h.cadShapes() { adopt(fresh) }
                return
            }
            let before = todo.count
            for f in page.failed { pictureFailures[f.id] = f.reason }
            for t in page.thumbs {
                guard let stl = Data(base64Encoded: t.stl), let img = render(stl), let png = img.pngData() else {
                    pictureFailures[t.id] = "The picture could not be drawn."
                    continue
                }
                try? png.write(to: pictureFile(t.id, version), options: .atomic)
                pictureCount += 1
                await Task.yield()                                    // keep the screen responsive between drawings
            }
            todo = missing()
            picturesPending = todo.count
            if todo.count >= before {                                 // an answer that moved nothing forward
                if page.pending == 0 && page.more.isEmpty { break }   // nothing left to wait for, so it never will
                waits += 1
                if page.more.isEmpty { await pause(1_500_000_000) }   // the Mac is still drawing: ask again shortly
            }
        }
        picturesPending = missing().count
    }

    // MARK: Cache

    private struct CachedCatalogue: Codable {
        let raw: Data
        init(_ c: ShapeCatalogue) { raw = c.rawJSON }
    }

    private func readCachedCatalogue() -> ShapeCatalogue? {
        guard let data = try? Data(contentsOf: catalogueFile),
              let cached = try? JSONDecoder().decode(CachedCatalogue.self, from: data) else { return nil }
        return try? HubCoding.decode(ShapeCatalogue.self, from: cached.raw)
    }
}

extension ShapeCatalogue {
    /// The catalogue as the hub's JSON, so the phone can keep a copy and read it back through the same decoder. Rebuilt from
    /// the decoded value rather than kept from the wire, so a cache written by one build is read by the same code later.
    var rawJSON: Data {
        var shapesJSON: [[String: Any]] = []
        for s in shapes {
            var params: [[String: Any]] = []
            for p in s.params {
                var d: [String: Any] = ["name": p.name, "kind": p.kind.rawValue, "label": p.label, "unit": p.unit,
                                        "default": p.defaultValue.json, "step": p.step]
                if p.kind == .num || p.kind == .int { d["min"] = p.min; d["max"] = p.max }
                if !p.choices.isEmpty { d["choices"] = p.choices.map { ["value": $0.value, "label": $0.label] } }
                if !p.help.isEmpty { d["help"] = p.help }
                if let w = p.when { d["when"] = ["param": w.param, "equals": w.equals.json] }
                if !p.group.isEmpty { d["group"] = p.group }
                if p.kind == .points {
                    d["min_points"] = p.minPoints; d["max_points"] = p.maxPoints; d["extent"] = p.extent; d["drawing"] = p.drawing
                }
                params.append(d)
            }
            shapesJSON.append(["id": s.id, "name": s.name, "category": s.category, "blurb": s.blurb, "keywords": s.keywords,
                               "params": params])
        }
        let cats = categories.map { ["id": $0.id, "name": $0.name, "blurb": $0.blurb, "symbol": $0.symbol, "count": $0.count] as [String: Any] }
        let obj: [String: Any] = ["version": version, "units": units, "categories": cats, "shapes": shapesJSON]
        return (try? JSONSerialization.data(withJSONObject: obj)) ?? Data()
    }
}

/// The shapes this customer started from lately, newest first, so the ones they use are one tap away.
struct RecentShapes {
    private let defaults: UserDefaults
    private let key = "recentShapeIDs"
    static let limit = 6

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    var ids: [String] { defaults.stringArray(forKey: key) ?? [] }

    func add(_ id: String) {
        var list = ids.filter { $0 != id }
        list.insert(id, at: 0)
        defaults.set(Array(list.prefix(Self.limit)), forKey: key)
    }
}
