import SwiftUI
import UIKit
import ImageIO

// THE ONE PICTURE RULE ON THE PHONE (full statement: docs/EVERY-FILE-HAS-A-PICTURE.md, which the hub owns).
//
//   * EVERY tile shows the MODEL RENDER. The hub orders render first, for printing and ended prints too; a camera frame is a last
//     resort, and only then does the tile carry the camera mark. The live camera is SECONDARY: a small camera button on a printing row
//     opens the live view (`CameraButton`). A generic icon is shown ONLY when the hub has said there is no picture, with its sentence.
//   * STABLE: a tile never blanks a picture it is already showing. A refetch (every status refresh) replaces it only when a
//     new picture arrives, and a failed or empty refetch keeps what is shown. A running job's picture is cached by address
//     AND file, so a new print on the same printer gets a new key.
//   * Every surface that shows a print goes through `FilePicture` with `.print(run)` or `.currentJob(...)`. Never a stock
//     photo of the printer, never a match on the folder name alone. The phone does not choose the picture; it asks.
//   * While the answer is on its way the tile is QUIET (blank), never the kind icon: an icon on a loading tile is exactly
//     what a customer reads as "this print has no picture" (`FilePicture.tileContent`).

/// WHAT PICTURE A TILE ASKS FOR.
///
/// THE RULE: wherever the app shows a print, a job, a file or a model, it shows `FilePicture` beside it. Not a stock
/// photo of the printer, not an anonymous cube: the picture of the THING BEING MADE, best first, and when there is none
/// the tile says why. The order lives in the hub (`print_picture.py`) so every screen, and the Mac app, gets the same
/// answer: the slicer's own thumbnail, a render, the printer's copy, the last camera frame, then a sentence.
///
/// This type only says WHERE to ask. `url == nil` means this screen has nothing to ask about (a file the phone cannot
/// name), and `whyNone` is the sentence the tile then shows.
/// What a picture tile's loading depends on: what it asks for, and which hub connection it asks through.
struct PictureTaskKey: Equatable {
    let request: PictureRequest
    let hub: ObjectIdentifier?
}

struct PictureRequest: Equatable {
    var url: String?
    /// "gcode", "3mf" or "stl": decides the icon on a tile that has no picture.
    var kind: String?
    /// Said on the tile when there is no picture and the hub was not asked.
    var whyNone: String = "This file has no picture and the app has no way to ask the hub for one."
    /// Tried once if the first address comes back as an old hub's plain 404 (a hub without the route). Never used when
    /// the hub answered with a reason, because that answer is the truth.
    var fallbackUrl: String? = nil
    /// False for a picture that can CHANGE under the same address: a printer's current job (the next print reuses the
    /// address) and a print still running (a camera frame is replaced by the slicer's picture once the file is known).
    /// Those are decoded small and shown, but never remembered, so a stale picture cannot outlive its print.
    var cacheable: Bool = true
    /// Asked again even on a cache hit (a running print's picture can improve once the file is known), but the cached
    /// picture is shown at once and only REPLACED by a new one.
    var revalidates: Bool = false
    /// Part of the cache key beside the address: for a printer's current job the address is per PRINTER, so the file name
    /// is what tells one print from the next.
    var identity: String? = nil
    /// What this is a picture OF, so a tap can open the 3D viewer instead of a flat image (`ModelResolver`).
    var modelHint: ModelHint = .none

    static func withSize(_ base: String, large: Bool) -> String {
        base + (base.contains("?") ? "&" : "?") + "size=\(large ? "large" : "small")"
    }

    /// A recorded print (Jobs, History, Print details, Recordings).
    static func print(_ run: PrintRun, large: Bool = false, fallbackUrl: String? = nil) -> PictureRequest {
        PictureRequest(url: withSize(run.pictureUrl ?? "/v1/prints/\(run.printId)/picture", large: large),
                       kind: JobsLogic.kind(ofFile: run.file), fallbackUrl: fallbackUrl,
                       cacheable: true, revalidates: run.state == "in_progress", identity: run.printId,
                       modelHint: run.printerId.map { .print(printerId: $0, file: run.file, startedAt: run.startedAt) } ?? .named(run.file))
    }

    /// The print a waiting "How was the print?" question is about, by the hub's print id.
    static func printId(_ id: String, file: String?, large: Bool = false) -> PictureRequest {
        PictureRequest(url: withSize("/v1/prints/\(id)/picture", large: large), kind: file.flatMap(JobsLogic.kind(ofFile:)),
                       cacheable: true, revalidates: false, identity: id, modelHint: file.map { .named($0) } ?? .none)
    }

