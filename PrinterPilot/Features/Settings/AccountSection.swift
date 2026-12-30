import SwiftUI

/// "Your account": who PrinterPilot is connected as, and the way to sign in, sign out or delete the account.
///
/// ACCOUNTS SEAM (pp4-accounts). Sign-in itself is being built on that branch and is NOT built here. Two places
/// are marked for it:
///   1. `signedOut`: today it opens the existing "connect by address" screen, which is the only way in on main.
///      When sign-in with Apple lands, show its connect card here instead.
///   2. `AccountActions.deleteAccount()` (AccountActions.swift): release the account on the hub there.
/// Everything else on this card works today.
struct AccountSection: View {
    let actions: AccountActions
    /// Opens the connect-by-address screen (`ConnectionSettingsView`).
    let onConnect: () -> Void

    @EnvironmentObject private var app: AppModel
    @State private var confirmSignOut = false
    @State private var deleting = false
    /// What the delete managed to do, raised as an alert once the sheet is gone. Nil means nothing to say.
    @State private var deleted: AccountDeleteOutcome?
    /// Held while the sheet is still on screen, because that is too early to raise an alert.
    @State private var pendingOutcome: AccountDeleteOutcome?

    private var connected: Bool { app.isConfigured && !app.usingDemoHub }

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                SectionLabel("Your account")
                if connected { signedIn } else { signedOut }
                Divider().overlay(Theme.border)
                Button { deleting = true } label: {
                    Text("Delete my account").font(.ppBodyMedium).foregroundStyle(Theme.danger)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .accessibilityIdentifier("deleteAccountButton")
            }
        }
        // SET FROM `onDismiss`, NOT FROM INSIDE THE SHEET. The sheet reports its outcome into
        // `pendingOutcome`, and the alert is only raised once the sheet has actually gone. An alert raised
        // while the sheet is still dismissing can be dropped by SwiftUI, and dropped here it would take the
        // whole point with it: the customer would be told nothing at all about what was deleted.
        .sheet(isPresented: $deleting, onDismiss: { deleted = pendingOutcome; pendingOutcome = nil }) {
            DeleteAccountView(actions: actions) { pendingOutcome = $0 }
        }
        .alert("Done", isPresented: Binding(get: { deleted != nil }, set: { if !$0 { deleted = nil } })) {
            Button("OK") { deleted = nil }
        } message: {
            // The outcome's OWN words. "Your account is deleted" and "this phone has been cleared, your Mac had
            // no account of yours" are different facts, and only the hub's answer says which one happened.
            Text(deleted?.message ?? "")
        }
        .confirmationDialog("Sign out?", isPresented: $confirmSignOut, titleVisibility: .visible) {
            Button("Sign out", role: .destructive) { actions.signOut() }
            Button("Stay signed in", role: .cancel) {}
        } message: {
            Text("This phone will forget your hub. Your printers, files and recordings stay on your Mac, and you can sign in again any time.")
        }
    }

    @ViewBuilder private var signedIn: some View {
        VStack(alignment: .leading, spacing: 4) {
            // WHO, THEN WHICH MAC. It was showing the hub's URL under the word "Signed in", which answers a
            // question nobody asked and dodges the one they did.
            //
            // The app had never ASKED Apple for a name -- the sign-in requested no scopes at all -- so
            // there was nothing to show. It asks now. But Apple hands the name over on the FIRST
            // authorisation only, so anyone who signed in before this change has no name stored and
            // cannot get one back without revoking the app in their Apple ID settings. That is said
            // plainly here rather than left as a blank where a name should be.
            Text(app.settings.signedInName.isEmpty ? "Signed in with Apple" : app.settings.signedInName)
                .font(.ppBodyMedium).foregroundStyle(Theme.text)
                .accessibilityIdentifier("signedInName")
            if app.settings.signedInName.isEmpty {
                // THE INSTRUCTION HAS TO ACTUALLY WORK. This said "sign out and sign in again", which
                // does nothing: Apple returns the name only on the FIRST authorisation and keeps
                // returning nil afterwards, however many times you sign out. Someone would follow it,
                // get the same blank, and trust the next sentence less. An instruction that fails is
                // worse than none.
                Text("PrinterPilot didn't ask Apple for your name when you signed in, and Apple only "
                     + "offers it once. To show it: iPhone Settings, your name at the top, Sign-In & "
                     + "Security, Sign in with Apple, PrinterPilot, Stop using — then sign in here again.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("Your printers are on \(app.settings.hubName.isEmpty ? app.settings.address : app.settings.hubName)")
                .font(.ppCaption).foregroundStyle(Theme.muted)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("accountSignedIn")
        Button("Sign out") { confirmSignOut = true }
            .ppSecondary()
            .accessibilityIdentifier("signOutButton")
    }

    // ACCOUNTS SEAM: replace this body with the sign-in card from pp4-accounts when it lands.
    @ViewBuilder private var signedOut: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(app.usingDemoHub ? "Using the demo" : "Not signed in").font(.ppBodyMedium).foregroundStyle(Theme.text)
            Text(app.usingDemoHub ? "You are looking at made-up printers. Sign in to see your own."
                                  : "Sign in to see your own printers.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("accountSignedOut")
        Button("Sign in") { onConnect() }
            .ppPrimary()
            .accessibilityIdentifier("signInButton")
    }
}

/// The deliberate way out. It says what is lost, in plain words, and the red button stays dead until the customer
/// has typed the word DELETE. Apple requires an app that lets someone make an account to let them delete it here.
struct DeleteAccountView: View {
    let actions: AccountActions
    /// Told what was actually deleted, once. The sheet closes on success, so there is nowhere in HERE to say
    /// it -- and what happened is not always the same thing, so the screen behind must not guess.
    var onDeleted: (AccountDeleteOutcome) -> Void = { _ in }
    @Environment(\.dismiss) private var dismiss
    @State private var confirmation = DeleteConfirmation()
    @State private var working = false
    @State private var failure: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Card {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("This can't be undone").font(.ppTitle).foregroundStyle(Theme.danger)
                            Text("Deleting your account will:").font(.ppBody).foregroundStyle(Theme.text)
                            bullet("Sign you out, and make this phone forget your hub.")
                            bullet("Put your look, text size and notification choices back to how a new install starts.")
                            Text("It will not touch your printers, your Library files, your recordings or your AI keys. Those stay on your Mac.")
                                .font(.ppBody).foregroundStyle(Theme.muted)
                            Text("After this, you would sign in again to use PrinterPilot with your hub.")
                                .font(.ppBody).foregroundStyle(Theme.muted)
                        }
                    }
                    Card {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("To go ahead, type \(DeleteConfirmation.word) below.").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            TextField(DeleteConfirmation.word, text: $confirmation.typed)
                                .font(.ppBody)
                                .textInputAutocapitalization(.characters).autocorrectionDisabled()
                                .padding(.horizontal, 14).padding(.vertical, 12)
                                .background(Capsule().fill(Theme.chartSurface))
                                .accessibilityIdentifier("deleteConfirmField")
                        }
                    }
                    if let failure {
                        Text(failure).font(.ppCaption).foregroundStyle(Theme.danger).accessibilityIdentifier("deleteFailure")
                    }
                    Button(working ? "Deleting…" : "Delete my account") { Task { await run() } }
                        .ppDanger()
                        .disabled(!confirmation.isConfirmed || working)
                        .accessibilityIdentifier("confirmDeleteButton")
                    Button("Keep my account") { dismiss() }
                        .ppSecondary()
                        .accessibilityIdentifier("cancelDeleteButton")
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Delete account")
            .navigationBarTitleDisplayMode(.inline)
        }
        .interactiveDismissDisabled(working)
    }

    private func bullet(_ text: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Text("•").font(.ppBody).foregroundStyle(Theme.muted)
            Text(text).font(.ppBody).foregroundStyle(Theme.text)
        }
    }

    private func run() async {
        // The button is disabled unless the word was typed; checked again here so no other path can skip it.
        guard confirmation.isConfirmed else { return }
        working = true
        // Cleared before the attempt, not after it. The previous failure stayed on screen for the whole of the
        // retry, so a customer watching a spinner under a red sentence could not tell whether they were reading
        // this attempt's answer or the last one's.
        failure = nil
        defer { working = false }
        do {
            onDeleted(try await actions.deleteAccount())
            dismiss()
        } catch let e as AccountDeleteError {
            // Shown verbatim. Each case already says what happened AND what to do about it, and the old wrapper
            // ("Your account was not deleted. … You can try again.") both repeated that and was wrong for one
            // case: trying again does nothing for a Mac whose app is too old to be released, which needs an
            // update on the Mac first. Telling someone to retry something that cannot work is a worse failure
            // than saying nothing.
            failure = e.errorDescription
        } catch {
            failure = "Your account was not deleted. \((error as? HubError)?.message ?? error.localizedDescription) You can try again."
        }
    }
}
