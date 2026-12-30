// The Queue screen, Lists, Files and the printer's own files on the Mac, against the made-up workshop (docs/ACTIONS.md,
// ## Mac, rows proved by SweepMacQueue). Each row is claimed with covers(...) only after the assertions that prove it.
//
// The queue is reached the way he reaches it: Jobs -> Manage queues. Failed reads are real: the workshop's hub process is
// frozen (SIGSTOP) until the app's 15 s read timeout gives up, then thawed. Dragging uses the page's own HTML5 drag events
// with a frame between lift and drop, because Chrome's headless input does not run a native drag-and-drop session.
//
// Sampled, not exhaustive (each named so nothing pretends): the "old hub" notices cannot be produced by the current hub;
// the Add panel's ready-to-print candidates exist only after Make has prepared a file (a slice), so the panel's empty
// state and the G-code route are proved instead; the tray picker needs a printer that asks for trays (none in the
// workshop does for these jobs).
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { sweep } from './lib.mjs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const MAX = 'sv08-max'
const VORON = 'voron-bench'
const GARAGE = 'sv08-garage'

const invoke = (s, cmd, args = {}) => s.eval(`window.__TAURI_INTERNALS__.invoke(${JSON.stringify(cmd)}, ${JSON.stringify(args)})`)
const hubPid = (s) => Number(readFileSync(join(s.workshopOut, 'hub.pid'), 'utf8').trim())
const freezeHub = (s) => process.kill(hubPid(s), 'SIGSTOP')
const thawHub = (s) => process.kill(hubPid(s), 'SIGCONT')
const bodyText = (s) => s.eval('document.body.innerText')
const READS = new Set(['read', 'pushall', 'get_version', 'accepted'])
const acted = (s, since, printer = null) => s.commands(since).filter((c) => !READS.has(c.effect) && (!printer || c.printer === printer))
const entries = async (s) => (await invoke(s, 'queue_view')).entries
const entryNamed = async (s, name) => (await entries(s)).find((e) => e.name === name)

/** Set a <select> as a person does: pick the option whose text matches. */
async function choose(s, css, optionText) {
  const ok = await s.eval(`(() => {
    const el = document.querySelector(${JSON.stringify(css)}); if (!el) return false
    const o = [...el.options].find((x) => x.text.trim() === ${JSON.stringify(optionText)}); if (!o) return false
    el.focus(); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, o.value)
    el.dispatchEvent(new Event('change', { bubbles: true })); return true })()`)
  s.check(ok, `no option "${optionText}" in ${css}`)
}

const dragOnto = async (s, fromCss, toCss) => {
  const ok = await s.eval(`(() => {
    const a = document.querySelector(${JSON.stringify(fromCss)}), b = document.querySelector(${JSON.stringify(toCss)})
    if (!a || !b) return false
    window.__dt = new DataTransfer()
    a.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: window.__dt }))
    return true })()`)
  if (!ok) return false
  await sleep(150)
  return s.eval(`(() => {
    const a = document.querySelector(${JSON.stringify(fromCss)}), b = document.querySelector(${JSON.stringify(toCss)})
    const fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: window.__dt }))
    fire(b, 'dragenter'); fire(b, 'dragover')
    return new Promise((r) => setTimeout(() => { fire(b, 'drop'); if (a) fire(a, 'dragend'); r(true) }, 100)) })()`)
}

/** Press `spec` until `done()` is true: the screens re-read every few seconds and a row can move between being found and
 *  being pressed. A press that landed is never repeated (done() is checked first). */
async function pressUntil(s, spec, done, why, timeout = 20000) {
  await s.click(spec)
  await s.until(async () => {
    if (await done()) return true
    await sleep(400)
    if (await done()) return true
    if ((await s.count(spec)) > 0) await s.click(spec)
    return false
  }, why, timeout)
}

/** Make's home, from wherever Make was left (it keeps its sub-screen): the sidebar, then its own Back. */
async function makeHome(s) {
  await s.click({ testid: 'nav-make' })
  for (let i = 0; i < 6 && (await s.count({ testid: 'make-home' })) === 0; i++) {
    if ((await s.count({ testid: 'mp-back' })) > 0) await s.click({ testid: 'mp-back' })
    else if ((await s.count({ testid: 'make-back' })) > 0) await s.click({ testid: 'make-back' })
    else await sleep(300)
    await sleep(200)
  }
  await s.waitFor({ testid: 'make-home' })
}

/** The queue screen, as he opens it: Jobs -> Manage queues. */
async function openQueue(s) {
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ css: '[data-testid="jobs-manage"], [data-testid="queue-add-file-open"]' })
  if ((await s.count({ testid: 'queue-add-file-open' })) === 0) await s.click({ testid: 'jobs-manage' })
  await s.waitFor({ testid: 'queue-add-file-open' })
}

/** Add a G-code from the PrinterPilot folder on the queue screen, saying which printer it was made for. */
async function addGcode(s, file, madeFor) {
  await s.click({ testid: 'queue-add-file-open' })
  await s.waitFor({ testid: 'queue-add-file' })
  await s.click({ testid: 'queue-choose-file' })
  await s.click({ testid: 'mac-place-printerpilot' })
  await s.click({ testid: `mac-row-${file}` })
  await s.waitFor({ testid: `gcode-made-for-${madeFor}` })
  await s.click({ testid: `gcode-made-for-${madeFor}` })
}


/** The screens re-read every few seconds, so an element can be found and then replaced before it is scrolled to. A click
 *  that meets that race is simply made again on the new element (proposed for lib.mjs's center()). */
