import SwiftUI
import UIKit

// THE SCREEN BEHIND A ROW IN JOBS.
//
// The hub records nearly all of that. This screen only SHOWS it, and shows only what was recorded: a row whose fact the
// hub does not hold is not drawn (see `JobDetailLogic.swift`). Read-only: it sends nothing to any printer.

/// Loads what the screen needs, in parallel, and treats every piece as optional. A hub without the ledger, a print with no
/// pictures left, a model that cannot be previewed: each just leaves its part of the screen out.
@MainActor
final class JobDetailLoader: ObservableObject {
    @Published private(set) var detail: JobDetail
    @Published private(set) var photos: PlaybackModel?
    /// WHY there is no picture card, or what is missing from it. Set whenever the pictures were asked for: a screen with
    /// no video and no reason is the thing this exists to prevent.
    @Published private(set) var picturesProblem: String?
    @Published private(set) var picturesNote: String?
    @Published private(set) var picturesCanRetry = false
    @Published private(set) var loaded = false
    /// The ledger attempt this print IS, for "Ask why". The LAST of its attempts, because that is the one that saw it end;
    /// nil when the hub has no record of the print (the ask would only answer "I have nothing recorded", so it is not offered).
    @Published private(set) var askAttemptId: String?
    /// The attempt the usable-parts answer is attached to, and what the hub already holds for it.
    /// The slicer settings the hub recorded for this print, when it holds any. Known BEFORE the screen draws its "Sliced with"
    /// button, so the button is never shown for settings that turn out not to be there.
    @Published private(set) var recordedSettings: PrintSettingsRecord?
    @Published private(set) var usableEntry = UsablePartsEntry(recordedUsable: nil, recordedAttempted: nil)
    @Published private(set) var usableProblem: String?
    @Published private(set) var savingUsable = false
    @Published var photoIndex = 0
    @Published var scrubbing = false
    /// What the hub keeps of this print's files. Starts as the History row's own `files` (nil from an older hub) and is
    /// replaced by `GET /v1/print-files` answers, which also make the hub begin fetching a G-code it has not got yet.
    @Published private(set) var files: PrintFiles?

    let run: PrintRun
    private let printerName: String?
    private let hub: HubAPI?

    init(run: PrintRun, printerName: String?, hub: HubAPI?) {
        self.run = run
        self.printerName = printerName
        self.hub = hub
        // What the History row already knows, so the screen is never empty while the rest loads.
        detail = JobDetailBuilder.build(run: run, attempts: [], printerName: printerName)
        files = run.files
    }

    /// Seconds between asks while the hub is still getting the G-code.
    static let filesPollSeconds: UInt64 = 5

    /// Asks the hub about this print's files, and keeps asking every ~5 s while it is still getting them. Stops the moment the
    /// state settles (or the screen goes, which cancels the task). A hub without the route (404) or a dropped connection
    /// keeps what the row carried; it never blanks a card that was already showing.
    func watchFiles() async {
        guard let hub, let printerId = run.printerId else { return }
        while !Task.isCancelled {
            if let fresh = try? await hub.printFiles(printerId: printerId, file: run.file, startedAt: run.startedAt) {
                files = fresh
            } else if files == nil {
                return                       // an older hub: name matching is all there is
            }
            guard files?.isComing == true else { return }
            try? await Task.sleep(nanoseconds: Self.filesPollSeconds * 1_000_000_000)
        }
    }

    func load() async {
        // No hub (a preview): there is nothing to ask, and nothing to explain.
        guard let hub else { loaded = true; return }
        async let attempts = ledger(hub)
        async let entries = pictures(hub)
        let (a, e) = await (attempts, entries)
        let mine = JobDetailMatch.attempts(for: run, in: a)
        detail = JobDetailBuilder.build(run: run, attempts: mine, printerName: printerName)
        askAttemptId = mine.last?.attemptId
        recordedSettings = await settings(hub, among: mine)
        usableEntry = UsablePartsEntry(recordedUsable: mine.last?.usableObjects, recordedAttempted: mine.last?.attemptedObjects)
        switch e {
        case .shown(let entries, let note):
            let m = PlaybackModel(entries: entries, flags: run.flags)
            photos = m
            picturesProblem = nil
            picturesNote = note
            photoIndex = m.entries.count - 1       // the last picture IS the finished plate
        case .unavailable(let why, let canRetry):
            photos = nil
            picturesNote = nil
            picturesProblem = why
            picturesCanRetry = canRetry
        }
        loaded = true
    }

