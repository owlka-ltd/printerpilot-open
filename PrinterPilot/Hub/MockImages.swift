import UIKit

/// Draws deterministic stand-in camera frames for `MockHub`. Nothing here is a photo of
/// anything: it is a gradient, a bed, a stack of layers and a nozzle, so previews and
/// simulator runs look like a camera without needing a recorder.
enum MockImages {
    /// `mock://<kind>/<a>[/<b>]` -> JPEG data.
    static func jpeg(forMockURL string: String, size: CGSize = CGSize(width: 640, height: 360), phase: Double = 0) -> Data {
        let parts = string.replacingOccurrences(of: "mock://", with: "").split(separator: "/").map(String.init)
        let kind = parts.first ?? "snapshot"
        if kind == "printer" {
            let id = parts.count > 1 ? parts[1] : "printer"
            return printerPhoto(id: id)
        }
        var progress = 0.6
        var caption = ""
        var failed = false
        var tint = UIColor(hex: "#FF7FB0")
        switch kind {
        case "frame", "thumb":
            let job = parts.count > 1 ? parts[1] : "job"
            let idx = parts.count > 2 ? Int(parts[2]) ?? 0 : 0
            progress = MockHub.jobProgress(job, index: idx)
            caption = "\(job)  layer \(Int(progress * Double(MockHub.totalLayers(forJob: job))))"
            failed = MockHub.failureProgress(forJob: job).map { progress > $0 } ?? false
            tint = MockHub.tint(forJob: job)
        case "job":
            progress = 0.6
        default:
            let id = parts.count > 1 ? parts[1] : "printer"
            progress = MockHub.progress(forPrinter: id)
            caption = id
            tint = MockHub.tint(forJob: id)
        }
        let img = render(size: size, progress: progress, caption: caption, failed: failed, tint: tint,
                         phase: kind == "thumb" ? 0 : phase)
        return img.jpegData(compressionQuality: kind == "thumb" ? 0.6 : 0.8) ?? Data()
    }

    /// A stand-in for a slicer's thumbnail of a model: a lit figure on a plain plate, in the job's own colour. Distinct per
    /// `seed` so a list of them is visibly a list of different things, and PNG like a real embedded thumbnail.
    static func modelPicture(seed: Int, size: CGSize = CGSize(width: 160, height: 160)) -> Data {
        let tint = [UIColor(hex: "#E8743B"), UIColor(hex: "#3B82E8"), UIColor(hex: "#34A853"), UIColor(hex: "#B14FE0"),
                    UIColor(hex: "#E8B93B")][abs(seed) % 5]
        let img = UIGraphicsImageRenderer(size: size).image { ctx in
            let g = ctx.cgContext
            UIColor(hex: "#EEF0F4").setFill(); g.fill(CGRect(origin: .zero, size: size))
            g.setFillColor(UIColor(white: 0, alpha: 0.10).cgColor)
            g.fillEllipse(in: CGRect(x: size.width * 0.14, y: size.height * 0.74, width: size.width * 0.72, height: size.height * 0.14))
            g.setFillColor(tint.cgColor)
            switch abs(seed) % 3 {
            case 0:   // a tower
                UIBezierPath(roundedRect: CGRect(x: size.width * 0.34, y: size.height * 0.16, width: size.width * 0.32, height: size.height * 0.64), cornerRadius: 10).fill()
            case 1:   // a figure
                g.fillEllipse(in: CGRect(x: size.width * 0.36, y: size.height * 0.14, width: size.width * 0.28, height: size.width * 0.28))
                UIBezierPath(roundedRect: CGRect(x: size.width * 0.28, y: size.height * 0.40, width: size.width * 0.44, height: size.height * 0.40), cornerRadius: 14).fill()
            default:  // a dish
                g.fillEllipse(in: CGRect(x: size.width * 0.12, y: size.height * 0.46, width: size.width * 0.76, height: size.height * 0.34))
                g.setFillColor(UIColor(white: 1, alpha: 0.35).cgColor)
                g.fillEllipse(in: CGRect(x: size.width * 0.24, y: size.height * 0.52, width: size.width * 0.52, height: size.height * 0.18))
            }
        }
        return img.pngData() ?? Data()
    }

