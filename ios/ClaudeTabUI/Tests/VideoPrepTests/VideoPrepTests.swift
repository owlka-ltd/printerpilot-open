//  VideoPrepTests.swift
//  The shared entry point the apps that share it call (`VideoPrep.prepare`): a real clip in, a file to send out, and never a
//  refusal. A video in the PrinterPilot chat said "Didn't send"; the reference app's compression is the fix.
//

import AVFoundation
import XCTest
@testable import VideoPrep

final class VideoPrepTests: XCTestCase {
    private var scratch: [URL] = []
    override func tearDown() {
        for u in scratch { try? FileManager.default.removeItem(at: u) }
        scratch = []
        super.tearDown()
    }
    private func temp(_ ext: String) -> URL {
        let u = FileManager.default.temporaryDirectory.appendingPathComponent("vprep-\(UUID().uuidString)").appendingPathExtension(ext)
        scratch.append(u)
        return u
    }
    private func size(_ u: URL) -> Int { ((try? FileManager.default.attributesOfItem(atPath: u.path))?[.size] as? Int) ?? 0 }

    /// The PrinterPilot case: a big, high-bitrate phone clip comes out a much smaller 1280-long-side mp4 the hub accepts
    /// as a video (ISO BMFF `ftyp` at byte 4, what `claude_tab/attachments.py` `sniff` looks for).
    func testABigClipIsCompressedToAnMp4TheHubRecognises() async throws {
        let src = temp("mov")
        try await SyntheticVideo.write(to: src, width: 1920, height: 1080, seconds: 4, fps: 30,
                                       bitrate: 20_000_000, transform: .identity, withAudio: false)
        XCTAssertGreaterThan(size(src), VideoCompressionPolicy.skipUnderBytes)
        let progress = ProgressLog()
        let out = await VideoPrep.prepare(source: src) { progress.add($0) }
        if out.compressed { scratch.append(out.url) }
        XCTAssertTrue(out.compressed, out.logLine)
        XCTAssertNotEqual(out.url, src)
        XCTAssertLessThan(out.outputBytes, out.sourceBytes)
        XCTAssertEqual(out.outputBytes, size(out.url))
        let head = try FileHandle(forReadingFrom: out.url).read(upToCount: 12) ?? Data()
        XCTAssertEqual(head.subdata(in: 4..<8), Data("ftyp".utf8), "the hub sniffs a video by its ftyp box")
        let asset = AVURLAsset(url: out.url)          // held: a temporary asset can go while its load is pending
        let track = try await asset.loadTracks(withMediaType: .video).first
        let dims = try await XCTUnwrap(track).load(.naturalSize)
        XCTAssertLessThanOrEqual(max(dims.width, dims.height), 1280)
        XCTAssertTrue(out.logLine.hasPrefix("video-prepare outcome=compressed"), out.logLine)
        XCTAssertFalse(out.logLine.contains(src.lastPathComponent), "the log line never carries the file name")
        XCTAssertEqual(progress.last ?? 0, 1, accuracy: 0.0001, "progress ends at 100%")
    }

