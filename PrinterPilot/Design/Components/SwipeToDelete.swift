import SwiftUI

/// A card you can swipe left to reveal ONE destructive action, inside an ordinary `ScrollView`.
///
/// WHY THIS EXISTS AT ALL. SwiftUI's own `.swipeActions` only works inside a `List`, and the Make tab is a
/// `ScrollView` of cards with several unrelated sections in it. Rebuilding that screen as a `List` to get one
/// gesture would change every row on it, so this is the smaller change: the gesture, and nothing else.
///
/// A SWIPE IS NEVER ALSO A TAP. The row's own buttons slide WITH the finger, so a swipe that started on one ("CAD
/// options", "3D view") ended with the finger still on it, and the button fired: swiping a folder row left opened its CAD
/// options over the list (seen in the iPhone sweep, `testLongPressRenamesAndSwipeAsksThenTrashes`). So the row's own
/// controls are switched off from the moment it moves until it is closed again, and a tap on an open row closes it, as a
/// Mail row does. The revealed button is drawn ABOVE the row, only as wide as the gap the row leaves, so a tap on it can
/// only ever be the button.
///
/// IT MUST NOT EAT THE SCROLL. The drag is `simultaneousGesture`, not `highPriorityGesture`, so the scroll view
/// still receives it: a vertical flick scrolls the page as before. A drag is only acted on once it has travelled
/// further sideways than down, which is what separates "swipe this row" from "scroll the page".
///
/// THE ACTION IS NOT TAKEN HERE. Revealing the button is not deleting: `action` runs when the button itself is
/// tapped, and the caller is expected to confirm before doing anything, because there is no undo.
struct SwipeToDelete<Content: View>: View {
    var title: String = "Delete"
    var identifier: String
    var action: () -> Void
    @ViewBuilder var content: Content

    /// How far the row slides, which is also the width of the button underneath it.
    static var reveal: CGFloat { 96 }
    /// A drag must travel this far before it counts as a swipe rather than a tap or the start of a scroll.
    static var slop: CGFloat { 18 }

    @State private var offset: CGFloat = 0
    @State private var settled: CGFloat = 0

    var body: some View {
        ZStack(alignment: .trailing) {
            content
                // Off while the row is moving or open: see "A SWIPE IS NEVER ALSO A TAP" above.
                .disabled(offset != 0)
                .overlay {
                    if settled != 0 {
                        Color.clear.contentShape(Rectangle()).onTapGesture { close() }.accessibilityHidden(true)
                    }
                }
                .offset(x: offset)
                .simultaneousGesture(
                    DragGesture(minimumDistance: Self.slop)
                        .onChanged { v in
                            // Sideways, or it is the page being scrolled.
                            guard abs(v.translation.width) > abs(v.translation.height) else { return }
                            offset = min(0, max(-Self.reveal, settled + v.translation.width))
                        }
                        .onEnded { v in
                            guard abs(v.translation.width) > abs(v.translation.height) else { return }
                            let open = (settled + v.translation.width) < -Self.reveal / 2
                            withAnimation(.easeOut(duration: 0.18)) {
                                settled = open ? -Self.reveal : 0
                                offset = settled
                            }
                        }
                )

            // On top of the row, and only as wide as the gap the row has left: it covers nothing the customer can
            // see, and it takes no taps at all until it is showing.
            Button(action: {
                close()
                action()
            }, label: {
                VStack(spacing: 4) {
                    LineIcon(name: .trash, size: 20, stroke: 1.8, color: .white)
                    Text(title).font(.ppCaptionSemi).foregroundStyle(.white)
                }
                .frame(width: Self.reveal)
                .frame(maxHeight: .infinity)
                .background(Theme.danger)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            })
            .buttonStyle(.plain)
            .frame(width: max(0, -offset), alignment: .trailing)
            .clipped()
            // Hidden from VoiceOver until it is actually revealed: an invisible destructive button that can be
            // activated by swiping through the rotor is a delete nobody asked for.
            .opacity(offset < -4 ? 1 : 0)
            .allowsHitTesting(offset < -4)
            .accessibilityHidden(offset > -4)
            .accessibilityIdentifier(identifier)
        }
        // VoiceOver cannot swipe. The same action is on the row as a custom action, so it is never the only way in.
        .accessibilityAction(named: Text(title)) { action() }
    }

    private func close() {
        withAnimation(.easeOut(duration: 0.18)) { offset = 0; settled = 0 }
    }
}
