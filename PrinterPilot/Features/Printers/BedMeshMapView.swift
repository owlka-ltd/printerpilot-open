import SwiftUI
import UIKit

/// THE FLAT MAP: the bed seen from straight above, a coloured cell per point, the way Mainsail and Fluidd draw it. The 3D
/// surface shows the SHAPE; this shows WHERE, and a tap on it says exactly how high any point is. Same colours as the
/// surface: blue below flat, red above, pale at flat.
struct BedMeshMap: View {
    let display: BedMeshDisplay
    let showPoints: Bool
    /// The surface is the probe points themselves (each cell is one measurement), so the cells are drawn as sharp squares.
    let measuredSurface: Bool
    @Binding var picked: BedPoint?

    var body: some View {
        let mesh = display.mesh
        let w = max(mesh.maxX - mesh.minX, 1), d = max(mesh.maxY - mesh.minY, 1)
        VStack(spacing: 4) {
            Text("Back of the bed").font(.ppCaption).foregroundStyle(Theme.muted)
            GeometryReader { g in
                let size = Self.fitted(in: g.size, aspect: w / d)
                ZStack(alignment: .topLeading) {
                    if let image = BedMeshMapImage.image(for: mesh) {
                        Image(uiImage: image)
                            .resizable()
                            .interpolation(measuredSurface ? .none : .medium)
                            .frame(width: size.width, height: size.height)
                            .accessibilityIdentifier("bedMeshMapImage")
                    }
                    Canvas { ctx, s in
                        if showPoints, !display.points.isEmpty {
                            // Sized to the spacing between measured points, so 1,147 of them on a phone-sized map mark where the
                            // probe touched without hiding the colours (fixed 5 pt dots covered the whole map on the SV08 Max).
                            let dia = BedMeshMap.dotDiameter(mapSize: s, count: display.points.count)
                            for p in display.points {
                                let n = BedMeshMapGeometry.position(of: mesh, x: p.x, y: p.y)
                                let r = CGRect(x: n.x * s.width - dia / 2, y: n.y * s.height - dia / 2, width: dia, height: dia)
                                if dia >= 4 { ctx.fill(Path(ellipseIn: r.insetBy(dx: -1, dy: -1)), with: .color(.white)) }
                                ctx.fill(Path(ellipseIn: r), with: .color(Color(white: 0.15)))
                            }
                        }
                        if let picked {
                            let n = BedMeshMapGeometry.position(of: mesh, x: picked.x, y: picked.y)
                            let r = CGRect(x: n.x * s.width - 9, y: n.y * s.height - 9, width: 18, height: 18)
                            ctx.stroke(Path(ellipseIn: r.insetBy(dx: -1.5, dy: -1.5)), with: .color(.white), lineWidth: 3)
                            ctx.stroke(Path(ellipseIn: r), with: .color(.black), lineWidth: 2)
                        }
                    }
                    .frame(width: size.width, height: size.height)
                    .allowsHitTesting(false)
                }
                .frame(width: size.width, height: size.height)
                .clipShape(RoundedRectangle(cornerRadius: 6))
                .contentShape(Rectangle())
                .onTapGesture(coordinateSpace: .local) { loc in
                    guard size.width > 0, size.height > 0,
                          let hit = BedMeshMapGeometry.pick(mesh, nx: loc.x / size.width, ny: loc.y / size.height) else { return }
                    picked = hit.point
                }
                .position(x: g.size.width / 2, y: g.size.height / 2)
            }
            .accessibilityElement()
            .accessibilityLabel("A flat map of the bed seen from above, back of the bed at the top. Blue is low, red is high, pale is flat. Tap a point for its height.")
            .accessibilityIdentifier("bedMeshMap")
            HStack {
                Text(String(format: "X %.0f mm", mesh.minX))
                Spacer()
                Text("Front of the bed")
                Spacer()
                Text(String(format: "X %.0f mm", mesh.maxX))
            }
            .font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    /// A measured point's dot: about a quarter of the spacing between points, never under 1.5 pt or over 5 pt.
    static func dotDiameter(mapSize: CGSize, count: Int) -> CGFloat {
        guard count > 0, mapSize.width > 0, mapSize.height > 0 else { return 0 }
        let spacing = (mapSize.width * mapSize.height / CGFloat(count)).squareRoot()
        return min(max(spacing * 0.28, 1.5), 5)
    }

    /// The largest rectangle of the bed's proportions that fits.
    static func fitted(in box: CGSize, aspect: Double) -> CGSize {
        guard box.width > 0, box.height > 0, aspect > 0 else { return .zero }
        let byWidth = CGSize(width: box.width, height: box.width / aspect)
        return byWidth.height <= box.height ? byWidth : CGSize(width: box.height * aspect, height: box.height)
    }
}

/// The map's picture: one pixel per grid point, back row at the top. Drawn once per distinct surface.
enum BedMeshMapImage {
    private static let cache: NSCache<NSString, UIImage> = { let c = NSCache<NSString, UIImage>(); c.countLimit = 12; return c }()

    static func image(for mesh: BedMesh) -> UIImage? {
        let key = BedMeshPreviewLogic.cacheKey(mesh) as NSString
        if let hit = cache.object(forKey: key) { return hit }
        guard let cg = render(mesh) else { return nil }
        let image = UIImage(cgImage: cg)
        cache.setObject(image, forKey: key)
        return image
    }

    static func render(_ mesh: BedMesh) -> CGImage? {
        guard mesh.isUsable, let stats = BedMeshStats.of(mesh) else { return nil }
        let w = mesh.cols, h = mesh.rows
        var data = [UInt8](repeating: 255, count: w * h * 4)
        for r in 0..<h {
            let top = h - 1 - r                        // back of the bed (highest Y, last row) at the top
            for c in 0..<w {
                let k = BedMeshScene.rgb(for: mesh.heights[r][c], lowest: stats.lowest, highest: stats.highest)
                let i = (top * w + c) * 4
                data[i] = UInt8(max(0, min(255, (k.r * 255).rounded())))
                data[i + 1] = UInt8(max(0, min(255, (k.g * 255).rounded())))
                data[i + 2] = UInt8(max(0, min(255, (k.b * 255).rounded())))
                data[i + 3] = 255
            }
        }
        return data.withUnsafeMutableBytes { buf -> CGImage? in
            guard let ctx = CGContext(data: buf.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                      space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
            return ctx.makeImage()
        }
    }
}

/// A colour bar with the millimetres written along it: five numbers from the lowest point to the highest.
struct BedMeshScaleBar: View {
    let stats: BedMeshStats
    var difference = false

    var body: some View {
        let lo = stats.lowest, hi = stats.highest
        VStack(alignment: .leading, spacing: 4) {
            LinearGradient(colors: (0...12).map { i in
                Color(BedMeshScene.colour(for: lo + (hi - lo) * Double(i) / 12, lowest: lo, highest: hi))
            }, startPoint: .leading, endPoint: .trailing)
            .frame(height: 12)
            .clipShape(RoundedRectangle(cornerRadius: 3))
            HStack(spacing: 0) {
                ForEach(0..<5, id: \.self) { i in
                    Text(String(format: "%+.3f", lo + (hi - lo) * Double(i) / 4))
                        .frame(maxWidth: .infinity, alignment: i == 0 ? .leading : (i == 4 ? .trailing : .center))
                }
            }
            .font(.ppCaption.monospacedDigit()).foregroundStyle(Theme.muted)
            Text(difference ? "Millimetres of change. Blue is lower now, red is higher now, pale is unchanged."
                            : "Millimetres from flat. Blue is below flat, red is above, pale is flat.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(String(format: "Colour scale from %+.3f millimetres in blue to %+.3f millimetres in red.", lo, hi))
        .accessibilityIdentifier("bedMeshScaleBar")
    }
}

/// The five numbers and the sentence about them.
struct BedMeshStatsCard: View {
    let display: BedMeshDisplay

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                Text(display.verdict).font(.ppHeadline).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("bedMeshVerdict")
                LazyVGrid(columns: [GridItem(.flexible(), alignment: .leading), GridItem(.flexible(), alignment: .leading)], spacing: 6) {
                    ForEach(display.statRows, id: \.label) { row in
                        VStack(alignment: .leading, spacing: 1) {
                            Text(row.label).font(.ppCaption).foregroundStyle(Theme.muted)
                            Text(row.value).font(.ppBodyMedium.monospacedDigit()).foregroundStyle(Theme.text)
                        }
                    }
                }
                .accessibilityIdentifier("bedMeshStats")
                Text("Over \(display.stats.count) points (\(display.mesh.cols) × \(display.mesh.rows)).")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                ForEach(display.notes, id: \.self) { n in
                    Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
