import XCTest
@testable import PrinterPilot

/// A failure card must not be replaced by a spinner by the next poll. The user sat in front of a spinner for ever because
/// `HubStore.refresh` set `.loading` on every call while the list was empty, and the poll calls it every 30 s.
@MainActor
final class HubStoreFailureTests: XCTestCase {
    private func failedStore() async -> (HubStore, MockHub) {
        let hub = MockHub(ticking: false)
        await hub.setPrintersFailure(.transport("down"))
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        return (store, hub)
    }

    func testAFailedScreenIsNotReturnedToLoadingByTheNextRefresh() async {
        let (store, hub) = await failedStore()
        guard case .failed = store.phase else { return XCTFail("setup: expected failed, got \(store.phase)") }
        // Observe every phase the store passes through during the second refresh.
        var seen: [HubStore.Phase] = []
        let watcher = store.$phase.sink { seen.append($0) }
        await store.refresh()
        watcher.cancel()
        XCTAssertFalse(seen.contains(.loading), "a poll put a failed screen back to the spinner: \(seen)")
        guard case .failed = store.phase else { return XCTFail("still unreachable, so still failed; got \(store.phase)") }
        _ = hub
    }

    func testARecoveryBehindTheFailureStillShowsThePrinters() async {
        let (store, hub) = await failedStore()
        await hub.setPrintersFailure(nil)
        await store.refresh()
        XCTAssertEqual(store.phase, .ready)
        XCTAssertFalse(store.printers.isEmpty)
        XCTAssertFalse(store.retrying)
    }

    func testTheFirstLookStillShowsTheSpinner() async {
        let hub = MockHub(ticking: false)
        let store = HubStore()
        store.configure(hub: hub)
        XCTAssertEqual(store.phase, .loading, "nothing has been tried yet; that is what the spinner is for")
    }

    // MARK: Connecting, then failed: three states, settled one way

    private func display(_ store: HubStore, confirmed: Bool = false) -> ConnectionDisplay? {
        ConnectionDisplay.resolve(phase: store.phase, hasPrinters: !store.printers.isEmpty,
                                  failureMayBeShown: store.failureMayBeShown, confirmed: confirmed)
    }

    private func failingStore(displayDelay: TimeInterval, error: HubError = .transport("down")) async -> (HubStore, MockHub) {
        let hub = MockHub(ticking: false)
        await hub.setPrintersFailure(error)
        let store = HubStore(displayDelay: displayDelay)
        store.configure(hub: hub)
        await store.refresh()
        return (store, hub)
    }

    private func waitUntil(_ cond: @MainActor () -> Bool) async {
        for _ in 0..<200 where !cond() { try? await Task.sleep(nanoseconds: 25_000_000) }
    }

    func testAFailedLookIsStillConnectingUntilTheDelayPasses() async {
        let (store, _) = await failingStore(displayDelay: 3600)
        guard case .failed = store.phase else { return XCTFail("setup: expected failed, got \(store.phase)") }
        XCTAssertEqual(display(store), .connecting, "one attempt that has not landed is not a failure yet")
    }

    func testTheFailureIsShownOnceTheDelayHasPassed() async {
        let (store, _) = await failingStore(displayDelay: 0.05)
        await waitUntil { store.failureMayBeShown }
        XCTAssertEqual(display(store), .failed("Can't reach the hub. down"))
    }

    func testAConfirmedFailureBeatsTheClock() async {
        let (store, _) = await failingStore(displayDelay: 3600, error: .unauthorized)
        let confirmed = ConnectionDisplay.isConfirmed(error: store.lastError, relayPaired: true, measuredProblem: false)
        XCTAssertTrue(confirmed)
        XCTAssertEqual(display(store, confirmed: confirmed), .failed(HubError.unauthorized.message))
    }

    func testSilenceAndInFlightAreNeverConfirmed() {
        XCTAssertFalse(ConnectionDisplay.isConfirmed(error: HubError.transport("timed out"), relayPaired: true, measuredProblem: false))
        XCTAssertFalse(ConnectionDisplay.isConfirmed(error: nil, relayPaired: false, measuredProblem: false))
        // A measured problem with a relay to fall back on is the app still working, which is the user's screenshot.
        XCTAssertFalse(ConnectionDisplay.isConfirmed(error: HubError.transport("x"), relayPaired: true, measuredProblem: true))
        // The same measured problem with nothing to fall back on is final.
        XCTAssertTrue(ConnectionDisplay.isConfirmed(error: HubError.transport("x"), relayPaired: false, measuredProblem: true))
    }

