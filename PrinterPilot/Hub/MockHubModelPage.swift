import Foundation

/// The hub's model-page store (`hub/printerpilot_hub/model_pages.py`), in memory. The state is kept AS THE JSON IT WAS SENT and
/// decoded on the way out, exactly as the real hub stores it, so a test round-trips the wire shape and not a Swift value.
extension MockHub {
    func modelPage(key: String) async throws -> ModelPageDoc? {
        try await hangIfAsked()
        guard modelPagesAvailable else { throw HubError.notFound }
        guard let data = modelPages[key] else { return nil }
        let wrapped = try JSONSerialization.data(withJSONObject: [
            "key": key, "state": try JSONSerialization.jsonObject(with: data), "updated_at": HubCoding.format(Date()),
        ])
        return try HubCoding.decode(ModelPageDoc.self, from: wrapped)
    }

    func saveModelPage(key: String, state: ModelPageState) async throws {
        try await hangIfAsked()
        guard modelPagesAvailable else { throw HubError.notFound }
        let body = try HubCoding.makeEncoder().encode(ModelPagePut(key: key, state: state))
        guard let obj = try JSONSerialization.jsonObject(with: body) as? [String: Any], let st = obj["state"] else { return }
        modelPages[key] = try JSONSerialization.data(withJSONObject: st)
        modelPagePuts.append(key)
    }

    func forgetModelPage(key: String) async throws {
        try await hangIfAsked()
        guard modelPagesAvailable else { throw HubError.notFound }
        modelPages[key] = nil
    }

    /// Test seams.
    func setModelPagesAvailable(_ on: Bool) { modelPagesAvailable = on }
    func storedModelPageJSON(_ key: String) -> [String: Any]? {
        modelPages[key].flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
    }
}