    /// Whatever this printer is printing now (Printers, Printer detail). Asked by printer so the screen needs no print id.
    ///
    /// `startedAt`: WHEN this print began, so one print is told from the next. The address is per PRINTER and the hub
    /// answers it for whatever is printing NOW, so the file name alone is not a safe cache key: a printer can report two
    /// DIFFERENT models under one job name (a Bambu names its MakerWorld jobs by slicer PROFILE, "0.2mm layer, 2 walls,
    /// 15% infill"), and a job with no name at all collapses the key to the bare address, shared by every print that
    /// printer ever runs. Either way the new print inherited the previous one's cached render -- the H3C showed an earlier
    /// print's dragon over the feeder mounts. The hub tells prints apart by when they started; so does the key now. Pass
    /// it wherever the screen has the live job in hand.
    static func currentJob(printerId: String, file: String?, startedAt: Date? = nil, large: Bool = false) -> PictureRequest {
        let identity = jobIdentity(file: file, startedAt: startedAt)
        return PictureRequest(url: withSize("/v1/printers/\(printerId)/job/picture", large: large),
                       kind: file.flatMap(JobsLogic.kind(ofFile:)), cacheable: !identity.isEmpty, revalidates: true,
                       identity: identity,
                       modelHint: file.map { .print(printerId: printerId, file: $0, startedAt: startedAt) } ?? .none)
    }

    /// The part of a running job's cache key that tells one print from the next (see `currentJob`). The file name, plus
    /// WHEN the print started when the screen knows it, quantised to a coarse bucket so a start time that drifts between
    /// status polls (the U1's is derived from the printer, not stored, and moves about a second a read) keeps ONE key
    /// instead of blanking and re-fetching the tile every refresh. The bucket is far wider than that drift and far
    /// narrower than the gap between two separate prints, so different prints still split; two prints of the SAME name
    /// inside one bucket are a reprint of the same file, where sharing the render is right anyway. A boundary flip at
    /// worst costs one re-fetch of the (correct) hub answer, never a wrong picture. Empty only when the screen has
    /// neither a name nor a start, and an empty identity is not cached, so it can never collide.
    static func jobIdentity(file: String?, startedAt: Date?) -> String {
        let name = file ?? ""
        guard let startedAt else { return name }
        let bucketSeconds = 600.0        // 10 minutes: wider than the U1's start drift, narrower than any two real prints
        return "\(name)@\(Int(startedAt.timeIntervalSince1970 / bucketSeconds))"
    }

    /// A file waiting in the queue (the hub's own copy).
    static func queued(_ id: String, large: Bool = false) -> PictureRequest {
        PictureRequest(url: withSize("/v1/queue/\(id)/picture", large: large), kind: "gcode")
    }

    /// A prepared file waiting to be added to the queue.
    static func candidate(_ c: QueueCandidate, large: Bool = false) -> PictureRequest {
        PictureRequest(url: withSize("/v1/queue/candidates/\(c.adaptJob)/picture", large: large), kind: "gcode",
                       modelHint: .adaptJob(c.adaptJob, name: c.name))
    }

    /// A file on the Mac the hub can reach (PrinterPilot folder, Library, a Mac file browser row).
    static func file(path: String?, kind: String?, large: Bool = false) -> PictureRequest {
        PictureRequest(url: ModelThumbnailURL.make(path: path, small: !large), kind: kind,
                       whyNone: "The app does not know where this file is on your Mac, so it cannot ask for its picture.",
                       modelHint: path.map { .file(path: $0, name: ($0 as NSString).lastPathComponent) } ?? .none)
    }

    /// ONE slicer plate's own picture from a multi-plate 3MF (`GET /v1/files/thumbnail?plate=N`): the plate strip on the
    /// model page. A plate with no picture of its own answers 404, and the tile then draws the model icon.
    static func filePlate(path: String, plate: Int, large: Bool = false) -> PictureRequest {
        PictureRequest(url: ModelThumbnailURL.make(path: path, small: !large).map { $0 + "&plate=\(plate)" }, kind: "3mf",
                       whyNone: "This plate has no picture inside the file.",
                       modelHint: .file(path: path, name: (path as NSString).lastPathComponent))
    }

    /// A file stored on the printer itself.
    static func printerFile(printerId: String, path: String) -> PictureRequest {
        let enc = path.addingPercentEncoding(withAllowedCharacters: .pilotQueryValue) ?? path
        return PictureRequest(url: "/v1/printers/\(printerId)/files/thumbnail?path=\(enc)",
                              kind: JobsLogic.kind(ofFile: path),
                              whyNone: "The printer did not give this file a picture.",
                              modelHint: .print(printerId: printerId, file: (path as NSString).lastPathComponent, startedAt: nil))
    }

    /// A Library model: its own picture if the hub stored one, else the picture inside its file.
    static func library(_ item: LibraryItem, large: Bool = false) -> PictureRequest {
        let kind = JobsLogic.kind(ofFile: item.path ?? item.name)
        if let u = item.thumbnailUrl, !u.isEmpty {
            return PictureRequest(url: u, kind: kind,
                                  modelHint: item.path.map { .file(path: $0, name: item.name) } ?? .none)
        }
        var r = file(path: item.path, kind: kind, large: large)
        if item.path == nil { r.whyNone = "This is a link, not a file you have saved, so there is no picture of it yet." }
        return r
    }

    /// A picture some other site or the share sheet supplied.
    static func remote(_ url: String?, kind: String? = nil, whyNone: String) -> PictureRequest {
        PictureRequest(url: (url?.isEmpty ?? true) ? nil : url, kind: kind, whyNone: whyNone)
    }
}

