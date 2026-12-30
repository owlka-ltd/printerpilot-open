import SwiftUI

/// 24-grid line icons. Paths marked "brand" are copied from owlka-brand `ICON_PATHS`;
/// the rest are drawn to the same grid and stroke so they sit with them.
enum IconName: String, CaseIterable {
    // tab bar
    case floor, camera, workbench, history, chat
    // general
    case plus, chevron, chevronDown, back, check, x, bell, settings, search, bolt, plug, shield
    case globe, spark, clock, terminal
    // printer
    case queue, printer, play, pause, stop, flag, layers, bulb, wifi, eye, trash, thermometer, fan, lock, alert, moon

    enum Element {
        case path(String)
        case circle(CGFloat, CGFloat, CGFloat)
        case rect(CGFloat, CGFloat, CGFloat, CGFloat, CGFloat)
        case dot(CGFloat, CGFloat, CGFloat)   // filled
    }

    var elements: [Element] {
        switch self {
        case .floor:
            return [.rect(3, 3, 7.5, 9, 2), .rect(13.5, 3, 7.5, 5.5, 2), .rect(3, 15, 7.5, 6, 2), .rect(13.5, 11, 7.5, 10, 2)]
        case .camera:
            return [.path("M4 8a2 2 0 012-2h1.5l1.2-2h6.6l1.2 2H18a2 2 0 012 2v8a2 2 0 01-2 2H6a2 2 0 01-2-2V8z"), .circle(12, 13, 3.5)]
        case .workbench:
            return [.path("M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z"), .path("M4 7.5l8 4.5 8-4.5M12 12v9")]
        case .history, .clock:
            return [.circle(12, 12, 9), .path("M12 7v5l3 2")]
        case .chat:
            return [.path("M4 6a3 3 0 013-3h10a3 3 0 013 3v8a3 3 0 01-3 3H10l-4 4v-4H7a3 3 0 01-3-3V6z")]
        case .queue: return [.path("M4 6h16M4 12h16M4 18h9"), .circle(19, 18, 1.6)]
        case .plus: return [.path("M12 5v14M5 12h14")]
        case .chevron: return [.path("M9 6l6 6-6 6")]
        case .chevronDown: return [.path("M6 9l6 6 6-6")]
        case .back: return [.path("M15 6l-6 6 6 6")]
        case .check: return [.path("M5 12l5 5 9-11")]
        case .x: return [.path("M6 6l12 12M18 6L6 18")]
        case .bell: return [.path("M6 16V11a6 6 0 0112 0v5l2 2H4l2-2zM10 21h4")]
        case .settings: return [.circle(12, 12, 3), .path("M19.4 15a1.65 1.65 0 0 0 0.33 1.82l0.06 0.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-0.06-0.06a1.65 1.65 0 0 0-1.82-0.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-0.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82 0.33l-0.06 0.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l0.06-0.06a1.65 1.65 0 0 0 0.33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h0.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-0.33-1.82l-0.06-0.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l0.06 0.06a1.65 1.65 0 0 0 1.82 0.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v0.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-0.33l0.06-0.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-0.06 0.06a1.65 1.65 0 0 0-0.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-0.09a1.65 1.65 0 0 0-1.51 1z")]
        case .search: return [.circle(11, 11, 6), .path("M16 16l4 4")]
        case .bolt: return [.path("M13 3L4 14h7l-1 7 9-11h-7l1-7z")]
        case .plug: return [.path("M9 3v6M15 3v6M7 9h10v4a5 5 0 01-10 0V9zM12 18v3")]
        case .shield: return [.path("M12 3l8 3v6c0 5-4 8-8 9-4-1-8-4-8-9V6l8-3z")]
        case .globe: return [.circle(12, 12, 9), .path("M3 12h18M12 3a14 14 0 010 18M12 3a14 14 0 000 18")]
        case .spark: return [.path("M12 3l1.8 4.6L18 9l-4.2 1.4L12 15l-1.8-4.6L6 9l4.2-1.4L12 3z"), .path("M19 14l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2z")]
        case .terminal: return [.path("M3 5h18v14H3z"), .path("M7 10l3 2-3 2M13 14h4")]
        case .printer:
            return [.path("M7 9V4h10v5"), .path("M7 17H5a1 1 0 01-1-1v-6a1 1 0 011-1h14a1 1 0 011 1v6a1 1 0 01-1 1h-2"), .rect(7, 14, 10, 6.5, 1)]
        case .play: return [.path("M8 5l11 7-11 7V5z")]
        case .pause: return [.path("M8 5v14M16 5v14")]
        case .stop: return [.rect(6, 6, 12, 12, 2)]
        case .flag: return [.path("M6 21V4M6 5h11l-2 4 2 4H6")]
        case .layers: return [.path("M12 3l9 5-9 5-9-5 9-5z"), .path("M3 13l9 5 9-5")]
        case .bulb: return [.path("M9 18h6M10 21h4"), .path("M12 3a6 6 0 00-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0012 3z")]
        case .wifi: return [.path("M3 9a14 14 0 0118 0M6 12.5a9.5 9.5 0 0112 0M9 16a5 5 0 016 0"), .dot(12, 19.5, 1.1)]
        case .eye: return [.path("M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12z"), .circle(12, 12, 3)]
        case .trash: return [.path("M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13M10 11v6M14 11v6")]
        case .thermometer: return [.path("M10 14.5V5a2 2 0 014 0v9.5a4 4 0 11-4 0z"), .path("M12 9v7")]
        case .fan: return [.circle(12, 12, 1.6), .path("M12 10.4C12 6 14 3.5 16.5 4.5S17 9 13.4 11M13.6 12C18 12 20.5 14 19.5 16.5S15 17 13 13.4M12 13.6C12 18 10 20.5 7.5 19.5S7 15 10.6 13M10.4 12C6 12 3.5 10 4.5 7.5S9 7 11 10.6")]
        case .alert: return [.path("M12 4l9 16H3L12 4zM12 10v4"), .dot(12, 17, 1)]
        case .moon: return [.path("M20 14.5A8 8 0 019.5 4a8 8 0 1010.5 10.5z")]
        case .lock: return [.rect(5, 11, 14, 10, 2), .path("M8 11V8a4 4 0 018 0v3")]
        }
    }
}

