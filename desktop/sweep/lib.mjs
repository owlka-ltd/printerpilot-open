// The Mac UX sweep's driver: headless Chrome over the DevTools protocol, Node 22's built-in WebSocket, no npm packages.
//
// A sweep script is
//
//     import { sweep } from './lib.mjs'
//     await sweep(import.meta.url, async (s) => {
//       await s.click({ testid: 'nav-jobs' })
//       await s.waitFor({ text: 'Queue' })
//       await s.shot('jobs')
//       s.covers('mac.shell.places')            // AFTER the assertions that prove it
//     })
//
// run by tools/run_mac_sweep.sh, which starts the made-up workshop and the sweep bridge and passes their addresses in the
// environment (below). `sweep()` reseeds the workshop, opens a fresh Chrome on the real app, runs the body, and exits 1
// with a screenshot and the reason on any failure.
//
// Targets ("specs"), all of which wait for the element to be VISIBLE:
//   { testid: 'x' }          [data-testid="x"]
//   { label: 'Alerts' }      aria-label, exactly
//   { text: 'Pause' }        an element whose own visible text is exactly this (buttons, links and tabs preferred)
//   { css: '.rd-btn' }       any CSS selector
//   'Pause'                  short for { text: 'Pause' }
// Any spec may add `within: '<css>'` to search inside one element only, and `index: n` to pick the n-th match.
//
// Environment (set by tools/run_mac_sweep.sh):
//   PP_SWEEP_URL       the bridge, which also serves the page (http://127.0.0.1:18575)
//   PP_SWEEP_OUT       where shots/, covered/ and logs/ go
//   PP_WORKSHOP_OUT    the workshop's folder (commands.jsonl, hub_address)
//   PP_WORKSHOP_CTL    the workshop's control address (http://127.0.0.1:18541)
import { spawn, spawnSync } from 'node:child_process'
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { cpus, loadavg, tmpdir } from 'node:os'
import { basename, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { commandsIn } from './commandLog.mjs'

const CHROME = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const env = (k) => {
  const v = process.env[k]
  if (!v) throw new Error(`${k} is not set: run sweeps through tools/run_mac_sweep.sh`)
  return v
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

/**
 * How much longer than usual to wait for a screen, given how busy this Mac is right now. A `waitFor` timeout is a ceiling on
 * "the screen should have answered by now", not a measurement (the 100 ms tap limits are measured from the browser's own event
 * stamps and are NOT scaled), and the Mac that runs CI is shared: the other runners build, test and run simulators on it, so
 * the same screen can take several times longer to come up with the machine busy (a made-up hub on a loaded box answered the
 * history page's mesh after the 15 s the script gave it). 1 while the one-minute load average is under 60% of the cores, rising
 * to at most 4 as it passes them. Re-read on every wait, so a script that starts quiet and gets busy is covered too.
 */
/** "load 3.2 on 10 cores": printed with every verdict so a failure on a busy runner says so. */
const busy = () => `load ${loadavg()[0].toFixed(1)} on ${cpus().length} cores`

export function loadFactor() {
  const per = loadavg()[0] / Math.max(1, cpus().length)
  return Math.min(4, Math.max(1, 1 + (per - 0.6) * 3))
}

class Fail extends Error {}

/** The test's own DevTools connection closed: says nothing about the app. `sweep()` exits 75 for it if Chrome is still up. */
class Lost extends Error {}

/** The longest one question to the browser may go unanswered. Every one is short: the waits are loops of them. */
const CDP_ANSWER_MS = 120000

/**
 * True while an OrcaSlicer or Bambu Studio COMMAND-LINE run (a slice or an export, for any hub or agent) is going on this
 * Mac. The apps opened by hand on the desktop (no `--slice` / `--export-*` arguments) are not slicing and do not count:
 * an open Bambu Studio window held every sweep's slice turn for 20 minutes.
 */
const slicerRunning = () => {
  const r = spawnSync('pgrep', ['-lf', '^[^ ]*\\.app/Contents/MacOS/(OrcaSlicer|BambuStudio|Snapmaker)'], { encoding: 'utf8' })
  if (r.status !== 0) return false
  return r.stdout.split('\n').some((l) => / --(slice|export-3mf|export-settings|export-slicedata)\b/.test(l))
}

// ------------------------------------------------------------------------------------------------ the DevTools socket
// A QUESTION IS ALWAYS ANSWERED OR FAILS. A socket once closed in the middle of a script,
// with Chrome and the page both alive; nothing listened for that, so the script sat on a promise for 44 minutes. A closed
// socket now fails every open question with its code, and a page that stops answering (its thread stuck) fails after
// CDP_ANSWER_MS as a fault in the app.   Pinned by desktop/sweep/lib.test.mjs.
export class Cdp {
  constructor(ws, answerMs = CDP_ANSWER_MS) {
    this.answerMs = answerMs
    this.lost = null
    this.ws = ws
    this.id = 0
    this.waiting = new Map()
    this.handlers = []
    ws.addEventListener('message', (m) => {
      const msg = JSON.parse(m.data)
      if (msg.id && this.waiting.has(msg.id)) {
        const { ok, bad } = this.waiting.get(msg.id)
        this.waiting.delete(msg.id)
        msg.error ? bad(new Error(`${msg.error.message} ${msg.error.data ?? ''}`)) : ok(msg.result)
      } else if (msg.method) {
        for (const h of this.handlers) h(msg)
      }
    })
    const drop = (why) => {
      this.lost ??= why
      for (const { method, bad } of this.waiting.values()) bad(new Lost(`${this.lost}, waiting for ${method}`))
      this.waiting.clear()
    }
    ws.addEventListener('error', (e) => drop(`the DevTools connection failed (${e.message || e.error?.message || 'no reason given'})`))
    ws.addEventListener('close', (e) => drop(`the DevTools connection closed (code ${e.code}${e.reason ? `, ${e.reason}` : ''})`))
  }
  static async open(url, answerMs) {
    const ws = new WebSocket(url)
    await new Promise((ok, bad) => {
      ws.addEventListener('open', ok, { once: true })
      ws.addEventListener('error', () => bad(new Error(`DevTools socket ${url} did not open`)), { once: true })
    })
    return new Cdp(ws, answerMs)
  }
  send(method, params = {}) {
    if (this.lost) return Promise.reject(new Lost(`${this.lost}, before ${method}`))
    const id = ++this.id
    return new Promise((ok, bad) => {
      const late = setTimeout(() => {
        this.waiting.delete(id)
        bad(new Fail(`the page did not answer ${method} within ${this.answerMs / 1000} s: it is stuck`))
      }, this.answerMs)
      const once = (f) => (v) => {
        clearTimeout(late)
        f(v)
      }
      this.waiting.set(id, { method, ok: once(ok), bad: once(bad) })
      this.ws.send(JSON.stringify({ id, method, params }))
    })
  }
  on(h) {
    this.handlers.push(h)
  }
}

// In-page helpers, installed on every document. `__sw.find(spec)` returns the matching visible elements.
const PAGE_HELPERS = `
window.__sw = {
  visible(el) {
    const r = el.getBoundingClientRect()
    const cs = getComputedStyle(el)
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && Number(cs.opacity) !== 0
  },
  ownText(el) { return (el.innerText ?? el.textContent ?? '').replace(/\\s+/g, ' ').trim() },
  find(spec) {
    const root = spec.within ? document.querySelector(spec.within) : document
    if (!root) return []
    let els
    if (spec.testid) els = [...root.querySelectorAll('[data-testid="' + CSS.escape(spec.testid) + '"]')]
    else if (spec.label) els = [...root.querySelectorAll('[aria-label]')].filter((e) => e.getAttribute('aria-label') === spec.label)
    else if (spec.css) els = [...root.querySelectorAll(spec.css)]
    else if (spec.text != null) {
      const all = [...root.querySelectorAll('body *')].filter((e) => __sw.ownText(e) === spec.text)
      // The innermost match, then interactive elements first.
      const inner = all.filter((e) => !all.some((o) => o !== e && e.contains(o)))
      const clickable = (e) => e.closest('button,a,[role=button],[role=tab],[role=radio],label,summary,input,select')
      els = [...new Set(inner.map((e) => clickable(e) ?? e))]
      els.sort((a, b) => (b.matches('button,a,[role=button],[role=tab]') ? 1 : 0) - (a.matches('button,a,[role=button],[role=tab]') ? 1 : 0))
    } else els = []
    return els.filter((e) => __sw.visible(e))
  },
  pick(spec) { return __sw.find(spec)[spec.index ?? 0] ?? null },
  describe(spec) { return JSON.stringify(spec) },
  /** Could a press on this element (or anything above it) do something? A native control, an ARIA control role, or a
   *  React mouse/pointer handler. Used to re-aim a press only when it provably landed on something inert. */
  mayAct(t) {
    const HANDLERS = ['onClick', 'onMouseDown', 'onMouseUp', 'onPointerDown', 'onPointerUp', 'onDoubleClick', 'onClickCapture', 'onMouseDownCapture', 'onPointerDownCapture']
    for (let e = t; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
      if (e.matches?.('button, a[href], input, select, textarea, label, summary, [role=button], [role=tab], [role=link], [role=menuitem], [role=option], [role=checkbox], [role=switch], [role=slider], [contenteditable=""], [contenteditable=true]')) return true
      const k = Object.keys(e).find((x) => x.startsWith('__reactProps$'))
      if (k && HANDLERS.some((h) => typeof e[k]?.[h] === 'function')) return true
    }
    return false
  },
  /** A short name for an element, for a failure message: tag, data-testid, first classes. */
  name(e) {
    if (!e) return 'nothing'
    const t = e.closest ? e.closest('[data-testid]') : null
    return e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.split(' ').slice(0, 2).join('.') : '') +
      (t ? ' in [' + t.getAttribute('data-testid') + ']' : '') + (e.isConnected ? '' : ' (DETACHED)')
  },
  /** The last 40 changes to the page (a ring), so a press that missed can say what the page was doing around it. */
  mut: [],
  /** Watches the next press, release and click: was each one on the spec (or inside it) at the moment it arrived? */
  watchClick(spec) {
    const st = (window.__clk = { down: null, up: null, click: null })
    const inside = (e, t) => !!e && !!t && (e === t || e.contains(t))
    // The element AIMED AT, pinned now. A spec whose matches change when it is pressed (an unticked box, ticked by the press)
    // re-picks a DIFFERENT element afterwards, so a click that landed read as lost and was pressed again, ticking the next box
    // too (SweepMacControl, 14 Dec 2026). Re-picked only if the pinned one has left the page (React drew it again).
    const aimed = __sw.pick(spec)
    const target = () => (aimed && aimed.isConnected ? aimed : __sw.pick(spec))
    for (const [ev, k] of [['mousedown', 'down'], ['mouseup', 'up'], ['click', 'click']])
      window.addEventListener(ev, (e) => {
        if (st[k] === null) st[k] = inside(target(), e.target)
        // What the press hit and where the card was at that moment: the failure message prints it (a press that was not on the
        // card was never explained before).
        const el = target()
        const r = el ? el.getBoundingClientRect() : null
        // Could this press, release or click have DONE something where it landed? A native control, or anything React gave a
        // mouse handler (its props sit on the DOM node), from the target up. Only a miss that could not have acted is re-aimed.
        st[k + 'Acts'] = __sw.mayAct(e.target)
        st[k + 'Info'] = { at: Math.round(performance.now()), x: Math.round(e.clientX), y: Math.round(e.clientY), hit: __sw.name(e.target),
          pickDetached: el ? !el.isConnected : null, card: r ? [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)] : null,
          under: __sw.name(document.elementFromPoint(e.clientX, e.clientY)), scrollY: Math.round(window.scrollY),
          // The press landed inside the same labelled box as the element (its own card's padding), so it pressed nothing else.
          sameBox: !!el && !!e.target && !!e.target.closest && !!el.closest('[data-testid]') && e.target.closest('[data-testid]') === el.closest('[data-testid]') }
      }, { capture: true, once: true })
  },

  // The clock starts at the INPUT EVENT THE APP ANSWERED, stamped by the browser (event.timeStamp, the same clock as
  // performance.now()): the press for a change made on press, the release for one made on release (a React onClick). It
  // used to start at the press for everything, so a click handler's time included the gap between the harness sending
  // "pressed" and sending "released" -- two CDP round trips from Node, which on a loaded CI runner took ~600 ms
  // (27 Nov 2026: "ready-voron-bench card took 579.7 ms") while the app answered its click in a few ms. A person's own
  // press-to-release is not the app's latency. The browser's stamp still counts any delay in the PAGE reaching the event.
  armTap() {
    const t = (window.__tap = { t0: null, t1: null, down: null, up: null })
    const obs = new MutationObserver(() => {
      if (t.down === null || t.t1 !== null) return
      t.t1 = performance.now()
      t.t0 = t.up ?? t.down
      obs.disconnect()
    })
    obs.observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true })
    document.addEventListener('mousedown', (e) => { if (t.down === null) t.down = e.timeStamp }, { capture: true, once: true })
    document.addEventListener('mouseup', (e) => { if (t.down !== null && t.up === null && t.t1 === null) t.up = e.timeStamp }, { capture: true, once: true })
  },
}
// A ring of the page's last changes, always on, so a failed press can say what was changing around it.
document.addEventListener('DOMContentLoaded', () => {
  new MutationObserver((list) => {
    for (const m of list) {
      const n = m.target && m.target.nodeType === 1 ? __sw.name(m.target) : 'text'
      __sw.mut.push(Math.round(performance.now()) + ' ' + m.type + ' ' + n + (m.addedNodes.length || m.removedNodes.length ? ' +' + m.addedNodes.length + '/-' + m.removedNodes.length : ''))
    }
    if (__sw.mut.length > 40) __sw.mut.splice(0, __sw.mut.length - 40)
  }).observe(document.body, { subtree: true, childList: true, attributes: true })
})
`

const describe = (spec) => (typeof spec === 'string' ? `text "${spec}"` : JSON.stringify(spec))
const norm = (spec) => (typeof spec === 'string' ? { text: spec } : spec)

// ------------------------------------------------------------------------------------------------ one sweep script
export class Sweep {
  constructor(name, cdp, out) {
    this.name = name
    this.cdp = cdp
    this.out = out
    this.step = 0
    this.workshopOut = env('PP_WORKSHOP_OUT')
    this.ctl = env('PP_WORKSHOP_CTL')
    this.base = env('PP_SWEEP_URL')
    this.latencies = []
  }

  /** * Press and release at (x, y) as ONE burst: both commands are written to the browser before either answer is read. Sent one
   * after the other with an `await` between (two round trips from Node), the gap between the press and the release is as long
   * as this process takes to be scheduled again, which on a loaded runner was hundreds of milliseconds ("took 579.7
   * ms"). Any re-draw of the page in that gap replaces the button the press landed on, the browser then sends no click to it,
   * and the script waits out a timeout for a screen nobody asked for: a different test failed each run (SweepMacControl
   * "never saw unlock-one", SweepMacAsk "never saw shape-sketch-only", SweepMacJobs "never saw bed-open", ...). The browser
   * still handles them in order, one after the other, as it does for a person's click.
   */
  async pressRelease(x, y) {
    await Promise.all(['mousePressed', 'mouseReleased'].map((type) =>
      this.cdp.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 })))
  }

  async eval(expr) {
    const r = await this.cdp.send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })
    if (r.exceptionDetails) throw new Error(`page: ${r.exceptionDetails.exception?.description ?? r.exceptionDetails.text}`)
    return r.result.value
  }

  /** Wait until `spec` is visible (or, with `gone: true`, until it is not). Returns nothing; throws naming the spec. */
  async waitFor(spec, { timeout = 15000, gone = false } = {}) {
    const s = JSON.stringify(norm(spec))
    const until = Date.now() + timeout * loadFactor()
    while (Date.now() < until) {
      const n = await this.eval(`__sw.find(${s}).length`)
      if (gone ? n === 0 : n > (norm(spec).index ?? 0)) return
      await sleep(100)
    }
    throw new Fail(`${gone ? 'still saw' : 'never saw'} ${describe(spec)} within ${timeout} ms`)
  }

  /** Wait until the page's visible text contains `text` (a string or RegExp). */
  async waitForText(text, { timeout = 15000 } = {}) {
    const until = Date.now() + timeout * loadFactor()
    while (Date.now() < until) {
      const body = await this.eval('document.body.innerText')
      if (typeof text === 'string' ? body.includes(text) : text.test(body)) return
      await sleep(150)
    }
    throw new Fail(`the page never said ${text} within ${timeout} ms`)
  }

  /** Visible text of one element. */
  async text(spec) {
    await this.waitFor(spec)
    return this.eval(`__sw.ownText(__sw.pick(${JSON.stringify(norm(spec))}))`)
  }

  async count(spec) {
    return this.eval(`__sw.find(${JSON.stringify(norm(spec))}).length`)
  }

  /**
   * Where to press `spec`: its centre, scrolled into view, and only once the element really is what sits at that point.
   * A list that re-draws (a search answer arriving) can move the element between measuring and pressing, and the press
   * then lands on whatever moved under it; so it is measured again until the point hits the element and the element has
   * stayed put for 100 ms (up to 3 s).
   */
  async center(spec) {
    const s = JSON.stringify(norm(spec))
    const until = Date.now() + 3000
    for (;;) {
      await this.waitFor(spec)
      const at = await this.eval(`(() => { const e = __sw.pick(${s}); if (!e) return null; e.scrollIntoView({ block: 'center', inline: 'center' });
        const r = e.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2;
        const hit = document.elementFromPoint(x, y); return { x, y, ok: !!hit && (e === hit || e.contains(hit) || hit.contains(e)) } })()`)
      if (at && Date.now() > until) return { x: at.x, y: at.y }
      if (at?.ok) {
        // ...and has stopped moving: a sheet still filling in (a line loading above a button) moves it after it is measured.
        await sleep(100)
        const again = await this.eval(`(() => { const e = __sw.pick(${s}); if (!e) return null; const r = e.getBoundingClientRect();
          return { x: r.left + r.width / 2, y: r.top + r.height / 2 } })()`)
        if (again && Math.abs(again.x - at.x) < 1 && Math.abs(again.y - at.y) < 1) return { x: at.x, y: at.y }
        continue
      }
      await sleep(100)
    }
  }

  /** * `center`, then the pointer is moved there and the element is looked at AGAIN: content that arrives late (the saved presets
   * landing above a checkbox, a list finishing loading under a Done button) moves things after `center` has finished measuring,
   * and on a busy Mac that happens after the 100 ms it waits. Seen: the press landed on "Saved presets" instead of the
   * checkbox, and on the Objects panel instead of Done. If the element is not under the pointer when it arrives, measure again.
   */
  //  `strict` (used by `tapLatency`): never hand back a point the element is not under. Unstrict, after 6 misses it presses
  //  wherever it last measured, which is fine for a click whose effect the caller waits for, but a TIMED tap then measures
  //  whatever the screen did next: the Voron card "took 182 ms" with the press at y=549 and the card at 559-596 (press on
  //  it: false). Strict keeps re-aiming for up to 5 s and then fails saying where the element kept moving, which is a real
  //  finding (a card that will not hold still under a pointer), not a latency.
  async aimAt(spec, { strict = false } = {}) {
    const s = JSON.stringify(norm(spec))
    const until = Date.now() + 5000
    const seenAt = []
    for (let i = 0; ; i++) {
      const { x, y } = await this.center(spec)
      await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', clickCount: 0 })
      const ok = await this.eval(`(() => { const e = __sw.pick(${s}); if (!e) return false; const hit = document.elementFromPoint(${x}, ${y});
        return !!hit && (e === hit || e.contains(hit) || hit.contains(e)) })()`)
      if (ok) return { x, y }
      seenAt.push(`${Math.round(x)},${Math.round(y)}`)
      if (!strict && i >= 5) return { x, y }
      if (strict && Date.now() > until)
        throw new Fail(`${describe(spec)} never stayed under the pointer for 5 s (aimed at ${seenAt.slice(-8).join(' ')}): it kept moving or was covered`)
    }
  }

  /**
   * Wait for a greyed-out button to come back, as a person does. The browser sends NO mouse event for a press on a disabled
   * button, so a press made while the one before it was still sending vanished ("hit undefined"), and the script then read
   * the earlier press's "Done." (SweepMacControl's refused Light: the A1's speed took 2.6 s to answer). Never
   * fails here: a button that stays disabled is pressed anyway, and the caller's own wait says what is missing.
   */
  async waitEnabled(spec, timeout = 8000) {
    const s = JSON.stringify(norm(spec))
    const until = Date.now() + timeout * loadFactor()
    let waited = false
    while (await this.eval(`!!__sw.pick(${s})?.closest('button,input,select,textarea')?.disabled`)) {
      if (Date.now() > until) return console.log(`  ${describe(spec)} stayed greyed out for ${Math.round((timeout * loadFactor()) / 1000)} s; pressed anyway`)
      waited = true
      await sleep(50)
    }
    if (waited) console.log(`  ${describe(spec)} was greyed out; pressed once it came back`)
  }

  /**
   * A real mouse click (press and release at the element's centre), as a person makes it.
   *
   * A click is only delivered if the press and the release land on the SAME element. A screen that re-draws between the two
   * (Make's home putting "Your models" above the doors, a list re-keyed as its answer lands) replaces the button under the
   * pointer: the browser then sends the click to their common parent, the button's handler never runs, and the script waits
   * out a 30 s timeout for a screen that was never asked for (SweepMacAsk "never saw shape-sketch-only": the Make
   * home in the failure screenshot was fully loaded, the Sketch door untouched). So the click is WATCHED: if the press was on
   * the element and no click reached it, it is measured and pressed again (up to 3 presses); a press that was not on it is
   * re-aimed and pressed once more ONLY when the press, release and click all provably landed on something inert
   * (`mayAct` false); any other miss is never repeated (it may have acted). A press handler
   * (pointerdown) on an element that is re-drawn mid-click may therefore run twice; ordinary click handlers run once,
   * because the click they wait for never arrived. An element that is gone after the press counts as done. The console
   * says every repeat, and what the press and release hit, so the next failure names its cause.
   */
  async click(spec) {
    const s = JSON.stringify(norm(spec))
    let reaimed = false
    await this.waitEnabled(spec)
    for (let tries = 1; ; tries++) {
      // Still first: a screen filling in above the element moves it after it is measured (Files on the printer page, Go
      // back under the slice setup, Send in Chat). Never fails here; a press that still misses is re-aimed below.
      await this.waitStill(spec, { quietMs: 150, timeout: 3000, mustSettle: false })
      const { x, y } = await this.aimAt(spec)
      await this.eval(`__sw.watchClick(${s})`)
      await this.pressRelease(x, y)
      // The browser has already run the click when the release returns, so the answer is normally there on the first look:
      // the click adds one round trip and no wait (an earlier version slept 50 ms first, and a screen that shows its answer
      // for a moment, such as the Add printer failure box, was then missed by the next waitForText).
      let seen = await this.eval('window.__clk')
      for (let i = 0; i < 30 && seen?.click === null; i++) {
        await sleep(10)
        seen = await this.eval('window.__clk')
      }
      if (seen?.click === true) return
      // Not delivered to the element. If it is gone, the press did its work (a press handler that removed it): done.
      if ((await this.eval(`__sw.find(${s}).length`)) === 0) return
      if (tries >= 3) return // a disabled button, say: the caller's own wait says what is missing
      // A press that really was on the element and then lost its click is repeated. A press that was NOT on it is re-aimed ONCE,
      // and only when it provably did nothing: neither the press, the release nor the click landed on anything that acts on a
      // click (no control, no React mouse handler from the target up), so a repeat can never act twice. Otherwise it is left
      // alone and said, and the caller's own wait fails loudly as before.
      if (seen?.down !== true) {
        const inert = seen?.downActs === false && seen?.upActs !== true && seen?.clickActs !== true
        if (inert && !reaimed) {
          reaimed = true
          console.log(`  click on ${describe(spec)}: the press missed it (hit ${seen?.downInfo?.hit}, which does nothing on a click); re-aimed and pressed again`)
          continue
        }
        console.log(`  click on ${describe(spec)}: the press was not on it (hit ${seen?.downInfo?.hit}, acts: ${seen?.downActs}; release on it: ${seen?.up}, click: ${seen?.click}); not repeated`)
        return
      }
      console.log(`  click on ${describe(spec)} was lost after a press on it (release on it: ${seen?.up}, click: ${seen?.click}); pressing again`)
    }
  }

  /** Click, and measure the time from the press to the FIRST change on screen (under 100 ms). Aimed like `click` (`aimAt`:
   *  the element is looked at again under the pointer before pressing). With `center` alone a card re-laid-out after
   *  measuring took the press: something changed on screen, so the timing passed, but the press had opened nothing ("never
   *  saw printer-page", SweepMacPrinters, 24-). The clock still starts at the press. */
  //  The click is WATCHED too, as in `click`. A press on the element whose click never reached it (the screen re-drew between
  //  press and release, so the browser sent the click to a parent) opened nothing, and the "first change" is then whatever
  //  the screen did next, often its own 5 s read. That is the likeliest reading of the Voron card that "took 220 ms" and "912
  //  ms" (UX sweep, 4 and) when every other press of it took 2 to 6 ms; those runs did not record what the press hit, so it
  //  is not proven. A lost click is the harness, not the app being slow, so it is pressed again (up to 3 presses) and said
  //  so. A click that DID reach the element is measured and held to the limit whatever it took, and the limit's failure says
  //  what the press hit (`lastTap`).
  async tapLatency(spec) {
    const s = JSON.stringify(norm(spec))
    for (let tries = 1; ; tries++) {
      const { x, y } = await this.aimAt(spec, { strict: true })
      await this.eval(`(__sw.armTap(), __sw.watchClick(${s}))`)
      await this.pressRelease(x, y)
      const until = Date.now() + 3000
      let t = null
      while (Date.now() < until) {
        t = await this.eval('window.__tap')
        if (t.t0 !== null && t.t1 !== null) break
        await sleep(10)
      }
      const seen = await this.eval('window.__clk')
      this.lastTap = seen
      const lost = seen?.down === true && seen?.click !== true && (await this.eval(`__sw.find(${s}).length`)) > 0
      if (lost && tries < 3) {
        console.log(`  tap on ${describe(spec)}: the click was lost after a press on it (release on it: ${seen?.up}, click: ${seen?.click}); pressing again`)
        continue
      }
      // The element moved between aiming and pressing and the press landed on the padding of its OWN box (the Voron card moved
      // 28 px down within 3 ms of the aim; the press hit "div.rd-card in [ready-voron-bench]"). Nothing else was pressed, so it
      // is aimed again and pressed again rather than timing whatever the screen did next. A press that landed anywhere else is
      // never repeated (it may have acted) and is measured and held to the limit as before.
      const offOwnBox = seen?.down !== true && seen?.click !== true && seen?.downInfo?.sameBox === true && seen?.upInfo?.sameBox === true &&
        (await this.eval(`__sw.find(${s}).length`)) > 0
      if (offOwnBox && tries < 3) {
        console.log(`  tap on ${describe(spec)}: it moved under the press, which landed on its own box (${JSON.stringify(seen.downInfo)}); aiming again`)
        continue
      }
      if (t && t.t0 !== null && t.t1 !== null) {
        const ms = Math.round((t.t1 - t.t0) * 10) / 10
        this.latencies.push({ target: describe(spec), ms })
        return ms
      }
      this.latencies.push({ target: describe(spec), ms: null })
      throw new Fail(`clicking ${describe(spec)} changed nothing on screen within 3 s`)
    }
  }

  /** Click and require the screen to answer within `ms` (default 100). */
  async tapFast(spec, ms = 100) {
    const took = await this.tapLatency(spec)
    let hit = this.lastTap ? ` (press on it: ${this.lastTap.down}, release on it: ${this.lastTap.up}, click reached it: ${this.lastTap.click})` : ''
    if (took > ms && this.lastTap && this.lastTap.click !== true) {
      // Say what the press hit and what the page was doing, so the next failure names its cause.
      const mut = await this.eval('__sw.mut.slice(-14)').catch(() => [])
      hit += ` [press: ${JSON.stringify(this.lastTap.downInfo)}; release: ${JSON.stringify(this.lastTap.upInfo)}; page changes just before: ${JSON.stringify(mut)}]`
    }
    this.check(took <= ms, `clicking ${describe(spec)} took ${took} ms to change the screen (limit ${ms} ms)${hit}`)
    return took
  }

  /** Replace an input's text, as typed. */
  async type(spec, text) {
    await this.click(spec)
    await this.eval(`(() => { const e = document.activeElement; if (e && 'select' in e) e.select() })()`)
    await this.cdp.send('Input.insertText', { text })
  }

  /** One key: 'Enter', 'Escape', 'Tab', 'Backspace', 'ArrowDown', ... */
  async key(name) {
    const codes = { Enter: 13, Escape: 27, Tab: 9, Backspace: 8, ArrowDown: 40, ArrowUp: 38, ArrowLeft: 37, ArrowRight: 39, ' ': 32 }
    const base = { key: name, code: name === ' ' ? 'Space' : name, windowsVirtualKeyCode: codes[name] ?? 0 }
    await this.cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', ...base, ...(name === 'Enter' ? { text: '\r' } : {}) })
    await this.cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
  }

  /** Wait until no invoke is in flight (the screen has its answers). */
  async settle(timeout = 15000) {
    const until = Date.now() + timeout * loadFactor()
    let quiet = 0
    while (Date.now() < until) {
      quiet = (await this.eval('window.__sweep.inflight()')) === 0 ? quiet + 1 : 0
      if (quiet >= 3) return
      await sleep(100)
    }
  }

  /** `$PP_SWEEP_OUT/shots/mac-<script>-<NN>-<step>.png`, 1440x900 at 2x. */
  async shot(step) {
    this.step += 1
    const dir = join(this.out, 'shots')
    mkdirSync(dir, { recursive: true })
    const file = join(dir, `mac-${this.name}-${String(this.step).padStart(2, '0')}-${step}.png`)
    const { data } = await this.cdp.send('Page.captureScreenshot', { format: 'png' })
    writeFileSync(file, Buffer.from(data, 'base64'))
    return file
  }

  check(ok, why) {
    if (!ok) throw new Fail(why)
  }

  /** Record that the rows named were PROVED. Call it after the assertions that prove them. */
  covers(...ids) {
    const dir = join(this.out, 'covered')
    mkdirSync(dir, { recursive: true })
    for (const id of ids) writeFileSync(join(dir, id), `${this.name}\n`)
  }

  // ---------------------------------------------------------------------------------------------- the made-up workshop
  /** Reseed the workshop: every printer, file, queue and history back to the start. */
  async reset() {
    const r = await fetch(`${this.ctl}/__reset`, { method: 'POST' })
    this.check(r.ok, `workshop reset answered ${r.status}`)
    const until = Date.now() + 60000
    while (Date.now() < until) {
      const s = await fetch(`${this.ctl}/__ready`).then((x) => x.json()).catch(() => ({}))
      if (s.ready) return
      await sleep(250)
    }
    throw new Fail('the workshop did not come back ready after a reset')
  }

  /** Every command the fake printers received (commands.jsonl, without status requests: commandLog.mjs), optionally only
   * those after `since` (a count). */
  commands(since = 0) {
    const p = join(this.workshopOut, 'commands.jsonl')
    if (!existsSync(p)) return []
    return commandsIn(readFileSync(p, 'utf8')).slice(since)
  }

  /** A fake printer's live state (Moonraker `status` objects, or the Bambu snapshot). */
  async printerState(id) {
    const r = await fetch(`${this.ctl}/__state/${encodeURIComponent(id)}`)
    this.check(r.ok, `workshop has no printer ${id}`)
    return r.json()
  }

  /** Poll `fn` (sync or async) until it returns truthy; throws `why` after `timeout`. Returns fn's value. */
  async until(fn, why, timeout = 15000) {
    const end = Date.now() + timeout * loadFactor()
    while (Date.now() < end) {
      const v = await fn()
      if (v) return v
      await sleep(200)
    }
    // `why` may be a function, so a message can describe the screen AT THE TIMEOUT rather than when until() was called.
    throw new Fail(typeof why === 'function' ? await why() : why)
  }

  /** Links the app tried to open (the bridge records them instead of opening a browser). */
  openedLinks() {
    const p = join(this.out, 'bridge', 'bridge_opened.jsonl')
    return existsSync(p) ? readFileSync(p, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : []
  }

  /** Errors the page raised (uncaught exceptions, unhandled rejections) since it opened. */
  async pageErrors() {
    return this.eval('window.__sweep.errors.slice()')
  }

  /** * Run `fn` (which presses Slice and waits for the result) holding the Mini's ONE slice turn: slices are heavy (a
   * multi-colour Orca slice takes GBs; three at once kernel-panicked the Mini), and several sweeps (and
   * other agents' hubs) can run side by side. The turn is a lock directory shared by every sweep on this Mac, and on
   * top of it we wait until no Orca/Bambu Studio process is running at all, since other hubs do not take our lock.
   * A lock older than 20 minutes is a dead holder's and is taken over.
   */
  async sliceTurn(fn) {
    const lock = join(tmpdir(), 'pp-sweep-slice.lock')
    const end = Date.now() + 30 * 60000
    for (;;) {
      try {
        mkdirSync(lock)
        writeFileSync(join(lock, 'owner'), `${process.pid} ${this.name} ${new Date().toISOString()}\n`)
        break
      } catch {
        let age = 0
        try { age = Date.now() - statSync(lock).mtimeMs } catch { continue }
        if (age > 20 * 60000) { rmSync(lock, { recursive: true, force: true }); continue }
        if (Date.now() > end) throw new Fail('waited 30 minutes for the slice turn')
        await sleep(2000)
      }
    }
    try {
      await this.until(() => !slicerRunning(), 'another slicer kept running for 20 minutes', 20 * 60000)
      return await fn()
    } finally {
      rmSync(lock, { recursive: true, force: true })
    }
  }

  /** Reload the app (after a reset, say). */
  async reload() {
    await this.cdp.send('Page.navigate', { url: `${this.base}/sweep.html` })
    await this.waitFor({ css: '#root > *' }, { timeout: 20000 })
  }
}

