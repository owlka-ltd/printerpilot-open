//  VideoTranscoder.swift
//  VideoPrep (ClaudeTabUI package): the apps that share it.
//
//  ── PROVENANCE ───────────────────────────────────────────────────────────────
//  A VERBATIM copy of the reference app's `Owlka/Owlka/VideoTranscoder.swift` at the reference app
//  commit d24217e2 (#743, "Compress picked videos by default to an explicit bitrate"), lines 1-713:
//  the settings, the pure policy, the report and the AVAssetReader → AVAssetWriter encoder. Left out:
//  the reference app's `KeptVideoOriginals` and `SupersededUploads` (its "Original quality" chip, not
//  ported yet). The orchestration the reference app keeps in `TerminalView+Actions.swift`
//  (`compressAndStageVideo` + `transcodeWithRetries`) is `VideoPrep.prepare` in VideoPrep.swift, so
//  the apps share ONE implementation. The reference app does not consume this package
//  yet (it builds only its in-repo `Packages/OwlkaKit`); a fix to one copy must be made to the other
//  until it does.
//
//  Compresses a picked video the way Messages and Mail do, with an explicit
//  bitrate, before it is staged.
//
//  ── WHY THIS EXISTS ─────────────────────────────────────────────
//  The user attached a 40-second clip and it went as 56.5 MB (59,202,147 bytes). Mail sent the same
//  clip as 4.2 MB. On his ~1 Mbit/s hotel uplink that is the difference between under a minute and
//  twenty-plus minutes.
//
//  The old path compressed only clips over 15 MB, with ONE
//  `AVAssetExportSession` preset (`AVAssetExportPreset1280x720`). A preset has no
//  bitrate control: it picks its own, and for a busy 1080p clip that can be
//  most of the original. If the export failed, or did not come out smaller, the
//  original went silently, and nothing recorded which of those happened.
//
//  This file replaces that with an AVAssetReader → AVAssetWriter re-encode that
//  sets the bitrate itself, plus the pure decisions around it (when to skip,
//  when a result is worth sending, what to do after a failure) so the suite can
//  pin every one of them without a video.
//
//  ── WHAT IT DOES NOT DO ──────────────────────────────────────────────────────
//  It never refuses a video. Every failure ends with the caller sending the ORIGINAL; this type only
//  reports what happened so the caller can log it.
//

import AVFoundation
import CoreMedia
import Foundation
import VideoToolbox

// MARK: - The target, in one place

/// What a compressed video is aimed at. One declaration, so raising quality is
/// one edit here.
struct VideoCompressionSettings: Equatable {
    enum Codec: String, Equatable {
        case hevc
        case h264
    }

    /// Long side in pixels. 1280 keeps a screen recording legible: text on a
    /// phone screenshot is still readable at 1280 on the long side, and is not
    /// at 480p, which is why this never steps down a "ladder" to fit a size.
    var maxLongSide: Int = 1280
    /// Average video bitrate. 1.5 Mbit/s puts a 40 s clip near 7.5 MB.
    var videoBitsPerSecond: Int = 1_500_000
    /// AAC. 96 kbit/s stereo; mono gets 64 kbit/s, which is the same quality.
    var audioBitsPerSecond: Int = 96_000
    /// Frame rate ceiling. A 60 fps screen recording is sent at 30, which costs
    /// nothing in legibility and halves the frames the bitrate is spread over.
    var maxFrameRate: Double = 30
    var codec: Codec

    static func standard(hevcAvailable: Bool) -> VideoCompressionSettings {
        VideoCompressionSettings(codec: VideoCompressionPolicy.chooseCodec(hevcAvailable: hevcAvailable))
    }

    var totalBitsPerSecond: Int { videoBitsPerSecond + audioBitsPerSecond }
}

// MARK: - Pure decisions

/// Every judgement the compression path makes, as pure functions, so a test can
/// pin each one without encoding anything.
enum VideoCompressionPolicy {

    /// A clip at or under this goes untouched. Re-encoding a 4 MB clip saves
    /// seconds of upload and costs visible quality.
    static let skipUnderBytes = 5 * 1024 * 1024

