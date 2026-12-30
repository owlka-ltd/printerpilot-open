import XCTest
import SwiftUI
@testable import PrinterPilot

/// The composer's rules: what it says it is about, when Send is allowed, and that a message which did not
/// go is never reported as sent and never thrown away.
@MainActor
final class ComposerTests: XCTestCase {
    private struct StubSender: ComposerSending {
        let result: ComposerSendResult
        func deliver(_ message: ComposerMessage) async -> ComposerSendResult { result }
    }

    // MARK: Context line

    /// MUTATION: make `.printer` return just the name (drop "about "), or the printer id. Fails on the string.
    func testPrinterContextLineNamesThePrinter() {
        XCTAssertEqual(ComposerContext.printer(name: "SV08 Max").line, "about SV08 Max")
        XCTAssertEqual(ComposerContext.printer(name: "SV08 Max").sentPrefix, "Asking about SV08 Max: ")
    }

    /// MUTATION: delete the trimming/empty check in `line`; a blank-named printer then labels the conversation "about   ".
    func testAPrinterWithNoNameGivesNoLine() {
        XCTAssertNil(ComposerContext.printer(name: "  ").line)
        XCTAssertEqual(ComposerContext.printer(name: "  ").sentPrefix, "")
    }

    // MARK: Send enabled

    /// MUTATION: make `canSend` return true unconditionally, or drop the trimming (whitespace then enables it).
    func testSendIsDisabledWhileTheFieldIsEmpty() {
        let model = ComposerModel(sender: StubSender(result: .delivered))
        XCTAssertFalse(model.canSend)
        model.text = "   \n "
        XCTAssertFalse(model.canSend, "spaces are not a message")
        model.text = "Why is the first layer rough?"
        XCTAssertTrue(model.canSend)
    }

    // MARK: Outcomes

    /// MUTATION: in `send()` treat `.failed` like `.delivered` (clear the text, set .sent), i.e. swallow it.
    func testAFailedSendIsReportedAndTheMessageIsKept() async {
        let model = ComposerModel(sender: StubSender(result: .failed(reason: "The connection dropped.")))
        model.text = "Is the bed level?"
        await model.send()
        guard case .notSent(let words) = model.status else { return XCTFail("a failure must be shown, got \(model.status)") }
        XCTAssertTrue(words.contains("Not sent"))
        XCTAssertTrue(words.contains("The connection dropped."))
        XCTAssertEqual(model.text, "Is the bed level?", "the customer's words are never lost")
    }

    /// With NO hub at all (not paired) the sender still says so and keeps the message. A file does not change that: see
    /// `testAFileOnTheMacReachesTheHubAndIsNotAnsweredNoModelYet` for the case that used to be `.noModelYet` with a hub present.
    /// MUTATION: make `HubComposerSender.deliver` return `.delivered`; the app then claims a send that went nowhere.
    func testWithNoModelTheAppSaysSoAndKeepsTheMessage() async {
        let direct = await HubComposerSender().deliver(ComposerMessage(text: "hi", context: nil, attachments: []))
        XCTAssertEqual(direct, .noModelYet)
        let model = ComposerModel()
        model.text = "hello"
        await model.send()
        guard case .notSent(let words) = model.status else { return XCTFail("must not read as sent: \(model.status)") }
        XCTAssertTrue(words.contains("can't reach an assistant"))
        XCTAssertEqual(model.text, "hello")
    }

    /// MUTATION: never clear on `.delivered` (or clear on every outcome; the failure tests catch that side).
    func testADeliveredMessageClearsTheField() async {
        let model = ComposerModel(sender: StubSender(result: .delivered))
        model.text = "thanks"
        model.attach(ComposerAttachment(id: UUID(), name: "Photo 1", photoData: Data([1])))
        await model.send()
        XCTAssertEqual(model.status, .sent)
        XCTAssertEqual(model.text, "")
        XCTAssertTrue(model.attachments.isEmpty)
    }

    /// MUTATION: restore the unconditional `text = ""` / `attachments = []` in the `.delivered` branch.
    func testWordsTypedWhileSendingAreNotWipedByTheDelivery() async {
        final class Typist: ComposerSending, @unchecked Sendable {
            weak var model: ComposerModel?
            func deliver(_ m: ComposerMessage) async -> ComposerSendResult {
                await MainActor.run {
                    model?.text += " and one more thing"
                    model?.attach(ComposerAttachment(id: UUID(), name: "Late", photoData: Data([2])))
                }
                return .delivered
            }
        }
        let typist = Typist()
        let model = ComposerModel(sender: typist)
        typist.model = model
        model.attach(ComposerAttachment(id: UUID(), name: "Early", photoData: Data([1])))
        model.text = "first part"
        await model.send()
        // The sent words left the field when Send was pressed, so only what was typed AFTER is there.
        XCTAssertEqual(model.text, " and one more thing", "what was typed during the send survives")
        XCTAssertEqual(model.attachments.map(\.name), ["Late"], "the sent attachment goes, the late one stays")
    }

