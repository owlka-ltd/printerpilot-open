import SwiftUI
import XCTest
import WebKit
@testable import PrinterPilot

// The Settings screen (pp4-settings). What is pinned, and the change that turns each test red (each mutant was
// applied on a scratch copy, watched to fail, and restored; see the report):
//   * the look and text-size choices survive a relaunch, default to the phone's own, and never leave the system's
//     Dynamic Type range;
//   * deleting an account needs the word typed, and really forgets the hub and the saved choices;
//   * the AI helpers screen shows what the hub has, sends a key to the hub once and never shows it again;
//   * the legal and contact links are settings: blank or not a web page means no row.

// MARK: - Look and text size

@MainActor
final class AppearancePrefsTests: XCTestCase {
    private func suite() -> UserDefaults {
        let d = UserDefaults(suiteName: "pp-appearance-\(UUID().uuidString)")!
        return d
    }

    /// A fresh install follows the phone on both counts.
    /// MUTANT: default `.system` -> `.dark` in `AppearancePrefs.init`.
    func testAFreshInstallFollowsThePhone() {
        let p = AppearancePrefs(defaults: suite(), arguments: [])
        XCTAssertEqual(p.appearance, .system)
        XCTAssertEqual(p.textSize, .standard)
        XCTAssertNil(p.appearance.colorScheme, "no override: the phone decides")
    }

    /// The choice is still there after the app is started again: a second instance over the same store.
    /// MUTANT: remove the `defaults.set` in the `appearance` didSet (or the `textSize` one).
    func testTheChoiceSurvivesARelaunch() {
        let d = suite()
        let first = AppearancePrefs(defaults: d, arguments: [])
        first.appearance = .dark
        first.textSize = .larger
        let relaunched = AppearancePrefs(defaults: d, arguments: [])
        XCTAssertEqual(relaunched.appearance, .dark)
        XCTAssertEqual(relaunched.textSize, .larger)
    }

    /// A stored value this build does not know (an older or newer build wrote it) falls back to the phone's own.
    /// MUTANT: an unknown stored appearance becomes `.dark` instead of `.system` (`.map { AppearanceChoice(rawValue: $0) ?? .dark }`).
    func testAnUnknownStoredValueFallsBackToThePhone() {
        let d = suite()
        d.set("sepia", forKey: AppearancePrefs.appearanceKey)
        d.set("huge", forKey: AppearancePrefs.textSizeKey)
        let p = AppearancePrefs(defaults: d, arguments: [])
        XCTAssertEqual(p.appearance, .system)
        XCTAssertEqual(p.textSize, .standard)
    }

    /// `--reset-ui-state` (UI tests only) clears the choices, so one test's Dark does not leak into the next.
    /// MUTANT: delete the `arguments.contains("--reset-ui-state")` block.
    func testResetUIStateClearsTheChoices() {
        let d = suite()
        let first = AppearancePrefs(defaults: d, arguments: [])
        first.appearance = .dark
        let again = AppearancePrefs(defaults: d, arguments: ["--reset-ui-state"])
        XCTAssertEqual(again.appearance, .system)
    }

    /// MUTANT: swap `.light` and `.dark` in `AppearanceChoice.colorScheme`.
    func testEachChoiceMapsToTheRightScheme() {
        XCTAssertEqual(AppearanceChoice.light.colorScheme, .light)
        XCTAssertEqual(AppearanceChoice.dark.colorScheme, .dark)
        XCTAssertNil(AppearanceChoice.system.colorScheme)
    }

    /// "Same as my phone" changes nothing, whatever size the phone is at.
    /// MUTANT: give `.standard` a step of 1.
    func testStandardTextSizeIsTheSystemsOwn() {
        for size in DynamicTypeSize.allCases { XCTAssertEqual(TextSizeChoice.standard.apply(to: size), size) }
    }

    /// The choices are steps along iOS's own Dynamic Type scale, one and two either side of the phone's size.
    /// MUTANT: make `.larger` jump to `.accessibility3` instead of one step.
    func testLargerAndSmallerAreStepsAlongTheSystemScale() {
        XCTAssertEqual(TextSizeChoice.larger.apply(to: .large), .xLarge)
        XCTAssertEqual(TextSizeChoice.largest.apply(to: .large), .xxLarge)
        XCTAssertEqual(TextSizeChoice.smaller.apply(to: .large), .medium)
        // A phone already set to a big size keeps it and goes further from there.
        XCTAssertEqual(TextSizeChoice.larger.apply(to: .accessibility1), .accessibility2)
    }

    /// Never past either end of the system's range, so the app cannot ask for a size iOS does not have.
    /// MUTANT: remove the `min`/`max` clamp in `TextSizeChoice.apply`.
    func testTextSizeNeverLeavesTheSystemRange() {
        XCTAssertEqual(TextSizeChoice.largest.apply(to: .accessibility5), .accessibility5)
        XCTAssertEqual(TextSizeChoice.larger.apply(to: .accessibility5), .accessibility5)
        XCTAssertEqual(TextSizeChoice.smaller.apply(to: .xSmall), .xSmall)
    }
}

// MARK: - Deleting an account

final class DeleteConfirmationTests: XCTestCase {
    /// Only the word DELETE opens the button; anything else, including a sentence that contains it, does not.
    /// MUTANT: `isConfirmed` returns `!typed.isEmpty`.
    func testOnlyTheWordConfirms() {
        var c = DeleteConfirmation()
        XCTAssertFalse(c.isConfirmed, "nothing typed")
        for wrong in ["d", "DELET", "delete my account", "yes", "DELETED", "remove"] {
            c.typed = wrong
            XCTAssertFalse(c.isConfirmed, "\(wrong) must not confirm")
        }
        for right in ["DELETE", "delete", " Delete ", "DeLeTe\n"] {
            c.typed = right
            XCTAssertTrue(c.isConfirmed, "\(right) should confirm")
        }
    }
}

