import SwiftUI
import UniformTypeIdentifiers

/// The file browser: Finder on the phone, driving the Mac's own folders through the hub.
///
/// The iOS system picker only ever shows the PHONE and the cloud apps installed on the phone. Google Drive,
/// Dropbox and OneDrive are on the MAC as synced folders, so the way to reach them is to browse the Mac. The hub
/// decides what may be seen (hub/printerpilot_hub/filebrowse.py); this screen draws what it is told and never
/// builds a path of its own. The phone and iCloud route stays, as one of the places.
@MainActor
final class MacFileBrowserModel: ObservableObject {
    enum Phase: Equatable {
        case loadingPlaces
        case ready
        /// The hub has no file routes, or could not be asked. Said in words, never an empty list.
        case unavailable(String)
    }

    @Published private(set) var phase: Phase = .loadingPlaces
    @Published private(set) var places: [FilePlace] = []
    @Published private(set) var listing: FileListing?
    @Published private(set) var place: FilePlace?
    @Published private(set) var loading = false
    /// Why the last open failed, in the hub's words. The previous folder stays on screen under it.
    @Published var problem: String?
    @Published var sort: FileSort = .name
    @Published var search = ""

    private let hubProvider: () -> HubAPI?

    init(hubProvider: @escaping () -> HubAPI?) { self.hubProvider = hubProvider }

    var entries: [FileEntry] {
        MacFileBrowserLogic.arranged(listing?.entries ?? [], sort: sort, query: search)
    }

    var crumbs: [MacFileBrowserLogic.Crumb] {
        guard let place, let listing else { return [] }
        return MacFileBrowserLogic.breadcrumb(placeName: place.name, placePath: place.path, current: listing.path)
    }

    func loadPlaces() async {
        guard let hub = hubProvider() else { phase = .unavailable("Connect a hub in Settings first."); return }
        do {
            places = try await hub.filePlaces()
            phase = .ready
        } catch HubError.notFound {
            phase = .unavailable("This hub can't show the files on your Mac yet. Update the hub on your Mac to browse them.")
        } catch {
            phase = .unavailable(Self.words(error))
        }
    }

    func open(place p: FilePlace) async {
        place = p
        await open(path: p.path)
    }

    func open(folder e: FileEntry) async { await open(path: e.path) }

    func open(path: String) async {
        guard let hub = hubProvider() else { return }
        loading = true
        defer { loading = false }
        do {
            let l = try await hub.listFolder(path: path)
            listing = l
            problem = nil
            search = ""
            // A link can land in another place, so the breadcrumb follows where the folder really is.
            if let p = MacFileBrowserLogic.place(containing: l.path, in: places) { place = p }
        } catch {
            problem = Self.words(error)
        }
    }

    /// Up one folder, or back to the list of places from the top of one.
    func up() async {
        if let parent = listing?.parent, place.map({ parent.hasPrefix($0.path) }) ?? false {
            await open(path: parent)
        } else {
            home()
        }
    }

    func home() {
        listing = nil; place = nil; problem = nil; search = ""
    }

    static func words(_ error: Error) -> String {
        if let f = error as? FilesFailure { return f.message }
        return HubStore.describe(error)
    }

    // MARK: Opening a file: the PrinterPilot folder question

    /// A file opened from outside the PrinterPilot folder, waiting for the customer to say what to do with it.
    struct Question: Identifiable, Equatable {
        var entry: FileEntry
        var options: [FolderOption]
        /// Why the customer is being asked again, when they answered for this file before.
        var note: String?
        var id: String { entry.path }
    }

    enum Resolution: Equatable {
        /// Go ahead with this file. Its path is where the hub says to work on it.
        case use(FileEntry)
        case ask(Question)
        case failed(String)
    }

    enum AnswerOutcome: Equatable {
        case done(FileEntry, notes: [String])
        case failed(String)
    }

