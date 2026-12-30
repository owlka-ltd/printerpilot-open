import SwiftUI

/// The hub connection, and the two ways in: signing in (`ConnectAccountCard`), which is the normal one, and
/// typing an address and a token by hand, which is still here folded away under "Advanced" for when finding
/// the Mac does not work. The token goes to the Keychain; the address to UserDefaults (`hubAddress`), which
/// is also where push registration reads the hub host from.
///
/// This used to BE Settings, hence the file name. Settings is now `SettingsHomeView`, and this is the screen
/// behind it. Both halves arrived at once from different directions -- the sign-in card from the accounts
/// work, the rename from the Settings work -- so the name is the one Settings expects and the content is all
/// of it.
struct ConnectionSettingsView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss

    @State private var address = ""
    @State private var token = ""
    @State private var testResult: TestResult?
    @State private var testing = false
    @State private var saveError: String?
    @State private var advancedOpen: Bool
    @State private var confirmForget = false
    /// The Mac's name, captured when the dialog OPENS: after the release succeeds the saved name is cleared, and a
    /// dialog reading it live would blank its own title while it dismisses.
    @State private var forgetName = ""
    @StateObject private var forgetModel = ForgetMacModel()
    /// How much room the hub's print recordings take, from `/v1/health`; nil until known (the row is then hidden).
    @State private var recordingSpace: String?

    /// `openAdvanced`: arrive with the address entry already open (the way out when the hub could not be found).
    init(openAdvanced: Bool = false) { _advancedOpen = State(initialValue: openAdvanced) }

    enum TestResult: Equatable {
        case ok(String)
        case failed(String)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    if app.usingDemoHub {
                        Card(fill: Theme.tintMark) {
                            HStack(alignment: .top, spacing: 12) {
                                LineIcon(name: .spark, size: 20, stroke: 1.8, color: Theme.mark)
                                VStack(alignment: .leading, spacing: 4) {
                                    Text("Demo hub").font(.ppHeadline).foregroundStyle(Theme.text)
                                    Text("This build is showing made-up printers from a built-in demo hub. Sign in below to use your real ones.")
                                        .font(.ppCaption).foregroundStyle(Theme.darkGrey)
                                }
                            }
                        }
                    }
                    if app.usingDemoHub || !app.isConfigured {
                        ConnectAccountCard(onDone: { dismiss() }, onAdvanced: { advancedOpen = true })
                        EnterPairCodeCard(onDone: { dismiss() })
                    } else {
                        Card {
                            VStack(alignment: .leading, spacing: 6) {
                                SectionLabel("Hub")
                                if app.settings.hubName.isEmpty {
                                    Text("Connected").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Text(app.settings.address).font(.ppCaption).foregroundStyle(Theme.muted)
                                } else {
                                    Text("Connected to \(app.settings.hubName)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                        .accessibilityIdentifier("connectedToName")
                                }
                                if let route = app.route {
                                    Text(route.summary).font(.ppCaption).foregroundStyle(Theme.muted)
                                        .accessibilityIdentifier("connectionRoute")
                                }
                                if let problem = app.relayProblem {
                                    Text(problem).font(.ppCaption).foregroundStyle(Theme.danger)
                                }
                                if let problem = app.pushProblem {
                                    Text(problem).font(.ppCaption).foregroundStyle(Theme.danger)
                                        .accessibilityIdentifier("pushProblem")
                                }
                                if !app.settings.hubName.isEmpty {
                                    // Only a phone that signed in with an account can hand a Mac back; one connected
                                    // by hand has no name here and no button.
                                    Button("Forget this Mac") { forgetName = app.settings.hubName; confirmForget = true }
                                        .font(.ppCaption).foregroundStyle(Theme.danger)
                                        .padding(.top, 4)
                                        .disabled(forgetModel.state == .working)
                                        .accessibilityIdentifier("forgetMacButton")
                                        // Attached to the button itself, so the dialog points at it.
                                        .confirmationDialog(ForgetMacModel.title(hubName: forgetName), isPresented: $confirmForget,
                                                            titleVisibility: .visible) {
                                            Button("Forget this Mac", role: .destructive) { Task { await forget() } }
                                                .accessibilityIdentifier("forgetMacConfirm")
                                            Button("Cancel", role: .cancel) {}
                                        } message: {
                                            Text(ForgetMacModel.explanation(hubName: forgetName))
                                        }
                                    if case .failed(let why) = forgetModel.state {
                                        Text(why).font(.ppCaption).foregroundStyle(Theme.danger)
                                            .accessibilityIdentifier("forgetMacMessage")
                                    }
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    if app.isConfigured && !app.usingDemoHub { ShowPairCodeCard() }
                    advancedCard
                    if let r = testResult { resultCard(r) }
                    NavigationLink { NotificationSettingsView() } label: {
                        Card(padding: 14) {
                            HStack(spacing: 12) {
                                ZStack { Circle().fill(Theme.tintMark).frame(width: 40, height: 40); LineIcon(name: .bell, size: 19, stroke: 1.8, color: Theme.mark) }
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Notifications").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Text("Which alerts reach this phone").font(.ppCaption).foregroundStyle(Theme.muted)
                                }
                                Spacer(minLength: 0)
                                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                            }
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("openNotifications")
                    aboutCard
                    VStack(spacing: 10) {
                        if app.usingDemoHub == false && app.isConfigured {
                            Button("Disconnect from hub") { disconnect() }
                                .ppSecondary(tint: Theme.danger)
                        }
                    }
                    Text("PrinterPilot 2 · Montserrat font under the SIL Open Font Licence")
                        .font(.ppMicro).foregroundStyle(Theme.muted).padding(.top, 8)
                }
                .padding(Theme.pad)
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(role: .close) { dismiss() }.accessibilityLabel("Close settings")
                }
            }
        }
        .onAppear {
            address = app.settings.address
            token = app.settings.token
        }
    }

    /// Address and token by hand. Folded away: the normal path never needs it.
    private var advancedCard: some View {
        Card {
            DisclosureGroup(isExpanded: $advancedOpen) {
                VStack(alignment: .leading, spacing: 12) {
                    field("Address", text: $address, prompt: "mini.local or mini.local:8095", id: "hubAddressField")
                    secureField("Token", text: $token, prompt: "A token you already have", id: "hubTokenField")
                    if let saveError { Text(saveError).font(.ppCaption).foregroundStyle(Theme.danger) }
                    Button("Save") { save() }
                        .ppPrimary()
                        .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
                        .accessibilityIdentifier("saveHubButton")
                    Button(testing ? "Testing…" : "Test connection") { Task { await test() } }
                        .ppSecondary()
                        .disabled(testing || address.isEmpty)
                }
                .padding(.top, 10)
            } label: {
                Text("Advanced: connect by address").font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("advancedToggle")
            }
        }
    }

    private var aboutCard: some View {
        let route = app.currentRouteKind
        let info = Bundle.main.infoDictionary
        let version = "\(info?["CFBundleShortVersionString"] as? String ?? "?") (\(info?["CFBundleVersion"] as? String ?? "?"))"
        return Card {
            VStack(alignment: .leading, spacing: 10) {
                SectionLabel("About")
                aboutRow("Version", version)
                HStack(spacing: 8) {
                    Text("Connection").font(.ppCaption).foregroundStyle(Theme.muted)
                    Spacer()
                    LineIcon(name: route.icon, size: 14, stroke: 1.9, color: Theme.mark)
                    Text(app.connectionWords(reaching: store.lastError == nil))
                        .font(.ppCaptionSemi).foregroundStyle(Theme.text)
                }
                .accessibilityIdentifier("aboutConnection")
                aboutRow("Alerts", "\(store.printers.reduce(0) { $0 + $1.alerts.count })")
                aboutRow("Printers", "\(store.printers.count)")
                if let recordingSpace {
                    aboutRow("Print recordings", recordingSpace)
                        .accessibilityIdentifier("recordingSpace")
                }
            }
        }
        .task(id: app.isConfigured) {
            guard app.isConfigured, !app.usingDemoHub, let hub = app.hub else { return }
            recordingSpace = RecordingSpace.text(try? await hub.health().recorder)
        }
    }

    private func aboutRow(_ k: String, _ v: String) -> some View {
        HStack { Text(k).font(.ppCaption).foregroundStyle(Theme.muted); Spacer(); Text(v).font(.ppCaptionSemi).foregroundStyle(Theme.text) }
    }

    private func field(_ title: String, text: Binding<String>, prompt: String, id: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
            TextField(prompt, text: text)
                .font(.ppBody)
                .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                .padding(.horizontal, 14).padding(.vertical, 12)
                .background(Capsule().fill(Theme.chartSurface))
                .accessibilityIdentifier(id)
        }
    }

    private func secureField(_ title: String, text: Binding<String>, prompt: String, id: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
            SecureField(prompt, text: text)
                .font(.ppBody)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .padding(.horizontal, 14).padding(.vertical, 12)
                .background(Capsule().fill(Theme.chartSurface))
                .accessibilityIdentifier(id)
        }
    }

    private func resultCard(_ r: TestResult) -> some View {
        let (color, icon, text): (Color, IconName, String) = {
            switch r {
            case .ok(let t): return (Theme.success, .check, t)
            case .failed(let t): return (Theme.danger, .x, t)
            }
        }()
        return HStack(alignment: .top, spacing: 10) {
            LineIcon(name: icon, size: 18, stroke: 2, color: color)
            Text(text).font(.ppBody).foregroundStyle(Theme.text)
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(color.opacity(0.15)))
    }

    private func save() {
        saveError = nil
        guard HubSettings.baseURL(from: address) != nil else {
            saveError = "That address does not look right. Try something like mini.local."
            return
        }
        app.settings.address = address
        do { try app.settings.setToken(token) } catch {
            saveError = (error as? HubError)?.message ?? "Could not save the token to the Keychain."
            return
        }
        app.settingsChanged()
        dismiss()
    }

    private func test() async {
        testing = true
        defer { testing = false }
        guard let url = HubSettings.baseURL(from: address) else {
            testResult = .failed("That address does not look right."); return
        }
        // The customer typed this address, so whichever hub answers there is the one they mean.
        await HubTLS.shared.check(url, expecting: nil, meetingAnew: true)
        let client = HTTPHubClient(baseURL: HubTLS.shared.secured(url), token: token.trimmingCharacters(in: .whitespacesAndNewlines))
        do {
            let h = try await client.health()
            var text = "Connected. Hub version \(h.version)."
            if let r = h.recorder, let free = r.freeGb { text += " Recorder \(r.writing ? "is writing" : "is stopped"), \(Int(free)) GB free." }
            if h.killSwitch { text += " The kill switch is on, so controls are off." }
            HubTLS.shared.signedInAgain(at: url)
            testResult = .ok(text)
        } catch {
            HubTLS.shared.endPlain(url)
            testResult = .failed((error as? HubError)?.message ?? error.localizedDescription)
        }
    }

    private func forget() async {
        if await forgetModel.forget(settings: app.settings) {
            address = ""; token = ""
            app.settingsChanged()
        }
    }

    private func disconnect() {
        app.settings.clear()
        address = ""; token = ""
        app.settingsChanged()
    }
}