@MainActor
final class AccountActionsTests: XCTestCase {
    private func connectedApp() throws -> (AppModel, AppearancePrefs) {
        let settings = HubSettings(defaults: UserDefaults(suiteName: "pp-acct-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        settings.address = "mini.local"
        try settings.setToken("pair-token")
        XCTAssertTrue(settings.isConfigured, "the setup really is signed in")
        let app = AppModel(hub: MockHub(ticking: false), settings: settings)
        let look = AppearancePrefs(defaults: UserDefaults(suiteName: "pp-look-\(UUID().uuidString)")!, arguments: [])
        look.appearance = .dark
        look.textSize = .largest
        return (app, look)
    }

    /// Deleting really forgets the hub (address AND the token in the Keychain) and puts the saved choices back.
    /// MUTANT: remove `signOut()` from `deleteAccount()`; or remove `appearance.resetToDefaults()`; or remove
    /// `app.prefs.resetToDefaults()`.
    func testDeleteReallyDeletes() async throws {
        let (app, look) = try connectedApp()
        app.prefs.set(.printStarted, true)
        XCTAssertTrue(app.prefs.isOn(.printStarted))
        let releaser = StubReleaser(.released)
        let actions = PhoneAccountActions(app: app, appearance: look, releaser: releaser)

        try await actions.deleteAccount()

        XCTAssertEqual(releaser.calls.count, 1, "the account must be released on the hub, not just forgotten here")
        XCTAssertEqual(releaser.calls.first?.address, "mini.local")
        XCTAssertEqual(releaser.calls.first?.token, "pair-token")

        XCTAssertFalse(app.settings.isConfigured)
        XCTAssertEqual(app.settings.token, "", "the pair token is gone from the Keychain")
        XCTAssertEqual(app.settings.address, "")
        XCTAssertEqual(look.appearance, .system)
        XCTAssertEqual(look.textSize, .standard)
        XCTAssertFalse(app.prefs.isOn(.printStarted), "notification choices are back to a fresh install's")
    }

    /// Signing out forgets the hub but is NOT a delete: the customer's look choices stay.
    /// MUTANT: make `signOut()` call `appearance.resetToDefaults()`.
    func testSignOutKeepsTheLookButForgetsTheHub() throws {
        let (app, look) = try connectedApp()
        PhoneAccountActions(app: app, appearance: look).signOut()
        XCTAssertFalse(app.settings.isConfigured)
        XCTAssertEqual(look.appearance, .dark)
        XCTAssertEqual(look.textSize, .largest)
    }

    /// A HUB THAT COULD NOT BE REACHED MUST LEAVE EVERYTHING ALONE. This is the one that matters, and getting it
    /// the wrong way round is worse than not deleting at all: wipe first and a customer whose Mac was asleep has
    /// no address and no token, so they cannot reach the account they asked to delete and the only way back is
    /// the command line on their Mac. They must be able to simply try again.
    ///
    /// MUTANT: move `signOut()` above the release, or swallow the error instead of throwing it.
    func testAHubThatCannotBeReachedDeletesNothingAndSaysSo() async throws {
        let (app, look) = try connectedApp()
        app.prefs.set(.printStarted, true)
        let actions = PhoneAccountActions(app: app, appearance: look,
                                          releaser: StubReleaser(.unreachable("The Mac is asleep.")))
        do {
            try await actions.deleteAccount()
            XCTFail("an unreachable hub must not report a deleted account")
        } catch let e as AccountDeleteError {
            XCTAssertEqual(e, .hubUnreachable("The Mac is asleep."))
            let said = try XCTUnwrap(e.errorDescription)
            XCTAssertTrue(said.contains("has NOT been deleted"), said)
        }
        XCTAssertTrue(app.settings.isConfigured, "the phone is still signed in, so they can try again")
        XCTAssertEqual(app.settings.token, "pair-token")
        XCTAssertEqual(look.appearance, .dark, "their look choices were not reset by a delete that did not happen")
        XCTAssertTrue(app.prefs.isOn(.printStarted))
    }

    /// The hub answering "no" is the hub's decision and its words, not ours to paraphrase or override.
    /// MUTANT: turn a `.refused` into a local wipe, or replace the hub's reason with our own sentence.
    func testAHubThatRefusesIsReportedInItsOwnWordsAndNothingIsWiped() async throws {
        let (app, look) = try connectedApp()
        let actions = PhoneAccountActions(app: app, appearance: look,
                                          releaser: StubReleaser(.refused("That Mac belongs to another account.")))
        do {
            try await actions.deleteAccount()
            XCTFail("a refusal must not report a deleted account")
        } catch let e as AccountDeleteError {
            XCTAssertEqual(e, .refused("That Mac belongs to another account."))
            XCTAssertEqual(e.errorDescription, "That Mac belongs to another account.")
        }
        XCTAssertTrue(app.settings.isConfigured)
        XCTAssertEqual(look.appearance, .dark)
    }

    /// An older hub with no release route: say which thing to update, on which machine.
    /// MUTANT: map `.tooOld` onto a success.
    func testAnOlderHubSaysWhatToUpdate() async throws {
        let (app, look) = try connectedApp()
        let actions = PhoneAccountActions(app: app, appearance: look, releaser: StubReleaser(.tooOld))
        do {
            try await actions.deleteAccount()
            XCTFail("a hub with no release route has not deleted anything")
        } catch let e as AccountDeleteError {
            XCTAssertEqual(e, .hubTooOld)
            XCTAssertTrue(try XCTUnwrap(e.errorDescription).contains("on the Mac"))
        }
        XCTAssertTrue(app.settings.isConfigured)
    }

    /// A PHONE PAIRED BY HAND MUST STILL BE ABLE TO FINISH A DELETE. This was found in review and it is the
    /// Apple requirement failing: a token made on the Mac with `pair-app` is not an account sign-in, so the hub
    /// answers 403 to a release. Treating that as a refusal left such a phone PERMANENTLY unable to delete,
    /// with nothing on screen saying to sign out first. The hub is certain there is nothing of theirs to
    /// release, so the local wipe goes ahead.
    ///
    /// MUTANT: fold `.noAccountHere` back into `.refused`, or report it as `.accountAndThisPhone`.
    func testAPhoneWithNoAccountOnThatMacIsStillDeletedAndIsNotToldItsAccountWasDeleted() async throws {
        let (app, look) = try connectedApp()
        app.prefs.set(.printStarted, true)
        let actions = PhoneAccountActions(app: app, appearance: look,
                                          releaser: StubReleaser(.noAccountHere("That Mac belongs to another account.")))

        let outcome = try await actions.deleteAccount()

        XCTAssertEqual(outcome, .thisPhoneAndNoAccountThere, "a Mac WAS asked, and said it had no account of theirs")
        XCTAssertFalse(app.settings.isConfigured, "the phone really is cleared, so they are not stuck")
        XCTAssertEqual(app.settings.token, "")
        XCTAssertEqual(look.appearance, .system)
        XCTAssertFalse(app.prefs.isOn(.printStarted))
        // AND IT MUST NOT CLAIM AN ACCOUNT WAS DELETED. For a revoked token we cannot know whether that Mac
        // still names the customer as its owner, so saying "your account is deleted" would be inventing it.
        XCTAssertFalse(outcome.message.contains("Your account is deleted"), outcome.message)
        XCTAssertTrue(outcome.message.contains("cleared"), outcome.message)
    }

    /// A released account IS gone from the Mac, so this is the one case allowed to say so.
    /// MUTANT: report `.released` as either of the this-phone-only outcomes.
    func testAReleasedAccountIsTheOnlyOneToldItWasDeleted() async throws {
        let (app, look) = try connectedApp()
        let outcome = try await PhoneAccountActions(app: app, appearance: look,
                                                    releaser: StubReleaser(.released)).deleteAccount()
        XCTAssertEqual(outcome, .accountAndThisPhone)
        XCTAssertTrue(outcome.message.contains("Your account is deleted"), outcome.message)
    }

    /// `interpret` is where a status becomes an outcome, and getting 401/403 wrong here is what blocked the
    /// delete. 404-with-no-reason and 405 stay "too old", because an older hub has no release route at all.
    /// MUTANT: map 401 or 403 back to `.refused`; or map 404-with-no-reason to `.noAccountHere`.
    func testTheReleaseStatusesThatMeanThereIsNoAccountHere() {
        func interpret(_ status: Int, _ json: String = "{}") -> ReleaseOutcome {
            HTTPHubReleaser.interpret(status: status, body: Data(json.utf8))
        }
        guard case .noAccountHere = interpret(401) else { return XCTFail("401 means this phone is signed out") }
        guard case .noAccountHere = interpret(403, #"{"reason":"Not your Mac."}"#) else {
            return XCTFail("403 means the caller does not own that hub, so has no account on it")
        }
        XCTAssertEqual(interpret(405), .tooOld)
        XCTAssertEqual(interpret(404), .tooOld, "a 404 with no reason is a hub with no release route")
        XCTAssertEqual(interpret(200, #"{"released":true}"#), .released)
        // A 200 that does not actually say released is NOT a success, and must not wipe anything.
        guard case .unreachable = interpret(200, #"{"released":false}"#) else {
            return XCTFail("a 200 without released:true is not a release")
        }
    }

    /// A phone that was never connected has no account on any hub, so there is nothing to ask and nothing to fail.
    /// Calling the hub here would turn a perfectly ordinary "delete my data" into an error about a Mac the
    /// customer may not even own yet.
    /// MUTANT: drop the `isConfigured` guard so an unconfigured phone calls the hub anyway.
    func testAPhoneThatWasNeverConnectedStillResetsAndNeverCallsTheHub() async throws {
        let look = AppearancePrefs(defaults: UserDefaults(suiteName: "pp-look-\(UUID().uuidString)")!, arguments: [])
        look.appearance = .dark
        let settings = HubSettings(defaults: UserDefaults(suiteName: "pp-acct-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        XCTAssertFalse(settings.isConfigured)
        let app = AppModel(hub: MockHub(ticking: false), settings: settings)
        let releaser = StubReleaser(.unreachable("should never be asked"))

        let outcome = try await PhoneAccountActions(app: app, appearance: look, releaser: releaser).deleteAccount()

        XCTAssertEqual(releaser.calls.count, 0, "there is no account on any hub to release")
        // A SEPARATE outcome from the hub-said-no one, because no Mac was contacted. A review found the
        // merged wording claiming "your Mac had no account of yours" on exactly this path, which is a
        // statement about a machine the app never spoke to.
        XCTAssertEqual(outcome, .thisPhoneOnly)
        XCTAssertFalse(outcome.message.contains("Your Mac"), outcome.message)
        XCTAssertTrue(outcome.message.contains("wasn't connected"), outcome.message)
        XCTAssertEqual(look.appearance, .system, "the local reset is the whole of what delete means here")
    }
}

/// A `HubReleaser` that answers however the test needs and records what it was asked.
private final class StubReleaser: HubReleaser, @unchecked Sendable {
    private let outcome: ReleaseOutcome
    private let lock = NSLock()
    private var seen: [(address: String, token: String)] = []
    var calls: [(address: String, token: String)] { lock.lock(); defer { lock.unlock() }; return seen }

    init(_ outcome: ReleaseOutcome) { self.outcome = outcome }

    func release(address: String, token: String) async -> ReleaseOutcome {
        lock.lock(); seen.append((address, token)); lock.unlock()
        return outcome
    }
}

// MARK: - Legal and contact

final class LegalLinksTests: XCTestCase {
    /// MUTANT: accept any string as a page, or drop the subject.
    func testABlankOrUnusableSettingIsNoLink() {
        XCTAssertNil(LegalLinks.page(nil)); XCTAssertNil(LegalLinks.page("")); XCTAssertNil(LegalLinks.page("http://example.com/privacy"))
        XCTAssertEqual(LegalLinks.page("https://example.com/privacy")?.absoluteString, "https://example.com/privacy")
        XCTAssertNil(LegalLinks.email("")); XCTAssertNil(LegalLinks.email("nobody"))
        XCTAssertEqual(LegalLinks.email("help@example.com"), "help@example.com")
        XCTAssertEqual(LegalLinks.mail(to: "help@example.com").absoluteString, "mailto:help@example.com?subject=PrinterPilot")
    }
}

// MARK: - AI helpers

@MainActor
final class AIHelpersModelTests: XCTestCase {
    private func model(_ hub: HubAPI?) -> AIHelpersModel { AIHelpersModel(hub: { hub }) }
    private func row(_ m: AIHelpersModel, _ id: String) -> AIHelperRow { m.rows.first { $0.id == id }! }

    /// Claude, ChatGPT and Gemini, always, in that order, whatever the hub holds; the one in use says so.
    /// The two that only ever worked with a key say they are not available yet.
    /// MUTANT: drop "openai" from `KnownAIHelper.all`.
    func testTheThreeNamedHelpersAreAlwaysListed() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        XCTAssertEqual(m.phase, .ready)
        XCTAssertEqual(m.rows.map(\.name), ["Claude", "ChatGPT", "Gemini"])
        XCTAssertEqual(row(m, "claude").state, .inUse)
        XCTAssertEqual(row(m, "openai").statusText, "Not available yet")
        XCTAssertEqual(row(m, "gemini").statusText, "Not available yet")
        XCTAssertEqual(row(m, "claude").route, .keyless)
        XCTAssertEqual(row(m, "gemini").route, .notAvailableYet)
    }

    /// A helper that only works with a key cannot be set up, changed, tested or made the default from here:
    /// refused in the desktop's words, and nothing reaches the hub.
    /// MUTANT: make `AIHelperRow.canChange` true for every route.
    func testAKeyHelperIsRefusedEverywhereAndTheHubIsNeverTouched() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.load()
        let before = m.providers
        for id in ["openai", "gemini"] {
            let saved = await m.save(id: id, model: "x")
            XCTAssertFalse(saved)
            XCTAssertEqual(m.notices[id], AINotice(ok: false, text: aiNotHereText))
            await m.test(id: id)
            await m.makeDefault(id: id)
            XCTAssertEqual(m.notices[id]?.text, aiNotHereText)
        }
        await m.load()
        XCTAssertEqual(m.providers, before, "the hub holds exactly what it held")
    }

    /// A key-billed helper the hub already holds is shown read-only, and removing it is the one thing allowed.
    /// MUTANT: `route` returns `.keyless` for a provider that needs a key.
    func testAKeyHelperTheHubAlreadyHoldsIsReadOnlyAndRemovable() async {
        let hub = MockHub(ticking: false)
        await hub.seedKeyBilledHelper(id: "openai", model: "gpt-4o")
        let m = model(hub)
        await m.load()
        let r = row(m, "openai")
        XCTAssertEqual(r.route, .keyBilled)
        XCTAssertFalse(r.canChange)
        XCTAssertTrue(r.canRemove)
        XCTAssertEqual(r.statusText, "Uses a key set up on your Mac")
        let saved = await m.save(id: "openai", model: "gpt-4o-mini")
        XCTAssertFalse(saved)
        await m.test(id: "openai")
        XCTAssertEqual(row(m, "openai").model, "gpt-4o", "not edited")
        await m.remove(id: "openai")
        XCTAssertEqual(row(m, "openai").route, .notAvailableYet)
        XCTAssertNil(row(m, "openai").provider)
    }

    /// No key-billed helper is offered to add or edit, whatever the hub holds.
    /// MUTANT: make `canChange` `true` unconditionally.
    func testNoKeyBilledHelperIsEverOfferedToAddOrEdit() async {
        let hub = MockHub(ticking: false)
        await hub.seedKeyBilledHelper(id: "anthropic", model: "claude-sonnet-5-5")
        await hub.seedKeyBilledHelper(id: "gemini", model: "gemini-2.5-pro")
        let m = model(hub)
        await m.load()
        for r in m.rows where r.id != "claude" {
            XCTAssertFalse(r.canChange, "\(r.id) must not be changeable")
        }
        XCTAssertTrue(row(m, "claude").canChange, "the subscription Claude is unchanged")
        XCTAssertTrue(m.rows.contains { $0.id == "anthropic" }, "a held key helper is still shown")
    }

    /// The subscription Claude still saves and tests exactly as before.
    func testTheSubscriptionClaudeStillSavesAndTests() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        let saved = await m.save(id: "claude", model: "sonnet")
        XCTAssertTrue(saved)
        await m.test(id: "claude")
        XCTAssertEqual(m.notices["claude"], AINotice(ok: true, text: "It works."))
    }

    /// The hub's own refusal reaches the screen in the hub's words.
    /// MUTANT: replace the thrown error's text with a fixed string.
    func testTheHubsRefusalIsShownInItsOwnWords() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        let saved = await m.save(id: "claude", model: "   ")
        XCTAssertFalse(saved)
        XCTAssertEqual(m.notices["claude"]?.text, "A model name is required. Enter the model you want to use.")
    }

    /// Removing takes it back to "not set up".
    /// MUTANT: `remove` never calls the hub.
    func testRemovingAHelperPutsItBackToNotSetUp() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        await m.remove(id: "claude")
        XCTAssertEqual(row(m, "claude").state, .notSetUp)
    }

    /// An older hub with no AI helpers is said to be too old, never shown as "nothing set up".
    /// MUTANT: map `HubError.notFound` to `.ready` with no providers.
    func testAnOlderHubIsSaidToBeTooOld() async {
        let hub = MockHub(ticking: false)
        await hub.setLLMAvailable(false)
        let m = model(hub)
        await m.load()
        XCTAssertEqual(m.phase, .tooOld)
    }

    /// MUTANT: `load` treats a nil hub as an empty list.
    func testNoHubIsSaidToBeNoHub() async {
        let m = model(nil)
        await m.load()
        XCTAssertEqual(m.phase, .noHub)
    }

    /// A provider the hub has that is not one of the named ones still shows, so nothing the customer set
    /// up is hidden.
    /// MUTANT: drop the `extras` rows.
    func testAProviderOutsideTheThreeStillShows() async throws {
        let hub = MockHub(ticking: false)
        _ = try await hub.saveLLMProvider(id: "ollama", LLMProviderSave(model: "llava", enabled: nil, makeDefault: nil))
        let m = model(hub)
        await m.load()
        XCTAssertEqual(m.rows.count, KnownAIHelper.all.count + 1,
                       "the named helpers, plus the one the customer added themselves")
        XCTAssertEqual(m.rows.last?.id, "ollama")
    }

    // MARK: Claude on your own subscription

    /// THE BUG THAT WOULD HAVE SHIPPED. The row state was worked out as "no key saved, and not a local
    /// model, therefore it needs a key". That was true of every route that existed when it was written,
    /// and wrong the moment the subscription route arrived: it has no key and is not local, so a working
    /// AI was labelled "Needs a key" and the customer was sent to buy one they did not need.
    /// MUTANT: drop `(p.needsKey ?? true)` from the condition in `AIHelpersModel.row`.
    func testTheSubscriptionRouteIsNeverAskedForAKey() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        let r = row(m, "claude")
        XCTAssertFalse(r.provider!.hasKey)
        XCTAssertEqual(r.provider!.capabilities?.local, false)
        XCTAssertNotEqual(r.state, .needsKey, "a route that needs no key must never read as needing one")
        XCTAssertEqual(r.state, .inUse)
    }

