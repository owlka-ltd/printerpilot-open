import SwiftUI

/// The whole camera screen. The picture is the live stream when the timeline's handle is at
/// its right-hand edge (now) and the recorded frame when it is anywhere to the left. The job's
/// details, flags and jumps are there in both positions. With no recording there is no timeline,
/// just the live picture and a line saying recording has not started.
struct PlaybackView: View {
    let printer: Printer
    let camera: Printer.Camera
    var preferredJobId: String? = nil
    var openAtProblem = false
    /// Tests only: the loader to use, so a test can watch and move it. Nil makes the usual one.
    var loaderForTests: PlaybackLoader? = nil

    @EnvironmentObject private var app: AppModel
    @State private var loader: PlaybackLoader?

    var body: some View {
        Group {
            if let loader { PlaybackContent(loader: loader, printer: printer, camera: camera) }
            else { ScrollView { LivePicture(camera: camera) } }   // before the recording list has been asked for
        }
        .task {
            guard loader == nil, let hub = app.hub else { return }
            let l = loaderForTests
                ?? PlaybackLoader(hub: hub, hubProvider: { [weak app] in app?.hub }, printerId: printer.id, preferredJobId: preferredJobId, openAtProblem: openAtProblem)
            loader = l
            await l.load()
        }
        .onDisappear { loader?.stop() }
    }
}

private struct LivePicture: View {
    let camera: Printer.Camera
    @EnvironmentObject private var app: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            LiveCameraView(camera: camera, active: true, contentMode: .fit, showsLiveBadge: true)
                .aspectRatio(16.0 / 9.0, contentMode: .fit)
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            // THE FULL SENTENCE, ON THE SCREEN THE CUSTOMER IS ACTUALLY WATCHING. The badge has room for
            // three words; this says the whole thing, so nobody is left expecting video they will not get.
            if let pace = paceSentence {
                Text(pace).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cameraPace")
            }
        }
    }

    /// The camera's own note wins (the U1's firmware ceiling applies on every road). Otherwise this is only
    /// worth saying when the pace is not video, which through the relay it is not.
    private var paceSentence: String? {
        if let note = camera.note, !note.isEmpty { return note }
        return app.route == .relay ? "A new picture about twice a second, not smooth video." : nil
    }
}

private struct PlaybackContent: View {
    @ObservedObject var loader: PlaybackLoader
    let printer: Printer
    let camera: Printer.Camera
    @State private var askLayer = false
    @State private var layerText = ""

    var body: some View {
        switch loader.phase {
        case .loading:
            ScrollView { LivePicture(camera: camera) }
        case .empty:
            ScrollView {
                VStack(spacing: 12) {
                    LivePicture(camera: camera)
                    MessageCard(icon: .history, title: "Not recording yet",
                                message: "\(printer.name) is not being recorded. The hub starts saving pictures when a print starts, and you can scrub back through them here.")
                        .accessibilityIdentifier("notRecording")
                }
            }
        case .failed(let m):
            ScrollView {
                VStack(spacing: 12) {
                    LivePicture(camera: camera)
                    // A size failure gets no button: asking again asks for the same thing.
                    if loader.failureCanRetry {
                        MessageCard(icon: .wifi, title: "Can't load the recording", message: m,
                                    actionTitle: "Try again") { Task { await loader.load() } }
                    } else {
                        MessageCard(icon: .wifi, title: "Can't load the recording", message: m)
                    }
                }
            }
        case .ready:
            ready
        }
    }

    @ViewBuilder private var ready: some View {
        if let model = loader.model {
            ScrollView {
                VStack(spacing: 12) {
                    recordingPicker
                    picture
                    infoRow(model)
                    if !loader.isLive { backToLive }
                    ScrubberView(model: model, selectedIndex: loader.selectedIndex, isLive: loader.isLive,
                                 onScrub: { f in loader.isScrubbing = true; loader.jump(toFraction: f) },
                                 onEnd: { loader.isScrubbing = false })
                        .accessibilityIdentifier("scrubber")
                    jumpRow(model)
                    if !model.flags.isEmpty { flagList(model) }
                }
                .padding(.bottom, 24)
            }
            .scrollDisabled(loader.isScrubbing)
            .alert("Jump to layer", isPresented: $askLayer) {
                TextField("Layer number", text: $layerText).keyboardType(.numberPad)
                Button("Go") { if let n = Int(layerText.trimmingCharacters(in: .whitespaces)) { loader.jump(toLayer: n) }; layerText = "" }
                Button("Cancel", role: .cancel) { layerText = "" }
            } message: {
                if let r = model.layerRange { Text("This recording covers layers \(r.lowerBound) to \(r.upperBound).") }
            }
        }
    }

