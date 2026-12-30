import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// LOGO FROM A PICTURE (docs/HUB-API-CONTRACT.md, "A multicolour logo"). An SVG, or a PNG of a few flat colours, becomes ONE PART
/// PER COLOUR on the Mac, each on the head whose loaded reel is nearest, so it slices as it is on a multi-head printer.
///
/// The hub's own route for an app with only the generic step form: make a design, store the picture with it
/// (`POST .../assets`), then replace its steps with the `logo` step. The logo's settings are then the vocabulary's fields, edited
/// in the ordinary step editor ("Change the logo's settings" opens the design workbench on it), and the colour -> head list is
/// `GET .../colours?printer=`. Nothing is printed or sent to a printer from here.
@MainActor
final class LogoFlowModel: ObservableObject {
    enum Stage: Equatable { case choosing, working(String), made, failed(String) }

    @Published private(set) var stage: Stage = .choosing
    @Published private(set) var picture: Data?
    @Published private(set) var pictureName: String?
    @Published var width: Double = 60
    @Published var name = "Logo"
    @Published var printerId: String?
    @Published private(set) var revision: CadRevision?
    @Published private(set) var colours: LogoColours?
    @Published private(set) var coloursProblem: String?
    @Published private(set) var applyingHeads = false

    let printers: [Printer]
    private let hub: () -> HubAPI?

    init(hub: @escaping () -> HubAPI?, printers: [Printer]) {
        self.hub = hub
        self.printers = printers
        // The printer whose reels decide the heads: the one with the most loaded colours (the Snapmaker U1 has four heads).
        printerId = printers.max { $0.materials.count < $1.materials.count }?.id
    }

    var isPNGOrJPEG: Bool { picture.map { UIImage(data: $0) != nil } ?? false }

    func choose(data: Data, name: String?) {
        picture = CadAssetPrep.acceptable(data)
        pictureName = name
        if let n = name, !n.isEmpty { self.name = (n as NSString).deletingPathExtension }
        stage = .choosing
    }

    /// Why "Make the logo" cannot be used yet, or nil.
    var cannotMakeReason: String? {
        if picture == nil { return "Choose a picture first: an SVG, or a PNG of a few flat colours." }
        if let p = picture, p.count > 1_048_576 { return "That picture is over 1 MB. Use a smaller picture, or an SVG." }
        return nil
    }

    /// The step the design becomes: the logo, with only the two things asked here; every other field keeps the hub's default
    /// and is changed in the step editor.
    static func logoStep(asset: String, width: Double) -> [String: CadValue] {
        ["id": .string("logo"), "op": .string("logo"), "asset": .string(asset), "width": .number(width)]
    }

    /// A design needs a first step to exist before a picture can be stored with it; this one is replaced straight away.
    static let placeholderPart: [String: Any] = ["schema": 1, "name": "Logo",
                                                 "ops": [["id": "start", "op": "box", "size": [10, 10, 2]]]]

    func make() async {
        guard cannotMakeReason == nil, let data = picture else { return }
        guard let h = hub() else { stage = .failed("Connect your Mac first."); return }
        let cleanName = name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "Logo" : name
        do {
            stage = .working("Making a design for it on your Mac…")
            var part = Self.placeholderPart
            part["name"] = cleanName
            let first = try await h.createCadDesign(part: part, intent: "A logo from a picture.")
            stage = .working("Sending the picture…")
            let asset = try await h.addCadAsset(design: first.design, data: data)
            stage = .working("Splitting it into one part per colour…")
            let rev = try await h.changeCadDesign(design: first.design, parent: nil,
                                                  change: .replace(ops: [Self.logoStep(asset: asset.asset, width: width)], name: cleanName),
                                                  intent: "A logo from a picture.")
            revision = rev
            stage = .made
            await loadColours()
        } catch {
            stage = .failed(CadWorkbenchModel.buildWords(error))
        }
    }

    /// The colour -> head list for the chosen printer (where each colour would go on its reels NOW).
    func loadColours() async {
        guard let h = hub(), let rev = revision else { return }
        coloursProblem = nil
        do { colours = try await h.logoColours(design: rev.design, revision: rev.revision, printerId: printerId) }
        catch HubError.notFound { coloursProblem = "Your Mac's hub can't list a logo's colours yet. Update the PrinterPilot hub on your Mac." }
        catch {
            if HubError.isCancellation(error) { return }
            coloursProblem = CadWorkbenchModel.words(error)
        }
    }

