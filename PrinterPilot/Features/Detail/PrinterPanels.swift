import ClaudeTabUI
import SwiftUI
import Charts

// THE PRINTER PAGE IS THE CONTROLS SCREEN, AND IT NOW CARRIES THE BED MESH, THE PRINTER'S FILES, ITS MACROS AND ITS SYSTEM.
//
// Bed mesh and Files were already on the page -- as two rows at the bottom of a tools list, below eleven cards, opening sheets.
// They are now sections of the page itself, in the page's own card style, with the full screens one tap further. The Macros and
// System sections are new, and System is the Mainsail panel: firmware, host, boards, lifetime totals, input shaper, updates,
// power devices, endstops and a pending SAVE_CONFIG.
//
// EVERY WRITE GOES THROUGH THE HUB'S STATE-BOUND /commands ROUTE (`PrinterCommandModel`). Deleting a file asks here, in words,
// and the hub asks again in every state (`executor.ALWAYS_CARD_ACTIONS`); `runConfirmed` answers the hub's card for the
// decision he just made, so he is asked once. A macro the hub's list does not mark quiet asks "Run X?" first.

/// Pure rules for the panels, so each is a unit test.
enum PanelLogic {
    /// The order sections of macros appear in: the things a person reaches for first.
    static let kindOrder = ["filament", "print", "calibration", "nozzle", "motion", "light", "other"]
    static func kindTitle(_ kind: String) -> String {
        switch kind {
        case "filament": return "Filament"
        case "print": return "Print"
        case "calibration": return "Calibration"
        case "nozzle": return "Nozzle"
        case "motion": return "Movement"
        case "light": return "Lights"
        default: return "Other"
        }
    }

    /// The printer's own macros worth a button: every macro whose name does not start with `_` (Mainsail's convention for a
    /// helper another macro calls), grouped, each group sorted by name.
    static func macroGroups(_ catalog: CommandCatalog?) -> [(kind: String, commands: [CommandCatalog.Command])] {
        let visible = (catalog?.commands ?? []).filter { $0.macro && !$0.hidden }
        return kindOrder.compactMap { kind in
            let cs = visible.filter { (kindOrder.contains($0.kind) ? $0.kind : "other") == kind }.sorted { $0.name < $1.name }
            return cs.isEmpty ? nil : (kind, cs)
        }
    }

    static func macroCount(_ catalog: CommandCatalog?) -> Int { macroGroups(catalog).reduce(0) { $0 + $1.commands.count } }

    /// Autocomplete for the console: commands whose name starts with what is typed (the first word only, case-insensitive).
    /// Helpers (`_NAME`) are offered only once the person has typed the underscore. Nothing is offered once a space is typed.
    static func suggestions(for text: String, in catalog: CommandCatalog?, limit: Int = 6) -> [String] {
        let t = text.trimmingCharacters(in: .whitespaces).uppercased()
        guard !t.isEmpty, !t.contains(" "), let cmds = catalog?.commands else { return [] }
        return cmds.filter { $0.name.hasPrefix(t) && $0.name != t && (!$0.hidden || t.hasPrefix("_")) }
            .map(\.name).sorted { ($0.count, $0) < ($1.count, $1) }.prefix(limit).map { $0 }
    }

    /// The newest few files, for the section on the page. The full list is a tap away.
    static func filesPreview(_ files: [HubFile], count: Int = 5) -> [HubFile] {
        Array(files.sorted { $0.modified > $1.modified }.prefix(count))
    }

    static func deleteArgs(path: String) -> [String: JSONValue] { ["path": .string(path)] }

    /// A printer file's name without folder or print-file extension, lower case: `/cache/Dragon.gcode.3mf` -> `dragon`.
    static func fileStem(_ path: String) -> String {
        var last = (path.split(separator: "/").last.map(String.init) ?? path).lowercased()
        for ext in [".gcode.3mf", ".3mf", ".gcode", ".gco", ".gc"] where last.hasSuffix(ext) {
            last = String(last.dropLast(ext.count)); break
        }
        return last
    }

    /// Is this the file the printer is printing (or has paused) right now? Delete is NOT offered for it: the printer is
    /// reading it. The hub refuses it anyway; this keeps the button from being a dead end. By name without folder or
    /// extension, because a Bambu names its job without the `.3mf`.
    static func isPrintingFile(_ path: String, printer p: Printer) -> Bool {
        guard p.state.isActiveJob, let job = p.job?.file, !job.isEmpty else { return false }
        return fileStem(path) == fileStem(job)
    }

    static func offersDelete(_ path: String, printer p: Printer) -> Bool {
        p.can("delete_files") && !p.isOffline && !isPrintingFile(path, printer: p)
    }

    /// "Save changed settings and restart" (SAVE_CONFIG restarts Klipper): only with a change waiting, the printer
    /// reachable, and NEVER while printing or paused -- whatever else is true.
    static func offersSaveConfig(pending: Bool?, printer p: Printer) -> Bool {
        pending == true && !p.isOffline && !p.state.isActiveJob && PrinterRules.isIdle(p.state)
    }

