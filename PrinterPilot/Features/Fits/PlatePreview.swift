import SwiftUI

/// The plate drawn to scale: its outline, the kept-clear areas shaded, and every copy filled and numbered 1...N in the order the
/// hub listed them (front row first, left to right). The y axis is up, so the FRONT of the bed is at the bottom.
struct PlatePreview: View {
    let bed: FitsBed
    let layout: [FitsPlacement]

    var body: some View {
        if let geo = PlateGeometry(bed: bed) {
            Canvas { ctx, size in
                func path(_ pts: [[Double]]) -> Path {
                    var p = Path()
                    let ok = pts.filter { $0.count >= 2 }
                    guard let first = ok.first else { return p }
                    p.move(to: geo.point(first, drawn: size))
                    for q in ok.dropFirst() { p.addLine(to: geo.point(q, drawn: size)) }
                    p.closeSubpath()
                    return p
                }
                let outline = path(bed.polygon)
                ctx.fill(outline, with: .color(Theme.chartSurface))
                for k in bed.keptClear {
                    let p = path(k.polygon)
                    ctx.fill(p, with: .color(Theme.danger.opacity(0.28)))
                    ctx.stroke(p, with: .color(Theme.danger.opacity(0.6)), style: StrokeStyle(lineWidth: 0.8, dash: [3, 2]))
                }
                for c in layout {
                    let p = path(c.polygon)
                    ctx.fill(p, with: .color(Theme.mark.opacity(0.55)))
                    ctx.stroke(p, with: .color(Theme.mark), lineWidth: 1)
                }
                ctx.stroke(outline, with: .color(Theme.text.opacity(0.55)), lineWidth: 1.5)
                // The numbers, only where they fit inside the copy.
                for (i, label) in PlateGeometry.labels(layout).enumerated() {
                    let box = path(layout[i].polygon).boundingRect
                    let side = min(box.width, box.height)
                    let font = min(15, side * 0.5)
                    guard font >= 7 else { continue }
                    let at = geo.point(label.centre, drawn: size)
                    ctx.draw(Text("\(label.number)").font(.system(size: font, weight: .semibold)).foregroundStyle(Theme.text),
                             at: at)
                }
            }
            .aspectRatio(geo.aspect, contentMode: .fit)
            .accessibilityElement()
            .accessibilityLabel("The plate with \(layout.count) \(layout.count == 1 ? "copy" : "copies"), numbered in order from the front left.")
        }
    }
}
