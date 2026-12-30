import Foundation
import Testing
@testable import ClaudeTabCore

/// THE AGENT SHOWS A PICTURE OR FILE IN THE PHONE CHAT. claude_tab's `show_file` posts an assistant turn with payload kind
/// `shown_file`: a picture in `images`, anything else (a PDF) in `files`. Both must reach the transcript.
@Suite("Chat tab: files the assistant showed")
struct ShownFileTests {
    func dec<T: Decodable>(_ t: T.Type, _ s: String) throws -> T { try ChatCodec.decode(t, Data(s.utf8)) }

    /// MUTATION: drop `files` from the decoder -> `shown` is empty, red.
    @Test func aShownPdfDecodesAsAFile() throws {
        let t = try dec(ChatTurn.self, #"{"role":"assistant","text":"The sign","payload":{"kind":"shown_file","images":[],"files":[{"attachment_id":"f1","name":"sign.pdf","kind":"file","size_bytes":5120}]}}"#)
        #expect(t.payload?.files.map(\.name) == ["sign.pdf"])
        #expect(t.payload?.shown.map(\.attachmentId) == ["f1"])
        #expect(t.payload?.files.first?.isImage == false)
    }

    @Test func picturesComeFirstAndEachOnce() throws {
        let t = try dec(ChatTurn.self, #"{"role":"assistant","text":"x","payload":{"kind":"shown_file","images":[{"attachment_id":"i","kind":"image"}],"files":[{"attachment_id":"f","kind":"file"},{"attachment_id":"i","kind":"image"}]}}"#)
        #expect(t.payload?.shown.map(\.attachmentId) == ["i", "f"])
    }

    /// A shown file with no words still gets its CLAUDE row. MUTATION: rows check `images` only -> no row, red.
    @Test func aFileOnlyTurnIsARow() throws {
        let you = try dec(ChatTurn.self, #"{"role":"customer","text":"show me"}"#)
        let shown = try dec(ChatTurn.self, #"{"role":"assistant","text":"","payload":{"kind":"shown_file","files":[{"attachment_id":"f","name":"a.pdf","kind":"file"}]}}"#)
        let rows = ChatRow.rows([you, shown])
        #expect(rows.count == 2)
        if case .claude = rows[1] {} else { Issue.record("the shown file has no CLAUDE row") }
    }

    /// An older server's turn (no `files` key) still decodes, with none.
    @Test func anOlderTurnHasNoFiles() throws {
        let t = try dec(ChatTurn.self, #"{"role":"assistant","text":"hi","payload":{"images":[{"attachment_id":"i"}]}}"#)
        #expect(t.payload?.files.isEmpty == true)
        #expect(t.payload?.shown.count == 1)
    }
}
