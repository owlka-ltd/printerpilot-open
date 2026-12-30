import SwiftUI

/// For a phone with no Mac yet (a second phone, a household member, a phone never on the home network): type the 12
/// characters another phone is showing. Lives in the existing connection screen, not a new one.
struct EnterPairCodeCard: View {
    @EnvironmentObject private var app: AppModel
    var onDone: () -> Void = {}
    /// The phone has never been connected to any Mac, so there is no "phone that is already connected" to read a code
    /// from; the words say where the code comes from on the Mac instead of sending the customer to a phone they lack.
    var firstConnect = false
    @State private var code = ""
    @State private var busy = false
    @State private var message: String?
    /// Held between the lookup and the pairing, so the customer gets to compare the two screens
    /// BEFORE the one-time secret is sent. See `AppModel.PairCandidate` for why that order matters.
    @State private var candidate: AppModel.PairCandidate?

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                SectionLabel("Have a code?")
                if let candidate {
                    checkStep(candidate)
                } else {
                    codeStep
                }
                if let message { Text(message).font(.ppCaption).foregroundStyle(Theme.danger) }
            }
        }
    }

    private var codeStep: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(firstConnect
                 ? "If you have a pairing code for your Mac, type the 12 characters here."
                 : "Open PrinterPilot on a phone that is already connected, go to Settings, and choose \"Show a code for another phone\". Type the 12 characters here.")
                .font(.ppCaption).foregroundStyle(Theme.darkGrey)
            TextField("ABCD-EFGH-JKMN", text: $code)
                .font(.ppBody)
                .textInputAutocapitalization(.characters).autocorrectionDisabled()
                .padding(.horizontal, 14).padding(.vertical, 12)
                .background(Capsule().fill(Theme.chartSurface))
                .accessibilityIdentifier("pairCodeField")
            Button(busy ? "Checking…" : "Connect") {
                Task {
                    busy = true; message = nil
                    switch await app.lookUpPairCode(code) {
                    case .success(let c): candidate = c
                    case .failure(let e): message = e.message
                    }
                    busy = false
                }
            }
            .ppPrimary()
            .disabled(busy || code.trimmingCharacters(in: .whitespaces).isEmpty)
            .accessibilityIdentifier("pairCodeConnect")
        }
    }

    /// The comparison. Plain words, because the customer has to know what they are looking at and what
    /// a mismatch means — a code they cannot interpret is a code they will tap past.
    private func checkStep(_ candidate: AppModel.PairCandidate) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            // Wording comes from `SafetyCodeCopy` so it can be tested without a UI test. In
            // particular `instruction` DOES NOT PROMISE THE OTHER PHONE IS SHOWING ANYTHING -- this
            // phone cannot know that -- and `ifNothingToCompare` names the case where it is not.
            let copy = SafetyCodeCopy.checking()
            Text(copy.title)
                .font(.ppCaption).foregroundStyle(Theme.darkGrey)
            Text(candidate.keyFingerprint)
                .font(.ppTitle).foregroundStyle(Theme.text).textSelection(.enabled)
                .accessibilityIdentifier("pairKeyFingerprint")
            Text(copy.instruction)
                .font(.ppCaption).foregroundStyle(Theme.muted)
            Text(copy.ifNothingToCompare)
                .font(.ppCaption).foregroundStyle(Theme.darkGrey)
                .accessibilityIdentifier("pairFingerprintAbsentHint")
            Button(busy ? "Connecting…" : "They match, connect") {
                Task {
                    busy = true; message = nil
                    let problem = await app.pairAfterCheckingFingerprint(candidate)
                    busy = false
                    if let problem { message = problem; self.candidate = nil } else { onDone() }
                }
            }
            .ppPrimary()
            .disabled(busy)
            .accessibilityIdentifier("pairFingerprintConfirm")
            Button("They are different") {
                self.candidate = nil
                code = ""
                message = "Nothing was sent to your Mac. Ask for a new code and try again."
            }
            .ppSecondary()
            .disabled(busy)
            .accessibilityIdentifier("pairFingerprintReject")
        }
    }
}

/// On a phone that is already connected: shows a code a second phone can type. The code is made by the Mac and works
/// once, for 15 minutes.
struct ShowPairCodeCard: View {
    @EnvironmentObject private var app: AppModel
    @State private var busy = false
    @State private var info: AppModel.PairingCodeInfo?
    @State private var message: String?

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                SectionLabel("Another phone")
                if let info {
                    Text(info.code).font(.ppTitle).foregroundStyle(Theme.text).textSelection(.enabled)
                        .accessibilityIdentifier("pairCodeShown")
                    Text("Type this on the other phone. It works once and expires in 15 minutes.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                    // The Mac's own name for its keys. The other phone receives those keys through the relay and works
                    // out the same ten characters, so comparing the two screens is what catches a relay that substituted
                    // its own keypair. Absent on a hub too old to send it — in which case nothing is shown rather than
                    // something reassuring. THE ABSENT CASE IS NAMED, not left blank. The other phone always asks the
                    // customer to compare ten characters, so blank space here is the one outcome that teaches them to tap
                    // past the check. Absence has exactly one cause -- a hub older than this field, which the user's own
                    // Mac IS on the day build 13 reaches his phone, because the hub updates separately from the app --
                    // and it is actionable, so it is said plainly.
                    //
                    // Both branches come from `SafetyCodeCopy.showing`, which `SafetyCodeCopyTests`
                    // drives directly. Until that existed this was the only part of the safety check
                    // with no test, and the independent reviewer read it as still broken after it was
                    // fixed -- an untested string is a string nobody can confirm.
                    let copy = SafetyCodeCopy.showing(fingerprint: info.keyFingerprint)
                    Text(copy.title).font(.ppCaption).foregroundStyle(Theme.darkGrey).padding(.top, 4)
                    if let shown = copy.fingerprint {
                        Text(shown).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                            .accessibilityIdentifier("pairCodeFingerprint")
                    }
                    Text(copy.body)
                        .font(.ppCaption)
                        .foregroundStyle(copy.needsAction ? Theme.danger : Theme.muted)
                        .accessibilityIdentifier(copy.needsAction ? "pairCodeNoFingerprint" : "pairCodeFingerprintHint")
                }
                if let message { Text(message).font(.ppCaption).foregroundStyle(Theme.danger) }
                Button(busy ? "Making a code…" : "Show a code for another phone") {
                    Task {
                        busy = true; message = nil
                        switch await app.requestPairingCode() {
                        case .success(let i): info = i
                        case .failure(let e): info = nil; message = e.message
                        }
                        busy = false
                    }
                }
                .ppSecondary()
                .disabled(busy)
                .accessibilityIdentifier("showPairCode")
            }
        }
    }
}
