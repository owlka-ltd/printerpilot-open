import SwiftUI
import UIKit

/// The sheet shown when a model arrives. It asks nothing yet (SPEC-ADAPT-FLOW section 2, step 1): it says
/// what came in, where from, and what we do and do not know, and offers one action.
struct ArrivalSheet: View {
    @EnvironmentObject private var arrivals: ArrivalsModel
    let item: InboxItem
    @State private var detent: PresentationDetent = .medium

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header
                switch arrivals.phase {
                case .added(let inspection): addedBody(inspection)
                default: reviewBody
                }
            }
            .padding(Theme.pad)
            .padding(.top, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        // Full height: every line is shown whole, never clipped with an ellipsis.
        // SIZED TO THE CONTENT, NOT TO THE SCREEN. This was `[.large]`, so a sheet with
        // four lines in it opened full-height with two thirds empty — which reads as
        // something failing to load rather than as a short, confident message.
        // `.medium` first, `.large` still available for a long licence or a long title.
        .presentationDetents([.medium, .large], selection: $detent)
        // The offer and the plan card need the room; the short "what I know" message does not.
        .onChange(of: arrivals.phase) { _, phase in
            if case .added = phase, arrivals.adaptFlow != nil { detent = .large }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("arrivalSheet")
    }

    // MARK: Pieces

    private var header: some View {
        HStack(alignment: .top, spacing: 12) {
            RemoteThumbnail(urlString: item.thumbnailUrl)
                .frame(width: 72, height: 72)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            VStack(alignment: .leading, spacing: 4) {
                Text(item.displayName).font(.ppTitle).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("arrivalName")
                Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("arrivalSource")
            }
        }
    }

    private var subtitle: String {
        var parts: [String] = []
        if let s = item.sourceSite { parts.append(s) } else if item.kind == .file { parts.append("A file you shared") }
        if let by = item.author { parts.append("by \(by)") }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private var reviewBody: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text("WHAT I KNOW").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                ForEach(ArrivalCopy.known(for: item), id: \.self) { Text($0).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true) }
                Text("WHAT I DON'T").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted).padding(.top, 4)
                ForEach(ArrivalCopy.unknown(for: item), id: \.self) { Text($0).font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("arrivalKnown")

        if case .failed(let message) = arrivals.phase {
            Text(message).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("arrivalError")
        }

        VStack(spacing: 10) {
            Button {
                Task { await arrivals.add(item) }
            } label: {
                HStack {
                    if arrivals.phase == .adding { ProgressView().tint(Theme.onMark) }
                    Text(arrivals.phase == .adding ? "Adding..." : "Add to Library")
                }
            }
            .ppPrimary()
            .disabled(arrivals.phase == .adding)
            .accessibilityIdentifier("arrivalAddButton")

            Button("Not now") { arrivals.notNow() }
                .ppSecondary()
                .accessibilityIdentifier("arrivalNotNowButton")
        }
    }

    @ViewBuilder private func addedBody(_ inspection: String?) -> some View {
        Card(padding: 14) {
            Text("Added to your Library.").font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("arrivalAddedLine")
        }
        // The model that just arrived is a file on screen: slicer settings and CAD options, one tap, before anything is prepared.
        // A bookmark (a link, no file yet) has no model; the bar is drawn only for something that arrived as a file.
        if item.kind == .file, let entry = arrivals.addedEntry {
            FileToolsBar(source: FileToolsRoute.source(path: entry.path, name: entry.name), name: entry.name)
            // HOW MANY FIT on each of his printers, now that the file is on the hub to be counted.
            if let path = entry.path {
                FitsSummaryView(path: path, name: entry.name)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        if let flow = arrivals.adaptFlow {
            // The offer, the one click, the plan card (SPEC-ADAPT-FLOW section 2). "Leave it alone" closes the sheet.
            AdaptFlowWithTools(model: flow, onLeave: { arrivals.finish() })
            if !flow.isOfferingOrWorking {
                Button("Done") { arrivals.finish() }
                    .ppSecondary()
                    .accessibilityIdentifier("arrivalDoneButton")
            }
        } else {
            Button("Done") { arrivals.finish() }
                .ppPrimary()
                .accessibilityIdentifier("arrivalDoneButton")
        }
    }
}

/// The words, in one place, so the honesty of the sheet is testable.
enum ArrivalCopy {
    static func known(for item: InboxItem) -> [String] {
        switch item.kind {
        case .link:
            let site = item.sourceSite ?? "a web page"
            // "Nothing has been downloaded" was literally untrue: the sheet fetches the page's own thumbnail to
            // show it, before the customer decides. The picture is on screen, so claiming nothing was fetched is
            // a claim the code does not support — and this sheet's whole job is being honest about what we know
            // and what we have done (review). The picture clause only holds when there IS a picture: a link
            // opened through `printerpilot://import` has no thumbnail, and claiming one is the same untruth a
            // third time.
            let hasPicture = item.thumbnailUrl != nil
            return ["A link to a page on \(site). No model file has been downloaded" + (hasPicture ? " — only the picture above." : "."),
                    "Adding it saves a bookmark: the address, title, author, licence" + (hasPicture ? " and picture" : "") + ". Not a copy of the page."]
        case .file:
            switch item.fileExtension {
            case "3mf": return ["A 3MF project file. These usually record which printer they were prepared for, and I can read that once it's in your Library."]
            case "stl": return ["An STL file: a bare 3D shape."]
            case "step", "stp": return ["A STEP file: a bare 3D shape for CAD."]
            case "gcode": return ["A G-code file: already sliced, for one specific printer."]
            case "zip": return ["A zip file. It may hold one model or several."]
            default: return ["A file you shared."]
            }
        }
    }

    static func unknown(for item: InboxItem) -> [String] {
        switch item.kind {
        case .link:
            var out = ["Which file you will download from it, and which printer that file was prepared for."]
            if item.license == nil { out.append("The licence, so check the page before you sell prints of it.") }
            return out
        case .file:
            switch item.fileExtension {
            case "stl", "step", "stp":
                return ["Where it came from or what it was prepared for. An STL carries no printer, colours or settings, so there is nothing for me to read.",
                        "The licence, so check the page before you sell prints of it."]
            case "gcode":
                return ["I can keep it, but I can't re-prepare G-code for a different printer.", "The licence, so check the page before you sell prints of it."]
            case "zip": return ["What is inside until it's added.", "The licence, so check the page before you sell prints of it."]
            default: return ["Which printer it was prepared for, until I read it.", "The licence, so check the page before you sell prints of it."]
            }
        }
    }
}

/// A picture the page offered. `https` is fetched with a plain, cookie-less session and NEVER through
/// the hub client, which would attach the hub's bearer token to a third party's address. `mock://` is
/// for fixtures and goes through the hub. Anything else shows the placeholder.
struct RemoteThumbnail: View {
    let urlString: String?
    /// Told whether a picture arrived (true) or the address gave none (false). Not called when there is no address.
    var onResult: ((Bool) -> Void)? = nil
    /// Tests only: answers instead of the network.
    var fetch: ((URL) async -> Data?)? = nil
    @EnvironmentObject private var app: AppModel
    @State private var image: UIImage?

    var body: some View {
        Theme.chartSurface
            .overlay {
                if let image {
                    Image(uiImage: image).resizable().aspectRatio(contentMode: .fill)
                } else {
                    LineIcon(name: .workbench, size: 26, stroke: 1.5, color: Theme.muted.opacity(0.8))
                }
            }
            .clipped()
            .opensFullScreen(image: image)
            .task(id: urlString) { await load() }
    }

    private func load() async {
        guard let urlString, let url = URL(string: urlString) else { return }
        if let fetch {
            image = (await fetch(url)).flatMap { UIImage(data: $0) }
            onResult?(image != nil)
            return
        }
        defer { onResult?(image != nil) }
        switch url.scheme?.lowercased() {
        case "mock":
            if let data = try? await app.hub?.imageData(urlString: urlString) { image = UIImage(data: data) }
        case "https":
            let cfg = URLSessionConfiguration.ephemeral
            cfg.httpCookieStorage = nil
            cfg.timeoutIntervalForRequest = 10
            if let (data, resp) = try? await URLSession(configuration: cfg).data(from: url),
               (resp as? HTTPURLResponse)?.statusCode == 200, data.count < 5_000_000 { image = UIImage(data: data) }
        default: break
        }
    }
}
