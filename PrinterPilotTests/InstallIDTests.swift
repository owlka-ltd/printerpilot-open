import XCTest
@testable import PrinterPilot

final class InstallIDTests: XCTestCase {
    private final class MemoryStore: SecretStore {
        var items: [String: String] = [:]
        func read(_ account: String) -> String? { items[account] }
        func write(_ value: String, account: String) throws { items[account] = value }
        func delete(_ account: String) { items[account] = nil }
    }

    func testTheIDIsMadeOnceAndThenReused() {
        let store = MemoryStore()
        let first = InstallID.current(store: store)
        XCTAssertNotNil(first)
        XCTAssertEqual(InstallID.current(store: store), first)
    }

    func testTwoInstallsGetDifferentIDs() {
        XCTAssertNotEqual(InstallID.current(store: MemoryStore()), InstallID.current(store: MemoryStore()))
    }
}