    /// An OLDER HUB does not send `needs_key`, and every route it knows about does need one. Absent must
    /// therefore mean "yes", or upgrading the app would quietly stop telling those customers to add a key.
    /// MUTANT: default `needsKey` to `false` in `LLMProviderInfo`.
    func testAnOlderHubStillAsksForAKey() {
        let p = LLMProviderInfo(id: "anthropic", kind: "anthropic", model: "m", baseUrl: "https://x.example",
                                enabled: true, isDefault: false, hasKey: false,
                                capabilities: .init(vision: true, structuredOutput: true, toolCalls: true, local: false))
        let r = AIHelpersModel.row(provider: p, known: nil, id: "anthropic", name: "Claude", company: "Anthropic",
                                   fallbackModel: "m")
        XCTAssertEqual(r.state, .needsKey)
    }

    /// A local model still needs no key. The new flag must not have replaced that path, only widened it.
    func testALocalModelStillNeedsNoKey() {
        let p = LLMProviderInfo(id: "ollama", kind: "openai_compatible", model: "llava",
                                baseUrl: "http://localhost:11434/v1", enabled: true, isDefault: false, hasKey: false,
                                capabilities: .init(vision: true, structuredOutput: true, toolCalls: true, local: true))
        let r = AIHelpersModel.row(provider: p, known: nil, id: "ollama", name: "Ollama", company: "",
                                   fallbackModel: "llava")
        XCTAssertNotEqual(r.state, .needsKey)
    }