    /// Material presets for heating up, as Mainsail and every printer screen offer. Only when NO job is running: one tap that
    /// sets a PLA temperature on a PETG print would pass the hub unasked (it is inside the working band) and ruin it.
    struct Preset: Hashable, Identifiable { let name: String; let nozzle: Double; let bed: Double; var id: String { name } }
    static let presets = [Preset(name: "PLA", nozzle: 215, bed: 60), Preset(name: "PETG", nozzle: 240, bed: 80),
                          Preset(name: "ABS", nozzle: 255, bed: 100), Preset(name: "TPU", nozzle: 230, bed: 50)]
    static func offersPresets(_ p: Printer) -> Bool { p.can("temps") && !p.isOffline && !p.state.isActiveJob }

    /// The commands a preset sends: every nozzle (each head on the U1), then the bed. `target` 0 = cool down.
    static func presetRequests(_ p: Printer, nozzle: Double, bed: Double) -> [[String: JSONValue]] {
        let ns = p.temps?.nozzles ?? []
        var out: [[String: JSONValue]] = ns.map { n in
            var a: [String: JSONValue] = ["heater": .string("nozzle"), "target": .number(nozzle)]
            if ns.count > 1 { a["tool"] = .string(n.id.value) }
            return a
        }
        if p.temps?.bed != nil { out.append(["heater": .string("bed"), "target": .number(bed)]) }
        return out
    }

    // MARK: words for the System section
    static func duration(_ s: Double?) -> String? {
        guard let s, s > 0 else { return nil }
        let h = Int(s / 3600)
        if h >= 48 { return "\(h / 24) days" }
        if h >= 1 { return "\(h) h \(Int(s.truncatingRemainder(dividingBy: 3600) / 60)) min" }
        return "\(Int(s / 60)) min"
    }

    static func hours(_ s: Double?) -> String? {
        guard let s, s > 0 else { return nil }
        return "\(Int((s / 3600).rounded())) h"
    }

    static func filament(_ m: Double?) -> String? {
        guard let m, m > 0 else { return nil }
        return m >= 1000 ? String(format: "%.1f km", m / 1000) : "\(Int(m)) m"
    }

    static func shaperLine(_ s: PrinterSystem.Shaper?) -> String? {
        guard let s else { return nil }
        return "\(s.type?.uppercased() ?? "Shaper") at \(String(format: "%.1f", s.freqHz)) Hz"
    }

    static func endstopLine(_ r: EndstopReading) -> String {
        r.endstops.sorted { $0.key < $1.key }.map { "\($0.key.uppercased()): \($0.value.uppercased() == "TRIGGERED" ? "triggered" : "open")" }
            .joined(separator: "   ")
    }
}

// MARK: - The way in, on every printing / paused card

/// "Controls", under Issues on a card: opens the printer's page, which IS the controls screen.
struct CardControlsButton: View {
    let printer: Printer

    var body: some View {
        NavigationLink(value: printer.id) {
            HStack(spacing: 6) {
                LineIcon(name: .settings, size: 14, stroke: 1.9, color: Theme.onMark)
                Text("Controls").font(.ppCaptionSemi).foregroundStyle(Theme.onMark)
            }
            .padding(.horizontal, 14).padding(.vertical, 8)
            .background(AppLitFace(fill: Theme.chip))        // a button: squared-off, raised, the chip tier (dark ink)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Controls for \(printer.name)")
        .accessibilityIdentifier("cardControls-\(printer.id)")
        .uiProbe("cardControls-\(printer.id)")
    }

    /// Every printer you can actually control gets the button while a job is on it; a watch-only printer has nothing to offer.
    static func shows(for p: Printer) -> Bool { p.job != nil && p.tier != .watch && !p.isOffline }
}

// MARK: - The panels, as one section of the printer page

struct PrinterPanels: View {
    let printerId: String
    let hub: HubAPI
    @ObservedObject var store: HubStore
    let catalog: CommandCatalog?
    /// True once the hub has answered the catalogue question, either way. A printer that will not list its commands (a Bambu)
    /// answers 404 and then `catalog` stays nil, which must not read as "still asking" for ever.
    let catalogAsked: Bool
    let openConsole: () -> Void
    let openSource: () -> Void

    @StateObject private var commands: PrinterCommandModel
    @State private var showAllFiles = false
    @State private var showMesh = false
    @State private var colourAsk: StartFlow.Ask?
    /// Said when the file's colours could not be read, so nothing was started (`StartFlow.Plan.cantReadHeads`).
    @State private var startProblem: String?
    @State private var filesReload = 0

