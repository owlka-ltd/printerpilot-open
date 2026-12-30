import SwiftUI

/// "Start from a basic shape": the shapes, immediately, with nothing behind them.
///
/// He is right, and the old arrangement was the contradiction his two doors were meant to end: the row said
/// "start something new" and opened a LIST OF OLD THINGS, with the shapes presented on top of it. A customer
/// with no designs yet landed on an empty state they had not asked to see. The designs list is now its own row
/// behind the second door, where a thing you already made belongs.
///
/// This owns the `DesignModel` and `ShapeLibrary` that `NewDesignSheet` needs, so the shapes can be reached
/// without standing up the screen that lists designs.
///
/// **IT STAYS POINTED AT `NewDesignSheet`, AND THAT IS A CORRECTION OF MY OWN FIRST CUT ** The user asked for several
/// shapes -- -- and my first attempt routed this door straight at the CAD step list, which does hold several. It also
/// silently gave up everything the one-shape screen does that the step list cannot:
///
/// * the **live 3D preview** that rebuilds as you drag a setting (`ShapePreviewDriver`, `/v1/cad/preview`),
/// * the **Mac refusing a setting in words while you type it** (`previewRefused`), rather than after a build,
/// * the **sketch pad** and its self-intersection check for the `draw_*` shapes,
/// * per-setting reset.
///
/// The step list has none of those by design: `/v1/cad/preview` builds ONE catalogue shape, so a list of steps
/// has no preview cheaper than a real build (`CadWorkbenchModel`). Five `ShapeLibraryUITests` encode exactly
/// those four things, and they were the ones that caught it.
///
/// So the second shape is reached from the FIRST shape's screen instead ("Add another shape" in
/// `ShapeEditorView`), which carries the shape you have just set up into the step list as its first step. One
/// shape keeps its preview; several shapes get the surface that can hold them. Nothing had to be given up.
struct ShapesFirstSheet: View {
    private let hub: () -> HubAPI?
    @StateObject private var model: DesignModel
    @StateObject private var library: ShapeLibrary
    @Environment(\.dismiss) private var dismiss
    /// What was just built, so the customer sees it rather than being dropped back on the Make tab.
    @State private var justBuilt: CadRevision?

    init(hub: @escaping () -> HubAPI?) {
        self.hub = hub
        _model = StateObject(wrappedValue: DesignModel(hub: hub))
        _library = StateObject(wrappedValue: ShapeLibrary(hub: hub))
    }

    var body: some View {
        NewDesignSheet(model: model, library: library, hub: hub) { built in
            // SHOW IT. This used to store the result and dismiss the sheet, and nothing ever read `justBuilt`, so a
            // customer who built a shape was dropped back on the Make tab with no result, though the comment above
            // said otherwise. The result goes up over the editor, as `DesignView` does it, and closing it closes the
            // whole flow.
            justBuilt = built
        }
        .accessibilityIdentifier("shapesFirstSheet")
        .sheet(item: $justBuilt, onDismiss: { dismiss() }) { rev in
            NavigationStack { DesignResultView(revision: rev, hub: hub) }
        }
    }
}
