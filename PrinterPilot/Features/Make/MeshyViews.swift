import SwiftUI

// MESHY, ON A KEY THE HUB ALREADY HOLDS. One screen: the sheet behind the Make tab's Meshy row, which exists only when the
// hub has a key (`MeshyReadiness`). There is NO key screen, no "Account" link and no connect sheet: a customer is never asked
// for an API key - (hard rule). Pinned by `testThePhoneNeverAsksForAnAIKey`. Everything said about Meshy is either the hub's
// sentence or Meshy's own words in quotes.

/// The sheet behind the Make tab's Meshy row.
struct MeshySheet: View {
    @StateObject private var model: MeshyMakeModel
    let printers: [Printer]
    @State private var printerId: String?
    @Environment(\.dismiss) private var dismiss

    init(hub: @escaping () -> HubAPI?, printers: [Printer]) {
        _model = StateObject(wrappedValue: MeshyMakeModel(hub: hub))
        self.printers = printers
        _printerId = State(initialValue: printers.first?.id)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    switch model.phase {
                    case .form, .starting: form
                    case .running(let job): running(job)
                    case .done(let job): MeshyResultView(job: job)
                    case .failed(let f): failed(f)
                    case .lostTouch(let prompt): lostTouch(prompt)
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Meshy")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button(model.phase.isDone ? "Done" : "Close") { dismiss() }.accessibilityIdentifier("meshyClose")
                }
            }
        }
        .task {
            model.printerId = printerId
            await model.resumeIfRunning()
        }
        // The asking restarts whenever a job starts running, and stops with the sheet. The job itself is on the Mac.
        .task(id: model.phase.runningID) { await model.follow() }
        .onChange(of: printerId) { _, id in model.printerId = id }
        .presentationDetents([.large])
    }

    // MARK: Form

    private var form: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Describe what you want to make.").font(.ppTitle).foregroundStyle(Theme.text)
            Text("Meshy builds the 3D shape. Your Mac then checks whether it will print and tells you what it found.")
                .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            AskField(text: $model.prompt, placeholder: "A small dragon sitting on a stack of coins",
                     examples: ["A chunky robot toy", "A garden gnome with a lantern"],
                     identifier: "meshyPrompt", disabled: model.phase == .starting)
            Text("\(model.prompt.count) of 800 characters").font(.ppCaption)
                .foregroundStyle(model.prompt.count > 800 ? Theme.danger : Theme.muted)
            if printers.count > 1 {
                Menu {
                    ForEach(printers) { p in
                        Button { printerId = p.id } label: {
                            if printerId == p.id { Label(p.name, systemImage: "checkmark") } else { Text(p.name) }
                        }
                    }
                } label: {
                    HStack {
                        Text("Check it against").font(.ppBody).foregroundStyle(Theme.text)
                        Spacer(minLength: 8)
                        Text(printers.first { $0.id == printerId }?.name ?? "No printer").font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                        LineIcon(name: .chevronDown, size: 14, stroke: 2.2, color: Theme.muted)
                    }
                }
                .accessibilityIdentifier("meshyPrinter")
            }
            if model.phase == .starting {
                HStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text("Sending your description to Meshy.").font(.ppBody).foregroundStyle(Theme.muted)
                }
                .accessibilityIdentifier("meshyStarting")
            }
            Button("Make it") { Task { await model.submit() } }
                .ppPrimary()
                .disabled(!model.canSubmit)
                .accessibilityIdentifier("meshySubmit")
        }
    }

    // MARK: Running

    private func running(_ job: MeshyJob) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Making \u{201C}\(job.prompt)\u{201D}").font(.ppTitle).foregroundStyle(Theme.text)
                .fixedSize(horizontal: false, vertical: true)
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 10) {
                    // MOVING, EVEN WHEN MESHY SAYS NOTHING NEW. Generation takes minutes and the percentage can sit still
                    // for a long while, so there is always a spinner and a clock that ticks: a screen that stops changing
                    // is read as a frozen one.
                    HStack(spacing: 10) {
                        ProgressView().tint(Theme.mark)
                        Text(job.message).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("meshyMessage")
                    }
                    if let p = job.progress, job.stage == "generating" {
                        ProgressView(value: Double(min(max(p, 0), 100)), total: 100).tint(Theme.mark)
                            .accessibilityIdentifier("meshyProgress")
                    }
                    TimelineView(.periodic(from: .now, by: 1)) { ctx in
                        let secs = job.elapsedS + max(0, Int(ctx.date.timeIntervalSince(model.receivedAt)))
                        Text("Running for \(Self.clock(secs))").font(.ppCaption).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("meshyElapsed")
                    }
                    if let t = model.trouble {
                        Text(t).font(.ppCaption).foregroundStyle(Theme.warning).accessibilityIdentifier("meshyTrouble")
                    }
                }
            }
            Text("You can close this. It keeps going on your Mac and the model will be in your Library when it is done. Open Make it with Meshy again to see how it is getting on.")
                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .contain)      // so the line ids inside (message, progress, trouble) stay reachable
        .accessibilityIdentifier("meshyRunning")
    }

    static func clock(_ s: Int) -> String {
        s < 60 ? "\(s) seconds" : "\(s / 60) min \(s % 60) s"
    }

    // MARK: Failed, lost touch

    private func failed(_ f: MeshyFailure) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("It was not made").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(f.reason).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("meshyFailReason")
                    if !f.fix.isEmpty {
                        Text(f.fix).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                    if !f.meshySaid.isEmpty {
                        // Meshy's words, unchanged and in quotes, so nothing here reads as the hub speaking for Meshy.
                        Text("Meshy said: \u{201C}\(f.meshySaid)\u{201D}").font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("meshySaid")
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("meshyFailed")
            Button("Change the description") { model.reset() }
                .ppPrimary().accessibilityIdentifier("meshyAgain")
        }
    }

    private func lostTouch(_ prompt: String) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text("Lost touch with your Mac").font(.ppHeadline).foregroundStyle(Theme.text)
                Text("\u{201C}\(prompt)\u{201D} is still being made on your Mac, as far as this phone knows. Open Make it with Meshy again when you are back in range, and it will show how it got on.")
                    .font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityIdentifier("meshyLostTouch")
    }
}