/** Kill this script's Chrome and remove its throwaway profile. Chrome's helper processes can still be writing into the
 *  profile after the browser itself has gone (seen on a loaded Mac: ENOTEMPTY out of the retries, which crashed the script
 *  and lost its verdict). The profile is in the job's temp folder, so a removal that still fails is said and left there:
 *  it never decides whether the sweep passed. */
export async function dropChrome(chrome, profile, remove = rmSync) {
  const gone = chrome.exitCode === null && chrome.signalCode === null ? new Promise((r) => chrome.once('exit', r)) : null
  chrome.kill('SIGKILL')
  if (gone) await Promise.race([gone, sleep(5000)])
  await sleep(200)
  try {
    remove(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  } catch (e) {
    console.log(`  left the temporary Chrome profile behind: ${e.code ?? e.message}`)
  }
}

/** Run one sweep script. `url` is the script's `import.meta.url`; its file name is the script's name. */
export async function sweep(url, body) {
  const name = basename(fileURLToPath(url)).replace(/\.mjs$/, '')
  const out = env('PP_SWEEP_OUT')
  const base = env('PP_SWEEP_URL')
  const logs = join(out, 'logs')
  mkdirSync(logs, { recursive: true })
  const log = join(logs, `${name}.console.log`)
  writeFileSync(log, '')
  const profile = mkdtempSync(join(tmpdir(), 'pp-mac-sweep-chrome-'))
  const chrome = spawn(
    CHROME,
    [
      '--headless=new',
      '--remote-debugging-port=0',
      `--user-data-dir=${profile}`,
      '--window-size=1440,900',
      '--hide-scrollbars',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-background-networking',
      '--disable-extensions',
      '--disable-sync',
      '--disable-component-update',
      '--force-device-scale-factor=2',
      'about:blank',
    ],
    { stdio: 'ignore' },
  )
  const started = Date.now()
  let failed = null
  let again = false
  let s = null
  try {
    const portFile = join(profile, 'DevToolsActivePort')
    const until = Date.now() + 20000
    while (!existsSync(portFile) || !readFileSync(portFile, 'utf8').includes('\n')) {
      if (Date.now() > until) throw new Error('Chrome did not open its DevTools port')
      await sleep(100)
    }
    const port = readFileSync(portFile, 'utf8').split('\n')[0].trim()
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()
    const page = targets.find((t) => t.type === 'page')
    const cdp = await Cdp.open(page.webSocketDebuggerUrl)
    cdp.on((m) => {
      if (m.method === 'Runtime.consoleAPICalled')
        appendFileSync(log, `[${m.params.type}] ${m.params.args.map((a) => a.value ?? a.description ?? '').join(' ')}\n`)
      if (m.method === 'Runtime.exceptionThrown') appendFileSync(log, `[exception] ${m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text}\n`)
    })
    await cdp.send('Runtime.enable')
    await cdp.send('Page.enable')
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false })
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: PAGE_HELPERS })
    s = new Sweep(name, cdp, out)
    await s.reset()
    await s.reload()
    await body(s)
  } catch (e) {
    failed = e
    if (s) await s.shot('FAILED').catch(() => {})
    // Only the connection went, and Chrome is still running a moment later: run_mac_sweep.sh runs this script once more.
    if (e instanceof Lost) {
      await sleep(1000)
      again = chrome.exitCode === null && chrome.signalCode === null
    }
  } finally {
    await dropChrome(chrome, profile)
  }
  const secs = ((Date.now() - started) / 1000).toFixed(1)
  if (s?.latencies.length) {
    writeFileSync(join(logs, `${name}.latency.json`), JSON.stringify(s.latencies, null, 2))
    console.log(`  tap latency: ${s.latencies.map((l) => `${l.target} ${l.ms} ms`).join('; ')}`)
  }
  if (failed) {
    console.log(`FAIL ${name} (${secs} s, ${busy()}): ${failed instanceof Fail || failed instanceof Lost ? failed.message : failed.stack}`)
    process.exit(again ? 75 : 1)
  }
  console.log(`PASS ${name} (${secs} s, ${busy()})`)
}