    /// The picture card's "Try again". Only the pictures are fetched again.
    func retryPictures() async {
        guard let hub else { return }
        picturesProblem = nil
        let e = await pictures(hub)
        switch e {
        case .shown(let entries, let note):
            let m = PlaybackModel(entries: entries, flags: run.flags)
            photos = m; picturesNote = note; photoIndex = m.entries.count - 1
        case .unavailable(let why, let canRetry):
            photos = nil; picturesProblem = why; picturesCanRetry = canRetry
        }
    }

    func setUsable(_ n: Int) { var e = usableEntry; e.setUsable(n); usableEntry = e }
    func setAttempted(_ n: Int) { var e = usableEntry; e.setAttempted(n); usableEntry = e }

    /// Sends the customer's answer and re-reads the record, so the "Parts" line above appears from what the hub now holds
    /// rather than from what this screen believes. A failure is SAID, never swallowed.
    func saveUsable() async {
        guard let hub, let id = askAttemptId, !savingUsable else { return }
        savingUsable = true; usableProblem = nil
        defer { savingUsable = false }
        do {
            _ = try await hub.setUsableParts(attemptId: id, usable: usableEntry.usable, attempted: usableEntry.attempted)
            await load()
        } catch {
            usableProblem = (error as? HubError)?.message ?? "That did not save. Try again."
        }
    }

    /// The settings of the newest attempt that has any. An attempt the hub hints has none is not asked; one it hints has some but
    /// answers 404 is skipped. Nothing is invented, so no settings means no button.
    private func settings(_ hub: HubAPI, among attempts: [LedgerAttempt]) async -> PrintSettingsRecord? {
        for a in attempts.reversed() where a.hasRecordedSettings {
            if let r = try? await hub.ledgerSettings(attemptId: a.attemptId), !r.settings.isEmpty { return r }
        }
        return nil
    }

    /// A hub with no ledger (404) or a dropped connection leaves the History row's own facts, not an error screen.
    /// Read a page at a time, back only as far as this print (`JobDetailLedgerPaging`), never the whole history.
    private func ledger(_ hub: HubAPI) async -> [LedgerAttempt] {
        guard let id = run.printerId else { return [] }
        return await JobDetailLedgerPaging.collect(back: run.startedAt, page: { before in
            try await hub.ledgerAttempts(printerId: id, limit: JobDetailLedgerPaging.pageSize, before: before)
        }, whole: { try await hub.ledgerAttempts(printerId: id) })
    }

    /// Asks for a thinned index (`PictureSampling.cap` stops), never the whole one, and keeps each segment's failure so
    /// `PicturesOutcome` can say it. A segment the hub counts no frames for is not asked about.
    private func pictures(_ hub: HubAPI) async -> PicturesOutcome {
        var results: [Result<[IndexEntry], Error>] = []
        for seg in run.segments where seg.frames > 0 {
            do { results.append(.success(try await hub.recordingIndex(jobId: seg.jobId, maxFrames: PictureSampling.cap))) }
            catch { results.append(.failure(error)) }
        }
        return PicturesOutcome.combine(run: run, results: results)
    }

    var currentPicture: IndexEntry? {
        guard let m = photos, m.entries.indices.contains(photoIndex) else { return nil }
        return m.entries[photoIndex]
    }
}

struct JobDetailView: View {
    let run: PrintRun
    let printer: Printer?
    /// The Library model this file was made from, when its name matches exactly one (never a guess). Looked up when the
    /// deep part of the screen is built, not by the presenter on the tap (UX sweep: the Library name match ran inside the
    /// sheet's builder, on the tap's own main-thread turn).
    private let modelLookup: () -> ModelViewRequest?
    @State private var model: ModelViewRequest?

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    @StateObject private var loader: JobDetailLoader
    @State private var viewing: ModelViewRequest?
    @State private var layers: LayerRequest?
    /// FIRST FRAME FIRST (UX sweep). The user's rule is every tap answered within 100 ms; this sheet took 639 ms cold and 209 ms warm to
    /// its first frame, because its first frame WAS the whole screen: the model render, the live controls, the story sections, the bed's
    /// 3D view. Until one display frame has gone by only the shell is drawn (the bar, the title, the outcome, light placeholders); then
    /// everything else is built, exactly as before.
    @State private var deep = false