    /// What opening this file means. The hub decides, and NOTHING is moved or copied here: the customer is asked
    /// first (`ask`), and only `answer` carries it out. A hub too old to have the folder behaves as before.
    func resolve(_ e: FileEntry) async -> Resolution {
        guard let hub = hubProvider() else { return .use(e) }
        do {
            let a = try await hub.openInFolder(path: e.path)
            if a.needsAnswer {
                return .ask(Question(entry: e, options: a.options ?? [], note: a.note))
            }
            return .use(e.relocated(to: a.path, name: a.name))
        } catch HubError.notFound {
            return .use(e)
        } catch {
            return .failed(Self.words(error))
        }
    }

    func answer(_ q: Question, _ choice: FolderChoice) async -> AnswerOutcome {
        guard let hub = hubProvider() else { return .failed("Connect a hub in Settings first.") }
        do {
            let c = try await hub.chooseForFile(path: q.entry.path, choice: choice)
            return .done(q.entry.relocated(to: c.path, name: c.name), notes: c.notes ?? [])
        } catch HubError.notFound {
            return .failed("Your hub can't do that yet. Update the PrinterPilot hub on your Mac.")
        } catch {
            return .failed(Self.words(error))
        }
    }
}

/// What the customer chose: a file on the Mac (the hub already has it) or one from this phone / iCloud Drive.
enum FileChoice: Hashable {
    case mac(FileEntry)
    case phone(URL)

    var name: String {
        switch self {
        case .mac(let e): return e.name
        case .phone(let u): return u.lastPathComponent
        }
    }
    var isGcode: Bool {
        switch self {
        case .mac(let e): return e.isGcode
        case .phone(let u): return ["gcode", "gco", "gc"].contains(u.pathExtension.lowercased())
        }
    }
}

/// What a chosen file turns into. A Mac file is already where the hub can read it, so the hub is handed its path and
/// nothing is sent. A phone file is added to the hub first, exactly as a shared one is, and the hub's copy is used.
@MainActor
enum FilePreparation {
    struct Failure: Error { var message: String }

    /// The hub-side path and display name for a chosen file.
    static func hubPath(for choice: FileChoice, hub: HubAPI) async throws -> (path: String, name: String) {
        switch choice {
        case .mac(let e):
            return (e.path, e.name)
        case .phone(let url):
            let origin = ModelOrigin(clientId: UUID().uuidString, kind: "file", filename: url.lastPathComponent)
            do {
                let item = try await hub.importModel(fileURL: url, origin: origin)
                guard let path = item.path else { throw Failure(message: "The hub did not keep that file. Try choosing it again.") }
                return (path, item.name)
            } catch HubError.notFound {
                throw Failure(message: "Your hub can't take files from this phone yet. Choose the file from your Mac instead.")
            } catch let f as Failure {
                throw f
            } catch {
                throw Failure(message: HubStore.describe(error))
            }
        }
    }
}

struct MacFileBrowser: View {
    @StateObject private var model: MacFileBrowserModel
    /// The title at the list of places. "Open a file" is what the Make tab's row is called.
    var title = "Open a file"
    /// Lets a caller that only wants Mac files (a G-code file for the queue, say) hide the phone route.
    var allowPhone = true
    /// What can be chosen. Everything else is shown dimmed, so the folder still looks like the folder.
    var accepts: (FileEntry) -> Bool = { $0.isModel }
    let onChoose: (FileChoice) -> Void

    @State private var pickingFromPhone = false
    @State private var phoneProblem: String?
    /// The file whose fate the customer is being asked about. Nothing has happened to it yet.
    @State private var question: MacFileBrowserModel.Question?

    init(hubProvider: @escaping () -> HubAPI?, title: String = "Open a file", allowPhone: Bool = true,
         accepts: @escaping (FileEntry) -> Bool = { $0.isModel }, onChoose: @escaping (FileChoice) -> Void) {
        _model = StateObject(wrappedValue: MacFileBrowserModel(hubProvider: hubProvider))
        self.title = title
        self.allowPhone = allowPhone
        self.accepts = accepts
        self.onChoose = onChoose
    }

    /// 3MF, STL, STEP, OBJ and G-code: what the system picker is asked for. The phone route is unchanged.
    private var phoneTypes: [UTType] {
        ["3mf", "stl", "step", "stp", "obj", "gcode"].compactMap { UTType(filenameExtension: $0) } + [.item]
    }