// ------------------------------------------------------------------------------------------------ added for the shell
// and Settings sweeps (SweepMacShell, SweepMacSettings). Appended as methods on Sweep; nothing above is changed.
Object.assign(Sweep.prototype, {
  /** POST to one of the bridge's test-only controls (`/__sweep/connection`, `/__sweep/outside`, `/__sweep/delay`). */
  async bridgeControl(path, body = {}) {
    const r = await fetch(`${this.base}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    const a = await r.json()
    this.check(a.ok, `bridge ${path} refused: ${JSON.stringify(a.error)}`)
    return a.value
  },

  /** POST to one of the workshop's controls (`/__relay/mute`, ...). */
  async workshopControl(path, body = {}) {
    const r = await fetch(`${this.ctl}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    this.check(r.ok, `workshop ${path} answered ${r.status}`)
    return r.json()
  },

  /** Call the workshop hub's HTTP API directly, as the phone or the hub's own Mac would (a READ unless told otherwise). */
  async hub(method, path, body) {
    const addr = readFileSync(join(this.workshopOut, 'hub_address'), 'utf8').trim()
    const token = readFileSync(join(this.workshopOut, 'hub_token'), 'utf8').trim()
    const r = await fetch(`http://${addr}${path}`, {
      method,
      headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    })
    const text = await r.text()
    let json = null
    try {
      json = JSON.parse(text)
    } catch {}
    return { status: r.status, json, text }
  },

  /** Fire a Tauri event at the app's listeners (the harness's `__sweep.emit`); returns how many listened. */
  async emit(event, payload = null) {
    return this.eval(`window.__sweep.emit(${JSON.stringify(event)}, ${JSON.stringify(payload)})`)
  },

  /**
   * Record, from the very first paint of every document from now on (and on this one), whether the page EVER showed
   * each of `patterns` (strings). For moments too short to wait for: a spinner, "Connecting…". Read with `saw()`.
   */
  async watchTexts(patterns) {
    const src = `(() => {
      const pats = ${JSON.stringify(patterns)}
      window.__saw = window.__saw || {}
      const look = () => { const t = document.body ? document.body.innerText : ''; for (const p of pats) if (t.includes(p)) window.__saw[p] = true }
      const start = () => { look(); new MutationObserver(look).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true }) }
      if (document.documentElement) start(); else document.addEventListener('DOMContentLoaded', start)
    })()`
    await this.cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: src })
    await this.eval(src)
  },

  /** Did the page show `pattern` since `watchTexts` (forget it with `unsee`)? */
  async saw(pattern) {
    return this.eval(`!!(window.__saw && window.__saw[${JSON.stringify(pattern)}])`)
  },
  async unsee(pattern) {
    await this.eval(`window.__saw && delete window.__saw[${JSON.stringify(pattern)}]`)
  },

  /**
   * Cmd+V of `text`: a paste event carrying it, at the focused element (or the page when nothing is focused), which is
   * what the browser hands the page for a real Cmd+V. (Headless Chrome has no system clipboard to read from.)
   */
  async paste(text) {
    return this.eval(`(() => { const dt = new DataTransfer(); dt.setData('text/plain', ${JSON.stringify(text)});
      const t = document.activeElement && document.activeElement !== document.body ? document.activeElement : document.body;
      const e = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }); t.dispatchEvent(e); return e.defaultPrevented })()`)
  },

  /** The value of an input. */
  async value(spec) {
    await this.waitFor(spec)
    return this.eval(`__sw.pick(${JSON.stringify(norm(spec))}).value`)
  },

  /** Is the matching element disabled? */
  async disabled(spec) {
    await this.waitFor(spec)
    return this.eval(`!!__sw.pick(${JSON.stringify(norm(spec))}).disabled`)
  },

  /** Wait until the page's visible text does NOT contain `text`. */
  async waitForNoText(text, { timeout = 15000 } = {}) {
    await this.until(async () => !(await this.eval('document.body.innerText')).includes(text), `the page still says "${text}" after ${timeout} ms`, timeout)
  },

  /** The bounding box of an element: {left, top, right, bottom, width, height}. */
  async box(spec) {
    await this.waitFor(spec)
    return this.eval(`(() => { const r = __sw.pick(${JSON.stringify(norm(spec))}).getBoundingClientRect(); return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height } })()`)
  },
})