/// THE PICTURE OF A PRINT OR FILE, drawn the same way everywhere.
///
/// WHAT IT SHOWS, in order: the picture (with a small camera mark when it is a PHOTO of the plate rather than the
/// model, so "how it looked" is never read as "what it is"); else the kind icon, and the hub's sentence for why there
/// is no picture, inside the tile when it is big enough to read and through `onReason` when it is not.
///
/// MEMORY AND SPEED, because a history is 47 of these and iOS already reclaims this app:
///  * a row only asks when it is created, and `List` creates rows lazily, so a long history never fetches eagerly;
///  * at most `PictureGate.limit` pictures are in flight at once, so a fast scroll queues instead of opening dozens of
///    connections through the relay;
///  * the bytes are decoded DOWN to the tile (`maxPixel`) with ImageIO, never at the picture's own size, and it is the
///    small bitmap that goes into `ImageCache` (which is byte-budgeted and emptied on background / memory warning);
///  * the hub serves the small variant for a list and keeps each finished print's picture on disk.
struct FilePicture: View {
    let request: PictureRequest
    var width: CGFloat = 44
    var height: CGFloat? = nil
    var corner: CGFloat = 12
    /// Told the sentence when this tile has no picture (nil when it has one). A list row has no room inside a 44pt
    /// tile, so it shows the sentence itself.
    var onReason: ((String?) -> Void)? = nil
    /// Tests and previews: answers instead of the app's hub.
    var fetch: ((String) async throws -> HubPicture)? = nil
    /// The model this picture is a render of, when the screen knows it: a tap then opens the 3D viewer. Without one, a tap
    /// opens the picture itself, full screen, zoomable (`PictureViewer`).
    var model: ModelViewRequest? = nil
    /// Tapping a picture that is showing opens it. False only where the tile is not a picture the customer can look at (none today).
    var opens = true
    /// A hero picture on a detail screen: turning the phone sideways opens it full screen in landscape.
    var expandsOnRotate = false
    /// A name for the full-screen viewer's title bar.
    var openTitle: String? = nil
    /// A SHORT line for the tile in place of the hub's long sentence ("No picture of this model"); the full reason is then one tap
    /// on the "i" away, at any tile size. Nil keeps the old behaviour everywhere else.
    var shortReason: String? = nil

    @EnvironmentObject private var app: AppModel
    @State private var image: UIImage?
    /// True from the moment a tile starts asking until the hub has ANSWERED (a picture, a reason, or a failure).
    @State private var loading = true
    @State private var source: HubPicture.Source?
    @State private var reason: String?
    @State private var drawing: String?
    /// The key of the picture currently shown, so a reload for the SAME key keeps it and a different print clears it.
    @State private var shownKey: String?
    @State private var showWhy = false

    private var tileHeight: CGFloat { height ?? width }

    /// What a tap asks when the screen did not name the model: the hub finds it from what this tile is a picture of.
    private var modelResolver: (@MainActor () async -> ModelViewRequest?)? {
        guard model == nil, request.modelHint != .none else { return nil }
        let hub = app.hub, hint = request.modelHint
        return { await ModelResolver.resolve(hint, hub: hub, library: { await LibraryMemo.shared.items(hub: hub) }) }
    }

    /// WHAT THE TILE DRAWS, as a pure decision so it can be pinned. The user, build 29: rows that were only LOADING showed the
    /// generic cube/layers icon, which reads as "this print has no picture". The kind icon now means one thing: the hub was asked
    /// and said there is none (and the tile has the hub's sentence).
    enum TileContent: Equatable {
        /// The picture itself.
        case picture
        /// Still waiting for the hub: a quiet blank surface, no icon.
        case loading
        /// The hub answered with no picture: the kind icon (and the reason, where there is room).
        case kindIcon
    }

    static func tileContent(hasImage: Bool, reason: String?, loading: Bool) -> TileContent {
        if hasImage { return .picture }
        if loading { return .loading }
        return .kindIcon
    }

    /// OPENING THE FILE ALWAYS WINS ON A ROW THUMBNAIL. This view sits inside the Button of nearly every file row, and a row
    /// goes picture-less in ordinary use (hub offline, no embedded thumbnail, a link). If a tap explained there, the same
    /// thumbnail would open the file when it HAS a picture and refuse when it does not. So the primary tap is never taken. The
    /// reason is reached by LONG-PRESS (the same gesture iOS uses for "more about this" on a thumbnail, which a quick tap on
    /// the row can never trigger), by the VoiceOver action "Why no picture?", and it is already in the tile's spoken label. A
    /// tile 110pt or wider prints its reason on the tile and needs none.
    static func explainsOnLongPress(hasImage: Bool, reason: String?, width: CGFloat) -> Bool {
        !hasImage && reason?.isEmpty == false && width < roomForReason
    }
    private var canExplain: Bool {
        Self.explainsOnLongPress(hasImage: image != nil, reason: reason, width: width)
            || (shortReason != nil && image == nil && reason?.isEmpty == false)
    }
    /// A tile at least this wide has room to say why it is empty.
    static let roomForReason: CGFloat = 110