    /// "Print again" from this page: the same printer, and the same swap route as the History row's button. The presenter owns
    /// the sheet (it has the queue and the model-page request); nil hides the button.
    private let onPrintAgain: ((PrintRun) -> Void)?

    init(run: PrintRun, printer: Printer?, model: @autoclosure @escaping () -> ModelViewRequest?, hub: HubAPI?,
         onPrintAgain: ((PrintRun) -> Void)? = nil) {
        self.onPrintAgain = onPrintAgain
        self.run = run; self.printer = printer; self.modelLookup = model
        _loader = StateObject(wrappedValue: JobDetailLoader(run: run, printerName: printer?.name, hub: hub))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    header
                    if deep { deepContent } else {
                        ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.top, 8)
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Print details")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { stallMark("jobDetailClose"); dismiss() }.accessibilityIdentifier("jobDetailDone") } }
        }
        .stallProbe("jobDetail")          // user.resp.jobs-row-open-100ms
        .task {
            // After the first frame, not merely the next runloop turn: a `Task.yield()` or `DispatchQueue.main.async` can run
            // before that frame is shown and put the whole build back in front of it (UX sweep).
            await NextDisplayFrame.wait()
            model = modelLookup()
            deep = true
        }
        .task { await loader.load() }
        .task { await loader.watchFiles() }
        .sheet(item: $viewing) { r in
            ModelViewerSheet(source: r.source, preferredPrinterId: r.printerId, plateOf: r.plate).environmentObject(app)
        }
        .layersSheet($layers)
        .accessibilityIdentifier("jobDetail")
    }

    /// Everything under the header, built once the shell is on screen.
    @ViewBuilder private var deepContent: some View {
        // The file this print came from. With its model in the Library: slicer settings and CAD options. Without one, only
        // "Sliced with" and only if the hub recorded the settings; otherwise NOTHING (no button that can only refuse). The hub's
        // link, learned after the sheet opened, counts as much as the one it opened with.
        FileToolsBar(source: shownModel?.source, name: run.file, preferredPrinterId: run.printerId,
                     recordedSettings: loader.recordedSettings)
        JobDetailContent(loader: loader, run: run, printer: livePrinter ?? printer) {
            if let content = PrintFilesCardContent.make(loader.files) {
                PrintFilesCard(content: content,
                               openFile: JobsLogic.keptFileLayers(outcome: run.outcomeKind, files: loader.files, fallbackName: run.file,
                                                               modelCard: shownModel != nil)
                                   .map { kept in { layers = kept } })
            }
            if let m = shownModel {
                ModelCard(request: m, layers: layersRequest(for: m)) { viewing = m } openLayers: { layers = $0 }
            }
        }
    }

    /// The printer as it is NOW (the store refreshes it), not the copy taken when the sheet opened, so the controls appear
    /// and go with the print and show the printer's current values.
    private var livePrinter: Printer? { run.printerId.flatMap { store.printer(id: $0) } }

    /// The model to show: the hub's link as it is NOW, else the one the sheet was opened with (a name match).
    private var shownModel: ModelViewRequest? {
        ModelAccess.linked(files: loader.files, printerId: run.printerId, file: run.file) ?? model
    }

    /// The layers of the print. The G-code the hub kept IS the print, so it wins; failing that, the file the model request
    /// names when that is G-code the hub holds. A model has none.
    private func layersRequest(for model: ModelViewRequest) -> LayerRequest? {
        if let kept = PrintFilesCardContent.keptGcodePath(loader.files) {
            // The print running now: the preview follows it (the layer printing, the nozzle where it is).
            let live = livePrinter.flatMap { JobDetailLive.follows(run: run, printer: $0) }
            return LayerRequest(path: kept, name: loader.files?.gcode?.name ?? run.file, live: live)
        }
        guard case .hubPath(let path, let name) = model.source,
              LayerSource.canStandForThePrint(libraryUpdatedAt: model.libraryUpdatedAt, printStartedAt: run.startedAt) else { return nil }
        return LayerRequest(path: path, name: name)
    }

    private var header: some View {
        let d = loader.detail
        let live = livePrinter ?? printer
        let pill = d.liveHeadline(run: run, printer: live)
        return Card(padding: 14) {
            HStack(alignment: .top, spacing: 12) {
                // What this print made. The plate photos and the rewind are further down; this is the model itself.
                if deep {
                    FilePicture(request: .print(run, large: true), width: 120, height: 120, corner: 16,
                                model: shownModel, expandsOnRotate: true, openTitle: d.title,
                                shortReason: "No picture of this model")
                } else {
                    // The picture's own size, so nothing moves when it arrives.
                    RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.surface).frame(width: 120, height: 120)
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text(d.title).font(.ppHeadline).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("jobDetailTitle")
                    if let sub = d.subtitle {
                        Text(sub).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("jobDetailSubtitle")
                    }
                    HStack(spacing: 8) {
                        Pill(text: pill.text, color: pill.tone.color).fixedSize()
                            .accessibilityIdentifier("jobDetailOutcome")
                        // The printer's name gives way (tail-truncates); "· 3 hr ago" never wraps onto a line of its own.
                        HStack(spacing: 4) {
                            if let n = live?.name { Text(n).lineLimit(1).truncationMode(.tail); Text("·").fixedSize() }
                            Text(Format.relative(run.startedAt)).lineLimit(1).fixedSize()
                        }
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    if let onPrintAgain, run.state != "in_progress", run.printerId != nil {
                        Button("Print again") { onPrintAgain(run) }
                            .ppSmall()
                            .accessibilityIdentifier("jobDetailPrintAgain")
                    }
                }
            }
        }
    }
}

