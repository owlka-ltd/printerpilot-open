import SwiftUI

/// Pairing step pictures, drawn in SwiftUI: a printer screen with one menu row picked out,
/// a code field, a QR square, a Wi-Fi symbol. The hub's catalogue gives each step an
/// `image_key`; the contract does not list the vocabulary, so keys are matched by keyword
/// and anything unrecognised falls back to the menu picture.
struct StepIllustration: View {
    enum Kind: Equatable {
        case menu(highlight: Int)
        case toggle
        case code
        case qr
        case wifi
    }

    let key: String?
    var tint: Color = Theme.mark

    static func kind(for key: String?) -> Kind {
        let k = (key ?? "").lowercased()
        if k.contains("qr") { return .qr }
        if k.contains("code") || k.contains("key") || k.contains("password") || k.contains("serial") { return .code }
        if k.contains("toggle") || k.contains("switch") || k.contains("lan") || k.contains("developer") { return .toggle }
        if k.contains("wifi") || k.contains("wi-fi") { return .wifi }
        if k.contains("network") || k.contains("ip") { return .menu(highlight: 2) }
        if k.contains("setting") { return .menu(highlight: 1) }
        return .menu(highlight: 1)
    }

    var body: some View {
        let kind = Self.kind(for: key)
        ZStack {
            RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.chartSurface)
            // printer display bezel
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Theme.surface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(Theme.darkGrey.opacity(0.8), lineWidth: 2.2))
                .padding(.horizontal, 28).padding(.vertical, 16)
            content(kind).padding(.horizontal, 40).padding(.vertical, 26)
        }
        .aspectRatio(16.0 / 9.0, contentMode: .fit)
        .accessibilityHidden(true)
    }

    @ViewBuilder private func content(_ kind: Kind) -> some View {
        switch kind {
        case .menu(let hi):
            VStack(spacing: 6) {
                ForEach(0..<4, id: \.self) { i in row(highlight: i == hi, widthFactor: [0.55, 0.7, 0.45, 0.6][i]) }
            }
        case .toggle:
            VStack(spacing: 6) {
                row(highlight: false, widthFactor: 0.5)
                HStack(spacing: 8) {
                    bar(widthFactor: 0.55, highlight: true)
                    Capsule().fill(tint).frame(width: 30, height: 16)
                        .overlay(Circle().fill(Theme.surface).frame(width: 12, height: 12).offset(x: 7))
                }
                .padding(.vertical, 4).padding(.horizontal, 8)
                .background(RoundedRectangle(cornerRadius: 7).fill(tint.opacity(0.16)))
                .overlay(RoundedRectangle(cornerRadius: 7).stroke(tint, lineWidth: 1.6))
                row(highlight: false, widthFactor: 0.4)
            }
        case .code:
            VStack(spacing: 8) {
                bar(widthFactor: 0.4, highlight: false)
                HStack(spacing: 4) {
                    ForEach(0..<8, id: \.self) { i in
                        RoundedRectangle(cornerRadius: 3)
                            .fill(tint.opacity(0.16))
                            .overlay(RoundedRectangle(cornerRadius: 3).stroke(tint, lineWidth: 1.4))
                            .overlay(Circle().fill(Theme.darkGrey).frame(width: 4, height: 4).opacity(i < 6 ? 1 : 0))
                            .frame(height: 22)
                    }
                }
            }
        case .qr:
            QRMock(tint: tint)
        case .wifi:
            VStack(spacing: 4) {
                LineIcon(name: .wifi, size: 44, stroke: 2, color: tint)
                bar(widthFactor: 0.5, highlight: false)
            }
        }
    }

    private func bar(widthFactor: CGFloat, highlight: Bool) -> some View {
        GeometryReader { g in
            Capsule().fill((highlight ? tint : Theme.muted).opacity(highlight ? 0.9 : 0.35))
                .frame(width: g.size.width * widthFactor, height: 6)
                .frame(maxHeight: .infinity, alignment: .center)
        }
        .frame(height: 10)
    }

    private func row(highlight: Bool, widthFactor: CGFloat) -> some View {
        HStack(spacing: 6) {
            bar(widthFactor: widthFactor, highlight: highlight)
            LineIcon(name: .chevron, size: 11, stroke: 2, color: highlight ? tint : Theme.muted.opacity(0.6))
        }
        .padding(.vertical, 4).padding(.horizontal, 8)
        .background(RoundedRectangle(cornerRadius: 7).fill(highlight ? tint.opacity(0.16) : .clear))
        .overlay(RoundedRectangle(cornerRadius: 7).stroke(highlight ? tint : .clear, lineWidth: 1.6))
    }
}

/// A QR-ish square: finder corners plus a deterministic speckle. Not a real code.
private struct QRMock: View {
    let tint: Color
    var body: some View {
        GeometryReader { g in
            let side = min(g.size.width, g.size.height)
            let n = 9
            let cell = side / CGFloat(n)
            ZStack(alignment: .topLeading) {
                ForEach(0..<(n * n), id: \.self) { idx in
                    let x = idx % n, y = idx / n
                    if isFinder(x, y, n) || (x * 7 + y * 13 + x * y) % 3 == 0 {
                        RoundedRectangle(cornerRadius: 1.5).fill(isFinder(x, y, n) ? tint : Theme.darkGrey.opacity(0.85))
                            .frame(width: cell - 1.5, height: cell - 1.5)
                            .offset(x: CGFloat(x) * cell, y: CGFloat(y) * cell)
                    }
                }
            }
            .frame(width: side, height: side)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
    private func isFinder(_ x: Int, _ y: Int, _ n: Int) -> Bool {
        let corner = { (cx: Int, cy: Int) in x >= cx && x < cx + 3 && y >= cy && y < cy + 3 }
        return corner(0, 0) || corner(n - 3, 0) || corner(0, n - 3)
    }
}