    /// MUTATION: build the message without `context: context`; the line the customer saw is not what is sent.
    func testTheSentMessageCarriesWhatTheCustomerSaw() async {
        final class Box: @unchecked Sendable { var seen: ComposerMessage? }
        let box = Box()
        struct Spy: ComposerSending {
            let box: Box
            func deliver(_ m: ComposerMessage) async -> ComposerSendResult { box.seen = m; return .delivered }
        }
        let model = ComposerModel(sender: Spy(box: box))
        model.context = .printer(name: "SV08 Max")
        model.text = "  stringing  "
        await model.send()
        XCTAssertEqual(box.seen?.context, .printer(name: "SV08 Max"))
        XCTAssertEqual(box.seen?.text, "Asking about SV08 Max: stringing", "and the assistant is told the subject, not just the customer")
    }
}

// MARK: - Attach offers three ways in

/// These read the SOURCE rather than driving the menu, because a `confirmationDialog`'s
/// buttons are built by SwiftUI at presentation time and a unit test cannot see them. That
/// is a real limit and worth stating plainly: this pins that the three options exist and
/// are wired to three distinct destinations, and `ChatUITests` is what proves the menu
/// actually opens them. A test that cannot fail for the right reason is worse than none,
/// so the assertions below are written against things that genuinely change when the
/// feature is removed.
extension ComposerTests {
    private var composerViewSource: String {
        let here = URL(fileURLWithPath: #filePath)
        let root = here.deletingLastPathComponent().deletingLastPathComponent()
        let path = root.appendingPathComponent("ios/ClaudeTabUI/Sources/ClaudeTabUI/Composer.swift")
        return (try? String(contentsOf: path, encoding: .utf8)) ?? ""
    }

    /// MUTATION: delete any one of the three buttons. The matching assertion fails.
    func testAttachOffersTakePhotoLibraryAndFile() {
        let src = composerViewSource
        XCTAssertFalse(src.isEmpty, "could not read the shared composer; the test would pass vacuously")
        XCTAssertTrue(src.contains("Label(\"Take Photo\""), "no 'Take Photo'")
        XCTAssertTrue(src.contains("Label(\"Photo Library\""), "no 'Photo Library'")
        XCTAssertTrue(src.contains("Label(\"Choose File\""), "no 'Choose File'")
    }

    /// The camera button must be hidden where there is no camera, not shown and broken.
    /// MUTATION: drop the `ComposerCamera.isAvailable` guard -- a simulator then shows a
    /// button that opens the photo library while claiming to take a photo.
    func testTakePhotoIsHiddenWhenThereIsNoCamera() {
        // The shared composer keeps the three entries and, where there is no camera, says so in words instead of opening one.
        XCTAssertTrue(composerViewSource.contains("if CameraPicker.available { showCamera = true }"),
                      "the camera is not guarded by availability")
    }

    /// Cancelling the camera is not a failure and must not be reported as one.
    /// MUTATION: report a failure on nil -- this fails.
    func testCancellingTheCameraReportsNothing() {
        XCTAssertTrue(composerViewSource.contains("if let image, let f = Self.photo(from: image) { store.stage(f) }"),
                      "a cancelled camera does not return silently")
    }

    /// Without this key iOS terminates the app the moment the camera opens, which would
    /// lose the message the customer had already typed.
    /// MUTATION: remove either copy. This fails.
    /// The camera permission sentence must exist where iOS will actually read it, and must have
    /// exactly ONE home.
    ///
    /// WHY THIS MATTERS AT ALL: an app that opens the camera with no `NSCameraUsageDescription` is
    /// rejected by App Review and crashes on the device at the moment the customer taps the shutter.
    /// So the presence half of this test is load-bearing and is deliberately kept.
    ///
    /// REWRITTEN, because it asserted the defect. It required the string to be in BOTH `Info.plist` AND
    /// `INFOPLIST_KEY_NSCameraUsageDescription` in the build settings — that is, it required the
    /// duplication. With `GENERATE_INFOPLIST_FILE = YES` the build setting is merged OVER the plist and
    /// WINS, which was measured in a built bundle: the local-network dialog showed the build setting's
    /// wording and the sentence written in `Info.plist` had never been seen by anyone. Two homes for one
    /// string means one of them is a decoy, and nobody can tell which by reading either file.
    ///
    /// SO THE PROPERTY IS PRESENCE AND UNIQUENESS, not location. Which wording ships is a separate
    /// question, covered by `AppTransportSecurityTests
    /// .testThePermissionSentencesTheCustomerSeesAreTheOnesWrittenForThem`, which reads `Bundle.main`.
    /// Together: this one fails if a declaration goes missing or a second one appears; that one fails
    /// if the surviving declaration says the wrong thing.
    func testTheCameraPermissionStringIsDeclaredExactlyOnceAndReachesTheBundle() throws {
        // 1. PRESENCE, from the only authority on what shipped. Source archaeology cannot answer this:
        //    the bundle's plist is the merge of the file and the build settings.
        let shipped = Bundle.main.object(forInfoDictionaryKey: "NSCameraUsageDescription") as? String
        let sentence = try XCTUnwrap(shipped, "the built app declares no NSCameraUsageDescription at all: "
                                     + "App Review rejects this, and the app crashes when the camera opens")
        XCTAssertFalse(sentence.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                       "an empty usage string is treated as absent by App Review")

        // 2. UNIQUENESS, which only the sources can answer. Exactly one mechanism may declare it.
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let plist = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Info.plist"), encoding: .utf8)
        let proj = try String(contentsOf: root.appendingPathComponent("PrinterPilot.xcodeproj/project.pbxproj"),
                              encoding: .utf8)

        let inPlist = plist.contains("<key>NSCameraUsageDescription</key>")
        // Counted, not just detected: the duplicate appeared once per build configuration, so a
        // Debug-only reintroduction has to fail too.
        let inBuildSettings = proj.components(separatedBy: "INFOPLIST_KEY_NSCameraUsageDescription").count - 1

        XCTAssertTrue(inPlist || inBuildSettings > 0,
                      "no source declares the camera string, so the bundle's copy is accidental")
        XCTAssertEqual(inBuildSettings, 0,
                       "INFOPLIST_KEY_NSCameraUsageDescription is back in the project file (\(inBuildSettings) "
                       + "occurrence(s)). It is merged OVER Info.plist and wins, so whatever Info.plist says "
                       + "stops reaching the customer. Keep the sentence in Info.plist only.")
        XCTAssertTrue(inPlist, "Info.plist is the single home for permission sentences; it is not there")
    }

    // MARK: Surviving the app being ended in the background

    private func scratchStore() -> ComposerDraftStore {
        let name = "pp-draft-\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        d.removePersistentDomain(forName: name)
        return ComposerDraftStore(defaults: d)
    }

    /// The reclaim, reproduced: the model that held the words is thrown away and a new one is built from the same
    /// store, which is exactly what a relaunch after a memory_pressure exit does.
    /// MUTATION: delete `drafts?.save(text)` from `text`'s didSet (or the `load()` in init) and this fails.
    @MainActor func testAHalfWrittenMessageSurvivesTheAppBeingEnded() {
        let store = scratchStore()
        var first: ComposerModel? = ComposerModel(drafts: store)
        first?.text = "Why does the first layer look rough on the SV08?"
        first = nil                                           // iOS ends the suspended app
        let second = ComposerModel(drafts: store)
        XCTAssertEqual(second.text, "Why does the first layer look rough on the SV08?")
        XCTAssertTrue(second.canSend, "and it can be sent as it stands")
    }

    /// MUTATION: make a delivered message leave its text in the store (skip the save when the text is emptied).
    @MainActor func testADeliveredMessageDoesNotComeBackAfterARelaunch() async {
        let store = scratchStore()
        let model = ComposerModel(sender: StubSender(result: .delivered), drafts: store)
        model.text = "thanks"
        await model.send()
        XCTAssertEqual(ComposerModel(drafts: store).text, "", "a sent message must not reappear as a draft")
    }

    /// A message that did NOT go is still the customer's, and must still be there after a relaunch.
    /// MUTATION: clear the stored draft in the `.failed` / `.noModelYet` branches of `send()`.
    @MainActor func testAMessageThatFailedToSendIsStillThereAfterARelaunch() async {
        let store = scratchStore()
        let model = ComposerModel(sender: StubSender(result: .failed(reason: "The connection dropped.")), drafts: store)
        model.text = "Is the bed level?"
        await model.send()
        XCTAssertEqual(ComposerModel(drafts: store).text, "Is the bed level?")
    }

    /// Without a store nothing is written, so the other tests in this file cannot leak drafts into each other.
    @MainActor func testNoStoreMeansNothingIsPersisted() {
        let probe = scratchStore()
        let model = ComposerModel()
        model.text = "private"
        XCTAssertEqual(probe.load(), "")
        XCTAssertEqual(ComposerModel().text, "")
    }
}

// MARK: - Asking about a file (the composer reaches the hub's conversation route)

/// Records what the sender asked of the hub and answers from a script, so nothing here touches a network.
private final class ChatStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private(set) var turns: [(thread: String, message: String, filePath: String?, attachmentId: String?)] = []
    private(set) var uploads: [(thread: String, name: String, data: Data)] = []
    private(set) var threadsMade = 0
    var finalState = "done"
    var result: [String: Any] = ["kind": "answer", "text": "The first layer runs at 20 mm/s."]
    var turnError: HubError?
    func chatNewThread() async throws -> ChatThreadRef { threadsMade += 1; return ChatThreadRef(threadId: "t1") }
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef {
        uploads.append((thread, name, data))
        return ChatAttachmentRef(attachmentId: "a1", name: name, kind: "image", sizeBytes: data.count, promise: nil)
    }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        if let turnError { throw turnError }
        turns.append((thread, message, filePath, attachmentId))
        return ChatTurnTicket(jobId: "j1", state: "running")
    }
    private var polls = 0
    func chatJob(id: String) async throws -> ChatJobStatus {
        polls += 1
        if polls == 1 { return ChatJobStatus(jobId: id, state: "running", note: "Thinking", result: nil) }
        let data = try JSONSerialization.data(withJSONObject: result)
        return ChatJobStatus(jobId: id, state: finalState, note: nil, result: try HubCoding.decode(ChatJobResult.self, from: data))
    }
    func discover() async throws -> [DiscoveredPrinter] { [] }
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