/// Resumes once the display has shown a frame (UX sweep), so work started after it cannot hold that frame back. Falls back
/// after 0.1 s so a screen with no display ticking (hidden, or a test host) still builds its content.
@MainActor private final class NextDisplayFrame: NSObject {
    private var link: CADisplayLink?
    private var ticked = false

    /// Checks every 4 ms rather than holding a continuation, so the main thread is free between checks and the frame it is
    /// waiting for is never the thing it holds up.
    static func wait() async {
        let f = NextDisplayFrame()
        f.link = CADisplayLink(target: f, selector: #selector(tick))
        f.link?.add(to: .main, forMode: .common)
        let giveUp = Date().addingTimeInterval(0.1)
        while !f.ticked, Date() < giveUp, !Task.isCancelled { try? await Task.sleep(nanoseconds: 4_000_000) }
        f.link?.invalidate(); f.link = nil         // the link holds this object; invalidating it lets go
    }

    @objc private func tick() { ticked = true; link?.invalidate(); link = nil }
}

/// EVERYTHING BELOW THE HEADER OF A PRINT: the picture and rewind, then the story (pauses, errors, what was sent, the filaments,
/// the bed) and the two questions. One view, used by Print details and by File details, so the two screens that answer "what
/// happened in that print" cannot drift apart. The caller owns the loader and calls `load()`; `afterPhoto` is where Print details
/// puts its model card.
struct JobDetailContent<AfterPhoto: View>: View {
    @ObservedObject var loader: JobDetailLoader
    let run: PrintRun
    let printer: Printer?
    @ViewBuilder var afterPhoto: () -> AfterPhoto

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @State private var watching = false

