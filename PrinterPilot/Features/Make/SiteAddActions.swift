import SwiftUI
import WebKit

/// Which pages are a MODEL's page (the thing worth keeping), as a pure rule so it is a test. MakerWorld's are
/// `/en/models/12345-name`; Printables' are `/model/123-name`. A search, a home page or a profile is not one.
enum SitePageInfo {
    static func isModelPage(_ url: URL?) -> Bool {
        guard let url, let site = ModelSite.owning(url) else { return false }
        let parts = url.path.lowercased().split(separator: "/").map(String.init)
        switch site {
        case .makerworld: return parts.contains("models") && parts.count > (parts.firstIndex(of: "models") ?? 0) + 1
        case .printables: return parts.first == "model" && parts.count > 1 || (parts.count > 2 && parts[1] == "model")
        case .myminifactory:
            // `/object/12345` and the long form `/object/3d-print-<slug>-12345`; a bare `/object` or `/object/` is not a model.
            return parts.first == "object" && parts.count > 1
        case .thingiverse: return parts.first.map { $0.hasPrefix("thing:") && $0.count > "thing:".count } ?? false
        }
    }

    /// The page as a thing to put on a list or a queue: its address, its title with the site's tail cut off, and the cover picture.
    static func subject(url: URL, title: String?, thumbnail: String?) -> ListSubject {
        var t = (title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        for tail in [" - MakerWorld", " | MakerWorld", " | Printables.com", " - Printables.com", " | Printables", " - Thingiverse", " | MyMiniFactory", " - MyMiniFactory"] {
            if t.hasSuffix(tail) { t = String(t.dropLast(tail.count)) }
        }
        if t.isEmpty { t = ModelSite.owning(url)?.title ?? url.host ?? "Model" }
        return .link(url: url.absoluteString, title: t, thumbnailUrl: thumbnail)
    }
}

/// "Add to list" and "Add to queue" on a MakerWorld / Printables page. It reads the page the customer is LOOKING at (address,
/// title, cover picture) and hands it to the shared sheets, so the site pages, the Make tab and the native screens another change is
/// building all use the same two sheets. Nothing is downloaded and nothing is queued for printing: a queued link is a row that says
/// "Needs preparing".
struct SiteAddActions: View {
    let hubProvider: () -> HubAPI?
    /// The web view being looked at.
    let webView: () -> WKWebView?
    @StateObject private var lists = ListsModel()
    @StateObject private var queue = QueueModel()
    @StateObject private var store = HubStore()
    @State private var listSubject: ListSubject?
    @State private var queueSubject: ListSubject?
    @State private var problem: String?

    var body: some View {
        Menu {
            Button { Task { await pick { listSubject = $0 } } } label: { Label("Add to list", systemImage: "text.badge.plus") }
                .accessibilityIdentifier("siteAddToList")
            Button { Task { await pick { queueSubject = $0 } } } label: { Label("Add to queue", systemImage: "list.number") }
                .accessibilityIdentifier("siteAddToQueue")
        } label: {
            Image(systemName: "plus.circle")
        }
        .accessibilityLabel("Add this model to a list or a queue")
        .accessibilityIdentifier("siteAddMenu")
        .sheet(item: $listSubject) { s in AddToListSheet(subject: s).environmentObject(lists) }
        .sheet(item: $queueSubject) { s in
            QueuePickerSheet(title: s.title) { qid in s.queueRequest(queue: qid) }
                .environmentObject(queue).environmentObject(store)
        }
        .alert("Open a model first", isPresented: Binding(get: { problem != nil }, set: { if !$0 { problem = nil } })) {
            Button("OK") { problem = nil }
        } message: { Text(problem ?? "") }
    }

    private func pick(_ then: (ListSubject) -> Void) async {
        guard let web = webView(), SitePageInfo.isModelPage(web.url), let url = web.url else {
            problem = "Open the page of a model on MakerWorld, Printables, Thingiverse or MyMiniFactory, then add it."
            return
        }
        let hub = hubProvider()
        lists.configure(hub: hub); queue.configure(hub: hub); store.configure(hub: hub)
        await store.refresh(); await queue.refresh()
        let cover = try? await web.evaluateJavaScript(
            "(document.querySelector('meta[property=\"og:image\"]')||{}).content||''") as? String
        then(SitePageInfo.subject(url: url, title: web.title, thumbnail: (cover?.isEmpty ?? true) ? nil : cover))
    }
}

/// The two shared sheets, for a site model that is now IN THE LIBRARY: `AddToListSheet` and `QueuePickerSheet`, with the
/// same `ListSubject.library(id:title:)` a Library row in Make hands them. Used by the native model page and the card menu.
/// It owns its own lists, queue and printers models (as `SiteAddActions` does), so a site screen needs nothing injected.
struct SiteListQueueSheets: ViewModifier {
    @Binding var list: ListSubject?
    @Binding var queue: ListSubject?
    let hubProvider: () -> HubAPI?
    @StateObject private var lists = ListsModel()
    @StateObject private var queueModel = QueueModel()
    @StateObject private var store = HubStore()

    func body(content: Content) -> some View {
        content
            .onAppear { prepare() }
            .onChange(of: list?.id) { _, id in if id != nil { prepare() } }
            .onChange(of: queue?.id) { _, id in if id != nil { prepare(); Task { await store.refresh() } } }
            .sheet(item: $list) { s in AddToListSheet(subject: s).environmentObject(lists) }
            .sheet(item: $queue) { s in
                QueuePickerSheet(title: s.title) { qid in s.queueRequest(queue: qid) }
                    .environmentObject(queueModel).environmentObject(store)
            }
    }

    /// Connected once, and again only if the hub was missing: re-configuring while a sheet is reading would empty it.
    private func prepare() {
        guard lists.hub == nil, let hub = hubProvider() else { return }
        lists.configure(hub: hub); queueModel.configure(hub: hub); store.configure(hub: hub)
    }
}
