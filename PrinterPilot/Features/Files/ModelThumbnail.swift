import SwiftUI

/// THE ICON FOR A MODEL FILE.
///
/// **This is the view every surface showing a file should use.** It is here, in `Features/Files`, because the file
/// list owns it, but nothing about it is specific to that screen: give it a path and a kind and it draws the right
/// thing. Adopting it on another screen is one line.
///
/// WHAT IT DRAWS, in order:
///   1. the picture the slicer embedded in the file, fetched from `GET /v1/files/thumbnail` through `HubImage`,
///      which already resolves, caches and retries hub pictures -- none of that is reimplemented here;
///   2. failing that, a line icon for the KIND of file it is, over the same tile.
///
/// There is NEVER a blank space, and that is the whole point. Two of the user's own 24 models carry no picture at all
/// (unsliced project 3MFs) and no STL ever can, so "no picture" is an ordinary state on a real Mac, not an error. A gap would
/// read as a broken app; a layers icon reads as "a model I haven't sliced".
///
/// It never shows a spinner. A list of 24 rows each flickering a progress view is worse than 24 tiles that fill
/// in; the tile and its icon are drawn immediately and the picture replaces the icon when it arrives.
struct ModelThumbnail: View {
    /// The file's path on the Mac. `nil` draws the kind icon alone, which is correct for a file the hub cannot
    /// reach (one still on the phone, say).
    let path: String?
    /// "3mf", "stl" or "gcode". Decides the fallback icon.
    var kind: String?
    /// False when this file's format cannot carry a picture, so no request is made at all. The listing says
    /// which (`PilotFile.hasThumbnail`); every STL row is spared a request that would 404.
    var mayHavePicture: Bool = true
    var size: CGFloat = 44
    var corner: CGFloat = 10
    /// A list row wants the small variant. A detail screen passes false and gets the full render.
    var small: Bool = true

    /// The hub's sentence while it is drawing this file's picture, nil otherwise. Shown only under a LARGE tile: a
    /// list row has no room for it and the tile fills in by itself when the picture is ready.
    @State private var drawing: String?
    private static let roomForCaption: CGFloat = 120

    var body: some View {
        VStack(spacing: 6) {
            HubImage(url: mayHavePicture ? ModelThumbnailURL.make(path: path, small: small) : nil,
                     contentMode: .fill,
                     placeholder: Self.icon(for: kind),
                     cached: true,
                     onDrawing: { drawing = $0 })
                .frame(width: size, height: size)
                .clipShape(RoundedRectangle(cornerRadius: corner, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: corner, style: .continuous)
                    .strokeBorder(Theme.muted.opacity(0.18), lineWidth: 1))
                .accessibilityHidden(true)      // the row's own name and detail already say what this is
            if size >= Self.roomForCaption, let drawing {
                Text(drawing).font(.ppCaption).foregroundStyle(Theme.muted)
                    .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelThumbnailDrawing")
            }
        }
    }

    /// The icon for a kind of file when there is no picture. `layers` for a sliced file -- that is what G-code
    /// is -- and `workbench` for a model that has not been through a slicer yet.
    static func icon(for kind: String?) -> IconName {
        switch kind?.lowercased() {
        case "gcode": return .layers
        case "stl", "3mf": return .workbench
        default: return .workbench
        }
    }
}
