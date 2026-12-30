import AuthenticationServices
import SwiftUI

/// The whole of connecting: sign in with Apple, then one tap. Used on first launch (Printers tab) and in Settings.
/// `onAdvanced` leads to the address-and-token entry, which is the way out when the hub cannot be found.
struct ConnectAccountCard: View {
    /// Apple's name parts as one line, or nil when it gave nothing. Someone who hides their name gets
    /// empty components, and that must read as "no name" rather than as an empty string pretending.
    static func readableName(_ parts: PersonNameComponents?) -> String? {
        guard let parts else { return nil }
        let s = PersonNameComponentsFormatter().string(from: parts)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return s.isEmpty ? nil : s
    }

    @EnvironmentObject private var app: AppModel
    @StateObject private var model = ConnectViewModel()
    @State private var accountMessage: String?
    var onDone: () -> Void = {}
    var onAdvanced: () -> Void = {}

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                SectionLabel("Connect to your printers")
                Text("Sign in so PrinterPilot knows whose printers these are. It finds the Mac that runs your hub on this Wi-Fi by itself.")
                    .font(.ppBody).foregroundStyle(Theme.darkGrey)
                statusLine
                if let message = model.message {
                    Text(message).font(.ppCaption).foregroundStyle(Theme.danger)
                        .accessibilityIdentifier("pairMessage")
                }
                if model.signedIn && model.needsChoice {
                    // Two Macs answered. This is the one time the customer is asked, and only because there is
                    // something to choose.
                    VStack(spacing: 8) {
                        ForEach(Array(model.hubs.enumerated()), id: \.offset) { i, hub in
                            Button(model.choiceTitles[i]) { Task { await model.setUp(hub: hub) } }
                                .ppSecondary()
                                .disabled(!model.canSetUp)
                                .accessibilityIdentifier("pairChooseHub\(i)")
                        }
                    }
                } else if model.signedIn {
                    Button(model.step == .connecting ? "Setting up…" : "Set up") { Task { await model.setUp() } }
                        .ppPrimary()
                        .disabled(!model.canSetUp)
                        .accessibilityIdentifier("pairSetUpButton")
                } else {
                    SignInWithAppleButton(.signIn) { request in
                        // ASK FOR THE NAME. This was an empty list, with a comment saying the hub needs "who, not an email
                        // address" -- true of the HUB, and the reason Settings could only show the user a URL where he
                        // expected to see himself. The name is for the CUSTOMER, not the hub. Email is still not asked for:
                        // nothing uses one, and collecting data with no purpose is how an app ends up holding what it cannot
                        // justify.
                        request.requestedScopes = [.fullName]
                        // Ties what Apple signs to this phone and that Mac, so nobody else can use it (`SignInTie`).
                        request.nonce = model.signInNonce
                    } onCompletion: { result in
                        switch result {
                        case .success(let auth):
                            if let c = auth.credential as? ASAuthorizationAppleIDCredential,
                               let data = c.identityToken, let token = String(data: data, encoding: .utf8) {
                                // APPLE GIVES THE NAME ONCE AND NEVER AGAIN -- only on the very
                                // first authorisation for this app. Not capturing it here means it is
                                // gone until the customer revokes PrinterPilot in their Apple ID
                                // settings and signs in afresh.
                                app.rememberAccount(identityToken: token)
                                model.signedIn(provider: "apple", identityToken: token,
                                               name: Self.readableName(c.fullName))
                            } else { model.signInFailed(cancelled: false) }
                        case .failure(let error):
                            model.signInFailed(cancelled: (error as? ASAuthorizationError)?.code == .canceled)
                        }
                    }
                    .signInWithAppleButtonStyle(.black)
                    .frame(height: 50)
                    .accessibilityIdentifier("signInWithAppleButton")
                }
                if model.search == .notFound || model.search == .blocked { fallback }
            }
        }
        .task {
            model.attach(settings: app.settings) { app.settingsChanged(); onDone() }
            await model.look()
        }
    }

    @ViewBuilder private var statusLine: some View {
        switch model.search {
        case .looking:
            HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Looking for your hub on this Wi-Fi…") }
                .font(.ppCaption).foregroundStyle(Theme.muted)
        case .found:
            Label(model.hubTitle ?? "Found \(model.hubs.count) Macs running PrinterPilot", systemImage: "checkmark.circle")
                .font(.ppCaption).foregroundStyle(Theme.success)
                .accessibilityIdentifier("pairFound")
        case .notFound:
            Text(ConnectViewModel.notFoundText).font(.ppCaption).foregroundStyle(Theme.muted)
                .accessibilityIdentifier("pairNotFound")
        case .blocked:
            Text(ConnectViewModel.blockedText).font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    /// Only after the search came up empty. Searching again is the first thing offered; an address is the last.
    private var fallback: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button("Look again") { Task { await model.look() } }
                .ppSecondary()
                .accessibilityIdentifier("pairLookAgain")
            // A phone that has lost its pairing and is not at home: the account finds the Mac through the relay.
            Button(app.isPairingByAccount ? "Looking…" : "Find my Mac through my account") {
                Task {
                    switch await app.pairByAccount() {
                    case .paired: accountMessage = nil; onDone()
                    case .cancelled: accountMessage = nil
                    case .problem(let m): accountMessage = m
                    }
                }
            }
            .ppSecondary()
            .disabled(app.isPairingByAccount)
            .accessibilityIdentifier("pairByAccountButton")
            if let accountMessage {
                Text(accountMessage).font(.ppCaption).foregroundStyle(Theme.danger)
                    .accessibilityIdentifier("pairByAccountMessage")
            }
            Button("Connect by address instead") { onAdvanced() }
                .font(.ppCaption).foregroundStyle(Theme.muted)
                .accessibilityIdentifier("pairShowAdvanced")
            // A phone that is NOT on the Mac's Wi-Fi can still pair with a code, so this is not hidden behind being
            // at home. The same two-step path Settings uses (look up, then pair); nothing new on the wire.
            //
            // WHAT THE TRUST CHOICE DEFENDS AGAINST, SO NOBODY REVIEWS IT AGAINST A MODEL IT NEVER CLAIMED. The
            // phone gets the Mac's keys from the relay, so a relay that substituted its own keys could stand in for
            // the Mac to this phone. The ten-character comparison catches that; it is offered, not forced, because
            // there may be nothing to compare with. We run the relay and our bar is accidents (a stale or wrong
            // entry), not a malicious relay. It does NOT defend against a hostile relay operator.
            EnterPairCodeCard(onDone: onDone, firstConnect: true)
        }
    }
}
