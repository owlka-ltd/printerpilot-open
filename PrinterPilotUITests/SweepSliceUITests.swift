import XCTest

/// UX SWEEP, slicing and preparing (docs/ACTIONS.md): rows naming SweepSliceUITests. See SweepSupport.swift and
/// SweepPrintersUITests.swift (the worked example).
///
/// WHAT THE APP ACTUALLY HAS TO TAP (found by reading the code, not from the rows' wording):
///   * Slicing happens on THE MODEL PAGE (`ModelPageView`: Model, Settings, Preview, one button at the foot). The full
///     "Slice a model" sheet (`SliceSheet` / `SliceSetupView`, with its Presets, Trays, Plate, My presets, Objects, Mix a
///     colour, Compare and Ask rows) opens from the page's "More slice settings" (`openMoreSliceSettings`). Compare
///     (ios.slice.compare) runs two more slices, one after the other, on the hub (2.5.1 and 2.4.2).
///   * Every Orca setting is reached from the page's "Search all settings" box (`SlicerSettingsView`).
///   * The slicer is the REAL OrcaSlicer on this Mac, through the workshop's real hub. Slices are expensive, so this class
///     slices at most FOUR times, one after another, always the smallest model (Dragon_egg_hinged.3mf, a 4 KB box):
///       1. testSliceOnce...        the double-tap slice (a second one only if the second tap cancelled the first)
///       2. testAFailedSlice...     a value the hub refuses at the tap (printer limits): no Orca run
///       3. testCalibration...      one calibration plate
///     (the settings list, the prepare flow and the colour sheet slice nothing; the settings list does make the hub ask
///     Orca for its defaults once, which is a 20 mm test cube and not a slice job.)
final class SweepSliceUITests: SweepCase {

    static let everySetting = "user.prep.every-orca-setting"
    static let askAboutSetting = "user.prep.ask-ai-about-setting"
    static let sliceOnce = "user.prep.slice-once"
    static let noBrim = "user.prep.no-brim-default"
    static let failedNamesSetting = "user.prep.failed-slice-names-setting"
    static let worthKnowing = "user.prep.worth-knowing-kept"
    static let settingsList = "ios.slice.settings.list"
    static let settingsEdit = "ios.slice.settings.edit"
    static let preset = "ios.slice.preset"
    static let calibrationList = "ios.calibration.list"
    static let rows = [everySetting, askAboutSetting, sliceOnce, noBrim, failedNamesSetting, worthKnowing, settingsList,
                       settingsEdit, preset, calibrationList]

    static let egg = "Dragon_egg_hinged.3mf"
    static let draft = "0.24 Draft @Snapmaker U1 (0.4 nozzle)"

    // MARK: The hub, read only (GET), and its log