    /// The side of the "i"'s tappable square, in the tile's top-right corner: the icon with 6 pt round it where there is
    /// room, but always at least `whyClearOfCentre` short of the tile's middle, and never smaller than the icon itself.
    static func whyTapSide(width: CGFloat, height: CGFloat) -> CGFloat {
        let icon = max(9, width * 0.22)
        return max(icon, min(icon + 12, min(width, height) / 2 - whyClearOfCentre))
    }
    /// How far the "i"'s square stays from the middle of the tile. More than the few points iOS adds round a small target.
    static let whyClearOfCentre: CGFloat = 8

    var body: some View {
        Theme.chartSurface
            .overlay {
                switch Self.tileContent(hasImage: image != nil, reason: reason, loading: loading) {
                case .picture:
                    if let image { Image(uiImage: image).resizable().aspectRatio(contentMode: .fill) }
                case .loading:
                    Color.clear.accessibilityIdentifier("filePictureLoading")
                case .kindIcon:
                    placeholder
                }
            }
            .frame(width: width, height: tileHeight)
            .clipShape(RoundedRectangle(cornerRadius: corner, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: corner, style: .continuous)
                .strokeBorder(Theme.muted.opacity(0.18), lineWidth: 1))
            .overlay(alignment: .topTrailing) {
                // A tile too small to print its sentence says there is one; a long press says it.
                if image == nil, width < Self.roomForReason || shortReason != nil, let why = reason, !why.isEmpty {
                    // TAPPING THE "i" SAYS WHY; the rest of the tile still belongs to the row. Its tappable square is kept
                    // well clear of the tile's MIDDLE (`whyTapSide`). #171 gave it a fixed 6 pt padding, which on a 44 pt
                    // row thumbnail reached the centre; iOS also widens a small tap target by a few points, so a tap in the
                    // middle of the tile (where a thumb lands) showed the reason instead of opening the file or the print.
                    let side = Self.whyTapSide(width: width, height: tileHeight)
                    Image(systemName: "info.circle.fill").font(.system(size: max(9, width * 0.22)))
                        .foregroundStyle(Theme.muted)
                        .frame(width: side, height: side)
                        .contentShape(Rectangle())
                        .onTapGesture { showWhy = true }
                        .accessibilityHidden(true)
                        .accessibilityIdentifier("filePictureWhy")
                }
            }
            .modifier(ExplainOnLongPress(enabled: canExplain, showWhy: $showWhy, reason: reason ?? ""))
            .modifier(OpensTile(enabled: opens, image: image, title: openTitle, model: model, expandsOnRotate: expandsOnRotate,
                                reload: { await loadLarge() },
                                resolveModel: modelResolver))
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(accessibilityText)
            .accessibilityIdentifier("filePicture")
            // Attached HERE, after `.ignore`: an action put on the inner content is discarded by the element above, so
            // VoiceOver never offered it (found by review).
            .modifier(ExplainAction(enabled: canExplain, showWhy: $showWhy))
            // Keyed on the hub CONNECTION too: a picture asked through the relay just before the app switched to home Wi-Fi got
            // nothing and was never asked again, so the Status card stayed blank while the hub held the picture. A new connection
            // asks again; a picture already shown is kept (`load`).
            .task(id: PictureTaskKey(request: request, hub: app.hub.map { ObjectIdentifier($0) })) { await load() }
    }

    @ViewBuilder private var placeholder: some View {
        VStack(spacing: 4) {
            LineIcon(name: ModelThumbnail.icon(for: request.kind), size: min(26, width * 0.5), stroke: 1.5,
                     color: Theme.muted.opacity(0.8))
            if width >= Self.roomForReason, let text = drawing ?? shortReason ?? reason {
                Text(text).font(.ppCaption).foregroundStyle(Theme.muted)
                    .multilineTextAlignment(.center).lineLimit(5).minimumScaleFactor(0.8)
                    .padding(.horizontal, 8)
                    .accessibilityIdentifier("filePictureReason")
            }
        }
    }

    private var accessibilityText: String {
        if image != nil { return "Picture of the model" }
        if loading { return "Picture loading" }
        return "No picture. \(reason ?? "")"
    }

