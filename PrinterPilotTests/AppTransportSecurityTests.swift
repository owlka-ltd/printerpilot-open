import XCTest
@testable import PrinterPilot

/// App Transport Security, proved by MAKING REQUESTS rather than by reading the plist.
///
/// WHY NOT JUST READ THE PLIST. Two reasons, and the second is the one that bites. First, the file in
/// the repo is not what ships: `GENERATE_INFOPLIST_FILE = YES` merges the `INFOPLIST_KEY_*` build
/// settings into it, so the only authority on the shipped value is the built bundle. Second, and worse,
/// a plist key only matters through the behaviour it produces — `NSAllowsArbitraryLoads` is IGNORED by
/// iOS when a granular key such as `NSAllowsLocalNetworking` is present, so a file can read as "ATS is
/// off" and behave as "ATS is on", or the reverse. A text assertion would pin the spelling and miss the
/// effect.
///
/// HOW THE DISCRIMINATOR WORKS, and why it needs no server. ATS is decided inside CFNetwork BEFORE any
/// DNS lookup or TCP connection. A cleartext load that ATS refuses fails with
/// `NSURLErrorAppTransportSecurityRequiresSecureConnection` (-1022) and never touches the network. A
/// cleartext load that ATS PERMITS goes on to fail for an ordinary network reason instead — cannot find
/// host, cannot connect, timed out. So "the error is -1022" means blocked and "the error is anything
/// else" means allowed, against hosts that do not have to exist.
///
/// These tests run in the app's own process and therefore under the app bundle's real ATS policy. They
/// go red if `NSAllowsLocalNetworking` is removed, and red the other way if a blanket
/// `NSAllowsArbitraryLoads` is put back.
final class AppTransportSecurityTests: XCTestCase {
    /// HERMETIC. These requests used to go to the real network: a GET to 127.0.0.1:8095 reached the user's LIVE hub, and made-up LAN hosts
    /// waited out real timeouts until the runner SIGTERMed the test process. Every request now goes through a loopback proxy this test owns
    /// (`LocalProxyStub`): ATS still decides on the URL asked for, before any connection, so what is proved is unchanged, and an allowed
    /// load is seen arriving at the proxy instead of at the network.
    private var proxy: LocalProxyStub!

    override func setUp() async throws {
        proxy = try LocalProxyStub()
        try await proxy.start()
    }
    override func tearDown() async throws { proxy.stop() }

    /// Makes the request and says only whether ATS was the thing that stopped it.
    private func atsRefuses(_ urlString: String) async throws -> Bool { try await proxy.atsRefuses(urlString) }

    // MARK: What the exception must still permit — the hub on the customer's own Wi-Fi

    func testCleartextToALocalNetworkHubIsStillAllowed() async throws {
        // Every shape `HubSettings.baseURL(from:)` and `HubFinder` can produce for a hub at home.
        // None of these hosts needs to exist: if ATS allowed the load, the failure is a network one.
        for address in ["http://pp-ats-probe.local:8095/v1/health",   // Bonjour resolves to a .local name
                        "http://pp-ats-probe:8095/v1/health",          // an unqualified hostname
                        "http://192.168.50.21:8095/v1/health",         // the hub's advertised LAN address
                        "http://10.1.2.3:8095/v1/health",              // the other private ranges
                        "http://172.16.1.2:8095/v1/health",
                        "http://169.254.1.2:8095/v1/health",           // link-local
                        "http://127.0.0.1:8095/v1/health"] {           // the hub on this very machine
            let blocked = try await atsRefuses(address)
            XCTAssertFalse(blocked, "ATS blocked \(address) — the app can no longer reach a hub at home")
        }
        // Each allowed load was handed to OUR proxy (so nothing reached the network, and the proof is that it arrived).
        XCTAssertEqual(proxy.requestLines.count, 7, "every allowed request should have arrived at the test's own proxy: \(proxy.requestLines)")
        XCTAssertTrue(proxy.requestLines.contains { $0.contains("127.0.0.1:8095") }, "the loopback hub case was not sent to the proxy")
    }

    // MARK: What the exception must NOT permit any more

    func testCleartextToThePublicInternetIsRefused() async throws {
        for address in ["http://pp-ats-probe.example.com/x",            // the image fetcher's reach
                        "http://pp-ats-probe.example.com:8095/x",       // the hub's port is not a licence
                        "http://makerworld.com/",                       // a site the in-app browser visits
                        "http://100.64.1.2:8095/v1/health"] {           // a Tailscale address: NOT local networking
            let blocked = try await atsRefuses(address)
            XCTAssertTrue(blocked,
                          "ATS allowed cleartext to \(address). `NSAllowsArbitraryLoads` is back, or an "
                          + "exception domain now covers the public internet.")
        }
        XCTAssertEqual(proxy.requestLines, [], "a refused load must never be sent anywhere: \(proxy.requestLines)")
    }

    // MARK: And the shipped bundle, read rather than inferred

    func testTheBuiltBundleCarriesTheNarrowExceptionAndNotTheBlanketOne() throws {
        let ats = try XCTUnwrap(Bundle.main.object(forInfoDictionaryKey: "NSAppTransportSecurity") as? [String: Any],
                                "the built bundle has no NSAppTransportSecurity at all")
        XCTAssertEqual(ats["NSAllowsLocalNetworking"] as? Bool, true,
                       "the hub at home is reached over plain http, so this key is the one that must be set")
        XCTAssertNil(ats["NSAllowsArbitraryLoads"],
                     "a blanket arbitrary-loads exception is back in the shipped bundle")
        XCTAssertNil(ats["NSAllowsArbitraryLoadsInWebContent"],
                     "the in-app browser visits MakerWorld and Printables over https; it needs no exception")
        XCTAssertNil(ats["NSExceptionDomains"],
                     "no host outside the local network needs an exception today; adding one is a decision to state")
    }

