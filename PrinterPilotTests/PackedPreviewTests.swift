import Combine
import XCTest
import CryptoKit
@testable import PrinterPilot

/// The full-detail mesh over the relay: packed by the hub (`pack_reply`), chunked, joined and cached here.
final class PackedPreviewTests: XCTestCase {
    /// hub `_blob_for` of a 12-triangle 10 x 20 x 30 cube, base64. Regenerate with the hub's own code if the format changes.
    static let cubeBlob = "vY5LCoMwEIYnGuM9Zh2KtpuSOxTci4jVtAgxFh9FEE/dA9ikVWjBbjswD75h/n+i6BQ+AGDEu2zastYoQo69LjsUWFXIMa9V3TeyQHHJVCtX0KKIE45dU2b6qmSa1702N+Ge49mMhdmPWJVGLw52AV/SXFTZYFhowd6Wg8UTx1vWdFZ0XAxQ6F4pbv/q5LDqH39ZDumW2YtvGiYTzDN8J7yHtYOtH5044BLqMcp8cDzwqEOYwzzi+sRnLlCX+vDHeAI="
    var blob: Data { Data(base64Encoded: Self.cubeBlob)! }
    var fingerprint: String { String(SHA256.hash(data: blob).map { String(format: "%02x", $0) }.joined().prefix(16)) }

