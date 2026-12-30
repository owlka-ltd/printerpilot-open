import Foundation
import QuartzCore
import SwiftUI

/// HOW LONG THE MAIN THREAD WAS UNABLE TO ANSWER, measured from INSIDE the app.
///
/// WHY THIS EXISTS. The camera sheet's close button froze for eight to ten seconds on the user's phone, after he had already asked
/// for responsiveness to be fixed more than once Nothing in the test suite could have caught it, because nothing measured the one
/// thing he feels: whether the main thread is free to answer a touch. This does, and the responsiveness tour
/// (`PrinterPilotUITests/ResponsivenessTourUITests.swift`) fails any screen that blocks it for more than 250 ms while it opens or
/// closes.
///
/// HOW IT MEASURES. A background thread posts a tiny block to the main queue, waits for it to run, and records how long
/// that took; then it sleeps `interval` and does it again. A free main thread answers in well under a millisecond. A main
/// thread busy decoding, sorting, building a mesh or sleeping answers only when that work ends, so the wait IS the stall,
/// to within one `interval`. The ping is a main-QUEUE block, which the run loop services in every mode (including the
/// tracking mode a scroll runs in), so a scroll does not hide a stall and does not cause one.
///
/// It runs ONLY when the process was launched with `PP_STALL_LOG` naming a file (the UI tests set it), and only in DEBUG
/// builds: a customer's app never starts the thread. Each stall over `thresholdMs` is one JSON line in that file, with
/// the wall-clock time the main thread stopped answering, so a test on the same Mac can line it up with what it tapped.
/// The first line names the bundle and process that measured, which is how the tour proves it read the APP's main
/// thread and not its own.
final class MainThreadWatchdog: @unchecked Sendable {
    struct Stall: Equatable, Sendable {
        /// Wall-clock seconds since 1970 when the main thread was asked and did not answer.
        var start: Double
        var ms: Double
        /// DEBUG builds with sampling on: the app functions the main thread was found in while it was stuck, most-sampled
        /// first, as "count name". This is what names the function to fix. Empty when sampling is off.
        var hot: [String] = []
    }

    let thresholdMs: Double
    let interval: TimeInterval
    private let onStall: @Sendable (Stall) -> Void
    private let lock = NSLock()
    private var running = false
    private var longest: Double = 0
    private var thread: Thread?

    /// Sample the main thread's stack every 10 ms while it is stuck (DEBUG only; see `MainStackSampler`).
    let samples: Bool
    #if DEBUG
    private let sampler: MainStackSampler?
    #endif

    /// Must be created ON the main thread when `samples` is true: that is how it learns which thread to sample.
    init(thresholdMs: Double = 50, interval: TimeInterval = 0.01, samples: Bool = false,
         onStall: @escaping @Sendable (Stall) -> Void) {
        self.thresholdMs = thresholdMs
        self.interval = interval
        self.onStall = onStall
        self.samples = samples
        #if DEBUG
        sampler = samples && Thread.isMainThread ? MainStackSampler() : nil
        #endif
    }

    /// The longest wait seen since `start()`, in milliseconds, stalls under the threshold included.
    var longestMs: Double { lock.lock(); defer { lock.unlock() }; return longest }

    func start() {
        lock.lock()
        guard !running else { lock.unlock(); return }
        running = true
        longest = 0
        lock.unlock()
        let t = Thread { [weak self] in self?.loop() }
        t.name = "MainThreadWatchdog"
        t.qualityOfService = .userInteractive
        thread = t
        t.start()
    }

    func stop() {
        lock.lock(); running = false; lock.unlock()
    }

    private var isRunning: Bool { lock.lock(); defer { lock.unlock() }; return running }

    private func loop() {
        while isRunning {
            let wall = Date().timeIntervalSince1970
            let sent = CACurrentMediaTime()
            let answered = DispatchSemaphore(value: 0)
            DispatchQueue.main.async { answered.signal() }
            #if DEBUG
            var stacks: [[UInt]] = []
            // 2 ms between looks once it is stuck: enough samples to name the function in a 250 ms stall.
            while answered.wait(timeout: .now() + 0.002) == .timedOut {
                // Stuck for 10 ms already: look at where the main thread is, and keep looking until it answers.
                if let sampler, stacks.count < 2_000 { stacks.append(sampler.sample()) }
            }
            #else
            answered.wait()
            #endif
            let ms = (CACurrentMediaTime() - sent) * 1000
            lock.lock(); if ms > longest { longest = ms }; lock.unlock()
            if ms >= thresholdMs {
                var stall = Stall(start: wall, ms: ms)
                #if DEBUG
                var counts: [String: Int] = [:]
                if let sampler, ms >= thresholdMs * 2 {
                    for st in stacks { for name in Set(sampler.names(for: st)) { counts[name, default: 0] += 1 } }
                }
                stall.hot = counts.sorted { $0.value > $1.value || ($0.value == $1.value && $0.key < $1.key) }
                    .prefix(25).map { "\($0.value) \($0.key)" }
                #endif
                onStall(stall)
            }
            Thread.sleep(forTimeInterval: interval)
        }
    }
}

