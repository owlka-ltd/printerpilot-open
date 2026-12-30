import SwiftUI

/// Owlka-style approval card for a `428`: what will happen, why it is risky, and two buttons.
/// It is bound to the printer state it was issued for; if the printer changes, the hub
/// answers 409 on approval and nothing is sent.
struct ApprovalCardView: View {
    let approval: PrinterCommandModel.PendingApproval
    let printerName: String
    let onApprove: () -> Void
    let onDecline: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                LineIcon(name: .shield, size: 22, stroke: 1.9, color: Theme.warning)
                Text("Needs your OK").font(.ppCaptionSemi).foregroundStyle(Theme.warning)
                Spacer()
                Pill(text: printerName, icon: .printer, color: Theme.mark)
            }
            Text(approval.card.title)
                .font(.ppTitle).foregroundStyle(Theme.text)
                .accessibilityIdentifier("approvalTitle")

            section("What happens", approval.card.whatHappens)
            section("Why it is risky", approval.card.whyRisky, tint: Theme.danger)

            Text("This approval is only good for this printer, in its current state, for about a minute.")
                .font(.ppCaption).foregroundStyle(Theme.muted)

            VStack(spacing: 10) {
                Button("Do it", action: onApprove)
                    .ppPrimary()
                    .accessibilityIdentifier("approvalApprove")
                Button("Cancel", action: onDecline)
                    .ppSecondary()
                    .accessibilityIdentifier("approvalCancel")
            }
        }
        .padding(Theme.pad + 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        // no opaque background: the sheet is Liquid Glass
    }

    private func section(_ title: String, _ text: String, tint: Color = Theme.mark) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title.uppercased()).font(.ppMicro).tracking(0.8).foregroundStyle(tint)
            Text(text).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.surface)
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(Theme.border, lineWidth: 1)))
    }
}
