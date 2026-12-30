// The bell (Alerts popover) and the Check-needed alert on the Mac, against the made-up workshop (docs/ACTIONS.md rows naming
// SweepMacAlerts). Each row is claimed with covers(...) only after the assertions that prove it.
//
// The workshop is reseeded with the opt-in scene `plate-empty:sv08-max` (tools/workshop/scenarios.py): the hub has 50
// minutes of pictures of the SV08 Max's print and its camera now shows a bare plate, so the hub's OWN plate watch raises
// "the plate looks empty" about 40 s after it starts. Nothing in the hub is patched. A page reload is a fresh app session
// (the alert opens once per session), which is how the alert is met again for each of its buttons. The empty bell is met
// in the opt-in `calm:workshop` scene (nothing faulted, paused or offline), since the ordinary workshop always has
// something to report.
//
// Every row naming this script is claimed.
import { sweep } from './lib.mjs'

const MAX = 'sv08-max'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const card = (id) => ['printing', 'lead', 'need', 'ready'].map((k) => `[data-testid="${k}-${id}"]`).join(', ')
const within = (id, inner) => card(id).split(', ').map((c) => `${c} ${inner}`).join(', ')
const pstate = async (s, id) => (await s.printerState(id)).print_stats?.state
const sentTo = (s, since, id, re) => s.commands(since).filter((c) => c.printer === id && re.test(JSON.stringify(c)))
const PLATE = 'Nothing seems to be on the plate'
const BODY = 'The build plate looks empty on the camera'

async function badge(s) {
  return s.eval(`(() => { const b = document.querySelector('[data-testid="bell"]'); const n = b && b.querySelector('.rd-badge'); return { label: b && b.getAttribute('aria-label'), n: n ? n.textContent : null } })()`)
}
async function alertOpens(s) {
  await s.waitFor({ testid: 'failure-alert' }, { timeout: 180000 })
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="failure-alert"] [data-action="pause"]')`), 'the alert has no Pause')
  // No waiting for the pictures: the buttons must already be where they will stay (they are pressed straight away below).
}
/** Where the alert's Pause and Open camera are now (page coordinates). */
const buttonSpots = (s) =>
  s.eval(`JSON.stringify(['pause', 'stop', 'open_camera'].map((a) => { const r = document.querySelector('[data-testid="failure-alert"] [data-action="' + a + '"]').getBoundingClientRect(); return [a, Math.round(r.left), Math.round(r.top)] }))`)

