import SwiftUI

// The pieces of PrinterPilot's old chat that its the reference app chat (ChatTab.swift, the shared ClaudeTabUI package) still
// draws under a CLAUDE block: devd's answer buttons and the pictures in a conversation.
import PhotosUI
import UniformTypeIdentifiers

/// devd's answers ("Release" / "Not yet") as buttons under its question, in the proposal card's button style: the first is the
/// primary one. Tapping sends the words as an ordinary message (`ComposerModel.choose`); after that they are dimmed.
struct ChatChoiceButtons: View {
    let options: [String]
    let enabled: Bool
    let onTap: (String) -> Void
    var body: some View {
        let layout = options.count <= 2 ? AnyLayout(HStackLayout(spacing: 10)) : AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
        layout {
            ForEach(Array(options.enumerated()), id: \.offset) { n, option in
                if n == 0 {
                    Button(option) { onTap(option) }.ppPrimary().uiProbe("chatChoice-\(n)").accessibilityIdentifier("chatChoice-\(n)")
                } else {
                    Button(option) { onTap(option) }.ppSecondary().uiProbe("chatChoice-\(n)").accessibilityIdentifier("chatChoice-\(n)")
                }
            }
        }
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.45)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.trailing, 32)
        // No identifier on the stack: one there would REPLACE each button's own `chatChoice-N` for accessibility queries.
    }
}

/// The pictures in the conversation, fetched once each in pieces (`HubAPI.chatImage`) and kept in memory for the session.
/// A fetch that fails says so and stays said; nothing is left spinning.
@MainActor final class ChatPictureStore: ObservableObject {
    enum State: Equatable {
        case loading
        case loaded(UIImage)
        case failed
    }
    @Published private(set) var states: [String: State] = [:]
    private let fetch: (String, String) async throws -> Data
    init(fetch: @escaping (String, String) async throws -> Data) { self.fetch = fetch }

    static func key(_ thread: String, _ attachment: String) -> String { "\(thread)|\(attachment)" }
    func state(thread: String, attachment: String) -> State? { states[Self.key(thread, attachment)] }

    /// Starts the fetch in a task of its OWN, not the row's: the shared chat redraws its blocks on every poll, and a fetch tied
    /// to the row's `.task` was cancelled and restarted each time, so a large picture never finished (found on the 60-turn,
    /// 12-picture conversation of the responsiveness tour). Once started it runs to the end, however the row comes and goes.
    func request(thread: String, attachment: String) {
        guard states[Self.key(thread, attachment)] == nil else { return }
        Task { await load(thread: thread, attachment: attachment) }
    }

    /// Fetches it unless it is already here or on its way. `retry` fetches a failed one again.
    func load(thread: String, attachment: String, retry: Bool = false) async {
        let k = Self.key(thread, attachment)
        switch states[k] {
        case .loading?, .loaded?: return
        case .failed?: if !retry { return }
        case nil: break
        }
        states[k] = .loading
        let data = try? await fetch(thread, attachment)
        // A row that scrolled away while its picture was coming cancels the fetch. That is not a failure: forget it, so the
        // row asks again when it is back, rather than saying "Picture unavailable" for good (found by the responsiveness
        // tour: a long conversation opens at its end and the rows above it come and go as it settles).
        if Task.isCancelled { states[k] = nil; return }
        // Decoded OFF the main thread: `UIImage(data:)` is lazy, so a full-size photo was decoded during the first draw, on
        // the main thread, one per picture row (`preparingForDisplay`).
        nonisolated(unsafe) let ready: UIImage? = await Task.detached(priority: .userInitiated) {
            data.flatMap(UIImage.init(data:)).map { $0.preparingForDisplay() ?? $0 }
        }.value
        if Task.isCancelled { states[k] = nil; return }
        states[k] = ready.map(State.loaded) ?? .failed
    }
}

/// A picture under the assistant's words. Tap for full screen.
struct ChatPictureRow: View {
    static let unavailable = "Picture unavailable"
    let thread: String
    let image: ChatTurnImage
    let store: ChatPictureStore?

    var body: some View {
        Group {
            if let store {
                ObservedPicture(thread: thread, image: image, store: store)
            } else {
                Label(Self.unavailable, systemImage: "photo").font(.ppCaption).foregroundStyle(Theme.muted)
                    .uiProbe("chatPictureUnavailable").accessibilityIdentifier("chatPictureUnavailable")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.trailing, 32)
    }

    /// Observes the store, so the row changes when the picture arrives (or fails).
    private struct ObservedPicture: View {
        let thread: String
        let image: ChatTurnImage
        @ObservedObject var store: ChatPictureStore
        @State private var full = false

        var body: some View {
            content(store.state(thread: thread, attachment: image.attachmentId))
                .onAppear { store.request(thread: thread, attachment: image.attachmentId) }
        }

        @ViewBuilder private func content(_ state: ChatPictureStore.State?) -> some View {
            switch state {
            case .loaded(let ui)?:
                Button { full = true } label: {
                    Image(uiImage: ui).resizable().scaledToFit()
                        .frame(maxHeight: 260)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(image.name ?? "Picture")
                .accessibilityHint("Opens it full screen")
                .uiProbe("chatPicture")
                .accessibilityIdentifier("chatPicture")
                .fullScreenCover(isPresented: $full) { PictureViewer(title: image.name, initial: ui, onClose: { full = false }) }
            case .failed?:
                // Tapping tries once more; it never spins on its own.
                Button { Task { await store.load(thread: thread, attachment: image.attachmentId, retry: true) } } label: {
                    Label(ChatPictureRow.unavailable, systemImage: "photo").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .buttonStyle(.plain)
                .uiProbe("chatPictureUnavailable")
                .accessibilityIdentifier("chatPictureUnavailable")
            case .loading?, nil:
                ProgressView().frame(width: 60, height: 60).accessibilityIdentifier("chatPictureLoading")
            }
        }
    }
}


/// A video picked in the photo library, as the ORIGINAL file (no re-encode): copied out of the picker's temporary place into
/// this app's own temporary folder so it outlives the picker.
struct PickedMovie: Transferable {
    let url: URL
    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { SentTransferredFile($0.url) } importing: { received in
            let ext = received.file.pathExtension.isEmpty ? "mov" : received.file.pathExtension
            let dest = FileManager.default.temporaryDirectory.appendingPathComponent("chat-video-\(UUID().uuidString).\(ext)")
            try FileManager.default.copyItem(at: received.file, to: dest)
            return PickedMovie(url: dest)
        }
    }
}

/// The assistant writes light markdown (**bold**, `code`, *italic*). A plain `Text(String)` shows the asterisks and backticks
/// literally, which is how they reached the user's screen ("chat is getting leakage"). Inline only, line breaks kept, and anything
/// that does not parse is shown exactly as written rather than dropped.
enum ChatMarkdown {
    static func inline(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        return (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
    }
}

