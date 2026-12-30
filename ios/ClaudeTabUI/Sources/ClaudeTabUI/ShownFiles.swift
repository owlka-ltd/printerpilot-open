#if os(iOS)
// iOS only, like the rest of the views.
import ClaudeTabCore
import QuickLook
import SwiftUI
import UIKit

/// Pictures and files the ASSISTANT showed the person (claude_tab `show_file`: a render, a PDF, a sliced-plate preview),
/// on a CLAUDE block. The same design as the reference app's agent-shared files:
///  - a picture is drawn inline (220 pt a side, like every chat picture); any other file is a chip with its name and type;
///  - TAP opens it full screen in QuickLook, with QuickLook's own title, pinch zoom and Share button, and a Close;
///  - LONG PRESS offers "Share or Save" (the system share sheet, nothing excluded: Save to Files, Save Image, Print, Mail,
///    Messages, AirDrop, Copy, open in another app) and "Open".
/// The file is read back to the phone up front (`ClaudeTabStore.shownFile`), under its own name, so Share has it at once.
struct ShownFileRow: View {
    let files: [ChatAttachedFile]
    let threadId: String
    let store: ClaudeTabStore
    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(ChatAttachedFile.once(files), id: \.attachmentId) { f in
                    ShownFileTile(file: f, threadId: threadId, store: store)
                }
            }
        }
        .padding(.vertical, 4)
    }
}

struct ShownFileTile: View {
    let file: ChatAttachedFile
    let threadId: String
    let store: ClaudeTabStore
    @State private var image: UIImage?
    @State private var local: URL?
    @State private var phase: Phase = .loading
    @State private var open: URL?
    @Environment(\.claudeTabTheme) private var theme

    enum Phase: Equatable { case loading, ready, failed }

    var body: some View {
        Button { Task { await tap() } } label: { content }
            .buttonStyle(.plain)
            .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            .contextMenu {
                if let local {
                    ShareLink(item: local) { Label("Share or Save", systemImage: "square.and.arrow.up") }
                }
                Button { Task { await tap() } } label: { Label("Open", systemImage: "arrow.up.left.and.arrow.down.right") }
            }
            .accessibilityLabel(file.isImage ? "Picture, \(file.name)" : "\(Self.typeLabel(file.name)), \(file.name)")
            .accessibilityHint("Opens it. Touch and hold to share or save it")
            .accessibilityIdentifier(file.isImage ? "chatShownPicture" : "chatShownFile")
            .task(id: "\(threadId)/\(file.attachmentId)") { await load() }
            .fullScreenCover(item: Binding(get: { open.map(OpenFile.init) }, set: { open = $0?.url })) { f in
                ChatQuickLook(url: f.url) { open = nil }.ignoresSafeArea()
            }
    }

    @ViewBuilder private var content: some View {
        if file.isImage, let image {
            Image(uiImage: image).resizable().scaledToFit()
                .frame(maxWidth: TurnPicture.maxSide, maxHeight: TurnPicture.maxSide, alignment: .leading)
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(theme.border, lineWidth: 1))
        } else if file.isImage && phase == .loading {
            RoundedRectangle(cornerRadius: 8, style: .continuous).fill(theme.fadedText.opacity(0.08))
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(theme.border, lineWidth: 1))
                .overlay { ProgressView() }
                .frame(width: TurnPicture.maxSide, height: TurnPicture.maxSide)
        } else {
            HStack(spacing: 8) {
                Image(systemName: file.isImage ? "photo" : Self.symbol(file.name)).font(.title3).foregroundStyle(theme.accent)
                VStack(alignment: .leading, spacing: 2) {
                    Text(file.name).font(theme.chatCaption).foregroundStyle(theme.text).lineLimit(2)
                    Text(Self.detail(phase, base: file.isImage ? "Picture" : Self.typeLabel(file.name), size: file.sizeBytes))
                        .font(theme.chatCaption).foregroundStyle(phase == .failed ? theme.danger : theme.fadedText)
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 10)
            .frame(maxWidth: 260, alignment: .leading)
            .background(theme.surface, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(theme.border))
        }
    }

    private func load() async {
        guard !threadId.isEmpty else { return }
        phase = .loading
        guard let url = await store.shownFile(thread: threadId, file: file) else { phase = .failed; return }
        local = url
        if file.isImage {
            image = await Task.detached(priority: .userInitiated) { () -> UIImage? in
                guard let d = try? Data(contentsOf: url) else { return nil }
                return UIImage(data: d)
            }.value
        }
        phase = .ready
    }

    private func tap() async {
        if local == nil { await load() }
        if let local { open = local }
    }

    /// The chip's second line, in plain words.
    static func detail(_ phase: Phase, base: String, size: Int) -> String {
        switch phase {
        case .ready: return size > 0 ? "\(base) · \(ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file))" : base
        case .loading: return "\(base) · getting it from the Mac…"
        case .failed: return "\(base) · couldn't get it, tap to try again"
        }
    }

    static func typeLabel(_ name: String) -> String {
        let ext = (name as NSString).pathExtension.lowercased()
        switch ext {
        case "pdf": return "PDF"
        case "stl", "3mf", "obj", "step", "stp": return "3D model"
        case "gcode", "bgcode": return "G-code"
        case "zip": return "Zip file"
        case "csv", "xlsx", "numbers": return "Spreadsheet"
        case "txt", "md": return "Text"
        case "": return "File"
        default: return ext.uppercased() + " file"
        }
    }

    static func symbol(_ name: String) -> String {
        switch (name as NSString).pathExtension.lowercased() {
        case "pdf": return "doc.richtext"
        case "stl", "3mf", "obj", "step", "stp": return "cube"
        case "zip": return "doc.zipper"
        default: return "doc"
        }
    }
}

private struct OpenFile: Identifiable { let url: URL; var id: String { url.path } }

/// QuickLook for one local file WITH QuickLook's own chrome: the preview controller is the root of its own navigation
/// controller, which is what makes it draw its title and its Share button (the system sheet: Save to Files, Save Image,
/// Print, Mail, Messages, AirDrop, Open in another app), with a Close on the left. Pinch to zoom is QuickLook's own.
struct ChatQuickLook: UIViewControllerRepresentable {
    let url: URL
    var onClose: (() -> Void)? = nil

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }

    func makeUIViewController(context: Context) -> UINavigationController {
        Self.make(url: url, coordinator: context.coordinator, onClose: onClose)
    }

    /// Built outside SwiftUI so a test can host exactly this controller.
    static func make(url: URL, coordinator: Coordinator, onClose: (() -> Void)?) -> UINavigationController {
        let controller = QLPreviewController()
        controller.dataSource = coordinator
        if let onClose {
            let close = UIBarButtonItem(systemItem: .close, primaryAction: UIAction { _ in onClose() })
            close.accessibilityLabel = "Close"
            close.accessibilityIdentifier = "chatQuickLookClose"
            controller.navigationItem.leftBarButtonItem = close
        }
        return UINavigationController(rootViewController: controller)
    }

    func updateUIViewController(_ nav: UINavigationController, context: Context) {
        if context.coordinator.url != url {
            context.coordinator.url = url
            (nav.viewControllers.first as? QLPreviewController)?.reloadData()
        }
    }

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        var url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem { url as NSURL }
    }
}
#endif