    private func tempCache() -> URL {
        let u = FileManager.default.temporaryDirectory.appendingPathComponent("pp-cache-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: u) }
        return u
    }

    /// The hub's reply for chunk `i` when the packed blob is cut into pieces of `size` bytes.
    private func reply(_ i: Int, size: Int, fingerprint fp: String? = nil, format: String? = "PPM1", blob b: Data? = nil) -> Data {
        let all = b ?? blob
        let n = max(1, (all.count + size - 1) / size)
        let piece = all.subdata(in: (i * size)..<min(all.count, (i + 1) * size))
        var o: [String: Any] = ["chunk": i, "chunks": n, "bytes": all.count, "fingerprint": fp ?? fingerprint, "data": piece.base64EncodedString()]
        if let format { o["format"] = format }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    func testTheContainerUnpacksToTheCubesRealVerticesAndTriangles() throws {
        let m = try PackedPreview.unpack(blob, fingerprint: fingerprint)
        XCTAssertEqual(m.triangleCount, 12)
        let p = try XCTUnwrap(m.parts.first)
        XCTAssertEqual(p.vertexCount, 8); XCTAssertEqual(p.triangleCount, 12)
        XCTAssertEqual(p.vertices.count, 8 * 12); XCTAssertEqual(p.indices.count, 12 * 12)
        let v = p.vertices.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
        XCTAssertEqual(v.enumerated().filter { $0.offset % 3 == 0 }.map(\.element).max() ?? 0, 10, accuracy: 0.001)
        XCTAssertEqual(v.enumerated().filter { $0.offset % 3 == 1 }.map(\.element).max() ?? 0, 20, accuracy: 0.001)
        XCTAssertEqual(v.enumerated().filter { $0.offset % 3 == 2 }.map(\.element).max() ?? 0, 30, accuracy: 0.001)
        let b = try XCTUnwrap(m.bounds)
        XCTAssertEqual(b.max, [10, 20, 30])
        XCTAssertNotNil(ColouredModelScene.geometry(for: p), "and the viewer can draw what the container held")
    }

    func testChunksAreJoinedInOrderAndReportProgress() async throws {
        let seen = PreviewBox<[Double]>([])
        let m = try await PackedPreview.load(cache: nil, progress: { seen.value.append($0) }, fetch: { i in self.reply(i, size: 50) })
        XCTAssertEqual(m?.triangleCount, 12)
        XCTAssertEqual(seen.value.count, 4, "194 bytes in 50-byte chunks is four chunks")
        XCTAssertEqual(seen.value, seen.value.sorted())
        XCTAssertEqual(seen.value.last, 1)
    }

    /// MUTATION: skip the cache lookup in `load` and the second open fetches chunk 1 as well.
    func testASecondOpeningReadsOnlyTheFirstChunkBecauseTheModelIsCachedByFingerprint() async throws {
        let cache = tempCache()
        _ = try await PackedPreview.load(cache: cache, progress: { _ in }, fetch: { i in self.reply(i, size: 50) })
        XCTAssertTrue(FileManager.default.fileExists(atPath: cache.appendingPathComponent(fingerprint + ".ppm").path))
        let asked = PreviewBox<[Int]>([])
        let again = try await PackedPreview.load(cache: cache, progress: { _ in }, fetch: { i in asked.value.append(i); return self.reply(i, size: 50) })
        XCTAssertEqual(again?.triangleCount, 12)
        XCTAssertEqual(asked.value, [0], "chunk 0 names the fingerprint; the rest is not downloaded again")
    }

    /// MUTATION: delete the fingerprint check in `unpack` and a damaged download is drawn.
    func testADamagedDownloadIsRefusedAndNotCached() async throws {
        var bad = blob; bad[40] ^= 0xFF
        let cache = tempCache()
        do {
            _ = try await PackedPreview.load(cache: cache, progress: { _ in }, fetch: { i in self.reply(i, size: 50, fingerprint: self.fingerprint, blob: bad) })
            XCTFail("a download that does not match its fingerprint must not be drawn")
        } catch { }
        XCTAssertFalse(FileManager.default.fileExists(atPath: cache.appendingPathComponent(fingerprint + ".ppm").path))
    }

    /// A download that inflates and parses perfectly but is not the bytes the hub fingerprinted (a truncated-then-padded or swapped file).
    func testAWellFormedDownloadThatDoesNotMatchItsFingerprintIsRefused() async {
        let cache = tempCache()
        do {
            _ = try await PackedPreview.load(cache: cache, progress: { _ in }, fetch: { i in self.reply(i, size: 50, fingerprint: "0123456789abcdef") })
            XCTFail("the fingerprint is the only thing that says these are the bytes the hub meant")
        } catch { XCTAssertEqual(error as? PackedPreview.Failure, .malformed) }
        XCTAssertTrue((try? FileManager.default.contentsOfDirectory(atPath: cache.path))?.isEmpty ?? true, "and nothing is cached")
    }

    func testAFileThatChangedBetweenChunksIsRefused() async {
        do {
            _ = try await PackedPreview.load(cache: nil, progress: { _ in }, fetch: { i in self.reply(i, size: 50, fingerprint: i == 0 ? self.fingerprint : "0000000000000000") })
            XCTFail("chunks of two different files must not be joined")
        } catch { XCTAssertEqual(error as? PackedPreview.Failure, .changedWhileReading) }
    }

    /// An older hub answers the same request with a whole simplified model: no `format`, no chunks. The caller keeps what it has.
    func testAnOlderHubsOrdinaryReplyMeansNoFullDetailRatherThanAnError() async throws {
        let plain = Data(#"{"version":1,"unit":"mm","coloured":false,"colours":[],"triangle_count":3,"parts":[]}"#.utf8)
        let m = try await PackedPreview.load(cache: nil, progress: { _ in }, fetch: { _ in plain })
        XCTAssertNil(m)
    }
}

final class PreviewBox<T>: @unchecked Sendable {
    var value: T
    init(_ v: T) { value = v }
}

/// The viewer's load: one good version, shown once; the small preview only when there is no good one to be had.
private final class FullStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let quick: ModelPreview3MF
    let full: Result<ModelPreview3MF?, Error>
    var fullAsked = 0
    var quickAsked = 0
    init(quick: ModelPreview3MF, full: Result<ModelPreview3MF?, Error>) { self.quick = quick; self.full = full }
    func previewModel(path: String?, adaptJob: String?) async throws -> ModelPreview3MF { quickAsked += 1; return quick }
    func previewModelFull(path: String?, adaptJob: String?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? {
        fullAsked += 1; progress(0.5); return try full.get()
    }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

@MainActor
final class ViewerFullDetailLoadTests: XCTestCase {
    private func cube() throws -> ModelPreview3MF { try PackedPreview.unpack(Data(base64Encoded: PackedPreviewTests.cubeBlob)!) }

    private func simplified() throws -> ModelPreview3MF {
        var m = try cube()
        m = ModelPreview3MF(coloured: m.coloured, colours: m.colours, triangleCount: 6, parts: m.parts, bounds: m.bounds, decimatedFrom: 12)
        return m
    }

    /// MUTATION: ask `previewModel` before `previewModelFull` again and the rough model is fetched (and shown) first.
    func testOnlyTheGoodVersionIsAskedForAndShown() async throws {
        let hub = FullStubHub(quick: try simplified(), full: .success(try cube()))
        let vm = ModelViewerModel()
        var shown: [Int] = []
        let watch = vm.$load.sink { if case .ready(let m) = $0 { shown.append(m.triangleCount) } }
        await vm.loadModel(.hubPath("/lib/dragon.3mf", name: "dragon"), hub: hub)
        watch.cancel()
        XCTAssertEqual(shown, [12], "shown once, and it is the good one")
        XCTAssertEqual(hub.quickAsked, 0)
        XCTAssertEqual(hub.fullAsked, 1)
        XCTAssertEqual(vm.meshes.count, 1, "and the shaded meshes belong to the model on screen")
        XCTAssertNil(vm.loadProgress)
    }

    /// A failed download must leave a model on screen, never a blank viewer.
    func testAFailedFullDownloadFallsBackToTheSmallPreview() async throws {
        let hub = FullStubHub(quick: try simplified(), full: .failure(HubError.notFound))
        let vm = ModelViewerModel()
        await vm.loadModel(.hubPath("/lib/dragon.3mf", name: "dragon"), hub: hub)
        XCTAssertEqual(vm.model?.triangleCount, 6)
        XCTAssertNotNil(vm.model.flatMap(PreviewNote.simplified), "and it still says it is simplified")
        XCTAssertEqual(vm.meshes.count, 1)
        XCTAssertNil(vm.loadProgress)
    }

    func testAnOlderHubThatCannotDoFullDetailShowsTheSmallPreview() async throws {
        let hub = FullStubHub(quick: try simplified(), full: .success(nil))
        let vm = ModelViewerModel()
        await vm.loadModel(.adaptJob("a1", name: "x"), hub: hub)
        XCTAssertEqual(vm.model?.triangleCount, 6)
        XCTAssertEqual(hub.quickAsked, 1)
    }

    /// "The plate to open on" is a request of its own, never a plate number. MUTATION: send `plate: 0` to the hub.
    func testTheOpeningPlateGoesAsOpenPlateAndNeverAsPlateNought() throws {
        let asked = PreviewModelRequest(path: "/a.3mf", adaptJob: nil, plate: PreviewModelRequest.openingPlate)
        XCTAssertEqual(asked.openPlate, true)
        XCTAssertNil(asked.plate)
        let named = PreviewModelRequest(path: "/a.3mf", adaptJob: nil, plate: 2)
        XCTAssertNil(named.openPlate)
        XCTAssertEqual(named.plate, 2)
        let text = String(decoding: try HubCoding.makeEncoder().encode(asked), as: UTF8.self)
        XCTAssertTrue(text.contains("\"open_plate\""), text)
    }
}
