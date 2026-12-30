// The Mac app's shell, against the made-up workshop: the four places and Settings, the connection note and the bell's place, the
// outside-the-window notices (a dropped file, a printerpilot:// link), a pasted link, the dropped-file sheet, The user's speed and
// wording rules across the places, and the pairing screen (docs/ACTIONS.md, rows proved by SweepMacShell).
//
// How the pairing screen is reached honestly: the bridge's test-only `/__sweep/connection` re-points the folder the app
// reads the hub's token store through. `none` is a computer with no hub on it (the app asks for a code), `broken` is a hub
// whose token store cannot be read (Cannot reach your hub). A good code is made by the workshop hub itself
// (`POST /v1/relay/pairing-code`, what the phone's "Show a code for another phone" calls) and looked up on the workshop's
// stand-in relay on loopback (tools/workshop/fake_relay.py); the app then talks to the REAL workshop hub through that
// relay. "The hub drops this computer" is the stand-in relay dropping this computer's envelopes to the hub (`mute`),
// which is exactly what a hub that has removed a computer looks like from the app (connected, sent, never acknowledged).
// A dropped file and a printerpilot:// link go through the shell's own `on_drop` / `on_link` (`/__sweep/outside`).
//
// NOT claimed here, and why:
//   user.ui.no-uninvited-surfaces: the check runs (`uninvited` below lists every visible control and banner on the four
//   places that docs/actions/mac-controls.md does not name by test id, aria-label or words) but cannot pass honestly yet.
//   The inventory describes most controls by role ("Conversation tab", "Hub card button", "Message box"), not by a
//   selector or label the screen shows, so 29 real, intended controls (hub-labelled card buttons such as "Restart anyway"
//   and "Mark as dealt with", chat tabs, model tiles, the Jobs fan sliders, the message box) cannot be matched without
//   fuzzy guessing, which would prove nothing. Making it provable is docs work: give each inventory line the selector or
//   label it is found by. Not an app defect.
// Sampled rather than exhaustive, and saying so:
//   the "max 99" caps on the Needs-you number (the workshop has seven printers, so 100 cannot be reached honestly; the
//   cap is `Math.min(n, 99)` in App.tsx), and "a new tray click" clearing a banner (the tray menu is outside the page; a
//   drop and a link, which go through the same `tell_window`, are proved).
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { sweep } from './lib.mjs'

const PLACES = [
  { id: 'printers', label: 'Printers', screen: { testid: 'printers-home' } },
  { id: 'make', label: 'Make', screen: { css: 'main h1' } },
  { id: 'jobs', label: 'Jobs', screen: { css: 'main' } },
  { id: 'chat', label: 'Chat', screen: { testid: 'chat' } },
]
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const body = (s) => s.eval('document.body.innerText')
const lit = (s, id) => s.eval(`document.querySelector('[data-testid="nav-${id}"]').getAttribute('aria-current') === 'true'`)

