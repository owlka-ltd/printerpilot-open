#if DEBUG
import Foundation

/// UI-test fixtures: launch arguments that drop an item in the inbox through the real `InboxStore`, so
/// a test exercises the same read path a real share does. No network, no real model, no site.
enum InboxSeeds {
    static func apply(arguments: [String], to store: InboxStore) {
        let tmp = FileManager.default.temporaryDirectory
        func seedFile(_ name: String, title: String? = nil) {
            let src = tmp.appendingPathComponent("seed-\(UUID().uuidString)-\(name)")
            try? Data("fixture bytes, not a real model".utf8).write(to: src)
            defer { try? FileManager.default.removeItem(at: src) }
            var item = InboxItem(kind: .file, filename: name, title: title)
            item.sourceSite = nil
            _ = try? store.add(item, payload: src)
        }
        if arguments.contains("--seed-inbox-3mf") { seedFile("Owl nightlight L35.3mf") }
        if arguments.contains("--seed-inbox-stl") { seedFile("benchy.stl") }
        if arguments.contains("--seed-inbox-link") {
            let url = URL(string: "https://makerworld.com/en/models/1234567-owl-nightlight")!
            _ = try? store.add(ShareIntake.linkItem(url: url, title: "Owl nightlight with swappable ears",
                                                    author: "Example Maker", license: "CC BY-NC 4.0",
                                                    thumbnail: nil).withThumbnailForFixtures("mock://job/sv08-max"))
        }
    }
}

extension InboxItem {
    /// Fixtures only: a `mock://` thumbnail, which `ShareIntake` (https only) would refuse.
    func withThumbnailForFixtures(_ s: String) -> InboxItem { var c = self; c.thumbnailUrl = s; return c }
}
#endif
