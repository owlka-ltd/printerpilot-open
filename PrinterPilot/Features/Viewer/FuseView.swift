import SwiftUI

/// "Fix loose pieces": check whether a 3MF/STL on the hub is built from separate pieces that only touch at their edges, and for
/// a 3MF fuse them into a new file. Driven by `FuseModel`; every sentence is the hub's or comes from `FuseWork`.
struct FuseView: View {
    @EnvironmentObject private var app: AppModel
    @StateObject private var model: FuseModel
    @State private var viewing: ModelSource?
    @State private var slicing: SliceFlowModel?
    @State private var problem: String?

    init(hub: @escaping () -> HubAPI?, path: String, name: String) {
        _model = StateObject(wrappedValue: FuseModel(hub: hub, path: path, name: name))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("Fix loose pieces").font(.ppTitle).foregroundStyle(Theme.text)
                HStack(spacing: 12) {
                    FilePicture(request: .file(path: model.path, kind: ModelWork.formatOf(path: model.path)?.lowercased()), width: 56)
                    Text(model.name).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                content
            }
            .padding(Theme.pad).frame(maxWidth: .infinity, alignment: .leading)
        }
        .ppScreen()
        // The sheet opens because the customer tapped "Fix loose pieces"; that tap is what asks the hub. Nothing before it.
        .task { if model.phase == .idle { await model.check() } }
        .sheet(item: $viewing) { s in ModelViewerSheet(source: s).environmentObject(app).environmentObject(app.store) }
        .sheet(item: $slicing) { flow in
            ModelPageSheet(flow: flow).environmentObject(app).environmentObject(app.store)
        }
        .alert("Can't open that", isPresented: Binding(get: { problem != nil }, set: { if !$0 { problem = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(problem ?? "") }
    }

    @ViewBuilder private var content: some View {
        switch model.phase {
        case .idle:
            Text("Some models, pixel art for one, are built from separate pieces that only touch at their edges. They can print as loose islands. This checks whether this one is, and for a 3MF can fuse the pieces into a new file. Your original is never changed.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
            Button { Task { await model.check() } } label: { Text("Check this model") }
                .ppPrimary().accessibilityIdentifier("fuseCheck").uiProbe("fuseCheck")
        case .checking:
            progress("Checking the pieces…")
        case .fusing:
            progress("Fusing the pieces…")
        case .failed(let why):
            words(why, id: "fuseProblem")
            Button { Task { await model.check() } } label: { Text("Check again") }.ppSecondary()
        case .checked(let v):
            checked(v)
        case .done(let d):
            done(d)
        }
    }

    @ViewBuilder private func checked(_ v: FuseWork.Verdict) -> some View {
        switch v {
        case .refused(let why):
            words(why, id: "fuseRefused")
        case .notNeeded(let headline, let details, _):
            words(headline, id: "fuseHeadline")
            ForEach(Array(details.enumerated()), id: \.offset) { _, d in words(d, id: nil) }
        case .needed(let headline, let details, let offer, let canFuse, let whyNot):
            words(headline, id: "fuseHeadline")
            ForEach(Array(details.enumerated()), id: \.offset) { _, d in words(d, id: nil) }
            if canFuse {
                if let offer { words(offer, id: "fuseOffer") }
                Button { Task { await model.fuse() } } label: { Text("Fuse them") }
                    .ppPrimary().accessibilityIdentifier("fuseApply").uiProbe("fuseApply")
            } else if let whyNot {
                words(whyNot, id: "fuseNoApply")
            }
        }
    }

    @ViewBuilder private func done(_ d: FuseWork.Done) -> some View {
        Text(d.title).font(.ppHeadline).foregroundStyle(Theme.text).accessibilityIdentifier("fuseDoneTitle")
        ForEach(Array(d.lines.enumerated()), id: \.offset) { _, l in words(l, id: nil) }
        if let f = d.footnote { Text(f).font(.ppCaption).foregroundStyle(Theme.muted) }
        if let file = d.file {
            HStack(spacing: 12) {
                FilePicture(request: .file(path: file.path, kind: "3mf"), width: 56)
                Text(file.name).font(.ppCaption).foregroundStyle(Theme.muted)
            }
            Button { viewing = .hubPath(file.path, name: file.name) } label: { Text("See the fixed model") }
                .ppSecondary().accessibilityIdentifier("fuseOpenViewer").uiProbe("fuseOpenViewer")
            Button { Task { await openSlicer(path: file.path, name: file.name) } } label: { Text("Open it in slicer settings") }
                .ppSecondary().accessibilityIdentifier("fuseOpenSlicer").uiProbe("fuseOpenSlicer")
        }
    }

    private func progress(_ text: String) -> some View {
        HStack(spacing: 10) { ProgressView().tint(Theme.mark); Text(text).font(.ppCaption).foregroundStyle(Theme.muted) }
    }

    private func words(_ t: String, id: String?) -> some View {
        Text(t).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier(id ?? "fuseLine")
    }

    private func openSlicer(path: String, name: String) async {
        do { slicing = try await FileToolsRoute.flow(for: .hubPath(path, name: name), preferredPrinter: nil, app: app) }
        catch let f as FileToolsRoute.Failure { problem = f.message }
        catch { problem = HubStore.describe(error) }
    }
}

struct FuseSheet: View {
    @EnvironmentObject private var app: AppModel
    @Environment(\.dismiss) private var dismiss
    let path: String
    let name: String

    var body: some View {
        NavigationStack {
            FuseView(hub: { [weak app] in app?.hub }, path: path, name: name)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
    }
}
