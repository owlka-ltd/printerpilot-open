import SwiftUI

/// THE ONE MODEL PAGE (redesign; mockups phone-07 Model, phone-08a/08 Settings before and after confirming, phone-15 slicing,
/// phone-16 slice failed, phone-09 Preview). Three steps under one segmented control and ONE button at the bottom whose job
/// follows `ModelPageLogic.action`. Pushed onto whichever tab opened it, so Back always works.
///
/// Every heavy thing (the model, the slicer's settings, the layers) loads in its own task; the frame and the button are drawn at
/// once and answer straight away (100 ms rule, pinned by `ModelPageStallTests`).
struct ModelPageView: View {
    @StateObject private var model: ModelPageModel
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @State private var printing = false
    @State private var choosingPrinter = false
    @State private var choosingColour: Int?
    @State private var copying = false
    @State private var cadOptions = false
    @State private var cadPicked: CadOptionsSheet.Pick?
    @State private var modelWork: ModelWork.Choice?
    @State private var designing = false
    @State private var stepsFrom: CadFromModel.Opening?
    @State private var fusing: (path: String, name: String)?
    /// The settings screen pushed from the Settings step: a level, a search, or one setting.
    @State private var settingsRoute: SettingsRoute?

    struct SettingsRoute: Identifiable, Hashable {
        var focusKey: String?
        var level: SettingsLevelFilter = .all
        /// "Search all N settings": open with the search field in use.
        var search = false
        var id: String { "\(focusKey ?? "-")|\(level.rawValue)|\(search)" }
    }

    /// In a sheet, whose closing ends the page (in Make's own stack "Ask the chat" leaves it open).
    private let inSheet: Bool

    init(model: @autoclosure @escaping () -> ModelPageModel, inSheet: Bool = false) {
        _model = StateObject(wrappedValue: model())
        self.inSheet = inSheet
    }

    static let leaveQuestion = LeaveQuestion(title: "Leave this model?",
                                             message: "Some of the slicer settings you changed here will be lost if you leave.",
                                             leave: "Leave it", stay: "Keep working")