// ------------------------------------------------------------------------------------------------ added for the camera and
// alerts sweeps (SweepMacCameras, SweepMacAlerts). Appended; nothing above is changed.
Object.assign(Sweep.prototype, {
  /** Reseed the workshop WITH an opt-in scene (tools/workshop/scenarios.py), e.g. 'plate-empty:sv08-max', then reload the app. */
  async resetWith(scenario) {
    const r = await fetch(`${this.ctl}/__reset?scenario=${encodeURIComponent(scenario)}`, { method: 'POST' })
    this.check(r.ok, `workshop reset with ${scenario} answered ${r.status}: ${await r.text()}`)
    const until = Date.now() + 90000
    while (Date.now() < until) {
      const s = await fetch(`${this.ctl}/__ready`).then((x) => x.json()).catch(() => ({}))
      if (s.ready) return this.reload()
      await new Promise((ok) => setTimeout(ok, 250))
    }
    throw new Error(`the workshop did not come back ready after a reset with ${scenario}`)
  },

  /** Pixels of an <img> (decoded in the page through a canvas): { w, h, data: number[] RGBA } scaled to at most `max` px. */
  async imagePixels(css, index = 0, max = 160) {
    return this.eval(`(async () => {
      const img = [...document.querySelectorAll(${JSON.stringify(css)})][${index}]
      if (!img) return null
      if (!img.complete) await new Promise((r) => { img.onload = r; img.onerror = r })
      const k = Math.min(1, ${max} / Math.max(img.naturalWidth, img.naturalHeight))
      const w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k))
      const c = document.createElement('canvas'); c.width = w; c.height = h
      const g = c.getContext('2d'); g.drawImage(img, 0, 0, w, h)
      return { w, h, data: [...g.getImageData(0, 0, w, h).data] }
    })()`)
  },
})