    /// The subscription route is the only helper known to need no key; the other two only ever worked with one.
    func testOnlyTheSubscriptionRouteIsSwitchableHere() {
        let sub = KnownAIHelper.all.first { $0.id == "claude" }!
        XCTAssertTrue(sub.usesSubscription)
        XCTAssertEqual(KnownAIHelper.all.filter(\.usesSubscription).map(\.id), ["claude"])
        XCTAssertEqual(sub.defaultModel, "sonnet", "the subscription route takes the family alias; the CLI resolves it to the newest Sonnet")
    }

    /// Whether the hub's Mac has a usable Claude is carried through, so the screen can say WHY there is
    /// none rather than leaving the customer to guess.
    /// MUTANT: drop `claudeOnThisMac = list.claudeOnThisMac` from `load()`.
    func testWhetherTheMacHasAClaudeReachesTheScreen() async {
        let m = model(MockHub(ticking: false))
        await m.load()
        XCTAssertEqual(m.claudeOnThisMac?.usable, true)
    }
}

// MARK: - The hub's AI routes, over HTTP

final class AIHelpersHTTPTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }
    private func client() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "secret", session: StubURLProtocol.session())
    }

    /// The exact shape hub/printerpilot_hub/llm/config.py `summary()` produces.
    /// MUTANT: rename `hasKey` or `isDefault` in `LLMProviderInfo`.
    func testTheHubsProviderListDecodes() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, """
        {"default":"anthropic","providers":[{"id":"anthropic","kind":"anthropic","model":"claude-sonnet-4-5",
          "models":["claude-"],"base_url":"https://api.anthropic.com","enabled":true,"is_default":true,"has_key":true,
          "capabilities":{"vision":true,"structured_output":true,"tool_calls":true,"context_tokens":200000,
                          "cost_per_mtok_in":3.0,"cost_per_mtok_out":15.0,"local":false}}]}
        """) }
        let list = try await client().llmProviders()
        XCTAssertEqual(list.default, "anthropic")
        let p = try XCTUnwrap(list.providers.first)
        XCTAssertTrue(p.hasKey)
        XCTAssertTrue(p.isDefault)
        XCTAssertEqual(p.capabilities?.structuredOutput, true)
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.path, "/v1/llm/providers")
        XCTAssertEqual(seen.request.value(forHTTPHeaderField: "Authorization"), "Bearer secret")
    }

    /// The save goes to the right route and says `default`, which is the name the hub reads.
    /// MUTANT: change `CodingKeys.makeDefault` to "make_default".
    func testSaveSendsTheModelAndDefaultToTheRightRouteAndNeverAKey() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, """
        {"id":"openai","kind":"openai_compatible","model":"gpt-4o","models":[],"base_url":"https://api.openai.com/v1",
         "enabled":true,"is_default":true,"has_key":true,"capabilities":{"vision":true,"structured_output":true,"tool_calls":true,"local":false}}
        """) }
        _ = try await client().saveLLMProvider(id: "openai", LLMProviderSave(model: "gpt-4o", enabled: nil, makeDefault: true))
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.httpMethod, "PUT")
        XCTAssertEqual(seen.request.url?.path, "/v1/llm/providers/openai")
        let body = StubURLProtocol.json(seen.body)
        XCTAssertNil(body["key"], "this phone has no way to send a key")
        XCTAssertEqual(body["model"] as? String, "gpt-4o")
        XCTAssertEqual(body["default"] as? Bool, true)
        XCTAssertNil(body["enabled"], "what is not sent is left as the hub has it")
    }

    /// A 422 carries the hub's reason and fix; the customer sees both.
    /// MUTANT: `llmCall` skips `check`.
    func testARefusalCarriesTheHubsWords() async {
        StubURLProtocol.handler = { _, _ in .init(422, #"{"reason":"The key must be non-empty text.","fix":"Paste the API key again."}"#) }
        do {
            _ = try await client().saveLLMProvider(id: "openai", LLMProviderSave(model: "gpt-4o", enabled: nil, makeDefault: nil))
            XCTFail("should have thrown")
        } catch {
            XCTAssertEqual((error as? HubError)?.message, "The key must be non-empty text. Paste the API key again.")
        }
    }

    /// The probe answer, success and failure.
    func testProbeAnswersDecode() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, #"{"ok":false,"model":"gpt-4o","latency_ms":180,"error":"The provider refused the key."}"#) }
        let r = try await client().probeLLMProvider(id: "openai")
        XCTAssertFalse(r.ok)
        XCTAssertEqual(r.latencyMs, 180)
        XCTAssertEqual(r.error, "The provider refused the key.")
        XCTAssertEqual(StubURLProtocol.seen.first?.request.httpMethod, "POST")
    }
}

