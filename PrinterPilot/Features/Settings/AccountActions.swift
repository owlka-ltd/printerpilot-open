import Foundation

/// What signing out and deleting an account actually DO. Settings only talks to this, so the sign-in work on
/// `pp4-accounts` can supply a version that also releases the account on the hub without Settings being rewritten.
///
/// SIGN-IN HAS LANDED, so the seam this file used to describe is FILLED IN. The hub records an owner for the
/// customer's account, and Apple requires that deleting an account in the app actually deletes it. So
/// `deleteAccount()` releases the account on the hub FIRST and only wipes this phone if the hub either did
/// that, or told us there was nothing of theirs on it. A hub that cannot be reached changes nothing, so the
/// customer can try again rather than being signed out of an account that still exists and that they can no
/// longer reach in order to delete.
@MainActor
protocol AccountActions: AnyObject {
    func signOut()
    @discardableResult func deleteAccount() async throws -> AccountDeleteOutcome
}

/// What a delete actually managed to do, so the screen can say that and not more.
///
/// It exists because "deleted" is two different facts. If the hub released the account, it is gone from the
/// Mac too. If the hub said there is no account of yours here -- a token made by hand, a revoked token,
/// someone else's Mac -- then this phone is cleared and we CANNOT KNOW whether that Mac still names the
/// customer as its owner. Reporting both as "your account was deleted" would be the second one lying.
enum AccountDeleteOutcome: Equatable {
    /// The hub released the account: it is gone there and here.
    case accountAndThisPhone
    /// This phone is cleared, and a Mac WAS asked: it had no account of theirs for us to release.
    case thisPhoneAndNoAccountThere
    /// This phone is cleared and NO MAC WAS ASKED, because none was connected.
    case thisPhoneOnly

    var message: String {
        switch self {
        case .accountAndThisPhone:
            return "Your account is deleted. Your Mac no longer has it, and this phone has been cleared."
        case .thisPhoneAndNoAccountThere:
            return "Everything on this phone has been cleared. Your Mac did not have an account of yours for "
                + "us to delete. If you think it still does, sign in on it and delete from there."
        case .thisPhoneOnly:
            // SEPARATE FROM THE CASE ABOVE, and that separation is the point. A review found the merged
            // wording said "Your Mac had no account of yours to delete" on a path where NO MAC WAS EVER
            // CONTACTED -- a statement about a machine we never spoke to, which is the same defect as
            // claiming a request was cancelled when nobody could confirm it.
            return "Everything on this phone has been cleared. It wasn't connected to a Mac, so there was "
                + "nothing else to delete."
        }
    }
}

/// Why a delete did not happen, in the customer's words. Thrown rather than returned so no caller can treat a
/// failure as a success by ignoring a value -- the screen has to show one of these or the delete went through.
enum AccountDeleteError: LocalizedError, Equatable {
    /// The hub answered and said no.
    case refused(String)
    /// The hub could not be reached, so the account still exists.
    case hubUnreachable(String)
    /// An older hub that has no way to be released from a phone.
    case hubTooOld

    var errorDescription: String? {
        switch self {
        case .refused(let why): return why
        case .hubUnreachable(let why):
            return "Your Mac couldn't be reached, so your account has NOT been deleted (\(why)). "
                + "Nothing on this phone has changed. Try again when your Mac is awake and on the same network."
        case .hubTooOld:
            return "The PrinterPilot app on your Mac is too old to delete an account. Update it on the Mac, then try again."
        }
    }
}

/// The one real implementation, over the app's own state.
@MainActor
final class PhoneAccountActions: AccountActions {
    private let app: AppModel
    private let appearance: AppearancePrefs
    private let releaser: HubReleaser

    init(app: AppModel, appearance: AppearancePrefs, releaser: HubReleaser = HTTPHubReleaser()) {
        self.app = app
        self.appearance = appearance
        self.releaser = releaser
    }

    func signOut() {
        app.settings.clear()
        app.settingsChanged()
    }

    @discardableResult
    func deleteAccount() async throws -> AccountDeleteOutcome {
        // THE HUB GOES FIRST, AND ITS ANSWER DECIDES. `POST /v1/release` frees the hub for the account that owns
        // it, which is what makes "delete my account" true rather than "sign this phone out and leave the account
        // behind". Doing it first matters: if it is done after the local wipe, a hub that was asleep leaves a
        // customer with no saved address and no token, so they cannot reach the account they asked to delete and
        // the only route left is the command line on the Mac.
        //
        // An unconfigured phone has nothing to release and is not an error: there is no account on any hub to
        // delete, and the local reset below is the whole of what "delete" can mean. It reports `thisPhoneOnly`,
        // which is a SEPARATE outcome from the hub-said-no one, because no Mac was contacted and a sentence
        // about what a Mac did or did not have would be a fact we invented.
        var outcome = AccountDeleteOutcome.thisPhoneOnly
        if app.settings.isConfigured {
            switch await releaser.release(address: app.settings.address, token: app.settings.token) {
            case .released:
                outcome = .accountAndThisPhone
            case .noAccountHere:
                // THE HUB HAS ANSWERED, AND THE ANSWER IS THERE IS NOTHING OF YOURS HERE: a token made by
                // hand on the Mac, a token that has been revoked, or someone else's Mac. Refusing here used
                // to leave a hand-paired phone PERMANENTLY unable to finish a delete, with nothing on screen
                // saying to sign out first -- which is the Apple requirement failing in the one case where
                // the hub is certain there is nothing to delete.
                //
                // So the local wipe goes ahead. The claim stays honest: `thisPhoneAndNoAccountThere` says
                // this phone was cleared and does NOT say an account was deleted on a Mac, because for a
                // revoked token we cannot know whether that Mac still names the customer as its owner.
                outcome = .thisPhoneAndNoAccountThere
            case .refused(let why):
                throw AccountDeleteError.refused(why)
            case .unreachable(let why):
                throw AccountDeleteError.hubUnreachable(why)
            case .tooOld:
                throw AccountDeleteError.hubTooOld
            }
        }
        signOut()
        appearance.resetToDefaults()
        await app.resetAfterAccountDelete()
        return outcome
    }
}

/// The typed confirmation for deleting an account. A button alone is too easy to hit by accident, so the customer
/// has to type the word. Kept as plain logic so the rule is tested directly.
struct DeleteConfirmation {
    static let word = "DELETE"

    var typed = ""

    /// True only when the customer has typed the word (any capitals, stray spaces ignored).
    var isConfirmed: Bool {
        typed.trimmingCharacters(in: .whitespacesAndNewlines).caseInsensitiveCompare(Self.word) == .orderedSame
    }
}
