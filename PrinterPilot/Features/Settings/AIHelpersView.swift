import SwiftUI

/// Which AI helpers PrinterPilot may ask for help. Built on the hub's own AI settings (`/v1/llm/providers`), so
/// what is shown here is what the hub really has.
///
/// THIS SCREEN NEVER ASKS FOR AN AI KEY. AI is subscription only: Claude on the customer's own subscription is
/// the one helper that can be switched on. A helper that only works with a key is said to be not available yet;
/// one the hub already holds is shown read-only and can be removed. Pinned by `NoAIKeyAskedTests`.
struct AIHelpersView: View {
    @EnvironmentObject private var app: AppModel
    @StateObject private var model = AIHelpersModel()

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                // THE PRODUCT IN ONE LINE, and the old copy said almost the opposite.
                //
                // On a screen a customer reaches early, that is the first thing PrinterPilot says about itself.
                //
                // So: the claim first, in the headline weight, and the reassurance that nothing is taken away from
                // anyone who would rather turn the knobs themselves.
                VStack(alignment: .leading, spacing: 8) {
                    Text("Just ask.")
                        .font(.ppTitle).foregroundStyle(Theme.text)
                    Text("Anything you could do in CAD or a slicer, you can do by asking for it. "
                         + "Design a part, change a setting, work out why a print failed.")
                        .font(.ppBodyMedium).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("Every control is still there to turn by hand whenever you want it.")
                        .font(.ppBody).foregroundStyle(Theme.darkGrey)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityElement(children: .combine)
                content
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("AI helpers")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            model.hubProvider = { [weak app] in app?.hub }
            await model.load()
        }
    }

    @ViewBuilder private var content: some View {
        switch model.phase {
        case .loading:
            ProgressView().tint(Theme.mark).padding(.top, 30)
        case .noHub:
            MessageCard(icon: .plug, title: "Connect your hub first",
                        message: "Your AI helpers run on the Mac that runs your hub. Connect it, then come back here.")
                .accessibilityIdentifier("aiNoHub")
        case .tooOld:
            MessageCard(icon: .spark, title: "Your hub can't do this yet",
                        message: "The hub on your Mac is an older version without AI helpers. Update the hub, then they will appear here. It isn't that you have none: the hub could not be asked.")
                .accessibilityIdentifier("aiTooOld")
        case .failed(let why):
            MessageCard(icon: .wifi, title: "Couldn't reach your hub", message: why,
                        actionTitle: "Try again") { Task { await model.load() } }
                .accessibilityIdentifier("aiFailed")
        case .ready:
            if model.claude != nil { ClaudeSignInCard(model: model) }
            ForEach(model.rows) { row in
                NavigationLink { AIHelperDetailView(model: model, rowID: row.id) } label: { rowView(row) }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("aiHelper-\(row.id)")
            }
        }
    }

    private func rowView(_ row: AIHelperRow) -> some View {
        Card(padding: 14) {
            HStack(spacing: 12) {
                ZStack {
                    Circle().fill(Theme.tintMark).frame(width: 40, height: 40)
                    LineIcon(name: .spark, size: 19, stroke: 1.8, color: Theme.mark)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(row.statusText).font(.ppCaption)
                        .foregroundStyle(row.state == .inUse || row.state == .ready ? Theme.success : Theme.muted)
                }
                Spacer(minLength: 0)
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
        }
    }
}

/// One helper. A no-key helper: choose the model, check it works, make it the one in use, or take it off. A helper
/// that uses a key: read-only, with a way to remove it. Never a place to type a key.
struct AIHelperDetailView: View {
    @ObservedObject var model: AIHelpersModel
    let rowID: String

    @State private var modelName = ""
    @State private var seeded = false
    @State private var confirmRemove = false

    private var row: AIHelperRow? { model.rows.first { $0.id == rowID } }
    private var busy: Bool { model.busyID == rowID }

