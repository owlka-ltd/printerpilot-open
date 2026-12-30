#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import SwiftUI
import UIKit

// The SwiftUI half of the one design system (the numbers are ClaudeTabCore/DesignTokens.swift; the plain-English the
// shared design rules). the apps that share it draw their top bar, buttons, filters, segmented controls, tags, banners and
// cards from here, so the two apps cannot drift apart one screen at a time. Each app passes its own colours.

public extension Font {
    /// The shared type scale: Montserrat at the role's size, scaling with the phone's text size. Falls back to the system font
    /// only if the app has not bundled Montserrat.
    static func app(_ role: AppTypeRole) -> Font {
        let style: Font.TextStyle
        switch role {
        case .screenTitle: style = .title2
        case .header, .button: style = .headline
        case .rowTitle, .body: style = .body
        case .banner: style = .subheadline
        case .detail, .tag: style = .footnote
        case .caption: style = .caption
        }
        if UIFont(name: role.fontName, size: role.size) != nil {
            return .custom(role.fontName, size: role.size, relativeTo: style)
        }
        let w: Font.Weight = role.weight >= 700 ? .bold : role.weight >= 600 ? .semibold : role.weight >= 500 ? .medium : .regular
        return .system(size: role.size, weight: w)
    }
}

/// RAISED: an opaque fill with a faint lit top edge, the reference app's `OwlkaLitFace` at the reference app's strength.
/// Every control you tap that the app draws itself wears this face, so the top-bar buttons, the filters, the selected
/// segment and the buttons all read as one material.
public struct AppLitFace: View {
    var cornerRadius: CGFloat
    var fill: Color
    public init(cornerRadius: CGFloat = AppRadius.control, fill: Color) { self.cornerRadius = cornerRadius; self.fill = fill }
    public var body: some View {
        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            .fill(fill)
            .overlay(alignment: .top) {
                LinearGradient(colors: [.white.opacity(AppDepth.lift), .white.opacity(0)], startPoint: .top, endPoint: .bottom)
                    .frame(height: AppDepth.litEdgeHeight)
                    .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            }
            .allowsHitTesting(false)
    }
}

/// A button: squared-off, raised, dark ink on a fill. Primary = the brand fill, secondary = the brand's pale tint. Both
/// carry dark ink, so the words pass AA on either.
public struct AppButtonStyle: ButtonStyle {
    let fill: Color
    let ink: Color
    var fullWidth: Bool
    var compact: Bool
    /// `compact`: the small inline button inside a card ("Add to queue", "3D view"): the same shape and face, smaller words.
    public init(fill: Color, ink: Color, fullWidth: Bool = true, compact: Bool = false) {
        self.fill = fill; self.ink = ink; self.fullWidth = fullWidth; self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        AppButtonBody(configuration: configuration, fill: fill, ink: ink, fullWidth: fullWidth, compact: compact)
    }
}

private struct AppButtonBody: View {
    let configuration: ButtonStyleConfiguration
    let fill: Color
    let ink: Color
    let fullWidth: Bool
    let compact: Bool
    var quiet = false
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        configuration.label
            // The SAME size in every tier; a quiet button only drops to the medium weight of a row title.
            .font(.app(compact ? .tag : (quiet ? .rowTitle : .button)))
            .foregroundStyle(ink)
            .multilineTextAlignment(.center)
            .padding(.horizontal, compact ? 12 : 16)
            .padding(.vertical, compact ? 6 : 10)
            .frame(maxWidth: fullWidth ? .infinity : nil, minHeight: compact ? 32 : AppSpace.minTap)
            .background(AppLitFace(fill: fill))
            .contentShape(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous))
            .opacity(isEnabled ? (configuration.isPressed ? 0.75 : 1) : 0.45)
    }
}

/// A choice chip (a filter): squared-off like every control, in a fill the caller chooses. The colour is IDENTICAL on and
/// off; "on" is a tick, heavier words and the raised face, "off" is the same colour flat.
public struct AppChoiceChip: View {
    let title: String
    let fill: Color
    let ink: Color
    let edge: Color?
    let selected: Bool
    let action: () -> Void
    /// `edge`: drawn round the chip when it is selected, a deeper shade of the SAME hue as `fill`, so selection never changes
    /// the chip's colour, only marks it.
    public init(_ title: String, fill: Color, ink: Color, edge: Color? = nil, selected: Bool, action: @escaping () -> Void) {
        self.title = title; self.fill = fill; self.ink = ink; self.edge = edge; self.selected = selected; self.action = action
    }

