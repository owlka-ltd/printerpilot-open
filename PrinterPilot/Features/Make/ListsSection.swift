import SwiftUI

/// What opens a list's page.
struct ListRoute: Hashable, Identifiable { let id: String }

/// THE LISTS SECTION OF THE MAKE TAB (no new tab). A row per list with its count and a few pictures; tap one for its picture grid. "To print"
/// is always there; he can make others ("Christmas", "Gifts"). A list holds references, so nothing here prints or deletes a file.
struct ListsSection: View {
    @EnvironmentObject private var lists: ListsModel
    @Binding var open: ListRoute?
    @State private var creating = false
    @State private var newName = ""

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                SectionLabel("Lists").accessibilityAddTraits(.isHeader).uiProbe("label-lists")
                Button { creating = true } label: {
                    LineIcon(name: .plus, size: 15, stroke: 2, color: Theme.mark).frame(width: 32, height: 32)
                }
                .accessibilityLabel("New list")
                .accessibilityIdentifier("listsNew")
                .uiProbe("listsNew")
            }
            switch lists.phase {
            case .unavailable(let why):
                MessageCard(icon: .queue, title: "Lists are not available", message: why)
                    .accessibilityIdentifier("listsUnavailable")
                    .uiProbe("listsUnavailable")
            case .idle, .loading:
                ProgressView().tint(Theme.mark).padding(.vertical, 6)
            case .ready:
                ForEach(lists.lists) { l in
                    Button { open = ListRoute(id: l.id) } label: { row(l) }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("listRow-\(l.id)")
                        .uiProbe("listRow-\(l.id)")
                }
            }
        }
        .task { await lists.refresh() }
        .alert("New list", isPresented: $creating) {
            TextField("For example, Gifts", text: $newName)
            Button("Make it") {
                let n = newName.trimmingCharacters(in: .whitespaces)
                newName = ""
                if !n.isEmpty { Task { await lists.create(name: n) } }
            }
            Button("Cancel", role: .cancel) { newName = "" }
        }
    }

    private func row(_ l: PrintList) -> some View {
        Card(padding: 12) {
            HStack(spacing: 10) {
                HStack(spacing: -10) {
                    ForEach(Array(l.items.prefix(3).enumerated()), id: \.element.id) { _, item in
                        FilePicture(request: item.picture, width: 36, corner: 9)
                            .overlay(RoundedRectangle(cornerRadius: 9).stroke(Theme.surface, lineWidth: 2))
                    }
                }
                .frame(minWidth: 36, alignment: .leading)
                VStack(alignment: .leading, spacing: 2) {
                    Text(l.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(ListsLogic.countText(l.items.count)).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 8)
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
        }
    }
}

/// One list: a grid of pictures. Add and remove, rename, reorder, move an item to another list, and "Queue this".
struct ListDetailView: View {
    @EnvironmentObject private var lists: ListsModel
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    let listId: String
    @State private var picked: ListItem?
    @State private var queuing: ListItem?
    @State private var moving: ListItem?
    @State private var renaming = false
    @State private var nameText = ""
    @State private var reordering = false
    @State private var confirmDelete = false

    private var list: PrintList? { lists.list(listId) }
    private let columns = [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)]

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                if let n = lists.notice {
                    Text(n).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("listNotice")
                }
                if let list {
                    if list.items.isEmpty {
                        MessageCard(icon: .queue, title: "Nothing on this list yet",
                                    message: "Use Add to list on a model in your Library, or on a model page from MakerWorld, Printables, Thingiverse or MyMiniFactory. A list only remembers things; it never prints.")
                            .accessibilityIdentifier("listEmpty")
                    } else {
                        LazyVGrid(columns: columns, spacing: 10) {
                            ForEach(list.items) { item in
                                Button { picked = item } label: { tile(item) }
                                    .buttonStyle(.plain)
                                    .accessibilityIdentifier("listItem-\(item.id)")
                                    .uiProbe("listItem-\(item.id)")
                            }
                        }
                    }
                } else {
                    Text("This list is gone. Pull back to the Make tab.").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
            .padding(.horizontal, Theme.pad)
            .padding(.bottom, 24)
        }
        .ppScreen()
        .navigationTitle(list?.name ?? "List")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Button("Rename") { nameText = list?.name ?? ""; renaming = true }
                    if (list?.items.count ?? 0) > 1 { Button("Reorder") { reordering = true } }
                    if list?.isDefault == false {
                        Button("Delete list", role: .destructive) { confirmDelete = true }
                    }
                } label: { Image(systemName: "ellipsis.circle") }
                .accessibilityIdentifier("listMenu")
            }
        }
        .task { await lists.refresh() }
        .refreshable { await lists.refresh() }
        .confirmationDialog(picked?.title ?? "", isPresented: Binding(get: { picked != nil }, set: { if !$0 { picked = nil } }),
                            titleVisibility: .visible) {
            if let item = picked {
                if !item.missing {
                    Button("Queue this") { queuing = item }
                }
                if item.kind == .link, let u = (item.url ?? item.sourceUrl).flatMap(URL.init(string:)) {
                    Link("Open the page", destination: u)
                }
                if let l = list, !ListsLogic.moveTargets(lists.lists, from: l.id).isEmpty {
                    Button("Move to another list") { moving = item }
                }
                Button("Remove from this list", role: .destructive) { Task { await lists.remove(item: item.id, from: listId) } }
            }
        } message: {
            if let item = picked, item.missing { Text("This model is no longer in your Library. You can still remove it from the list.") }
        }
        .sheet(item: $queuing) { item in
            QueuePickerSheet(title: item.title) { qid in item.subject.queueRequest(queue: qid) }
                .environmentObject(queue).environmentObject(store)
        }
        .sheet(item: $moving) { item in
            MoveToListSheet(item: item, from: listId).environmentObject(lists)
        }
        .sheet(isPresented: $reordering) {
            ReorderItemsSheet(listId: listId).environmentObject(lists)
        }
        .alert("Rename list", isPresented: $renaming) {
            TextField("Name", text: $nameText)
            Button("Save") { let n = nameText; Task { await lists.rename(listId, to: n) } }
            Button("Cancel", role: .cancel) {}
        }
        .alert("Delete this list?", isPresented: $confirmDelete) {
            Button("Delete list", role: .destructive) {
                Task { await lists.delete(listId); if lists.notice == nil { dismiss() } }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Only the list goes. The models stay in your Library and nothing is deleted from your Mac.")
        }
    }

    private func tile(_ item: ListItem) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            FilePicture(request: item.picture, width: 150, height: 120, corner: 12)
                .frame(maxWidth: .infinity)
            Text(item.title).font(.ppBodyMedium).foregroundStyle(item.missing ? Theme.muted : Theme.text)
                .lineLimit(2).multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            Text(item.missing ? "No longer in your Library" : item.detail).font(.ppCaption).foregroundStyle(Theme.muted)
                .lineLimit(1)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.surface)
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(Theme.border, lineWidth: 1)))
    }
}

