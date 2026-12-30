import Foundation

/// Whether the Make tab offers Meshy at all, as one decision made in one place.
///
/// MESHY RUNS ONLY ON A KEY THE HUB ALREADY HOLDS. A customer is never asked for an API key - (hard rule). The key is the owner's,
/// set on the hub out of band (own hub keeps working), or a future Owlka-held account; whether Owlka pays for a shared Meshy
/// account is the user's later money decision. So there is no "connect your account" row and no key screen: with no key on the hub
/// the Meshy door is simply ABSENT from Make, with nothing asking for anything.
enum MeshyReadiness {
    /// `GET /v1/meshy/jobs` `available` when the hub sends it; otherwise (a hub from before the field) the read-only
    /// `GET /v1/meshy/key` `stored` flag. Anything but a clear yes is NO: an older hub without the routes, a hub that
    /// could not be reached, and a hub with no key all leave the door out.
    static func isReady(hub: HubAPI?) async -> Bool {
        guard let hub else { return false }
        // `try?` flattens: nil here is "could not ask" or "the hub did not say", and both fall back.
        if let said = try? await hub.meshyJobsAvailable() { return said }
        return (try? await hub.meshyKeyStored()) ?? false
    }
}

/// The sheet behind the Make tab's Meshy row: describe it, watch it being made, see whether it will print.
///
/// THE HUB DRIVES THE JOB, so closing the sheet does not stop it and nothing here has to survive. What this model does is
/// ask again: on opening it looks for a job already running (so a customer who left and came back finds it, not a blank
/// form), and while one runs it asks every few seconds and shows whatever the hub says, never a sentence of its own about
/// Meshy.
@MainActor
final class MeshyMakeModel: ObservableObject {
    enum Phase: Equatable {
        case form
        case starting
        case running(MeshyJob)
        case done(MeshyJob)
        case failed(MeshyFailure)
        /// The job is fine and still going on the Mac; the phone stopped being able to ask.
        case lostTouch(prompt: String)
    }

    @Published var prompt = ""
    @Published private(set) var phase: Phase = .form
    /// When the latest answer arrived, so the elapsed clock can tick between answers instead of jumping every few seconds.
    @Published private(set) var receivedAt = Date()
    /// A passing trouble reaching the Mac while a job runs. The job is not failed by it.
    @Published private(set) var trouble: String?

    var printerId: String?
    private let hub: () -> HubAPI?
    private let pollSeconds: Double
    /// How many answers in a row may fail before the phone says it has lost touch. The job itself is unaffected.
    static let patience = 8

    init(hub: @escaping () -> HubAPI?, pollSeconds: Double = 3) {
        self.hub = hub
        self.pollSeconds = pollSeconds
    }

    var canSubmit: Bool {
        if case .form = phase { return !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && prompt.count <= 800 }
        if case .failed = phase { return !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && prompt.count <= 800 }
        return false
    }

    /// Picks up a job that is already running on the Mac.
    func resumeIfRunning() async {
        guard case .form = phase, let hub = hub(), let jobs = try? await hub.meshyJobs(),
              let running = jobs.first(where: \.isRunning) else { return }
        prompt = running.prompt
        receivedAt = Date()
        phase = .running(running)
    }

    func submit() async {
        guard canSubmit, let hub = hub() else { return }
        phase = .starting
        do {
            let job = try await hub.startMeshy(prompt: prompt.trimmingCharacters(in: .whitespacesAndNewlines), printerId: printerId)
            receivedAt = Date()
            phase = job.isRunning ? .running(job) : Self.finished(job)
        } catch {
            phase = .failed(Self.failure(error))
        }
    }

    /// Asks until the job finishes or the task is cancelled (the sheet going away). Cancelling stops only the asking.
    func follow() async {
        var misses = 0
        while !Task.isCancelled {
            guard case .running(let job) = phase else { return }
            if pollSeconds > 0 { try? await Task.sleep(nanoseconds: UInt64(pollSeconds * 1_000_000_000)) }
            if Task.isCancelled { return }
            guard let hub = hub() else { return }
            do {
                let next = try await hub.meshyJob(id: job.id)
                misses = 0
                trouble = nil
                receivedAt = Date()
                phase = next.isRunning ? .running(next) : Self.finished(next)
            } catch let f as MeshyFailure where f.status == 404 {
                phase = .failed(f)
                return
            } catch {
                misses += 1
                trouble = "Having trouble reaching your Mac. The model is still being made."
                if misses >= Self.patience {
                    phase = .lostTouch(prompt: job.prompt)
                    return
                }
            }
        }
    }

    /// Back to the form, keeping what was typed so a failed description can be changed rather than retyped.
    func reset() {
        phase = .form
        trouble = nil
    }

    nonisolated static func finished(_ job: MeshyJob) -> Phase {
        if job.isDone { return .done(job) }
        let e = job.error
        return .failed(MeshyFailure(status: 0, reason: e?.reason ?? job.message, fix: e?.fix ?? "", meshySaid: e?.meshySaid ?? ""))
    }

    nonisolated static func failure(_ error: Error) -> MeshyFailure {
        if let f = error as? MeshyFailure { return f }
        return MeshyFailure(status: 0, reason: HubError.meshyWords(error), fix: "", meshySaid: "")
    }
}
