import SwiftUI

// ORCASLICER'S CALIBRATION MENU, ON THE PHONE (PLAN B4). Pick a test, set its range, and the hub slices Orca's own calibration
// model with the value changing up the print. The result opens in the layer preview with the bands labelled, and how to
// read the print once it is made.
//
// NOTHING HERE PRINTS. "Slice this test" makes a G-code file on the Mac. Getting it onto the printer is the customer's own
// tap, "Add to the queue", the same queue every slice goes to; the queue's Start is a further tap of his own.

@MainActor
final class CalibrationModel: ObservableObject, Identifiable {
    enum Load: Equatable { case idle, loading, ready, failed(String) }
    enum QueueAdd: Equatable { case idle, adding, added, failed(String) }

    let id = UUID()
    let printerId: String
    let printerName: String
    private let hubProvider: () -> HubAPI?
    private let pause: @MainActor (Double) async -> Void
    private let pollInterval: Double
    private let maxMisses: Int

    @Published private(set) var list: CalibrationList?
    @Published private(set) var load: Load = .idle
    @Published private(set) var filaments: [SlicerPresetEntry] = []
    @Published private(set) var filament: String?
    /// What he typed for each test's parameters, by test id then key. A key not here is the hub's default.
    @Published var values: [String: [String: String]] = [:]
    @Published private(set) var job: SlicerJob?
    @Published private(set) var jobTest: String?
    /// The hub's description of the calibration the job is making (bands, squares, notes), kept from the start reply.
    @Published private(set) var run: CalibrationRun?
    @Published private(set) var problem: String?
    @Published private(set) var queueAdd: QueueAdd = .idle
    private var polling: Task<Void, Never>?

    init(printerId: String, printerName: String, hubProvider: @escaping () -> HubAPI?, pollInterval: Double = 1.0, maxMisses: Int = 6,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.printerId = printerId; self.printerName = printerName; self.hubProvider = hubProvider
        self.pollInterval = pollInterval; self.maxMisses = maxMisses; self.pause = pause
    }

    deinit { polling?.cancel() }

    /// The printer's filaments (the test's defaults follow the filament, as Orca's dialog does), then the tests.
    func start() async {
        guard load == .idle else { return }
        guard let hub = hubProvider() else { load = .failed("Connect to your hub first. The Mac makes the calibration prints."); return }
        load = .loading
        if let p = try? await hub.slicerPresets(printerId: printerId), !p.hasNoProfiles {
            filaments = p.filament
            filament = SliceFlowModel.defaultFilament(p.filament)
        }
        await reload()
    }

    func choose(filament name: String) async {
        filament = name
        values = [:]
        await reload()
    }

    func reload() async {
        guard let hub = hubProvider() else { return }
        load = .loading
        do {
            list = try await hub.calibrations(printerId: printerId, filament: filament)
            load = .ready
        } catch HubError.notFound {
            load = .failed("Your Mac's hub is too old to make calibration prints. Update the PrinterPilot hub on your Mac.")
        } catch {
            load = .failed(SliceFlowModel.words(error))
        }
    }

    func value(_ test: CalibrationTest, _ p: CalibrationParam) -> String { values[test.id]?[p.key] ?? p.defaultValue }
    func set(_ test: CalibrationTest, _ p: CalibrationParam, _ v: String) { values[test.id, default: [:]][p.key] = v }

    /// Every parameter he typed that the hub would refuse, in words. Empty when the test can be sliced.
    func problems(_ test: CalibrationTest) -> [String] {
        test.params.compactMap { CalibrationRules.problem($0, value(test, $0)) }
    }

    /// Why "Slice this test" is off, or nil.
    func cannotSlice(_ test: CalibrationTest) -> String? {
        if !test.available { return test.whyNot ?? "This test is not offered for \(printerName)." }
        if filament == nil { return "Choose a filament first." }
        if isSlicing { return "Slicing a test already." }
        return problems(test).first
    }

    var isSlicing: Bool { job.map { !$0.isFinished } ?? false }

