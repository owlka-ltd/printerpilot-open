#if os(iOS)
// iOS only. Range text selection for the chat. SwiftUI's `.textSelection(.enabled)` on iOS only offers a long-press Copy of the
// WHOLE Text; there are no drag handles. The reference app's iOS app gets real selection from a non-editable `UITextView`
// (`SelectableTextView`, ContactOwlkaView.swift), so the chat does the same: one text view per message, so a selection can run
// across paragraphs, headings and bullets, and links stay tappable.
import SwiftUI
import UIKit

/// A non-editable, selectable, non-scrolling `UITextView` that takes the width it is offered and reports the height of its
/// content, so it sits in the transcript like a `Text` would.
struct SelectableAttributedText: UIViewRepresentable {
    let attributed: NSAttributedString
    var linkColour: UIColor = .link

    func makeUIView(context: Context) -> UITextView {
        let tv = UITextView()
        tv.isEditable = false
        tv.isSelectable = true
        tv.isScrollEnabled = false
        tv.backgroundColor = .clear
        tv.textContainerInset = .zero
        tv.textContainer.lineFragmentPadding = 0
        tv.dataDetectorTypes = []
        tv.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        tv.setContentHuggingPriority(.defaultLow, for: .horizontal)
        return tv
    }

    func updateUIView(_ tv: UITextView, context: Context) {
        tv.linkTextAttributes = [.foregroundColor: linkColour, .underlineStyle: NSUnderlineStyle.single.rawValue]
        // Only touch the text when it changed: assigning resets the reader's selection, and the transcript re-renders on
        // every poll.
        if !tv.attributedText.isEqual(to: attributed) { tv.attributedText = attributed }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView tv: UITextView, context: Context) -> CGSize? {
        let width = proposal.width.flatMap { $0.isFinite ? $0 : nil } ?? 320
        let fit = tv.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude))
        return CGSize(width: width, height: ceil(fit.height))
    }
}

/// The message text as ONE attributed string: Montserrat at the chat size, `#` headings bold and larger by level, bullets and
/// numbers hanging, fenced code in monospace on the surface colour, inline bold / italics / code / links. Pure (no view), so a
/// test can read what a reader would be able to select.
enum MarkdownAttributed {
    struct Style {
        var bodySize: CGFloat
        var ink: UIColor
        var faded: UIColor
        var codeBackground: UIColor
    }

    static func font(_ name: String, _ size: CGFloat) -> UIFont {
        let base = UIFont(name: name, size: size) ?? .systemFont(ofSize: size, weight: name.contains("Bold") ? .bold : .regular)
        return UIFontMetrics(forTextStyle: .body).scaledFont(for: base)
    }

    static func build(_ text: String, style: Style) -> NSAttributedString {
        let out = NSMutableAttributedString()
        let blocks = MarkdownBlocks.parse(text)
        for (i, b) in blocks.enumerated() {
            let last = i == blocks.count - 1
            let para = NSMutableParagraphStyle()
            para.paragraphSpacing = last ? 0 : 6          // the 6 pt the SwiftUI VStack put between blocks
            let piece = NSMutableAttributedString()
            switch b {
            case .paragraph(let s):
                piece.append(inline(s, base: font("Montserrat-Regular", style.bodySize), bold: font("Montserrat-Bold", style.bodySize),
                                    ink: style.ink))
            case .heading(let level, let s):
                let f = font("Montserrat-Bold", style.bodySize + MarkdownBlocks.headingStep(level))
                piece.append(inline(s, base: f, bold: f, ink: style.ink))
            case .bullet(let marker, let s):
                para.firstLineHeadIndent = 0
                para.headIndent = 22
                para.tabStops = [NSTextTab(textAlignment: .left, location: 22)]
                para.defaultTabInterval = 22
                piece.append(NSAttributedString(string: marker + "\t", attributes: [
                    .font: font("Montserrat-Regular", style.bodySize), .foregroundColor: style.faded]))
                piece.append(inline(s, base: font("Montserrat-Regular", style.bodySize), bold: font("Montserrat-Bold", style.bodySize),
                                    ink: style.ink))
            case .code(let s):
                let mono = UIFont.monospacedSystemFont(ofSize: style.bodySize, weight: .regular)
                piece.append(NSAttributedString(string: s, attributes: [
                    .font: mono, .foregroundColor: style.ink, .backgroundColor: style.codeBackground]))
            }
            piece.addAttribute(.paragraphStyle, value: para, range: NSRange(location: 0, length: piece.length))
            out.append(piece)
            if !last { out.append(NSAttributedString(string: "\n", attributes: [.paragraphStyle: para])) }
        }
        return out
    }