    var body: some View {
        VStack(spacing: 0) {
            StepBar(step: model.state.step, confirmed: model.confirmed) { model.go($0) }
                .padding(.horizontal, Theme.pad).padding(.top, 4).padding(.bottom, 10)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    switch model.state.step {
                    case .model: ModelStepView(model: model, onTool: openTool)
                    case .settings: SettingsStepView(model: model, slice: model.slice, onChangePrinter: { choosingPrinter = true },
                                                     onChooseColour: { choosingColour = $0 }, onSettings: { settingsRoute = $0 })
                    case .preview: PreviewStepView(model: model, slice: model.slice)
                    }
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 16)
            }
            .scrollDismissesKeyboard(.immediately)
        }
        .safeAreaInset(edge: .bottom) { BottomBar(model: model, onPrint: { printing = true }) }
        .ppScreen()
        // "< Model" on one line, as drawn (phone-07): the system back button keeps Back working; the title sits beside it.
        .navigationTitle("Model")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) { Color.clear.frame(width: 1, height: 1) }
            ToolbarItem(placement: .topBarLeading) {
                Text("Model").font(.pp(.bold, 26)).foregroundStyle(Theme.text).fixedSize()
                    .accessibilityAddTraits(.isHeader)
            }
            .sharedBackgroundVisibility(.hidden)
        }
        .uiProbe("modelPage")
        .stallProbe("modelPage")          // user.resp.make-model-open-100ms
        .task { await model.open() }
        .holdsUnsavedWork(inSheet && model.losesSettingsOnClose, question: Self.leaveQuestion)
        .onReceive(store.printersPublisher) { model.printersChanged($0) }
        .navigationDestination(item: $settingsRoute) { r in
            SlicerSettingsView(model: model.slice, focusKey: r.focusKey,
                               initialQuery: r.level == .all ? nil : SettingsQuery(text: "", level: r.level), focusSearch: r.search)
                .onDisappear { model.settingsChanged() }
        }
        .sheet(isPresented: $printing) {
            PrintSheet(model: model, onDifferentPrinter: { printing = false; model.go(.settings); choosingPrinter = true })
                .environmentObject(app).environmentObject(store).environmentObject(app.queue)
        }
        .sheet(isPresented: $choosingPrinter) {
            PrinterChoiceSheet(printers: store.printers, chosen: model.state.printerId) { id in
                choosingPrinter = false
                Task { await model.choosePrinter(id) }
            }
            .presentationDetents([.medium, .large])
        }
        .sheet(item: Binding(get: { choosingColour.map(ColourIndex.init) }, set: { choosingColour = $0?.index })) { c in
            FilamentChoiceSheet(model: model, colourIndex: c.index) { slot in
                model.choose(slot: slot, forColour: c.index)
                choosingColour = nil
            }
            .presentationDetents([.medium])
        }
        .sheet(isPresented: $copying) {
            NavigationStack {
                ModelViewer(source: .hubPath(model.request.path, name: model.request.name), preferredPrinterId: model.state.printerId,
                            showsFileTools: false, slicerPlate: model.chosenPlate, onCopiesPlate: { path in
                                model.useCopiesPlate(path, count: CopiesPlates.entry(for: path)?.count)
                            })
                    .environmentObject(app).environmentObject(store)
                    .navigationTitle("Size and copies")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { copying = false } } }
            }
        }
        .sheet(isPresented: $cadOptions, onDismiss: {
            let picked = cadPicked
            cadPicked = nil
            switch picked {
            case .design: designing = true
            case .steps(let rev): stepsFrom = CadFromModel.Opening(revision: rev)
            case .modelWork(let c): modelWork = c
            case .fuse(let p, let n): fusing = (p, n)
            case nil: break
            }
        }) {
            CadOptionsSheet(source: .hubPath(model.request.path, name: model.request.name), name: model.request.name) {
                cadPicked = $0; cadOptions = false
            }
            .environmentObject(app).presentationDetents([.medium, .large])
        }
        .sheet(isPresented: $designing) {
            DesignView(hub: { [weak app] in app?.hub }).environmentObject(app).environmentObject(store).environmentObject(app.queue)
        }
        .fullScreenCover(item: $stepsFrom) { o in CadWorkbenchView(hub: { [weak app] in app?.hub }, opening: o.revision) }
        .sheet(item: $modelWork) { c in
            ModelWorkSheet(preselected: c).environmentObject(app).environmentObject(store).environmentObject(app.queue)
        }
        .sheet(isPresented: Binding(get: { fusing != nil }, set: { if !$0 { fusing = nil } })) {
            if let f = fusing { FuseSheet(path: f.path, name: f.name).environmentObject(app).environmentObject(store).environmentObject(app.queue) }
        }
    }

    private struct ColourIndex: Identifiable { var index: Int; var id: Int { index } }

    /// The five tools under the model. Size, Copies and Fill plate open the 3D view with its copies and size controls (the plate
    /// it makes is what the slice then uses); Lay flat and Change it open the CAD options, as the file tools always have.
    private func openTool(_ t: ModelTool) {
        switch t {
        case .layFlat, .change: cadOptions = true
        case .size, .copies, .fill: copying = true
        }
    }
}

enum ModelTool: String, CaseIterable, Identifiable {
    case layFlat, size, copies, fill, change
    var id: String { rawValue }
    var title: String {
        switch self {
        case .layFlat: return "Lay flat"
        case .size: return "Size"
        case .copies: return "Copies"
        case .fill: return "Fill plate"
        case .change: return "Change it"
        }
    }
    var symbol: String {
        switch self {
        case .layFlat: return "house"
        case .size: return "ruler"
        case .copies: return "square.on.square"
        case .fill: return "square.grid.3x3"
        case .change: return "pencil"
        }
    }
}