private extension MeshyMakeModel.Phase {
    var isDone: Bool { if case .done = self { return true } else { return false } }
    /// Changes when a job starts or finishes, so `.task(id:)` restarts the asking exactly then.
    var runningID: String? { if case .running(let j) = self { return j.id } else { return nil } }
}

/// The finished model, and what the hub found when it checked whether it will print.
struct MeshyResultView: View {
    let job: MeshyJob

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("It is in your Library").font(.ppTitle).foregroundStyle(Theme.text)
                .accessibilityIdentifier("meshyDone")
            Text("\u{201C}\(job.prompt)\u{201D} is saved with your other models. Open it there to adapt it for one of your printers.")
                .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            if let p = job.printability { printability(p) }
            if let c = job.credits {
                Text("Meshy used \(c) credits.").font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("meshyCredits")
            }
        }
    }

    private func printability(_ p: MeshyPrintability) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            // NEVER "READY TO PRINT". The hub cannot measure wall thickness on a downloaded model, so even a clean result is
            // "nothing found that would stop it", and the summary underneath says what was not measured.
            Card(padding: 14, fill: Theme.surface) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(Self.headline(p.verdict))
                        .font(.ppHeadline).foregroundStyle(p.verdict == .nothingFound ? Theme.success : (p.verdict == .blocked ? Theme.danger : Theme.muted))
                        .accessibilityIdentifier("meshyVerdict")
                    Text(p.summary).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("meshySummary")
                    if let m = p.measured {
                        Text("\(m.sizeMm.map { Self.mm($0) }.joined(separator: " x ")) mm, \(m.triangles) triangles")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    if let n = p.bedNote {
                        Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            ForEach(p.checks) { c in
                HStack(alignment: .top, spacing: 10) {
                    Text(MeshyCheckWords.label(c.status)).font(.ppCaptionSemi)
                        .foregroundStyle(Self.colour(c.status)).frame(width: 96, alignment: .leading)
                    Text(c.sentence).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("meshyCheck-\(c.check)")
            }
        }
    }

    static func headline(_ v: MeshyPrintability.Verdict) -> String {
        switch v {
        case .blocked: return "Needs work before it will print"
        case .couldNotCheck: return "I could not check this one"
        case .nothingFound: return "Nothing found that would stop it printing"
        }
    }

    static func colour(_ status: String) -> Color {
        switch status {
        case "pass": return Theme.success
        case "warn": return Theme.warning
        case "fail": return Theme.danger
        default: return Theme.muted
        }
    }

    static func mm(_ v: Double) -> String {
        v == v.rounded() ? String(Int(v)) : String(format: "%.1f", v)
    }
}