    /// Connecting -> failed must SETTLE. After the failure is showing, neither the 30 s poll, a Try again, nor a route
    /// change (`configure`) may put "Connecting" back.
    func testConnectingThenFailedSettlesAndDoesNotOscillate() async {
        let (store, hub) = await failingStore(displayDelay: 0.05)
        XCTAssertEqual(display(store), .connecting)
        await waitUntil { store.failureMayBeShown }
        XCTAssertEqual(display(store).map { if case .failed = $0 { return true } else { return false } }, true)

        var shown: [ConnectionDisplay?] = []
        for _ in 0..<3 {
            await store.refresh()
            shown.append(display(store))
            store.configure(hub: hub)       // a route change re-configures the store
            shown.append(display(store))
            await store.refresh()
            shown.append(display(store))
        }
        XCTAssertFalse(shown.contains(.connecting), "the failure went back to Connecting: \(shown)")
        XCTAssertEqual(shown.count, 9)
    }

    /// The path the clock test does not cover: a CONFIRMED failure shows before the clock fires, and a route change
    /// must not flip it to Connecting either.
    func testAConfirmedFailureAlsoSurvivesARouteChange() async {
        let (store, hub) = await failingStore(displayDelay: 3600, error: .unauthorized)
        store.confirmsFailure = { ConnectionDisplay.isConfirmed(error: $0, relayPaired: true, measuredProblem: false) }
        XCTAssertFalse(store.failureMayBeShown, "setup: the clock has not fired, only the confirmation holds")
        var shown: [ConnectionDisplay?] = []
        for _ in 0..<3 {
            store.configure(hub: hub)       // a route change
            shown.append(display(store, confirmed: true))
            await store.refresh()
            shown.append(display(store, confirmed: true))
        }
        XCTAssertFalse(shown.contains(.connecting), "a confirmed failure went back to Connecting: \(shown)")
        XCTAssertEqual(shown.count, 6)
    }

    func testASuccessClearsTheSettledFailureAndTheNextOutageStartsFresh() async {
        let (store, hub) = await failingStore(displayDelay: 0.05)
        await waitUntil { store.failureMayBeShown }
        await hub.setPrintersFailure(nil)
        await store.refresh()
        XCTAssertEqual(store.phase, .ready)
        XCTAssertFalse(store.failureMayBeShown)
        XCTAssertNil(display(store))
    }

    // MARK: a cancelled look is not a failed look

    /// The user's phone showed "Can't reach the hub. The operation couldn't be completed. (Swift.CancellationError error 1.)".
    /// A route change re-configures the store and starts a new look; the old one is cancelled, and the HTTP client wrapped
    /// that into `HubError.transport` like a dead network.
    ///
    /// Mutation: delete the `isCancellation` line in `HubStore.refresh`. Red: "a cancelled look became a failure".
    func testACancelledLookIsNotShownAsAFailure() async {
        let hub = MockHub(ticking: false)
        await hub.setPrintersFailure(.cancelled)
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        if case .failed(let words) = store.phase { XCTFail("a cancelled look became a failure: \(words)") }
        XCTAssertNil(store.lastError)
        // The customer-visible half: whatever the screen says, it is not a failure card and never carries Swift's text.
        XCTAssertEqual(ConnectionDisplay.resolve(phase: store.phase, hasPrinters: !store.printers.isEmpty, failureMayBeShown: true, confirmed: true), .connecting,
                       "a cancelled look reached the failure card")
    }

    /// Mutation: change `HubError.wrapTransport` to always return `.transport(...)`. Red: "the HTTP client reported a
    /// cancellation as a transport failure".
    func testTheHTTPClientDoesNotWrapACancellationIntoATransportError() async {
        final class Cancelling: URLProtocol {
            override class func canInit(with request: URLRequest) -> Bool { true }
            override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
            override func startLoading() { client?.urlProtocol(self, didFailWithError: URLError(.cancelled)) }
            override func stopLoading() {}
        }
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [Cancelling.self]
        let client = HTTPHubClient(baseURL: URL(string: "http://127.0.0.1:8095")!, token: "t", session: URLSession(configuration: c))
        do { _ = try await client.printers(); XCTFail("should have thrown") }
        catch {
            XCTAssertTrue(HubError.isCancellation(error), "the HTTP client reported a cancellation as a transport failure: \(error)")
            XCTAssertFalse(HubStore.describe(error).contains("CancellationError"))
        }
    }

    /// The other side: a real failure is still a failure, so this cannot become "swallow every error".
    func testARealTransportFailureIsStillShownAsAFailure() async {
        let hub = MockHub(ticking: false)
        await hub.setPrintersFailure(.transport("down"))
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        guard case .failed = store.phase else { return XCTFail("got \(store.phase)") }
        XCTAssertFalse(HubError.isCancellation(HubError.transport("down")))
        XCTAssertTrue(HubError.isCancellation(CancellationError()))
        XCTAssertTrue(HubError.isCancellation(URLError(.cancelled)))
        XCTAssertFalse(HubError.isCancellation(URLError(.timedOut)))
    }
}
