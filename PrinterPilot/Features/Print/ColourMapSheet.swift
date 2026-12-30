import SwiftUI

/// "Which head prints which colour." Shown before a multi-colour file starts, pre-filled with the hub's suggestion.
/// It NEVER starts anything by itself: the customer presses "Start printing". Every word about how near a colour is
/// comes from the hub (`phrase`); the app does no colour comparison of its own.
struct ColourMapSheet: View {
    let fileName: String
    /// The picture of the file about to print, asked of the hub. Passed by the caller, which knows the printer.
    let picture: PictureRequest
    /// Runs the start with the chosen mapping. Returns nil when it went through, or a plain-English problem to show
    /// here. The sheet closes only on nil.
    let onConfirm: (_ mapping: [Int], _ tools: [Int]) async -> String?
    /// TRAY MODE (a multi-tool Bambu): runs the start with the chosen trays (filament number -> tray slot) and whether
    /// the customer agreed to a colour that differs. Returns nil when it went through, or the hub's refusal.
    let onTrayConfirm: ((_ trays: [String: Int], _ allowColourMismatch: Bool) async -> ColourMapTrayRefusal?)?
    /// The start sheet's facts (printer, time, weight, bed, on the printer, missing colours), when opened from Print.
    var facts: PrintStartFacts? = nil
    /// Why it cannot start right now (the printer is busy); the sheet is then for looking, with Start off.
    var blocked: String? = nil
    /// The hub's steps for starting it on the printer's own screen, when PrinterPilot cannot start it (no Start then).
    var startOnPrinter: String? = nil
    /// The same in two parts (hub), when the hub sends them: the steps, and how to let PrinterPilot start it.
    var startOnPrinterSteps: String? = nil
    var startFromApp: String? = nil

    @Environment(\.dismiss) private var dismiss
    @StateObject private var model: ColourMapModel
    @State private var open: Int?
    @State private var working = false
    @State private var problem: String?
    /// The last tray refusal was only a colour mismatch, so "use this colour anyway" is offered beside it.
    @State private var refusedForColour = false
    /// The explicit "these colours differ" confirm, with its question.
    @State private var colourQuestion: String?

    init(tools: FileTools, fileName: String? = nil, picture: PictureRequest,
         onConfirm: @escaping (_ mapping: [Int], _ tools: [Int]) async -> String?) {
        _model = StateObject(wrappedValue: ColourMapModel(tools: tools))
        self.fileName = fileName ?? tools.file
        self.picture = picture
        self.onConfirm = onConfirm
        self.onTrayConfirm = nil
    }