    /// "2,1,4": the head for each colour, in colour order, from where the hub says they go NOW.
    static func headsText(_ now: [LogoColour]) -> String? {
        let sorted = now.sorted { $0.colour < $1.colour }
        guard !sorted.isEmpty, sorted.allSatisfy({ $0.head != nil }) else { return nil }
        return sorted.compactMap { $0.head.map(String.init) }.joined(separator: ",")
    }

    /// The file was built for other reels than the printer has now: rebuild it with each colour on the head the hub chose now.
    /// A NEW version (the hub's `change_with`); the old one stays.
    func useHeadsNow() async {
        guard let h = hub(), let rev = revision, let now = colours?.now, let heads = Self.headsText(now) else { return }
        applyingHeads = true
        defer { applyingHeads = false }
        do {
            revision = try await h.changeCadDesign(design: rev.design, parent: nil, change: .set(values: ["logo.heads": .string(heads)]),
                                                   intent: "Each colour on the nearest loaded reel.")
            await loadColours()
        } catch {
            coloursProblem = CadWorkbenchModel.words(error)
        }
    }

    /// After the step editor saved a new version.
    func adopt(_ rev: CadRevision) {
        revision = rev
        Task { await loadColours() }
    }
}

struct LogoFromPictureSheet: View {
    @StateObject private var flow: LogoFlowModel
    let hub: () -> HubAPI?
    @Environment(\.dismiss) private var dismiss
    @State private var photo: PhotosPickerItem?
    @State private var importing = false
    @State private var editing = false
    @State private var pickProblem: String?