    /// A source whose overall bitrate is already within this factor of the
    /// target is not re-encoded: the saving would be small and the quality
    /// loss (a second generation of compression) would not.
    static let alreadyAtTargetSlack = 1.25

    /// A re-encode must come out at or below this fraction of the original to
    /// be sent. 10% smaller is not worth a second generation of compression.
    static let worthSendingFraction = 0.9

    /// Interrupted encodes (the app went to the background, which takes the
    /// hardware encoder away) are retried, but not for ever.
    static let maxAttempts = 3

    enum SkipReason: String, Equatable {
        /// At or under `skipUnderBytes`.
        case small
        /// Overall bitrate already at or under the target (with slack).
        case alreadyAtTarget = "already-at-target"
    }

    enum Decision: Equatable {
        case sendOriginal(SkipReason)
        case transcode
    }

    /// Should this clip be re-encoded at all?
    ///
    /// `durationSeconds` of zero, negative or not finite means "unknown": then
    /// only the size rule applies, and the post-encode size check
    /// (`shouldUseCompressed`) is what protects the original.
    static func decide(sourceBytes: Int,
                       durationSeconds: Double,
                       settings: VideoCompressionSettings) -> Decision {
        if sourceBytes <= skipUnderBytes { return .sendOriginal(.small) }
        if let bps = overallBitsPerSecond(bytes: sourceBytes, durationSeconds: durationSeconds),
           bps <= Double(settings.totalBitsPerSecond) * alreadyAtTargetSlack {
            return .sendOriginal(.alreadyAtTarget)
        }
        return .transcode
    }

    static func overallBitsPerSecond(bytes: Int, durationSeconds: Double) -> Double? {
        guard durationSeconds.isFinite, durationSeconds > 0, bytes > 0 else { return nil }
        return Double(bytes) * 8 / durationSeconds
    }

    /// Use the re-encode only if it is genuinely smaller. A result that is the
    /// same size, larger, empty, or saves under 10% is thrown away and the
    /// original goes: quality is never traded for nothing.
    static func shouldUseCompressed(originalBytes: Int, compressedBytes: Int) -> Bool {
        guard compressedBytes > 0, originalBytes > 0 else { return false }
        return Double(compressedBytes) <= Double(originalBytes) * worthSendingFraction
    }

    static func chooseCodec(hevcAvailable: Bool) -> VideoCompressionSettings.Codec {
        hevcAvailable ? .hevc : .h264
    }

    /// The upright (display) size of a track: its natural size through its
    /// preferred transform. A portrait phone clip is stored landscape with a
    /// 90° transform; this returns the portrait size.
    static func displaySize(naturalSize: CGSize, preferredTransform: CGAffineTransform) -> CGSize {
        let rect = CGRect(origin: .zero, size: naturalSize).applying(preferredTransform)
        return CGSize(width: abs(rect.width).rounded(), height: abs(rect.height).rounded())
    }

    /// Scale `size` down so its long side is at most `maxLongSide`, keeping the
    /// aspect ratio. Never scales UP. Both sides come out even, which every
    /// 4:2:0 encoder requires, and at least 2.
    static func scaledSize(_ size: CGSize, maxLongSide: Int) -> CGSize {
        guard size.width > 0, size.height > 0 else { return .zero }
        let long = max(size.width, size.height)
        let scale = min(1, CGFloat(maxLongSide) / long)
        func even(_ v: CGFloat) -> CGFloat { max(2, (v * scale / 2).rounded() * 2) }
        return CGSize(width: even(size.width), height: even(size.height))
    }

    /// The output frame rate: the source's, capped. An unknown source rate
    /// (zero or not finite) is treated as the cap.
    static func outputFrameRate(sourceFrameRate: Double, cap: Double) -> Int {
        guard sourceFrameRate.isFinite, sourceFrameRate >= 1 else { return Int(cap) }
        return max(1, Int(min(sourceFrameRate, cap).rounded()))
    }

    // MARK: Retry after a failed attempt

    enum RetryStep: Equatable {
        /// The encoder was taken away (app backgrounded). Wait until the app is
        /// active again and run the same settings from the start.
        case retryWhenActive(VideoCompressionSettings.Codec)
        /// The HEVC encoder failed for a reason other than backgrounding. Try
        /// once more with H.264, which every device can encode.
        case retryNow(VideoCompressionSettings.Codec)
        /// Out of attempts or out of options: send the original.
        case giveUp
    }