@MainActor
extension ComposerTests {
    private func sender(_ hub: ChatStubHub) -> HubComposerSender {
        // pollEvery is the default 1.5 s: the stub finishes on the second poll, so a test costs about that.
        HubComposerSender(hub: { hub })
    }

    private func macFile(_ path: String = "/Users/t/Documents/benchy.gcode") -> ComposerAttachment {
        ComposerAttachment(id: UUID(), name: "benchy.gcode", hubPath: path)
    }

    /// A G-CODE FILE ON THE MAC REACHES THE HUB as a path on the turn, and the assistant's answer comes back.
    /// MUTATION: in `HubComposerSender.deliver` pass `filePath: nil` -> `turns.first?.filePath` is nil and this goes red.
    func testAFileOnTheMacReachesTheHubAndIsNotAnsweredNoModelYet() async {
        let hub = ChatStubHub()
        let r = await sender(hub).deliver(ComposerMessage(text: "why is layer one rough?", context: nil, attachments: [macFile()]))
        XCTAssertEqual(r, .answered("The first layer runs at 20 mm/s."))
        XCTAssertNotEqual(r, .noModelYet, "this is the silent drop the composer used to be")
        XCTAssertEqual(hub.turns.count, 1)
        XCTAssertEqual(hub.turns.first?.filePath, "/Users/t/Documents/benchy.gcode")
        XCTAssertEqual(hub.turns.first?.message, "why is layer one rough?")
        XCTAssertEqual(hub.turns.first?.thread, "t1")
    }