#if DEBUG
/// Where the main thread is, read from another thread: suspend it, read its registers, walk its frame-pointer chain (arm64
/// keeps one in every DEBUG build), resume it. Each return address is named with `dladdr`, and only frames in the app's
/// own image are kept, so a stall is reported as the app functions it was spent in, not as SwiftUI and CoreFoundation.
/// DEBUG only: suspending the main thread is a diagnostic act, never something a customer's app does.
final class MainStackSampler: @unchecked Sendable {
    private let main: thread_act_t
    private let appImage: UnsafeRawPointer?
    /// Allocated once. NOTHING may allocate while the main thread is suspended: it may be holding the malloc lock.
    private let buffer = UnsafeMutablePointer<UInt>.allocate(capacity: 132)

    init() {
        main = mach_thread_self()
        var info = Dl_info()
        // Any function of this module locates the image that holds the app's code (the `.debug.dylib` in a DEBUG build).
        let probe = unsafeBitCast(MainStackSampler.marker as @convention(c) () -> Void, to: UnsafeRawPointer.self)
        appImage = dladdr(probe, &info) != 0 ? UnsafeRawPointer(info.dli_fbase) : nil
    }

    private static let marker: @convention(c) () -> Void = {}

    /// The return addresses on the main thread's stack right now, innermost first.
    func sample() -> [UInt] {
        var n = 0
        guard thread_suspend(main) == KERN_SUCCESS else { return [] }
        #if arch(arm64)
        var state = arm_thread_state64_t()
        var count = mach_msg_type_number_t(MemoryLayout<arm_thread_state64_t>.size / MemoryLayout<UInt32>.size)
        let kr = withUnsafeMutablePointer(to: &state) {
            $0.withMemoryRebound(to: natural_t.self, capacity: Int(count)) { thread_get_state(main, ARM_THREAD_STATE64, $0, &count) }
        }
        if kr == KERN_SUCCESS {
            buffer[0] = UInt(state.__pc); buffer[1] = UInt(state.__lr); n = 2
            var fp = UInt(state.__fp)
            while fp != 0, fp % 8 == 0, n < 132 {
                guard let frame = UnsafePointer<UInt>(bitPattern: fp) else { break }
                let next = frame[0], ret = frame[1]
                if ret == 0 { break }
                buffer[n] = ret; n += 1
                if next <= fp { break }
                fp = next
            }
        }
        #endif
        thread_resume(main)
        return (0..<n).map { buffer[$0] }
    }

    private var names: [UInt: (name: String, mine: Bool)?] = [:]

    /// Names for one sample's addresses, AFTER the stall: `dladdr` is slow, so it is never called while the main thread waits
    /// to be looked at again, and each address is looked up once per run.
    func names(for pcs: [UInt]) -> [String] {
        var out: [String] = []
        for (i, pc) in pcs.enumerated() {
            if names[pc] == nil {
                var info = Dl_info()
                if let addr = UnsafeRawPointer(bitPattern: pc), dladdr(addr, &info) != 0, let sym = info.dli_sname {
                    names[pc] = (String(cString: sym), appImage == nil || UnsafeRawPointer(info.dli_fbase) == appImage)
                } else {
                    names[pc] = .some(nil)
                }
            }
            guard let found = names[pc] ?? nil else { continue }
            // The innermost frames from ANY library too, marked "leaf": a stall spent wholly inside SwiftUI layout, image
            // decoding or an accessibility snapshot has no app frame, and this says which of those it was.
            if i < 3 && !found.mine { out.append("leaf " + found.name) }
            if found.mine { out.append(found.name) }
        }
        return out
    }
}

/// The file the watchdog and the screen probes write to, when a test asked for one. One JSON object per line:
/// `{"kind":"start",...}` once, then `{"kind":"stall","start":<s>,"ms":<ms>}` and `{"kind":"screen","screen":...}`.
enum StallLog {
    private static let queue = DispatchQueue(label: "StallLog")
    nonisolated(unsafe) private static var handle: FileHandle?
    nonisolated(unsafe) private static var watchdog: MainThreadWatchdog?

    static var path: String? {
        let p = ProcessInfo.processInfo.environment["PP_STALL_LOG"]
        return (p?.isEmpty ?? true) ? nil : p
    }

    /// Starts the watchdog if, and only if, `PP_STALL_LOG` is set. Called once, at launch.
    static func startIfAsked() {
        guard let path, watchdog == nil else { return }
        FileManager.default.createFile(atPath: path, contents: nil)
        handle = FileHandle(forWritingAtPath: path)
        write(["kind": "start", "bundle": Bundle.main.bundleIdentifier ?? "", "process": ProcessInfo.processInfo.processName,
               "pid": Int(ProcessInfo.processInfo.processIdentifier), "t": Date().timeIntervalSince1970])
        let w = MainThreadWatchdog(thresholdMs: 50, samples: true) { s in
            write(["kind": "stall", "start": s.start, "ms": (s.ms * 10).rounded() / 10, "hot": s.hot])
        }
        watchdog = w
        w.start()
        DispatchQueue.main.async { TouchStamps.install() }
    }