// MARK: - The three steps' bar

struct StepBar: View {
    let step: ModelPageState.Step
    let confirmed: Bool
    let onPick: (ModelPageState.Step) -> Void

    var body: some View {
        HStack(spacing: 4) {
            ForEach(Array(ModelPageState.Step.allCases.enumerated()), id: \.element) { i, s in
                let selected = s == step
                let done = !selected && ModelPageLogic.stepDone(s, current: step, confirmed: confirmed)
                Button { onPick(s) } label: {
                    Text(done ? "\u{2713} \(Self.name(s))" : "\(i + 1). \(Self.name(s))")
                        .font(.pp(selected ? .semibold : .medium, 14))
                        .foregroundStyle(done ? Theme.success : (selected ? Theme.text : Theme.muted))
                        .lineLimit(1).minimumScaleFactor(0.8)
                        .frame(maxWidth: .infinity).frame(height: 34)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(selected ? Theme.surface : Color.clear)
                            .shadow(color: .black.opacity(selected ? 0.08 : 0), radius: 3, y: 1))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
                .accessibilityIdentifier("modelStep-\(s.rawValue)")
                .uiProbe("modelStep-\(s.rawValue)\(done ? "-done" : "")")
            }
        }
        .padding(3)
        .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(Color(Theme.trackColour)))
    }

    static func name(_ s: ModelPageState.Step) -> String {
        switch s { case .model: return "Model"; case .settings: return "Settings"; case .preview: return "Preview" }
    }
}

// MARK: - Step 1: Model

struct ModelStepView: View {
    @ObservedObject var model: ModelPageModel
    let onTool: (ModelTool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(PrintName.of(file: model.request.name).title).font(.pp(.bold, 22)).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelPageTitle")
                Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted)
            }
            // THE MODEL'S OWN PICTURE (render first, never a camera frame, never a rainbow). A tap opens it in 3D.
            GeometryReader { g in
                FilePicture(request: .file(path: model.modelPath, kind: JobsLogic.kind(ofFile: model.request.path), large: true),
                            width: g.size.width, height: 235, corner: Theme.cardRadius,
                            model: ModelViewRequest(source: .hubPath(model.modelPath, name: model.request.name),
                                                    printerId: model.state.printerId, slicerPlate: model.chosenPlate))
            }
            .frame(height: 235)
            .accessibilityIdentifier("modelPicture")
            .uiProbe("modelPicture")
            if !model.plates.isEmpty { PlateStrip(model: model) }
            HStack(spacing: 8) {
                ForEach(ModelTool.allCases) { t in
                    Button { onTool(t) } label: {
                        VStack(spacing: 6) {
                            Image(systemName: t.symbol).font(.system(size: 17, weight: .regular)).foregroundStyle(Theme.markStrong)
                            Text(t.title).font(.pp(.medium, 11)).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.8)
                        }
                        .frame(maxWidth: .infinity).frame(height: 60)
                        .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.surface))
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("modelTool-\(t.rawValue)")
                }
            }
            Card(padding: 16) {
                VStack(spacing: 0) {
                    if let p = model.chosenPlateInfo {
                        // A MULTI-PLATE FILE IS SIZED PER PLATE: the whole file is not one thing that prints.
                        infoRow(ModelPagePlates.label(p.plate, of: model.plates.count), ViewerPlates.size(p) ?? "Not known")
                            .accessibilityIdentifier("modelPlateSize")
                            .uiProbe("modelPlateSize-\(p.plate)")
                    } else {
                        infoRow("Size of one", sizeText)
                    }
                    Divider()
                    infoRow("Copies", copiesText)
                    Divider()
                    ColoursRow(colours: model.modelColours)
                    Divider()
                    infoRow("Fits", fitsText)
                        .accessibilityIdentifier("modelFits")
                }
            }
            if case .failed(let why) = model.modelLoad {
                MessageCard(icon: .workbench, title: "Couldn't open this model", message: why,
                            actionTitle: "Ask the chat", action: { AskAbout.post(.file(path: model.request.path, name: model.request.name)) })
            }
        }
    }

    private var subtitle: String {
        let n = model.modelColours.compactMap { $0 }.count
        let colours = n > 1 ? "\(n) colours" : (n == 1 ? "1 colour" : nil)
        return [model.request.subtitle ?? "Your model", colours].compactMap { $0 }.joined(separator: " · ")
    }

    private var sizeText: String {
        guard let s = model.sizeMm, s.count == 3 else { return model.modelLoad == .loading ? "Measuring…" : "Not known" }
        return "\(Int(s[0])) \u{00D7} \(Int(s[1])) \u{00D7} \(Int(s[2])) mm"
    }

    private var copiesText: String {
        let on = model.state.copies ?? 1
        let room = model.fits?.printers.first { $0.printerId == model.state.printerId }?.fits
        return "\(on) on the plate" + (room.map { $0 > on ? " · room for \($0)" : "" } ?? "")
    }

    private var fitsText: String {
        guard let f = model.fits else { return model.fitsProblem ?? "Checking…" }
        let fit = f.printers.filter { $0.fits >= 1 }
        if fit.isEmpty { return "None of your printers" }
        if fit.count == f.printers.count { return f.printers.count == 1 ? fit[0].name : "All \(fit.count) printers" }
        return fit.map { PrinterShortName.of($0.name) }.joined(separator: ", ")
    }

    private func infoRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label).font(.ppBody).foregroundStyle(Theme.text)
            Spacer(minLength: 8)
            Text(value).font(.ppBodyMedium).foregroundStyle(Theme.text).multilineTextAlignment(.trailing)
        }
        .padding(.vertical, 11)
    }
}

