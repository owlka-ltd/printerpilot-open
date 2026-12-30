// The PRINTER PAGE on the Mac, against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by SweepMacPrinterPage).
// Every row is claimed with covers(...) only after the assertions that prove it.
//
// NOT claimed here (and why):
//   mac.printer.live-layers: its "Print tools open" needs a multi-tool Bambu (the H3C's PrintTools card); the workshop's
//     Bambu is a one-nozzle A1, so the card never shows. The viewer itself is proved under user.mac.live-camera-layers.
//   mac.printer.calibration: a calibration test is SLICED by the hub's real slicer, which on this 16 GB Mac may only run
//     through the heavy-slice launcher; the sweep starts no slice. Entry, panel and the
//     lock while printing are proved under mac.printer.more-panels.
import { existsSync, mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { sweep } from './lib.mjs'

const MAX = 'sv08-max'
const U1 = 'snapmaker-u1'
const VORON = 'voron-bench'
const ENDER = 'ender-loft'
const PRUSA = 'prusa-shed'
const A1 = 'bambu-a1'
const pause = (ms) => new Promise((r) => setTimeout(r, ms))

await sweep(import.meta.url, async (s) => {
  const notes = join(process.env.PP_SWEEP_OUT, 'notes')
  mkdirSync(notes, { recursive: true })
  const note = async (tag) => writeFileSync(join(notes, `page-${tag}.txt`), await s.eval('document.body.innerText'))
  const linkOf = (id) => ['printing', 'lead', 'need', 'ready'].map((k) => `[data-testid="${k}-${id}"] .rd-cardlink`).join(', ')
  const openPage = async (id, section = null) => {
    await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
    await s.waitFor({ css: linkOf(id) }, { timeout: 30000 })
    // Brought into view first and left to settle, so the click lands where the card now is (the list scrolls smoothly).
    await s.eval(`document.querySelector(${JSON.stringify(linkOf(id))}).scrollIntoView({ block: 'center', behavior: 'instant' })`)
    await pause(400)
    await s.clickStill({ css: linkOf(id) })
    await s.waitFor({ testid: 'printer-page' })
    await s.settle()
    if (section) await s.clickStill({ testid: `jump-${section}` })
  }
  const back = async () => {
    await s.clickStill({ testid: 'back-to-printers' })
    await s.waitFor({ testid: 'printers-home' })
  }
  const more = async (row) => {
    await s.clickStill({ testid: 'jump-more' })
    await s.clickStill({ testid: `more-${row}` })
  }
  const PANEL = '[data-testid="more-panel"]'
  const panelTitle = () => s.text({ css: `${PANEL} h2` })
  const closePanel = async () => {
    await s.clickStill({ testid: 'more-close' })
    await s.waitFor({ testid: 'more-panel' }, { gone: true })
  }
  const gcode = (since, id) => s.commands(since).filter((c) => c.printer === id && c.kind === 'gcode').map((c) => c.line)
  const mark = () => s.commands().length
  // Where a section's heading sits below the top of the page body (the jump bar stays put above it).
  const sectionTop = (sec) =>
    s.eval(`(() => { const b = document.querySelector('[data-testid="printer-page"] .rd-body'); const h = [...b.querySelectorAll('.rd-sect')].find((e) => e.textContent.trim() === ${JSON.stringify(sec)}); return Math.round(h.getBoundingClientRect().top - b.getBoundingClientRect().top) })()`)
  const current = () => s.eval(`[...document.querySelectorAll('[data-testid="printer-page"] [role=tab]')].filter((t) => t.getAttribute('aria-current') === 'true').map((t) => t.textContent)`)

  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await s.settle()

  // ============================================================================ THE LIST the pages open from
  await s.waitFor({ css: linkOf(MAX) })
  await s.waitFor({ css: `[data-testid="need-${ENDER}"], [data-testid="lead-${ENDER}"]` }) // needs-you
  await s.waitFor({ css: `[data-testid="printing-${U1}"], [data-testid="lead-${U1}"]` }) // running
  await s.waitFor({ testid: 'up-next' })
  s.check(/Next up|Up next/.test(await s.text({ testid: 'up-next' })), 'the Next up card has no heading')
  await s.shot('list')
  // Add opens Add a printer in place of the list; its Close returns.
  await s.clickStill({ testid: 'add-printer' })
  await s.waitFor({ testid: 'printers-home' }, { gone: true })
  await s.waitForText('Found on your network')
  await s.shot('add-a-printer')
  await note('add-a-printer')
  await s.clickStill('Close')
  await s.waitFor({ testid: 'printers-home' })

  // ============================================================================ the SV08 Max (printing)
  await openPage(MAX)
  // ---- the four sections, in order, a tab jumps to its section
  const tabs = await s.eval(`[...document.querySelectorAll('[data-testid="printer-page"] [role=tab]')].map((t) => t.textContent.trim())`)
  s.check(JSON.stringify(tabs) === JSON.stringify(['Now', 'Control', 'Filament', 'More']), `the tabs are ${tabs}`)
  const heads = await s.eval(`[...document.querySelectorAll('[data-testid="printer-page"] .rd-body .rd-sect')].map((e) => e.textContent.trim()).filter((t) => ['Now', 'Control', 'Filament', 'More'].includes(t))`)
  s.check(JSON.stringify(heads) === JSON.stringify(['Now', 'Control', 'Filament', 'More']), `the sections are in the order ${heads}`)
  await s.shot('max-page')
  await note('max')
  s.covers('user.page.four-sections')
  for (const sec of ['Filament', 'More', 'Control', 'Now']) {
    await s.clickStill({ testid: `jump-${sec.toLowerCase()}` })
    await s.until(async () => JSON.stringify(await current()) === JSON.stringify([sec]), `the ${sec} tab is not lit after a click`, 3000)
    if (sec === 'Filament') await s.until(async () => Math.abs((await sectionTop(sec)) - 64) <= 30 || (await s.eval(`(() => { const b = document.querySelector('[data-testid="printer-page"] .rd-body'); return b.scrollTop + b.clientHeight >= b.scrollHeight - 2 })()`)), `the Filament tab left Filament at ${await sectionTop(sec)} px`, 3000)
  }
  // ---- Now: the print's picture and render, the camera still, the facts, the timeline's ends, nothing needing him
  await s.waitFor({ testid: 'hero-render' })
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="section-now"] [data-testid="rd-camera"] img')`), 'the camera still never showed on Now', 20000)
  const nowText = await s.text({ testid: 'section-now' })
  for (const w of ['%', 'layer', 'left', 'finishes', 'Nothing needs you on this printer', 'Borealis'])
    s.check(nowText.includes(w), `Now does not show "${w}": ${nowText.slice(0, 400)}`)
  s.check(/^\d\d:\d\d.*\d\d:\d\d( \+1)?$/.test(await s.text({ testid: 'timeline-ends' })), 'the timeline does not show its start and end')
  await s.shot('max-now')
  // ---- the header pill and the abilities chip (in Printer settings), whose sheet closes
  s.check((await s.text({ css: '[data-testid="printer-page"] .rd-top [data-testid="rd-pill"]' })) === 'On track', 'the Max pill is not On track')
  await more('settings')
  await s.waitFor({ testid: 'tier-chip' }, { timeout: 15000 })
  const chip = await s.text({ testid: 'tier-chip' })
  s.check(chip.length > 0, 'the abilities chip says nothing')
  await s.clickStill({ testid: 'tier-chip' })
  await s.waitFor({ testid: 'abilities-sheet' })
  s.check((await s.text({ testid: 'abilities-sheet' })).length > 20, 'the abilities sheet is empty')
  await s.shot('abilities-sheet')
  await s.clickStill({ text: 'Done', within: '[data-testid="abilities-sheet"]' })
  await s.waitFor({ testid: 'abilities-sheet' }, { gone: true })
  await closePanel()
  // ---- Ask about this printer: Chat on a new conversation with the printer on its chip
  await s.clickStill('Ask about this printer')
  await s.waitFor({ testid: 'printer-page' }, { gone: true })
  await s.waitFor({ testid: 'chat-subject' }, { timeout: 15000 })
  s.check((await s.text({ testid: 'chat-subject' })).includes('SV08 Max'), 'the chat chip does not name the SV08 Max')
  await s.shot('ask-about-printer')
  await s.clickStill({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  // ---- Back returns to the list
  await openPage(MAX)
  await back()

  // ---- opening from a card's button lands on the named section: Controls opens the Max at Control
  await s.clickStill({ testid: `${MAX}-controls-button` })
  await s.waitFor({ testid: 'printer-page' })
  await s.until(async () => JSON.stringify(await current()) === JSON.stringify(['Control']), 'the Controls button did not land on Control', 4000)
  await s.shot('opened-at-control')
  await back()

  // ============================================================================ the live camera, live layers, the timeline
  await s.resetWith(`recording:${MAX}`)
  await openPage(MAX)
  // Live camera with zoom.
  await s.clickStill({ css: '[data-testid="section-now"] [data-testid="rd-camera"]' })
  await s.waitFor({ testid: 'camera-screen' }, { timeout: 15000 })
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="camera-screen"] img, [data-testid="camera-screen"] canvas')`), 'the live camera never drew', 20000)
  await s.shot('live-camera')
  await note('live-camera')
  await s.waitFor({ label: 'Zoom in' }, { timeout: 20000 })
  const zoom0 = await s.text({ testid: 'zoom-text' })
  await s.clickStill({ label: 'Zoom in' })
  await s.until(async () => (await s.text({ testid: 'zoom-text' })) !== zoom0, `Zoom in left the camera at ${zoom0}`, 3000)
  s.check(!(await s.disabled({ label: 'Zoom out' })), 'Zoom out is still disabled after zooming in')
  await s.shot('live-camera-zoomed')
  await s.clickStill({ testid: 'close-camera' })
  await s.waitFor({ testid: 'printer-page' })
  // The timeline: flags where the pause happened; Issues lists them; the first opens its picture; close returns.
  await s.until(async () => (await s.count({ testid: 'rd-timeline' })) > 0, 'the recorded print never gave the page a timeline', 30000)
  await s.waitFor({ testid: 'open-issues' }, { timeout: 20000 })
  await s.clickStill({ testid: 'open-issues' })
  await s.waitFor({ testid: 'issues-sheet' })
  s.check((await s.count({ testid: 'issue-row' })) > 0, 'the Issues list is empty')
  await s.shot('issues')
  await s.clickStill({ testid: 'close-issues' })
  await s.waitFor({ testid: 'issues-sheet' }, { gone: true })
  await s.clickStill({ testid: 'open-issues' })
  await s.clickStill({ testid: 'issue-row' })
  await s.waitFor({ testid: 'camera-screen' }, { timeout: 15000 })
  await s.shot('issue-moment')
  await s.clickStill({ testid: 'close-camera' })
  await s.waitFor({ testid: 'printer-page' })
  if (await s.count({ testid: 'timeline-flag' })) {
    await s.clickStill({ testid: 'timeline-flag' })
    await s.waitFor({ testid: 'camera-screen' }, { timeout: 15000 })
    await s.clickStill({ testid: 'close-camera' })
    await s.waitFor({ testid: 'printer-page' })
  }
  // Dragging the timeline rewinds the camera box and says its time and layer.
  // The range input lies invisibly over the drawn track (opacity 0), so its box is read directly.
  const tl = await s.eval(`(() => { const e = document.querySelector('[data-testid="rd-timeline"] input[type=range]'); e.scrollIntoView({ block: 'center', behavior: 'instant' }); const r = e.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, width: r.width, height: r.height } })()`)
  const y = tl.top + tl.height / 2
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: tl.right - 4, y })
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: tl.right - 4, y, button: 'left', clickCount: 1 })
  for (let i = 1; i <= 8; i++) await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: tl.right - 4 - i * (tl.width / 16), y, button: 'left', buttons: 1 })
  await s.until(async () => /\d\d:\d\d/.test(await s.text({ testid: 'timeline-ends' })) && (await s.text({ testid: 'timeline-ends' })).includes('Layer'), 'dragging the timeline did not say a time and layer', 5000)
  await s.shot('timeline-dragged')
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: tl.right - 4 - tl.width / 2, y, button: 'left', clickCount: 1 })
  s.covers('mac.printer.timeline')
  // Live layers: the kept G-code, in filament colour, following the printer.
  await s.waitFor({ testid: 'live-layers-row' }, { timeout: 20000 })
  // Until the hub has its copy the row says "Getting the layers from the printer…" with a spinner (the hub copies one file
  // per 20 s pass, and after a reset it has a dozen queued), then Open.
  s.check((await s.count({ testid: 'open-layers' })) > 0 || (await s.count({ testid: 'live-layers-coming' })) > 0, 'Live layers shows neither Open nor its spinner')
  await s.until(async () => (await s.count({ testid: 'open-layers' })) > 0, 'Live layers never offered Open (the hub never kept the G-code)', 300000)
  await s.clickStill({ testid: 'open-layers' })
  const VIEW = '[role="dialog"][aria-label="3D view"]'
  await s.waitFor({ css: VIEW }, { timeout: 30000 })
  await s.waitFor({ css: `${VIEW} canvas` }, { timeout: 30000 })
  await pause(2500)
  await s.shot('live-layers')
  await note('live-layers')
  await s.clickStill({ testid: 'viewer-close' })
  await s.waitFor({ css: VIEW }, { gone: true })
  s.covers('user.mac.live-camera-layers')
  await back()

  // ============================================================================ Now when idle, and when he is needed
  await openPage(VORON)
  await s.waitFor({ testid: 'nothing-printing' })
  await s.waitFor({ testid: 'nothing-needs-you' })
  await s.shot('voron-now')
  await back()
  await openPage(ENDER)
  await s.waitFor({ testid: 'now-card' })
  s.check(/heat|shut/i.test(await s.text({ testid: 'now-card' })), 'the Ender alert card does not name the fault')
  s.check((await s.text({ css: '[data-testid="printer-page"] .rd-top [data-testid="rd-pill"]' })) !== 'On track', 'the Ender pill says On track')
  await s.shot('ender-now')
  await back()
  s.covers('mac.printer.now')

  // ============================================================================ a page whose read fails: a sentence and Try again
  await s.workshopControl('/__hub/down')
  await openPage(VORON)
  await s.waitFor({ text: 'Try again', within: '[data-testid="printer-page"] .rd-body' }, { timeout: 20000 })
  await s.shot('page-read-failed')
  await s.workshopControl('/__hub/up')
  // The page re-reads on its own once the hub is back, so "Try again" can vanish between being found and being pressed (CI:
  // "Cannot read properties of null (reading 'getBoundingClientRect')"). Vanishing is the page recovering: the next line
  // still requires it to be gone, and the read to have worked.
  try {
    await s.clickStill({ text: 'Try again', within: '[data-testid="printer-page"] .rd-body' })
  } catch (e) {
    if (!/of null \(reading '(scrollIntoView|getBoundingClientRect)'\)/.test(String(e?.message))) throw e
  }
  await s.waitFor({ text: 'Try again', within: '[data-testid="printer-page"] .rd-body' }, { gone: true, timeout: 20000 })
  await back()
  s.covers('mac.printer.sections')

  // ============================================================================ More: every panel opens and closes
  await openPage(VORON)
  for (const [row, title, body] of [
    ['files', 'Files on this printer', 'printer-files'],
    ['mesh', 'Bed mesh', 'bed-mesh'],
    ['calibration', 'Calibration', 'calibration'],
    ['macros', 'Macros', 'macros'],
    ['console', 'Console', null],
    ['charts', 'Charts', null],
    ['settings', 'Printer settings', 'printer-manage'],
  ]) {
    await more(row)
    await s.waitFor({ testid: 'more-panel' })
    s.check((await panelTitle()) === title, `More > ${row} opened "${await panelTitle()}"`)
    if (body) await s.waitFor({ testid: body }, { timeout: 15000 })
    await pause(800)
    s.check((await s.text({ css: `${PANEL} .detail` })).trim().length > 0, `More > ${title} opened an empty panel`)
    await s.shot(`voron-more-${row}`)
    await note(`voron-more-${row}`)
    await closePanel()
  }
  await more('config')
  await s.waitFor({ testid: 'source-macros' }, { timeout: 20000 })
  await s.clickStill({ text: '‹ Voron 2.4 (bench)' })
  await s.waitFor({ testid: 'more-section' })
  // A macro runs only after its question; endstops are read and shown.
  await more('macros')
  await s.waitFor({ testid: 'macros' })
  await note('voron-macros')
  const ASK = `${PANEL} .sheet-back[role="dialog"]`
  // A quiet macro (HELLO_WORLD, on the hub's QUIET_COMMANDS) runs at once; any other asks first: LOG_Z here.
  await s.waitFor({ text: 'LOG_Z', within: '[data-testid="macros"]' }, { timeout: 20000 })
  const mq = mark()
  await s.clickStill({ text: 'HELLO_WORLD', within: '[data-testid="macros"]' })
  await s.until(() => gcode(mq, VORON).includes('HELLO_WORLD'), 'the quiet HELLO_WORLD did not run')
  s.check((await s.count({ css: ASK })) === 0, 'a quiet macro asked first')
  await s.waitForText('HELLO_WORLD finished on the printer.') // the hub's answer is in; the buttons are free again
  await s.clickStill({ text: 'LOG_Z', within: '[data-testid="macros"]' })
  await s.waitFor({ css: ASK })
  s.check((await s.text({ css: `${ASK} .pp-title` })) === 'Run LOG_Z?', 'the macro question does not name it')
  await s.shot('macro-question')
  await s.clickStill({ text: 'Not now', within: ASK })
  await s.waitFor({ css: ASK }, { gone: true })
  await pause(1000)
  s.check(!gcode(mq, VORON).includes('LOG_Z'), 'Not now still ran LOG_Z')
  await s.clickStill({ text: 'LOG_Z', within: '[data-testid="macros"]' })
  await s.clickStill({ text: 'Run it', within: ASK })
  await s.until(() => gcode(mq, VORON).includes('LOG_Z'), 'LOG_Z never ran after Run it')
  await pause(800)
  s.check(gcode(mq, VORON).filter((l) => l === 'LOG_Z').length === 1, 'LOG_Z ran more than once')
  await closePanel()
  await more('settings')
  await s.waitFor({ testid: 'system' }, { timeout: 15000 })
  const m0 = mark()
  await s.clickStill({ text: 'Check endstops', within: PANEL })
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="system"] [role=status]')`), 'Check endstops showed nothing', 15000)
  s.check(gcode(m0, VORON).length === 0, 'reading the endstops sent G-code')
  await s.shot('voron-endstops')
  await closePanel()
  await back()
  // Calibration and Config are locked while printing.
  await openPage(MAX)
  await s.clickStill({ testid: 'jump-more' })
  s.check((await s.text({ testid: 'more-calibration' })).includes('Locked while printing'), 'Calibration is not locked while printing')
  s.check((await s.text({ testid: 'more-config' })).includes('saving is locked while printing'), 'Config does not say saving is locked while printing')
  await s.clickStill({ testid: 'more-calibration' })
  await s.waitForText('Calibration moves the head and heats the bed, so it waits until the print is finished.')
  await s.shot('max-calibration-locked')
  await closePanel()
  await back()
  s.covers('mac.printer.more-panels')

  // ============================================================================ the bed mesh (Voron, idle)
  await openPage(VORON)
  await more('mesh')
  await s.waitFor({ testid: 'bed-mesh' }, { timeout: 20000 })
  await s.waitFor({ testid: 'mesh-open' }, { timeout: 20000 })
  await s.clickStill({ testid: 'mesh-open' })
  await s.waitFor({ testid: 'mesh-dialog' })
  await s.waitFor({ testid: 'bed-summary' })
  // Flat map and 3D; points, tilt and height change what is drawn.
  await s.clickStill({ testid: 'bed-view-map' })
  s.check((await s.eval(`document.querySelector('[data-testid="bed-view-map"]').getAttribute('aria-pressed')`)) === 'true', 'Flat map did not switch on')
  await s.shot('mesh-map')
  await s.clickStill({ testid: 'bed-view-3d' })
  const summary0 = await s.text({ testid: 'bed-summary' })
  await s.clickStill({ testid: 'bed-remove-tilt' })
  await s.until(async () => (await s.text({ testid: 'bed-summary' })) !== summary0 || (await s.eval(`document.querySelector('[data-testid="bed-remove-tilt"]').checked`)), 'Remove tilt did nothing')
  if (await s.count({ testid: 'bed-show-points' })) await s.clickStill({ testid: 'bed-show-points' })
  const hw0 = (await s.count({ testid: 'bed-height-words' })) ? await s.text({ testid: 'bed-height-words' }) : ''
  await s.eval(`document.querySelector('[data-testid="bed-height-scale"]').focus()`)
  for (let i = 0; i < 10; i++) await s.key('ArrowRight')
  if (hw0) await s.until(async () => (await s.text({ testid: 'bed-height-words' })) !== hw0, 'the height scale did not change its words')
  await s.shot('mesh-3d-options')
  // Compare with an earlier measurement: a list to choose from, or a sentence saying there is none.
  await s.clickStill({ testid: 'bed-compare' })
  await s.until(async () => (await s.count({ testid: 'bed-compare-list' })) + (await s.count({ testid: 'bed-compare-problem' })) > 0, 'Compare showed neither earlier measurements nor a reason', 15000)
  await s.shot('mesh-compare')
  await note('mesh-compare')
  await s.clickStill({ testid: 'mesh-close' })
  await s.waitFor({ testid: 'mesh-dialog' }, { gone: true })
  // Measure again asks first; Not now sends nothing; Measure sends the calibration.
  let mm = mark()
  await s.clickStill({ text: 'Measure the bed again', within: PANEL })
  await s.waitFor({ css: '[role="dialog"][aria-label="Measure the bed again?"]' })
  await s.clickStill({ text: 'Not now', within: '[role="dialog"][aria-label="Measure the bed again?"]' })
  await pause(1000)
  s.check(gcode(mm, VORON).length === 0, 'Not now on Measure still sent something')
  await s.clickStill({ text: 'Measure the bed again', within: PANEL })
  await s.clickStill({ text: 'Measure the bed', within: '[role="dialog"][aria-label="Measure the bed again?"]' })
  await s.until(() => gcode(mm, VORON).some((l) => /BED_MESH_CALIBRATE/.test(l)), 'Measure the bed never reached the printer')
  // A saved profile loads.
  if (await s.count({ text: 'Load', within: '[data-testid="bed-mesh"]' })) {
    mm = mark()
    await s.clickStill({ text: 'Load', within: '[data-testid="bed-mesh"]' })
    await s.until(() => gcode(mm, VORON).some((l) => /^BED_MESH_PROFILE LOAD=/.test(l)), 'Load profile sent nothing')
  }
  await closePanel()
  await back()
  // A printer that does not measure its bed says so.
  await openPage(A1)
  await more('mesh')
  await s.waitFor({ testid: 'more-panel' })
  await pause(2000)
  s.check((await s.text({ css: `${PANEL} .detail` })).trim().length > 0, 'the A1 bed mesh panel is empty')
  await s.shot('a1-mesh')
  await closePanel()
  await back()
  s.covers('mac.printer.bed-mesh')

  // ============================================================================ Printer settings: Apply saves name and colour
  await openPage(PRUSA)
  await more('settings')
  await s.clickStill({ testid: 'printer-settings-toggle' })
  await s.waitFor({ css: `${PANEL} .swatch-pick` }, { timeout: 15000 })
  await s.typeStill({ css: `${PANEL} label.field-label input.pp-field` }, 'Prusa MK4 (garden)')
  const colour = await s.eval(`[...document.querySelectorAll('${PANEL} .swatch-pick')].find((b) => b.getAttribute('aria-pressed') !== 'true').getAttribute('aria-label')`)
  await s.clickStill({ label: colour, within: PANEL })
  await s.clickStill({ css: `${PANEL} [data-testid="printer-manage"] button.primary` })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="printer-manage"]').innerText`)).match(/saved/i), 'Apply never said it saved', 15000)
  const hubP = (await s.hub('GET', `/v1/printers/${PRUSA}`)).json
  s.check(hubP?.name === 'Prusa MK4 (garden)', `the hub has the name ${hubP?.name}`)
  s.check(`Colour ${hubP?.colour}`.toLowerCase() === colour.toLowerCase(), `the hub has the colour ${hubP?.colour}, not ${colour}`)
  await closePanel()
  await s.until(async () => (await s.text({ css: '[data-testid="printer-page"] .rd-tt' })).includes('Prusa MK4 (garden)'), 'the page never showed the new name', 15000)
  await s.shot('prusa-renamed')
  s.covers('mac.printer.manage')

  // ============================================================================ Remove this printer: asks first; Cancel changes nothing
  await more('remove')
  await s.clickStill({ testid: 'printer-remove-open' })
  await s.waitFor({ testid: 'printer-remove' })
  await s.waitFor({ testid: 'printer-remove-confirm' })
  await s.until(() => s.eval(`!document.querySelector('[data-testid="printer-remove-confirm"]').disabled`), 'the remove plan never loaded')
  await s.shot('remove-question')
  await s.clickStill({ text: 'Cancel', within: '[data-testid="printer-remove"]' })
  await s.waitFor({ testid: 'printer-remove' }, { gone: true })
  s.check((await s.hub('GET', `/v1/printers/${PRUSA}`)).status === 200, 'Cancel removed the printer')
  // A failure is told in a sentence: the printer is removed elsewhere (his phone) between the question and the press.
  await s.clickStill({ testid: 'printer-remove-open' })
  await s.until(() => s.eval(`!document.querySelector('[data-testid="printer-remove-confirm"]').disabled`), 'the remove plan never loaded')
  const gone = await s.hub('DELETE', `/v1/printers/${PRUSA}?keep_history=true`)
  s.check(gone.status < 300, `removing the Prusa from outside answered ${gone.status}`)
  await s.clickStill({ testid: 'printer-remove-confirm' })
  await s.waitFor({ css: '[data-testid="printer-remove"] [role="alert"]' }, { timeout: 15000 })
  s.check((await s.text({ css: '[data-testid="printer-remove"] [role="alert"]' })).length > 10, 'the failed removal says nothing')
  await s.shot('remove-failed')
  await closePanel()
  await back()
  // Remove, keeping the history: the printer goes; its recordings stay. Then without: they go too.
  const recs = (id) => existsSync(join(s.workshopOut, 'hub', 'data', 'recordings', id))
  const removeVia = async (id, keep) => {
    await openPage(id)
    await more('remove')
    await s.clickStill({ testid: 'printer-remove-open' })
    await s.until(() => s.eval(`!document.querySelector('[data-testid="printer-remove-confirm"]').disabled`), 'the remove plan never loaded')
    const box = '[data-testid="printer-remove"] input[type=checkbox]'
    s.check(await s.eval(`document.querySelector('${box}').checked`), 'Keep history is not the default')
    const planKeep = await s.text({ testid: 'printer-remove' })
    if (!keep) {
      await s.clickStill({ css: box })
      await s.until(async () => (await s.text({ testid: 'printer-remove' })) !== planKeep, 'unticking Keep history did not change what will be deleted')
    }
    await s.shot(`remove-${id}-${keep ? 'keep' : 'all'}`)
    await s.clickStill({ testid: 'printer-remove-confirm' })
    await s.waitFor({ testid: 'printers-home' }, { timeout: 20000 })
    await s.waitFor({ css: linkOf(id) }, { gone: true, timeout: 20000 })
    s.check((await s.hub('GET', `/v1/printers/${id}`)).status === 404, `${id} is still on the hub`)
  }
  s.check(recs(U1) && recs('sv08-garage'), 'the printing printers have no recordings to keep or delete')
  await removeVia(U1, true)
  s.check(recs(U1), 'Keep history still deleted the U1 recordings')
  await removeVia('sv08-garage', false)
  await s.until(() => !recs('sv08-garage'), 'removing without history left the garage recordings')
  await s.shot('removed')
  s.covers('mac.printer.remove')

  // ============================================================================ the list again: Try again re-reads; no printers says so
  await s.workshopControl('/__hub/down')
  await s.waitFor({ text: 'Try again', within: '[data-testid="printers-home"]' }, { timeout: 30000 })
  await s.shot('list-hub-down')
  // Try again asks the hub again at once (an overview read in the same moment), and says so again while it is down.
  const reads = () => s.eval(`window.__sweep.calls.filter((c) => c.cmd === 'printers_overview').length + window.__sweep.inflight()`)
  const r0 = await reads()
  await s.clickStill({ text: 'Try again', within: '[data-testid="printers-home"]' })
  await s.until(async () => (await reads()) > r0, 'Try again did not read the printers again', 1500)
  await s.workshopControl('/__hub/up')
  if (await s.count({ text: 'Try again', within: '[data-testid="printers-home"]' })) await s.clickStill({ text: 'Try again', within: '[data-testid="printers-home"]' }).catch(() => {})
  await s.waitFor({ text: 'Try again', within: '[data-testid="printers-home"]' }, { gone: true, timeout: 20000 })
  for (const id of [MAX, VORON, A1, ENDER]) await s.hub('DELETE', `/v1/printers/${id}?keep_history=true`)
  await s.waitFor({ testid: 'no-printers' }, { timeout: 30000 })
  s.check((await s.text({ testid: 'no-printers' })).includes('No printers yet'), 'the empty list does not say so')
  await s.shot('no-printers')
  s.covers('mac.printer.list')

  // ============================================================================ REAL-MAKER CHECK (a fresh workshop)
  await s.reset()
  await s.reload()
  const GARAGE = 'sv08-garage'
  // ---- Load filament in a run-out pause LOADS, then offers Resume (it used to land on "No reel set up · Add one").
  await openPage(GARAGE)
  await s.clickStill({ text: 'Load filament', within: '[data-testid="printer-page"]' })
  await s.waitFor({ testid: 'runout-load' })
  s.check(/push the end into the extruder/.test(await s.text({ testid: 'runout-load' })), 'the load card does not say what to do first')
  await s.shot('maker-runout-load')
  const mLoad = mark()
  await s.clickStill({ testid: 'runout-load-button' })
  await s.waitFor({ testid: 'runout-load-done' }, { timeout: 30000 })
  s.check(gcode(mLoad, GARAGE).includes('LOAD_FILAMENT'), `Load sent ${JSON.stringify(gcode(mLoad, GARAGE))}, not LOAD_FILAMENT`)
  s.check(/^Loaded\./.test(await s.text({ testid: 'runout-load-done' })), 'the load does not say it loaded')
  s.check((await s.count({ testid: 'hub-card' })) === 0, 'a load in a run-out pause was carded (it is allowed)')
  await s.shot('maker-runout-loaded')
  await s.clickStill({ testid: 'runout-resume' })
  await s.until(async () => (await s.printerState(GARAGE)).print_stats?.state === 'printing', 'Resume after the load did not resume the print', 20000)
  await s.waitForText(/Resumed\. The printer confirmed/, { timeout: 20000 })
  await s.shot('maker-runout-resumed')
  s.covers('mac.maker.runout-load')

  // ---- a macro's question says what it does (not the printer's filler "macro"), and its result is where he is looking.
  //      Escape answers the topmost dialog first (Not now), then closes the panel under it.
  await more('macros')
  await s.waitFor({ testid: 'macros' })
  await s.clickStill({ text: 'LOAD_FILAMENT', within: PANEL })
  await s.waitFor({ css: '[role=dialog][aria-label="Run LOAD_FILAMENT?"]' })
  const ask = await s.text({ css: '[role=dialog][aria-label="Run LOAD_FILAMENT?"]' })
  s.check(/runs its own LOAD_FILAMENT macro now/.test(ask) && !/^Run LOAD_FILAMENT\?\s*macro\b/i.test(ask), `the macro question reads "${ask}"`)
  await s.shot('maker-macro-ask')
  await s.key('Escape')
  await s.waitFor({ css: '[role=dialog][aria-label="Run LOAD_FILAMENT?"]' }, { gone: true })
  s.check((await s.count({ testid: 'more-panel' })) === 1, 'Escape closed the panel as well as the question')
  await s.key('Escape')
  await s.waitFor({ testid: 'more-panel' }, { gone: true })
  s.covers('mac.maker.macro-words', 'mac.maker.escape-closes')
  await back()

  // ---- one plain name per thing: the Max's fans by what they do.
  await openPage(MAX, 'filament')
  await s.clickStill({ testid: 'jump-control' })
  const page = await s.text({ testid: 'printer-page' })
  s.check(/Front cooling/.test(page) && /Exhaust/.test(page) && !/\bFan0\b/.test(page), 'the Max fans are still Fan0..Fan3')
  await back()
  // ---- and the U1's heads are "Head 1..4" in Filament as in the heaters, never "Slot 0".
  await openPage(U1, 'filament')
  await s.waitForText('Head 1', { timeout: 20000 })
  const u1 = await s.text({ testid: 'printer-page' })
  s.check(!/Slot 0/.test(u1) && /Head 4/.test(u1), 'the U1 filament card still numbers its heads Slot 0..3')
  await s.shot('maker-u1-heads')
  s.covers('mac.maker.names')
  await back()

  // ---- WAVE 3 on the A1 (AMS lite), against the wave 3 hub this branch runs. The workshop's A1 reels are generic spools (tag_uid
  //      and tray_uuid all zero) with a material set (tray_type PLA + tray_info_idx), and the A1 is idle, so the hub marks every
  //      AMS lite reel `colour_settable` (hub drivers/bambu_mapping.py `colour_settable`): each gets a colour button. The external
  //      spool is empty (no tray_type), so it gets none. The AMS lite has NO humidity sensor (it reports a placeholder "5"), so
  //      there is NO humidity line. No raw printer words anywhere.
  //      Then the colour loop end to end: click a reel, the popover opens, pick Blue, and the workshop's fake A1 receives one
  //      `ams_filament_setting` for that tray (tools/workshop/fake_bambu.py `_set_tray` writes it back), and the reel turns blue.
  //      The workshop is reseeded before every script, so the changed reel does not leak into another sweep.
  await openPage(A1, 'filament')
  await s.waitFor({ testid: 'materials-strip' }, { timeout: 20000 })
  await s.until(async () => (await s.count({ css: '[data-testid^="swatch-set-"]' })) === 4, 'the A1 does not offer a colour button on each of its four AMS lite reels')
  s.check((await s.count({ testid: 'ams-lines' })) === 0, 'the A1 (AMS lite, no sensor) shows a humidity line')
  const a1page = await s.text({ testid: 'printer-page' })
  s.check(!/humidity_raw|tray_info_idx|vir_slot|ams_filament_setting|colour_settable/.test(a1page), 'a raw printer word is on the A1 page')
  await s.shot('wave3-a1-filament-colour-buttons')
  const slot = await s.eval(`document.querySelector('[data-testid^="swatch-set-"]').dataset.testid.slice('swatch-set-'.length)`)
  await s.click({ testid: `swatch-set-${slot}` })
  await s.waitFor({ testid: 'colour-popover' })
  const pop = await s.text({ testid: 'colour-popover' })
  s.check(/Colour of/.test(pop) && /Now:/.test(pop) && (await s.count({ testid: 'colour-Blue' })) === 1, `the A1 colour popover reads "${pop}"`)
  await s.shot('wave3-a1-colour-popover')
  const colourMark = s.commands().length
  await s.click({ testid: 'colour-Blue' })
  await s.waitFor({ testid: 'colour-popover' }, { gone: true })
  await s.until(async () => s.commands(colourMark).some((c) => c.printer === A1 && /ams_filament_setting/.test(JSON.stringify(c)) && /0A2989/i.test(JSON.stringify(c))),
    'picking Blue never reached the A1 as ams_filament_setting', 30000)
  await s.until(async () => (await s.count({ testid: `swatch-saving-${slot}` })) === 0 && /Blue/.test(await s.eval(`document.querySelector('[data-testid="swatch-set-${slot}"]').getAttribute('aria-label')`)),
    'the A1 reel did not turn Blue after the printer took it', 30000)
  s.check((await s.count({ testid: `swatch-failed-${slot}` })) === 0, `the A1 colour change says it failed: ${await s.text({ testid: 'materials-strip' })}`)
  await s.shot('wave3-a1-colour-set')
  await back()

  // ---- Live layers arrives: the file a printer is printing jumps the hub's copying queue (it sat behind the back catalogue,
  //      one file per 20 s, so "Getting the layers from the printer…" never ended on any printer).
  await openPage(MAX)
  await s.waitFor({ testid: 'open-layers' }, { timeout: 90000 })
  await s.shot('maker-live-layers-ready')
  s.covers('mac.maker.live-layers')
})
