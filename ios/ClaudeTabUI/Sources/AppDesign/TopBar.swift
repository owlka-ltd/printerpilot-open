#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import SwiftUI

// ONE TOP BAR FOR EVERY APP: the icon top left, the menu items top right as squared-off buttons. An app may also keep a bottom menu.
//
// The reference is the reference app iOS's header (Owlka/Views/TerminalView+TopBar.swift, `TopBarMetrics`, `OwlkaLitFace`): the app
// mark at the left, then square icon chips at the right, 36 pt, an 18 pt semibold glyph in dark ink, a faint lit top edge, 10 pt
// between controls, the row padded 12 x 4, the chip corner 9: all the reference app's values. The logo is bare at the reference app's
// 63 pt (36 beside a sheet's title). Each app supplies its colours and its mark; the shapes and sizes are these, so another app (green)
// and PrinterPilot (blue) draw identical chrome.

/// The chrome's numbers. Since the design-system pass every one of them comes from the shared tokens in
/// ClaudeTabCore/DesignTokens.swift (the shared design rules); these names stay so existing callers keep compiling.
public enum AppChrome {
    /// The reference app `TopBarMetrics.controlHeight` / `chipSide`.
    public static let controlHeight: CGFloat = AppSpace.controlHeight
    public static let chipSide: CGFloat = AppSpace.controlHeight
    /// A top-bar button: the reference app's chip corner, 9.
    public static let chipCorner: CGFloat = AppRadius.topBarButton
    public static let chipGlyph: CGFloat = 18
    /// Gaps in the top row and its padding: the reference app's 10 and 12 x 4.
    public static let rowSpacing: CGFloat = AppSpace.controlGap
    public static let rowHorizontalPadding: CGFloat = AppSpace.topBarSide
    public static let rowVerticalPadding: CGFloat = 4
    /// The logo, bare (no tile): 63 on a main screen, 36 beside a title.
    public static let markSide: CGFloat = AppLogo.side
    public static let compactMarkSide: CGFloat = AppLogo.compactSide
    /// Cards and their inner padding.
    public static let cardCorner: CGFloat = AppRadius.container
    public static let cardPadding: CGFloat = AppSpace.cardPadding
    /// Small surfaces you tap.
    public static let pillCorner: CGFloat = AppRadius.control
    public static let controlCorner: CGFloat = AppRadius.control
    /// Screen edge margin.
    public static let screenMargin: CGFloat = AppSpace.margin
}

/// The product's colours for the chrome.
public struct AppChromeStyle: @unchecked Sendable {
    /// The chip face, drawn solid with a lit top edge: Another app passes its green, PrinterPilot its
    /// blue.
    public var chipFill: Color
    /// The glyph on a chip.
    public var chipInk: Color
    /// A badge on a chip (a count): the product's strong mark.
    public var badgeFill: Color
    public var badgeInk: Color
    public var background: Color
    public var titleFont: Font
    public var titleInk: Color
    /// The live subtitle under the title, one line and a second only when it must (PrinterPilot: "1 needs you").
    public var subtitleFont: Font
    public var subtitleInk: Color
    public init(chipFill: Color, chipInk: Color, badgeFill: Color, badgeInk: Color = .white, background: Color,
                titleFont: Font = .system(size: 17, weight: .semibold), titleInk: Color = .primary,
                subtitleFont: Font = .caption, subtitleInk: Color = .secondary) {
        self.chipFill = chipFill; self.chipInk = chipInk; self.badgeFill = badgeFill; self.badgeInk = badgeInk
        self.background = background; self.titleFont = titleFont; self.titleInk = titleInk
        self.subtitleFont = subtitleFont; self.subtitleInk = subtitleInk
    }
    public static let standard = AppChromeStyle(chipFill: .pink.opacity(0.35), chipInk: Color(white: 0.2), badgeFill: .pink,
                                                background: Color(.systemBackground))
}

