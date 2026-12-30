import Foundation

/// What "Remove printer" will delete and keep, spelled out before the user confirms.
struct RemovalPlan: Equatable {
    struct Item: Equatable, Identifiable {
        var id: String { title }
        var title: String
        var detail: String
    }

    var willDelete: [Item]
    var willKeep: [Item]

    static func make(printerName: String, recordings: [Recording], keepHistory: Bool) -> RemovalPlan {
        let frames = recordings.reduce(0) { $0 + $1.frames }
        let credentials = Item(
            title: "Pairing details",
            detail: "The access code, key or password for \(printerName). Wiped from the hub's Keychain.")
        let recText = recordings.isEmpty
            ? "No recordings."
            : "\(recordings.count) recording\(recordings.count == 1 ? "" : "s"), \(frames.formatted()) camera frames."
        let recordingsItem = Item(title: "Camera recordings", detail: recText)
        let historyItem = Item(
            title: "Print history",
            detail: recordings.isEmpty ? "No past prints." : "\(recordings.count) past print\(recordings.count == 1 ? "" : "s") with outcomes and flags.")

        if keepHistory {
            return RemovalPlan(willDelete: [credentials], willKeep: [recordingsItem, historyItem])
        }
        return RemovalPlan(willDelete: [credentials, recordingsItem, historyItem], willKeep: [])
    }
}
