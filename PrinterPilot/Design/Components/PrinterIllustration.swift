import SwiftUI

/// Our own line-art for each printer family shape. Drawn on a 120 x 90 grid with SwiftUI
/// paths: no vendor photos, nothing taken from any other project. Structure is drawn in
/// the neutral ink colour, working parts (gantry, nozzle, bed) in the brand tint.
struct PrinterIllustration: View {
    let shape: PrinterShape
    var tint: Color = Theme.mark
    var lineWidth: CGFloat = 2.2

    var body: some View {
        let d = PrinterDrawing.make(shape)
        ZStack {
            DrawingShape(path: d.fill).fill(tint.opacity(0.14))
            DrawingShape(path: d.structure)
                .stroke(Theme.darkGrey.opacity(0.85), style: StrokeStyle(lineWidth: lineWidth, lineCap: .round, lineJoin: .round))
            DrawingShape(path: d.accent)
                .stroke(tint, style: StrokeStyle(lineWidth: lineWidth * 1.1, lineCap: .round, lineJoin: .round))
        }
        .aspectRatio(120.0 / 90.0, contentMode: .fit)
        .accessibilityHidden(true)
    }
}

private struct DrawingShape: Shape {
    let path: Path
    func path(in rect: CGRect) -> Path {
        let s = min(rect.width / 120, rect.height / 90)
        let w = 120 * s, h = 90 * s
        return path
            .applying(CGAffineTransform(scaleX: s, y: s))
            .offsetBy(dx: rect.minX + (rect.width - w) / 2, dy: rect.minY + (rect.height - h) / 2)
    }
}

enum PrinterDrawing {
    struct Parts { var structure = Path(); var accent = Path(); var fill = Path() }

    private static func line(_ p: inout Path, _ a: (CGFloat, CGFloat), _ b: (CGFloat, CGFloat)) {
        p.move(to: CGPoint(x: a.0, y: a.1)); p.addLine(to: CGPoint(x: b.0, y: b.1))
    }
    private static func rrect(_ p: inout Path, _ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ r: CGFloat = 2) {
        p.addRoundedRect(in: CGRect(x: x, y: y, width: w, height: h), cornerSize: CGSize(width: r, height: r))
    }
    /// Hot-end block with a nozzle tip, centred on x.
    private static func head(_ p: inout Path, x: CGFloat, y: CGFloat, w: CGFloat = 12, h: CGFloat = 10) {
        rrect(&p, x - w / 2, y, w, h, 2)
        p.move(to: CGPoint(x: x - 3, y: y + h)); p.addLine(to: CGPoint(x: x, y: y + h + 6)); p.addLine(to: CGPoint(x: x + 3, y: y + h))
    }
    private static func bed(_ p: inout Path, x: CGFloat, y: CGFloat, w: CGFloat) {
        rrect(&p, x, y, w, 5, 1.5)
    }

    static func make(_ shape: PrinterShape) -> Parts {
        var d = Parts()
        switch shape {
        case .bedslinger:
            rrect(&d.structure, 20, 76, 80, 7, 3)                         // base
            line(&d.structure, (28, 76), (28, 14)); line(&d.structure, (92, 76), (92, 14))   // posts
            line(&d.structure, (28, 14), (92, 14))                          // top beam
            line(&d.accent, (28, 34), (92, 34))                             // x gantry
            head(&d.accent, x: 60, y: 34)
            bed(&d.accent, x: 34, y: 66, w: 52)
            rrect(&d.fill, 36, 68, 48, 6, 2)

        case .corexy_enclosed:
            rrect(&d.structure, 14, 8, 92, 76, 7)                           // cabinet
            rrect(&d.structure, 21, 15, 78, 58, 3)                          // door glass
            rrect(&d.fill, 21, 15, 78, 58, 3)
            line(&d.structure, (22, 80), (98, 80))
            line(&d.accent, (24, 26), (96, 26))                             // gantry
            head(&d.accent, x: 60, y: 26, w: 12, h: 9)
            bed(&d.accent, x: 32, y: 62, w: 56)

        case .corexy_open:
            // front frame
            rrect(&d.structure, 18, 20, 80, 62, 2)
            // back frame, offset up-right for depth
            line(&d.structure, (26, 12), (106, 12)); line(&d.structure, (106, 12), (106, 74)); line(&d.structure, (98, 82), (106, 74))
            line(&d.structure, (18, 20), (26, 12)); line(&d.structure, (98, 20), (106, 12))
            line(&d.accent, (22, 34), (94, 34))
            head(&d.accent, x: 58, y: 34, w: 12, h: 9)
            bed(&d.accent, x: 30, y: 66, w: 56)
            rrect(&d.fill, 32, 68, 52, 6, 2)

        case .idex:
            rrect(&d.structure, 14, 14, 92, 68, 3)
            line(&d.accent, (20, 30), (100, 30))
            head(&d.accent, x: 42, y: 30, w: 14, h: 10)
            head(&d.accent, x: 78, y: 30, w: 14, h: 10)
            bed(&d.accent, x: 24, y: 66, w: 72)
            rrect(&d.fill, 26, 68, 68, 6, 2)

        case .toolchanger:
            rrect(&d.structure, 14, 14, 92, 68, 3)
            // tool dock along the top
            line(&d.structure, (22, 22), (98, 22))
            for x in [30.0, 46.0, 74.0, 90.0] { rrect(&d.structure, x - 5, 22, 10, 12, 2) }
            line(&d.accent, (20, 46), (100, 46))
            head(&d.accent, x: 60, y: 46, w: 14, h: 10)
            bed(&d.accent, x: 26, y: 68, w: 68)

        case .multihead:
            rrect(&d.structure, 14, 14, 92, 68, 3)
            line(&d.accent, (20, 30), (100, 30))
            for x in [34.0, 50.0, 66.0, 82.0] { head(&d.accent, x: x, y: 30, w: 11, h: 9) }
            bed(&d.accent, x: 24, y: 68, w: 72)
            rrect(&d.fill, 26, 70, 68, 5, 2)

        case .resin:
            rrect(&d.structure, 22, 54, 76, 28, 5)                          // body
            // hood
            d.structure.move(to: CGPoint(x: 28, y: 54)); d.structure.addLine(to: CGPoint(x: 34, y: 16))
            d.structure.addLine(to: CGPoint(x: 86, y: 16)); d.structure.addLine(to: CGPoint(x: 92, y: 54))
            d.fill.move(to: CGPoint(x: 28, y: 54)); d.fill.addLine(to: CGPoint(x: 34, y: 16))
            d.fill.addLine(to: CGPoint(x: 86, y: 16)); d.fill.addLine(to: CGPoint(x: 92, y: 54)); d.fill.closeSubpath()
            line(&d.accent, (60, 22), (60, 50))                             // z rod
            rrect(&d.accent, 48, 48, 24, 4, 1.5)                            // build plate
            rrect(&d.accent, 36, 62, 48, 12, 3)                             // vat
        }
        return d
    }
}

/// Per-brand tint for illustrations. Our own colour choices, not any vendor's logo colours.
enum BrandTint {
    static func color(for brand: String) -> Color {
        // The colours live in Theme.makerColours (the one colour file).
        switch Theme.makerColours[brand.lowercased()] {
        case let hex?: return Color(hex: hex)
        default:
            // stable fallback: hash the brand into a hue
            let h = brand.unicodeScalars.reduce(0) { ($0 &* 31 &+ Int($1.value)) % 360 }
            return Color(hue: Double(h) / 360, saturation: 0.55, brightness: 0.85)
        }
    }
}
