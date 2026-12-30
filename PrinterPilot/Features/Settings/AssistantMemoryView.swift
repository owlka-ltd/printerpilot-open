import SwiftUI
import Combine

/// What the screen shows and does for "What the assistant remembers". Talks to the hub through `HubAPI` only.
///
/// A note leaves the list ONLY after the hub confirms the delete. A failed delete keeps it, with the hub's reason.
@MainActor
final class AssistantMemoryModel: ObservableObject {
    enum Phase: Equatable { case idle, loading, ready, unavailable(String) }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var notes: [ChatMemoryNote] = []
    @Published private(set) var promise: String?
    /// The last delete that failed, in words.
    @Published private(set) var failure: String?

    static let tooOld = "This hub is too old to show this. Update PrinterPilot on your Mac."
    private var hub: HubAPI?

    func configure(hub: HubAPI?) { self.hub = hub }

    func load() async {
        guard let hub else { phase = .unavailable("Connect your Mac to see this."); return }
        if notes.isEmpty { phase = .loading }
        do {
            let list = try await hub.chatMemory()
            notes = list.notes
            promise = list.promise
            phase = .ready
        } catch HubError.notFound {
            phase = .unavailable(Self.tooOld)
        } catch {
            if HubError.isCancellation(error) { return }
            if notes.isEmpty { phase = .unavailable(HubStore.describe(error)) }
            else { failure = HubStore.describe(error) }
        }
    }

    @discardableResult
    func forget(_ note: ChatMemoryNote) async -> Bool {
        guard let hub else { failure = "Connect your Mac first."; return false }
        do {
            try await hub.chatForgetMemory(id: note.id)
            notes.removeAll { $0.id == note.id }
            failure = nil
            return true
        } catch {
            if HubError.isCancellation(error) { return false }
            failure = HubStore.describe(error)
            return false
        }
    }

    @discardableResult
    func forgetAll() async -> Bool {
        guard let hub else { failure = "Connect your Mac first."; return false }
        do {
            _ = try await hub.chatForgetAllMemory()
            notes = []
            failure = nil
            return true
        } catch {
            if HubError.isCancellation(error) { return false }
            failure = HubStore.describe(error)
            return false
        }
    }
}

struct AssistantMemoryView: View {
    @StateObject private var model = AssistantMemoryModel()
    let hub: () -> HubAPI?
    @State private var confirmAll = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                switch model.phase {
                case .unavailable(let why):
                    MessageCard(icon: .chat, title: "Can't load these", message: why)
                case .idle, .loading:
                    ProgressView().tint(Theme.mark).frame(maxWidth: .infinity)
                case .ready:
                    if let p = model.promise, !p.isEmpty {
                        Text(p).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("assistantMemoryPromise")
                    }
                    if model.notes.isEmpty {
                        Text("The assistant has not kept any notes yet.").font(.ppBody).foregroundStyle(Theme.darkGrey)
                            .accessibilityIdentifier("assistantMemoryEmpty")
                    }
                    ForEach(model.notes) { note in row(note) }
                    if let f = model.failure {
                        Text(f).font(.ppCaptionSemi).foregroundStyle(Theme.danger).accessibilityIdentifier("assistantMemoryFailure")
                    }
                    if !model.notes.isEmpty {
                        Button("Forget everything", role: .destructive) { confirmAll = true }
                            .ppSecondary().accessibilityIdentifier("assistantMemoryForgetAll")
                    }
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("What the assistant remembers").navigationBarTitleDisplayMode(.inline)
        .confirmationDialog("Forget everything?", isPresented: $confirmAll, titleVisibility: .visible) {
            Button("Forget everything", role: .destructive) { Task { await model.forgetAll() } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Every note is deleted from your Mac. This cannot be undone.")
        }
        .refreshable { await model.load() }
        .task { model.configure(hub: hub()); await model.load() }
    }

    private func row(_ note: ChatMemoryNote) -> some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text(note.text).font(.ppBody).foregroundStyle(Theme.text)
                HStack {
                    if let t = note.topic, !t.isEmpty { Text(t).font(.ppCaption).foregroundStyle(Theme.muted) }
                    if let at = note.saved { Text(Format.weekdayTime(at)).font(.ppCaption).foregroundStyle(Theme.muted) }
                    Spacer(minLength: 0)
                    Button("Delete", role: .destructive) { Task { await model.forget(note) } }
                        .font(.ppCaptionSemi).buttonStyle(.plain).foregroundStyle(Theme.danger)
                        .accessibilityIdentifier("assistantMemoryDelete-\(note.id)")
                }
            }
        }
        // `.contain` first, or this id is handed to everything inside, the Delete button included (UX sweep).
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("assistantMemoryRow-\(note.id)")
    }
}
