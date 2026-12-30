import ClaudeTabUI
import SwiftUI

/// The state of the picker's search and category filter, with no screen in it.
struct ShapeSection: Identifiable, Equatable {
    let category: ShapeCategory
    let shapes: [ShapeSpec]
    var id: String { category.id }
}

struct ShapePickerQuery: Equatable {
    var text = ""
    /// nil is "All".
    var category: String?

    enum Results: Equatable {
        /// Browsing: the shapes grouped under their categories, in the Mac's order.
        case sections([ShapeSection])
        /// Searching: one list, best match first.
        case matches([ShapeSpec])
    }

    var isSearching: Bool { !text.trimmingCharacters(in: .whitespaces).isEmpty }

    func results(in catalogue: ShapeCatalogue) -> Results {
        if isSearching {
            let hits = catalogue.search(text).filter { category == nil || $0.category == category }
            return .matches(hits)
        }
        let cats = catalogue.categories.filter { category == nil || $0.id == category }
        return .sections(cats.map { ShapeSection(category: $0, shapes: catalogue.shapes(in: $0.id)) }.filter { !$0.shapes.isEmpty })
    }
}

/// A browsable, searchable, categorised library of everything the Mac can start a design from. It draws from what the Mac
/// publishes and nothing else: a shape added there appears here.
struct ShapePickerView: View {
    @ObservedObject var library: ShapeLibrary
    let choose: (ShapeSpec) -> Void

    @State private var query = ShapePickerQuery()
    @FocusState private var searching: Bool
    private let recents = RecentShapes()

    var body: some View {
        VStack(spacing: 0) {
            searchField
            if let cat = library.catalogue { categoryChips(cat) }
            content
        }
        .ppScreen()
        .accessibilityElement(children: .contain)   // a container's identifier would otherwise be given to every child
        .accessibilityIdentifier("shapePicker")
    }

    // MARK: Search and filters