    /// Tray mode: `tools` is the hub's `bambu_trays` answer, `trays` the `/trays` read (labels only; may be empty).
    /// `openRow` opens one row's picker at once (the hosted layout test uses it; the app passes nil).
    init(trayTools tools: FileTools, trays: [LoadedTray], fileName: String? = nil, picture: PictureRequest,
         openRow: Int? = nil, facts: PrintStartFacts? = nil, blocked: String? = nil, startOnPrinter: String? = nil,
         startOnPrinterSteps: String? = nil, startFromApp: String? = nil,
         onTrayConfirm: @escaping (_ trays: [String: Int], _ allowColourMismatch: Bool) async -> ColourMapTrayRefusal?) {
        _model = StateObject(wrappedValue: ColourMapModel(tools: tools, trays: trays))
        _open = State(initialValue: openRow)
        self.fileName = fileName ?? tools.file
        self.picture = picture
        self.onConfirm = { _, _ in nil }
        self.onTrayConfirm = onTrayConfirm
        self.facts = facts
        self.blocked = blocked
        self.startOnPrinter = startOnPrinter
        self.startOnPrinterSteps = startOnPrinterSteps
        self.startFromApp = startFromApp
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(alignment: .top, spacing: 12) {
                        FilePicture(request: picture, width: facts == nil ? 64 : 88, corner: 12)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(fileName).font(.ppHeadline).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("colourMapFile")
                            if facts != nil {
                                Text("Ready to print").font(.ppCaptionSemi).foregroundStyle(Theme.success)
                            } else {
                                Text(model.isTrayMode ? "Which tray prints which colour" : "Which head prints which colour")
                                    .font(.ppBody).foregroundStyle(Theme.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .accessibilityAddTraits(.isHeader)
                            }
                        }
                    }
                    // "isn't sure what's loaded" is said ONCE: when the rows are proposals, the note above them says it,
                    // so the facts block does not.
                    if let facts { PrintStartFactsView(facts: facts, showMissing: !model.isProposal) }
                    // THE ACTION FIRST: where PrinterPilot cannot start it, what to tap on the printer, above the colours.
                    if let startOnPrinter {
                        StartOnPrinterCallout(text: startOnPrinter, steps: startOnPrinterSteps, fromApp: startFromApp)
                    }
                    if model.isTrayMode, !model.rows.isEmpty, !model.tools.heads.isEmpty {
                        LoadedReelsStrip(model: model, printerName: facts?.printerName)
                    }
                    if facts != nil, !model.rows.isEmpty {
                        Text(model.isTrayMode
                             ? (startOnPrinter != nil ? "Which reel to pick for each colour on the printer. Tap a colour to change it."
                                                      : "Which reel prints each colour. Tap a colour to change it.")
                             : "Which head prints each colour")
                            .font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityAddTraits(.isHeader)
                            .padding(.top, 4)
                    }
                    if model.isProposal {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Image(systemName: "questionmark.circle").foregroundStyle(Theme.external).accessibilityHidden(true)
                            Text(ColourMapModel.proposalWords).font(.ppCaption).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("colourMapProposal")
                    }
                    // The hub cannot list the colours (a file PrinterPilot did not slice for this printer): its sentence,
                    // and no Start, because there is no choice this screen could send.
                    if model.rows.isEmpty, let note = model.tools.note, !note.isEmpty {
                        Text(note).font(.ppBody).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("colourMapNote")
                            .uiProbe("colourMapNote")
                    }
                    if model.sharesAHead {
                        Text("This file uses more colours than the printer has heads, so two colours will print from the same head.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("colourMapShared")
                    }
                    ForEach(Array(model.rows.enumerated()), id: \.element.tool) { index, tool in
                        row(tool, at: index)
                    }
                    if let problem {
                        Text(problem).font(.ppCaption).foregroundStyle(Theme.danger)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("colourMapProblem")
                            .uiProbe("colourMapProblem")
                        if refusedForColour {
                            // The hub refused ONLY because a colour differs: the customer may overrule that, and only that.
                            Button("Use this colour anyway") { Task { await startTrays(allowColourMismatch: true) } }
                                .ppSecondary()
                                .disabled(working)
                                .accessibilityIdentifier("colourMapUseAnyway")
                                .uiProbe("colourMapUseAnyway")
                        }
                    }
                    if startOnPrinter == nil, let blocked {
                        Text("Can't start yet: \(blocked)").font(.ppCaption).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("colourMapBlocked")
                    }
                    if !(model.isTrayMode && model.rows.isEmpty) && startOnPrinter == nil {
                        Button(working ? "Starting" : "Start printing") { Task { await start() } }
                            .ppPrimary()
                            .disabled(!model.canStart || working || blocked != nil || facts?.coldBed == true)
                            .accessibilityIdentifier("colourMapStart")
                            .uiProbe("colourMapStart")
                        if !model.canStart {
                            Text(model.isTrayMode ? "Pick a tray for every colour to start." : "Pick a head for every colour to start.")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Colours")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .alert("These colours don't match", isPresented: Binding(get: { colourQuestion != nil },
                                                                    set: { if !$0 { colourQuestion = nil } })) {
                Button("Use these colours") { Task { await startTrays(allowColourMismatch: true) } }
                Button("Cancel", role: .cancel) { }
            } message: {
                Text(colourQuestion ?? "")
            }
        }
    }