    init(printerId: String, hub: HubAPI, store: HubStore, catalog: CommandCatalog?, catalogAsked: Bool,
         openConsole: @escaping () -> Void, openSource: @escaping () -> Void) {
        self.printerId = printerId
        self.hub = hub
        self.store = store
        self.catalog = catalog
        self.catalogAsked = catalogAsked
        self.openConsole = openConsole
        self.openSource = openSource
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: printerId,
            printerProvider: { [weak store] in store?.printer(id: printerId) },
            onChanged: { [weak store] in await store?.reload(id: printerId) }))
    }

    var body: some View {
        if let p = store.printer(id: printerId), !p.isOffline {
            VStack(spacing: 14) {
                if let banner = commands.banner { CommandBannerView(banner: banner) }
                if p.can("temps") { TempGraphCard(printer: p, hub: hub) }
                if p.can("bed_mesh") {
                    BedMeshCard(printer: p, hub: hub, open: { showMesh = true },
                                run: { a, g in Task { await commands.run(a, args: g) } },
                                runConfirmedAsked: { a, g, st in Task { await commands.runConfirmed(a, args: g, askedWhile: st) } })
                }
                if p.can("files") {
                    PrinterFilesCard(printer: p, hub: hub, reloadKey: filesReload,
                                     openAll: { showAllFiles = true },
                                     print: { path in startFile(p, path: path) },
                                     delete: { path in
                                         Task {
                                             await commands.runConfirmed("delete_file", args: PanelLogic.deleteArgs(path: path))
                                             filesReload += 1
                                         }
                                     })
                }
                if p.can("gcode_console") {
                    MacrosCard(printer: p, catalog: catalog, catalogAsked: catalogAsked, openConsole: openConsole,
                               openSource: p.can("macros") ? openSource : nil,
                               run: { line in Task { await commands.run("gcode", args: ["line": .string(line)]) } },
                               runConfirmed: { line in Task { await commands.runConfirmed("gcode", args: ["line": .string(line)]) } })
                }
                SystemCard(printer: p, hub: hub,
                           runConfirmedAsked: { line, st in Task { await commands.runConfirmed("gcode", args: ["line": .string(line)], askedWhile: st) } })
            }
            .disabled(commands.isBusy)
            .sheet(item: $commands.pending) { approval in
                ApprovalCardView(approval: approval, printerName: p.name,
                                 onApprove: { Task { await commands.approve(); filesReload += 1 } },
                                 onDecline: { commands.decline() })
                    .presentationDetents([.fraction(0.82), .large])
            }
            .sheet(isPresented: $showAllFiles, onDismiss: { filesReload += 1 }) {
                if let p = store.printer(id: printerId) { FilesView(printer: p, hub: hub, store: store) }
            }
            .sheet(isPresented: $showMesh) {
                NavigationStack { BedMeshScreen(printerId: p.id, printerName: p.name) }
            }
            .alert("Nothing was started", isPresented: Binding(get: { startProblem != nil }, set: { if !$0 { startProblem = nil } })) {
                Button("OK", role: .cancel) { startProblem = nil }
            } message: { Text(startProblem ?? "") }
            .sheet(item: $colourAsk) { ask in
                ColourMapSheet(tools: ask.tools, fileName: ask.displayName,
                                picture: .printerFile(printerId: p.id, path: ask.path)) { mapping, tools in
                    let before = commands.lastResult?.id
                    await commands.run("start", args: StartFlow.args(path: ask.path, mapping: mapping, tools: tools))
                    if commands.pending != nil { colourAsk = nil; return nil }
                    guard let r = commands.lastResult, r.id != before else { return "Couldn't start the print. Nothing was sent." }
                    return r.error
                }
            }
        }
    }

    /// The same start as the Files screen: `StartFlow` decides whether the colour screen is needed.
    private func startFile(_ p: Printer, path: String) {
        Task {
            switch await StartFlow.plan(hub: hub, printerId: p.id, path: path) {
            case .startNow: await commands.runConfirmed("start", args: StartFlow.args(path: path, mapping: nil))
            case .askColours(let tools): colourAsk = StartFlow.Ask(path: path, printerId: p.id, tools: tools)
            case .cantReadHeads: startProblem = StartFlow.cantReadWords
            }
        }
    }
}

// MARK: - Temperature graph

