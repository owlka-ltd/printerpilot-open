#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import ClaudeTabCore
import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// The composer, mirroring the reference app's (Owlka/Views/SplitTerminalView+Composer.swift `composerRow` + `StagedFilesStrip` + `ComposerSendControl`),
/// without its extra-keyboard and Live buttons: the staged files as 56 pt chips above (× to remove, "Sending" / "Ready" / "Didn't send"), then the paperclip
/// (Take Photo / Photo Library / Choose File), a one-line box that grows with the words (up to six lines), and a 44 pt round send. You can type and send while
/// Claude works (it joins the running turn). NO Stop button: the reference app's composer has none. NO "Done" pill (the owner: the reference app has none): the
/// keyboard goes away the way it does in the reference app, by tapping or dragging the conversation (TranscriptView).
struct Composer: View {
    let store: ClaudeTabStore
    var focused: FocusState<Bool>.Binding
    let accessory: AnyView?
    @Environment(\.claudeTabTheme) private var theme
    @State private var text = ""
    @State private var pickedItems: [PhotosPickerItem] = []
    @State private var showPhotos = false
    @State private var showFiles = false
    @State private var showCamera = false
    @State private var attachError: String?

    static let limit = 4000
    private var thread: String { store.state.openThreadId ?? "" }
    private var files: [StagedFile] { store.staged[thread] ?? [] }
    private var uploading: Bool { files.contains(where: \.isBusy) }
    private var canSend: Bool {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return !thread.isEmpty && (!t.isEmpty || files.contains { $0.isReady || store.serverRefused($0) }) && t.count <= Self.limit && !uploading
    }

    /// ONE LINE THAT GROWS (the fixed 148 pt box was "a giant empty box" with the buttons floating beside its middle). The
    /// field starts one line tall, grows with the words up to `maxLines`, then scrolls inside itself; the paperclip and send
    /// sit on the bottom line beside it, as in Messages. The side buttons 46 x 42 with 10 pt corners, 12 pt between the
    /// columns, the send control a 44 pt circle.
    static let minFieldHeight: CGFloat = 44
    static let maxLines = 6
    static let sideButtonWidth: CGFloat = 46
    static let sideButtonHeight: CGFloat = 42
    static let buttonGap: CGFloat = 12
    static let sendDiameter: CGFloat = 44

