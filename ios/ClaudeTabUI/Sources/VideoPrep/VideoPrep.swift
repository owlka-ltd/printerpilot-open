//  VideoPrep.swift
//  VideoPrep (ClaudeTabUI package): the apps that share it.
//
//  Readies a picked video for the chat, the way the reference app does (`compressAndStageVideo` + `transcodeWithRetries` in the
//  reference app's `TerminalView+Actions.swift`, #743): every clip over 5 MB is re-encoded to an explicit target (long side 1280,
//  about 1.5 Mbit/s, HEVC where the device can) unless it is already at that bitrate, and the re-encode is used only if it saves
//  at least 10%. An interrupted encode is retried when the app is active again; an HEVC failure falls back to H.264.
//
//  IT NEVER REFUSES A VIDEO. Every failure ends with the ORIGINAL being sent (and: never tell him to trim a video). What happened
//  is in `logLine`, numbers only (no file name).
//
//  Platform-neutral (AVFoundation only): the app-lifecycle questions (was the app backgrounded? wait until it is active)
//  are injected, so the same code runs on iOS and in `swift test` on macOS.
//

import AVFoundation
import Foundation

/// What a picked video became.
public struct PreparedVideo: Sendable, Equatable {
    /// The file to send: the compressed mp4, or the original when compression was skipped, not worth it, or failed.
    public let url: URL
    /// True when `url` is a re-encode (a new temp file); false when it is the original.
    public let compressed: Bool
    public let sourceBytes: Int
    public let outputBytes: Int
    public let durationSeconds: Double
    /// `video-prepare` line: outcome, sizes, codecs, settings, attempts. Content-free.
    public let logLine: String
}

public enum VideoPrep {
    /// The app-lifecycle hooks. Defaults: never backgrounded, nothing to wait for (tests, macOS).
    public struct Lifecycle: Sendable {
        /// Was the app sent to the background at any time since `since`? (The hardware encoder is taken away there.)
        public var wasBackgroundedSince: @Sendable (Date) -> Bool
        /// Returns once the app is in the foreground again.
        public var waitUntilActive: @Sendable () async -> Void
        public init(wasBackgroundedSince: @escaping @Sendable (Date) -> Bool = { _ in false },
                    waitUntilActive: @escaping @Sendable () async -> Void = {}) {
            self.wasBackgroundedSince = wasBackgroundedSince
            self.waitUntilActive = waitUntilActive
        }
    }

    /// The staged name: "<stem>.mp4" for a re-encode, the original's own name for an original.
    public static func stagedName(originalName: String?, compressed: Bool, sourceURL: URL) -> String {
        let base = (originalName.map { ($0 as NSString).lastPathComponent }).flatMap { $0.isEmpty ? nil : $0 }
            ?? sourceURL.lastPathComponent
        let stem = (base as NSString).deletingPathExtension
        let ext = compressed ? "mp4" : ((base as NSString).pathExtension.isEmpty ? sourceURL.pathExtension : (base as NSString).pathExtension)
        return "\(stem.isEmpty ? "video" : stem).\(ext.isEmpty ? "mov" : ext.lowercased())"
    }