    static func screen(_ name: String, _ event: String) {
        guard handle != nil else { return }
        write(["kind": "screen", "screen": name, "event": event, "t": Date().timeIntervalSince1970])
    }

    /// `{"kind":"touch","phase":"down"|"up"|"cancel","t":...}` for every finger that touches the app (see `TouchStamps`).
    static func touch(_ phase: String) {
        guard handle != nil else { return }
        write(["kind": "touch", "phase": phase, "t": Date().timeIntervalSince1970])
    }

    /// `{"kind":"screen","event":"frame",...}` at the first display refresh after the screen appeared: the screen's first
    /// frame has been committed by then and is going to the glass. The UX sweep's tap latency is touch "up" to this.
    @MainActor static func firstFrame(_ name: String) {
        guard handle != nil else { return }
        FrameStamp.once { screen(name, "frame") }
    }

    private static func write(_ obj: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]) else { return }
        queue.async {
            handle?.write(data)
            handle?.write(Data([0x0A]))
        }
    }

    /// `PP_INJECT_MAIN_STALL=<screen>:<ms>` (on appear) or `<screen>/close:<ms>` (on disappear): sleeps the MAIN thread
    /// that long when the screen does that, so the tour can prove it fails on a stall it did not cause itself.
    static func injectedStallMs(screen: String, event: String) -> Double? {
        guard let spec = ProcessInfo.processInfo.environment["PP_INJECT_MAIN_STALL"], !spec.isEmpty else { return nil }
        let want = event == "appear" ? screen : "\(screen)/close"
        for part in spec.split(separator: ",") {
            let kv = part.split(separator: ":")
            if kv.count == 2, kv[0] == want, let ms = Double(kv[1]) { return ms }
        }
        return nil
    }
}

/// One display-link tick, then gone.
@MainActor private final class FrameStamp: NSObject {
    private var link: CADisplayLink?
    private var done: (() -> Void)?
    private static var live: Set<FrameStamp> = []

    static func once(_ done: @escaping () -> Void) {
        let s = FrameStamp()
        s.done = done
        s.link = CADisplayLink(target: s, selector: #selector(tick))
        s.link?.add(to: .main, forMode: .common)
        live.insert(s)
    }

    @objc private func tick() {
        link?.invalidate(); link = nil
        done?(); done = nil
        Self.live.remove(self)
    }
}

/// When a finger goes down and comes up on the app, in the stall log. A passive recogniser on every window: it never
/// recognises, never delays or cancels a touch, and recognises alongside everything else, so it changes nothing it sees.
/// UIKit runs a button's action on touch UP, so "up" is the moment the tap was made.
@MainActor enum TouchStamps {
    private static var observer: NSObjectProtocol?

    static func install() {
        guard observer == nil else { return }
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes { scene.windows.forEach(add) }
        observer = NotificationCenter.default.addObserver(forName: UIWindow.didBecomeVisibleNotification, object: nil,
                                                          queue: .main) { note in
            MainActor.assumeIsolated { (note.object as? UIWindow).map(add) }
        }
    }

    private static func add(_ w: UIWindow) {
        guard !(w.gestureRecognizers ?? []).contains(where: { $0 is Recogniser }) else { return }
        w.addGestureRecognizer(Recogniser())
    }

    private final class Recogniser: UIGestureRecognizer, UIGestureRecognizerDelegate {
        init() {
            super.init(target: nil, action: nil)
            cancelsTouchesInView = false
            delaysTouchesBegan = false
            delaysTouchesEnded = false
            delegate = self
        }
        override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) { StallLog.touch("down") }
        override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) { StallLog.touch("up"); state = .failed }
        override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) { StallLog.touch("cancel"); state = .failed }
        func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith o: UIGestureRecognizer) -> Bool { true }
    }
}

private struct StallProbe: ViewModifier {
    let name: String
    func body(content: Content) -> some View {
        content
            .onAppear {
                StallLog.screen(name, "appear")
                StallLog.firstFrame(name)
                if let ms = StallLog.injectedStallMs(screen: name, event: "appear") { Thread.sleep(forTimeInterval: ms / 1000) }
            }
            .onDisappear {
                StallLog.screen(name, "disappear")
                if let ms = StallLog.injectedStallMs(screen: name, event: "disappear") { Thread.sleep(forTimeInterval: ms / 1000) }
            }
    }
}
#endif

extension View {
    /// Names this screen in the stall log (DEBUG, and only when a test asked for the log). No effect in a release build.
    @ViewBuilder func stallProbe(_ name: String) -> some View {
        #if DEBUG
        modifier(StallProbe(name: name))
        #else
        self
        #endif
    }
}

/// A named MOMENT, for the UX sweep's tap latency (`SweepCase.tapLatency`): "appear" now and "frame" at the next display
/// refresh, so the frame that shows what this action changed (a "Sending…" label, a sheet beginning to close) is timed
/// from the finger lifting. Call it from the action itself. DEBUG only, and only when a test asked for the log.
@MainActor func stallMark(_ name: String) {
    #if DEBUG
    StallLog.screen(name, "appear")
    StallLog.firstFrame(name)
    #endif
}
