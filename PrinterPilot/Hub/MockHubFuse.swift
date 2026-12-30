import Foundation

/// The demo hub's answer to "fix loose pieces", so the flow shows something under --mockhub. A path containing "pixel" needs
/// fusing; any other 3MF/STL does not. A test can set `fuseInspectOverride` / `fuseApplyOverride` / `fuseError` instead.
extension MockHub {
    func setFuseError(_ e: HubError?) { fuseError = e }

    func fuseInspect(path: String) async throws -> FuseInspection {
        try await hangIfAsked()
        fuseInspectCalls.append(path)
        if let e = fuseError { throw e }
        if let o = fuseInspectOverride { return o }
        if path.lowercased().contains("pixel") {
            return FuseInspection(ok: true, needed: true, measuredAll: true,
                                  headline: "This model is built from many separate pieces that only touch at their edges. Models built this way are prone to splitting along those lines.",
                                  details: ["In Pixel heart, 64 pieces of one colour sit side by side with only 0.00 mm between them, in 3 groups. Nothing joins them."],
                                  offer: "I can fuse the pieces of each colour into solid shapes. Pieces of different colours stay separate, so a multicolour model stays multicolour, and your original file is not changed.")
        }
        return FuseInspection(ok: true, needed: false, measuredAll: true,
                              headline: "This model is not built from loose pieces that only touch at their edges, so there is nothing to fuse.")
    }

    func fuseApply(path: String, slice: SliceRequest?) async throws -> FuseResult {
        try await hangIfAsked()
        fuseApplyRequests.append((path: path, slice: slice))
        if let e = fuseError { throw e }
        if let o = fuseApplyOverride { return o }
        let stem = ((path as NSString).lastPathComponent as NSString).deletingPathExtension
        let file = "\(MockHub.mockFolder)/fuse/out/\(stem)-fused.3mf"
        var lines = ["I fused the 64 loose pieces of one colour in Pixel heart into 1 solid shape, joining them wherever two touched or nearly touched."]
        lines.append(slice == nil ? "I did not slice it to check, so I cannot say yet that it fixed the problem."
                                  : "I checked it by slicing both versions: on a typical layer the plastic was in 9 separate patches before and is in 1 patch now.")
        return FuseResult(ok: true, changed: true, verified: slice != nil, lines: lines, file: file,
                          measured: slice == nil ? nil : FuseMeasured(before: 9, after: 1, layer: 12))
    }
}