    /// Compress `source` if it is worth it, else hand it back. `progress` (0...1, the encoder's position in the clip) is
    /// called from a background queue. `settings` is for tests; the default is the reference app's standard target.
    public static func prepare(source: URL,
                               lifecycle: Lifecycle = Lifecycle(),
                               settings override: VideoSettingsOverride? = nil,
                               progress: @escaping @Sendable (Double) -> Void = { _ in }) async -> PreparedVideo {
        let started = Date()
        let asset = AVURLAsset(url: source)
        let sourceBytes = ((try? FileManager.default.attributesOfItem(atPath: source.path))?[.size] as? Int) ?? 0
        let duration = (try? await asset.load(.duration)).map { CMTimeGetSeconds($0) } ?? 0
        let durationSeconds = duration.isFinite ? duration : 0
        let facts = await VideoTranscoder.sourceFacts(of: asset)
        var settings = VideoCompressionSettings.standard(hevcAvailable: VideoTranscoder.hevcEncodeAvailable)
        if let o = override { o.apply(&settings) }
        var report = VideoPrepareReport(outcome: .originalFailed, sourceBytes: sourceBytes, durationSeconds: durationSeconds,
                                        sourceWidth: facts.width, sourceHeight: facts.height,
                                        sourceCodec: facts.codec, sourceHDR: facts.hdr)
        var finalURL = source
        var compressed = false
        let decision = override?.forceTranscode == true
            ? .transcode
            : VideoCompressionPolicy.decide(sourceBytes: sourceBytes, durationSeconds: durationSeconds, settings: settings)
        switch decision {
        case .sendOriginal(let reason):
            report.outcome = reason == .small ? .originalSmall : .originalAtTarget
        case .transcode:
            let out = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString).appendingPathExtension("mp4")
            if let output = await transcodeWithRetries(asset: asset, to: out, settings: settings, lifecycle: lifecycle,
                                                       report: &report, progress: progress) {
                report.outputBytes = output.bytes
                let worth = override?.forceTranscode == true
                    || VideoCompressionPolicy.shouldUseCompressed(originalBytes: sourceBytes, compressedBytes: output.bytes)
                if worth && output.bytes > 0 {
                    finalURL = out
                    compressed = true
                    report.outcome = .compressed
                } else {
                    try? FileManager.default.removeItem(at: out)
                    report.outcome = .originalNotSmaller
                }
            } else {
                report.outcome = .originalFailed
            }
        }
        report.elapsedSeconds = Date().timeIntervalSince(started)
        let outBytes = compressed ? report.outputBytes : sourceBytes
        return PreparedVideo(url: finalURL, compressed: compressed, sourceBytes: sourceBytes, outputBytes: outBytes,
                             durationSeconds: durationSeconds, logLine: "video-prepare " + report.logFields)
    }

    /// The reference app's `transcodeWithRetries`, with the app lifecycle injected. nil = gave up (the caller sends
    /// the original).
    static func transcodeWithRetries(asset: AVAsset, to outputURL: URL, settings initial: VideoCompressionSettings,
                                     lifecycle: Lifecycle, report: inout VideoPrepareReport,
                                     progress: @escaping @Sendable (Double) -> Void) async -> VideoTranscoder.Output? {
        var settings = initial
        var attempt = 0
        while true {
            attempt += 1
            report.attempts = attempt
            report.outputCodec = settings.codec.rawValue
            report.videoBitsPerSecond = settings.videoBitsPerSecond
            report.audioBitsPerSecond = settings.audioBitsPerSecond
            let attemptStarted = Date()
            do {
                let output = try await VideoTranscoder.transcode(asset: asset, to: outputURL, settings: settings,
                                                                 progress: { progress($0) })
                report.outputWidth = Int(output.renderSize.width)
                report.outputHeight = Int(output.renderSize.height)
                return output
            } catch {
                let failure = (error as? VideoTranscoder.TranscodeError)?.failure
                    ?? .readerFailed(domain: (error as NSError).domain, code: (error as NSError).code)
                let underlying = (error as? VideoTranscoder.TranscodeError)?.underlying ?? error
                let (domain, code) = failure.domainAndCode
                report.errorDomain = domain
                report.errorCode = code
                if failure == .cancelled { return nil }
                let step = VideoCompressionPolicy.retryStep(
                    afterAttempt: attempt, codec: settings.codec,
                    wasBackgrounded: lifecycle.wasBackgroundedSince(attemptStarted),
                    errorLooksLikeInterruption: VideoCompressionPolicy.looksLikeInterruption(underlying))
                switch step {
                case .giveUp:
                    return nil
                case .retryNow(let codec):
                    settings.codec = codec
                case .retryWhenActive(let codec):
                    report.interruptions += 1
                    settings.codec = codec
                    await lifecycle.waitUntilActive()
                    if Task.isCancelled { return nil }
                }
            }
        }
    }
}

/// Test-only knobs (and a seam should a product ever want a different target). nil fields keep the reference
/// app's standard.
public struct VideoSettingsOverride: Sendable {
    public var maxLongSide: Int?
    public var videoBitsPerSecond: Int?
    public var codecH264: Bool?
    /// Skip the "is it worth it" rules (a tiny synthetic test clip is under 5 MB).
    public var forceTranscode: Bool
    public init(maxLongSide: Int? = nil, videoBitsPerSecond: Int? = nil, codecH264: Bool? = nil, forceTranscode: Bool = false) {
        self.maxLongSide = maxLongSide; self.videoBitsPerSecond = videoBitsPerSecond
        self.codecH264 = codecH264; self.forceTranscode = forceTranscode
    }
    func apply(_ s: inout VideoCompressionSettings) {
        if let v = maxLongSide { s.maxLongSide = v }
        if let v = videoBitsPerSecond { s.videoBitsPerSecond = v }
        if let h = codecH264, h { s.codec = .h264 }
    }
}

extension VideoPrep {
    /// The chip's picture: a frame 10% in (a phone clip's first frame is often black), else the first, else nil. The
    /// reference app's `videoPoster`. Here, not in the Swift 6 UI target: an AVFoundation async load awaited from Swift
    /// 6 code crashed `swift test` on this toolchain (signal 11 in `UnsafeContinuation.resume`); from this Swift 5
    /// module it does not.
    public static func poster(of url: URL, maxSide: CGFloat = 240) async -> CGImage? {
        let asset = AVURLAsset(url: url)
        let generator = AVAssetImageGenerator(asset: asset)
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: maxSide, height: maxSide)
        let duration = (try? await asset.load(.duration)).map { CMTimeGetSeconds($0) } ?? 0
        let at = duration.isFinite && duration > 0 ? CMTime(seconds: duration * 0.1, preferredTimescale: 600) : .zero
        if let img = try? await generator.image(at: at).image { return img }
        if at != .zero, let img = try? await generator.image(at: .zero).image { return img }
        return nil
    }
}

extension VideoPrep {
    /// The bytes to send for a prepared video, MAPPED (the upload needs one piece at a time; a mapped file stays readable
    /// after its name is removed, so the temp files go at once). The compressed copy when it opens; if it does not, the
    /// ORIGINAL, which is only deleted once the compressed copy has been opened (review of #445). Empty if neither opens.
    /// Either way both temp files are gone afterwards.
    public static func open(_ prepared: PreparedVideo, source: URL) -> (data: Data, compressed: Bool) {
        let fm = FileManager.default
        if prepared.compressed, let d = try? Data(contentsOf: prepared.url, options: .alwaysMapped), !d.isEmpty {
            try? fm.removeItem(at: prepared.url)
            try? fm.removeItem(at: source)
            return (d, true)
        }
        if prepared.url != source { try? fm.removeItem(at: prepared.url) }
        let d = (try? Data(contentsOf: source, options: .alwaysMapped)) ?? Data()
        try? fm.removeItem(at: source)
        return (d, false)
    }
}
