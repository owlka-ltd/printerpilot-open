import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE FLAT MAP, AS DRAWN. Hosts the real `BedMeshMap` in a real window and reads its pixels, in the style of
/// `ScreenBackgroundTests`. A bed that is high at the back-left and low at the front-right must show RED in the map's top-left
/// and BLUE in its bottom-right (the back of the bed is drawn at the top), and the measured points must appear as dark dots.
@MainActor
final class BedMeshMapPixelTests: XCTestCase {
    private let size = CGSize(width: 390, height: 460)

    private func render<V: View>(_ name: String, _ content: V) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    private struct Pixels {
        let data: [UInt8]; let w: Int; let h: Int
        func at(_ x: Int, _ y: Int) -> (r: Int, g: Int, b: Int) {
            let i = (y * w + x) * 4
            return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
        }
    }

    private func pixels(_ image: UIImage) -> Pixels {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return Pixels(data: data, w: w, h: h)
    }

    /// High at the back-left, low at the front-right, a 5 x 5 probed matrix over the same bed.
    private func slopedMesh() -> BedMesh {
        let rows = 21, cols = 21
        func z(_ c: Double, _ r: Double) -> Double { 0.15 * (r - c) }          // r: 0 front ... 1 back; c: 0 left ... 1 right
        let h = (0..<rows).map { r in (0..<cols).map { c in z(Double(c) / 20, Double(r) / 20) } }
        let p = (0..<5).map { r in (0..<5).map { c in z(Double(c) / 4, Double(r) / 4) } }
        return BedMesh(heights: h, minXY: [0, 0], maxXY: [300, 300], profileName: "t", probed: p)
    }

    private func isRed(_ p: (r: Int, g: Int, b: Int)) -> Bool { p.r > 220 && p.b < 120 }
    private func isBlue(_ p: (r: Int, g: Int, b: Int)) -> Bool { p.b > 220 && p.r < 120 }
    private func isDark(_ p: (r: Int, g: Int, b: Int)) -> Bool { p.r < 80 && p.g < 80 && p.b < 80 }

    /// The map is square (300 x 300 mm bed) and fills the width, so its corners are near the window's left and right edges.
    /// Rather than hard-code where SwiftUI puts it, find the map's coloured box and sample inside its corners.
    private func mapBox(_ px: Pixels) -> (minX: Int, maxX: Int, minY: Int, maxY: Int)? {
        var minX = px.w, maxX = -1, minY = px.h, maxY = -1
        for y in stride(from: 0, to: px.h, by: 2) { for x in stride(from: 0, to: px.w, by: 2) {
            let p = px.at(x, y)
            if isRed(p) || isBlue(p) { minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y) }
        } }
        return maxX > minX && maxY > minY ? (minX, maxX, minY, maxY) : nil
    }

    /// MUTANT: drop the `h - 1 - r` flip in `BedMeshMapImage.render` (red moves to the bottom-left), or colour by
    /// `BedMeshScene.rgb` with lowest and highest swapped (red and blue trade corners).
    func testTheMapShowsTheHighBackLeftRedAndTheLowFrontRightBlue() throws {
        let mesh = slopedMesh()
        let shown = try XCTUnwrap(BedMeshDisplay.make(current: mesh, source: .smoothed, removeTilt: false))
        let img = render("bedmesh-map-sloped", BedMeshMap(display: shown, showPoints: false, measuredSurface: false,
                                                           picked: .constant(nil)).frame(width: 360, height: 400).background(Color.white))
        let px = pixels(img)
        let box = try XCTUnwrap(mapBox(px), "the map drew coloured cells")
        let inset = max((box.maxX - box.minX) / 12, 4)
        let topLeft = px.at(box.minX + inset, box.minY + inset), bottomRight = px.at(box.maxX - inset, box.maxY - inset)
        let topRight = px.at(box.maxX - inset, box.minY + inset)
        XCTAssertTrue(isRed(topLeft), "back-left is high, so red: \(topLeft)")
        XCTAssertTrue(isBlue(bottomRight), "front-right is low, so blue: \(bottomRight)")
        XCTAssertFalse(isRed(topRight) || isBlue(topRight), "back-right is on the flat diagonal, so pale: \(topRight)")
        XCTAssertGreaterThan(box.maxX - box.minX, 200 * Int(img.scale), "the map fills the width it was given")
    }

    /// MUTANT: skip drawing `display.points` in the map's Canvas.
    func testTheMeasuredPointsAreDrawnAsDarkDotsOnlyWhenAsked() throws {
        let mesh = slopedMesh()
        let shown = try XCTUnwrap(BedMeshDisplay.make(current: mesh, source: .smoothed, removeTilt: false))
        func darkCount(_ show: Bool) -> Int {
            let img = render("bedmesh-map-points-\(show)", BedMeshMap(display: shown, showPoints: show, measuredSurface: false,
                                                                      picked: .constant(nil)).frame(width: 360, height: 400).background(Color.white))
            let px = pixels(img)
            guard let box = mapBox(px) else { return -1 }
            var n = 0
            for y in box.minY...box.maxY { for x in box.minX...box.maxX where isDark(px.at(x, y)) { n += 1 } }
            return n
        }
        let without = darkCount(false), with = darkCount(true)
        XCTAssertEqual(without, 0, "no dark pixels inside the map without the points")
        XCTAssertGreaterThan(with, 25 * 4, "25 dots of several dark pixels each: \(with)")
    }
}
