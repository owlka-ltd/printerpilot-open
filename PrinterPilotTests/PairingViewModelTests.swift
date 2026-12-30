import XCTest
@testable import PrinterPilot

@MainActor
final class PairingViewModelTests: XCTestCase {
    private func vm() -> (PairingViewModel, MockHub) {
        let hub = MockHub(ticking: false)
        return (PairingViewModel(hub: hub), hub)
    }

    func testStartScansThenShowsFound() async {
        let (vm, _) = vm()
        XCTAssertEqual(vm.screen, .scanning)
        await vm.start()
        XCTAssertEqual(vm.screen, .found)
        XCTAssertEqual(vm.discovered.count, 3)
        XCTAssertNotNil(vm.catalogue)
        XCTAssertFalse(vm.canGoBack)
    }

    func testBambuDiscoveryGoesThroughTheChoiceScreenThenStepsThenCapabilityThenNamingThenDone() async throws {
        let (vm, _) = vm()
        await vm.start()
        let bambu = try XCTUnwrap(vm.discovered.first { $0.family == .bambu })
        vm.select(bambu)
        XCTAssertEqual(vm.screen, .bambuChoice)
        XCTAssertEqual(vm.target?.steps.count, 3, "steps come from the catalogue entry for P1S")
        XCTAssertEqual(vm.credentials["serial"], "01P00A000000042", "serial from discovery is prefilled")

        vm.chooseBambuMode(.fullControl)
        XCTAssertEqual(vm.screen, .steps)
        XCTAssertEqual(vm.fieldsToAsk, ["access_code", "serial"])

        // empty access code is rejected without calling the hub
        await vm.submitCredentials()
        XCTAssertEqual(vm.screen, .steps)
        XCTAssertNotNil(vm.validationMessage)

        vm.credentials["access_code"] = "12345678"
        await vm.submitCredentials()
        XCTAssertEqual(vm.screen, .capability)
        let paired = try XCTUnwrap(vm.paired)
        XCTAssertEqual(paired.tier, .control, "tier earned is shown from the hub's answer")
        XCTAssertFalse(vm.canGoBack, "no way back into a form once paired")

        vm.continueFromCapability()
        XCTAssertEqual(vm.screen, .naming)
        vm.name = "Shop P1S"
        vm.colour = "#4285F4"
        await vm.finishNaming()
        XCTAssertEqual(vm.screen, .done)
        XCTAssertEqual(vm.paired?.name, "Shop P1S")
        XCTAssertEqual(vm.paired?.colour, "#4285F4")
    }

    func testBackWalksTheStackInReverse() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.select(try XCTUnwrap(vm.discovered.first { $0.family == .bambu }))
        vm.chooseBambuMode(.watchOnly)
        XCTAssertEqual(vm.screen, .steps)
        vm.back(); XCTAssertEqual(vm.screen, .bambuChoice)
        vm.back(); XCTAssertEqual(vm.screen, .found)
        XCTAssertFalse(vm.canGoBack)
    }

    func testAlreadyPairedPrinterCannotBeSelected() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.select(try XCTUnwrap(vm.discovered.first { $0.alreadyPaired }))
        XCTAssertEqual(vm.screen, .found)
        XCTAssertNil(vm.target)
    }

    func testNonBambuSkipsTheBambuScreen() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.select(try XCTUnwrap(vm.discovered.first { $0.family == .prusalink }))
        XCTAssertEqual(vm.screen, .steps)
        XCTAssertEqual(vm.fieldsToAsk, ["api_key"], "host is known from discovery so it is not asked")
    }

    func testManualRouteEnterIPThenBrandThenModelThenSteps() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.chooseEnterIP()
        XCTAssertEqual(vm.screen, .enterIP)
        vm.manualHost = "  "
        vm.submitManualHost()
        XCTAssertEqual(vm.screen, .enterIP, "blank address is refused")
        XCTAssertNotNil(vm.validationMessage)

        vm.manualHost = "192.168.1.x"
        vm.submitManualHost()
        XCTAssertEqual(vm.screen, .brandGrid)
        let sovol = try XCTUnwrap(vm.brandForGrid.first { $0.name == "Sovol" })
        vm.selectBrand(sovol)
        XCTAssertEqual(vm.screen, .modelGrid(brandId: "sovol"))
        let model = try XCTUnwrap(sovol.models.first { $0.name == "SV08 Max" })
        vm.selectModel(model, of: sovol)
        XCTAssertEqual(vm.screen, .steps)
        XCTAssertEqual(vm.target?.host, "192.168.1.x")
        XCTAssertEqual(vm.target?.shape, .corexy_enclosed)
        XCTAssertEqual(vm.fieldsToAsk, [], "host already typed; Sovol needs nothing else")
        await vm.submitCredentials()
        XCTAssertEqual(vm.screen, .capability)
        XCTAssertEqual(vm.paired?.tier, .full)
    }

    func testNotListedRouteAsksForHostOnTheStepsScreen() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.chooseNotListed()
        XCTAssertEqual(vm.screen, .brandGrid)
        let creality = try XCTUnwrap(vm.brandForGrid.first { $0.name == "Creality" })
        vm.selectBrand(creality)
        vm.selectModel(creality.models[0], of: creality)
        XCTAssertEqual(vm.fieldsToAsk, ["host"])
        await vm.submitCredentials()
        XCTAssertEqual(vm.screen, .steps, "host is required")
        vm.credentials["host"] = "192.168.1.77"
        await vm.submitCredentials()
        XCTAssertEqual(vm.screen, .capability)
        XCTAssertEqual(vm.paired?.tier, .watch)
    }

    func testHubRefusalShowsReasonAndFixThenRetryReturnsToTheForm() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.select(try XCTUnwrap(vm.discovered.first { $0.family == .bambu }))
        vm.chooseBambuMode(.fullControl)
        vm.credentials["access_code"] = "00000000"   // MockHub refuses this one
        await vm.submitCredentials()
        guard case .failed(let f) = vm.screen else { return XCTFail("expected failure, got \(vm.screen)") }
        XCTAssertEqual(f.reason, "The printer refused that access code.")
        XCTAssertFalse(f.fix.isEmpty)
        XCTAssertNil(vm.paired)
        vm.retryAfterFailure()
        XCTAssertEqual(vm.screen, .steps)
        XCTAssertEqual(vm.credentials["access_code"], "00000000", "what they typed is kept")
    }

    func testNamingRequiresAName() async throws {
        let (vm, _) = vm()
        await vm.start()
        vm.select(try XCTUnwrap(vm.discovered.first { $0.family == .prusalink }))
        vm.credentials["api_key"] = "k"
        await vm.submitCredentials()
        vm.continueFromCapability()
        vm.name = "   "
        await vm.finishNaming()
        XCTAssertEqual(vm.screen, .naming)
        XCTAssertNotNil(vm.validationMessage)
    }

    func testDiscoveryFailureStillAllowsManualRoutes() async {
        let hub = FailingDiscoveryHub()
        let vm = PairingViewModel(hub: hub)
        await vm.start()
        XCTAssertEqual(vm.screen, .found)
        XCTAssertTrue(vm.discovered.isEmpty)
        XCTAssertNotNil(vm.loadError)
        vm.chooseNotListed()
        XCTAssertEqual(vm.screen, .brandGrid)
    }
}

private final class FailingDiscoveryHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    func discover() async throws -> [DiscoveredPrinter] { throw HubError.transport("down") }
    func catalogue() async throws -> Catalogue { MockHub.fixtureCatalogue }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}
