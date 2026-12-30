import SwiftUI

/// THE PICTURE A PUSH CARRIED, ON ITS ROW (wave 3). The frame the hub froze at the event (the plate on camera, or the
/// model), as a 56 pt square. Tapping it opens it full size in the same viewer as every other picture in the app, and the
/// viewer's Close brings the row back as it was. It sits BESIDE the row's words and buttons; it never replaces them, and
/// never the printing card. While it loads, or if the hub no longer has it (pictures are kept a week), the square shows the
/// camera icon and does not open.
struct NoticeThumbnail: View {
    let url: String
    /// "Picture of A1 when this happened. Double-tap to open it full size."
    let label: String
    /// `noticePicture-<row or card id>`, for the sweep.
    let id: String
    var title: String? = nil
    /// Where it is drawn ("row", "card", "strip"), for the hosted render checks (`noticePicture-row`).
    var place: String = "row"

    var body: some View {
        HubImage(url: url, contentMode: .fill, placeholder: .camera, opens: true, openTitle: title)
            .frame(width: NoticeCardRules.thumbnailSide, height: NoticeCardRules.thumbnailSide)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(Theme.muted.opacity(0.25), lineWidth: 0.5))
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(label)
            .accessibilityAddTraits(.isButton)
            .accessibilityIdentifier("noticePicture-\(id)")
            .uiProbe("noticePicture-\(place)")
    }
}