    private var backToLive: some View {
        Button { Task { await loader.backToLive() } } label: {
            HStack(spacing: 8) {
                Circle().fill(Theme.danger).frame(width: 8, height: 8)
                Text("Back to live").font(.ppBodyMedium)
            }
            .foregroundStyle(Theme.text)
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.glass)
        .controlSize(.large)
        .accessibilityIdentifier("backToLive")
    }

    private var recordingPicker: some View {
        Menu {
            ForEach(loader.recordings) { r in
                Button { Task { await loader.select(r) } } label: {
                    Text("\(RecordingPickerLabel.title(for: r)) · \(r.outcomeKind.label(in: .clip))")
                }
            }
        } label: {
            HStack(spacing: 8) {
                if let r = loader.selected {
                    FilePicture(request: .print(PrintRun(single: r)), width: 28, corner: 6)
                }
                // A plain truncating Text, NOT MarqueeText(hugs:). A hugging ticker's ideal width is 10 pt, so in this row it
                // was laid out ~10 pt wide and drew one clipped glyph ("[]h") where the print's name should be.
                Text(RecordingPickerLabel.title(for: loader.selected))
                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .lineLimit(1).truncationMode(.tail)
                    .layoutPriority(1)
                if let r = loader.selected {
                    Pill(text: r.outcomeKind.label(in: .clip), color: r.outcomeKind.color)
                }
                Spacer(minLength: 0)
                LineIcon(name: .chevronDown, size: 16, stroke: 2, color: Theme.muted)
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .background(Capsule().fill(Theme.surface).overlay(Capsule().stroke(Theme.border, lineWidth: 1)))
        }
        .accessibilityIdentifier("recordingPicker")
    }

    @ViewBuilder private var picture: some View {
        if loader.isLive && !loader.isScrubbing {
            LivePicture(camera: camera)
        } else {
            let entry = loader.currentEntry
            // thumbnails while dragging, the full frame once the finger lifts
            let url = loader.isScrubbing ? entry?.thumbUrl : entry?.frameUrl
            HubImage(url: url, contentMode: .fit, placeholder: .camera)
                .aspectRatio(16.0 / 9.0, contentMode: .fit)
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                .overlay(alignment: .topTrailing) {
                    if loader.isScrubbing { Pill(text: "Preview", color: .white, style: .glass).padding(8) }
                }
        }
    }

    private func infoRow(_ model: PlaybackModel) -> some View {
        HStack {
            if let e = loader.currentEntry {
                // At the right-hand edge the time is now and the layer is the printer's own current one.
                Text(loader.isLive ? "Now" : timeString(e.at)).font(.pp(.semibold, 15)).foregroundStyle(Theme.text)
                if let l = (loader.isLive ? printer.job?.layer : nil) ?? e.layer {
                    Pill(text: "Layer \(l)", icon: .layers, color: Theme.mark)
                }
                if e.state != .printing {
                    // A RECORDED frame says how the print stood then: "Finished", not today's "Ready" for an idle printer.
                    Pill(text: e.state == .complete ? "Finished" : e.state == .cancelled ? "Cancelled" : e.state.label,
                         color: StatusChip.color(for: e.state))
                }
            }
            Spacer()
            GlassEffectContainer(spacing: 8) {
                HStack(spacing: 8) {
                    stepButton(.back, "Previous frame", -1)
                    stepButton(.chevron, "Next frame", 1)
                }
            }
        }
    }

    private func stepButton(_ icon: IconName, _ label: String, _ delta: Int) -> some View {
        // 44 pt, the minimum touch target (these were 40). See `GlassIconButton` for why not interactive glass on a label.
        GlassIconButton(icon: icon, label: label, iconSize: 16, stroke: 2, diameter: 44) { loader.step(delta) }
    }

    private func jumpRow(_ model: PlaybackModel) -> some View {
        HStack(spacing: 10) {
            Button { loader.jumpToFirstProblem() } label: {
                HStack(spacing: 6) {
                    LineIcon(name: .flag, size: 16, stroke: 1.9, color: model.firstProblem == nil ? Theme.muted : Theme.danger)
                    Text("First problem").font(.ppCaptionSemi)
                }
                .foregroundStyle(model.firstProblem == nil ? Theme.muted : Theme.danger)
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .controlSize(.large)
            .disabled(model.firstProblem == nil)
            .accessibilityIdentifier("jumpFirstProblem")

            Button { askLayer = true } label: {
                HStack(spacing: 6) {
                    LineIcon(name: .layers, size: 16, stroke: 1.9, color: Theme.text)
                    Text("Jump to layer").font(.ppCaptionSemi)
                }
                .foregroundStyle(Theme.text)
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .controlSize(.large)
            .disabled(model.layerRange == nil)
            .accessibilityIdentifier("jumpToLayer")
        }
    }

    private func flagList(_ model: PlaybackModel) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Flags")
            ForEach(Array(model.flags.enumerated()), id: \.offset) { _, f in
                Button { loader.jump(to: f) } label: {
                    RecordingFlagRow(flag: f, clearedAt: FlagResolution.clearedAt(f, in: model.flags))
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func timeString(_ d: Date) -> String { RecordingFlagRow.time(d) }

}

/// One flag of a recording: its kind, layer, time and words. The camera screen's list and the card's Issues sheet.
struct RecordingFlagRow: View {
    let flag: Recording.Flag
    /// When a later flag showed this one was disproved (see `FlagResolution`); nil for a flag that still stands.
    var clearedAt: Date? = nil
    private var tone: Color { clearedAt == nil ? Self.color(flag.kind) : Theme.muted }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Rectangle().fill(tone).frame(width: 4).clipShape(Capsule())
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(clearedAt == nil ? flag.kind.rawValue.uppercased() : "CLEARED").font(.ppMicro).foregroundStyle(tone)
                    if let l = flag.layer { Text("Layer \(l)").font(.ppCaption).foregroundStyle(Theme.muted) }
                    Text(Self.time(flag.at)).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Text(flag.text).font(.ppBody).foregroundStyle(clearedAt == nil ? Theme.text : Theme.muted)
                    .multilineTextAlignment(.leading)
                if let c = clearedAt {
                    Text("Cleared \(Self.time(c)): the camera shows the print again.").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface)
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1)))
            .uiProbe("flagRow-\(flag.kind.rawValue)-\(Int(flag.at.timeIntervalSince1970))")
    }

    /// One formatter, made once: building a `DateFormatter` per row per redraw is main-thread time for nothing.
    private static let formatter: DateFormatter = { let f = DateFormatter(); f.dateFormat = "EEE HH:mm:ss"; return f }()
    static func time(_ d: Date) -> String { formatter.string(from: d) }

    static func color(_ k: FlagKind) -> Color {
        switch k {
        case .error: return Theme.danger
        case .ai: return Theme.external
        case .pause: return Theme.warning
        default: return Theme.infoBlue
        }
    }
}

/// Horizontal timeline. Drag anywhere on it; red ticks mark flags; the layer axis sits under the track.
struct ScrubberView: View {
    let model: PlaybackModel
    let selectedIndex: Int
    var isLive = false
    /// A PRINTER CARD: the bar spans the whole print and the recording fills only the part already printed (see `CardBar`).
    /// nil = the camera screen's own timeline, whose span is the recorded frames.
    var wholePrint: WholePrint? = nil
    let onScrub: (Double) -> Void
    let onEnd: () -> Void