    private func load() async {
        let maxPixel = PictureSizing.maxPixel(points: max(width, tileHeight), scale: UIScreen.main.scale)
        let key = "\(request.url ?? "none")|\(request.identity ?? "")@\(maxPixel)"
        // NEVER BLANK A PICTURE ALREADY SHOWN for this same print: a status refresh re-runs this, and clearing first made
        // the tile flicker to the placeholder (and sometimes come back as a different picture). A different key is a
        // different print or file, and starts clean.
        let keeping = image != nil && shownKey == key
        if !keeping { image = nil; source = nil; shownKey = nil }
        reason = nil; drawing = nil
        loading = !keeping
        // Cancellation means a NEWER load took over (the tile's address changed); it owns `loading` now.
        defer { if !Task.isCancelled { loading = false } }
        guard let url = request.url else { setReason(request.whyNone); return }
        // Memory first, then the disk cache -- read and decoded OFF the main thread (review A6).
        let hit = request.cacheable && !keeping ? await PictureMemo.shared.get(key) : nil
        if Task.isCancelled { return }
        if let hit {
            image = hit.image; source = hit.source; shownKey = key
            // A picture read back from DISK (an earlier app run) is shown at once and still asked for, because the file
            // behind the same address may have changed since. Only a picture already in memory this run is final.
            if !request.revalidates && !hit.fromDisk { return }
        } else if keeping, !request.revalidates { return }
        guard let real = fetch ?? app.hub.map({ hub in { try await hub.printPicture(urlString: $0) } }) else {
            if image == nil { setReason("Connect your hub to see pictures.") }; return
        }
        let asks = PictureFaultInjection.Asks()
        let ask: (String) async throws -> HubPicture = { url in
            try PictureFaultInjection.failIfAsked(url, asks)
            return try await real(url)
        }
        // A shown picture survives a transient failure or an empty answer; only a NEW picture replaces it.
        func show(_ img: UIImage, _ src: HubPicture.Source?) {
            if request.cacheable { PictureMemo.shared.set(key, PictureMemo.Entry(image: img, source: src)) }
            image = img; source = src; shownKey = key; setReason(nil)
        }
        do {
            let pic = try await loadPatiently(url, ask: ask)
            // THE CAMERA IS NEVER A TILE'S PICTURE. The hub no longer sends one; an older hub that still does is answered with the
            // neutral placeholder rather than a photo of a plate.
            guard ModelPictureRule.isModelPicture(pic.source) else {
                if image == nil { setReason(ModelPictureRule.noModelSentence) }
                return
            }
            guard let img = await PictureSizing.downsampleOffMain(pic.data, maxPixel: maxPixel) else {
                if image == nil { setReason("The hub sent something that is not a picture.") }; return
            }
            if Task.isCancelled { return }
            show(img, pic.source)
        } catch let missing as PictureMissing {
            if image == nil { setReason(missing.reason) }
        } catch {
            if Task.isCancelled { return }
            if let fb = request.fallbackUrl, fb != url, let pic = try? await ask(fb),
               let img = await PictureSizing.downsampleOffMain(pic.data, maxPixel: maxPixel) {
                show(img, pic.source)
                return
            }
            if image == nil { setReason("The hub could not give a picture just now.") }
            // IT TRIES AGAIN BY ITSELF (complaint, docs/ACTIONS.md user.pic.failed-retries): a picture whose request failed (the hub
            // was busy, the Wi-Fi blinked) used to stay blank until the screen was opened again. It is asked again, waiting longer
            // each time, for as long as this tile is on screen and still has no picture. A file the hub says has NO picture
            // (`PictureMissing`, above) is not asked again: that answer will not change.
            for wait in Self.retryAfterFailure {
                try? await Task.sleep(nanoseconds: wait)
                if Task.isCancelled || image != nil { return }
                guard let pic = try? await loadPatiently(url, ask: ask), ModelPictureRule.isModelPicture(pic.source),
                      let img = await PictureSizing.downsampleOffMain(pic.data, maxPixel: maxPixel) else { continue }
                if Task.isCancelled { return }
                show(img, pic.source)
                return
            }
        }
    }

    /// How long to wait before each new try after a failed picture request: quick at first, then backing off, about two
    /// minutes in all, so a hub that is briefly away is caught and a hub that is gone is not asked forever.
    static let retryAfterFailure: [UInt64] = [2, 4, 8, 15, 30, 60].map { UInt64($0) * 1_000_000_000 }

    /// The big picture on a sheet or detail screen, and a running print's picture, go to the front of the queue: they are
    /// what the customer is looking at. The file sheet's picture stayed grey, and the Jobs "Printing now" row blank, while
    /// list tiles behind them took every slot.
    private var urgent: Bool { request.revalidates || width >= Self.roomForReason }

    private func loadPatiently(_ url: String, ask: @escaping (String) async throws -> HubPicture) async throws -> HubPicture {
        try await PictureGate.shared.run(urgent: urgent) {
            var result: HubPicture?
            let data = try await PictureRetry.fetch({
                let p = try await ask(url); result = p; return p.data
            }, onDrawing: { drawing = $0 })
            return result ?? HubPicture(data: data, source: nil)
        }
    }

    /// The large rendition of this picture for the full-screen viewer, or nil (the viewer then keeps the tile's picture).
    private func loadLarge() async -> UIImage? {
        guard let url = request.url, let large = ModelPictureRule.largeAddress(url) else { return nil }
        guard let ask = fetch ?? app.hub.map({ hub in { try await hub.printPicture(urlString: $0) } }) else { return nil }
        guard let pic = try? await loadPatiently(large, ask: ask), ModelPictureRule.isModelPicture(pic.source) else { return nil }
        return await PictureSizing.downsampleOffMain(pic.data, maxPixel: 2048)
    }

    private func setReason(_ r: String?) {
        reason = r
        onReason?(r)
    }
}

