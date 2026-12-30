import SwiftUI

/// THE CUSTOMER'S PRINTERPILOT FOLDER. Everything in it, with the dates they can sort by.
///
/// Shown ONE file where he had twenty-four:
///
/// WHY HE SAW ONE. The old screen read `GET /v1/folder/recents`, a record of files OPENED THROUGH PRINTERPILOT,
/// and his `folder_state.json` held exactly one entry -- a file the Library had opened, not even one of his
/// models. His 24 models were copied into the folder with Finder, so nothing ever "opened" them, so nothing ever
/// recorded them, so no amount of sorting could have shown them. A list that can only show what it was TOLD
/// about will show one file again.
///
/// So this screen lists THE FOLDER (`GET /v1/folder/files`). It cannot under-report what the folder holds,
/// because the folder is the source. That is the fix; the sorting is the feature he asked for on top of it.
///
/// This view is also the one `make/two-doors` points its "Open something that exists" door at. It takes no
/// bindings from that screen and owns all its own state, so the door is one `PilotFolderView()`.
@MainActor
final class PilotFolderModel: ObservableObject {
    @Published private(set) var listing: PilotFolder = .empty
    @Published private(set) var loading = true
    /// Why there is nothing to show, in words. Never a silent empty list.
    @Published private(set) var note: String?
    @Published var search = ""
    @Published var sort: PilotFileSort = .modified
    /// What went wrong with a rename or a delete. Said on screen, never swallowed.
    @Published var problem: String?
    /// What HAPPENED, where the customer needs to know: a delete says where the file went, because "deleted" and
    /// "in your Trash" are different promises and only one of them is true.
    @Published var notice: String?

    var visible: [PilotFile] { PilotFolderLogic.arranged(listing.items, sort: sort, query: search) }

    /// Every file in the folder, SEARCH IGNORED. What the list is CAPABLE of showing, which is what the host
    /// below it needs: typing in the search box must not push the files it filters out into a second list.
    var visibleUnsearched: [PilotFile] { listing.items }

    /// What the list says when it has nothing in it. The three reasons are different and are never conflated: an
    /// empty folder is not a hub that cannot answer, and neither is a search that matched nothing.
    var emptyText: String? {
        guard !loading, note == nil, visible.isEmpty else { return nil }
        if !search.trimmingCharacters(in: .whitespaces).isEmpty {
            return "No file in your PrinterPilot folder matches \"\(search)\"."
        }
        return "Your PrinterPilot folder is empty. Anything you open, download or build turns up here."
    }

    /// The hub is passed IN rather than captured in `init`, so `PilotFolderView()` takes no arguments and the
    /// Make screen's "Open something that exists" door is one `PilotFolderView()`. A view cannot read its
    /// environment in `init`, and a provider closure built there would capture a nil hub on first launch and keep
    /// reporting "connect your hub" after one was connected.
    func load(hub: HubAPI?) async {
        guard let hub else {
            listing = .empty; note = "Connect your hub in Settings to see your files."; loading = false; return
        }
        do {
            listing = try await hub.folderFiles()
            note = nil
        } catch HubError.notFound {
            // An older hub has `/recents` but not `/files`. Say which, and say what to do: a bare empty list here
            // is exactly the silence that made one file look like lost work.
            listing = .empty
            note = "Your hub can't list your PrinterPilot folder yet. Update the PrinterPilot hub on your Mac."
        } catch let f as FilesFailure {
            listing = .empty
            note = f.message
        } catch {
            listing = .empty
            note = "Couldn't read your PrinterPilot folder. Pull down to try again."
        }
        loading = false
    }

    // MARK: Renaming and deleting, on the file itself
    //
    // These arrived with the Make screen's Library listing. -- so swipe-to-delete and long-press rename, which were the
    // Library listing's and nothing else's, had to come to the folder or the collapse would have cost him two working
    // features.
    //
    // THE ROW IS NOT TAKEN OFF THE SCREEN UNTIL THE MAC AGREES, in both. A row that vanishes first is a file the
    // customer believes is gone and which is back on the next refresh.