    struct WholePrint: Equatable {
        /// Where "now" is on the whole print, 0...1.
        var now: Double
        var totalLayers: Int?
        /// "ETA 3:40 pm", put after the last layer label.
        var endCaption: String?
    }

    private let trackHeight: CGFloat = 10
    /// True while a finger is on the track. A `GestureState` resets on its own when the system CANCELS the drag (a list
    /// scroll taking the touch over), which `onEnded` does not see -- so the end is reported from here, and a cancelled
    /// drag can never leave the picture stuck on a recorded frame.
    @GestureState private var dragging = false

    var body: some View {
        VStack(spacing: 6) {
            GeometryReader { geo in
                let w = geo.size.width
                let f = barPosition(model.fraction(ofIndex: selectedIndex))
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.chartSurface).frame(height: trackHeight)
                    Capsule().fill(Theme.mark.opacity(0.35)).frame(width: max(trackHeight, w * f), height: trackHeight)
                    ForEach(Array(model.flagTicks.enumerated()), id: \.offset) { _, tick in
                        Capsule().fill(Self.tickColor(tick.flag.kind))
                            .frame(width: 4, height: 24)
                            .position(x: min(max(w * barPosition(tick.fraction), 2), w - 2), y: geo.size.height / 2)
                    }
                    Color.clear
                        .frame(width: 28, height: 28)
                        // Plain glass: the drag owns the touch (see `GlassIconButton`), so the handle does not handle touches of its own.
                        .glassEffect(.regular.tint(isLive ? Theme.danger : Theme.mark), in: .circle)
                        .position(x: min(max(w * f, 13), w - 13), y: geo.size.height / 2)
                }
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 0)
                    .updating($dragging) { _, state, _ in state = true }
                    .onChanged { v in
                        let x = w > 0 ? Double(v.location.x / w) : 0
                        onScrub(wholePrint.map { CardBar.recordingFraction(forBar: x, now: $0.now) } ?? x)
                    })
            }
            .frame(height: 40)
            .onChange(of: dragging) { was, now in if was && !now { onEnd() } }
            layerAxis
        }
        .padding(.horizontal, 2)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Timeline")
        .accessibilityValue(isLive ? "Live" : "Frame \(selectedIndex + 1) of \(model.entries.count)")
        .accessibilityAdjustableAction { dir in
            let step = dir == .increment ? 1 : -1
            let i = min(max(selectedIndex + step, 0), model.entries.count - 1)
            onScrub(model.fraction(ofIndex: i)); onEnd()
        }
    }

    /// A tick is coloured by what it marks, the same colours as the flag list: an error is red, a pause amber, an AI
    /// worry purple, and a plain state change (a hub restart, offline -> printing) blue. All-red ticks made a print with
    /// "No issues" look like it was full of them (U1: thirteen notes, every one a red tick).
    static func tickColor(_ kind: FlagKind) -> Color { RecordingFlagRow.color(kind) }

    private func barPosition(_ recording: Double) -> Double {
        wholePrint.map { CardBar.barPosition(forRecording: recording, now: $0.now) } ?? recording
    }

    @ViewBuilder private var layerAxis: some View {
        if let whole = wholePrint { wholePrintAxis(whole) } else { recordedAxis }
    }

    private func wholePrintAxis(_ whole: WholePrint) -> some View {
        let ticks = CardBar.axis(totalLayers: whole.totalLayers)
        let end = ticks.last
        // With an ETA after the last label it is wide, so the tick before it (about three quarters along) is left out
        // rather than crowded into it.
        let inner = ticks.dropLast().filter { whole.endCaption == nil || $0.fraction < 0.6 }
        return GeometryReader { geo in
            ZStack(alignment: .topLeading) {
                ForEach(Array(inner.enumerated()), id: \.offset) { _, t in
                    VStack(spacing: 2) {
                        Rectangle().fill(Theme.border).frame(width: 1, height: 5)
                        Text("L\(t.layer)").font(.ppMicro).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    .fixedSize()
                    .position(x: min(max(geo.size.width * t.fraction, 14), geo.size.width - 14), y: 11)
                    .accessibilityIdentifier("cardAxis-\(t.layer)")
                }
                if let end {
                    // RIGHT-ALIGNED to the bar's end, so "L1040 · ETA 14:05" ends where the bar ends and is never cut by
                    // the card's edge (`.position` would centre it ON the edge).
                    VStack(alignment: .trailing, spacing: 2) {
                        Rectangle().fill(Theme.border).frame(width: 1, height: 5)
                        Text(["L\(end.layer)", whole.endCaption].compactMap { $0 }.joined(separator: " · "))
                            .font(.ppMicro).foregroundStyle(Theme.muted).lineLimit(1).minimumScaleFactor(0.7)
                    }
                    .frame(width: geo.size.width, alignment: .trailing)
                    .accessibilityIdentifier("cardAxis-\(end.layer)")
                }
            }
        }
        .frame(height: 24)
    }

    private var recordedAxis: some View {
        GeometryReader { geo in
            ZStack(alignment: .topLeading) {
                ForEach(Array(model.layerAxis(count: 5).enumerated()), id: \.offset) { _, t in
                    VStack(spacing: 2) {
                        Rectangle().fill(Theme.border).frame(width: 1, height: 5)
                        Text("L\(t.layer)").font(.ppMicro).foregroundStyle(Theme.muted)
                    }
                    .fixedSize()
                    .position(x: min(max(geo.size.width * t.fraction, 14), geo.size.width - 14), y: 11)
                }
            }
        }
        .frame(height: 24)
    }
}


/// The print's name on the camera screen's picker: the app's standard display name, never the raw file.
enum RecordingPickerLabel {
    static func title(for r: Recording?) -> String {
        guard let r else { return "Recording" }
        return PrintName.of(file: r.file).title
    }
}

/// A camera flag the print has since disproved. The hub writes "The plate looks occupied again on the camera." when
/// the camera sees the part again; the "plate looks empty" error before it is then history, not a live red ERROR.
enum FlagResolution {
    static func isPlateEmpty(_ f: Recording.Flag) -> Bool {
        f.kind == .error && (f.text.hasPrefix("The plate looks empty") || f.text.hasPrefix("The build plate looks empty"))
    }
    static func clearedAt(_ f: Recording.Flag, in flags: [Recording.Flag]) -> Date? {
        guard isPlateEmpty(f) else { return nil }
        return flags.filter { $0.at >= f.at && $0.text.hasPrefix("The plate looks occupied again") }
            .map(\.at).min()
    }
}
