import SwiftUI

/// The adapt flow's screens, in one place, driven by `AdaptFlowModel.phase`. Used under the arrival sheet's
/// "Added" line and in the sheet Make opens for a Library model.
struct AdaptFlowView: View {
    @ObservedObject var model: AdaptFlowModel
    /// "Leave it alone": the caller closes whatever is showing this.
    var onLeave: () -> Void
    /// Open the slicer settings on the PREPARED file. Nil where the host cannot present them; the button is then absent.
    var onSettings: ((AdaptResult) -> Void)?
    /// Add the SLICED file (the hub job id) to the print queue; answers why it was not added, or nil when it was. Nil where the
    /// host has no queue; the button is then absent.
    var onQueue: ((AdaptResult, String) async -> String?)?

    init(model: AdaptFlowModel, onLeave: @escaping () -> Void,
         onSettings: ((AdaptResult) -> Void)? = nil, onQueue: ((AdaptResult, String) async -> String?)? = nil) {
        self.model = model; self.onLeave = onLeave; self.onSettings = onSettings; self.onQueue = onQueue
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            switch model.phase {
            case .loading:
                HStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text("Checking what this was prepared for...").font(.ppBody).foregroundStyle(Theme.muted)
                }
                .accessibilityIdentifier("adaptLoading")
            case .offer: AdaptOfferView(model: model, onLeave: onLeave)
            case .unavailable:
                Text("This hub can't adapt models for your printers yet, so there is nothing to offer here. Your model is saved.")
                    .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("adaptUnavailable")
            case .working(let w): AdaptProgressView(working: w)
            case .plan(let r): AdaptPlanCard(model: model, result: r, onSettings: onSettings, onQueue: onQueue)
            case .refused(let r): AdaptRefusalView(model: model, result: r)
            case .failed(let message): AdaptFailureView(model: model, message: message)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .task { await model.start() }
        .holdsUnsavedWork(model.holdsUnsavedWork, question: Self.leaveQuestion)
    }

    /// Asked when "Ask the chat" is pressed on a page opened from here. Without a question the page stayed up over Chat, so
    /// the button looked as if it had done nothing.
    static let leaveQuestion = LeaveQuestion.general
}

// MARK: - 1. The offer