await sweep(import.meta.url, async (s) => {
  await s.resetWith(`plate-empty:${MAX}`)
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ================================================================ the badge counts what is unread (max 99), none at zero
  await s.until(async () => (await badge(s)).n !== null, 'the bell never showed an unread count', 60000)
  const b0 = await badge(s)
  s.check(/^\d+$/.test(b0.n) && Number(b0.n) >= 1 && Number(b0.n) <= 99 && b0.label === `Alerts, ${b0.n}`, `the bell badge reads ${JSON.stringify(b0)}`)

  // ================================================================ the Check-needed alert opens by itself
  await alertOpens(s)
  // ITS BUTTONS NEVER MOVE: where they are the moment it opens is where they are once its recorded pictures have loaded.
  const spotsAtOpen = await buttonSpots(s)
  const loadedAtOpen = await s.eval(`document.querySelectorAll('[data-testid="failure-frames"] img').length`)
  await s.until(() => s.eval(`[...document.querySelectorAll('[data-testid="failure-frames"] img')].some((i) => i.complete && i.naturalWidth > 0)`), 'the alert never showed its recorded pictures', 30000)
  const spotsLoaded = await buttonSpots(s)
  console.log(`  alert buttons at open (${loadedAtOpen} pictures loaded): ${spotsAtOpen}; after the pictures: ${spotsLoaded}`)
  s.check(spotsAtOpen === spotsLoaded, `the alert's buttons moved when its pictures arrived: ${spotsAtOpen} -> ${spotsLoaded}`)
  const a = await s.text({ testid: 'failure-alert' })
  s.check(a.includes('Check needed') && a.includes('SV08 Max') && a.includes(PLATE), `the alert does not say what it is: ${a.slice(0, 200)}`)
  s.check(/First seen \d{1,2}:\d{2}\./.test(a), 'the alert does not say when it first fired')
  s.check(a.includes(BODY), 'the alert does not carry the card body')
  await s.until(() => s.eval(`(() => { const i = document.querySelector('[data-testid="failure-alert"] .rd-cam img'); return !!i && i.complete && i.naturalWidth > 0 })()`), 'the alert shows no recorded frame', 20000)
  await s.until(async () => /Frame from .* ago/.test(await s.text({ testid: 'failure-alert' })), 'the recorded frame does not say when it was taken', 20000)
  // The recorded frame nearest the moment: the frame shown is the one at "First seen" (to the minute).
  await s.shot('failure-alert')

  // Pause and Stop first, beside Open camera, on the alert, the printer's card and the bell.
  const acts = await s.eval(`[...document.querySelectorAll('[data-testid="failure-alert"] [data-action]')].map((b) => b.getAttribute('data-action'))`)
  s.check(acts[0] === 'pause' && acts[1] === 'stop' && acts.includes('open_camera') && acts.includes('its_fine'), `the alert's buttons are ${acts}`)

  // Stop asks first, naming what is lost; Keep printing sends nothing.
  let mark = s.commands().length
  await s.click({ css: '[data-testid="failure-alert"] [data-action="stop"]' })
  await s.waitFor({ testid: 'confirm' })
  const q = await s.text({ testid: 'confirm' })
  s.check(/lose|cannot be resumed/i.test(q), `Stop's question does not say what is lost: ${q}`)
  await s.shot('stop-asks')
  await s.click({ testid: 'confirm-no' })
  await s.waitFor({ testid: 'confirm' }, { gone: true })
  await sleep(1500)
  s.check(sentTo(s, mark, MAX, /./).length === 0, 'Keep printing still sent something')
  s.check((await pstate(s, MAX)) === 'printing', 'the SV08 Max stopped after Keep printing')

  // Pause sends once and ends: the printer paused, the alert's work is done.
  await s.watchTexts(['Sending…'])
  mark = s.commands().length
  await s.click({ css: '[data-testid="failure-alert"] [data-action="pause"]' })
  await s.until(async () => (await pstate(s, MAX)) === 'paused', 'the SV08 Max never paused')
  await s.until(async () => (await s.count({ testid: 'failure-alert' })) === 0 || (await s.count({ css: '[data-testid="failure-alert"] [data-ending]' })) > 0, 'the alert neither ended its press nor closed')
  s.check(sentTo(s, mark, MAX, /PAUSE/).length === 1, `Pause reached the printer ${sentTo(s, mark, MAX, /PAUSE/).length} times`)
  s.check(await s.saw('Sending…'), 'Pause never said Sending…')
  const ending = await s.eval(`document.querySelector('[data-testid="failure-alert"] [data-ending]')?.getAttribute('data-ending') ?? null`)
  console.log(`  pause from the alert: ending ${ending ?? '(alert closed: the card is now "paused")'}`)
  await s.shot('paused-from-alert')

  // Resume from the printer's card: the plate still looks empty, the same card comes back, the alert does NOT reopen.
  await s.waitFor({ css: within(MAX, '[data-action="resume"]') }, { timeout: 20000 })
  await s.click({ css: within(MAX, '[data-action="resume"]') })
  await s.until(async () => (await pstate(s, MAX)) === 'printing', 'the SV08 Max never resumed')
  await s.until(() => s.eval(`[...document.querySelectorAll(${JSON.stringify(card(MAX))})].some((c) => c.innerText.includes(${JSON.stringify(PLATE)}))`), 'the plate card did not come back on the printer', 120000)
  await sleep(8000)
  s.check((await s.count({ testid: 'failure-alert' })) === 0, 'the alert opened a second time for the same card')
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: 'jobs-board' })
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await sleep(6000)
  s.check((await s.count({ testid: 'failure-alert' })) === 0, 'the alert opened again after going to Jobs and back')

  // The card on the printer and in the bell: Pause and Stop beside Open camera.
  const cardActs = await s.eval(`[...document.querySelectorAll(${JSON.stringify(within(MAX, '[data-action]'))})].map((b) => b.getAttribute('data-action'))`)
  s.check(['pause', 'stop', 'open_camera'].every((x) => cardActs.includes(x)), `the printer's plate card buttons: ${cardActs}`)
  await s.click({ testid: 'bell' })
  await s.waitFor({ testid: 'bell-popover' })
  const bellCard = `[data-testid^="bell-card-${MAX}|plate_empty"]`
  await s.waitFor({ css: bellCard })
  const bellActs = await s.eval(`[...document.querySelectorAll('${bellCard} [data-action]')].map((b) => b.getAttribute('data-action'))`)
  s.check(['pause', 'stop', 'open_camera'].every((x) => bellActs.includes(x)), `the bell's plate row buttons: ${bellActs}`)
  await s.shot('bell-plate-row')
  s.covers('user.safe.empty-plate-pause-stop')
  console.log('== bell', (await s.text({ testid: 'bell-popover' })).slice(0, 3000))
  console.log('== bell ids', await s.eval(`[...document.querySelectorAll('[data-testid="bell-popover"] [data-testid]')].map((e) => e.getAttribute('data-testid')).join(' ')`))
  await s.click({ testid: 'bell' })

  // ================================================================ a new session: Close leaves the card on the printer
  await s.reload()
  await alertOpens(s)
  await s.shot('alert-before-close')
  const xBox = await s.box({ testid: 'failure-close' })
  const topAtX = await s.eval(`(() => { const e = document.elementFromPoint(${(xBox.left + xBox.right) / 2}, ${(xBox.top + xBox.bottom) / 2}); return e ? (e.getAttribute('data-testid') || e.closest('[data-testid]')?.getAttribute('data-testid') || e.tagName) : null })()`)
  console.log(`  element under the alert's X: ${topAtX}`)
  await s.click({ testid: 'failure-close' })
  await s.waitFor({ testid: 'failure-alert' }, { gone: true })
  s.check(await s.eval(`[...document.querySelectorAll(${JSON.stringify(card(MAX))})].some((c) => c.innerText.includes(${JSON.stringify(PLATE)}))`), 'Close took the card off the printer')
  s.covers('mac.failure.alert')

  // ================================================================ Open camera: the full camera for that printer, the alert closed
  await s.reload()
  await alertOpens(s)
  await s.click({ css: '[data-testid="failure-alert"] [data-action="open_camera"]' })
  await s.waitFor({ testid: 'camera-screen' })
  s.check((await s.count({ testid: 'failure-alert' })) === 0, 'the alert stayed open over the camera')
  s.check((await s.text({ css: '[data-testid="camera-screen"] .rd-tt' })).includes('SV08 Max'), 'Open camera opened another printer')
  await s.shot('alert-open-camera')
  await s.click({ testid: 'close-camera' })
  await s.waitFor({ testid: 'printers-home' })
  s.covers('mac.failure.look')

  // ================================================================ It's fine: the card goes, the bell keeps it with Undo
  await s.reload()
  await alertOpens(s)
  await s.click({ css: '[data-testid="failure-alert"] [data-action="its_fine"]' })
  await s.waitFor({ testid: 'failure-alert' }, { gone: true })
  await s.until(() => s.eval(`![...document.querySelectorAll(${JSON.stringify(card(MAX))})].some((c) => c.innerText.includes(${JSON.stringify(PLATE)}))`), "It's fine left the card on the printer")
  const plateCards = async () => {
    const o = await s.hub('GET', '/v1/overview')
    const p = (o.json?.printers ?? []).find((x) => x.id === MAX)
    return (p?.cards ?? []).filter((c) => c.kind === 'plate_empty').length
  }
  await s.until(async () => (await plateCards()) === 0, "the hub still shows the plate card after It's fine (it was not told)")
  await s.click({ testid: 'bell' })
  const fine = `[data-testid="bell-fine-${MAX}|plate-empty"]`
  await s.waitFor({ css: fine })
  s.check((await s.text({ css: fine })).includes('You said it’s fine'), "the bell row does not say It's fine")
  await s.shot('bell-its-fine')
  // Look again opens that printer's CAMERA, closing the bell: not a dead end.
  await s.click({ text: 'Look again', within: fine })
  await s.waitFor({ testid: 'bell-popover' }, { gone: true })
  await s.waitFor({ testid: 'camera-screen' }, { timeout: 20000 })
  s.check((await s.text({ css: '[data-testid="camera-screen"] .rd-tt' })).includes('SV08 Max'), 'Look again opened another camera')
  await s.shot('look-again-camera')
  await s.click({ testid: 'close-camera' })
  await s.waitFor({ testid: 'camera-screen' }, { gone: true })
  await s.click({ testid: 'bell' })
  await s.waitFor({ css: fine })
  await s.click({ css: `${fine} [data-testid="bell-undo"]` })
  try {
    await s.until(async () => (await s.count({ css: fine })) === 0, 'Undo did not bring the alert back')
  } catch (e) {
    console.log(`  the It's fine row after Undo: ${await s.text({ css: fine }).catch(() => '(gone)')}; hub overview plate cards: ${await plateCards()}`)
    throw e
  }
  await s.click({ testid: 'bell' })
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.until(() => s.eval(`[...document.querySelectorAll(${JSON.stringify(card(MAX))})].some((c) => c.innerText.includes(${JSON.stringify(PLATE)}))`), 'after Undo the card is not back on the printer', 30000)

  // ================================================================ Stop from the alert: asks, Yes sends the cancel
  await s.reload()
  await alertOpens(s)
  mark = s.commands().length
  await s.click({ css: '[data-testid="failure-alert"] [data-action="stop"]' })
  await s.waitFor({ testid: 'confirm' })
  await s.click({ testid: 'confirm-yes' })
  await s.until(async () => ['cancelled', 'standby', 'complete'].includes(await pstate(s, MAX)), 'the SV08 Max never stopped after Yes')
  s.check(sentTo(s, mark, MAX, /CANCEL/).length >= 1, 'Yes did not send a cancel')
  await s.shot('stopped-from-alert')
  s.covers('mac.failure.pause-stop')

  // ================================================================ THE BELL
  const statusRank = { Open: 0, 'Seen, not fixed': 1, 'It’s fine': 2, Dismissed: 2, Fixed: 3, Earlier: 4 }
  const openBell = async () => {
    if ((await s.count({ testid: 'bell-popover' })) === 0) await s.click({ testid: 'bell' })
    await s.waitFor({ testid: 'bell-popover' })
    await s.settle()
  }
  const closeBell = async () => {
    if ((await s.count({ testid: 'bell-popover' })) > 0) await s.click({ testid: 'bell' })
    await s.waitFor({ testid: 'bell-popover' }, { gone: true })
  }
  await openBell()
  // Opening it reads what it shows: the badge goes, and the rows stay (unread is separate from Clear).
  await s.until(async () => (await badge(s)).n === null && (await badge(s)).label === 'Alerts', 'the badge did not go once the bell was read', 20000)
  const rowsAfterRead = await s.count({ css: '[data-testid="bell-popover"] [data-testid^="bell-row-"], [data-testid="bell-popover"] [data-testid^="bell-card-"]' })
  s.check(rowsAfterRead > 0, 'reading the bell emptied it')
  await sleep(6000) // one more poll: read feed rows the printer still reports are now "Seen, not fixed"
  const statuses = await s.eval(`[...document.querySelectorAll('[data-testid="bell-popover"] [data-testid="bell-status"]')].map((e) => e.textContent)`)
  const ranks = statuses.map((t) => statusRank[t])
  s.check(ranks.every((r) => r !== undefined), `unknown statuses ${statuses}`)
  s.check(ranks.every((r, i) => i === 0 || ranks[i - 1] <= r), `rows are not ordered Open, Seen not fixed, Fixed, Earlier: ${statuses.join(', ')}`)
  s.check(statuses.includes('Open') && statuses.includes('Seen, not fixed'), `the bell has no Open and Seen rows to order: ${statuses.join(', ')}`)
  // An open row: title, time, body and the SAME hub buttons as on the printer's card (the Ender's heater fault).
  const ender = '[data-testid^="bell-card-ender-loft|heater_fault"]'
  const enderText = await s.text({ css: ender })
  s.check(/Heater fault on Ender/.test(enderText) && /\d{1,2}:\d{2}/.test(enderText) && /NOT restarted/.test(enderText), `the Ender's bell row lacks title, time or body: ${enderText}`)
  const bellButtons = await s.eval(`[...document.querySelectorAll('${ender} [data-action]')].map((b) => b.getAttribute('data-action')).join()`)
  const cardButtons = await s.eval(`[...document.querySelectorAll(${JSON.stringify(within('ender-loft', '[data-action]'))})].map((b) => b.getAttribute('data-action')).join()`)
  s.check(bellButtons && bellButtons === cardButtons, `the bell row's buttons (${bellButtons}) are not the printer card's (${cardButtons})`)
  // Each alert: category, printer, file, time and what to do.
  const fileRow = '[data-testid^="bell-row-sv08-max|pause-reason"]'
  await s.waitFor({ css: fileRow })
  const fr = await s.text({ css: fileRow })
  s.check(/^SV08 Max: Print paused/.test(fr), `the row does not say its printer and kind: ${fr}`)
  s.check((await s.text({ css: `${fileRow} [data-testid="bell-row-file"]` })).includes('Borealis_dragon'), 'the row does not name the file')
  s.check(/\d{1,2}:\d{2}|now|ago/.test(fr), 'the row has no time')
  s.check((await s.text({ css: `${fileRow} [data-testid="bell-row-advice"]` })).length > 10, 'the row does not say what to do')
  await s.shot('bell-feed')
  s.covers('mac.bell.feed', 'user.alert.notifications-tab')
  // WAVE 3 (c) on a hub that predates it: no row or card has a picture address, so no thumbnail is drawn and no row is broken by the
  // missing one. (A row WITH a picture is proved in the Rust and screen tests; the hub's route is the hub PR's.)
  s.check((await s.count({ testid: 'notice-picture' })) === 0, 'a notice picture was drawn for a hub that sent no picture address')

  // Dismiss hides the row and tells the hub; it waits under Dismissed with Undo, which brings it back while reported.
  const prusa = '[data-testid="bell-row-prusa-shed|offline"]'
  await s.waitFor({ css: prusa })
  s.check((await s.count({ text: 'Dismiss', within: prusa })) === 0, 'an offline printer offers Dismiss, which the hub cannot do')
  // A row the printer goes on reporting (the garage SV08's pause, still paused), so Undo has something to bring back.
  const held = await s.eval(`[...document.querySelectorAll('[data-testid="bell-popover"] [data-testid^="bell-row-sv08-garage|pause-reason"]')].find((r) => [...r.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Dismiss'))?.getAttribute('data-testid')`)
  s.check(held, 'the paused garage SV08 has no bell row with Dismiss')
  s.check((await s.count({ css: '[data-testid$="|push-trouble"][data-testid^="bell-row-"] button' })) === 0 || !(await s.eval(`[...document.querySelectorAll('[data-testid^="bell-row-"][data-testid$="|push-trouble"] button')].some((b) => b.textContent.trim() === 'Dismiss')`)), 'the notifications condition offers a Dismiss the hub cannot do')
  const heldRow = `[data-testid="${held}"]`
  const heldFine = `[data-testid="${held.replace('bell-row-', 'bell-fine-')}"]`
  const [hpid, haid] = held.replace('bell-row-', '').split('|')
  await s.click({ text: 'Dismiss', within: heldRow })
  await s.waitFor({ css: heldFine })
  s.check((await s.count({ css: heldRow })) === 0, 'Dismiss left the row in the list')
  s.check((await s.text({ css: heldFine })).includes('You dismissed this.'), 'the dismissed row does not say so')
  await closeBell()
  await sleep(5500)
  await openBell()
  await sleep(5500)
  s.check((await s.count({ css: heldRow })) === 0, 'the dismissed row came back on the next read')
  await s.click({ css: `${heldFine} [data-testid="bell-undo"]` })
  await s.waitFor({ css: heldRow }, { timeout: 20000 })
  s.check((await s.count({ css: heldFine })) === 0, 'Undo left the Dismissed row')
  // Dismiss again, then a fresh app session (nothing remembered on this Mac): the hub was told, so it stays gone.
  await s.click({ text: 'Dismiss', within: heldRow })
  await s.waitFor({ css: heldFine })
  await s.reload()
  await s.waitFor({ testid: 'printers-home' })
  await openBell()
  await sleep(5500)
  s.check((await s.count({ css: heldRow })) === 0, 'after a restart of the app the dismissed row is back: the hub was not told')
  console.log(`  dismissed through the hub: ${held}`)
  await s.shot('bell-dismiss-undo')

  // Clear error on an error row (the Ender's shutdown): the printer's live error is cleared on the hub and the list refreshes.
  const enderErr = '[data-testid="bell-row-ender-loft|print-error"]'
  await s.waitFor({ css: enderErr })
  s.check((await s.text({ css: enderErr })).includes('Clear this error'), "the Ender's error row has no Clear")
  await s.click({ text: 'Clear this error', within: enderErr })
  await s.until(async () => (await s.count({ css: enderErr })) === 0, 'Clear this error did not clear the row', 20000)
  await sleep(5500)
  s.check((await s.count({ css: enderErr })) === 0, 'the cleared error came back on the next read')
  await s.shot('bell-ender-error-cleared')

  // Clear error: the A1's print fails with an error code; the card's Clear clears the live error on the hub and refreshes.
  await s.workshopControl('/__bambu/failed', { code: 83918935 })
  const a1 = '[data-testid^="bell-card-bambu-a1|error|print-error"]'
  await s.waitFor({ css: a1 }, { timeout: 40000 })
  await s.shot('bell-a1-error')
  const errCard = async () => {
    const o = await s.hub('GET', '/v1/overview')
    return ((o.json?.printers ?? []).find((x) => x.id === 'bambu-a1')?.cards ?? []).find((c) => c.kind === 'error') ?? null
  }
  s.check((await errCard())?.alert_id?.startsWith('print-error'), 'the hub does not hold the A1 error')
  await s.click({ css: `${a1} [data-action="clear"]` })
  await s.until(async () => !String((await errCard())?.alert_id ?? '').startsWith('print-error'), "Clear did not clear the printer's live error on the hub", 20000)
  await s.until(async () => (await s.count({ css: a1 })) === 0, 'the bell did not refresh after Clear', 20000)
  await s.shot('bell-a1-cleared')

  // Row targets and card buttons that navigate close the bell: Open printer, Open camera, Check notifications, Look again.
  await s.click({ text: 'Open printer', within: prusa })
  await s.waitFor({ testid: 'bell-popover' }, { gone: true })
  await s.waitFor({ testid: 'printer-page' })
  await s.until(async () => (await s.text({ testid: 'back-to-printers' }).then(() => s.eval(`document.querySelector('[data-testid="printer-page"] .rd-top').innerText`))).includes('Prusa MK4'), 'Open printer opened another printer')
  await openBell()
  // The garage SV08's run-out pause says why, and offers Load filament (it never says "didn't say why").
  const garage = '[data-testid^="bell-card-sv08-garage"]'
  await s.waitFor({ css: garage })
  const gt = await s.text({ css: garage })
  s.check(/filament ran out|reads no filament|runout|run-out/i.test(gt) && !/didn.t say why/i.test(gt), `the garage SV08's pause does not say it ran out: ${gt}`)
  s.check((await s.count({ css: `${garage} [data-action="load_filament"]` })) === 1, 'the run-out row has no Load filament')
  await s.click({ css: '[data-testid^="bell-card-ender-loft"] [data-action="open_camera"]' })
  await s.waitFor({ testid: 'bell-popover' }, { gone: true })
  await s.waitFor({ testid: 'camera-screen' })
  s.check((await s.text({ css: '[data-testid="camera-screen"] .rd-tt' })).includes('Ender 3 V3'), 'Open camera opened another camera')
  await s.click({ testid: 'close-camera' })
  await openBell()
  await s.click({ css: '[data-testid^="bell-card-"] [data-action="check_notifications"]' })
  await s.waitFor({ testid: 'bell-popover' }, { gone: true })
  await s.until(() => s.eval(`document.querySelector('[data-testid="nav-settings"]').getAttribute('aria-current') === 'true'`), 'Check notifications did not open Settings')
  await s.shot('bell-to-settings')
  s.covers('mac.bell.open-printer')

  // A second click on the bell closes it.
  await openBell()
  await s.click({ testid: 'bell' })
  await s.waitFor({ testid: 'bell-popover' }, { gone: true })

  // A failed read keeps the last list and says there is a problem.
  await openBell()
  const before = await s.count({ css: '[data-testid="bell-popover"] [data-testid^="bell-row-"], [data-testid="bell-popover"] [data-testid^="bell-card-"]' })
  await s.workshopControl('/__hub/down')
  try {
    await s.waitFor({ css: '[data-testid="bell-popover"] .rd-notice.bad' }, { timeout: 30000 })
    const after = await s.count({ css: '[data-testid="bell-popover"] [data-testid^="bell-row-"], [data-testid="bell-popover"] [data-testid^="bell-card-"]' })
    s.check(after === before && after > 0, `the list changed when the read failed (${before} -> ${after})`)
    console.log(`  bell read failed: ${await s.text({ css: '[data-testid="bell-popover"] .rd-notice.bad' })}`)
    await s.shot('bell-read-failed')
    // Clear all while the hub cannot be reached: the refusal is shown in words.
    await s.click({ testid: 'bell-clear-all' })
    await s.until(async () => /\w{4,}/.test((await s.text({ css: '[data-testid="bell-popover"] .rd-notice.bad' })) ?? ''), 'Clear all failed without words')
    await s.shot('bell-clear-all-refused')
  } finally {
    await s.workshopControl('/__hub/up')
  }
  await s.until(async () => (await s.count({ css: '[data-testid="bell-popover"] .rd-notice.bad' })) === 0, 'the problem line stayed after the hub came back', 60000)

  // Clear all shows Clearing, then the hub's alert list is empty.
  // Everything the hub holds goes; only a condition still being reported this minute stays listed (a printer not
  // answering, notifications not reaching the phone): those are true until they stop being true (hub state.py).
  const STANDING = /\|(offline|push-trouble)$/
  const rowIds = () => s.eval(`[...document.querySelectorAll('[data-testid="bell-popover"] [data-testid^="bell-row-"][data-testid*="|"]')].map((r) => r.getAttribute('data-testid'))`)
  const beforeClear = (await rowIds()).filter((id) => !STANDING.test(id))
  s.check(beforeClear.length > 0, 'nothing but standing conditions to clear')
  await s.watchTexts(['Clearing…'])
  await s.waitFor({ testid: 'bell-clear-all' })
  await s.click({ testid: 'bell-clear-all' })
  await s.until(() => s.saw('Clearing…'), 'Clear all never said Clearing…')
  await s.until(async () => (await rowIds()).every((id) => STANDING.test(id)), async () => `Clear all left rows in the list: ${JSON.stringify(await rowIds())}`, 20000)
  await sleep(5500)
  const after = await rowIds()
  s.check(after.every((id) => STANDING.test(id)), `cleared rows came back on the next read: ${JSON.stringify(after.filter((id) => !STANDING.test(id)))}`)
  await s.shot('bell-cleared')
  s.covers('mac.bell.dismiss')
  await closeBell()

  // ================================================================ EVERY ROW CLOSES: queue rows too
  // A queue row opens its detail; Remove takes it off in ONE tap with an Undo, the hub keeping it (same place) until the
  // Undo window passes; after that it is gone from the hub and stays gone after a reload.
  const hubQueue = async () => {
    const j = (await s.hub('GET', '/v1/queue')).json ?? {}
    const list = j.entries ?? j.items
    s.check(Array.isArray(list), `the hub's queue has no entries list: ${Object.keys(j)}`)
    return list.map((e) => ({ id: e.id, name: e.name }))
  }
  const queueBefore = await hubQueue()
  const slipper = queueBefore.find((e) => /Slinky slipper/.test(e.name))
  s.check(slipper, `no Slinky slipper in the hub's queue: ${JSON.stringify(queueBefore)}`)
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: `jobs-next-${slipper.id}` }, { timeout: 30000 })
  await s.click({ testid: `jobs-next-${slipper.id}` })
  await s.waitFor({ testid: 'jobs-entry-detail' })
  s.check((await s.text({ testid: 'jobs-entry-detail' })).includes('Slinky slipper'), 'the queue row did not open its detail')
  await s.click({ testid: 'jobs-manage' })
  await s.waitFor({ testid: `queue-remove-${slipper.id}` }, { timeout: 20000 })
  const removeMs = await s.tapFast({ testid: `queue-remove-${slipper.id}` })
  await s.waitFor({ testid: `queue-remove-${slipper.id}` }, { gone: true, timeout: 2000 })
  await s.waitFor({ testid: `queue-undo-${slipper.id}` })
  s.check((await hubQueue()).some((e) => e.id === slipper.id), 'the hub lost the job before the Undo window passed')
  await s.shot('queue-removed-with-undo')
  await s.click({ testid: `queue-undo-${slipper.id}` })
  await s.waitFor({ testid: `queue-remove-${slipper.id}` })
  await sleep(9000) // past the Undo window: an undone removal must never reach the hub
  const afterUndo = await hubQueue()
  s.check(JSON.stringify(afterUndo.map((e) => e.id)) === JSON.stringify(queueBefore.map((e) => e.id)), `Undo did not leave the job where it was: ${JSON.stringify(afterUndo)}`)
  await s.click({ testid: `queue-remove-${slipper.id}` })
  await s.until(async () => !(await hubQueue()).some((e) => e.id === slipper.id), 'the hub still has the job after the Undo window', 20000)
  await s.waitFor({ testid: `queue-undo-${slipper.id}` }, { gone: true })
  await s.reload()
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: 'jobs-board' })
  await s.settle()
  await sleep(2000)
  s.check((await s.count({ testid: `jobs-next-${slipper.id}` })) === 0, 'the removed job came back after a reload')
  await s.shot('queue-removed-stays-gone')
  console.log(`  queue Remove -> off the screen: ${removeMs} ms`)

  // Marked done where relevant: "Mark as dealt with" on the Ender's card hides it here while its state stands.
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  const enderDealt = within('ender-loft', '[data-action="dealt_with"]')
  await s.waitFor({ css: enderDealt })
  await s.click({ css: enderDealt })
  await s.waitFor({ css: card('ender-loft').split(', ').map((c) => `${c} [data-testid^="card-actions-ender-loft|heater_fault"]`).join(', ') }, { gone: true, timeout: 10000 })
  await openBell()
  s.check((await s.count({ css: '[data-testid^="bell-card-ender-loft|heater_fault"]' })) === 0, 'the card marked dealt with is still open in the bell')
  await closeBell()
  await s.shot('dealt-with')
  s.covers('user.alert.row-closable')

  // An empty list says so: a calm workshop (nothing faulted, paused or offline), its notes cleared. No badge at zero.
  await s.resetWith('calm:workshop')
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await openBell()
  if ((await s.count({ testid: 'bell-clear-all' })) > 0) await s.click({ testid: 'bell-clear-all' })
  await s.waitFor({ testid: 'bell-empty' }, { timeout: 30000 })
  s.check((await s.text({ testid: 'bell-empty' })).startsWith('No alerts'), 'the empty bell does not say so')
  await closeBell()
  await sleep(6000)
  const b1 = await badge(s)
  s.check(b1.n === null && b1.label === 'Alerts', `the badge shows ${JSON.stringify(b1)} with nothing unread`)
  await openBell()
  await s.shot('bell-empty')
  await closeBell()
  s.covers('mac.bell.open')

  const errors = await s.pageErrors()
  if (errors.length) console.log(`  page errors (not failing the run): ${errors.join(' | ')}`)
})