    /// Markdown inline syntax (bold, italics, code, links) to UIKit attributes. UIKit does not read SwiftUI's
    /// `inlinePresentationIntent`, so each run is mapped by hand.
    static func inline(_ s: String, base: UIFont, bold: UIFont, ink: UIColor) -> NSAttributedString {
        let attr = MarkdownBlocks.inline(s)
        let out = NSMutableAttributedString()
        for run in attr.runs {
            let piece = String(attr[run.range].characters)
            var attrs: [NSAttributedString.Key: Any] = [.font: base, .foregroundColor: ink]
            if let intent = run.inlinePresentationIntent {
                if intent.contains(.code) {
                    attrs[.font] = UIFont.monospacedSystemFont(ofSize: base.pointSize, weight: .regular)
                } else if intent.contains(.stronglyEmphasized) {
                    attrs[.font] = bold
                    if intent.contains(.emphasized) { attrs[.font] = italic(bold) }
                } else if intent.contains(.emphasized) {
                    attrs[.font] = italic(base)
                }
                if intent.contains(.strikethrough) { attrs[.strikethroughStyle] = NSUnderlineStyle.single.rawValue }
            }
            if let link = run.link { attrs[.link] = link }
            out.append(NSAttributedString(string: piece, attributes: attrs))
        }
        return out
    }

    private static func italic(_ f: UIFont) -> UIFont {
        guard let d = f.fontDescriptor.withSymbolicTraits(f.fontDescriptor.symbolicTraits.union(.traitItalic)) else { return f }
        return UIFont(descriptor: d, size: f.pointSize)
    }
}

extension ClaudeTabTheme {
    /// The theme's colours and size, as UIKit values for `MarkdownAttributed`.
    func markdownStyle(ink: Color? = nil) -> MarkdownAttributed.Style {
        .init(bodySize: bodySize, ink: UIColor(ink ?? text), faded: UIColor(fadedText), codeBackground: UIColor(surface))
    }
}

/// A SwiftUI control drawn OVER the selectable messages, in a real view of its own so it gets the touch. Each message is a
/// real `UITextView` (above). UIKit gives a touch to the real view under the finger, so a SwiftUI control merely drawn on
/// top of a message never received it: "Skip to bottom" did nothing whenever message text lay under it (UX sweep: the
/// button on screen, reported hittable, tapped, and its action never ran). Hosting the control in its own view, which sits
/// above the conversation, puts it first in line for the touch.
struct TouchableOverlay<Content: View>: UIViewRepresentable {
    let content: Content

    final class Coordinator { var host: UIHostingController<Content>? }
    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> UIView {
        let host = UIHostingController(rootView: content)
        host.view.backgroundColor = .clear
        host.safeAreaRegions = []
        context.coordinator.host = host
        return host.view
    }

    func updateUIView(_ view: UIView, context: Context) { context.coordinator.host?.rootView = content }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: UIView, context: Context) -> CGSize? {
        context.coordinator.host?.sizeThatFits(in: CGSize(width: proposal.width ?? .greatestFiniteMagnitude,
                                                          height: proposal.height ?? .greatestFiniteMagnitude))
    }
}
#endif
