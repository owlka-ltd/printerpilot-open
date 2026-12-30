import Foundation
import SwiftUI

/// WHICH ALERTS THE CUSTOMER HAS SEEN.
///
/// Before this, the bell's badge was `printers.reduce(0) { $0 + $1.alerts.count }`
/// (`PrintersLogic.swift:94`), so it counted everything the hub was holding and the only way to
/// make it go away was the Clear button — which DELETES the alerts on the hub. "I have read this"
/// and "throw this away" were the same gesture. They are separate now: reading clears the badge,
/// Clear still clears the hub.
@MainActor
final class AlertReadState: ObservableObject {
    /// Ids of rows already seen. Published so the badge recomputes the moment this changes.
    @Published private(set) var readIds: Set<String>

    /// Ids we have already raised a notification for, so a 30-second poll does not announce the
    /// same alert again every 30 seconds. Separate from `readIds` on purpose: an alert can be
    /// announced and still unread, which is the normal case for a push the customer swiped away.
    @Published private(set) var announcedIds: Set<String>

    private let defaults: UserDefaults
    private static let readKey = "alertReadIds"
    private static let announcedKey = "alertAnnouncedIds"
    /// Both sets are pruned to this many ids, newest kept. An unbounded set in UserDefaults is a
    /// file that only ever grows on a machine that prints every day.
    static let maxRemembered = 400

    /// `--reset-ui-state` (UI tests only) clears both ledgers, for the same reason `AppearancePrefs`
    /// honours it: these are the only two persisted stores a UI test can change by simply looking at a
    /// screen. Without this, the first test to put the alerts list on screen marked those ids read for
    /// EVERY LATER TEST in the run -- UserDefaults survive `app.terminate()`, so a relaunch does not
    /// undo it -- and the bell's count then depended on test order. It read "Alerts, 1" where a fresh
    /// install reads 3.
    init(defaults: UserDefaults = .standard, arguments: [String] = ProcessInfo.processInfo.arguments) {
        self.defaults = defaults
        if arguments.contains("--reset-ui-state") {
            defaults.removeObject(forKey: Self.readKey)
            defaults.removeObject(forKey: Self.announcedKey)
        }
        readIds = Set(defaults.stringArray(forKey: Self.readKey) ?? [])
        announcedIds = Set(defaults.stringArray(forKey: Self.announcedKey) ?? [])
    }

    func unreadCount(_ items: [AlertFeedItem]) -> Int {
        items.reduce(0) { $0 + (readIds.contains($1.id) ? 0 : 1) }
    }

    /// The same count from the rows' ids alone (`HubStore.alertFeedIds`). A tab's badge uses this so that drawing it
    /// does not read every printer, and the tab is not redrawn by every temperature tick (review A2).
    func unreadCount(ids: [String]) -> Int {
        ids.reduce(0) { $0 + (readIds.contains($1) ? 0 : 1) }
    }

    func isUnread(_ item: AlertFeedItem) -> Bool { !readIds.contains(item.id) }

    /// Called when the list is on screen. Marks exactly what is on screen, so an alert that
    /// arrives a second later is still unread.
    func markRead(_ items: [AlertFeedItem]) {
        guard !items.isEmpty else { return }
        let incoming = items.map(\.id)
        guard !incoming.allSatisfy(readIds.contains) else { return }
        readIds = Self.prune(readIds.union(incoming), keeping: incoming)
        defaults.set(Array(readIds), forKey: Self.readKey)
    }

    func markAnnounced(_ ids: [String]) {
        guard !ids.isEmpty else { return }
        announcedIds = Self.prune(announcedIds.union(ids), keeping: ids)
        defaults.set(Array(announcedIds), forKey: Self.announcedKey)
    }

    func wasAnnounced(_ id: String) -> Bool { announcedIds.contains(id) }

    /// Every id this ledger is holding. Needed because clearing a CONDITION's entry has to be done
    /// by shape (`<printer>|offline`, `<printer>|driver-error`) rather than by listing ids: by the
    /// time the printer is answering again the alerts are gone and there is nothing left to list.
    var remembered: Set<String> { readIds.union(announcedIds) }

    /// Clear's other half: the hub's alerts are gone, so remembering their ids is dead weight.
    /// Deliberately keeps ids NOT in the cleared set, because a derived offline row survives a
    /// Clear (the hub never stored it) and must not come back as unread.
    /// WRITES NOTHING WHEN THERE IS NOTHING TO DROP, and that guard is load-bearing rather than
    /// tidy. The caller hands this every printer that is currently answering, on every hub update
    /// — which during a print is several times a second — so an unconditional `defaults.set` here
    /// is two UserDefaults writes per progress tick, for an unchanged value.
    func forget(_ ids: [String]) {
        guard !ids.isEmpty else { return }
        let drop = Set(ids)
        let hadRead = !readIds.isDisjoint(with: drop)
        let hadAnnounced = !announcedIds.isDisjoint(with: drop)
        guard hadRead || hadAnnounced else { return }
        if hadRead {
            readIds.subtract(drop)
            defaults.set(Array(readIds), forKey: Self.readKey)
        }
        if hadAnnounced {
            announcedIds.subtract(drop)
            defaults.set(Array(announcedIds), forKey: Self.announcedKey)
        }
    }

    /// Back to how a fresh install starts, for "delete my account". Without this, re-pairing a
    /// printer that keeps its old id would find its alerts already marked read and already
    /// announced, so the first thing it said would be silent.
    func reset() {
        readIds = []
        announcedIds = []
        defaults.removeObject(forKey: Self.readKey)
        defaults.removeObject(forKey: Self.announcedKey)
    }

    /// Keeps the ids we were just told about, then fills up to the cap from the rest. A set has
    /// no order, so "newest" can only mean "the ones in this call".
    static func prune(_ all: Set<String>, keeping fresh: [String]) -> Set<String> {
        guard all.count > maxRemembered else { return all }
        var kept = Set(fresh.suffix(maxRemembered))
        for id in all where kept.count < maxRemembered { kept.insert(id) }
        return kept
    }
}
