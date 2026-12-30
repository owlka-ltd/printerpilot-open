import SwiftUI

/// FIND A FILAMENT PROFILE (docs/HUB-API-CONTRACT.md, "Filament profile finder"): any filament OrcaSlicer ships, from every
/// vendor, searched on the Mac (offline; nothing is fetched or written under Orca), and imported as a My preset for this
/// printer. The hub makes it slice on this printer and says what it copied, changed and kept. Shown only when the hub offers
/// the route: on appear one small search asks, and a 404 hides the whole card.
@MainActor
final class FilamentProfileFinderModel: ObservableObject {
    enum Availability: Equatable { case unknown, available, absent }
    @Published private(set) var availability: Availability = .unknown
    @Published var query = ""
    @Published private(set) var searching = false
    @Published private(set) var results: [FilamentProfileHit] = []
    @Published private(set) var total: Int?
    @Published private(set) var problem: String?
    @Published private(set) var importing: String?
    @Published private(set) var imported: [String: ProfilePresetResult] = [:]
    @Published private(set) var importProblem: [String: String] = [:]

    private let hub: () -> HubAPI?
    let printerId: String?
    private var searchTask: Task<Void, Never>?

    init(hub: @escaping () -> HubAPI?, printerId: String?) { self.hub = hub; self.printerId = printerId }

    /// Does this hub have the finder? A one-result search answers it; a 404 means no, and the card is not drawn.
    func probe() async {
        guard availability == .unknown, let h = hub() else { return }
        do {
            _ = try await h.filamentProfileSearch(query: "pla", printerId: printerId, limit: 1)
            availability = .available
        } catch HubError.notFound {
            availability = .absent
        } catch {
            if HubError.isCancellation(error) { return }
            availability = .available           // the route is there; the search itself failed, which a real search will say
        }
    }

    func search() async {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty, let h = hub() else { return }
        searching = true; problem = nil
        defer { searching = false }
        do {
            let r = try await h.filamentProfileSearch(query: q, printerId: printerId, limit: 20)
            results = r.results; total = r.total
            if r.results.isEmpty { problem = r.note ?? "No filament profile matches \u{201C}\(q)\u{201D}." }
        } catch HubError.notFound {
            availability = .absent
        } catch {
            if HubError.isCancellation(error) { return }
            problem = SliceFlowModel.words(error)
        }
    }

    /// Search as he types, a moment after he stops (never on the main thread's time).
    func typed() {
        searchTask?.cancel()
        searchTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 400_000_000)
            guard !Task.isCancelled else { return }
            await self?.search()
        }
    }

    @discardableResult
    func importProfile(_ hit: FilamentProfileHit) async -> ProfilePresetResult? {
        guard let h = hub(), let pid = printerId, importing == nil else { return nil }
        importing = hit.id
        defer { importing = nil }
        do {
            let r = try await h.presetFromProfile(printerId: pid, profile: hit.profile, vendor: hit.vendor.isEmpty ? nil : hit.vendor)
            imported[hit.id] = r
            importProblem[hit.id] = nil
            return r
        } catch {
            importProblem[hit.id] = SliceFlowModel.words(error)
            return nil
        }
    }
}

enum FilamentProfileWords {
    /// "Nozzle 215 / 210 °C · Bed 60 °C (Textured PEI Plate) · 1.23 g/cm³".
    static func facts(_ h: FilamentProfileHit) -> String {
        var parts: [String] = []
        if let a = h.nozzleFirst, let b = h.nozzleOther {
            parts.append(a == b ? "Nozzle \(Int(a)) °C" : "Nozzle \(Int(a)) / \(Int(b)) °C")
        }
        if let first = h.bed.first {
            let t = first.other ?? first.first
            parts.append("Bed \(t.map { "\(Int($0)) °C" } ?? "?") (\(first.plate))" + (h.bed.count > 1 ? " and \(h.bed.count - 1) more" : ""))
        }
        if let d = h.density { parts.append(String(format: "%.2f g/cm³", d)) }
        return parts.joined(separator: " · ")
    }
}

