import SwiftUI

/// Unpair: shows exactly what will be deleted (and what is kept), lets the user keep the
/// history, then calls DELETE /v1/printers/{id}?keep_history=...
struct RemovePrinterView: View {
    let printer: Printer
    let onRemoved: () -> Void

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss

    @State private var recordings: [Recording] = []
    @State private var loaded = false
    @State private var keepHistory = true
    @State private var removing = false
    @State private var error: String?

    private var plan: RemovalPlan {
        RemovalPlan.make(printerName: printer.name, recordings: recordings, keepHistory: keepHistory)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Remove \(printer.name)?").font(.ppTitle).foregroundStyle(Theme.text)
                    Text("Here is exactly what happens. Nothing is deleted until you confirm.")
                        .font(.ppBody).foregroundStyle(Theme.muted)

                    Card {
                        Toggle(isOn: $keepHistory) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Keep history").font(.ppHeadline).foregroundStyle(Theme.text)
                                Text("Keep its recordings and past prints so you can still look back.")
                                    .font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                        .tint(Theme.mark)
                        .accessibilityIdentifier("keepHistoryToggle")
                    }

                    group("Will be deleted", items: plan.willDelete, color: Theme.danger, icon: .trash)
                    if !plan.willKeep.isEmpty {
                        group("Will be kept", items: plan.willKeep, color: Theme.success, icon: .check)
                    }
                    if !loaded {
                        Text("Counting recordings…").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    if let error { Text(error).font(.ppBody).foregroundStyle(Theme.danger) }

                    VStack(spacing: 10) {
                        Button { Task { await remove() } } label: {
                            Text(removing ? "Removing…" : "Remove printer")
                        }
                        .ppDanger()
                        .disabled(removing || !loaded)
                        .accessibilityIdentifier("confirmRemoveButton")
                        Button("Cancel") { dismiss() }.ppSecondary()
                    }
                    .padding(.top, 6)
                }
                .padding(Theme.pad)
            }
            .navigationTitle("Remove printer")
            .navigationBarTitleDisplayMode(.inline)
        }
        .task {
            if let hub = app.hub, let r = try? await hub.recordings(printerId: printer.id) { recordings = r }
            loaded = true
        }
    }

    private func group(_ title: String, items: [RemovalPlan.Item], color: Color, icon: IconName) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel(title)
            Card {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(items) { item in
                        HStack(alignment: .top, spacing: 12) {
                            LineIcon(name: icon, size: 18, stroke: 1.9, color: color).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                Text(item.detail).font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                    }
                }
            }
        }
    }

    private func remove() async {
        guard let hub = app.hub else { return }
        removing = true
        defer { removing = false }
        do {
            _ = try await hub.deletePrinter(id: printer.id, keepHistory: keepHistory)
            store.remove(id: printer.id)
            dismiss()
            onRemoved()
        } catch {
            self.error = (error as? HubError)?.message ?? error.localizedDescription
        }
    }
}
