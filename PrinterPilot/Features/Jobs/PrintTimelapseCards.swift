import SwiftUI
import AVKit

// TWO CARDS ON A PAST PRINT'S PAGE: the TIMELAPSE, playable here, and WHAT IT WAS MADE WITH (grams per colour, layer height, temperatures).
//
// Both are read-only and ask the hub, which reads the printer's own timelapse folder and the G-code it kept. Neither sends a command
// to any printer. A card whose answer is "there is none" says why in the hub's words and how to turn it on; it is never blank.

/// Asks the hub about one print's timelapse, keeps asking while the hub is still getting it, then fetches the video.
@MainActor
final class PrintTimelapseModel: ObservableObject {
    @Published private(set) var answer: PrintTimelapse?
    @Published private(set) var videoURL: URL?
    /// Made ONCE, when the video arrives, so a redraw never builds another player.
    @Published private(set) var player: AVPlayer?
    /// The first frame, shown with a play button until the customer taps it (a dark box says nothing).
    @Published private(set) var poster: UIImage?
    @Published var playing = false
    @Published private(set) var aspect: CGFloat = 16.0 / 9.0
    @Published private(set) var fetching = false
    /// Why the answer could not be had or the video could not be fetched, in words.
    @Published private(set) var problem: String?

    let printId: String
    private let hub: HubAPI?
    /// Seconds between asks while the hub says `building`. A parameter so a test does not wait.
    var pollSeconds: UInt64 = 3
    private static let maxPolls = 200

    init(printId: String, hub: HubAPI?) { self.printId = printId; self.hub = hub }

    var shown: PrintTimelapseLogic.Shown {
        if let problem, videoURL == nil, answer?.state == .ready { return .failed(problem) }
        if let problem, answer == nil { return .none(why: problem, howTo: nil) }
        return PrintTimelapseLogic.shown(answer, hubReached: hub != nil)
    }

    func run(retry: Bool = false) async {
        guard let hub else { return }
        var firstAsk = retry
        for _ in 0..<Self.maxPolls where !Task.isCancelled {
            do {
                answer = try await hub.printTimelapse(printId: printId, retry: firstAsk)
                problem = nil
            } catch HubError.notFound {
                problem = "Your hub can't make timelapses yet. Update PrinterPilot on your Mac."
                return
            } catch {
                if HubError.isCancellation(error) { return }
                problem = HubStore.describe(error)
                return
            }
            firstAsk = false
            if answer?.state == .ready { await fetchVideo(hub); return }
            guard PrintTimelapseLogic.shouldPoll(answer) else { return }
            try? await Task.sleep(nanoseconds: pollSeconds * 1_000_000_000)
        }
    }

    private func fetchVideo(_ hub: HubAPI) async {
        guard videoURL == nil, !fetching else { return }
        fetching = true; defer { fetching = false }
        do {
            let url = try await hub.downloadPrintTimelapse(printId: printId)
            if let size = try? await AVURLAsset(url: url).loadTracks(withMediaType: .video).first?.load(.naturalSize),
               size.width > 0, size.height > 0 {
                aspect = size.width / size.height
            }
            videoURL = url
            player = AVPlayer(url: url)
            poster = await Self.firstFrame(of: url)
            problem = nil
        } catch {
            if HubError.isCancellation(error) { return }
            problem = HubStore.describe(error)
        }
    }

    /// The video's first frame, or nil (the player then just shows its own first frame).
    static func firstFrame(of url: URL) async -> UIImage? {
        let gen = AVAssetImageGenerator(asset: AVURLAsset(url: url))
        gen.appliesPreferredTrackTransform = true
        gen.maximumSize = CGSize(width: 1280, height: 1280)
        guard let img = try? await gen.image(at: .zero).image else { return nil }
        return UIImage(cgImage: img)
    }

    func play() { playing = true; player?.play() }

    func retry() async { player?.pause(); player = nil; poster = nil; playing = false; videoURL = nil; problem = nil; answer = nil; await run(retry: true) }
}

struct PrintTimelapseCard: View {
    @StateObject private var model: PrintTimelapseModel

