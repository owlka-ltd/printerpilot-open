import Foundation

/// The demo hub's two waiting questions, one of each shape, so the screen can be shown with no Mac behind it.
extension MockHub {
    private func seedAsksIfNeeded() {
        guard !printAsksSeeded else { return }
        printAsksSeeded = true
        printAsksOpen = [
            PrintAsk(printKey: "mock:finished", printerId: "sv08-max", printerName: "SV08 Max", file: "benchy.gcode",
                     printerOutcome: "success", shape: "finished", askedAt: now.addingTimeInterval(-3_600), title: "How did it come out?",
                     body: "One tap. If it came out badly I can look at why."),
            PrintAsk(printKey: "mock:stopped", printerId: "u1", printerName: "U1", file: "stand.gcode",
                     printerOutcome: "failed", shape: "stopped", askedAt: now.addingTimeInterval(-90_000),
                     title: "U1 stopped this print at layer 156.", body: "Want me to work out why, and what to change?"),
        ]
    }

    /// Tests: replace the waiting questions with exactly these.
    func seedAsks(_ asks: [PrintAsk]) { printAsksSeeded = true; printAsksOpen = asks }

    func setDismissOlderUnavailable(_ unavailable: Bool) { dismissOlderUnavailable = unavailable }

    func failPrintCalls(answer: Error? = nil, photo: Error? = nil, diagnosis: Error? = nil) {
        printAnswerError = answer; printPhotoError = photo; diagnosisError = diagnosis
    }

    func printAsks(limit: Int) async throws -> PrintAsksPage {
        seedAsksIfNeeded()
        let rows = printAsksOpen.sorted { ($0.askedAt ?? .distantPast) > ($1.askedAt ?? .distantPast) }
        return PrintAsksPage(asks: Array(rows.prefix(limit)), total: rows.count, photoPromise: "Your photos stay on this Mac.")
    }

    func answerPrintAsk(key: String, rating: String, note: String?) async throws -> PrintAskAnswer {
        seedAsksIfNeeded()
        if let e = printAnswerError { throw e }
        guard printAsksOpen.contains(where: { $0.printKey == key }) else { throw HubError.notFound }
        printAnswers.append((key, rating, note))
        printAsksOpen.removeAll { $0.printKey == key }
        return PrintAskAnswer(printKey: key, rating: rating, note: note, answeredAt: now,
                              wantsHelp: rating == "poor" || rating == "failed", photoPromise: nil)
    }

    func dismissOlderAsks(olderThanDays: Int) async throws -> DismissOlderResult {
        seedAsksIfNeeded()
        dismissOlderCalls.append(olderThanDays)
        if dismissOlderUnavailable { throw HubError.notFound }
        let cutoff = now.addingTimeInterval(-Double(olderThanDays) * 86_400)
        let old = printAsksOpen.filter { ($0.askedAt ?? .distantFuture) < cutoff }
        printAsksOpen.removeAll { a in old.contains { $0.printKey == a.printKey } }
        return DismissOlderResult(dismissed: old.count, remaining: printAsksOpen.count)
    }

    func addPrintAskPhoto(key: String, jpeg: Data) async throws {
        if let e = printPhotoError { throw e }
        printPhotos[key, default: 0] += 1
    }

    func diagnosePrint(key: String, question: String?) async throws -> PrintDiagnosis {
        diagnosisCalls.append(key)
        if let e = diagnosisError { throw e }
        return PrintDiagnosis(
            answered: true,
            causes: [.init(cause: "The first layer did not grip the plate.", confidence: "likely", howSure: "Most likely",
                           evidence: [.init(ref: "E2", label: "first layer bed temperature (C)", quote: "55")],
                           whatToChange: "Raise the first layer bed temperature to 60 C and clean the plate before the next print.")],
            cannotTell: nil, nextStep: "Try the same file again with the change.",
            evidence: .init(lookedAt: ["the slicer settings used"], couldNotSee: []))
    }
}