/// Stroked outline of an icon in a rect (the 24-grid is scaled to fit).
struct IconShape: Shape {
    let icon: IconName

    func path(in rect: CGRect) -> Path {
        var p = Path()
        for e in icon.elements {
            switch e {
            case .path(let d): p.addPath(SVGPath.path(d))
            case .circle(let cx, let cy, let r): p.addEllipse(in: CGRect(x: cx - r, y: cy - r, width: 2 * r, height: 2 * r))
            case .rect(let x, let y, let w, let h, let rx): p.addRoundedRect(in: CGRect(x: x, y: y, width: w, height: h), cornerSize: CGSize(width: rx, height: rx))
            case .dot: break
            }
        }
        let s = min(rect.width, rect.height) / 24
        return p.applying(CGAffineTransform(scaleX: s, y: s)).offsetBy(dx: rect.minX, dy: rect.minY)
    }

    var dots: [(CGFloat, CGFloat, CGFloat)] {
        icon.elements.compactMap { if case .dot(let x, let y, let r) = $0 { return (x, y, r) } else { return nil } }
    }
}

struct LineIcon: View {
    let name: IconName
    var size: CGFloat = 24
    var stroke: CGFloat = 1.7
    var color: Color = Theme.text

    var body: some View {
        let shape = IconShape(icon: name)
        ZStack {
            shape.stroke(color, style: StrokeStyle(lineWidth: stroke * size / 24, lineCap: .round, lineJoin: .round))
            ForEach(Array(shape.dots.enumerated()), id: \.offset) { _, d in
                Circle().fill(color)
                    .frame(width: 2 * d.2 * size / 24, height: 2 * d.2 * size / 24)
                    .position(x: d.0 * size / 24, y: d.1 * size / 24)
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

extension IconName {
    /// Template UIImage for places that need an image (the tab bar).
    ///
    /// CACHED (review A3). The tab bar asks for its four icons every time the root view redraws, and rendering one is a
    /// full `ImageRenderer` pass on the main thread. The picture depends only on the icon, the size, the stroke and the
    /// screen scale, so each combination is drawn once and the same `UIImage` is handed back after.
    @MainActor
    func templateImage(size: CGFloat = 25, stroke: CGFloat = 1.7) -> UIImage {
        let scale = UIScreen.main.scale
        let key = TemplateIconCache.Key(icon: String(describing: self), size: size, stroke: stroke, scale: scale)
        if let hit = TemplateIconCache.images[key] { return hit }
        TemplateIconCache.renders += 1
        let renderer = ImageRenderer(content: LineIcon(name: self, size: size, stroke: stroke, color: .black))
        renderer.scale = scale
        let image = (renderer.uiImage ?? UIImage()).withRenderingMode(.alwaysTemplate)
        TemplateIconCache.images[key] = image
        return image
    }
}

/// The drawn tab-bar icons, by everything that changes the picture. A handful of entries for the life of the app.
@MainActor
enum TemplateIconCache {
    struct Key: Hashable {
        let icon: String
        let size: CGFloat
        let stroke: CGFloat
        let scale: CGFloat
    }
    static var images: [Key: UIImage] = [:]
    /// How many times an icon has actually been drawn. Read by tests.
    static var renders = 0
}
