import SwiftUI

/// How the bed map is framed: `zoom` 1 shows the whole bed, and `offset` is where the zoomed picture's top-left sits in
/// the map view. A screen point is `base * zoom + offset`, where `base` is the unzoomed picture.
struct BedViewport: Equatable {
    static let maxZoom: CGFloat = 10
    var zoom: CGFloat = 1
    var offset: CGPoint = .zero

    /// Keeps the picture covering the whole map view, so you can never pan the bed off into empty space.
    func clamped(_ map: CGSize) -> BedViewport {
        let z = min(max(zoom, 1), Self.maxZoom)
        return BedViewport(zoom: z, offset: CGPoint(x: min(0, max(map.width * (1 - z), offset.x)),
                                                    y: min(0, max(map.height * (1 - z), offset.y))))
    }

    /// The same view at `newZoom`, with the picture point under `anchor` (a point in the map view) staying put.
    func zoomed(to newZoom: CGFloat, around anchor: CGPoint, in map: CGSize) -> BedViewport {
        let z = min(max(newZoom, 1), Self.maxZoom)
        let base = CGPoint(x: (anchor.x - offset.x) / zoom, y: (anchor.y - offset.y) / zoom)
        return BedViewport(zoom: z, offset: CGPoint(x: anchor.x - base.x * z, y: anchor.y - base.y * z)).clamped(map)
    }
}

/// Pure geometry and selection logic for the bed map, kept apart from the drawing so it can be tested.
/// The view's y axis points down, the bed's points up.
enum BedMap {
    /// A bed point on screen.
    static func screenPoint(_ p: CGPoint, map: CGSize, bed: (width: CGFloat, height: CGFloat), viewport: BedViewport = BedViewport()) -> CGPoint {
        let base = CGPoint(x: p.x * map.width / bed.width, y: map.height - p.y * map.height / bed.height)
        return CGPoint(x: base.x * viewport.zoom + viewport.offset.x, y: base.y * viewport.zoom + viewport.offset.y)
    }

    /// A screen point as a bed point (the inverse of `screenPoint`).
    static func bedPoint(_ s: CGPoint, map: CGSize, bed: (width: CGFloat, height: CGFloat), viewport: BedViewport = BedViewport()) -> CGPoint {
        let bx = (s.x - viewport.offset.x) / viewport.zoom, by = (s.y - viewport.offset.y) / viewport.zoom
        return CGPoint(x: bx * bed.width / map.width, y: (map.height - by) * bed.height / map.height)
    }

    /// Ray-casting point-in-polygon. A polygon with fewer than three points contains nothing.
    static func contains(_ polygon: [CGPoint], _ p: CGPoint) -> Bool {
        guard polygon.count >= 3 else { return false }
        var inside = false
        var j = polygon.count - 1
        for i in polygon.indices {
            let a = polygon[i], b = polygon[j]
            if (a.y > p.y) != (b.y > p.y), p.x < (b.x - a.x) * (p.y - a.y) / (b.y - a.y) + a.x { inside.toggle() }
            j = i
        }
        return inside
    }

    /// What a tap at `point` (map-view coordinates) lands on: the object whose OUTLINE holds it, else the nearest centre
    /// within `radius` screen points. The radius is in screen points on purpose: zoomed in, the same finger covers less
    /// of the bed, so a tap beside a cluster of 100 copies no longer picks one of them by luck. Skipped objects are
    /// not pickable, but a tap inside one is still a hit on it (it returns nil rather than the neighbour).
    static func pick(at point: CGPoint, objects: [PrintObject], map: CGSize, bed: (width: CGFloat, height: CGFloat),
                     viewport: BedViewport = BedViewport(), radius: CGFloat = 28) -> String? {
        let bedTap = bedPoint(point, map: map, bed: bed, viewport: viewport)
        let inside = objects.filter { contains($0.polygon, bedTap) }
        if !inside.isEmpty {
            let nearest = inside.min { hypot($0.center.x - bedTap.x, $0.center.y - bedTap.y) < hypot($1.center.x - bedTap.x, $1.center.y - bedTap.y) }
            return nearest.flatMap { $0.isExcluded ? nil : $0.name }
        }
        return nearest(to: point, objects: objects, mapSize: map, bed: bed, radius: radius, viewport: viewport)
    }

