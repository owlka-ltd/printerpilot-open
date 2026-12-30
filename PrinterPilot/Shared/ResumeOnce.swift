import Foundation

/// A `CheckedContinuation` that can be handed to a callback which does not keep its side of the bargain.
///
/// WHY THIS EXISTS. Four TestFlight crash reports for build 1.0 (12) -- every one on The
/// user's iPhone -- are byte-identical in the crashing frames:
///
///     EXC_BREAKPOINT (SIGTRAP)
///     0  libswiftCore           _assertionFailure(_:_:file:line:flags:)
///     1  libswift_Concurrency   CheckedContinuation.resume(throwing:)
///     2  PrinterPilot           closure #1 in closure #1 in URLSessionRelaySocket.ping()  (RelayLink.swift:101)
///     3  thunk for @escaping @Sendable (Error?) -> ()
///     4  libdispatch            _dispatch_call_block_and_release
///
/// That trap has exactly one cause: a continuation resumed twice. `ping()` made a FRESH continuation per call
/// and only one closure could ever see it, so the closure itself ran twice -- the second time with an error,
/// which is why the trap is on the THROWING resume. Resuming a checked continuation twice is not a recoverable
/// error, it is a deliberate process abort, so the app died mid-gesture with no message.
///
/// THE OPPOSITE FAILURE IS WORSE, so this type guarantees EXACTLY once, never zero. A continuation that is
/// never resumed leaves its task awaiting for the lifetime of the process; in the relay keepalive that would
/// freeze the connection silently, with no crash report to find it by. Two halves give the guarantee:
///
///  * `resume` is serialised by a lock, so the FIRST caller on any queue wins and later ones are dropped.
///  * `deinit` resumes with `whenDropped` if nobody ever did, so a callback released without firing gives the
///    awaiting task a stated answer instead of hanging forever. Note the limit: this rescues a DROPPED
///    callback, not a RETAINED one. A framework that holds the handler and simply never calls it still hangs,
///    exactly as before -- nothing here is a timeout.
///
/// It is `@unchecked Sendable` because `NSLock` makes it so in fact: every access to `continuation` is inside
/// the lock, and `whenDropped` is immutable. The callers that need this are `@unchecked Sendable` themselves
/// and were making that promise without keeping it -- a plain `var resumed = false` is itself the race, since
/// these callbacks arrive on whichever dispatch lane the framework happens to be draining (the four crashes
/// landed on threads 1, 3, 8 and 9).
final class ResumeOnce<T, Failure: Error>: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<T, Failure>?
    private let whenDropped: Result<T, Failure>

    /// - Parameter whenDropped: what the awaiting task is given if every reference to the callback is released
    ///   without it resuming. Pick the answer that is honest when the callback never came -- for a socket
    ///   that is "the connection went away", not a success.
    init(_ continuation: CheckedContinuation<T, Failure>, whenDropped: Result<T, Failure>) {
        self.continuation = continuation
        self.whenDropped = whenDropped
    }

    /// Resumes the continuation if it has not been resumed already.
    /// - Returns: `true` if this call is the one that resumed it, `false` if someone got there first. Tests
    ///   assert on this; production code ignores it, which is the point -- a caller does not have to know
    ///   whether its callback is being invoked for the second time.
    @discardableResult
    func resume(with result: Result<T, Failure>) -> Bool {
        lock.lock()
        guard let continuation else { lock.unlock(); return false }
        self.continuation = nil
        lock.unlock()
        // OUTSIDE THE LOCK, deliberately. Resuming runs the awaiting task's continuation, which is arbitrary
        // code; holding a lock across it invites a deadlock for no gain. The hand-off above has already made
        // this call the only one that can get here.
        continuation.resume(with: result)
        return true
    }

    @discardableResult
    func resume(returning value: T) -> Bool { resume(with: .success(value)) }

    deinit {
        // NEVER ZERO TIMES. Nothing else holds a reference, so if the continuation is still here the callback
        // was dropped un-fired and the task is still waiting. Answer it.
        _ = resume(with: whenDropped)
    }
}

extension ResumeOnce where Failure == Error {
    @discardableResult
    func resume(throwing error: Error) -> Bool { resume(with: .failure(error)) }
}

extension ResumeOnce where T == Void {
    @discardableResult
    func resume() -> Bool { resume(with: .success(())) }
}
