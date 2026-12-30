import SwiftUI

/// THE CUSTOMER'S SPOOLMAN SPOOLS, on the printer page's filament card, and "Make a preset" for each
/// (docs/HUB-API-CONTRACT.md "Filament" `GET /v1/printers/{id}/filament/spoolman` and "A filament preset from a Spoolman spool").
///
/// Shown ONLY when the hub says this printer has Spoolman (`spoolman.available` on the filament answer): most customers never
/// will, and a printer without it costs no request and shows nothing. Read-only toward Spoolman and the printer; the one write
/// is the hub's own My presets file, and the new preset is then in My presets on the slice screen like any other.
@MainActor
final class SpoolmanSpoolsModel: ObservableObject {
    enum Load: Equatable { case idle, loading, ready(SpoolmanList), failed(String) }
    @Published private(set) var load: Load = .idle
    /// The spool a preset is being made from now.
    @Published private(set) var making: Int?
    /// What the last "Make a preset" did, per spool: the hub's notes and the preset's name, or why it could not.
    @Published private(set) var outcome: [Int: Outcome] = [:]

    enum Outcome: Equatable {
        case made(SpoolPresetResult)
        case failed(String)
    }

    let printerId: String
    private let hub: () -> HubAPI?

    init(printerId: String, hub: @escaping () -> HubAPI?) { self.printerId = printerId; self.hub = hub }

    func fetch() async {
        guard let h = hub() else { return }
        if case .ready = load { return }
        load = .loading
        do { load = .ready(try await h.spoolmanSpools(printerId: printerId)) }
        catch {
            if HubError.isCancellation(error) { load = .idle; return }
            load = .failed(SliceFlowModel.words(error))
        }
    }

    func makePreset(_ spool: SpoolmanList.Spool) async {
        guard let h = hub(), making == nil else { return }
        making = spool.id
        defer { making = nil }
        do {
            let r = try await h.presetFromSpool(printerId: printerId, spoolId: spool.id)
            outcome[spool.id] = .made(r)
            // The list says which preset each spool has; read it again so the row now says "Update the preset".
            if case .ready(var list) = load, let i = list.spools.firstIndex(where: { $0.id == spool.id }) {
                list.spools[i].makePreset = .init(eligible: true, presetId: r.preset.id, presetName: r.preset.name, whyNot: nil)
                load = .ready(list)
            }
        } catch HubError.notFound {
            outcome[spool.id] = .failed("Your Mac's hub can't make presets from Spoolman yet. Update the PrinterPilot hub on your Mac.")
        } catch {
            outcome[spool.id] = .failed(SliceFlowModel.words(error))
        }
    }
}

struct SpoolmanSpoolsSection: View {
    @StateObject private var model: SpoolmanSpoolsModel

    init(printerId: String, hub: @escaping () -> HubAPI?) {
        _model = StateObject(wrappedValue: SpoolmanSpoolsModel(printerId: printerId, hub: hub))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("SPOOLMAN").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
            switch model.load {
            case .idle, .loading:
                HStack(spacing: 8) {
                    ProgressView().tint(Theme.mark)
                    Text("Reading your Spoolman spools…").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            case .failed(let why):
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
            case .ready(let list):
                if list.spools.isEmpty {
                    Text(list.note ?? "Spoolman has no spools.").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                ForEach(list.spools) { s in row(s) }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("spoolmanSpools")
        .uiProbe("spoolmanSpools")
        .task { await model.fetch() }
    }

    @ViewBuilder private func row(_ s: SpoolmanList.Spool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                ColourSwatch(hex: s.colourHex ?? Theme.unknownFilamentHex, size: 22)
                VStack(alignment: .leading, spacing: 1) {
                    Text(s.title).font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    Text([s.remainingG.map { "about \(Int($0.rounded())) g left" }, "spool #\(s.id)"].compactMap { $0 }.joined(separator: " · "))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 6)
            }
            if let mp = s.makePreset {
                if mp.eligible {
                    Button(model.making == s.id ? "Making the preset…" : (mp.presetId == nil ? "Make a preset" : "Update the preset")) {
                        Task { await model.makePreset(s) }
                    }
                    .ppSecondary()
                    .disabled(model.making != nil)
                    .accessibilityIdentifier("spoolMakePreset-\(s.id)")
                    .uiProbe("spoolMakePreset-\(s.id)")
                    if let name = mp.presetName, model.outcome[s.id] == nil {
                        Text("In My presets as \u{201C}\(name)\u{201D}.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                } else if let why = mp.whyNot {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            switch model.outcome[s.id] {
            case .made(let r)?:
                VStack(alignment: .leading, spacing: 4) {
                    Text(r.created ? "Made \u{201C}\(r.preset.name)\u{201D}. It is in My presets when you slice for this printer."
                                   : "Updated \u{201C}\(r.preset.name)\u{201D} in My presets.")
                        .font(.ppCaptionSemi).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("spoolPresetMade-\(s.id)")
                        .uiProbe("spoolPresetMade-\(s.id)")
                    ForEach(Array(r.set.enumerated()), id: \.offset) { _, l in
                        Text("\(l.label): \(l.value)").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    ForEach(Array(r.notes.enumerated()), id: \.offset) { _, n in
                        Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
            case .failed(let why)?:
                Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("spoolPresetFailed-\(s.id)")
            case nil:
                EmptyView()
            }
        }
        .padding(.vertical, 2)
    }
}
