import Foundation
import WebKit

/// KEEPING THE CUSTOMER INSIDE PRINTERPILOT WHILE THEY BROWSE A MODEL SITE.
///
/// After testing build 7: MakerWorld shows a modal inside our web view, "Get the full app experience... Open in Bambu
/// Handy".
///
/// WHAT THIS IS: COSMETIC SUPPRESSION of a competitor's upsell, inside our own browser, in the customer's own
/// web view. It hides one promo and nothing else. It is not an ad blocker, does not touch the site's data or
/// network traffic, and the site works the same without it.
///
/// THREAT MODEL: ordinary use. It stops the common promo from showing and a stray tap from leaving the app. It
/// is NOT built to defeat a site that is deliberately re-worded to get round it. It matches intent and structure
/// rather than exact strings (see `SitePromoSuppression`), and when something still gets past it a separate
/// tripwire REPORTS that, so a rule that has stopped working is visible instead of silent.
///
/// TWO LAYERS:
/// 1. `SiteNavigationPolicy`: native, pure, decides whether a navigation may happen at all. A deep link to a native app or
///    an App Store page cannot take the customer out. A link to BAMBU HANDY is not merely refused: it is DIVERTED into the
///    Send-to-Make action.
/// 2. `SitePromoSuppression.script`: a page script that hides the promo modal, at document start and again
///    whenever later content renders (the modal is drawn by the site's own JavaScript, after load).

// MARK: - Layer 1: where a navigation may go

enum SiteNavigationPolicy {
    /// Schemes that stay inside the web view. `about` and `blob` are the page's own.
    static let allowedSchemes: Set<String> = ["https", "http", "about", "blob"]
    /// Pages that exist to send the customer to another app.
    static let appStoreHosts: Set<String> = ["apps.apple.com", "itunes.apple.com", "play.google.com"]
    /// THE ONE RULE for "this opens Bambu Handy". Native navigation (below) and the page script (injected from
    /// this same list) both use it, so the two layers cannot disagree about what counts.
    static let handySchemes: [String] = ["bambulab", "bblp", "bambuhandy"]
    /// Link shorteners and attribution links that apps use to open an app or its store page. Only Handy when the
    /// address also names Bambu or Handy.
    static let smartLinkHosts: [String] = ["onelink.me", "app.adjust.com", "app.link", "page.link", "go.link"]
    /// A path on Bambu Lab's own site that is the Handy page ("/handy", "/en/bambu-handy/download"). Whole segments
    /// only, so a model called "handy-hook" on makerworld.com is not one. Shared with the page script as a string.
    static let handyPathPattern = "(^|[/_-])(bambu[-_ ]?)?handy([/_.-]|$)"

    enum Decision: Equatable {
        case allow
        /// Refuse it; there is nothing useful to do instead (another app's deep link, an unrelated store page).
        case cancel
        /// A link to Bambu Handy: refuse it, and do the Send-to-Make action in its place.
        case divertToMake
    }

    /// Whether this address opens Bambu Handy: its own URL schemes, its App Store page, a smart link that names it,
    /// or its page on Bambu Lab's site. THE TARGET, not the wording: it does not depend on any text on the page.
    static func isHandyLink(_ url: URL?) -> Bool {
        guard let url, let scheme = url.scheme?.lowercased() else { return false }
        if handySchemes.contains(scheme) { return true }
        guard scheme == "https" || scheme == "http", let host = url.host?.lowercased() else { return false }
        let rest = (url.path + (url.query.map { "?" + $0 } ?? "")).lowercased()
        let names = rest.contains("bambu") || rest.contains("handy")
        if appStoreHosts.contains(host) { return names }
        if smartLinkHosts.contains(where: { host == $0 || host.hasSuffix("." + $0) }) { return names || host.contains("bambu") }
        if host == "bambulab.com" || host.hasSuffix(".bambulab.com") {
            return url.path.lowercased().range(of: handyPathPattern, options: .regularExpression) != nil
        }
        return false
    }

    static func decide(_ url: URL?) -> Decision {
        guard let url else { return .allow }
        if isHandyLink(url) { return .divertToMake }
        guard let scheme = url.scheme?.lowercased() else { return .allow }
        guard allowedSchemes.contains(scheme) else { return .cancel }
        if scheme == "https" || scheme == "http", let host = url.host?.lowercased(), appStoreHosts.contains(host) {
            return .cancel
        }
        return .allow
    }

    /// Whether a refused Handy navigation may start a download: only a tap (`linkActivated`) in the main frame.
    static func shouldDivert(isLinkTap: Bool, isMainFrame: Bool) -> Bool { isLinkTap && isMainFrame }

    /// What to tell the customer when a tap was refused and there is nothing to do instead.
    ///
    /// A REFUSAL MUST NOT BE SILENT. `.cancel` used to return nothing at all, so a button that opened another app
    /// -- Bambu Studio, an App Store page, anything with its own URL scheme -- simply did nothing when tapped,
    /// which reads as a broken app rather than a deliberate refusal. Only for a real tap in the main frame: an
    /// advert's iframe or a scripted redirect is refused quietly, because the customer never asked for it.
    static func refusalSentence(for url: URL?, site: ModelSite) -> String? {
        guard let url else { return nil }
        let scheme = url.scheme?.lowercased() ?? ""
        let what: String
        if scheme == "http" || scheme == "https" {
            what = appStoreHosts.contains(url.host?.lowercased() ?? "") ? "the App Store" : "another app"
        } else {
            what = "another app"
        }
        return "That button opens \(what), which PrinterPilot doesn't use, so nothing was downloaded. "
            + "Tap a Download button on the \(site.title) page and the file will come straight into Make."
    }