    /// A stand-in for the product photo a real hub would supply: a studio backdrop and a boxy
    /// enclosed printer. Square, soft, light; deliberately not line art, so the card shows the
    /// image path rather than the fallback.
    static func printerPhoto(id: String, size: CGSize = CGSize(width: 480, height: 360)) -> Data {
        let tint = MockHub.tint(forJob: id)
        let img = UIGraphicsImageRenderer(size: size).image { ctx in
            let g = ctx.cgContext
            let colors = [UIColor(hex: "#F4F4F6").cgColor, UIColor(hex: "#D9DADF").cgColor] as CFArray
            let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0, 1])!
            g.drawLinearGradient(grad, start: .zero, end: CGPoint(x: 0, y: size.height), options: [])
            let w = size.width * 0.62, h = size.height * 0.66
            let box = CGRect(x: (size.width - w) / 2, y: size.height * 0.14, width: w, height: h)
            g.setFillColor(UIColor(white: 0, alpha: 0.12).cgColor)
            g.fillEllipse(in: CGRect(x: box.minX - 8, y: box.maxY - 6, width: w + 16, height: 22))
            g.setFillColor(UIColor(hex: "#2B2C33").cgColor)
            UIBezierPath(roundedRect: box, cornerRadius: 14).fill()
            let glass = box.insetBy(dx: 16, dy: 16)
            g.setFillColor(UIColor(hex: "#8FA3B3").withAlphaComponent(0.35).cgColor)
            UIBezierPath(roundedRect: glass, cornerRadius: 8).fill()
            g.setFillColor(tint.cgColor)
            g.fill(CGRect(x: glass.minX + 10, y: glass.maxY - 26, width: glass.width - 20, height: 8))
            g.setFillColor(UIColor(hex: "#C4C4CC").cgColor)
            g.fill(CGRect(x: glass.midX - 12, y: glass.minY + 18, width: 24, height: 26))
        }
        return img.jpegData(compressionQuality: 0.85) ?? Data()
    }

    static func render(size: CGSize, progress: Double, caption: String, failed: Bool, tint: UIColor, phase: Double) -> UIImage {
        let renderer = UIGraphicsImageRenderer(size: size)
        return renderer.image { ctx in
            let g = ctx.cgContext
            let rect = CGRect(origin: .zero, size: size)
            let colors = [UIColor(hex: "#2A2A33").cgColor, UIColor(hex: "#14141A").cgColor] as CFArray
            let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0, 1])!
            g.drawLinearGradient(grad, start: .zero, end: CGPoint(x: 0, y: size.height), options: [])

            // frame rails
            g.setStrokeColor(UIColor(white: 1, alpha: 0.06).cgColor)
            g.setLineWidth(size.width * 0.012)
            g.stroke(rect.insetBy(dx: size.width * 0.08, dy: size.height * 0.06))

            // bed
            let bedW = size.width * 0.62
            let bedH = size.height * 0.11
            let bedX = (size.width - bedW) / 2
            let bedY = size.height * 0.80
            g.setFillColor(UIColor(hex: "#3A3A44").cgColor)
            g.fill(CGRect(x: bedX, y: bedY, width: bedW, height: bedH))
            g.setFillColor(UIColor(hex: "#4B4B57").cgColor)
            g.fill(CGRect(x: bedX, y: bedY, width: bedW, height: bedH * 0.25))

            // the print: a tapered stack of layers
            let maxH = size.height * 0.52
            let h = maxH * progress
            let baseW = bedW * 0.34
            let layers = max(1, Int(h / 3))
            for i in 0..<layers {
                let t = Double(i) / Double(max(1, layers))
                let w = baseW * (1 - 0.28 * t)
                let y = bedY - 3 * CGFloat(i + 1)
                g.setFillColor(tint.withAlphaComponent(0.55 + 0.4 * CGFloat(t)).cgColor)
                g.fill(CGRect(x: size.width / 2 - w / 2, y: y, width: w, height: 2.4))
            }

            if failed {
                // strands of spaghetti
                g.setStrokeColor(tint.withAlphaComponent(0.8).cgColor)
                g.setLineWidth(2)
                for i in 0..<14 {
                    let a = CGFloat(i) * 0.45
                    g.move(to: CGPoint(x: size.width / 2 + CGFloat(i - 7) * 6, y: bedY - h))
                    g.addCurve(to: CGPoint(x: size.width / 2 + CGFloat(i - 7) * 24 + 30 * sin(a), y: bedY - 2),
                               control1: CGPoint(x: size.width / 2 + CGFloat(i - 7) * 30, y: bedY - h * 0.9),
                               control2: CGPoint(x: size.width / 2 - CGFloat(i - 7) * 18, y: bedY - h * 0.2))
                    g.strokePath()
                }
            }

            // nozzle, drifts with phase
            let nx = size.width / 2 + CGFloat(sin(phase * 2.1)) * baseW * 0.4
            let ny = bedY - h - 12
            g.setFillColor(UIColor(hex: "#C4C4CC").cgColor)
            g.fill(CGRect(x: nx - 9, y: ny - 24, width: 18, height: 18))
            g.move(to: CGPoint(x: nx - 6, y: ny - 6)); g.addLine(to: CGPoint(x: nx + 6, y: ny - 6))
            g.addLine(to: CGPoint(x: nx, y: ny + 6)); g.closePath()
            g.setFillColor(UIColor(hex: "#E8913D").cgColor); g.fillPath()

            if !caption.isEmpty, size.width > 300 {
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: UIFont.monospacedSystemFont(ofSize: 13, weight: .medium),
                    .foregroundColor: UIColor(white: 1, alpha: 0.75),
                ]
                (caption as NSString).draw(at: CGPoint(x: 14, y: 12), withAttributes: attrs)
            }
        }
    }
}