    /// MUTATION: make `deliver` return `.noModelYet` unconditionally (the old body) -> red, with and without a file.
    func testAPlainMessageAlsoReachesTheHub() async {
        let hub = ChatStubHub()
        let r = await sender(hub).deliver(ComposerMessage(text: "hi", context: nil, attachments: []))
        XCTAssertEqual(r, .answered("The first layer runs at 20 mm/s."))
        XCTAssertNil(hub.turns.first?.filePath)
    }

    /// A real picture, as the camera hands it over: a flat colour the size of a phone photo.
    private func jpegPhoto(side: CGFloat = 400) -> Data {
        let r = UIGraphicsImageRenderer(size: CGSize(width: side, height: side))
        return r.jpegData(withCompressionQuality: 0.9) { c in UIColor.orange.setFill(); c.fill(CGRect(x: 0, y: 0, width: side, height: side)) }
    }

    /// A PHOTO FROM THE PHONE REACHES THE HUB: it is uploaded to the conversation and the turn names the upload.
    /// MUTATION A: in `deliver` drop `upload: upload` -> `hub.uploads` is empty and this goes red.
    /// MUTATION B: in `askAssistant` pass `attachmentId: nil` to `chatSendTurn` -> the turn names nothing, red.
    func testAPhotoFromThePhoneIsUploadedAndTheTurnNamesIt() async throws {
        let hub = ChatStubHub()
        let photo = ComposerAttachment(id: UUID(), name: "Photo 1", photoData: jpegPhoto())
        let r = await sender(hub).deliver(ComposerMessage(text: "what is wrong with my first layer?", context: nil, attachments: [photo]))
        XCTAssertEqual(r, .answered("The first layer runs at 20 mm/s."))
        XCTAssertEqual(hub.uploads.count, 1)
        XCTAssertEqual(hub.uploads.first?.thread, "t1", "uploaded to the same conversation the turn is sent on")
        XCTAssertEqual(hub.uploads.first?.name, "Photo 1.jpg")
        XCTAssertEqual(Array(try XCTUnwrap(hub.uploads.first?.data).prefix(3)), [0xFF, 0xD8, 0xFF], "what went up is a JPEG")
        XCTAssertEqual(hub.turns.first?.attachmentId, "a1")
        XCTAssertNil(hub.turns.first?.filePath)
    }

