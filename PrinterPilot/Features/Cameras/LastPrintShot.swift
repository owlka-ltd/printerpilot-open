import Foundation

/// THE LAST PICTURE OF THE PRINT THAT JUST ENDED, for the printer page's camera tile.
///
/// After a print the live camera shows an empty chamber with the toolheads parked, which says nothing about how the print
/// went. So while the printer is NOT printing and its newest recording has ended, the tile shows that recording's last
/// frame instead, and tapping it opens the camera screen on that recording (scrub back from its end). A "Live" button on
/// the tile switches back to the live picture. While a print runs nothing changes: the tile is live.
///
/// Built only from routes the app already calls: `GET /v1/printers/{id}/recordings` and the recording's index thinned to
/// two frames (`max=2`, first and last always kept), whose last entry is the frame. No hub change.
struct LastPrintShot: Equatable {
    let recording: Recording
    /// The recording's newest frame: the plate as the print ended.
    let entry: IndexEntry

    /// The recording whose last frame the tile shows, or nil. Only the NEWEST recording counts, and only once it has
    /// ended: an open recording is a print in progress (or one the hub has not closed yet), which is the live tile's.
    static func finishedRecording(in recordings: [Recording]) -> Recording? {
        guard let newest = recordings.max(by: { $0.startedAt < $1.startedAt }), newest.endedAt != nil,
              newest.frames > 0 else { return nil }
        return newest
    }

    /// Asks the hub. Any failure is nil: the tile then simply stays live, exactly as it was before this existed.
    static func load(hub: HubAPI, printerId: String) async -> LastPrintShot? {
        guard let list = try? await hub.recordings(printerId: printerId),
              let rec = finishedRecording(in: list),
              let last = try? await hub.recordingIndex(jobId: rec.jobId, maxFrames: 2).max(by: { $0.at < $1.at })
        else { return nil }
        return LastPrintShot(recording: rec, entry: last)
    }

    /// The newest recording is still open (the print has just ended and the hub has not closed it yet): worth asking again.
    static func closing(hub: HubAPI, printerId: String) async -> Bool {
        guard let list = try? await hub.recordings(printerId: printerId),
              let newest = list.max(by: { $0.startedAt < $1.startedAt }) else { return false }
        return newest.endedAt == nil
    }

    /// "Saxon helmet": the file, without its extension, as the camera screen's recording picker names it.
    var title: String { recording.file.replacingOccurrences(of: ".gcode", with: "") }

    /// "Finished 2 hr ago" / "Cancelled 5 min ago": how it ended and when, in the words the camera screen uses.
    func ended(now: Date = Date()) -> String {
        let when = recording.endedAt ?? entry.at
        // An end the hub did not see is "Ended", not "Result not recorded 2 hr ago".
        let how = recording.outcomeKind == .notRecorded ? "Ended" : recording.outcomeKind.label(in: .clip)
        return "\(how) \(Format.relative(when, now: now))"
    }
}