struct AdaptOfferView: View {
    @ObservedObject var model: AdaptFlowModel
    var onLeave: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(model.inspection?.sentence ?? "I couldn't read what this was prepared for.")
                        .font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("adaptSentence")
                    // An STL has no origin. Say there is nothing to read, never imply one was read.
                    if model.inspection?.hasNoOrigin == true, let why = model.inspection?.whyNoOrigin,
                       model.inspection?.sentence?.contains(why) != true {
                        Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("adaptNoOrigin")
                    }
                }
            }
            if let choice = model.colourChoice {
                colourQuestion(choice)
            } else {
                ForEach(model.offerRows) { row in
                    printerRow(row)
                }
            }
            Button("Leave it alone") { onLeave() }
                .ppSecondary()
                .accessibilityIdentifier("adaptLeaveButton")
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptOffer")
    }

    /// Step two, only for a printer with fewer colours than the file uses. Three real answers, never a default: merge
    /// to the colours it has, sort them out by hand, or one colour. A painted model is merged too.
    @ViewBuilder private func colourQuestion(_ c: AdaptFlowModel.ColourChoice) -> some View {
        if let map = model.handMap {
            handSorter(c, map)
        } else if c.isSuggestion {
            suggestionCard(c)
        } else {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(c.printerName).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(c.sentence).font(.ppBody).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("adaptColourSentence")
                    if let note = c.stateNote {
                        Text(note).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("adaptColourStateNote")
                    }
                    if let painted = c.paintedNote {
                        Text(painted).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("adaptColourPaintedNote")
                    }
                    if c.canMerge {
                        Button("Merge the closest colours") { Task { await model.openMerged() } }
                            .ppPrimary()
                            .accessibilityIdentifier("adaptMergeButton")
                        Text(c.mergeSentence ?? "Each colour goes to the nearest one your \(c.printerName) has loaded.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("adaptMergeSentence")
                    }
                    if c.canSortByHand {
                        Button("Sort the colours out myself") { model.beginSortingByHand() }
                            .ppSecondary()
                            .accessibilityIdentifier("adaptSortByHandButton")
                    }
                    let oneColour = Button("Open it in one colour") { Task { await model.openInOneColour() } }
                        .accessibilityIdentifier("adaptOneColourButton")
                    if c.canMerge { oneColour.ppSecondary() } else { oneColour.ppPrimary() }
                    Button("Choose a different printer") { model.backToOffer() }
                        .ppSecondary()
                        .accessibilityIdentifier("adaptColourBackButton")
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("adaptColourChoice")
        }
    }

    /// THE COLOUR QUESTION WHEN THE PRINTER HAS ENOUGH COLOURS. A suggestion, labelled as one, with the reason for every colour,
    /// and the choice of taking it or doing it himself. When the printer cannot say what is loaded, the card says that first and
    /// the "match" is shown as the file's order, never as a match.
    private func suggestionCard(_ c: AdaptFlowModel.ColourChoice) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Which colour goes on which spool?").font(.ppHeadline).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("adaptMappingTitle")
                if let basis = c.basisSentence {
                    Text(basis).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("adaptMappingBasis")
                }
                Text(c.fileOrder ? "MY SUGGESTION (the file's own order)" : "MY SUGGESTION")
                    .font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                ForEach(c.sources, id: \.slot) { src in
                    let t = c.targets.first { $0.slot == c.suggested[String(src.slot)] }
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 10) {
                            Circle().fill(Color(hex: src.colour ?? Theme.unknownFilamentHex)).frame(width: 22, height: 22)
                                .overlay(Circle().stroke(Theme.muted.opacity(0.4), lineWidth: 1))
                            Text("Colour \(src.slot)").font(.ppBody).foregroundStyle(Theme.text)
                            Image(systemName: "arrow.right").font(.ppCaption).foregroundStyle(Theme.muted).accessibilityHidden(true)
                            Self.targetSwatch(t)
                            Text(t.map { Self.targetName($0, word: c.slotWord) } ?? "Nothing").font(.ppBody).foregroundStyle(Theme.text)
                            Spacer(minLength: 0)
                        }
                        if let why = c.reasons[String(src.slot)] {
                            Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("adaptMappingRow-\(src.slot)")
                }
                Button("Use my suggestion") { Task { await model.useSuggestedColours() } }
                    .ppPrimary()
                    .accessibilityIdentifier("adaptUseSuggestionButton")
                Button("I'll choose them myself") { model.beginSortingByHand() }
                    .ppSecondary()
                    .accessibilityIdentifier("adaptSortByHandButton")
                Button("Choose a different printer") { model.backToOffer() }
                    .ppSecondary()
                    .accessibilityIdentifier("adaptColourBackButton")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptColourChoice")
    }

    /// A tool whose colour the printer cannot say is drawn hollow, never as the white it reports.
    @ViewBuilder static func targetSwatch(_ t: AdaptTargetColour?) -> some View {
        if let t, !t.isUnknown, let c = t.colour {
            Circle().fill(Color(hex: c)).frame(width: 18, height: 18)
                .overlay(Circle().stroke(Theme.muted.opacity(0.4), lineWidth: 1))
        } else {
            Circle().strokeBorder(Theme.muted, style: StrokeStyle(lineWidth: 1.5, dash: [3, 2])).frame(width: 18, height: 18)
                .overlay(Text("?").font(.ppMicro).foregroundStyle(Theme.muted))
        }
    }

    /// Each of the file's colours with a menu of the colours the printer has. Starts as the nearest-colour merge.
    private func handSorter(_ c: AdaptFlowModel.ColourChoice, _ map: [Int: Int]) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Which of your \(c.printerName)'s colours should each one use?")
                    .font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                ForEach(c.sources, id: \.slot) { src in
                    HStack(spacing: 10) {
                        Circle().fill(Color(hex: src.colour ?? Theme.unknownFilamentHex)).frame(width: 22, height: 22)
                            .overlay(Circle().stroke(Theme.muted.opacity(0.4), lineWidth: 1))
                        Text("Colour \(src.slot)").font(.ppBody).foregroundStyle(Theme.text)
                        Spacer(minLength: 8)
                        Menu {
                            ForEach(c.targets, id: \.slot) { t in
                                Button { model.setHand(colour: src.slot, to: t.slot) } label: {
                                    Text(Self.targetName(t, word: c.slotWord))
                                }
                            }
                        } label: {
                            HStack(spacing: 6) {
                                let t = c.targets.first { $0.slot == map[src.slot] }
                                Self.targetSwatch(t)
                                Text(t.map { Self.targetName($0, word: c.slotWord) } ?? "Choose").font(.ppBody)
                            }
                        }
                        .accessibilityIdentifier("adaptHandMenu-\(src.slot)")
                    }
                    .accessibilityElement(children: .contain)
                }
                Text("Whatever you choose here I will remember for the tools the printer can't describe, so you aren't asked from nothing next time.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                Button("Open with these colours") { Task { await model.openWithHandMap() } }
                    .ppPrimary()
                    .accessibilityIdentifier("adaptHandOpenButton")
                Button("Back") { model.leaveSortingByHand() }
                    .ppSecondary()
                    .accessibilityIdentifier("adaptHandBackButton")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptHandSorter")
    }

    /// "Head 2, White PLA" on a U1, "Tray 2, ..." on a Bambu: the printer's own word for the slot, 1-based, the same word
    /// the hub uses in its reasons on this screen (real-maker check: never "Tool N").
    static func targetName(_ t: AdaptTargetColour, word: String) -> String {
        if t.isUnknown { return "\(word) \(t.slot + 1), colour not known" }
        return "\(word) \(t.slot + 1)" + (t.name.map { ", \($0)" } ?? "") + (t.source == "you_said" ? " (you said)" : "")
    }

    private func printerRow(_ row: AdaptFlowModel.OfferRow) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text(row.printer.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                if let note = row.note {
                    Text(note).font(.ppBody).foregroundStyle(row.actions.isEmpty ? Theme.text : Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("adaptNote-\(row.printer.id)")
                }
                ForEach(row.actions) { action in
                    Button(action.label) { Task { await model.adapt(action) } }
                        .ppPrimary()
                        .accessibilityIdentifier("adaptButton-\(row.printer.id)" + (action.option.map { "-\($0)" } ?? ""))
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptRow-\(row.printer.id)")
    }
}

// MARK: - 2. Progress

struct AdaptProgressView: View {
    let working: AdaptFlowModel.Working

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text("Adapting for \(working.printerName)").font(.ppHeadline).foregroundStyle(Theme.text)
                    Spacer(minLength: 0)
                    Text(Self.elapsed(working.elapsed)).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("adaptElapsed")
                }
                // The engine's own step names, as it reports them.
                ForEach(Array(working.steps.enumerated()), id: \.offset) { i, step in
                    let current = i == working.steps.count - 1
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: current ? "circle.dotted" : "checkmark.circle.fill")
                            .foregroundStyle(current ? Theme.mark : Theme.success)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(step.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            if let d = step.detail, !d.isEmpty {
                                Text(d).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("adaptStep-\(i)")
                }
                Text("Slicing takes real time. Your hub is doing the work, and this screen updates as it goes.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptProgress")
    }

    static func elapsed(_ s: Double) -> String { s < 60 ? "\(Int(s)) s" : "\(Int(s) / 60) min \(Int(s) % 60) s" }
}

