import SwiftUI

/// Rename one model in the Library.
///
/// Reached by holding a row in Make.
///
/// IT RENAMES WHAT YOU SEE AND NOTHING ELSE -- for a LIBRARY model, which is what this sheet was written for.
/// The hub keeps the stored file exactly as it is, so a model renamed after it was adapted still opens at the
/// same place. Save is off for a blank name and for the name it already has, so the sheet cannot be used to make
/// a pointless round trip to the Mac.
///
/// **`note` EXISTS BECAUSE THAT SENTENCE IS NOT TRUE EVERYWHERE.** From this sheet also renames a file in the
/// customer's PrinterPilot folder, where the name IS the file's name and the file really is renamed on disk
/// (`POST /v1/folder/rename`). The old copy, hard-coded, would have promised the opposite of what was about to
/// happen -- a line of reassurance that is a lie is worse than no line. Each caller says which it is.
struct RenameModelSheet: View {
    let name: String
    /// What renaming DOES, in the caller's own case. Defaults to the Library's: the display name only.
    var note: String = "This changes the name you see. The file on your Mac is left exactly as it is."
    var onSave: (String) -> Void
    var onCancel: () -> Void

    /// What the hub accepts (`PATCH /v1/library/models/{id}` answers 422 above this). Checked here too, so the
    /// customer is stopped at the keyboard rather than after a round trip.
    static let maxLength = 200

    @State private var text: String = ""
    @FocusState private var typing: Bool

    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var canSave: Bool { !trimmed.isEmpty && trimmed != name && trimmed.count <= Self.maxLength }

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 12) {
                TextField("Name", text: $text, axis: .vertical)
                    .font(.ppBody)
                    .lineLimit(1...3)
                    .focused($typing)
                    .submitLabel(.done)
                    .onSubmit { if canSave { onSave(trimmed) } }
                    .padding(12)
                    .background(Theme.surface)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .accessibilityIdentifier("renameField")
                if trimmed.count > Self.maxLength {
                    Text("That's longer than your Mac will take. Keep it under \(Self.maxLength) characters.")
                        .font(.ppCaption).foregroundStyle(Theme.danger)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("renameTooLong")
                } else {
                    Text(note)
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            .padding(Theme.pad)
            .ppScreen()
            .navigationTitle("Rename")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel", action: onCancel).accessibilityIdentifier("renameCancel")
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { onSave(trimmed) }
                        .disabled(!canSave)
                        .accessibilityIdentifier("renameSave")
                }
            }
        }
        .presentationDetents([.height(220)])
        .onAppear { text = name; typing = true }
    }
}
