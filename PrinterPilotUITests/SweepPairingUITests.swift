import XCTest

/// UX SWEEP, Add a printer (docs/ACTIONS.md ios.pairing.* and user.auth.pairing-by-code), against the workshop's fakes.
///
/// A NEW printer to pair: the workshop's fakes answer on loopback, so the Voron's fake is added a second time under the
/// address `localhost:<its port>` (a different address to the hub, the same fake printer answering), and the Bambu under
/// `localhost` (the hub's Bambu ports are redirected to the fake A1, which checks the serial and access code for real).
final class SweepPairingUITests: SweepCase {

    private func openAddPrinter() {
        launch()
        tab("Printers")
        see(el("printerCard-sv08-max"), "the workshop's printers loaded", 60)
        tap(el("managePrintersButton"), "Manage printers")
        tap(el("manageAddPrinter"), "Add a printer")
        see(app.navigationBars["Add printer"], "Add printer opened", 20)
    }

    /// The Voron fake's port, from the hub's own config.
    private func voronPort() -> String {
        let list = Hub.get("/v1/printers")
        let arr = (list as? [[String: Any]]) ?? ((list as? [String: Any])?["printers"] as? [[String: Any]]) ?? []
        let host = arr.first { $0["id"] as? String == "voron-bench" }?["host"] as? String ?? ""
        return host.split(separator: ":").last.map(String.init) ?? ""
    }

    private func printerIds() -> Set<String> {
        let list = Hub.get("/v1/printers")
        let arr = (list as? [[String: Any]]) ?? ((list as? [String: Any])?["printers"] as? [[String: Any]]) ?? []
        return Set(arr.compactMap { $0["id"] as? String })
    }

    // MARK: ios.pairing.find

    func testScanningThenEnterIPAndNotListedAreAlwaysOffered() {
        openAddPrinter()
        shot("scanning-or-found")
        // Scanning runs first, then the found list (or "nothing answered"), always with both ways round it.
        let enterIP = see(el("enterIPButton"), "Enter IP is offered", 30)
        see(el("notListedButton"), "My printer isn't listed is offered")
        let found = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'found-'"))
        see(found.firstMatch, "scanning lists the printers it found (the workshop's spare Trident and its Voron)", 30)
        shot("found")
        for f in found.allElementsBoundByIndex { XCTAssertTrue(f.label.count > 3, "a found printer names itself: \(f.label)") }
        XCTAssertTrue(found.allElementsBoundByIndex.contains { $0.label.contains("Trident") }, "the new printer is listed")
        // Enter IP: an empty address says what to type; an address moves on to the brand.
        tap(enterIP, "Enter IP address")
        let host = see(el("manualHostField"), "the address field")
        tap(el("manualHostNext"), "Next with nothing typed")
        see(el("validation"), "an empty address says what to type")
        shot("ip-empty")
        host.tap(); host.typeText("localhost:\(voronPort())")
        tap(el("manualHostNext"), "Next")
        see(starting("brand-"), "an address leads to the brand list")
        shot("brands")
        tap(el("pairBack"), "Back")
        see(el("manualHostField"), "Back returns to the address")
        tap(el("pairBack"), "Back again")
        see(el("notListedButton"), "and again to the start")
        tap(el("notListedButton"), "My printer isn't listed")
        see(starting("brand-"), "Not listed opens the brand list")
        covers("ios.pairing.find")
    }

    // MARK: ios.pairing.details + ios.pairing.finish (happy path)

    func testPairAKlipperPrinterNameItPickItsColourAndItIsOnTheHub() {
        let before = printerIds()
        openAddPrinter()
        // The workshop's network has one printer the hub has not been given (a Voron Trident, a fake that answers):
        // scanning finds it; tapping it fills in what was found.
        let spare = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'found-' AND label CONTAINS[c] 'Trident'")).firstMatch
        tap(spare, "the Voron Trident that scanning found", 40)
        if starting("brand-").waitForExistence(timeout: 3) { tap(el("brand-voron"), "Voron") }
        if starting("model-").waitForExistence(timeout: 3) { shot("models"); tap(el("model-voron-trident"), "Voron Trident") }
        see(el("pairButton"), "the pair step")
        shot("pair-step")
        tap(el("pairButton"), "Pair")
        // The capability line states what it can do, read from the printer.
        see(el("capabilityContinue"), "the printer answered and its capabilities are listed", 60)
        XCTAssertTrue(el("tierSummary").exists || text("control").exists, "the capability line says what it can do")
        shot("capability")
        tap(el("capabilityContinue"), "Continue")
        let name = see(el("nameField"), "name it")
        replaceText(name, "Trident (workshop)")
        let swatch = app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Colour '")).element(boundBy: 2)
        tap(swatch, "a colour")
        let colourHex = swatch.label.replacingOccurrences(of: "Colour ", with: "")
        shot("naming")
        tap(el("namingDone"), "Done")
        see(el("pairingFinished"), "it says the printer is on the floor", 30)
        shot("finished")
        let added = printerIds().subtracting(before)
        XCTAssertEqual(added.count, 1, "exactly one printer was added on the hub")
        let entry = ((Hub.get("/v1/printers") as? [[String: Any]]) ?? ((Hub.get("/v1/printers") as? [String: Any])?["printers"] as? [[String: Any]]) ?? [])
            .first { added.contains($0["id"] as? String ?? "") } ?? [:]
        XCTAssertEqual(entry["name"] as? String, "Trident (workshop)", "the hub has the name typed")
        XCTAssertEqual((entry["colour"] as? String)?.lowercased(), colourHex.lowercased(), "the hub has the colour picked")
        tap(el("pairingFinished"), "Back to the Floor")
        see(text("Trident (workshop)"), "the new printer shows on the Printers tab", 30)
        shot("on-the-floor")
        covers("ios.pairing.details", "ios.pairing.finish")
    }