/// The last ten minutes of every heater, as the printer kept them (Klipper's own store), refreshed every few seconds while the
/// page is open. A printer that keeps no history (a Bambu) is drawn from what this page has seen since it opened, and says so.
struct TempGraphCard: View {
    let printer: Printer
    let hub: HubAPI
    @State private var history: TempHistory?
    @State private var local: [String: [Double]] = [:]
    @State private var usingLocal = false

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                SectionLabel("Temperature graph")
                let series = TempGraphLogic.series(history: usingLocal ? nil : history, local: local, printer: printer)
                if series.isEmpty {
                    Text("Collecting readings…").font(.ppCaption).foregroundStyle(Theme.muted).frame(height: 60)
                } else {
                    // EQUATABLE, so SwiftUI rebuilds the chart only when the lines changed (review A8). This card is redrawn
                    // on every update from its printer, several a second while printing, and the history it draws changes
                    // only every five seconds; rebuilding hundreds of marks each time was main-thread work.
                    TempChart(series: series).equatable()
                    Text(usingLocal ? "Since this page opened. This printer keeps no temperature history of its own."
                                    : "The last \(max(1, (history?.seconds ?? 600) / 60)) minutes, as the printer recorded them.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        }
        .task(id: printer.id) {
            while !Task.isCancelled {
                do {
                    history = try await hub.tempHistory(printerId: printer.id, seconds: 600)
                    usingLocal = false
                } catch {
                    usingLocal = true
                }
                try? await Task.sleep(nanoseconds: 5_000_000_000)
            }
        }
        .onChange(of: printer.temps) { _, t in local = TempGraphLogic.append(local, temps: t) }
        .onAppear { local = TempGraphLogic.append(local, temps: printer.temps) }
    }
}

/// The heater lines themselves. Equal series means an identical chart, so `.equatable()` skips rebuilding it.
struct TempChart: View, Equatable {
    let series: [TempGraphLogic.Series]

    /// How many times a chart body has been built. Read by tests.
    @MainActor static var builds = 0

    var body: some View {
        let _ = Self.builds += 1
        Chart {
            ForEach(series) { s in
                ForEach(Array(s.values.enumerated()), id: \.offset) { i, v in
                    if let v {
                        LineMark(x: .value("t", i), y: .value("°C", v), series: .value("s", s.label))
                            .foregroundStyle(by: .value("Heater", s.label))
                            .lineStyle(StrokeStyle(lineWidth: 1.8))
                    }
                }
            }
        }
        .chartXAxis(.hidden)
        .chartYAxis { AxisMarks(position: .leading, values: .automatic(desiredCount: 3)) {
            AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4)).foregroundStyle(Theme.border)
            AxisValueLabel().font(.ppMicro).foregroundStyle(Theme.muted)
        } }
        .chartLegend(position: .bottom, spacing: 6)
        .frame(height: 130)
        .accessibilityIdentifier("tempGraph")
        .uiProbe("tempGraph")
    }
}

enum TempGraphLogic {
    struct Series: Identifiable, Equatable { let label: String; let values: [Double?]; var id: String { label } }
    static let localCap = 120

    static func series(history: TempHistory?, local: [String: [Double]], printer: Printer) -> [Series] {
        if let h = history, !h.sensors.isEmpty {
            return h.sensors.map { Series(label: $0.label, values: $0.temps) }
        }
        let count = printer.temps?.nozzles.count ?? 0
        let order = (0..<count).map { LiveControlsLogic.nozzleTitle(index: $0, count: count) } + ["Bed", "Chamber"]
        return order.compactMap { k in local[k].map { Series(label: k, values: $0.map { Optional($0) }) } }.filter { $0.values.count > 1 }
    }

    /// One reading per heater from the printer's live status, kept to the last `localCap`.
    static func append(_ local: [String: [Double]], temps: Printer.Temps?) -> [String: [Double]] {
        guard let t = temps else { return local }
        var out = local
        func add(_ k: String, _ v: Double) { out[k, default: []].append(v); if out[k]!.count > localCap { out[k]!.removeFirst() } }
        for (i, n) in t.nozzles.enumerated() { add(LiveControlsLogic.nozzleTitle(index: i, count: t.nozzles.count), n.current) }
        if let b = t.bed { add("Bed", b.current) }
        if let c = t.chamber { add("Chamber", c.current) }
        return out
    }
}

// MARK: - Bed mesh

struct BedMeshCard: View {
    let printer: Printer
    let hub: HubAPI
    let open: () -> Void
    let run: CommandRunner
    /// Sends an idle-only action the person confirmed, bound to the state he was asked in.
    let runConfirmedAsked: (String, [String: JSONValue], PrinterState) -> Void
    @State private var askedWhile: PrinterState = .idle
    @State private var mesh: BedMesh?
    /// Worked out ONCE when the mesh arrives (key, legend, sentence): each of them flattens ~29,000 values, so none may be read in `body`.
    @State private var preview: BedMeshPreviewSpec?
    @State private var problem: String?
    @State private var profiles: MeshProfiles?
    @State private var confirmMeasure = false
    @State private var loading = true