// MARK: - Delete-account: what used to be a tripwire is now the behaviour itself

// THIS WAS A SOURCE-TEXT TRIPWIRE AND IS NOW DELETED, deliberately. It searched `AccountActions.swift` for the
// literal `app.hub` after `func deleteAccount()`, and it existed because sign-in had not landed yet: it was a
// way of turning "we must remember to do this" into a red build on the day it mattered.
//
// It did its job and it is now the wrong instrument, for two reasons.
//
// First, it was looking for the WRONG STRING. The review that checked it against the merged sign-in found that
// releasing an account goes through `HubReleaser.release(address:token:)`, while `app.hub` on main is the
// printer-data `HubAPI?`, which has no release call at all. So the correct fix would have left it red, and a
// COMMENT containing `app.hub` would have satisfied it. A guard that a comment can satisfy is not a guard.
//
// Second, and more simply: the behaviour exists now, so it can be tested as behaviour. The four tests in
// `AccountActionsTests` above drive `deleteAccount()` against a `HubReleaser` that answers released, refused,
// unreachable and too-old, and assert what happens to the customer's state in each. That pins the Apple
// requirement -- deleting an account really deletes it -- and it pins the thing a string search never could:
// that a hub which could not be reached leaves the phone exactly as it was, so the customer can try again.

