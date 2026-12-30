#if os(iOS)
// iOS only: `xcodebuild test -scheme ClaudeTabUI-Package -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests/VideoPosterStoreTests`.
import ClaudeTabCore
import Foundation
import UIKit
import XCTest
@testable import ClaudeTabUI

/// A screen recording sent in another app's chat drew as a file chip (doc icon + name), no picture. The server's transcript said
/// `"kind": "video"`; the turn view drew only images. These drive the REAL store against a scripted server holding a real (tiny)
/// MP4: the video comes back as a picture, is saved under a video extension (the server keeps `.bin`), is read once however many
/// ask, and a big video is not downloaded just to be scrolled past.
@MainActor
final class VideoPosterStoreTests: XCTestCase {
    /// A 0.5 s, 64x48 H.264 MP4 (ffmpeg, red), 1712 bytes.
    static let clip = Data(base64Encoded: "AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAN3bW9vdgAAAGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAAfQAAQAAAQAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAAAqJ0cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAAAfQAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAEAAAAAwAAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAAH0AAAIAAABAAAAAAIabWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAAAoAAAAFABVxAAAAAAALWhkbHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRlb0hhbmRsZXIAAAABxW1pbmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRkaW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAAAQAAAYVzdGJsAAAAwXN0c2QAAAAAAAAAAQAAALFhdmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAEAAMABIAAAASAAAAAAAAAABFUxhdmM2Mi4xMS4xMDAgbGlieDI2NAAAAAAAAAAAAAAAGP//AAAAN2F2Y0MBZAAK/+EAGWdkAAqscgREewEQAAADABAAAAMBQPEiWEYBAAdo6EODksiw/fj4AAAAABBwYXNwAAAAAQAAAAEAAAAUYnRydAAAAAAAADCQAAAAAAAAABhzdHRzAAAAAAAAAAEAAAAFAAAEAAAAABRzdHNzAAAAAAAAAAEAAAABAAAAOGN0dHMAAAAAAAAABQAAAAEAAAgAAAAAAQAAFAAAAAABAAAIAAAAAAEAAAAAAAAAAQAABAAAAAAcc3RzYwAAAAAAAAABAAAAAQAAAAUAAAABAAAAKHN0c3oAAAAAAAAAAAAAAAUAAALWAAAADQAAAAwAAAANAAAADQAAABRzdGNvAAAAAAAAAAEAAAOnAAAAYXVkdGEAAABZbWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAbWRpcmFwcGwAAAAAAAAAAAAAAAAsaWxzdAAAACSpdG9vAAAAHGRhdGEAAAABAAAAAExhdmY2Mi4zLjEwMAAAAAhmcmVlAAADEW1kYXQAAAKwBgX//6zcRem95tlIt5Ys2CDZI+7veDI2NCAtIGNvcmUgMTY1IHIzMjIyIGIzNTYwNWEgLSBILjI2NC9NUEVHLTQgQVZDIGNvZGVjIC0gQ29weWxlZnQgMjAwMy0yMDI1IC0gaHR0cDovL3d3dy52aWRlb2xhbi5vcmcveDI2NC5odG1sIC0gb3B0aW9uczogY2FiYWM9MSByZWY9MTYgZGVibG9jaz0xOjA6MCBhbmFseXNlPTB4MzoweDEzMyBtZT11bWggc3VibWU9MTAgcHN5PTEgcHN5X3JkPTEuMDA6MC4wMCBtaXhlZF9yZWY9MSBtZV9yYW5nZT0yNCBjaHJvbWFfbWU9MSB0cmVsbGlzPTIgOHg4ZGN0PTEgY3FtPTAgZGVhZHpvbmU9MjEsMTEgZmFzdF9wc2tpcD0xIGNocm9tYV9xcF9vZmZzZXQ9LTIgdGhyZWFkcz0xIGxvb2thaGVhZF90aHJlYWRzPTEgc2xpY2VkX3RocmVhZHM9MCBucj0wIGRlY2ltYXRlPTEgaW50ZXJsYWNlZD0wIGJsdXJheV9jb21wYXQ9MCBjb25zdHJhaW5lZF9pbnRyYT0wIGJmcmFtZXM9OCBiX3B5cmFtaWQ9MiBiX2FkYXB0PTIgYl9iaWFzPTAgZGlyZWN0PTMgd2VpZ2h0Yj0xIG9wZW5fZ29wPTAgd2VpZ2h0cD0yIGtleWludD0yNTAga2V5aW50X21pbj0xMCBzY2VuZWN1dD00MCBpbnRyYV9yZWZyZXNoPTAgcmNfbG9va2FoZWFkPTYwIHJjPWNyZiBtYnRyZWU9MSBjcmY9NDAuMCBxY29tcD0wLjYwIHFwbWluPTAgcXBtYXg9NjkgcXBzdGVwPTQgaXBfcmF0aW89MS40MCBhcT0xOjEuMDAAgAAAAB5liIEAAh/+CCeZYAjlIkXHPh8ElU8ZHW1zkDY2lCkAAAAJQZoIjYhv/wX0AAAACEGeEEcQ71NBAAAACQGeGCaIb/9ZQAAAAAkBnhhtSG//WUE=")!