    private var idle: Bool { PrinterRules.isIdle(printer.state) }

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    SectionLabel("Bed mesh")
                    Spacer()
                    if mesh?.isUsable == true {
                        Button("3D view", action: open).font(.ppCaptionSemi).accessibilityIdentifier("openBedMesh3D")
                    }
                }
                if loading {
                    ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, minHeight: 60)
                } else if let mesh, mesh.isUsable, let preview {
                    Button(action: open) {
                        VStack(spacing: 8) {
                            BedMeshPreview(mesh: mesh, spec: preview)
                            BedMeshLegend(legend: preview.legend)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Bed mesh. \(preview.summary) Open the 3D view.")
                    .accessibilityIdentifier("bedMeshPreview").uiProbe("bedMeshPreview")
                    Text(preview.summary).font(.ppCaption).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("bedMeshCardSummary")
                    if let name = mesh.profileName ?? profiles?.active {
                        Text("Loaded: \(name)").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                } else {
                    Text(problem ?? "This printer has not measured its bed yet.").font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("bedMeshCardEmpty")
                }
                if let ps = profiles?.profiles, !ps.isEmpty {
                    Text("Saved meshes").font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                    ForEach(ps) { pr in
                        HStack {
                            Text(pr.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            if let r = pr.rangeMm { Text(String(format: "%.3f mm", r)).font(.ppCaption).foregroundStyle(Theme.muted) }
                            Spacer()
                            if pr.name == profiles?.active {
                                Pill(text: "Loaded", color: Theme.success)
                            } else if idle {
                                Button("Load") { run("gcode", ["line": .string("BED_MESH_PROFILE LOAD=\(pr.name)")]) }
                                    .ppControl().controlSize(.small)
                                    .accessibilityIdentifier("loadMesh-\(pr.name)")
                            }
                        }
                    }
                }
                if printer.can("calibrate") {
                    if idle {
                        Button { askedWhile = printer.state; confirmMeasure = true } label: {
                            Text("Measure the bed again").font(.ppHeadline).frame(maxWidth: .infinity)
                        }
                        .ppControl().controlSize(.large).accessibilityIdentifier("measureBedMesh")
                    } else {
                        Text("Measuring the bed is offered when the printer is idle: it homes and moves across the whole bed.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }
        }
        .uiProbe("panelBedMesh")
        .task(id: "\(printer.id)|\(printer.state.rawValue)") { await load() }
        .alert("Measure the bed?", isPresented: $confirmMeasure) {
            Button("Cancel", role: .cancel) {}
            Button("Measure") { runConfirmedAsked("calibrate", ["kind": .string("bed_mesh")], askedWhile) }
        } message: { Text("\(printer.name) will heat if its macro says so, home, and probe across the bed. Make sure the bed is clear.") }
    }

    private func load() async {
        // Both asked at once: they used to be asked one after the other.
        async let named = try? hub.meshProfiles(printerId: printer.id)
        do {
            let m = try await hub.bedMesh(printerId: printer.id)
            mesh = m; problem = nil
            // OFF the main thread: the lowest and highest point are a pass over every height (~31,000 on an SV08).
            preview = await BedMeshPreviewLogic.specOffMain(for: m)
            BedMeshMemo.last[printer.id] = m       // the 3D view opens on this instead of asking again
        }
        catch { mesh = nil; preview = nil; problem = (error as? HubError) == .notFound ? nil : HubStore.describe(error) }
        profiles = await named
        loading = false
    }
}

// MARK: - The print's layers, live

/// "Layers" for the print running now: opens the toolpath preview of the G-code the hub keeps of it, at the layer printing
/// now, following the print (Mainsail's live G-code view). READ-ONLY: it asks the hub for the print's files (which makes the
/// hub keep a copy if it has none, a read of the printer's file) and the preview reads the printer's state.
struct LiveLayersCard: View {
    let printer: Printer
    let hub: HubAPI
    @State private var files: PrintFiles?
    @State private var asked = false
    @State private var open: LayerRequest?

    var body: some View {
        // A VStack with a zero-height anchor, not a Group: an empty Group is no view at all, so its `.task` would never run
        // and the button would never appear (seen in the live tour).
        // THE "LIVE LAYERS" ROW (phone-02): the print's own picture in its filament colour (the hub's job picture, the one
        // picture rule: never a height rainbow), where it is now, and Open. While the hub is still getting the G-code the row
        // stays, and says so inside itself, rather than turning into a paragraph.
        // A print the hub keeps no layers of gets no row at all: a row that can only say "not available" is a dead end.
        let unavailable = asked && files?.gcode?.isComing != true && LayerRequest.live(printer: printer, files: files) == nil
        Card(padding: 14) {
            HStack(spacing: 12) {
                FilePicture(request: .currentJob(printerId: printer.id, file: printer.job?.file, startedAt: printer.job?.startedAt), width: 76, height: 58,
                            corner: 12, opens: false)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Live layers").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 6)
                if let r = LayerRequest.live(printer: printer, files: files) {
                    Button("Open") { open = r }.rdButton(.sec, .sm).accessibilityIdentifier("printerLiveLayers")
                } else if !asked || files?.gcode?.isComing == true {
                    ProgressView().controlSize(.small).accessibilityIdentifier("printerLiveLayersComing")
                }
            }
        }
        .opacity(unavailable ? 0 : 1)
        .frame(height: unavailable ? 0 : nil)
        .clipped()
        .uiProbe("liveLayersRow")
        .task(id: "\(printer.id)|\(printer.job?.file ?? "")|\(printer.state.isActiveJob)") { await watch() }
        .layersSheet($open)
    }

    private var subtitle: String {
        if !asked || files?.gcode?.isComing == true { return "Getting the layers from the printer…" }
        if LayerRequest.live(printer: printer, files: files) == nil { return "This print's layers are not available." }
        guard let job = printer.job, let l = job.layer else { return "See it build, layer by layer." }
        return job.totalLayers.map { "Layer \(l) of \($0) · the nozzle is where it is now" } ?? "Layer \(l)"
    }

    /// Asks the hub what it keeps of this print, and asks again every 5 s while it is still getting the G-code.
    private func watch() async {
        guard let job = printer.job, printer.state.isActiveJob else { files = nil; return }
        while !Task.isCancelled {
            files = try? await hub.printFiles(printerId: printer.id, file: job.file, startedAt: job.startedAt)
            asked = true
            guard files?.isComing == true else { return }
            try? await Task.sleep(nanoseconds: 5_000_000_000)
        }
    }
}

// MARK: - Files on the printer

struct PrinterFilesCard: View {
    let printer: Printer
    let hub: HubAPI
    let reloadKey: Int
    let openAll: () -> Void
    let print: (String) -> Void
    let delete: (String) -> Void
    @State private var files: [HubFile] = []
    @State private var problem: String?
    @State private var loading = true
    @State private var confirmDelete: HubFile?
    @State private var confirmPrint: HubFile?
    @State private var layers: LayerRequest?

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    SectionLabel(files.isEmpty ? "Files on this printer" : "Files on this printer (\(files.count))")
                    Spacer()
                    if !files.isEmpty {
                        Button("All files", action: openAll).font(.ppCaptionSemi).accessibilityIdentifier("openAllFiles")
                    }
                }
                if loading {
                    ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, minHeight: 50)
                } else if let problem, files.isEmpty {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.muted)
                } else if files.isEmpty {
                    Text("There are no print files on this printer.").font(.ppCaption).foregroundStyle(Theme.muted)
                } else {
                    ForEach(PanelLogic.filesPreview(files)) { f in row(f).uiProbe("panelFileRow") }
                }
            }
        }
        .uiProbe("panelFiles")
        .task(id: "\(printer.id)|\(reloadKey)") { await load() }
        .confirmationDialog("Delete \(confirmDelete?.name ?? "this file")?",
                            isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }),
                            titleVisibility: .visible) {
            Button("Delete from \(printer.name)", role: .destructive) {
                if let f = confirmDelete { delete(f.path) }
                confirmDelete = nil
            }
            Button("Keep it", role: .cancel) { confirmDelete = nil }
        } message: {
            Text("This removes it from the printer's own storage and cannot be undone from here. Any copy on your Mac is not touched.")
        }
        .alert("Print \(confirmPrint?.name ?? "")?", isPresented: Binding(get: { confirmPrint != nil }, set: { if !$0 { confirmPrint = nil } })) {
            Button("Cancel", role: .cancel) { confirmPrint = nil }
            Button("Print") { if let f = confirmPrint { print(f.path) }; confirmPrint = nil }
        } message: { Text("Start printing it on \(printer.name).") }
        .layersSheet($layers)
    }

    private func load() async {
        do { files = try await hub.files(printerId: printer.id); problem = nil }
        catch { problem = (error as? HubError) == .notFound ? "This printer has no file list on the hub yet." : HubStore.describe(error) }
        loading = false
    }

    private func row(_ f: HubFile) -> some View {
        HStack(spacing: 10) {
            FilePicture(request: .printerFile(printerId: printer.id, path: f.path), width: 46)
            VStack(alignment: .leading, spacing: 2) {
                let n = PrintName.of(file: f.name)
                Text(n.title).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                Text("\(f.sizeString) · \(f.modified.formatted(date: .abbreviated, time: .shortened))")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                if let note = PilotFolderLogic.line(f.verdict) {
                    Text(note.text).font(.ppCaption).foregroundStyle(PilotFolderView.colour(note.tone)).lineLimit(2)
                }
            }
            Spacer(minLength: 4)
            // The layers of the hub's copy of this file; following the print when it is the one printing now.
            if let r = LayerRequest.printerFile(f, printer: printer) {
                Button { layers = r } label: { Image(systemName: "square.3.layers.3d").font(.system(size: 15, weight: .semibold)).frame(width: 34, height: 34) }
                    .ppControl()
                    .accessibilityLabel("Layers of \(f.name)").accessibilityIdentifier("fileLayers-\(f.name)")
            }
            if printer.can("start") && !printer.state.isActiveJob {
                Button { confirmPrint = f } label: { LineIcon(name: .play, size: 16, stroke: 2, color: Theme.mark).frame(width: 34, height: 34) }
                    .ppControl().accessibilityLabel("Print \(f.name)").accessibilityIdentifier("printFile-\(f.name)")
            }
            if PanelLogic.offersDelete(f.path, printer: printer) {
                Button { confirmDelete = f } label: { LineIcon(name: .trash, size: 16, stroke: 2, color: Theme.danger).frame(width: 34, height: 34) }
                    .ppControl().accessibilityLabel("Delete \(f.name)").accessibilityIdentifier("deleteFile-\(f.name)")
                    .uiProbe("deleteFile")
            }
        }
    }
}

