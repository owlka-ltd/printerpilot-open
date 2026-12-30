import SwiftUI

/// "Add to queue": pick the queue, and the thing goes on the end of it. Reusable from anywhere that can describe what to queue:
/// a Library model, a printer's own file, a site page, a file a history row printed. It never starts anything.
///
///     QueuePickerSheet(title: "Tall lighthouse", feeding: nil) { queueId in subject.queueRequest(queue: queueId) }
///
/// `feeding` limits the choice to queues that feed one printer (a file already ON a printer can only print there).
struct QueuePickerSheet: View {
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    let title: String
    var feeding: String? = nil
    /// Builds the request for the chosen queue (nil queue = an older hub with no named queues).
    let request: (_ queueId: String?) -> AddToQueueRequest
    var onDone: (QueueEntry) -> Void = { _ in }
    @State private var working = false
    @State private var problem: String?
    @State private var done: String?

    /// The queues on offer, his order. An older hub has none, and then there is one choice: the queue.
    static func choices(_ queues: [QueueInfo], feeding printerId: String?) -> [QueueInfo] {
        guard let printerId else { return queues }
        let fits = queues.filter { $0.allPrinters || $0.printers.contains(printerId) }
        // That printer's own queue first, then the others that feed it.
        return fits.filter { !$0.allPrinters && $0.printers == [printerId] } + fits.filter { $0.allPrinters || $0.printers != [printerId] }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    Text(title).font(.ppHeadline).foregroundStyle(Theme.text)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    SectionLabel("Which queue?").accessibilityAddTraits(.isHeader)
                    let list = Self.choices(queue.queues, feeding: feeding)
                    if list.isEmpty && queue.queues.isEmpty {
                        row(name: "Up next", feeds: "Any printer", id: "default") { await add(nil) }
                    }
                    ForEach(list) { q in
                        row(name: q.name, feeds: QueueText.feedsLine(q, printers: store.printers), id: q.id) { await add(q.id) }
                    }
                    if let done {
                        Text(done).font(.ppCaptionSemi).foregroundStyle(Theme.success)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("queuePickerDone")
                    }
                    if let problem {
                        Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("queuePickerProblem")
                    }
                    Text("Adding it does not start anything. When a printer is free, the app asks first.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 24)
            }
            .ppScreen()
            .navigationTitle("Add to queue")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
        .task { if queue.queues.isEmpty { await queue.refresh() } }
    }

    private func row(name: String, feeds: String?, id: String, _ action: @escaping () async -> Void) -> some View {
        Button { Task { await action() } } label: {
            Card(padding: 12) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        if let feeds { Text(feeds).font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .plus, size: 15, stroke: 2, color: Theme.mark)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(working)
        .accessibilityIdentifier("queuePick-\(id)")
        .uiProbe("queuePick-\(id)")
    }

    private func add(_ queueId: String?) async {
        working = true
        problem = nil
        defer { working = false }
        if let e = await queue.add(request(queueId)) {
            let qname = queue.queues.first { $0.id == (queueId ?? e.queueId) }?.name ?? "the queue"
            done = "Added to \(qname). It will not start by itself."
            onDone(e)
            try? await Task.sleep(nanoseconds: 700_000_000)
            dismiss()
        } else {
            problem = queue.notice ?? "The hub could not add that."
        }
    }
}