/// THE CAMERA NEVER STANDS IN FOR THE MODEL, decided in one pure place.
enum ModelPictureRule {
    /// False for a camera frame. `nil` (an older hub that does not say) is treated as the model's picture, as it always was.
    static func isModelPicture(_ source: HubPicture.Source?) -> Bool { source != .camera }

    static let noModelSentence = "There is no picture of this model: the file is no longer on the printer or on this Mac."

    /// The same address asking for the large rendition, or nil when the address has no size to change.
    static func largeAddress(_ url: String) -> String? {
        url.contains("size=small") ? url.replacingOccurrences(of: "size=small", with: "size=large") : nil
    }
}

/// Opens the tile full screen when it shows a picture.
private struct OpensTile: ViewModifier {
    let enabled: Bool
    let image: UIImage?
    let title: String?
    let model: ModelViewRequest?
    let expandsOnRotate: Bool
    let reload: @MainActor () async -> UIImage?
    var resolveModel: (@MainActor () async -> ModelViewRequest?)? = nil

    func body(content: Content) -> some View {
        if enabled {
            content.opensFullScreen(image: image, title: title, model: model, reload: reload, expandsOnRotate: expandsOnRotate,
                                    resolveModel: resolveModel)
        } else {
            content
        }
    }
}

// MARK: - Sizing and memory

enum PictureSizing {
    /// How many pixels on its longest side a picture needs to look sharp in a tile `points` wide. 1.25 for a little
    /// headroom, never below 64 and never above 1024 (a detail screen's worth).
    static func maxPixel(points: CGFloat, scale: CGFloat) -> Int {
        min(1024, max(64, Int((points * scale * 1.25).rounded(.up))))
    }

    /// `downsample`, run OFF THE MAIN THREAD (review A5). The tiles called it on the main thread as each picture
    /// arrived, so a list hitched every time one landed and the full-screen picture (2048 px) stalled the tap.
    static func downsampleOffMain(_ data: Data, maxPixel: Int) async -> UIImage? {
        await Task.detached(priority: .userInitiated) { downsample(data, maxPixel: maxPixel) }.value
    }

    /// Decode straight to `maxPixel`, so a 500 KB render never exists as a full-size bitmap on a list screen.
    /// Synchronous: from a screen, use `downsampleOffMain`.
    static func downsample(_ data: Data, maxPixel: Int) -> UIImage? {
        let opts: [CFString: Any] = [kCGImageSourceShouldCache: false]
        guard let src = CGImageSourceCreateWithData(data as CFData, opts as CFDictionary) else { return nil }
        let thumb: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel,
        ]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, thumb as CFDictionary) else { return nil }
        return UIImage(cgImage: cg)
    }
}

/// The decoded, already-small pictures and which kind each is. Backed by `ImageCache` (byte budget, emptied on
/// background and memory warnings); the kind is a few bytes beside it.
final class PictureMemo: @unchecked Sendable {
    static let shared = PictureMemo()
    struct Entry {
        var image: UIImage
        var source: HubPicture.Source?
        /// Read back from `PictureDiskCache` rather than from memory: shown, and then asked for again.
        var fromDisk = false
    }
    private let lock = NSLock()
    private var kinds: [String: HubPicture.Source?] = [:]
    private var order: [String] = []
    private let maxKinds = 1024
    /// Pictures read back from disk that no fetch has confirmed yet this run: EVERY tile that shows one asks again,
    /// not only the first (review), until a fetch succeeds and `set` clears it.
    private var unconfirmed: Set<String> = []
    let disk: PictureDiskCache?

    init(disk: PictureDiskCache? = PictureDiskCache.shared) { self.disk = disk }

    /// The picture from memory, else from disk. ASYNC ON PURPOSE (review A6): it used to be synchronous and was called
    /// from the tile's main-actor `load`, and every return to the app empties the memory cache, so every tile on Jobs
    /// and Files then read its file and decoded its PNG on the main thread. The disk half now runs on a background
    /// thread; the memory half is a dictionary lookup.
    func get(_ key: String) async -> Entry? {
        if let img = ImageCache.shared.image(for: key) {
            lock.lock(); defer { lock.unlock() }
            return Entry(image: img, source: kinds[key] ?? nil, fromDisk: unconfirmed.contains(key))
        }
        guard let disk else { return nil }
        guard var e = await Task.detached(priority: .userInitiated, operation: { disk.get(key) }).value else { return nil }
        e.fromDisk = true
        remember(key, e)
        lock.lock(); unconfirmed.insert(key); lock.unlock()
        return e
    }

    func set(_ key: String, _ e: Entry) {
        remember(key, e)
        lock.lock(); unconfirmed.remove(key); lock.unlock()
        disk?.set(key, e)
    }

    private func remember(_ key: String, _ e: Entry) {
        ImageCache.shared.set(e.image, for: key)
        lock.lock(); defer { lock.unlock() }
        if kinds[key] == nil { order.append(key) }
        kinds[key] = .some(e.source)
        while order.count > maxKinds { kinds.removeValue(forKey: order.removeFirst()) }
    }
}

