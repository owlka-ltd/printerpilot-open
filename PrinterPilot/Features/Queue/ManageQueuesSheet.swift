import SwiftUI

/// What the editor turns into a request. Pure, so each rule is a test.
enum QueueEditorLogic {
    /// "All printers", or the chosen printers in the order the customer's printers are listed. nil when nothing is chosen: a
    /// queue that feeds no printer would never be offered to one, so the editor will not save it.
    static func links(all: Bool, selected: Set<String>, printerOrder: [String]) -> QueueLinks? {
        if all { return .all }
        let ordered = printerOrder.filter { selected.contains($0) } + selected.subtracting(printerOrder).sorted()
        return ordered.isEmpty ? nil : .printers(ordered)
    }

    static func canSave(name: String, all: Bool, selected: Set<String>) -> Bool {
        !name.trimmingCharacters(in: .whitespaces).isEmpty && (all || !selected.isEmpty)
    }
}

/// "Manage queues": add a queue, rename it, change which printers it feeds, reorder the queues, delete one. Reached from a button
/// in the Jobs list, not a tab. The order of the queues is a priority: a free printer is offered the next job from the first queue
/// linked to it that has one.
struct ManageQueuesSheet: View {
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    @State private var editing: QueueEdit?
    @State private var deleting: QueueInfo?
    @State private var editMode: EditMode = .inactive

    var body: some View {
        NavigationStack {
            List {
                if let n = queue.notice {
                    Text(n).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                        .listRowBackground(Color.clear)
                        .accessibilityIdentifier("manageQueuesNotice")
                }
                Section {
                    ForEach(queue.queues) { q in
                        Button { editing = QueueEdit(queue: q) } label: { row(q) }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("manageQueue-\(q.id)")
                            .uiProbe("manageQueue-\(q.id)")
                            .swipeActions(edge: .trailing) {
                                Button { requestDelete(q) } label: { Label("Delete", systemImage: "trash") }.tint(Theme.danger)     // not .destructive: see AskFirstSwipeTests
                            }
                    }
                    .onMove { from, to in Task { await queue.orderQueues(from: from, to: to) } }
                } header: {
                    Text("Your queues, in priority order")
                } footer: {
                    Text("A free printer is offered the next job from the first queue linked to it that has one. \(QueueText.neverStarts)")
                }
                Section {
                    Button { editing = QueueEdit(queue: nil) } label: {
                        Label("Add a queue", systemImage: "plus")
                    }
                    .accessibilityIdentifier("manageQueuesAdd")
                    .uiProbe("manageQueuesAdd")
                }
            }
            .environment(\.editMode, $editMode)
            .navigationTitle("Manage queues")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }
                ToolbarItem(placement: .primaryAction) {
                    if queue.queues.count > 1 { EditButton().accessibilityIdentifier("manageQueuesReorder") }
                }
            }
            .sheet(item: $editing) { edit in
                QueueEditorSheet(edit: edit).environmentObject(queue).environmentObject(store)
            }
            .sheet(item: $deleting) { q in
                DeleteQueueSheet(target: q).environmentObject(queue)
            }
        }
        .presentationDetents([.large])
    }

    private func row(_ q: QueueInfo) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(q.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                if let feeds = QueueText.feedsLine(q, printers: store.printers) {
                    Text(feeds).font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
            Spacer(minLength: 8)
            Text(q.entryIds.isEmpty ? "Empty" : "\(q.entryIds.count) job\(q.entryIds.count == 1 ? "" : "s")")
                .font(.ppCaption).foregroundStyle(Theme.muted)
        }
        .contentShape(Rectangle())
    }

    private func requestDelete(_ q: QueueInfo) {
        if q.entryIds.isEmpty {
            Task { await queue.deleteQueue(q.id, moveTo: nil) }
        } else {
            deleting = q
        }
    }
}

struct QueueEdit: Identifiable {
    let id = UUID()
    var queue: QueueInfo?
}

/// Name and printers for one queue (new or existing).
struct QueueEditorSheet: View {
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    let edit: QueueEdit
    @State private var name = ""
    @State private var all = false
    @State private var selected: Set<String> = []
    @State private var working = false
    @State private var loaded = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Name") {
                    TextField("For example, Christmas batch", text: $name)
                        .accessibilityIdentifier("queueEditorName")
                }
                Section {
                    Toggle("All printers", isOn: $all).accessibilityIdentifier("queueEditorAll")
                    if !all {
                        ForEach(store.printers) { p in
                            Button {
                                if selected.contains(p.id) { selected.remove(p.id) } else { selected.insert(p.id) }
                            } label: {
                                HStack {
                                    Text(p.name).foregroundStyle(Theme.text)
                                    Spacer()
                                    if selected.contains(p.id) { LineIcon(name: .check, size: 16, stroke: 2.2, color: Theme.mark) }
                                }
                            }
                            .accessibilityIdentifier("queueEditorPrinter-\(p.id)")
                            .accessibilityAddTraits(selected.contains(p.id) ? .isSelected : [])
                        }
                    }
                } header: {
                    Text("Which printers does it feed?")
                } footer: {
                    Text("A job only prints on a printer this queue feeds and that its file suits. Nothing starts by itself.")
                }
                if let n = queue.notice {
                    Text(n).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                }
            }
            .navigationTitle(edit.queue == nil ? "New queue" : "Edit queue")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(working ? "Saving..." : "Save") { Task { await save() } }
                        .disabled(working || !QueueEditorLogic.canSave(name: name, all: all, selected: selected))
                        .accessibilityIdentifier("queueEditorSave")
                }
            }
            .onAppear {
                guard !loaded else { return }
                loaded = true
                if let q = edit.queue { name = q.name; all = q.allPrinters; selected = Set(q.printers) }
            }
        }
        .presentationDetents([.large])
    }

    private func save() async {
        guard let links = QueueEditorLogic.links(all: all, selected: selected, printerOrder: store.printers.map(\.id)) else { return }
        working = true
        defer { working = false }
        let n = name.trimmingCharacters(in: .whitespaces)
        let ok: Bool
        if let q = edit.queue {
            ok = await queue.editQueue(q.id, name: n == q.name ? nil : n, printers: links)
        } else {
            ok = await queue.createQueue(name: n, printers: links) != nil
        }
        if ok { dismiss() }
    }
}

/// A queue with jobs cannot just disappear: the customer says which queue they move to. No file is deleted.
struct DeleteQueueSheet: View {
    @EnvironmentObject private var queue: QueueModel
    @Environment(\.dismiss) private var dismiss
    let target: QueueInfo

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(queue.queues.filter { $0.id != target.id }) { dest in
                        Button {
                            Task { if await queue.deleteQueue(target.id, moveTo: dest.id) { dismiss() } }
                        } label: {
                            Text(dest.name).foregroundStyle(Theme.text)
                        }
                        .accessibilityIdentifier("deleteQueueMoveTo-\(dest.id)")
                    }
                } header: {
                    Text("\(target.name) has \(target.entryIds.count) job\(target.entryIds.count == 1 ? "" : "s"). Move them to")
                } footer: {
                    Text("Deleting a queue deletes no file. If the new queue's printers cannot print a job, the hub says so and nothing changes.")
                }
                if let n = queue.notice {
                    Text(n).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                }
            }
            .navigationTitle("Delete \(target.name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
    }
}