// ------------------------------------------------------------------------------------------------ added for SweepMacChat.
// Appended as methods on Sweep; nothing above is changed.
Object.assign(Sweep.prototype, {
  /**
   * Click `spec` (a button that opens the system file chooser, as a person does) and answer the chooser with `paths`.
   * The chooser is intercepted, so no dialog appears; the files go to the very input the click opened.
   */
  async chooseFiles(spec, paths, input = null) {
    await this.cdp.send('Page.setInterceptFileChooserDialog', { enabled: true })
    const opened = new Promise((ok) => this.cdp.on((m) => m.method === 'Page.fileChooserOpened' && ok(m.params)))
    try {
      await this.click(spec)
      const got = await Promise.race([opened, sleep(3000).then(() => null)])
      if (got?.backendNodeId) {
        await this.cdp.send('DOM.setFileInputFiles', { files: paths, backendNodeId: got.backendNodeId })
        return
      }
      // Headless Chrome does not always report the chooser a script-clicked hidden input opens. The click above was the
      // person's; the system dialog's answer then goes to `input` (a CSS selector for the file input that button opens).
      this.check(input, `clicking ${describe(spec)} opened no file chooser`)
      const { root } = await this.cdp.send('DOM.getDocument', { depth: 0 })
      const { nodeId } = await this.cdp.send('DOM.querySelector', { nodeId: root.nodeId, selector: input })
      this.check(nodeId, `no file input ${input}`)
      await this.cdp.send('DOM.setFileInputFiles', { files: paths, nodeId })
    } finally {
      await this.cdp.send('Page.setInterceptFileChooserDialog', { enabled: false })
    }
  },
})