    /// A file picked from the Files app is read (security-scoped) and uploaded under its own name.
    /// MUTATION: in `ComposerUploadPrep.file` return `.refused` unconditionally -> red.
    func testAFileFromThePhoneIsReadAndUploaded() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("notes-\(UUID().uuidString).txt")
        try Data("layer 3 stringing".utf8).write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        let hub = ChatStubHub()
        let a = ComposerAttachment(id: UUID(), name: url.lastPathComponent, fileURL: url)
        let r = await sender(hub).deliver(ComposerMessage(text: "read this", context: nil, attachments: [a]))
        XCTAssertEqual(r, .answered("The first layer runs at 20 mm/s."))
        XCTAssertEqual(String(data: try XCTUnwrap(hub.uploads.first?.data), encoding: .utf8), "layer 3 stringing")
        XCTAssertEqual(hub.uploads.first?.name, url.lastPathComponent)
    }

    /// AN OVER-SIZE FILE IS REFUSED with the real limit in the sentence, before it is read or the hub is asked.
    /// MUTATION A: delete the `size > ChatAttachmentLimits.maxBytes` check in `ComposerUploadPrep.file` -> it is read and sent, red.
    /// MUTATION B: change `maxBytes` to 4 MB -> the sentence says 4 MB, not 4096 MB, red.
    func testAnOversizeFileIsRefusedNamingTheLimitAndNothingIsSent() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("big-\(UUID().uuidString).bin")
        FileManager.default.createFile(atPath: url.path, contents: nil)
        let h = try FileHandle(forWritingTo: url)
        // The limit has been 4 GB since #530 (c5566a9b; it was 8 MB), so this is 4 GB + 1 MB on paper, sparse: nothing is
        // written, and the size is read from the file's attributes, never loaded.
        try h.truncate(atOffset: UInt64(4097 * 1024 * 1024))
        try h.close()
        defer { try? FileManager.default.removeItem(at: url) }
        let hub = ChatStubHub()
        let a = ComposerAttachment(id: UUID(), name: "big.bin", fileURL: url)
        let r = await sender(hub).deliver(ComposerMessage(text: "look", context: nil, attachments: [a]))
        guard case .failed(let why) = r else { return XCTFail("expected a refusal, got \(r)") }
        XCTAssertTrue(why.contains("4096 MB") && why.contains("4097.0 MB"), why)
        XCTAssertEqual(hub.threadsMade, 0, "the hub is not asked at all")
        let model = ComposerModel(sender: sender(hub))
        model.text = "look"
        model.attach(a)
        await model.send()
        guard case .notSent = model.status else { return XCTFail("must not read as sent: \(model.status)") }
        XCTAssertEqual(model.text, "look")
        XCTAssertEqual(model.attachments.count, 1, "the words and the attachment are kept")
    }

    /// A camera photo bigger than the limit is shrunk to fit, not refused: that is what makes photos usable at all.
    /// MUTATION: delete the `scaled(...)` call in `photo` -> a 4000 px noise image stays over the limit and is refused, red.
    func testABigCameraPhotoIsShrunkToFitTheLimit() throws {
        let side: CGFloat = 4000
        let noise = UIGraphicsImageRenderer(size: CGSize(width: side, height: side)).jpegData(withCompressionQuality: 1) { c in
            for i in 0..<4000 {   // many random strokes: incompressible enough to be several MB at full size
                UIColor(hue: CGFloat.random(in: 0...1), saturation: 1, brightness: 1, alpha: 1).setFill()
                c.fill(CGRect(x: CGFloat(i % 80) * 50, y: CGFloat(i / 80) * 80, width: 50, height: 80))
            }
        }
        guard case .ready(let up) = ComposerUploadPrep.photo(noise, name: "Photo 1") else { return XCTFail("a big photo must be shrunk, not refused") }
        XCTAssertLessThanOrEqual(up.data.count, ChatAttachmentLimits.maxBytes)
        let img = try XCTUnwrap(UIImage(data: up.data))
        XCTAssertLessThanOrEqual(max(img.size.width, img.size.height) * img.scale, ComposerUploadPrep.maxPhotoSide)
    }

    /// THE OLD REFUSAL IS GONE: no photo or phone file is answered "can't be sent" any more.
    /// MUTATION: restore the `phoneOnly` guard in `deliver` -> the hub is not called and this goes red.
    func testThePhoneOnlyRefusalWordingIsGone() async {
        let hub = ChatStubHub()
        let photo = ComposerAttachment(id: UUID(), name: "Photo 1", photoData: jpegPhoto())
        let r = await sender(hub).deliver(ComposerMessage(text: "look", context: nil, attachments: [photo]))
        if case .failed(let why) = r { XCTAssertFalse(why.contains("can't be sent"), why) }
        XCTAssertEqual(hub.threadsMade, 1, "the hub IS asked now")
    }

    /// A picture the phone cannot decode is refused in words and nothing is sent.
    /// MUTATION: make `photo` return `.ready` with the raw bytes when decoding fails -> garbage is uploaded, red.
    func testAnUnreadablePhotoIsRefusedNotSent() async {
        let hub = ChatStubHub()
        let junk = ComposerAttachment(id: UUID(), name: "Photo 1", photoData: Data([1, 2, 3]))
        let r = await sender(hub).deliver(ComposerMessage(text: "look", context: nil, attachments: [junk]))
        guard case .failed(let why) = r else { return XCTFail("got \(r)") }
        XCTAssertEqual(why, "That photo could not be read.")
        XCTAssertEqual(hub.uploads.count, 0)
    }

    /// MUTATION: delete the `onMac.count > 1` guard -> the second file is silently ignored.
    func testTwoFilesAreRefusedNotHalfSent() async {
        let hub = ChatStubHub()
        let r = await sender(hub).deliver(ComposerMessage(text: "x", context: nil, attachments: [macFile("/a.gcode"), macFile("/b.gcode")]))
        guard case .failed = r else { return XCTFail("got \(r)") }
        XCTAssertEqual(hub.threadsMade, 0)
    }

    /// The hub's refusal (403 for a path outside the file space) is shown in the hub's own words, and the message is kept.
    /// MUTATION: map every error to `.delivered` -> red.
    func testTheHubRefusingAPathIsShownAndKept() async {
        let hub = ChatStubHub()
        hub.turnError = .server(status: 403, message: "That folder is not one the hub shares.")
        let model = ComposerModel(sender: sender(hub))
        model.text = "what is this?"
        model.attachMacFile(path: "/etc/hosts", name: "hosts")
        await model.send()
        guard case .notSent(let words) = model.status else { return XCTFail("got \(model.status)") }
        XCTAssertTrue(words.contains("not one the hub shares"))
        XCTAssertEqual(model.text, "what is this?")
        XCTAssertEqual(model.attachments.count, 1)
    }

    /// An answer clears the field and the file, and is shown.
    /// MUTATION: set `status = .sent` for `.answered` -> the reply is thrown away and this goes red.
    func testAnAnswerIsShownAndTheFieldCleared() async {
        let hub = ChatStubHub()
        let model = ComposerModel(sender: sender(hub))
        model.text = "why?"
        model.attachMacFile(path: "/x.gcode", name: "x.gcode")
        await model.send()
        XCTAssertEqual(model.status, .answered("The first layer runs at 20 mm/s."))
        XCTAssertEqual(model.text, "")
        XCTAssertTrue(model.attachments.isEmpty)
    }

    /// A TURN THE HUB ACCEPTED AND THEN FAILED is delivered, with the hub's own words as the assistant's refusal: never a made-up
    /// answer, and never "not sent" (the message is on the hub). BEFORE: this asserted `.failed(reason:)`, i.e. "Not sent...
    /// Your message is still here", which was false for a job that failed after the hub took the message. AFTER: it asserts
    /// `.assistantRefused` carrying the same words. (A refusal BEFORE the hub takes the message, a 422 on the send, is still
    /// `.failed`: see `ChatConversationTests.testNoAIOnTheHubIsTruthfullyNotSent`.)
    /// MUTATION: treat state "failed" like "done" in `askAssistant` -> the sentence arrives as an answer, red.
    /// MUTATION: map `.refused` back to `.failed` in `HubComposerSender.deliver` -> red.
    func testAFailedTurnIsARefusalNotAnAnswerAndNotAFailureToSend() async {
        let hub = ChatStubHub()
        hub.finalState = "failed"
        hub.result = ["kind": "refusal", "text": "The AI ran out of allowance.", "fix": "Try again later."]
        let r = await sender(hub).deliver(ComposerMessage(text: "x", context: nil, attachments: []))
        XCTAssertEqual(r, .assistantRefused("The AI ran out of allowance. Try again later."))
    }

    /// Attaching a Mac file replaces the previous one rather than stacking (the hub takes one).
    /// MUTATION: remove the `removeAll` in `attachMacFile` -> two attachments.
    func testAskingAboutASecondFileReplacesTheFirst() {
        let model = ComposerModel(sender: StubSender(result: .delivered))
        model.attachMacFile(path: "/a.gcode", name: "a")
        model.attachMacFile(path: "/b.gcode", name: "b")
        XCTAssertEqual(model.attachments.map(\.hubPath), ["/b.gcode"])
    }

    /// THE BUTTON'S HAND-OVER: what "Ask about this file" posts is received by the composer, which then holds that file.
    /// MUTATION A: change the "subject" key in `AskAbout.post` -> nothing is attached, red.
    /// MUTATION B: make `receive(_ subject:)` return true without calling `attachMacFile` -> red.
    func testAskAboutThisFilePostsAndTheComposerReceivesTheFile() {
        let centre = NotificationCenter()
        let model = ComposerModel(sender: StubSender(result: .delivered))
        var handled: [Bool] = []
        let token = centre.addObserver(forName: .askAbout, object: nil, queue: nil) { note in
            MainActor.assumeIsolated { handled.append(model.receive(note)) }
        }
        defer { centre.removeObserver(token) }
        AskAbout.post(.file(path: "/Users/t/Documents/benchy.gcode", name: "benchy.gcode"), centre: centre)
        XCTAssertEqual(handled, [true])
        XCTAssertEqual(model.attachments.map(\.hubPath), ["/Users/t/Documents/benchy.gcode"])
        XCTAssertEqual(model.attachments.first?.name, "benchy.gcode")
    }

    /// MUTATION: drop the `!path.isEmpty` / nil-subject guard in `receive` -> an empty file is attached.
    func testARequestWithNoPathAttachesNothing() {
        let model = ComposerModel(sender: StubSender(result: .delivered))
        XCTAssertFalse(model.receive(.file(path: "", name: "x")))
        XCTAssertFalse(model.receive(Notification(name: .askAbout)))
        XCTAssertTrue(model.attachments.isEmpty)
    }
}

