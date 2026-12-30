// THE FULL-SCREEN PHOTO VIEWER for the apps that use AppDesign (PrinterPilot, another app): the zoom engine
// (`ZoomablePhotos.swift`) with the shared Close pill, an optional title, the photo's caption, and swipe down to close.
// One screen for one photo or a whole album. See `ZoomablePhotos.swift` for what the gestures do and why.
#if canImport(UIKit)
import SwiftUI
import UIKit

/// The accessibility identifiers a viewer answers to, so each app keeps the ones its tests already use.
public struct PhotoViewerIDs: Sendable {
    public var screen: String
    public var close: String
    public var image: String
    public init(screen: String = "photoViewer", close: String = "photoViewerClose", image: String = "zoomablePhoto") {
        self.screen = screen
        self.close = close
        self.image = image
    }
}

/// Photos, full screen: pinch, double-tap, pan when zoomed, swipe sideways at 1x, swipe down at 1x to close, and Close.
public struct PhotoViewerScreen: View {
    let photos: [ZoomablePhoto]
    let title: String?
    let closeInk: Color?
    let closeLabel: String
    let closeAlignment: Alignment
    let background: Color
    let showsCaptions: Bool
    let darkChrome: Bool
    let ids: PhotoViewerIDs
    let onClose: () -> Void
    @State private var index: Int
    @State private var atFit = true
    @State private var pull: CGFloat = 0

    /// - Parameters:
    ///   - start: the photo to open on.
    ///   - closeInk: the product's strong colour for the word Close (`AppViewerCloseButton`).
    ///   - closeLabel: what VoiceOver says for Close.
    ///   - closeAlignment: `.topTrailing` (another app, the chat) or `.topLeading` with a title (PrinterPilot's picture viewer).
    ///   - darkChrome: draw Close and the caption for a dark backdrop (the default, on black). False on a pale `background`.
    public init(photos: [ZoomablePhoto], start: Int = 0, title: String? = nil, closeInk: Color? = nil,
                closeLabel: String = "Close", closeAlignment: Alignment = .topTrailing, background: Color = .black,
                showsCaptions: Bool = true, darkChrome: Bool = true, ids: PhotoViewerIDs = PhotoViewerIDs(), onClose: @escaping () -> Void) {
        self.photos = photos
        self.title = title
        self.closeInk = closeInk
        self.closeLabel = closeLabel
        self.closeAlignment = closeAlignment
        self.background = background
        self.showsCaptions = showsCaptions
        self.darkChrome = darkChrome
        self.ids = ids
        self.onClose = onClose
        _index = State(initialValue: min(max(start, 0), max(photos.count - 1, 0)))
    }

    private var caption: String? {
        guard showsCaptions, photos.indices.contains(index), let c = photos[index].caption, !c.isEmpty else { return nil }
        return c
    }

    public var body: some View {
        ZStack {
            background.opacity(Double(1 - min(0.6, pull / 400))).ignoresSafeArea()
            ZoomablePhotoPager(photos: photos, index: $index, imageIdentifier: ids.image,
                               onFitChange: { atFit = $0 },
                               onPull: { dy, ended in
                                   if ended {
                                       if ZoomablePhotoMath.dismisses(translationY: dy, zoom: atFit ? 1 : ZoomablePhotoMath.maximumZoom) { onClose() }
                                       withAnimation(.easeOut(duration: 0.18)) { pull = 0 }
                                   } else {
                                       pull = dy
                                   }
                               })
                .offset(y: pull)
                .ignoresSafeArea()
        }
        .overlay(alignment: closeAlignment) {
            HStack(spacing: 12) {
                if closeAlignment.horizontal == .trailing { titleText; Spacer(minLength: 0) }
                // The shared viewer Close (the word on a small glass pill, below the status bar), as in every viewer.
                AppViewerCloseButton(ink: closeInk) { onClose() }
                    .accessibilityLabel(closeLabel)
                    .accessibilityIdentifier(ids.close)
                if closeAlignment.horizontal != .trailing { titleText; Spacer(minLength: 0) }
            }
            .padding(.horizontal, 10).padding(.top, 4)
            .opacity(Double(1 - min(1, pull / 150)))
        }
        .overlay(alignment: .bottom) {
            if let caption, atFit {
                Text(caption)
                    .font(.footnote)
                    .foregroundStyle(.white.opacity(0.85))
                    .multilineTextAlignment(.center)
                    .lineLimit(4)
                    .padding(.horizontal, 20)
                    .padding(.bottom, photos.count > 1 ? 34 : 12)
                    .shadow(color: .black.opacity(0.6), radius: 3)
                    .allowsHitTesting(false)
                    .opacity(Double(1 - min(1, pull / 150)))
            }
        }
        .modifier(DarkChrome(on: darkChrome))
        .accessibilityAction(.escape) { onClose() }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(ids.screen)
        .statusBarHidden()
    }

    private struct DarkChrome: ViewModifier {
        let on: Bool
        func body(content: Content) -> some View {
            if on { content.environment(\.colorScheme, .dark) } else { content }
        }
    }

    @ViewBuilder private var titleText: some View {
        if let title, !title.isEmpty {
            Text(title).font(.subheadline.weight(.medium)).foregroundStyle(.white).lineLimit(1)
                .shadow(color: .black.opacity(0.6), radius: 3)
        }
    }
}
#endif
