import ClaudeTabUI
import SwiftUI
import UIKit

/// The Printers tab's gear presents `SettingsView()`; that name now means this screen.
typealias SettingsView = SettingsHomeView

/// Settings: the one screen behind the gear on the Printers tab. It is not a tab, because it is used a couple of
/// times a year. Everything a customer might look for is a row here, and the old address-and-token screen is kept
/// under "Advanced" as the way in when finding the hub fails.
struct SettingsHomeView: View {
    @EnvironmentObject private var app: AppModel
    /// Only to answer "is any of this actually set up" on the row. The helpers screen owns its own.
    @StateObject private var aiHelpers = AIHelpersModel()
    @EnvironmentObject private var appearance: AppearancePrefs
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    @State private var showAdvanced: Bool
    /// "Contact us" with no app on this phone to take a mail link: the address is shown with Copy instead.
    @State private var noMailApp = false

    /// `openAdvanced`: arrive with the connect-by-address screen already open.
    init(openAdvanced: Bool = false) {
        _showAdvanced = State(initialValue: openAdvanced)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    AccountSection(actions: PhoneAccountActions(app: app, appearance: appearance),
                                   onConnect: { showAdvanced = true })
                    lookAndTextCard
                    // SAYS WHETHER ANY IS ACTUALLY SET UP. -- and he did not. The row listed "Claude, ChatGPT and Gemini"
                    // as a flat subtitle, which reads as three things that are connected rather than three things you
                    // could connect. A label that names what exists without saying whether YOU have it is how someone
                    // comes to believe they set something up that they never did.
                    navRow(icon: .spark, title: "AI helpers", subtitle: aiHelpersSubtitle, id: "openAIHelpers") {
                        AIHelpersView()
                    }
                    navRow(icon: .chat, title: "What the assistant remembers", subtitle: "Notes it keeps, and how to delete them", id: "openAssistantMemory") {
                        AssistantMemoryView(hub: { [weak app] in app?.hub })
                    }
                    // SITE SIGN-INS ARE HERE AND ON EACH SITE'S OWN PAGE. Meshy is not a sign-in (the hub holds its key, the customer is
                    // never asked for one), so it is not listed. Pinned by `SettingsUITests.testSettingsOffersConnections`.
                    navRow(icon: .plug, title: "Connections", subtitle: "MakerWorld, Printables and the other model sites you sign in to", id: "openConnections") {
                        ConnectionsView()
                    }
                    navRow(icon: .bell, title: "Notifications", subtitle: "Which alerts reach this phone", id: "openNotifications") {
                        NotificationSettingsView()
                    }
                    if LegalLinks.privacy != nil || LegalLinks.terms != nil || LegalLinks.supportEmail != nil { legalCard }
                    advancedRow
                    Text("PrinterPilot \(versionText)")
                        .font(.ppMicro).foregroundStyle(Theme.muted).padding(.top, 8)
                        .accessibilityIdentifier("settingsVersion")
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            // The menus' current choice ("Match my phone") in dark ink, not blue words on white (2.9:1, under AA).
            .tint(Theme.text)
            .navigationTitle("Settings")
            .ppSheetBar("Settings", [AppTopBarItem(id: "close", systemImage: "xmark", label: "Close settings") { dismiss() }])
        }
        // The old address-and-token screen. It brings its own navigation bar and close button, so it is a sheet.
        .sheet(isPresented: $showAdvanced) { ConnectionSettingsView() }
        // Asked each time Settings opens, so the row cannot keep claiming a helper is set up after it
        // has been removed on the Mac.
        .task {
            // Without this the helpers model keeps its default
            // `{ nil }`, `load()` answers `.noHub`, and the row reads "Connect your Mac first" whatever is connected.
            Self.connectHub(aiHelpers: aiHelpers, to: { [weak app] in app?.hub })
            await aiHelpers.load()
        }
    }

    /// Gives the helpers model the app's hub. One place, so a model added here cannot be left on its default.
    static func connectHub(aiHelpers: AIHelpersModel, to hub: @escaping () -> HubAPI?) {
        aiHelpers.hubProvider = hub
    }

    /// What the AI helpers row says underneath. Reads the real state rather than naming the companies.
    ///
    /// `.inUse` COUNTS, and leaving it out was the whole bug one review round ago: the FIRST helper anyone sets
    /// up becomes the default and is reported `.inUse`, not `.ready`.
    ///
    /// And it says nothing at all until the hub has answered. `rows` is never empty -- it maps the
    /// three known helpers to "not set up" while loading -- so without this the row asserts "None set
    /// up yet" on every single open, for as long as the Mac takes to reply, to someone who has one.
    private var aiHelpersSubtitle: String {
        Self.aiSubtitle(phase: aiHelpers.phase, rows: aiHelpers.rows)
    }

    /// THE WHOLE DECISION, including the filter, because a review caught the first version testing only
    /// half of it: the test handed the names straight in, so it pinned the wording and left the filter
    /// -- the actual bug, `.inUse` being missed -- with no test at all.
    ///
    /// Takes rows, not names, so `.inUse` being counted is something a test can break.
    static func aiSubtitle(phase: AIHelpersModel.Phase, rows: [AIHelperRow]) -> String {
        switch phase {
        case .ready: break
        case .loading: return "Checking…"
        // NOT "Checking…" FOR THESE. Nothing is being checked: the Mac has already answered, or there
        // is no Mac. A spinner-ish word that never resolves is its own small lie, and this row has
        // already shipped one today.
        case .noHub: return "Connect your Mac first"
        case .tooOld: return "Your Mac's PrinterPilot is too old"
        case .failed: return "Couldn't check"
        }
        let on = rows.filter { $0.state == .ready || $0.state == .inUse }.map(\.name)
        switch on.count {
        case 0:  return "None set up yet"
        case 1:  return "\(on[0]) is set up"
        default: return on.joined(separator: " and ") + " are set up"
        }
    }

    private var versionText: String {
        let info = Bundle.main.infoDictionary
        return "\(info?["CFBundleShortVersionString"] as? String ?? "?") (\(info?["CFBundleVersion"] as? String ?? "?"))"
    }

    // MARK: Look

    /// LOOK AND TEXT SIZE AS TWO LINES, NOT SEVEN. They were two lists of radio rows taking most of a phone
    /// screen between them, pushing AI helpers, notifications and the legal pages below the fold on the one
    /// screen that is supposed to be where everything is.
    ///
    /// A menu shows the CURRENT answer on its own line, which is what someone is usually here to check,
    /// and the alternatives only when they want to change it.
    private var lookAndTextCard: some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                menuRow(label: "Light or dark", current: appearance.appearance.title, id: "appearanceMenu") {
                    ForEach(AppearanceChoice.allCases) { choice in
                        Button { appearance.appearance = choice } label: {
                            if appearance.appearance == choice { Label(choice.title, systemImage: "checkmark") }
                            else { Text(choice.title) }
                        }
                        .accessibilityIdentifier("appearance-\(choice.rawValue)")
                    }
                }
                Divider()
                menuRow(label: "Text size", current: appearance.textSize.title, id: "textSizeMenu") {
                    ForEach(TextSizeChoice.allCases) { choice in
                        Button { appearance.textSize = choice } label: {
                            if appearance.textSize == choice { Label(choice.title, systemImage: "checkmark") }
                            else { Text(choice.title) }
                        }
                        .accessibilityIdentifier("textSize-\(choice.rawValue)")
                    }
                }
                Text("Text size goes a step or two either side of the one set in your iPhone's own settings.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
    }

    /// One setting on one line: what it is, what it is set to, and a menu to change it.
    ///
    /// `ViewThatFits` because at the largest text sizes the label and the answer cannot share a line,
    /// and the answer is the half that must not be cut -- someone checking what their text size is set
    /// to is not helped by "Larg…".
    private func menuRow<Options: View>(label: String, current: String, id: String,
                                        @ViewBuilder options: () -> Options) -> some View {
        Menu {
            options()
        } label: {
            ViewThatFits(in: .horizontal) {
                HStack {
                    Text(label).font(.ppBody).foregroundStyle(Theme.text)
                    Spacer(minLength: 12)
                    Text(current).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    LineIcon(name: .chevronDown, size: 14, stroke: 2.2, color: Theme.muted)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
                    HStack {
                        Text(current).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        LineIcon(name: .chevronDown, size: 14, stroke: 2.2, color: Theme.muted)
                    }
                }
            }
            .contentShape(Rectangle())
        }
        // The current choice in the text ink, never the brand blue: a brand colour is never a text colour.
        .tint(Theme.text)
        .accessibilityIdentifier(id)
        .accessibilityLabel("\(label), \(current)")
    }

    // MARK: Rows

    private func navRow<Destination: View>(icon: IconName, title: String, subtitle: String, id: String,
                                           @ViewBuilder destination: () -> Destination) -> some View {
        NavigationLink { destination() } label: {
            rowBody(icon: icon, title: title, subtitle: subtitle, trailing: .chevron)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(id)
    }

    private func rowBody(icon: IconName, title: String, subtitle: String, trailing: IconName) -> some View {
        Card(padding: 14) {
            HStack(spacing: 12) {
                ZStack {
                    Circle().fill(Theme.tintMark).frame(width: 40, height: 40)
                    LineIcon(name: icon, size: 19, stroke: 1.8, color: Theme.mark)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
                LineIcon(name: trailing, size: 14, stroke: 2, color: Theme.muted)
            }
        }
    }

    // MARK: Legal and contact

    private var legalCard: some View {
        VStack(spacing: 14) {
            if let privacy = LegalLinks.privacy {
                linkRow(icon: .lock, title: "Privacy policy", subtitle: "How your information is handled", url: privacy, id: "privacyLink")
            }
            if let terms = LegalLinks.terms {
                linkRow(icon: .shield, title: "Terms of use", subtitle: "The rules for using PrinterPilot", url: terms, id: "termsLink")
            }
            if let address = LegalLinks.supportEmail {
                linkRow(icon: .chat, title: "Contact us", subtitle: address, url: LegalLinks.mail(to: address), id: "contactLink")
            }
        }
        .alert("No mail app on this phone", isPresented: $noMailApp) {
            Button("Copy the address") { UIPasteboard.general.string = LegalLinks.supportEmail ?? "" }
            Button("OK", role: .cancel) {}
        } message: {
            Text("Write to \(LegalLinks.supportEmail ?? "") from any email app.")
        }
    }

    private func linkRow(icon: IconName, title: String, subtitle: String, url: URL, id: String) -> some View {
        // A LINK NOBODY TAKES IS NOT A DEAD TAP. With Mail deleted (or no mail app at all) a `mailto:` opens nothing and the
        // row did nothing either; now it says so and offers the address (found by the UX sweep).
        Button { openURL(url) { taken in if !taken && url.scheme == "mailto" { noMailApp = true } } } label: {
            rowBody(icon: icon, title: title, subtitle: subtitle, trailing: .chevron)
        }
            .buttonStyle(.plain)
            .accessibilityIdentifier(id)
    }

    // MARK: Advanced

    private var advancedRow: some View {
        Button { showAdvanced = true } label: {
            rowBody(icon: .plug, title: "Advanced", subtitle: "Connect to your hub by address", trailing: .chevron)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("advancedConnectButton")
    }
}