    /// Slice the test on the Mac. Prints nothing.
    func slice(_ test: CalibrationTest) async {
        guard cannotSlice(test) == nil, let hub = hubProvider(), let f = filament else { return }
        problem = nil; queueAdd = .idle; job = nil; run = nil
        do {
            let body = try CalibrationRules.body(printer: printerId, filament: f, machine: nil, process: nil, vendor: nil,
                                                 params: test.params, values: values[test.id] ?? [:])
            let j = try await hub.startCalibration(test: test.id, body: body)
            job = j; jobTest = test.id; run = j.calibration
            follow(j.id)
        } catch {
            problem = SliceFlowModel.words(error)
        }
    }

    private func follow(_ jobId: String) {
        polling?.cancel()
        polling = Task { [weak self] in
            var misses = 0
            while !Task.isCancelled {
                guard let self, let hub = self.hubProvider() else { return }
                do {
                    let j = try await hub.sliceJob(id: jobId)
                    misses = 0
                    self.job = j
                    if let c = j.calibration { self.run = c }
                    if j.isFinished { return }
                } catch {
                    misses += 1
                    if misses >= self.maxMisses {
                        self.problem = "Lost touch with the hub (\(SliceFlowModel.words(error))). Your Mac may still be slicing; try again."
                        return
                    }
                }
                await self.pause(self.pollInterval)
            }
        }
    }

    /// The customer's own tap: the finished test goes into the queue for this printer, as every slice does. It does not
    /// start printing; the queue's Start does that, when he taps it.
    func addToQueue() async {
        guard let hub = hubProvider(), let path = job?.result?.gcodePath, job?.succeeded == true, queueAdd != .adding else { return }
        queueAdd = .adding
        do {
            let name = list?.tests.first { $0.id == jobTest }?.name ?? "Calibration"
            _ = try await hub.addToQueue(AddToQueueRequest(adaptJob: nil, printer: printerId, name: name, path: path, preparedFor: printerId))
            queueAdd = .added
        } catch {
            queueAdd = .failed(SliceFlowModel.words(error))
        }
    }

    /// What a failed job says, in the hub's words.
    var failure: String? {
        guard let j = job, j.isFinished, !j.succeeded else { return nil }
        return j.result?.error?.message ?? (j.warnings.first ?? "The slice did not finish.")
    }
}

/// The printer page's way in.
struct CalibrationEntryCard: View {
    let printer: Printer
    @EnvironmentObject private var app: AppModel
    @State private var model: CalibrationModel?

    var body: some View {
        Button {
            model = CalibrationModel(printerId: printer.id, printerName: printer.name, hubProvider: { [weak app] in app?.hub })
        } label: {
            Card(padding: 12) {
                HStack(spacing: 12) {
                    Image(systemName: "ruler").font(.system(size: 18, weight: .semibold)).foregroundStyle(Theme.markStrong)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Calibrate").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text("OrcaSlicer's calibration prints: temperature, flow, pressure advance, speed limits.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 6)
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("printerCalibrate")
        .sheet(item: $model) { m in CalibrationScreen(model: m).environmentObject(app) }
    }
}

struct CalibrationScreen: View {
    @ObservedObject var model: CalibrationModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    filamentRow
                    switch model.load {
                    case .idle, .loading:
                        HStack(spacing: 10) { ProgressView().tint(Theme.mark); Text("Asking your Mac which tests it can make…").font(.ppCaption).foregroundStyle(Theme.muted) }
                    case .failed(let why):
                        MessageCard(icon: .layers, title: "Can't make calibration prints", message: why, actionTitle: "Try again",
                                    action: { Task { await model.reload() } }, actionIdentifier: "calibrationRetry")
                    case .ready:
                        if let list = model.list {
                            ForEach(list.tests) { t in testCard(t) }
                            if !list.notOffered.isEmpty {
                                SectionLabel("Not offered").padding(.top, 6)
                                ForEach(list.notOffered) { n in
                                    Card(padding: 12) {
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(n.name).font(.ppBodyMedium).foregroundStyle(Theme.muted)
                                            Text(n.whyNot).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                                        }
                                    }
                                    .accessibilityIdentifier("calibrationNotOffered-\(n.id)")
                                }
                            }
                        }
                    }
                    Text("Each test is OrcaSlicer's own calibration model, sliced on your Mac. Nothing prints until you add it to the queue and start it there.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Calibrate \(model.printerName)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") } }
        }
        .task { await model.start() }
    }

    @ViewBuilder private var filamentRow: some View {
        if !model.filaments.isEmpty {
            NavigationLink {
                PresetPickerView(title: "Filament", entries: model.filaments, chosen: model.filament) { name in
                    Task { await model.choose(filament: name) }
                }
            } label: {
                Card(padding: 12) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Filament").font(.ppCaption).foregroundStyle(Theme.muted)
                            Text(model.filament ?? "Choose…").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        }
                        Spacer()
                        LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("calibrationFilament")
        }
    }

    private func testCard(_ t: CalibrationTest) -> some View {
        NavigationLink { CalibrationTestView(model: model, testId: t.id) } label: { CalibrationTestRow(test: t) }
            .buttonStyle(.plain)
            .accessibilityIdentifier("calibrationTest-\(t.id)")
    }
}