    /// Puts one file in the Mac's Trash. The hub's own sentence about where it went is what the customer reads:
    /// paraphrasing it as "deleted" would be the one wrong word in it.
    func delete(_ file: PilotFile, hub: HubAPI?) async {
        guard let hub else { problem = Self.noHub; return }
        do {
            let out = try await hub.deleteFolderFile(path: file.path)
            listing.items.removeAll { $0.path == file.path }
            notice = out.note ?? "\(out.name) is in your Mac's Trash."
        } catch {
            problem = PilotFolderLogic.editProblem(error, verb: "delete", name: file.name)
        }
    }

    /// Renames one file. On success the row carries the new name AND the new path: the path is what the viewer,
    /// the layer preview and the adapt flow are handed, so a row left holding the old one would look renamed and
    /// then fail to open.
    func rename(_ file: PilotFile, to name: String, hub: HubAPI?) async {
        guard let hub else { problem = Self.noHub; return }
        do {
            let out = try await hub.renameFolderFile(path: file.path, to: name)
            if let i = listing.items.firstIndex(where: { $0.path == file.path }) {
                listing.items[i].name = out.name
                listing.items[i].path = out.path
            } else {
                await load(hub: hub)
            }
            if let note = out.notes?.first, !note.isEmpty { notice = note }
        } catch {
            problem = PilotFolderLogic.editProblem(error, verb: "rename", name: file.name)
        }
    }

    private static let noHub = "Connect your hub in Settings first. Your files live on your Mac."
}

struct PilotFolderView: View {
    @EnvironmentObject private var app: AppModel
    @StateObject private var model = PilotFolderModel()
    /// The file whose details are open.
    @State private var selected: PilotFile?
    /// The file open in the 3D viewer, and the G-code file whose layers are open. Both were buttons on the
    /// Library row and are buttons on this row now; they take a PATH, which this list has for every file.
    @State private var viewing: ModelViewRequest?
    @State private var layers: LayerRequest?
    /// The file being renamed, and the one the customer is being asked to confirm deleting.
    @State private var renaming: PilotFile?
    @State private var deleting: PilotFile?


    /// WHETHER THIS VIEW BRINGS ITS OWN SCROLL VIEW, and the one thing a host has to get right.
    ///
    /// `true` (the default) for a screen of its own: 24 cards in a bare `VStack` cannot be scrolled past the
    /// first screenful, which would hide most of the folder -- the exact complaint being fixed.
    ///
    /// `false` when the HOST ALREADY SCROLLS. The Make tab's third door renders its contents INLINE inside
    /// `MakeView`'s own `ScrollView`, and nesting one scroll view in another gives the inner one an unbounded
    /// height and scrolling that fights itself. So the door passes `scrolls: false` and the rows join the
    /// outer scroll, which is also why the sort control and the search box below are INLINE rather than
    /// `.toolbar` and `.searchable`: those attach to the enclosing `NavigationStack`, so from inside the door
    /// they would silently add a sort button and a search bar to the Make tab's own navigation bar.
    ///
    /// Pull-to-refresh belongs to whichever scroll view is real, so it is only here in the `true` case. Embedded,
    /// the list loads on appear, and the door is removed and re-added each time it is opened, so opening it is
    /// always a fresh read.
    var scrolls: Bool = true

    /// Changed by a host that scrolls (the Make tab's pull-down) to make the list read the folder again.
    var reload: Int = 0

    /// The PATH of the row a `printerpilot://open?id=` link pointed at, briefly tinted.
    ///
    /// A path and not a Library id, because this list is the FOLDER and a folder has no ids. `MakeView` does the
    /// translation (`MakeOpenLink`): it has the Library listing, so it turns the link's id into the `path` the
    /// hub gave that model, and a model whose file is in this folder is a row here rather than a row of its own.
    var highlight: String?