// The user's complaints, checked on every screen this script visits.
const ENGINEER = /keyNotFound|KeyError|Traceback|HTTP \d{3}|\b(?:printer_hold|state_key|print_stats|webhooks)\b|\b(?:FIRMWARE_RESTART|SDCARD_PRINT_FILE|CANCEL_PRINT(?:_CONFIRMED)?|SET_[A-Z_]{3,}|M1[049]0|M10[49]|G28|G1 [XYZE])\b/
const ACTION_WORDS = [
  ['restart', /\brestart(?:ed|ing|s)?\b/i],
  ['clear', /\bclear(?:ed|ing|s)? (?:the |its |this )?(?:error|fault|alert)/i],
  ['load', /\bload(?:ed|ing)? (?:more |new |the |a )?(?:filament|reel)\b/i],
  ['prepare again', /\bprepare (?:it )?again\b/i],
  ['open owlka', /\bopen owlka\b/i],
]
async function plainWords(s, where) {
  const t = await body(s)
  const m = t.match(ENGINEER)
  s.check(!m, `${where} shows engineer words: "${m?.[0]}" in "${t.slice(Math.max(0, (m?.index ?? 0) - 60), (m?.index ?? 0) + 60)}"`)
}
// Every card, notice and sheet on screen that tells him to do something must carry the button for it.
async function noDeadEnd(s, where) {
  const boxes = await s.eval(`[...document.querySelectorAll('.rd-need, .rd-card, .notice, .rd-notice, .sheet, .rd-dialog, [role=alert]')]
    .filter((e) => __sw.visible(e))
    .map((e) => {
      const buttons = [...e.querySelectorAll('button, a, [role=button]')].filter((b) => __sw.visible(b)).map((b) => __sw.ownText(b) + ' ' + (b.getAttribute('aria-label') || ''))
      const clone = e.cloneNode(true); clone.querySelectorAll('button, a, [role=button]').forEach((b) => b.remove())
      return { text: (clone.innerText || clone.textContent || '').replace(/\\s+/g, ' ').trim(), buttons }
    })`)
  let checked = 0
  for (const b of boxes) {
    for (const [verb, re] of ACTION_WORDS) {
      if (!re.test(b.text)) continue
      checked += 1
      const key = verb.split(' ')[0]
      s.check(b.buttons.some((x) => x.toLowerCase().includes(key)), `${where}: "${b.text.slice(0, 160)}" names "${verb}" but its buttons are [${b.buttons.join(' | ')}]`)
    }
  }
  return checked
}

// user.ui.no-uninvited-surfaces: every visible control and banner on a place must be in the Mac control inventory
// (docs/actions/mac-controls.md), by its test id (ids of printers, files and rows written as <id>), its aria-label or its
// words. Returns the ones the inventory does not know.
const INVENTORY = readFileSync(new URL('../../docs/actions/mac-controls.md', import.meta.url), 'utf8')
const INV_LOWER = INVENTORY.toLowerCase()
async function uninvited(s, where, dynamicWords) {
  const items = await s.eval(`[...document.querySelectorAll('main button, main a, main input, main select, main textarea, main [role=button], main [role=switch], main [role=tab], main .notice, main .rd-notice, main [role=alert], main [role=status], .rd-top button')]
    .filter((e) => __sw.visible(e) && !e.closest('[aria-hidden=true]'))
    .map((e) => ({ tag: e.tagName.toLowerCase(), id: e.dataset.testid || '', aria: e.getAttribute('aria-label') || '', text: __sw.ownText(e).slice(0, 80),
      within: (e.parentElement && e.parentElement.closest('[data-testid]')) ? e.parentElement.closest('[data-testid]').dataset.testid : '' }))`)
  const ids = new Set(['sv08-max', 'snapmaker-u1', 'sv08-garage', 'voron-bench', 'ender-loft', 'prusa-shed', 'bambu-a1', 'trident-new'])
  const dyn = (v) => [...ids].reduce((x, i) => x.split(i).join('<id>'), v).replace(/\b[0-9a-f]{8,}\b|\b\d+\b/g, '<id>')
  const known = (v) => {
    if (!v) return false
    const l = v.toLowerCase()
    if (INV_LOWER.includes(l) || INV_LOWER.includes(dyn(l))) return true
    // A test id whose stem is listed with a placeholder: "printing-<id>" for printing-sv08-max.
    const stem = dyn(l).split('<id>')[0]
    return stem.length > 3 && stem !== l && INV_LOWER.includes(stem)
  }
  const out = []
  for (const it of items) {
    const words = it.text.replace(/[‹›…]/g, '').trim()
    if (dynamicWords.some((w) => words.includes(w)) && known(dyn(it.within))) continue
    if (known(it.id) || known(it.aria) || (words.length > 1 && known(words))) continue
    out.push(`${where}: <${it.tag}> ${it.id ? `[${it.id}] ` : ''}${it.aria ? `(${it.aria}) ` : ''}"${words}"${it.within ? ` in ${it.within}` : ''}`)
  }
  return out
}