    /// Nearest object (not already skipped) within `radius` screen points of a tap, in view coordinates.
    static func nearest(to point: CGPoint, objects: [PrintObject], mapSize: CGSize,
                        bed: (width: CGFloat, height: CGFloat), radius: CGFloat = 60, viewport: BedViewport = BedViewport()) -> String? {
        var best: (String, CGFloat)?
        for o in objects where !o.isExcluded {
            let c = screenPoint(o.center, map: mapSize, bed: bed, viewport: viewport)
            let d = hypot(point.x - c.x, point.y - c.y)
            if d < radius, d < (best?.1 ?? .infinity) { best = (o.name, d) }
        }
        return best?.0
    }

    /// Greedy: the first candidates win a spot, and a later one that would overlap an accepted rectangle is dropped.
    /// Callers pass candidates in priority order.
    static func nonOverlapping(_ candidates: [(id: String, rect: CGRect)], avoiding taken: [CGRect] = []) -> (ids: Set<String>, rects: [CGRect]) {
        var rects = taken, ids = Set<String>()
        for c in candidates where !rects.contains(where: { $0.intersects(c.rect) }) {
            rects.append(c.rect); ids.insert(c.id)
        }
        return (ids, Array(rects.dropFirst(taken.count)))
    }

    /// The objects drawn first when the map is crowded: the ones you picked, the one printing, then the rest by number.
    static func drawOrder(_ objects: [PrintObject], selected: Set<String>) -> [PrintObject] {
        func rank(_ o: PrintObject) -> Int { selected.contains(o.name) ? 0 : o.isCurrentlyPrinting ? 1 : o.isExcluded ? 3 : 2 }
        return objects.sorted { (rank($0), $0.number) < (rank($1), $1.number) }
    }

    static let badgeSize = CGSize(width: 20, height: 18)

    /// Which numbers fit at this zoom. A number that would sit on top of another is not drawn (a dot is, so the object
    /// is still there); zoom in and it appears. The badge is a fixed size on screen, so it stays legible at any zoom.
    static func visibleBadges(_ objects: [PrintObject], selected: Set<String>, map: CGSize, bed: (width: CGFloat, height: CGFloat),
                              viewport: BedViewport) -> Set<String> {
        let cands = drawOrder(objects, selected: selected).compactMap { o -> (id: String, rect: CGRect)? in
            let c = screenPoint(o.center, map: map, bed: bed, viewport: viewport)
            let r = CGRect(x: c.x - badgeSize.width / 2, y: c.y - badgeSize.height / 2, width: badgeSize.width, height: badgeSize.height)
            return CGRect(origin: .zero, size: map).intersects(r) ? (o.name, r) : nil
        }
        return nonOverlapping(cands).ids
    }

    /// Which names fit beside their badge. Only from zoom 2: before that the map is for finding, the list is for reading.
    static func visibleLabels(_ objects: [PrintObject], selected: Set<String>, map: CGSize, bed: (width: CGFloat, height: CGFloat),
                              viewport: BedViewport, badges: Set<String>) -> Set<String> {
        guard viewport.zoom >= 2 else { return [] }
        var taken: [CGRect] = []
        for o in objects where badges.contains(o.name) {
            let c = screenPoint(o.center, map: map, bed: bed, viewport: viewport)
            taken.append(CGRect(x: c.x - badgeSize.width / 2, y: c.y - badgeSize.height / 2, width: badgeSize.width, height: badgeSize.height))
        }
        let cands = drawOrder(objects.filter { badges.contains($0.name) }, selected: selected).compactMap { o -> (id: String, rect: CGRect)? in
            let c = screenPoint(o.center, map: map, bed: bed, viewport: viewport)
            let w = CGFloat(o.displayName.count) * 5.6 + 8
            let r = CGRect(x: c.x - w / 2, y: c.y + badgeSize.height / 2 + 1, width: w, height: 13)
            return CGRect(origin: .zero, size: map).contains(r) ? (o.name, r) : nil
        }
        return nonOverlapping(cands, avoiding: taken).ids
    }

