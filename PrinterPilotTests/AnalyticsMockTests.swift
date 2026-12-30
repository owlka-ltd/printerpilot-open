import XCTest
@testable import PrinterPilot

final class AnalyticsMockTests: XCTestCase {
    func testMockAnalyticsThroughTheProtocol() async throws {
        let hub: HubAPI = MockHub(ticking: false)
        let a = try await hub.analytics(printerId: "sv08-max")
        XCTAssertFalse(a.speedGraph.isEmpty)
        XCTAssertEqual(a.etaHistory.count, 21)
        XCTAssertEqual(a.speedGraph.filter { $0.status == "current" }.count, 1)
        XCTAssertNotNil(EtaInfo.drift(a.etaHistory))
        let idle = try await hub.analytics(printerId: "a1")
        XCTAssertTrue(idle.isEmpty)
    }
}