    init(printId: String, hub: HubAPI?) { _model = StateObject(wrappedValue: PrintTimelapseModel(printId: printId, hub: hub)) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Timelapse")
            Card(padding: model.videoURL == nil ? 14 : 0) { content }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("jobTimelapse")
        }
        .task { await model.run() }
    }

    @ViewBuilder private var content: some View {
        if let url = model.videoURL {
            VStack(alignment: .leading, spacing: 0) {
                ZStack {
                    if model.playing {
                        VideoPlayer(player: model.player)
                            .accessibilityIdentifier("jobTimelapsePlayer")
                    } else {
                        // THE FIRST FRAME AS THE POSTER, with a play button: tapping starts the video in place.
                        Button { model.play() } label: {
                            ZStack {
                                if let poster = model.poster {
                                    Image(uiImage: poster).resizable().scaledToFill()
                                } else { Color.black }
                                Circle().fill(.black.opacity(0.55)).frame(width: 72, height: 72)
                                    .overlay(Image(systemName: "play.fill").font(.system(size: 30)).foregroundStyle(.white).offset(x: 2))
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Play the timelapse")
                        .accessibilityIdentifier("jobTimelapsePlay")
                    }
                }
                .aspectRatio(model.aspect, contentMode: .fit)
                .clipped()
                .onDisappear { model.player?.pause() }
                VStack(alignment: .leading, spacing: 8) {
                    if let note = model.answer?.note {
                        Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("jobTimelapseNote")
                    }
                    HStack {
                        if let len = PrintTimelapseLogic.lengthText(seconds: model.answer?.seconds, bytes: model.answer?.bytes) {
                            Text(len).font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        Spacer()
                        ShareLink(item: url) { Label("Share or save", systemImage: "square.and.arrow.up") }
                            .ppSmall()
                            .accessibilityIdentifier("jobTimelapseShare")
                    }
                }
                .padding(14)
            }
        } else {
            switch model.shown {
            case .working(let s):
                HStack(spacing: 10) { ProgressView().tint(Theme.mark); words(s) }
                    .accessibilityIdentifier("jobTimelapseWorking")
            case .fetch:
                HStack(spacing: 10) { ProgressView().tint(Theme.mark); words("Loading the video.") }
                    .accessibilityIdentifier("jobTimelapseWorking")
            case .none(let why, let howTo):
                VStack(alignment: .leading, spacing: 8) {
                    words(why).accessibilityIdentifier("jobTimelapseNone")
                    if let howTo {
                        Text("To get one next time").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        words(howTo).accessibilityIdentifier("jobTimelapseHowTo")
                    }
                }
            case .failed(let s):
                VStack(alignment: .leading, spacing: 8) {
                    words(s).accessibilityIdentifier("jobTimelapseProblem")
                    Button("Try again") { Task { await model.retry() } }.ppSmall()
                        .accessibilityIdentifier("jobTimelapseRetry")
                }
            }
        }
    }

    private func words(_ s: String) -> some View {
        Text(s).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
    }
}

/// What the print was made with, from the G-code the hub kept.
@MainActor
final class PrintFactsModel: ObservableObject {
    @Published private(set) var facts: PrintFacts?
    private let printId: String
    private let hub: HubAPI?
    init(printId: String, hub: HubAPI?) { self.printId = printId; self.hub = hub }

    func load() async {
        guard let hub else { return }
        facts = try? await hub.printFacts(printId: printId)       // a hub without the route, or a dropped connection, draws nothing
    }
}

struct PrintFactsCard: View {
    @StateObject private var model: PrintFactsModel

    init(printId: String, hub: HubAPI?) { _model = StateObject(wrappedValue: PrintFactsModel(printId: printId, hub: hub)) }

    var body: some View {
        // A VStack, not a Group: a modifier on a Group that draws nothing is never attached, so `.task` never ran and the card
        // never loaded (seen in the simulator).
        VStack(spacing: 0) {
            // WHEN THE HUB CANNOT SAY, THE CARD IS NOT DRAWN: the Files card under it already says the file is not
            // there, and two cards saying that once each is the same sentence twice.
            if let f = model.facts, f.available {
                VStack(alignment: .leading, spacing: 8) {
                    SectionLabel("What it was made with")
                    Card(padding: 14) {
                        VStack(alignment: .leading, spacing: 11) {
                            rows(f)
                        }
                    }
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("jobFacts")
                }
            }
        }
        .task { await model.load() }
    }

    @ViewBuilder private func rows(_ f: PrintFacts) -> some View {
        ForEach(f.filaments, id: \.slot) { fil in
            HStack(spacing: 10) {
                ColourDot(hex: fil.colour, size: 16)
                Text(["Slot \(fil.slot)", fil.type].compactMap { $0 }.joined(separator: " · "))
                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
                Text(PrintTimelapseLogic.gramsText(fil.grams)).font(.ppBodyMedium).foregroundStyle(Theme.text)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("jobFilament-\(fil.slot)")
        }
        if f.filaments.count > 1, let total = f.totalGrams {
            HStack {
                Text("Total").font(.ppCaption).foregroundStyle(Theme.muted)
                Spacer()
                Text(PrintTimelapseLogic.gramsText(total)).font(.ppBodyMedium).foregroundStyle(Theme.text)
            }
            .accessibilityIdentifier("jobFilamentTotal")
        }
        ForEach(Array(PrintTimelapseLogic.factLines(f).enumerated()), id: \.offset) { _, line in
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(line.label).font(.ppCaption).foregroundStyle(Theme.muted)
                Spacer(minLength: 8)
                Text(line.value).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
            }
        }
        Text("Settings the print was sliced with, read from its file.").font(.ppCaption).foregroundStyle(Theme.muted)
    }
}