    /// A viewport that has `object` in view: unchanged if it already is, else centred on it at the same zoom.
    static func revealing(_ object: PrintObject, map: CGSize, bed: (width: CGFloat, height: CGFloat), viewport: BedViewport) -> BedViewport {
        let s = screenPoint(object.center, map: map, bed: bed, viewport: viewport)
        if CGRect(origin: .zero, size: map).insetBy(dx: 24, dy: 24).contains(s) { return viewport }
        let base = screenPoint(object.center, map: map, bed: bed, viewport: BedViewport())
        return BedViewport(zoom: viewport.zoom,
                           offset: CGPoint(x: map.width / 2 - base.x * viewport.zoom, y: map.height / 2 - base.y * viewport.zoom)).clamped(map)
    }
}

/// What pressing Skip would do, said in words, and whether it is allowed.
enum SkipPlan {
    enum Verdict: Equatable { case nothingPicked, ok, wouldEndPrint }

    static let noObjectsFallback = "This printer has no objects to skip right now."

    /// What the skip map says when the objects would not load. A bare 404 (no reason from the hub) is the fixed line;
    /// anything else, including a 404 the hub explained (`HTTPHubClient.checkObjects`), is the hub's own words.
    static func loadFailureText(_ error: Error) -> String {
        (error as? HubError) == .notFound ? noObjectsFallback : ((error as? HubError)?.message ?? error.localizedDescription)
    }

    /// The picked objects that can still be skipped, in plate order. An already-skipped one is never a target.
    static func targets(selected: Set<String>, objects: [PrintObject]) -> [PrintObject] {
        objects.filter { selected.contains($0.name) && !$0.isExcluded }.sorted { $0.number < $1.number }
    }

    /// Skipping everything left on the plate is ending the print by another route, and that has its own button (Stop).
    static func verdict(selected: Set<String>, objects: [PrintObject]) -> Verdict {
        let t = targets(selected: selected, objects: objects)
        if t.isEmpty { return .nothingPicked }
        return t.count >= objects.filter { !$0.isExcluded }.count ? .wouldEndPrint : .ok
    }

    static func buttonTitle(_ targets: [PrintObject]) -> String {
        targets.count == 1 ? "Skip \(targets[0].displayName)" : "Skip \(targets.count) objects"
    }

    static func alertTitle(_ targets: [PrintObject]) -> String {
        targets.count == 1 ? "Skip \(targets[0].displayName)?" : "Skip \(targets.count) objects?"
    }

    /// Said on the confirm sheet of a printer whose own clog check miscounts skipped parts (the SV08's). The hub switches that check
    /// off in the same request as the skip; the sheet says so rather than doing it silently.
    static let clogCheckNote = "The printer's clog check is switched off for the rest of this print, because it miscounts skipped parts."

    static func alertMessage(_ targets: [PrintObject], listing limit: Int = 8, clogCheck: Bool = false) -> String {
        let named = targets.prefix(limit).map { "#\($0.number) \($0.displayName)" }.joined(separator: ", ")
        let more = targets.count > limit ? " and \(targets.count - limit) more" : ""
        return "\(named)\(more). The printer leaves \(targets.count == 1 ? "it" : "them") out for the rest of this print. This cannot be undone for this print.\(clogCheck ? " " + clogCheckNote : "")"
    }

