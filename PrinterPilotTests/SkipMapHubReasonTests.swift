import XCTest
@testable import PrinterPilot

/// The skip map shows the hub's reason when the hub gives one (#161 added it), else its own fixed line.
/// Mutation that must turn each red: make `checkObjects` skip the 404 branch (reason lost), or make `loadFailureText`
/// always return `noObjectsFallback`.
final class SkipMapHubReasonTests: XCTestCase {
    private static let reason = "This print's file has no object labels, so parts can't be skipped. Files prepared by PrinterPilot have them."

    private func failure(status: Int, body: String) -> Error {
        do { try HTTPHubClient.checkObjects(status: status, data: Data(body.utf8)); return NSError(domain: "none", code: 0) }
        catch { return error }
    }

    func testHubReasonOn404IsWhatTheMapSays() {
        let e = failure(status: 404, body: #"{"reason":"\#(Self.reason)","fix":""}"#)
        XCTAssertEqual(SkipPlan.loadFailureText(e), Self.reason)
    }

    func testReasonAndFixAreBothShown() {
        let e = failure(status: 404, body: #"{"reason":"No file yet.","fix":"Try again shortly."}"#)
        XCTAssertEqual(SkipPlan.loadFailureText(e), "No file yet. Try again shortly.")
    }

    func testBare404FallsBackToTheFixedLine() {
        for body in ["", "{}", #"{"reason":"","fix":""}"#, "not json"] {
            XCTAssertEqual(SkipPlan.loadFailureText(failure(status: 404, body: body)), SkipPlan.noObjectsFallback, body)
        }
    }

    func testOtherRoutesStillMap404ToNotFound() {
        XCTAssertThrowsError(try HTTPHubClient.check(status: 404, data: Data(#"{"reason":"x"}"#.utf8))) {
            XCTAssertEqual($0 as? HubError, .notFound)
        }
    }

    func testNon404ErrorsStillShowTheirOwnWords() {
        let e = failure(status: 502, body: #"{"reason":"The printer did not answer."}"#)
        XCTAssertEqual(SkipPlan.loadFailureText(e), "The printer did not answer.")
    }
}