/// One test on the list: its name and what it tells you; a test not offered for this printer faded, with the reason.
struct CalibrationTestRow: View {
    let test: CalibrationTest
    var body: some View {
        Card(padding: 12) {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(test.name).font(.ppBodyMedium).foregroundStyle(test.available ? Theme.text : Theme.muted)
                    Text(test.available ? test.whatItTellsYou : (test.whyNot ?? "Not offered for this printer."))
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 6)
                LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
            }
        }
        .opacity(test.available ? 1 : 0.6)
    }
}

/// One test: what it tells you, how to read it, its parameters, and the slice.
struct CalibrationTestView: View {
    @ObservedObject var model: CalibrationModel
    let testId: String
    @State private var layers = false

    private var test: CalibrationTest? { model.list?.tests.first { $0.id == testId } }

    var body: some View {
        ScrollView {
            if let t = test {
                VStack(alignment: .leading, spacing: 12) {
                    Card(padding: 14) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("What it tells you").font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                            Text(t.whatItTellsYou).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            Text("How to read it").font(.ppCaptionSemi).foregroundStyle(Theme.muted).padding(.top, 4)
                            Text(t.howToRead).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("calibrationHowToRead")
                        }
                    }
                    if !t.params.isEmpty {
                        SectionLabel("Settings for this test")
                        Card(padding: 14) { VStack(alignment: .leading, spacing: 12) { ForEach(t.params) { p in field(t, p) } } }
                    }
                    ForEach(model.problems(t), id: \.self) { p in
                        Text(p).font(.ppCaption).foregroundStyle(Theme.danger).accessibilityIdentifier("calibrationParamProblem")
                    }
                    Button(model.isSlicing && model.jobTest == t.id ? "Slicing…" : "Slice this test") { Task { await model.slice(t) } }
                        .ppPrimary()
                        .disabled(model.cannotSlice(t) != nil)
                        .accessibilityIdentifier("calibrationSlice")
                    if let why = model.cannotSlice(t), !model.isSlicing {
                        Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("calibrationCannotSlice")
                    }
                    if let p = model.problem {
                        Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("calibrationProblem")
                    }
                    if model.jobTest == t.id { result }
                }
                .padding(Theme.pad)
            }
        }
        .ppScreen()
        .navigationTitle(test?.name ?? "Calibration")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $layers) {
            if let id = model.job?.id { LayerPreviewSheet(job: id, name: test?.name ?? "Calibration") }
        }
    }

    @ViewBuilder private func field(_ t: CalibrationTest, _ p: CalibrationParam) -> some View {
        let binding = Binding(get: { model.value(t, p) }, set: { model.set(t, p, $0) })
        VStack(alignment: .leading, spacing: 4) {
            switch p.kind {
            case .bool:
                Toggle(p.label, isOn: Binding(get: { binding.wrappedValue == "1" || binding.wrappedValue.lowercased() == "true" },
                                              set: { binding.wrappedValue = $0 ? "1" : "0" }))
                    .font(.ppBodyMedium).tint(Theme.mark)
            case .choice:
                Picker(p.label, selection: binding) { ForEach(p.choices, id: \.self) { Text($0.label).tag($0.value) } }
                    .font(.ppBodyMedium)
            case .integer, .number:
                HStack {
                    Text(p.label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Spacer()
                    TextField(p.defaultValue, text: binding)
                        .keyboardType(p.kind == .integer ? .numberPad : .decimalPad)
                        .multilineTextAlignment(.trailing).frame(width: 90)
                        .padding(8).background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Theme.chartSurface))
                        .accessibilityIdentifier("calibrationParam-\(p.key)")
                    if !p.unit.isEmpty { Text(p.unit).font(.ppCaption).foregroundStyle(Theme.muted) }
                }
            }
            if let h = p.help { Text(h).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
        }
    }

    @ViewBuilder private var result: some View {
        if let j = model.job {
            if !j.isFinished {
                HStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text(j.message.isEmpty ? "Slicing on your Mac…" : j.message).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .accessibilityIdentifier("calibrationSlicing")
            } else if let why = model.failure {
                Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("calibrationFailed")
            } else {
                Card(padding: 14) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Ready to print").font(.ppHeadline).foregroundStyle(Theme.text)
                        if let r = j.result {
                            Text([r.predictedTimeS.map { LayerReadout.duration(Double($0)) },
                                  r.filamentG.map { String(format: "%.0f g of filament", $0) }].compactMap { $0 }.joined(separator: " \u{00B7} "))
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        if let run = model.run {
                            if !run.bands.isEmpty {
                                Text("What each height is printed with").font(.ppCaptionSemi).foregroundStyle(Theme.muted).padding(.top, 2)
                                ForEach(Array(run.bands.enumerated()), id: \.offset) { _, b in
                                    Text(CalibrationRules.bandLine(b)).font(.ppBody).foregroundStyle(Theme.text)
                                }
                                .accessibilityIdentifier("calibrationBands")
                            }
                            if !run.squares.isEmpty {
                                Text("Each square's flow").font(.ppCaptionSemi).foregroundStyle(Theme.muted).padding(.top, 2)
                                ForEach(run.squares, id: \.name) { s in
                                    Text("\(s.name): flow ratio \(String(format: "%.3f", s.ratio))").font(.ppBody).foregroundStyle(Theme.text)
                                }
                            }
                            if let m = run.verifiedMessage {
                                Text(m).font(.ppCaption).foregroundStyle(run.verified == false ? Theme.danger : Theme.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            ForEach(run.notes, id: \.self) { n in
                                Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        ForEach(j.warnings, id: \.self) { w in
                            Text(w).font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                        }
                        SeeLayersButton(title: "See the layers", identifier: "calibrationLayers") { layers = true }
                    }
                }
                // CONTAIN, then name. An identifier on a bare container is handed down to every element inside it, so
                // "See the layers" and every band line all answered to "calibrationResult" and the button's own name
                // was lost: the live tour could see the button on screen and not find it by name.
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("calibrationResult")
                queueButton
            }
        }
    }

    @ViewBuilder private var queueButton: some View {
        switch model.queueAdd {
        case .idle, .failed:
            Button("Add to the queue for \(model.printerName)") { Task { await model.addToQueue() } }
                .ppSecondary()
                .accessibilityIdentifier("calibrationQueue")
            if case .failed(let why) = model.queueAdd {
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
            }
            Text("Adding it does not start it. Start it from the queue when the printer is ready.")
                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        case .adding:
            ProgressView().tint(Theme.mark)
        case .added:
            Text("In the queue for \(model.printerName). Start it from the queue when the printer is ready.")
                .font(.ppCaptionSemi).foregroundStyle(Theme.text).accessibilityIdentifier("calibrationQueued")
        }
    }
}