/// What the AI helpers row says underneath it.
///
/// Written because the first attempt at this line said the opposite of the truth. The one person with Claude
/// working would have been told "None set up yet", by the line written to stop exactly that.
final class AIHelpersSubtitleTests: XCTestCase {
    private func row(_ name: String, _ state: AIHelperRow.State) -> AIHelperRow {
        AIHelperRow(id: name.lowercased(), name: name, company: name, model: "m",
                    state: state, provider: nil, known: nil)
    }

    /// THE FILTER, which is the actual bug. The FIRST helper anyone sets up becomes the default and is
    /// reported `.inUse`, not `.ready` -- so counting only `.ready` told the one person with Claude
    /// working "None set up yet". The user's complaint, inverted, by the line written to answer it.
    ///
    /// MUTANT: drop `|| $0.state == .inUse` from `aiSubtitle`. The first version of this test handed
    /// the NAMES in directly, so it pinned the wording and left the filter untested entirely -- caught
    /// in review, and the reason this one takes rows.
    func testTheHelperInUseCountsAsSetUp() {
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .ready, rows: [row("Claude", .inUse)]),
                       "Claude is set up")
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .ready,
                                                   rows: [row("Claude", .inUse), row("Gemini", .ready)]),
                       "Claude and Gemini are set up")
    }

    /// And the states that are NOT set up must not be counted.
    /// MUTANT: count every row regardless of state.
    func testAHelperThatIsNotWorkingIsNotCounted() {
        for state in [AIHelperRow.State.notSetUp, .needsKey, .switchedOff] {
            XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .ready, rows: [row("Claude", state)]),
                           "None set up yet", "\(state) is not set up")
        }
    }

    /// Every phase that is not an answer says what it actually is, and NONE of them claims the customer
    /// has nothing. "Checking…" everywhere was the first fix; a word that never resolves when there is
    /// no Mac to check is its own small untruth.
    ///
    /// MUTANT: return "Checking…" for every non-ready phase, or remove the guard so a loading row
    /// asserts "None set up yet".
    func testEveryNonAnswerSaysWhatItIs() {
        let one = [row("Claude", .inUse)]
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .loading, rows: one), "Checking…")
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .noHub, rows: one), "Connect your Mac first")
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .tooOld, rows: one),
                       "Your Mac's PrinterPilot is too old")
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .failed("boom"), rows: one), "Couldn't check")
        for phase in [AIHelpersModel.Phase.loading, .noHub, .tooOld, .failed("boom")] {
            XCTAssertNotEqual(SettingsHomeView.aiSubtitle(phase: phase, rows: []), "None set up yet",
                              "\(phase) must not claim the customer has none")
        }
    }

    /// And when the Mac HAS answered and there is genuinely nothing, say so.
    /// MUTANT: never return it.
    func testNoneIsSaidOnlyOnceItIsKnown() {
        XCTAssertEqual(SettingsHomeView.aiSubtitle(phase: .ready, rows: []), "None set up yet")
    }
}

