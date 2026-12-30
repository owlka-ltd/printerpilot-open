#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import SwiftUI

/// Everything product-specific about how the chat looks. The reference app's layout and behaviour are fixed by the
/// package; the app supplies its fonts, colours and words. Another app: Montserrat + green. PrinterPilot: Montserrat +
/// blue.
public struct ClaudeTabTheme: @unchecked Sendable {
    /// "Message <productName>" in the composer.
    public var productName: String
    public var assistantLabel = "CLAUDE"
    public var youLabel = "YOU"

    // fonts
    public var body: Font
    /// The chat text size every Summary size is derived from.
    public var bodySize: CGFloat = ClaudeTabTheme.owlkaChatTextSize
    public var speaker: Font                 // the YOU / CLAUDE header
    public var caption: Font                 // timestamps, small print
    public var headline: Font                // card titles
    public var tabNumber: Font
    public var tabTitle: Font
    public var tabTitleSelected: Font
    public var mono: Font                    // the status block's lines
    public var composer: Font

    // colours
    public var background: Color
    public var surface: Color
    public var text: Color
    public var muted: Color
    public var border: Color
    /// The product's mark: Claude's bar, the send button, the selected tab's tint.
    public var accent: Color
    /// Ink on the accent (the send arrow).
    public var onAccent: Color
    public var tabActive: Color
    public var tabActiveText: Color
    public var tabInactive: Color
    public var tabInactiveText: Color
    public var danger: Color
    public var attention: Color
    public var working: Color
    public var inputBackground: Color

    /// The bar colour of a message from `who` (nil: this phone's person). Another app: Alex / Robin
    /// colours.
    public var personColour: @Sendable (String?) -> Color
    /// This phone's person, so a message from them reads "YOU" and anyone else's reads their name.
    public var me: String?
    /// The word "Close" on the glass pill of a full-screen picture: the product's STRONG brand colour (PrinterPilot blue
    /// #0A84FF, another app's readable green). nil: the system ink.
    public var viewerCloseInk: Color?

    public init(productName: String, body: Font, speaker: Font, caption: Font, headline: Font, tabNumber: Font, tabTitle: Font,
                tabTitleSelected: Font, mono: Font, composer: Font, background: Color, surface: Color, text: Color, muted: Color,
                border: Color, accent: Color, onAccent: Color, tabActive: Color, tabActiveText: Color, tabInactive: Color,
                tabInactiveText: Color, danger: Color, attention: Color, working: Color, inputBackground: Color,
                personColour: @escaping @Sendable (String?) -> Color, me: String? = nil, viewerCloseInk: Color? = nil) {
        self.productName = productName; self.body = body; self.speaker = speaker; self.caption = caption; self.headline = headline
        self.tabNumber = tabNumber; self.tabTitle = tabTitle; self.tabTitleSelected = tabTitleSelected; self.mono = mono
        self.composer = composer; self.background = background; self.surface = surface; self.text = text; self.muted = muted
        self.border = border; self.accent = accent; self.onAccent = onAccent; self.tabActive = tabActive
        self.tabActiveText = tabActiveText; self.tabInactive = tabInactive; self.tabInactiveText = tabInactiveText
        self.danger = danger; self.attention = attention; self.working = working; self.inputBackground = inputBackground
        self.personColour = personColour; self.me = me; self.viewerCloseInk = viewerCloseInk
    }

    /// A neutral theme (system fonts, the reference app's pink) for previews and tests.
    public static let standard = ClaudeTabTheme(
        productName: "Claude", body: .body, speaker: .system(size: 13, weight: .bold), caption: .caption,
        headline: .headline, tabNumber: .system(size: 13, weight: .bold), tabTitle: .system(size: 13, weight: .medium),
        tabTitleSelected: .system(size: 13, weight: .semibold), mono: .system(size: 13, design: .monospaced), composer: .body,
        background: Color(.systemBackground), surface: Color(.secondarySystemBackground), text: .primary, muted: .secondary,
        border: Color(.separator), accent: .pink, onAccent: .white, tabActive: .pink.opacity(0.45), tabActiveText: .primary,
        tabInactive: Color(white: 0.45), tabInactiveText: .white, danger: .red, attention: .orange, working: .teal,
        inputBackground: Color(.systemBackground), personColour: { _ in .teal })
}

private struct ThemeKey: EnvironmentKey { static let defaultValue = ClaudeTabTheme.standard }

/// THE REFERENCE APP'S SUMMARY TYPE AND INK, by the reference app's own numbers. The reference app sizes every piece of its
/// Summary view off ONE number, the chat text size (`terminalFontSize`, default 14), in `SummaryTypeScale`
/// (Owlka/Views/SummaryTranscriptModel.swift): the speaker 3 smaller, the time 5 smaller, the working row 2 smaller, the
/// status lines 2 smaller in monospace. Its `.jakarta(...)` helper is Montserrat (OwlkaFont.swift), so every face here is
/// Montserrat, which both apps bundle. Inks: `dimText` is the text at 70%, `fadedText` at 50%, the status lines at 55%
/// (OwlkaTheme.swift). The app's fonts passed to `init` still draw its own cards and rows; the chat pane itself draws from
/// these, so it cannot drift from the reference app one app at a time.
public extension ClaudeTabTheme {
    /// The reference app's default chat text size.
    static let owlkaChatTextSize: CGFloat = 14

    var chatBody: Font { .custom("Montserrat-Regular", size: bodySize, relativeTo: .body) }
    var chatBodyBold: Font { .custom("Montserrat-Bold", size: bodySize, relativeTo: .body) }
    /// YOU / CLAUDE: bold, 3 smaller than the text (`SummaryTypeScale.speaker`).
    var chatSpeaker: Font { .custom("Montserrat-Bold", size: max(10, bodySize - 3), relativeTo: .body) }
    /// The time beside the name, "Still writing…": 5 smaller (`SummaryTypeScale.caption`).
    var chatCaption: Font { .custom("Montserrat-Regular", size: max(9, bodySize - 5), relativeTo: .body) }
    /// "Working · 4m 48s": 2 smaller (`SummaryTypeScale.indicator`).
    var chatIndicator: Font { .custom("Montserrat-Regular", size: max(10, bodySize - 2), relativeTo: .body) }
    /// The status card's lines (`StatusFooterLines`): monospaced, 2 smaller.
    var chatMono: Font { .system(size: bodySize - 2, weight: .regular, design: .monospaced) }
    /// The tab card (`TmuxTabPill`): ordinal bold 13, title semibold (selected) / medium 13. Fixed, as in Owlka.
    var tabOrdinalFont: Font { .custom("Montserrat-Bold", size: 13) }
    func tabTitleFont(selected: Bool) -> Font { .custom(selected ? "Montserrat-SemiBold" : "Montserrat-Medium", size: 13) }

    /// `OwlkaTheme.dimText`: words that are not final (a reply still being written, a sentence about nothing to show).
    var dimText: Color { text.opacity(0.7) }
    /// `OwlkaTheme.fadedText`: the time beside a name, the elapsed count.
    var fadedText: Color { text.opacity(0.5) }
    /// The status card's lines (`OwlkaTheme.bodyText.opacity(0.55)`).
    var statusInk: Color { text.opacity(0.55) }
}

public extension EnvironmentValues {
    var claudeTabTheme: ClaudeTabTheme {
        get { self[ThemeKey.self] }
        set { self[ThemeKey.self] = newValue }
    }
}
#endif