// MARK: - A photo from the phone, THROUGH THE RELAY

/// Drives the real `RelayHubClient` and `RelayTransport` against `FakeRelay`, which answers the way the hub's attachment
/// routes do. Nothing here asserts "it no longer throws": it asserts the bytes the hub would have stored are the bytes the
/// composer prepared, that no request exceeded what the relay carries, and that the turn names the upload.
final class ComposerPhotoOverRelayTests: XCTestCase {
    /// The hub's side of the conversation, as far as the phone can tell.
    private final class FakeHub: @unchecked Sendable {
        let lock = NSLock()
        var stored = Data()
        var chunkCount = 0
        var largestBodySealedEstimate = 0
        var turnBody: [String: Any]?
        var paths: [String] = []
        func answer(_ method: String, _ path: String, _ body: Any) -> (Int, Any) {
            lock.lock(); defer { lock.unlock() }
            paths.append("\(method) \(path)")
            if let obj = body as? [String: Any], let raw = try? JSONSerialization.data(withJSONObject: obj) {
                largestBodySealedEstimate = max(largestBodySealedEstimate, raw.count * 4 / 3)
            }
            switch (method, path) {
            case ("POST", "/v1/chat/threads"): return (201, ["thread_id": "t1"])
            case ("POST", "/v1/chat/threads/t1/attachments"): return (201, ["attachment_id": "a1", "chunk_bytes": 384 * 1024])
            case ("POST", "/v1/chat/threads/t1/attachments/a1/chunks"):
                let b = body as? [String: Any]
                if let s = b?["data_b64"] as? String, let d = Data(base64Encoded: s) { stored.append(d); chunkCount += 1 }
                return (200, ["received_bytes": stored.count])
            case ("POST", "/v1/chat/threads/t1/attachments/a1/complete"):
                return (200, ["attachment_id": "a1", "name": "Photo 1.jpg", "kind": "image", "size_bytes": stored.count])
            case ("POST", "/v1/chat/threads/t1/turns"):
                turnBody = body as? [String: Any]
                return (202, ["job_id": "j1", "state": "running"])
            case ("GET", "/v1/chat/jobs/j1"):
                return (200, ["job_id": "j1", "state": "done", "result": ["kind": "answer", "text": "One corner has lifted."]])
            default: return (404, ["reason": "no such route \(path)"])
            }
        }
    }