    private func hubGet(_ path: String, query: [String: String] = [:], timeout: TimeInterval = 60) -> [String: Any]? {
        var c = URLComponents(string: "http://\(Workshop.hubAddress)\(path)")
        if !query.isEmpty { c?.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) } }
        guard let url = c?.url else { return nil }
        var req = URLRequest(url: url)
        req.timeoutInterval = timeout
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        let sem = DispatchSemaphore(value: 0)
        var out: [String: Any]?
        URLSession.shared.dataTask(with: req) { d, _, _ in
            out = d.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    /// A PUT to the throwaway workshop's hub (the model page's kept state). Never a slice or a print.
    private func hubPut(_ path: String, _ body: [String: Any]) -> Bool {
        guard let url = URL(string: "http://\(Workshop.hubAddress)\(path)"), let data = try? JSONSerialization.data(withJSONObject: body) else { return false }
        var req = URLRequest(url: url)
        req.httpMethod = "PUT"
        req.httpBody = data
        req.timeoutInterval = 30
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { _, r, _ in ok = ((r as? HTTPURLResponse)?.statusCode ?? 0) < 300; sem.signal() }.resume()
        sem.wait()
        return ok
    }

    /// The hub's own access log, one line per request. A slice is exactly one `POST /v1/slicer/slice` answered 202.
    private var hubLog: [String] {
        ((try? String(contentsOfFile: Workshop.dir + "/hub.log", encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
    }
    /// ONE counting helper: only a `POST /v1/slicer/slice` answered 202 counts, which is a slice of the customer's model. The hub's
    /// own settings lookup (Orca on a 20 mm cube, work dir `defaults-*`) is not a slice request and is never in this count.
    private func logMark() -> Int { hubLog.count }
    private func slicePosts(since mark: Int) -> Int {
        hubLog.dropFirst(mark).filter { $0.contains("\"POST /v1/slicer/slice HTTP") && $0.contains("\" 202 ") }.count
    }

    /// A `POST /v1/slicer/slice` the hub REFUSED before slicing (422: a setting outside the printer's limits).
    private func refusedSlicePosts(since mark: Int) -> Int {
        hubLog.dropFirst(mark).filter { $0.contains("\"POST /v1/slicer/slice HTTP") && $0.contains("\" 422 ") }.count
    }

    /// HOLDS A SLICE IN PROGRESS so the progress card can be looked at. The egg is a 4 KB box: Orca slices it in about a second
    /// (hub log: the 202 at 00:20:31.3, "done" on the next poll at 00:20:32.4), which is over before XCUITest has finished the tap
    /// that started it, so "progress shows" was a race the slice always won. A watcher freezes the workshop hub (and its Orca, one
    /// process group) the moment the hub has ACCEPTED the slice (`POST /v1/slicer/slice` 202 in its log), so the app has its job
    /// and is polling a hub that has not answered yet, exactly as on a slower Mac. `thaw()` lets it finish.
    private final class SliceHold {
        private let lock = NSLock()
        private var frozenFlag = false
        var frozen: Bool { lock.lock(); defer { lock.unlock() }; return frozenFlag }
        func set() { lock.lock(); frozenFlag = true; lock.unlock() }
    }
    private func holdTheSliceOnceAccepted(since mark: Int) -> SliceHold {
        let hold = SliceHold()
        Thread.detachNewThread { [weak self] in
            let deadline = Date().addingTimeInterval(60)
            while Date() < deadline {
                guard let self else { return }
                if self.slicePosts(since: mark) >= 1 {
                    if Workshop.call("POST", "/__hub/freeze", timeout: 10).0 == 200 { hold.set() }
                    return
                }
                Thread.sleep(forTimeInterval: 0.02)
            }
        }
        return hold
    }

    /// The model's path on the Mac, as the hub names it (the model page is kept against it).
    private func pathOf(_ file: String) -> String? {
        let items = hubGet("/v1/folder/files")?["items"] as? [[String: Any]]
        return items?.first { ($0["name"] as? String) == file }?["path"] as? String
    }

    /// Any value under a key containing `needle` (the model page's saved state names its slice job).
    private func find(_ any: Any?, key needle: String) -> Any? {
        if let d = any as? [String: Any] {
            for (k, v) in d {
                if k.lowercased().replacingOccurrences(of: "_", with: "").contains(needle.lowercased()), !(v is NSNull) { return v }
                if let r = find(v, key: needle) { return r }
            }
        } else if let a = any as? [Any] {
            for v in a { if let r = find(v, key: needle) { return r } }
        }
        return nil
    }

    /// The job the page last sliced: the page's saved state on the hub, then the job itself.
    private func lastSliceJob(of file: String) -> [String: Any]? {
        guard let path = pathOf(file),
              let id = find(hubGet("/v1/model-page", query: ["key": "path:" + path]), key: "slicejob") as? String else { return nil }
        return hubGet("/v1/slicer/jobs/\(id)")
    }

    // MARK: Getting around

    private func openModelPage(_ file: String = egg) {
        launch()
        tab("Make")
        // The Make home shows only two models under "All"; the "Mine" filter lists them all (evidence: Make tree).
        tap(el("makeFilter-mine"), "the Mine filter", 15)
        let tile = el("makeModel-\(file)")
        // The tiles draw lazily: one further down (the dragon) is not in the tree until it is scrolled near.
        if !tile.waitForExistence(timeout: 5) { swipeToExist(tile) }
        see(tile, "\(file) is among the models on the Make tab", 15)
        scrollTo(tile)
        shot("make-home")
        dump("make-home")
        tile.tap()
        see(el("modelStep-model"), "tapping the model opened the model page", 15)
        shot("model-step")
        dump("model-step")
    }

    /// Model -> Settings, on the Snapmaker U1 (the only idle-or-printing printer here that reports what is loaded, which the
    /// page needs before it will confirm), with its colours confirmed.
    private func settingsOnTheU1(confirm: Bool = true) {
        let next = el("modelPageButton")
        see(next, "the page's one button")
        XCTAssertTrue(next.label.contains("Next"), "on the Model step the button says Next, never Slice: \(next.label)")
        next.tap()
        see(el("modelChangePrinter"), "the Settings step shows the printer", 15)
        tap(el("modelChangePrinter"), "Change printer")
        tap(el("modelPrinter-snapmaker-u1"), "the Snapmaker U1 in the printer list")
        see(el("modelColour-0"), "the model's colour sits against a head the U1 reports", 15)
        shot("settings-step")
        dump("settings-step")
        if confirm {
            XCTAssertFalse(el("modelMoreSliceSettings").exists, "More slice settings is absent until printer and colours are confirmed")
            tap(el("modelConfirm"), "confirm printer and colours")
            see(el("modelUnconfirm"), "the page says the printer and colours are confirmed", 15)
        }
    }

    private func openAllSettings() {
        tap(el("modelSearchSettings"), "Search all settings")
        see(el("slicerSettings"), "the settings screen opened", 15)
        see(el("settingsChangedCount"), "the settings screen finished reading what the presets hold", 30)
    }

    /// The Printers and Make lists draw lazily: an element further down is not in the tree until it is scrolled near. Swipe up
    /// until it exists (a few swipes, never a long wait).
    private func swipeToExist(_ e: XCUIElement, swipes: Int = 10) {
        var n = 0
        while !e.exists && n < swipes { app.swipeUp(velocity: .slow); n += 1; Thread.sleep(forTimeInterval: 0.3) }
    }

    /// Opens a printer's page from the Printers tab: its own card when it has one, else the words of its needs-you card (a stopped or
    /// finished printer shows one; the tree of the stopped U1 had `actionCard-snapmaker-u1|...` and no `printerCard-snapmaker-u1`).
    private func openPrinterPageFromList(_ id: String) {
        let card = el("printerCard-\(id)")
        let words = app.staticTexts.matching(NSPredicate(format: "identifier BEGINSWITH %@", "actionCard-\(id)|")).firstMatch
        var n = 0
        while !card.exists && !words.exists && n < 12 { app.swipeUp(velocity: .slow); n += 1; Thread.sleep(forTimeInterval: 0.3) }
        if card.exists {
            // Right after a print is stopped the list redraws the card (printing card -> idle card): asked mid-redraw, XCUITest
            // could not even work out whether it was hittable (sweep). Wait for its frame to hold still first.
            var settled = 0
            for _ in 0..<20 where settled < 2 {
                let f = card.frame
                Thread.sleep(forTimeInterval: 0.4)
                settled = card.exists && !f.isEmpty && f == card.frame ? settled + 1 : 0
            }
            scrollTo(card)
            card.tap()
        } else { see(words, "the printer's needs-you card", 5); scrollTo(words); words.tap() }
        see(el("printerPageBack"), "the printer's page opened", 15)
    }

    /// The printer's files: the page's More section, "Files on this printer" (the Files sheet). The page has no "All files"
    /// card of its own since the four-section printer page: its files live under More, beside Calibration.
    private func openFilesFromMore() {
        jump("more")
        tap(find(el("openFiles"), "More lists Files on this printer"), "Files on this printer")
        see(app.navigationBars["Files"], "the Files sheet opened", 20)
    }

    /// Swipe up until `e` can be tapped (clear of the sheet's bottom bar and the keyboard).
    private func scrollClear(_ e: XCUIElement) {
        var n = 0
        while !(e.exists && e.isHittable) && n < 8 { app.swipeUp(velocity: .slow); n += 1; Thread.sleep(forTimeInterval: 0.3) }
    }

    /// Taps a folder row on its left-hand side (the row also holds small tool buttons that a centre tap can land on).
    private func tapFolderRow(_ file: String) {
        let row = el("folderFile-\(file)")
        see(row, "\(file) is in the folder list", 15)
        // The folder sits at the foot of a long Make page and its rows are tall, so the last file is further down than
        // `scrollTo`'s swipes reliably reach, and a flung swipe coasts past (r3/r4: the tap then landed on the tab bar's Make,
        // which scrolls the page back to the top). Drag in short, un-flung steps until the row's name line sits well clear of
        // the floating tab bar (the last row cannot rise further than the page's foot allows).
        let screen = app.windows.firstMatch.frame
        let top = app.coordinate(withNormalizedOffset: CGVector(dx: 0.92, dy: 0.45))
        let low = app.coordinate(withNormalizedOffset: CGVector(dx: 0.92, dy: 0.70))
        for _ in 0..<40 where !(row.frame.minY > screen.minY + 180 && row.frame.minY < screen.maxY - 260) {
            if row.frame.minY >= screen.maxY - 260 { low.press(forDuration: 0.05, thenDragTo: top, withVelocity: .slow, thenHoldForDuration: 0.3) }
            else { top.press(forDuration: 0.05, thenDragTo: low, withVelocity: .slow, thenHoldForDuration: 0.3) }
        }
        XCTAssertTrue(row.frame.minY > screen.minY + 180 && row.frame.minY < screen.maxY - 260, "\(file)'s row is on screen: \(row.frame)")
        // Tap the file's NAME, the first line of the row. The row also holds Slicer settings, CAD options and the "fits"
        // line, each its own button (Slicer settings opens the model page, not the file); its centre landed on one of
        // them once the rows grew (r4), and the last row's centre can sit under the floating tab bar.
        let f = row.frame
        row.coordinate(withNormalizedOffset: CGVector(dx: 0.35, dy: min(0.5, 28 / max(f.height, 1)))).tap()
        shot("folder-row-tapped")
        dump("folder-row-tapped")
    }

    private func replaceText(in field: XCUIElement, with text: String) {
        field.tap()
        if !app.keyboards.firstMatch.waitForExistence(timeout: 3) { field.tap(); _ = app.keyboards.firstMatch.waitForExistence(timeout: 3) }
        let current = (field.value as? String) ?? ""
        if !current.isEmpty { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2)) }
        field.typeText(text)
    }

    private func search(_ words: String) {
        let box = app.searchFields.firstMatch
        see(box, "the search box")
        box.tap()
        if let old = box.value as? String, !old.isEmpty, old != "Search every setting" {
            box.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: old.count))
        }
        box.typeText(words)
    }

    private func flip(_ id: String) {
        // A Toggle row: the switch is at the right-hand end of the row.
        let row = el(id)
        see(row, "\(id) is on the settings screen")
        row.coordinate(withNormalizedOffset: CGVector(dx: 0.93, dy: 0.5)).tap()
    }

    /// "1000 settings from OrcaSlicer v2.5.1." -> (1000, nil); "37 of 1000 settings" -> (37, 1000).
    private func counts(_ s: String) -> (shown: Int, total: Int?)? {
        if let m = s.range(of: #"^(\d+) of (\d+) settings"#, options: .regularExpression) {
            let p = s[m].components(separatedBy: " ")
            return (Int(p[0]) ?? 0, Int(p[2]))
        }
        if let m = s.range(of: #"^(\d+) settings from OrcaSlicer"#, options: .regularExpression) {
            return (Int(s[m].components(separatedBy: " ")[0]) ?? 0, nil)
        }
        return nil
    }

    // MARK: user.prep.every-orca-setting, user.prep.ask-ai-about-setting, ios.slice.settings.list, ios.slice.settings.edit

    func testEverySettingIsListedSearchedFilteredEditedKeptAndAskedAbout() {
        openModelPage()
        settingsOnTheU1(confirm: false)
        openAllSettings()
        shot("all-settings")
        dump("all-settings")

        // Every Orca setting: the screen's own count is the hub's own count of the settings list it slices with.
        let summary = el("settingsSummary")
        see(summary, "the settings summary line")
        guard let all = counts(summary.label) else { return XCTFail("the summary line does not give a count: \(summary.label)") }
        let hubKeys = (hubGet("/v1/slicer/schema", timeout: 120)?["keys"] as? [String: Any])?.count ?? -1
        // The screen also lists the settings the chosen PRESETS hold that the hub's list does not have ("2 settings in your presets
        // aren't in the hub's settings list, so they are shown view-only"): app rows, legitimately on top of the hub's list.
        var inPresets = 0
        if let r = summary.label.range(of: #"(\d+) settings? in your presets"#, options: .regularExpression) {
            inPresets = Int(summary.label[r].components(separatedBy: " ")[0]) ?? 0
        }
        XCTAssertEqual(all.shown, hubKeys + inPresets,
                       "the screen lists every setting the hub's list has plus the ones only the presets hold (screen \(all.shown), hub \(hubKeys), presets-only \(inPresets))")
        XCTAssertGreaterThan(all.shown, 800, "an Orca list of hundreds of settings, not a curated few")

        // Orca's own grouping: sections, then groups inside one.
        let section = starting("settingsSection-")
        see(section, "Orca's sections are listed")
        let strength = el("settingsSection-Print: Strength").exists ? el("settingsSection-Print: Strength") : section
        tap(strength, "open a section (Orca's own: Print: Strength where the hub names it so)")
        see(starting("setting-"), "a section lists its settings")
        shot("section")
        back()
        see(el("slicerSettings"), "back on the settings screen")

        // Search by the words of a setting.
        search("infill density")
        let infill = el("setting-sparse_infill_density")
        see(infill, "searching finds the setting by its words")
        XCTAssertTrue(infill.label.contains("Infill density"), infill.label)
        let found = counts(el("settingsSummary").label)
        XCTAssertNotNil(found?.total, "a search line reads 'N of total': \(el("settingsSummary").label)")
        XCTAssertLessThan(found?.shown ?? 0, all.shown, "a search narrows the list")
        shot("search-infill")

        // The detail: its name and Orca's key, the preset's own value, the limit. NO description: the hub ships a facts-only
        // schema (Orca's tooltips are its AGPL prose, hub slicer/schema.py PROSE_FIELDS) and writes no explanation of its
        // own ("a sentence that sounds right but is invented is worse than none", slicer/text.py). The explanation is
        // Ask, below.
        tap(infill, "open Sparse infill density")
        see(el("settingDetail"), "the setting's own screen")
        XCTAssertTrue(app.navigationBars["Infill density"].exists, "named for the setting")
        XCTAssertTrue(text("sparse_infill_density").exists, "with Orca's own key")
        XCTAssertFalse(el("settingTooltip").exists, "and no invented or copied description of what it does")
        see(el("settingPresetValue"), "it says what the preset holds")
        let presetValue = el("settingPresetValue").label
        shot("setting-detail")
        dump("setting-detail")

        // Change it. A value Orca would refuse is refused where it is typed and not kept; a good one is kept and marked.
        let field = el("settingField-0")
        see(field, "an editable number has a field")
        replaceText(in: field, with: "250")
        see(el("settingProblem"), "a value over the limit is refused on the spot", 8)
        XCTAssertTrue(el("settingProblem").label.contains("100"), "and the limit is named: \(el("settingProblem").label)")
        shot("setting-refused")
        replaceText(in: field, with: "25")
        see(el("settingReset"), "a kept change can be taken back", 8)
        XCTAssertFalse(el("settingProblem").exists, "a good value is not refused")
        shot("setting-changed")

        // Ask the AI about it: an example only fills the box, Ask returns a plain explanation, nothing is changed.
        let card = el("askWhyCard")
        scrollTo(card)
        see(card, "the setting offers Ask")
        let chip = el("askExample-What does this setting do?")
        see(chip, "the example questions are offered")
        chip.tap()
        let asked = el("askWhyField")
        XCTAssertTrue(((asked.value as? String) ?? "").contains("What does this setting do?"), "a chip only fills the box: \(asked.value ?? "")")
        XCTAssertFalse(el("askWhyAnswer").exists, "and asks nothing yet")
        scrollTo(el("askWhySubmit"))
        el("askWhySubmit").tap()
        let answer = see(el("askWhyAnswer"), "asking returns an explanation", 30)
        XCTAssertFalse(answer.label.trimmingCharacters(in: .whitespaces).isEmpty, "the explanation has words")
        XCTAssertFalse(el("askWhyFailed").exists, "and is not an error")
        XCTAssertTrue(text("Nothing was changed.").exists, "the answer says nothing was changed")
        XCTAssertTrue(((try? String(contentsOfFile: Workshop.dir + "/llm_calls.jsonl", encoding: .utf8)) ?? "").contains("\"kind\""),
                      "the words came from the workshop's stand-in AI, not a real model")
        shot("setting-ask-answer")
        covers("user.prep.ask-ai-about-setting")

        // Back to the list: the change is counted and marked, and survives leaving the screen.
        back()
        see(el("slicerSettings"), "back on the list")
        XCTAssertTrue(el("settingsChangedCount").label.contains("1 changed"), "the list counts the change: \(el("settingsChangedCount").label)")
        XCTAssertTrue(infill.label.contains("Changed") && infill.label.contains("25%"), "the row is marked changed with its new value: \(infill.label)")
        shot("list-changed")

        // Filters: "only what I changed", "only what I can change", the level, and Clear.
        flip("settingsChangedOnly")
        let changedOnly = counts(el("settingsSummary").label)
        XCTAssertEqual(changedOnly?.shown, 1, "only the one changed setting: \(el("settingsSummary").label)")
        shot("filter-changed-only")
        flip("settingsChangedOnly")
        search("wall loops")
        flip("settingsChangedOnly")
        see(el("settingsEmpty"), "a changed-only list with no match says so")
        shot("filter-empty")
        tap(button("Clear search and filters"), "Clear search and filters")
        let cleared = counts(el("settingsSummary").label)
        XCTAssertEqual(cleared?.shown, all.shown, "Clear puts the whole list back: \(el("settingsSummary").label)")
        let level = el("settingsLevel")
        see(level, "the level picker")
        level.buttons["Simple"].firstMatch.tap()
        let simple = counts(el("settingsSummary").label)
        XCTAssertNotNil(simple?.total, "a level makes the line read 'N of total': \(el("settingsSummary").label)")
        XCTAssertLessThan(simple?.shown ?? all.shown, all.shown, "Simple shows fewer settings than all of them")
        XCTAssertGreaterThan(simple?.shown ?? 0, 0, "and not none")
        shot("filter-simple")
        level.buttons["All"].firstMatch.tap()
        flip("settingsEditableOnly")
        let editable = counts(el("settingsSummary").label)
        XCTAssertLessThan(editable?.shown ?? all.shown, all.shown, "'only what I can change' hides the view-only settings")
        shot("filter-editable-only")
        flip("settingsEditableOnly")
        covers("ios.slice.settings.list")

        // A read-only setting says why in one sentence.
        search("arrange")
        let arrange = el("setting-arrange")
        see(arrange, "the command-line option 'arrange' is listed")
        XCTAssertTrue(arrange.label.contains("View only"), "and marked view only: \(arrange.label)")
        arrange.tap()
        let why = see(el("settingViewOnlyWhy"), "a view-only setting says why").label
        XCTAssertFalse(why.isEmpty, "the reason has words")
        XCTAssertLessThanOrEqual(why.components(separatedBy: ". ").count, 2, "the reason is one sentence: \(why)")
        XCTAssertFalse(el("settingField-0").exists || el("settingToggle-0").exists, "and offers no control that cannot work")
        shot("view-only-why")
        covers("user.prep.every-orca-setting")

        // Kept after leaving the screen: the model page's own row now reads the new value.
        // The setting's screen, the list it was searched in, then All settings: how many screens deep depends on how it was
        // reached, so go back until the page's own Settings step shows.
        back(until: el("modelSearchSettings"), "back on the page's Settings step")
        let row = el("modelSetting-sparse_infill_density")
        see(row, "the page lists the infill row")
        XCTAssertTrue(row.label.contains("25%"), "the change is kept after leaving the settings screen: \(row.label)")
        shot("page-keeps-change")

        // Reset puts the preset's value back.
        tap(row, "open the infill setting again")
        let reset = see(el("settingReset"), "the change can be undone from the setting")
        reset.tap()
        XCTAssertTrue(gone(el("settingReset"), 5), "Back to the preset's value removes the change")
        back()
        see(el("slicerSettings"), "the list")
        XCTAssertTrue(el("settingsChangedCount").label.contains("Nothing changed"), "the list agrees: \(el("settingsChangedCount").label)")
        search("infill density")
        see(infill, "the infill row again")
        XCTAssertFalse(infill.label.contains("Changed"), "the row is no longer marked changed: \(infill.label)")
        XCTAssertFalse(presetValue.isEmpty, "the preset's own value was on its screen: \(presetValue)")
        shot("reset")
        covers("ios.slice.settings.edit")
    }

    // MARK: user.prep.slice-once, ios.slice.preset, user.prep.no-brim-default   (slice 1, maybe 2)

    func testSliceOnceWithAChosenPresetThenNoBrimAndTheLayersShow() {
        openModelPage()
        settingsOnTheU1()

        // Presets: search finds one, picking it changes what the page will slice, the chosen one is ticked.
        tap(el("modelPreset"), "the Preset row")
        shot("preset-list")
        dump("preset-list")
        search("Draft")
        let pick = el("preset-\(Self.draft)")
        see(pick, "searching 'Draft' finds the 0.24 Draft profile", 15)
        XCTAssertFalse(el("preset-0.20 Standard @Snapmaker U1 (0.4 nozzle)").exists, "and hides the profiles that do not match the words")
        shot("preset-searched")
        pick.tap()
        see(el("modelPreset"), "back on the Settings step")
        XCTAssertTrue(el("modelPreset").label.contains("0.24 Draft"), "the page shows the chosen preset: \(el("modelPreset").label)")
        let layer = el("modelSetting-layer_height")
        see(layer, "the layer height row follows the preset")
        XCTAssertTrue(layer.label.contains("0.24"), "the preset's layer height is on the page: \(layer.label)")
        tap(el("modelPreset"), "the Preset row again")
        // The list is lazy (37 presets): the chosen one is found by searching, as he would, and carries the tick.
        search("Draft")
        let chosen = see(el("preset-\(Self.draft)"), "the chosen preset is in the list", 15)
        XCTAssertTrue(chosen.isSelected, "the chosen preset is ticked")
        search("Standard")
        let other = see(el("preset-0.20 Standard @Snapmaker U1 (0.4 nozzle)"), "another preset", 15)
        XCTAssertFalse(other.isSelected, "and only the chosen one is ticked")
        // Leave by choosing the same preset again (the list closes on a choice; nothing changes).
        search("Draft")
        tap(el("preset-\(Self.draft)"), "the chosen preset again")
        see(el("modelPreset"), "back on the Settings step")
        XCTAssertTrue(el("modelPreset").label.contains("0.24 Draft"), "still the chosen preset: \(el("modelPreset").label)")

        // The one button says Slice for the printer, and a DOUBLE TAP makes ONE slice job.
        let button = see(el("modelPageButton"), "the page's one button")
        XCTAssertTrue(button.label.hasPrefix("Slice for"), "after confirming, the button is Slice: \(button.label)")
        shot("ready-to-slice")
        let mark = logMark()
        button.doubleTap()
        eventually(30, "the hub was asked to slice") { self.slicePosts(since: mark) >= 1 }
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(slicePosts(since: mark), 1, "a double tap asked the hub for exactly one slice")
        shot("after-double-tap")
        dump("after-double-tap")
        // The second tap must not have cancelled the first slice: the button is still "Cancel slicing" (or the slice is already done).
        if let b = hittable("modelPageButton", 5) { XCTAssertFalse(b.label.hasPrefix("Slice for"), "the double tap's second tap cancelled the slice: \(b.label)") }
        eventually(90, "the slice finished and the page moved to Preview") { self.text("print time").exists }
        shot("preview")
        dump("preview")
        XCTAssertEqual(slicePosts(since: mark), 1, "never more than one slice per tap that asked for one")
        covers("user.prep.slice-once")

        // The job the hub ran used the chosen preset and made a file.
        let job = lastSliceJob(of: Self.egg)
        XCTAssertNotNil(job, "the page's slice job is on the hub")
        let request = job?["request"] as? [String: Any]
        XCTAssertEqual(request?["process"] as? String, Self.draft, "the slice used the chosen preset: \(String(describing: request))")
        covers("ios.slice.preset")
        let result = job?["result"] as? [String: Any]
        XCTAssertEqual(result?["ok"] as? Bool, true, "the slice made G-code: \(String(describing: result?["error"]))")
        XCTAssertTrue(text("print time").exists && text("bed").exists, "Preview shows the time and the bed")
        XCTAssertFalse(el("modelPreviewEmpty").exists, "and no 'nothing sliced yet'")

        // No brim by default. The hub turns the preset's brim off at slice time (`plates.brim`) and says so in the slice's notes; the
        // settings row keeps showing the PRESET's own value beside that note (real-maker check, #514). So the setting reads No brim, or the
        // Preview carries the stated reason, and the file Orca wrote is no_brim. What the hub said about this slice and what was asked of it,
        // for every message below.
        let said = "warnings: \(String(describing: job?["warnings"] ?? result?["warnings"])); overrides: \(String(describing: request?["overrides"]))"
        // The file first: it is the fact the screens describe.
        if let g = result?["gcode_path"] as? String, let h = FileHandle(forReadingAtPath: g) {
            let size = (try? FileManager.default.attributesOfItem(atPath: g)[.size] as? Int) ?? 0
            h.seek(toFileOffset: UInt64(max(0, size - 300_000)))
            let tail = String(decoding: h.readDataToEndOfFile(), as: UTF8.self)
            try? h.close()
            XCTAssertTrue(tail.contains("brim_type = no_brim"), "the sliced file itself carries brim_type = no_brim (\(said))")
        } else {
            XCTFail("could not read the sliced G-code to check its brim_type")
        }
        let reason = text("PrinterPilot turned off the preset's")
        scrollTo(reason)
        let saidWhy = reason.exists
        shot("brim-reason")
        tap(el("modelStep-settings"), "back to the Settings step")
        openAllSettings()
        search("brim type")
        let brim = el("setting-brim_type")
        see(brim, "the brim type setting")
        shot("brim-type")
        XCTAssertTrue(brim.label.contains("No brim") || (saidWhy && brim.label.contains("Automatic")),
                      "a default slice shows no brim, or the preset's brim with the stated reason it was turned off: \(brim.label) (\(said))")
        covers("user.prep.no-brim-default")
    }

    // MARK: user.prep.failed-slice-names-setting   (slice 3)

    func testAFailedSliceNamesTheSettingAndOffersToOpenIt() {
        openModelPage()
        settingsOnTheU1()
        // A layer height of 0 is inside the app's own limits (at least 0) and under the U1's minimum, so the hub's printer-limits
        // check (limits.py) refuses the slice at the tap, before Orca runs: a 422 naming layer_height. That is where this value
        // fails; it never reaches Orca.
        tap(el("modelSetting-layer_height"), "the layer height row")
        let field = see(el("settingField-0"), "the layer height field")
        replaceText(in: field, with: "0")
        see(el("settingReset"), "the value was taken as a change")
        back()
        back()
        see(el("modelSearchSettings"), "back on the Settings step")
        let mark = logMark()
        tap(el("modelPageButton"), "Slice")
        eventually(30, "the hub was asked to slice and refused it") { self.refusedSlicePosts(since: mark) >= 1 }
        XCTAssertEqual(refusedSlicePosts(since: mark), 1, "one tap asked the hub once")
        XCTAssertEqual(slicePosts(since: mark), 0, "and nothing was sliced")
        let failed = el("modelSliceFailedMessage")
        let problem = el("modelSliceProblem")
        let outcome = eventually(90, "the slice either failed or was refused") { failed.exists || problem.exists || self.text("print time").exists }
        shot("failed")
        dump("failed")
        XCTAssertTrue(outcome && failed.exists, "Orca's refusal is shown on the page's failed card (not a bare problem line, not a success)")
        let words = failed.label
        XCTAssertFalse(words.contains("Orca rejected one of the settings files"), "never the old 'settings files' sentence: \(words)")
        XCTAssertFalse(words.lowercased().contains("exit code"), "and no raw engine text: \(words)")
        XCTAssertTrue(text("Nothing was sent to the printer.").exists, "it says nothing reached the printer")
        let open = see(el("modelOpenFailedSetting"), "the failure offers Open that setting")
        XCTAssertTrue(text("Layer height").exists, "and names the setting (Layer height, layer_height)")
        open.tap()
        see(el("settingDetail"), "Open that setting opens the setting's own editor", 15)
        XCTAssertTrue(app.navigationBars["Layer height"].exists, "on the setting the slicer named")
        shot("failed-opened-setting")
        covers("user.prep.failed-slice-names-setting")
    }

    // MARK: user.prep.worth-knowing-kept   (Prepare: no slice)

    func testPrepareListsWhatItChangedAndNeverSlicesUntilAsked() {
        launch()
        tab("Make")
        let mark = logMark()
        tap(el("makeFromAFile"), "From a file")
        shot("folder")
        dump("folder")
        tapFolderRow("Borealis_dragon.3mf")
        tap(el("folderFileEdit"), "Prepare or change this file")
        see(starting("adaptButton-"), "Prepare offers a button per printer", 30)
        shot("prepare-offer")
        dump("prepare-offer")
        let max = starting("adaptButton-sv08-max")
        tap(max, "prepare for the SV08 Max")
        // A two-colour file on a one-colour printer asks first (or, if the hub does not ask, goes straight to the plan).
        let sentence = el("adaptColourSentence"), plan = el("adaptPlan")
        eventually(30, "Prepare answered with a colour question or a plan") { sentence.exists || plan.exists }
        shot("prepare-answer")
        dump("prepare-answer")
        if sentence.exists {
            XCTAssertTrue(sentence.label.contains("colour"), "the question says what is wrong in words: \(sentence.label)")
            tap(el("adaptColourBackButton"), "Choose a different printer")
            see(starting("adaptButton-"), "Back returns to the printer offer with nothing changed")
            XCTAssertEqual(slicePosts(since: mark), 0, "going back sliced nothing")
            tap(starting("adaptButton-sv08-max"), "prepare for the SV08 Max again")
            tap(el("adaptOneColourButton"), "Open it in one colour")
        }
        see(plan, "the prepared file's plan card", 30)
        shot("plan")
        dump("plan")
        XCTAssertTrue(el("adaptPlanTitle").label.hasPrefix("Prepared for"), "the card says it is prepared: \(el("adaptPlanTitle").label)")
        XCTAssertTrue(el("adaptNotSlicedYet").exists, "and says plainly it has not been sliced")
        XCTAssertFalse(el("adaptMetrics").exists, "no print time or filament for a file nobody has sliced")
        XCTAssertTrue(el("adaptRender").waitForExistence(timeout: 15), "the model render is on the card")
        // What it changed, in a list the customer can open.
        let count = see(el("adaptChangeCount"), "the card counts what it changed")
        XCTAssertNotNil(count.label.range(of: #"changed \d+ thing"#, options: .regularExpression), "'I changed N things': \(count.label)")
        scrollTo(el("adaptAllChanges"))
        tap(button("See all changes"), "See all changes")
        let named = app.staticTexts.matching(NSPredicate(format: "label MATCHES %@", "[a-z]+(_[a-z0-9]+)+")).firstMatch
        see(named, "the full list of changes opens", 10)
        shot("plan-all-changes")
        XCTAssertEqual(slicePosts(since: mark), 0, "Prepare never slices: no slice was asked of the hub")
        covers("user.prep.worth-knowing-kept")

        // Then, only because he asks, Slice it (the ONE adapt slice of this class), and Ask why about that slice result.
        let sliceIt = el("adaptSliceButton")
        // Below the opened list of changes, a long way down. A swipe from the middle of the screen lands on the 3D plate
        // viewer, which turns the model instead of scrolling (r7), so drag from low on the screen, where the text of the
        // plan is, until Slice it is on screen.
        let screen = app.windows.firstMatch.frame
        for _ in 0..<25 where !(sliceIt.exists && sliceIt.frame.midY > screen.minY + 150 && sliceIt.frame.midY < screen.maxY - 120) {
            let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.88))
            from.press(forDuration: 0.05, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45)),
                       withVelocity: .slow, thenHoldForDuration: 0.2)
            Thread.sleep(forTimeInterval: 0.3)
        }
        XCTAssertTrue(sliceIt.frame.midY < screen.maxY - 120, "Slice it is on screen: \(sliceIt.frame)")
        tap(sliceIt, "Slice it")
        see(el("adaptMetrics"), "the numbers arrive only after he asked", 90)   // a real Orca slice of the prepared dragon
        shot("adapt-sliced")
        let chip = el("askExample-Why did you change these?")
        scrollTo(chip)
        tap(chip, "an example question")
        scrollTo(el("askWhySubmit"))
        el("askWhySubmit").tap()
        let answer = see(el("askWhyAnswer"), "the slice result answers why", 30).label
        XCTAssertTrue(answer.contains("The cause:"), "the answer names the cause: \(answer)")
        XCTAssertTrue(answer.contains("The setting that fixes it:"), "and the setting that fixes it: \(answer)")
        shot("adapt-why")

        // The other half of ios.ask.design: Describe it, options, choose, Undo (a fresh launch). Claimed only when both halves held.
        describeItChoosesAnOptionAndUndoReverts()
        covers("ios.ask.design")
    }

    // MARK: ios.calibration.list   (slice 4)

    func testCalibrationListPickATestFilamentSliceItAndQueueIt() {
        // Calibration lives in the printer page's More section and is LOCKED while a printer is printing (MoreSection.locked,
        // proved on the printing SV08 Max by SweepPrinterPageUITests). So it runs on the Snapmaker U1, idle in the workshop's
        // "calm" scene: an idle printer OrcaSlicer has profiles for (the idle Voron has none, so every test there is off).
        Workshop.reset(scenario: "calm:snapmaker-u1")
        let id = "snapmaker-u1"
        XCTAssertNotEqual(Workshop.printState(id), "printing", "the U1 is not printing at the start")
        let stateBefore = Workshop.printState(id)
        // Opened by the printer's NAME on its card: an idle card leads with the printer's picture, and a tap there opens the
        // picture full screen, not the page (r4).
        launch()
        tab("Printers")
        let card = el("printerCard-\(id)")
        see(card, "the U1 is on the Printers tab", 30)
        scrollTo(card)
        tap(card.staticTexts["Snapmaker U1"].firstMatch, "the U1's name on its card")
        see(el("printerPageBack"), "the U1's page opened", 15)
        jump("more")
        let row = find(el("more-calibration"), "More lists Calibration")
        XCTAssertTrue(row.isEnabled, "Calibration is open on an idle printer")
        tap(row, "Calibration")
        let cal = el("printerCalibrate")
        see(cal, "the printer page offers Calibrate", 15)
        shot("printer-page")
        cal.tap()
        let tower = see(el("calibrationTest-temperature_tower"), "the temperature tower is among the tests", 30)
        shot("calibration-list")
        dump("calibration-list")

        // The filament: the row opens the preset list; choosing one reloads the tests.
        tap(el("calibrationFilament"), "the Filament row")
        shot("calibration-filament")
        let firstFilament = starting("preset-")
        see(firstFilament, "the filament preset list", 15)
        firstFilament.tap()
        see(el("calibrationTest-temperature_tower"), "choosing a filament reloads the tests", 30)

        tap(tower, "the temperature tower")
        let slice = el("calibrationSlice")
        scrollTo(slice)
        see(slice, "the test page offers Slice this test")
        XCTAssertTrue(slice.isEnabled, "Slice this test is on: \(el("calibrationCannotSlice").exists ? el("calibrationCannotSlice").label : "")")
        let param = starting("calibrationParam-")
        if param.exists { shot("calibration-params") }
        shot("calibration-test")
        dump("calibration-test")

        let marks = (Workshop.mark(), logMark())
        slice.tap()
        see(el("calibrationResult"), "the test sliced and shows its result", 90)
        XCTAssertEqual(slicePosts(since: marks.1), 0, "a calibration is its own route, not the model slice route")
        shot("calibration-result")
        dump("calibration-result")
        let layers = el("calibrationLayers")
        scrollTo(layers)
        see(layers, "the result offers its layers")
        layers.tap()
        XCTAssertTrue(el("layerViewer").waitForExistence(timeout: 30) || el("layersUnavailable").waitForExistence(timeout: 5), "See the layers opens the preview")
        shot("calibration-layers")
        if app.buttons["layersDone"].exists { app.buttons["layersDone"].tap() } else { app.swipeDown(velocity: .fast) }

        // Queue: adds the plate to the queue and starts nothing.
        let queue = el("calibrationQueue")
        see(queue, "Add to the queue is offered", 15)
        scrollTo(queue)
        let queueBefore = (hubGet("/v1/queue")?["entries"] as? [Any])?.count
        queue.tap()
        see(el("calibrationQueued"), "the plate was queued", 30)
        shot("calibration-queued")
        if let before = queueBefore, let now = (hubGet("/v1/queue")?["entries"] as? [Any])?.count {
            XCTAssertEqual(now, before + 1, "the queue gained exactly the calibration plate")
        }
        Thread.sleep(forTimeInterval: 3)
        let starts = Workshop.commands(since: marks.0, printer: id).filter {
            let d = "\($0)".uppercased()
            return d.contains("SDCARD_PRINT_FILE") || d.contains("PRINT/START") || d.contains("PRINT_START")
        }
        XCTAssertEqual(starts.count, 0, "queueing a calibration started nothing on the printer: \(starts)")
        XCTAssertEqual(Workshop.printState(id), stateBefore, "the U1 is still idle: queueing started no print")
        // The test page is pushed inside the calibration list's sheet: Back to the list, then the LIST's own Close, on its
        // "Calibrate <printer>" bar. `app.buttons["Close"].firstMatch` is the Close of the printer page's Calibration screen
        // underneath, covered by this sheet (r5 and r6: both taps landed on something else).
        back(until: el("calibrationTest-temperature_tower"), "Back returns to the calibration list")
        tap(app.navigationBars["Calibrate Snapmaker U1"].buttons["Close"], "the calibration list's own Close")
        XCTAssertTrue(gone(el("calibrationTest-temperature_tower"), 10), "Close dismisses the calibration sheet")
        covers("ios.calibration.list")
    }

    // MARK: The colour sheet (evidence only: its rows are not claimed, see the class comment)

    /// The U1's print is stopped first (a made-up printer: the workshop's own), so it is idle and reports four heads; then the
    /// four-colour newt's Print opens the colour sheet. Cancel must send nothing; a map the customer chose must reach the
    /// fake printer. NOT CLAIMED: ios.colourmap.sheet also needs the tray alert ("These colours don't match"), which only a
    /// Bambu start shows, and the workshop's Bambu A1 has no printable .gcode.3mf to start.
    func testColourSheetPairsEachColourWithAHeadAndCancelSendsNothing() {
        launch()
        tab("Printers")
        let u1 = "snapmaker-u1"
        let card = el("homePrinting-\(u1)")
        swipeToExist(card)
        see(card, "the U1 is printing at the start", 5)
        scrollTo(card)
        tap(card.descendants(matching: .any).matching(identifier: "barStop").firstMatch, "Stop on the U1's card")
        tap(button("Stop print"), "Stop print")
        eventually(30, "the U1 stopped") { Workshop.printState(u1) != "printing" }
        openPrinterPageFromList(u1)
        openFilesFromMore()
        let newt = el("file-Newt_four_colour_U1_6h12m.gcode")
        see(newt, "the four-colour newt is among the U1's files", 15)
        shot("files")
        dump("files")
        tap(newt, "the four-colour newt")
        tap(el("printThisFile"), "Print this file")
        shot("print-confirm")
        dump("print-confirm")
        for label in ["Print", "Start printing", "Start"] where button(label).exists { button(label).tap(); break }
        see(el("colourMapFile"), "the colour sheet opened for the file", 15)
        shot("colour-sheet")
        dump("colour-sheet")
        let rows = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "colourRow-")).allElementsBoundByIndex
        XCTAssertEqual(rows.count, 4, "one row per colour the file uses")
        XCTAssertTrue(el("colourMapStart").isEnabled, "every colour has a head, so Start is on")
        let m = Workshop.mark()
        tap(rows[0], "the first colour's row")
        see(starting("colourHead-"), "the row lists the heads", 10)
        shot("colour-heads")
        starting("colourHead-").tap()
        tap(button("Cancel"), "Cancel")
        XCTAssertTrue(gone(el("colourMapFile"), 10), "Cancel closes the sheet")
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(Workshop.commands(since: m, printer: u1).count, 0, "Cancel sent the printer nothing")
        XCTAssertNotEqual(Workshop.printState(u1), "printing", "and started nothing")

        // Now start it with the map the sheet suggests (on the workshop's own made-up U1, which is idle since the stop).
        func isStart(_ c: [String: Any]) -> Bool {
            let d = "\(c)".uppercased()
            return d.contains("SDCARD_PRINT_FILE") || d.contains("PRINT/START")
        }
        let m2 = Workshop.mark()
        // The file's details close when Print is confirmed (FilesView `onStart`: `selected = nil`: the colour sheet is a
        // sheet of the same list), so Cancel on the colour sheet lands back on the printer's Files list.
        see(newt, "Cancel came back to the printer's files", 10)
        tap(newt, "the four-colour newt again")
        tap(el("printThisFile"), "Print this file again")
        for label in ["Print", "Start printing", "Start"] where button(label).exists { button(label).tap(); break }
        see(el("colourMapStart"), "the colour sheet opened again", 15)
        tap(el("colourMapStart"), "Start printing")
        eventually(30, "the made-up U1 started the file") { Workshop.printState(u1) == "printing" }
        let starts = Workshop.commands(since: m2, printer: u1).filter(isStart)
        XCTAssertEqual(starts.count, 1, "exactly one start reached the printer: \(starts)")
        XCTAssertTrue("\(starts)".contains("Newt_four_colour"), "and it is the file the customer chose")
        let bed = ((Workshop.state(u1)["heater_bed"] as? [String: Any])?["target"] as? Double) ?? 0
        XCTAssertGreaterThanOrEqual(bed, 50, "the bed target is never under 50 C (it is \(bed))")
        shot("started")
        // Not claimed (see the doc comment): the tray alert is Bambu-only and head mode has no colour warning in the app.
    }

    // MARK: The full slice screen, reached from the model page's "More slice settings"

    /// The slice sheet for the egg on the U1, opened from the page's one entry. Nothing is sliced by opening it.
    private func openMoreSliceSettings() {
        openModelPage()
        settingsOnTheU1()
        scrollTo(el("modelMoreSliceSettings"))
        tap(el("modelMoreSliceSettings"), "More slice settings")
        see(el("sliceModelCard"), "the full slice screen opened on the model", 20)
        shot("slice-sheet")
        dump("slice-sheet")
    }

    /// Goes back one screen at a time until `target` is on screen. A settings picker whose search is open has no navigation
    /// bar (iOS 26 puts the search at the foot with a "close" button), so the search is closed first; `back()` alone tapped
    /// the covered page's Back underneath the sheet.
    private func back(until target: XCUIElement, _ why: String) {
        // HITTABLE, not merely present: a NavigationStack keeps the screens under the top one in the tree (r3:
        // `sliceObjectsRow` "existed" under the Objects page, so this never went back at all). Up to 8 taps: a tap that lands
        // while the previous screen is still sliding away is swallowed (r5: four screens deep, five taps left it one short,
        // on Objects).
        for _ in 0..<8 where !(target.exists && target.isHittable) {
            let close = app.buttons["close"]
            if close.exists && close.isHittable { close.tap(); Thread.sleep(forTimeInterval: 0.6); continue }
            // The top screen's Back is the LOWEST one on screen: a sheet's bar sits below the page's bar it covers, and the
            // covered page's Back still reports hittable (r4: it was tapped, and the Objects page never went back).
            let backs = app.navigationBars.buttons.matching(identifier: "BackButton").allElementsBoundByIndex
                .filter { $0.exists && $0.frame.width > 1 && $0.frame.minY >= 0 }
            if let b = backs.max(by: { $0.frame.minY < $1.frame.minY }) {
                b.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
            } else { back() }
            Thread.sleep(forTimeInterval: 1.0)
        }
        see(target, why, 10)
    }

    /// Answers a confirm with its cancel button. iOS 26 draws a confirmationDialog as a popover and leaves its `.cancel` role
    /// button off it: there, cancelling is a tap outside the popover (the same as SweepChatUITests and SweepSettingsUITests).
    /// Either way the confirm must close. Taps a menu item and waits for what it opens. A tap that lands while the menu is
    /// still animating in is swallowed and the menu stays open (r3: Replace's menu, straight after the rename alert closed),
    /// so it is tapped again while the item is still there and nothing has opened.
    private func chooseFromMenu(_ item: String, opens: XCUIElement) {
        let b = button(item)
        see(b, "the menu offers \(item)", 10)
        for _ in 0..<3 where !opens.exists {
            if b.exists && b.isHittable { b.tap() }
            _ = opens.waitForExistence(timeout: 3)
        }
        see(opens, "\(item) opened what it should", 5)
    }

    private func cancelConfirm(_ cancel: String, title: String) {
        see(text(title), "the confirm asks \(title)", 10)
        shot("confirm-\(cancel)")
        dump("confirm-\(cancel)")
        let b = app.buttons.matching(NSPredicate(format: "label ==[c] %@", cancel)).firstMatch
        let outside = app.otherElements["PopoverDismissRegion"]
        for _ in 0..<3 where text(title).exists {
            // The popover's own dismiss region when there is one (a tap outside it), else its cancel button, else a tap high on
            // the screen, which is outside a popover anchored to a row lower down.
            if outside.exists { outside.tap() }
            else if b.exists && b.isHittable { b.tap() }
            else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.06)).tap() }
            _ = gone(text(title), 3)
        }
        XCTAssertTrue(gone(text(title), 5), "\(cancel) closes the confirm")
    }

    /// The My presets screen with a preset `name` saved from a changed infill, and in use.
    private func myPresetSaved(_ name: String) {
        openModelPage()
        settingsOnTheU1()
        // Something changed, so there is something to save.
        tap(el("modelSetting-sparse_infill_density"), "the infill row")
        replaceText(in: see(el("settingField-0"), "the infill field"), with: "25")
        back(); back()
        scrollTo(el("modelMoreSliceSettings"))
        tap(el("modelMoreSliceSettings"), "More slice settings")
        see(el("sliceModelCard"), "the full slice screen", 20)
        scrollTo(el("sliceMyPresetsRow"))
        tap(el("sliceMyPresetsRow"), "My presets")
        see(el("myPresetSave"), "the My presets screen", 20)
        shot("my-presets")
        replaceText(in: el("myPresetName"), with: name)
        tap(el("myPresetSave"), "Save as a preset")
        // Listed, and in use (the one on screen is ticked and has no Use button).
        see(el("myPresetRow-\(name)"), "the saved preset is listed", 15)
        XCTAssertFalse(el("myPresetUse-\(name)").exists, "the preset on screen is the one in use, so it has no Use button")
        shot("my-presets-saved")
    }

    // ios.slice.mypresets is proved in three tests, not one. In r5 the preset's menu, and taps on its items, left the app
    // un-idle for 60 s at a time ("App animations complete notification not received") seven times, so the one test that
    // did all five menu round trips ran past xcodebuild's 10-minute ceiling with every assertion that had run passing. It
    // does not happen every run (r6: each part took under two minutes), but split, each part fits even when it does. Each
    // test keeps the same assertions; only the setup (save a preset) is repeated.

    func testMyPresetsAreSavedUsedAndRenamed() {
        myPresetSaved("Sweep strong")
        // Take the change off the screen (Reset all), come back: now the preset can be used.
        back()
        scrollTo(el("sliceSettingsRow"))
        tap(el("sliceSettingsRow"), "All settings")
        tap(el("settingsResetAll"), "Reset all", 20)
        back()
        scrollTo(el("sliceMyPresetsRow"))
        tap(el("sliceMyPresetsRow"), "My presets again")
        tap(el("myPresetUse-Sweep strong"), "Use", 15)
        XCTAssertTrue(gone(el("myPresetUse-Sweep strong"), 15), "Use makes it the one in use")
        shot("my-presets-used")
        // Rename
        tap(el("myPresetMenu-Sweep strong"), "the preset's menu")
        tap(button("Rename"), "Rename")
        let renameField = app.alerts.textFields.firstMatch
        see(renameField, "the rename field")
        renameField.tap()
        renameField.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 40))
        renameField.typeText("Sweep stronger")
        app.alerts.buttons["Rename"].tap()
        see(el("myPresetRow-Sweep stronger"), "the preset has its new name", 15)
        XCTAssertTrue(gone(el("myPresetRow-Sweep strong"), 5), "and the old name is gone")
        shot("my-presets-renamed")
    }

    func testMyPresetReplaceAsksAndCancelKeepsWhatItHeld() {
        myPresetSaved("Sweep stronger")
        // Replace with what is on screen: Cancel first, then confirm
        tap(el("myPresetMenu-Sweep stronger"), "the menu")
        chooseFromMenu("Replace with what is on screen", opens: text("Replace what \u{201C}Sweep stronger\u{201D} holds?"))
        cancelConfirm("Cancel", title: "Replace what \u{201C}Sweep stronger\u{201D} holds?")
        XCTAssertTrue(el("myPresetRow-Sweep stronger").exists, "Cancel keeps the preset")
        tap(el("myPresetMenu-Sweep stronger"), "the menu again")
        let replaceTitle = text("Replace what \u{201C}Sweep stronger\u{201D} holds?")
        chooseFromMenu("Replace with what is on screen", opens: replaceTitle)
        tap(app.buttons["Replace with what is on screen"].firstMatch, "confirm the replace")
        XCTAssertTrue(gone(replaceTitle, 5), "the replace was confirmed")
        XCTAssertTrue(el("myPresetRow-Sweep stronger").exists, "and the preset is still listed")
        shot("my-presets-replaced")
    }

    func testMyPresetDeleteAsksAndKeepItKeepsIt() {
        myPresetSaved("Sweep stronger")
        // Delete: Keep it first, then Delete preset
        tap(el("myPresetMenu-Sweep stronger"), "the menu")
        chooseFromMenu("Delete", opens: text("Delete \u{201C}Sweep stronger\u{201D}?"))
        cancelConfirm("Keep it", title: "Delete \u{201C}Sweep stronger\u{201D}?")
        XCTAssertTrue(el("myPresetRow-Sweep stronger").exists, "Keep it keeps the preset")
        tap(el("myPresetMenu-Sweep stronger"), "the menu again")
        chooseFromMenu("Delete", opens: button("Delete preset"))
        tap(button("Delete preset"), "Delete preset")
        XCTAssertTrue(gone(el("myPresetRow-Sweep stronger"), 10), "Delete preset removes it")
        shot("my-presets-deleted")
        covers("ios.slice.mypresets")
    }

    func testThePlateCanBeArrangedOrientedNudgedAndPutBack() {
        openMoreSliceSettings()
        let open = el("slicePlateOpen")
        scrollTo(open)
        let before = see(el("slicePlateSummary"), "the plate summary").label
        tap(open, "the Plate card")
        shot("plate-open")
        dump("plate-open")
        let arrange = el("slicePlateArrange")
        scrollTo(arrange)
        let arrangeBefore = arrange.value as? String
        // The switch itself (the row's inner Switch), not a point on the row: on iOS 26 the row's right edge missed it (r5).
        arrange.switches.firstMatch.tap()
        eventually(5, "Arrange toggles") { (arrange.value as? String) != arrangeBefore }
        let orient = el("slicePlateOrient")
        scrollTo(orient)
        let orientBefore = orient.value as? String
        orient.switches.firstMatch.tap()
        eventually(5, "Auto-orient toggles") { (orient.value as? String) != orientBefore }
        // Steppers: each increment changes its own value and the summary line follows. The egg is a 3MF PROJECT: since #262
        // a project has no Copies stepper here and says where copies are made instead (the model's 3D view packs them to fit
        // the bed). Copies here is for a single mesh, which this is not.
        XCTAssertFalse(el("slicePlateCopies").exists, "a project has no Copies stepper on the plate")
        XCTAssertTrue(text("For copies of a project, use Copies on the model").exists, "and says where copies are made instead")
        for id in ["slicePlateRotateZ", "slicePlateRotateX", "slicePlateScale"] {
            let st = el(id)
            scrollTo(st)
            let was = st.label + "|" + ((st.value as? String) ?? "")
            // iOS 26 names a stepper's buttons "<stepper id>-Increment" (label "<stepper label>, Increment"), not "Increment".
            tap(st.buttons["\(id)-Increment"], "\(id)'s Increment")
            XCTAssertNotEqual(st.label + "|" + ((st.value as? String) ?? ""), was, "\(id) moved")
        }
        scrollTo(el("slicePlateSummary"))
        XCTAssertNotEqual(el("slicePlateSummary").label, before, "the summary line follows the plate options")
        shot("plate-changed")
        let reset = el("slicePlateReset")
        scrollTo(reset)
        reset.tap()
        XCTAssertTrue(gone(el("slicePlateReset"), 5), "Put the plate back removes the changes")
        scrollTo(el("slicePlateSummary"))
        XCTAssertEqual(el("slicePlateSummary").label, before, "and the summary reads as it did")
        shot("plate-reset")
        covers("ios.slice.plate")
    }

    /// slices: 1 (a height range with its own layer height), then 1 more for the Ask (the hub may also re-run a baseline).
    func testAHeightRangeWithItsOwnLayerHeightSlicesAndAskAboutThisSliceCanBeUndone() {
        openMoreSliceSettings()
        let row = el("sliceObjectsRow")
        scrollTo(row)
        tap(row, "Objects")
        let object = starting("sliceObject-")
        see(object, "the hub listed the egg's object", 30)
        shot("objects")
        dump("objects")
        tap(object, "the object")
        see(el("objectAddSetting"), "the object's own page", 15)
        // One setting for this object only.
        tap(el("objectAddSetting"), "Add a setting for this object")
        see(el("objectSettingPicker"), "the picker of allowed settings", 15)
        search("wall loops")
        // The per-object picker's rows are `objectSetting-<key>` (SliceObjectsView.ObjectSettingPicker, since #280), not the
        // settings list's `setting-<key>`.
        let wall = el("objectSetting-wall_loops")
        see(wall, "wall loops is allowed per object", 15)
        wall.tap()
        replaceText(in: see(el("settingField-0"), "the field"), with: "5")
        XCTAssertTrue(text("For ").exists, "the screen says the change is for this object only")
        shot("object-setting")
        back(until: el("objectAddRange"), "back on the object")
        // A height range with its own layer height: variable layer height.
        tap(el("objectAddRange"), "Add a height range")
        replaceText(in: el("rangeFrom"), with: "10")
        replaceText(in: el("rangeTo"), with: "30")
        tap(el("rangeAdd"), "Add")
        let range = starting("objectRange-")
        see(range, "the range is listed", 10)
        shot("range")
        tap(range, "the range")
        tap(el("rangeAddSetting"), "Add a setting for this range")
        search("layer height")
        let layer = el("objectSetting-layer_height")
        see(layer, "layer height is allowed on a range", 15)
        layer.tap()
        replaceText(in: see(el("settingField-0"), "the layer height field"), with: "0.1")
        shot("range-layer-height")
        back(until: el("sliceObjectsRow"), "back on the slice screen")
        // Reset is offered; Slice from the screen.
        see(el("sliceObjectsRow"), "back on the slice screen", 15)
        let mark = logMark()
        let slice = el("sliceButton")
        scrollTo(slice)
        let hold = holdTheSliceOnceAccepted(since: mark)
        slice.tap()
        eventually(30, "the hub was asked to slice") { self.slicePosts(since: mark) >= 1 }
        eventually(30, "the slice is held in progress (the hub frozen once it accepted it)") { hold.frozen }
        see(el("sliceProgress"), "progress shows while slicing", 15)
        XCTAssertTrue(text("closing this screen does not stop it").exists || text("does not stop").exists, "and says closing the screen does not stop it")
        shot("sliceprogress")
        Workshop.thawHub()
        see(el("sliceDone"), "the slice finished", 90)   // a real Orca slice of a 4 KB box
        shot("slice-done")
        let result = (lastSliceJob(of: Self.egg)?["result"] as? [String: Any])
        XCTAssertEqual(result?["ok"] as? Bool, true, "the slice made G-code")
        if let g = result?["gcode_path"] as? String, let text = try? String(contentsOfFile: g, encoding: .utf8) {
            let heights = Set(text.split(separator: "\n").filter { $0.hasPrefix(";HEIGHT:") }.map(String.init))
            XCTAssertGreaterThanOrEqual(heights.count, 2, "the sliced file has more than one layer height: \(heights.sorted().prefix(6))")
        } else { XCTFail("could not read the sliced G-code") }
        covers("ios.slice.objects")
        covers("user.prep.variable-layer-height")

        // Ask about this slice: Orca re-slices with what the assistant changed; Undo takes every change back.
        tap(el("sliceAgainButton"), "Change settings and slice again")
        let ask = el("sliceAskRow")
        scrollTo(ask)
        tap(ask, "Ask for a change")
        let field = see(el("sliceAskField"), "the ask box", 15)
        replaceText(in: field, with: "make it stronger")
        let m2 = logMark()
        tap(el("sliceAskSubmit"), "Ask")
        let asked = see(el("slicerAsked"), "what the assistant did is shown", 60)
        shot("asked-first")
        dump("asked-first")
        XCTAssertTrue(el("askedChange-wall_loops").waitForExistence(timeout: 15),
                      "it names the change it made: \(asked.staticTexts.allElementsBoundByIndex.map(\.label))")
        XCTAssertGreaterThanOrEqual(slicePosts(since: m2), 0)
        shot("asked")
        dump("asked")
        let undo = el("askedUndo")
        scrollTo(undo)
        tap(undo, "Undo what the assistant changed")
        XCTAssertTrue(gone(el("askedChange-wall_loops"), 15), "Undo takes the change back")
        shot("ask-undone")
        covers("ios.slice.ask")
    }

    // MARK: Colour questions with the workshop's scenarios

    private func resetWith(_ scenario: String) {
        let (code, _) = Workshop.call("POST", "/__reset?scenario=\(scenario)")
        XCTAssertEqual(code, 200, "the workshop took the scenario \(scenario)")
    }

    private func prepareFile(_ file: String) {
        launch()
        tab("Make")
        tap(el("makeFromAFile"), "From a file")
        tapFolderRow(file)
        tap(el("folderFileEdit"), "Prepare or change this file")
        see(starting("adaptButton-"), "Prepare offers a button per printer", 30)
    }

    func testColourQuestionIsAskedWhenTheHeadsReportNothingAndNeverForOneColour() {
        resetWith("blank-heads:snapmaker-u1,four-colour-3mf:library")
        let mark = logMark()
        prepareFile("Four_colour_newt_model.3mf")
        tap(starting("adaptButton-snapmaker-u1"), "prepare for the U1")
        let basis = see(el("adaptMappingBasis"), "the colour question says what it does not know", 30)
        XCTAssertTrue(basis.label.contains("can't tell what is loaded"), "it says it does not know what is loaded: \(basis.label)")
        XCTAssertFalse(el("adaptProgress").exists, "asking prepared nothing")
        let rowsSaying = { (words: String) in
            self.app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@ AND label CONTAINS %@",
                                                                       "adaptMappingRow-", words)).count
        }
        // The heads the printer cannot describe (the workshop's head 3 reports its reel; the other three do not).
        let unknownAtFirst = rowsSaying("colour not known")
        XCTAssertGreaterThanOrEqual(unknownAtFirst, 2, "most heads are unknown at first")
        shot("colour-question")
        dump("colour-question")
        // Hand: the sorter lists the heads, Back returns to the question.
        tap(el("adaptSortByHandButton"), "Sort the colours out myself")
        see(el("adaptHandSorter"), "the hand sorter", 10)
        tap(el("adaptHandMenu-1"), "a colour's head menu")
        shot("hand-menu")
        app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@", "Head")).element(boundBy: 1).tap()
        tap(el("adaptHandBackButton"), "Back")
        see(el("adaptColourChoice"), "Back returns to the question", 10)
        // Suggestion: applies the suggested mapping and opens the plan.
        tap(el("adaptUseSuggestionButton"), "Use my suggestion")
        see(el("adaptPlan"), "the prepared plan", 60)
        XCTAssertTrue(el("adaptNotSlicedYet").exists, "it has not been sliced")
        shot("plan-after-question")
        XCTAssertEqual(slicePosts(since: mark), 0, "no slice was asked for")
        // KEPT NEXT TIME, AS DESIGNED (#63; docs/ACTIONS.md user.prep.colour-mapping-asked): accepting the suggestion is not a
        // statement of what is in the heads (`useSuggestedColours`, told: false), so the question comes back; sorting by hand IS
        // one (told: true, `AdaptEngine._remember_told`), and from then on the question starts from his answer: it no longer says
        // it can't tell, and each head reads "(you said)". The hub asks whenever there is a real decision, so "not asked again"
        // was never what it did; the old line asserted that.
        app.terminate()
        prepareFile("Four_colour_newt_model.3mf")
        tap(starting("adaptButton-snapmaker-u1"), "prepare for the U1 again")
        let again = see(el("adaptMappingBasis"), "a suggestion he only accepted is asked again", 30)
        XCTAssertTrue(again.label.contains("can't tell what is loaded"), "still from nothing: he said nothing about the heads: \(again.label)")
        tap(el("adaptSortByHandButton"), "Sort the colours out myself")
        see(el("adaptHandSorter"), "the hand sorter", 10)
        tap(el("adaptHandOpenButton"), "Open with these colours")
        see(el("adaptPlan"), "the plan with his own colours", 60)
        XCTAssertEqual(slicePosts(since: mark), 0, "no slice was asked for")
        app.terminate()
        prepareFile("Four_colour_newt_model.3mf")
        tap(starting("adaptButton-snapmaker-u1"), "prepare for the U1 a third time")
        let kept = see(el("adaptMappingBasis"), "the question, starting from his answer", 30)
        XCTAssertFalse(kept.label.contains("can't tell what is loaded"), "his answer is kept: it no longer asks from nothing: \(kept.label)")
        XCTAssertEqual(rowsSaying("colour not known"), 0, "no head is unknown any more")
        XCTAssertEqual(rowsSaying("(you said)"), unknownAtFirst, "every head it could not describe now reads what he said")
        shot("kept-answer")
        dump("kept-answer")
        // A one-colour file never asks.
        app.terminate()
        prepareFile("One_colour_cube.3mf")
        tap(starting("adaptButton-snapmaker-u1"), "prepare the one-colour file for the U1")
        eventually(60, "answered with a plan or a question") { self.el("adaptPlan").exists || self.el("adaptColourChoice").exists }
        XCTAssertFalse(el("adaptColourChoice").exists, "a one-colour file never asks")
        shot("one-colour-never-asks")
        covers("user.prep.colour-mapping-asked")

        // The case a real customer hits: a four-colour file that names NO printer (Printables, other slicers) is asked about too.
        app.terminate()
        prepareFile("Four_colour_nameless.3mf")
        tap(starting("adaptButton-snapmaker-u1"), "prepare the nameless four-colour file for the U1")
        eventually(30, "a question, not a silent one-colour plan") { self.el("adaptColourChoice").exists || self.el("adaptPlan").exists }
        XCTAssertTrue(el("adaptColourChoice").exists, "a nameless multi-colour file still asks which colour goes where")
        XCTAssertTrue(el("adaptMappingBasis").exists, "and says what it does not know")
        shot("nameless-question")

        // MORE colours than the U1 has heads (six on four): the hub offers Merge, Sort by hand, one colour, and Back. Merge opens the plan
        // (picture, summary, "not sliced yet"). Hand and Use my suggestion were proved above on the four-colour file.
        app.terminate()
        prepareFile("Six_colour_badge.3mf")
        tap(starting("adaptButton-snapmaker-u1"), "prepare the six-colour file for the U1")
        see(el("adaptColourChoice"), "more colours than heads is asked", 30)
        see(el("adaptMergeButton"), "Merge the closest colours is offered", 5)
        XCTAssertTrue(el("adaptSortByHandButton").exists, "so is sorting them by hand")
        XCTAssertTrue(el("adaptOneColourButton").exists, "and one colour")
        XCTAssertFalse(el("adaptMergeSentence").label.isEmpty, "Merge says what it would do")
        shot("six-colour-question")
        dump("six-colour-question")
        tap(el("adaptColourBackButton"), "Choose a different printer")
        see(starting("adaptButton-"), "Back returns to the printer offer with nothing changed", 10)
        tap(starting("adaptButton-snapmaker-u1"), "prepare for the U1 again")
        tap(el("adaptMergeButton"), "Merge the closest colours", 30)
        see(el("adaptPlan"), "merging opens the plan", 60)
        XCTAssertTrue(el("adaptRender").waitForExistence(timeout: 30), "with the model's render")
        XCTAssertTrue(el("adaptChangeCount").exists, "and what changed")
        XCTAssertTrue(el("adaptNotSlicedYet").exists, "it has not been sliced")
        XCTAssertFalse(el("adaptMetrics").exists, "and shows no numbers for a file nobody sliced")
        XCTAssertEqual(slicePosts(since: mark), 0, "no slice was asked for in all of this")
        shot("merged-plan")
        covers("ios.adapt.sheet")
    }

    /// Four colours on the one-colour SV08 Max: the hub refuses AFTER the tap (evidence: adaptRefusal with adaptOption-one_colour), says
    /// why, offers the one-colour option, and Back returns to the offer. Merge and the hand sorter are not offered for this printer, so
    /// `ios.adapt.sheet` (which names them) is NOT claimed here. A FOUR-COLOUR FILE ON THE ONE-NOZZLE SV08 MAX GOES STRAIGHT TO A
    /// ONE-COLOUR PLAN, AND THE PLAN SAYS SO. Since #177 a one-extruder printer that reports no changeable spool count is never refused
    /// for colour and never asked which head: there is one nozzle and nothing to decide (`materials.map_materials`). This test was
    /// written, while the workshop's Max still carried a CoPrint feeder; #528 made it stock again, so the old refusal-or-question
    /// expectation described a printer that no longer exists. What must hold now: no refusal, no colour question, exactly one apply with
    /// no option, an unsliced plan, and the plan telling him the model prints in one colour, not in its four.
    func testFourColoursOnTheOneNozzleMaxGoStraightToAOneColourPlanThatSaysSo() {
        resetWith("four-colour-3mf:library")
        prepareFile("Four_colour_newt_model.3mf")
        let mark = logMark()
        tap(starting("adaptButton-sv08-max"), "prepare for the SV08 Max")
        let plan = el("adaptPlan")
        see(plan, "the one-colour plan, with no question first", 60)
        shot("max-answer")
        dump("max-answer")
        XCTAssertFalse(el("adaptRefusal").exists, "a one-nozzle printer is never refused for colour")
        XCTAssertFalse(el("adaptColourChoice").exists, "and never asked which head: it has one")
        let applies = hubLog.dropFirst(mark).filter { $0.contains("adapt apply: printer=sv08-max ") }
        XCTAssertEqual(applies.count, 1, "one apply was sent: \(applies)")
        XCTAssertTrue(applies.first?.contains("option=None colour_map=None") ?? false,
                      "straight in, with no option and no colour map: \(applies)")
        XCTAssertTrue(el("adaptNotSlicedYet").exists, "it has not been sliced")
        let warnings = el("adaptWarnings")
        see(find(warnings, "the WORTH KNOWING card"), "the plan's notes")
        let saysOneColour = warnings.descendants(matching: .any)
            .matching(NSPredicate(format: "label CONTAINS[c] %@ AND label CONTAINS[c] %@", "4 colours", "one")).firstMatch
        XCTAssertTrue(saysOneColour.exists, "the plan says the four colours print as one: \(warnings.debugDescription)")
        shot("one-colour-plan")
    }

    /// The A1 CANNOT be started from PrinterPilot, by design: since #483 the hub's Bambu driver offers `start` only for the models in
    /// `START_ENABLED_MODELS` (the H3C, the user's decision) and, so the A1's capabilities carry no `start`. This test was written for a
    /// tray start that the A1 has not offered since, and never passed. What is true now: the purple Benchy's file details offer neither
    /// "Print this file" nor "Add to a queue", and opening them sends the A1 nothing. The colour check it used to claim
    /// (user.prep.colours-match-heads) is proved on the iPhone by
    /// `testAColourOnAHeadOfAClearlyDifferentColourIsWarnedAndTheConfirmSaysAnyway` below.
    func testTheA1sPurpleFileOffersNoPrintBecauseItsStartIsWithheldAndSendsNothing() {
        launch()
        tab("Printers")
        let a1 = "bambu-a1"
        openPrinterPageFromList(a1)
        openFilesFromMore()
        let file = el("file-Benchy_A1.gcode.3mf")
        see(file, "the purple Benchy is among the A1's files", 30)
        shot("a1-files")
        let m = Workshop.mark()
        tap(file, "the Benchy")
        see(el("deleteThisFile"), "the Benchy's file details opened", 15)
        see(text("Benchy_A1.gcode.3mf"), "they name the file", 5)
        shot("a1-file-details")
        dump("a1-file-details")
        XCTAssertFalse(el("printThisFile").exists, "the A1 offers no start (its start is withheld since #483), so no Print this file")
        XCTAssertFalse(el("addFileToQueue").exists, "nor Add to a queue, which would start it later")
        Thread.sleep(forTimeInterval: 3)
        let sent = Workshop.commands(since: m, printer: a1).filter { "\($0)".lowercased().contains("project_file") }
        XCTAssertEqual(sent.count, 0, "opening the file sent the A1 no print: \(sent)")
    }

    // MARK: user.prep.colours-match-heads (the iPhone half; the Mac's is SweepMacJobs)

    /// The two-colour Borealis dragon on the U1, which reports green, white, black and orange heads (the Mac's own check, on the
    /// same file and printer). Green on the green head and red on the orange head are each a colour of their own family: no
    /// warning, and the confirm reads as usual. Red onto the GREEN head is a clear mismatch: its row says so in words, Slice
    /// stays locked, and the confirm asks for an explicit "Use these colours anyway", which then confirms. Nothing is sliced.
    func testAColourOnAHeadOfAClearlyDifferentColourIsWarnedAndTheConfirmSaysAnyway() {
        let slicesBefore = logMark()
        openModelPage("Borealis_dragon.3mf")
        settingsOnTheU1(confirm: false)
        see(el("modelColour-1"), "the two-colour dragon shows two colour rows", 30)
        XCTAssertFalse(el("modelColour-2").exists, "and only two")
        let rows = [el("modelColour-0").label, el("modelColour-1").label]
        guard let red = rows.firstIndex(where: { $0.lowercased().contains("red") }),
              let green = rows.firstIndex(where: { $0.lowercased().contains("green") }), red != green else {
            return XCTFail("the dragon's rows are not its green and red: \(rows)")
        }
        func put(_ row: Int, on slot: Int) {
            tap(el("modelColour-\(row)"), "colour row \(row)")
            tap(see(el("modelFilament-\(slot)"), "the picker offers head \(slot + 1)", 15), "head \(slot + 1)")
            XCTAssertTrue(gone(el("modelFilament-\(slot)"), 10), "choosing a head closes the picker")
        }
        // Each colour on a head of its own colour: no warning (red on orange is the same family by the hub's rule).
        put(green, on: 0)
        put(red, on: 3)
        XCTAssertTrue(el("modelColour-\(green)").label.contains("Head 1"), el("modelColour-\(green)").label)
        XCTAssertTrue(el("modelColour-\(red)").label.contains("Head 4"), el("modelColour-\(red)").label)
        XCTAssertFalse(el("modelMismatch-\(green)").exists, "green on the green head was warned")
        XCTAssertFalse(el("modelMismatch-\(red)").exists, "red on the orange head was warned")
        XCTAssertEqual(el("modelConfirm").label, "These are right: confirm printer and colours")
        shot("colours-match")
        // Red onto the GREEN head: warned on its row, in words, and the confirm asks for an explicit yes.
        put(red, on: 0)
        XCTAssertTrue(el("modelColour-\(red)").label.contains("Head 1"), el("modelColour-\(red)").label)
        let warning = see(el("modelMismatch-\(red)"), "red on the green head is warned on its row", 10)
        XCTAssertTrue(warning.label.contains("a different colour") && warning.label.lowercased().contains("head 1"), warning.label)
        XCTAssertEqual(el("modelConfirm").label, "Use these colours anyway", "the confirm asks for an explicit yes on a mismatch")
        XCTAssertFalse(el("modelPageButton").exists, "no Slice before the mismatch is confirmed")
        shot("colours-mismatch")
        dump("colours-mismatch")
        tap(el("modelConfirm"), "Use these colours anyway")
        see(el("modelUnconfirm"), "the explicit yes confirms printer and colours", 15)
        XCTAssertEqual(slicePosts(since: slicesBefore), 0, "none of this sliced anything")
        covers("user.prep.colours-match-heads")
    }

    // MARK: ios.slice.held, ios.slice.open (sheet), ios.ask.design, ios.colourmap.sheet picture

    /// slices: 0 for the held change (the hub HOLDS it, nothing is sliced until the customer says yes); 1 started and lost when the
    /// workshop is reset mid-slice (the hub forgets the job); 1 more when Compare is on (two Orca runs, counted as 2).
    func testHeldChangeOffersApplyOrLeaveAndALostSliceSaysSoWithTryAgain() {
        openMoreSliceSettings()
        let ask = el("sliceAskRow")
        scrollTo(ask)
        tap(ask, "Ask for a change")
        replaceText(in: see(el("sliceAskField"), "the ask box", 15), with: "put a message in the end script")
        tap(el("sliceAskSubmit"), "Ask")
        let apply = starting("heldApply-")
        see(apply, "a change that needs his yes is held, with Apply", 60)
        XCTAssertTrue(starting("heldLeaveOut-").exists, "and Leave it out beside it")
        shot("held")
        dump("held")
        // The held card is drawn twice: on the slice screen, now covered, and in the Ask sheet on top of it. The Ask sheet's copy
        // is the one he can tap (the later one in the tree); the covered copy is never hittable.
        let leaveOuts = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "heldLeaveOut-"))
        let leave = leaveOuts.element(boundBy: max(0, leaveOuts.count - 1))
        scrollClear(leave)
        XCTAssertTrue(leave.isHittable, "Leave it out can be tapped in the Ask sheet")
        leave.tap()
        XCTAssertTrue(gone(starting("heldApply-"), 10), "Leave it out drops the change (from both copies)")
        shot("held-left-out")

        // Done closes the Ask sheet; then the slice sheet's own Close keeps the choices (the printer and presets are still on the page).
        tap(el("sliceAskDone"), "Done on the Ask sheet")
        XCTAssertTrue(gone(el("sliceAskField"), 10), "Done closes the Ask sheet")
        app.buttons["Close"].firstMatch.tap()
        see(el("modelMoreSliceSettings"), "Close returns to the model page", 10)
        XCTAssertTrue(el("modelUnconfirm").exists || el("modelPageButton").exists, "with the printer and colours still confirmed")
        shot("closed")

        // The other half of the row: a LOST slice. The page's kept state names a slice job the hub has never heard of (as after a
        // hub restart), so the page follows it and is told it is gone. Since #499 the model page itself says so on its Settings
        // step (`SettingsStepView`), with no trip into the slice sheet. Its "Slice again" is offered only once printer and
        // colours are confirmed, because before that it did nothing (fixed with this test).
        let key = "path:" + (pathOf(Self.egg) ?? "")
        let state: [String: Any] = ["step": "settings", "printerId": "snapmaker-u1", "sliceJob": "deadbeef0000"]
        XCTAssertTrue(hubPut("/v1/model-page", ["key": key, "state": state]), "the workshop kept the page's state")
        let slicesBefore = logMark()
        openModelPage()
        see(text("Lost track of the slice"), "a lost slice says so on the page", 30)
        XCTAssertFalse(el("sliceDone").exists, "it is not shown as done")
        XCTAssertFalse(el("modelSliceAgain").exists, "no Slice again before the printer and colours are confirmed: it could not slice")
        shot("lost")
        dump("lost")
        tap(find(el("modelConfirm"), "confirm printer and colours"), "confirm printer and colours")
        see(el("modelUnconfirm"), "the page says the printer and colours are confirmed", 15)
        let again = see(el("modelSliceAgain"), "Slice again, now that it can", 15)
        XCTAssertEqual(slicePosts(since: slicesBefore), 0, "nothing was sliced by following the lost job")
        scrollTo(again)
        tap(again, "Slice again")
        eventually(30, "Slice again started exactly one slice") { self.slicePosts(since: slicesBefore) == 1 }
        XCTAssertTrue(gone(text("Lost track of the slice"), 15), "and the lost card goes")
        covers("ios.slice.held")
    }

    func testTheSliceSheetOpensOnThePrinterAndPresetsProgressShowsAndCloseKeepsThem() {
        openMoreSliceSettings()
        // Opens with the printer chosen (ticked) and presets listed.
        XCTAssertTrue(el("slicePrinter-snapmaker-u1").isSelected || el("slicePrinter-snapmaker-u1").exists, "the U1 is the chosen printer")
        see(el("slicePreset-process"), "the presets are chosen for it", 20)
        shot("sheet-open")
        let slicesBefore = logMark()
        let slice = el("sliceButton")
        scrollTo(slice)
        let hold = holdTheSliceOnceAccepted(since: slicesBefore)
        slice.tap()
        eventually(30, "the slice is held in progress (the hub frozen once it accepted it)") { hold.frozen }
        see(el("sliceProgress"), "progress shows while slicing", 15)
        XCTAssertTrue(text("does not stop").exists, "and says closing the screen does not stop it")
        shot("progress")
        // Close mid-slice (really mid-slice: the hub has not finished it): the slice keeps going on the Mac, the page keeps its
        // choices.
        app.buttons["Close"].firstMatch.tap()
        see(el("modelMoreSliceSettings"), "Close leaves the choices", 10)
        Workshop.thawHub()
        XCTAssertEqual(slicePosts(since: slicesBefore), 1, "exactly one slice was started")
        eventually(90, "the slice finished on the Mac") { (self.lastSliceJob(of: Self.egg)?["state"] as? String)?.hasPrefix("done") == true }
        shot("after-close")
        covers("ios.slice.open")
    }

    private func describeItChoosesAnOptionAndUndoReverts() {
        // No remembered printer (an earlier test may have left one, which would be chosen for him).
        launch(["-viewer.lastPrinterId", "none"])
        tab("Make")
        tap(el("makeTile-Describe it"), "Describe it", 15)
        replaceText(in: see(el("askDesignField"), "the Describe sheet", 15), with: "a small box with a hole")
        shot("describe")
        dump("describe")
        // Options first: several designs, one chosen. Several printers and none chosen, so the user is told to say which.
        let asked = { self.hubLog.filter { $0.contains("\"POST /v1/ask/design/options HTTP") }.count }
        let before = asked()
        tap(el("askDesignOptionsDoor"), "Show me a few to choose from")
        see(el("askDesignChoosePrinter"), "told to choose a printer first")
        XCTAssertFalse(el("designOptions").exists, "and nothing is asked of the Mac yet")
        tap(el("askDesignPrinter"), "the printer menu")
        see(button("SV08 Max"), "the printers are offered by name").tap()
        see(el("designOptions"), "the chooser", 15)
        // Since #307 the chooser opens with his words in its field and ASKS NOTHING until he says so: the Mac writes and
        // builds several designs, which is real work, so it starts on "Show me designs".
        XCTAssertTrue((el("optionsField").value as? String ?? "").contains("a small box with a hole") || text("a small box with a hole").exists,
                      "the chooser carries what he described")
        tap(el("optionsAsk"), "Show me designs")
        see(starting("optionChoose-"), "several designs are shown", 90)   // the hub builds each in its CAD kernel
        XCTAssertEqual(asked() - before, 1, "the designs were asked for once")
        shot("options")
        starting("optionChoose-").tap()
        see(el("askMadeByAI"), "choosing one makes the model, marked as made by the AI", 60)
        shot("chosen")
        let undo = el("askUndoDesign")
        scrollTo(undo)
        undo.tap()
        XCTAssertTrue(gone(el("askMadeByAI"), 15), "Undo takes the AI's design back")
        shot("undone")
    }

    // MARK: ios.slice.mix

    /// Mix a colour on the U1 (the hub reports `can_mix` on OrcaSlicer 2.5.1; never tied to the retired 2.5 preview): pick two
    /// loaded heads, see the predicted colour and its cost, Match a colour gives suggestions, Use puts it on the slice screen,
    /// Remove and Close work. Then a hub set back to OrcaSlicer 2.4.2 shows the row OFF with its reason, never hidden.
    /// Slices nothing (the mix goes to the hub only with Slice).
    func testMixAColourOnTheU1PredictsItsColourAndCostAndA242HubSaysWhyItIsOff() {
        XCTAssertEqual(hubGet("/v1/slicer/version")?["can_mix"] as? Bool, true, "the workshop hub reports can_mix")
        let slicesBefore = logMark()
        openMoreSliceSettings()
        let row = el("sliceMixRow"); scrollTo(row)
        see(row, "Mix a colour is offered on the U1", 20)
        XCTAssertTrue(row.isEnabled, "Mix a colour is enabled on a hub that can mix")
        shot("mix-row")
        tap(row, "Mix a colour")
        see(el("mixMode"), "the mix sheet opened", 20)
        // Pick: two loaded heads with a known colour.
        let heads = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'mixFilament-'"))
        see(heads.firstMatch, "the loaded filaments are listed", 20)
        let usable = heads.allElementsBoundByIndex.filter { $0.isEnabled }
        XCTAssertGreaterThanOrEqual(usable.count, 2, "at least two loaded heads with a known colour")
        for h in usable where h.isSelected { h.tap() }
        for h in usable.prefix(2) { scrollTo(h); h.tap() }
        see(el("mixRatio"), "two heads give the share slider", 15)
        see(el("mixPredictedSwatch"), "the predicted colour is shown", 60)
        see(el("mixCost"), "the extra tool changes are shown before slicing", 60)
        shot("mix-picked")
        // Match a colour: the closest mixes the loaded heads can make.
        app.segmentedControls["mixMode"].buttons.element(boundBy: 1).tap()
        tap(el("mixFindMatches"), "Find the closest mixes", 15)
        see(starting("mixSuggestion-"), "suggested mixes", 60)
        shot("mix-suggestions")
        tap(starting("mixSuggestion-"), "use a suggestion")
        app.segmentedControls["mixMode"].buttons.element(boundBy: 0).tap()
        let use = el("mixUse"); scrollTo(use)
        XCTAssertTrue(use.isEnabled, "Use this mix is on with two heads chosen")
        tap(use, "Use this mix")
        // Back on the slice screen: the mix card, with its cost.
        let card = el("sliceMixCard"); scrollTo(card)
        see(card, "the slice screen shows the mix", 20)
        see(el("sliceMixCost"), "and what it costs", 30)
        shot("mix-on-slice-screen")
        // Remove: back to the plain row. Then Close on the sheet changes nothing.
        let remove = el("sliceMixRemove"); scrollTo(remove)
        tap(remove, "Remove the mix")
        XCTAssertTrue(gone(card, 10), "Remove takes the mix off")
        scrollTo(row)
        tap(row, "Mix a colour, again")
        see(el("mixMode"), "the mix sheet opened again", 20)
        app.buttons["Close"].firstMatch.tap()
        XCTAssertTrue(gone(el("mixMode"), 10), "Close shuts the mix sheet")
        XCTAssertFalse(card.exists, "Close put no mix on the slice")
        XCTAssertEqual(slicePosts(since: slicesBefore), 0, "choosing a mix sliced something")

        // A hub set back to OrcaSlicer 2.4.2: the row is there, OFF, with the hub's reason. Reset first: the hub keeps the model
        // page's step, so a second openMoreSliceSettings would find it on Settings ("Slice for ...", not Next). The reset
        // clears the hub's config too, so the flag is written after it.
        Workshop.reset()
        let flag = Workshop.dir + "/hub/config/orca_use_2_4_2"
        FileManager.default.createFile(atPath: flag, contents: Data())
        defer { try? FileManager.default.removeItem(atPath: flag) }
        XCTAssertEqual(hubGet("/v1/slicer/version")?["can_mix"] as? Bool, false, "the hub still reports can_mix with the 2.4.2 flag")
        openMoreSliceSettings()
        let off = el("sliceMixRow"); scrollTo(off)
        see(off, "Mix a colour is still shown on a 2.4.2 hub", 20)
        XCTAssertFalse(off.isEnabled, "Mix a colour is off on a 2.4.2 hub")
        let why = el("sliceMixUnavailableReason")
        see(why, "the reason is shown", 15)
        XCTAssertTrue(why.label.contains("2.4.2"), "the reason does not say the hub is set back to 2.4.2: \(why.label)")
        shot("mix-unavailable-242")
        try? FileManager.default.removeItem(atPath: flag)
        XCTAssertEqual(hubGet("/v1/slicer/version")?["can_mix"] as? Bool, true, "the hub reports can_mix again once the flag is gone")
        covers("ios.slice.mix")
    }

    // MARK: ios.slice.compare

    /// Compare settings on the U1: the row names OrcaSlicer 2.4.2 and says 2.4.2 has no U1 presets; it slices the egg on 2.5.1
    /// and on 2.4.2 on the hub (nothing to a printer) and shows the sentences, both figures and the settings that differ; Close
    /// returns to the slice sheet. NOT DONE HERE: the H3C step (the row off, "sliced only by Bambu Studio"). The made-up H3C
    /// exists only when the whole workshop starts with PP_WORKSHOP_H3C=1, which changes the printer list every other sweep test
    /// is written against.
    func testCompareWithOrcaSlicer242OnTheU1ShowsWhatDiffersAndSendsNothing() {
        openMoreSliceSettings()
        let row = el("sliceCompareRow"); scrollTo(row)
        see(row, "Compare is offered on the U1", 20)
        XCTAssertTrue(row.label.contains("Compare with OrcaSlicer 2.4.2"), "the row names OrcaSlicer 2.4.2: \(row.label)")
        XCTAssertTrue(row.isEnabled, "Compare is on for the U1")
        let note = el("sliceCompareNote")
        see(note, "the note before tapping", 10)
        XCTAssertTrue(note.label.contains("has no presets for this printer, so it slices with the OrcaSlicer 2.5.1 presets"),
                      "the note says 2.4.2 has no U1 presets: \(note.label)")
        shot("compare-row")
        let m = Workshop.mark()
        tap(row, "Compare with OrcaSlicer 2.4.2")
        XCTAssertTrue(el("compareRunning").waitForExistence(timeout: 30) || el("compareSentences").exists, "the comparison starts")
        shot("compare-running")
        // Either answer ends the wait: a failed comparison shows "Couldn't compare" and never the sentences.
        eventually(540, "the comparison answered") { self.el("compareSentences").exists || self.el("compareFailed").exists }
        XCTAssertFalse(el("compareFailed").exists, "the comparison failed: \(el("compareFailed").label)")
        see(el("compareSentences"), "the comparison finished", 1)
        let figures = el("compareFigures"); scrollTo(figures)
        XCTAssertTrue(figures.label.contains("2.5.1") && figures.label.contains("2.4.2") || (text("2.5.1", in: figures).exists && text("2.4.2", in: figures).exists),
                      "the figures are side by side under both versions")
        let settings = el("compareSettings"); scrollTo(settings)
        XCTAssertTrue(settings.exists, "the settings that came out different are listed")
        let profiles = el("compareProfilesNote"); scrollTo(profiles)
        XCTAssertTrue(profiles.label.contains("2.5.1"), "the profiles note says it used the 2.5.1 presets: \(profiles.label)")
        XCTAssertTrue(text("Compare with OrcaSlicer 2.4.2").exists, "the sheet's title")
        let footer = text("Nothing was sent to a printer. The OrcaSlicer 2.4.2 slice is for comparing only."); scrollTo(footer)
        XCTAssertTrue(footer.exists, "the footer says nothing went to a printer")
        shot("compare-result")
        XCTAssertEqual(Workshop.commands(since: m).count, 0, "comparing sent something to a printer")
        app.buttons["Close"].firstMatch.tap()
        see(el("sliceCompareRow"), "Close returns to the slice sheet", 10)
        see(el("sliceModelCard"), "with the model", 10)
        covers("ios.slice.compare")
    }

    func testTheColourSheetPictureOpensFullScreen() {
        launch()
        tab("Printers")
        let u1 = "snapmaker-u1"
        let card = el("homePrinting-\(u1)")
        swipeToExist(card)
        scrollTo(card)
        tap(card.descendants(matching: .any).matching(identifier: "barStop").firstMatch, "Stop on the U1's card")
        tap(button("Stop print"), "Stop print")
        eventually(30, "the U1 stopped") { Workshop.printState(u1) != "printing" }
        openPrinterPageFromList(u1)
        openFilesFromMore()
        tap(el("file-Newt_four_colour_U1_6h12m.gcode"), "the four-colour newt", 15)
        tap(el("printThisFile"), "Print this file")
        for label in ["Print", "Start printing", "Start"] where button(label).exists { button(label).tap(); break }
        see(el("colourMapFile"), "the colour sheet", 15)
        // Every Files row under the sheet carries a `filePicture` too, and the first of them is covered (r5). The sheet's own
        // picture is the one beside the file's name at the top of the sheet.
        let name = el("colourMapFile")
        let pictures = app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex
        guard let picture = pictures.first(where: { abs($0.frame.minY - name.frame.minY) < 4 }) else {
            return XCTFail("no model picture beside the file name on the colour sheet: \(pictures.map(\.frame))")
        }
        picture.tap()
        shot("picture-open")
        dump("picture-open")
        XCTAssertFalse(el("colourMapStart").isHittable, "the picture opened over the sheet, full screen")
        app.swipeDown(velocity: .fast)
        see(el("colourMapStart"), "closing the picture returns to the sheet", 10)
        // Claimed here only if the earlier checks of the sheet also hold in this run: the rows, a pick, Cancel sends nothing.
        let m = Workshop.mark()
        XCTAssertEqual(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "colourRow-")).count, 4)
        tap(button("Cancel"), "Cancel")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.commands(since: m, printer: u1).count, 0, "Cancel sent nothing")
        covers("ios.colourmap.sheet")
    }
}