    static let endPrintWarning = "That would skip everything left on the plate, which ends the print. Use Stop if that is what you want."
}

/// Skip objects mid-print. Ported from an earlier shared kit ObjectSkipView and rebuilt on the hub:
/// objects come from `GET /v1/printers/{id}/objects`, and skipping is one `exclude_object`
/// command. It is off the mid-print allowlist, so the hub asks; the confirmation below IS that ask,
/// answered once (`runConfirmed`), never twice.
///
/// Built for plates of 16, 30 and 100 copies: the map zooms and pans, every object carries a number, and the list is
/// searchable, numbered and lazy. The command sent is unchanged.
struct ObjectSkipView: View {
    let printer: Printer
    let hub: HubAPI
    let store: HubStore

    @Environment(\.dismiss) private var dismiss
    @StateObject private var commands: PrinterCommandModel
    @State private var objects: [PrintObject] = []
    @State private var bed = (width: CGFloat(500), height: CGFloat(500))
    @State private var selected: Set<String> = []
    @State private var loading = true
    @State private var errorMessage: String?
    @State private var confirm = false
    @State private var viewport = BedViewport()
    @State private var gestureStart: BedViewport?
    @State private var query = ""
    @State private var scrollTarget: String?
    /// The map, full screen (every image opens; turning the phone sideways expands it). `openedByRotation` closes it again when the
    /// phone is turned back upright.
    @State private var mapOpen = false
    @State private var mapOpenedByRotation = false
    @State private var showing = false