/// The decoder converts snake_case for us, so declaring the snake_case name again never matches.
///
/// This one mechanism silently broke three things: `cadIsAvailable()` always answered "no engine",
/// a built design showed no size or volume, and every design had no creation date. Each used `try?`,
/// so nothing ever complained. These tests decode the hub's REAL key spelling.
///
/// It was found THREE times: twice by agents fixing other things, and the third only because a
/// reviewer checked whether the comment claiming all three were fixed was actually true. It was not.
/// That is why each case now has a test that decodes the wire spelling rather than a note saying it
/// was handled.
final class HubSnakeCaseDecodingTests: XCTestCase {
    /// Would fail if: `created_at` is declared as a raw CodingKey value again.
    func testADesignKeepsItsCreationDate() throws {
        let json = #"{"id":"d1","name":"Cube","head":"r1","revisions":2,"created_at":"2026-10-03T12:00:00Z"}"#
        let got = try HubCoding.makeDecoder().decode(CadDesignSummary.self, from: Data(json.utf8))
        XCTAssertNotNil(got.createdAt, "the hub sent created_at and the decoder converts it for us")
        XCTAssertEqual(got.name, "Cube")
    }

    /// Would fail if: `max_steps` is declared as a raw CodingKey value again. That is the exact bug
    /// that made the Make tab say the design engine needed setting up against a working hub.
    func testTheDesignEngineVocabularyDecodes() throws {
        let json = #"{"schema":1,"max_steps":12,"faces":["top","bottom"]}"#
        let got = try HubCoding.makeDecoder().decode(CadVocabulary.self, from: Data(json.utf8))
        XCTAssertEqual(got.maxSteps, 12)
        XCTAssertEqual(got.schema, 1)
    }

    /// Would fail if: `dimensions_mm`/`volume_cm3` are declared as raw CodingKey values again.
    /// The third instance, and the one a comment wrongly claimed was already fixed.
    func testABuiltDesignKeepsItsSizeAndVolume() throws {
        let json = #"{"design":"d1","revision":"r1","name":"Cube","ready":true,"summary":"ok","checks":[],"dimensions_mm":[20,20,20],"volume_cm3":8.0}"#
        let got = try HubCoding.makeDecoder().decode(CadRevision.self, from: Data(json.utf8))
        XCTAssertEqual(got.volumeCm3, 8.0, "the hub sent volume_cm3 and the decoder converts it for us")
        XCTAssertEqual(got.dimensionsMm?.count, 3)
    }
}

// MARK: - MakerWorld and Printables: staying signed in

final class SiteCookieKeeperTests: XCTestCase {
    private func cookie(_ domain: String, expires: Date? = nil, discard: Bool = true) -> HTTPCookie {
        var p: [HTTPCookiePropertyKey: Any] = [.domain: domain, .path: "/", .name: "sess", .value: "v", .secure: "TRUE"]
        if let expires { p[.expires] = expires }
        return HTTPCookie(properties: p)!
    }
    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    /// A session cookie (no expiry) is lost when the app is quit; on the two sites it is given a life, keeping everything else.
    /// MUTANT: return nil for a session cookie, or drop `.secure`/`.path`/`.value` from the copy.
    func testASessionCookieOnTheSitesGetsALifeAndKeepsItsValue() throws {
        for domain in [".makerworld.com", "makerworld.com", ".printables.com", "account.bambulab.com", ".account.prusa3d.com"] {
            let kept = try XCTUnwrap(SiteCookieKeeper.persistentCopy(of: cookie(domain), now: now), domain)
            XCTAssertEqual(kept.expiresDate, now.addingTimeInterval(SiteCookieKeeper.lifetime), domain)
            XCTAssertEqual(kept.value, "v"); XCTAssertEqual(kept.name, "sess"); XCTAssertEqual(kept.path, "/")
            XCTAssertTrue(kept.isSecure); XCTAssertEqual(kept.domain, domain)
            XCTAssertFalse(kept.isSessionOnly)
        }
    }

    /// Nothing else is touched: a cookie that already has an expiry (so it is not picked up twice), and any other site's
    /// cookie, Cloudflare's included.
    /// MUTANT: drop the domain check, or the existing-expiry check.
    func testOtherCookiesAreLeftAlone() {
        XCTAssertNil(SiteCookieKeeper.persistentCopy(of: cookie(".makerworld.com", expires: now.addingTimeInterval(60)), now: now))
        for domain in [".cloudflare.com", "challenges.cloudflare.com", "notmakerworld.com", "makerworld.com.evil.io", ".google.com"] {
            XCTAssertNil(SiteCookieKeeper.persistentCopy(of: cookie(domain), now: now), domain)
        }
    }

