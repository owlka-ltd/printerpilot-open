import SwiftUI

/// THE LEADING PICTURE OF A PRINTER'S ROW. the Printers screen showed three printing jobs, each with a stock photo of the PRINTER
///
/// While a printer is printing or paused, the thing he wants to see is what it is MAKING, so the file's picture takes the
/// slot and the machine shrinks to a badge in the corner (it is already named in the title, but the badge keeps the three
/// printers tellable at a glance). An idle printer has no file, so the machine's own photo is the right picture and stays.
struct PrinterSlot: View {
    let printer: Printer
    var width: CGFloat = 60
    var height: CGFloat = 45
    /// Tests only: answers instead of the app's hub.
    var fetch: ((String) async throws -> HubPicture)? = nil

    /// Pure, so a test can pin it: the file leads exactly when there is a file being made.
    static func filePictureLeads(state: PrinterState, hasJob: Bool) -> Bool { hasJob && state.isActiveJob }

    var body: some View {
        if Self.filePictureLeads(state: printer.state, hasJob: printer.job != nil) {
            FilePicture(request: .currentJob(printerId: printer.id, file: printer.job?.file, startedAt: printer.job?.startedAt),
                        width: width, height: height, corner: 8, fetch: fetch)
                .overlay(alignment: .bottomTrailing) {
                    PrinterThumb(printer: printer)
                        .frame(width: width * 0.42, height: height * 0.42)
                        .padding(2)
                        .background(RoundedRectangle(cornerRadius: 5, style: .continuous).fill(Theme.surface))
                        .offset(x: 4, y: 4)
                }
                .padding(.trailing, 4).padding(.bottom, 4)
                .accessibilityIdentifier("printerSlotFile-\(printer.id)")
        } else {
            PrinterThumb(printer: printer).frame(width: width, height: height)
                .accessibilityIdentifier("printerSlotMachine-\(printer.id)")
        }
    }
}

/// THE PRINTERS SCREEN'S CARD FOR A RUNNING PRINT. The printer's picture leads on the left, the model being printed
/// sits under it, and the live camera is at the right, so there is no separate cameras section. The progress bar can be dragged to
/// see the print across its development. The render must be big enough to READ (cards may be tall; a customer has a handful of printers, not
/// hundreds), tapping the render opens the model in Make, and the flags are NOT listed on the card: an "Issues (N)" button
/// opens them in a sheet, while the ticks stay on the timeline.
///
///     ┌──────────────────────────────────────┐
///     │ SV08 Max                  ● Printing │   name, compact state chip
///     │ ┌────────┐ ┌───────────────────────┐ │
///     │ │printer │ │  camera (latest frame) │ │   hero LEFT, camera RIGHT
///     │ └────────┘ └───────────────────────┘ │
///     │ ┌────────┐  Wyverns                   │
///     │ │ model  │  Layer 99/109  ETA 11:38   │   render UNDER the hero
///     │ │ render │  [Issues (3)]              │
///     │ └────────┘                            │
///     │ |──|─|────────|──────────────────●   │   flagged, draggable timeline
///     └──────────────────────────────────────┘
///
/// THE CAMERA ON THE LIST IS A STILL, NOT A STREAM. Three live streams on a phone held open while a list is on screen cost
/// battery and data for pictures nobody is studying, so the slot shows the hub's latest snapshot, asked again every few
/// seconds (`CardCamera.refreshSeconds`), and only while the Printers tab is the one showing. The live stream is one tap
/// away: the camera opens the full-screen camera, which is the Cameras screen this card replaced -- live, First problem,
/// Jump to layer and the flags list are all still there. The snapshot goes through the hub's own snapshot route, which on a
/// Snapmaker U1 opens the camera monitor itself (`camera.start_monitor`), so the U1 needs nothing special here.
///
/// PICTURE SOURCES NEVER FLIP. The hero is always the printer, the render is always the model (`FilePicture.currentJob`, the
/// one picture rule), and the camera slot is always the camera. The camera slot shows a RECORDED frame only while a finger is
/// on the timeline (or after a flag was picked in Issues), and goes back to now when it lets go.
struct OnTrackCard: View {
    let printer: Printer
    /// False while another tab is showing: the camera stops asking and the timeline stops refreshing.
    var isActive = true
    /// The render was tapped: Make opens what the print was made from, or the G-code the hub kept (`PrintRenderTarget`).
    /// There is no "no model" alert any more; every tap lands somewhere useful.
    var onOpenPrint: (PrintRenderRequest) -> Void = { _ in }
    /// Tests only: answers instead of the app's hub (pictures, recordings, the Library).
    var hubOverride: HubAPI? = nil
    var fetch: ((String) async throws -> HubPicture)? = nil
    /// "Next up: Christmas tree": the job this printer is offered after this one, from the queue forecast. nil = nothing next.
    var nextUp: String? = nil

