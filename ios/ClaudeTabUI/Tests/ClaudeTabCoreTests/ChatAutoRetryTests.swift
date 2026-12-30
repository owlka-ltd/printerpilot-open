import Testing
@testable import ClaudeTabCore

/// Another app: a photo said "Didn't send" because the server was restarting, and stayed that way. After the
/// per-request retry gives up, a photo or a message tries again BY ITSELF; only a refusal stops it.
@Suite("ChatAutoRetry: never left at Didn't send for a server that was only away")
struct ChatAutoRetryTests {
    @Test func backsOffThenKeepsTryingEvery30s() {
        #expect(ChatAutoRetry.delay(afterFailedRound: 1, status: nil) == 5)
        #expect(ChatAutoRetry.delay(afterFailedRound: 2, status: nil) == 10)
        #expect(ChatAutoRetry.delay(afterFailedRound: 3, status: nil) == 20)
        #expect(ChatAutoRetry.delay(afterFailedRound: 4, status: nil) == 30)
        #expect(ChatAutoRetry.delay(afterFailedRound: 500, status: nil) == 30)      // never gives up while it is still there
    }

    @Test func serverTroubleIsRetried() {
        for s in [500, 502, 503, 504, 408, 429] { #expect(ChatAutoRetry.delay(afterFailedRound: 1, status: s) != nil, "\(s)") }
    }

    /// A photo refused (422, a server limit since lifted) stayed "Didn't send". A refusal is asked again, slowly (backing off to every 15 min, so a big file is not sent again and
    /// again), for as long as the file is still there. MUTATION: return nil for a refusal -> this fails.
    @Test func aRefusalIsAskedAgainSlowly() {
        for s in [400, 401, 403, 404, 413, 415, 422] {
            #expect(ChatAutoRetry.isRefusal(s), "\(s)")
            #expect(ChatAutoRetry.delay(afterFailedRound: 1, status: s) == 60, "\(s)")
            #expect(ChatAutoRetry.delay(afterFailedRound: 3, status: s) == 300, "\(s)")
            #expect(ChatAutoRetry.delay(afterFailedRound: 99, status: s) == 900, "\(s)")   // slows, never stops
        }
        for s in [nil, 408, 429, 500, 503] as [Int?] { #expect(!ChatAutoRetry.isRefusal(s)) }
        #expect(ChatAutoRetry.delay(afterFailedRound: 0, status: 422) == nil)
    }
}