    static func retryStep(afterAttempt attempt: Int,
                          codec: VideoCompressionSettings.Codec,
                          wasBackgrounded: Bool,
                          errorLooksLikeInterruption: Bool) -> RetryStep {
        guard attempt < maxAttempts else { return .giveUp }
        if wasBackgrounded || errorLooksLikeInterruption { return .retryWhenActive(codec) }
        if codec == .hevc { return .retryNow(.h264) }
        return .giveUp
    }

    /// AVFoundation's "the media services were taken away" family. Backgrounding
    /// an app mid-encode surfaces as one of these, sometimes wrapped.
    static func looksLikeInterruption(_ error: Error?) -> Bool {
        guard let ns = error as NSError? else { return false }
        if ns.domain == AVFoundationErrorDomain {
            // The raw values, not `AVError.Code.operationInterrupted` etc. (the ONE change from the reference app's
            // copy): those names are iOS-only and this package also builds on macOS for `swift test`. Same numbers.
            let interrupted: Set<Int> = [
                -11847, // AVError.Code.operationInterrupted
                -11819, // AVError.Code.mediaServicesWereReset
                -11818, // AVError.Code.sessionWasInterrupted
            ]
            if interrupted.contains(ns.code) { return true }
        }
        // kVTInvalidSessionErr: the VideoToolbox session was torn down under us.
        if ns.domain == NSOSStatusErrorDomain, ns.code == Int(kVTInvalidSessionErr) { return true }
        if let underlying = ns.userInfo[NSUnderlyingErrorKey] as? Error {
            return looksLikeInterruption(underlying)
        }
        return false
    }

    // MARK: Original quality

    /// Is the "original quality" control offered on a staged video's chip?
    /// Only when what is staged is a re-encode AND the untouched original is
    /// still on disk to re-stage. A clip that went as-is has nothing better.
    static func offersOriginalQuality(stagedIsCompressed: Bool, originalKept: Bool) -> Bool {
        stagedIsCompressed && originalKept
    }

    /// The name the untouched original is staged under when the customer asks
    /// for it. It must differ from the compressed file's name, because the
    /// compressed upload may still be in flight and every delivery is joined
    /// back to its chip BY NAME (`TerminalView.stagedIndex`).
    static func originalQualityFilename(forCompressed name: String) -> String {
        let ns = name as NSString
        let ext = ns.pathExtension.isEmpty ? "mp4" : ns.pathExtension
        let stem = ns.deletingPathExtension.isEmpty ? "video" : ns.deletingPathExtension
        return "\(stem)-original.\(ext)"
    }
}

// MARK: - What happened, for the log

/// One video's preparation, as numbers and enums only. There is deliberately NO
/// filename field: this goes to the OS log as `.public` and into the debug log
/// that reaches the Mac, and a filename is customer content.
struct VideoPrepareReport: Equatable {
    enum Outcome: String {
        case compressed
        case originalSmall = "original-small"
        case originalAtTarget = "original-at-target"
        case originalNotSmaller = "original-not-smaller"
        case originalFailed = "original-failed"
        case originalChosen = "original-chosen"
    }

    var outcome: Outcome
    var sourceBytes: Int
    var durationSeconds: Double
    var sourceWidth: Int = 0
    var sourceHeight: Int = 0
    /// FourCC of the source video, e.g. "hvc1", "avc1". A format tag, not content.
    var sourceCodec: String = "?"
    var sourceHDR: Bool = false
    var outputCodec: String = "-"
    var outputWidth: Int = 0
    var outputHeight: Int = 0
    var videoBitsPerSecond: Int = 0
    var audioBitsPerSecond: Int = 0
    var outputBytes: Int = 0
    var elapsedSeconds: Double = 0
    var attempts: Int = 0
    var interruptions: Int = 0
    var errorDomain: String = "-"
    var errorCode: Int = 0