    /// False for any address that would leave PrinterPilot. A nil URL is allowed (nothing to leave to).
    static func allows(_ url: URL?) -> Bool { decide(url) == .allow }
}

// MARK: - Layer 2: the promo itself

/// WHAT THE PAGE RULE MATCHES (rewritten; the old one matched three exact lower-case strings).
///
/// It matches INTENT AND STRUCTURE, in this order of trust:
///  1. A control whose TARGET is Handy: an href / data-href / formaction / onclick that names a Handy scheme, its
///     App Store page, a smart link naming it, or its page on bambulab.com. No wording involved.
///  2. A control whose WORDS name the app, however cased, spaced, hyphenated or accented ("BAMBU-Handy", "Bambu
///     Hándy", "Get the Handy app", "Continue in Bambu Handy"): text is reduced to its letters and digits and
///     compared with a short list of names, so punctuation, case and the control being split across several
///     elements ("Open in <b>Bambu</b> <b>Handy</b>") no longer matter.
///  3. A TAP, whatever the markup: one document-level handler asks of the tapped element, and of the first control
///     above it, "is this a Handy link, or a short control that names it?" and diverts it. It does not wait for a scan, so a control
///     drawn a moment ago, or by a component the scan never saw, is still diverted.
///  Only CONTROLS are rewritten (links, buttons, anything with its own role, onclick or live tabindex, and a button-shaped pointer-cursor div). Prose that names the app (a user's comment, a model description) is never touched,
///  never reported, and a tap on it is never taken.
///  4. The promo modal ("Get the full app experience"): the outermost short overlay holding that headline.
///
/// WHAT IT DOES TO A MATCH: the control is relabelled with `sendLabel` and starts the page's own download, which
/// the native layer imports. If it cannot be relabelled it is hidden; if it has no words (an icon) it is hidden.
///
/// IT CAN STILL BE BEATEN, and says so. A second, looser TRIPWIRE (`audit` in the script) looks at what is still
/// visible after the rule has run: a short control or label that pairs "handy" with "bambu" or "app", a control
/// pointing at any non-web scheme, or a link that names Bambu and Handy. Anything it finds is a Handy affordance
/// the rule did not catch, and it is REPORTED, never repaired: it is deliberately loose, and hiding on a loose
/// match would hide a model called "Handy Hook". The report reaches the app as `PromoReport`, and `PromoHealth`
/// turns it into a sentence on the browser, a log line and a counter in Settings. No report at all is "the check
/// did not run", not "nothing found".
enum SitePromoSuppression {
    /// OUR WORDS on a diverted control. The user agreed this wording ("the text is also changed.." / "agreed").
    static let sendLabel = "Send to Make"
    static let sendStlLabel = "Send STL/CAD to Make"
    /// The 3MF entry in MakerWorld's download menu. It used to read `sendLabel`, which made it word-for-word identical to
    /// the diverted Bambu Handy row sitting beside it -- the "Send to Make / Send to Make" pair the user photographed.
    /// Naming the file kind tells the two menu rows apart on their own.
    static let send3mfLabel = "Send 3MF to Make"

    /// Names of the app, matched as WHOLE WORDS (see `words` in the script: lower-case, accents folded, every run of
    /// punctuation a single space, padded with a space each end). "Bambu-Handy", "bambu  HANDY" and "the Handy app"
    /// hit; "Handy Apple Pencil Holder", "Handy Appliance Stand" and "Bambu Apparel hanger" do NOT, because there is
    /// no word boundary after "app" in them. (The first cut squeezed the spaces out and matched substrings, and
    /// "handyapple" contains "handyapp": a stranger's model title became "Send to Make".) Joined spellings
    /// ("BambuHandy") are listed as their own whole word.
    static let phrases: [String] = ["bambu handy", "bambuhandy", "handy app", "handyapp", "bambu lab app", "bambulab app",
                                    "bambulabapp", "bambu app"]
    /// The modal's own headline, matched on squeezed text (spacing in a headline is the site's own).
    static let headlineSqueezed = "fullappexperience"

    /// A text node this short that names the app is a call to action (a menu row, a link, a button), not prose.
    static let maxCallToActionLength = 60
    /// A control whose whole text is longer than this is a card or a section, not a button; it is never relabelled.
    static let maxControlTextLength = 120

    /// THE RELABEL OF ORDINARY DOWNLOAD BUTTONS: squeezed button text -> our words. Cosmetic and allowed to rot:
    /// it never hides, disables or replaces a button and never touches a handler. The import happens in the native
    /// download delegate and does not depend on it.
    static let relabels: [(match: String, replacement: String)] = [
        ("download 3mf", send3mfLabel),
        ("download 3mf file", send3mfLabel),
        ("download 3mf files", send3mfLabel),
        ("download stl/cad files", sendStlLabel),
        ("download stl/cad file", sendStlLabel),
    ]

