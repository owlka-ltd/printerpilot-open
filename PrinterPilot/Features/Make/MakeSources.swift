import SwiftUI

/// THE WAYS A MODEL GETS INTO PRINTERPILOT, on the tab where they belong.
///
/// He is right, and "empty" was the whole problem. The tab listed a Library that is populated from
/// elsewhere, so on a new hub it had nothing in it and nothing to DO -- no way in, and no sign that
/// there was supposed to be one. A tab that can only ever show you what you already have is not a place
/// you go to make something.
///
/// So the ways in are on the tab, always, whether the Library is empty or not. Each one says honestly what it is:
/// the two that work say what they do, and the two that are not built say so in a sentence rather than being
/// absent. **Absent is worse than "not yet".** A missing row reads as "this app cannot do that"; a row that says
/// what is coming reads as a plan, and it stops the user having to ask where something went. THESE ARE WAYS A
/// MODEL STARTS, NOT TOOLS YOU CHOOSE BETWEEN.
///
/// He caught the contradiction they created, and he was right:
///
/// The recommendation he is agreeing with is that a model lives in ONE place which can both design and
/// slice it, rather than two modes with a "promote to slicer" step between them. Labelling the doors
/// CAD and Slice contradicted that on the very first screen: it told the customer to decide which tool
/// they were in before they had anything to work on.
///
/// So these answer "where does this model come from" -- a shape, a file, MakerWorld, Printables -- and
/// every one of them lands in the same place afterwards. Designing and slicing are things you DO to a
/// model, not places you go.
struct MakeSource: Identifiable, Equatable {
    enum Readiness: Equatable {
        /// Works now.
        case ready
        /// Built on the Mac but needs something switched on first, named in `note`.
        case needsSetUp(String)
        /// Not built. `note` says what is missing, in the customer's words.
        case notYet(String)
    }

    let id: String
    let title: String
    let blurb: String
    let icon: IconName
    let readiness: Readiness

    var isTappable: Bool {
        if case .notYet = readiness { return false }
        return true
    }
}

/// TWO DOORS, and everything is behind one of them.
///
/// He is right, and the flat list was hiding the only question that matters first: do you have a file, or not?
/// Everything else is a detail of one of those two answers.
///
/// **EXACTLY TWO, AND NOTHING ELSE ON THE SCREEN.** The first cut had grown a third door and kept the Library underneath both. The third door ("Recent files", which he had
/// allowed on top of his own two) is gone, and the Library listing moved to where a thing you already have belongs --
/// behind door two. The top of the tab is now the one question and nothing else.
///
/// SLICING IS NOT A DOOR. It was, and it should not have been -- it is something you do to a model you already have, so
/// it belongs after a file is chosen, not before.
struct MakeDoor: Identifiable, Equatable {
    let id: String
    let title: String
    let blurb: String
    /// The options behind this door, listed when it opens.
    let options: [MakeSource]

    /// The door a deep link or a just-arrived model has to open before its row exists to scroll to.
    static let openId = "open"
    static let newId = "new"

    /// How many files `GET /v1/folder/recents` returns.
    ///
    /// **IT IS NO LONGER WHAT ANY DOOR SHOWS, AND THERE IS NO `recentId` ANY MORE.** Two things happened to that third
    /// door and they have to be read together: he changed what it LISTS (the whole PrinterPilot folder, not a recency
    /// window) and then he removed the door itself. So the folder listing lives behind the "open"
    /// door and this constant is now only the cap on the hub's `recents` route -- which is still real, still documented,
    /// and still what `MacFileBrowserTests` and the demo hub check the answer against.
    static let recentCount = 20

}

extension MakeSource {
    /// Sentence for a door that needs the Mac's design engine, which is an optional install. Asked rather than
    /// assumed (`/v1/cad/vocabulary`): offering something that always fails is worse than saying what is missing.
    static let needsEngine = "The design engine isn't installed on your Mac yet."