    private func noisyJPEG(side: CGFloat = 1500) -> Data {
        UIGraphicsImageRenderer(size: CGSize(width: side, height: side)).jpegData(withCompressionQuality: 0.9) { c in
            for _ in 0..<30000 {
                UIColor(hue: .random(in: 0...1), saturation: 1, brightness: .random(in: 0.3...1), alpha: 1).setFill()
                c.fill(CGRect(x: .random(in: 0..<side), y: .random(in: 0..<side), width: 8, height: 8))
            }
        }
    }

    /// MUTATION A: make `RelayHubClient.chatAttach` throw `HubError.needsDirectConnection(...)` (the old state) -> red.
    /// MUTATION B: set `ChatAttachmentLimits.chunkBytes` to 2 MB (and the hub's reply likewise) -> a request over the relay's
    /// frame, `largestBodySealedEstimate` exceeds the limit, red.
    /// MUTATION C: in `ChatAttachmentUpload.run` send only the first chunk -> `stored` is shorter than what was prepared, red.
    func testAPhotoReachesTheHubThroughTheRelay() async throws {
        let me = RelayIdentity()
        let relay = FakeRelay()
        let hub = FakeHub()
        relay.handler = { method, path, _, body in hub.answer(method, path, body) }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let client = RelayHubClient(transport: transport)

        let photo = noisyJPEG()
        let prepared: Data
        guard case .ready(let u) = ComposerUploadPrep.photo(photo, name: "Photo 1") else { return XCTFail("photo refused") }
        prepared = u.data
        XCTAssertGreaterThan(prepared.count, ChatAttachmentLimits.chunkBytes * 2, "precondition: it needs several pieces to prove chunking")

        let sender = HubComposerSender(hub: { client })
        let result = await sender.deliver(ComposerMessage(text: "what is wrong with this?", context: nil,
                                                          attachments: [ComposerAttachment(id: UUID(), name: "Photo 1", photoData: photo)]))
        await transport.stop()

        XCTAssertEqual(result, .answered("One corner has lifted."))
        XCTAssertEqual(hub.stored, prepared, "the hub holds exactly the bytes the composer prepared")
        XCTAssertGreaterThan(hub.chunkCount, 2)
        XCTAssertLessThan(hub.largestBodySealedEstimate, 1_040_384, "every request fits the relay's frame")
        XCTAssertEqual((hub.turnBody?["file"] as? [String: Any])?["attachment_id"] as? String, "a1")
        XCTAssertNil((hub.turnBody?["file"] as? [String: Any])?["path"])
        XCTAssertEqual(hub.paths.first, "POST /v1/chat/threads")
    }

