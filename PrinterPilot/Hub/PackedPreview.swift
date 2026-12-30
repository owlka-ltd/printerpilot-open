import Foundation
import CryptoKit
import Compression

/// THE FULL-DETAIL MODEL, OVER ANY TRANSPORT (the viewer showed 19,161 of 976,722 triangles).
///
/// Why it was 19,161: away from home the relay carries ONE 1 MiB frame per reply, so the phone asked the hub for a 30,000
/// triangle preview and the hub clustered the model down to fit. The fix is not a bigger frame. It is a reply that is no
/// longer one frame: the hub packs the whole mesh (`hub/printerpilot_hub/preview3mf.py`, `pack_reply`: positions quantised to
/// 16 bits, indices split into byte planes, deflated: 5.5 MB for the 976,722-triangle Borealis dragon, against 23.5 MB of
/// JSON) and hands it over in frame-sized chunks, which are joined here.
///
/// The packed bytes are CACHED ON THE PHONE under the hub's fingerprint of them, so a model downloads once: the second
/// opening reads the first chunk (to learn the fingerprint), finds the file, and stops.
enum PackedPreview {
    /// One frame's worth of the packed reply.
    struct Chunk: Decodable {
        let chunk: Int
        let chunks: Int
        let bytes: Int
        let fingerprint: String
        let format: String?
        let data: String
    }

    enum Failure: Error, Equatable { case malformed, changedWhileReading }

    /// `fetch(i)` is the reply body of chunk `i`. Returns nil when the hub is an older one that does not know chunks (its
    /// reply to the same request is a whole simplified model, which the caller already has): the caller keeps what it shows.
    static func load(cache: URL? = defaultCache, progress: @Sendable (Double) -> Void,
                     fetch: (Int) async throws -> Data) async throws -> ModelPreview3MF? {
        let decoder = HubCoding.makeDecoder()
        guard let first = try? decoder.decode(Chunk.self, from: try await fetch(0)), first.format == "PPM1" else { return nil }
        let cached = cache?.appendingPathComponent(first.fingerprint + ".ppm")
        if let cached, let blob = try? Data(contentsOf: cached), let model = try? unpack(blob, fingerprint: first.fingerprint) {
            try? FileManager.default.setAttributes([.modificationDate: Date()], ofItemAtPath: cached.path)
            progress(1)
            return model
        }
        var blob = Data(capacity: first.bytes)
        blob.append(try piece(first))
        progress(1 / Double(first.chunks))
        var i = 1
        while i < first.chunks {
            try Task.checkCancellation()
            let c = try decoder.decode(Chunk.self, from: try await fetch(i))
            guard c.chunk == i, c.chunks == first.chunks else { throw Failure.malformed }
            guard c.fingerprint == first.fingerprint else { throw Failure.changedWhileReading }
            blob.append(try piece(c))
            i += 1
            progress(Double(i) / Double(first.chunks))
        }
        let model = try unpack(blob, fingerprint: first.fingerprint)       // verifies the fingerprint before anything is kept
        if let cache { store(blob, name: first.fingerprint + ".ppm", in: cache) }
        return model
    }

    private static func piece(_ c: Chunk) throws -> Data {
        guard let d = Data(base64Encoded: c.data) else { throw Failure.malformed }
        return d
    }

    // MARK: the container

    /// The deflated container back to a model. `fingerprint`, when given, is checked against the bytes first: a truncated or
    /// damaged download is refused, not drawn.
    static func unpack(_ blob: Data, fingerprint: String? = nil) throws -> ModelPreview3MF {
        if let fp = fingerprint {
            let digest = SHA256.hash(data: blob).map { String(format: "%02x", $0) }.joined()
            guard digest.hasPrefix(fp) else { throw Failure.malformed }
        }
        guard let raw = try? (blob as NSData).decompressed(using: .zlib) as Data else { throw Failure.malformed }
        return try read(raw)
    }