// MARK: - 3. The plan card

struct AdaptPlanCard: View {
    @ObservedObject var model: AdaptFlowModel
    let result: AdaptResult
    var onSettings: ((AdaptResult) -> Void)?
    var onQueue: ((AdaptResult, String) async -> String?)?
    @State private var expanded = false
    @State private var asking = false

    private var printer: String { result.printerName ?? "your printer" }
    /// A PREPARED file: converted, shown, NOT sliced. No numbers exist for it and none are made up.
    private var prepared: Bool { result.isPrepared }

    private func viewerSource(path: String) -> ModelSource {
        Self.viewerSource(prepared: prepared, jobId: model.preparedJobId, path: path, name: result.sourceName ?? "Model")
    }

    /// A PREPARED file is shown by its job, so copies asked for on it change the file that job slices; any other result is a
    /// file on the hub and is shown by path. Kept apart so the choice can be tested.
    static func viewerSource(prepared: Bool, jobId: String?, path: String, name: String) -> ModelSource {
        if prepared, let jobId { return .adaptJob(jobId, name: name) }
        return .hubPath(path, name: name)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 12) {
                    Text(prepared ? "Prepared for your \(printer)" : "Ready for your \(printer)")
                        .font(.ppTitle).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("adaptPlanTitle")
                        .uiProbe("adaptPlanTitle")
                    if prepared {
                        // SAID, because the old screen sliced before he had looked at anything.
                        Text("Not sliced yet. Look it over, change any setting you like, then slice it when you're ready.")
                            .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("adaptNotSlicedYet")
                    }
                    let metrics = PlanCardLogic.metrics(result.numbers)
                    if !metrics.isEmpty {
                        HStack(alignment: .top, spacing: 8) {
                            ForEach(metrics) { m in
                                VStack(alignment: .leading, spacing: 2) {
                                    MarqueeText(text: m.value, font: .ppHeadline, colour: Theme.text)
                                    Text(m.label.uppercased()).font(.ppMicro).tracking(0.6).foregroundStyle(Theme.muted)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("adaptMetrics")
                    }
                    // THE RENDER, FIRST. The model as it was prepared, on the plate of the printer it was prepared for, drawn by the
                    // same viewer the rest of the app uses.
                    if let path = result.adaptedPath {
                        // A PREPARED file is shown by its job, so copies asked for on it change the file THIS job slices (the hub
                        // swaps it); the plate then drawn is the plate that gets sliced. Anything else is shown by path.
                        ModelViewer(source: viewerSource(path: path),
                                    preferredPrinterId: result.printerId, height: 340,
                                    onCopiesPlate: { new in PreparedSeeds.carry(from: path, to: new) })
                            .accessibilityElement(children: .contain)
                            .accessibilityIdentifier("adaptRender")
                    }
                    if let line = PlanCardLogic.changeCountSentence(result) {
                        Text(line).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("adaptChangeCount")
                    }
                    ForEach(Array(PlanCardLogic.bigChanges(result).enumerated()), id: \.offset) { _, c in
                        HStack(alignment: .top, spacing: 8) {
                            Text("\u{2022}").foregroundStyle(Theme.markStrong)
                            Text(c.text.prefix(1).uppercased() + c.text.dropFirst()).font(.ppBody).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("adaptPlan")

            // WHAT THE CUSTOMER ASKED FOR, and what it did: shown before anything is final, each change undoable.
            AdaptAskedCard(model: model, result: result)

            let warnings = result.warnings ?? []
            if !warnings.isEmpty {
                Card(padding: 14, fill: Theme.tintMark) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("WORTH KNOWING").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                        ForEach(Array(warnings.enumerated()), id: \.offset) { _, w in
                            HStack(alignment: .top, spacing: 6) {
                                ForEach(Array(result.dotColours(forWarning: w).enumerated()), id: \.offset) { _, hex in
                                    ColourDot(hex: hex, size: 12).padding(.top, 4)
                                }
                                Text(w).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            }
                            .accessibilityElement(children: .combine)
                        }
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("adaptWarnings")
            }

            // THE CHANGES ARE BEHIND A DISCLOSURE, NEVER IN FRONT (SPEC-ADAPT-FLOW section 2, step 4).
            let sections = PlanCardLogic.sections(result)
            if !sections.isEmpty {
                Card(padding: 14) {
                    DisclosureGroup(isExpanded: $expanded) {
                        VStack(alignment: .leading, spacing: 14) {
                            ForEach(sections) { s in
                                VStack(alignment: .leading, spacing: 6) {
                                    Text(s.title.uppercased()).font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                                    ForEach(s.rows) { r in
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(r.title).font(.ppBody).foregroundStyle(Theme.text)
                                            if let why = r.why { Text(why).font(.ppCaption).foregroundStyle(Theme.muted) }
                                        }
                                        .fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                            }
                        }
                        .padding(.top, 10)
                    } label: {
                        Text("See all changes").font(.ppHeadline).foregroundStyle(Theme.text)
                    }
                    .tint(Theme.mark)
                }
                .accessibilityIdentifier("adaptAllChanges")
            }

            // ASK WHY, from what the hub recorded about this slice. A prepared file has no slice yet, so nothing to ask about.
            if let job = result.sliceJobId {
                AskWhyCard(subject: .slice(job: job), hub: model.hub, title: "Ask why",
                           suggestions: ["Why did you change these?", "What will this do to the print?"])
                    .id(job)
            }

            if model.slicing, let w = model.askWorking {
                AdaptProgressView(working: w)
            }
            if let problem = model.sliceProblem {
                Card(padding: 14) {
                    Text(problem).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityIdentifier("adaptSliceProblem")
            }

            VStack(spacing: 10) {
                if prepared {
                    // SLICING IS AN ACT, NOT A SIDE EFFECT. Nothing in the app slices a prepared file but this button.
                    Button("Slice it") { Task { await model.sliceNow() } }
                        .ppPrimary()
                        .disabled(model.slicing || model.preparedJobId == nil)
                        .accessibilityIdentifier("adaptSliceButton")
                    if let onSettings {
                        Button("All slicer settings") { onSettings(result) }
                            .ppSecondary()
                            .disabled(model.slicing)
                            .accessibilityIdentifier("adaptAllSettingsButton")
                        Text("Every OrcaSlicer setting, set the way I prepared it. Change what you like, then slice from there.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                } else if let onQueue, let sliced = model.slicedJobId {
                    // The hub's queue takes the SLICED job; starting a print from the queue is a separate, deliberate step.
                    let queued = model.queuedJobId == sliced
                    Button(queued ? "Added to the queue" : "Add to the queue") {
                        Task { await model.addToQueue { await onQueue(result, $0) } }
                    }
                    .ppPrimary()
                    .disabled(queued || model.queueing)
                    .accessibilityIdentifier("adaptQueueButton")
                    if let queueProblem = model.queueProblem {
                        Text(queueProblem).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("adaptQueueProblem")
                    }
                }
                Button("Ask for something different") { asking = true }
                    .ppSecondary()
                    .disabled(model.askUnsupported || model.slicing)
                    .accessibilityIdentifier("adaptAskButton")
                if model.askUnsupported {
                    Text(AdaptFlowModel.askUnavailableReason).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("adaptAskReason")
                }
            }
        }
        .sheet(isPresented: $asking) { AskChangeSheet(model: model) }
    }
}

// MARK: - Refusal and failure

struct AdaptRefusalView: View {
    @ObservedObject var model: AdaptFlowModel
    let result: AdaptResult

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 6) {
                    // A refusal that offers a FIX is about one setting, not about the whole file or the printer, and
                    // "Not for your U1" would read as the dead end it is not.
                    Text(AdaptFlowModel.refusalHeader(options: result.takeableOptions, printer: result.printerName))
                        .font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(result.sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("adaptRefusalSentence")
                }
            }
            // Only options the API will take.
            ForEach(result.takeableOptions, id: \.self) { o in
                Button(AdaptOption.buttonTitle(o)) { Task { await model.choose(option: o) } }
                    .ppPrimary()
                    .accessibilityIdentifier("adaptOption-\(o)")
            }
            Button("Back to your printers") { model.backToOffer() }
                .ppSecondary()
                .accessibilityIdentifier("adaptBackButton")
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptRefusal")
    }
}

struct AdaptFailureView: View {
    @ObservedObject var model: AdaptFlowModel
    let message: String

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                Text(message).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("adaptFailureSentence")
            }
            Button("Try again") { Task { await model.retry() } }
                .ppPrimary()
                .accessibilityIdentifier("adaptRetryButton")
            if model.inspection != nil {
                Button("Back to your printers") { model.backToOffer() }
                    .ppSecondary()
                    .accessibilityIdentifier("adaptBackButton")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptFailed")
    }
}

/// THE ADAPT FLOW WITH ITS TOOLS: the slicer settings opened on the PREPARED file, and the queue for the SLICED one. Every
/// place that shows the flow and can reach the app's environment uses this, so the settings are one tap from a prepared file
/// wherever it was prepared (the arrival sheet, the Make sheet, a folder), and there is one way into them.
struct AdaptFlowWithTools: View {
    @ObservedObject var model: AdaptFlowModel
    var onLeave: () -> Void
    /// The queue row this file is being prepared FROM (a model or link waiting in a queue). When set, "Add to the queue" posts with
    /// `replaces`, so the prepared file takes that row's place and queue. nil = an ordinary add.
    var replaces: String? = nil
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @State private var settings: SliceFlowModel?

    var body: some View {
        AdaptFlowView(model: model, onLeave: onLeave,
                      onSettings: { openSettings(for: $0) },
                      onQueue: { r, jobId in
                          let added: Bool
                          if let req = AdaptQueueing.replacementRequest(jobId: jobId, name: model.name, replaces: replaces) {
                              added = await queue.add(req) != nil
                          } else {
                              added = await queue.add(QueueCandidate(adaptJob: jobId, name: model.name, printerId: r.printerId ?? "",
                                                             printerName: r.printerName ?? "", sizeBytes: 0), printer: nil)
                          }
                          return added ? nil : (queue.notice ?? "It was not added to the queue. Try again.")
                      })
            .sheet(item: $settings) { flow in
                ModelPageSheet(flow: flow).environmentObject(app).environmentObject(store)
            }
    }

    /// The settings, opened on the file as it was PREPARED: the engine's presets, one filament per colour, and the overrides it
    /// carried, pointed at the converted project and not at the original.
    private func openSettings(for r: AdaptResult) {
        guard let path = r.adaptedPath, let seed = SliceFlowModel.SliceSeed.from(r) else { return }
        settings = SliceFlowModel(path: path, name: model.name,
                                  hubProvider: { [weak app] in app?.hub },
                                  printersProvider: { [weak store] in store?.printers ?? [] },
                                  preferredPrinter: seed.printerId,
                                  onQueued: { [weak queue] in Task { await queue?.refresh() } }, seed: seed)
    }
}

/// The sheet Make opens for a Library model.
struct AdaptSheet: View {
    @ObservedObject var model: AdaptFlowModel
    /// The downloaded file, when this model came straight from MakerWorld or Printables. "Save a copy" was in the
    /// site browser, and the browser now closes the moment the model is sent to Make, so the option travels with
    /// it rather than disappearing. Nil for a model opened from the Library, which has no file on the phone.
    var savedCopy: URL?
    /// See `AdaptFlowWithTools.replaces`.
    var replaces: String? = nil
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @State private var exporting = false
    @State private var slicing: SliceFlowModel?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                VStack(alignment: .leading, spacing: 6) {
                    // The still picture of the file from the first frame; the 3D render below arrives with the plan.
                    FilePicture(request: .file(path: model.path, kind: JobsLogic.kind(ofFile: model.path)), width: 72, corner: 14)
                    Text(model.name).font(.ppTitle).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("adaptSheetName")
                    // Slicer settings and CAD options on the model itself, before any preparing. Once there is a plan the render below
                    // carries the same two controls, so this one steps aside rather than doubling them.
                    if !model.hasPlan {
                        FileToolsBar(source: FileToolsRoute.source(path: model.path, name: model.name), name: model.name)
                    }
                    if let savedCopy {
                        Menu {
                            Button { exporting = true } label: { Label("Save to Files, iCloud Drive or Google Drive", systemImage: "folder") }
                            ShareLink(item: savedCopy) { Label("Share or AirDrop to a Mac", systemImage: "square.and.arrow.up") }
                        } label: {
                            Text("Save a copy").font(.ppCaption)
                        }
                        .accessibilityIdentifier("adaptSaveCopy")
                    }
                }
                AdaptFlowWithTools(model: model, onLeave: { dismiss() }, replaces: replaces)
                if !model.hasPlan { moreYouCanDo }
            }
            .padding(Theme.pad)
            .padding(.top, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .presentationDetents([.large])
        .sheet(isPresented: $exporting) {
            if let savedCopy { ModelFileExporter(url: savedCopy) }
        }
        .sheet(item: $slicing) { flow in ModelPageSheet(flow: flow) }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("adaptSheet")
    }

    /// THE SLICING AND DESIGN MENUS, ON THE MODEL. Adapting is the quick answer; this is the long one, for someone who
    /// wants to set it themselves. Slicing used to be a door on the Make tab, which put the choice of tool before there
    /// was anything to work on.
    @ViewBuilder private var moreYouCanDo: some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Or do it yourself").accessibilityAddTraits(.isHeader)
            Button {
                slicing = SliceFlowModel(path: model.path, name: model.name,
                                         hubProvider: { [weak app] in app?.hub },
                                         printersProvider: { [weak store] in store?.printers ?? [] },
                                         onQueued: { [weak queue] in Task { await queue?.refresh() } })
            } label: {
                Card(padding: 12) {
                    HStack(spacing: 12) {
                        LineIcon(name: .layers, size: 22, stroke: 1.8, color: Theme.mark).frame(width: 30)
                        VStack(alignment: .leading, spacing: 3) {
                            Text("Slice it yourself").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Text("Pick the printer and change any OrcaSlicer setting, then send it to your queue.")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 8)
                        LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("adaptSliceItYourself")
            // SAID, NOT HIDDEN. The design workbench builds from shapes and has no route that takes a finished
            // mesh, so there is nothing to open here yet -- and a row that is simply absent reads as "this app
            // cannot design", which is the opposite of true.
            Card(padding: 12) {
                HStack(spacing: 12) {
                    LineIcon(name: .workbench, size: 22, stroke: 1.8, color: Theme.muted).frame(width: 30)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Edit it in the design workbench").font(.ppBodyMedium).foregroundStyle(Theme.muted)
                        Text("The workbench builds a model from shapes and can't open a finished file yet. A design you made there can be sliced the same way as this one.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    Pill(text: "Soon")
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("adaptDesignWorkbench")
        }
    }
}

/// The system's "save to" picker for one file: Files, iCloud Drive, and Google Drive when its app is installed.
struct ModelFileExporter: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        UIDocumentPickerViewController(forExporting: [url], asCopy: true)
    }
    func updateUIViewController(_ vc: UIDocumentPickerViewController, context: Context) {}
}