    /// The permission sentences the customer actually reads, taken from the SHIPPED bundle.
    ///
    /// WHY THIS CANNOT BE CHECKED IN SOURCE. Both strings were written in TWO places —
    /// `PrinterPilot/Info.plist` and `INFOPLIST_KEY_*` in `project.pbxproj` — with
    /// `GENERATE_INFOPLIST_FILE = YES` merging the second over the first. Measured in a built bundle: THE
    /// BUILD SETTING WON, so the local-network dialog said "Connect to your 3D printer server on the local
    /// network" and the sentence in `Info.plist` had never been shown to anyone. Reading either file alone
    /// gives the wrong answer with equal confidence, which is why this asserts against `Bundle.main`.
    ///
    /// The duplicates are gone and `Info.plist` is the only home. This test is what stops a future
    /// `INFOPLIST_KEY_` from silently overriding it again: there is no spelling of that mistake that
    /// leaves the bundle's string correct.
    func testThePermissionSentencesTheCustomerSeesAreTheOnesWrittenForThem() throws {
        let localNetwork = try XCTUnwrap(Bundle.main.object(forInfoDictionaryKey: "NSLocalNetworkUsageDescription") as? String)
        XCTAssertEqual(localNetwork,
                       "PrinterPilot looks for your hub on your Wi-Fi so you do not have to type an address",
                       "an INFOPLIST_KEY_NSLocalNetworkUsageDescription build setting is overriding Info.plist again")
        // Says WHY, in words a customer uses. "3D printer server" is ours, not theirs.
        XCTAssertFalse(localNetwork.contains("server"), "the jargon version is back")

        let camera = try XCTUnwrap(Bundle.main.object(forInfoDictionaryKey: "NSCameraUsageDescription") as? String)
        XCTAssertEqual(camera, "Take a photo of your print to send with a message.")

        // Bonjour has to be declared for `HubFinder` to see anything, and it lives only in Info.plist.
        XCTAssertEqual(Bundle.main.object(forInfoDictionaryKey: "NSBonjourServices") as? [String],
                       ["_printerpilot._tcp"])
    }

    /// The local-network sentence must have exactly ONE home, for the same reason the camera one must
    /// (`ComposerTests.testTheCameraPermissionStringIsDeclaredExactlyOnceAndReachesTheBundle`): with
    /// `GENERATE_INFOPLIST_FILE = YES` an `INFOPLIST_KEY_*` build setting is merged OVER `Info.plist`
    /// and wins, so a second declaration silently replaces the sentence above without changing it.
    ///
    /// The test above would catch that, but only while it knows the exact string. This one catches the
    /// MECHANISM, so a reintroduced duplicate fails even if someone copies today's wording into it and
    /// it later drifts. Both strings were duplicated; both now have a guard.
    func testTheLocalNetworkSentenceHasOnlyOneHome() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let proj = try String(contentsOf: root.appendingPathComponent("PrinterPilot.xcodeproj/project.pbxproj"),
                              encoding: .utf8)
        let plist = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Info.plist"), encoding: .utf8)

        let inBuildSettings = proj.components(separatedBy: "INFOPLIST_KEY_NSLocalNetworkUsageDescription").count - 1
        XCTAssertEqual(inBuildSettings, 0,
                       "INFOPLIST_KEY_NSLocalNetworkUsageDescription is back in the project file "
                       + "(\(inBuildSettings) occurrence(s)); it overrides Info.plist, which is how the "
                       + "customer came to be shown \"Connect to your 3D printer server on the local network\"")
        XCTAssertTrue(plist.contains("<key>NSLocalNetworkUsageDescription</key>"),
                      "Info.plist is the single home for permission sentences; it is not there")

        // No OTHER permission sentence may acquire a second home either. This is the general shape of
        // the mistake, so it is checked generally rather than string by string.
        let strays = proj.components(separatedBy: "INFOPLIST_KEY_NS")
            .dropFirst()
            .map { String($0.prefix(while: { $0.isLetter })) }
            .filter { $0.hasSuffix("UsageDescription") }
        XCTAssertTrue(strays.isEmpty,
                      "these permission sentences are declared in the build settings, where they override "
                      + "Info.plist: \(Set(strays).sorted())")
    }

    /// The hub on this very Mac, at its real address, over plain HTTP. This used to make the request for real and SKIP when nothing
    /// answered, which on the user's Mac meant it called his LIVE hub on every run (the hub's own log shows `GET /v1/health` 401 from
    /// `PrinterPilot/1 CFNetwork`). The cleartext round trip is now completed against the test's own proxy, so it asserts the same thing
    /// (the load is permitted and a response comes back) with no hub, no skip and no live traffic.
    func testTheHubOnThisMacAnswersOverPlainHTTP() async throws {
        let url = try XCTUnwrap(URL(string: "http://127.0.0.1:8095/v1/health"))
        let (_, response) = try await proxy.session().data(from: url)
        let http = try XCTUnwrap(response as? HTTPURLResponse)
        XCTAssertEqual(http.statusCode, 200, "the cleartext round trip to the hub's address must complete under the app's ATS settings")
        XCTAssertEqual(proxy.requestLines.count, 1)
    }
}