    /// A phone-like clip WITH a soundtrack (made by ffmpeg, as SyntheticVideo's audio stalls on macOS): 20 s of noisy
    /// 1080p at 20 Mbit/s, about 50 MB, the size that used to say "Didn't send". It comes out a few MB, with its sound.
    func testAPhoneSizedClipWithSoundCompressesAndKeepsTheSoundtrack() async throws {
        #if os(macOS)    // the clip is made by ffmpeg through `Process`, which iOS does not have (the iOS test build failed)
        guard let ffmpeg = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"].first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else {
            throw XCTSkip("ffmpeg is not installed")
        }
        let src = temp("mov")
        let p = Process()
        p.executableURL = URL(fileURLWithPath: ffmpeg)
        p.arguments = ["-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30,noise=alls=40:allf=t",
                       "-f", "lavfi", "-i", "sine=frequency=440", "-t", "20", "-c:v", "libx264", "-b:v", "20M", "-maxrate", "20M",
                       "-bufsize", "40M", "-pix_fmt", "yuv420p", "-c:a", "aac", "-tag:v", "avc1", src.path]
        try p.run(); p.waitUntilExit()
        XCTAssertEqual(p.terminationStatus, 0)
        XCTAssertGreaterThan(size(src), 30 * 1024 * 1024, "the clip must be the size that failed before")
        let out = await VideoPrep.prepare(source: src)
        if out.compressed { scratch.append(out.url) }
        XCTAssertTrue(out.compressed, out.logLine)
        XCTAssertLessThan(out.outputBytes, 8 * 1024 * 1024, "well under the old 8 MB phone cap: \(out.logLine)")
        let asset = AVURLAsset(url: out.url)
        let audio = try await asset.loadTracks(withMediaType: .audio)
        XCTAssertEqual(audio.count, 1, "the soundtrack survives")
        let duration = try await asset.load(.duration)
        XCTAssertEqual(CMTimeGetSeconds(duration), 20, accuracy: 0.3)
        #else
        throw XCTSkip("makes its clip with ffmpeg, a Mac-only Process")
        #endif
    }

    /// A clip already small goes untouched: no second generation of compression.
    func testASmallClipIsSentAsIs() async throws {
        let src = temp("mov")
        try await SyntheticVideo.write(to: src, width: 320, height: 240, seconds: 1, fps: 15,
                                       bitrate: 300_000, transform: .identity, withAudio: false)
        let out = await VideoPrep.prepare(source: src)
        XCTAssertFalse(out.compressed)
        XCTAssertEqual(out.url, src)
        XCTAssertEqual(out.outputBytes, size(src))
        XCTAssertTrue(out.logLine.contains("outcome=original-small"), out.logLine)
    }

    /// NEVER A REFUSAL: a file that is not a video at all still comes back (as itself) for the server to judge.
    func testAnUnreadableSourceComesBackAsTheOriginal() async throws {
        let src = temp("mov")
        try Data(repeating: 7, count: 6 * 1024 * 1024).write(to: src)
        let out = await VideoPrep.prepare(source: src)
        XCTAssertFalse(out.compressed)
        XCTAssertEqual(out.url, src)
        XCTAssertTrue(out.logLine.contains("outcome=original-failed"), out.logLine)
    }

    /// An HEVC failure that is not an interruption falls back to H.264 inside `prepare`; a backgrounding waits for the
    /// app to be active again (the injected hook is called) and retries.
    func testABackgroundedEncodeWaitsUntilActiveThenGivesUpAfterThreeAttempts() async throws {
        let src = temp("mov")
        try Data(repeating: 7, count: 6 * 1024 * 1024).write(to: src)
        let waits = ProgressLog()
        let life = VideoPrep.Lifecycle(wasBackgroundedSince: { _ in true }, waitUntilActive: { waits.add(1) })
        let out = await VideoPrep.prepare(source: src, lifecycle: life, settings: VideoSettingsOverride(forceTranscode: true))
        XCTAssertFalse(out.compressed)
        XCTAssertEqual(waits.count, VideoCompressionPolicy.maxAttempts - 1)
        XCTAssertTrue(out.logLine.contains("attempts=\(VideoCompressionPolicy.maxAttempts)"), out.logLine)
    }

    func testAPosterIsMadeAndAJunkFileHasNone() async throws {
        let src = temp("mov")
        try await SyntheticVideo.write(to: src, width: 640, height: 360, seconds: 1, fps: 15,
                                       bitrate: 1_000_000, transform: .identity, withAudio: false)
        let img = await VideoPrep.poster(of: src)
        XCTAssertNotNil(img)
        XCTAssertLessThanOrEqual(max(img?.width ?? 999, img?.height ?? 999), 240)
        let junk = temp("mov")
        try Data(repeating: 1, count: 1000).write(to: junk)
        let none = await VideoPrep.poster(of: junk)
        XCTAssertNil(none)
    }

    /// Review of #445: if the compressed copy cannot be opened, the ORIGINAL is sent (never deleted first).
    func testOpenFallsBackToTheOriginalWhenTheCompressedCopyIsGone() throws {
        let src = temp("mov"), out = temp("mp4")
        try Data("original".utf8).write(to: src)
        let gone = PreparedVideo(url: out, compressed: true, sourceBytes: 8, outputBytes: 4, durationSeconds: 1, logLine: "")
        let r = VideoPrep.open(gone, source: src)          // `out` was never written
        XCTAssertFalse(r.compressed)
        XCTAssertEqual(r.data, Data("original".utf8))
        XCTAssertFalse(FileManager.default.fileExists(atPath: src.path), "temp copy cleaned up after it was read")
    }

    func testOpenUsesTheCompressedCopyAndCleansBoth() throws {
        let src = temp("mov"), out = temp("mp4")
        try Data("original".utf8).write(to: src)
        try Data("small".utf8).write(to: out)
        let ok = PreparedVideo(url: out, compressed: true, sourceBytes: 8, outputBytes: 5, durationSeconds: 1, logLine: "")
        let r = VideoPrep.open(ok, source: src)
        XCTAssertTrue(r.compressed)
        XCTAssertEqual(r.data, Data("small".utf8))
        XCTAssertFalse(FileManager.default.fileExists(atPath: src.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: out.path))
    }

    func testStagedName() {
        let src = URL(fileURLWithPath: "/tmp/ABC123.MOV")
        XCTAssertEqual(VideoPrep.stagedName(originalName: "IMG_0042.MOV", compressed: true, sourceURL: src), "IMG_0042.mp4")
        XCTAssertEqual(VideoPrep.stagedName(originalName: "IMG_0042.MOV", compressed: false, sourceURL: src), "IMG_0042.mov")
        XCTAssertEqual(VideoPrep.stagedName(originalName: nil, compressed: false, sourceURL: src), "ABC123.mov")
        XCTAssertEqual(VideoPrep.stagedName(originalName: "", compressed: true, sourceURL: URL(fileURLWithPath: "/tmp/x/")), "x.mp4")
    }
}

final class ProgressLog: @unchecked Sendable {
    private let lock = NSLock()
    private var values: [Double] = []
    func add(_ v: Double) { lock.lock(); values.append(v); lock.unlock() }
    var last: Double? { lock.lock(); defer { lock.unlock() }; return values.last }
    var count: Int { lock.lock(); defer { lock.unlock() }; return values.count }
}