private struct ChromeKey: EnvironmentKey { static let defaultValue = AppChromeStyle.standard }
public extension EnvironmentValues {
    var appChromeStyle: AppChromeStyle {
        get { self[ChromeKey.self] }
        set { self[ChromeKey.self] = newValue }
    }
}

/// One squared button in the top bar.
public struct AppTopBarItem: Identifiable {
    /// Also the accessibility identifier ("topbar.<id>").
    public let id: String
    public let systemImage: String
    /// What VoiceOver says.
    public let label: String
    public var badge: Int?
    /// Defaults to "topbar.<id>"; set it to keep an app's existing UI-test identifier.
    public var accessibilityId: String?
    /// False draws the chip dimmed and ignores taps (e.g. "Clear" with nothing to clear).
    public var isEnabled: Bool
    public let action: () -> Void
    public init(id: String, systemImage: String, label: String, badge: Int? = nil, accessibilityId: String? = nil,
                isEnabled: Bool = true, action: @escaping () -> Void) {
        self.id = id; self.systemImage = systemImage; self.label = label; self.badge = badge
        self.accessibilityId = accessibilityId; self.isEnabled = isEnabled; self.action = action
    }
}

/// The top bar: the app's mark at the left, an optional title beside it, and the squared buttons at the right.
public struct AppTopBar<Mark: View>: View {
    let mark: Mark
    let title: String?
    let subtitle: String?
    let items: [AppTopBarItem]
    let compactMark: Bool
    @Environment(\.appChromeStyle) private var style

    /// `compactMark`: a sheet or pushed screen, where the logo is one button tall beside the title.
    public init(title: String? = nil, subtitle: String? = nil, items: [AppTopBarItem], compactMark: Bool = false,
                @ViewBuilder mark: () -> Mark) {
        self.mark = mark(); self.title = title; self.subtitle = subtitle; self.items = items; self.compactMark = compactMark
    }

    public var body: some View {
        HStack(spacing: AppChrome.rowSpacing) {
            // The logo, bare, in the app's colour: the first thing the eye lands on on a main screen, one button tall
            // beside a sheet's title (the title is the thing to read there).
            let side = compactMark ? AppChrome.compactMarkSide : AppChrome.markSide
            mark
                .frame(width: side, height: side)
                .accessibilityHidden(true)
            if title != nil || subtitle != nil {
                VStack(alignment: .leading, spacing: 1) {
                    if let title {
                        Text(title).font(style.titleFont).foregroundStyle(style.titleInk).lineLimit(1)
                            .accessibilityAddTraits(.isHeader)
                    }
                    if let subtitle, !subtitle.isEmpty {
                        Text(subtitle).font(style.subtitleFont).foregroundStyle(style.subtitleInk)
                            // On the narrowest phone a finish that names its day lost its time ("Printing till Thu 3..."), so the
                            // words take a second line, which fits beside the mark. Shrinking to 75% alone was not enough.
                            .lineLimit(2).minimumScaleFactor(0.75).truncationMode(.tail)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("topbar.subtitle")
                    }
                }
            }
            Spacer(minLength: 8)
            ForEach(items) { item in AppTopBarChip(item: item) }
        }
        .padding(.horizontal, AppChrome.rowHorizontalPadding)
        .padding(.vertical, AppChrome.rowVerticalPadding)
        .frame(maxWidth: .infinity)
        // NO BACKGROUND. It used to paint the page colour, which is what cut the content off with a hard edge as it
        // scrolled under the bar. The bar is now a `safeAreaBar` (below), so iOS 26 draws its soft Liquid Glass
        // scroll-edge effect behind it, exactly as it does under the system navigation bar on the pushed screens.
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("topbar")
    }
}

/// One squared icon chip, the reference app's: 36 x 36, corner 9, lit top edge.
public struct AppTopBarChip: View {
    let item: AppTopBarItem
    @Environment(\.appChromeStyle) private var style
    public init(item: AppTopBarItem) { self.item = item }

