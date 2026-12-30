import XCTest
import UIKit
@testable import PrinterPilot

final class SettingsAndPushTests: XCTestCase {
    private func settings(address: String = "", token: String = "") -> HubSettings {
        let d = UserDefaults(suiteName: "pp-test-\(UUID().uuidString)")!
        let s = HubSettings(defaults: d, secrets: MemorySecretStore())
        s.address = address
        try? s.setToken(token)
        return s
    }

    func testAddressForms() {
        XCTAssertEqual(HubSettings.baseURL(from: "mini.local")?.absoluteString, "http://mini.local:8095")
        XCTAssertEqual(HubSettings.baseURL(from: "mini.local:9000")?.absoluteString, "http://mini.local:9000")
        XCTAssertEqual(HubSettings.baseURL(from: "http://hub.test")?.absoluteString, "http://hub.test:8095")
        XCTAssertEqual(HubSettings.baseURL(from: "https://hub.example.com")?.absoluteString, "https://hub.example.com")
        XCTAssertNil(HubSettings.baseURL(from: "   "))
    }

    func testBundleBootstrapSeedsOnlyAnUnconfiguredHub() {
        let fresh = settings()
        fresh.bootstrapFromBundleIfNeeded(["PPHubBootstrapAddress": "mini.local"])
        XCTAssertEqual(fresh.address, "mini.local")

        let configured = settings(address: "other.local", token: "mine")
        configured.bootstrapFromBundleIfNeeded(["PPHubBootstrapAddress": "mini.local"])
        XCTAssertEqual(configured.address, "other.local")
        XCTAssertEqual(configured.token, "mine")

        // A build without the setting leaves the unexpanded literal or an empty string; nothing is seeded.
        let plain = settings()
        plain.bootstrapFromBundleIfNeeded(["PPHubBootstrapAddress": "$(PP_HUB_ADDRESS)"])
        XCTAssertFalse(plain.isConfigured)
        let blank = settings()
        blank.bootstrapFromBundleIfNeeded(["PPHubBootstrapAddress": ""])
        XCTAssertFalse(blank.isConfigured)
    }

    /// NO SECRET EVER REACHES THE APP BUNDLE (PR #3 review).
    /// A bearer token in Info.plist is plaintext inside the .app, so a distributed build carrying
    /// one hands a working hub credential to anyone holding the bundle. A `#if DEBUG` read-guard
    /// was rejected as insufficient: it stops the app using the value while the value still ships.
    /// This asserts the mechanism is gone rather than merely unread — seeding a token must not
    /// configure the hub even on the Debug path where seeding the address does.
    func testNoTokenCanBeSeededFromTheBundle() {
        let s = settings()
        s.bootstrapFromBundleIfNeeded(["PPHubBootstrapAddress": "mini.local",
                                       "PPHubBootstrapToken": "should-be-ignored"])
        XCTAssertEqual(s.address, "mini.local")
        XCTAssertTrue(s.token.isEmpty, "a token in the bundle must never be adopted")
        XCTAssertFalse(s.isConfigured, "address alone is not a configured hub")
    }

    func testTokenLivesInTheSecretStoreNotDefaults() throws {
        let defaults = UserDefaults(suiteName: "pp-test-\(UUID().uuidString)")!
        let store = MemorySecretStore()
        let s = HubSettings(defaults: defaults, secrets: store)
        try s.setToken("  abc  ")
        XCTAssertEqual(s.token, "abc")
        XCTAssertEqual(store.read(HubSettings.tokenAccount), "abc")
        XCTAssertFalse(defaults.dictionaryRepresentation().values.contains { ($0 as? String) == "abc" })
        try s.setToken("")
        XCTAssertEqual(s.token, "")
    }

    func testPushRegistrationUsesTheConfiguredHubHost() throws {
        let s = settings(address: "10.1.2.3:8095", token: "tok")
        let req = try XCTUnwrap(PushRegistrar.request(token: "deadbeef", settings: s))
        XCTAssertEqual(req.url?.absoluteString, "http://10.1.2.3:8095/register-device")
        XCTAssertEqual(req.httpMethod, "POST")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Authorization"), "Bearer tok")
        let body = StubURLProtocol.json(req.httpBody)
        XCTAssertEqual(body["device_token"] as? String, "deadbeef")
        XCTAssertEqual(body["bundle_id"] as? String, Bundle.main.bundleIdentifier,
                       "the push identity must come from the build, never a written-down string")
        XCTAssertEqual(body["apns_environment"] as? String, PushRegistrar.apnsEnvironment,
                       "the hub needs to know which Apple server this token belongs to, or every push is BadDeviceToken")
    }