    public var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                if selected { Image(systemName: "checkmark").font(.system(size: 12, weight: .bold)) }
                Text(title).font(.app(selected ? .button : .rowTitle)).lineLimit(1).minimumScaleFactor(0.8)
            }
            .foregroundStyle(ink)
            .frame(maxWidth: .infinity, minHeight: AppSpace.controlHeight)
            .background {
                if selected { AppLitFace(fill: fill) }
                else { RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).fill(fill) }
            }
            .overlay {
                if selected, let edge {
                    RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).strokeBorder(edge, lineWidth: 1.5)
                }
            }
            .contentShape(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

/// A TAG: who or what a row is about. Not tappable, so it is the one shape that is round-ended. Flat, dark ink on the fill.
public struct AppTag: View {
    let text: String
    let fill: Color
    let ink: Color
    public init(_ text: String, fill: Color, ink: Color) { self.text = text; self.fill = fill; self.ink = ink }
    public var body: some View {
        Text(text)
            .font(.app(.tag))
            .foregroundStyle(ink)
            .lineLimit(1)
            .fixedSize()
            .padding(.horizontal, 9).padding(.vertical, 3)
            .background(Capsule().fill(fill))
    }
}

/// A BANNER's content: a coloured symbol and dark words at the banner size, quieter than the header it sits under. The colour
/// that says "warning" or "holiday" is in the symbol and the tint behind, never in the words.
public struct AppBanner: View {
    let text: String
    let systemImage: String
    let iconColor: Color
    let ink: Color
    public init(_ text: String, systemImage: String, iconColor: Color, ink: Color) {
        self.text = text; self.systemImage = systemImage; self.iconColor = iconColor; self.ink = ink
    }
    public var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: systemImage).font(.system(size: 15, weight: .semibold)).foregroundStyle(iconColor)
                .accessibilityHidden(true)
            Text(text).font(.app(.banner)).foregroundStyle(ink).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The colours every control draws with, set once at the app's root: `.environment(\.appControls, ...)`.
public struct AppControlColors: @unchecked Sendable {
    /// The CHIP tier (another app pale green, PrinterPilot pale blue; the reference app `iconChip`): the
    /// selected segment, a primary button. Never the vivid brand: dark words never sit on it.
    public var fill: Color
    /// The ink on that fill (dark).
    public var ink: Color
    /// The flat neutral track behind unselected segments; a quiet button's fill.
    public var track: Color
    /// The words on the track, the wash and a quiet button.
    public var text: Color
    /// The tint wash: a secondary button's fill.
    public var wash: Color
    public init(fill: Color, ink: Color, track: Color, text: Color, wash: Color? = nil) {
        self.fill = fill; self.ink = ink; self.track = track; self.text = text; self.wash = wash ?? track
    }
    public static let standard = AppControlColors(fill: Color(red: 1, green: 0.757, blue: 0.851), ink: .black,
                                                  track: Color(.tertiarySystemFill), text: .primary)
}

/// WHICH BUTTON, by importance, and nothing else: every tier is the SAME shape (squared, `AppRadius.control`), the same height and
/// the same words, so buttons in a row can never drift apart. Only the fill differs.
public enum AppButtonTier: Sendable {
    /// The chip tier, dark ink: the thing to do.
    case primary
    /// The tint wash, text ink: another thing to do.
    case secondary
    /// The neutral track, text ink, regular weight: "Stop asking", "Not now".
    case quiet
}

/// THE ONE BUTTON. Colours come from the theme (`.appTheme(...)` at the root), so a caller chooses a tier, never a colour,
/// and cannot put dark words on the vivid brand.
public struct AppTierButtonStyle: ButtonStyle {
    let tier: AppButtonTier
    var fullWidth: Bool
    var compact: Bool
    public init(_ tier: AppButtonTier, fullWidth: Bool = false, compact: Bool = false) {
        self.tier = tier; self.fullWidth = fullWidth; self.compact = compact
    }
    public func makeBody(configuration: Configuration) -> some View {
        AppTierButtonBody(configuration: configuration, tier: tier, fullWidth: fullWidth, compact: compact)
    }
}

private struct AppTierButtonBody: View {
    let configuration: ButtonStyleConfiguration
    let tier: AppButtonTier
    let fullWidth: Bool
    let compact: Bool
    @Environment(\.appControls) private var colors

    var body: some View {
        let (fill, ink): (Color, Color) = switch tier {
        case .primary: (colors.fill, colors.ink)
        case .secondary: (colors.wash, colors.text)
        case .quiet: (colors.track, colors.text)
        }
        AppButtonBody(configuration: configuration, fill: fill, ink: ink, fullWidth: fullWidth, compact: compact,
                      quiet: tier == .quiet)
    }
}

private struct AppControlsKey: EnvironmentKey { static let defaultValue = AppControlColors.standard }
public extension EnvironmentValues {
    var appControls: AppControlColors {
        get { self[AppControlsKey.self] }
        set { self[AppControlsKey.self] = newValue }
    }
}

/// THE SEGMENTED CONTROL, in place of `Picker(...).pickerStyle(.segmented)`: same call shape (a title, a selection, tagged
/// `Text`s), drawn as the shared control: a squared-off flat track, the selected segment raised in the brand fill with dark
/// ink, its corner concentric with the track's. iOS 26's own segmented control is a capsule in grey glass, and its UIKit
/// appearance hooks only half-apply (measured: a custom selected image lost its corners), so it is drawn here instead.
///
/// To VoiceOver and to UI tests it IS a segmented picker: the real `Picker` is its accessibility representation, so
/// `app.segmentedControls["id"].buttons["Title"]` keeps working.
public struct AppSegmentedPicker<Value: Hashable, Content: View>: View {
    let title: String
    @Binding var selection: Value
    let content: Content
    @Environment(\.appControls) private var colors
    @Environment(\.isEnabled) private var isEnabled

    public init(_ title: String, selection: Binding<Value>, @ViewBuilder content: () -> Content) {
        self.title = title; self._selection = selection; self.content = content()
    }

    public var body: some View {
        Group(subviews: content) { subviews in
            HStack(spacing: 0) {
                ForEach(subviews) { sub in
                    let value = sub.containerValues.tag(for: Value.self)
                    let on = value == selection
                    Button { if let value { selection = value } } label: {
                        sub
                            .font(.app(on ? .button : .rowTitle))
                            .dynamicTypeSize(...DynamicTypeSize.xxLarge)
                            .foregroundStyle(on ? colors.ink : colors.text)
                            .lineLimit(1).minimumScaleFactor(0.7)
                            .padding(.horizontal, 6)
                            .frame(maxWidth: .infinity, minHeight: AppSpace.controlHeight - 2 * AppRadius.segmentInset)
                            .background { if on { AppLitFace(cornerRadius: AppRadius.segment, fill: colors.fill) } }
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(AppRadius.segmentInset)
            .background(colors.track, in: RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous))
            .opacity(isEnabled ? 1 : 0.5)
            .animation(.snappy(duration: 0.18), value: selection)
        }
        .accessibilityRepresentation {
            Picker(title, selection: $selection) { content }.pickerStyle(.segmented)
        }
    }
}

/// THE CLOSE BUTTON ON EVERY FULL-SCREEN VIEWER (a picture, a photo, a video) in both apps. The word "Close" in the product's STRONG brand colour (`ink`:
/// PrinterPilot's blue #0A84FF, the reference app's pink, another app's green) on a small Liquid Glass capsule, 8 x 14 padding, footnote semibold, the same.
/// With no `ink` it falls back to the readable system ink (primary: dark on a light viewer, white on a dark one), so a caller that has no brand colour still
/// reads. Place it INSIDE the safe area (never `ignoresSafeArea`), so it sits below the status bar rather than on it. The capsule is the one round-ended
/// control, deliberately: it floats over a picture, as Apple's own glass controls do, and matches the reference app's viewer.
public struct AppViewerCloseButton: View {
    let title: String
    let ink: Color?
    let action: () -> Void
    public init(_ title: String = "Close", ink: Color? = nil, action: @escaping () -> Void) {
        self.title = title; self.ink = ink; self.action = action
    }
    public var body: some View {
        Button(action: action) {
            Text(title)
                .font(UIFont(name: AppTypeRole.button.fontName, size: 13) != nil
                      ? .custom(AppTypeRole.button.fontName, size: 13, relativeTo: .footnote)
                      : .footnote.weight(.semibold))
                .foregroundStyle(ink ?? Color.primary)
                .padding(.vertical, 8).padding(.horizontal, 14)
                .glassEffect(.regular, in: .capsule)
                .padding(6)                                   // a comfortable target round the small pill
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

public extension View {
    /// A card on the pale page: white, flat, the container corner, no outline and no shadow (the same as an iOS list section).
    func appCard(fill: Color, padding: CGFloat = AppSpace.cardPadding) -> some View {
        self.padding(padding)
            .background(fill, in: RoundedRectangle(cornerRadius: AppRadius.container, style: .continuous))
    }

    /// A button of this tier in the theme's colours: the one way to draw a button (`AppTierButtonStyle`).
    func appButton(_ tier: AppButtonTier, fullWidth: Bool = false, compact: Bool = false) -> some View {
        buttonStyle(AppTierButtonStyle(tier, fullWidth: fullWidth, compact: compact))
    }

    /// The primary button in a colour the caller picks. Prefer `appButton(.primary)`; a caller passing a colour here must
    /// pass a pale tier, never the vivid brand.
    func appPrimaryButton(fill: Color, ink: Color, fullWidth: Bool = true) -> some View {
        buttonStyle(AppButtonStyle(fill: fill, ink: ink, fullWidth: fullWidth))
    }

    /// The secondary button: the brand's pale tint with dark ink.
    func appSecondaryButton(tint: Color, ink: Color, fullWidth: Bool = true) -> some View {
        buttonStyle(AppButtonStyle(fill: tint, ink: ink, fullWidth: fullWidth))
    }

    /// The small inline button: the pale tint with dark ink, sized to its words.
    func appSmallButton(tint: Color, ink: Color) -> some View {
        buttonStyle(AppButtonStyle(fill: tint, ink: ink, fullWidth: false, compact: true))
    }
}
#endif