    var body: some View {
        ScrollView {
            if let row {
                VStack(spacing: 14) {
                    status(row)
                    switch row.route {
                    case .keyless: subscriptionCard(row)
                    case .keyBilled, .notAvailableYet: readOnlyCard(row)
                    }
                    if row.route == .keyless, row.isSetUp { manageCard(row) }
                    else if row.canRemove { removeOnlyCard(row) }
                    if let n = model.notices[rowID] { noticeView(n) }
                }
                .padding(Theme.pad)
            }
        }
        .ppScreen()
        .navigationTitle(row?.name ?? "AI helper")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            guard !seeded, let row else { return }
            modelName = row.model
            seeded = true
        }
        .confirmationDialog("Remove \(row?.name ?? "this helper")?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove it", role: .destructive) { Task { await model.remove(id: rowID) } }
            Button("Keep it", role: .cancel) {}
        } message: {
            Text("This takes the helper off the Mac that runs your hub.")
        }
    }

    private func status(_ row: AIHelperRow) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 6) {
                Text(row.statusText).font(.ppHeadline).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("aiStatus")
                Text(statusExplanation(row)).font(.ppBody).foregroundStyle(Theme.muted)
            }
        }
    }

    /// THE SUBSCRIPTION ROUTE GETS ITS OWN WORDS, because every sentence here was written for a route
    /// that is paid for with a key, and reused on this one each would be wrong: "paste a key below" when
    /// there is no key, "has a key saved" when there is none, "it can't be used yet" when it can.
    private func statusExplanation(_ row: AIHelperRow) -> String {
        switch row.route {
        case .notAvailableYet:
            return "\(row.name) isn't available yet."
        case .keyBilled:
            return "\(row.name) was set up on your Mac with a key. PrinterPilot can't add, change or test keys, "
                 + "but you can remove it."
        case .keyless: break
        }
        switch row.state {
        case .notSetUp:
            // What the Mac told us, when it told us anything. The hub distinguishes "not installed"
            // from "installed but not signed in" precisely so this line can, and an older hub says
            // nothing at all -- which must read as not knowing, not as a no.
            if let c = model.claudeOnThisMac, !c.usable { return "\(c.reason) \(c.fix)" }
            return "This uses Claude Code on the Mac that runs your hub, with no key and nothing to "
                 + "pay. It switches itself on as soon as that Mac has Claude Code signed in."
        case .needsKey, .ready:
            return "\(row.name) is ready, using your own subscription on the Mac that runs your hub. "
                 + "PrinterPilot is using a different helper right now."
        case .switchedOff: return "\(row.name) is switched off."
        case .inUse:
            return "PrinterPilot asks \(row.name) when it needs help, using your own subscription on "
                 + "the Mac that runs your hub. No key, and nothing extra to pay."
        }
    }

    /// A helper that uses a key: said plainly, shown for what it is, nothing to type into.
    private func readOnlyCard(_ row: AIHelperRow) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                Text(row.route == .notAvailableYet
                     ? "\(row.name) isn't available yet."
                     : "\(row.name) uses a key that was set up on your Mac. This app does not set up or change keys.")
                    .font(.ppBody).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("aiNotAvailable")
                if row.route == .keyBilled {
                    Text("Model: \(row.model)").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        }
    }

    private func removeOnlyCard(_ row: AIHelperRow) -> some View {
        Button("Remove \(row.name)") { confirmRemove = true }
            .ppSecondary(tint: Theme.danger).disabled(busy)
            .accessibilityIdentifier("aiRemove")
    }

    private func subscriptionCard(_ row: AIHelperRow) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                SectionLabel("No key needed")
                Text("Claude answers using the subscription already signed in on the Mac that runs your "
                     + "hub. Nothing is typed in, nothing is stored on this phone, and there is nothing "
                     + "extra to pay.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if let c = model.claudeOnThisMac, !c.usable {
                    Text(c.fix).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("aiSubscriptionFix")
                }
                Text("Which model").font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                TextField("Model name", text: $modelName)
                    .font(.ppBody)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .padding(.horizontal, 14).padding(.vertical, 12)
                    .background(Capsule().fill(Theme.chartSurface))
                    .accessibilityIdentifier("aiModelField")
                Text("The best Sonnet model is the default and suits everything PrinterPilot asks for. "
                     + "Change it if you want a different one.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                Button(busy ? "Working…" : (row.isSetUp ? "Save changes" : "Switch Claude on")) {
                    Task { await model.save(id: rowID, model: modelName, makeDefault: !row.isSetUp) }
                }
                .ppPrimary()
                .disabled(busy || modelName.trimmingCharacters(in: .whitespaces).isEmpty
                          || (row.isSetUp && modelName == row.model))
                .accessibilityIdentifier("aiSave")
            }
        }
    }

    private func manageCard(_ row: AIHelperRow) -> some View {
        VStack(spacing: 10) {
            if row.state == .ready {
                Button("Use \(row.name) for PrinterPilot") { Task { await model.makeDefault(id: rowID) } }
                    .ppSecondary().disabled(busy)
                    .accessibilityIdentifier("aiMakeDefault")
            }
            Button("Test it") { Task { await model.test(id: rowID) } }
                // `.needsKey` means a key is required and missing, so a test call could only fail. A
                // route that needs NO key never reaches that state, so this does not block it -- but the
                // check is on the state rather than the row kind precisely so that stays true.
                .ppSecondary().disabled(busy || row.state == .needsKey)
                .accessibilityIdentifier("aiTest")
            Button("Remove \(row.name)") { confirmRemove = true }
                .ppSecondary(tint: Theme.danger).disabled(busy)
                .accessibilityIdentifier("aiRemove")
        }
    }

    private func noticeView(_ n: AINotice) -> some View {
        let color = n.ok ? Theme.success : Theme.danger
        return HStack(alignment: .top, spacing: 10) {
            LineIcon(name: n.ok ? .check : .x, size: 18, stroke: 2, color: color)
            Text(n.text).font(.ppBody).foregroundStyle(Theme.text)
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(color.opacity(0.15)))
        .accessibilityIdentifier("aiNotice")
    }
}