    /// Cloudflare's cookies are never extended, even session-scoped ones on the sites' own domains.
    /// MUTANT: remove the `isCloudflare` guard in `persistentCopy`.
    func testCloudflareCookiesAreNeverExtended() {
        for name in ["cf_clearance", "__cf_bm", "__cflb", "cf_chl_rc_i", "CF_Authorization"] {
            var p: [HTTPCookiePropertyKey: Any] = [.domain: ".printables.com", .path: "/", .name: name, .value: "v"]
            p[.secure] = "TRUE"
            XCTAssertNil(SiteCookieKeeper.persistentCopy(of: HTTPCookie(properties: p)!, now: now), name)
        }
    }

    /// Through the real cookie store: after `keepAll`, the session cookie has an expiry and a foreign one does not.
    /// MUTANT: make `keepAll` skip `setCookie`.
    @MainActor func testKeepAllWritesTheExpiryIntoTheRealStore() async throws {
        // A store with no web view on it answers an empty list (measured), so one is made and kept alive.
        let config = WKWebViewConfiguration(); config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: .zero, configuration: config)
        defer { withExtendedLifetime(web) {} }
        let store = config.websiteDataStore.httpCookieStore
        await store.setCookie(cookie(".printables.com"))
        await store.setCookie(cookie(".example.org"))
        await SiteCookieKeeper.keepAll(in: store)
        let all = await store.allCookies()
        let mine = try XCTUnwrap(all.first { $0.domain.hasSuffix("printables.com") })
        XCTAssertNotNil(mine.expiresDate, "a session cookie on the site must have been given a life")
        let other = try XCTUnwrap(all.first { $0.domain.hasSuffix("example.org") })
        XCTAssertNil(other.expiresDate, "another site's cookie must not be touched")
    }
}

// MARK: - The iPhone never asks for an AI key

/// THE USER'S HARD RULE: AI is subscription only, and a customer is NEVER asked for an API key. The desktop pins this with
/// `the_desktop_never_asks_for_an_ai_key`; this is the same promise for the phone. It scans the app's source (comment lines
/// excluded, since the history of why is written there) for key-entry text. Needles are built from halves so this file never
/// matches itself.
@MainActor
final class NoAIKeyAskedTests: XCTestCase {
    private func appSources(file: StaticString = #filePath) throws -> [(name: String, code: String)] {
        let root = URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PrinterPilot")
        let walker = try XCTUnwrap(FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil))
        var out: [(String, String)] = []
        for case let url as URL in walker where url.pathExtension == "swift" {
            let text = try String(contentsOf: url, encoding: .utf8)
            let code = text.split(separator: "\n", omittingEmptySubsequences: false)
                .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }.joined(separator: "\n")
            out.append((url.path.replacingOccurrences(of: root.path + "/", with: ""), code))
        }
        return out
    }

    /// MUTANT: re-add `SecureField("Paste your key here", text: $key)` to `AIHelpersView.swift`.
    func testThePhoneNeverAsksForAnAIKey() throws {
        let files = try appSources()
        XCTAssertGreaterThan(files.count, 50, "only \(files.count) files read")
        let needles = [
            ["Paste your ", "key"].concat, ["Save ", "key"].concat, ["Change the ", "key"].concat,
            ["Your ", "key"].concat, ["console.", "anthropic.com"].concat, ["platform.", "openai.com"].concat,
            ["aistudio.", "google.com"].concat, ["whereTo", "GetAKey"].concat, ["wants", "AKey"].concat,
        ]
        for (name, code) in files {
            for n in needles {
                XCTAssertFalse(code.contains(n), "\(name) contains \(n.debugDescription): the phone never takes an AI key")
            }
        }
        // No hidden input and no "API key" wording anywhere in the AI settings screens or their hub plumbing.
        for (name, code) in files where name.contains("AIHelpers") || name.contains("LLM") {
            XCTAssertFalse(code.contains("SecureField"), "\(name) has a SecureField")
            XCTAssertFalse(code.lowercased().contains(["api ", "key"].concat), "\(name) mentions an API key")
        }
    }

    /// The hub body has no `key` member at all, so no code path can send one.
    /// MUTANT: add `var key: String?` back to `LLMProviderSave`.
    func testTheSaveBodyCannotCarryAKey() throws {
        let body = LLMProviderSave(model: "m", enabled: true, makeDefault: true)
        let json = try XCTUnwrap(String(data: JSONEncoder().encode(body), encoding: .utf8))
        XCTAssertFalse(json.contains("key"))
        let mirror = Mirror(reflecting: body).children.compactMap(\.label)
        XCTAssertFalse(mirror.contains("key"), "fields: \(mirror)")
    }

    /// Every helper the model would let the phone change is a no-key one, for any state the hub can be in.
    /// MUTANT: make `canChange` `true` for a key route.
    func testNothingThatUsesAKeyIsChangeable() {
        for known in KnownAIHelper.all where !known.usesSubscription {
            let r = AIHelpersModel.row(provider: nil, known: known, id: known.id, name: known.name,
                                       company: known.company, fallbackModel: known.defaultModel)
            XCTAssertEqual(r.route, .notAvailableYet)
            XCTAssertFalse(r.canChange)
            XCTAssertFalse(r.canRemove)
        }
        let keyed = LLMProviderInfo(id: "openai", kind: "openai_compatible", model: "m", baseUrl: "https://x.example",
                                    enabled: true, isDefault: false, hasKey: true,
                                    capabilities: .init(vision: true, structuredOutput: true, toolCalls: true, local: false))
        let r = AIHelpersModel.row(provider: keyed, known: nil, id: "openai", name: "Openai", company: "", fallbackModel: "m")
        XCTAssertEqual(r.route, .keyBilled)
        XCTAssertFalse(r.canChange)
        XCTAssertTrue(r.canRemove)
    }
}

private extension Array where Element == String {
    var concat: String { joined() }
}