    private func start() async {
        if model.isTrayMode {
            // A colour that differs is asked about FIRST, by name; only a yes sends `allow_colour_mismatch`.
            if let q = model.colourMismatchQuestion { colourQuestion = q; return }
            await startTrays(allowColourMismatch: false)
            return
        }
        guard let mapping = model.mapping, !working else { return }
        working = true
        problem = nil
        let result = await onConfirm(mapping, model.toolIndices)
        working = false
        if let result { problem = result } else { dismiss() }
    }

    private func startTrays(allowColourMismatch: Bool) async {
        guard let trays = model.trayChoice, let onTrayConfirm, !working else { return }
        working = true
        problem = nil
        refusedForColour = false
        let refusal = await onTrayConfirm(trays, allowColourMismatch)
        working = false
        if let refusal {
            // The hub's own words, and the sheet stays open so the customer can change a tray or overrule a colour.
            problem = refusal.message
            refusedForColour = refusal.colourMismatch && !allowColourMismatch
        } else {
            dismiss()
        }
    }

    // MARK: Rows

    private func row(_ tool: FileTools.Tool, at index: Int) -> some View {
        let chosen = model.chosenHead(for: tool.tool)
        return Card(padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                Button { open = open == tool.tool ? nil : tool.tool } label: {
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 4) {
                            // Counted by POSITION, not tool number: the measured twelve-colour file uses tools
                            // 1, 4 and 8, and "Colour 9 needs" beside two other rows means nothing. The hub's
                            // approval card counts them the same way.
                            Text("\(model.colourLabel(forRow: index)) needs")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                            HStack(spacing: 8) {
                                swatch(tool.needsColourHex)
                                VStack(alignment: .leading, spacing: 0) {
                                    // IN WORDS ("Light blue"), not "#8BD5EE". The hex only when the hub has no name.
                                    Text((tool.needsColourName ?? tool.needsColourHex ?? "").firstCapital)
                                        .font(.ppBodyMedium).foregroundStyle(Theme.text)
                                        .lineLimit(1).minimumScaleFactor(0.8)
                                    let detail = [tool.needsType, tool.grams.map { "\(Int($0.rounded())) g" }].compactMap { $0 }
                                    if !detail.isEmpty {
                                        Text(detail.joined(separator: " · ")).font(.ppCaption).foregroundStyle(Theme.muted)
                                    }
                                }
                            }
                        }
                        Spacer(minLength: 8)
                        VStack(alignment: .trailing, spacing: 4) {
                            Text("Prints from").font(.ppCaption).foregroundStyle(Theme.muted)
                            chosenLabel(tool, chosen)
                        }
                        Image(systemName: open == tool.tool ? "chevron.up" : "chevron.down")
                            .font(.footnote).foregroundStyle(Theme.muted)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("colourRow-\(tool.tool)")
                .uiProbe("colourRow-\(tool.tool)")
                if let chosen { verdict(tool, head: chosen) }
                if open == tool.tool { picker(tool) }
            }
        }
    }

    @ViewBuilder private func chosenLabel(_ tool: FileTools.Tool, _ chosen: Int?) -> some View {
        if model.isTrayMode {
            if let chosen {
                let info = model.headInfo(chosen)
                HStack(spacing: 8) {
                    swatch(info?.colourHex)
                    VStack(alignment: .trailing, spacing: 0) {
                        Text(LoadedReelsStrip.shortLabel(model.trayLabel(chosen))).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
                        // A PROPOSAL FROM A TYPED-IN COLOUR is marked, never shown as a confident choice.
                        if info?.colourConfirmed == false {
                            Text("Unconfirmed").font(.ppCaptionSemi).foregroundStyle(Theme.external)
                                .accessibilityIdentifier("colourUnconfirmed-\(tool.tool)")
                        } else if let t = model.trayTool(chosen) {
                            Text(t).font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                }
            } else {
                Text("Choose a tray").font(.ppBodyMedium).foregroundStyle(Theme.danger)
            }
        } else if let chosen {
            if model.isEmpty(head: chosen, for: tool) {
                headLine(chosen, swatchHex: nil, empty: true, detail: "Empty")
            } else {
                let info = model.headInfo(chosen)
                headLine(chosen, swatchHex: info?.colourHex, empty: false, detail: info?.name ?? info?.type)
            }
        } else {
            Text("Choose a head").font(.ppBodyMedium).foregroundStyle(Theme.danger)
        }
    }

    private func headLine(_ head: Int, swatchHex: String?, empty: Bool, detail: String?) -> some View {
        HStack(spacing: 8) {
            swatch(swatchHex, empty: empty)
            VStack(alignment: .trailing, spacing: 0) {
                Text(ColourMapModel.headLabel(head)).font(.ppBodyMedium).foregroundStyle(Theme.text)
                if let detail { Text(detail).font(.ppCaption).foregroundStyle(empty ? Theme.danger : Theme.muted) }
            }
        }
    }

    /// The hub's words about how near the chosen head is, plus its warning for an empty head or another material.
    @ViewBuilder private func verdict(_ tool: FileTools.Tool, head: Int) -> some View {
        let option = tool.heads.first { $0.head == head }
        VStack(alignment: .leading, spacing: 2) {
            matchLine(model.match(head: head, for: tool))
            if let why = model.unavailableReason(head: head, for: tool) {
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
            }
            // Why this head was suggested when it is not a colour match (his own Make answer, a colour he told us, or
            // the file's order on a printer that cannot say what is loaded). Only while the suggestion is still chosen.
            if head == tool.suggestedHead, let why = tool.suggestionNote, !why.isEmpty {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("colourSuggestionWhy-\(tool.tool)")
            }
            if model.isEmpty(head: head, for: tool) {
                Text(option?.note ?? "This head is empty. Load a reel, or pick another head.")
                    .font(.ppCaption).foregroundStyle(Theme.danger)
            } else if option?.materialDiffers == true, let note = option?.note {
                Text(note).font(.ppCaption).foregroundStyle(Theme.external)
            }
        }
        .accessibilityIdentifier("colourVerdict-\(tool.tool)")
    }

    @ViewBuilder private func matchLine(_ match: ColourMatch?) -> some View {
        if let match, !match.phrase.isEmpty {
            switch match.tone {
            case .good:
                Label(match.phrase, systemImage: "checkmark.circle.fill").font(.ppCaption).foregroundStyle(Theme.success)
            case .neutral:
                Text(match.phrase).font(.ppCaption).foregroundStyle(Theme.muted)
            case .caution:
                Text(match.phrase).font(.ppCaption).foregroundStyle(Theme.external)
            }
        } else {
            Text(ColourMatch.cannotCompare).font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    // MARK: Picker

    @ViewBuilder private func picker(_ tool: FileTools.Tool) -> some View {
        if model.isTrayMode { trayPicker(tool) } else { headPicker(tool) }
    }

    /// One option per loaded tray. A tray the hub would refuse for this colour (another material, another PrintTool, an
    /// AMS it cannot address) is SHOWN with the reason and cannot be picked: hiding it would leave the customer wondering
    /// where his reel went.
    private func trayPicker(_ tool: FileTools.Tool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(model.headNumbers(for: tool), id: \.self) { slot in
                let info = model.headInfo(slot)
                let why = model.unavailableReason(head: slot, for: tool)
                Button {
                    model.select(head: slot, for: tool.tool)
                    open = nil
                } label: {
                    HStack(alignment: .top, spacing: 10) {
                        swatch(info?.colourHex)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(model.trayLabel(slot)).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            let what = [info?.name ?? info?.type, model.trayTool(slot), model.trayRemaining(slot)]
                                .compactMap { $0 }.joined(separator: " · ")
                            if !what.isEmpty {
                                Text(what).font(.ppCaption).foregroundStyle(Theme.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if let why {
                                Text(why).font(.ppCaption).foregroundStyle(Theme.danger)
                                    .fixedSize(horizontal: false, vertical: true)
                            } else {
                                matchLine(model.match(head: slot, for: tool))
                            }
                        }
                        Spacer(minLength: 0)
                        if model.chosenHead(for: tool.tool) == slot {
                            Image(systemName: "checkmark").foregroundStyle(Theme.markStrong)
                        }
                    }
                    .padding(.vertical, 8)
                    .opacity(why == nil ? 1 : 0.6)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(why != nil)
                .accessibilityIdentifier("colourHead-\(tool.tool)-\(slot)")
                .uiProbe("colourHead-\(tool.tool)-\(slot)")
                Divider()
            }
        }
    }

    private func headPicker(_ tool: FileTools.Tool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(model.headNumbers(for: tool), id: \.self) { head in
                let option = tool.heads.first { $0.head == head }
                let info = model.headInfo(head)
                let empty = model.isEmpty(head: head, for: tool)
                Button {
                    model.select(head: head, for: tool.tool)
                    open = nil
                } label: {
                    HStack(alignment: .top, spacing: 10) {
                        swatch(empty ? nil : info?.colourHex, empty: empty)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(ColourMapModel.headLabel(head)).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            if empty {
                                Text("Empty").font(.ppCaption).foregroundStyle(Theme.danger)
                            } else if let n = info?.name ?? info?.type {
                                Text(n).font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            matchLine(model.match(head: head, for: tool))
                            if let note = option?.note, empty || option?.materialDiffers == true {
                                Text(note).font(.ppCaption).foregroundStyle(empty ? Theme.danger : Theme.external)
                            }
                        }
                        Spacer(minLength: 0)
                        if model.chosenHead(for: tool.tool) == head {
                            Image(systemName: "checkmark").foregroundStyle(Theme.markStrong)
                        }
                    }
                    .padding(.vertical, 8)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("colourHead-\(tool.tool)-\(head)")
                Divider()
            }
        }
    }

    /// A colour chip. An empty head, or one with no colour, is drawn as a dashed outline so it cannot pass for a
    /// loaded reel.
    private func swatch(_ hex: String?, empty: Bool = false) -> some View {
        Group {
            if let hex, !empty {
                Circle().fill(Color(hex: hex)).overlay(Circle().stroke(Theme.border, lineWidth: 1))
            } else {
                Circle().strokeBorder(Theme.muted, style: StrokeStyle(lineWidth: 1.5, dash: [3, 3]))
            }
        }
        .frame(width: 24, height: 24)
        .accessibilityHidden(true)
    }
}

/// WHAT IS LOADED WHERE: every reel the printer reports, in slot order, with its colour. A reel whose colour is a typed-in label
/// (no tag) carries a "?".
struct LoadedReelsStrip: View {
    @ObservedObject var model: ColourMapModel
    var printerName: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(printerName.map { "Loaded on the \($0)" } ?? "Loaded now").font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                .accessibilityAddTraits(.isHeader)
            FlowLayout(spacing: 6) {
                ForEach(model.tools.heads.sorted { $0.head < $1.head }, id: \.head) { h in
                    HStack(spacing: 5) {
                        ZStack {
                            ColourDot(hex: h.colourHex, size: 16)
                            if h.colourConfirmed == false {
                                Image(systemName: "questionmark").font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(LoadedDot.ink(on: h.colourHex))
                            }
                        }
                        Text(Self.shortLabel(model.trayLabel(h.head))).font(.ppCaption).foregroundStyle(Theme.text)
                            .lineLimit(1).fixedSize()
                    }
                    .padding(.horizontal, 8).padding(.vertical, 5)
                    .background(Capsule().fill(Theme.surface))
                    .overlay(Capsule().stroke(Theme.border, lineWidth: 1))
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel("\(model.trayLabel(h.head)): \(h.name ?? h.type ?? "a reel")\(h.colourConfirmed == false ? ", unconfirmed" : "")")
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("colourMapLoaded")
    }

    /// "AMS 1, slot 5" -> "Slot 5" when there is one AMS (the chip has no room for both); any other label as it is.
    static func shortLabel(_ label: String) -> String {
        if label.hasPrefix("AMS 1, slot ") { return "Slot " + label.dropFirst("AMS 1, slot ".count) }
        return label
    }
}