/// The "Colours" row of the model card. THE COLOUR NAMES WRAP, each one on one line: in a row beside the label, seven names squeezed
/// every one to a letter wide and wrote it DOWN the screen ("R e d"). Pinned by `ColoursRowTests`.
struct ColoursRow: View {
    let colours: [String?]
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Colours").font(.ppBody).foregroundStyle(Theme.text)
            ColourNames(colours: colours)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 11)
        .uiProbe("modelColours")
    }
}

/// "● Red  ○ White": the model's colours by name, as chips that wrap onto as many lines as they need. Each name stays on
/// ONE line (`fixedSize`): never squeezed to a letter's width.
struct ColourNames: View {
    let colours: [String?]
    var body: some View {
        FlowLayout(spacing: 8) {
            ForEach(Array(colours.enumerated()), id: \.offset) { i, c in
                HStack(spacing: 6) {
                    FilamentDot(hex: c, size: 20)
                    Text(ModelPageLogic.colourName(c) ?? "As printed").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        .lineLimit(1)
                }
                .fixedSize()
                .padding(.horizontal, 10).padding(.vertical, 6)
                .background(Capsule().fill(Theme.chartSurface))
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("modelColour-\(i)")
                .uiProbe("modelColour-\(i)")
            }
        }
    }
}