    var body: some View {
        Group {
            if model.listing != nil {
                folderView
            } else {
                placesView
            }
        }
        .ppScreen()
        // Inside a folder the Back button goes UP one folder; the system's would leave the browser altogether.
        .navigationBarBackButtonHidden(model.listing != nil)
        .task { if model.phase == .loadingPlaces { await model.loadPlaces() } }
        .sheet(item: $question) { q in
            FolderQuestionSheet(question: q, model: model) { entry in
                question = nil
                onChoose(.mac(entry))
            }
            .presentationDetents([.large])
        }
        .fileImporter(isPresented: $pickingFromPhone, allowedContentTypes: phoneTypes) { result in
            switch result {
            case .success(let url):
                // A picked file lives outside the app's sandbox, so the security scope is held while it is read.
                if url.startAccessingSecurityScopedResource() {
                    phoneProblem = nil
                    onChoose(.phone(url))
                } else {
                    phoneProblem = "That file could not be opened. Try copying it into Files first."
                }
            case .failure(let e):
                phoneProblem = e.localizedDescription
            }
        }
    }

    // MARK: Places

    private var placesView: some View {
        List {
            switch model.phase {
            case .loadingPlaces:
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).listRowBackground(Color.clear)
            case .unavailable(let why):
                MessageCard(icon: .workbench, title: "Your Mac's files aren't available", message: why)
                    .listRowBackground(Color.clear).listRowSeparator(.hidden)
                    .accessibilityIdentifier("fileBrowserUnavailable")
                Button("Try again") { Task { await model.loadPlaces() } }
                    .ppPrimary().listRowBackground(Color.clear).listRowSeparator(.hidden)
            case .ready:
                // THE PRINTERPILOT FOLDER IS THE TOP OPTION, above Desktop, Downloads and the cloud drives. The hub lists
                // it first; it is also drawn first here whatever order it arrives in.
                let pinned = model.places.filter { $0.id == MacFileBrowserLogic.folderPlaceId }
                let mac = model.places.filter { !$0.isCloud && $0.id != MacFileBrowserLogic.folderPlaceId }
                let cloud = model.places.filter { $0.isCloud }
                if !pinned.isEmpty {
                    Section("Your PrinterPilot folder") {
                        ForEach(pinned) { placeRow($0, symbol: "tray.full") }
                        Text("Everything you open, download or make is kept here until you delete it.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("printerPilotFolderNote")
                    }
                }
                Section("On your Mac") {
                    ForEach(mac) { placeRow($0, symbol: symbol(for: $0)) }
                }
                Section("Cloud drives on your Mac") {
                    ForEach(cloud) { placeRow($0, symbol: "cloud") }
                    if let note = MacFileBrowserLogic.missingCloudNote(places: model.places) {
                        Text(note).font(.ppCaption).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("cloudDrivesMissingNote")
                    }
                }
            }
            if allowPhone {
                Section("On this iPhone") {
                    Button { pickingFromPhone = true } label: {
                        rowLabel(symbol: "iphone", title: MacFileBrowserLogic.phonePickerTitle, detail: nil, chevron: true)
                    }
                    .accessibilityIdentifier("placePhone")
                    Text(MacFileBrowserLogic.googleDrivePhoneHint).font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("placePhoneHint")
                    if let phoneProblem {
                        Text(phoneProblem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                    }
                }
            }
            if let problem = model.problem {
                Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                    .accessibilityIdentifier("fileBrowserProblem")
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }

    private func symbol(for p: FilePlace) -> String {
        switch p.id {
        case "desktop": return "menubar.dock.rectangle"
        case "downloads": return "arrow.down.circle"
        case "documents": return "doc"
        case "home": return "house"
        case MacFileBrowserLogic.folderPlaceId: return "tray.full"
        default: return "folder"
        }
    }

    private func placeRow(_ p: FilePlace, symbol: String) -> some View {
        Button { Task { await model.open(place: p) } } label: {
            rowLabel(symbol: symbol, title: p.name, detail: nil, chevron: true)
        }
        .accessibilityIdentifier("place-\(p.id)")
    }

    // MARK: A folder

    private var folderView: some View {
        List {
            Section {
                breadcrumb
                if let problem = model.problem {
                    Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                        .accessibilityIdentifier("fileBrowserProblem")
                }
            }
            .listRowBackground(Color.clear)
            let shown = model.entries
            if shown.isEmpty {
                Text(model.search.isEmpty ? "Nothing in this folder." : "Nothing here matches \"\(model.search)\".")
                    .font(.ppCaption).foregroundStyle(Theme.muted).listRowBackground(Color.clear)
                    .accessibilityIdentifier("fileBrowserEmpty")
            }
            ForEach(shown) { e in entryRow(e) }
            if model.listing?.truncated == true {
                Text("This folder is very large, so only the first part is shown. Use the search box or open a subfolder.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).listRowBackground(Color.clear)
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .searchable(text: $model.search, prompt: "Search this folder")
        .overlay { if model.loading { ProgressView().tint(Theme.mark) } }
        .navigationTitle(model.listing?.name ?? "Files")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                Button { Task { await model.up() } } label: { Label("Back", systemImage: "chevron.left") }
                    .accessibilityIdentifier("fileBrowserBack")
            }
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Picker("Sort by", selection: $model.sort) {
                        ForEach(FileSort.allCases) { Text($0.label).tag($0) }
                    }
                } label: { Label("Sort", systemImage: "arrow.up.arrow.down") }
                    .accessibilityIdentifier("fileBrowserSort")
            }
        }
    }

    private var breadcrumb: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                Button { model.home() } label: { Text("Places").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong) }
                    .accessibilityIdentifier("crumb-places")
                ForEach(model.crumbs) { crumb in
                    Image(systemName: "chevron.right").font(.caption2).foregroundStyle(Theme.muted)
                    Button { Task { await model.open(path: crumb.path) } } label: {
                        Text(crumb.name).font(.ppCaptionSemi)
                            .foregroundStyle(crumb.path == model.listing?.path ? Theme.text : Theme.mark)
                    }
                }
            }
        }
        .accessibilityIdentifier("fileBrowserCrumbs")
    }

    @ViewBuilder private func entryRow(_ e: FileEntry) -> some View {
        let look = MacFileBrowserLogic.row(for: e, accepts: accepts)
        let detail = [MacFileBrowserLogic.sizeText(e.size), e.modified.map { Format.relative($0) }]
            .compactMap { $0 }.joined(separator: " · ")
        Button {
            if e.isDir { Task { await model.open(folder: e) } } else { Task { await tapped(e) } }
        } label: {
            rowLabel(symbol: e.isDir ? "folder" : (e.isModel ? "cube" : "doc"), title: e.name,
                     detail: detail.isEmpty ? nil : detail,
                     // EVERY row that can be tapped shows the chevron, files as well as folders. It was folders
                     // only, so a file row had no cue that it opened anything.
                     chevron: look.tappable,
                     picture: look.wantsPicture ? e : nil)
                .opacity(look.dimmed ? 0.4 : 1)
        }
        .disabled(!look.tappable)
        .accessibilityIdentifier("file-\(e.name)")
    }

    /// Opening a file asks the hub what that means. Inside the PrinterPilot folder, or answered before, it just
    /// opens; from anywhere else the customer is asked first, with each answer's consequence on screen.
    private func tapped(_ e: FileEntry) async {
        switch await model.resolve(e) {
        case .use(let entry): model.problem = nil; onChoose(.mac(entry))
        case .ask(let q): question = q
        case .failed(let why): model.problem = why
        }
    }

    private func rowLabel(symbol: String, title: String, detail: String?, chevron: Bool,
                          picture: FileEntry? = nil) -> some View {
        HStack(spacing: 12) {
            if let picture {
                // THE MODEL'S OWN PICTURE, the same tile the PrinterPilot folder list uses. The hub supplies one for
                // every G-code, 3MF and STL (embedded, or drawn by the hub), so a column of generic cubes is
                // only what shows until a picture arrives, never a permanent state.
                //
                // `opens: false`: THE WHOLE ROW IS THE TAP. This tile sits inside the row's Button, and that Button is
                // what asks "Where should it live?" for a file outside the PrinterPilot folder (`tapped`). #170 gave
                // every picture its own tap, which on this row opened the 3D viewer straight from the thumbnail, so a
                // thumb landing on the picture (the first place it goes) skipped the question entirely and the file was
                // worked on wherever it lay, unasked. Same rule as every other picture inside a row Button.
                FilePicture(request: .file(path: picture.path, kind: picture.kind), width: 44, opens: false)
            } else {
                Image(systemName: symbol).frame(width: 26).foregroundStyle(Theme.markStrong)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                if let detail { Text(detail).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            Spacer(minLength: 0)
            if chevron { Image(systemName: "chevron.right").font(.caption).foregroundStyle(Theme.muted) }
        }
        .contentShape(Rectangle())
    }
}

/// "Where should this file live?" Asked when a file is opened from outside the PrinterPilot folder. The user's three
/// answers, in his words, each with what it will DO written out BEFORE the customer chooses (the hub writes the text, so a
/// name clash is forecast too). Nothing has been moved or copied while this is on screen.
struct FolderQuestionSheet: View {
    let question: MacFileBrowserModel.Question
    @ObservedObject var model: MacFileBrowserModel
    /// Called with the file at the place the hub says to work on it.
    let onDone: (FileEntry) -> Void

    private enum Stage: Equatable {
        case asking
        case working(FolderChoice)
        case done(FileEntry, notes: [String])
    }
    @State private var stage: Stage = .asking
    @State private var problem: String?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(question.entry.name).font(.ppTitle).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("folderQuestionName")
                    Text("This file is not in your PrinterPilot folder. What should happen to it?")
                        .font(.ppBody).foregroundStyle(Theme.text)
                    if let note = question.note {
                        Text(note).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                    }
                    switch stage {
                    case .done(let entry, let notes):
                        doneView(entry, notes)
                    default:
                        ForEach(question.options) { o in optionButton(o) }
                        if let problem {
                            Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                                .accessibilityIdentifier("folderQuestionProblem")
                        }
                        Text("Your answer is remembered for this file. You can change it later from the Make tab.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                        // Not an answer: nothing is moved, copied or remembered.
                        Button("Not now") { dismiss() }
                            .font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                            .disabled(isWorking)
                            .accessibilityIdentifier("folderQuestionNotNow")
                    }
                }
                .padding(16)
            }
            .ppScreen()
            .navigationTitle("Where should it live?")
            .navigationBarTitleDisplayMode(.inline)
            .interactiveDismissDisabled(isWorking)
        }
    }

    private var isWorking: Bool { if case .working = stage { return true } else { return false } }

    private func optionButton(_ o: FolderOption) -> some View {
        let choice = FolderChoice(rawValue: o.choice)
        let busy = isWorking
        return Button {
            guard let choice else { return }
            Task { await choose(choice) }
        } label: {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text(o.title).font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                        Spacer(minLength: 0)
                        if case .working(let c) = stage, c.rawValue == o.choice { ProgressView().tint(Theme.mark) }
                    }
                    Text(o.consequence).font(.ppCaption).foregroundStyle(Theme.text)
                        .multilineTextAlignment(.leading)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(busy || choice == nil)
        .accessibilityIdentifier("folderChoice-\(o.choice)")
    }

    private func doneView(_ entry: FileEntry, _ notes: [String]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(notes, id: \.self) { n in
                Text(n).font(.ppBody).foregroundStyle(Theme.text).accessibilityIdentifier("folderQuestionNote")
            }
            Button("Continue") { onDone(entry) }
                .ppPrimary()
                .accessibilityIdentifier("folderQuestionContinue")
        }
    }

    private func choose(_ choice: FolderChoice) async {
        problem = nil
        stage = .working(choice)
        switch await model.answer(question, choice) {
        case .done(let entry, let notes):
            // Said before moving on, never swallowed: a name clash means the file has a different name than the
            // customer expects, and "nothing was replaced" is something they should read.
            if notes.isEmpty { onDone(entry) } else { stage = .done(entry, notes: notes) }
        case .failed(let why):
            stage = .asking
            problem = why
        }
    }
}