// ------------------------------------------------------------------------------------------------ added for the Printers
// sweep (SweepMacPrinters): a held mouse (a timeline drag that is looked at before letting go) and an HTML5 drag and drop
// made with the real mouse. Appended as methods on Sweep; nothing above is changed.
Object.assign(Sweep.prototype, {
  /** Press the mouse at `frac` (0..1) across `spec`'s width, at its middle height. Returns the point. */
  async pressAt(spec, frac = 0.5) {
    const b = await this.box(spec)
    const x = b.left + b.width * frac
    const y = b.top + b.height / 2
    await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none' })
    await this.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 })
    this._held = { x, y }
    return { x, y }
  },

  /** With the mouse held (`pressAt`), move it to `frac` across `spec`, in small steps as a hand does. */
  async moveHeldTo(spec, frac) {
    const b = await this.box(spec)
    const to = { x: b.left + b.width * frac, y: b.top + b.height / 2 }
    const from = this._held ?? to
    for (let i = 1; i <= 8; i++)
      await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: from.x + ((to.x - from.x) * i) / 8, y: from.y + ((to.y - from.y) * i) / 8, button: 'left', buttons: 1 })
    this._held = to
  },

  /** Let go of the held mouse. */
  async releaseHeld() {
    const p = this._held ?? { x: 0, y: 0 }
    await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: p.x, y: p.y, button: 'left', clickCount: 1 })
    this._held = null
  },

  /**
   * Drag `from` (a draggable element) onto `to` with the mouse: the press and first move start the page's own dragstart,
   * Chrome hands back what the page put on the drag, and that data is carried over and dropped on `to` with the page's own
   * dragenter / dragover / drop. Returns the drag's data items.
   */
  // Aimed like `click` (`aimAt`), and tried up to three times. 24-: the second drag, straight after the first drop had
  // swapped the tiles, pressed where the grip WAS and "never started a drag" (SweepMacPrinters). A try that starts no drag
  // goes back and lets go on the grip itself, which does nothing on a click, so nothing else on the card is pressed.
  async dragDrop(from, to) {
    let intercepted = null
    this.cdp.on((m) => {
      if (m.method === 'Input.dragIntercepted') intercepted = m.params.data
    })
    await this.cdp.send('Input.setInterceptDrags', { enabled: true })
    try {
      for (let attempt = 1; !intercepted; attempt++) {
        const a = await this.aimAt(from)
        await this.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: a.x, y: a.y, button: 'left', clickCount: 1 })
        for (let i = 1; i <= 5 && !intercepted; i++) {
          await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: a.x + i * 4, y: a.y + i * 4, button: 'left', buttons: 1 })
          await sleep(50)
        }
        const end = Date.now() + 3000
        while (!intercepted && Date.now() < end) await sleep(100)
        if (intercepted) break
        await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: a.x, y: a.y, button: 'left', buttons: 1 })
        await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: a.x, y: a.y, button: 'left', clickCount: 1 })
        if (attempt >= 3) throw new Fail(`dragging ${describe(from)} never started a drag (3 tries)`)
        await sleep(300)
      }
      const b = await this.center(to)
      for (const type of ['dragEnter', 'dragOver', 'drop'])
        await this.cdp.send('Input.dispatchDragEvent', { type, x: b.x, y: b.y, data: intercepted })
      await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: b.x, y: b.y, button: 'left', clickCount: 1 })
    } finally {
      await this.cdp.send('Input.setInterceptDrags', { enabled: false })
    }
    return intercepted.items
  },
})