    /// `key=value` fields, whitespace-free, greppable with `awk`.
    var logFields: String {
        [
            "outcome=\(outcome.rawValue)",
            "src_bytes=\(sourceBytes)",
            "dur_ms=\(Int((durationSeconds.isFinite ? durationSeconds : 0) * 1000))",
            "src_dim=\(sourceWidth)x\(sourceHeight)",
            "src_codec=\(Self.token(sourceCodec))",
            "src_hdr=\(sourceHDR)",
            "out_codec=\(outputCodec)",
            "out_dim=\(outputWidth)x\(outputHeight)",
            "vbps=\(videoBitsPerSecond)",
            "abps=\(audioBitsPerSecond)",
            "out_bytes=\(outputBytes)",
            "elapsed_ms=\(Int(elapsedSeconds * 1000))",
            "attempts=\(attempts)",
            "interrupted=\(interruptions)",
            "err=\(Self.token(errorDomain)):\(errorCode)",
        ].joined(separator: " ")
    }

    /// Keep a value to letters, digits and a few separators, so a format tag can
    /// never smuggle whitespace or anything else into the line.
    static func token(_ raw: String) -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._-"))
        let cleaned = String(raw.unicodeScalars.filter { allowed.contains($0) }.map(Character.init))
        return cleaned.isEmpty ? "-" : String(cleaned.prefix(40))
    }

    static func fourCC(_ code: FourCharCode) -> String {
        let bytes = [UInt8((code >> 24) & 0xff), UInt8((code >> 16) & 0xff),
                     UInt8((code >> 8) & 0xff), UInt8(code & 0xff)]
        return token(String(decoding: bytes, as: UTF8.self))
    }
}

// MARK: - The encoder

/// Re-encodes one video with AVAssetReader → AVAssetWriter at an explicit
/// bitrate. A video composition does the scaling, the rotation into upright
/// orientation, the frame-rate cap and the HDR → SDR (Rec. 709, 8-bit)
/// conversion in one pass, so a Dolby Vision / HLG 10-bit clip comes out as an
/// ordinary SDR file every player opens.
enum VideoTranscoder {

    struct Output: Equatable {
        var bytes: Int
        var renderSize: CGSize
        var frameRate: Int
        var hadAudio: Bool
    }

    enum Failure: Error, Equatable {
        case noVideoTrack
        case cannotConfigure(String)
        case readerFailed(domain: String, code: Int)
        case writerFailed(domain: String, code: Int)
        case cancelled

        var domainAndCode: (String, Int) {
            switch self {
            case .noVideoTrack: return ("owlka.transcode", 1)
            case .cannotConfigure: return ("owlka.transcode", 2)
            case .readerFailed(let d, let c), .writerFailed(let d, let c): return (d, c)
            case .cancelled: return ("owlka.transcode", 3)
            }
        }
    }

    /// The error that came back from AVFoundation, kept beside the `Failure` so
    /// `looksLikeInterruption` can read its domain and underlying chain.
    struct TranscodeError: Error {
        let failure: Failure
        let underlying: Error?
    }

    /// Can this device encode HEVC? Asked of AVFoundation rather than assumed
    /// from the OS version: some devices on iOS 17 have no HEVC encoder.
    static var hevcEncodeAvailable: Bool {
        AVOutputSettingsAssistant.availableOutputSettingsPresets().contains(.hevc1920x1080)
    }

    struct SourceFacts {
        var width = 0
        var height = 0
        var codec = "?"
        var hdr = false
    }

    static func sourceFacts(of asset: AVAsset) async -> SourceFacts {
        var facts = SourceFacts()
        guard let track = try? await asset.loadTracks(withMediaType: .video).first else { return facts }
        if let (natural, transform) = try? await track.load(.naturalSize, .preferredTransform) {
            let display = VideoCompressionPolicy.displaySize(naturalSize: natural, preferredTransform: transform)
            facts.width = Int(display.width)
            facts.height = Int(display.height)
        }
        if let descs = try? await track.load(.formatDescriptions), let first = descs.first {
            facts.codec = VideoPrepareReport.fourCC(CMFormatDescriptionGetMediaSubType(first))
        }
        if let characteristics = try? await track.load(.mediaCharacteristics) {
            facts.hdr = characteristics.contains(.containsHDRVideo)
        }
        return facts
    }