    /// - `cadReady`: the hub answered `/v1/cad/vocabulary`, so the design engine is installed and will build.
    /// - `meshyReady`: the hub already holds a Meshy key (`MeshyReadiness`). When it does not, the Meshy row is ABSENT: no
    ///   "connect your account" row and no note asking for anything. A customer is never asked for an API key - (hard rule). Meshy
    ///   runs only on a key the hub holds (the owner's, set on the hub, or a future Owlka-held account); whether Owlka pays for a
    ///   shared Meshy account is the user's later money decision. This deliberately overrides "absent is worse than not yet" above
    ///   for this one row: a row whose only fix is a key the customer must fetch is the thing the rule forbids.
    /// - `logoReady`: the hub's design vocabulary has the `logo` step (hub). Without it the row is absent: an older hub cannot
    ///   make a logo, and the row would only ever fail.
    static func doors(cadReady: Bool, meshyReady: Bool, logoReady: Bool = false) -> [MakeDoor] {
        [
            // THREE OPTIONS, AND NO PAST FILES. He says "no past files" twice in one sentence, which is why reopening a
            // design is behind the OTHER door and not this one.
            MakeDoor(id: MakeDoor.newId, title: "Build something new",
                     blurb: "Nothing to start from. You describe it, or draw it.",
                     options: [
                        // THE FRONT DOOR OF AN AI-FIRST PRODUCT. The shape and Meshy doors beside it stay
                        // complete: nothing becomes ask-only.
                        MakeSource(id: "ask", title: "Describe it and let the AI build it",
                                   blurb: cadReady
                                       // "Picks a shape" described the catalogue this door used to reach. It reaches the generator, which
                                       // writes the geometry for what you described. Corrected, not redesigned.
                                       ? "Say it in a sentence, like \u{201C}a hook for a broom handle\u{201D}. Your Mac designs it, builds it and checks it will print."
                                       : "Your Mac can build what you describe once the design engine is installed on it.",
                                   icon: .spark,
                                   readiness: cadReady ? .ready : .needsSetUp(needsEngine)),
                     ]
                     + (meshyReady
                        ? [MakeSource(id: "meshy", title: "Make it with Meshy",
                                      blurb: "Meshy makes a model from a description. Your Mac then checks it will actually print, which a generated model often will not.",
                                      icon: .spark, readiness: .ready)]
                        : [])
                     + [
                        MakeSource(id: "cad", title: "Start from a basic shape",
                                   blurb: cadReady
                                       ? "A box, a cylinder or a tray to begin with. Change it, then print it."
                                       : "Your Mac can build shapes once the design engine is installed on it.",
                                   icon: .workbench,
                                   readiness: cadReady ? .ready : .needsSetUp(needsEngine)),
                     ]
                     + (cadReady && logoReady
                        ? [MakeSource(id: "logo", title: "Logo from a picture",
                                      blurb: "An SVG or a PNG of a few flat colours, made into one part per colour, each on the right head.",
                                      icon: .workbench, readiness: .ready)]
                        : [])),
            // ITS BLURB NAMES THE FOLDER, because the screen must not misdescribe itself. after being shown ONE file
            // where he had twenty-four over a full folder listing is worse than the bug it replaced: he reads "the
            // last 20" and counts 24. The words are HERE, on the card he reads before tapping, rather than in a
            // static nothing renders -- a promise no customer can see is not a promise, and a test asserting one pins
            // nothing.
            //
            // ONE SENTENCE, cut from three. Three sentences as the longest text on the screen whose whole point is
            // that it got simplified was the thing he has asked us to stop doing. It still has to carry four words --
            // the folder, printed, opened, sort -- and the two sites, because the door genuinely holds those too and
            // leaving them out understates it in the other direction.
            MakeDoor(id: MakeDoor.openId, title: "Open something that exists",
                     blurb: "Everything in your PrinterPilot folder, sorted by when you last printed or opened "
                          + "it, plus online models from MakerWorld, Printables, Thingiverse and MyMiniFactory.",
                     options: [
                        // ONE WAY TO LOOK ELSEWHERE, and it is not a peer of anything made here. looking at this door A design made
                        // here is a file on his Mac and is in the folder listing below, so the row that used to sit beside this one
                        // ("Open a design you made here") is gone. What is left is the one thing the folder cannot do: reach a file
                        // that is NOT in it. Id stays `prepare`: it opens the same sheet, and every test and deep link that names it
                        // keeps working.
                        MakeSource(id: "prepare", title: "Browse somewhere else",
                                   blurb: "Your Mac, Google Drive, Dropbox or OneDrive, or this phone.",
                                   icon: .layers, readiness: .ready),
                        // The two sites are drawn NATIVELY (`SiteHomeView`): the hub fetches them politely and the app renders. The
                        // real website is one tap away inside, and is the sign-in and the fallback. "Print this" lands the model in
                        // the Library through the hub and opens here. NAMED FOR THE SITE, NOT FOR SEARCHING IT. The search is the
                        // site's own, on the site's own page; the Make screen carries none, so no row here may be called "Search ..."
                        // (pinned by `testNoRowOnTheMakeScreenStartsWithSearch`). ONE GATEWAY, NOT TWO ROWS. It opens the browser on
                        // the site he used last (`ModelSite.lastUsed`, MakerWorld the first time); the MakerWorld / Printables toggle
                        // is on the screen it opens. Pinned by `OnlineModelsGatewayTests`.
                        MakeSource(id: "online", title: "Browse online models",
                                   blurb: OnlineModelsCopy.blurb,
                                   icon: .globe, readiness: .ready),
                        // The id stays `findboth`: it opens the same door and every test and link that names it keeps working. The label is true
                        // only because `AISearchSheet` really curates, and says so only when it did.
                        MakeSource(id: "findboth", title: "AI search",
                                   blurb: "Describe what you want and let AI curate a shortlist for you to review",
                                   icon: .search, readiness: .ready),
                     ]),
            // NO THIRD DOOR. It existed, he allowed it, and he withdrew it What was behind it -- the PrinterPilot
            // folder listing, which is the thing he actually wanted and which replaced a useless twenty-file
            // window -- is rendered behind the "open" door instead. The LIST survived; only the door did not. See
            // `MakeView.sources`, and this door's own blurb above for the words that promise it.
        ]
    }
}

