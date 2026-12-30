import XCTest
@testable import PrinterPilot

/// The watchdog behind the responsiveness tour (`ResponsivenessTourUITests`), held on its own: a blocked main thread is
/// measured, at about the time it was blocked for, and nothing else is.
final class MainThreadWatchdogTests: XCTestCase {
    private final class Box: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [MainThreadWatchdog.Stall] = []
        func add(_ s: MainThreadWatchdog.Stall) { lock.lock(); list.append(s); lock.unlock() }
        var all: [MainThreadWatchdog.Stall] { lock.lock(); defer { lock.unlock() }; return list }
    }

    private func spin(_ seconds: TimeInterval) { RunLoop.current.run(until: Date().addingTimeInterval(seconds)) }

    func testA400msMainThreadSleepIsOneStallOfAbout400ms() {
        let box = Box()
        let w = MainThreadWatchdog(thresholdMs: 100, interval: 0.005) { box.add($0) }
        w.start()
        spin(0.3)
        let before = Date().timeIntervalSince1970
        Thread.sleep(forTimeInterval: 0.4)     // the main thread, blocked
        spin(0.3)
        w.stop()
        spin(0.05)
        // The stall that covers the sleep. A hosted test shares the main thread with the app it runs in, which may be busy
        // for a moment just before (seen: 80 ms of start-up work running straight into the sleep), so the stall may begin
        // a little early; it must still begin no later than the sleep and last at least as long.
        let covering = box.all.filter { $0.start <= before + 0.02 && $0.start + $0.ms / 1000 >= before + 0.38 }
        XCTAssertEqual(covering.count, 1, "one stall covers the 400 ms sleep: \(box.all)")
        let s = covering.first
        XCTAssertGreaterThanOrEqual(s?.ms ?? 0, 380)
        XCTAssertLessThan(s?.ms ?? .infinity, 1_000)
        XCTAssertEqual(s?.start ?? 0, before, accuracy: 0.25)
    }

    func testAnIdleMainThreadAndABusyBackgroundThreadRecordNothing() {
        let box = Box()
        let w = MainThreadWatchdog(thresholdMs: 100, interval: 0.005) { box.add($0) }
        w.start()
        let done = expectation(description: "background work")
        DispatchQueue.global().async { Thread.sleep(forTimeInterval: 0.4); done.fulfill() }
        wait(for: [done], timeout: 5)
        spin(0.2)
        w.stop()
        XCTAssertTrue(box.all.isEmpty, "work off the main thread is not a stall: \(box.all)")
        XCTAssertLessThan(w.longestMs, 100)
    }
}
