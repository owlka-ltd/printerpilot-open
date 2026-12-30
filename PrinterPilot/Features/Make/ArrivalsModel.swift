import Foundation
import SwiftUI

/// A model arriving from the share sheet or a `printerpilot://` link, from the inbox to the Library.
///
/// The inbox is the source of truth. An item leaves it in exactly one place: `add`, after the hub has
/// returned a Library entry for it. "Not now", a failed upload, a missing hub, a dismissed sheet and a
/// killed app all leave it where it is, and `refresh()` (run on launch and every foreground) picks it up
/// again. Re-sending after a crash is safe because the inbox item's id is the hub's idempotency key.
@MainActor
final class ArrivalsModel: ObservableObject {
    enum Phase: Equatable {
        case review
        case adding
        /// Added. Carries the hub's one-line answer to "what was it prepared for", if it gave one.
        case added(inspection: String?)
        case failed(String)
    }

    let store: InboxStore?
    var hubProvider: () -> HubAPI?

    @Published private(set) var pending: [InboxItem] = []
    /// The item the arrival sheet is showing.
    @Published private(set) var presented: InboxItem?
    @Published private(set) var phase: Phase = .review
    /// Added this session, newest first. Make shows them at the top with a "just added" treatment.
    @Published private(set) var justAdded: [LibraryItem] = []
    /// Set by `printerpilot://open?id=`; Make consumes it.
    @Published var openLibraryID: String?
    /// Move to Make with nothing to open: a print's render was tapped and no Library model is behind it, and the customer
    /// chose to see Make anyway. `RootView` switches the tab and clears it.
    @Published var openMakeTab = false
    /// A print's render was tapped: the "This print" sheet shows what that print was made from, or the G-code the hub kept of it. `RootView`
    /// presents it over the current tab and it closes back to that tab.
    @Published var openPrint: PrintRenderRequest?
    /// A model a site browser opened from SETTINGS sent to Make. Settings is not Make, so it cannot open the adapt flow
    /// itself; it leaves the model here, the app moves to Make, and Make takes it. Nothing else sets this.
    /// Taken only after the Settings sheet has actually finished closing (see `HandoffSlot`), never on a timer.
    @Published private(set) var handoffSlot = HandoffSlot<SiteBrowserModel.Handoff>()
    var handoffReady: Bool { handoffSlot.isReady }
    func handOver(_ h: SiteBrowserModel.Handoff) { handoffSlot.leave(h) }
    /// The Settings sheet's presenter calls this from its `onDismiss`, which runs after the dismissal completes.
    func settingsDidDismiss() { handoffSlot.sheetGone() }
    /// Make's side: the model, once, and only once Settings is gone. nil otherwise.
    func takeHandoff() -> SiteBrowserModel.Handoff? { handoffSlot.take() }
    /// Set when a `printerpilot://` link was refused; the app shows it once.
    @Published var notice: String?
    /// The adapt flow for the model just added, or nil when it has no file or the hub has no adapt engine.
    @Published private(set) var adaptFlow: AdaptFlowModel?
    /// The Library entry just added, so the sheet can put the slicer settings and CAD options on the file that arrived.
    @Published private(set) var addedEntry: LibraryItem?

    private var snoozed = Set<String>()

    init(store: InboxStore?, hubProvider: @escaping () -> HubAPI? = { nil }) {
        self.store = store
        self.hubProvider = hubProvider
    }

    /// Items waiting that the customer has not been asked about this time round.
    var waitingCount: Int { pending.count }

    // MARK: Drain (launch, foreground)

    /// Re-reads the inbox. Idempotent: it changes nothing on disk except clearing stale half-written
    /// staging, and calling it twice shows the same state.
    func refresh() {
        guard let store else { return }
        store.sweepStaging()
        pending = store.pending()
        snoozed.formIntersection(pending.map(\.id))
        if presented == nil, let next = pending.first(where: { !snoozed.contains($0.id) }) {
            presented = next
            phase = .review
        }
    }

    // MARK: Customer actions