    var body: some View {
        VStack(spacing: 0) {
            if !files.isEmpty { stagedStrip }
            if let why = attachError {
                Text(why).font(theme.chatCaption).foregroundStyle(theme.danger).frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 10).padding(.top, 4)
            }
            if let accessory { accessory.padding(.horizontal, 10).padding(.top, 6) }
            if text.count > Self.limit - 400 {
                Text("\(text.count) / \(Self.limit)").font(theme.chatCaption)
                    .foregroundStyle(text.count > Self.limit ? theme.danger : theme.fadedText)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.horizontal, 10).padding(.top, 4)
            }
            // The reference app's `composerRow`: the left column (here just the paperclip: its keyboard and Live
            // buttons are the agreed omissions), the box, and the send control, both buttons on the box's bottom line.
            // NO Stop button: the reference app's composer has none (a question for the user, see the README).
            HStack(alignment: .bottom, spacing: Self.buttonGap) {
                attachMenu.frame(height: Self.minFieldHeight)
                TextField("Message \(theme.productName)", text: $text, axis: .vertical)
                    .font(.custom("Montserrat-Regular", size: theme.bodySize))
                    .foregroundStyle(theme.text)
                    .lineLimit(1...Self.maxLines)
                    .focused(focused)
                    .padding(.horizontal, 11).padding(.vertical, 10)
                    .frame(maxWidth: .infinity, minHeight: Self.minFieldHeight, alignment: .leading)
                    .background(theme.inputBackground, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(theme.accent.opacity(0.3), lineWidth: 1))
                    // the whole box takes the tap, not just the first line
                    .contentShape(Rectangle())
                    .onTapGesture { focused.wrappedValue = true }
                    .accessibilityIdentifier("composerField")
                    // A tap on the box or on Send keeps the keyboard up; anywhere else (the paperclip too: a menu and a
                    // picker are coming) puts it away (an app's `.dismissesKeyboardOnTapOutside()`).
                    .keepsKeyboardOnTap()
                sendControl.frame(height: Self.minFieldHeight).keepsKeyboardOnTap()
            }
            .padding(.horizontal, 10).padding(.vertical, 8)
        }
        // The reference app: the composer sits on the card colour (`OwlkaTheme.cardBackground` at 95%).
        .background(theme.surface.opacity(0.95))
        .onAppear { text = store.draft(thread) }
        .onChange(of: thread) { _, t in text = store.draft(t); attachError = nil }
        .onChange(of: text) { _, t in if !thread.isEmpty { store.setDraft(t, for: thread) } }
        .onChange(of: store.focusRequest) { _, _ in
            text = store.draft(thread)
            Task { try? await Task.sleep(for: .milliseconds(300)); focused.wrappedValue = true }
        }
        .photosPicker(isPresented: $showPhotos, selection: $pickedItems, maxSelectionCount: ChatAttachmentPlan.maxPerMessage,
                      matching: .any(of: [.images, .videos]))
        .onChange(of: pickedItems) { _, items in
            guard !items.isEmpty else { return }
            pickedItems = []
            Task { for item in items { await stagePicked(item) } }
        }
        .fileImporter(isPresented: $showFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
            switch result {
            case .failure: attachError = "That file could not be opened."
            case .success(let urls):
                attachError = nil
                for url in urls {
                    let scoped = url.startAccessingSecurityScopedResource()
                    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                    // A video from Files goes the video way (compressed, never held to the photo limit), copied out first.
                    if ChatVideo.looksLikeVideo(url.lastPathComponent) {
                        guard let copy = Movie.copyToTemp(url) else { attachError = "\(url.lastPathComponent) could not be read."; continue }
                        store.stageVideo(at: copy, originalName: url.lastPathComponent)
                        continue
                    }
                    // ANY other file, any size (a PDF, an STL, a Word file, a zip): kept by the app and mapped, never read
                    // whole (`ClaudeTabStore.stagePickedFile`). The scope is reopened there, for the copy.
                    Task { await store.stagePickedFile(url) }
                }
            }
        }
        .fullScreenCover(isPresented: $showCamera) {
            CameraPicker { image in
                showCamera = false
                if let image, let f = Self.photo(from: image) { store.stage(f) }
            }
            .ignoresSafeArea()
        }
    }

    private func send() {
        guard canSend else { return }
        let t = text
        text = ""
        Task { await store.send(t) }
    }

    /// The reference app's `ComposerSendControl`: a 44 pt circle, the brand when there is something to send (the plane in
    /// the ink that goes on the brand) and the faded ink when there is not (`sendControlAppearance`).
    private var sendControl: some View {
        Button { send() } label: {
            Image(systemName: "paperplane").font(.system(size: 20, weight: .semibold))
                .foregroundStyle(canSend ? theme.onAccent : theme.muted)
                .frame(width: Self.sendDiameter, height: Self.sendDiameter)
                .background(Circle().fill(canSend ? theme.accent : theme.dimText.opacity(0.25)))
        }
        .buttonStyle(.plain)
        .disabled(!canSend)
        .accessibilityLabel(store.state.isBusy ? "Send follow-up" : "Send")
        .accessibilityIdentifier("composerSend")
    }

    private var attachMenu: some View {
        Menu {
            Button { if CameraPicker.available { showCamera = true } else { attachError = "This device has no camera." } } label: {
                Label("Take Photo", systemImage: "camera")
            }
            Button { showPhotos = true } label: { Label("Photo Library", systemImage: "photo.on.rectangle") }
            Button { showFiles = true } label: { Label("Choose File", systemImage: "doc.badge.plus") }
        } label: {
            // The reference app's paperclip: 14 pt semibold in the dark ink on the pale brand tile; the count of files
            // waiting in a small brand-coloured badge.
            ZStack {
                Image(systemName: "paperclip").font(.custom("Montserrat-SemiBold", size: 14)).fontWeight(.semibold)
                    .foregroundStyle(theme.tabActiveText)
                    .frame(width: Self.sideButtonWidth, height: Self.sideButtonHeight)
                    .contentShape(Rectangle())
                    .background(RoundedRectangle(cornerRadius: 10).fill(theme.tabActive))
                if !files.isEmpty {
                    Text("\(files.count)").font(.custom("Montserrat-Bold", size: 9)).foregroundStyle(theme.onAccent).padding(3)
                        .background(Circle().fill(theme.accent)).offset(x: 14, y: -12)
                }
            }
        }
        .accessibilityLabel("Attach photo or file")
        .accessibilityIdentifier("composerAttach")
    }

    /// The reference app's `StagedFilesStrip`: 56 pt chips with 8 pt corners (the picture, or a document mark and the
    /// name), an × at the top right, and a small status capsule along the bottom ("Sending" / "Ready" / "Didn't send"),
    /// on the card colour, 10 / 6 pt in.
    private var stagedStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(files) { f in
                    ZStack(alignment: .topTrailing) {
                        chipArt(f).opacity(isUploading(f) ? 0.45 : 1)
                        Button { store.unstage(f.id) } label: {
                            Image(systemName: "xmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.white)
                                .frame(width: 19, height: 19).background(Circle().fill(Color.black.opacity(0.6)))
                        }
                        .buttonStyle(.plain)
                        .offset(x: 4, y: -4)
                        .accessibilityLabel("Remove \(f.name)")
                        .accessibilityIdentifier("composerStagedRemove")
                        phasePill(f)
                        if isUploading(f) {
                            ProgressView().scaleEffect(0.7).tint(.white).frame(width: 56, height: 56).allowsHitTesting(false)
                        }
                    }
                    .accessibilityElement(children: .contain).accessibilityIdentifier("composerStaged")
                }
            }
            .padding(.horizontal, 10).padding(.vertical, 6)
        }
        .background(theme.surface)
    }

    private func isUploading(_ f: StagedFile) -> Bool { f.isBusy }

    @ViewBuilder private func chipArt(_ f: StagedFile) -> some View {
        Group {
            if let t = f.thumb {
                Image(uiImage: t).resizable().aspectRatio(contentMode: .fill).frame(width: 56, height: 56).clipped()
            } else if f.isVideo {
                ZStack {
                    Color.black.opacity(0.78)
                    Image(systemName: "play.fill").font(.system(size: 13, weight: .bold)).foregroundStyle(.white)
                        .padding(7).background(Circle().fill(Color.black.opacity(0.55)))
                }
            } else {
                VStack(spacing: 2) {
                    Image(systemName: f.isImage ? "photo" : "doc.fill").font(.custom("Montserrat-Regular", size: 22))
                        .foregroundStyle(theme.text)
                    Text(f.name).font(.custom("Montserrat-Regular", size: 8)).foregroundStyle(theme.text).lineLimit(1)
                }
                .background(theme.surface)
            }
        }
        .frame(width: 56, height: 56)
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    /// The reference app's `chipBadge`: a 9 pt bold symbol and 8 pt words in white on a capsule, muted while sending,
    /// the brand when ready. A failed one is a button here, so the file can be sent again.
    @ViewBuilder private func phasePill(_ f: StagedFile) -> some View {
        switch f.phase {
        case .preparing(let p):
            // The reference app's "Compressing video... NN%", on the chip.
            badge("wand.and.stars", p > 0 ? "Compressing \(Int(p * 100))%" : "Compressing", fill: theme.muted, ink: .white)
                .frame(width: 56, height: 56, alignment: .bottom).offset(y: 3).allowsHitTesting(false)
                .accessibilityLabel("Compressing video")
        case .uploading(let p):
            badge("arrow.up.circle.fill", p > 0 ? "\(Int(p * 100))%" : "Sending", fill: theme.muted, ink: .white)
                .frame(width: 56, height: 56, alignment: .bottom).offset(y: 3).allowsHitTesting(false)
        case .ready:
            badge("checkmark.circle.fill", "Ready", fill: theme.tabActive, ink: theme.tabActiveText)
                .frame(width: 56, height: 56, alignment: .bottom).offset(y: 3).allowsHitTesting(false)
                .accessibilityIdentifier("composerStagedReady")
        case .waiting(let why):
            // Not reached: trying again by itself (ChatAutoRetry). A tap tries now.
            Button { store.retryStaged(f.id) } label: {
                badge("arrow.clockwise.circle.fill", "Retrying", fill: theme.muted, ink: .white)
            }
            .buttonStyle(.plain)
            .frame(width: 56, height: 56, alignment: .bottom).offset(y: 3)
            .accessibilityLabel("Not uploaded yet: \(why). Trying again by itself. Tap to try now")
            .accessibilityIdentifier("composerStagedRetrying")
        case .failed(let why):
            Button { store.retryStaged(f.id) } label: {
                badge("exclamationmark.circle.fill", "Didn't send", fill: theme.danger, ink: .white)
            }
            .buttonStyle(.plain)
            .frame(width: 56, height: 56, alignment: .bottom).offset(y: 3)
            .accessibilityLabel("Not uploaded: \(why). Asking again by itself. Tap to try now")
        }
    }

    private func badge(_ symbol: String, _ words: String, fill: Color, ink: Color) -> some View {
        HStack(spacing: 3) {
            Image(systemName: symbol).font(.system(size: 9, weight: .bold))
            Text(words).font(.custom("Montserrat-Medium", size: 8))
        }
        .foregroundStyle(ink)
        .padding(.horizontal, 4).padding(.vertical, 2)
        .background(Capsule().fill(fill.opacity(0.92)))
    }

    private func stagePicked(_ item: PhotosPickerItem) async {
        let isVideo = item.supportedContentTypes.contains { $0.conforms(to: .movie) }
        if isVideo {
            // As a FILE, never `Data`: a long clip is hundreds of MB and is compressed from disk.
            guard let movie = try? await item.loadTransferable(type: Movie.self) else { attachError = "That video could not be read."; return }
            store.stageVideo(at: movie.url, originalName: movie.suggestedFilename)
            return
        }
        guard let raw = try? await item.loadTransferable(type: Data.self) else { attachError = "That could not be read."; return }
        if let img = UIImage(data: raw), let f = Self.photo(from: img) {
            store.stage(f)
        } else { attachError = "That photo could not be read." }
    }

    /// Any photo to JPEG at 0.8, long side capped at 2048 so it stays under the server's limit.
    static func photo(from img: UIImage) -> StagedFile? {
        let w = img.size.width * img.scale, h = img.size.height * img.scale
        let target = ChatAttachmentPlan.scaledSize(width: w, height: h)
        let fmt = UIGraphicsImageRendererFormat.default(); fmt.scale = 1
        let out = UIGraphicsImageRenderer(size: CGSize(width: target.width, height: target.height), format: fmt)
            .image { _ in img.draw(in: CGRect(x: 0, y: 0, width: target.width, height: target.height)) }
        guard let jpg = out.jpegData(compressionQuality: 0.8) else { return nil }
        return StagedFile(name: "photo.jpg", data: jpg, thumb: out, isImage: true)
    }
}