    /// Encode `asset` into `outputURL` (mp4). `progress` is called from a
    /// background queue with 0...1. Throws `TranscodeError`; on any throw the
    /// partial output has been removed.
    static func transcode(asset: AVAsset,
                          to outputURL: URL,
                          settings: VideoCompressionSettings,
                          progress: @escaping (Double) -> Void) async throws -> Output {
        try? FileManager.default.removeItem(at: outputURL)
        do {
            return try await run(asset: asset, outputURL: outputURL, settings: settings, progress: progress)
        } catch {
            try? FileManager.default.removeItem(at: outputURL)
            if let e = error as? TranscodeError { throw e }
            if error is CancellationError { throw TranscodeError(failure: .cancelled, underlying: error) }
            let ns = error as NSError
            throw TranscodeError(failure: .readerFailed(domain: ns.domain, code: ns.code), underlying: error)
        }
    }

    // swiftlint:disable:next function_body_length
    private static func run(asset: AVAsset,
                            outputURL: URL,
                            settings: VideoCompressionSettings,
                            progress: @escaping (Double) -> Void) async throws -> Output {
        guard let videoTrack = try await asset.loadTracks(withMediaType: .video).first else {
            throw TranscodeError(failure: .noVideoTrack, underlying: nil)
        }
        let (naturalSize, transform, nominalRate, trackRange) =
            try await videoTrack.load(.naturalSize, .preferredTransform, .nominalFrameRate, .timeRange)
        let audioTrack = try await asset.loadTracks(withMediaType: .audio).first

        let display = VideoCompressionPolicy.displaySize(naturalSize: naturalSize, preferredTransform: transform)
        let render = VideoCompressionPolicy.scaledSize(display, maxLongSide: settings.maxLongSide)
        guard render.width >= 2, render.height >= 2 else {
            throw TranscodeError(failure: .cannotConfigure("zero-size video"), underlying: nil)
        }
        let fps = VideoCompressionPolicy.outputFrameRate(sourceFrameRate: Double(nominalRate),
                                                          cap: settings.maxFrameRate)
        let endTime = trackRange.end
        let totalSeconds = max(CMTimeGetSeconds(endTime), 0.001)

        // ── Composition: upright, scaled, capped, SDR ──────────────────────
        // The preferred transform can carry a translation that is only right for
        // the natural size; re-anchor the transformed rect at the origin, THEN
        // scale, so the picture lands exactly inside `render`.
        let transformedRect = CGRect(origin: .zero, size: naturalSize).applying(transform)
        let anchored = transform.concatenating(
            CGAffineTransform(translationX: -transformedRect.minX, y: -transformedRect.minY))
        let scale = CGAffineTransform(scaleX: render.width / max(display.width, 1),
                                      y: render.height / max(display.height, 1))
        let layer = AVMutableVideoCompositionLayerInstruction(assetTrack: videoTrack)
        layer.setTransform(anchored.concatenating(scale), at: .zero)
        let instruction = AVMutableVideoCompositionInstruction()
        instruction.timeRange = CMTimeRange(start: .zero, end: endTime)
        instruction.layerInstructions = [layer]
        let composition = AVMutableVideoComposition()
        composition.renderSize = render
        composition.frameDuration = CMTime(value: 1, timescale: CMTimeScale(fps))
        composition.instructions = [instruction]
        // HDR (HLG / PQ / Dolby Vision, 10-bit) is tone-mapped to Rec. 709 SDR
        // by the composition itself when these are set. An SDR source is
        // unaffected.
        composition.colorPrimaries = AVVideoColorPrimaries_ITU_R_709_2
        composition.colorTransferFunction = AVVideoTransferFunction_ITU_R_709_2
        composition.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_709_2

        // ── Reader ─────────────────────────────────────────────────────────
        let reader = try AVAssetReader(asset: asset)
        reader.timeRange = CMTimeRange(start: .zero, end: endTime)
        let videoOut = AVAssetReaderVideoCompositionOutput(
            videoTracks: [videoTrack],
            videoSettings: [kCVPixelBufferPixelFormatTypeKey as String:
                                kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange])
        videoOut.videoComposition = composition
        videoOut.alwaysCopiesSampleData = false
        guard reader.canAdd(videoOut) else {
            throw TranscodeError(failure: .cannotConfigure("reader video output"), underlying: nil)
        }
        reader.add(videoOut)

        var audioOut: AVAssetReaderTrackOutput?
        var audioSettings: [String: Any]?
        if let audioTrack {
            let descs = (try? await audioTrack.load(.formatDescriptions)) ?? []
            let asbd = descs.first.flatMap { CMAudioFormatDescriptionGetStreamBasicDescription($0)?.pointee }
            let sourceRate = asbd?.mSampleRate ?? 44_100
            let rate = (sourceRate >= 8_000 && sourceRate <= 48_000) ? sourceRate : 44_100
            let channels = min(max(Int(asbd?.mChannelsPerFrame ?? 2), 1), 2)
            var layout = AudioChannelLayout()
            layout.mChannelLayoutTag = channels == 1 ? kAudioChannelLayoutTag_Mono : kAudioChannelLayoutTag_Stereo
            let layoutData = Data(bytes: &layout, count: MemoryLayout<AudioChannelLayout>.size)
            let pcm: [String: Any] = [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVSampleRateKey: rate,
                AVNumberOfChannelsKey: channels,
                AVChannelLayoutKey: layoutData,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsNonInterleaved: false,
            ]
            let out = AVAssetReaderTrackOutput(track: audioTrack, outputSettings: pcm)
            out.alwaysCopiesSampleData = false
            if reader.canAdd(out) {
                reader.add(out)
                audioOut = out
                let bitrate = channels == 1 ? min(settings.audioBitsPerSecond, 64_000) : settings.audioBitsPerSecond
                audioSettings = [
                    AVFormatIDKey: kAudioFormatMPEG4AAC,
                    AVSampleRateKey: rate,
                    AVNumberOfChannelsKey: channels,
                    AVChannelLayoutKey: layoutData,
                    AVEncoderBitRateKey: bitrate,
                ]
            } else {
                // Dropping the soundtrack silently would send a different video.
                throw TranscodeError(failure: .cannotConfigure("reader audio output"), underlying: nil)
            }
        }

        // ── Writer ─────────────────────────────────────────────────────────
        let writer = try AVAssetWriter(outputURL: outputURL, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true

        let withCeiling = videoOutputSettings(settings: settings, renderSize: render, frameRate: fps, rateCeiling: true)
        let averageOnly = videoOutputSettings(settings: settings, renderSize: render, frameRate: fps, rateCeiling: false)
        let chosenVideoSettings: [String: Any]
        if writer.canApply(outputSettings: withCeiling, forMediaType: .video) {
            chosenVideoSettings = withCeiling
        } else if writer.canApply(outputSettings: averageOnly, forMediaType: .video) {
            // The HEVC encoder in the simulator refuses the ceiling; phones and Macs measured accept it.
            chosenVideoSettings = averageOnly
        } else {
            throw TranscodeError(failure: .cannotConfigure("video settings \(settings.codec.rawValue)"), underlying: nil)
        }
        let videoIn = AVAssetWriterInput(mediaType: .video, outputSettings: chosenVideoSettings)
        videoIn.expectsMediaDataInRealTime = false
        guard writer.canAdd(videoIn) else {
            throw TranscodeError(failure: .cannotConfigure("writer video input"), underlying: nil)
        }
        writer.add(videoIn)

        var audioIn: AVAssetWriterInput?
        if audioOut != nil, var aSettings = audioSettings {
            if !writer.canApply(outputSettings: aSettings, forMediaType: .audio) {
                aSettings.removeValue(forKey: AVEncoderBitRateKey)
            }
            guard writer.canApply(outputSettings: aSettings, forMediaType: .audio) else {
                throw TranscodeError(failure: .cannotConfigure("audio settings"), underlying: nil)
            }
            let input = AVAssetWriterInput(mediaType: .audio, outputSettings: aSettings)
            input.expectsMediaDataInRealTime = false
            guard writer.canAdd(input) else {
                throw TranscodeError(failure: .cannotConfigure("writer audio input"), underlying: nil)
            }
            writer.add(input)
            audioIn = input
        }

        // ── Run ────────────────────────────────────────────────────────────
        guard reader.startReading() else {
            throw failure(reader: reader, writer: writer, preferReader: true)
        }
        guard writer.startWriting() else {
            reader.cancelReading()
            throw failure(reader: reader, writer: writer, preferReader: false)
        }
        writer.startSession(atSourceTime: .zero)

        // `stop` halts both feeds on ANY failure; `cancelled` records only that
        // the caller cancelled, so a writer failure is not reported as a cancel.
        let stop = StopFlag()
        let cancelled = StopFlag()
        let finalAudioOut = audioOut
        let finalAudioIn = audioIn
        func driveVideo() async -> Bool {
            await drive(output: videoOut, input: videoIn, reader: reader, writer: writer,
                        queue: DispatchQueue(label: "owlka.transcode.video"), stop: stop) { buffer in
                let t = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(buffer))
                if t.isFinite { progress(min(max(t / totalSeconds, 0), 1)) }
            }
        }
        func driveAudio() async -> Bool {
            guard let out = finalAudioOut, let input = finalAudioIn else { return true }
            return await drive(output: out, input: input, reader: reader, writer: writer,
                               queue: DispatchQueue(label: "owlka.transcode.audio"), stop: stop) { _ in }
        }
        let ok: Bool = await withTaskCancellationHandler {
            async let videoDone = driveVideo()
            async let audioDone = driveAudio()
            let (v, a) = await (videoDone, audioDone)
            return v && a
        } onCancel: {
            cancelled.set()
            stop.set()
        }

        if cancelled.isSet || Task.isCancelled {
            reader.cancelReading()
            writer.cancelWriting()
            throw TranscodeError(failure: .cancelled, underlying: CancellationError())
        }
        if reader.status == .failed {
            writer.cancelWriting()
            throw failure(reader: reader, writer: writer, preferReader: true)
        }
        if !ok || writer.status == .failed {
            reader.cancelReading()
            if writer.status != .failed { writer.cancelWriting() }
            throw failure(reader: reader, writer: writer, preferReader: false)
        }
        await finishWritingOnce(writer)
        guard writer.status == .completed else {
            throw failure(reader: reader, writer: writer, preferReader: false)
        }
        let bytes = ((try? FileManager.default.attributesOfItem(atPath: outputURL.path))?[.size] as? Int) ?? 0
        progress(1)
        return Output(bytes: bytes, renderSize: render, frameRate: fps, hadAudio: audioIn != nil)
    }