/// THE FILE'S PLATES, for a multi-plate 3MF (a MakerWorld project of 10 plates): each plate's own picture, number and size,
/// the chosen one ringed. A tap chooses it: the size above, the 3D view and the slice are then about that plate. Scrolls
/// sideways, so ten plates never widen the screen.
struct PlateStrip: View {
    @ObservedObject var model: ModelPageModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("\(model.plates.count) plates in this file").font(.pp(.semibold, 15)).foregroundStyle(Theme.text)
                .accessibilityAddTraits(.isHeader)
            ScrollViewReader { proxy in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 10) {
                    ForEach(model.plates) { p in
                        let on = p.plate == model.chosenPlate
                        Button { model.choosePlate(p.plate) } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                FilePicture(request: .filePlate(path: model.request.path, plate: p.plate), width: 96, height: 72,
                                            corner: 12, opens: false)
                                Text(ViewerPlates.title(p)).font(.ppCaptionSemi).foregroundStyle(Theme.text).lineLimit(1)
                                Text(ViewerPlates.size(p) ?? "").font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                                    .minimumScaleFactor(0.7)
                            }
                            .frame(width: 96, alignment: .leading)
                            .padding(6)
                            .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(on ? Theme.tintMark : Theme.surface))
                            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous)
                                .strokeBorder(on ? Theme.mark : Color.clear, lineWidth: 2))
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(on ? .isSelected : [])
                        .accessibilityIdentifier("modelPlate-\(p.plate)")
                        .id(p.plate)
                    }
                }
            }
            .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
            .onAppear { if let c = model.chosenPlate { proxy.scrollTo(c, anchor: .center) } }
            }
        }
        .uiProbe("modelPlates-\(model.plates.count)-chosen-\(model.chosenPlate.map(String.init) ?? "none")")
    }
}

/// A filament colour as a round swatch with a thin edge (white needs one to be seen).
struct FilamentDot: View {
    let hex: String?
    var size: CGFloat = 22
    var body: some View {
        Circle().fill(hex.map { Color(hex: $0) } ?? Theme.chartSurface)
            .overlay(Circle().strokeBorder(Theme.muted.opacity(0.3), lineWidth: 1))
            .frame(width: size, height: size)
    }
}

// MARK: - The bottom button

struct BottomBar: View {
    @ObservedObject var model: ModelPageModel
    let onPrint: () -> Void

    var body: some View {
        let a = model.action
        VStack(spacing: 8) {
            if let hint = ModelPageLogic.hint(a, step: model.state.step, slicedAt: model.state.slicedAt) {
                Text(hint).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelPageHint")
            }
            if case .coldBed = a {
                // Print grey, and the way out beside it: back to Settings to prepare it again with a warmer bed.
                Text("Print").frame(maxWidth: .infinity).ppPrimary().opacity(0.4)
                    .accessibilityIdentifier("modelPageButton").accessibilityAddTraits(.isButton)
                    .accessibilityHint("Not available: the bed is under 50°.")
                    .uiProbe("modelPageButton-coldBed")
                Button("Prepare again at 50° or more") { model.go(.settings) }
                    .ppSecondary()
                    .accessibilityIdentifier("modelPrepareWarmer")
                    .uiProbe("modelPrepareWarmer")
            } else if let title = a.title {
                Button {
                    if a == .print { onPrint() } else { Task { await model.pressButton() } }
                } label: { Text(title).frame(maxWidth: .infinity) }
                    .modifier(BottomButtonStyle(grey: a == .cancelSlicing))
                    .accessibilityIdentifier("modelPageButton")
                    .uiProbe("modelPageButton-\(Self.probe(a))")
            }
        }
        .padding(.horizontal, Theme.pad).padding(.top, 10).padding(.bottom, 6)
        .background(Theme.bg.opacity(0.96).ignoresSafeArea(edges: .bottom))
    }

    static func probe(_ a: ModelPageLogic.Action) -> String {
        switch a {
        case .next: return "next"
        case .confirmFirst: return "none"
        case .slice: return "slice"
        case .cancelSlicing: return "cancel"
        case .sliceAgain: return "sliceAgain"
        case .print: return "print"
        case .coldBed: return "coldBed"
        }
    }
}

private struct BottomButtonStyle: ViewModifier {
    let grey: Bool
    func body(content: Content) -> some View {
        if grey { content.ppSecondary(tint: Theme.muted) } else { content.ppPrimary() }
    }
}

// MARK: - Choosing a printer and a filament

struct PrinterChoiceSheet: View {
    let printers: [Printer]
    let chosen: String?
    let onChoose: (String) -> Void

