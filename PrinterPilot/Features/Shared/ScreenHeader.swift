import SwiftUI

/// Round glass icon button for places that are not a toolbar (full-screen camera, pairing).
struct RoundIconButton: View {
    let icon: IconName
    let label: String
    var tint: Color = Theme.text
    let action: () -> Void

    var body: some View {
        GlassIconButton(icon: icon, label: label, tint: tint, action: action)
    }
}

/// A round icon button drawn and handled by the SYSTEM's glass button style, so the button alone owns the touch.
///
/// WHY NOT `.glassEffect(.interactive())` ON A PLAIN BUTTON'S LABEL. His screen recording of the full-screen camera shows the X
/// swelling under his finger six or seven times over three seconds while the screen stayed open, with the app drawing every frame
/// the whole time: the glass answered each touch and the button's action did not. Interactive glass handles touches itself, and on
/// a Button's label it competes with the Button's own gesture. That is the LIKELY cause, not a proven one -- it never reproduced in
/// the iOS 26.3 simulator, and his phone runs 26.6. Apple's supported pattern is the glass button style, where one control does
/// both, so every round icon button in the app is this one. `NoInteractiveGlassOnButtonsTests` fails if interactive glass comes
/// back anywhere in the app.
///
/// `diameter` is the drawn circle, 44 pt or more (the minimum touch target). THE LABEL FILLS WHATEVER THE STYLE LEAVES IT, so
/// the circle is the diameter whatever padding the system adds. The label used to be the diameter less 24, iOS 26's padding;
/// iOS 27 adds 14, and every one of these shrank to 34 or 36 pt. `GlassIconButtonSizeTests` measures the drawn button.
struct GlassIconButton: View {
    let icon: IconName
    let label: String
    var tint: Color = Theme.text
    var iconSize: CGFloat = 20
    var stroke: CGFloat = 1.9
    var diameter: CGFloat = 46
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            LineIcon(name: icon, size: iconSize, stroke: stroke, color: tint)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .buttonStyle(.glass)
        .buttonBorderShape(.circle)
        .controlSize(.regular)
        .uiProbe("glassButton-\(label)")      // the button itself, inside the frame, so a test sees what is drawn
        .frame(width: diameter, height: diameter)
        .accessibilityLabel(label)
    }
}

/// Toolbar image for an icon (template, so the bar tints it).
extension IconName {
    @MainActor var toolbarImage: Image { Image(uiImage: templateImage(size: 22, stroke: 1.9)) }
}

/// Plain-English empty/error state card.
struct MessageCard: View {
    let icon: IconName
    let title: String
    let message: String
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil
    var actionIdentifier: String? = nil

    var body: some View {
        Card {
            VStack(spacing: 12) {
                LineIcon(name: icon, size: 32, stroke: 1.6, color: Theme.mark)
                Text(title).font(.ppTitle).foregroundStyle(Theme.text).multilineTextAlignment(.center)
                Text(message).font(.ppBody).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                if let actionTitle, let action {
                    Button(actionTitle, action: action).ppPrimary().padding(.top, 4)
                        .accessibilityIdentifier(actionIdentifier ?? "")
                }
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
        }
    }
}

/// The one line saying what a printer is doing, under its name in any row where a printer is chosen. Reads the live
/// `HubStore`, not a copy taken when the screen opened, and draws nothing when `PrinterNow` cannot know.
struct PrinterNowLine: View {
    @EnvironmentObject private var store: HubStore
    let printerId: String

    var body: some View {
        if let l = PrinterNow.line(for: store.printer(id: printerId), lastRefreshed: store.lastRefreshed) {
            Text(l.text).font(.ppCaption).foregroundStyle(l.busy ? Theme.text : Theme.muted)
                .accessibilityIdentifier("printerNow-\(printerId)")
        }
    }
}

/// WHAT IS ACTUALLY LOADED IN THE PRINTER, at the screens where the customer commits (the slice result and the queue
/// confirmation). Handy shows it on its prepare screen; here it was visible only by going to the printer.
///
/// INFORMATION ONLY, AND DELIBERATELY NOT A BUTTON. An earlier cut of this row was headed "Colours" and opened the viewer's
/// colour picker, which only repaints a preview and changes nothing about the print. The real mapping, `ColourMapSheet`, STARTS
/// a print on a file already on a printer, so it cannot live on a screen whose promise is that nothing starts. This row
/// therefore names spools, not colours, and does nothing when tapped.
///
/// Shown only when the printer reports spools with a colour and the store has heard from the hub within
/// `PrinterNow.staleAfter`; otherwise it draws nothing rather than a stale or empty claim.
struct LoadedSpoolsRow: View {
    @EnvironmentObject private var store: HubStore
    let printerId: String?

    static func spools(printer: Printer?, lastRefreshed: Date?, now: Date = Date()) -> [Swatch] {
        guard let printer, let lastRefreshed, now.timeIntervalSince(lastRefreshed) <= PrinterNow.staleAfter else { return [] }
        return ColourChoices.loaded(from: printer.materials)
    }

    var body: some View {
        let printer = printerId.flatMap { store.printer(id: $0) }
        let spools = Self.spools(printer: printer, lastRefreshed: store.lastRefreshed)
        if let printer, !spools.isEmpty {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Loaded in \(printer.name)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(spools.map(\.name).joined(separator: ", ")).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    HStack(spacing: -4) {
                        ForEach(spools.prefix(4)) { s in
                            Circle().fill(Color(ColouredModelScene.colour(hex: s.hex) ?? .gray)).frame(width: 18, height: 18)
                                .overlay(Circle().strokeBorder(Theme.border, lineWidth: 1))
                        }
                    }
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("loadedSpoolsRow")
        }
    }
}