    private struct Head: Decodable {
        struct P: Decodable { let colour: String?; let vertexCount: Int; let triangleCount: Int; let boxMin: [Float]; let boxMax: [Float] }
        let coloured: Bool
        let colours: [String]
        let triangleCount: Int
        let bounds: ModelPreview3MF.Bounds?
        let decimatedFrom: Int?
        let plates: [ModelPreview3MF.Plate]?
        let plate: Int?
        let parts: [P]
    }

    /// The container (see `pack_reply`): "PPM1", u32 header length, header JSON, then per part three coordinates as uint16 planes
    /// (low bytes, high bytes) and the indices as four byte planes.
    static func read(_ input: Data) throws -> ModelPreview3MF {
        let raw = Data(input)                                              // indices from zero
        guard raw.count >= 8, raw.prefix(4) == Data("PPM1".utf8) else { throw Failure.malformed }
        let hl = Int(raw.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: 4, as: UInt32.self) }.littleEndian)
        guard raw.count >= 8 + hl else { throw Failure.malformed }
        let head = try HubCoding.makeDecoder().decode(Head.self, from: raw.subdata(in: 8..<(8 + hl)))
        var o = 8 + hl
        var parts: [ModelPreview3MF.Part] = []
        for p in head.parts {
            let nv = p.vertexCount, nt = p.triangleCount
            guard nv >= 0, nt >= 0, p.boxMin.count == 3, p.boxMax.count == 3, o + 6 * nv + 12 * nt <= raw.count else { throw Failure.malformed }
            var verts = [Float](repeating: 0, count: nv * 3)
            var idx = [UInt32](repeating: 0, count: nt * 3)
            raw.withUnsafeBytes { r in
                for axis in 0..<3 {
                    let lo = p.boxMin[axis], step = (p.boxMax[axis] - p.boxMin[axis]) / 65535
                    let lows = o, highs = o + nv
                    for i in 0..<nv {
                        let q = UInt16(r[lows + i]) | UInt16(r[highs + i]) << 8
                        verts[3 * i + axis] = lo + Float(q) * step
                    }
                    o += 2 * nv
                }
                let n = nt * 3
                for i in 0..<n {
                    idx[i] = UInt32(r[o + i]) | UInt32(r[o + n + i]) << 8 | UInt32(r[o + 2 * n + i]) << 16 | UInt32(r[o + 3 * n + i]) << 24
                }
                o += 4 * n
            }
            parts.append(ModelPreview3MF.Part(colour: p.colour, vertexCount: nv, triangleCount: nt,
                                              vertices: verts.withUnsafeBytes { Data($0) }, indices: idx.withUnsafeBytes { Data($0) }))
        }
        guard o == raw.count else { throw Failure.malformed }
        return ModelPreview3MF(coloured: head.coloured, colours: head.colours, triangleCount: head.triangleCount, parts: parts,
                               bounds: head.bounds, decimatedFrom: head.decimatedFrom, plates: head.plates, plate: head.plate)
    }

    // MARK: the phone's cache

    static let cacheLimitBytes = 400 * 1024 * 1024

    static var defaultCache: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?.appendingPathComponent("ModelPreviews", isDirectory: true)
    }

    /// Written whole or not at all, and the oldest are dropped past the limit. A full disk costs a re-download, never the preview.
    static func store(_ blob: Data, name: String, in dir: URL) {
        let fm = FileManager.default
        do {
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
            try blob.write(to: dir.appendingPathComponent(name), options: .atomic)
        } catch { return }
        let keys: [URLResourceKey] = [.contentModificationDateKey, .fileSizeKey]
        let files = (try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys)) ?? []
        let entries = files.compactMap { u -> (URL, Date, Int)? in
            guard let v = try? u.resourceValues(forKeys: Set(keys)), let d = v.contentModificationDate, let s = v.fileSize else { return nil }
            return (u, d, s)
        }.sorted { $0.1 > $1.1 }
        var total = 0
        for e in entries {
            total += e.2
            if total > cacheLimitBytes, e.0.lastPathComponent != name { try? fm.removeItem(at: e.0) }
        }
    }
}