await sweep(import.meta.url, async (s) => {
  // Keyboard events reach the page only while Chrome thinks it has focus; headless Chrome can drop that between steps.
  await s.cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true })
  // Start from the hub on this computer, whatever an earlier script left.
  await s.bridgeControl('/__sweep/connection', { mode: 'here', forget: true })
  await s.workshopControl('/__relay/mute', { on: false })
  await s.reload()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await s.settle()

  // ------------------------------------------------------------- the four places, Settings at the foot, the bell
  const navs = await s.eval(`[...document.querySelectorAll('nav.rd-side > button.rd-nav')].map((b) => b.dataset.testid)`)
  s.check(JSON.stringify(navs) === JSON.stringify(['nav-printers', 'nav-make', 'nav-jobs', 'nav-chat']), `the sidebar's places are ${navs}, not Printers, Make, Jobs, Chat`)
  const foot = await s.eval(`[...document.querySelectorAll('.rd-side-foot button.rd-nav')].map((b) => b.dataset.testid)`)
  s.check(JSON.stringify(foot) === '["nav-settings"]', `the sidebar's foot holds ${foot}, not Settings`)
  const sideText = await s.text({ css: 'nav.rd-side' })
  for (const p of PLACES) s.check(sideText.includes(p.label), `the sidebar does not say ${p.label}`)
  const note = await s.text({ css: '.rd-side-note' })
  s.check(note === 'Paired with the hub on this computer.', `the connection note reads "${note}"`)
  // On Printers there is no top bar: the bell sits in the list's own header row.
  s.check((await s.count({ testid: 'top-bar' })) === 0, 'Printers has a top bar; the bell should sit with the page header')
  s.check((await s.count({ css: '[data-testid="printers-home"] [data-testid="bell"]' })) === 1, 'the bell is not in the Printers header')
  await s.shot('printers')
  await plainWords(s, 'Printers')
  let deadEndChecks = await noDeadEnd(s, 'Printers')

  // Each place opens, lights up and answers the click within 100 ms, while three printers stream updates.
  const latencies = []
  const strangers = []
  for (const p of [...PLACES.slice(1), PLACES[0], { id: 'settings', label: 'Settings', screen: { testid: 'settings-look' } }]) {
    const ms = await s.tapFast({ testid: `nav-${p.id}` })
    latencies.push(`${p.label} ${ms} ms`)
    await s.waitFor(p.screen)
    s.check(await lit(s, p.id), `${p.label} is not lit after its click`)
    for (const other of ['printers', 'make', 'jobs', 'chat', 'settings'].filter((x) => x !== p.id))
      s.check(!(await lit(s, other)), `${other} is still lit on ${p.label}`)
    await s.settle()
    if (p.id === 'printers') {
      s.check((await s.count({ testid: 'top-bar' })) === 0, 'Printers grew a top bar')
    } else {
      // Every place except Printers carries the bell at the right of its top bar.
      const bar = await s.box({ testid: 'top-bar' })
      const bell = await s.box({ css: '[data-testid="top-bar"] [data-testid="bell"]' })
      s.check(bar.right - bell.right < 40 && bell.left > bar.left + bar.width / 2, `on ${p.label} the bell is not at the right of the top bar`)
    }
    if (p.id === 'make') s.check((await s.text({ css: 'main h1' })) === 'Make', 'Make did not open')
    if (p.id === 'jobs') await s.waitForText('Jobs')
    if (p.id === 'settings') s.check((await s.text({ css: 'main h1' })) === 'Settings', 'Settings did not open')
    await s.shot(`place-${p.id}`)
    if (p.id !== 'settings') strangers.push(...(await uninvited(s, p.label, ['SV08', 'Snapmaker', 'Voron', 'Ender', 'Prusa', 'Bambu', '.gcode', '.3mf', 'dragon', 'newt', 'Newt', 'Borealis'])))
    await plainWords(s, p.label)
    deadEndChecks += await noDeadEnd(s, p.label)
  }
  console.log(`  sidebar taps: ${latencies.join('; ')}`)
  if (strangers.length) console.log(`  NOT IN THE INVENTORY (${strangers.length}):\n    ${strangers.join('\n    ')}`)
  s.covers('user.mac.four-destinations', 'user.resp.tab-switch-100ms')

  // Changing place closes the bell, and drops one-off state (a printer page opened from the list).
  await s.click({ testid: 'nav-make' })
  await s.click({ css: '[data-testid="top-bar"] [data-testid="bell"]' })
  await s.waitFor({ testid: 'bell-popover' })
  await s.shot('bell-open-on-make')
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: 'bell-popover' }, { gone: true })
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.click({ css: '[data-testid="printing-sv08-max"] .rd-cardlink, [data-testid="lead-sv08-max"] .rd-cardlink' })
  await s.waitFor({ testid: 'printer-page' })
  await s.click({ testid: 'nav-chat' })
  await s.waitFor({ testid: 'chat' })
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  s.check((await s.count({ testid: 'printer-page' })) === 0, 'Printers came back on the printer page, not the list')

  // How many printers need him, on the Printers entry; it goes when none do.
  await s.settle()
  // The big left tile counts only when it is there because the printer needs him (data-needs-you). When nothing does, it holds
  // the first printer PRINTING, and that tile shows any notice on it, such as "notifications are not reaching your phone",
  // which the hub raises the first time a push fails (here: Stop on the garage SV08 below). That notice does not count on the
  // Printers entry, and counting it here failed this check whenever it landed before the count was read (UX sweep).
  const needIds = async () =>
    s.eval(`[...document.querySelectorAll('[data-testid^="need-"], [data-testid^="lead-"][data-needs-you="1"]')].filter((e) => e.querySelector('[data-testid="lead-title"], .rd-t, div[style*="font-weight: 700"]')).map((e) => e.dataset.testid.replace(/^(need|lead)-/, ''))`)
  let needing = await needIds()
  s.check(needing.length > 0, 'nothing in the workshop needs him (the paused SV08 and the shut-down Ender should)')
  const label = async () => s.eval(`document.querySelector('[data-testid="nav-printers"]').getAttribute('aria-label')`)
  await s.until(async () => (await label()) === `Printers, ${needing.length} need you`, `the Printers entry says "${await label()}", not ${needing.length} need you`)
  s.check((await s.text({ css: '[data-testid="nav-printers"] .rd-n' })) === String(needing.length), 'the number on Printers is wrong')
  await s.shot('needs-you-count')
  // The run-out pause says so, with the button for it (hub 9e9c3065: an empty sensor is a run-out).
  const garage = '[data-testid="need-sv08-garage"], [data-testid="lead-sv08-garage"]'
  const garageText = await s.text({ css: garage })
  s.check(garageText.includes('SV08 (garage) paused: filament ran out'), `the run-out card reads "${garageText.slice(0, 200)}"`)
  s.check(!garageText.includes("didn't say why"), 'the run-out card still says the printer did not say why')
  s.check((await s.count({ text: 'Load filament', within: garage })) === 1, 'the run-out card has no Load filament')
  console.log(`  needs you: ${needing.join(', ')}`)

  // He deals with each: the number counts down and goes at zero.
  for (let round = 0; round < 8 && needing.length > 0; round += 1) {
    const id = needing[0]
    const card = `[data-testid="need-${id}"], [data-testid="lead-${id}"]`
    const btn = await s.eval(`(() => { const c = document.querySelector(${JSON.stringify(card)}); if (!c) return null;
      const b = [...c.querySelectorAll('button')].filter((x) => __sw.visible(x)).map((x) => __sw.ownText(x));
      return ['Mark as dealt with', "It's fine", 'Dismiss', 'Dealt with', 'Stop'].find((t) => b.includes(t)) ?? null })()`)
    s.check(btn, `the card for ${id} has no way to deal with it (Mark as dealt with, It's fine, Dismiss, Stop)`)
    await s.click({ text: btn, within: card })
    // A print paused for run-out is not dismissed: he either loads filament or stops it. Stop asks first.
    if (btn === 'Stop') await s.click({ testid: 'confirm-yes' })
    await s.until(async () => !(await needIds()).includes(id), `${btn} on ${id} did not take its card away`)
    const left = await needIds()
    await s.until(async () => (await label()) === (left.length ? `Printers, ${left.length} need you` : 'Printers'), `the Printers entry did not count down to ${left.length}`)
    needing = left
  }
  s.check((await s.count({ css: '[data-testid="nav-printers"] .rd-n' })) === 0, 'the number on Printers is still there at zero')
  await s.shot('needs-you-zero')
  s.covers('mac.shell.places')

  // ------------------------------------------------------------- outside the window: a dropped file, a link
  const dir = mkdtempSync(join(tmpdir(), 'pp-sweep-drop-'))
  const stl = join(dir, 'Sweep_drop_cube.stl')
  writeFileSync(stl, 'solid cube\n' + [[0, 0, 0, 10, 0, 0, 0, 10, 0], [0, 0, 0, 0, 10, 0, 0, 0, 10], [0, 0, 0, 0, 0, 10, 10, 0, 0], [10, 0, 0, 0, 10, 0, 0, 0, 10]]
    .map((v) => `facet normal 0 0 0\n outer loop\n  vertex ${v[0]} ${v[1]} ${v[2]}\n  vertex ${v[3]} ${v[4]} ${v[5]}\n  vertex ${v[6]} ${v[7]} ${v[8]}\n endloop\nendfacet\n`).join('') + 'endsolid cube\n')
  const txt = join(dir, 'shopping-list.txt')
  writeFileSync(txt, 'filament\n')
  const wake = async () => s.check((await s.emit('outside-wake')) > 0, 'the app is not listening for outside-wake')

  // A file that is not a model: a red banner, which OK dismisses.
  await s.bridgeControl('/__sweep/outside', { drop: [txt] })
  await wake()
  await s.waitFor({ testid: 'outside-notice' })
  let notice = await s.text({ testid: 'outside-notice' })
  s.check(/shopping-list\.txt is not a model file/.test(notice), `the refusal reads "${notice}"`)
  s.check(await s.eval(`document.querySelector('[data-testid="outside-notice"]').classList.contains('bad')`), 'the refusal is not red')
  await s.shot('drop-refused')
  await s.click({ text: 'OK', within: '[data-testid="outside-notice"]' })
  await s.waitFor({ testid: 'outside-notice' }, { gone: true })

  // A new link clears the old banner before acting: the banner, then a printer link opens that printer with no banner.
  await s.bridgeControl('/__sweep/outside', { drop: [txt] })
  await wake()
  await s.waitFor({ testid: 'outside-notice' })
  await s.bridgeControl('/__sweep/outside', { link: 'printerpilot://printer?id=voron-bench' })
  await wake()
  await s.waitFor({ testid: 'printer-page' })
  s.check((await s.count({ testid: 'outside-notice' })) === 0, 'the old banner stayed when the printer link opened')
  await s.waitForText('Voron 2.4 (bench)')
  // ...and a pairing link says, in a green-or-red banner, that this computer pairs by code.
  await s.bridgeControl('/__sweep/outside', { link: 'printerpilot://pair?secret=x' })
  await wake()
  await s.waitFor({ testid: 'outside-notice' })
  notice = await s.text({ testid: 'outside-notice' })
  s.check(/doesn't pair by a link/.test(notice), `the pairing link's banner reads "${notice}"`)
  // A drop clears that banner before acting.
  const libBefore = (await s.hub('GET', '/v1/library')).text
  await s.bridgeControl('/__sweep/outside', { drop: [stl] })
  await wake()
  await s.until(async () => {
    await s.emit('outside-wake')
    return (await s.count({ testid: 'make-dropped' })) > 0
  }, 'the dropped STL never opened Make on its arrival sheet', 30000)
  s.check((await s.count({ testid: 'outside-notice' })) === 0 || !(await s.text({ testid: 'outside-notice' })).includes("doesn't pair"), 'the pairing banner stayed after the drop')
  s.check(await lit(s, 'make'), 'Make is not lit after the drop')
  const added = await s.text({ css: '[data-testid="make-dropped"] .notice.good' })
  s.check(added === 'Added to your Library.', `the arrival sheet's green line reads "${added}"`)
  s.check((await s.text({ css: '[data-testid="make-dropped"] h2' })) === 'Sweep drop cube', 'the arrival sheet is not on the dropped file')
  const libAfter = (await s.hub('GET', '/v1/library')).text
  s.check(!libBefore.includes('Sweep_drop_cube') && libAfter.includes('Sweep_drop_cube'), 'the dropped STL is not in the hub Library')
  await s.shot('dropped-sheet')
  // Leave it alone (or Done) closes the sheet onto Make itself.
  const leave = await s.eval(`[...document.querySelectorAll('[data-testid="make-dropped"] button')].map((b) => __sw.ownText(b)).find((t) => t === 'Leave it alone' || t === 'Done') ?? null`)
  s.check(leave, 'the arrival sheet has no Leave it alone or Done')
  await s.click({ text: leave, within: '[data-testid="make-dropped"]' })
  await s.waitFor({ testid: 'make-dropped' }, { gone: true })
  s.check(await lit(s, 'make'), 'closing the arrival sheet left Make')
  await s.shot('dropped-closed')
  s.covers('mac.dropped.sheet')

  // "Ask about this printer" opens Chat on a new conversation with the printer on its chip.
  await s.click({ testid: 'nav-printers' })
  await s.click({ css: '[data-testid="printing-snapmaker-u1"] .rd-cardlink, [data-testid="lead-snapmaker-u1"] .rd-cardlink' })
  await s.waitFor({ testid: 'printer-page' })
  await s.click({ text: 'Ask about this printer' })
  await s.waitFor({ testid: 'chat-subject' })
  s.check(await lit(s, 'chat'), 'Ask about this printer did not open Chat')
  s.check((await s.text({ testid: 'chat-subject' })).includes('Snapmaker U1'), `the chip reads "${await s.text({ testid: 'chat-subject' })}"`)
  await s.shot('ask-about-printer')
  s.covers('mac.shell.notice')

  // ------------------------------------------------------------- a pasted link
  await s.click({ testid: 'nav-make' })
  await s.settle()
  await s.eval('document.activeElement && document.activeElement.blur()')
  const url = 'https://www.printables.com/model/424242-sweep-dragon'
  s.check(await s.paste(url), 'a pasted link outside a text box was not taken')
  await s.waitFor({ testid: 'link-import' })
  s.check((await s.text({ testid: 'link-import-url' })) === url, 'the link sheet is not on the pasted address')
  await s.waitFor({ testid: 'link-import-add' })
  await s.shot('link-sheet')
  // A click on the sheet first, so the window has the keyboard (as it does when he has just pasted into it).
  await s.click({ css: '[data-testid="link-import"] h2' })
  await s.key('Escape')
  await s.waitFor({ testid: 'link-import' }, { gone: true })
  await s.paste(url)
  // Wait for the sheet's answer first: while it reads the link its one button moves when the answer arrives.
  await s.waitFor({ testid: 'link-import-add' })
  await s.click({ testid: 'link-import-close' })
  await s.waitFor({ testid: 'link-import' }, { gone: true })
  // Inside a text box a paste is the box's own.
  await s.click({ testid: 'nav-chat' })
  await s.click({ css: '[data-testid="chat"] textarea, [data-testid="chat"] input[type=text]' })
  s.check(!(await s.paste(url)), 'a paste into a text box was taken by the link sheet')
  await sleep(500)
  s.check((await s.count({ testid: 'link-import' })) === 0, 'pasting into a text box opened the link sheet')
  // A link that cannot be saved says why; a good one is added to the Library.
  await s.click({ testid: 'nav-make' })
  await s.eval('document.activeElement && document.activeElement.blur()')
  await s.paste('https://192.168.50.5/model/1')
  await s.waitFor({ testid: 'link-import-problem' })
  const why = await s.text({ testid: 'link-import-problem' })
  s.check(/isn't a web address PrinterPilot can save/.test(why), `the link problem reads "${why}"`)
  await s.shot('link-problem')
  await s.click({ testid: 'link-import-close' })
  await s.paste(url)
  await s.click({ testid: 'link-import-add' })
  await s.waitFor({ testid: 'link-import' }, { gone: true, timeout: 20000 })
  await s.until(async () => (await s.hub('GET', '/v1/library')).text.includes('424242'), 'the added link is not in the hub Library')
  await s.shot('link-added')
  s.covers('mac.link.import')

  // ------------------------------------------------------------- Back and Close while a slow load is still running
  const slow = async (cmd, ms) => s.bridgeControl('/__sweep/delay', { cmd, ms })
  const backTimes = []
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await slow('printer_detail', 8000)
  await s.click({ css: '[data-testid="printing-sv08-max"] .rd-cardlink, [data-testid="lead-sv08-max"] .rd-cardlink' })
  await s.waitFor({ testid: 'back-to-printers' })
  backTimes.push(`printer page Back ${await s.tapFast({ testid: 'back-to-printers' })} ms`)
  await s.waitFor({ testid: 'printers-home' })
  await slow('printer_detail', 0)
  await slow('pairing_search', 8000)
  await s.click({ testid: 'add-printer' })
  await s.waitForText('Looking on your network')
  backTimes.push(`Add a printer Close ${await s.tapFast({ text: 'Close' })} ms`)
  await s.waitFor({ testid: 'printers-home' })
  await slow('pairing_search', 0)
  await slow('link_review', 8000)
  await s.eval('document.activeElement && document.activeElement.blur()')
  await s.paste(url)
  await s.waitForText('Reading the link')
  backTimes.push(`link sheet Close ${await s.tapFast({ testid: 'link-import-close' })} ms`)
  await s.waitFor({ testid: 'link-import' }, { gone: true })
  await slow('link_review', 0)
  await s.shot('closed-while-loading')
  console.log(`  while loading: ${backTimes.join('; ')}`)
  s.covers('user.resp.back-while-loading')

  console.log(`  dead-end checks: ${deadEndChecks}`)
  s.check(deadEndChecks > 0, 'no screen visited named an action, so "no dead end" was not checked at all')
  s.covers('user.alert.plain-words', 'user.alert.no-dead-end')

  // ------------------------------------------------------------- the pairing screen
  // The phone shows a code (the workshop hub's own route, as the phone calls it); this computer has no hub of its own.
  const made = await s.hub('POST', '/v1/relay/pairing-code')
  s.check(made.status === 200 && /^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$/.test(made.json?.code ?? ''), `the hub made no code: ${made.text}`)
  const good = made.json.code
  await s.bridgeControl('/__sweep/connection', { mode: 'none', forget: true })
  await s.watchTexts(['Finding your hub', 'Connecting…'])
  await s.reload()
  await s.waitFor({ label: 'Pairing code' }, { timeout: 20000 })
  s.check(await s.saw('Finding your hub'), 'the spinner and "Finding your hub" never showed before the pairing screen')
  const pairing = await body(s)
  s.check(pairing.includes('Connect to your hub'), 'the pairing screen has no heading')
  s.check(/open PrinterPilot, go to Settings and choose .Show a code for another phone/.test(pairing), 'the phone steps are missing')
  s.check(/fifteen minutes/.test(pairing), 'the pairing screen does not say the code lasts fifteen minutes')
  // Letters and numbers only, upper-cased, capped at 12, shown in groups of four.
  await s.type({ label: 'Pairing code' }, 'ab-c d!e')
  s.check((await s.value({ label: 'Pairing code' })) === 'ABCD-E', `the box shows "${await s.value({ label: 'Pairing code' })}" for "ab-c d!e"`)
  s.check(await s.disabled({ text: 'Connect' }), 'Connect is enabled with 5 characters')
  await s.key('Enter')
  await sleep(600)
  s.check(!(await s.saw('Connecting…')) && (await s.count({ css: '[role=alert]' })) === 0, 'Enter with fewer than 12 characters did something')
  await s.type({ label: 'Pairing code' }, 'abcdefghjkmnpqrs')
  s.check((await s.value({ label: 'Pairing code' })) === 'ABCD-EFGH-JKMN', `the box shows "${await s.value({ label: 'Pairing code' })}" past 12 characters`)
  s.check(!(await s.disabled({ text: 'Connect' })), 'Connect is disabled with 12 characters')
  await s.shot('pairing-code-typed')
  s.covers('mac.pairing.code-entry')

  // A wrong code: Connecting, then the relay's sentence under the box; the code is kept and Connect works again.
  await s.click({ text: 'Connect' })
  await s.waitFor({ css: 'form [role=alert]' }, { timeout: 20000 })
  s.check(await s.saw('Connecting…'), 'Connect never read Connecting…')
  const refused = await s.text({ css: 'form [role=alert]' })
  s.check(refused === "That code isn't recognised. Check it, or ask for a new one.", `a wrong code says "${refused}"`)
  s.check((await s.value({ label: 'Pairing code' })) === 'ABCD-EFGH-JKMN', 'the typed code was not kept after a refusal')
  s.check(!(await s.disabled({ text: 'Connect' })), 'Connect does not work again after a refusal')
  await s.shot('pairing-refused')
  s.covers('mac.pairing.bad-code')

  // The good code, with Enter: Connecting, then Printers, through the relay to the workshop hub.
  await s.unsee('Connecting…')
  await s.type({ label: 'Pairing code' }, good.toLowerCase())
  await s.key('Enter')
  await s.waitFor({ testid: 'printers-home' }, { timeout: 40000 })
  s.check(await s.saw('Connecting…'), 'Enter never read Connecting…')
  await s.waitFor({ css: '[data-testid="printing-sv08-max"]' }, { timeout: 30000 })
  const relayNote = await s.text({ css: '.rd-side-note' })
  s.check(relayNote === 'Connected to your hub through PrinterPilot.', `through the relay the note reads "${relayNote}"`)
  await s.shot('paired-through-relay')
  s.covers('mac.pairing.connect')

  // The hub drops this computer: the code screen comes back by itself once the app has seen three silent answers.
  await s.workshopControl('/__relay/mute', { on: true })
  const t0 = Date.now()
  await s.waitFor({ label: 'Pairing code' }, { timeout: 60000 })
  const dropped = Math.round((Date.now() - t0) / 1000)
  const silentWhy = await body(s)
  s.check(/hasn't answered this computer several times in a row/.test(silentWhy), 'the code screen came back without saying why')
  await s.shot('hub-dropped-this-computer')
  console.log(`  hub went silent -> code screen in ${dropped} s`)
  await s.workshopControl('/__relay/mute', { on: false })
  s.covers('mac.shell.connection')

  // A hub whose settings cannot be read: Cannot reach your hub, with the reason, and Try again moves on when it answers.
  await s.bridgeControl('/__sweep/connection', { mode: 'broken', forget: true })
  await s.reload()
  await s.waitForText('Cannot reach your hub', { timeout: 20000 })
  const reason = await body(s)
  s.check(/token file could not be read/.test(reason), `the could-not-connect screen does not name its reason: ${reason.slice(0, 300)}`)
  await s.shot('cannot-reach')
  await s.click({ text: 'Try again' })
  await sleep(800)
  s.check((await body(s)).includes('Cannot reach your hub'), 'Try again moved on while the hub still could not be read')
  await s.bridgeControl('/__sweep/connection', { mode: 'here', forget: true })
  await s.click({ text: 'Try again' })
  await s.waitFor({ testid: 'printers-home' }, { timeout: 20000 })
  s.check((await s.text({ css: '.rd-side-note' })) === 'Paired with the hub on this computer.', 'Try again did not reconnect to the hub here')
  await s.shot('try-again-reconnected')
  s.covers('mac.pairing.unreachable')
})