    func testPushRegistrationFollowsAnAddressChange() throws {
        let s = settings(address: "10.1.2.3", token: "t")
        XCTAssertEqual(PushRegistrar.request(token: "x", settings: s)?.url?.host, "10.1.2.3")
        s.address = "192.168.9.9"
        XCTAssertEqual(PushRegistrar.request(token: "x", settings: s)?.url?.host, "192.168.9.9")
    }

    func testPushRegistrationDoesNothingWithoutAHubOrToken() {
        XCTAssertNil(PushRegistrar.request(token: "x", settings: settings()), "no hub configured")
        XCTAssertNil(PushRegistrar.request(token: "", settings: settings(address: "h", token: "t")), "no device token")
    }

    /// A saved address iOS will never load must not produce a request either. Found by review: `request(token:base:
    /// bearer:)` is reached by four paths, two of which read `HubSettings` directly, so a claim that nothing hands a
    /// refused address to the network was false until the check moved into this one chokepoint.
    ///
    /// Mutation that turns this red: drop `CleartextReach.permitsLoad(base)` from `request(token:base:bearer:)`.
    func testPushRegistrationSkipsASavedAddressThePlatformRefuses() throws {
        // The user's actual saved address, and its MagicDNS spelling.
        XCTAssertNil(PushRegistrar.request(token: "x", settings: settings(address: "100.64.10.20:8095", token: "t")))
        XCTAssertNil(PushRegistrar.request(token: "x", settings: settings(address: "my-mac-1.example-tailnet.ts.net:8095",
                                                                         token: "t")))
        XCTAssertNil(PushRegistrar.request(token: "x", base: URL(string: "http://100.64.1.2:8095"), bearer: "t"),
                     "the found-door overload funnels through the same builder")
        // And the hub at home is untouched, which is the half that would hurt to get wrong.
        XCTAssertNotNil(PushRegistrar.request(token: "x", settings: settings(address: "192.168.50.21:8095", token: "t")))
        XCTAssertNotNil(PushRegistrar.request(token: "x", base: URL(string: "http://my-mac.local:8095"), bearer: "t"))
    }

    func testTheOldServerHostKeyIsNotConsulted() {
        // Regression: the old code read UserDefaults "serverHost", which nothing ever wrote.
        let defaults = UserDefaults(suiteName: "pp-test-\(UUID().uuidString)")!
        defaults.set("stale.example:1", forKey: "serverHost")
        let s = HubSettings(defaults: defaults, secrets: MemorySecretStore())
        XCTAssertNil(PushRegistrar.request(token: "x", settings: s))
    }
}

final class DesignSystemTests: XCTestCase {
    func testMontserratIsBundledAndRegistered() {
        for name in PPWeight.allNames {
            XCTAssertNotNil(UIFont(name: name, size: 14), "\(name) should be registered via UIAppFonts")
        }
    }

    func testOFLLicenceShipsWithTheFont() {
        XCTAssertNotNil(Bundle(for: AppModel.self).url(forResource: "OFL", withExtension: "txt"))
    }

    func testEveryIconPathParsesToSomethingDrawable() {
        for icon in IconName.allCases {
            let bounds = IconShape(icon: icon).path(in: CGRect(x: 0, y: 0, width: 24, height: 24)).boundingRect
            XCTAssertGreaterThan(bounds.width, 2, "\(icon) draws nothing")
            XCTAssertGreaterThan(bounds.height, 2, "\(icon) draws nothing")
            XCTAssertLessThanOrEqual(bounds.maxX, 24.5, "\(icon) escapes the 24 grid")
            XCTAssertLessThanOrEqual(bounds.maxY, 24.5, "\(icon) escapes the 24 grid")
            XCTAssertGreaterThanOrEqual(bounds.minX, -0.5, "\(icon) escapes the 24 grid")
        }
    }

    func testSVGArcParsingWithCompactFlags() {
        // brand "home" icon uses a1 1 0 01-1 1 (flags 0 and 1 run together with the coordinate)
        let p = SVGPath.path("M3 11.5L12 4l9 7.5V20a1 1 0 01-1 1h-5v-6h-6v6H4a1 1 0 01-1-1v-8.5z")
        let b = p.boundingRect
        XCTAssertEqual(b.minX, 3, accuracy: 0.01)
        XCTAssertEqual(b.maxX, 21, accuracy: 0.01)
        XCTAssertEqual(b.maxY, 21, accuracy: 0.01)
    }