/// Move one item to another list (it goes to the end of it).
struct MoveToListSheet: View {
    @EnvironmentObject private var lists: ListsModel
    @Environment(\.dismiss) private var dismiss
    let item: ListItem
    let from: String

    var body: some View {
        NavigationStack {
            List(ListsLogic.moveTargets(lists.lists, from: from)) { l in
                Button(l.name) {
                    Task { await lists.move(item: item.id, from: from, to: l.id); if lists.notice == nil { dismiss() } }
                }
                .accessibilityIdentifier("moveItemTo-\(l.id)")
            }
            .navigationTitle("Move \(item.title)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .presentationDetents([.medium])
    }
}

/// Drag the items into the order he wants.
struct ReorderItemsSheet: View {
    @EnvironmentObject private var lists: ListsModel
    @Environment(\.dismiss) private var dismiss
    let listId: String

    var body: some View {
        NavigationStack {
            List {
                ForEach(lists.list(listId)?.items ?? []) { item in
                    HStack(spacing: 10) {
                        FilePicture(request: item.picture, width: 36, corner: 8)
                        Text(item.title).font(.ppBody)
                    }
                }
                .onMove { from, to in Task { await lists.moveItems(in: listId, from: from, to: to) } }
            }
            .environment(\.editMode, .constant(.active))
            .navigationTitle("Reorder")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
    }
}
