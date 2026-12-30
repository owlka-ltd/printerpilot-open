import Foundation

/// The mock hub's Meshy: the same shapes and refusals as hub/printerpilot_hub/meshy.py, small enough to read.
/// The key is set ON THE HUB, never from the phone (`setMeshyKeyStored`, standing in for the owner setting it on his Mac,
/// or `--mockhub-meshy-key`): the phone has no call that sends one. A prompt containing "credits" runs out of credits,
/// one containing "crate" is a task Meshy fails with its own words, and "ball" finishes with a model that will not print as it is.
/// Each poll moves a job one step on, so a UI test can watch a job run without waiting minutes.
extension MockHub {
    private func meshyGuard() throws { if !meshyAvailable { throw HubError.notFound } }

    func setMeshyAvailable(_ on: Bool) { meshyAvailable = on }
    /// The hub's owner set (or cleared) the key on the hub itself. Not reachable from any screen.
    func setMeshyKeyStored(_ on: Bool) { meshyKeyIsStored = on }
    /// Whether `GET /v1/meshy/jobs` carries `available` (false = a hub from before the field, so the phone falls back
    /// to `GET /v1/meshy/key`).
    func setMeshyReportsAvailable(_ on: Bool) { meshyReportsAvailable = on }

    func meshyKeyStored() async throws -> Bool {
        try meshyGuard()
        return meshyKeyIsStored
    }

    func meshyJobsAvailable() async throws -> Bool? {
        try meshyGuard()
        return meshyReportsAvailable ? meshyKeyIsStored : nil
    }

    func startMeshy(prompt: String, printerId: String?) async throws -> MeshyJob {
        try meshyGuard()
        guard meshyKeyIsStored else {
            throw MeshyFailure(status: 409, reason: "No Meshy key is stored on this Mac.", fix: "Meshy is not set up on this hub.", meshySaid: "")
        }
        let p = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !p.isEmpty else {
            throw MeshyFailure(status: 422, reason: "Describe what you want to make.", fix: "Type a short description.", meshySaid: "")
        }
        if let running = meshyJobList.first(where: { $0.isRunning && $0.prompt == p }) { return running }
        meshyStarted.append(p)
        let job = MeshyJob(id: "mj-mock\(meshyJobList.count + 1)", state: "running", stage: "starting",
                           message: "Sending your description to Meshy.", prompt: p, progress: nil, credits: nil, elapsedS: 0,
                           meshyTaskId: nil, libraryId: nil, printability: nil, error: nil)
        meshyJobList.insert(job, at: 0)
        meshyPolls[job.id] = 0
        return job
    }

    func meshyJob(id: String) async throws -> MeshyJob {
        try meshyGuard()
        guard let i = meshyJobList.firstIndex(where: { $0.id == id }) else {
            throw MeshyFailure(status: 404, reason: "No such Meshy job.", fix: "It may be older than the hub keeps.", meshySaid: "")
        }
        guard meshyJobList[i].isRunning else { return meshyJobList[i] }
        let n = (meshyPolls[id] ?? 0) + 1
        meshyPolls[id] = n
        var j = meshyJobList[i]
        j.elapsedS = n * 10
        j.meshyTaskId = "mock-task-\(id)"
        switch n {
        case 1: j.stage = "queued"; j.message = "Waiting in Meshy's queue (2 ahead of yours)."; j.progress = 0
        case 2: j.stage = "generating"; j.progress = 40
            j.message = "Meshy is building the 3D shape, 40% done. This takes a few minutes; you can leave this screen."
        case 3: j.stage = "generating"; j.progress = 80
            j.message = "Meshy is building the 3D shape, 80% done. This takes a few minutes; you can leave this screen."
        default:
            let lower = j.prompt.lowercased()
            if lower.contains("credits") {
                j.state = "failed"; j.stage = "failed"; j.message = "Meshy has run out of credits."
                j.error = MeshyJobError(reason: "Meshy has run out of credits.",
                                        fix: "The Meshy account this hub uses has run out of credits.",
                                        meshySaid: "Insufficient credits to perform this task.")
            } else if lower.contains("crate") {
                j.state = "failed"; j.stage = "failed"; j.message = "Meshy could not make this model."
                j.error = MeshyJobError(reason: "Meshy could not make this model.",
                                        fix: "Change the description and try again. Meshy refunds credits for a failed task.",
                                        meshySaid: "The uploaded image is too complex for 3D generation.")
            } else {
                let ball = lower.contains("ball")
                j.state = "done"; j.stage = "done"; j.message = "It is in your Library."; j.progress = 100; j.credits = 20
                let item = LibraryItem(id: "meshy-\(id)", name: j.prompt, kind: "model", detail: "STL file, 1.2 MB", updatedAt: now,
                                       path: "library/models/\(id)/model.stl", sourceSite: "Meshy")
                receiveGenerated(item)
                j.libraryId = item.id
                j.printability = Self.meshyPrintability(ball: ball)
            }
        }
        meshyJobList[i] = j
        return j
    }

    func meshyJobs() async throws -> [MeshyJob] {
        try meshyGuard()
        return meshyJobList
    }

    static func meshyPrintability(ball: Bool) -> MeshyPrintability {
        let walls = MeshyCheck(status: "unknown", check: "walls",
                               sentence: "I cannot measure how thick the thin parts are on a downloaded model, and generated models often have fingers, horns or fine detail that is too thin to print. Look for those in the preview before you print.")
        if ball {
            let base = MeshyCheck(status: "fail", check: "base",
                                  sentence: "Only 0 mm\u{00B2} of it touches the bed in the way it came; it needs at least 25 mm\u{00B2} to stay put. It needs a flat cut or a base added before it will print.")
            return MeshyPrintability(ready: false, summary: "It will not print as it is: " + base.sentence,
                                     checks: [MeshyCheck(status: "pass", check: "watertight", sentence: "The surface is sealed, with no holes or doubled edges."), walls, base],
                                     bedNote: nil, measured: .init(sizeMm: [40, 40, 40], triangles: 720, volumeCm3: 33.5))
        }
        return MeshyPrintability(ready: true,
                                 summary: "No problem that would stop it printing was found, but I could not measure everything. " + walls.sentence,
                                 checks: [MeshyCheck(status: "pass", check: "watertight", sentence: "The surface is sealed, with no holes or doubled edges."),
                                          MeshyCheck(status: "pass", check: "base", sentence: "1600 mm\u{00B2} sits flat on the bed."), walls],
                                 bedNote: nil, measured: .init(sizeMm: [40, 40, 40], triangles: 12, volumeCm3: 64))
    }
}