// MARK: - Macros

struct MacrosCard: View {
    let printer: Printer
    let catalog: CommandCatalog?
    var catalogAsked = true
    let openConsole: () -> Void
    let openSource: (() -> Void)?
    let run: (String) -> Void
    let runConfirmed: (String) -> Void
    @State private var expanded = false
    @State private var asking: CommandCatalog.Command?

    var body: some View {
        let groups = PanelLogic.macroGroups(catalog)
        Card {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    SectionLabel(groups.isEmpty ? "Macros and console" : "Macros (\(PanelLogic.macroCount(catalog)))")
                    Spacer()
                    Button("Console", action: openConsole).font(.ppCaptionSemi).accessibilityIdentifier("openConsoleFromMacros")
                }
                if catalog == nil && !catalogAsked {
                    Text("Asking the printer for its commands…").font(.ppCaption).foregroundStyle(Theme.muted)
                } else if catalog == nil {
                    Text("This printer does not list its commands, so there are no macro buttons. The console sends any command.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("macrosNoCatalog")
                } else if groups.isEmpty {
                    Text("This printer has no macros of its own. The console sends any command.").font(.ppCaption).foregroundStyle(Theme.muted)
                } else {
                    let shown = expanded ? groups : Array(groups.prefix(2))
                    ForEach(shown, id: \.kind) { g in
                        Text(PanelLogic.kindTitle(g.kind)).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                        // A MACRO, not a file: named `macro` (not `c`) so the picture tripwire in FilePictureTests, which reads
                        // `c.name` as a file candidate's name, does not ask for a file picture beside a printer command.
                        FlowChips(items: expanded ? g.commands : Array(g.commands.prefix(8))) { macro in
                            Button { tap(macro) } label: {
                                Text(macro.name).font(.system(size: 12, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(Theme.text).lineLimit(1)
                            }
                            .ppControl()
                            .accessibilityIdentifier("macro-\(macro.name)")
                            .uiProbe("macro-\(macro.name)")
                        }
                    }
                    Button(expanded ? "Show fewer" : "Show all macros") { expanded.toggle() }
                        .font(.ppCaptionSemi).accessibilityIdentifier("macrosShowAll")
                    Text("Macros the hub has not checked ask before they run. During a print, anything off the printer's safe list asks too.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                if let openSource {
                    Button("Read what each macro does", action: openSource).font(.ppCaptionSemi)
                        .accessibilityIdentifier("openMacroSource")
                }
            }
        }
        .uiProbe("panelMacros")
        .confirmationDialog("Run \(asking?.name ?? "")?", isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                            titleVisibility: .visible) {
            Button("Run on \(printer.name)") { if let c = asking { runConfirmed(c.name) }; asking = nil }
            Button("Cancel", role: .cancel) { asking = nil }
        } message: {
            Text(asking.map { $0.help.isEmpty ? "This is \(printer.name)'s own macro. It runs exactly as the printer defines it." : $0.help } ?? "")
        }
    }

    private func tap(_ c: CommandCatalog.Command) {
        if c.asksFirst { asking = c } else { run(c.name) }
    }
}

/// Chips that wrap onto as many lines as they need.
struct FlowChips<Item: Identifiable, Content: View>: View {
    let items: [Item]
    @ViewBuilder let content: (Item) -> Content

    var body: some View {
        FlowLayout(spacing: 6) { ForEach(items) { content($0) } }
    }
}

struct FlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 320
        var x: CGFloat = 0, y: CGFloat = 0, line: CGFloat = 0
        for s in subviews {
            let sz = s.sizeThatFits(.unspecified)
            if x > 0 && x + sz.width > width { x = 0; y += line + spacing; line = 0 }
            x += sz.width + spacing
            line = max(line, sz.height)
        }
        return CGSize(width: width, height: y + line)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, line: CGFloat = 0
        for s in subviews {
            let sz = s.sizeThatFits(.unspecified)
            if x > bounds.minX && x + sz.width > bounds.maxX { x = bounds.minX; y += line + spacing; line = 0 }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(sz))
            x += sz.width + spacing
            line = max(line, sz.height)
        }
    }
}