    var body: some View {
        NavigationStack {
            List(printers) { p in
                Button { onChoose(p.id) } label: {
                    HStack(spacing: 12) {
                        PrinterThumb(printer: p).frame(width: 40, height: 40)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(p.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            PrinterNowLine(printerId: p.id)
                        }
                        Spacer()
                        if p.id == chosen { LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.mark) }
                    }
                }
                .accessibilityIdentifier("modelPrinter-\(p.id)")
            }
            .navigationTitle("Which printer?")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}

/// Which loaded filament prints one colour of the model. Only what the printer reports is offered.
struct FilamentChoiceSheet: View {
    @ObservedObject var model: ModelPageModel
    let colourIndex: Int
    let onChoose: (String) -> Void

    var body: some View {
        NavigationStack {
            List(model.loaded) { l in
                Button { onChoose(l.slot) } label: {
                    HStack(spacing: 12) {
                        FilamentDot(hex: l.hex)
                        Text(l.label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Spacer()
                        if model.choices.indices.contains(colourIndex), model.choices[colourIndex].slot == l.slot {
                            LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.mark)
                        }
                    }
                }
                .accessibilityIdentifier("modelFilament-\(l.slot)")
            }
            .navigationTitle("Print \(ModelPageLogic.colourName(model.modelColours.indices.contains(colourIndex) ? model.modelColours[colourIndex] : nil)?.lowercased() ?? "it") with")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}


/// THE MODEL PAGE AS A SHEET, for the screens that used to open their own slice sheet (a CAD build, a fused model, a file
/// prepared from the Mac, a file's "Slicer settings", the adapt flow's "Slice it yourself"). Review: every Slice goes
/// through the one model page, so none skips the printer and colour confirmation. Each door's own context (the file, the
/// printer it was made for, what the adapt chose) is the page's starting state.
struct ModelPageSheet: View {
    let flow: SliceFlowModel
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    /// "Ask the chat" met unsaved work under this sheet: what would be asked about, while the question is up.
    @State private var asking: (subject: ChatSubject, question: LeaveQuestion)?
    /// Said instead when there is nothing to ask yet (design steps being built under this sheet).
    @State private var wait: String?
    @State private var id = UUID()

    var body: some View {
        NavigationStack {
            ModelPageView(model: ModelPageModel(
                request: ModelPageRequest(path: flow.modelPath, name: flow.modelName, printerId: flow.startPrinter),
                hubProvider: { [weak app] in app?.hub }, printersProvider: { [weak store] in store?.printers ?? [] },
                printersPublisher: nil, seed: flow.seed), inSheet: true)
                .toolbar {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button(role: .close) { dismiss() }.accessibilityLabel("Close").accessibilityIdentifier("modelPageClose")
                    }
                }
        }
        .environmentObject(app).environmentObject(store).environmentObject(app.queue)
        .onReceive(NotificationCenter.default.publisher(for: .askNeedsLeave)) { note in
            guard UnsavedWork.isTop(id), let subject = AskAbout.subject(from: note) else { return }
            if let question = UnsavedWork.question { asking = (subject, question) } else { wait = UnsavedWork.wait }
        }
        .onAppear { UnsavedWork.sheetOpened(id) }
        .onDisappear { UnsavedWork.sheetClosed(id) }
        .alert(wait ?? "", isPresented: Binding(get: { wait != nil }, set: { if !$0 { wait = nil } })) { Button("OK") {} }
        .confirmationDialog(asking?.question.title ?? "", isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                            titleVisibility: .visible, presenting: asking) { a in
            Button(a.question.leave, role: .destructive) {
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 600_000_000)        // the question closes first, as on the file page
                    AskAbout.post(a.subject, leaving: true)
                }
            }
            Button(a.question.stay, role: .cancel) {}
        } message: { a in Text(a.question.message) }
    }
}
