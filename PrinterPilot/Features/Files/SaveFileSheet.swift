import SwiftUI

/// SAVE AND SAVE AS.
///
/// **This view is reusable and is meant to be reused.** Anything that produces a changed version of one of the
/// customer's files hands over a `FileEdit` and this sheet does the rest, including every word of the safety
/// wording. It is presented from the PrinterPilot folder's file sheet today.
///
/// NEVER LOSE THE CUSTOMER'S WORK. The guarantee is not in this view -- a view cannot make one -- it is in the
/// hub (`folder.save` / `folder.save_as` over `safe_files`): the new bytes are written to a hidden part file in
/// the destination folder and verified by SHA-256 there, and only then is the target changed by ONE atomic
/// rename. An interrupted save leaves every original byte in place. Save As cannot replace anything at all: a
/// taken name gets the next free one and the hub says so, which this sheet shows verbatim.
///
/// What this view is responsible for is that the customer knows WHICH of the two they are about to do. Save
/// replaces a file they may have spent hours on; it is reversible only in the sense that they still have the
/// edit, so it asks first, and the question names the file.
struct FileEdit: Identifiable, Hashable {
    /// The changed file, as the hub knows it (an adapt result's `adaptedPath`, say). Read, never moved.
    var source: String
    /// The file the edit came from: what Save replaces.
    var originalPath: String
    var originalName: String

    var id: String { source + "→" + originalPath }

    /// The name Save As offers first: the original with " copy" before the extension, which is what a Mac
    /// customer expects and what they are used to editing afterwards.
    var suggestedName: String {
        let ext = (originalName as NSString).pathExtension
        let stem = (originalName as NSString).deletingPathExtension
        return ext.isEmpty ? "\(stem) copy" : "\(stem) copy.\(ext)"
    }
}

struct SaveFileSheet: View {
    let edit: FileEdit
    /// Called after a successful save, so the list behind is already right.
    let onSaved: () async -> Void

    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var app: AppModel

    @State private var name: String = ""
    @State private var confirmingOverwrite = false
    @State private var working = false
    /// What the hub said went wrong, in its words. Shown, never swallowed.
    @State private var problem: String?
    /// What the hub said happened, including a Save As that had to pick another name.
    @State private var done: FileSaved?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let done {
                        finished(done)
                    } else {
                        choices
                    }
                    if let problem {
                        MessageCard(icon: .x, title: "Not saved", message: problem)
                            .accessibilityIdentifier("saveProblem")
                    }
                }
                .padding(Theme.pad)
            }
            .navigationTitle("Save your changes")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(done == nil ? "Cancel" : "Done") { dismiss() }
                        .accessibilityIdentifier("saveDismiss")
                }
            }
            // A Save REPLACES a file the customer may have spent hours making. It is the one irreversible step
            // here, so it is the one that asks, and the question names the file rather than saying "this file".
            .alert("Replace \(edit.originalName)?", isPresented: $confirmingOverwrite) {
                Button("Cancel", role: .cancel) {}
                Button("Replace", role: .destructive) { Task { await save() } }
            } message: {
                Text("\(edit.originalName) will hold your changes instead of what is in it now. "
                     + "Save as a copy if you want to keep both.")
            }
        }
        .onAppear { if name.isEmpty { name = edit.suggestedName } }
    }

    @ViewBuilder private var choices: some View {
        Text("Your changes to \(edit.originalName) are ready.")
            .font(.ppBody).foregroundStyle(Theme.text)

        Button("Save") { confirmingOverwrite = true }
            .ppPrimary()
            .disabled(working)
            .accessibilityIdentifier("saveOverwrite")
        Text("Replaces \(edit.originalName) in your PrinterPilot folder.")
            .font(.ppCaption).foregroundStyle(Theme.muted)

        Card {
            VStack(alignment: .leading, spacing: 10) {
                Text("Save as a copy").font(.ppBodyMedium).foregroundStyle(Theme.text)
                TextField("Name", text: $name)
                    .textFieldStyle(.roundedBorder)
                    .autocorrectionDisabled()
                    .accessibilityIdentifier("saveAsName")
                Text("Keeps \(edit.originalName) exactly as it is and puts a new file next to it. "
                     + "If that name is taken, the next free one is used and nothing is replaced.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                Button("Save as a copy") { Task { await saveAs() } }
                    .ppControl()
                    .disabled(working || name.trimmingCharacters(in: .whitespaces).isEmpty)
                    .accessibilityIdentifier("saveAsCopy")
            }
        }

        if working { ProgressView().tint(Theme.mark).accessibilityIdentifier("saveWorking") }
    }

    @ViewBuilder private func finished(_ s: FileSaved) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Saved as \(s.name)").font(.ppBodyMedium).foregroundStyle(Theme.success)
                .accessibilityIdentifier("saveDone")
            // The hub's own notes, verbatim: this is where "Nothing was replaced" reaches the customer.
            ForEach(s.notes ?? [], id: \.self) { n in
                Text(n).font(.ppCaption).foregroundStyle(Theme.muted)
            }
            Text("It is in your PrinterPilot folder.").font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    private func save() async {
        await run { hub in try await hub.saveFile(source: edit.source, target: edit.originalPath) }
    }

    private func saveAs() async {
        let wanted = name.trimmingCharacters(in: .whitespaces)
        await run { hub in try await hub.saveFileAs(source: edit.source, name: wanted) }
    }

    private func run(_ call: (HubAPI) async throws -> FileSaved) async {
        guard let hub = app.hub else { problem = "Connect your hub in Settings first."; return }
        working = true
        problem = nil
        defer { working = false }
        do {
            done = try await call(hub)
            // The list is reloaded BEFORE this sheet is dismissed, so the saved file is already there when the
            // customer gets back to it. "Both must appear in the list afterwards without the customer doing
            // anything to refresh it."
            await onSaved()
        } catch let f as FilesFailure {
            problem = f.message
        } catch HubError.notFound {
            problem = "Your hub can't save files yet. Update the PrinterPilot hub on your Mac."
        } catch {
            problem = (error as? HubError)?.message ?? error.localizedDescription
        }
    }
}