function steadyClicks(s) {
  const once = s.click.bind(s)
  s.click = async (spec) => {
    for (let i = 0; ; i++) {
      try {
        return await once(spec)
      } catch (e) {
        if (i < 3 && /of null \(reading '(scrollIntoView|getBoundingClientRect)'\)/.test(String(e?.message))) {
          await sleep(150)
          continue
        }
        throw e
      }
    }
  }
}

await sweep(import.meta.url, async (s) => {
  steadyClicks(s)
  const t0 = Date.now()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await openQueue(s)
  await s.settle()

  // =========================================================== mac.queue.screen
  const v0 = await invoke(s, 'queue_view')
  const named = v0.queues.filter((q) => q.id !== '')
  for (const q of named) await s.waitFor({ testid: `queue-section-${q.id}` })
  let t = await bodyText(s)
  s.check(/3 jobs/.test(t), 'the queue header does not count its 3 jobs')
  s.check(/Prints on SV08 Max/.test(t) && /Prints on any printer that can take it/.test(t), 'the rows do not say which printers each queue feeds')
  const emptyQ = named.find((q) => q.entryIds.length === 0)
  s.check(/Nothing in this queue yet/.test(await s.text({ testid: `queue-section-empty-${emptyQ.id}` })), 'an empty queue does not say so')
  await s.shot('queue')
  // Manage: add, order, edit and delete queues.
  await s.click({ testid: 'queue-manage-toggle' })
  await s.waitFor({ testid: 'queue-manage' })
  s.check((await s.text({ testid: 'queue-manage-toggle' })) === 'Done managing', 'the toggle does not read Done managing while open')
  s.check(await s.eval(`document.querySelector('[data-testid="manage-new-add"]').disabled`), 'Add queue is enabled with no name')
  await s.type({ testid: 'manage-new-name' }, 'Christmas gifts')
  await s.waitFor({ css: '[aria-label="Printers the new queue feeds"] label' })
  const boxIndex = (fieldset, name) => s.eval(`[...document.querySelectorAll('[aria-label="${fieldset}"] label')].findIndex((l) => l.innerText.trim() === ${JSON.stringify(name)})`)
  await s.until(async () => (await boxIndex('Printers the new queue feeds', 'Voron 2.4 (bench)')) >= 0, 'the new queue form never listed the Voron')
  await s.click({ css: '[aria-label="Printers the new queue feeds"] label input', index: await boxIndex('Printers the new queue feeds', 'Voron 2.4 (bench)') })
  await s.click({ testid: 'manage-new-add' })
  const gifts = await s.until(async () => (await invoke(s, 'queue_view')).queues.find((q) => q.name === 'Christmas gifts'), 'Add queue did not create the queue')
  s.check(JSON.stringify(gifts.printerIds) === JSON.stringify([VORON]), `the new queue is not linked to the Voron: ${gifts.printerIds}`)
  await s.waitFor({ testid: `manage-${gifts.id}` })
  await s.waitFor({ testid: `queue-section-${gifts.id}` })
  // Order: the new queue is last; its down arrow is disabled, up moves it.
  const order = async () => (await invoke(s, 'queue_view')).queues.filter((q) => q.id !== '').map((q) => q.id)
  const o1 = await order()
  s.check(await s.eval(`document.querySelector('[aria-label="Move queue Christmas gifts down"]').disabled`) === (o1.at(-1) === gifts.id), 'the last queue\'s down arrow is not disabled')
  await s.click({ label: 'Move queue Christmas gifts up' })
  await s.until(async () => (await order()).indexOf(gifts.id) === o1.indexOf(gifts.id) - 1, 'Move queue up did not change its priority')
  // Edit: rename it.
  await s.click({ testid: `manage-edit-${gifts.id}` })
  await s.type({ testid: `manage-name-${gifts.id}` }, 'Fair stock')
  await s.click({ testid: `manage-save-${gifts.id}` })
  await s.until(async () => (await invoke(s, 'queue_view')).queues.find((q) => q.id === gifts.id)?.name === 'Fair stock', 'Rename did not rename the queue')
  await s.waitFor({ text: 'Fair stock' })
  await s.shot('manage-queues')
  // A failed read keeps the list and says so; Try again re-reads.
  freezeHub(s)
  try {
    await s.waitForText('What is below is the last answer your hub sent.', { timeout: 45000 })
    s.check((await s.count({ css: '[data-testid^="queue-section-"]' })) > 0, 'the last list did not stay on screen after a failed read')
    await s.shot('queue-stale')
    // Pressed while the hub is still silent, so the app's own next read cannot clear the banner first.
    await s.click({ testid: 'queue-retry-stale' })
  } finally {
    thawHub(s)
  }
  await s.until(async () => !(await bodyText(s)).includes('What is below is the last answer'), 'Try again did not clear the failed-read notice', 30000)
  // Delete (it is empty, so it just asks).
  await s.click({ testid: `manage-delete-${gifts.id}` })
  await s.waitFor({ testid: `manage-delete-panel-${gifts.id}` })
  s.check(/Delete Fair stock\? It has no jobs in it\./.test(await s.text({ testid: `manage-delete-panel-${gifts.id}` })), 'deleting an empty queue does not ask plainly')
  await s.click({ testid: `manage-confirm-delete-${gifts.id}` })
  await s.until(async () => !(await invoke(s, 'queue_view')).queues.some((q) => q.id === gifts.id), 'Delete did not delete the queue')
  await s.waitFor({ testid: `queue-section-${gifts.id}` }, { gone: true })
  await s.click({ testid: 'queue-manage-toggle' })
  s.covers('mac.queue.screen')

  // =========================================================== user.queue.row-says-why
  for (const e of (await entries(s)).filter((x) => x.startable)) {
    const why = await s.text({ testid: `queue-blocked-${e.id}` })
    // An explanation may follow (real-maker check: why the free printers are passed over).
    s.check(/^Can't start yet: .+ is printing\.( .+)?$/.test(why), `a waiting job does not say why it can't start: "${why}"`)
  }
  // A job for the PAUSED garage SV08 and one for the OFFLINE Prusa each say why on the row (queue screen and Jobs board).
  const before3 = (await entries(s)).length
  await addGcode(s, 'Spring_newt_print_in_place_SV08Max.gcode', GARAGE)
  await s.waitFor({ testid: 'queue-added' }, { timeout: 30000 })
  await addGcode(s, 'Spring_newt_print_in_place_SV08Max.gcode', 'prusa-shed')
  await s.waitFor({ testid: 'gcode-review' }, { timeout: 30000 })
  await s.click({ testid: 'gcode-add-anyway' })
  await s.until(async () => (await entries(s)).length === before3 + 2, 'the jobs for the garage SV08 and the Prusa were not both added')
  const garageJob = (await entries(s)).find((e) => e.preparedForPrinterId === GARAGE)
  const prusaJob = (await entries(s)).find((e) => e.preparedForPrinterId === 'prusa-shed')
  s.check(!!garageJob && !!prusaJob, 'the garage and Prusa jobs are not in the queue as prepared for them')
  const whyOf = async (id) => (await s.count({ testid: `queue-blocked-${id}` })) ? s.text({ testid: `queue-blocked-${id}` }) : ''
  let wg = '', wp = ''
  await s.until(async () => /^Can't start yet: SV08 \(garage\) is paused/.test((wg = await whyOf(garageJob.id))), "the garage job's row does not say the printer is paused")
  await s.until(async () => /^Can't start yet: Prusa MK4 \(shed\) is (off|offline|not reachable|not connected)/i.test((wp = await whyOf(prusaJob.id))), "the Prusa job's row does not say the printer is offline")
  console.log(`  garage row: "${wg}" | prusa row: "${wp}"`)
  await s.shot('row-says-why')
  await s.click({ testid: 'jobs-back' })
  await s.until(async () => /can't start yet: SV08 \(garage\) is paused/i.test(await s.text({ testid: `jobs-line-${garageJob.id}` })), 'the Jobs board row for the garage job does not say why')
  await s.until(async () => /can't start yet: Prusa MK4 \(shed\)/i.test(await s.text({ testid: `jobs-line-${prusaJob.id}` })), 'the Jobs board row for the Prusa job does not say why')
  s.covers('user.queue.row-says-why')
  for (const e of [garageJob, prusaJob]) await invoke(s, 'queue_remove_entry', { entryId: e.id })
  await openQueue(s)

  // =========================================================== mac.queue.add + user.queue.upload-to-busy-printer
  // The panel: Home with Choose a file and the ready-to-print list (empty here, and it says so). Close closes it.
  await s.click({ testid: 'queue-add-file-open' })
  await s.waitFor({ testid: 'queue-add-file' })
  s.check(await s.eval(`document.querySelector('[data-testid="queue-add-file-open"]').getAttribute('aria-expanded')`) === 'true', 'Add a file is not marked open')
  s.check((await s.text({ testid: 'queue-add-empty' })).length > 10, 'the empty ready-to-print list does not say so')
  await s.click({ testid: 'queue-add-close' })
  await s.waitFor({ testid: 'queue-add-file' }, { gone: true })
  // A clean file for the BUSY SV08 Max: one press of its printer adds it at once, with no idle or filament warning.
  let mark = s.commands().length
  await addGcode(s, 'Slinky_slipper_v2_SV08Max.gcode', MAX)
  await s.waitFor({ testid: 'queue-added' }, { timeout: 30000 })
  const addedNote = await s.text({ testid: 'queue-added' })
  s.check(/^Added Slinky_slipper_v2_SV08Max\.gcode to the queue for SV08 Max\.$/.test(addedNote), `the added note does not say what was added: "${addedNote}"`)
  s.check(!/idle|filament|warning|busy/i.test(addedNote), `adding to a busy printer warned: "${addedNote}"`)
  s.check(!!(await entryNamed(s, 'Slinky_slipper_v2_SV08Max.gcode')), 'the slipper was not added to the hub queue')
  s.check(acted(s, mark).length === 0, 'adding to the queue sent something to a printer')
  await s.shot('added-to-busy')
  s.covers('user.queue.upload-to-busy-printer')
  // A file made for another printer: the review shows the hub's findings and needs Add it anyway; Choose another goes back.
  await addGcode(s, 'Spring_newt_print_in_place_SV08Max.gcode', VORON)
  await s.waitFor({ testid: 'gcode-review' }, { timeout: 30000 })
  const review = await s.text({ testid: 'gcode-review' })
  s.check(/prepared for Sovol SV08 MAX/.test(review) && /Voron 2\.4 \(bench\)/.test(review), `the review does not show the hub's findings: "${review}"`)
  await s.click({ testid: 'gcode-choose-another' })
  await s.waitFor({ testid: `gcode-made-for-${VORON}` })
  await s.click({ testid: `gcode-made-for-${VORON}` })
  await s.waitFor({ testid: 'gcode-review' }, { timeout: 30000 })
  await s.shot('check-before-send')
  await s.click({ testid: 'gcode-add-anyway' })
  await s.waitFor({ testid: 'queue-added' }, { timeout: 30000 })
  const newt = await s.until(() => entryNamed(s, 'Spring_newt_print_in_place_SV08Max.gcode'), 'Add it anyway did not add the newt')
  // A file the hub refuses (its bed is 35 C, dropped in his folder): the failure says what failed.
  const folder = join(s.workshopOut, 'hub', 'folder')
  const warm = readFileSync(join(folder, 'Slinky_slipper_v2_SV08Max.gcode'), 'utf8')
  writeFileSync(join(folder, 'Cold_bed_slipper_SV08Max.gcode'), warm.replace(/M1[49]0 S\d+/g, (m) => m.replace(/S\d+/, 'S35')).replace(/(bed_temperature|hot_plate_temp) = \d+/g, '$1 = 35'))
  await addGcode(s, 'Cold_bed_slipper_SV08Max.gcode', MAX)
  await s.waitForText(/heats the bed to only 35°C/, { timeout: 30000 })
  s.check(!(await entryNamed(s, 'Cold_bed_slipper_SV08Max.gcode')), 'a 35 C file reached the queue')
  await s.shot('add-refused-cold-bed')
  await s.click({ testid: 'queue-add-file-open' })
  s.covers('mac.queue.add')

  // =========================================================== mac.queue.ready + user.queue.check-before-send + never-skips
  // The idle Voron is offered the newt: a Ready card with Start. Start meets the hub's stop, which is shown; Send anyway
  // replaces Start only then. A second job for the Voron waits behind it and says so: the queue never skips.
  await s.waitFor({ testid: `queue-ready-${newt.id}` }, { timeout: 30000 })
  s.check((await s.count({ testid: `queue-send-anyway-${newt.id}` })) === 0, 'Send anyway shows before any refusal')
  mark = s.commands().length
  await s.click({ testid: `queue-start-${newt.id}` })
  await s.waitFor({ testid: `queue-stops-${newt.id}` }, { timeout: 30000 })
  const stops = await s.text({ testid: `queue-ready-${newt.id}` })
  s.check(/SV08 MAX|prepared for/i.test(stops), `the Ready card does not show the hub's stop: "${stops}"`)
  await s.waitFor({ testid: `queue-send-anyway-${newt.id}` })
  s.check((await s.count({ testid: `queue-start-${newt.id}` })) === 0, 'Start still shows beside Send anyway')
  s.check(acted(s, mark, VORON).length === 0, 'a refused Start sent something to the Voron')
  await s.shot('ready-refused')
  s.covers('user.queue.check-before-send')
  // Never skips: the Jobs board shows the refused head with its reason, its fix and Remove; nothing behind starts.
  await s.click({ testid: 'jobs-back' })
  await s.waitFor({ testid: `jobs-stuck-${newt.id}` }, { timeout: 20000 })
  const stuck = await s.text({ testid: `jobs-line-${newt.id}` })
  s.check(/SV08 MAX|prepared for|EXCLUDE_OBJECT/i.test(stuck), `the stuck row does not show the reason: "${stuck}"`)
  await s.waitFor({ testid: `jobs-fix-${newt.id}` })
  await s.waitFor({ testid: `jobs-remove-${newt.id}` })
  s.check(!(await s.eval(`[...document.querySelectorAll('[data-testid^="jobs-group-"] button')].some((b) => /skip/i.test(b.innerText))`)), 'the Jobs board offers to skip the stuck job')
  await s.shot('never-skips')
  s.covers('user.queue.never-skips')
  // Its fix is Try again (the queue's own Start, every check again): refused again, still stuck, nothing sent. Then Remove.
  const starts = await s.eval(`window.__sweep.calls.filter((c) => c.cmd === 'queue_start_entry').length`)
  await s.click({ testid: `jobs-fix-${newt.id}` })
  await s.until(async () => (await s.eval(`window.__sweep.calls.filter((c) => c.cmd === 'queue_start_entry').length`)) > starts, 'Try again did not ask the hub to start the job again')
  await s.waitFor({ testid: `jobs-stuck-${newt.id}` })
  s.check(acted(s, mark, VORON).length === 0, 'Try again on the refused job sent something to the Voron')
  await s.click({ testid: `jobs-remove-${newt.id}` })
  await s.until(async () => !(await entryNamed(s, 'Spring_newt_print_in_place_SV08Max.gcode')), 'Remove did not take the refused job out')
  await s.click({ testid: 'jobs-manage' })
  await s.waitFor({ testid: 'queue-add-file-open' })

  // =========================================================== mac.queue.row
  const slipper = await entryNamed(s, 'Slinky slipper')
  const extra = await entryNamed(s, 'Slinky_slipper_v2_SV08Max.gcode')
  // Picture: opens the model in 3D.
  await s.click({ css: `[data-testid="queue-entry-${slipper.id}"] [data-testid="file-picture"]` })
  await s.waitFor({ label: '3D view' }, { timeout: 20000 })
  await s.shot('row-picture-3d')
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ label: '3D view' }, { gone: true })
  // Move: the SV08 Max queue holds the slipper and (when the queue put it there) not the extra; the All printers queue
  // holds the extra. Up is disabled at the top.
  s.check(await s.eval(`document.querySelector('[aria-label="Move Slinky slipper up"]').disabled`), 'Move up is enabled on the first job')
  // Move to another queue: the slipper goes to All printers.
  await s.click({ testid: 'queue-manage-toggle' })
  await choose(s, `[data-testid="queue-move-to-${slipper.id}"]`, 'All printers')
  const allQ = (await invoke(s, 'queue_view')).queues.find((q) => q.name === 'All printers')
  await s.until(async () => (await entryNamed(s, 'Slinky slipper')).queueId === allQ.id, 'Move to All printers did not move the job')
  // Now All printers has several jobs: down then up steps one place; drag on a job of the same queue puts it there.
  const allIds = async () => (await invoke(s, 'queue_view')).queues.find((q) => q.id === allQ.id).entryIds
  const before = await allIds()
  const firstName = (await entries(s)).find((e) => e.id === before[0]).name
  await s.click({ label: `Move ${firstName} down` })
  await s.until(async () => (await allIds())[1] === before[0], 'Move down did not step the job one place')
  await s.click({ label: `Move ${firstName} up` })
  await s.until(async () => (await allIds())[0] === before[0], 'Move up did not step the job back')
  const last = (await allIds()).at(-1)
  s.check(await dragOnto(s, `[data-testid="queue-entry-${last}"]`, `[data-testid="queue-entry-${before[0]}"]`), 'the queue rows to drag were not found')
  await s.until(async () => (await allIds())[0] === last, 'dropping the last job on the first did not put it first')
  // Rename (Enter saves); a long name keeps its beginning visible (user.ui.printer-names-version-first, below).
  const longName = 'v2.3_Slinky_slipper_with_a_hanging_loop_and_a_very_long_name_that_cannot_fit_on_one_row_at_all.gcode'
  await s.click({ testid: `queue-rename-${extra.id}` })
  await s.type({ testid: `queue-rename-input-${extra.id}` }, longName)
  await s.key('Enter')
  await s.until(async () => (await entries(s)).find((e) => e.id === extra.id)?.name === longName, 'Rename did not rename the job')
  // Remove (one tap, with Undo, never a question): the row leaves the screen at once and Undo is offered; the hub is told only
  // after the Undo window. Undo brings it back and nothing reached the hub; Remove again and wait out the window, and the hub's
  // queue no longer has it.
  const rowShown = async () => (await s.count({ testid: `queue-remove-${slipper.id}` })) > 0
  await s.click({ testid: `queue-remove-${slipper.id}` })
  await s.until(async () => !(await rowShown()), 'Remove did not take the job off the screen at once', 2000)
  s.check(!(await bodyText(s)).includes('out of the queue?'), 'Remove asked a question instead of offering Undo')
  await s.waitFor({ testid: `queue-undo-${slipper.id}` })
  s.check(!!(await entryNamed(s, 'Slinky slipper')), 'the hub lost the job before the Undo window passed')
  await s.click({ testid: `queue-undo-${slipper.id}` })
  await s.until(rowShown, 'Undo did not bring the job back')
  await sleep(9000) // past the Undo window: an undone removal must never reach the hub
  s.check(!!(await entryNamed(s, 'Slinky slipper')), 'Undo did not keep the job on the hub')
  await s.click({ testid: `queue-remove-${slipper.id}` })
  await s.until(async () => !(await entryNamed(s, 'Slinky slipper')), 'Remove did not take the job out of the hub queue after the Undo window', 20000)
  await s.waitFor({ testid: `queue-undo-${slipper.id}` }, { gone: true })
  s.check(!(await rowShown()), 'the removed job came back on the screen')
  await s.shot('rows-changed')
  // Prepare / Cancel prepare: a Library model queued "not prepared yet" (from a list's Queue this, below) has Prepare.
  s.covers('mac.queue.row')

  // =========================================================== user.ui.printer-names-version-first
  const shows = async (css) => s.eval(`(() => {
    const el = [...document.querySelectorAll(${JSON.stringify(css)})].find((e) => e.innerText.startsWith('v2.3_'))
    if (!el) return 'missing'
    const node = [...el.childNodes].find((n) => n.nodeType === 3) ?? el.firstChild
    const r = document.createRange(); r.setStart(node, 0); r.setEnd(node, 5)
    const a = r.getBoundingClientRect(), b = el.getBoundingClientRect()
    return a.width > 0 && a.left >= b.left - 1 && a.right <= b.right + 1 ? 'visible' : 'cut'
  })()`)
  s.check((await shows(`[data-testid="queue-entry-${extra.id}"] .pp-body-medium`)) === 'visible', 'the long job name does not show its leading "v2.3_" on the queue')
  await s.click({ testid: 'jobs-back' })
  await s.waitFor({ testid: `jobs-next-${extra.id}` })
  let seen = null
  await s.until(async () => (seen = await shows(`[data-testid="jobs-next-${extra.id}"] .ti`)) === 'visible', `the long job name does not show its leading "v2.3_" on the Jobs board (${seen})`)
  await s.shot('long-name')
  s.covers('user.ui.printer-names-version-first')

  // =========================================================== mac.lists.manage (the Models screen's Lists)
  await makeHome(s)
  await s.click({ testid: 'make-all-models' })
  await s.waitFor({ testid: 'lists' }, { timeout: 20000 })
  const lv = async () => invoke(s, 'lists_view')
  let lists = await lv()
  const fair = lists.lists.find((l) => l.name === 'Christmas fair')
  const kids = lists.lists.find((l) => l.name === 'For the kids')
  await s.click({ testid: `list-tab-${kids.id}` })
  await s.waitFor({ testid: `list-${kids.id}` })
  // Create, then rename (Enter), move, empty state, delete.
  await s.type({ testid: 'lists-new-name' }, 'Teacher presents')
  await s.click({ testid: 'lists-new' })
  const teach = await s.until(async () => (await lv()).lists.find((l) => l.name === 'Teacher presents'), 'Create list did not create it')
  await s.waitFor({ testid: `list-${teach.id}` })
  s.check((await s.text({ testid: 'list-empty' })).length > 10, 'an empty list does not say what to use to add to it')
  await s.click({ testid: 'list-rename' })
  await s.type({ testid: 'list-rename-input' }, 'Teacher gifts')
  await s.key('Enter')
  await s.until(async () => (await lv()).lists.some((l) => l.id === teach.id && l.name === 'Teacher gifts'), 'Rename did not rename the list')
  const pos = async () => (await lv()).lists.findIndex((l) => l.id === teach.id)
  const p0 = await pos()
  await s.click({ label: 'Move list Teacher gifts earlier' })
  await s.until(async () => (await pos()) === p0 - 1, 'Move list earlier did not move it')
  await s.click({ testid: 'list-delete' })
  await s.waitFor({ testid: 'list-delete-question' })
  await s.click({ testid: 'list-delete-no' })
  await s.waitFor({ testid: 'list-delete-question' }, { gone: true })
  s.check((await lv()).lists.some((l) => l.id === teach.id), 'Keep it on the delete question deleted the list')
  await s.click({ testid: 'list-delete' })
  await s.click({ testid: 'list-delete-yes' })
  await s.until(async () => !(await lv()).lists.some((l) => l.id === teach.id), 'Delete list did not delete it')
  // Items on For the kids: nudge, drag, remove, move to list, queue.
  await s.waitFor({ testid: `list-tab-${teach.id}` }, { gone: true })
  await s.settle()
  await s.click({ testid: `list-tab-${kids.id}` })
  await s.waitFor({ testid: `list-${kids.id}` })
  lists = await lv()
  const items = () => lv().then((v) => v.lists.find((l) => l.id === kids.id).items)
  const i0 = await items()
  await s.click({ label: `Move ${i0[0].title} later` })
  await s.until(async () => (await items())[1].id === i0[0].id, 'Move later did not move the item')
  const i1 = await items()
  s.check(await dragOnto(s, `[data-testid="list-item-${i1.at(-1).id}"]`, `[data-testid="list-item-${i1[0].id}"]`), 'list items to drag not found')
  await s.until(async () => (await items())[0].id === i1.at(-1).id, 'dropping the last item on the first did not move it')
  const egg = (await items()).find((i) => /egg/i.test(i.title))
  await choose(s, `[data-testid="list-move-${egg.id}"]`, 'Christmas fair')
  await s.until(async () => !(await items()).some((i) => i.id === egg.id), 'Move to list did not move the item')
  const dragon = (await items()).find((i) => /dragon/i.test(i.title))
  const qBefore = (await entries(s)).length
  mark = s.commands().length
  await s.click({ testid: `list-queue-${dragon.id}` })
  await s.click({ css: '[role="menu"] [role="menuitem"]', index: 0 })
  await s.until(async () => (await entries(s)).length === qBefore + 1, 'Queue this did not add the model to a queue')
  s.check(acted(s, mark).length === 0, 'Queue this started something')
  await s.click({ testid: `list-remove-${dragon.id}` })
  await s.until(async () => !(await items()).some((i) => i.id === dragon.id), 'Remove did not take the item off the list')
  await s.shot('lists')
  s.covers('mac.lists.manage')

  // =========================================================== mac.files.browse + mac.files.sheet-make
  await makeHome(s)
  await s.click({ testid: 'make-files' })
  await s.waitForText(/\d+ files in your PrinterPilot folder/)
  await s.until(() => s.eval(`[...document.querySelectorAll('.file-row')].length > 0 && [...document.querySelectorAll('.file-row')].every((r) => r.querySelector('img'))`), 'not every file in the folder shows a picture', 30000)
  // Sort by name puts them in name order.
  await choose(s, '[aria-label="Sort files by"]', 'Name')
  await s.until(async () => {
    const names = await s.eval(`[...document.querySelectorAll('.file-row .file-name')].map((e) => e.innerText)`)
    return names.length > 1 && JSON.stringify(names) === JSON.stringify([...names].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })))
  }, 'sorting by name did not put the files in name order')
  await s.shot('files')
  // A 3MF's sheet: big picture, Rename, Trash (asks), Prepare (model page, slices nothing), Close.
  await s.click({ text: 'Corkscrew_tree.3mf' })
  await s.waitFor({ label: 'Print Corkscrew_tree.3mf' })
  await s.until(() => s.eval(`!!document.querySelector('[aria-label="Print Corkscrew_tree.3mf"] img')`), 'the file sheet shows no picture')
  await s.click({ testid: 'file-trash' })
  await s.waitFor({ testid: 'file-trash-question' })
  await s.click({ testid: 'file-trash-no' })
  await s.waitFor({ testid: 'file-trash-question' }, { gone: true })
  s.check(existsIn(folder, 'Corkscrew_tree.3mf'), 'No on the Trash question still trashed the file')
  await s.shot('file-sheet')
  await s.settle()
  await s.click({ testid: 'file-prepare' })
  await s.until(async () => {
    if ((await s.count({ testid: 'model-page' })) > 0) return true
    if ((await s.count({ testid: 'file-prepare' })) > 0) await s.click({ testid: 'file-prepare' })
    return false
  }, 'Prepare did not open the model page', 30000)
  await s.waitForText('Corkscrew')
  await s.waitFor({ testid: 'mp-button' }, { timeout: 30000 })
  const main = await s.text({ testid: 'mp-button' })
  s.check(!/^Slice/.test(main), `Prepare offers Slice before the printer and colours are confirmed: "${main}"`)
  s.check(/Slice appears once the printer and colours are confirmed/.test(await bodyText(s)), 'the model page does not say Slice comes after the printer and colours')
  await s.shot('file-prepare-model-page')
  // A G-code's sheet: Made for is pre-chosen from the name, Add to queues it, a printer press sends.
  await makeHome(s)
  await s.click({ testid: 'make-files' })
  await s.click({ text: 'Slinky_slipper_v2_SV08Max.gcode' })
  await s.waitFor({ label: 'Print Slinky_slipper_v2_SV08Max.gcode' })
  // Made for: one confident match from the name is pre-chosen with a note; a name that fits several (this one names an
  // SV08, and there are two) is asked, with a warning. Either way he can set it, and Add to appears once it is set.
  await s.waitForText(/Chosen from the file's name\.|this one is worth\s+checking/)
  await choose(s, '[aria-label="Which printer was this file sliced for"]', 'SV08 Max')
  const qb = (await entries(s)).length
  await s.click({ testid: 'file-addto-queue' })
  await s.click({ css: '[data-testid="file-addto-queue-menu"] [role="menuitem"]', index: 0 })
  await s.waitFor({ testid: 'file-addto-said' })
  await s.until(async () => (await entries(s)).length === qb + 1, 'Add to queue from the file sheet did not queue it')
  // Busy printers say why they cannot take it; the Voron is printing now, the A1 is free.
  const sheetText = await s.text({ label: 'Print Slinky_slipper_v2_SV08Max.gcode' })
  s.check(/SV08 Max[\s\S]*printing|Printing/i.test(sheetText), 'a busy printer does not say why it cannot take the file')
  await s.shot('file-sheet-gcode')
  await s.click({ text: 'Close', within: '[aria-label="Print Slinky_slipper_v2_SV08Max.gcode"]' })
  s.covers('mac.files.browse', 'mac.files.sheet-make')

  // =========================================================== mac.files.printer: a printer's own files, and How many fit
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.click({ text: 'Voron 2.4 (bench)' })
  await s.waitFor({ testid: 'printer-page' })
  // The page fills in section by section; go to More once it has, then open Files (a press mid-fill can land elsewhere).
  await s.settle()
  await s.click({ text: 'More', within: '[data-testid="printer-page"]' })
  await s.waitFor({ testid: 'more-files' })
  await s.settle()
  await s.click({ testid: 'more-files' })
  await s.waitFor({ testid: 'printer-files' }, { timeout: 20000 })
  await s.waitFor({ css: '[data-testid^="printer-file-open-"]' }, { timeout: 20000 })
  const pfNames = () => s.eval(`[...document.querySelectorAll('[data-testid^="printer-file-open-"]')].map((e) => e.innerText.trim())`)
  const all = await pfNames()
  s.check(all.length >= 2, `the Voron lists ${all.length} files`)
  await s.type({ testid: 'printer-files-search' }, 'cube')
  await s.until(async () => { const n = await pfNames(); return n.length >= 1 && n.every((x) => /cube/i.test(x)) }, 'searching the printer files for "cube" did not narrow the list')
  await s.type({ testid: 'printer-files-search' }, 'no-such-file-here')
  await s.waitFor({ testid: 'printer-files-nomatch' })
  await s.click({ text: 'Clear the search' })
  await s.until(async () => (await pfNames()).length === all.length, 'clearing the search did not bring every file back')
  await choose(s, '[data-testid="printer-files-sort"]', 'Name')
  await s.until(async () => { const n = await pfNames(); return JSON.stringify(n) === JSON.stringify([...n].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))) }, 'sorting the printer files by name did not order them')
  await s.shot('printer-files')
  // Open: the detail with Print (opens the start screen, sends nothing), Add to a queue, Delete (asks first), history.
  const cubeOpen = await s.eval(`[...document.querySelectorAll('[data-testid^="printer-file-open-"]')].find((e) => /cube/i.test(e.innerText)).getAttribute('data-testid')`)
  await s.click({ testid: cubeOpen })
  await s.waitFor({ testid: 'file-detail' })
  await s.waitFor({ testid: 'file-history' }, { timeout: 20000 })
  mark = s.commands().length
  await pressUntil(s, { testid: 'file-print' }, async () => (await s.count({ testid: 'start-screen' })) > 0, 'Print did not open the start screen')
  await s.shot('printer-file-start-screen')
  s.check(acted(s, mark, VORON).length === 0, 'opening the start screen sent something')
  await s.click({ css: '[data-testid="start-screen"] button.secondary', index: 0 })
  await s.waitFor({ testid: 'start-screen' }, { gone: true })
  if ((await s.count({ testid: 'file-detail' })) === 0) await s.click({ testid: cubeOpen })
  await s.waitFor({ testid: 'file-detail' })
  const qn = (await entries(s)).length
  await s.settle()
  await s.click({ testid: 'file-detail-addto-queue' })
  await s.until(async () => {
    if ((await s.count({ css: '[data-testid="file-detail-addto-queue-menu"] [role="menuitem"]' })) > 0) return true
    if ((await s.count({ testid: 'file-detail-addto-queue-menu' })) === 0) await s.click({ testid: 'file-detail-addto-queue' })
    return false
  }, 'Add to a queue never offered the queues', 20000)
  const vi = await s.eval(`[...document.querySelectorAll('[data-testid="file-detail-addto-queue-menu"] [role="menuitem"]')].findIndex((b) => b.innerText.includes('Voron 2.4 (bench)'))`)
  s.check(vi >= 0, 'Add to a queue does not offer the Voron queue')
  await s.click({ css: '[data-testid="file-detail-addto-queue-menu"] [role="menuitem"]', index: vi })
  await s.waitFor({ testid: 'file-detail-addto-said' })
  await s.until(async () => (await entries(s)).length === qn + 1, "Add to a queue did not queue the printer's file")
  const cube = (await entries(s)).find((e) => /Voron[ _]cube/i.test(e.name))
  await s.click({ testid: 'file-delete' })
  await s.waitForText(/Delete .*Voron_cube_ABS\.gcode|Voron_cube_ABS\.gcode.*delete/i)
  await s.shot('printer-file-delete-asks')
  await s.click({ text: 'Keep it' })
  await sleep(1000)
  s.check(acted(s, mark, VORON).every((c) => !/delete/i.test(JSON.stringify(c))), 'Keep it on the delete question still deleted the file')
  // mac.queue.ready: the Voron's own cube is a clean job for the free Voron: Start starts it (bed 100 C, ABS).
  await s.click({ testid: 'file-detail-close' })
  await s.waitFor({ testid: 'file-detail' }, { gone: true })
  await s.click({ testid: 'more-close' })
  await s.waitFor({ testid: 'more-panel' }, { gone: true })
  await openQueue(s)
  await s.waitFor({ testid: `queue-ready-${cube.id}` }, { timeout: 30000 })
  s.check((await s.count({ testid: `queue-send-anyway-${cube.id}` })) === 0, 'Send anyway shows on a job that was never refused')
  mark = s.commands().length
  await s.click({ testid: `queue-start-${cube.id}` })
  await s.until(async () => (await s.printerState(VORON)).print_stats?.state === 'printing', 'Start did not start the Voron', 60000)
  s.check(acted(s, mark, VORON).some((c) => /Voron[ _]cube/i.test(JSON.stringify(c))), 'the Voron was not started on the cube')
  await s.waitFor({ testid: `queue-ready-${cube.id}` }, { gone: true, timeout: 30000 })
  await s.shot('ready-started')
  s.covers('mac.queue.ready')

  // How many fit, on a model in the folder: per printer, Use / the count box / Prepare, Close.
  await makeHome(s)
  await s.click({ testid: 'make-files' })
  await s.click({ text: 'Corkscrew_tree.3mf' })
  await s.click({ testid: 'fits-line' })
  await s.waitFor({ testid: 'fits-panel' }, { timeout: 30000 })
  const fitsMax = await s.text({ testid: 'fits-count-sv08-max' })
  s.check(/^Fits \d+$/.test(fitsMax), `the SV08 Max card does not say how many fit: "${fitsMax}"`)
  s.check((await s.count({ css: '[data-testid^="fits-copy-sv08-max-"]' })) === Number(fitsMax.split(' ')[1]), 'the plate does not draw one numbered copy per fit')
  await s.shot('fits')
  // The Files sheet has no route into Prepare, so it offers no count box or Prepare N (they are on Make's folder list).
  s.check((await s.count({ css: '[data-testid^="fits-prepare-"]' })) === 0, 'the Files sheet offers Prepare N with no route into Prepare')
  await s.click({ text: 'Close', within: '[data-testid="fits-panel"]' })
  await s.waitFor({ testid: 'fits-panel' }, { gone: true })
  await pressUntil(s, { testid: 'size-open' }, async () => (await s.count({ css: '[data-testid="size-open"][aria-expanded="true"]' })) > 0, 'Size vs. how many fit did not open')
  await s.shot('fits-sizes')
  await s.click({ css: '[aria-label="Print Corkscrew_tree.3mf"] .row-between button.secondary' })
  await s.waitFor({ label: 'Print Corkscrew_tree.3mf' }, { gone: true })
  s.covers('mac.files.printer')

  // =========================================================== mac.kept.screen: a print whose model is not known
  // The SV08 Max's dragon: its G-code is kept by the hub (copied about 50 s after the hub starts), no model is linked.
  await s.until(async () => (await invoke(s, 'print_files_read', { printerId: MAX, file: 'Borealis_dragon_SV08Max_0.2mm.gcode' }))?.gcode?.state === 'kept',
    "the hub never kept the dragon print's file", 150000)
  await s.click({ testid: 'nav-printers' })
  await s.click({ testid: 'hero-render' })
  await s.waitFor({ testid: 'kept-print-view' }, { timeout: 30000 })
  s.check((await s.text({ testid: 'kept-name' })).includes('Borealis_dragon_SV08Max_0.2mm'), 'the kept page does not name the print')
  s.check(/not found/i.test(await s.text({ testid: 'kept-original-missing' })), 'the kept page does not say the original is not found')
  await s.click({ css: '[data-testid="kept-settings"] summary' })
  await s.until(async () => (await s.count({ testid: 'kept-setting' })) === 3, 'the kept settings do not list the 3 the file carries')
  await s.click({ testid: 'kept-see-layers' })
  await s.waitFor({ label: '3D view' }, { timeout: 20000 })
  await s.click({ testid: 'viewer-close' })
  await s.shot('kept')
  await s.click({ testid: 'find-original' })
  await s.waitFor({ testid: 'find-original-panel' })
  s.check(await s.eval(`document.querySelector('[data-testid="find-original"]').disabled`), 'Find the original is not disabled while its panel is open')
  await s.waitFor({ css: '[data-testid="original-candidates"], [data-testid="original-none-local"]' }, { timeout: 120000 })
  await s.shot('kept-find-original')
  await s.click({ testid: 'find-original-close' })
  await s.waitFor({ testid: 'find-original-panel' }, { gone: true })
  await s.click({ testid: 'kept-print' })
  await s.waitForText(/files in your PrinterPilot folder/)
  s.covers('mac.kept.screen')

  const errors = await s.pageErrors()
  if (errors.length) console.log(`  page errors (not failing the run): ${errors.join(' | ')}`)
  console.log(`  queue sweep body: ${((Date.now() - t0) / 1000).toFixed(0)} s`)
})

function existsIn(dir, name) {
  try {
    readFileSync(join(dir, name))
    return true
  } catch {
    return false
  }
}