    init(printer: Printer, hub: HubAPI, store: HubStore) {
        self.printer = printer; self.hub = hub; self.store = store
        let id = printer.id
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) }))
    }

    private var targets: [PrintObject] { SkipPlan.targets(selected: selected, objects: objects) }
    private var verdict: SkipPlan.Verdict { SkipPlan.verdict(selected: selected, objects: objects) }
    private var shownRows: [PrintObject] { objects.filter { $0.matches(query) } }

    var body: some View {
        NavigationStack {
            VStack(spacing: 10) {
                if loading {
                    ProgressView("Loading objects").tint(Theme.mark).padding(.top, 60)
                    Spacer()
                } else if let errorMessage {
                    MessageCard(icon: .x, title: "Can't load objects", message: errorMessage).padding(.top, 20)
                    Spacer()
                } else if objects.isEmpty {
                    MessageCard(icon: .layers, title: "No objects found",
                                message: "Object skipping needs EXCLUDE_OBJECT turned on in your slicer.").padding(.top, 20)
                    Spacer()
                } else {
                    bedMap
                    legend
                    if objects.count > 20 { searchField }
                    objectList
                }
                if let b = commands.banner { Text(b.text).font(.ppBody).foregroundStyle(b.kind == .error ? Theme.danger : Theme.success) }
            }
            .padding(.horizontal, Theme.pad)
            .padding(.top, Theme.pad)
            // Pull down to reload; the toolbar reload button is gone.
            .refreshable { await load() }
            .navigationTitle("Skip objects")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button(role: .close) { dismiss() } }
            }
            .safeAreaInset(edge: .bottom) {
                if !selected.isEmpty { actionBar }
            }
            .alert(SkipPlan.alertTitle(targets), isPresented: $confirm) {
                Button("Cancel", role: .cancel) {}
                Button("Skip", role: .destructive) { Task { await skip() } }
            } message: {
                Text(SkipPlan.alertMessage(targets, clogCheck: printer.clogCheck == true))
            }
            .sheet(item: $commands.pending) { approval in
                ApprovalCardView(approval: approval, printerName: printer.name,
                                 onApprove: { Task { await commands.approve(); await load() } },
                                 onDecline: { commands.decline() })
                    .presentationDetents([.fraction(0.82), .large])
            }
        }
        .task { await load() }
        .onAppear { showing = true; DeviceOrientationFeed.start() }
        .onDisappear { showing = false }
        .onReceive(NotificationCenter.default.publisher(for: UIDevice.orientationDidChangeNotification)) { _ in
            if RotateToExpand.shouldExpand(device: UIDevice.current.orientation, enabled: !loading && !objects.isEmpty,
                                           screenIsShowing: showing, somethingOpen: mapOpen || commands.pending != nil || confirm,
                                           landscapeScreenShowing: OrientationPolicy.landscapeScreenShowing),
               RotateExpandGate.claim(priority: true) {
                mapOpenedByRotation = true
                mapOpen = true
            }
        }
        .fullScreenCover(isPresented: $mapOpen) { expandedMap }
    }

    /// The same map and the same selection, as big as the screen allows, on a screen that may be turned sideways.
    private var expandedMap: some View {
        GeometryReader { g in
            ZStack(alignment: .topLeading) {
                Theme.bg.ignoresSafeArea()
                bedMap(size: mapSize(in: CGSize(width: g.size.width - 24, height: g.size.height - 24)), expandable: false)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                RoundIconButton(icon: .x, label: "Close the map") { mapOpen = false }
                    .accessibilityIdentifier("skipMapClose")
                    .padding(12)
            }
        }
        .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
        .accessibilityIdentifier("skipMapExpanded")
        .allowsLandscape(rotateNow: mapOpenedByRotation)
        .onDisappear { mapOpenedByRotation = false }
        .onReceive(NotificationCenter.default.publisher(for: UIDevice.orientationDidChangeNotification)) { _ in
            if RotateToExpand.shouldClose(device: UIDevice.current.orientation, openedByRotation: mapOpenedByRotation) { mapOpen = false }
        }
    }

    // MARK: Bottom bar

    private var actionBar: some View {
        VStack(spacing: 6) {
            if verdict == .wouldEndPrint {
                Text(SkipPlan.endPrintWarning).font(.ppCaption).foregroundStyle(Theme.danger)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("skipEndsPrintWarning")
            }
            HStack(spacing: 10) {
                Button("Clear") { selected.removeAll() }.ppControl()
                Spacer()
                Button(SkipPlan.buttonTitle(targets)) { confirm = true }
                    .ppControl(fill: Theme.external)
                    .disabled(verdict != .ok)
                    .accessibilityIdentifier("skipObjectsButton")
            }
        }
        .padding(12)
        .glassEffect(.regular, in: .rect(cornerRadius: 24))
        .padding(.horizontal, Theme.pad)
    }

    // MARK: Map

    /// The map's size: as wide as the screen allows, but never taller than 360 pt, so the list keeps room beneath it.
    private var mapSize: CGSize { mapSize(in: CGSize(width: UIScreen.main.bounds.width - 2 * Theme.pad, height: 360)) }

    /// The map as large as fits in `available`, keeping the plate's shape.
    private func mapSize(in available: CGSize) -> CGSize {
        let s = min(available.width / bed.width, available.height / bed.height)
        return CGSize(width: bed.width * s, height: bed.height * s)
    }

    private var bedMap: some View { bedMap(size: mapSize, expandable: true) }

    private func bedMap(size: CGSize, expandable: Bool) -> some View {
        let badges = BedMap.visibleBadges(objects, selected: selected, map: size, bed: bed, viewport: viewport)
        let labels = BedMap.visibleLabels(objects, selected: selected, map: size, bed: bed, viewport: viewport, badges: badges)
        return ZStack(alignment: .bottomTrailing) {
            Canvas { ctx, canvasSize in
                draw(ctx, canvasSize, badges: badges, labels: labels)
            }
            .frame(width: size.width, height: size.height)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .contentShape(Rectangle())
            .onTapGesture(count: 2) { loc in
                if viewport.zoom > 1.01 { withAnimation(.snappy) { viewport = BedViewport() } }
                else { withAnimation(.snappy) { viewport = viewport.zoomed(to: 3, around: loc, in: size) } }
            }
            .onTapGesture { loc in
                if let name = BedMap.pick(at: loc, objects: objects, map: size, bed: bed, viewport: viewport) {
                    toggle(name, fromMap: true)
                }
            }
            .gesture(
                MagnifyGesture()
                    .onChanged { v in
                        let start = gestureStart ?? viewport
                        gestureStart = start
                        let anchor = CGPoint(x: v.startAnchor.x * size.width, y: v.startAnchor.y * size.height)
                        viewport = start.zoomed(to: start.zoom * v.magnification, around: anchor, in: size)
                    }
                    .onEnded { _ in gestureStart = nil }
                    .simultaneously(with:
                        DragGesture(minimumDistance: 6)
                            .onChanged { v in
                                let start = gestureStart ?? viewport
                                gestureStart = start
                                var next = start
                                next.offset = CGPoint(x: start.offset.x + v.translation.width, y: start.offset.y + v.translation.height)
                                viewport = next.clamped(size)
                            }
                            .onEnded { _ in gestureStart = nil })
            )
            zoomControls(size, expandable: expandable)
        }
        .frame(width: size.width, height: size.height)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("bedMap")
    }

    private func zoomControls(_ size: CGSize, expandable: Bool) -> some View {
        let centre = CGPoint(x: size.width / 2, y: size.height / 2)
        return HStack(spacing: 6) {
            Button { withAnimation(.snappy) { viewport = viewport.zoomed(to: viewport.zoom / 1.6, around: centre, in: size) } } label: { Image(systemName: "minus") }
                .accessibilityLabel("Zoom out").accessibilityIdentifier("mapZoomOut")
            Button { withAnimation(.snappy) { viewport = viewport.zoomed(to: viewport.zoom * 1.6, around: centre, in: size) } } label: { Image(systemName: "plus") }
                .accessibilityLabel("Zoom in").accessibilityIdentifier("mapZoomIn")
            Button { withAnimation(.snappy) { viewport = BedViewport() } } label: { Image(systemName: "arrow.up.left.and.down.right.magnifyingglass") }
                .accessibilityLabel("Show the whole plate").accessibilityIdentifier("mapZoomReset")
                .disabled(viewport == BedViewport())
            if expandable {
                Button { mapOpenedByRotation = false; mapOpen = true } label: { Image(systemName: "arrow.up.left.and.arrow.down.right") }
                    .accessibilityLabel("Open the map full screen").accessibilityIdentifier("mapExpand")
            }
        }
        .ppControl()
        .controlSize(.small)
        .padding(6)
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize, badges: Set<String>, labels: Set<String>) {
        let z = viewport.zoom
        func pt(_ p: CGPoint) -> CGPoint { BedMap.screenPoint(p, map: size, bed: bed, viewport: viewport) }
        ctx.fill(Path(roundedRect: CGRect(origin: .zero, size: size), cornerRadius: 12), with: .color(Theme.chartSurface))
        // The grid is every 50 mm; zoomed far in it thins to every 10 mm so there is still something to read against.
        let step: CGFloat = z >= 4 ? 10 : 50
        for x in stride(from: 0, through: bed.width, by: step) {
            var p = Path(); p.move(to: pt(CGPoint(x: x, y: 0))); p.addLine(to: pt(CGPoint(x: x, y: bed.height)))
            ctx.stroke(p, with: .color(Theme.border), lineWidth: 0.5)
        }
        for y in stride(from: 0, through: bed.height, by: step) {
            var p = Path(); p.move(to: pt(CGPoint(x: 0, y: y))); p.addLine(to: pt(CGPoint(x: bed.width, y: y)))
            ctx.stroke(p, with: .color(Theme.border), lineWidth: 0.5)
        }
        var outline = Path()
        outline.move(to: pt(.zero)); outline.addLine(to: pt(CGPoint(x: bed.width, y: 0)))
        outline.addLine(to: pt(CGPoint(x: bed.width, y: bed.height))); outline.addLine(to: pt(CGPoint(x: 0, y: bed.height))); outline.closeSubpath()
        ctx.stroke(outline, with: .color(Theme.muted), lineWidth: 1.5)

        // Skipped first, so a live object is never painted over by a struck one.
        for o in objects.sorted(by: { $0.isExcluded && !$1.isExcluded }) {
            let isSel = selected.contains(o.name)
            let color = Self.color(for: o, selected: isSel)
            if o.polygon.count >= 3 {
                var path = Path()
                path.move(to: pt(o.polygon[0]))
                for p in o.polygon.dropFirst() { path.addLine(to: pt(p)) }
                path.closeSubpath()
                ctx.fill(path, with: .color(color.opacity(o.isExcluded ? 0.22 : isSel ? 0.5 : 0.3)))
                ctx.stroke(path, with: .color(color), lineWidth: isSel ? 2.5 : 1.5)
                if o.isExcluded {
                    // A cross corner to corner of the outline's box: skipped reads from across the room.
                    let xs = o.polygon.map { pt($0).x }, ys = o.polygon.map { pt($0).y }
                    let r = CGRect(x: xs.min()!, y: ys.min()!, width: xs.max()! - xs.min()!, height: ys.max()! - ys.min()!).insetBy(dx: 2, dy: 2)
                    if r.width > 6, r.height > 6 {
                        var x = Path()
                        x.move(to: r.origin); x.addLine(to: CGPoint(x: r.maxX, y: r.maxY))
                        x.move(to: CGPoint(x: r.maxX, y: r.minY)); x.addLine(to: CGPoint(x: r.minX, y: r.maxY))
                        ctx.stroke(x, with: .color(color.opacity(0.8)), lineWidth: 1.2)
                    }
                }
            }
        }
        // Badges last, at a fixed size on screen: that is what keeps a number legible at any zoom.
        for o in BedMap.drawOrder(objects, selected: selected).reversed() {
            let c = pt(o.center)
            guard CGRect(origin: .zero, size: size).insetBy(dx: -10, dy: -10).contains(c) else { continue }
            let color = Self.color(for: o, selected: selected.contains(o.name))
            if badges.contains(o.name) {
                let r = CGRect(x: c.x - BedMap.badgeSize.width / 2, y: c.y - BedMap.badgeSize.height / 2,
                               width: BedMap.badgeSize.width, height: BedMap.badgeSize.height)
                let pill = Path(roundedRect: r, cornerRadius: 6)
                ctx.fill(pill, with: .color(o.isExcluded ? Theme.surface : color))
                ctx.stroke(pill, with: .color(color), lineWidth: 1)
                ctx.draw(Text(o.isExcluded ? "✕" : "\(o.number)").font(.system(size: 10, weight: .bold, design: .rounded))
                            .foregroundColor(o.isExcluded ? Theme.muted : .white), at: c)
                if labels.contains(o.name) {
                    ctx.draw(Text(o.displayName).font(.system(size: 9, weight: .medium))
                                .foregroundColor(o.isExcluded ? Theme.muted : Theme.text),
                             at: CGPoint(x: c.x, y: c.y + BedMap.badgeSize.height / 2 + 7))
                }
            } else {
                ctx.fill(Path(ellipseIn: CGRect(x: c.x - 3, y: c.y - 3, width: 6, height: 6)), with: .color(color))
            }
        }
    }

    /// Accent = printing now, orange = picked, grey = skipped, blue = waiting.
    static func color(for o: PrintObject, selected: Bool) -> Color {
        if o.isExcluded { return Theme.muted }
        if selected { return Theme.external }
        if o.isCurrentlyPrinting { return Theme.mark }
        return Theme.infoBlue
    }

    private var legend: some View {
        HStack(spacing: 12) {
            ForEach([("Printing now", Theme.mark), ("Picked", Theme.external), ("Skipped", Theme.muted), ("Waiting", Theme.infoBlue)], id: \.0) { l in
                HStack(spacing: 5) { Circle().fill(l.1).frame(width: 8, height: 8); Text(l.0).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            Spacer()
        }
    }

    // MARK: List

    private var searchField: some View {
        HStack(spacing: 8) {
            LineIcon(name: .search, size: 16, stroke: 1.8, color: Theme.muted)
            TextField("Find an object by number or name", text: $query)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .accessibilityIdentifier("objectSearch")
            if !query.isEmpty { Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }.foregroundStyle(Theme.muted) }
        }
        .padding(10)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
    }

    private var objectList: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 8) {
                    ForEach(shownRows) { row($0) }
                    if shownRows.isEmpty {
                        Text("No object matches \"\(query)\".").font(.ppBody).foregroundStyle(Theme.muted).padding(.top, 16)
                    }
                }
                .padding(.bottom, selected.isEmpty ? 8 : 90)
            }
            .onChange(of: scrollTarget) { _, name in
                guard let name else { return }
                withAnimation { proxy.scrollTo(name, anchor: .center) }
                scrollTarget = nil
            }
            .accessibilityIdentifier("objectList")
        }
    }

    private func row(_ o: PrintObject) -> some View {
        let isSel = selected.contains(o.name)
        return Button { toggle(o.name, fromMap: false) } label: {
            Card(padding: 10, fill: isSel ? Theme.external.opacity(0.12) : Theme.surface) {
                HStack(spacing: 12) {
                    Text("\(o.number)").font(.system(size: 13, weight: .bold, design: .rounded)).foregroundStyle(.white)
                        .frame(minWidth: 30, minHeight: 26)
                        .background(o.isExcluded ? Theme.muted.opacity(0.5) : Self.color(for: o, selected: isSel), in: RoundedRectangle(cornerRadius: 8))
                    Text(o.displayName).font(.ppBodyMedium).foregroundStyle(o.isExcluded ? Theme.muted : Theme.text)
                        .strikethrough(o.isExcluded)
                    Spacer()
                    if o.isExcluded { Pill(text: "SKIPPED", color: Theme.muted) }
                    else if o.isCurrentlyPrinting { Pill(text: "PRINTING NOW", color: Theme.mark) }
                    if isSel { LineIcon(name: .check, size: 18, stroke: 2, color: Theme.external) }
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(o.isExcluded)
        .id(o.name)
        .accessibilityIdentifier("object-\(o.name)")
    }

    private func toggle(_ name: String, fromMap: Bool) {
        if selected.contains(name) { selected.remove(name) } else {
            selected.insert(name)
            if fromMap { scrollTarget = name }
            else if let o = objects.first(where: { $0.name == name }) {
                withAnimation(.snappy) { viewport = BedMap.revealing(o, map: mapSize, bed: bed, viewport: viewport) }
            }
        }
    }

    private func load() async {
        loading = true
        do {
            let r = try await hub.objects(printerId: printer.id)
            objects = PrintObject.from(r)
            if let b = r.bed { bed = (CGFloat(b.width), CGFloat(b.height)) }
            errorMessage = nil
        } catch {
            errorMessage = SkipPlan.loadFailureText(error)
        }
        selected = selected.filter { n in objects.contains { $0.name == n && !$0.isExcluded } }
        loading = false
    }

    private func skip() async {
        // The guard is checked again here, not only on the button: the alert could have been raised before a reload.
        guard verdict == .ok else { return }
        let names = targets.map(\.name).sorted()
        // The alert above named the objects and said it cannot be undone, so the hub's own card for the same skip is answered
        // for him rather than asked a second time (`PrinterCommandModel.runConfirmed`).
        await commands.runConfirmed("exclude_object", args: ["names": .array(names.map { .string($0) })])
        if commands.pending == nil { selected.removeAll(); await load() }
    }
}