    /// The printer as it is NOW (the store refreshes it), not the copy the caller took, so the controls appear and go with the print.
    private var livePrinter: Printer? { run.printerId.flatMap { store.printer(id: $0) } ?? printer }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // THE TIMELAPSE COMES FIRST (a running print has none yet: it is made when the print ends): it is what the customer opened the page for, above the camera scrubber.
            if run.state != "in_progress", !run.printId.isEmpty, app.hub != nil {
                PrintTimelapseCard(printId: run.printId, hub: app.hub)
            }
            if let m = loader.photos, !m.isEmpty {
                PhotoCard(loader: loader, model: m, state: run.state, onFull: livePrinter?.cameras.first == nil ? nil : { watching = true })
            }
            // NEVER A SILENT GAP. A print the hub holds pictures of that could not be loaded says so, and can be retried.
            if let note = loader.picturesNote {
                Text(note).font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("jobPicturesNote")
            }
            if let why = loader.picturesProblem {
                PicturesProblemCard(why: why, retry: loader.picturesCanRetry ? { Task { await loader.retryPictures() } } : nil)
            }
            if !run.printId.isEmpty, app.hub != nil {
                PrintFactsCard(printId: run.printId, hub: app.hub)
            }
            // A PRINT THAT IS RUNNING GETS ITS CONTROLS, under its picture, WHEREVER ITS DETAILS OPEN: here, so Print details (Jobs) and
            // File details (a printer's file page) both have them. Same panel as the printer's page, so the two cannot drift.
            if let hub = app.hub, let p = livePrinter, LiveControlsLogic.isLive(run: run, printer: p) {
                SectionLabel("Control this print").accessibilityAddTraits(.isHeader)
                // `.contain` FIRST: an identifier set on a plain container is handed down to every element inside it, which
                // renamed all 51 controls of the panel "jobDetailLiveControls" (Pause, Stop and Emergency stop could not be
                // told apart by VoiceOver's rotor or by a UI test; found by the UX sweep).
                LivePrintControls(printerId: p.id, hub: hub, store: store)
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("jobDetailLiveControls")
            }
            // THE LIVE CAMERA, one clear button, for a print that is running (the header is the model's render, not a camera frame).
            if let p = livePrinter, p.cameras.first != nil, LiveControlsLogic.isLive(run: run, printer: p) {
                Button { watching = true } label: { Label("Watch it live", systemImage: "video") }
                    .ppSmall()
                    .accessibilityIdentifier("jobDetailWatchLive")
            }
            afterPhoto()
            ForEach(loader.detail.sections) { section in
                SectionLabel(section.title).accessibilityAddTraits(.isHeader)
                Card(padding: 14) {
                    VStack(alignment: .leading, spacing: 11) {
                        ForEach(Array(section.rows.enumerated()), id: \.offset) { _, row in
                            RowView(row: row, printerName: printer?.name)
                        }
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("jobSection-\(section.id)")
                // The one question only the customer can answer. Under the story of the print, above "Ask why".
                if section.id == JobDetailWords.askAfterSection(in: loader.detail.sections.map(\.id)),
                   UsablePartsEntry.isOffered(attemptId: loader.askAttemptId, outcome: run.outcomeKind) {
                    UsablePartsCard(loader: loader)
                }
                // Right under the story of what happened, where the question comes up.
                if section.id == JobDetailWords.askAfterSection(in: loader.detail.sections.map(\.id)), let attempt = loader.askAttemptId {
                    AskWhyCard(subject: .print(attempt: attempt), hub: { [weak app] in app?.hub },
                               title: JobDetailWords.askTitle(failed: run.outcomeKind == .failed),
                               suggestions: JobDetailWords.askSuggestions(failed: run.outcomeKind == .failed))
                }
            }
            if !loader.loaded { ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.top, 8) }
        }
        .fullScreenCover(isPresented: $watching) {
            // The existing playback screen, with its own tools (jump to a layer, step a frame). It plays one segment: the
            // one holding the first error, else the first.
            if let p = livePrinter, let cam = p.cameras.first {
                CameraFullScreenView(printer: p, camera: cam, jobId: JobsView.playbackSegment(of: run), openAtProblem: true)
            }
        }
    }
}

private struct PicturesProblemCard: View {
    let why: String
    let retry: (() -> Void)?

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text(why).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("jobPicturesProblem")
                if let retry {
                    Button("Try again", action: retry)
                        .ppSmall()
                        .accessibilityIdentifier("jobPicturesRetry")
                }
            }
        }
    }
}

extension JobDetail.Tone {
    var color: Color {
        switch self {
        case .neutral: return Theme.muted
        case .good: return Theme.success
        case .warning: return Theme.warning
        case .bad: return Theme.danger
        case .info: return Theme.info
        }
    }
}

// MARK: - Rows