    /// "Not now": the item stays in the inbox, and the sheet does not come back until the next launch
    /// or until the customer taps "waiting" in Make.
    func notNow() {
        if let presented { snoozed.insert(presented.id) }
        presented = nil
        phase = .review
    }

    /// The sheet was closed without a choice (swiped away). Same as "Not now", unless it was already added.
    func sheetClosed() {
        switch phase {
        case .added: finish()
        case .adding: presented = nil   // an upload in flight carries on; the item stays until the hub accepts it
        default: notNow()
        }
    }

    /// After "Added": close, and show the next waiting item, if any.
    func finish() {
        presented = nil
        adaptFlow = nil
        addedEntry = nil
        phase = .review
        refresh()
    }

    /// Make's "N waiting" row.
    func presentWaiting() {
        snoozed.removeAll()
        refresh()
    }

    func add(_ item: InboxItem) async {
        guard let store, phase != .adding else { return }
        phase = .adding
        guard let hub = hubProvider() else {
            phase = .failed("Connect a hub in Settings first. This is kept safe on your phone until you do.")
            return
        }
        var fileURL: URL?
        if item.kind == .file {
            guard let url = store.payloadURL(for: item) else {
                phase = .failed("That file is no longer on this phone. Please share it again.")
                return
            }
            fileURL = url
        }
        let origin = ModelOrigin(clientId: item.id, kind: item.kind == .file ? "file" : "bookmark",
                                 filename: item.filename, sourceUrl: item.url, sourceSite: item.sourceSite,
                                 title: item.title, author: item.author, license: item.license,
                                 thumbnailUrl: item.thumbnailUrl)
        let entry: LibraryItem
        do {
            entry = try await hub.importModel(fileURL: fileURL, origin: origin)
        } catch HubError.notFound {
            phase = .failed("Your hub can't take models yet. This is kept safe on your phone.")
            return
        } catch {
            phase = .failed("Couldn't reach your hub. This is kept safe on your phone; try again in a moment.")
            return
        }
        // The hub has it. Only now does the inbox let go.
        store.remove(id: item.id)
        pending.removeAll { $0.id == item.id }
        snoozed.remove(item.id)
        justAdded.removeAll { $0.id == entry.id }
        justAdded.insert(entry, at: 0)
        // The handoff to the adapt flow. Optional: any failure, a 404 above all, is silent.
        var inspection: AdaptInspection?
        if let path = entry.path { inspection = try? await hub.inspectAdapt(path: path) }
        adaptFlow = nil
        addedEntry = entry
        if let path = entry.path, let inspection {
            adaptFlow = AdaptFlowModel(path: path, name: entry.name, inspection: inspection, hubProvider: hubProvider)
        }
        phase = .added(inspection: inspection?.sentence)
    }

    // MARK: printerpilot:// links

    /// Validates the link and, for an import, puts it in the inbox so the customer sees it first.
    /// Nothing is fetched here.
    func handle(url: URL) {
        switch ImportURLPolicy.parse(url) {
        case .failure:
            notice = "That link isn't one PrinterPilot can open, so it was ignored."
        case .success(.open(let id)):
            openLibraryID = id
        case .success(.printer):
            // Navigation, not an arrival. `RootView.onOpenURL` answers this one before it reaches
            // here; the case exists so adding a route to `ImportURLPolicy` cannot silently fall
            // into `.failure` and tell the customer their own notification is an unopenable link.
            break
        case .success(.importLink(let link)):
            guard let store else { notice = "PrinterPilot couldn't save that link on this phone."; return }
            let known = store.pending().first { $0.kind == .link && $0.url == link.absoluteString }
            let item: InboxItem
            if let known { item = known } else {
                do { item = try store.add(ShareIntake.linkItem(url: link, title: nil)) }
                catch { notice = "PrinterPilot couldn't save that link on this phone."; return }
            }
            snoozed.remove(item.id)
            pending = store.pending()
            if presented == nil { presented = item; phase = .review }
        }
    }
}