    /// The longest block of text a promo overlay can be.
    static let maxPromoTextLength = 500

    /// The name the injected script's test hook lives under.
    static let hook = "__ppPromo"
    /// The script message the page sends when a diverted tap found no download button to start.
    static let messageName = "ppDivert"
    /// The script message carrying the page's own report of what it handled and what the tripwire saw.
    static let reportMessageName = "ppPromoReport"
    /// The script message saying a download control was tapped and the tap was LET THROUGH. The app starts a
    /// watch on it, because only the app knows whether a download then began.
    static let tapMessageName = "ppSendTapped"
    /// JavaScript the native side runs to ask for the report. `null` back means the script is not running.
    static var reportJS: String { "window.\(hook) ? window.\(hook).report() : null" }

    private static func json(_ v: Any) -> String {
        (try? String(data: JSONSerialization.data(withJSONObject: v), encoding: .utf8)) ?? "[]"
    }

    static var script: String {
        let phrasesJS = json(phrases)
        let schemes = json(SiteNavigationPolicy.handySchemes)
        let stores = json(Array(SiteNavigationPolicy.appStoreHosts))
        let smart = json(SiteNavigationPolicy.smartLinkHosts)
        let pathPattern = json([SiteNavigationPolicy.handyPathPattern])
        let labels = json(relabels.map { [$0.match, $0.replacement] })
        return #"""
        (function () {
          if (window.\#(hook)) { return; }
          var PHRASES = \#(phrasesJS);
          var HEADLINE = \#(json([headlineSqueezed]))[0];
          var SCHEMES = \#(schemes);     // the same lists the native navigation rule uses
          var STORES = \#(stores);
          var SMART = \#(smart);
          var HANDY_PATH = new RegExp(\#(pathPattern)[0]);
          var RELABELS = \#(labels);
          var SEND = \#(json([sendLabel]))[0];
          var MAX = \#(maxPromoTextLength), CTA = \#(maxCallToActionLength), CTRL = \#(maxControlTextLength);
          var handled = 0;

          // ---- reading text -------------------------------------------------------------------------------------
          function norm(t) { return (t || '').toLowerCase().replace(/\s+/g, ' '); }
          // Letters and digits only, lower-cased, accents folded: "BAMBU-Hándy" -> "bambuhandy".
          function squeeze(t) {
            t = String(t || '');
            try { t = t.normalize('NFKD'); } catch (e) {}
            return t.toLowerCase().replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]/g, '');
          }
          function words(t) {
            t = String(t || '');
            try { t = t.normalize('NFKD'); } catch (e) {}
            return ' ' + t.toLowerCase().replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, ' ').trim() + ' ';
          }
          function isPromoText(t) {
            var w = words(t);
            for (var i = 0; i < PHRASES.length; i++) { if (w.indexOf(' ' + PHRASES[i] + ' ') >= 0) { return true; } }
            return squeeze(t).indexOf(HEADLINE) >= 0;
          }
          function textLen(el) { return norm(el.textContent).trim().length; }

          // ---- reading targets ----------------------------------------------------------------------------------
          function handyURL(raw) {
            raw = String(raw || '').trim();
            var m = /^([a-z][a-z0-9+.-]*):/i.exec(raw);
            if (!m) { return false; }                       // relative: the site's own page
            var s = m[1].toLowerCase();
            if (SCHEMES.indexOf(s) >= 0) { return true; }
            if (s !== 'http' && s !== 'https') { return false; }
            var u; try { u = new URL(raw); } catch (e) { return false; }
            var h = u.hostname.toLowerCase(), rest = (u.pathname + u.search).toLowerCase();
            var names = rest.indexOf('bambu') >= 0 || rest.indexOf('handy') >= 0;
            if (STORES.indexOf(h) >= 0) { return names; }
            for (var i = 0; i < SMART.length; i++) {
              if (h === SMART[i] || h.slice(-SMART[i].length - 1) === '.' + SMART[i]) { return names || h.indexOf('bambu') >= 0; }
            }
            if (h === 'bambulab.com' || h.slice(-12) === '.bambulab.com') { return HANDY_PATH.test(u.pathname.toLowerCase()); }
            return false;
          }
          var URL_ATTRS = ['href', 'data-href', 'data-url', 'data-link', 'data-deeplink', 'data-target-url', 'formaction'];
          var URL_SEL = URL_ATTRS.map(function (a) { return '[' + a + ']'; }).join(',') + ',[onclick]';
          function hasHandyURL(el) {
            if (!el.getAttribute) { return false; }
            for (var i = 0; i < URL_ATTRS.length; i++) { if (handyURL(el.getAttribute(URL_ATTRS[i]))) { return true; } }
            var oc = (el.getAttribute('onclick') || '').toLowerCase();
            if (oc) {
              for (var j = 0; j < SCHEMES.length; j++) { if (oc.indexOf(SCHEMES[j] + ':') >= 0) { return true; } }
              if (isPromoText(oc)) { return true; }
            }
            return false;
          }
          var ATTRS = ['aria-label', 'title', 'alt'];
          function labelledHandy(el) {
            if (!el.getAttribute) { return false; }
            for (var i = 0; i < ATTRS.length; i++) { if (isPromoText(el.getAttribute(ATTRS[i]))) { return true; } }
            return false;
          }
          // Is this element, as it stands, a control that opens Handy? Target first, then its own short words.
          function opensHandy(el) {
            return hasHandyURL(el) || labelledHandy(el) || (textLen(el) <= CTRL && isPromoText(el.textContent));
          }
          var INTERACTIVE = 'a,button,area,summary,[role=button],[role=link],[role=menuitem],[role=tab],[onclick],[tabindex]:not([tabindex="-1"])';
          function interactiveOf(el) { return el && el.closest ? el.closest(INTERACTIVE) : null; }
          // THE CONTROL BOUNDARY. Only controls are ever rewritten, never prose: a stranger's comment that names the
          // app is THEIR words, on a page we only display.
          //  TIER 1: a link, button, summary, or an element that says it is tappable itself (role=button/link/menuitem/
          //  tab, an onclick, a tabindex other than -1, which means "focus by script only").
          //  TIER 2, for a framework's role-less clickable div (MakerWorld's own "Open in Bambu Handy" menu row is
          //  exactly this: a pointer-cursor div holding span.primaryButton, no role, no tabindex, no onclick attribute;
          //  measured on the live page 2026-10-04). The cursor is INHERITED, so a pointer wrapper alone proves nothing:
          //  every comment inside one would be a "control". It counts only if the wrapper sets the cursor itself AND
          //  is shaped like a button: a "button"/"btn" class on it or between it and the text, or its whole text is a
          //  short call to action ("Open in Bambu Handy", "Get the Handy app"). A comment is neither.
          // Returns the lowest control at or above `el` whose text is short enough to be one, else null.
          var CTA_VERBS = ['open', 'get', 'download', 'install', 'use', 'try', 'continue', 'view', 'launch', 'scan'];
          function ctaText(t) {
            var w = words(t).trim().split(' ');
            return w.length <= 6 && CTA_VERBS.indexOf(w[0]) >= 0 && isPromoText(t);
          }
          function buttonish(e) { var c = e.className; return typeof c === 'string' && /button|btn/i.test(c); }
          function cursorOf(e) { try { return window.getComputedStyle(e).cursor; } catch (x) { return ''; } }
          function controlOf(el) {
            var shaped = false;
            for (var e = el; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
              if (textLen(e) > CTRL) { return null; }
              if (e.matches && e.matches(INTERACTIVE)) { return e; }
              if (buttonish(e)) { shaped = true; }
              if (cursorOf(e) === 'pointer' && !(e.parentElement && cursorOf(e.parentElement) === 'pointer')
                  && (shaped || ctaText(e.textContent))) { return e; }
            }
            return null;
          }

          // ---- changing the page --------------------------------------------------------------------------------
          function hide(el) {
            if (!el || el === document.body || el === document.documentElement) { return 0; }
            if (el.hasAttribute('data-pp-suppressed')) { return 0; }
            el.setAttribute('data-pp-suppressed', '1');
            el.style.setProperty('display', 'none', 'important');
            return 1;
          }
          function unlockScroll() {
            [document.documentElement, document.body].forEach(function (e) {
              if (e && e.style && e.style.overflow === 'hidden') { e.style.removeProperty('overflow'); }
            });
          }
          function textNodes(el) {
            var out = [], w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null), n = w.nextNode();
            while (n) { if (n.nodeValue && n.nodeValue.trim()) { out.push(n); } n = w.nextNode(); }
            return out;
          }
          // The outermost short overlay (fixed position, role=dialog or aria-modal) around a node: the promo modal.
          function isOverlay(el) {
            if (el.getAttribute('role') === 'dialog' || el.getAttribute('aria-modal') === 'true') { return true; }
            return window.getComputedStyle(el).position === 'fixed';
          }
          function container(node) {
            var el = node.nodeType === 1 ? node : node.parentElement, found = null;
            while (el && el !== document.body && el !== document.documentElement) {
              if (textLen(el) > MAX) { break; }
              if (isOverlay(el)) { found = el; }
              el = el.parentElement;
            }
            return found;
          }
          // HIDING A WHOLE OVERLAY IS THE BLUNTEST THING THIS SCRIPT DOES, so it needs the strongest evidence:
          // the promo's own headline, or an overlay that has NOTHING in it but the app pitch.
          //
          // It used to be enough that the overlay held ONE control opening Handy. MakerWorld's own download dialog
          // holds exactly that beside its real download buttons, so the rule could hide the dialog the customer
          // had just opened -- a tap that does nothing, with no sentence, which is the worst outcome this file
          // can produce. A Handy control inside a real dialog is dealt with on its own merits by `controlHandy`,
          // which leaves the dialog standing.
          function isPromoModal(c) {
            if (squeeze(c.textContent).indexOf(HEADLINE) >= 0) { return true; }
            var cs = c.querySelectorAll(INTERACTIVE + ',' + URL_SEL), handy = 0, other = 0;
            for (var i = 0; i < cs.length; i++) {
              if (!visible(cs[i])) { continue; }
              // A control nested inside another control is the same control; count the outermost only.
              if (cs[i].parentElement && cs[i].parentElement.closest(INTERACTIVE + ',' + URL_SEL)) { continue; }
              if (opensHandy(cs[i])) { handy++; } else if (textLen(cs[i]) > 0) { other++; }
            }
            // A close button ("X") has no text, so it does not count as something else to do.
            return handy > 0 && other === 0;
          }
          // For a text node outside any control: the topmost ancestor whose text is no longer than the node's own,
          // so the row goes and its siblings and menu stay.
          function row(node) {
            var own = norm(node.nodeValue).trim().length, el = node.parentElement;
            while (el && el.parentElement && el.parentElement !== document.body && el.parentElement !== document.documentElement
                   && textLen(el.parentElement) <= own + 1) { el = el.parentElement; }
            return el && el !== document.body && el !== document.documentElement ? el : null;
          }
          // The control becomes ours: our words, no address to follow, and a tap starts the page's own download.
          // RELABEL IF WE CAN, HIDE IF WE CANNOT, NEVER LEAVE THEIR WORDING.
          function controlHandy(el) {
            if (!el || el === document.body || el === document.documentElement) { return 0; }
            if (el.hasAttribute('data-pp-divert') || el.hasAttribute('data-pp-suppressed')) { return 0; }
            // A link with no words of its own, whose ADDRESS is not Handy, is not the Handy button: a model's
            // thumbnail link whose image alt happens to name the app stays exactly as it is.
            if (!textNodes(el).length && el.getAttribute('href') && !hasHandyURL(el)) { return 0; }
            el.setAttribute('data-pp-divert', '1');
            handled++;
            ATTRS.forEach(function (a) { if (el.hasAttribute(a) && isPromoText(el.getAttribute(a))) { el.setAttribute(a, SEND); } });
            URL_ATTRS.forEach(function (a) { if (handyURL(el.getAttribute(a))) { el.removeAttribute(a); } });
            el.removeAttribute('onclick');
            var texts = textNodes(el);
            if (!texts.length) { hide(el); return 1; }
            try {
              texts[0].nodeValue = SEND;
              for (var i = 1; i < texts.length; i++) { texts[i].nodeValue = ''; }
            } catch (e) {}
            if (norm(el.textContent).trim() !== norm(SEND)) { hide(el); }
            return 1;
          }
          // Descendants carrying their own Handy words in attributes only (an icon, a badge, a screen-reader label).
          function scrubAttributes(host) {
            var all = [host].concat(Array.prototype.slice.call(host.querySelectorAll('[aria-label],[title],[alt]')));
            all.forEach(function (el) {
              if (el.closest && el.closest('[data-pp-divert],[data-pp-suppressed]')) { return; }
              if (!labelledHandy(el)) { return; }
              // Only a control is acted on. A bare alt on an image that is not a control is left as it is.
              var ctl = controlOf(el);
              if (ctl) { controlHandy(ctl); }
            });
          }

          // ---- starting the page's own download -----------------------------------------------------------------
          // EVERY CANDIDATE MUST BE VISIBLE. MakerWorld keeps a HIDDEN DUPLICATE of the whole download split button
          // in the DOM at 0x0 (measured on the live page, 2026-10-04), and it comes FIRST in document order -- so
          // `querySelector` was clicking the invisible copy, which does nothing and reports nothing. A tap that
          // silently does nothing is the worst thing this file can produce.
          //
          // The candidate list is wider for the same reason: NONE of MakerWorld's download controls is an `a`, a
          // `button`, or carries `role`, `tabindex` or an `onclick` ATTRIBUTE -- the whole page has zero elements
          // matching `[onclick]`. Their buttons are bare `<span class="primaryButton">` with a React handler, so a
          // tag-and-role list matches nothing at all on that site. A `button`/`btn` class name does match.
          function clickTarget(el) { return el.closest('button, a, [role=button], [role=menuitem]') || el; }
          function pick(list, skip) {
            for (var i = 0; i < list.length; i++) {
              var el = list[i];
              if (!visible(el) || el.hasAttribute('data-pp-divert')) { continue; }
              if (skip && (el === skip || el.contains(skip) || skip.contains(el))) { continue; }
              return el;
            }
            return null;
          }
          // `skip`: the control the customer just tapped. Clicking it again would be a loop, and clicking nothing
          // while claiming success is how a dead button stays invisible.
          function send(skip) {
            try {
              var el = pick(document.querySelectorAll('[data-pp-send]'), skip);
              if (!el) { el = pick(document.querySelectorAll('a[download], a[href*=".3mf"], a[href*=".stl"]'), skip); }
              if (!el) {
                var cands = document.querySelectorAll('button, a, [role=button], [role=menuitem], [class*=utton], [class*=btn]');
                var named = [];
                for (var i = 0; i < cands.length; i++) {
                  if (/^download\b/.test(norm(cands[i].textContent).trim())) { named.push(cands[i]); }
                }
                el = pick(named, skip);
              }
              if (!el) { return false; }
              clickTarget(el).click();
              return true;
            } catch (e) { return false; }
          }
          function sendOrSay(skip) {
            if (send(skip)) { return; }
            try { window.webkit.messageHandlers.\#(messageName).postMessage('notfound'); } catch (e) {}
          }
          // THE STAND-IN IS ONLY WORTH SHOWING WHEN THERE IS NOTHING ELSE. A diverted Handy control is relabelled so
          // that a tap is not dead -- it clicks the page's OWN download button. When that button is on screen too,
          // the relabel has produced a second row that says and does exactly the same thing: MakerWorld's menu read
          // "Send to Make / Send to Make". Hide the stand-in and keep the real control.
          // Never the other way round: the real one is the only one that can download anything.
          function visible(el) { try { return !!el && el.getClientRects().length > 0; } catch (e) { return false; } }
          function realSend() {
            var els = document.querySelectorAll('[data-pp-send], a[download], a[href*=".3mf"], a[href*=".stl"]');
            for (var i = 0; i < els.length; i++) {
              if (els[i].hasAttribute('data-pp-divert') || els[i].hasAttribute('data-pp-suppressed')) { continue; }
              if (visible(els[i])) { return els[i]; }
            }
            return null;
          }
          function dedupe() {
            var real = realSend();
            if (!real) { return; }
            var subs = document.querySelectorAll('[data-pp-divert]');
            for (var i = 0; i < subs.length; i++) {
              var el = subs[i];
              if (el === real || el.contains(real) || real.contains(el)) { continue; }
              // Only an exact duplicate of our own wording. A control we hid, or one that kept other words, is left alone.
              if (norm(el.textContent).trim() !== norm(SEND)) { continue; }
              hide(el);
            }
          }
          // THE TAP RULE (3). In the capture phase on the document, so the site's own handler never runs. It asks of
          // the tapped element and each ancestor up to the first one too big to be a control.
          // THE CLIMB MUST STOP AT THE CONTROL THAT WAS TAPPED. It used to stop only at an `INTERACTIVE` match --
          // and on MakerWorld NOTHING matches `INTERACTIVE` (measured 2026-10-04: not the primary download button,
          // not the chevron, not the green wrapper; the whole page has zero `[onclick]` elements). So a tap on a
          // perfectly good download button climbed on up the tree, and any diverted Handy affordance above it
          // claimed the tap: `preventDefault` fired, the page's own handler never ran, and the only thing the
          // customer saw was a button that did nothing. That was reported.
          //
          // So a button-SHAPED element now ends the climb the same way a real control does, and the decision is
          // made there: it is Handy's, or it is the page's own and we keep our hands off it.
          function controlUnder(t) {
            var el = t && t.nodeType === 1 ? t : (t && t.parentElement);
            var shaped = false;
            while (el && el !== document.body && el !== document.documentElement) {
              if (el.hasAttribute('data-pp-divert')) { return el; }
              // One of OUR relabelled download buttons. It is the page's own control wearing our words, and a tap
              // on it must reach the page untouched.
              if (el.hasAttribute('data-pp-send')) { return null; }
              // The first real control up the tree is the thing that was tapped: decide there, and stop. (A layout
              // container holding BOTH a Handy button and a download button must not make the download Handy.)
              if (el.matches(INTERACTIVE)) { return opensHandy(el) ? el : null; }
              if (buttonish(el)) { shaped = true; }
              if (cursorOf(el) === 'pointer' && !(el.parentElement && cursorOf(el.parentElement) === 'pointer')
                  && (shaped || ctaText(el.textContent))) { return opensHandy(el) ? el : null; }
              if (textLen(el) > CTRL) { return null; }
              el = el.parentElement;
            }
            return null;
          }
          document.addEventListener('click', function (ev) {
            var el = controlUnder(ev.target);
            if (!el) { tapped(ev.target); return; }
            ev.preventDefault(); ev.stopImmediatePropagation();
            sendOrSay(el);
          }, true);
          // A TAP WE LET THROUGH IS STILL A TAP THAT CAN DO NOTHING. When one lands on a download control -- ours
          // or the page's own -- the app starts a short watch and says so if no download has begun by the time it
          // fires. The page is not instrumented for this: it reports the tap, and the APP, which is the only side
          // that knows whether a download started, decides whether there is anything to say.
          function tapped(t) {
            try {
              var el = t && t.nodeType === 1 ? t : (t && t.parentElement);
              if (!el) { return; }
              // ONE OF OURS, or a control of theirs that says it downloads. NOT merely any text beginning with
              // "download": tapping a heading that reads "Downloads 2.2k" would then start a watch that fires
              // "that button didn't send anything" about something that was never a button. A watch that cries
              // wolf is a watch nobody reads.
              var ctl = el.closest ? el.closest('[data-pp-send]') : null;
              if (!ctl) {
                var w = norm(el.textContent).trim();
                if (!/^(download|send)\b/.test(w) || w.length > CTA || !controlOf(el)) { return; }
              }
              window.webkit.messageHandlers.\#(tapMessageName).postMessage(norm(el.textContent).trim().slice(0, 60));
            } catch (e) {}
          }

          // ---- the rule -----------------------------------------------------------------------------------------
          function relabel(n) {
            var t = squeeze(n.nodeValue);
            for (var i = 0; i < RELABELS.length; i++) {
              if (t === squeeze(RELABELS[i][0])) {
                try { n.nodeValue = RELABELS[i][1]; if (n.parentElement) { n.parentElement.setAttribute('data-pp-send', '1'); } } catch (e) {}
                return;
              }
            }
          }
          function scan(root) {
            if (!root) { return 0; }
            if (root.nodeType === 3) { root = root.parentElement; }
            if (!root || root.nodeType !== 1) { return 0; }
            var hidden = 0;
            // 1. By target.
            var withURL = [root].concat(Array.prototype.slice.call(root.querySelectorAll(URL_SEL)));
            withURL.forEach(function (el) { if (hasHandyURL(el)) { controlHandy(el); } });
            // 2. By words, whole control: "Open in <b>Bambu</b> <b>Handy</b>" names the app across several elements.
            [root].concat(Array.prototype.slice.call(root.querySelectorAll(INTERACTIVE))).forEach(function (el) {
              if (!el.matches(INTERACTIVE) || el.closest('[data-pp-divert],[data-pp-suppressed]')) { return; }
              var tl = textLen(el);
              if (tl > 0 && tl <= CTRL && isPromoText(el.textContent)) { controlHandy(el); }
            });
            // 2 and 4. By words, one piece of text at a time.
            var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
            var n = walker.currentNode && walker.currentNode.nodeType === 3 ? walker.currentNode : walker.nextNode();
            while (n) {
              var v = n.nodeValue;
              if (v && v.length < 300 && n.parentElement && !n.parentElement.closest('[data-pp-divert],[data-pp-suppressed],script,style')) {
                if (isPromoText(v)) {
                  var len = norm(v).trim().length;
                  if (squeeze(v).indexOf(HEADLINE) >= 0 || len > CTA) {
                    // The modal headline, or prose: only a short overlay is ever hidden, never ordinary page text.
                    // ...and only when it is the promo: it holds the headline, or a control that opens the app. A
                    // comment dialog that merely quotes the name stays.
                    var c = container(n);
                    if (c && isPromoModal(c)) { hidden += hide(c); handled++; }
                  } else {
                    // ONLY A CONTROL. Short prose that names the app (a comment, a description) is left exactly as written.
                    var ctl = controlOf(n.parentElement);
                    if (ctl) { controlHandy(ctl); }
                  }
                } else { relabel(n); }
              }
              n = walker.nextNode();
            }
            scrubAttributes(root);
            if (hidden) { unlockScroll(); }
            return hidden;
          }

          // ---- the tripwire: what is still visible and still looks like Handy ----------------------------------
          var SAFE_SCHEMES = /^(https?|mailto|tel|sms|javascript|blob|data|about|file|ftp):/i;
          function looseText(t) {
            if (isPromoText(t)) { return true; }
            var w = words(t);
            return (/ handy /.test(w) && (/ bambu /.test(w) || / app /.test(w))) || / bambu (lab )?(phone |mobile )?app /.test(w);
          }
          function looseURL(raw) {
            raw = String(raw || '').trim();
            if (!raw || raw.charAt(0) === '#' || raw.charAt(0) === '/') { return false; }
            if (!SAFE_SCHEMES.test(raw) && /^[a-z][a-z0-9+.-]*:/i.test(raw)) { return true; }     // any app's own scheme
            var l = raw.toLowerCase();
            return l.indexOf('handy') >= 0 && l.indexOf('bambu') >= 0;
          }
          function audit() {
            var found = [], all = document.body ? document.body.getElementsByTagName('*') : [];
            var limit = Math.min(all.length, 20000);
            for (var i = 0; i < limit && found.length < 50; i++) {
              var el = all[i], tag = el.tagName;
              if (/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|HEAD|META|LINK)$/.test(tag)) { continue; }
              if (el.closest('[data-pp-divert],[data-pp-suppressed]')) { continue; }
              var hit = null;
              for (var k = 0; k < URL_ATTRS.length && !hit; k++) {
                var u = el.getAttribute(URL_ATTRS[k]);
                if (u && looseURL(u)) { hit = 'link ' + u.slice(0, 40); }
              }
              for (var j = 0; j < ATTRS.length && !hit; j++) {
                var a = el.getAttribute(ATTRS[j]);
                if (a && looseText(a)) { hit = 'label ' + a.slice(0, 60); }
              }
              if (!hit) {
                var kids = el.childNodes;
                for (var m = 0; m < kids.length && !hit; m++) {
                  if (kids[m].nodeType === 3) {
                    var tv = kids[m].nodeValue || '';
                    // Only controls, or a bare call to action, count: the tripwire must not cry wolf over someone's comment.
                    if (tv.length <= CTRL && looseText(tv) && (controlOf(el) || ctaText(tv))) { hit = 'text ' + norm(tv).trim().slice(0, 60); }
                  }
                }
              }
              if (hit && el.getClientRects().length > 0) { found.push('<' + tag.toLowerCase() + '> ' + hit); }
            }
            return found;
          }
          function report() {
            var f = audit();
            return { handled: handled, missed: f.length, samples: f.slice(0, 3) };
          }
          var lastSent = '';
          function post() {
            try {
              var r = report(), s = JSON.stringify(r);
              if (s === lastSent) { return; }
              lastSent = s;
              window.webkit.messageHandlers.\#(reportMessageName).postMessage(r);
            } catch (e) {}
          }

          // ---- when it runs -------------------------------------------------------------------------------------
          var queue = [], pending = false;
          function later(mutations) {
            for (var i = 0; i < mutations.length; i++) {
              var mu = mutations[i];
              if (mu.type === 'childList') { for (var j = 0; j < mu.addedNodes.length; j++) { queue.push(mu.addedNodes[j]); } }
              else { queue.push(mu.target); }
            }
            if (pending || !queue.length) { return; }
            pending = true;
            setTimeout(function () {
              pending = false;
              var nodes = queue; queue = [];
              nodes.forEach(function (n) { if (n.isConnected) { scan(n); } });
              dedupe();
              post();
            }, 100);
          }
          window.\#(hook) = { isPromoText: isPromoText, container: container, scan: scan, send: send, report: report,
                              audit: audit, dedupe: dedupe, realSend: realSend };
          new MutationObserver(later).observe(document.documentElement, {
            childList: true, subtree: true, characterData: true,
            attributes: true, attributeFilter: ['aria-label', 'title', 'alt', 'href', 'data-href', 'data-url', 'data-link', 'onclick']
          });
          document.addEventListener('DOMContentLoaded', function () { scan(document.body); dedupe(); post(); });
          window.addEventListener('load', function () { scan(document.body); dedupe(); post(); });
        })();
        """#
    }

    /// The user script to add to a web view's content controller. Main frame only: the modal is the page's own.
    static func userScript() -> WKUserScript {
        WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }
}

// MARK: - Saying when it failed

/// What the page's own script reports: how many Handy affordances it dealt with, and how many looking-like-Handy
/// things the tripwire still sees that the rule did not deal with.
struct PromoReport: Equatable {
    var handled: Int
    var missed: Int
    var samples: [String]

    /// `nil` for anything that is not a report: no script, a script that answered `null`, a malformed answer.
    static func parse(_ any: Any?) -> PromoReport? {
        guard let d = any as? [String: Any],
              let h = (d["handled"] as? NSNumber)?.intValue,
              let m = (d["missed"] as? NSNumber)?.intValue else { return nil }
        return PromoReport(handled: h, missed: m, samples: (d["samples"] as? [String]) ?? [])
    }
}

/// What the app may honestly say about the suppression on the page it is showing. THERE IS NO "CLEAN" CASE: the
/// strongest thing here is "reported, the tripwire saw nothing", which is not a claim about the page.
enum PromoHealth: Equatable {
    /// No page has reported yet.
    case notChecked
    /// The page loaded and the script did not answer. The suppression is NOT running on it.
    case scriptSilent
    case reported(handled: Int, missed: Int, sample: String?)

    /// A nil report from a page that has finished loading is the script not running.
    static func from(report: PromoReport?) -> PromoHealth {
        guard let r = report else { return .scriptSilent }
        return .reported(handled: r.handled, missed: r.missed, sample: r.samples.first)
    }

    var needsAttention: Bool {
        switch self {
        case .notChecked: return false
        case .scriptSilent: return true
        case .reported(_, let missed, _): return missed > 0
        }
    }

    /// The sentence for the browser, or nil when there is nothing to say. Never says the page is clean.
    var warning: String? {
        switch self {
        case .scriptSilent:
            return "PrinterPilot could not check this page for Bambu's phone app, so it may still show it. Tapping it will not leave PrinterPilot."
        case .reported(_, let missed, _) where missed > 0:
            return "This page may still mention Bambu's phone app. PrinterPilot tried to hide it and cannot be sure it got all of it."
        default:
            return nil
        }
    }
}

/// A running count, kept on the phone, of the times the suppression could not be sure. Shown in Settings so a rule
/// that has quietly stopped working is visible to someone who never opens the page it broke on.
final class PromoHealthStore {
    static let shared = PromoHealthStore()
    private let defaults: UserDefaults
    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    struct Snapshot: Equatable {
        var uncaughtSightings: Int
        var checksThatDidNotRun: Int
        var lastSample: String?
        var lastAt: Date?
    }

    private enum Key {
        static let sightings = "pp.promo.uncaughtSightings"
        static let silent = "pp.promo.checksNotRun"
        static let sample = "pp.promo.lastSample"
        static let at = "pp.promo.lastAt"
    }

    var snapshot: Snapshot {
        Snapshot(uncaughtSightings: defaults.integer(forKey: Key.sightings),
                 checksThatDidNotRun: defaults.integer(forKey: Key.silent),
                 lastSample: defaults.string(forKey: Key.sample),
                 lastAt: defaults.object(forKey: Key.at) as? Date)
    }

    func record(_ health: PromoHealth, now: Date = Date()) {
        switch health {
        case .scriptSilent:
            defaults.set(defaults.integer(forKey: Key.silent) + 1, forKey: Key.silent)
            defaults.set(now, forKey: Key.at)
        case .reported(_, let missed, let sample) where missed > 0:
            defaults.set(defaults.integer(forKey: Key.sightings) + 1, forKey: Key.sightings)
            if let sample { defaults.set(sample, forKey: Key.sample) }
            defaults.set(now, forKey: Key.at)
        default: break
        }
    }
}

/// What the customer is told when a diverted Bambu Handy tap finds nothing to download. Said, never silent.
enum SiteDivert {
    static func notFoundSentence(site: ModelSite) -> String {
        "That button opens Bambu's phone app, which PrinterPilot doesn't use. I couldn't find this model's download "
            + "button, so tap the Download button on the \(site.title) page and it will go to Make."
    }
}