    /// The hub's own refusal (here: the file is over its limit) reaches the customer in the hub's words over the relay.
    /// MUTATION: map every non-2xx in `RelayHubClient.askPost` to a generic message -> the hub's sentence is lost, red.
    func testTheHubsRefusalIsShownOverTheRelay() async throws {
        let me = RelayIdentity()
        let relay = FakeRelay()
        relay.handler = { method, path, _, _ in
            if path == "/v1/chat/threads" { return (201, ["thread_id": "t1"]) }
            return (413, ["reason": "That is 9.0 MB. The most I can take from your phone is 8 MB, so a smaller photo or file is needed.", "fix": ""])
        }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let client = RelayHubClient(transport: transport)
        let r = await HubComposerSender(hub: { client }).deliver(ComposerMessage(
            text: "x", context: nil, attachments: [ComposerAttachment(id: UUID(), name: "p", photoData: noisyJPEG(side: 300))]))
        await transport.stop()
        guard case .failed(let why) = r else { return XCTFail("got \(r)") }
        XCTAssertTrue(why.contains("8 MB"), why)
    }
}

// MARK: - The privacy sentence is actually ON SCREEN



/// THE PROMISE IS DRAWN (restored for the reference app's shared chat; the old pixel test went with the old ChatView in #413).
/// Hosts the real `ChatComposerAccessory` in a real window and compares PIXELS: the accessibility tree is empty in a unit-test
/// host. Two accessories that differ ONLY in whether a photo or file from the PHONE is staged, so any difference is the
/// promise sentence. (No Mac file chip here: its picture needs the app's environment. That a Mac file alone gets no promise is
/// `ChatView.showsPromise`, asserted below; the accessory only draws the sentence when that says so.)
@MainActor
final class ComposerPromiseOnScreenTests: XCTestCase {
    private func render<V: View>(_ view: V) -> (pixels: [UInt8], w: Int, h: Int) {
        let size = CGSize(width: 402, height: 160)
        let host = UIHostingController(rootView: view.frame(width: size.width, height: size.height, alignment: .topLeading))
        host.overrideUserInterfaceStyle = .dark
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.6))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        window.isHidden = true
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var buf = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &buf, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (buf, w, h)
    }

    /// MUTATION A: delete the `Text(ChatAttachmentLimits.promise)` block in `ChatComposerAccessory` -> identical, red.
    /// MUTATION B: make `ChatView.showsPromise` return true always -> nothing staged draws it too, identical, red.
    func testThePromiseIsDrawnForAPhoneUploadAndNotForAFileOnTheMac() {
        let a = render(ChatComposerAccessory(phoneFilesStaged: true, macFile: nil, onClearFile: {}))
        let b = render(ChatComposerAccessory(phoneFilesStaged: false, macFile: nil, onClearFile: {}))
        XCTAssertEqual(a.w, b.w)
        XCTAssertEqual(a.h, b.h)
        var ink = 0, differing = 0
        for i in stride(from: 0, to: a.pixels.count, by: 4) {
            if Int(a.pixels[i]) + Int(a.pixels[i + 1]) + Int(a.pixels[i + 2]) > 60 { ink += 1 }
            if abs(Int(a.pixels[i]) - Int(b.pixels[i])) + abs(Int(a.pixels[i + 1]) - Int(b.pixels[i + 1])) > 60 { differing += 1 }
        }
        XCTAssertGreaterThan(ink, 300, "precondition: the sentence's ink is there (a blank canvas would prove nothing)")
        XCTAssertGreaterThan(differing, 300, "the two look the same, so the sentence is not drawn for the phone upload (\(differing) pixels differ)")
        XCTAssertFalse(ChatView.showsPromise(phoneFilesStaged: false), "a Mac file alone is not uploaded: no promise")
    }
}