/// The row for one way in.
struct MakeSourceRow: View {
    let source: MakeSource
    let tapped: () -> Void

    var body: some View {
        Button(action: tapped) {
            Card(padding: 12) {
                HStack(spacing: 12) {
                    LineIcon(name: source.icon, size: 22, stroke: 1.8,
                             color: source.isTappable ? Theme.mark : Theme.muted)
                        .frame(width: 30)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(source.title)
                            .font(.ppBodyMedium)
                            .foregroundStyle(source.isTappable ? Theme.text : Theme.muted)
                        Text(blurbText).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    if source.isTappable {
                        LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                    } else {
                        Pill(text: "Soon")
                    }
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(!source.isTappable)
        .accessibilityIdentifier("makeSource-\(source.id)")
        .accessibilityElement(children: .combine)
    }

    /// The note replaces the blurb when there is one, because what is standing in the way is more use
    /// than what the thing would do if it were not.
    private var blurbText: String {
        switch source.readiness {
        case .ready: return source.blurb
        case .needsSetUp(let note), .notYet(let note): return note
        }
    }
}

/// One of the two doors, as the card you tap to choose it.
///
/// Deliberately bigger and plainer than a `MakeSourceRow`: this is the ONLY thing on the screen, and the
/// customer answers it before seeing any option.
///
/// It carries the door's blurb, which names what is behind it ("A file you have, a model you already made, or
/// one of the millions on Printables and MakerWorld") so neither door reads as a dead end before it is tapped.
/// It does NOT carry a count: this comment claimed it did, from a version that never shipped one, and a
/// comment asserting something the code does not do is worse than no comment.
struct MakeDoorCard: View {
    let door: MakeDoor
    let tapped: () -> Void

    var body: some View {
        Button(action: tapped) {
            Card(padding: 16) {
                HStack(spacing: 14) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(door.title).font(.ppHeadline).foregroundStyle(Theme.text)
                        Text(door.blurb).font(.ppBody).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .chevron, size: 18, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("makeDoor-\(door.id)")
        .accessibilityElement(children: .combine)
    }
}


/// The "Browse online models" subtitle, ONE place for it. Names every site the browser opens, and stays short enough for two lines on a
/// phone.
enum OnlineModelsCopy {
    static let blurb = "MakerWorld, Printables, Thingiverse and MyMiniFactory. Print opens it in Make."
}