    private var searchField: some View {
        HStack(spacing: 8) {
            LineIcon(name: .search, size: 17, stroke: 2, color: Theme.muted)
            TextField(library.catalogue.map { "Search \($0.shapes.count) shapes" } ?? "Search shapes", text: $query.text)
                .font(.ppBody)
                .focused($searching)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .submitLabel(.search)
                .accessibilityIdentifier("shapeSearch")
            if !query.text.isEmpty {
                Button { query.text = "" } label: { LineIcon(name: .x, size: 14, stroke: 2.2, color: Theme.muted) }
                    .accessibilityLabel("Clear search")
                    .accessibilityIdentifier("shapeSearchClear")
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 11)
        .background(Capsule().fill(Theme.chartSurface))
        .padding(.horizontal, Theme.pad).padding(.top, 8).padding(.bottom, 6)
    }

    private func categoryChips(_ cat: ShapeCatalogue) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                chip(id: nil, name: "All", symbol: "square.grid.2x2", count: cat.shapes.count)
                ForEach(cat.categories) { c in chip(id: c.id, name: c.name, symbol: c.symbol, count: c.count) }
            }
            .padding(.horizontal, Theme.pad)
        }
        .padding(.bottom, 6)
    }

    private func chip(id: String?, name: String, symbol: String, count: Int) -> some View {
        let on = query.category == id
        return Button {
            withAnimation(.easeInOut(duration: 0.18)) { query.category = id }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: UIImage(systemName: symbol) != nil ? symbol : "cube").font(.system(size: 13, weight: .semibold))
                Text(name).font(.ppCaptionSemi)
                Text("\(count)").font(.ppMicro).opacity(0.7)
            }
            .foregroundStyle(on ? Theme.onMark : Theme.text)
            .padding(.horizontal, 12).padding(.vertical, 8)
            // a filter is a control: squared-off, and the chip tier when on (dark ink never on the vivid blue)
            .background(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).fill(on ? Theme.chip : Theme.chartSurface))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
        .accessibilityIdentifier("shapeCategory-\(id ?? "all")")
    }

    // MARK: Content

    @ViewBuilder private var content: some View {
        if let cat = library.catalogue {
            results(cat)
        } else {
            switch library.phase {
            case .outOfDate:
                MessageCard(icon: .workbench, title: "Your Mac needs updating",
                            message: "This version of PrinterPilot has a shape library, and the one running on your Mac does not yet. Update PrinterPilot on your Mac, then come back.")
                    .padding(Theme.pad).accessibilityIdentifier("shapesOutOfDate")
            case .failed(let why):
                VStack(spacing: 12) {
                    MessageCard(icon: .workbench, title: "Can't load the shapes", message: why)
                    Button("Try again") { Task { await library.load() } }.ppPrimary()
                }
                .padding(Theme.pad).accessibilityIdentifier("shapesFailed")
            default:
                VStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text("Loading the shape library…").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .frame(maxWidth: .infinity).padding(.top, 80)
                .accessibilityIdentifier("shapesLoading")
            }
        }
    }

    private func results(_ cat: ShapeCatalogue) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 18) {
                switch query.results(in: cat) {
                case .matches(let hits):
                    if hits.isEmpty { noMatches(cat) }
                    else {
                        Text(hits.count == 1 ? "1 shape" : "\(hits.count) shapes").font(.ppMicro).tracking(0.8)
                            .foregroundStyle(Theme.muted).accessibilityIdentifier("shapeCount")
                        grid(hits, showCategory: true, cat)
                    }
                case .sections(let sections):
                    if query.category == nil, !recentSpecs(cat).isEmpty {
                        section(title: "Recently used", subtitle: nil, symbol: "clock") { grid(recentSpecs(cat), showCategory: false, cat) }
                    }
                    ForEach(sections) { s in
                        section(title: s.category.name, subtitle: s.category.blurb, symbol: s.category.symbol) {
                            grid(s.shapes, showCategory: false, cat)
                        }
                    }
                }
                footer
            }
            .padding(.horizontal, Theme.pad).padding(.bottom, 24).padding(.top, 4)
        }
        .scrollDismissesKeyboard(.immediately)
    }

    private func recentSpecs(_ cat: ShapeCatalogue) -> [ShapeSpec] { recents.ids.compactMap(cat.spec) }

    private func section<C: View>(title: String, subtitle: String?, symbol: String, @ViewBuilder _ body: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Image(systemName: UIImage(systemName: symbol) != nil ? symbol : "cube").font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(Theme.markStrong)
                Text(title).font(.ppHeadline).foregroundStyle(Theme.text)
            }
            .accessibilityElement(children: .combine).accessibilityAddTraits(.isHeader)
            if let subtitle { Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted) }
            body()
        }
    }

    private func grid(_ shapes: [ShapeSpec], showCategory: Bool, _ cat: ShapeCatalogue) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 104, maximum: 170), spacing: 10, alignment: .top)], spacing: 12) {
            ForEach(shapes) { s in
                Button { searching = false; choose(s) } label: {
                    ShapeTile(spec: s, image: library.image(for: s.id), symbol: symbol(for: s, cat),
                              categoryName: showCategory ? cat.categories.first { $0.id == s.category }?.name : nil)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("shapeTile-\(s.id)")
            }
        }
        // NO `.id(library.pictureCount)` here (removed). It rebuilt the whole grid, every tile a new view, each time one of
        // the 89 pictures arrived, so for the first seconds after the picker opened a tile could be torn down between the
        // finger going down and coming up and the tap did nothing (the iPhone sweep's tap on the Box tile crashed on
        // exactly that: the tile it had found had no frame by the time the touch was sent). It was never needed for the
        // redraw: this view observes `library`, `pictureCount` is published, and each tile is handed its picture from
        // `library.image(for:)` on every redraw.
    }

    private func symbol(for s: ShapeSpec, _ cat: ShapeCatalogue) -> String {
        let name = cat.categories.first { $0.id == s.category }?.symbol ?? "cube"
        return UIImage(systemName: name) != nil ? name : "cube"
    }

    private func noMatches(_ cat: ShapeCatalogue) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("No shape matches “\(query.text)”.").font(.ppBodyMedium).foregroundStyle(Theme.text)
            Text("Try a simpler word, like “gear”, “box”, “hook” or “vase”, or browse a category.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
            Button("Clear search") { query.text = "" }.ppPrimary()
        }
        .padding(.top, 30)
        .accessibilityIdentifier("shapesNoMatch")
    }

    @ViewBuilder private var footer: some View {
        if library.picturesPending > 0 {
            HStack(spacing: 8) {
                ProgressView().scaleEffect(0.8).tint(Theme.mark)
                Text("Drawing pictures of the shapes. \(library.picturesPending) to go.").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .padding(.top, 6)
            .accessibilityIdentifier("shapePicturesPending")
        }
    }
}

/// One shape in the grid: its picture, drawn from the real model, and its name.
struct ShapeTile: View {
    let spec: ShapeSpec
    let image: UIImage?
    let symbol: String
    var categoryName: String?

    var body: some View {
        VStack(spacing: 6) {
            ZStack(alignment: .topTrailing) {
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .fill(LinearGradient(colors: [Theme.surface, Theme.chartSurface], startPoint: .top, endPoint: .bottom))
                if let image {
                    Image(uiImage: image).resizable().scaledToFit().padding(8)
                        .transition(.opacity)
                } else {
                    Image(systemName: symbol).font(.system(size: 28, weight: .light)).foregroundStyle(Theme.muted.opacity(0.55))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                if spec.isSketch {
                    Image(systemName: "pencil.tip").font(.system(size: 10, weight: .bold)).foregroundStyle(Theme.onMark)
                        .padding(5).background(Circle().fill(Theme.chip)).padding(7)
                }
            }
            .aspectRatio(1, contentMode: .fit)
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.border, lineWidth: 1))
            Text(spec.name).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                .multilineTextAlignment(.center).lineLimit(2).minimumScaleFactor(0.85)
                .frame(maxWidth: .infinity, minHeight: 30, alignment: .top)
            if let categoryName {
                Text(categoryName).font(.ppMicro).foregroundStyle(Theme.muted).lineLimit(1).offset(y: -4)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(spec.name). \(spec.blurb)")
        .accessibilityAddTraits(.isButton)
    }
}
