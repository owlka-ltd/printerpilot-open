// CONTROL and FILAMENT on the Mac printer page, against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by
// SweepMacControl). Every row is claimed with covers(...) only after the assertions that prove it: what the screen shows
// AND what the fake printer received (commands.jsonl) or now reports (its live state).
//
// NOT claimed here (and why):
//   mac.filament.slots, user.page.filament-slots: "a preset is made or says why not" needs Spoolman, and no workshop printer
//     has a blank-RFID slot; colour, level and the correct-it sheet (material and grams saved to the hub) are exercised on
//     the U1 below without claiming the rows.
//   mac.trays.pick: the tray picker opens only for a multi-nozzle Bambu (the H3C); the workshop's A1 has one nozzle.
import { writeFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { sweep } from './lib.mjs'

const MAX = 'sv08-max'
const U1 = 'snapmaker-u1'
const VORON = 'voron-bench'
const PRUSA = 'prusa-shed'
const A1 = 'bambu-a1'
const pause = (ms) => new Promise((r) => setTimeout(r, ms))

await sweep(import.meta.url, async (s) => {
  const notes = join(process.env.PP_SWEEP_OUT, 'notes')
  mkdirSync(notes, { recursive: true })
  const note = async (tag) => writeFileSync(join(notes, `control-${tag}.txt`), await s.eval('document.body.innerText'))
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
  const gcode = (since, id) => s.commands(since).filter((c) => c.printer === id && c.kind === 'gcode').map((c) => c.line)
  const mark = () => s.commands().length
  /** Empty a text box as a person does: select it all, type over it, delete. */
  const clearBox = async (spec) => {
    await s.typeStill(spec, ' ')
    await s.key('Backspace')
  }
  const st = (id) => s.printerState(id)
  const CTL = '[data-testid="control-section"]'
  /** Opens the bed's edit row (its button toggles it), unless it is open already. */
  const openBed = async () => {
    // The button toggles, so it is pressed again only when the box is plainly not open: a press that landed while the nozzle's
    // box was still closing above it (the bed row moves up) opens nothing, and one more press, with the box seen shut, is safe.
    for (let tries = 0; tries < 4 && !(await s.count({ testid: 'bed-input' })); tries++) {
      await s.clickStill({ testid: 'bed-change' })
      for (let w = 0; w < 20 && !(await s.count({ testid: 'bed-input' })); w++) await pause(100)
    }
    await s.waitFor({ testid: 'bed-input' })
  }
  const ctlText = () => s.eval(`document.querySelector('${CTL}').innerText`)
  /** The ending under the control section's own controls: 'done' | 'refused' | 'cantTell'. */
  const ending = async (testid = 'control-ending') => {
    await s.waitFor({ css: `${CTL} [data-testid="${testid}"]` }, { timeout: 25000 })
    return s.eval(`document.querySelector('${CTL} [data-testid="${testid}"]').dataset.ending`)
  }
  const closeEnding = async (testid = 'control-ending') => {
    await s.clickStill({ css: `${CTL} [data-testid="${testid}"] .rd-x` })
    await s.waitFor({ css: `${CTL} [data-testid="${testid}"]` }, { gone: true })
  }
  /** A hub card under the controls ("Please check this first"): answer it, Do it or Don't. */
  const hubCard = async (answer) => {
    await s.waitFor({ css: `${CTL} [data-testid="hub-card"]` }, { timeout: 15000 })
    await s.clickStill({ text: answer, within: `${CTL} [data-testid="hub-card"]` })
  }

  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await s.settle()

  // ============================================================== the SV08 Max, printing: pinned controls, sliders, Z
  await openPage(MAX, 'control')
  await s.waitFor({ css: `${CTL} [data-testid="print-buttons"]` })
  for (const b of ['Pause', 'Stop', 'Light']) await s.waitFor({ text: b, within: `${CTL} [data-testid="print-buttons"]` })
  await s.waitFor({ css: `${CTL} [data-testid="speed"]` })
  await s.shot('max-control')
  await note('max-control')

  // ---- speed: the readout moves with the slider; letting go sends the new value ONCE, within 50..150
  const speedMin = Number(await s.eval(`document.querySelector('${CTL} [data-testid="speed"]').min`))
  const speedMax = Number(await s.eval(`document.querySelector('${CTL} [data-testid="speed"]').max`))
  s.check(speedMin === 50 && speedMax === 250, `the speed slider runs ${speedMin}..${speedMax}, not 50..250`)
  let m = mark()
  const speedRow = `${CTL} .rd-kv:has([data-testid="speed"])`
  const before = await s.text({ css: `${speedRow} .rd-row span:last-child` })
  // A real drag: press on the slider's thumb, move right, let go.
  const drag = async (testid, fraction) => {
    const b = await s.box({ css: `${CTL} [data-testid="${testid}"]` })
    const el = `document.querySelector('${CTL} [data-testid="${testid}"]')`
    const at = await s.eval(`(${el}.value - ${el}.min) / (${el}.max - ${el}.min)`)
    const y = b.top + b.height / 2
    const x0 = b.left + 8 + at * (b.width - 16)
    const x1 = b.left + 8 + fraction * (b.width - 16)
    await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: x0, y })
    await s.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: x0, y, button: 'left', clickCount: 1 })
    for (let i = 1; i <= 6; i++) await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: x0 + ((x1 - x0) * i) / 6, y, button: 'left', buttons: 1 })
    return async () => s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: x1, y, button: 'left', clickCount: 1 })
  }
  const letGo = await drag('speed', 0.35) // about 120%, inside the band the hub passes unasked
  const after = await s.text({ css: `${speedRow} .rd-row span:last-child` })
  s.check(before !== after, `the speed readout did not move with the drag (${before} -> ${after})`)
  await pause(800)
  s.check(gcode(m, MAX).filter((l) => l.startsWith('M220')).length === 0, 'speed was sent before letting go')
  await letGo()
  const wantSpeed = Number(after.replace('%', ''))
  await s.until(async () => Math.round((await st(MAX)).gcode_move.speed_factor * 100) === wantSpeed, `the Max speed never became ${wantSpeed}%`)
  await pause(1500)
  const m220 = gcode(m, MAX).filter((l) => l.startsWith('M220'))
  s.check(JSON.stringify(m220) === JSON.stringify([`M220 S${wantSpeed}`]), `letting go sent ${JSON.stringify(m220)}, not M220 S${wantSpeed} once`)
  // ---- flow: 80..120
  s.check(Number(await s.eval(`document.querySelector('${CTL} [data-testid="flow"]').min`)) === 80, 'flow does not start at 80')
  s.check(Number(await s.eval(`document.querySelector('${CTL} [data-testid="flow"]').max`)) === 120, 'flow does not end at 120')
  m = mark()
  const flowGo = await drag('flow', 0.25)
  const flowShown = Number((await s.text({ css: `${CTL} .rd-kv:has([data-testid="flow"]) .rd-row span:last-child` })).replace('%', ''))
  await flowGo()
  await s.until(async () => Math.round((await st(MAX)).gcode_move.extrude_factor * 100) === flowShown, `the Max flow never became ${flowShown}%`)
  await pause(1000)
  s.check(JSON.stringify(gcode(m, MAX).filter((l) => l.startsWith('M221'))) === JSON.stringify([`M221 S${flowShown}`]), `flow sent ${JSON.stringify(gcode(m, MAX))}`)
  // ---- Z offset: a nudge moves the printer's offset by the step and the readout shows it; Keep offset saves it
  m = mark()
  const z0 = (await st(MAX)).gcode_move.homing_origin?.[2] ?? 0
  const raise = await s.eval(`[...document.querySelectorAll('${CTL} [aria-label^="Raise "]')].map((b) => b.getAttribute('aria-label'))`)
  s.check(raise.length > 0, 'no Z offset Raise buttons')
  const stepMm = Number(raise[0].match(/[\d.]+/)[0])
  const zLine = () => s.eval(`[...document.querySelectorAll('${CTL} .rd-kv')].find((r) => r.textContent.startsWith('Z offset')).querySelector('.selectable').textContent`)
  const zLine0 = await zLine()
  await s.clickStill({ label: raise[0] })
  await s.until(async () => Math.abs(((await st(MAX)).gcode_move.homing_origin?.[2] ?? 0) - (z0 + stepMm)) < 1e-6, `the Max Z offset never moved by ${stepMm}`)
  s.check(gcode(m, MAX).some((l) => l.startsWith('SET_GCODE_OFFSET') && l.includes(String(stepMm))), `the nudge sent ${JSON.stringify(gcode(m, MAX))}`)
  await s.until(async () => (await zLine()) !== zLine0, `the Z readout still says ${zLine0} after the nudge`, 12000)
  await s.shot('max-speed-flow-z')
  m = mark()
  await s.clickStill({ testid: 'keep-offset' })
  const kept = () => gcode(m, MAX).some((l) => /^Z_OFFSET_APPLY_(PROBE|ENDSTOP)$/.test(l))
  await s.until(async () => kept() || (await s.count({ text: 'Do it' })) > 0, 'Keep offset neither reached the printer nor brought the hub’s question', 20000)
  if (!kept()) {
    await s.shot('keep-offset-hub-question')
    await s.clickStill({ text: 'Do it' })
  }
  await s.until(kept, 'Keep offset never reached the printer')
  s.check(gcode(m, MAX).filter((l) => /^Z_OFFSET_APPLY/.test(l)).length === 1, 'Keep offset was sent more than once')
  await s.shot('max-keep-offset')


  // ---- nozzle: Set sends the target, capped at the printer's maximum
  m = mark()
  await s.clickStill({ css: `${CTL} [aria-label^="Change the "][aria-label$=" temperature"]:not([data-testid="bed-change"])` })
  await s.typeStill({ css: `${CTL} input[aria-label^="New "]:not([data-testid="bed-input"])` }, '999')
  await s.clickStill({ text: 'Set', within: CTL })
  const nozSent = () => gcode(m, MAX).some((l) => /^(M104|SET_HEATER_TEMPERATURE)/.test(l))
  await s.until(async () => nozSent() || (await s.count({ css: `${CTL} [data-testid="hub-card"]` })) > 0, 'the nozzle Set neither reached the printer nor brought the hub’s question', 20000)
  if (!nozSent()) {
    // The capped target is above the hub's working band (170..300), so the hub asks first, in its own words.
    await s.shot('nozzle-hub-question')
    await hubCard('Do it')
  }
  await s.until(nozSent, 'the nozzle target never reached the printer')
  const noz = gcode(m, MAX).find((l) => /^(M104|SET_HEATER_TEMPERATURE)/.test(l))
  const sentT = Number((noz.match(/(?:S|TARGET=)(\d+)/) || [])[1])
  s.check(sentT > 200 && sentT < 999, `999 was not capped: sent ${noz}`)
  s.check((await s.count({ css: `${CTL} input[aria-label^="New "]:not([data-testid="bed-input"])` })) === 0, 'the nozzle box did not close after Set')
  m = mark()
  await s.clickStill({ css: `${CTL} [aria-label^="Change the "][aria-label$=" temperature"]:not([data-testid="bed-change"])` })
  await s.typeStill({ css: `${CTL} input[aria-label^="New "]:not([data-testid="bed-input"])` }, '220')
  await s.key('Enter')
  await s.until(async () => (await st(MAX)).extruder.target === 220, 'the nozzle never went back to 220')

  // ---- the bed: 1..49 while printing is refused in words and sends NOTHING; 50 or more passes
  m = mark()
  await openBed()
  await s.typeStill({ testid: 'bed-input' }, '45')
  await s.clickStill({ testid: 'bed-set' })
  await s.waitFor({ testid: 'bed-refused' })
  s.check((await s.text({ testid: 'bed-refused' })).includes('Not under 50°'), 'the 45° refusal does not say why')
  await pause(1500)
  s.check(gcode(m, MAX).length === 0, `a refused 45° still sent ${JSON.stringify(gcode(m, MAX))}`)
  s.check((await st(MAX)).heater_bed.target === 60, 'the Max bed target changed after a refused 45°')
  await s.shot('max-bed-refused')
  await s.typeStill({ testid: 'bed-input' }, '65')
  await s.clickStill({ testid: 'bed-set' })
  await s.until(async () => (await st(MAX)).heater_bed.target === 65, 'a 65° bed never reached the printer')
  s.check(gcode(m, MAX).filter((l) => /^(M140|M190|SET_HEATER_TEMPERATURE)/.test(l)).length === 1, 'the 65° bed was not sent exactly once')
  // The row then SAYS 65°, as the app reads the controls again while the printer catches up. Asking Off the moment the printer
  // had 65° (before the app could have heard) made the question below a race against the app's own read: red on main 15- ("Keep
  // it at 60°"). The app now reads again within a second of a write (AFTER_WRITE_READS_MS); the unit test
  // controls-after-write.test.tsx pins that, and this wait only stops the Off question being asked before the row has caught up.
  await s.until(async () => /→ 65°/.test(await s.text({ testid: 'bed-change' })), async () => `the bed row never showed the 65° he set: ${await s.text({ testid: 'bed-change' })}`, 15000)
  s.covers('mac.control.bed')

  // ---- Bed Off while printing asks first; the other answer keeps the target; Yes sends bed off
  m = mark()
  await openBed()
  await s.clickStill({ testid: 'bed-off' })
  await s.waitFor({ testid: 'confirm' })
  const offQ = await s.text({ testid: 'confirm' })
  s.check(/bed off/i.test(offQ) && /Keep it at 65°/.test(offQ), `the bed Off question is not right: ${offQ}`)
  await s.shot('max-bed-off-question')
  await s.clickStill({ testid: 'confirm-no' })
  await s.waitFor({ testid: 'confirm' }, { gone: true })
  await pause(1200)
  s.check(gcode(m, MAX).length === 0, 'Keep it at 65° still sent something')
  s.check((await st(MAX)).heater_bed.target === 65, 'Keep it changed the bed target')
  await openBed()
  await s.clickStill({ testid: 'bed-off' })
  await s.clickStill({ testid: 'confirm-yes' })
  const bedOff = async () => (await st(MAX)).heater_bed.target === 0
  await s.until(async () => (await bedOff()) || (await s.count({ css: `${CTL} [data-testid="hub-card"]` })) > 0, 'Yes neither turned the bed off nor brought the hub’s question', 20000)
  if (!(await bedOff())) {
    // The hub cards a bed switched off mid-print in its own words (executor PROFILED temp band), after the app's question.
    await s.shot('bed-off-hub-question')
    await hubCard('Do it')
  }
  await s.until(bedOff, 'Yes never turned the Max bed off')
  s.check(gcode(m, MAX).filter((l) => /^(M140|SET_HEATER_TEMPERATURE)/.test(l)).length === 1, 'bed off was not sent once')
  // Back to 60 (a fake printer; the workshop is reseeded before every script anyway).
  await openBed()
  await s.typeStill({ testid: 'bed-input' }, '60')
  await s.clickStill({ testid: 'bed-set' })
  await s.until(async () => (await st(MAX)).heater_bed.target === 60, 'the Max bed never went back to 60')

  // ============================================================== Skip an object (the Max: a plate of 24)
  const SHEET = '[role="dialog"][aria-label="Skip an object"]'
  m = mark()
  await s.waitFor({ testid: 'skip-row' })
  await s.clickStill({ testid: 'skip-choose' })
  await s.waitFor({ css: `${SHEET} svg[aria-label="Objects on the plate"]` }, { timeout: 20000 })
  const rows = () => s.eval(`document.querySelectorAll('${SHEET} .plate-row').length`)
  s.check((await rows()) === 24, `the Skip list shows ${await rows()} objects, not 24`)
  // Search shows past 20 objects, and narrows the list.
  await s.typeStill({ css: `${SHEET} input[type="search"]` }, 'FIDGET_ID_17')
  await s.until(async () => (await rows()) === 1, 'searching did not narrow the list to one object')
  await clearBox({ css: `${SHEET} input[type="search"]` })
  await s.until(async () => (await rows()) === 24, 'clearing the search did not bring every object back')
  // Skip is disabled with nothing picked.
  s.check(await s.eval(`[...document.querySelectorAll('${SHEET} button')].find((b) => /^Skip/.test(b.textContent.trim())).disabled`), 'Skip is not disabled with nothing picked')
  // A click on the plate picks an object; the map and the list both show it.
  const target = await s.eval(`(() => { const g = [...document.querySelectorAll('${SHEET} .plate-obj')].find((x) => !x.classList.contains('skipped') && !x.classList.contains('current')); const r = g.querySelector('polygon,circle').getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2, title: g.querySelector('title').textContent } })()`)
  for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased'])
    await s.cdp.send('Input.dispatchMouseEvent', { type, x: target.x, y: target.y, button: 'left', clickCount: type === 'mouseMoved' ? 0 : 1 })
  await s.until(() => s.eval(`document.querySelectorAll('${SHEET} .plate-obj.picked').length === 1 && document.querySelectorAll('${SHEET} .plate-row input:checked').length === 1`), `clicking ${target.title} on the plate did not pick it`)
  // Skip is also held while the previous command (the bed, just above) is still being sent, so wait for that to finish.
  await s.until(async () => !(await s.eval(`[...document.querySelectorAll('${SHEET} button')].find((b) => /^Skip/.test(b.textContent.trim())).disabled`)), 'Skip stays disabled with one object picked')
  // Zoom, pan and Reset.
  const tf = () => s.eval(`document.querySelector('${SHEET} svg g[transform]').getAttribute('transform')`)
  const t0 = await tf()
  await s.clickStill({ label: 'Zoom in', within: SHEET })
  s.check((await tf()) !== t0, 'Zoom in did not zoom the plate')
  s.check(!(await s.disabled({ label: 'Show the whole plate', within: SHEET })), 'Reset is disabled after zooming in')
  const box = await s.box({ css: `${SHEET} svg[aria-label="Objects on the plate"]` })
  const t1 = await tf()
  const cx = box.left + box.width / 2, cy = box.top + box.height / 2
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: cx, y: cy })
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: cx, y: cy, button: 'left', clickCount: 1 })
  for (let i = 1; i <= 6; i++) await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: cx + i * 12, y: cy + i * 6, button: 'left', buttons: 1 })
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: cx + 72, y: cy + 36, button: 'left', clickCount: 1 })
  s.check((await tf()) !== t1, 'dragging did not pan the plate')
  await s.clickStill({ label: 'Show the whole plate', within: SHEET })
  s.check((await tf()) === t0, 'Reset did not show the whole plate again')
  s.check(await s.disabled({ label: 'Show the whole plate', within: SHEET }), 'Reset stays enabled on the whole plate')
  await s.shot('skip-sheet-picked')
  // Picking every object warns that it ends the print.
  const unpicked = await s.eval(`[...document.querySelectorAll('${SHEET} .plate-row')].filter((r) => !r.querySelector('input').checked && !r.querySelector('input').disabled).length`)
  for (let i = 0; i < unpicked; i++) await s.clickStill({ css: `${SHEET} .plate-row input:not(:checked):not(:disabled)` })
  await s.waitForText('That would skip everything left on the plate, which ends the print.')
  s.check(await s.eval(`[...document.querySelectorAll('${SHEET} button')].find((b) => /^Skip/.test(b.textContent.trim())).disabled`), 'Skip is not disabled when every object is picked')
  await s.shot('skip-all-warns')
  // Close sends nothing.
  await s.clickStill({ label: 'Close', within: SHEET })
  await s.waitFor({ css: SHEET }, { gone: true })
  await pause(800)
  s.check(gcode(m, MAX).filter((l) => /EXCLUDE_OBJECT/.test(l)).length === 0, 'closing the Skip sheet sent something')
  // Pick one, Skip, then Not now: nothing is sent.
  let pickedName = ''
  const pickOne = async () => {
    await s.clickStill({ testid: 'skip-choose' })
    await s.waitFor({ css: `${SHEET} .plate-row` }, { timeout: 20000 })
    // One object by a word only its own name has, so the same one is picked each time.
    await s.typeStill({ css: `${SHEET} input[type="search"]` }, 'FIDGET_ID_17')
    await s.until(async () => (await rows()) === 1, 'searching for FIDGET_ID_17 did not find just it')
    pickedName = await s.eval(`document.querySelector('${SHEET} .plate-row span.selectable').textContent`)
    await s.clickStill({ css: `${SHEET} .plate-row input:not(:disabled)` })
    await s.clickStill({ text: `Skip ${pickedName}`, within: SHEET })
    await s.waitFor({ testid: 'confirm' })
  }
  await pickOne()
  s.check((await s.text({ testid: 'confirm' })).includes(pickedName), 'the Skip question does not name the object')
  await s.clickStill({ testid: 'confirm-no' })
  await s.waitFor({ testid: 'confirm' }, { gone: true })
  await pause(1200)
  s.check(gcode(m, MAX).filter((l) => /EXCLUDE_OBJECT/.test(l)).length === 0, 'Not now still sent a skip')
  // Yes sends it once; the printer marks it skipped; the sheet then will not let it be picked.
  await pickOne()
  await s.shot('skip-question')
  await s.clickStill({ testid: 'confirm-yes' })
  await s.until(async () => ((await st(MAX)).exclude_object?.excluded_objects ?? []).length === 1, 'the printer never marked the object skipped')
  await pause(1500)
  s.check(gcode(m, MAX).filter((l) => /^EXCLUDE_OBJECT/.test(l)).length === 1, `the skip was sent ${gcode(m, MAX).filter((l) => /EXCLUDE_OBJECT/.test(l)).length} times`)
  await s.clickStill({ testid: 'skip-choose' })
  await s.until(() => s.eval(`!!document.querySelector('${SHEET} .plate-row.skipped input:disabled')`), 'the skipped object can still be picked', 20000)
  s.check(await s.eval(`!!document.querySelector('${SHEET} .plate-obj.skipped')`), 'the map does not show the skipped object')
  await s.shot('skip-skipped')
  await s.clickStill({ label: 'Close', within: SHEET })
  await s.waitFor({ css: SHEET }, { gone: true })

  // ============================================================== Unlock one command (motion is locked while printing)
  await s.waitFor({ testid: 'lock-row' })
  s.check((await s.count({ text: 'Home all', within: CTL })) === 0, 'Home all shows while printing')
  m = mark()
  await s.clickStill({ testid: 'unlock-one' })
  await s.waitFor({ testid: 'unlock-sheet' })
  s.check(await s.disabled({ testid: 'unlock-confirm' }), 'Unlock is enabled before a command is picked')
  await s.clickStill({ text: 'Cancel', within: '[data-testid="unlock-sheet"]' })
  await s.waitFor({ testid: 'unlock-sheet' }, { gone: true })
  await s.clickStill({ testid: 'unlock-one' })
  await s.clickStill({ testid: 'unlock-raise' })
  await s.waitForText('This lets through one “Raise the head 10 mm”, on this printer, once.')
  await s.shot('unlock-sheet')
  await s.clickStill({ testid: 'unlock-confirm' })
  await s.waitFor({ testid: 'send-unlocked' })
  await s.clickStill({ testid: 'lock-again' })
  await s.waitFor({ testid: 'unlock-one' })
  await pause(800)
  s.check(gcode(m, MAX).length === 0, 'Unlock, Cancel and Lock again sent something')
  // Armed, then Send sends exactly that one command, and it locks again.
  await s.clickStill({ testid: 'unlock-one' })
  await s.clickStill({ testid: 'unlock-raise' })
  await s.clickStill({ testid: 'unlock-confirm' })
  await s.clickStill({ testid: 'send-unlocked' })
  await s.waitFor({ testid: 'unlock-one' })
  const raised = () => gcode(m, MAX).some((l) => /Z10\b/.test(l))
  await s.until(async () => raised() || (await s.count({ css: `${CTL} [data-testid="hub-card"]` })) > 0, 'the unlocked raise neither reached the printer nor brought the hub’s question', 20000)
  if (!raised()) {
    // Mid-print the hub asks about a move itself; its card is shown as it wrote it and Do it sends the same request.
    await s.shot('unlocked-hub-question')
    await hubCard('Do it')
  }
  await s.until(raised, `the unlocked raise never reached the printer: ${JSON.stringify(gcode(m, MAX))}`)
  s.check(gcode(m, MAX).filter((l) => /Z10\b/.test(l)).length === 1, 'the unlocked raise moved more than once')
  await s.shot('unlocked-sent')
  // It relocks after 15 minutes unused: the page's clock is moved on 16 minutes.
  m = mark()
  await s.clickStill({ testid: 'unlock-one' })
  await s.clickStill({ testid: 'unlock-home' })
  await s.clickStill({ testid: 'unlock-confirm' })
  await s.waitFor({ testid: 'send-unlocked' })
  await s.eval(`(() => { const real = Date.now.bind(Date); window.__realNow = real; Date.now = () => real() + 16 * 60 * 1000 })()`)
  await s.waitFor({ testid: 'unlock-one' }, { timeout: 5000 })
  await s.eval('Date.now = window.__realNow')
  s.check(gcode(m, MAX).length === 0, 'relocking after 15 minutes sent something')
  s.covers('mac.control.unlock')

  // ============================================================== pinned Pause / Resume (with their ending) on the Max
  const PINNED = `${CTL} [data-testid="print-buttons"]`
  // ONE COMMAND AT A TIME PER PRINTER: every control on this page shares one press (Press.tsx), and the pinned buttons are
  // disabled while it is "Sending…". The unlocked raise above reaches the printer BEFORE the hub's answer reaches the app,
  // so on a fast run Pause was clicked while the raise was still in flight: the click hit a disabled button, the raise
  // then ended "Done." in the shared ending, and that was read as Pause's (mac-sweep on #516). Wait for every earlier
  // ending to be gone and Pause to be pressable, so the ending read below can only be Pause's own.
  await s.until(async () => (await s.count({ css: `${CTL} [data-testid="control-ending"], ${CTL} [data-testid="press-ending"]` })) === 0
    && !(await s.disabled({ text: 'Pause', within: PINNED })), 'an earlier command was still on screen or Pause stayed disabled', 20000)
  m = mark()
  await s.clickStill({ text: 'Pause', within: PINNED })
  s.check((await ending('press-ending')) === 'done', 'Pause did not end as Done')
  s.check((await st(MAX)).print_stats.state === 'paused', 'the Max is not paused after Pause')
  s.check(gcode(m, MAX).filter((l) => /^PAUSE/.test(l)).length === 1, 'Pause was not sent once')
  s.check(/Paused\. The printer confirmed at/.test(await s.text({ css: `${CTL} [data-testid="press-ending"]` })), 'the Pause ending does not say Done in words')
  await s.shot('max-paused-done')
  await closeEnding('press-ending')
  m = mark()
  await s.clickStill({ text: 'Resume', within: PINNED })
  s.check((await ending('press-ending')) === 'done', 'Resume did not end as Done')
  s.check(gcode(m, MAX).filter((l) => /^RESUME/.test(l)).length === 1, 'Resume was not sent once')
  await closeEnding('press-ending')

  // ============================================================== the filament runs out: the printer pauses itself
  await s.workshopControl(`/__runout/${MAX}`)
  await s.until(async () => /ran out|run-out|runout|out of filament|no filament/i.test(await s.text({ testid: 'section-now' })), 'after the run-out Now never gave the reason', 30000)
  // The hub's own reason for the pause is the run-out (not "the printer didn't say why"), in its words on Now.
  const nowWords = await s.text({ testid: 'section-now' })
  s.check(/ran out|run-out|runout|out of filament|no filament/i.test(nowWords) && !/didn.t say why/.test(nowWords), `Now does not give the run-out as the reason: ${nowWords.slice(0, 300)}`)
  await s.shot('max-runout-paused')
  // Resume from the top of the page (filament is loaded again).
  await s.workshopControl(`/__refill/${MAX}`)
  await s.clickStill({ testid: 'jump-control' })
  m = mark()
  await s.clickStill({ text: 'Resume', within: PINNED })
  s.check((await ending('press-ending')) === 'done', 'Resume after the run-out did not end as Done')
  await closeEnding('press-ending')

  // ============================================================== Can't tell: the printer takes Pause and does nothing
  await s.workshopControl(`/__deaf/${MAX}`, { on: true })
  m = mark()
  await s.clickStill({ text: 'Pause', within: PINNED })
  s.check((await ending('press-ending')) === 'cantTell', 'a Pause the printer ignored did not end as Can’t tell')
  const cant = await s.text({ css: `${CTL} [data-testid="press-ending"]` })
  s.check(/Can't tell if it paused/.test(cant) && /never sends a second command/.test(cant), `the Can't tell ending reads: ${cant}`)
  await s.waitFor({ text: 'Open camera', within: `${CTL} [data-testid="press-ending"]` })
  await s.shot('max-cant-tell')
  await s.clickStill({ css: `${CTL} [data-testid="press-ending"] [data-testid="ask-again"]` })
  await pause(2500)
  s.check(gcode(m, MAX).filter((l) => /^PAUSE/.test(l)).length === 1, 'Ask the printer again sent a second Pause')
  await s.shot('max-asked-again')
  await closeEnding('press-ending')
  await s.workshopControl(`/__deaf/${MAX}`, { on: false })

  // ============================================================== Stop: asks first, naming what is lost; Keep printing sends nothing
  m = mark()
  await s.clickStill({ text: 'Stop', within: PINNED })
  await s.waitFor({ testid: 'confirm' })
  const stopQ = await s.text({ testid: 'confirm' })
  s.check(/lose|cannot be resumed/i.test(stopQ), `the Stop question does not name what is lost: ${stopQ}`)
  await s.shot('max-stop-question')
  await s.clickStill({ testid: 'confirm-no' })
  await s.waitFor({ testid: 'confirm' }, { gone: true })
  await pause(1200)
  s.check(gcode(m, MAX).length === 0, 'Keep printing still sent something')
  await s.clickStill({ text: 'Stop', within: PINNED })
  await s.clickStill({ testid: 'confirm-yes' })
  await s.until(async () => ['cancelled', 'standby', 'complete'].includes((await st(MAX)).print_stats.state), 'Stop the print never stopped the Max')
  s.check(gcode(m, MAX).filter((l) => /^CANCEL_PRINT/.test(l)).length === 1, 'Stop was not sent once')
  await s.settle()
  await s.shot('max-stopped')

  await back()

  // ============================================================== the Voron, idle: light, motion, extrude, calibrate, bed off, fans
  await openPage(VORON, 'control')
  await s.waitFor({ testid: 'light-switch' })
  s.check((await s.count({ css: `${CTL} [data-testid="print-buttons"]` })) === 0, 'an idle printer shows the pinned print buttons')
  // Skip an object is offered only for a print whose file names its objects: an idle printer has none.
  s.check((await s.count({ testid: 'skip-row' })) === 0, 'an idle printer offers Skip an object')
  s.covers('mac.control.skip-open')
  s.check((await s.count({ testid: 'lock-row' })) === 0, 'an idle printer shows the lock row')
  // ---- Light: sends the switch, flips its wording, and the result line says Done with a close
  const lightWord = await s.text({ testid: 'light-switch' })
  m = mark()
  await s.clickStill({ testid: 'light-switch' })
  s.check((await ending()) === 'done', 'the Light ending is not Done')
  await s.until(async () => (await s.text({ testid: 'light-switch' })) !== lightWord, `the Light button still says ${lightWord}`)
  s.check(gcode(m, VORON).some((l) => /^(MAINLED_O(N|FF)|SET_PIN PIN=main_led|SET_LED)/i.test(l)), `Light sent ${JSON.stringify(gcode(m, VORON))}`)
  await s.shot('voron-light-done')
  await closeEnding()
  // ---- Fans: the percentage picked is sent; fans the printer refuses are shown without a picker
  const fanSel = await s.eval(`[...document.querySelectorAll('${CTL} select[aria-label$=" fan"]')].map((x) => x.getAttribute('aria-label'))`)
  s.check(fanSel.length > 0, 'the Voron shows no fan it can set')
  m = mark()
  await s.eval(`document.querySelector('${CTL} select[aria-label="${fanSel[0]}"]').focus()`)
  await s.cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: '4', code: 'Digit4', text: '4' })
  await s.cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: '4', code: 'Digit4' })
  await s.until(() => gcode(m, VORON).some((l) => /^(SET_FAN_SPEED|M106)/.test(l)), `picking 40% on ${fanSel[0]} sent nothing`)
  const fanLine = gcode(m, VORON).find((l) => /^(SET_FAN_SPEED|M106)/.test(l))
  const fanSpeed = Number((fanLine.match(/SPEED=([\d.]+)/) || [])[1])
  s.check(Math.abs(fanSpeed - 0.4) < 1e-9, `40% sent ${fanLine}`)
  s.covers('mac.control.nozzle')
  // ---- Bed Off when idle: sent at once, no question
  m = mark()
  await openBed()
  await s.clickStill({ testid: 'bed-off' })
  await pause(600)
  s.check((await s.count({ testid: 'confirm' })) === 0, 'an idle bed Off asked first')
  await s.until(() => gcode(m, VORON).some((l) => /^(M140 S0|SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0)/.test(l)), 'idle bed Off sent nothing')
  s.covers('mac.control.bed-off')
  // ---- motion: step buttons set the distance; an arrow moves once by it; Home moves once
  const MOVE = `${CTL} .jog-pad`
  await s.waitFor({ css: MOVE })
  await s.clickStill({ text: '50 mm', within: CTL })
  s.check((await s.eval(`[...document.querySelectorAll('${CTL} [role=group][aria-label="XY step"] button')].find((b) => b.textContent === '50 mm').getAttribute('aria-pressed')`)) === 'true', 'the 50 mm step is not picked')
  m = mark()
  await s.clickStill({ label: 'X +50' })
  await s.until(() => gcode(m, VORON).some((l) => /X50/.test(l)), `X +50 sent ${JSON.stringify(gcode(m, VORON))}`)
  s.check(gcode(m, VORON).filter((l) => /^G1 /.test(l)).length === 1, 'X +50 moved more than once')
  m = mark()
  await s.clickStill({ text: 'Home all', within: CTL })
  await s.until(() => gcode(m, VORON).some((l) => /^G28\b/.test(l)), 'Home all sent nothing')
  s.check(gcode(m, VORON).filter((l) => /^G28/.test(l)).length === 1, 'Home all homed more than once')
  // ---- extrude: a length at a speed
  const speeds = await s.eval(`[...document.querySelectorAll('${CTL} [aria-label="Extrusion speed"] button')].map((b) => b.textContent)`)
  await s.clickStill({ text: speeds[speeds.length - 1], within: `${CTL} [aria-label="Extrusion speed"]` })
  s.check((await s.eval(`[...document.querySelectorAll('${CTL} [aria-label="Extrusion speed"] button')].find((b) => b.textContent === ${JSON.stringify(speeds[speeds.length - 1])}).getAttribute('aria-pressed')`)) === 'true', 'the extrusion speed did not light up')
  m = mark()
  const plus = await s.eval(`[...document.querySelectorAll('${CTL} button')].map((b) => b.textContent).find((t) => /^\\+\\d+ mm$/.test(t))`)
  await s.clickStill({ text: plus, within: CTL })
  await s.until(() => gcode(m, VORON).some((l) => /^G1 E\d/.test(l) || /E\d+/.test(l)), `extrude sent ${JSON.stringify(gcode(m, VORON))}`)
  await s.shot('voron-motion')
  // ---- a calibration asks first; Cancel sends nothing; Run sends it
  await s.waitFor({ testid: 'calibrations' })
  const cal = await s.eval(`document.querySelector('[data-testid="calibrations"] button').textContent`)
  m = mark()
  await s.clickStill({ text: cal, within: '[data-testid="calibrations"]' })
  await s.waitFor({ testid: 'confirm' })
  await s.shot('voron-calibrate-question')
  await s.clickStill({ testid: 'confirm-no' })
  await s.waitFor({ testid: 'confirm' }, { gone: true })
  await pause(1000)
  s.check(gcode(m, VORON).length === 0, 'Cancel on a calibration still sent something')
  await s.clickStill({ text: cal, within: '[data-testid="calibrations"]' })
  await s.clickStill({ testid: 'confirm-yes' })
  await s.until(() => gcode(m, VORON).some((l) => /^(BED_MESH_CALIBRATE|QUAD_GANTRY_LEVEL|Z_TILT_ADJUST|G28)/.test(l)), `Run ${cal} sent nothing`)
  s.covers('mac.control.motion')
  await back()

  // ============================================================== the offline Prusa: no controls, says why
  await openPage(PRUSA, 'control')
  await s.until(async () => (await ctlText()).trim().length > 0, 'the Prusa control section is empty')
  await pause(1500)
  const prusaCtl = await ctlText()
  s.check(prusaCtl.trim().length > 10, `the Prusa says nothing about its controls: "${prusaCtl}"`)
  s.check((await s.eval(`document.querySelectorAll('${CTL} button').length`)) === 0, 'the offline Prusa still shows control buttons')
  await s.shot('prusa-control')
  await note('prusa-control')
  await back()

  // ============================================================== the Bambu A1: speed levels, and a refusal that hides controls
  await s.workshopControl('/__bambu/printing')
  await openPage(A1, 'control')
  await s.until(async () => (await s.count({ css: `${CTL} [data-testid="print-buttons"]` })) > 0, 'the A1 never showed as printing', 30000)
  // The controls are read again every 5 s, so the levels come with the next read after the print started.
  const levelCount = () => s.eval(`[...document.querySelectorAll('${CTL} .rd-kv')].find((r) => r.textContent.startsWith('Speed'))?.querySelectorAll('button').length ?? 0`)
  await s.until(async () => (await levelCount()) >= 3, 'the printing A1 never showed its speed levels', 20000)
  const lvl = (name) => `[...document.querySelectorAll('${CTL} .rd-kv')].find((r) => r.textContent.startsWith('Speed')).querySelectorAll('button')`
  const lit = () => s.eval(`[...${lvl()}].filter((b) => !b.classList.contains('sec')).map((b) => b.textContent)`)
  const lit0 = await lit()
  s.check(lit0.length === 1, `the current speed level is not highlighted once: ${lit0}`)
  const other = await s.eval(`[...${lvl()}].map((b) => b.textContent).find((t) => t !== ${JSON.stringify(lit0[0])})`)
  m = mark()
  await s.clickStill({ text: other, within: CTL })
  await s.until(async () => JSON.stringify(await lit()) === JSON.stringify([other]), `the ${other} level never lit up`, 20000)
  const spd = s.commands(m).filter((c) => c.printer === A1 && c.kind === 'mqtt' && /print_speed/.test(JSON.stringify(c.body ?? {})))
  s.check(spd.length === 1, `the ${other} level was sent ${spd.length} times`)
  await s.shot('a1-speed-levels')
  // Its own "Done." is gone before Light is pressed (it hides itself), so the refused Light can only read Light's answer.
  await s.until(async () => (await s.eval(`document.querySelector('${CTL} [data-testid="press-ending"]')?.dataset.ending ?? 'none'`)) === 'none', "the speed's Done. never went away", 20000)
  s.covers('mac.control.speed-flow')
  // ---- the printer refuses unsigned commands: the hub hides the controls with a note, Retry brings them back
  await s.workshopControl('/__bambu/refuse-unsigned', { on: true })
  m = mark()
  await s.clickStill({ text: 'Light', within: `${CTL} [data-testid="print-buttons"]` })
  await ending('press-ending')
  const pe = `document.querySelector('${CTL} [data-testid="press-ending"]')`
  await s.until(async () => (await s.eval(`${pe}?.dataset.ending`)) === 'refused', `the refused Light did not end as Refused: "${await s.eval(`${pe}?.innerText`)}"`, 15000)
  const refusedWords = await s.text({ css: `${CTL} [data-testid="press-ending"]` })
  s.check(/Nothing changed/.test(refusedWords), `the refusal does not say nothing changed: ${refusedWords}`)
  await s.shot('a1-refused')
  await closeEnding('press-ending')
  await s.until(async () => (await s.count({ testid: 'controls-retry' })) > 0, 'the hub never showed its note with Try the controls again', 30000)
  s.check(/refused a command/.test(await s.text({ testid: 'control-notes' })), 'the hidden-controls note is not in the hub’s words')
  await s.shot('a1-controls-hidden')
  await s.workshopControl('/__bambu/refuse-unsigned', { on: false })
  await s.clickStill({ testid: 'controls-retry' })
  await s.until(async () => (await s.count({ testid: 'controls-retry' })) === 0, 'Try the controls again did not bring the controls back', 20000)
  await s.shot('a1-controls-back')
  s.covers('mac.control.panel')
  // ---- the A1's AMS slots: colour and level; a slot with a blank tag says unknown
  await s.clickStill({ testid: 'jump-filament' })
  await pause(1500)
  await s.shot('a1-filament')
  await note('a1-filament')
  await back()

  // ============================================================== the U1's four heads: colour and level, and correcting a reel
  await openPage(U1, 'filament')
  await s.waitFor({ testid: 'filament-card' }, { timeout: 20000 })
  await s.waitFor({ testid: 'materials-strip' })
  const swatches = await s.eval(`[...document.querySelectorAll('[data-testid="materials-strip"] .material')].map((m) => ({ colour: getComputedStyle(m.querySelector('.material-dot')).backgroundColor, spoken: m.getAttribute('aria-label') }))`)
  s.check(swatches.length === 4, `the U1 shows ${swatches.length} heads, not 4`)
  await s.shot('u1-filament')
  await note('u1-filament')
  const filBefore = (await s.hub('GET', `/v1/printers/${U1}/filament`)).json
  await s.clickStill({ css: '[data-testid="filament-card"] button.choice' })
  await s.waitFor({ testid: 'filament-sheet' })
  await s.shot('u1-correct-sheet')
  const weighing = (await s.count({ css: '[data-testid="filament-sheet"] input[aria-label]:not([inputmode="decimal"])' })) === 0
  if (!weighing) await s.typeStill({ css: '[data-testid="filament-sheet"] input[type="text"]:not([inputmode="decimal"])' }, 'PETG')
  await s.typeStill({ css: '[data-testid="filament-sheet"] input[inputmode="decimal"]' }, '432')
  await s.clickStill({ css: '[data-testid="filament-sheet"] .sheet > div > button:not(.secondary)' })
  await s.waitFor({ testid: 'filament-sheet' }, { gone: true, timeout: 20000 })
  const filAfter = (await s.hub('GET', `/v1/printers/${U1}/filament`)).json
  s.check(JSON.stringify(filAfter).includes('432') && JSON.stringify(filAfter) !== JSON.stringify(filBefore), 'the 432 g correction never reached the hub')
  await s.shot('u1-corrected')
  await back()

  // ============================================================== the console (Voron): open, choose a printer, send, history, clear
  const more = async (row) => {
    await s.clickStill({ testid: 'jump-more' })
    await s.clickStill({ testid: `more-${row}` })
    await s.waitFor({ testid: 'more-panel' })
  }
  const PANEL = '[data-testid="more-panel"]'
  await openPage(VORON)
  await more('console')
  await s.clickStill({ label: 'Open the console' })
  await s.waitForText('Console: Voron 2.4 (bench)')
  // Another printer with a console can be chosen; its own session opens.
  const choices = await s.eval(`[...document.querySelectorAll('${PANEL} .pp-headline + * button, ${PANEL} button')].map((b) => b.textContent).filter((t) => /SV08|Snapmaker|Voron|Ender|Bambu/.test(t))`)
  s.check(choices.length >= 2, `the console offers ${choices.length} printers to choose from`)
  const otherP = choices.find((c) => c !== 'Voron 2.4 (bench)')
  await s.clickStill({ text: otherP, within: PANEL })
  await s.waitForText(`Console: ${otherP}`)
  await s.clickStill({ text: 'Voron 2.4 (bench)', within: PANEL })
  await s.waitForText('Console: Voron 2.4 (bench)')
  m = mark()
  const cbox = { css: `${PANEL} form input` }
  await s.typeStill(cbox, 'M115')
  await s.key('Enter')
  await s.until(() => gcode(m, VORON).includes('M115'), 'M115 never reached the Voron')
  await s.until(() => s.eval(`(document.querySelector('${PANEL} [data-testid="printer-log"]')?.innerText ?? '').includes('> M115')`), 'the console log never showed M115')
  s.check(gcode(m, VORON).filter((l) => l === 'M115').length === 1, 'M115 was sent more than once')
  // History: the empty box offers it back as a chip, and the up arrow recalls it.
  await s.waitFor({ css: `${PANEL} [data-testid="console-chips"]` })
  await s.clickStill({ text: 'M115', within: `${PANEL} [data-testid="console-chips"]` })
  s.check((await s.value(cbox)) === 'M115', 'the history chip did not fill the box')
  await clearBox(cbox)
  await s.clickStill(cbox)
  await s.key('ArrowUp')
  s.check((await s.value(cbox)) === 'M115', 'the up arrow did not recall M115')
  s.check(gcode(m, VORON).filter((l) => l === 'M115').length === 1, 'recalling a line sent it again')
  await clearBox(cbox)
  await s.shot('console-sent')
  // Clear empties the log on screen (nothing is deleted on the printer, nothing is sent).
  const m2 = mark()
  await s.clickStill({ text: 'Clear', within: PANEL })
  await s.until(async () => (await s.count({ css: `${PANEL} [data-testid="printer-log"]` })) === 0, 'Clear did not empty the console log')
  s.check(s.commands(m2).length === 0, 'Clear sent something')
  await s.shot('console-cleared')
  // A dangerous line: the hub's own question card; Cancel sends nothing.
  m = mark()
  await s.typeStill(cbox, 'FIRMWARE_RESTART')
  await s.key('Enter')
  await s.waitForText('Needs your OK')
  await s.shot('console-hub-question')
  await s.clickStill({ text: 'Cancel', within: '[role="dialog"]:not([data-testid="more-panel"])' })
  await pause(1200)
  s.check(!gcode(m, VORON).includes('FIRMWARE_RESTART'), 'Cancel on the hub’s question still restarted the printer')
  await s.clickStill({ text: 'Close', within: PANEL })
  await s.waitFor({ label: 'Open the console' })
  await s.clickStill({ testid: 'more-close' })
  await back()
  // A printer without a console says why.
  await openPage(PRUSA)
  await more('console')
  await s.waitFor({ testid: 'console-not-offered' })
  s.check(/cannot be reached|does not take typed commands/.test(await s.text({ testid: 'console-not-offered' })), 'the Prusa console does not say why')
  await s.shot('console-not-offered')
  await s.clickStill({ testid: 'more-close' })
  await back()
  s.covers('mac.console.use')

  // ============================================================== Macros and settings (the garage SV08, a Sovol)
  await openPage('sv08-garage')
  await s.clickStill({ testid: 'jump-more' })
  await s.clickStill({ testid: 'more-config' })
  await s.waitFor({ testid: 'source-macros' }, { timeout: 20000 })
  await s.shot('source')
  await note('source')
  const firstMacro = await s.eval(`document.querySelector('[data-testid="source-macros"] button[aria-label^="Macro "]').getAttribute('aria-label')`)
  await s.clickStill({ label: firstMacro })
  await s.waitFor({ testid: 'macro-body' }, { timeout: 15000 })
  s.check((await s.text({ testid: 'macro-body' })).length > 0, 'the macro opened with no G-code')
  await s.shot('source-macro')
  await note('source-macro')
  await s.clickStill('‹ Back')
  await s.waitFor({ testid: 'source-macros' })
  // Secrets: shown only when asked; sharing with the assistant only while shown.
  const showBox = '[data-testid="source-secrets"] label:first-of-type input'
  s.check((await s.eval(`document.querySelectorAll('[data-testid="source-secrets"] input').length`)) === 1, 'the share switch shows before Show is on')
  await s.clickStill({ css: showBox })
  await s.until(() => s.eval(`document.querySelectorAll('[data-testid="source-secrets"] input').length === 2`), 'turning Show on did not offer Share', 15000)
  await s.clickStill({ css: '[data-testid="source-secrets"] label:nth-of-type(2) input' })
  await s.until(() => s.eval(`document.querySelector('[data-testid="source-secrets"] label:nth-of-type(2) input')?.checked === true`), 'Share did not switch on')
  await s.clickStill({ css: showBox })
  await s.until(() => s.eval(`document.querySelectorAll('[data-testid="source-secrets"] input').length === 1`), 'switching Show off did not withdraw Share', 15000)
  // A config file opens; back returns.
  await s.clickStill({ css: '[data-testid="source-files"] button.choice' })
  await s.waitFor({ testid: 'config-body' }, { timeout: 15000 })
  await s.shot('source-config')
  await s.clickStill('‹ Back')
  await s.waitFor({ testid: 'source-files' })
  // Vendor files: the path is shown, Download fetches it (from the made-up GitHub), and the fetched file reads.
  await s.waitFor({ testid: 'source-vendor' })
  const vbox = { css: '[data-testid="source-vendor"] input' }
  await s.typeStill(vbox, 'klippy/extras/filament_switch_sensor.py')
  await s.clickStill({ css: '[data-testid="source-vendor"] button.secondary' })
  await s.waitForText('Read klippy/extras/filament_switch_sensor.py', { timeout: 20000 })
  await s.clickStill({ css: '[data-testid="source-vendor"] button.linklike' })
  await s.waitFor({ testid: 'source-body' }, { timeout: 15000 })
  s.check((await s.text({ testid: 'source-body' })).includes('made-up copy of the maker'), 'the fetched vendor file does not read')
  await s.shot('source-vendor-file')
  await s.clickStill('‹ Back')
  await s.waitFor({ testid: 'source-vendor' })
  await s.clickStill({ text: '‹ SV08 (garage)' })
  await s.waitFor({ testid: 'more-section' })
  s.covers('mac.source.browse')
  await back()

  // ============================================================== THE BED FLOOR: a file under 50° cannot be started or queued
  const cold = 'Cold_plate_PLA_40C.gcode'
  writeFileSync(join(s.workshopOut, 'printers', VORON, 'gcodes', cold),
    '; generated by the PrinterPilot UX sweep: a file whose bed is under 50 C, to prove it is refused\n' +
    '; estimated_seconds = 600\n; total layers count = 10\n; layer_height = 0.2\nM140 S40\nM190 S40\nM104 S210\nM109 S210\nG28\n')
  await openPage(VORON)
  await s.clickStill({ testid: 'jump-more' })
  await s.clickStill({ testid: 'more-files' })
  await s.waitFor({ testid: `printer-file-open-${cold}` }, { timeout: 20000 })
  m = mark()
  await s.shot('cold-file-listed')
  await s.clickStill({ css: `[data-testid="more-panel"] .row-between:has([data-testid="printer-file-open-${cold}"]) button:not(.linklike):not(.secondary)` })
  await s.waitFor({ testid: 'start-screen' })
  await s.waitFor({ testid: 'start-press' })
  await s.clickStill({ testid: 'start-press' })
  await s.waitFor({ testid: 'start-outcome' }, { timeout: 20000 })
  const refusal = await s.text({ testid: 'start-outcome' })
  s.check(/40°C/.test(refusal) && /50°C or more/.test(refusal), `the cold file's refusal reads: ${refusal}`)
  await pause(1500)
  s.check(gcode(m, VORON).filter((l) => /SDCARD_PRINT_FILE/.test(l)).length === 0 && s.commands(m).filter((c) => c.printer === VORON && /print\/start/.test(c.path ?? '')).length === 0, 'the cold file still reached the printer')
  s.check((await st(VORON)).print_stats.state !== 'printing', 'the Voron is printing the cold file')
  await s.shot('cold-file-refused')
  await s.clickStill({ text: 'Cancel', within: '[data-testid="start-screen"]' }).catch(() => s.click({ text: 'Done', within: '[data-testid="start-screen"]' }))
  await s.waitFor({ testid: 'start-screen' }, { gone: true })
  // ...and it cannot be queued: the hub refuses it in words, and the queue does not change.
  const queued = async () => JSON.stringify(((await s.hub('GET', '/v1/queue')).json?.entries ?? []).map((e) => e.id).sort())
  const queueBefore = await queued()
  s.check(queueBefore !== '[]', 'the hub queue could not be read')
  await s.clickStill({ testid: `printer-file-addto-${cold}-queue` })
  await s.waitFor({ testid: `printer-file-addto-${cold}-queue-menu` })
  await s.waitFor({ css: `[data-testid="printer-file-addto-${cold}-queue-menu"] button.choice` }, { timeout: 20000 })
  await s.waitFor({ css: `[data-testid="printer-file-addto-${cold}-queue-menu"] button.choice` }, { timeout: 15000 })
  // A queue that may print on the Voron (one naming it, else one that feeds any printer), so only the bed floor can refuse it.
  const qPick = await s.eval(`(() => { const items = [...document.querySelectorAll('[data-testid="printer-file-addto-${cold}-queue-menu"] button.choice')];
    const it = items.find((b) => /Voron/.test(b.innerText)) || items.find((b) => !b.querySelector('.pp-caption')); return it ? it.dataset.testid : null })()`)
  s.check(!!qPick, `no queue can print on the Voron: ${await s.text({ testid: `printer-file-addto-${cold}-queue-menu` })}`)
  await s.clickStill({ testid: qPick })
  await s.waitFor({ testid: `printer-file-addto-${cold}-problem` }, { timeout: 20000 })
  const qProblem = await s.text({ testid: `printer-file-addto-${cold}-problem` })
  s.check(/40°C/.test(qProblem) && /50°C/.test(qProblem), `queueing the cold file said: ${qProblem}`)
  s.check((await queued()) === queueBefore, 'the cold file was queued anyway')
  await s.shot('cold-file-not-queued')
  s.covers('user.safe.bed-floor-50')
  await s.clickStill({ testid: 'more-close' })
  await back()

  // ============================================================== last, as it shuts the Voron down: the emergency stop
  await openPage(VORON, 'control')
  // ---- Emergency stop: TWO TAPS, NEVER A CARD. The question is the app's own, shown in the tap
  // itself; Cancel sends nothing; Yes sends M112 at once, and no hub question follows.
  await s.waitFor({ testid: 'estop' })
  m = mark()
  await s.eval(`document.querySelector('[data-testid="estop"]').scrollIntoView({ block: 'center', behavior: 'instant' })`)
  await pause(300)
  const askMs = await s.tapFast({ testid: 'estop' })
  await s.waitFor({ testid: 'confirm' })
  s.check((await s.text({ testid: 'confirm' })).includes('Everything stops at once'), 'the emergency stop question is wrong')
  await s.shot('estop-question')
  await s.clickStill({ testid: 'confirm-no' })
  await s.waitFor({ testid: 'confirm' }, { gone: true })
  await pause(1000)
  s.check(s.commands(m).filter((c) => c.printer === VORON).length === 0, 'Cancel on the emergency stop sent something')
  await s.clickStill({ testid: 'estop' })
  await s.waitFor({ testid: 'confirm' })
  const yesAt = Date.now()
  await s.clickStill({ testid: 'confirm-yes' })
  const stopped = () => s.commands(m).some((c) => c.printer === VORON && (/emergency_stop/.test(c.path ?? '') || /^M112/.test(c.line ?? '')))
  await s.until(stopped, 'Yes on the emergency stop did not reach the printer within 3 s', 3000)
  const yesMs = Date.now() - yesAt
  s.check((await s.count({ css: `${CTL} [data-testid="hub-card"]` })) === 0, 'a hub question appeared after Yes on the emergency stop')
  s.check(!(await s.eval('document.body.innerText')).includes('Please check this first'), 'a hub card appeared after Yes on the emergency stop')
  console.log(`  emergency stop: question ${askMs} ms, M112 at the printer ${yesMs} ms after Yes`)
  s.covers('mac.control.estop')
  await s.shot('voron-estop')
  await back()
})