    @EnvironmentObject private var app: AppModel
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var loader: PlaybackLoader?
    @State private var fullScreen: Printer.Camera?
    @State private var fullScreenAtProblem = false
    @State private var showIssues = false
    /// Set by the Printers screen (review B5). When present, the camera and Issues open from THAT screen rather than from this
    /// card, so they stay open when the print pauses, fails or ends and this card is replaced by another.
    @Environment(\.cardPresenter) private var presenter

    /// The sizes, pulled out so a test can read them: the render must be big enough to read on a phone.
    enum Size {
        static let column: CGFloat = 148
        static let heroHeight: CGFloat = 104
        static let renderHeight: CGFloat = 148
        static let cameraHeight: CGFloat = 104
    }

    private var hub: HubAPI? { hubOverride ?? app.hub }
    private var camera: Printer.Camera? { printer.cameras.first }
    private var bigText: Bool { dynamicTypeSize > .large }

    var body: some View {
        Group {
            if let loader {
                ObservingLoader(loader: loader) { card($0) }
            } else {
                card(nil)
            }
        }
        // One timeline per print. Re-asked when the print changes, when the tab comes back, and when the printer's alerts
        // change (a new problem is a new flag).
        .task(id: "\(isActive)|\(printer.job?.file ?? "")|\(printer.alerts.count)") { await startTimeline() }
        .onDisappear { loader?.stop() }
        .fullScreenCover(item: $fullScreen) { cam in
            CameraFullScreenView(printer: printer, camera: cam, openAtProblem: fullScreenAtProblem)
        }
    }

    private func startTimeline() async {
        guard isActive, camera != nil, printer.job != nil, let hub else { loader?.stop(); return }
        let l = PlaybackLoader(hub: hub, hubProvider: { [weak app, hubOverride] in hubOverride ?? app?.hub }, printerId: printer.id,
                               maxFrames: CardTimeline.maxFrames)
        loader?.stop()
        loader = l
        await l.load()
    }