struct FilamentProfileFinderCard: View {
    @StateObject private var finder: FilamentProfileFinderModel
    /// After an import: read My presets again so the new one is in the list below.
    let onImported: () async -> Void

    init(hub: @escaping () -> HubAPI?, printerId: String?, onImported: @escaping () async -> Void) {
        _finder = StateObject(wrappedValue: FilamentProfileFinderModel(hub: hub, printerId: printerId))
        self.onImported = onImported
    }

    var body: some View {
        Group {
            if finder.availability == .available {
                VStack(alignment: .leading, spacing: 10) {
                    SectionLabel("Find a filament profile").accessibilityAddTraits(.isHeader)
                    Card(padding: 14) {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("Every filament OrcaSlicer knows, from every brand. Import one and it becomes a preset for this printer.")
                                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            TextField("Brand or filament, like \u{201C}polymaker pla pro\u{201D}", text: $finder.query)
                                .font(.ppBody).padding(12)
                                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.chartSurface))
                                .submitLabel(.search)
                                .autocorrectionDisabled()
                                .textInputAutocapitalization(.never)
                                .onSubmit { Task { await finder.search() } }
                                .onChange(of: finder.query) { _, _ in finder.typed() }
                                .accessibilityIdentifier("profileFinderQuery")
                            if finder.searching {
                                HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text("Searching…").font(.ppCaption).foregroundStyle(Theme.muted) }
                            }
                            if let p = finder.problem {
                                Text(p).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                            if let t = finder.total, t > finder.results.count, !finder.results.isEmpty {
                                Text("Showing the best \(finder.results.count) of \(t).").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                    }
                    ForEach(finder.results) { h in hitCard(h) }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("profileFinder")
                .uiProbe("profileFinder")
            } else {
                // Something to hang the question on: an empty group never appears, so its task would never ask.
                Color.clear.frame(height: 0)
            }
        }
        .task { await finder.probe() }
    }

    private func hitCard(_ h: FilamentProfileHit) -> some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text(h.name).font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                Text([h.brand, h.material, h.vendorName ?? h.vendor].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                let facts = FilamentProfileWords.facts(h)
                if !facts.isEmpty { Text(facts).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true) }
                if let fit = h.fitLine {
                    Text(fit).font(.ppCaption).foregroundStyle(h.compatible == true ? Theme.success : Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("profileFit-\(h.id)")
                }
                ForEach(Array(h.notes.dropFirst(h.compatible == true ? 0 : 1).enumerated()), id: \.offset) { _, n in
                    Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                if let r = finder.imported[h.id] {
                    importedView(r)
                } else if h.importable != false {
                    Button(finder.importing == h.id ? "Importing…" : "Import as a preset") { Task { if await finder.importProfile(h) != nil { await onImported() } } }
                        .ppSecondary()
                        .disabled(finder.importing != nil || finder.printerId == nil)
                        .accessibilityIdentifier("profileImport-\(h.profile)")
                        .uiProbe("profileImport-\(h.profile)")
                }
                if let why = finder.importProblem[h.id] {
                    Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func importedView(_ r: ProfilePresetResult) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(r.created ? "Imported as \u{201C}\(r.preset.name)\u{201D}. It is in your presets below." : "Updated \u{201C}\(r.preset.name)\u{201D}.")
                .font(.ppCaptionSemi).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("profileImported")
                .uiProbe("profileImported")
            ForEach(Array((r.copied.map { ("Copied", $0) } + r.adapted.map { ("Changed", $0) } + r.kept.map { ("Kept", $0) }).enumerated()),
                    id: \.offset) { _, pair in
                Text("\(pair.0): \(pair.1.label) \(pair.1.value)" + (pair.1.why.map { ", because \($0)" } ?? ""))
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            ForEach(Array(r.notes.enumerated()), id: \.offset) { _, n in
                Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}