    func testEveryShapeHasADrawing() {
        for shape in PrinterShape.allCases {
            let d = PrinterDrawing.make(shape)
            XCTAssertFalse(d.structure.isEmpty, "\(shape) has no structure")
            XCTAssertFalse(d.accent.isEmpty, "\(shape) has no accent")
            XCTAssertLessThanOrEqual(d.structure.boundingRect.maxX, 120)
            XCTAssertLessThanOrEqual(d.structure.boundingRect.maxY, 90)
        }
    }

    func testStepIllustrationKeywordMapping() {
        XCTAssertEqual(StepIllustration.kind(for: "code_field"), .code)
        XCTAssertEqual(StepIllustration.kind(for: "qr_scan"), .qr)
        XCTAssertEqual(StepIllustration.kind(for: "menu_toggle"), .toggle)
        XCTAssertEqual(StepIllustration.kind(for: "wifi"), .wifi)
        XCTAssertEqual(StepIllustration.kind(for: "menu_network"), .menu(highlight: 2))
        XCTAssertEqual(StepIllustration.kind(for: nil), .menu(highlight: 1))
        XCTAssertEqual(StepIllustration.kind(for: "something_new"), .menu(highlight: 1))
    }

    func testLightAndDarkPalettesDiffer() {
        let light = UITraitCollection(userInterfaceStyle: .light)
        let dark = UITraitCollection(userInterfaceStyle: .dark)
        let bg = UIColor(Theme.bg)
        var l = (CGFloat(0), CGFloat(0), CGFloat(0), CGFloat(0)), d = l
        bg.resolvedColor(with: light).getRed(&l.0, green: &l.1, blue: &l.2, alpha: &l.3)
        bg.resolvedColor(with: dark).getRed(&d.0, green: &d.1, blue: &d.2, alpha: &d.3)
        XCTAssertEqual(l.0, 0xF5 / 255.0, accuracy: 0.005)   // #F5FBF7
        XCTAssertEqual(d.0, 0x15 / 255.0, accuracy: 0.005)   // #15151A
    }
}

final class RemovalPlanTests: XCTestCase {
    private func rec(_ id: String, frames: Int) -> Recording {
        Recording(jobId: id, file: "f", startedAt: Date(), endedAt: nil, outcome: "", frames: frames, hasVideo: false, flags: [])
    }

    func testKeepHistoryDeletesOnlyCredentials() {
        let plan = RemovalPlan.make(printerName: "A1", recordings: [rec("a", frames: 100), rec("b", frames: 50)], keepHistory: true)
        XCTAssertEqual(plan.willDelete.map(\.title), ["Pairing details"])
        XCTAssertEqual(plan.willKeep.map(\.title), ["Camera recordings", "Print history"])
        XCTAssertTrue(plan.willKeep[0].detail.contains("2 recordings"))
        XCTAssertTrue(plan.willKeep[0].detail.contains("150"))
    }

    func testDeletingHistoryListsRecordingsAndHistoryAsDeleted() {
        let plan = RemovalPlan.make(printerName: "A1", recordings: [rec("a", frames: 10)], keepHistory: false)
        XCTAssertEqual(plan.willDelete.map(\.title), ["Pairing details", "Camera recordings", "Print history"])
        XCTAssertTrue(plan.willKeep.isEmpty)
        XCTAssertTrue(plan.willDelete[1].detail.contains("1 recording,"))
    }

    func testEmptyHistoryIsStatedPlainly() {
        let plan = RemovalPlan.make(printerName: "A1", recordings: [], keepHistory: false)
        XCTAssertEqual(plan.willDelete[1].detail, "No recordings.")
    }
}

final class FormatTests: XCTestCase {
    func testDuration() {
        XCTAssertEqual(Format.duration(8_040), "2h 14m")
        XCTAssertEqual(Format.duration(300), "5m")
        XCTAssertEqual(Format.duration(10), "<1m")
    }

    func testEtaToday() {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        let eta = now.addingTimeInterval(3 * 3600 + 600)
        let text = Format.eta(eta, now: now, calendar: cal)
        XCTAssertTrue(text.hasPrefix("Done "), text)
        XCTAssertTrue(text.hasSuffix("(3h 10m left)"), text)
        XCTAssertEqual(Format.eta(now.addingTimeInterval(-5), now: now, calendar: cal), "Finishing")
    }

    func testPercentAndTemps() {
        XCTAssertEqual(Format.percent(0.634), "63%")
        XCTAssertEqual(Format.percent(1.4), "100%")
        XCTAssertEqual(Format.heater(.init(current: 249.6, target: 250)), "250° / 250°")
        XCTAssertEqual(Format.heater(.init(current: 24.2, target: 0)), "24°")
    }
}