    final class Server: ChatTransport, @unchecked Sendable {
        let lock = NSLock()
        var reads: [String] = []
        let bytes: Data
        var fails = false
        var inFlight = 0
        var mostAtOnce = 0
        init(bytes: Data, fails: Bool = false) { self.bytes = bytes; self.fails = fails }
        struct Err: Error {}
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            guard method == "GET", path.contains("/attachments/") else { return Data("{}".utf8) }
            let fail = lock.withLock { reads.append(path); inFlight += 1; mostAtOnce = max(mostAtOnce, inFlight); return fails }
            defer { lock.withLock { inFlight -= 1 } }
            try await Task.sleep(nanoseconds: 30_000_000)     // long enough for a second ask to arrive while this one runs
            if fail { throw Err() }
            let q = URLComponents(string: "http://x" + path)?.queryItems ?? []
            let off = Int(q.first { $0.name == "offset" }?.value ?? "0") ?? 0
            let len = Int(q.first { $0.name == "length" }?.value ?? "0") ?? 0
            let piece = bytes.subdata(in: min(off, bytes.count)..<min(off + len, bytes.count))
            let done = off + piece.count >= bytes.count
            return Data(#"{"data_b64":"\#(piece.base64EncodedString())","done":\#(done)}"#.utf8)
        }
        func status(of error: Error) -> Int? { nil }
        func message(for error: Error) -> String { "offline" }
        var readCount: Int { lock.withLock { reads.count } }
        var most: Int { lock.withLock { mostAtOnce } }
    }

    private func store(_ s: Server) -> ClaudeTabStore {
        ClaudeTabStore(transport: s, draftsKey: "video-poster-\(UUID().uuidString)", sleep: { _ in })
    }
    private func fresh(_ size: Int, name: String = "ScreenRecording_01-02-2026 10-00-00_1.mp4") -> ChatAttachedFile {
        ChatAttachedFile(attachmentId: "v" + UUID().uuidString.prefix(8), name: name, kind: "video", sizeBytes: size)
    }

    /// MUTATION: `videoPoster` returning nil (the tile then has no picture) -> red.
    func testASentVideoComesBackAsItsPictureSavedAsAVideoAndReadOnce() async throws {
        let server = Server(bytes: Self.clip)
        let s = store(server)
        let f = fresh(Self.clip.count)
        async let a = s.videoPoster(thread: "t1", file: f)
        async let b = s.videoPoster(thread: "t1", file: f)
        let (pa, pb) = await (a, b)
        XCTAssertNotNil(pa, "a video on a sent message must come back as a picture")
        XCTAssertNotNil(pb)
        let url = await s.videoFile(thread: "t1", file: f)
        XCTAssertEqual(url?.pathExtension, "mp4", "saved under its video extension: AVFoundation goes by it")
        XCTAssertEqual(try url.map { try Data(contentsOf: $0) }, Self.clip, "the pieces were written to the file whole")
        XCTAssertFalse(FileManager.default.fileExists(atPath: url!.path + ".part"), "no half file left behind")
        XCTAssertEqual(server.readCount, 1, "one download however many ask (tile and tap share it)")
        // a fresh store (an app relaunch) has the picture from disk, no download
        let again = await store(server).videoPoster(thread: "t1", file: f)
        XCTAssertNotNil(again)
        XCTAssertEqual(server.readCount, 1)
    }

    func testABigVideoIsNotDownloadedJustToBeScrolledPastButIsOnATap() async {
        let server = Server(bytes: Self.clip)
        let s = store(server)
        let f = fresh(ChatVideo.posterFetchMaxBytes + 1)
        let scrolled = await s.videoPoster(thread: "t1", file: f)
        XCTAssertNil(scrolled)
        XCTAssertEqual(server.readCount, 0)
        let tapped = await s.videoPoster(thread: "t1", file: f, fetch: true)
        XCTAssertNotNil(tapped)
    }

    /// Review of 93ec8f63: a screen of video tiles queues, at most `posterFetchesAtOnce` downloads at a time.
    func testAScreenOfVideoTilesDownloadsAtMostTwoAtATime() async {
        let server = Server(bytes: Self.clip)
        let s = store(server)
        let files = (0..<5).map { _ in fresh(Self.clip.count) }
        let got = await withTaskGroup(of: Bool.self) { g in
            for f in files { g.addTask { await s.videoPoster(thread: "t1", file: f) != nil } }
            var n = 0
            for await ok in g where ok { n += 1 }
            return n
        }
        XCTAssertEqual(got, 5, "every tile gets its picture in turn")
        XCTAssertEqual(server.readCount, 5)
        XCTAssertLessThanOrEqual(server.most, ChatVideo.posterFetchesAtOnce)
    }

    /// Review of 93ec8f63: a tile scrolling back into view must not re-download a video that just failed; a tap still tries.
    func testAFailedVideoIsNotFetchedAgainByATileButIsByATap() async {
        let server = Server(bytes: Self.clip, fails: true)
        let s = store(server)
        let f = fresh(Self.clip.count)
        let first = await s.videoPoster(thread: "t1", file: f)
        XCTAssertNil(first)
        let reads = server.readCount
        XCTAssertGreaterThan(reads, 0)
        let again = await s.videoPoster(thread: "t1", file: f)
        XCTAssertNil(again)
        XCTAssertEqual(server.readCount, reads, "the failure is remembered: no new download")
        XCTAssertFalse(FileManager.default.fileExists(atPath: ClaudeTabStore.videoURL(f).path + ".part"), "a failed download leaves nothing")
        server.lock.withLock { server.fails = false }
        let tapped = await s.videoPoster(thread: "t1", file: f, fetch: true)
        XCTAssertNotNil(tapped, "a tap tries at once")
    }

    /// Its own sender never downloads it back: the composer's poster is kept under the attachment id.
    func testThePhonesOwnPosterIsUsedWithoutADownload() async {
        let server = Server(bytes: Self.clip)
        let s = store(server)
        let f = fresh(Self.clip.count)
        s.keepPoster(UIGraphicsImageRenderer(size: CGSize(width: 4, height: 4)).image { _ in }, for: f.attachmentId)
        let p = await s.videoPoster(thread: "t1", file: f)
        XCTAssertNotNil(p)
        XCTAssertEqual(server.readCount, 0)
    }
}
#endif