private struct RowView: View {
    let row: JobDetail.Row
    let printerName: String?
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        switch row {
        case .fact(let label, let value): fact(label, value)
        case .filament(let slot, let type, let brand, let hex, let spool): filament(slot, type, brand, hex, spool)
        case .event(let at, let text, let tone): event(at, text, tone)
        case .note(let s):
            Text(s).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("jobNote")
        case .bed(let id, let status): BedCard(attemptId: id, status: status)
        }
    }

    @ViewBuilder private func fact(_ label: String, _ value: String) -> some View {
        let layout = type.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                                              : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
        layout {
            Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
            if !type.isAccessibilitySize { Spacer(minLength: 8) }
            Text(value).font(.ppBodyMedium).foregroundStyle(Theme.text)
                .multilineTextAlignment(type.isAccessibilitySize ? .leading : .trailing)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("jobFact-\(label)")
    }

    private func filament(_ slot: String?, _ type: String?, _ brand: String?, _ hex: String?, _ spool: String?) -> some View {
        let name = [brand, type].compactMap { $0 }.joined(separator: " ")
        let detail = [slot.map { "Slot \($0)" }, spool.map { "Spool \($0)" }].compactMap { $0 }.joined(separator: " · ")
        let colourWord = hex.flatMap(SwatchName.describe)
        return HStack(spacing: 12) {
            Circle().fill(Color(recordedHex: hex) ?? Theme.chartSurface)
                .overlay(Circle().strokeBorder(Theme.border, lineWidth: 1))
                .frame(width: 26, height: 26)
                .overlay { if hex == nil { LineIcon(name: .layers, size: 12, stroke: 1.6, color: Theme.muted) } }
            VStack(alignment: .leading, spacing: 1) {
                Text(name.isEmpty ? (colourWord.map { $0.prefix(1).uppercased() + $0.dropFirst() } ?? "Filament") : name)
                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                if !detail.isEmpty { Text(detail).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel([colourWord.map { "\($0)," }, name.isEmpty ? "filament" : name, detail].compactMap { $0 }
            .filter { !$0.isEmpty }.joined(separator: " "))
        .accessibilityIdentifier("jobFilament")
    }

    private func event(_ at: Date, _ text: String, _ tone: JobDetail.Tone) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Circle().fill(tone.color).frame(width: 8, height: 8)
            VStack(alignment: .leading, spacing: 1) {
                Text(text).font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                Text(JobDetailBuilder.dayTime(at)).font(.ppCaption).foregroundStyle(Theme.muted)
            }
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("jobEvent")
    }
}

extension Color {
    /// `#RRGGBB` as a colour, or nil for anything that is not exactly that. nil (not black) so a bad value draws as "no
    /// colour" rather than as a filament that was never recorded as black.
    init?(recordedHex hex: String?) {
        guard let hex else { return nil }
        let h = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        guard h.count == 6, let v = UInt32(h, radix: 16) else { return nil }
        self.init(red: Double((v >> 16) & 255) / 255, green: Double((v >> 8) & 255) / 255, blue: Double(v & 255) / 255)
    }
}

// MARK: - The picture and the rewind

/// The last picture the hub took is the finished plate; the slider walks back through the build from there. Pictures are
/// kept for a few days and then pruned, so an older print simply has no card.
private struct UsablePartsCard: View {
    @ObservedObject var loader: JobDetailLoader

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text("How many parts came out usable?").font(.ppBodyMedium).foregroundStyle(Theme.text)
                Stepper("Printed: \(loader.usableEntry.attempted)",
                        value: Binding(get: { loader.usableEntry.attempted }, set: { loader.setAttempted($0) }), in: 1...999)
                    .accessibilityIdentifier("usablePartsAttempted")
                Stepper("Usable: \(loader.usableEntry.usable)",
                        value: Binding(get: { loader.usableEntry.usable }, set: { loader.setUsable($0) }),
                        in: 0...loader.usableEntry.attempted)
                    .accessibilityIdentifier("usablePartsUsable")
                if let problem = loader.usableProblem {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                }
                Button(loader.savingUsable ? "Saving..." : "Save \(loader.usableEntry.sentence)") { Task { await loader.saveUsable() } }
                    .disabled(loader.savingUsable)
                    .accessibilityIdentifier("usablePartsSave")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("usablePartsCard")
    }
}

private struct PhotoCard: View {
    @ObservedObject var loader: JobDetailLoader
    let model: PlaybackModel
    let state: String
    let onFull: (() -> Void)?

    var body: some View {
        let entry = loader.currentPicture
        let last = model.entries.count - 1
        Card(padding: 0) {
            VStack(alignment: .leading, spacing: 0) {
                Color.clear.aspectRatio(16 / 9, contentMode: .fit)
                    .overlay {
                        // While the handle is moving the small picture is enough; the sharp one follows when it stops.
                        // Tapping opens it; turning the phone expands the print's RENDER (the header), not this photo.
                        HubImage(url: loader.scrubbing ? entry?.thumbUrl : entry?.frameUrl, contentMode: .fit,
                                 openTitle: JobDetailWords.photoCaption(state: state))
                    }
                    .clipped()
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(JobDetailWords.photoCaption(state: state))
                    .accessibilityIdentifier("jobPhoto")
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text(loader.photoIndex == last ? JobDetailWords.photoCaption(state: state) : "Part way through")
                            .font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("jobPhotoCaption")
                        Spacer()
                        if let e = entry {
                            Text([Format.clock(e.at), e.layer.map { "layer \($0)" }].compactMap { $0 }.joined(separator: " · "))
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    if model.entries.count > 1 {
                        Slider(value: Binding(get: { Double(loader.photoIndex) }, set: { loader.photoIndex = Int($0.rounded()) }),
                               in: 0...Double(last), step: 1) { loader.scrubbing = $0 }
                            .tint(Theme.mark)
                            .overlay(alignment: .top) { flagTicks }
                            .accessibilityLabel("Rewind through the build")
                            .accessibilityIdentifier("jobRewind")
                        HStack {
                            Text("Start").font(.ppCaption).foregroundStyle(Theme.muted)
                            Spacer()
                            if let p = model.indexOfFirstProblem() {
                                Button("First problem") { loader.photoIndex = p }
                                    .font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                                    .accessibilityIdentifier("jobFirstProblem")
                                Spacer()
                            }
                            Text("End").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    if let onFull {
                        Button("Watch it full screen", action: onFull)
                            .ppSmall()
                            .accessibilityIdentifier("jobWatchFull")
                    }
                }
                .padding(14)
            }
        }
    }

    /// Red ticks where the recorder flagged something, so the slider says where to look.
    private var flagTicks: some View {
        GeometryReader { g in
            ForEach(Array(model.flagTicks.filter { $0.flag.kind != .state }.enumerated()), id: \.offset) { _, t in
                Capsule().fill(Theme.danger).frame(width: 3, height: 10)
                    .position(x: 14 + (g.size.width - 28) * t.fraction, y: 0)
            }
        }
        .frame(height: 10).allowsHitTesting(false)
    }
}

// MARK: - The model

/// The model image: the real viewer's scene, drawn small and held still, so a tap opens the full viewer (turn, zoom, plate,
/// colours) instead of the card fighting the list for the finger. Nothing is shown when the hub cannot preview the file.
@MainActor
final class ModelThumbLoader: ObservableObject {
    enum Phase { case loading, ready(ModelPreview3MF), unavailable }
    @Published private(set) var phase: Phase = .loading

    func load(_ source: ModelSource, hub: HubAPI?) async {
        guard let hub else { phase = .unavailable; return }
        do {
            switch source {
            case .hubPath(let p, _): phase = .ready(try await hub.previewModel(path: p, adaptJob: nil))
            case .adaptJob(let j, _): phase = .ready(try await hub.previewModel(path: nil, adaptJob: j))
            case .localFile: phase = .unavailable
            }
        } catch { phase = .unavailable }
    }
}

/// "Files": the model this print was made from (or why none is known) and the state of its G-code. While the hub is still
/// getting the G-code this shows a progress bar and NEVER a "not available" line (`PrintFilesCardContent`).
private struct PrintFilesCard: View {
    let content: PrintFilesCardContent
    /// Set for a print that stopped or failed: opens the file the hub kept, so it can be looked at without a model.
    var openFile: (() -> Void)?

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                if let line = content.modelLine {
                    Text(line).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("jobFilesSource")
                }
                if let s = content.modelSentence {
                    Text(s).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier(content.modelLine == nil ? "jobFilesNoSource" : "jobFilesSourceSentence")
                }
                switch content.gcode {
                case .coming(let sentence, let progress):
                    VStack(alignment: .leading, spacing: 6) {
                        Text(sentence).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        if let progress { ProgressView(value: progress).tint(Theme.mark) } else { ProgressView().tint(Theme.mark) }
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("jobFilesFetching")
                case .settled(let sentence?):
                    Text(sentence).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("jobFilesGcode")
                case .settled(nil), nil:
                    EmptyView()
                }
                if let openFile {
                    SeeLayersButton(title: "Open file", identifier: "jobOpenFile", action: openFile)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("jobFilesCard")
    }
}

private struct ModelCard: View {
    let request: ModelViewRequest
    var layers: LayerRequest?
    let open: () -> Void
    var openLayers: (LayerRequest) -> Void = { _ in }
    @EnvironmentObject private var app: AppModel
    @StateObject private var loader = ModelThumbLoader()

    var body: some View {
        Card(padding: 0) {
            VStack(alignment: .leading, spacing: 0) {
                Group {
                    switch loader.phase {
                    case .loading: ProgressView().tint(Theme.mark)
                    case .unavailable: EmptyView()
                    case .ready(let m):
                        // Built off the main thread: this card sits on the page as it opens (audit).
                        let colours = m.parts.map(\.colour)
                        OffMainSceneView(key: request.source.name + "|\(m.parts.count)", build: {
                            ViewerScene.build(model: m, plate: nil, fit: .unknown, colours: colours, meshes: nil, layout: nil)
                        })
                            .allowsHitTesting(false)
                            .accessibilityHidden(true)
                    }
                }
                .frame(maxWidth: .infinity).frame(height: loader.phaseIsUnavailable ? 0 : 190)
                .background(Theme.surface)
                .clipped()
                HStack {
                    Text(request.source.name).font(.ppCaptionSemi).foregroundStyle(Theme.text).lineLimit(1)
                    Spacer()
                    if let layers { SeeLayersButton(title: "Layers", identifier: "jobSeeLayers") { openLayers(layers) } }
                    SeeModelButton(identifier: "jobSeeModel", action: open)
                }
                .padding(14)
            }
        }
        .contentShape(Rectangle())
        .onTapGesture(perform: open)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("jobModelCard")
        .task(id: request.id) { await loader.load(request.source, hub: app.hub) }
    }
}

extension ModelThumbLoader {
    var phaseIsUnavailable: Bool { if case .unavailable = phase { return true }; return false }
}

// MARK: - The bed

/// The bed as it was when this print began. Five states, and none of them draws a flat bed: only `captured` has a mesh, and
/// a reading the hub could not take is said in words.
private struct BedCard: View {
    let attemptId: String
    let status: BedMeshRecord.State
    @EnvironmentObject private var app: AppModel
    @State private var record: BedMeshRecord?
    @State private var failed = false
    @State private var open = false

    private var state: BedMeshRecord.State { record?.state ?? status }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            switch state {
            case .captured:
                if let mesh = record?.mesh {
                    BedMeshSceneView(mesh: mesh).frame(height: 170).allowsHitTesting(false)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .accessibilityLabel("A 3D view of the bed's flatness for this print.")
                        .accessibilityIdentifier("jobBedScene")
                    Text(mesh.summary).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("jobBedSummary")
                    Button("Turn it over") { open = true }
                        .ppSmall()
                        .accessibilityIdentifier("jobBedOpen")
                } else if failed {
                    words(BedWords.couldNotLoad)
                } else {
                    ProgressView().tint(Theme.mark).frame(maxWidth: .infinity)
                }
            case .unsupported: words(BedWords.unsupported)
            case .unreachable: words(BedWords.unreachable)
            case .failed: words(BedWords.failed)
            // The list said captured and the record disagrees: say the reading could not be loaded, never an empty card.
            case .notRecorded: words(BedWords.couldNotLoad)
            }
        }
        .task(id: attemptId) {
            guard status == .captured, let hub = app.hub else { return }
            do { record = try await hub.ledgerBedMesh(attemptId: attemptId) } catch { failed = true }
        }
        .sheet(isPresented: $open) {
            if let mesh = record?.mesh { RecordedBedScreen(mesh: mesh) }
        }
    }

    private func words(_ s: String) -> some View {
        Text(s).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("jobBedWords")
    }
}

/// What each state of the bed record says. None implies the bed was flat: not measuring is not the same as flat.
enum BedWords {
    static let unsupported = "This printer can't measure its bed, so there is no reading for this print. That is not the same as a flat bed."
    static let unreachable = "The hub couldn't reach the printer when this print began, so the bed wasn't read."
    static let failed = "The hub tried to read the bed when this print began and the reading failed."
    static let couldNotLoad = "The bed reading for this print couldn't be loaded just now."
}

/// The recorded mesh, in the same turn-it-over view as the live one.
private struct RecordedBedScreen: View {
    let mesh: BedMesh
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Card(padding: 0) { BedMeshSceneView(mesh: mesh).frame(height: 320) }
                    Card {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(mesh.summary).font(.ppBody).foregroundStyle(Theme.text)
                            Text("This is the bed as it was when the print began. The height is exaggerated so the shape is visible; the millimetres are real.")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                            if let p = mesh.profileName { Text("Profile: \(p)").font(.ppCaption).foregroundStyle(Theme.muted) }
                        }
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Bed for this print")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
        }
    }
}
