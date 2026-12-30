import SwiftUI

/// "What do I want to print?" Lists the Library's projects and models when the hub offers
/// them. A hub without a Library answers 404 (or an empty list) and this shows what the tab
/// is for, with nothing invented.
struct MakeView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var alertsRead: AlertReadState
    @EnvironmentObject private var arrivals: ArrivalsModel
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var lists: ListsModel
    @State private var addingToQueue: QueueCandidate?
    /// The list page open, and the Library model being put on a list or a queue (the shared sheets in AddToListSheet.swift and QueuePickerSheet.swift).
    @State private var openList: ListRoute?
    @State private var addingToList: ListSubject?
    @State private var queuingSubject: ListSubject?
    @State private var items: [LibraryItem] = []
    /// THE REDESIGNED TOP OF MAKE (phone-06): one search across your models and both sites. See `MakeHome.swift`.
    @StateObject private var home: MakeHomeModel
    /// The site session the search results' pages use (the same one the native site screens make for themselves).
    @StateObject private var siteSession: SiteSession
    /// The ONE model page, pushed onto this tab. Every way into a model from Make lands here.
    @State private var openPage: ModelPageRequest?

    init() {
        let box = HubBoxForMake()
        _hubBox = State(initialValue: box)
        let session = SiteSession(hubProvider: { box.app?.hub })
        _siteSession = StateObject(wrappedValue: session)
        _home = StateObject(wrappedValue: MakeHomeModel(hubProvider: { box.app?.hub }, session: session))
    }
    /// How the two models above find the hub: the app model is only known once the view is on screen.
    final class HubBoxForMake { weak var app: AppModel? }
    @State private var hubBox: HubBoxForMake
    // THE FILE LIST'S STATE USED TO LIVE HERE, reading `GET /v1/folder/recents` into `recents` / `recentsNote`.
    // It is `PilotFolderView` now (Features/Files), which lists the FOLDER, and this screen holds no state for
    // it: the view owns its own. The old state and its `recentFiles` / `loadRecents` / `recentRow` members are
    // deleted rather than left unused, because a dead path that still compiles is how the next agent brings back
    // the bug where the user was shown ONE file and had twenty-four.
    //
    // It was behind a door of its own when that was written; `MakeSource.doors` now returns TWO and the listing
    // sits behind the second one. `hub.recentFiles()` and `GET /v1/folder/recents` STAY -- live, documented,
    // capped at `MakeDoor.recentCount`, covered by `MacFileBrowserTests`. This screen stopped being their
    // caller; the route did not stop being real.
    @State private var notice: String?
    @State private var loaded = false
    @State private var showAlerts = false
    @State private var showSettings = false
    @State private var designing = false
    /// "Look inside a model": the Library list with the model-work screen (parts, sizes, colours; stretch or cut a hole).
    @State private var lookingInside = false
    /// The shapes picker, opened directly. Nothing behind it.
    @State private var pickingShape = false
    /// Which door is open, or nil for the binary choice itself.
    @State private var openDoorId: String?
    /// Bumped by a pull-down on this screen so the folder listing behind the door reads the folder again (it only loads on appear).
    @State private var folderReload = 0
    @State private var asking = false
    /// The step-by-step workbench, where the sketch pad lives (the Sketch tile on Make home).
    @State private var sketching = false
    @State private var preparing = false
    /// The model site whose in-app browser is open (MakerWorld or Printables).
    @State private var browsing: ModelSite?
    /// The AI search sheet (the row used to be "Search both"). Its onDismiss does what the single-site browser's does.
    @State private var searchingBoth = false
    /// Whether the Mac's design engine is installed. Asked, never assumed.
    @State private var cadReady = false
    /// Whether the hub already holds a Meshy key, so the Meshy row is offered at all. ASKED (`MeshyReadiness`), never assumed.
    /// Without one the row is absent: a customer is never asked for an API key (hard rule).
    @State private var meshyReady = false
    /// The hub's design vocabulary has the multicolour `logo` step (hub), so "Logo from a picture" is offered.
    @State private var logoReady = false
    @State private var makingLogo = false
    @State private var meshing = false
    @Environment(\.scenePhase) private var scenePhase

    /// What we actually know, which is three things and not two.
    enum LoadState: Equatable { case noHub, unavailable, unreachable(String), ok }
    @State private var state: LoadState = .noHub
    /// The row `printerpilot://open?id=` pointed at, briefly highlighted.
    @State private var highlightedID: String?
    @State private var openMissing = false
    /// The model whose adapt flow is open. Only a model with a file on the hub can be adapted.
    @State private var adapting: AdaptFlowModel?
    /// A model sent here from the site browser, held until that sheet has finished closing. Two sheets cannot be
    /// presented from one view at the same moment, so the adapt sheet opens in the browser's `onDismiss`.
    @State private var handedOver: SiteBrowserModel.Handoff?
    /// The downloaded file behind `adapting`, when it came from a site. Carries "Save a copy" with the model.
    @State private var adaptingFile: URL?
    /// The model the customer is being asked to confirm deleting. Nothing is removed until they answer.
    @State private var deleting: LibraryItem?
    /// The model being renamed.
    @State private var renaming: RenameRequest?
    /// What went wrong with a delete or a rename. Said on screen, never swallowed.
    @State private var libraryProblem: String?
    /// The model open in the 3D viewer.
    @State private var viewing: ModelViewRequest?
    /// The G-code file whose layers are open.
    @State private var layers: LayerRequest?

    /// The PATH of the folder row a `printerpilot://open?id=` link resolved to. See `openLink`.
    @State private var folderHighlight: String?
    /// What the folder listing below says it is showing, so this screen's own list is exactly the remainder.
    /// `nil` until it has read the folder; see `elsewhere` for what that costs and why it is the safe direction.
    @State private var folderShown: Set<String>?

    private var justAdded: [LibraryItem] { arrivals.justAdded }
    private var justAddedIDs: Set<String> { Set(justAdded.map(\.id)) }

    /// EVERYTHING IN THE LIBRARY THAT IS NOT A FILE IN THE PRINTERPILOT FOLDER, and nothing else.
    ///
    /// So the folder listing IS the list of his models, and the "Projects" and "Models" sections that sat under it are
    /// gone: every model in the folder was in BOTH lists, which is the duplication he was collapsing.
    ///
    /// WHAT IS LEFT IS NOT NOTHING, and that is why this is a filter rather than a deletion. Three kinds of
    /// Library entry have no file in that folder and would simply have become invisible:
    ///   * a LINK the customer saved and has not downloaded (`bookmark`) -- there is no file to be in a folder;
    ///   * a file they chose to LEAVE where it was, on the Desktop or a cloud drive (`in_place`) -- their
    ///     deliberate answer to the move/copy/leave question, which this screen must not quietly overrule;
    ///   * a file the hub had to keep its own copy of because the folder could not be written (`stored`), which
    ///     carries the reason in its `detail` and is the one case where hiding it would hide a fault.
    /// Dropping those would be losing models to tidy a screen. They are listed BELOW the folder, under words
    /// that say what they are.
    ///
    /// `location` is the HUB's answer, so this needs nothing from `PilotFolderView` and the two halves of the
    /// screen cannot disagree about what is in the folder. A hub too old to send `location` sends nil and its
    /// models are all listed here, which over-reports rather than hides.
    ///
    /// PROJECTS DROP OUT TOO: a CAD design is not a model, it is reachable through the "Reopen a design" line on this
    /// very door, and the hub also puts each design's newest build in the folder (`folder.place_design`), so the
    /// design's model is in the list above as a file. A file the hub says is in the folder but can no longer FIND is
    /// listed here, not dropped: `location` stays "folder" and `path` goes away, so it is missing from the folder
    /// listing too, and testing `location` alone would have made exactly those entries invisible -- the ones whose
    /// `detail` says the file was moved or deleted on the Mac, which is the thing the customer most needs to be told.
    ///
    /// `folderShown` is THE FOLDER LISTING'S OWN ANSWER about what it draws, and testing `location` without it
    /// lost models. An independent review of the first cut found three ordinary ways an entry can say
    /// `location: "folder"` and not be drawn there: a STEP, STP or OBJ file (the Library accepts those and puts
    /// them in the folder; the listing did not count them, now fixed hub-side), a file saved into a SUB-folder
    /// of it (registered the same way; the listing is deliberately flat), and a folder large enough to be
    /// `truncated`. Each one was on neither list. Asking the list what it shows cannot drift.
    private var elsewhere: [LibraryItem] {
        (justAdded + items.filter { !justAddedIDs.contains($0.id) })
            .filter { !$0.isProject && !MakeOpenLink.isAFileInTheFolder($0, shownInFolder: folderShown) }
    }

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 10) {
                    waitingRow
                    if openDoorId == nil {
                        MakeHomeSections(model: home, printers: store.printers, connected: app.hub != nil,
                                         onOpenModel: { openModel($0) },
                                         onFromAFile: { withAnimation(.easeOut(duration: 0.15)) { openDoorId = MakeDoor.openId } },
                                         onBrowse: { browsing = $0 },
                                         onShapes: { pickingShape = true },
                                         onSketch: { sketching = true },
                                         onDescribe: { asking = true },
                                         meshyReady: meshyReady, logoReady: cadReady && logoReady,
                                         onMeshy: { meshing = true }, onLogo: { makingLogo = true },
                                         onTool: { openTool($0) }, cadReady: cadReady)
                            .padding(.top, 4)
                    }
                    // Files that finished preparing and are not queued yet. Shown whatever the Library says, because
                    // preparing a file does not need one. Hidden entirely when there are none, and it is the only
                    // route from a just-prepared file into the queue -- which is why it survives the simplification
                    // below while the Library listing moves behind a door.
                    if loaded && !queue.candidates.isEmpty { readyToPrint }
                    // HIS LISTS, in Make (no new tab): "To print", "Christmas", ... A list only remembers; it never prints.
                    if loaded { ListsSection(open: $openList) }
                    // THE TWO DOORS, AND AT THE TOP LEVEL NOTHING ELSE. The Library listing used to sit under them and is
                    // now behind door two, where something you already have belongs.
                    if loaded { sources } else { ProgressView().tint(Theme.mark).padding(.top, 60) }
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 24)
            }
            // A model sent here from the sites screen in Settings. `handoffReady` flips only when the Settings sheet's
            // `onDismiss` has run, i.e. it has really finished closing (two sheets cannot be up at once); and on appear,
            // because a tab is built only when first selected.
            .onChange(of: arrivals.handoffReady) { _, ready in if ready { takeSettingsHandoff() } }
            .onAppear {
                if arrivals.handoffReady { takeSettingsHandoff() }
                // Back from a site page with a model it handed over: the pop has finished, so the adapt sheet can open.
                openHandedOver()
            }
            .onChange(of: arrivals.openLibraryID) { _, id in
                guard let id else { return }
                openLink(id, proxy: proxy)
                arrivals.openLibraryID = nil
            }
            .refreshable { await MakePullToRefresh.run(home: home, load: { await load() }, reloadFolder: { folderReload += 1 }) }
            .stallProbe("makeHome")
            // MAKERWORLD AND PRINTABLES ARE PAGES OF THE APP, not sheets. Pushed onto this stack, so the system back button is the way
            // back. A download made inside lands in the Library through the hub, so the list is re-read when it closes; and the model
            // comes with us ("Send to Make" pops this page and the adapt sheet opens in its place).
            //
            // NATIVE SINCE. The row opens `SiteHomeView` (the site drawn by the app from the hub's answers); the real website is its
            // toolbar's "Open in browser" and the way through every refusal. "Print this" hands the model over exactly as the
            // browser's "Send to Make" does, and setting `browsing` to nil pops the whole site stack (home, model page, any web page
            // above it), so Make's `onAppear` opens the adapt sheet once the pop has finished.
            .navigationDestination(item: $browsing) { site in
                SiteHomeView(site: site, hubProvider: { [weak app] in app?.hub },
                             onSendToMake: { handedOver = $0; browsing = nil })
            }
            .navigationDestination(item: $openList) { route in
                ListDetailView(listId: route.id)
            }
            .navigationDestination(item: $openPage) { r in
                ModelPageView(model: ModelPageModel(request: r, hubProvider: { [weak app] in app?.hub },
                                                    printersProvider: { [weak store] in store?.printers ?? [] }))
            }
            // A search result opens the site's own page (the native one Make already has), whose "Print this" lands on the model page.
            .modifier(SiteRouteHost())
            .environment(\.siteNav, SiteNavContext(session: siteSession, overview: { nil }, hubProvider: { [weak app] in app?.hub },
                                                   onSendToMake: { h in takeHandoff(h) }))
            .siteSignInSheet(session: siteSession, hubProvider: { [weak app] in app?.hub }, onSendToMake: { h in takeHandoff(h) })
            // Only the re-read happens on the pop. The hand-over opens from `onAppear` below, once Make is back on screen:
            // presenting the adapt sheet while the pop is still animating risks it being dropped.
            .onChange(of: browsing) { _, now in
                guard now == nil else { return }
                Task { await load() }
            }
            .ppScreen()
            // The same bar as Printers and Jobs: the subtitle being empty here no longer moves the title.
            //
            // AND IT IS EMPTY NOW. It used to read "N in your Library", which counted a list this screen no
            // longer shows: with the models in the folder, that number would have been smaller than the number
            // of files one scroll below it, which is the "1 file of 24" confusion wearing a hat. The folder
            // listing heads itself with the real count.
            .ppTabToolbar(title: "Make",
                          subtitle: "",
                          alertCount: alertsRead.unreadCount(ids: store.alertFeedIds),
                          onAlerts: { showAlerts = true },
                          onSettings: { showSettings = true })
            }
        }
        // A FAILED LOAD MUST NOT STICK. `task(id: app.hub == nil)` only re-runs when the hub appears or
        // disappears, so a load that failed once kept showing "your Library isn't available" for as long as
        // the screen stayed alive -- even after the hub came back and answered perfectly. The user hit
        // exactly that: the hub was returning 200 to his phone, which is in its access log, and the screen
        // still said the hub could not be asked.
        //
        // Retrying when the app comes back to the foreground is the cheap half of the fix.
        // It covers the case that actually happens -- the hub restarts, or the network comes
        // back, while the customer is elsewhere -- without polling.
        .task(id: app.hub == nil) { await load() }
        .task(id: app.hub == nil) { hubBox.app = app; await home.start() }
        // ONLINE MODELS OPENS READY: both sites' options and first page are asked of the hub as this tab opens, before the customer
        // taps the row. At most once per site per five minutes, silent on any failure, and only ever to the paired hub. See
        // `SiteFeedPrefetcher`.
        .task(id: app.hub == nil) { await SiteFeedPrefetcher.run(hub: (app.hub?.isMock ?? true) ? nil : app.hub) }
        .onChange(of: scenePhase) { _, phase in
            guard MakeRetry.shouldRetry(phase: phase, state: state) else { return }
            Task { await load() }
        }
        // THE ROWS NOW OPEN SOMETHING. They did not: `open()` set `designing`/`preparing` and nothing
        // presented on either, so tapping Design something or Prepare a file did LITERALLY NOTHING on The
        // user's phone. The screens existed, were registered in the project, compiled, and were unreachable.
        // 419 tests and three reviewers missed it because not one of them taps the row -- which is why
        // `TabStripUITests` now does.
        .sheet(isPresented: $designing) { DesignView(hub: { [weak app] in app?.hub }) }
        .sheet(isPresented: $lookingInside) { ModelWorkSheet(preselected: nil).environmentObject(app) }
        .sheet(isPresented: $pickingShape) { ShapesFirstSheet(hub: { [weak app] in app?.hub }) }
        .sheet(isPresented: $asking) { AskDesignSheet(hub: { [weak app] in app?.hub }) }
        .fullScreenCover(isPresented: $sketching) { CadWorkbenchView(hub: { [weak app] in app?.hub }) }
        .sheet(isPresented: $makingLogo) { LogoFromPictureSheet(hub: { [weak app] in app?.hub }, printers: store.printers) }
        .sheet(isPresented: $preparing) { PrepareFileSheet() }
        .sheet(isPresented: $searchingBoth, onDismiss: {
            openHandedOver()
            Task { await load() }
        }) {
            AISearchSheet(hubProvider: { [weak app] in app?.hub }, onSendToMake: { handedOver = $0 }).environmentObject(app)
        }
        .sheet(isPresented: $showAlerts) { AlertsView() }
        // Settings can change which hub the phone talks to, so whether that hub offers Meshy is asked again when it closes.
        .sheet(isPresented: $showSettings, onDismiss: {
            arrivals.settingsDidDismiss()
            Task { meshyReady = await MeshyReadiness.isReady(hub: app.hub) }
        }) { SettingsView() }
        // A model Meshy made lands in the Library through the hub, so the list is re-read when the sheet closes.
        .sheet(isPresented: $meshing, onDismiss: {
            // The hub's owner may have removed its key meanwhile, so whether to offer the row is asked again.
            Task { meshyReady = await MeshyReadiness.isReady(hub: app.hub); await load() }
        }) { MeshySheet(hub: { [weak app] in app?.hub }, printers: store.printers).environmentObject(app) }
        .sheet(item: $adapting, onDismiss: {
            // The downloaded copy was the browser's; nothing else holds it once this sheet goes.
            if let f = adaptingFile { Self.discard(f) }
            adaptingFile = nil
        }) { flow in
            // INJECTED EXPLICITLY. `AdaptSheet` now offers "Slice it yourself", which needs the printers
            // and the queue. A sheet does not always inherit the environment here -- `JobsView` already
            // re-injects for the same reason -- and a missing environment object is a crash, not a
            // degraded screen.
            AdaptSheet(model: flow, savedCopy: adaptingFile)
                .environmentObject(app).environmentObject(store).environmentObject(queue)
        }
        .sheet(item: $viewing) { r in ModelViewerSheet(source: r.source, preferredPrinterId: r.printerId, plateOf: r.plate, slicerPlate: r.slicerPlate) }
        .layersSheet($layers)
        .sheet(item: $addingToQueue) { c in
            NavigationStack { AddToQueueSheet(candidate: c, onDone: { addingToQueue = nil }) }
        }
        .sheet(item: $addingToList) { subject in
            AddToListSheet(subject: subject).environmentObject(lists)
        }
        .sheet(item: $queuingSubject) { subject in
            QueuePickerSheet(title: subject.title) { qid in subject.queueRequest(queue: qid) }
                .environmentObject(queue).environmentObject(store)
        }
        .sheet(item: $renaming) { r in
            RenameModelSheet(name: r.item.name) { newName in
                renaming = nil
                Task { await rename(r.item, to: newName) }
            } onCancel: { renaming = nil }
        }
        // CONFIRM, BECAUSE THERE IS NO UNDO. The hub removes the stored file as well as the entry, so a mis-swipe
        // would destroy the only copy on the Mac. The message names the model, so it is never "delete what?".
        .confirmationDialog("Delete \(deleting?.name ?? "this model")?",
                            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                            titleVisibility: .visible) {
            Button("Delete", role: .destructive) {
                if let item = deleting { deleting = nil; Task { await delete(item) } }
            }
            Button("Keep it", role: .cancel) { deleting = nil }
        } message: {
            // WHICH IS WHICH. A file in the PrinterPilot folder, or one the customer chose to leave where it was, is
            // theirs: removing the model only takes it off this list. Only the hub's own stored copy is deleted.
            if deleting?.keepsFile == true {
                Text("This removes it from your Library. The file itself is not deleted: it stays on your Mac.")
            } else {
                Text("This removes it from your Library and deletes the file on your Mac. It can't be undone.")
            }
        }
        .alert("Done", isPresented: Binding(get: { notice != nil }, set: { if !$0 { notice = nil } })) {
            Button("OK") { notice = nil }
        } message: {
            Text(notice ?? "")
        }
        .alert("That didn't work", isPresented: Binding(get: { libraryProblem != nil },
                                                        set: { if !$0 { libraryProblem = nil } })) {
            Button("OK") { libraryProblem = nil }
        } message: {
            Text(libraryProblem ?? "")
        }
    }

    /// The ways a model gets in: two doors, each with its own options under it. Always present, whatever the Library
    /// holds. See `MakeDoor` for why it is two. TWO DOORS, AND YOU PICK ONE FIRST. correcting a first cut that listed
    /// both doors with all seven options under them.
    ///
    /// The flat version was my idea, not his, on the reasoning that a drill-down costs a tap. It cost the thing
    /// the two doors were FOR: the first question is "do you have a file or not", and showing all seven answers
    /// at once never asks it.
    @ViewBuilder private var sources: some View {
        let doors = MakeSource.doors(cadReady: cadReady, meshyReady: meshyReady, logoReady: logoReady)
        if let openDoorId, let door = doors.first(where: { $0.id == openDoorId }) {
            Button {
                withAnimation(.easeOut(duration: 0.15)) { self.openDoorId = nil }
            } label: {
                HStack(spacing: 6) {
                    LineIcon(name: .back, size: 16, stroke: 2, color: Theme.mark)
                    Text(door.title).font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                    Spacer(minLength: 0)
                }
                .padding(.top, 2)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Back to the two ways in")
            .accessibilityIdentifier("makeDoorBack")
            ForEach(door.options) { s in
                MakeSourceRow(source: s) { open(s) }
            }
            // WHAT YOU ALREADY HAVE IS BEHIND THIS DOOR, NOT ON THE TAB, AND NOT BEHIND A DOOR OF ITS OWN.
            //
            // Two of the user's instructions land on this one spot and have to be read together. removed the third door;
            // changed what was behind it. So the LIST survived and the DOOR did not: `PilotFolderView` renders here,
            // under the second door, beside the other ways into something that already exists.
            //
            // `scrolls: false` is REQUIRED and is not a preference: this renders inline inside the `ScrollView`
            // in `body`, and a nested scroll view gets an unbounded height and scrolling that fights itself.
            // `PilotFolderView` carries the reason in its own doc comment, and it is why its sort control and
            // search box are inline rather than in a toolbar -- a toolbar here is the Make tab's own.
            //
            // THERE IS NO LABEL ABOVE IT, deliberately. The folder view already heads itself with the count
            // ("24 files in your PrinterPilot folder") and its own sort control, so a second heading would say
            // the same thing twice -- and the heading this replaced said "Recent files", which above a full
            // folder listing is the one thing worse than the bug it fixed: he would read "the last 20" and count
            // 24. The words that promise the folder sit on the "open" door's own blurb, which is the card he
            // reads before tapping, so the promise is somewhere a customer actually sees it.
            //
            // THE FOLDER IS THE LIST NOW. The "Projects" and "Models" sections that used to sit under this are gone,
            // because every model in the folder was in both lists.
            //
            // The five features that lived in that listing all survive, and NOT by keeping the listing:
            // swipe-to-delete and long-press rename are on the folder rows through two new hub routes
            // (`/v1/folder/rename`, `/v1/folder/delete`); "See it in 3D" and the layer preview are on the folder
            // rows unchanged, since both take a path; and `printerpilot://open?id=` is translated from a Library
            // id to a folder path by `MakeOpenLink`, so a link already in the wild lands on the right row.
            //
            // What is left of `library` below is what the folder CANNOT hold -- a saved link, a file left where
            // it was, a copy the hub had to keep -- under one line of words. See `elsewhere`.
            if door.id == MakeDoor.openId {
                // A DESIGN IS A FILE, SO IT IS NOT A ROW OF ITS OWN, BUT THE DESIGN SCREEN STILL HAS TO BE REACHABLE. He is
                // right that a design's newest build is a file in the folder listing below. What the listing cannot do is REOPEN
                // it as a design: a folder row opens a flat 3MF, not the version history, the checks, or a revision. Checked
                // before removing the old row: (1) the one design on this Mac predates `folder.place_design`, has no file in the
                // folder, and was reachable ONLY through that row; (2) `DesignView` is the only way into the blank step-by-step
                // workbench. So the capability stays, as a quiet line under the options rather than a peer menu item. `cadReady`
                // gates it, as the row did, so a Mac without the engine is not offered a screen that cannot build.
                if cadReady {
                    Button { designing = true } label: {
                        HStack(spacing: 8) {
                            LineIcon(name: .workbench, size: 16, stroke: 1.8, color: Theme.mark)
                            Text("Reopen a design to change it, or build one step by step")
                                .font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                            Spacer(minLength: 0)
                        }
                        .padding(.vertical, 4)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("makeDesigns")
                }
                // THE HUB CAN LOOK INSIDE A MODEL AND CHANGE IT (`/v1/cad/model/inspect` and `/edit`), and the Mac app has had a screen
                // for that. Not gated on `cadReady`: these routes run on the hub's own model sandbox, not the design engine.
                Button { lookingInside = true } label: {
                    HStack(spacing: 8) {
                        LineIcon(name: .layers, size: 16, stroke: 1.8, color: Theme.mark)
                        Text("Change a model: turn it, lay it flat, measure it, cut a hole, or open a STEP file")
                            .font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                        Spacer(minLength: 0)
                    }
                    .padding(.vertical, 4)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("makeLookInside")
                PilotFolderView(scrolls: false, reload: folderReload, highlight: folderHighlight,
                                justAdded: Set(justAdded.compactMap(\.path)),
                                onShown: { folderShown = $0 })
                library
            }
        }
        // NO DOOR OPEN: the redesigned top of Make is the screen (`MakeHomeSections`, drawn in `body`). The "Build something new"
        // door is not offered: Shapes, Sketch and Describe it are drawn greyed as Later there. Its
        // screens and `MakeSource.doors` are kept, unchanged, for when they come back.
    }

    /// WHAT IS LEFT OF THE LIBRARY ON THIS SCREEN: the things that are not files in the PrinterPilot folder, and
    /// the three sentences that tell the customer when the hub could not be asked at all.
    ///
    /// The "Projects" and "Models" sections are GONE. Every model in the folder appeared in both lists, which is the
    /// duplication the user was collapsing when he said all his models sit in that folder. What could NOT be collapsed is
    /// listed below the folder instead of being deleted -- see `elsewhere` for the three kinds and why each one would
    /// otherwise go dark.
    ///
    /// The three-way state split is unchanged, and still earns its place: an empty Library is a fact about the
    /// Library, a 404 is a fact about the hub, and a hub that did not answer is a fact about the network. Saying
    /// any of those when you mean another sends someone looking for the wrong problem. It is NOT the folder's
    /// own state -- `PilotFolderView` says its own piece about the folder, above this -- so the wording says
    /// which half could not be read.
    @ViewBuilder private var library: some View {
        if openMissing {
            Text("That model isn't on this hub any more. Pull down to refresh.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
                .accessibilityIdentifier("makeOpenMissing")
        }
        if state == .noHub {
            MessageCard(icon: .workbench, title: "Not connected yet",
                        message: "This is where your models will live. Connect a hub in Settings and they will appear here.")
                .accessibilityIdentifier("makeNoHub")
        } else if case .unreachable(let why) = state {
            MessageCard(icon: .workbench, title: "Can't reach the hub", message: why)
                .accessibilityIdentifier("makeUnreachable")
        } else if state == .unavailable {
            MessageCard(icon: .workbench, title: "Your saved links aren't available yet",
                        message: "This hub can't list the models and links it keeps outside your PrinterPilot folder yet, so anything you saved as a link isn't shown. Your folder, above, is unaffected.")
                .accessibilityIdentifier("makeUnavailable")
        } else if !elsewhere.isEmpty {
            // ONE LINE OF WORDS, NOT A SECTION OF THE OLD KIND. It appears only when there is something here, and
            // it says the one thing a customer needs to know about these rows: they are not in the folder the
            // rest of this screen is about. There is deliberately no empty state -- "nothing is outside your
            // folder" is the normal case and saying it every time would be noise.
            SectionLabel("Not in your PrinterPilot folder").accessibilityAddTraits(.isHeader)
            ForEach(elsewhere) { item in row(item, justAdded: justAddedIDs.contains(item.id)) }
        }
    }

    // `recentFiles`, `loadRecents()` and `recentRow(_:)` were here; see the note on the state they used, at the
    // top of this type.
    private func takeSettingsHandoff() {
        guard let h = arrivals.takeHandoff() else { return }
        handedOver = h
        openHandedOver()
    }

    /// Opens the model the site browser just sent here: the adapt flow, with the hub's answer already in hand so there is no
    /// second wait.
    ///
    /// REDESIGN: it now opens THE MODEL PAGE on the model, the same page every other way in reaches. The page never slices
    /// unasked; the printer and its loaded colours are confirmed there first.
    private func openHandedOver() {
        guard let h = handedOver else { return }
        handedOver = nil
        takeHandoff(h)
    }

    /// A model handed over by a site page: the hub already has it, so the browser's copy is dropped and the model page opens.
    private func takeHandoff(_ h: SiteBrowserModel.Handoff) {
        h.file.map(Self.discard)
        guard let path = h.item.path else { return }
        openPage = ModelPageRequest(path: path, name: h.item.name, subtitle: h.item.sourceSite)
        Task { await home.loadModels() }
    }

    /// One of his models: the model page.
    private func openModel(_ f: PilotFile) {
        openPage = ModelPageRequest(path: f.path, name: f.name, subtitle: MakeHomeLogic.modelLine(f))
        Task { _ = try? await app.hub?.openInFolder(path: f.path) }
    }

    /// Removes a file the browser handed over, and the folder it came in when that folder is one of ours.
    private static func discard(_ file: URL) {
        try? FileManager.default.removeItem(at: file)
        let dir = file.deletingLastPathComponent()
        if dir.lastPathComponent.hasPrefix("pp-site-") { try? FileManager.default.removeItem(at: dir) }
    }

    private func open(_ source: MakeSource) {
        switch source.id {
        case "ask": asking = true
        // STRAIGHT TO THE SHAPES. It used to open the Designs LIST and present the shapes sheet on
        // top of it, so starting something new showed a list of old things behind it.
        case "cad": pickingShape = true
        case "designs": designing = true
        // The row exists only when the hub holds a Meshy key, so a tap always opens the Meshy sheet. There is no
        // "connect" branch: the phone never asks a customer for an API key (hard rule).
        case "meshy": meshing = true
        case "logo": makingLogo = true
        case "prepare": preparing = true
        case "online": browsing = ModelSite.lastUsed()
        case "findboth": searchingBoth = true
        default: break
        }
    }

    /// A row under "Your files and tools" on Make home (`MakeHomeTools`).
    private func openTool(_ tool: MakeHomeTools.Tool) {
        switch tool {
        case .folder: withAnimation(.easeOut(duration: 0.15)) { openDoorId = MakeDoor.openId }
        case .design: designing = true
        case .change: lookingInside = true
        case .aiSearch: searchingBoth = true
        case .elsewhere: preparing = true
        }
    }

    /// Models that arrived and are still waiting. This is the way back to one the customer said "Not now" to.
    @ViewBuilder private var waitingRow: some View {
        if arrivals.waitingCount > 0 {
            Button { arrivals.presentWaiting() } label: {
                Card(padding: 12) {
                    HStack(spacing: 10) {
                        LineIcon(name: .workbench, size: 20, stroke: 1.7, color: Theme.mark)
                        Text(arrivals.waitingCount == 1 ? "1 model waiting to be added" : "\(arrivals.waitingCount) models waiting to be added")
                            .font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Spacer(minLength: 0)
                        Text("Review").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("makeWaiting")
        }
    }

    /// "Ready to print": prepared files with a way into the queue.
    @ViewBuilder private var readyToPrint: some View {
        SectionLabel("Ready to print").accessibilityAddTraits(.isHeader)
        ForEach(queue.candidates) { c in
            Card(padding: 12) {
                VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 12) {
                    FilePicture(request: .candidate(c), width: 56, corner: 12)
                    VStack(alignment: .leading, spacing: 3) {
                        PrintTitleLines(title: PrintName.of(file: c.name).title, detail: PrintName.of(file: c.name).detail)
                        Text("Prepared for \(c.printerName), \(QueueText.size(c.sizeBytes))")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    Spacer(minLength: 8)
                    VStack(alignment: .trailing, spacing: 6) {
                        Button("Add to queue") { addingToQueue = c }
                            .ppSmall()
                            .accessibilityIdentifier("makeAddToQueue-\(c.adaptJob)")
                        SeeModelButton(identifier: "makeSeeModel-\(c.adaptJob)") {
                            viewing = ModelViewRequest(source: .adaptJob(c.adaptJob, name: c.name), printerId: c.printerId)
                        }
                    }
                }
                // The settings open on the model this file was prepared from, not on the G-code. Opening them never slices.
                FileToolsBar(source: .adaptJob(c.adaptJob, name: c.name), name: c.name, preferredPrinterId: c.printerId, compactOnly: true)
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("makeReady-\(c.adaptJob)")
        }
    }

    /// WHERE A `printerpilot://open?id=` LINK LANDS, now that his models are files in a folder.
    ///
    /// The link carries a LIBRARY id and has done since it was built; a link already on someone's phone or in a
    /// message cannot be changed. So the id is still the thing resolved -- the Library listing this screen loads
    /// is what holds the translation -- and the ANSWER is now a path, because a model in the PrinterPilot folder
    /// is a row in `PilotFolderView` and that list has no ids to scroll to.
    ///
    /// NOTHING 404s THAT DID NOT 404 BEFORE: an id the Library does not know is the one case that says so in
    /// words, exactly as it did, and every id it does know lands on a row of one kind or the other.
    private func openLink(_ id: String, proxy: ScrollViewProxy) {
        // THE DOOR HAS TO BE OPEN FOR EITHER ROW TO EXIST. Both lists moved behind door two, so a deep link that
        // only scrolled would land on a screen holding two cards and nothing to scroll to.
        openDoorId = MakeDoor.openId
        switch MakeOpenLink.resolve(id: id, in: items + justAdded, shownInFolder: folderShown) {
        case .folderRow(let path):
            openMissing = false
            highlightedID = nil
            folderHighlight = path
            withAnimation { proxy.scrollTo("folderRow-\(path)", anchor: .center) }
            // A MODEL opens on its model page (the chat's "Open in Make", a link): the one page for a model, from everywhere.
            if JobsLogic.kind(ofFile: path) != "gcode", let item = (items + justAdded).first(where: { $0.id == id }) {
                openPage = ModelPageRequest(path: path, name: item.name, subtitle: item.sourceSite)
            }
        case .libraryRow(let rowID):
            openMissing = false
            folderHighlight = nil
            highlightedID = rowID
            withAnimation { proxy.scrollTo("libraryItem-\(rowID)", anchor: .center) }
        case .missing:
            openMissing = true
            highlightedID = nil
            folderHighlight = nil
        }
    }

    private func adaptable(_ item: LibraryItem) -> Bool { item.path != nil && !item.isBookmark && !item.isProject }

    @ViewBuilder private func row(_ item: LibraryItem, justAdded: Bool = false) -> some View {
        // SWIPE TO DELETE, LONG PRESS TO RENAME. Both go through the hub, which owns the file; neither happens without a
        // confirmation, and the delete is a confirmation with no undo behind it.
        SwipeToDelete(identifier: "libraryDelete-\(item.id)", action: { deleting = item }) {
            inner(item, justAdded: justAdded)
                .contextMenu {
                    Button { renaming = RenameRequest(item: item) } label: { Label("Rename", systemImage: "pencil") }
                    if adaptable(item), let path = item.path {
                        Button {
                            viewing = ModelViewRequest(source: .hubPath(path, name: item.name))
                        } label: { Label("See it in 3D", systemImage: "cube") }
                    }
                    if item.keepsFile, let path = item.path {
                        // CHANGING YOUR MIND. Forgets the answer for this file; moves and deletes nothing, and the
                        // next time it is opened from the Mac the customer is asked again.
                        Button { Task { await forgetChoice(item, path: path) } } label: {
                            Label("Ask me again about this file", systemImage: "arrow.uturn.backward")
                        }
                    }
                    Button(role: .destructive) { deleting = item } label: { Label("Delete", systemImage: "trash") }
                }
        }
        .id("libraryItem-\(item.id)")
    }

    @ViewBuilder private func inner(_ item: LibraryItem, justAdded: Bool) -> some View {
        if adaptable(item), let path = item.path {
            rowCard(item, justAdded: justAdded, adapt: true, view: {
                viewing = ModelViewRequest(source: .hubPath(path, name: item.name))
            })
            .contentShape(Rectangle())
            .onTapGesture {
                adapting = AdaptFlowModel(path: path, name: item.name, hubProvider: { [weak app] in app?.hub })
                // Opening a Library model is work on it: the hub records it for Recent files. Not awaited and not
                // surfaced; a hub that cannot record it must not get in the way of opening the model.
                Task { _ = try? await app.hub?.openInFolder(path: path) }
            }
            .accessibilityElement(children: .contain)
            .accessibilityHint("Opens what this model was prepared for, and offers to adapt it for your printers")
            .accessibilityIdentifier("libraryItem-\(item.id)")
        } else {
            rowCard(item, justAdded: justAdded, adapt: false, view: nil)
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("libraryItem-\(item.id)")
        }
    }

    /// A rename in progress. Its own type so the sheet gets the item it was opened for, never a stale one.
    struct RenameRequest: Identifiable {
        let id = UUID()
        var item: LibraryItem
    }

    /// Deletes the model on the hub, then takes it off the screen. IN THAT ORDER: a row that vanishes before the
    /// hub has agreed is a model the customer believes is gone and which comes back on the next refresh.
    private func delete(_ item: LibraryItem) async {
        guard let hub = app.hub else {
            libraryProblem = "Connect your hub in Settings first. Your Library lives on your Mac."
            return
        }
        do {
            try await hub.deleteModel(id: item.id)
            items.removeAll { $0.id == item.id }
        } catch {
            libraryProblem = PilotFolderLogic.editProblem(error, verb: "delete", name: item.name)
        }
    }

    private func forgetChoice(_ item: LibraryItem, path: String) async {
        guard let hub = app.hub else {
            libraryProblem = "Connect your hub in Settings first. Your Library lives on your Mac."
            return
        }
        do {
            try await hub.forgetFolderChoice(path: path)
            notice = "\(item.name) was not moved or deleted. You will be asked again next time you open it from your Mac."
        } catch HubError.notFound {
            libraryProblem = "Your hub can't change that yet. Update the PrinterPilot hub on your Mac."
        } catch let f as FilesFailure {
            libraryProblem = f.message
        } catch {
            libraryProblem = (error as? HubError)?.message ?? "Your hub didn't change that, so nothing was changed. Try it again."
        }
    }

    private func rename(_ item: LibraryItem, to name: String) async {
        guard let hub = app.hub else {
            libraryProblem = "Connect your hub in Settings first. Your Library lives on your Mac."
            return
        }
        do {
            let updated = try await hub.renameModel(id: item.id, to: name)
            if let i = items.firstIndex(where: { $0.id == item.id }) { items[i] = updated } else { await load() }
        } catch {
            libraryProblem = PilotFolderLogic.editProblem(error, verb: "rename", name: item.name)
        }
    }

    private func rowCard(_ item: LibraryItem, justAdded: Bool, adapt: Bool, view: (() -> Void)?) -> some View {
        Card(padding: 12, fill: item.id == highlightedID || justAdded ? Theme.tintMark : Theme.surface) {
            VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                FilePicture(request: .library(item), width: 56, corner: 12)
                VStack(alignment: .leading, spacing: 3) {
                    PrintTitleLines(title: PrintName.of(file: item.name).title, detail: PrintName.of(file: item.name).detail)
                    Text([item.detail, item.sourceSite, item.license, item.updatedAt.map { "Updated \(Format.relative($0))" }]
                            .compactMap { $0 }.joined(separator: " · "))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
                if justAdded { Pill(text: "Just added").accessibilityIdentifier("justAddedPill-\(item.id)") }
                if let view {
                    VStack(alignment: .trailing, spacing: 6) {
                        SeeModelButton(identifier: "librarySeeModel-\(item.id)", action: view)
                        // A G-code file the customer already has: its layers, with no slice needed first.
                        if let r = LayerRequest(path: item.path, name: item.name) {
                            SeeLayersButton(identifier: "libraryLayers-\(item.id)") { layers = r }
                        }
                        if adapt { Text("Adapt").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong) }
                    }
                } else if adapt { Text("Adapt").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong) }
            }
            // Slicer settings and CAD options on every Library row, the same two controls as the viewer.
            FileToolsBar(source: FileToolsRoute.source(path: item.path, name: item.name), name: item.name, compactOnly: true)
            // ADD IT SOMEWHERE: a list to remember it, or a queue to print it. Neither prints.
            HStack(spacing: 8) {
                Button { addingToList = .library(id: item.id, title: item.name) } label: { Label("Add to list", systemImage: "text.badge.plus") }
                    .ppSmall()
                    .accessibilityIdentifier("libraryAddToList-\(item.id)")
                Button { queuingSubject = .library(id: item.id, title: item.name) } label: { Label("Add to queue", systemImage: "list.number") }
                    .ppSmall()
                    .accessibilityIdentifier("libraryAddToQueue-\(item.id)")
                Spacer(minLength: 0)
            }
            }
        }
    }

    private func load() async {
        // `loaded` must be set on EVERY path. It used to return early with no
        // hub configured, leaving the spinner up forever on a fresh install —
        // which looks like the app is broken rather than unconfigured.
        defer { loaded = true }
        await queue.refreshCandidates()
        guard let hub = app.hub else {
            state = .noHub
            items = []
            return
        }
        // THREE OUTCOMES, NOT TWO (second review round). The first fix only separated "no hub configured"
        // from everything else, and the reviewer correctly refused to credit it: a CONFIGURED hub that
        // answers 404 still said "your Library is empty". That is the case that happens on EVERY hub today,
        // because no hub implements /v1/library yet — so the one message a real customer would actually see
        // was the false one. An empty Library is a fact about their Library. A 404 is a fact about the hub.
        // Saying the first when we mean the second sends someone looking for files that were never missing.
        // ASK THE MAC WHETHER IT CAN DESIGN. `cadReady` was declared `false` and assigned NOWHERE, so both
        // CAD doors permanently read "The design engine isn't installed on your Mac yet" on a Mac where it
        // runs perfectly well. -- and the screen had been telling him not to bother. The rows still opened,
        // which is why it survived: nothing was blocked, the app just lied about what it could do. Found by
        // an audit grepping for the ASSIGNMENT rather than the declaration; the unit tests only ever called
        // the pure function with `cadReady:` passed in, so they could never have caught it.
        //
        // It is its own task because a slow or missing CAD engine must not hold up the Library.
        Task { cadReady = await hub.cadIsAvailable() }
        Task { logoReady = (try? await hub.cadVocabulary())?.op("logo") != nil }
        Task { meshyReady = await MeshyReadiness.isReady(hub: hub) }
        do {
            items = try await hub.library()
            state = .ok
        } catch HubError.notFound {
            // The hub ANSWERED and has no Library. A fact about the hub.
            items = []
            state = .unavailable
        } catch {
            // THE HUB DID NOT ANSWER AT ALL. A fact about the network, and a different sentence. The user hit
            // this when his phone dropped off the VPN: Printers correctly said "Can't reach the hub", Jobs said
            // so too, and Make alone claimed "this hub doesn't offer a Library yet" -- blaming a missing feature
            // for a name that would not resolve. He went looking for the wrong problem, which is exactly what
            // this screen's three-way split was built to prevent, applied one case short.
            items = []
            state = .unreachable((error as? HubError)?.message ?? "Can't reach the hub.")
        }
    }
}

/// WHERE A `printerpilot://open?id=` LINK LANDS. Pulled out of the view so it can be TESTED, because the thing
/// it has to get right is a promise about links that already exist.
///
/// THE LINK TAKES A LIBRARY ID AND ALWAYS HAS. The Make screen's Library listing collapsed into the PrinterPilot
/// folder listing, so for most models the row the link should land on is now a FOLDER row, and a folder has no
/// ids -- it has paths. Changing the link was not an option: a link in a message or on someone's phone cannot be
/// rewritten. So the id is translated instead, through the Library listing the screen already loads, which is
/// the only thing that knows both halves.
///
/// The three answers are deliberately exhaustive, and `missing` is the ONLY one that shows the customer a
/// sentence. Before this change, an id whose model was in the folder would have scrolled to a row that no longer
/// existed: no error, no movement, nothing -- which is worse than being told.
enum MakeOpenLink: Equatable {
    /// A file in the customer's PrinterPilot folder: a row in `PilotFolderView`, found by path.
    case folderRow(path: String)
    /// A link, a file left where it was, or a hub-kept copy: still a Library row, below the folder.
    case libraryRow(id: String)
    /// No such model on this hub. The one case that says so on screen.
    case missing

    /// True when this entry IS one of the files the folder listing shows, which is the test for whether it is a
    /// folder row or a Library row.
    ///
    /// BOTH HALVES MATTER. `location == "folder"` alone is not enough: when the hub cannot find the file any
    /// more it keeps that location and drops `path`, so such an entry is absent from the folder listing as well
    /// and treating it as a folder row would make it unreachable from either list. That is the entry whose
    /// `detail` says the file was moved or deleted on the Mac -- the one the customer most needs to see.
    /// `shownInFolder` is the folder listing's OWN list of what it draws, and it is the half that stops this
    /// being a guess. `nil` means it has not read the folder yet, in which case the hub's `location` is the best
    /// answer available and is used. A path the listing does NOT show is a Library row, wherever the hub thinks
    /// the file lives -- see `MakeView.elsewhere` for the three ordinary ways that happens.
    static func isAFileInTheFolder(_ item: LibraryItem, shownInFolder: Set<String>? = nil) -> Bool {
        guard item.location == "folder", let path = item.path, !path.isEmpty else { return false }
        guard let shownInFolder else { return true }
        return shownInFolder.contains(path)
    }

    static func resolve(id: String, in items: [LibraryItem], shownInFolder: Set<String>? = nil) -> MakeOpenLink {
        guard let item = items.first(where: { $0.id == id }) else { return .missing }
        if isAFileInTheFolder(item, shownInFolder: shownInFolder), let path = item.path {
            return .folderRow(path: path)
        }
        return .libraryRow(id: item.id)
    }
}

/// When a failed Library load is worth trying again.
///
/// Pulled out of the view so it can be TESTED. The fix it carries was made because the screen latched
/// a failure: `task(id: app.hub == nil)` only re-runs when the hub appears or disappears, so after one
/// failed load the Make tab said "your Library isn't available" for as long as it stayed alive —
/// including after the hub came back and started answering perfectly. The hub's own access log showed
/// the user's phone receiving HTTP 200 while his screen still said the hub could not be asked.
///
/// A fix with no test pins nothing, and a test that greps the view's source pins spelling
/// rather than behaviour. So the decision lives here instead.
enum MakeRetry {
    static func shouldRetry(phase: ScenePhase, state: MakeView.LoadState) -> Bool {
        // Only coming back to the foreground, and only after a failure.
        //
        // Not on success: re-fetching every time the customer glances at another app would
        // put a pointless request on their home network every few seconds for nothing.
        //
        // Not on `noHub` either: there is no hub to ask, so retrying cannot help and the
        // screen already tells them to connect one.
        guard phase == .active else { return false }
        switch state {
        case .unavailable: return true
        // UNREACHABLE IS THE CASE THAT RETRYING EXISTS FOR. A hub that did not answer is a
        // hub that may answer in a moment: the VPN came back, the Mac woke up, the network
        // returned. Leaving this out would have shipped a retry that fires for the rarer
        // reason and not the common one.
        case .unreachable: return true
        case .ok, .noHub: return false
        }
    }
}