    /// The writer's video settings, PURE so a test can pin exactly what the
    /// encoder is asked for: the codec, the scaled size, the average bitrate,
    /// keyframes every two seconds, and Rec. 709 SDR colour.
    ///
    /// `rateCeiling` adds a VideoToolbox data-rate limit of 1.5x the average over any one second, so a
    /// busy stretch cannot spend far more than the average. Measured on this Mac's hardware encoder (the
    /// same family as a phone's): HEVC lands at 1.50-1.52 Mbit/s on a 1080p source at 20 Mbit/s. The
    /// SIMULATOR's encoder ignores both numbers, which is why the simulator tests check size and shape,
    /// not bitrate.
    static func videoOutputSettings(settings: VideoCompressionSettings,
                                    renderSize: CGSize,
                                    frameRate fps: Int,
                                    rateCeiling: Bool) -> [String: Any] {
        var compression: [String: Any] = [
            AVVideoAverageBitRateKey: settings.videoBitsPerSecond,
            AVVideoExpectedSourceFrameRateKey: fps,
            AVVideoMaxKeyFrameIntervalKey: fps * 2,
        ]
        switch settings.codec {
        case .h264:
            compression[AVVideoProfileLevelKey] = AVVideoProfileLevelH264HighAutoLevel
            compression[AVVideoH264EntropyModeKey] = AVVideoH264EntropyModeCABAC
        case .hevc:
            compression[AVVideoProfileLevelKey] = kVTProfileLevel_HEVC_Main_AutoLevel as String
        }
        if rateCeiling {
            compression[kVTCompressionPropertyKey_DataRateLimits as String] =
                [settings.videoBitsPerSecond * 3 / 2 / 8, 1] as [Int]
        }
        return [
            AVVideoCodecKey: settings.codec == .hevc ? AVVideoCodecType.hevc : AVVideoCodecType.h264,
            AVVideoWidthKey: Int(renderSize.width),
            AVVideoHeightKey: Int(renderSize.height),
            AVVideoCompressionPropertiesKey: compression,
            AVVideoColorPropertiesKey: [
                AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
                AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
            ],
        ]
    }