    /// `flow` lets a test open the sheet on a logo already made; the app always starts it fresh.
    init(hub: @escaping () -> HubAPI?, printers: [Printer], flow: LogoFlowModel? = nil) {
        self.hub = hub
        _flow = StateObject(wrappedValue: flow ?? LogoFlowModel(hub: hub, printers: printers))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if flow.stage == .made, let rev = flow.revision { madeView(rev) } else { chooseView }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Logo from a picture")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") } }
        }
        .onChange(of: photo) { _, item in
            guard let item else { return }
            Task {
                if let d = try? await item.loadTransferable(type: Data.self) { flow.choose(data: d, name: nil); pickProblem = nil }
                else { pickProblem = "That picture could not be read." }
                photo = nil
            }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.svg, .png, .jpeg]) { result in
            switch result {
            case .success(let url):
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                if let d = try? Data(contentsOf: url) { flow.choose(data: d, name: url.lastPathComponent); pickProblem = nil }
                else { pickProblem = "That file could not be read." }
            case .failure(let e): pickProblem = e.localizedDescription
            }
        }
        .sheet(isPresented: $editing) {
            if let rev = flow.revision {
                CadWorkbenchView(hub: hub, opening: rev) { new in flow.adopt(new) }
            }
        }
        .interactiveDismissDisabled({ if case .working = flow.stage { return true }; return false }())
        // UI TESTS ONLY: the real Photos and Files pickers are system screens a test cannot drive. Under `--uitesting`, a picture named
        // by PP_TEST_LOGO_PICTURE starts chosen, as if picked. Neither picker is changed.
        .task {
            guard flow.picture == nil, ProcessInfo.processInfo.arguments.contains("--uitesting"),
                  let path = ProcessInfo.processInfo.environment["PP_TEST_LOGO_PICTURE"], !path.isEmpty,
                  let d = try? Data(contentsOf: URL(fileURLWithPath: path)) else { return }
            flow.choose(data: d, name: URL(fileURLWithPath: path).lastPathComponent)
        }
    }

    // MARK: Choosing

    @ViewBuilder private var chooseView: some View {
        Text("An SVG, or a PNG of a few flat colours. Your Mac makes one part per colour and puts each on the head with the nearest loaded reel, so it prints in colour as it is.")
            .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                if let data = flow.picture {
                    HStack(spacing: 12) {
                        if let img = UIImage(data: data) {
                            Image(uiImage: img).resizable().scaledToFit().frame(width: 72, height: 72)
                                .background(RoundedRectangle(cornerRadius: 10).fill(Theme.chartSurface))
                                .opensFullScreen(image: img, title: flow.pictureName)
                        } else {
                            LineIcon(name: .layers, size: 28, stroke: 2, color: Theme.mark).frame(width: 72, height: 72)
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            Text(flow.pictureName ?? "Picture chosen").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Text("\(max(1, data.count / 1024)) KB")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    .accessibilityIdentifier("logoPictureChosen")
                }
                PhotosPicker(selection: $photo, matching: .images) {
                    Label(flow.picture == nil ? "Choose from Photos" : "Choose a different picture", systemImage: "photo")
                }
                .ppSecondary()
                .accessibilityIdentifier("logoFromPhotos")
                Button { importing = true } label: { Label("Choose from Files (SVG or PNG)", systemImage: "folder") }
                    .ppSecondary()
                    .accessibilityIdentifier("logoFromFiles")
                if let p = pickProblem { Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger) }
            }
        }
        SectionLabel("Size and printer")
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                TextField("Name", text: $flow.name).font(.ppBody)
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .background(Capsule().fill(Theme.chartSurface))
                    .accessibilityIdentifier("logoName")
                Text("Width: \(Int(flow.width)) mm").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                Slider(value: $flow.width, in: 10...300, step: 1).tint(Theme.mark).accessibilityIdentifier("logoWidth")
                if !flow.printers.isEmpty {
                    Picker("Printer for the colours", selection: $flow.printerId) {
                        ForEach(flow.printers) { p in Text(p.name).tag(Optional(p.id)) }
                    }
                    .font(.ppBody)
                    .accessibilityIdentifier("logoPrinter")
                    Text("Its loaded reels decide which head prints each colour. Nothing is sent to it.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        switch flow.stage {
        case .working(let words):
            HStack(spacing: 10) { ProgressView().tint(Theme.mark); Text(words).font(.ppBody).foregroundStyle(Theme.muted) }
                .accessibilityIdentifier("logoWorking")
        case .failed(let why):
            Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("logoFailed")
        default: EmptyView()
        }
        Button("Make the logo") { Task { await flow.make() } }
            .ppPrimary()
            .disabled(flow.cannotMakeReason != nil || { if case .working = flow.stage { return true }; return false }())
            .accessibilityIdentifier("logoMake")
            .uiProbe("logoMake")
        if let why = flow.cannotMakeReason {
            Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: Made

    @ViewBuilder private func madeView(_ rev: CadRevision) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(rev.name).font(.ppHeadline).foregroundStyle(Theme.text)
                if let d = rev.dimensionsMm, d.count == 3 {
                    Text(String(format: "%.0f × %.0f × %.1f mm", d[0], d[1], d[2])).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                if let s = rev.summary { Text(s).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
                ForEach(Array(rev.notes.enumerated()), id: \.offset) { _, n in
                    Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityIdentifier("logoMade")
        LogoColoursCard(colours: flow.colours, problem: flow.coloursProblem,
                        printerName: flow.printers.first { $0.id == flow.printerId }?.name,
                        applying: flow.applyingHeads, onUseNow: { Task { await flow.useHeadsNow() } })
        Button("Change the logo's settings") { editing = true }
            .ppSecondary()
            .accessibilityIdentifier("logoEditSteps")
        Text("Backing, colour depth, raised or flush, how many colours and which head prints each. Saved as a new version.")
            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        Button("Done") { dismiss() }.ppPrimary().accessibilityIdentifier("logoDone")
        Text("It is saved with your designs on your Mac.")
            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
    }
}

/// Each colour of the logo, the head that prints it, and the reel on that head. The hub's sentence for each, as it came.
struct LogoColoursCard: View {
    let colours: LogoColours?
    let problem: String?
    let printerName: String?
    var applying = false
    var onUseNow: (() -> Void)? = nil

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text(printerName.map { "COLOURS AND HEADS ON \($0.uppercased())" } ?? "COLOURS AND HEADS")
                    .font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                if let problem {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                } else if let c = colours {
                    ForEach(c.shown) { col in
                        HStack(alignment: .top, spacing: 10) {
                            ColourSwatch(hex: col.hex, size: 24)
                            VStack(alignment: .leading, spacing: 2) {
                                HStack(spacing: 6) {
                                    Text(col.head.map { "Head \($0)" } ?? "No head").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    if let reel = col.reelHex { ColourSwatch(hex: reel, size: 14) }
                                    if col.role == "backing" { Pill(text: "Backing") }
                                }
                                Text(col.words).font(.ppCaption).foregroundStyle(col.far ? Theme.danger : Theme.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("logoColour-\(col.colour)")
                    }
                    if c.differs, onUseNow != nil {
                        Text("The file was made for the reels as they were. Rebuild it so each colour goes on the nearest reel loaded now?")
                            .font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        Button(applying ? "Rebuilding…" : "Use the reels loaded now") { onUseNow?() }
                            .ppSecondary().disabled(applying)
                            .accessibilityIdentifier("logoUseHeadsNow")
                    }
                    if let n = c.nowNote { Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
                    ForEach(Array(c.notes.enumerated()), id: \.offset) { _, n in
                        Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                } else {
                    HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text("Reading the colours…").font(.ppCaption).foregroundStyle(Theme.muted) }
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("logoColours")
        .uiProbe("logoColours")
    }
}
