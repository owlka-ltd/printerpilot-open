#if os(iOS)
import Foundation
import UIKit
import VideoPrep

/// What `VideoPrep` needs to know about the app: was it sent to the background during an encode (iOS takes the hardware
/// encoder away there), and wait until it is active again.
@MainActor
enum AppLifecycle {
    nonisolated private static let clock = BackgroundClock()
    nonisolated static var videoPrep: VideoPrep.Lifecycle {
        VideoPrep.Lifecycle(
            wasBackgroundedSince: { since in clock.wentToBackground(since: since) },
            waitUntilActive: {
                while await MainActor.run(body: { UIApplication.shared.applicationState != .active }) {
                    if Task.isCancelled { return }
                    try? await Task.sleep(nanoseconds: 500_000_000)
                }
            })
    }
}

/// The last time the app went to the background, recorded from the notification (thread-safe).
final class BackgroundClock: @unchecked Sendable {
    private let lock = NSLock()
    private var last: Date?
    private var token: NSObjectProtocol?
    init() {
        token = NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil,
                                                       queue: nil) { [weak self] _ in self?.mark() }
    }
    private func mark() { lock.lock(); last = Date(); lock.unlock() }
    func wentToBackground(since: Date) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard let last else { return false }
        return last >= since
    }
}
#endif