    private static func failure(reader: AVAssetReader, writer: AVAssetWriter, preferReader: Bool) -> TranscodeError {
        let readerErr = reader.error as NSError?
        let writerErr = writer.error as NSError?
        if preferReader, let e = readerErr {
            return TranscodeError(failure: .readerFailed(domain: e.domain, code: e.code), underlying: e)
        }
        if let e = writerErr {
            return TranscodeError(failure: .writerFailed(domain: e.domain, code: e.code), underlying: e)
        }
        if let e = readerErr {
            return TranscodeError(failure: .readerFailed(domain: e.domain, code: e.code), underlying: e)
        }
        return TranscodeError(failure: .writerFailed(domain: "owlka.transcode", code: 4), underlying: nil)
    }

    /// `await writer.finishWriting()` without its async bridge (the second change from the reference app's copy). On macOS
    /// 26 the generated async version resumed its continuation twice and crashed `swift test` (signal 11, in
    /// `UnsafeContinuation.resume`, from AVFoundation's KVO completion). The completion-handler form, resumed at most once,
    /// does the same thing on every platform.
    static func finishWritingOnce(_ writer: AVAssetWriter) async {
        let once = StopFlag()
        let lock = NSLock()
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            writer.finishWriting {
                lock.lock(); defer { lock.unlock() }
                guard !once.isSet else { return }
                once.set()
                c.resume()
            }
        }
    }

    /// Thread-safe one-way flag: set once by cancellation or a failure.
    final class StopFlag: @unchecked Sendable {
        private let lock = NSLock()
        private var value = false
        func set() { lock.lock(); value = true; lock.unlock() }
        var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
    }

    /// Feed one reader output into one writer input until the output runs dry.
    /// Returns true when it ran to the end, false on any failure or stop.
    ///
    /// A WATCHDOG ON THE SAME QUEUE. When a writer fails (the classic case: the
    /// app is backgrounded and the hardware encoder is taken away) its input
    /// stops being ready and `requestMediaDataWhenReady` may never call back
    /// again. Without the 0.25 s check below the encode would wait for ever and
    /// the video would never be staged at all.
    private static func drive(output: AVAssetReaderOutput,
                              input: AVAssetWriterInput,
                              reader: AVAssetReader,
                              writer: AVAssetWriter,
                              queue: DispatchQueue,
                              stop: StopFlag,
                              onSample: @escaping (CMSampleBuffer) -> Void) async -> Bool {
        await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
            var finished = false   // touched only on `queue`
            let timer = DispatchSource.makeTimerSource(queue: queue)
            func finish(_ result: Bool) {
                guard !finished else { return }
                finished = true
                timer.cancel()
                continuation.resume(returning: result)
            }
            timer.schedule(deadline: .now() + 0.25, repeating: 0.25)
            timer.setEventHandler {
                // `stop` is set only on a failure or a cancel, so ending this
                // feed when it is set is always right.
                if stop.isSet || writer.status == .failed || writer.status == .cancelled
                    || reader.status == .failed || reader.status == .cancelled {
                    stop.set()
                    finish(false)
                }
            }
            timer.resume()
            input.requestMediaDataWhenReady(on: queue) {
                guard !finished else { return }
                while input.isReadyForMoreMediaData {
                    if stop.isSet { finish(false); return }
                    guard let buffer = output.copyNextSampleBuffer() else {
                        if reader.status == .failed { stop.set(); finish(false); return }
                        input.markAsFinished()
                        finish(true)
                        return
                    }
                    guard input.append(buffer) else { stop.set(); finish(false); return }
                    onSample(buffer)
                }
            }
        }
    }
}

// MARK: - Progress, read by the main actor while the encode runs

/// The latest 0...1 fraction from the encoder's queue, read by the on-screen
/// "Compressing video… NN%" poller.
final class TranscodeProgressBox: @unchecked Sendable {
    private let lock = NSLock()
    private var fraction: Double = 0
    func set(_ value: Double) { lock.lock(); fraction = value; lock.unlock() }
    var value: Double { lock.lock(); defer { lock.unlock() }; return fraction }
}