    public var body: some View {
        Button(action: item.action) {
            Image(systemName: item.systemImage)
                .font(.system(size: AppChrome.chipGlyph, weight: .semibold))
                .foregroundStyle(style.chipInk)
                .frame(width: AppChrome.chipSide, height: AppChrome.controlHeight)
                .background(AppLitFace(cornerRadius: AppChrome.chipCorner, fill: style.chipFill))
                .overlay(alignment: .topTrailing) {
                    if let n = item.badge, n > 0 {
                        Text(n > 99 ? "99+" : "\(n)").font(.system(size: 11, weight: .bold)).foregroundStyle(style.badgeInk)
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .background(Capsule().fill(style.badgeFill))
                            .offset(x: 6, y: -6)
                    }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!item.isEnabled)
        .opacity(item.isEnabled ? 1 : 0.45)
        .accessibilityLabel(item.badge.map { $0 > 0 ? "\(item.label), \($0)" : item.label } ?? item.label)
        .accessibilityIdentifier(item.accessibilityId ?? "topbar.\(item.id)")
    }
}

public extension View {
    /// Put the shared top bar above this screen, in place of the navigation bar (a pushed screen keeps its own bar, so
    /// Back is never lost). Use on a tab's ROOT view inside its NavigationStack.
    ///
    /// THE FADE. The menu screens use Apple's navigation bar, which iOS 26 registers as a BAR, so a scroll view under it gets the soft
    /// scroll-edge effect. This bar was a plain `safeAreaInset` with an opaque page-coloured background, so content was simply cut off
    /// at its edge. It is now a `safeAreaBar` (Apple's own mechanism for a custom bar), with no background and the soft style asked for
    /// explicitly, so the scroll view underneath blurs and fades under it exactly as under the system bar.
    func appTopBar<Mark: View>(title: String? = nil, subtitle: String? = nil, items: [AppTopBarItem], compactMark: Bool = false,
                               @ViewBuilder mark: @escaping () -> Mark) -> some View {
        self
            .toolbar(.hidden, for: .navigationBar)
            .appTopEdgeBar {
                AppTopBar(title: title, subtitle: subtitle, items: items, compactMark: compactMark, mark: mark)
            }
    }

    /// Anything pinned over the top of a scrolling screen (the top bar, another app's filter row, the chat's tab strip): a
    /// `safeAreaBar` with the soft Liquid Glass edge, never an opaque `safeAreaInset`. One place, so every pinned header
    /// fades the same way.
    ///
    /// WHY THERE IS ALSO A SCRIM. iOS 26's soft edge is sized for a navigation bar (about 50 pt). These headers are 3 to 4
    /// times that (a 63 pt logo, then the filters and the switch), so on its own the effect left the content under the logo
    /// and buttons sharp and readable (the first try: "too see-through ... looks broken, not frosted"). So the bar also
    /// carries `AppTopEdgeScrim`: the page colour, solid behind the controls, fading to clear over its last
    /// `AppTopEdgeScrim.fade` points, where the system's blur takes over. The result is what the navigation bar gives a
    /// pushed screen: nothing legible behind the controls, a soft frosted fade only at the bottom edge.
    func appTopEdgeBar<Bar: View>(@ViewBuilder _ bar: () -> Bar) -> some View {
        self
            .safeAreaBar(edge: .top, spacing: 0) {
                bar().background { AppTopEdgeScrim() }
            }
            .scrollEdgeEffectStyle(.soft, for: .top)
    }
}

/// The page colour behind a pinned header: solid behind the controls (and up under the status bar), fading to clear over
/// the last `fade` points so the bar's edge is soft. See `appTopEdgeBar`.
public struct AppTopEdgeScrim: View {
    /// How deep the fade at the bar's bottom edge is.
    public static let fade: CGFloat = 22
    @Environment(\.appChromeStyle) private var style
    public init() {}
    public var body: some View {
        VStack(spacing: 0) {
            style.background
            LinearGradient(colors: [style.background, style.background.opacity(0)], startPoint: .top, endPoint: .bottom)
                .frame(height: Self.fade)
        }
        .ignoresSafeArea(edges: .top)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}
#endif