// MARK: - System (Mainsail's panel)

struct SystemCard: View {
    let printer: Printer
    let hub: HubAPI
    /// Sends SAVE_CONFIG, bound to the state the printer was in when the question was asked.
    let runConfirmedAsked: (String, PrinterState) -> Void
    @State private var askedWhile: PrinterState = .idle
    @State private var system: PrinterSystem?
    @State private var missing = false
    @State private var problem: String?
    @State private var endstops: EndstopReading?
    @State private var endstopProblem: String?
    @State private var confirmSave = false

    private var idle: Bool { PrinterRules.isIdle(printer.state) }

    var body: some View {
        if !missing {
            Card {
                VStack(alignment: .leading, spacing: 10) {
                    SectionLabel("System")
                    if let s = system {
                        content(s)
                    } else if let problem {
                        Text(problem).font(.ppCaption).foregroundStyle(Theme.muted)
                    } else {
                        ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, minHeight: 40)
                    }
                }
            }
            .uiProbe("panelSystem")
            .task(id: printer.id) { await load() }
            .alert("Save settings and restart?", isPresented: $confirmSave) {
                Button("Cancel", role: .cancel) {}
                Button("Save and restart") { runConfirmedAsked("SAVE_CONFIG", askedWhile) }
            } message: { Text("\(printer.name) writes the changed settings to its config and restarts its firmware. It is offline for a few seconds.") }
        }
    }

    @ViewBuilder private func content(_ s: PrinterSystem) -> some View {
        if let k = s.klipper {
            row("Firmware", [k.state.map { $0 == "ready" ? "Ready" : $0.capitalized }, k.version].compactMap { $0 }.joined(separator: " · "))
            if let m = k.message, k.state != "ready" { Text(m).font(.ppCaption).foregroundStyle(Theme.warning) }
        }
        if let h = s.host {
            row("Computer", [h.cpuTempC.map { "\(Int($0))°" }, h.cpuUsagePct.map { "CPU \(Int($0.rounded()))%" },
                             h.memoryUsedPct.map { "memory \(Int($0.rounded()))%" }].compactMap { $0 }.joined(separator: " · "))
            if let up = PanelLogic.duration(h.uptimeS) { row("Up for", up) }
            if h.throttled == true { Text("The printer's computer is being throttled (power or heat).").font(.ppCaption).foregroundStyle(Theme.warning) }
        }
        if !s.mcus.isEmpty {
            row(s.mcus.count == 1 ? "Board" : "Boards (\(s.mcus.count))", s.mcus.map { $0.name }.joined(separator: ", "))
        }
        if let t = s.totals {
            row("Lifetime", [t.jobs.map { "\($0) prints" }, PanelLogic.hours(t.printTimeS).map { "\($0) printing" },
                             PanelLogic.filament(t.filamentM)].compactMap { $0 }.joined(separator: " · "))
        }
        if let sh = s.inputShaper {
            row("Input shaper", [PanelLogic.shaperLine(sh.x).map { "X \($0)" }, PanelLogic.shaperLine(sh.y).map { "Y \($0)" }]
                .compactMap { $0 }.joined(separator: ", "))
        }
        if let ups = s.updates, !ups.isEmpty {
            let n = ups.filter(\.updateAvailable).count
            row("Updates", n == 0 ? "Everything is up to date" : "\(n) available: " + ups.filter(\.updateAvailable).map(\.name).joined(separator: ", "))
        }
        if let pd = s.powerDevices, !pd.isEmpty {
            row("Power", pd.map { "\($0.device) \($0.status ?? "?")" }.joined(separator: ", "))
        }
        if printer.family != .bambu {
            if idle {
                HStack {
                    Button("Check endstops") { Task { await readEndstops() } }
                        .ppControl().controlSize(.small).accessibilityIdentifier("checkEndstops").uiProbe("checkEndstops")
                    if let e = endstops { Text(PanelLogic.endstopLine(e)).font(.ppCaption).foregroundStyle(Theme.text) }
                }
                if let p = endstopProblem { Text(p).font(.ppCaption).foregroundStyle(Theme.warning) }
            }
            if s.saveConfigPending == true {
                if PanelLogic.offersSaveConfig(pending: s.saveConfigPending, printer: printer) {
                    Button { askedWhile = printer.state; confirmSave = true } label: { Text("Save changed settings and restart").font(.ppHeadline).frame(maxWidth: .infinity) }
                        .ppControl().controlSize(.large).accessibilityIdentifier("saveConfig")
                } else {
                    Text("Some settings are changed but not saved yet (for example a Z offset). Save them when the printer is idle: it restarts.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        }
    }

    private func row(_ k: String, _ v: String) -> some View {
        HStack(alignment: .top) {
            Text(k).font(.ppCaption).foregroundStyle(Theme.muted).frame(width: 96, alignment: .leading)
            Text(v.isEmpty ? "Not reported" : v).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
    }

    private func load() async {
        do {
            system = try await hub.printerSystem(printerId: printer.id); problem = nil
            #if DEBUG
            StallLog.screen("panelSystem", "loaded \(printer.id) pending=\(String(describing: system?.saveConfigPending)) state=\(printer.state)")
            #endif
        }
        catch {
            if (error as? HubError) == .notFound { missing = true } else { problem = HubStore.describe(error) }
        }
    }

    private func readEndstops() async {
        do { endstops = try await hub.endstops(printerId: printer.id); endstopProblem = nil }
        catch { endstopProblem = HubStore.describe(error) }
    }
}
