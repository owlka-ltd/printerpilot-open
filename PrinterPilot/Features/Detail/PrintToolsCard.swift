import SwiftUI

/// Every PrintTool of a tool-changing Bambu (the H3C, HUB-API-EXTENSIONS §8), read-only, on the printer's page. Shown only
/// when the hub sends `tools[]`, which it does for no other printer.
///
/// THREE TO A ROW, so nine tools fit a phone's width (an iPhone SE included) without shrinking anything to unreadable:
/// a single row of nine would be 30 points a tool. A temperature the printer did not report reads "—", never 0°.
struct PrintToolsCard: View {
    let printer: Printer
    static let columns = 3

    var body: some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                SectionLabel("PrintTools").accessibilityAddTraits(.isHeader)
                VStack(spacing: 8) {
                    ForEach(Array(GridRows.chunk(printer.tools, Self.columns).enumerated()), id: \.offset) { _, row in
                        HStack(alignment: .top, spacing: 8) {
                            ForEach(row) { tool in cell(tool) }
                            // A short last row keeps its cells the width of the others.
                            ForEach(0..<(Self.columns - row.count), id: \.self) { _ in Color.clear.frame(maxWidth: .infinity) }
                        }
                    }
                }
            }
        }
        .accessibilityIdentifier("printToolsCard")
        .uiProbe("printToolsCard")
    }

    private func cell(_ t: Printer.PrintTool) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 5) {
                swatch(t.colourHex)
                Text(t.title).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    .lineLimit(1).minimumScaleFactor(0.75)
            }
            if t.reported == false {
                Text("No reading yet").font(.ppMicro).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                if let m = t.mounted {
                    Text(m ? "In the head" : "Docked").font(.ppMicro)
                        .foregroundStyle(m ? Theme.markStrong : Theme.muted)
                }
                Text(Self.temperature(t)).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                    .lineLimit(1).minimumScaleFactor(0.75)
                if let n = Self.nozzle(t) {
                    Text(n).font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            if let p = Self.purpose(t) {
                Text(p).font(.ppMicro).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Theme.chartSurface))
        .accessibilityElement(children: .combine)
        .uiProbe("printTool-\(t.index)")
    }

    /// "212° / 220°", "212°" with no target, "—" when the printer did not say. Never "0°" for a missing reading.
    static func temperature(_ t: Printer.PrintTool) -> String {
        guard let c = t.current else { return "—" }
        if let target = t.target, target > 0 { return "\(Format.temp(c)) / \(Format.temp(target))" }
        return Format.temp(c)
    }

    /// "0.4 mm hardened steel", from what the printer reports. nil when it reports neither.
    static func nozzle(_ t: Printer.PrintTool) -> String? {
        let size = t.nozzleMm.map { "\(Self.mm($0)) mm" }
        let kind = t.nozzleType.map { $0.replacingOccurrences(of: "_", with: " ") }
        let parts = [size, kind].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: " ")
    }

    /// "TPU 2.85 mm" for the purpose tool.
    static func purpose(_ t: Printer.PrintTool) -> String? {
        guard let p = t.purpose, !p.isEmpty else { return nil }
        return [p, t.filamentMm.map { "\(Self.mm($0)) mm" }].compactMap { $0 }.joined(separator: " ")
    }

    private static func mm(_ v: Double) -> String {
        var s = String(format: "%.2f", v)
        while s.hasSuffix("0") { s.removeLast() }
        if s.hasSuffix(".") { s.removeLast() }
        return s
    }

    /// The filament's colour; a dashed outline when the printer did not say, so a gap never passes for a colour.
    private func swatch(_ hex: String?) -> some View {
        Group {
            if let hex {
                Circle().fill(Color(hex: hex)).overlay(Circle().stroke(Theme.border, lineWidth: 1))
            } else {
                Circle().strokeBorder(Theme.muted, style: StrokeStyle(lineWidth: 1.2, dash: [2.5, 2.5]))
            }
        }
        .frame(width: 14, height: 14)
        .accessibilityHidden(true)
    }
}

/// Fixed-width rows for a small grid that must lay out every cell (no lazy container: a hosted layout test, and the
/// screen, need all of them built).
enum GridRows {
    static func chunk<T>(_ items: [T], _ size: Int) -> [[T]] {
        guard size > 0 else { return [items] }
        return stride(from: 0, to: items.count, by: size).map { Array(items[$0..<min($0 + size, items.count)]) }
    }
}
