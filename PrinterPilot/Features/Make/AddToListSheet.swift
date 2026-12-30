import SwiftUI

/// "Add to list": pick one of his lists, or make a new one, and the model goes on it. A list never prints and never queues.
///
/// REUSABLE FROM ANYWHERE that can describe one thing (`ListSubject`): the Library in Make, a printer's file, a MakerWorld or
/// Printables page, the native site screens. The caller writes
///
///     .sheet(item: $subject) { AddToListSheet(subject: $0) }
///
/// or, with no sheet at all, `await lists.add(.link(url:title:thumbnailUrl:))` which puts it on the default list ("To print").
struct AddToListSheet: View {
    @EnvironmentObject private var lists: ListsModel
    @Environment(\.dismiss) private var dismiss
    let subject: ListSubject
    var onDone: (ListsModel.AddResult) -> Void = { _ in }
    @State private var working = false
    @State private var result: ListsModel.AddResult?
    @State private var newName = ""

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    Text(subject.title).font(.ppHeadline).foregroundStyle(Theme.text)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    SectionLabel("Which list?").accessibilityAddTraits(.isHeader)
                    switch lists.phase {
                    case .unavailable(let why):
                        MessageCard(icon: .queue, title: "Lists are not available", message: why)
                            .accessibilityIdentifier("listsUnavailable")
                    case .idle, .loading:
                        ProgressView().tint(Theme.mark).padding(.top, 20)
                    case .ready:
                        ForEach(lists.lists) { l in
                            Button { Task { await add(to: l.id) } } label: {
                                Card(padding: 12) {
                                    HStack {
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(l.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                            Text(ListsLogic.countText(l.items.count)).font(.ppCaption).foregroundStyle(Theme.muted)
                                        }
                                        Spacer(minLength: 8)
                                        LineIcon(name: .plus, size: 15, stroke: 2, color: Theme.mark)
                                    }
                                }
                            }
                            .buttonStyle(.plain)
                            .disabled(working)
                            .accessibilityIdentifier("listPick-\(l.id)")
                            .uiProbe("listPick-\(l.id)")
                        }
                        Card(padding: 12) {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("A new list").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                TextField("For example, Gifts", text: $newName)
                                    .textFieldStyle(.roundedBorder)
                                    .accessibilityIdentifier("listNewName")
                                Button("Make the list and add it") { Task { await addToNew() } }
                                    .ppSecondary()
                                    .disabled(working || newName.trimmingCharacters(in: .whitespaces).isEmpty)
                                    .accessibilityIdentifier("listNewAdd")
                            }
                        }
                    }
                    if let result {
                        Text(result.message)
                            .font(.ppCaptionSemi).foregroundStyle(result.succeeded ? Theme.success : Theme.danger)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("listAddResult")
                    }
                    Text("A list only remembers it. Nothing is queued or printed.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 24)
            }
            .ppScreen()
            .navigationTitle("Add to list")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
        .task { if lists.phase != .ready { await lists.refresh() } }
    }

    private func add(to id: String) async {
        working = true
        defer { working = false }
        finish(await lists.add(subject, to: id))
    }

    private func addToNew() async {
        working = true
        defer { working = false }
        finish(await lists.addToNewList(subject, named: newName.trimmingCharacters(in: .whitespaces)))
    }

    private func finish(_ r: ListsModel.AddResult) {
        result = r
        onDone(r)
        if r.succeeded { Task { try? await Task.sleep(nanoseconds: 700_000_000); dismiss() } }
    }
}

/// Words and small decisions for lists, pure so they are tests.
enum ListsLogic {
    static func countText(_ n: Int) -> String { n == 0 ? "Empty" : n == 1 ? "1 model" : "\(n) models" }

    /// The lists a model can be moved to from where it is: every other list.
    static func moveTargets(_ lists: [PrintList], from id: String) -> [PrintList] { lists.filter { $0.id != id } }
}