    /// The PATHS of files that have just arrived and been added, so a row that is seconds old says so.
    ///
    /// The user's share-sheet arrivals used to be a "Just added" SECTION of their own in the Library listing. The hub puts
    /// an added file in this folder (`library.LibraryStore._place`), so the row is now one of these, and the marker has to
    /// come with it or "Added to your Library" would be followed by a screen that looks unchanged. Paths and not ids,
    /// passed in by `MakeView`: this view does not read `ArrivalsModel`, so it still renders with nothing injected but that
    /// model.
    var justAdded: Set<String> = []

    /// THE PATHS THIS LIST IS ACTUALLY SHOWING, reported back to the host. `nil` means "I have not read the
    /// folder yet, or could not".
    ///
    /// WHY THE HOST CANNOT WORK THIS OUT FOR ITSELF, and why guessing cost a model. `MakeView` lists, below
    /// this, the Library entries that are NOT files in this folder, and its first cut decided that from the
    /// hub's `location` field alone. An independent review found the gap: the Library accepts STEP, STP and OBJ
    /// and puts them in this folder with `location: "folder"`, a file saved into a SUB-folder of it is
    /// registered the same way, and a folder too large to list sets `truncated` -- so in each case the entry
    /// claimed to be here, was not drawn here, and was dropped from the list below as well. A model visible on
    /// neither list.
    ///
    /// The listing itself is the only thing that knows what it draws, so it says. Whatever it does not draw, the
    /// host draws, which fails towards SHOWING a model twice rather than losing one.
    var onShown: ((Set<String>?) -> Void)?

    var body: some View {
        Group {
            if scrolls {
                ScrollView {
                    content
                        .padding(.horizontal, Theme.pad)
                        .padding(.bottom, 24)
                }
                .refreshable { await model.load(hub: app.hub); report() }
            } else {
                content
            }
        }
        .task(id: reload) { await model.load(hub: app.hub); report() }
        // Covers a LOCAL change as well as a load: a row deleted or renamed here changes what this list shows,
        // and the host's own list has to follow or the model just removed turns up below.
        .onChange(of: model.listing) { _, _ in report() }
        .sheet(item: $selected) { file in
            PilotFileSheet(file: file) { await model.load(hub: app.hub) }
                .environmentObject(app.lists)
        }
        .sheet(item: $viewing) { r in ModelViewerSheet(source: r.source, preferredPrinterId: r.printerId, plateOf: r.plate) }
        .layersSheet($layers)
        .sheet(item: $renaming) { f in
            // The ending is NOT in the field: it says what kind of file it is, the hub keeps it whatever is
            // typed, and offering it for editing would invite the one change that is then refused.
            RenameModelSheet(name: PilotFolderLogic.renameStart(f.name)) { newName in
                renaming = nil
                Task { await model.rename(f, to: newName, hub: app.hub) }
            } onCancel: { renaming = nil }
        }
        // CONFIRM FIRST, AND SAY WHERE IT GOES. The file leaves the folder, so the message names it and names
        // the Trash: the customer should know the undo before they answer, not discover it afterwards.
        .confirmationDialog("Delete \(deleting?.name ?? "this file")?",
                            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                            titleVisibility: .visible) {
            Button("Move to Trash", role: .destructive) {
                if let f = deleting { deleting = nil; Task { await model.delete(f, hub: app.hub) } }
            }
            Button("Keep it", role: .cancel) { deleting = nil }
        } message: {
            Text("It goes to your Mac's Trash, so you can put it back from there if you change your mind.")
        }
        .alert("Done", isPresented: Binding(get: { model.notice != nil },
                                            set: { if !$0 { model.notice = nil } })) {
            Button("OK") { model.notice = nil }
        } message: {
            Text(model.notice ?? "")
        }
        .alert("That didn't work", isPresented: Binding(get: { model.problem != nil },
                                                        set: { if !$0 { model.problem = nil } })) {
            Button("OK") { model.problem = nil }
        } message: {
            Text(model.problem ?? "")
        }
    }