/// The system camera, for "Take Photo".
struct CameraPicker: UIViewControllerRepresentable {
    static var available: Bool { UIImagePickerController.isSourceTypeAvailable(.camera) }
    let done: (UIImage?) -> Void
    func makeUIViewController(context: Context) -> UIImagePickerController {
        let c = UIImagePickerController()
        c.sourceType = .camera
        c.delegate = context.coordinator
        return c
    }
    func updateUIViewController(_ c: UIImagePickerController, context: Context) {}
    func makeCoordinator() -> Coord { Coord(done: done) }
    final class Coord: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let done: (UIImage?) -> Void
        init(done: @escaping (UIImage?) -> Void) { self.done = done }
        func imagePickerController(_ p: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            done(info[.originalImage] as? UIImage)
        }
        func imagePickerControllerDidCancel(_ p: UIImagePickerController) { done(nil) }
    }
}
#endif

#if os(iOS)
/// A video picked from Photos, loaded as a FILE rather than as `Data`: the bytes never pass through memory whole, and
/// the copy is ours to compress and then delete.
struct Movie: Transferable {
    let url: URL
    let suggestedFilename: String?

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { movie in
            SentTransferredFile(movie.url)
        } importing: { received in
            // The received file may be reused or cleaned up once this returns, and compression happens after that.
            guard let copy = Movie.copyToTemp(received.file) else { throw CocoaError(.fileReadUnknown) }
            return Movie(url: copy, suggestedFilename: received.file.lastPathComponent)
        }
    }

    /// A uniquely named copy in temp storage (two videos picked at once cannot collide). nil if it could not be copied.
    static func copyToTemp(_ src: URL) -> URL? {
        let ext = src.pathExtension.isEmpty ? "mov" : src.pathExtension
        let copy = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString).appendingPathExtension(ext)
        do { try FileManager.default.copyItem(at: src, to: copy); return copy } catch { return nil }
    }
}
#endif
