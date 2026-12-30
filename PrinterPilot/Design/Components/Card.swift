import ClaudeTabUI
import SwiftUI

/// Big rounded surface, the shared container (ClaudeTabUI `AppRadius.container`). FLAT since the design-system pass (the
/// shared design rules): white on the pale page, no outline and no shadow, so a card is the same object in both apps.
struct Card<Content: View>: View {
    var padding: CGFloat = Theme.pad
    var radius: CGFloat = Theme.cardRadius
    var fill: Color = Theme.surface
    @ViewBuilder var content: () -> Content

    var body: some View {
        content()
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .fill(fill)
            )
    }
}

/// Section label above a group of cards: the shared HEADER role (another app's day headers), dark ink in sentence case. It
/// was 10 pt grey capitals, the quietest words on the screen, so a card's own text out-shouted the heading it sat under.
struct SectionLabel: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text)
            .font(.app(.header))
            .foregroundStyle(Theme.text)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 8)
            .accessibilityAddTraits(.isHeader)
    }
}

/// Circular progress ring with a centred label.
struct ProgressRing<Label: View>: View {
    let progress: Double
    var lineWidth: CGFloat = 7
    var tint: Color = Theme.mark
    @ViewBuilder var label: () -> Label

    var body: some View {
        ZStack {
            Circle().stroke(Theme.border, lineWidth: lineWidth)
            Circle()
                .trim(from: 0, to: CGFloat(min(max(progress, 0), 1)))
                .stroke(tint, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                .rotationEffect(.degrees(-90))
            label()
        }
    }
}

extension View {
    /// Page colour BEHIND scrolling content on the main tabs. Bars and sheets are left alone so iOS 26 Liquid
    /// Glass shows through them; never paint over a bar or a sheet. The frame claims the whole screen FIRST.
    /// `.background` is only as big as the view it sits behind, and while a screen loads that view is a spinner a
    /// few points wide, so the page colour used to paint a pale-green band down the middle with bare white either
    /// side (the green stripe). Pinned by `ScreenBackgroundTests` and `LoadingScreenUITests`.
    func ppScreen() -> some View {
        self.frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Theme.bg.ignoresSafeArea())
    }

    /// Main call to action: the shared button on the CHIP tier, the pale blue with dark ink. Never the vivid blue behind words.
    /// `tint`, when given, must be a pale colour that carries dark ink. The colours are passed, not read from `.appTheme`, so a
    /// view drawn on its own (a unit test, a preview) is still blue.
    func ppPrimary(tint: Color? = nil) -> some View {
        self.appPrimaryButton(fill: tint ?? Theme.chip, ink: Theme.onMark)
            .frame(maxWidth: .infinity)
    }

    /// A destructive call to action (remove a printer, delete the account): the same shape in a deep red with white words.
    /// Not `Theme.danger` with ink: dark ink on #E04848 is 4.3:1 and white 4.0:1, both under AA; white on #C62828 is 5.6:1.
    func ppDanger() -> some View {
        self.appPrimaryButton(fill: Theme.dangerStrong, ink: .white)
            .frame(maxWidth: .infinity)
    }

    /// Secondary action: the same shape, size and words on the palest tier (the tint wash), or the pale tint of `tint`.
    func ppSecondary(tint: Color? = nil) -> some View {
        self.appSecondaryButton(tint: tint.map { $0.opacity(0.18) } ?? Theme.tintMark, ink: Theme.text)
            .frame(maxWidth: .infinity)
    }

    /// A small inline button in a card ("Add to queue", "3D view"): pale blue, dark ink, squared-off, sized to its words.
    func ppSmall(tint: Color? = nil) -> some View {
        self.appSmallButton(tint: tint.map { $0.opacity(0.18) } ?? Theme.tintMark, ink: Theme.text)
    }

    /// A control inside a card (jog, presets, Use, Re-print): the shared squared-off raised face. Off = the pale blue with
    /// dark ink; `selected` = the chip tier (never the vivid blue); `fill` = a specific colour (dark ink on it).
    func ppControl(selected: Bool = false, fill: Color? = nil) -> some View {
        // Compact (32 pt, the size the glass buttons it replaced drew at), so a printer page full of controls is not
        // pushed longer than it was.
        self.buttonStyle(AppButtonStyle(fill: fill ?? (selected ? Theme.chip : Theme.tintMark),
                                        ink: (selected || fill != nil) ? Theme.onMark : Theme.text, fullWidth: false, compact: true))
    }

    /// A small button FLOATING over a 3D model or a camera picture: Apple's glass (the one place our own controls use it),
    /// in the shared squared-off shape.
    func ppFloating() -> some View {
        self.font(.ppCaptionSemi).buttonStyle(.glass).buttonBorderShape(.roundedRectangle(radius: AppRadius.control)).tint(Theme.mark)
    }
}

/// A row that is a plain `HStack` at the default text size (and smaller), and at larger sizes
/// falls back to a `VStack` when its contents do not fit side by side. Below `.xLarge` it is
/// exactly an `HStack`, so the default layout cannot change.
struct BigTextStack<Content: View>: View {
    var alignment: VerticalAlignment = .center
    var hSpacing: CGFloat = 8
    var vSpacing: CGFloat = 8
    @ViewBuilder var content: () -> Content
    @Environment(\.dynamicTypeSize) private var size

    var body: some View {
        if size <= .large {
            HStack(alignment: alignment, spacing: hSpacing, content: content)
        } else {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: alignment, spacing: hSpacing, content: content)
                VStack(alignment: .leading, spacing: vSpacing, content: content)
            }
        }
    }
}
