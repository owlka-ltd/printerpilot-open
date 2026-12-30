import Foundation

/// Keeps the 3D view in step with the settings: ask the Mac for a light mesh whenever a number settles, and say plainly
/// when the Mac cannot build what is asked.
///
/// WHY IT IS BUILT THIS WAY
///  * DEBOUNCED. A slider emits dozens of values a second; the Mac builds one preview at a time. Only a value that has
///    held still for `debounce` is sent, and a newer value cancels an older one that is still on its way.
///  * THE LAST GOOD MODEL STAYS ON SCREEN. A refused setting ("a 20 mm hole leaves no wall") must not blank the view: the
///    model stays, the reason is shown on top of it, and the next good setting replaces it. A view that goes empty every
///    time a combination is impossible is a view that flickers while you drag through one.
///  * REMEMBERS. Dragging back to a size already seen is instant and asks nothing. The memory is small and per screen.
///  * THE MAC'S WORDS, UNCHANGED. A refusal is the hub's own sentence. The app never invents a reason, because the hub is
///    the only one that knows why a shape will not build.
@MainActor
final class ShapePreviewDriver: ObservableObject {
    enum State: Equatable {
        case idle
        /// A request is on its way (or waiting for the value to settle). `current` is still the last good model.
        case working
        case ready
        /// The Mac understood and said no, in words. Fixable by changing a setting.
        case refused(String)
        /// Something other than a refusal: no connection, engine missing. The last good model stays.
        case failed(String)
    }

    @Published private(set) var state: State = .idle
    @Published private(set) var current: ShapePreview?
    /// The key of the settings `current` was built from, so a screen can tell whether what it shows is what is selected.
    @Published private(set) var currentKey: String?

    private let hub: () -> HubAPI?
    private let debounce: UInt64
    private var task: Task<Void, Never>?
    private var memory: [String: ShapePreview] = [:]
    private var order: [String] = []
    private let memoryLimit = 24
    /// How many requests actually went to the Mac. Tests read it to prove that dragging back costs nothing.
    private(set) var requestsSent = 0

    init(hub: @escaping () -> HubAPI?, debounce: UInt64 = 280_000_000) {
        self.hub = hub
        self.debounce = debounce
    }

    static func key(for draft: ShapeDraft) -> String {
        let obj: [String: Any] = ["kind": draft.spec.id, "params": draft.params]
        let data = (try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys])) ?? Data()
        return String(decoding: data, as: UTF8.self)
    }

    /// Call whenever the settings change. `immediately` skips the settle delay, for the first view of a screen.
    func request(_ draft: ShapeDraft, immediately: Bool = false) {
        task?.cancel()
        let key = Self.key(for: draft)
        if let hit = memory[key] {
            current = hit; currentKey = key; state = .ready
            return
        }
        run(key: key, kind: draft.spec.id, params: draft.params, wait: immediately ? 0 : debounce)
    }

    /// Show a shape that already exists (a built design), with no draft behind it.
    func load(kind: String, params: [String: Any]) {
        task?.cancel()
        let obj: [String: Any] = ["kind": kind, "params": params]
        let key = String(decoding: (try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys])) ?? Data(), as: UTF8.self)
        if let hit = memory[key] { current = hit; currentKey = key; state = .ready; return }
        run(key: key, kind: kind, params: params, wait: 0)
    }

    private func run(key: String, kind: String, params: [String: Any], wait: UInt64) {
        state = .working
        task = Task { [weak self] in
            if wait > 0 { try? await Task.sleep(nanoseconds: wait) }
            guard !Task.isCancelled, let self else { return }
            guard let h = self.hub() else { self.state = .failed("Connect your Mac first."); return }
            self.requestsSent += 1
            do {
                let preview = try await h.cadPreview(kind: kind, params: params)
                guard !Task.isCancelled else { return }
                self.remember(key, preview)
                self.current = preview; self.currentKey = key; self.state = .ready
            } catch let e as HubError {
                guard !Task.isCancelled else { return }
                if case .server(let status, let message) = e, status == 422 { self.state = .refused(message) }
                else { self.state = .failed(e.message) }
            } catch {
                guard !Task.isCancelled else { return }
                self.state = .failed(error.localizedDescription)
            }
        }
    }

    func cancel() { task?.cancel(); task = nil }

    /// Is what is on screen the model for exactly these settings?
    func isShowing(_ draft: ShapeDraft) -> Bool { currentKey == Self.key(for: draft) && state == .ready }

    private func remember(_ key: String, _ p: ShapePreview) {
        memory[key] = p
        order.removeAll { $0 == key }
        order.append(key)
        if order.count > memoryLimit, let oldest = order.first { memory[oldest] = nil; order.removeFirst() }
    }
}