    // MARK: ios.pairing.finish (failure, back, close)

    func testAFailedPairSaysWhyTryAgainGoesBackAndCloseLeaves() {
        let before = printerIds()
        openAddPrinter()
        tap(el("enterIPButton"), "Enter IP address", 30)
        let host = see(el("manualHostField"), "the address field")
        host.tap(); host.typeText(Self.deadHub)
        tap(el("manualHostNext"), "Next")
        tap(el("brand-voron"), "Voron")
        tap(el("model-voron-2-4"), "Voron 2.4")
        tap(el("pairButton"), "Pair")
        let why = see(el("failureReason"), "a printer that does not answer fails with a reason", 90)
        XCTAssertFalse(why.label.isEmpty, "the reason is in words")
        XCTAssertNil(why.label.range(of: #"Errno|Exception|Traceback|HTTP \d"#, options: .regularExpression), "plain words: \(why.label)")
        shot("failed")
        tap(el("tryAgain"), "Try again")
        XCTAssertTrue(gone(el("failureReason")), "Try again leaves the failure")
        shot("after-try-again")
        tap(el("pairClose"), "Close")
        XCTAssertTrue(gone(app.navigationBars["Add printer"], 10), "Close leaves Add printer")
        XCTAssertEqual(printerIds(), before, "nothing was added")
        covers("ios.pairing.finish")
    }

    // MARK: ios.pairing.bambu

    func testBambuCodeAndSerialWrongValuesSaySoRightOnesPair() {
        let before = printerIds()
        openAddPrinter()
        tap(el("enterIPButton"), "Enter IP address", 30)
        let host = see(el("manualHostField"), "the address field")
        host.tap(); host.typeText("localhost")
        tap(el("manualHostNext"), "Next")
        tap(el("brand-bambu"), "Bambu Lab")
        tap(el("model-a1"), "A1")
        see(el("bambuFull"), "the Bambu way-of-use choice")
        shot("bambu-choice")
        tap(el("bambuFull"), "Full control")
        let serial = see(el("field-serial"), "the serial field")
        let code = see(el("field-access_code"), "the access code field")
        shot("bambu-fields")
        tap(el("pairButton"), "Pair with nothing typed")
        see(el("validation"), "Pair with empty fields says what to fill in")
        serial.tap(); serial.typeText("03919D000000042")
        code.tap(); code.typeText("87654321")
        tap(el("pairButton"), "Pair with the wrong access code")
        let why = see(el("failureReason"), "a wrong access code is refused with a reason", 90)
        shot("bambu-wrong-code")
        XCTAssertNil(why.label.range(of: #"Errno|Exception|Traceback"#, options: .regularExpression), "plain words: \(why.label)")
        tap(el("tryAgain"), "Try again")
        let code2 = see(el("field-access_code"), "back on the fields")
        replaceText(code2, "12345678")
        tap(el("pairButton"), "Pair with the right code")
        see(el("capabilityContinue"), "the right code pairs", 90)
        shot("bambu-paired")
        XCTAssertEqual(printerIds().subtracting(before).count, 1, "one Bambu was added on the hub")
        covers("ios.pairing.bambu")
    }

    // MARK: user.auth.pairing-by-code

    func testAPhonePairsByTypingTheTwelveCharacterCode() {
        // The connected phone asks its hub for a code (Settings > Advanced > Show a code for another phone)...
        launch(env: ["PP_TEST_RELAY_URL": Workshop.relayURL])
        openSettings()
        tap(el("advancedConnectButton"), "Advanced")
        tap(el("showPairCode"), "Show a code for another phone")
        let shown = see(el("pairCodeShown"), "the hub gives a code", 30)
        let code = shown.label.filter { $0.isLetter || $0.isNumber }
        XCTAssertEqual(code.count, 12, "the code is 12 characters: \(shown.label)")
        shot("code-shown")
        // ...and a phone connected to nothing types it. This one disconnects first (the same screen), so it IS a phone
        // with no hub; the code is found through the relay (the workshop's stand-in), and nothing is done at a desktop.
        let disconnect = button("Disconnect from hub")
        scrollTo(disconnect)
        tap(disconnect, "Disconnect from hub")
        let field = see(el("pairCodeField"), "a phone connected to nothing offers the code box", 30)
        scrollTo(field)
        field.tap(); field.typeText(code)
        XCTAssertEqual((field.value as? String)?.filter { $0.isLetter || $0.isNumber }.count, 12, "the box holds the 12 characters")
        tap(el("pairCodeConnect"), "Connect")
        see(el("pairFingerprintConfirm"), "the code finds the hub and asks to compare", 40)
        see(el("pairFingerprintReject"), "with a way to say they differ")
        shot("compare")
        tap(el("pairFingerprintConfirm"), "They match, connect")
        if app.buttons["Close settings"].waitForExistence(timeout: 5) { app.buttons["Close settings"].firstMatch.tap() }
        if app.buttons["Close settings"].waitForExistence(timeout: 2) { app.buttons["Close settings"].firstMatch.tap() }
        tab("Printers")
        see(el("printerCard-sv08-max"), "paired by the code, the workshop's printers are back", 60)
        XCTAssertFalse(text("Can't reach your Mac").exists, "and live")
        shot("paired-by-code")
        covers("user.auth.pairing-by-code")
    }
}