    /// Tells the host what this list is showing. A folder that is still loading, or that the hub could not be
    /// asked about, reports `nil` rather than an empty set: "nothing is in the folder" and "I do not know what
    /// is in the folder" are different, and answering the first when you mean the second would move every model
    /// into the host's list for as long as the hub was unreachable.
    private func report() {
        guard let onShown else { return }
        if model.loading || model.note != nil {
            onShown(nil)
        } else {
            onShown(Set(model.visibleUnsearched.map(\.path)))
        }
    }

    @ViewBuilder private var content: some View {
        VStack(spacing: 10) {
            if model.loading && model.listing.items.isEmpty {
                // A screen of its own can afford to centre the spinner; inside the door it sits in a column of
                // other rows, where 60pt of air reads as a layout fault rather than as loading.
                ProgressView().tint(Theme.mark).padding(.top, scrolls ? 60 : 12)
            } else if let note = model.note {
                MessageCard(icon: .workbench, title: "Can't show your folder", message: note)
                    .accessibilityIdentifier("folderNote")
            } else {
                header
                if model.listing.items.count > PilotFolderLogic.searchWorthwhileAbove { searchBox }
                ForEach(model.visible) { file in
                    // SWIPE TO DELETE, LONG PRESS TO RENAME, exactly as the Library listing had them. Both go through the
                    // hub, which owns the file; neither happens without a confirmation. "Trash" and not "Delete" on the
                    // button: it IS what the gesture does, and a word that promises less than it delivers is the right
                    // way round.
                    SwipeToDelete(title: "Trash", identifier: "folderDelete-\(file.name)",
                                  action: { deleting = file }) {
                        Button { selected = file } label: { row(file) }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("folderFile-\(file.name)")
                            .contextMenu {
                                Button { renaming = file } label: { Label("Rename", systemImage: "pencil") }
                                Button {
                                    viewing = ModelViewRequest(source: .hubPath(file.path, name: file.name))
                                } label: { Label("See it in 3D", systemImage: "cube") }
                                Button(role: .destructive) { deleting = file } label: {
                                    Label("Move to Trash", systemImage: "trash")
                                }
                            }
                    }
                    .id("folderRow-\(file.path)")
                }
                if let empty = model.emptyText {
                    Text(empty).font(.ppCaption).foregroundStyle(Theme.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("folderEmpty")
                }
                if let fn = PilotFolderLogic.folderNote(model.listing) {
                    Text(fn).font(.ppCaption).foregroundStyle(Theme.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("folderSubfolderNote")
                }
            }
        }
    }

    /// The count, said plainly, because the count IS the thing that was wrong: 24 files reading "24 files" is how
    /// he can tell at a glance that nothing has gone missing. The sort control sits beside it rather than in the
    /// navigation bar, so it is the same control whether this view owns the screen or sits behind the door.
    private var header: some View {
        HStack(alignment: .firstTextBaseline) {
            SectionLabel(PilotFolderLogic.countText(model.listing))
                .accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier("folderCount")
            Spacer(minLength: 8)
            Menu {
                Picker("Sort", selection: $model.sort) {
                    ForEach(PilotFileSort.allCases) { Text($0.label).tag($0) }
                }
            } label: {
                HStack(spacing: 4) {
                    Text(model.sort.label).font(.ppCaptionSemi)
                    Image(systemName: "arrow.up.arrow.down").font(.caption2)
                }
                .foregroundStyle(Theme.markStrong)
            }
            .accessibilityLabel("Sort files by")
            .accessibilityIdentifier("folderSort")
        }
    }

    /// Only once there are enough files for finding one by eye to be the slower option. The user has four models whose names
    /// begin "Robin" and three beginning "Owl_", so this earns its place on his folder and would be clutter on a folder of
    /// three.
    private var searchBox: some View {
        HStack(spacing: 6) {
            LineIcon(name: .search, size: 14, stroke: 1.8, color: Theme.muted)
            TextField("Search your files", text: $model.search)
                .textFieldStyle(.plain)
                .font(.ppCaption)
                .autocorrectionDisabled()
                .accessibilityIdentifier("folderSearch")
            if !model.search.isEmpty {
                Button { model.search = "" } label: {
                    LineIcon(name: .x, size: 12, stroke: 2, color: Theme.muted)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Clear the search")
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(Theme.chartSurface, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    /// Colours for a note's tone. Orange and not yellow for a warning: yellow text on a white card cannot be read.
    static func colour(_ t: PilotFolderLogic.VerdictTone) -> Color {
        switch t {
        case .good: return Theme.success
        case .warn: return Theme.external
        case .bad: return Theme.danger
        case .info: return Theme.muted
        }
    }

    private func row(_ f: PilotFile) -> some View {
        let fresh = justAdded.contains(f.path)
        return Card(padding: 10, fill: f.path == highlight || fresh ? Theme.tintMark : Theme.surface) {
            VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                FilePicture(request: .file(path: f.path, kind: f.kind), width: 44, opens: false)
                VStack(alignment: .leading, spacing: 3) {
                    // ONE NAME PER FILE (`PrintName`), wrapping at word boundaries. The pills sit UNDER the name, never beside
                    // it: beside it they squeezed the name to a few characters ("Robin_SU PPORTS_v…").
                    let n = PrintName.of(file: f.name)
                    PrintTitleLines(title: n.title, detail: n.detail)
                    if PilotFolderLogic.isBestPick(f) || fresh {
                        HStack(spacing: 6) {
                            if PilotFolderLogic.isBestPick(f) {
                                Pill(text: PilotFolderLogic.bestPickText).fixedSize().accessibilityIdentifier("bestPickPill-\(f.name)")
                            }
                            if fresh { Pill(text: "Just added").fixedSize().accessibilityIdentifier("justAddedPill-\(f.name)") }
                        }
                    }
                    Text(PilotFolderLogic.detail(f, sort: model.sort))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                    // WHICH FILE IS THE GOOD ONE, in the hub's own words. Shown only when the hub said something:
                    // a file it knows nothing about gets no line, not a reassuring one.
                    if let note = PilotFolderLogic.verdictLine(f) {
                        Text(note.text)
                            .font(.ppCaptionSemi).foregroundStyle(Self.colour(note.tone))
                            .lineLimit(3).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("folderVerdict-\(f.name)")
                    }
                }
                Spacer(minLength: 0)
                // "SEE IT IN 3D" AND THE LAYER PREVIEW, both of which were buttons on the Library row and had
                // no other home. They take a path and this list has one for every file, so neither needed a
                // hub change -- unlike rename and delete above.
                VStack(alignment: .trailing, spacing: 6) {
                    SeeModelButton(identifier: "folderSeeModel-\(f.name)") {
                        viewing = ModelViewRequest(source: .hubPath(f.path, name: f.name))
                    }
                    // Only a G-code file HAS layers; `LayerRequest` returns nil for anything else, so a 3MF row
                    // simply does not offer it rather than offering a button that cannot work.
                    if let r = LayerRequest(path: f.path, name: f.name) {
                        SeeLayersButton(identifier: "folderLayers-\(f.name)") { layers = r }
                    }
                }
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
            // THE SLICER SETTINGS AND CAD OPTIONS, ON THE ROW. Same two controls, same place as the viewer; opening them never
            // slices.
            FileToolsBar(source: FileToolsRoute.source(path: f.path, name: f.name), name: f.name, compactOnly: true)
            // HOW MANY FIT, as one quiet line (nothing for G-code or a file that is not a model).
            FitsSummaryView(path: f.path, name: f.name, version: PilotFolderLogic.fitsVersion(f), compact: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}

/// One file: its picture, both dates in full, and what can be done with it.
struct PilotFileSheet: View {
    let file: PilotFile
    /// Called after a save, so the list behind this sheet is already right when it closes.
    let onChanged: () async -> Void

    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var lists: ListsModel
    /// The Library model behind this file, once found, for "Add to list" and "Add to queue".
    @State private var listSubject: ListSubject?
    @State private var queueSubject: ListSubject?
    @State private var addProblem: String?

    /// ONE sheet, not two. Two `.sheet` modifiers on the same view do not reliably both work -- `MakeView` has a
    /// comment about hitting exactly this -- and "edit, then offer to save the result" is inherently sequential,
    /// so it is one presentation that changes what it shows.
    private enum Step: Identifiable {
        case editing(AdaptFlowModel)
        case saving(FileEdit)

        var id: String {
            switch self {
            case .editing(let m): return "edit-\(m.id)"
            case .saving(let e): return "save-" + e.id
            }
        }
    }

    /// A folder file is a Library model too, found by its path. Said in words when it is not (the hub keeps lists and queues by
    /// Library id, so a file the Library does not know cannot go on one).
    private func findLibraryModel(_ then: (ListSubject) -> Void) async {
        addProblem = nil
        guard let hub = app.hub else { addProblem = "Connect your hub in Settings first. Your lists live on your Mac."; return }
        if let item = (try? await hub.library())?.first(where: { $0.path == file.path }) {
            then(.library(id: item.id, title: item.name))
        } else {
            addProblem = "The Library does not know this file yet, so it cannot go on a list or a queue. Open it in Make once, then try again."
        }
    }

    @State private var step: Step?
    /// What the hub says about this file when it is G-code (`GET /v1/files/gcode`). Nil for anything else, and for a
    /// hub too old to know the route: the sheet then simply has no G-code section.
    @State private var gcode: GcodeInfo?
    @State private var addingToQueue = false
    /// The flow that is open, held separately because `.sheet(item:onDismiss:)` clears `step` BEFORE `onDismiss`
    /// runs, so by then there is nothing left to read the result from. `MakeView` carries its hand-over the same
    /// way for the same reason. Nil once the editor has been dealt with, which is how closing the SAVE sheet is
    /// told apart from closing the editor.
    @State private var editor: AdaptFlowModel?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    // TAPPING THE PICTURE OPENS THE FILE IN MAKE. It is the same door as "Prepare or change this file" below, so
                    // the two cannot disagree about what "open in Make" means.
                    Button { openInMake() } label: {
                        // `opens: false`, asked for exactly this tap to open the file in Make, which has the 3D viewer, and this
                        // button is that door. The "3D view" button below it is the other one.
                        FilePicture(request: .file(path: file.path, kind: file.kind, large: true),
                                    width: 220, corner: 16, opens: false)
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Open \(file.name) in Make")
                    .accessibilityIdentifier("folderFileImage")
                    let shown = PrintName.of(file: file.name)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(shown.title).font(.ppTitle).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        if let d = shown.detail { Text(d).font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                    FileToolsBar(source: FileToolsRoute.source(path: file.path, name: file.name), name: file.name)
                    // HOW MANY FIT on each of his printers, for the file on this sheet (the 3D viewer has had it since #143). It draws
                    // nothing for G-code or a file that is not a model (`FitsLogic.supports`), so it is safe to include for every file.
                    FitsSummaryView(path: file.path, name: file.name, version: PilotFolderLogic.fitsVersion(file))
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Card {
                        VStack(spacing: 10) {
                            row("Size", file.sizeText)
                            // Both dates in full, both always present as WORDS. The user reads this on a phone: a dash would not
                            // tell him whether the app forgot or he never printed it.
                            row("Last printed", PilotFolderLogic.printedText(file))
                            row("Last opened", PilotFolderLogic.openedText(file))
                            if let m = file.modified { row("Last changed", m.formatted(date: .abbreviated, time: .shortened)) }
                            if let k = file.kindWord { row("Kind", k) }
                        }
                    }
                    if let v = file.verdict, !v.facts.isEmpty {
                        Card {
                            VStack(alignment: .leading, spacing: 10) {
                                Text(PilotFolderLogic.isBestPick(file) ? "The obvious one to use" : "What PrinterPilot knows")
                                    .font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                                ForEach(Array(v.facts.enumerated()), id: \.offset) { _, fact in
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(fact.text).font(.ppBody)
                                            .foregroundStyle(PilotFolderView.colour(PilotFolderLogic.tone(fact.tone)))
                                            .fixedSize(horizontal: false, vertical: true)
                                        if let fix = fact.fix, !fix.isEmpty {
                                            Text(fix).font(.ppCaption).foregroundStyle(Theme.muted)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }
                                    }
                                }
                            }
                        }
                        .accessibilityIdentifier("folderFileVerdict")
                    }
                    if let g = gcode { gcodeCard(g) }
                    if file.kind == "gcode" {
                        Button("Add to the queue") { addingToQueue = true }
                            .ppSecondary()
                            .accessibilityIdentifier("folderFileQueue")
                    }
                    // ADD IT SOMEWHERE (neither prints): a list to remember it, a queue to print it. Each button owns its own sheet
                    // (this view already has two; two on one view do not reliably both work).
                    Button("Add to a list") { Task { await findLibraryModel { listSubject = $0 } } }
                        .ppSecondary()
                        .accessibilityIdentifier("folderFileAddToList")
                        .sheet(item: $listSubject) { subject in
                            AddToListSheet(subject: subject).environmentObject(lists)
                        }
                    if file.kind != "gcode" {
                        Button("Add to a queue") { Task { await findLibraryModel { queueSubject = $0 } } }
                            .ppSecondary()
                            .accessibilityIdentifier("folderFileAddToQueue")
                            .uiProbe("folderFileAddToQueue")
                            .sheet(item: $queueSubject) { subject in
                                QueuePickerSheet(title: subject.title) { qid in subject.queueRequest(queue: qid) }
                                    .environmentObject(queue).environmentObject(store)
                            }
                    }
                    if let addProblem {
                        Text(addProblem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .accessibilityIdentifier("folderFileAddProblem")
                    }
                    Button("Prepare or change this file") { openInMake() }
                    .ppPrimary()
                    .accessibilityIdentifier("folderFileEdit")
                    .uiProbe("folderFileEdit")
                    Button("Ask about this file") { askAboutThisFile() }
                        .ppSecondary()
                        .accessibilityIdentifier("folderFileAsk")
                }
                .padding(Theme.pad)
            }
            .navigationTitle("File")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
            .task(id: file.path) {
                guard file.kind == "gcode", let hub = app.hub else { return }
                gcode = try? await hub.gcodeInfo(path: file.path)
            }
        }
        .sheet(isPresented: $addingToQueue) {
            // Injected explicitly: a sheet does not always inherit the environment (see `MakeView`), and a missing
            // environment object is a crash.
            NavigationStack { GcodePrinterChoice(path: file.path, name: file.name, onDone: { addingToQueue = false }) }
                .environmentObject(app).environmentObject(store).environmentObject(queue)
        }
        .sheet(item: $step, onDismiss: advance) { s in
            switch s {
            // `onLeave` was MISSING and this file did not compile on `files/the-folder-not-the-last-twenty`
            // either: `AdaptFlowView.onLeave` has no default and never had one on that branch's own base
            // (`b923fca`). Found by type-checking the merge, not by the merge conflicting -- git joined the two
            // sides cleanly and the break was already on one of them.
            //
            // Closing the sheet is the whole of it. `advance()` is this sheet's `onDismiss`, so "leave it
            // alone" takes the identical path a swipe-dismiss does: `advance()` reads the flow's own `phase`,
            // finds no ready plan, and ends the sequence. Matching `ArrivalSheet`'s idiom.
            case .editing(let m): Self.editingStep(m, onLeave: { step = nil })
            case .saving(let e): SaveFileSheet(edit: e) { await onChanged() }
            }
        }
    }

    /// THE PREPARE FLOW, SCROLLABLE. It was put in this sheet bare, with no scroll view, and the prepared plan (its 3D plate,
    /// the changes, the warnings and the buttons) is taller than the phone: the sheet centred it and cut off both ends, so
    /// "Prepared for your ...", "Not sliced yet" and the buttons under "All slicer settings" could not be reached, and the plan
    /// could not be dragged away to the Save sheet (sweep). Every other host of the flow (`AdaptSheet`, `ArrivalSheet`) sits it
    /// in a scroll view; this one now does too. Pinned by `PilotFolderEditStepTests`.
    @MainActor static func editingStep(_ m: AdaptFlowModel, onLeave: @escaping () -> Void) -> some View {
        ScrollView {
            AdaptFlowWithTools(model: m, onLeave: onLeave)
                .padding(Theme.pad)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// Hands this file to Chat and closes this page. Chat is a tab at the app's root, which this page (a sheet) covers, so the
    /// page goes first and the request follows once it has gone.
    private func askAboutThisFile() {
        let path = file.path, name = file.name
        dismiss()
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 600_000_000)
            AskAbout.post(.file(path: path, name: name))
        }
    }

    private func openInMake() {
        let m = AdaptFlowModel(path: file.path, name: file.name, hubProvider: { [weak app] in app?.hub })
        editor = m
        step = .editing(m)
        Task { _ = try? await app.hub?.openInFolder(path: file.path) }
    }

    /// What the hub knows about this G-code: which printer it was sliced for, what it takes, and how it suits each of
    /// the customer's printers. A printer it does not suit is said in words, in orange, with what will go wrong.
    @ViewBuilder private func gcodeCard(_ g: GcodeInfo) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                Text(g.slicedForSentence.isEmpty ? "This file does not say which printer it was sliced for." : g.slicedForSentence)
                    .font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("gcodeSlicedFor")
                let facts = PilotFolderLogic.gcodeFacts(g)
                if !facts.isEmpty { Text(facts).font(.ppCaption).foregroundStyle(Theme.muted) }
                if g.preview.state != "ready" && !g.preview.sentence.isEmpty {
                    Text(g.preview.sentence).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                ForEach(g.printers.filter(\.isMismatch)) { p in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(p.sentence).font(.ppCaptionSemi).foregroundStyle(Theme.external)
                        Text(p.consequence).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("gcodeWrongPrinter-\(p.printerId)")
                }
            }
        }
        // A CONTAINER with its own name, so the lines inside keep theirs. An identifier set on a plain container is handed down
        // to every element inside it and replaces their own: "gcodeSlicedFor" and each "gcodeWrongPrinter-<id>" were all
        // reported as "folderGcodeCard" (sweep), so no test or tool could tell which line said what.
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("folderGcodeCard")
    }

    /// Called when a sheet closes. An edit only becomes a save OFFER when the hub actually produced a new file: a
    /// refused or failed adapt has no `adaptedPath`, and offering to save nothing would be a button that cannot
    /// work. Closing the SAVE sheet ends the sequence.
    ///
    /// The result is read out of the flow's own `phase` rather than from a new property on `AdaptFlowModel`: that
    /// type is shared with the Make screen, which `make/two-doors` is restructuring, and this needs nothing from
    /// it that it does not already publish.
    private func advance() {
        guard let m = editor else { return }        // the SAVE sheet closing: the sequence is over
        editor = nil
        guard case .plan(let r) = m.phase, r.isReady || r.isPrepared, let produced = r.adaptedPath else { return }
        step = .saving(FileEdit(source: produced, originalPath: file.path, originalName: file.name))
    }

    private func row(_ k: String, _ v: String) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(k).font(.ppCaption).foregroundStyle(Theme.muted)
            Spacer(minLength: 12)
            Text(v).font(.ppCaptionSemi).foregroundStyle(Theme.text).multilineTextAlignment(.trailing)
        }
    }
}