// ------------------------------------------------------------------------------------------------ added for the printer
// page sweeps (SweepMacPrinterPage, SweepMacControl). Appended; nothing above is changed.
Object.assign(Sweep.prototype, {
  /**
   * `click`, for screens whose scroll box scrolls smoothly: the element is brought to the middle INSTANTLY and left two
   * frames to settle before the press, so the press lands where the element now is, not where it was mid-scroll.
   */
  async clickStill(spec) {
    const s = JSON.stringify(norm(spec))
    // Brought to the middle, left two frames, then the pointer is moved there and the element looked at again: content arriving
    // late moves it after it was measured (see `aimAt`), and the press lands on whatever moved under the pointer.
    let x = 0, y = 0
    for (let i = 0; i <= 5; i++) {
      await this.waitFor(spec)
      await this.eval(`(async () => { __sw.pick(${s}).scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))) })()`)
      ;({ x, y } = await this.eval(`(() => { const r = __sw.pick(${s}).getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 } })()`))
      await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', clickCount: 0 })
      const ok = await this.eval(`(() => { const e = __sw.pick(${s}); if (!e) return false; const hit = document.elementFromPoint(${x}, ${y});
        return !!hit && (e === hit || e.contains(hit) || hit.contains(e)) })()`)
      if (ok) break
    }
    // Then the same WATCHED press as `click` (still first, re-aimed once on a provable miss); the element is already in the
    // middle, so its scroll changes nothing.
    await this.click(spec)
  },

  /** `type`, pressing on the box with `clickStill` first. */
  async typeStill(spec, text) {
    await this.clickStill(spec)
    await this.eval(`(() => { const e = document.activeElement; if (e && 'select' in e) e.select() })()`)
    await this.cdp.send('Input.insertText', { text })
  },

  /** * Wait until the element has stopped MOVING: its place in the page (scroll offsets of its scroll boxes added back, so
   * scrolling does not count) unchanged for `quietMs` (stretched by the machine's load, as every wait here is). A page still filling in pushes rows down after they are drawn, and a
   * press measured before the last push lands where the row WAS (SweepMacViewer: the printer page's Control
   * section grows 66 -> 312 -> 403 px as its reads arrive, moving "Files on this printer" down 87 px; under load that came
   * between clickStill's look and its press, which hit the page background, so Files never opened). Fails if it never settles.
   */
  async waitStill(spec, { quietMs = 600, timeout = 15000, mustSettle = true } = {}) {
    const s = JSON.stringify(norm(spec))
    const where = () => this.eval(`(() => { const e = __sw.pick(${s}); if (!e) return null; const r = e.getBoundingClientRect();
      let y = r.top, x = r.left; for (let p = e.parentElement; p; p = p.parentElement) { y += p.scrollTop; x += p.scrollLeft }
      return Math.round(x) + ',' + Math.round(y) + ',' + Math.round(r.width) + 'x' + Math.round(r.height) })()`)
    await this.waitFor(spec)
    let last = await where(), since = Date.now()
    if (!mustSettle) {
      const end = Date.now() + timeout * loadFactor()
      while (Date.now() < end) {
        const now = await where()
        if (now !== last) { last = now; since = Date.now() }
        else if (now !== null && Date.now() - since >= quietMs * loadFactor()) return true
        await sleep(30)
      }
      return false
    }
    await this.until(async () => {
      const now = await where()
      if (now !== last) { last = now; since = Date.now() }
      return now !== null && Date.now() - since >= quietMs * loadFactor()
    }, `${s} never stopped moving`, timeout)
  },
})