/// The small, already-decoded tiles, kept in the app's Caches folder so a tile has its picture the moment it appears, even
/// after iOS emptied `ImageCache` (it does on every trip to the background) or the app was relaunched. Thumbnails stayed
/// grey for seconds each time a screen opened, because every picture was asked for again through the relay. Every picture
/// read from here is still asked for again (`Entry.fromDisk`), so a changed file replaces it; this only removes the wait.
/// Caches is the folder iOS may empty when space is short, which costs only that wait. Off under unit tests unless a test
/// makes its own, so no test sees another run's pictures.
final class PictureDiskCache: @unchecked Sendable {
    static let shared: PictureDiskCache? =
        ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] == nil ? PictureDiskCache() : nil
    static let maxBytes = 40 * 1024 * 1024

    let dir: URL
    private let queue = DispatchQueue(label: "PictureDiskCache", qos: .utility)
    /// Told, on every read, whether it ran on the main thread. Tests only.
    var onRead: ((Bool) -> Void)?

    init(dir: URL? = nil) {
        self.dir = dir ?? FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("FilePictures", isDirectory: true)
        try? FileManager.default.createDirectory(at: self.dir, withIntermediateDirectories: true)
    }

    private func file(_ key: String) -> URL {
        // FNV-1a, 64-bit: a stable file name for any key, with no CryptoKit dependency for a cache.
        var h: UInt64 = 0xcbf29ce484222325
        for b in key.utf8 { h = (h ^ UInt64(b)) &* 0x100000001b3 }
        return dir.appendingPathComponent(String(h, radix: 16) + ".pic")
    }

    /// The file is the source's name, a newline, then the PNG, so the camera mark survives a relaunch too. A file
    /// written for a different key that collided is told apart by the key stored after the source.
    func get(_ key: String) -> PictureMemo.Entry? {
        onRead?(Thread.isMainThread)
        guard let data = try? Data(contentsOf: file(key)),
              let nl1 = data.firstIndex(of: 0x0A),
              let nl2 = data[(nl1 + 1)...].firstIndex(of: 0x0A),
              String(decoding: data[(nl1 + 1)..<nl2], as: UTF8.self) == key,
              let png = UIImage(data: data[(nl2 + 1)...]) else { return nil }
        // Decoded here, where the read happened (off the main thread via `PictureMemo.get`), not at first draw.
        let img = png.preparingForDisplay() ?? png
        let src = HubPicture.Source(rawValue: String(decoding: data[..<nl1], as: UTF8.self))
        return PictureMemo.Entry(image: img, source: src)
    }

    func set(_ key: String, _ e: PictureMemo.Entry) {
        let url = file(key), dir = dir
        let image = e.image, source = e.source?.rawValue ?? ""
        queue.async {
            guard let png = image.pngData() else { return }
            var out = Data(source.utf8); out.append(0x0A)
            out.append(Data(key.utf8)); out.append(0x0A)
            out.append(png)
            try? out.write(to: url, options: .atomic)
            Self.trim(dir)
        }
    }

    /// Wait for writes in flight (tests).
    func flush() { queue.sync {} }

    /// Empty the folder (`--reset-ui-state`). Waits for writes in flight first, so none lands after it.
    func removeAll() {
        queue.sync {
            let files = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
            for f in files { try? FileManager.default.removeItem(at: f) }
        }
    }

    private static func trim(_ dir: URL) {
        let keys: [URLResourceKey] = [.contentModificationDateKey, .fileSizeKey]
        guard let files = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys) else { return }
        let rows = files.compactMap { u -> (URL, Date, Int)? in
            guard let v = try? u.resourceValues(forKeys: Set(keys)) else { return nil }
            return (u, v.contentModificationDate ?? .distantPast, v.fileSize ?? 0)
        }.sorted { $0.1 > $1.1 }
        var total = 0
        for (u, _, size) in rows {
            total += size
            if total > maxBytes { try? FileManager.default.removeItem(at: u) }
        }
    }
}

/// At most `limit` pictures in flight. A history of 47 rows scrolled quickly would otherwise open 47 requests at once,
/// each a sealed round trip through the relay.
actor PictureGate {
    static let shared = PictureGate(limit: 4)
    let limit: Int
    private var running = 0
    private var waiting: [(urgent: Bool, go: CheckedContinuation<Void, Never>)] = []
    init(limit: Int) { self.limit = limit }
    private(set) var peak = 0

    /// How far past `limit` an urgent picture may go before it too waits (at the FRONT of the queue).
    static let urgentExtra = 2

    private func room(urgent: Bool) -> Bool { running < limit + (urgent ? Self.urgentExtra : 0) }

    /// `urgent`: the picture the customer is looking at (a sheet's or detail screen's, or a running print's). It may use
    /// `urgentExtra` slots beyond `limit`, and when even those are taken it waits ahead of every list tile. Ordinary
    /// tiles never hold more than `limit` between them.
    func run<T: Sendable>(urgent: Bool = false, _ work: @Sendable () async throws -> T) async throws -> T {
        if room(urgent: urgent) {
            running += 1
        } else {
            // The slot is HANDED OVER by `release` (which counts it), so nothing can slip in between.
            await withCheckedContinuation { c in
                if urgent {
                    let at = waiting.firstIndex { !$0.urgent } ?? waiting.count
                    waiting.insert((true, c), at: at)
                } else {
                    waiting.append((false, c))
                }
            }
        }
        peak = max(peak, running)
        defer { release() }
        return try await work()
    }

    private func release() {
        running -= 1
        if let i = waiting.firstIndex(where: { room(urgent: $0.urgent) }) {
            running += 1
            waiting.remove(at: i).go.resume()
        }
    }
}

