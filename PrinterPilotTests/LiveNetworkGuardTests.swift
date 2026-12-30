import XCTest
@testable import PrinterPilot

/// The tripwire in `TestSupport.swift` must actually trip, or the guarantee "no test reaches the live hub" is a comment.
/// MUTANT: remove `INFOPLIST_KEY_NSPrincipalClass = PPLiveNetworkGuard` from the PrinterPilotTests target (the guard is then never
/// installed and `testAnUnstubbedSessionToTheHubPortIsRefusedAtOnce` goes red), or loosen `isForbidden`.
final class LiveNetworkGuardTests: XCTestCase {
    func testWhichAddressesAreForbidden() {
        for u in ["http://127.0.0.1:8095/v1/health", "https://relay.example.com/ws",
                  "http://192.168.50.21/x", "http://10.1.2.3/x", "http://172.20.1.1/x", "http://169.254.1.2/x", "http://mac.local/x",
                  "http://100.64.1.2/x", "http://100.64.10.20:8081/x", "http://100.127.255.255/x",     // Tailscale 100.64.0.0/10
                  "http://[::1]:8099/x", "http://[fe80::1]/x", "http://[febf::1]/x", "http://[fd00::1]/x", "http://[fc00::1]/x"] {
            XCTAssertTrue(LiveNetworkGuard.isForbidden(URL(string: u)), u)
        }
        for u in ["http://127.0.0.1:1/x", "http://172.32.1.1/x", "http://100.63.255.255/x", "http://100.128.0.1/x", "http://[2001:4860:4860::8888]/x", "http://[fec0::1]/x", "http://[fe7f::1]/x", "http://[fe00::1]/x", "https://example.com/", "http://hub.test/x", "http://hub.test:8095/x"] {
            XCTAssertFalse(LiveNetworkGuard.isForbidden(URL(string: u)), u)
        }
    }

    /// Both the shared session and a freshly built default / ephemeral one are covered, with no step for the test author to remember.
    func testAnUnstubbedSessionToTheHubPortIsRefusedAtOnce() async throws {
        try XCTSkipIf(LiveNetworkGuard.optedIn, "a scripted live run stands the guard down")
        let url = try XCTUnwrap(URL(string: "http://127.0.0.1:8095/v1/health"))
        LiveNetworkGuard.provoking = true            // this test makes the forbidden requests on purpose
        let sessions = [URLSession.shared, URLSession(configuration: .ephemeral), URLSession(configuration: .default)]
        for s in sessions {
            do {
                _ = try await s.data(from: url)
                XCTFail("a request to the live hub's port was allowed out")
            } catch {
                XCTAssertEqual((error as? URLError)?.code, .cannotConnectToHost)
            }
        }
        XCTAssertEqual(LiveNetworkGuard.violations.count, 3, "each refusal is recorded so the test that made it fails")
        LiveNetworkGuard.provoking = false
    }
}