/// WHICH CLAUDE SIGN-IN IS IN USE, AND SIGNING IN FROM THE PHONE.
///
/// The hub says who is signed in by EMAIL (read from the Claude command itself), and writes the plain-words `notice`
/// when the sign-in in use is not the Mac's standard one -- being surprised by that was the complaint, so it is shown
/// above everything else, not tucked into a detail screen. Signing in is the Owlka flow: open the Claude page on this
/// phone, copy the code it shows, paste it here. No terminal, and nothing to do at the Mac.
struct ClaudeSignInCard: View {
    @ObservedObject var model: AIHelpersModel
    @Environment(\.openURL) private var openURL
    @State private var code = ""

    var body: some View {
        if let claude = model.claude {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Claude sign-in")
                    Text(claude.headline).font(.ppHeadline).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("claudeHeadline")
                    if let notice = claude.notice {
                        Text(notice).font(.ppBody).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(12)
                            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.danger.opacity(0.12)))
                            .accessibilityIdentifier("claudeNotice")
                    }
                    if claude.installed {
                        ForEach(claude.signIns) { s in signInRow(s) }
                    }
                    flow
                    if let n = model.claudeNotice {
                        Text(n.text).font(.ppCaptionSemi).foregroundStyle(n.ok ? Theme.success : Theme.danger)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("claudeResult")
                    }
                }
            }
            // `.contain` first, or this id is handed to every control inside (Open Claude, the code field, Finish, Cancel
            // all read "claudeSignInCard"; found by the UX sweep).
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("claudeSignInCard")
        }
    }

    private func signInRow(_ s: ClaudeSignIn) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(s.label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                if s.inUse { Text("In use").font(.ppCaptionSemi).foregroundStyle(Theme.success) }
                Spacer(minLength: 0)
            }
            Text(s.location).font(.ppCaption).foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
            if let plan = s.plan, s.signedIn { Text(plan).font(.ppCaption).foregroundStyle(Theme.muted) }
            if !s.readable { Text("Could not be checked just now.").font(.ppCaption).foregroundStyle(Theme.muted) }
            HStack(spacing: 10) {
                if s.signedIn && !s.inUse {
                    Button(model.switchingTo == s.id ? "Switching…" : "Use this one") { Task { await model.useSignIn(id: s.id) } }
                        .ppSecondary().disabled(model.switchingTo != nil)
                        .accessibilityIdentifier("claudeUse-\(s.id)")
                }
                if !s.signedIn && s.readable {
                    Button("Sign in") { Task { await model.startSignIn(id: s.id) } }
                        .ppSecondary().disabled(model.signInStep != .idle)
                        .accessibilityIdentifier("claudeSignIn-\(s.id)")
                }
            }
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder private var flow: some View {
        switch model.signInStep {
        case .idle:
            EmptyView()
        case .starting:
            ProgressView().tint(Theme.mark)
        case .waitingForCode(_, let url):
            VStack(alignment: .leading, spacing: 10) {
                Text("1. Open Claude and sign in. It will show you a code.").font(.ppBody).foregroundStyle(Theme.text)
                Button("Open Claude") { openURL(url) }
                    .ppPrimary().accessibilityIdentifier("claudeOpenPage")
                Text("2. Copy the code, come back here and paste it.").font(.ppBody).foregroundStyle(Theme.text)
                TextField("Paste the code", text: $code)
                    .font(.ppBody)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .padding(.horizontal, 14).padding(.vertical, 12)
                    .background(Capsule().fill(Theme.chartSurface))
                    .accessibilityIdentifier("claudeCodeField")
                HStack(spacing: 10) {
                    Button("Paste") { code = UIPasteboard.general.string ?? code }
                        .ppSecondary().accessibilityIdentifier("claudePaste")
                    Button("Finish") {
                        let c = code
                        code = ""   // the code leaves the screen the moment it is sent
                        Task { await model.finishSignIn(code: c) }
                    }
                    .ppPrimary()
                    .disabled(code.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .accessibilityIdentifier("claudeFinish")
                }
                Button("Cancel") { code = ""; model.cancelSignIn() }
                    .ppSecondary().accessibilityIdentifier("claudeCancel")
            }
        case .finishing:
            HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text("Finishing sign-in…").font(.ppBody).foregroundStyle(Theme.muted) }
        }
    }
}