    @ViewBuilder private func card(_ l: PlaybackLoader?) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 12) {
                header
                NextUpLine(printerId: printer.id, text: nextUp)
                if bigText {
                    // Large text: the same three pictures, stacked, so no word is squeezed into a 30 pt column.
                    VStack(alignment: .leading, spacing: 10) {
                        hero
                        cameraSlot(l)
                        render
                        details(l)
                    }
                } else {
                    HStack(alignment: .top, spacing: 10) {
                        VStack(spacing: 10) { hero; render }
                            .frame(width: Size.column)
                        VStack(alignment: .leading, spacing: 10) {
                            cameraSlot(l)
                            details(l)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                timeline(l)
            }
        }
        .accessibilityElement(children: .contain)
        .sheet(isPresented: $showIssues) {
            if let l { IssuesSheet(loader: l, printerName: printer.name, onOpenCameraAtProblem: openCameraAtProblem) }
        }
    }

    /// The name opens the printer's page, as the whole card used to.
    private var header: some View {
        NavigationLink(value: printer.id) {
            HStack(spacing: 8) {
                Text(printer.name).font(.pp(.bold, 17, relativeTo: .title3)).foregroundStyle(Theme.text)
                    .lineLimit(bigText ? nil : 1)
                Spacer(minLength: 8)
                CompactStateChip(state: printer.state)
                LineIcon(name: .chevron, size: 13, stroke: 2, color: Theme.muted)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("printerCard-\(printer.id)")
        .uiProbe("cardHeader-\(printer.id)")
    }

    /// THE PRINTER is the hero: always its own photo (or our drawing of it), never the camera and never the model.
    private var hero: some View {
        NavigationLink(value: printer.id) {
            PrinterThumb(printer: printer, lineWidth: 2.6)
                .frame(maxWidth: bigText ? 220 : Size.column, minHeight: Size.heroHeight, maxHeight: Size.heroHeight)
                .frame(maxWidth: .infinity, alignment: bigText ? .leading : .center)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(printer.name). Open this printer")
        .uiProbe("cardHero-\(printer.id)")
    }

    /// THE MODEL, under the hero. Tapping it opens the "This print" sheet over this tab: the model the print was made from, or else the G-code the hub
    /// kept of it. It never answers "no model to open".
    private var render: some View {
        Button { openPrint() } label: {
            // `opens: false`: this picture is inside the button that opens the print's own render screen ("This print", with
            // the 3D model and the layers), which is the better door. A second, picture-only viewer on top would replace it.
            FilePicture(request: .currentJob(printerId: printer.id, file: printer.job?.file, startedAt: printer.job?.startedAt, large: true),
                        width: bigText ? 220 : Size.column, height: Size.renderHeight, corner: 12, fetch: fetch, opens: false)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Model being printed. See this print")
        .accessibilityIdentifier("cardRender-\(printer.id)")
        .uiProbe("cardRender-\(printer.id)")
    }

    private func openPrint() {
        guard let job = printer.job else { return }
        onOpenPrint(PrintRenderRequest(printerId: printer.id, file: job.file))
    }

    /// The camera, RIGHT of everything. A still refreshed every few seconds; the live stream is a tap away.
    @ViewBuilder private func cameraSlot(_ l: PlaybackLoader?) -> some View {
        if let camera {
            Button { openCamera(camera, atProblem: false) } label: {
                CardCamera(camera: camera, isActive: isActive, recorded: l.flatMap { CardTimeline.recordedFrame($0) })
                    .frame(height: Size.cameraHeight)
                    .frame(maxWidth: .infinity)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .contentShape(RoundedRectangle(cornerRadius: 12, style: .continuous))   // tap area = the visible tile (the still overflows it)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Camera. Open the live camera")
            .accessibilityIdentifier("cardCamera-\(printer.id)")
            .uiProbe("cardCamera-\(printer.id)")
        } else {
            // NO EMPTY BOX. Say why there is no picture, once, in words.
            Text("No camera on this printer, so there is no live picture or recording.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
                .uiProbe("cardNoCamera-\(printer.id)")
        }
    }

    @ViewBuilder private func details(_ l: PlaybackLoader?) -> some View {
        if let job = printer.job {
            VStack(alignment: .leading, spacing: 6) {
                let name = PrintName.of(job)
                PrintTitleLines(title: name.title, detail: name.detail, font: .ppBodyMedium, colour: Theme.text)
                if let layer = Format.layer(job) {
                    Text(layer.replacingOccurrences(of: " / ", with: "/")).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                }
                if EtaInfo.resolve(job: job) != nil {
                    // "ETA" says what the time is; the confidence chip only appears when it is a warning.
                    let slot = EtaInfo.etaSlot(job: job)
                    HStack(spacing: 6) {
                        Text(slot.map { $0.labelled ? "ETA \($0.words)" : $0.words } ?? "")
                            .font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                        let c = EtaInfo.confidence(job.etaConfidence?.value)
                        if c == .low, let word = EtaInfo.confidenceWord(c) { Pill(text: word, color: EtaInfo.color(c)) }
                    }
                }
                if let note = job.etaNote {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("etaNote-\(printer.id)")
                }
                if let l, CardTimeline.showsTimeline(l), let model = l.model, !model.flags.isEmpty {
                    issuesButton(model)
                }
                // CONTROLS, UNDER ISSUES: the page "Printing >" opens needs a more prominent way in, so it has a button here. It opens
                // that same page.
                if CardControlsButton.shows(for: printer) { CardControlsButton(printer: printer) }
            }
        }
    }

    private func issuesButton(_ model: PlaybackModel) -> some View {
        let n = CardTimeline.issueCount(model.flags)
        return Button { openIssues() } label: {
            HStack(spacing: 6) {
                LineIcon(name: .flag, size: 14, stroke: 1.9, color: n > 0 ? Theme.danger : Theme.muted)
                Text(CardTimeline.issuesLabel(model.flags)).font(.ppCaptionSemi)
            }
            .foregroundStyle(n > 0 ? Theme.danger : Theme.text)
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(Capsule().fill(Theme.chartSurface))
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("cardIssues-\(printer.id)")
        .uiProbe("cardIssues-\(printer.id)")
    }

    private func openCamera(_ cam: Printer.Camera, atProblem: Bool) {
        if let presenter { presenter(CardPresentation(printer: printer, what: .camera(cam, atProblem: atProblem))); return }
        fullScreenAtProblem = atProblem
        fullScreen = cam
    }

    private func openIssues() {
        if let presenter, let loader {
            presenter(CardPresentation(printer: printer, what: .issues(loader)))
            return
        }
        showIssues = true
    }

    private func openCameraAtProblem() {
        showIssues = false
        guard let camera else { return }
        if presenter != nil {
            // The Printers screen swaps its Issues sheet for the camera itself (`CardPresentationHost`).
            openCamera(camera, atProblem: true)
            return
        }
        fullScreenAtProblem = true
        // The sheet has to be gone before a full-screen cover can be presented from the same card.
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 600_000_000)
            fullScreen = camera
        }
    }

    /// THE PROGRESS BAR IS THE CAMERA TIMELINE: flags as ticks, the handle at "now", drag to see the print at any point.
    /// With no recording (no camera, nothing recorded yet, or the hub could not say) it is the plain progress line.
    @ViewBuilder private func timeline(_ l: PlaybackLoader?) -> some View {
        if let l, CardTimeline.showsTimeline(l), let model = l.model {
            ScrubberView(model: model, selectedIndex: l.selectedIndex, isLive: l.isLive,
                         wholePrint: printer.job.flatMap(CardTimeline.wholePrint),
                         onScrub: { f in l.isScrubbing = true; l.jump(toFraction: f) },
                         onEnd: { Task { await l.releaseToLive() } })
                .accessibilityIdentifier("cardTimeline-\(printer.id)")
                .uiProbe("cardTimeline-\(printer.id)")
        } else if let job = printer.job {
            ThinProgress(progress: job.progress, tint: Theme.mark)
                .accessibilityLabel("Progress \(Format.percent(job.progress))")
                .uiProbe("cardProgress-\(printer.id)")
        }
    }
}

/// What a Printers-screen card asked the SCREEN to open (review B5). The camera and Issues used to hang off the card itself, and
/// a card is replaced when its print pauses, fails or ends (it moves to another section), which closed them on their own at the
/// moment they mattered most.
struct CardPresentation: Identifiable {
    enum What {
        case camera(Printer.Camera, atProblem: Bool)
        case issues(PlaybackLoader)
    }
    let id = UUID()
    let printer: Printer
    let what: What

    var isCamera: Bool { if case .camera = what { return true } else { return false } }
}

private struct CardPresenterKey: EnvironmentKey {
    static let defaultValue: ((CardPresentation) -> Void)? = nil
}

extension EnvironmentValues {
    /// nil (the default) keeps a card's camera and Issues on the card, as hosted tests and other screens use it.
    var cardPresenter: ((CardPresentation) -> Void)? {
        get { self[CardPresenterKey.self] }
        set { self[CardPresenterKey.self] = newValue }
    }
}

/// Presents what the cards ask for, from a view that outlives every card. The printer shown is re-read from the store, so the
/// camera keeps showing the printer's live state after the card it came from has gone.
struct CardPresentationHost: ViewModifier {
    @Binding var presented: CardPresentation?
    let store: HubStore

    func body(content: Content) -> some View {
        content
            .environment(\.cardPresenter) { presented = $0 }
            .fullScreenCover(item: Binding(get: { presented?.isCamera == true ? presented : nil },
                                           set: { if $0 == nil, presented?.isCamera == true { presented = nil } })) { open in
                if case .camera(let cam, let atProblem) = open.what {
                    CameraFullScreenView(printer: store.printer(id: open.printer.id) ?? open.printer, camera: cam,
                                         openAtProblem: atProblem)
                }
            }
            .sheet(item: Binding(get: { presented?.isCamera == false ? presented : nil },
                                 set: { if $0 == nil, presented?.isCamera == false { presented = nil } })) { open in
                if case .issues(let loader) = open.what {
                    IssuesSheet(loader: loader, printerName: open.printer.name, onOpenCameraAtProblem: {
                        let printer = open.printer
                        presented = nil
                        guard let cam = printer.cameras.first else { return }
                        // The sheet has to be gone before a full-screen cover can be presented from the same view.
                        Task { @MainActor in
                            try? await Task.sleep(nanoseconds: 600_000_000)
                            presented = CardPresentation(printer: printer, what: .camera(cam, atProblem: true))
                        }
                    })
                }
            }
    }
}

/// Lets a card re-draw whenever its timeline moves without the card owning the loader as a `@StateObject` (it needs the
/// hub to make one, and the hub is only known once the view is in the environment).
private struct ObservingLoader<Content: View>: View {
    @ObservedObject var loader: PlaybackLoader
    @ViewBuilder let content: (PlaybackLoader) -> Content
    var body: some View { content(loader) }
}

/// The card's timeline rules, pure so a test can pin them.
enum CardTimeline {
    /// THE CARD SHOWS ONLY THE RUNNING PRINT'S RECORDING. With nothing recording yet the loader falls back to the newest
    /// FINISHED recording, which on a print that has just started is the previous print: its timeline and its issues
    /// would be shown under this print's name. So a finished recording means "no timeline yet" and the plain bar.
    @MainActor static func showsTimeline(_ l: PlaybackLoader) -> Bool {
        guard l.phase == .ready, let m = l.model, !m.isEmpty, let r = l.selected else { return false }
        return r.endedAt == nil
    }

    /// The whole-print span for the card's bar, or nil when nothing says how far along the print is (then the bar is the
    /// recording's own, as before).
    static func wholePrint(_ job: Printer.Job) -> ScrubberView.WholePrint? {
        guard let now = CardBar.nowFraction(job: job) else { return nil }
        var caption: String?
        if let at = job.etaAt { caption = "ETA " + (FinishWords.text(at, now: Date(), tight: true) ?? Format.clock(at)) }
        return ScrubberView.WholePrint(now: now, totalLayers: job.totalLayers, endCaption: caption)
    }

    /// A scrubber on a card needs a few hundred frames, not the thousands a long print records (a 3 MB index).
    static let maxFrames = 240

    /// The recorded frame the camera slot shows instead of the latest snapshot, or nil for "now".
    /// While a finger is down it is the small thumbnail (quick), once it lifts on a past frame the full frame.
    @MainActor static func recordedFrame(_ l: PlaybackLoader) -> CardCamera.Recorded? {
        guard showsTimeline(l), !l.isLive, let e = l.currentEntry else { return nil }
        return CardCamera.Recorded(url: l.isScrubbing ? e.thumbUrl : e.frameUrl, layer: e.layer)
    }

    /// An issue is anything that is not just a state change (a hub restart, offline -> printing).
    static func issueCount(_ flags: [Recording.Flag]) -> Int { flags.filter { $0.kind != .state }.count }

    static func issuesLabel(_ flags: [Recording.Flag]) -> String {
        let n = issueCount(flags)
        return n > 0 ? "Issues (\(n))" : "No issues · \(flags.count) note\(flags.count == 1 ? "" : "s")"
    }
}

/// The camera slot of a card: the latest picture, refreshed, or a recorded frame while the timeline is being dragged. IT SAYS
/// WHAT IT IS SHOWING ITSELF (live with its time, or saved with its time); a caller never puts a "Live" tag on it.
struct CardCamera: View {
    struct Recorded: Equatable { let url: String; let layer: Int? }

    let camera: Printer.Camera
    let isActive: Bool
    let recorded: Recorded?
    /// False while the printer is not answering: the box then shows the Mac's last saved picture and asks the camera nothing.
    var connected = true
    /// A thumbnail: the tag is one word or a time.
    var short = false
    /// Added after "Live · time" ("layer 12").
    var tagDetail: String? = nil
    var tagPadding: CGFloat = 6

    @EnvironmentObject private var app: AppModel
    @StateObject private var loader = CameraStillLoader()

    private struct Key: Hashable { let task: CameraTaskKey; let connected: Bool }

    var body: some View {
        ZStack {
            // Both are always built and the recorded frame is laid OVER the snapshot, so letting go of the timeline shows
            // the snapshot that was already there rather than a blank tile while it is fetched again.
            // Neither opens: this tile is inside the card's camera BUTTON, which opens the live camera screen
            // (the full viewer with live, playback and the timeline). A picture-only viewer on top would replace it.
            still
            if let recorded {
                HubImage(url: recorded.url, contentMode: .fill, cropAnchor: camera.cropAnchor, placeholder: .camera, opens: false)
                    .overlay(alignment: .topLeading) {
                        if let layer = recorded.layer {
                            Pill(text: "Layer \(layer)", icon: .layers, color: .white, style: .glass).padding(6)
                        }
                    }
            }
        }
        .overlay(alignment: .bottomTrailing) {
            if !short {
                LineIcon(name: recorded == nil ? .camera : .history, size: 13, stroke: 1.9, color: .white)
                    .frame(width: 26, height: 26)
                    .background(Circle().fill(Color.black.opacity(0.45)))
                    .padding(6)
            }
        }
        .overlay(alignment: .bottomLeading) {
            if recorded == nil {
                // Looked at again every few seconds, so a picture that has stopped being new stops being called live.
                TimelineView(.periodic(from: .now, by: 5)) { ctx in
                    let words = CameraTagWords.of(loader.picture, failing: loader.failing, connected: connected, short: short,
                                                  detail: tagDetail, now: max(ctx.date, Date()))
                    LiveTag(text: words.text, live: words.live).padding(tagPadding)
                }
            }
        }
        // Keyed on the CONNECTION too: the app opens on its away-from-home connection and moves to the home one
        // within a second. A box that kept asking on the old one stayed blank until the camera was opened by hand.
        .task(id: Key(task: CameraTaskKey(url: isActive ? camera.liveUrl : "", hub: app.hub.map { ObjectIdentifier($0) }),
                      connected: connected)) {
            guard isActive, let hub = app.hub else { return }
            await loader.run(hub: hub, camera: camera, connected: connected,
                             once: ProcessInfo.processInfo.arguments.contains("--uitesting"))
        }
    }

    /// The colour sets the size; the picture is only an overlay, so a large image can never feed back into layout.
    private var still: some View {
        let image = (loader.picture ?? LastCameraFrame.pictures[camera.liveUrl])?.image
        return Theme.chartSurface
            .overlay(alignment: image == nil ? .center : camera.cropAnchor) {
                if let image {
                    Image(uiImage: image).resizable().aspectRatio(contentMode: .fill)
                } else {
                    LineIcon(name: .camera, size: 26, stroke: 1.5, color: Theme.muted.opacity(loader.failing ? 0.5 : 0.8))
                }
            }
            .clipped()
    }
}

/// The state, shrunk: a coloured dot and the word, no capsule.
struct CompactStateChip: View {
    let state: PrinterState
    var body: some View {
        HStack(spacing: 5) {
            Circle().fill(StatusChip.color(for: state)).frame(width: 8, height: 8)
            Text(state.label).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                .lineLimit(1).fixedSize()
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("State: \(state.label)")
    }
}

/// THE FLAGS, in a sheet of their own (not inline on the card). Picking one moves the card's timeline there and closes the sheet,
/// so the camera slot shows the print at that moment.
struct IssuesSheet: View {
    @ObservedObject var loader: PlaybackLoader
    let printerName: String
    let onOpenCameraAtProblem: () -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if let model = loader.model {
                        if model.firstProblem != nil {
                            Button(action: onOpenCameraAtProblem) {
                                HStack(spacing: 6) {
                                    LineIcon(name: .flag, size: 16, stroke: 1.9, color: Theme.danger)
                                    Text("Open the camera at the first problem").font(.ppCaptionSemi)
                                }
                                .foregroundStyle(Theme.danger)
                                .frame(maxWidth: .infinity)
                            }
                            .ppControl()
                            .controlSize(.large)
                            .accessibilityIdentifier("issuesFirstProblem")
                        }
                        ForEach(Array(model.flags.enumerated()), id: \.offset) { _, f in
                            Button { loader.jump(to: f); dismiss() } label: { RecordingFlagRow(flag: f, clearedAt: FlagResolution.clearedAt(f, in: model.flags)) }
                                .buttonStyle(.plain)
                        }
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("\(printerName): issues")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
    }
}

/// A flat 4 pt progress line.
struct ThinProgress: View {
    let progress: Double
    var tint: Color = Theme.mark
    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(Theme.border)
                Capsule().fill(tint).frame(width: geo.size.width * CGFloat(min(max(progress, 0), 1)))
            }
        }
        .frame(height: 4)
    }
}

/// "Ready": an idle printer on one line, its photo as the hero on the left. No camera box: nothing is printing. At larger text sizes, when the name and the state word cannot
/// share a line, the name wraps (it is never cut to "Prus...") and the state word drops underneath.
struct ReadyRow: View {
    let printer: Printer
    /// "Next up: Christmas tree" (see `OnTrackCard.nextUp`).
    var nextUp: String? = nil
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        Card(padding: 10, radius: 16) {
            VStack(alignment: .leading, spacing: 6) {
                rowBody
                if let last = printer.lastPrintLine() {
                    // "Last print finished 2h ago": the plate may still hold it. Small and muted, under the name.
                    Text(last).font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("lastPrint-\(printer.id)")
                }
                NextUpLine(printerId: printer.id, text: nextUp)
            }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var rowBody: some View {
        if dynamicTypeSize <= .large {
            singleLine
        } else {
            ViewThatFits(in: .horizontal) {
                singleLine
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .top, spacing: 12) {
                        PrinterThumb(printer: printer, lineWidth: 2.6).frame(width: 80, height: 60)
                        Text(printer.name).font(.ppHeadline).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Text(label).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                }
            }
        }
    }

    private var singleLine: some View {
        HStack(spacing: 12) {
            PrinterThumb(printer: printer, lineWidth: 2.6).frame(width: 80, height: 60)
                .uiProbe("readyHero-\(printer.id)")
            MarqueeText(text: printer.name, font: .ppHeadline, colour: Theme.text, hugs: true)
            Spacer(minLength: 8)
            // "Ready" for every idle printer: a fixed word, so it keeps its width and the name scrolls.
            Text(label).font(.ppCaptionSemi).foregroundStyle(Theme.muted).fixedSize()
        }
    }

    private var label: String { "Ready" }
}

/// An offline printer as a slim bar. At larger text sizes it becomes a rounded card whose name wraps
/// and whose "Offline" sits underneath, rather than cutting the name short.
struct OfflineBar: View {
    let printer: Printer
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        Group {
            if dynamicTypeSize <= .large {
                singleLine.background(Capsule().fill(Theme.chartSurface))
            } else {
                ViewThatFits(in: .horizontal) {
                    singleLine.background(Capsule().fill(Theme.chartSurface))
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .top, spacing: 10) {
                            LineIcon(name: .plug, size: 14, stroke: 1.8, color: Theme.muted)
                            Text(printer.name).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Text("Offline").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    .padding(.vertical, 9).padding(.horizontal, 14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.chartSurface))
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var singleLine: some View {
        HStack(spacing: 10) {
            // The printer's own photo, dimmed: the same hero as every other card, so an offline printer is still
            // recognisable at a glance. No camera box: an offline printer has no picture to give.
            PrinterThumb(printer: printer, lineWidth: 2.2).frame(width: 56, height: 42).opacity(0.55)
            MarqueeText(text: printer.name, font: .ppCaptionSemi, colour: Theme.muted, hugs: true)
            Spacer(minLength: 8)
            Text("Offline").font(.ppCaption).foregroundStyle(Theme.muted).fixedSize()
        }
        .padding(.vertical, 9).padding(.horizontal, 14)
    }
}