/// Long-press-to-read-why, attached only when `enabled`. Kept out of `FilePicture.body` so that, when disabled, no
/// gesture exists on the tile at all. The gesture is SIMULTANEOUS and needs a held press, so a quick tap still reaches
/// the row's Button and opens the file.
private struct ExplainOnLongPress: ViewModifier {
    let enabled: Bool
    @Binding var showWhy: Bool
    let reason: String

    func body(content: Content) -> some View {
        if enabled {
            content
                .simultaneousGesture(LongPressGesture(minimumDuration: 0.5).onEnded { _ in showWhy = true })
                .popover(isPresented: $showWhy) {
                    Text(reason).font(.ppBody).foregroundStyle(Theme.text).padding(16).frame(maxWidth: 280)
                        // Wrap, never cut: on iOS 26 the popover sized to ONE line and ended the sentence "There is no picture of this mode…".
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("filePictureWhyText")
                        .presentationCompactAdaptation(.popover)
                }
        } else {
            content
        }
    }
}

/// The VoiceOver route to the reason. Only present while the tile has something to explain, so a tile that shows its
/// picture (or prints its reason) offers no empty action.
private struct ExplainAction: ViewModifier {
    let enabled: Bool
    @Binding var showWhy: Bool
    func body(content: Content) -> some View {
        if enabled {
            content.accessibilityAction(named: "Why is there no picture?") { showWhy = true }
        } else {
            content
        }
    }
}

/// THE SWEEP'S WAY TO MAKE A PICTURE REQUEST FAIL (DEBUG builds only, and only when a UI test asks):
/// `PP_INJECT_PICTURE_FAILURES=<n>` makes the first n picture requests of this run throw, as a hub that did not answer
/// would; `<text>:<n>` makes EACH TILE whose address contains <text> fail its own first n asks (one file, so other
/// pictures are untouched). Per tile, not per run: the printer page's own Files panel shows the same file with the same
/// address, and as a run-wide count it used up every failure before the Files screen the sweep checks was even opened,
/// so that tile showed its picture at once. Same kind of seam as `PP_INJECT_MAIN_STALL` (MainThreadWatchdog.swift). A
/// customer's app never fails one.
enum PictureFaultInjection {
    struct Injected: Error {}
    /// One tile load's asks, counted for the per-tile `<text>:<n>` form.
    final class Asks: @unchecked Sendable {
        fileprivate var count = 0
    }
    #if DEBUG
    private static let lock = NSLock()
    private static let spec: (match: String?, count: Int) = {
        let raw = ProcessInfo.processInfo.environment["PP_INJECT_PICTURE_FAILURES"] ?? ""
        if let i = raw.lastIndex(of: ":"), let n = Int(raw[raw.index(after: i)...]) { return (String(raw[..<i]), n) }
        return (nil, Int(raw) ?? 0)
    }()
    nonisolated(unsafe) private static var left: Int = spec.count
    static func failIfAsked(_ url: String, _ asks: Asks) throws {
        lock.lock(); defer { lock.unlock() }
        if let m = spec.match {
            guard url.contains(m), asks.count < spec.count else { return }
            asks.count += 1
            throw Injected()
        }
        guard left > 0 else { return }
        left -= 1
        throw Injected()
    }
    /// `PP_INJECT_RECORDING_FAILURES=<printer id>:<n>`: that printer's first n recording lists of this run fail as a hub
    /// that did not answer would, so the camera's "Can't load the recording" and its Try again can be seen with the hub up.
    /// (One printer: the Printers cards' own timelines must not use the failures up.)
    private static let recordingSpec: (printer: String, count: Int) = {
        let raw = ProcessInfo.processInfo.environment["PP_INJECT_RECORDING_FAILURES"] ?? ""
        guard let i = raw.lastIndex(of: ":"), let n = Int(raw[raw.index(after: i)...]) else { return ("", 0) }
        return (String(raw[..<i]), n)
    }()
    nonisolated(unsafe) private static var recordingsLeft: Int = recordingSpec.count
    static func failRecordingIfAsked(printerId: String) throws {
        lock.lock(); defer { lock.unlock() }
        guard recordingsLeft > 0, printerId == recordingSpec.printer else { return }
        recordingsLeft -= 1
        throw HubError.transport("The hub did not answer.")
    }
    #else
    @inline(__always) static func failIfAsked(_ url: String, _ asks: Asks) throws {}
    @inline(__always) static func failRecordingIfAsked(printerId: String) throws {}
    #endif
}
