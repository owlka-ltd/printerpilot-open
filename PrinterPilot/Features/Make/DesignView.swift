import SwiftUI

/// Designs made on the Mac: what you have, and a way to start a new one.
///
/// The Mac has had a working design engine for some time -- it builds real geometry with a pinned kernel,
/// checks the result is solid, one piece and watertight, and exports STL, 3MF and STEP. None of it was
/// reachable from the phone, which is why the user's list of what is missing began with "no cad".
///
/// STARTING FROM A SHAPE AND A FEW NUMBERS, NOT FROM A SENTENCE. Describing a part in words needs a
/// language model, and whether one is configured is the customer's business and their money. Shapes and
/// sizes need no model at all, so the whole loop works today: pick, size, build, check, print. The
/// sentence version can arrive later without this changing.
@MainActor
final class DesignModel: ObservableObject {
    @Published var designs: [CadDesignSummary] = []
    @Published var loaded = false
    @Published var problem: String?
    @Published var building = false

    private let hub: () -> HubAPI?
    init(hub: @escaping () -> HubAPI?) { self.hub = hub }

    func load() async {
        defer { loaded = true }
        guard let h = hub() else { problem = "Connect your Mac first."; return }
        do {
            designs = try await h.cadDesigns()
            problem = nil
        } catch {
            designs = []
            problem = (error as? HubError)?.message ?? error.localizedDescription
        }
    }

    /// -> the new revision, or nil with `problem` set. Returning the revision rather than just
    /// succeeding means the caller can show the checks straight away, which is the point of building.
    func create(draft: ShapeDraft, name: String) async -> CadRevision? {
        guard let h = hub() else { problem = "Connect your Mac first."; return nil }
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { problem = "Give it a name."; return nil }
        building = true
        defer { building = false }
        do {
            let rev = try await h.createCadDesign(part: draft.part(name: trimmed),
                                                  intent: "Started from the \(draft.spec.name.lowercased()) shape.")
            problem = nil
            await load()
            return rev
        } catch {
            // The hub's own words. It knows WHY a shape was refused -- a wall thinner than a nozzle, a
            // size past the build plate -- and the app does not, so paraphrasing would lose the reason.
            problem = (error as? HubError)?.message ?? error.localizedDescription
            return nil
        }
    }
}

struct DesignView: View {
    @EnvironmentObject private var app: AppModel
    @StateObject private var model: DesignModel
    @StateObject private var library: ShapeLibrary
    private let hub: () -> HubAPI?
    @Environment(\.dismiss) private var dismiss
    @State private var starting = false
    @State private var asking = false
    @State private var steppingDesign = false
    @State private var justBuilt: CadRevision?

    /// OPEN ON THE SHAPES, NOT ON A LIST OF OLD DESIGNS.
    ///
    /// The user, with a screenshot of the shape picker The row is called "Start from a shape" and it opened
    /// the DESIGNS LIST -- so the one thing its name promises took a second tap, and a customer with no
    /// designs yet landed on an empty screen telling them to start from a shape. The list is still here,
    /// behind Close, for anyone coming back to work they have already done.
    init(hub: @escaping () -> HubAPI?, openShapesFirst: Bool = false) {
        self.hub = hub
        _model = StateObject(wrappedValue: DesignModel(hub: hub))
        _library = StateObject(wrappedValue: ShapeLibrary(hub: hub))
        _starting = State(initialValue: openShapesFirst)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    if !model.loaded {
                        ProgressView().tint(Theme.mark).padding(.top, 60)
                    } else {
                        if let problem = model.problem {
                            MessageCard(icon: .workbench, title: "Can't reach your designs", message: problem)
                                .accessibilityIdentifier("designProblem")
                        } else if model.designs.isEmpty {
                            MessageCard(icon: .workbench, title: "No designs yet",
                                        message: "Start from a shape, give it a size, and your Mac will build it and tell you whether it will print.")
                                .accessibilityIdentifier("designEmpty")
                        }
                        ForEach(model.designs) { d in
                            NavigationLink(value: d) { designRow(d) }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("design-\(d.id)")
                        }
                    }
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 24)
            }
            .ppScreen()
            .navigationTitle("Designs")
            .navigationBarTitleDisplayMode(.inline)
            .navigationDestination(for: CadDesignSummary.self) { d in
                DesignDetailView(design: d, hub: { app.hub })
            }
            .toolbar {
                // A WAY OUT. This sheet had none: the only exit was swiping it down, which is a gesture
                // nobody is told about and which VoiceOver does not offer at all. Found by the UI test
                // added after the rows shipped doing nothing -- it could get IN and then not back out.
                ToolbarItem(placement: .topBarLeading) {
                    Button(role: .close) { dismiss() }
                        .accessibilityLabel("Close")
                        .accessibilityIdentifier("designsClose")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { asking = true } label: { Image(systemName: "sparkles") }
                        .accessibilityLabel("Describe a design")
                        .accessibilityIdentifier("askDesignButton")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { steppingDesign = true } label: { Image(systemName: "list.number") }
                        .accessibilityLabel("Design by steps")
                        .accessibilityIdentifier("stepDesignButton")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { starting = true } label: { IconName.plus.toolbarImage }
                        .accessibilityLabel("Start a new design")
                        .accessibilityIdentifier("newDesignButton")
                }
            }
        }
        .task { await model.load() }
        .sheet(isPresented: $starting) {
            NewDesignSheet(model: model, library: library, hub: hub) { built in
                starting = false
                justBuilt = built
            }
        }
        .fullScreenCover(isPresented: $steppingDesign, onDismiss: { Task { await model.load() } }) {
            CadWorkbenchView(hub: hub)
        }
        .sheet(isPresented: $asking, onDismiss: { Task { await model.load() } }) { AskDesignSheet(hub: hub) }
        .sheet(item: $justBuilt) { rev in
            NavigationStack { DesignResultView(revision: rev, hub: hub) }
        }
    }

    private func designRow(_ d: CadDesignSummary) -> some View {
        Card(padding: 12) {
            HStack(spacing: 12) {
                LineIcon(name: .workbench, size: 22, stroke: 1.8, color: Theme.mark).frame(width: 30)
                VStack(alignment: .leading, spacing: 3) {
                    Text(d.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(d.revisions == 1 ? "1 version" : "\(d.revisions) versions")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 8)
                LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

extension CadDesignSummary: Hashable {
    static func == (a: CadDesignSummary, b: CadDesignSummary) -> Bool { a.id == b.id && a.head == b.head }
    func hash(into h: inout Hasher) { h.combine(id); h.combine(head) }
}

extension CadRevision: Identifiable {
    var id: String { revision }
}
