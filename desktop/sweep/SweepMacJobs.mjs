// The Jobs screen on the Mac, against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by SweepMacJobs).
// Each row is claimed with covers(...) only after the assertions that prove it.
//
// The workshop's richest print is the SV08 Max dragon cancelled three days ago (tools/workshop/seed.py, _record_in_full):
// pictures through the build with a flagged problem and no compacted video, a run-out pause, the bed mesh at start, the
// settings it was sliced with, a failure class and layer, and 2 of 4 parts usable.
//
// Failed reads are real: the workshop's hub process is frozen (SIGSTOP) until the app's 15 s read timeout gives up, then
// thawed (SIGCONT). For the pictures, the page's ONE job_pictures request is held in the page until the hub is frozen, so
// the request the screen makes really meets a silent hub. Dragging uses the page's own HTML5 drag events (dragstart /
// dragover / drop on the real elements), because Chrome's headless input does not run a native drag-and-drop session.
//
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { sweep } from './lib.mjs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const MAX = 'sv08-max'
const VORON = 'voron-bench'

/** Call one of the app's own commands through the bridge, as the screen does. */
const invoke = (s, cmd, args = {}) => s.eval(`window.__TAURI_INTERNALS__.invoke(${JSON.stringify(cmd)}, ${JSON.stringify(args)})`)
const invokeErr = (s, cmd, args = {}) =>
  s.eval(`window.__TAURI_INTERNALS__.invoke(${JSON.stringify(cmd)}, ${JSON.stringify(args)}).then(() => null, (e) => String(typeof e === 'string' ? e : JSON.stringify(e)))`)

/** Freeze the workshop hub so every read times out; always thawed by the caller's finally. */
const hubPid = (s) => Number(readFileSync(join(s.workshopOut, 'hub.pid'), 'utf8').trim())
const freezeHub = (s) => process.kill(hubPid(s), 'SIGSTOP')
const thawHub = (s) => process.kill(hubPid(s), 'SIGCONT')

/** HTML5 drag of one element onto another, through the page's own drag events, with a frame between the lift and the
 *  drop as a real drag has (the job rows keep what is being dragged in React state). */
const dragOnto = async (s, fromCss, toCss) => {
  const ok = await s.eval(`(() => {
    const a = document.querySelector(${JSON.stringify(fromCss)}), b = document.querySelector(${JSON.stringify(toCss)})
    if (!a || !b) return false
    window.__dt = new DataTransfer()
    a.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: window.__dt }))
    return true
  })()`)
  if (!ok) return false
  await sleep(150)
  return s.eval(`(() => {
    const a = document.querySelector(${JSON.stringify(fromCss)}), b = document.querySelector(${JSON.stringify(toCss)})
    const fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: window.__dt }))
    fire(b, 'dragenter'); fire(b, 'dragover')
    return new Promise((r) => setTimeout(() => { fire(b, 'drop'); if (a) fire(a, 'dragend'); r(true) }, 100))
  })()`)
}

const testids = (s, prefix, within = 'body') =>
  s.eval(`[...document.querySelector(${JSON.stringify(within)}).querySelectorAll('[data-testid^="${prefix}"]')].filter((e) => __sw.visible(e)).map((e) => e.getAttribute('data-testid'))`)
const bodyText = (s) => s.eval('document.body.innerText')
/** What reached a printer with an effect since `since` (the hub's own reads, its A1 handshake and file copies excluded). */
const READS = new Set(['read', 'pushall', 'get_version', 'accepted'])
const acted = (s, since, printer = null) => s.commands(since).filter((c) => !READS.has(c.effect) && (!printer || c.printer === printer))
const selected = (s, testid) => s.eval(`document.querySelector('[data-testid="${testid}"]')?.getAttribute('aria-selected')`)

/** Every finish time on the queue, as epoch ms: "Done by 18:45" (today), "18:45 +1" (tomorrow), "Thursday 31st at 18:45" (the
 *  next day with that number), and "Tue 17 Nov, 18:45", the form kept for a day already gone, which the check below refuses. */
const doneBys = async (s) => {
  const t = await bodyText(s)
  const months = { Jan: 0, Feb: 1, Mar: 2, Apr: 3, May: 4, Jun: 5, Jul: 6, Aug: 7, Sep: 8, Oct: 9, Nov: 10, Dec: 11 }
  const now = new Date()
  const on = (add, h, m) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + add, Number(h), Number(m)).getTime()
  const later = (day, h, m) => {
    for (let add = 2; add < 62; add++) if (new Date(on(add, h, m)).getDate() === Number(day)) return on(add, h, m)
    return NaN
  }
  return [
    ...[...t.matchAll(/done by (\d{2}):(\d{2})( \+1)?/gi)].map((m) => ({ text: m[0], at: on(m[3] ? 1 : 0, m[1], m[2]) })),
    ...[...t.matchAll(/done by \w+day (\d{1,2})(?:st|nd|rd|th) at (\d{2}):(\d{2})/gi)].map((m) => ({ text: m[0], at: later(m[1], m[2], m[3]) })),
    ...[...t.matchAll(/done by \w{3} (\d{1,2}) (\w{3}), (\d{2}):(\d{2})/gi)].map((m) => ({
      text: m[0], at: new Date(now.getFullYear(), months[m[2]], Number(m[1]), Number(m[3]), Number(m[4])).getTime() })),
  ]
}

/** Add a G-code from the PrinterPilot folder through Add a file -> Choose a file, saying which printer it was made for. */
async function addGcode(s, openPanel, file, madeFor, { anyway = false } = {}) {
  await openPanel()
  await s.waitFor({ testid: 'queue-add-file' })
  await s.click({ testid: 'queue-choose-file' })
  await s.click({ testid: 'mac-place-printerpilot' })
  await s.click({ testid: `mac-row-${file}` })
  await s.waitFor({ testid: `gcode-made-for-${madeFor}` })
  await s.click({ testid: `gcode-made-for-${madeFor}` })
  if (anyway) {
    await s.waitFor({ testid: 'gcode-review' }, { timeout: 30000 })
    await s.click({ testid: 'gcode-add-anyway' })
  }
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
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: 'jobs-board' })
  await s.waitFor({ css: '[data-testid^="jobs-group-"]' })
  await s.settle()

  // =========================================================== mac.jobs.board: one card per printer, in the shared order
  const screen = await invoke(s, 'printers_screen')
  const order = screen.order?.length ? screen.order : screen.cards.map((c) => c.id)
  const groups = (await testids(s, 'jobs-group-')).map((t) => t.replace('jobs-group-', '')).filter((g) => g !== 'any')
  s.check(groups.length === 7, `the Jobs board shows ${groups.length} printer cards, not one per printer (7): ${groups}`)
  s.check(JSON.stringify(groups) === JSON.stringify(order.filter((id) => groups.includes(id))), `the Jobs cards are not in the shared printer order: ${groups} vs ${order}`)
  for (const [id, pill] of [[MAX, 'On track'], ['snapmaker-u1', 'On track'], ['sv08-garage', 'Paused'], [VORON, 'Ready'], ['ender-loft', 'Error'], ['prusa-shed', 'Off'], ['bambu-a1', 'Ready']])
    await s.waitFor({ text: pill, within: `[data-testid="jobs-group-${id}"]` })
  await s.shot('board')

  // Manage opens the queue screen; Jobs returns and re-reads.
  await s.click({ testid: 'jobs-manage' })
  await s.waitFor({ testid: 'queue-manage-toggle' })
  await s.waitFor({ text: 'Queue' })
  await s.shot('manage-queues')
  const reads = (await s.eval('window.__sweep.calls.length'))
  await s.click({ testid: 'jobs-back' })
  await s.waitFor({ testid: 'jobs-board' })
  await s.until(async () => (await s.eval(`window.__sweep.calls.slice(${reads}).some((c) => c.cmd === 'queue_view')`)), 'coming back from Manage queues did not re-read the queue')

  // Add a file: the panel opens above the board and a second click closes it; adding closes it, says what was added,
  // and the board re-reads so the job shows.
  await s.click({ testid: 'jobs-add' })
  await s.waitFor({ testid: 'queue-add-file' })
  const above = await s.eval(`document.querySelector('[data-testid="queue-add-file"]').getBoundingClientRect().top < document.querySelector('[data-testid^="jobs-group-"]').getBoundingClientRect().top`)
  s.check(above, 'the Add to the queue panel is not above the board')
  await s.shot('add-panel')
  await s.click({ testid: 'jobs-add' })
  await s.waitFor({ testid: 'queue-add-file' }, { gone: true })
  const before = (await invoke(s, 'queue_view')).entries.length
  await addGcode(s, () => s.click({ testid: 'jobs-add' }), 'Slinky_slipper_v2_SV08Max.gcode', MAX)
  await s.waitFor({ testid: 'queue-add-file' }, { gone: true, timeout: 30000 })
  const note = await s.text({ css: '[data-testid="jobs-board"] [role="status"]' })
  s.check(/^Added Slinky_slipper_v2_SV08Max\.gcode to the queue/.test(note), `after adding, the note does not say what was added: "${note}"`)
  await s.until(async () => (await invoke(s, 'queue_view')).entries.length === before + 1, 'the hub queue did not grow by one after Add')
  await s.waitFor({ text: 'Slinky_slipper_v2_SV08Max.gcode', within: '[data-testid="jobs-board"]' })
  await s.shot('file-added')

  // Dragging one printer card onto another changes the shared order (the Printers home's order).
  const [first, second] = groups
  s.check(await dragOnto(s, `[data-testid="reorder-grip:${second}"]`, `[data-testid="jobs-tile:${first}"]`), 'the printer tiles to drag were not found')
  await s.until(async () => {
    const o = (await invoke(s, 'printers_screen')).order ?? []
    return o.indexOf(second) !== -1 && o.indexOf(second) < o.indexOf(first)
  }, `dropping ${second} on ${first} did not move it ahead in the shared printer order`, 20000)
  await s.until(async () => {
    const g = (await testids(s, 'jobs-group-')).map((t) => t.replace('jobs-group-', ''))
    return g.indexOf(second) < g.indexOf(first)
  }, 'the Jobs board did not redraw in the new order')
  await s.shot('reordered')

  // Dropping a job on another job of the same group and queue moves it there: the "Any printer" group now holds the
  // spring newt and the slipper just added, both in the All printers queue.
  const anyJobs = await testids(s, 'jobs-next-', '[data-testid="jobs-group-any"]')
  s.check(anyJobs.length >= 2, `the Any printer group has ${anyJobs.length} jobs, not the two needed to reorder`)
  {
    const [a, b] = anyJobs
    s.check(await dragOnto(s, `[data-testid="${b}"]`, `[data-testid="${a}"]`), 'the queued jobs to drag were not found')
    await s.until(async () => (await testids(s, 'jobs-next-', '[data-testid="jobs-group-any"]'))[0] === b, 'dropping a queued job on the one above it did not move it')
    const ids = (await invoke(s, 'queue_view')).entries.map((e) => e.id)
    s.check(ids.indexOf(b.replace('jobs-next-', '')) < ids.indexOf(a.replace('jobs-next-', '')), 'the hub queue order did not change after the drop')
    await s.shot('job-dragged')
  }

  // A failed read keeps the last list on screen, greyed, with the time it was read; Try again re-reads.
  freezeHub(s)
  try {
    await s.waitForText(/Can't reach your Mac\. Showing \d{2}:\d{2}\./, { timeout: 45000 })
    const grey = await s.eval(`getComputedStyle(document.querySelector('.jobs')).opacity`)
    s.check(Number(grey) < 1, 'the stale Jobs list is not greyed')
    s.check((await s.count({ css: '[data-testid^="jobs-group-"]' })) >= 7, 'the stale Jobs list was not kept on screen')
    await s.shot('stale')
    // Try again is pressed while the hub is still silent (thawed first, the app's own next read can clear the banner
    // before the press); the re-read it starts answers once the hub does.
    await s.click({ text: 'Try again', within: '[data-testid="jobs-board"]' })
  } finally {
    thawHub(s)
  }
  await s.until(async () => !(await bodyText(s)).includes("Can't reach your Mac"), 'Try again did not clear the banner once the hub answered', 30000)
  s.covers('mac.jobs.board')

  // =========================================================== mac.jobs.now: click, Enter, Space; the live print on the right
  await s.click({ testid: `jobs-now-${MAX}` })
  await s.until(async () => (await selected(s, `jobs-now-${MAX}`)) === 'true', 'clicking the SV08 Max Now row did not select it')
  await s.waitFor({ text: 'Pause', within: '[data-testid="jobs-detail"]' }, { timeout: 30000 })
  const right = await s.text({ testid: 'jobs-detail' })
  s.check(right.includes('Borealis dragon') && !/Stopped by you|Cancelled/.test(right), `the right half does not show the SV08 Max's LIVE print: "${right.slice(0, 200)}"`)
  await s.shot('now-selected')
  await s.eval(`document.querySelector('[data-testid="jobs-now-snapmaker-u1"]').focus()`)
  await s.key('Enter')
  await s.until(async () => (await selected(s, 'jobs-now-snapmaker-u1')) === 'true', 'Enter on the U1 Now row did not select it')
  await s.waitFor({ text: 'Newt four colour U1 6h12m', within: '[data-testid="jobs-detail"]' })
  await s.eval(`document.querySelector('[data-testid="jobs-now-${MAX}"]').focus()`)
  await s.key(' ')
  await s.until(async () => (await selected(s, `jobs-now-${MAX}`)) === 'true', 'Space on the SV08 Max Now row did not select it')
  // A printer that needs him opens its own page and nothing is sent: through its card's button when the hub's overview
  // gives the card (the Printers home's buttons), else through "Open the printer". The overview is read every 5 s; it
  // sometimes fails (a paused card's `at` arrives as a number; desktop/src-tauri/src/overview.rs, being fixed
  // separately), and then no card can show.
  let mark = s.commands().length
  await s.waitFor({ css: '[data-testid="jobs-card-sv08-garage"], [data-testid="jobs-fix-now-sv08-garage"]' }, { timeout: 20000 })
  const garageCard = (await s.count({ testid: 'jobs-card-sv08-garage' })) > 0
  // The hub names the card's buttons. A run-out pause (the garage SV08: its sensor reads empty) offers Load filament,
  // which opens the printer's page on Filament; other pauses offer Open camera. Either opens without sending.
  const cardText = garageCard ? await s.text({ testid: 'jobs-card-sv08-garage' }) : ''
  const opener = /Load filament/.test(cardText) ? 'Load filament' : 'Open camera'
  if (garageCard) await s.click({ text: opener, within: '[data-testid="jobs-card-sv08-garage"]' })
  else await s.click({ testid: 'jobs-fix-now-sv08-garage' })
  await s.waitFor({ testid: 'printer-page' })
  await s.waitForText('SV08 (garage)')
  s.check(acted(s, mark).length === 0, 'opening the paused printer from Jobs sent a command')
  await s.shot('garage-page-from-jobs')
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: 'jobs-board' })
  if (garageCard) s.covers('mac.jobs.now')
  else console.log("  NOT claimed mac.jobs.now: the hub's overview could not be read, so the card buttons did not show")

  // =========================================================== mac.jobs.next-start: select, Start, refusal, Send anyway
  await s.waitFor({ testid: `jobs-group-${MAX}` })
  await s.waitFor({ css: `[data-testid="jobs-group-${MAX}"] [data-testid^="jobs-next-"]` })
  const slipper = (await testids(s, 'jobs-next-', `[data-testid="jobs-group-${MAX}"]`)).at(-1)
  await s.click({ testid: slipper })
  await s.waitFor({ testid: 'jobs-entry-detail' })
  const entryText = await s.text({ testid: 'jobs-entry-detail' })
  s.check(/SV08 Max/.test(entryText) && /\d+h \d+m/.test(entryText) && /Colour 1/.test(entryText) && (await s.until(() => s.eval(`!!document.querySelector('[data-testid="jobs-entry-detail"] .thumb img')`), 'the queued job shows no picture')),
    `the queued job's detail does not show picture, printer, time and colours: "${entryText}"`)
  s.check((await s.count({ css: `[data-testid="jobs-start-${slipper.replace('jobs-next-', '')}"]` })) === 0, 'Start shows on a job whose printer is busy')
  await s.shot('next-selected')
  // The spring newt, made for the SV08 Max, added for the idle Voron after the review: the hub offers it (Start), and
  // Start meets the hub's stop, which is shown with its sentence; Send anyway appears only then.
  await addGcode(s, () => s.click({ testid: 'jobs-add' }), 'Spring_newt_print_in_place_SV08Max.gcode', VORON, { anyway: true })
  await s.waitFor({ testid: 'queue-add-file' }, { gone: true, timeout: 30000 })
  const newt = await s.until(async () => (await invoke(s, 'queue_view')).entries.find((e) => e.name === 'Spring_newt_print_in_place_SV08Max.gcode')?.id, 'the newt for the Voron never reached the queue')
  await s.waitFor({ testid: `jobs-start-${newt}` }, { timeout: 20000 })
  s.check((await s.count({ testid: `jobs-anyway-${newt}` })) === 0, 'Send anyway shows before any refusal')
  mark = s.commands().length
  await s.click({ testid: `jobs-start-${newt}` })
  await s.waitFor({ testid: `jobs-stuck-${newt}` }, { timeout: 30000 })
  const refusal = await s.text({ testid: `jobs-stuck-${newt}` })
  s.check(/SV08 MAX|made for|prepared for/i.test(refusal), `the refusal does not give the hub's sentence: "${refusal}"`)
  s.check(acted(s, mark, VORON).length === 0, 'a refused Start still sent something to the Voron')
  await s.shot('start-refused')
  // mac.jobs.next-fix, Try again: the queue's own Start runs the hub's checks again; refused again, the row still carries
  // the sentence and its fix, and nothing is sent.
  await s.waitFor({ testid: `jobs-fix-${newt}` })
  const fixLabel = await s.text({ testid: `jobs-fix-${newt}` })
  s.check(/try again/i.test(fixLabel), `the refused job's fix is not Try again: "${fixLabel}"`)
  const startsBefore = await s.eval(`window.__sweep.calls.filter((c) => c.cmd === 'queue_start_entry').length`)
  await s.click({ testid: `jobs-fix-${newt}` })
  await s.until(async () => (await s.eval(`window.__sweep.calls.filter((c) => c.cmd === 'queue_start_entry').length`)) > startsBefore, 'Try again did not ask the hub to start the job again')
  await s.waitFor({ testid: `jobs-stuck-${newt}` })
  s.check(acted(s, mark, VORON).length === 0, 'Try again on a refused job sent something to the Voron')
  const anyway = (await s.count({ testid: `jobs-anyway-${newt}` })) > 0
  s.check(anyway, 'the hub allowed Send anyway for a file made for another printer but the row does not offer it')
  {
    await s.click({ testid: `jobs-anyway-${newt}` })
    await s.until(async () => (await s.printerState(VORON)).print_stats?.state === 'printing', 'Send anyway did not start the Voron', 60000)
    s.check(s.commands(mark).some((c) => c.printer === VORON && /newt/i.test(JSON.stringify(c))), 'Send anyway did not send the newt to the Voron')
    await s.waitFor({ testid: `jobs-next-${newt}` }, { gone: true, timeout: 30000 })
    await s.shot('sent-anyway')
  }
  s.covers('mac.jobs.next-start')

  // =========================================================== mac.jobs.next-fix: Prepare again and Remove on a stuck job
  // Relink the "SV08 Max" queue to the Voron alone (Manage queues): the slipper in it was made for the SV08 Max, so no
  // printer in its queue can print it any more. The hub calls it STUCK, and its row carries Prepare again and Remove.
  const q0 = await invoke(s, 'queue_view')
  const maxQ = q0.queues.find((q) => q.name === 'SV08 Max')
  const slipperId = q0.entries.find((e) => e.name === 'Slinky slipper').id
  await s.click({ testid: 'jobs-manage' })
  await s.click({ testid: 'queue-manage-toggle' })
  await s.click({ testid: `manage-edit-${maxQ.id}` })
  await s.waitFor({ testid: `manage-name-${maxQ.id}` })
  const tick = async (name) => {
    const find = () => s.eval(`[...document.querySelectorAll('[data-testid="manage-${maxQ.id}"] fieldset label')].findIndex((l) => l.innerText.trim() === ${JSON.stringify(name)})`)
    await s.until(async () => (await find()) >= 0, `no ${name} box to link the queue`)
    const i = await find()
    await s.click({ css: `[data-testid="manage-${maxQ.id}"] fieldset label input`, index: i })
  }
  await tick('SV08 Max')
  await tick('Voron 2.4 (bench)')
  await s.click({ testid: `manage-save-${maxQ.id}` })
  await s.until(async () => JSON.stringify((await invoke(s, 'queue_view')).queues.find((q) => q.id === maxQ.id).printerIds) === JSON.stringify([VORON]), 'relinking the queue to the Voron did not take')
  await s.click({ testid: 'jobs-back' })
  await s.waitFor({ testid: `jobs-stuck-${slipperId}` }, { timeout: 20000 })
  const stuckLine = await s.text({ testid: `jobs-line-${slipperId}` })
  s.check(/can't start/i.test(stuckLine), `the stuck job does not say why: "${stuckLine}"`)
  s.check((await s.count({ testid: `jobs-start-${slipperId}` })) === 0, 'a stuck job offers Start')
  await s.shot('stuck-job')
  // Prepare again: the model page for the job's model, or Make's search on its name when the model is not known.
  mark = s.commands().length
  await s.click({ testid: `jobs-fix-${slipperId}` })
  await s.waitFor({ css: '[data-testid="make-screen"], [data-testid="model-page"]' }, { timeout: 20000 })
  s.check(/Slinky slipper/i.test(await bodyText(s)), "Prepare again did not open Make on the stuck job's model or its name")
  await s.shot('prepare-again-opens-make')
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: `jobs-remove-${slipperId}` })
  await s.click({ testid: `jobs-remove-${slipperId}` })
  await s.waitFor({ testid: `jobs-next-${slipperId}` }, { gone: true })
  // One tap with Undo: the row goes at once, Undo is offered, and the hub is told after the Undo window.
  await s.waitFor({ testid: `queue-undo-${slipperId}` })
  s.check((await invoke(s, 'queue_view')).entries.some((e) => e.id === slipperId), 'the hub lost the job before the Undo window passed')
  await s.until(async () => !(await invoke(s, 'queue_view')).entries.some((e) => e.id === slipperId), 'Remove did not take the job out of the hub queue after the Undo window', 20000)
  s.check(acted(s, mark).length === 0, 'Prepare again or Remove touched a printer')
  s.covers('mac.jobs.next-fix')

  // =========================================================== mac.jobs.history + user.resp.jobs-row-open-100ms
  const hist = await testids(s, 'jobs-history-')
  s.check(hist.length === 3, `History shows ${hist.length} rows, not the last three`)
  const ms = await s.tapFast({ testid: hist[1] })
  await s.until(async () => (await selected(s, hist[1])) === 'true', 'clicking a history row did not select it')
  await s.waitFor({ css: '[data-testid="jobs-detail"] .detail' }, { timeout: 20000 })
  s.covers('user.resp.jobs-row-open-100ms')
  console.log(`  history row -> detail frame: ${ms} ms`)
  await s.click({ testid: 'jobs-show-all' })
  await s.waitFor({ css: '[role="listbox"][aria-label="Prints"]' })
  await s.waitFor({ testid: 'jobs-back' })
  const firstSel = await s.eval(`document.querySelector('[aria-label="Prints"] .job-row').getAttribute('aria-selected')`)
  s.check(firstSel === 'true', 'the full history does not open the newest print first')
  await s.shot('history-all')
  s.covers('mac.jobs.history')

  // =========================================================== user.jobs.one-plate-one-row
  const rowsAll = await s.eval(`[...document.querySelectorAll('[aria-label="Prints"] .job-row')].map((r) => r.innerText.replace(/\\s+/g, ' '))`)
  const histApi = (await invoke(s, 'history')).rows
  s.check(rowsAll.length === histApi.length, `the full history draws ${rowsAll.length} rows for ${histApi.length} prints`)
  const keys = histApi.map((r) => `${r.printerId}|${r.title}|${r.when}`)
  s.check(new Set(keys).size === keys.length, `a print shows as more than one history row: ${keys.filter((k, i) => keys.indexOf(k) !== i)}`)
  s.check(rowsAll.filter((r) => /Borealis dragon SV08Max 0\.2mm SV08 Max · 3 days ago/.test(r)).length === 1, 'the cancelled dragon (one plate) is not exactly one history row')
  s.covers('user.jobs.one-plate-one-row')

  // =========================================================== the dragon: mac.jobs.detail, user.jobs.history-is-diagnosis
  const dragon = await s.eval(`[...document.querySelectorAll('[aria-label="Prints"] .job-row')].findIndex((r) => /Paused once/.test(r.innerText))`)
  s.check(dragon >= 0, 'the cancelled dragon is not in the full history')
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon })
  await s.waitForText('Stopped by you')
  const page = await bodyText(s)
  for (const want of ['Paused (layer 40). The printer said: “Filament runout detected”', 'Loose strands on the left wing (layer 97)', 'Kind of failure', 'Spaghetti', 'Stopped at', 'layer 130', '2 of 4 usable'])
    s.check(page.includes(want), `the dragon's page does not show "${want}"`)
  s.check(/Sat \d+ Nov, \d{2}:\d{2}\nPaused \(layer 40\)/.test(page) || /\d{2}:\d{2}\s+Paused \(layer 40\)/.test(page), 'the pause is not listed with its time')
  s.check(!/no description/i.test(page), 'the page says "no description" for a fault')
  // The Ask why card sits under the section the hub names.
  const askAfter = await s.eval(`(() => { const a = document.querySelector('[data-testid="ask-why-card"]'); const prev = a?.previousElementSibling; return prev ? prev.innerText.split('\\n')[0] : null })()`)
  s.check(!!askAfter, 'there is no Ask why card under a section')
  await s.shot('dragon-detail')
  s.covers('user.jobs.history-is-diagnosis')

  // The usable count: plus and minus within limits, Save writes it and Parts reads it back.
  const usable = () => s.text({ testid: 'usable-usable' })
  s.check(/Usable: 2/.test(await usable()), `the usable count does not start at the hub's 2: ${await usable()}`)
  await s.click({ label: 'One more usable' })
  await s.until(async () => /Usable: 3/.test(await usable()), 'One more usable did not move the count to 3')
  await s.click({ label: 'One more usable' })
  await s.until(async () => /Usable: 4/.test(await usable()), 'One more usable did not move the count to 4')
  s.check(await s.eval(`document.querySelector('[aria-label="One more usable"]').disabled`), 'One more usable is not disabled at the number printed')
  await s.click({ label: 'One fewer usable' })
  await s.until(async () => /Usable: 3/.test(await usable()), 'One fewer usable did not move the count back to 3')
  await s.waitFor({ text: 'Save 3 of 4 usable' })
  await s.click({ testid: 'usable-save' })
  await s.waitForText('3 of 4 usable', { timeout: 20000 })
  // The sliced-settings disclosure lists every setting and its search filters it.
  await s.click({ text: 'All 8 settings' })
  await s.waitFor({ css: '[data-testid="settings-card"] input' })
  await s.type({ css: '[data-testid="settings-card"] input' }, 'brim')
  await s.until(async () => {
    const t = await s.text({ testid: 'settings-card' })
    return /Brim/i.test(t) && !/Walls/.test(t)
  }, 'searching the sliced settings for "brim" did not filter the list')
  await s.shot('usable-and-settings')
  // A failed read says so in words: the hub silent, another print opened.
  freezeHub(s)
  try {
    await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon + 1 })
    await s.waitFor({ css: '.jobs-detail [role="alert"]' }, { timeout: 40000 })
    const why = await s.text({ css: '.jobs-detail [role="alert"]' })
    s.check(why.length > 10 && !/undefined|null/.test(why), `a failed read of a print does not say why: "${why}"`)
    await s.shot('detail-read-failed')
  } finally {
    thawHub(s)
  }
  s.covers('mac.jobs.detail')

  // =========================================================== user.jobs.ended-means-ended (the Ender's heater fault)
  const ender = await s.eval(`[...document.querySelectorAll('[aria-label="Prints"] .job-row')].findIndex((r) => /Ender 3 V3 \\(loft\\)/.test(r.innerText) && /Failed/.test(r.innerText))`)
  await s.click({ css: '[aria-label="Prints"] .job-row', index: ender })
  await s.waitForText('Ran for', { timeout: 20000 })
  const et = await s.text({ css: '.jobs-detail' })
  const started = /Started\s+(\w{3} \d+ \w{3}, \d{2}:\d{2})/.exec(et)?.[1], ended = /Ended\s+(\w{3} \d+ \w{3}, \d{2}:\d{2})/.exec(et)?.[1], ran = /Ran for\s+(\S+)/.exec(et)?.[1]
  s.check(ran === '12m', `the failed print does not say it ran 12m (until the failure): ${ran}`)
  const hm = (x) => { const m = /(\d{2}):(\d{2})/.exec(x ?? ''); return m ? Number(m[1]) * 60 + Number(m[2]) : NaN }
  s.check(((hm(ended) - hm(started) + 1440) % 1440) === 12, `the failed print's end (${ended}) is not 12 minutes after its start (${started})`)
  await s.shot('failed-print-ended')
  s.covers('user.jobs.ended-means-ended')

  // =========================================================== mac.jobs.detail-pictures + user.jobs.pictures-not-gated
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon })
  await s.waitFor({ label: 'Rewind through the build' }, { timeout: 30000 })
  const cap = () => s.eval(`document.querySelector('.rewind .row-between').innerText.replace(/\\s+/g, ' ')`)
  s.check(/The last picture before it stopped .*layer 130/.test(await cap()), `the rewind does not start on the last picture with its time and layer: ${await cap()}`)
  await s.until(() => s.eval(`!!document.querySelector('.rewind-frame img')`), 'the dragon has frames but no picture showed (gated on a video?)')
  await s.eval(`document.querySelector('[aria-label="Rewind through the build"]').focus()`)
  await s.key('ArrowLeft')
  await s.key('ArrowLeft')
  await s.until(async () => /Part way through .*\d{2}:\d{2} · layer \d+/.test(await cap()), 'stepping the slider back did not show that moment with its time and layer')
  await s.click({ text: 'First problem' })
  await s.until(async () => /layer 97/.test(await cap()), 'First problem did not jump to the flagged picture (layer 97)')
  await s.click({ css: '.rewind-frame img' })
  await s.waitFor({ testid: 'lightbox' })
  await s.shot('rewind-full-size')
  await s.click({ testid: 'lightbox-close' })
  await s.waitFor({ testid: 'lightbox' }, { gone: true })
  // The pictures meet a silent hub: the page holds its next job_pictures request until the hub is frozen.
  await s.eval(`(() => {
    const real = window.__TAURI_INTERNALS__.invoke.bind(window.__TAURI_INTERNALS__)
    window.__held = new Promise((r) => (window.__release = r))
    window.__TAURI_INTERNALS__.invoke = async (cmd, args) => {
      if (cmd === 'job_pictures' && window.__held) { const h = window.__held; window.__held = null; window.__holding = true; await h }
      return real(cmd, args)
    }
  })()`)
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon + 1 })
  await s.waitFor({ css: '.jobs-detail .detail' }, { timeout: 20000 })
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon })
  await s.until(() => s.eval('window.__holding === true'), 'the dragon page never asked for its pictures', 20000)
  freezeHub(s)
  try {
    await s.eval('window.__release()')
    await s.waitForText("This print's pictures couldn't be loaded.", { timeout: 40000 })
    await s.shot('pictures-failed')
  } finally {
    thawHub(s)
  }
  await s.click({ text: 'Try again', within: '.rewind, .jobs-detail' })
  await s.until(() => s.eval(`!!document.querySelector('.rewind-frame img')`), 'Try again did not bring the pictures back', 30000)
  s.covers('mac.jobs.detail-pictures', 'user.jobs.pictures-not-gated')

  // =========================================================== mac.jobs.detail-bed + user.view.bed-mesh-per-print
  await s.click({ testid: 'bed-open' })
  await s.waitFor({ testid: 'mesh-dialog' })
  await s.waitForText('Range 0.140 mm')
  const mesh = await bodyText(s)
  s.check(/Lowest\s+-0\.060 mm/.test(mesh) && /Highest\s+\+0\.080 mm/.test(mesh), 'the bed mesh dialog does not show the mesh captured at print start (-0.060 to +0.080 mm)')
  await s.shot('bed-mesh')
  await s.click({ testid: 'mesh-close' })
  await s.waitFor({ testid: 'mesh-dialog' }, { gone: true })
  await s.waitFor({ testid: 'bed-card' })
  s.covers('mac.jobs.detail-bed', 'user.view.bed-mesh-per-print')

  // =========================================================== mac.jobs.detail-actions
  // Live controls only while that printer prints: none on this finished print.
  s.check((await s.count({ text: 'Pause', within: '.jobs-detail' })) === 0, 'a finished print offers live controls')
  // The hub copies the print's file from the printer (about 50 s after it starts) and keeps it; See layers opens it.
  await s.until(async () => (await invoke(s, 'print_files_read', { printerId: MAX, file: 'Borealis_dragon_SV08Max_0.2mm.gcode' }))?.gcode?.state === 'kept',
    'the hub never kept the dragon print\'s file', 150000)
  // Link it to its Library model through the app's own command, as the Kept screen's "This is it" does (mac.kept.screen).
  const lib = await invoke(s, 'modelwork_library')
  const model = lib.models.find((m) => /Borealis_dragon\.3mf$/.test(m.path ?? m.name))
  s.check(!!model, 'the Library has no Borealis dragon model')
  await invoke(s, 'link_original', { printerId: MAX, file: 'Borealis_dragon_SV08Max_0.2mm.gcode', path: null, libraryId: model.id, scale: null })
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon + 1 })
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon })
  await s.waitFor({ testid: 'print-layers' }, { timeout: 30000 })
  // The Print again row fills in from two reads (the printer's files, the model) and moves Layers down when it does.
  await s.waitFor({ css: '[data-testid="job-print-again"], [data-testid="job-print-again-file"]' }, { timeout: 45000 })
  await s.waitFor({ testid: 'job-open-model' }, { timeout: 30000 })
  await s.settle()
  await s.click({ testid: 'print-layers' })
  await s.waitFor({ label: '3D view' })
  await s.shot('dragon-layers')
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ label: '3D view' }, { gone: true })
  mark = s.commands().length
  // PRINT AGAIN IS THE SAME PRINTER. The SV08 Max still holds the dragon's file and is printing, so Print again goes to ITS queue: no
  // printer is offered to choose first.
  await s.waitFor({ css: '[data-testid="job-print-again-file"] [data-testid="job-print-again-queue"], [data-testid="job-print-again-file"] button' }, { timeout: 45000 })
  s.check(/Print again/.test(await s.text({ testid: 'job-print-again-file' })), 'Print again on the busy SV08 Max is not its queue')
  s.check((await s.count({ testid: 'mp-printer' })) === 0 && (await s.count({ css: '[data-testid^="job-elsewhere-"]' })) === 0, 'Print again offered a choice of printer first')
  await s.shot('print-again-same-printer')
  // PRINT ON A DIFFERENT PRINTER: the hub's list, read only when asked; each printer with its loaded colours or why not.
  await s.click({ testid: 'job-print-elsewhere' })
  await s.waitFor({ testid: `job-elsewhere-${VORON}` }, { timeout: 60000 })
  for (const id of ['snapmaker-u1', 'sv08-garage', VORON, 'ender-loft', 'prusa-shed', 'bambu-a1']) await s.waitFor({ testid: `job-elsewhere-${id}` })
  s.check((await s.count({ testid: `job-elsewhere-${MAX}` })) === 0, 'the printer it printed on is in the different-printer list')
  s.check(/PLA/.test(await s.text({ testid: 'job-elsewhere-colours-snapmaker-u1' })), 'the U1 row does not show its loaded colours')
  s.check(/Offline/.test(await s.text({ testid: 'job-elsewhere-why-prusa-shed' })), 'the offline Prusa does not say why it cannot')
  s.check((await s.count({ testid: 'job-elsewhere-optimise-prusa-shed' })) === 0, 'the offline Prusa offers Optimise')
  s.check((await s.count({ testid: 'job-elsewhere-why-ender-loft' })) === 1, 'the faulted Ender does not say why it cannot')
  await s.shot('print-elsewhere-list')
  // The Voron honestly cannot (the workshop has no slicing profiles for it), and says so.
  s.check((await s.count({ testid: `job-elsewhere-why-${VORON}` })) === 1, 'the Voron, with no profiles, does not say why it cannot')
  await s.click({ testid: 'job-elsewhere-optimise-bambu-a1' })
  await s.waitFor({ testid: 'model-page' }, { timeout: 30000 })
  await s.waitForText('Borealis dragon')
  await s.waitFor({ testid: 'mp-printer' }, { timeout: 30000 })
  await s.until(async () => /Bambu A1/.test(await s.text({ testid: 'mp-printer' })), 'the model page did not open on the Bambu A1')
  await s.waitFor({ testid: 'mp-colours' }, { timeout: 30000 })
  s.check((await s.count({ testid: 'mp-button' })) === 0 || !/^Print$/.test(await s.text({ testid: 'mp-button' })), 'the model page offered Print before slicing for the A1')
  await s.shot('print-elsewhere-model-page')
  s.covers('mac.jobs.print-elsewhere', 'user.jobs.print-again')
  s.check(acted(s, mark).length === 0, 'Print again sent something to a printer')
  // Open the model: the same model page.
  await s.click({ testid: 'nav-jobs' })
  await s.click({ testid: 'jobs-show-all' })
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon })
  await s.click({ testid: 'job-open-model' })
  await s.waitFor({ testid: 'model-page' }, { timeout: 30000 })
  await s.waitForText('Borealis dragon')
  // A running print offers its live controls: the SV08 Max's Now row.
  await s.click({ testid: 'nav-jobs' })
  await s.click({ testid: `jobs-now-${MAX}` })
  await s.waitFor({ text: 'Pause', within: '[data-testid="jobs-detail"]' }, { timeout: 30000 })
  s.covers('mac.jobs.detail-actions')

  // =========================================================== user.jobs.eta-never-past (Jobs)
  await s.click({ testid: 'jobs-manage' })
  await s.waitForText(/Done by/)
  const a1 = await doneBys(s)
  await sleep(6000)
  const a2 = await doneBys(s)
  s.check(a1.length > 0, 'no finish time is shown on the queue')
  for (const d of [...a1, ...a2]) s.check(d.at >= Date.now() - 60000, `a finish time shown is in the past: "${d.text}"`)
  for (let i = 0; i < Math.min(a1.length, a2.length); i++)
    s.check(a2[i].at >= a1[i].at - 60000, `a finish time stepped backwards: "${a1[i].text}" then "${a2[i].text}"`)
  s.covers('user.jobs.eta-never-past')
  await s.click({ testid: 'jobs-back' })

  // =========================================================== user.prep.colours-match-heads (the dragon on the U1's heads)
  // On the Mac the file's colours meet the heads the printer REPORTS on the model page's Colours step, before anything is
  // sliced or sent. A clear mismatch is warned on its row and the confirm reads "Use these colours anyway".
  const selectHead = async (n, word) => {
    const v = await s.eval(`(() => { const el = document.querySelector('[data-testid="mp-head-${n}"]'); const o = [...el.options].find((x) => x.text.toLowerCase().includes(${JSON.stringify(word)})); if (!o) return null
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, o.value); el.dispatchEvent(new Event('change', { bubbles: true })); return o.value })()`)
    s.check(v !== null, `no head reported as ${word} for colour ${n}`)
  }
  await s.click({ testid: 'nav-make' })
  for (let i = 0; i < 6 && (await s.count({ testid: 'make-home' })) === 0; i++) {
    if ((await s.count({ testid: 'mp-back' })) > 0) await s.click({ testid: 'mp-back' })
    else if ((await s.count({ testid: 'make-back' })) > 0) await s.click({ testid: 'make-back' })
    await sleep(300)
  }
  await s.waitFor({ text: 'Borealis dragon' }, { timeout: 20000 })
  await s.click({ css: '[data-testid^="make-mine-"]', index: await s.eval(`[...document.querySelectorAll('[data-testid^="make-mine-"]')].findIndex((e) => e.innerText.includes('Borealis dragon'))`) })
  await s.waitFor({ testid: 'model-page' })
  await s.waitFor({ css: '[data-testid="mp-button"], [data-testid="mp-printer"]' }, { timeout: 30000 })
  if ((await s.count({ testid: 'mp-printer-snapmaker-u1' })) === 0 && (await s.count({ testid: 'mp-printer-change' })) === 0) await s.click({ testid: 'mp-button' })
  if ((await s.count({ testid: 'mp-printer-snapmaker-u1' })) === 0) await s.click({ testid: 'mp-printer-change' })
  await s.click({ testid: 'mp-printer-snapmaker-u1' })
  await s.waitFor({ testid: 'mp-reported' }, { timeout: 30000 })
  // The page may have been kept on another printer (Print on a different printer, above): wait for the U1's own report.
  await s.until(async () => /U1/.test(await s.text({ testid: 'mp-reported' })), 'the colours step never read the U1', 30000).catch(() => {})
  const reported = await s.text({ testid: 'mp-reported' })
  s.check(/U1/.test(reported) && /green/i.test(reported), `the colours step does not say what the U1 reports loaded: "${reported}"`)
  await s.until(async () => (await s.count({ css: '[data-testid^="mp-colour-"]' })) === 2, 'the two-colour dragon never showed two colour rows', 30000)
  const rowsText = await s.eval(`[...document.querySelectorAll('[data-testid^="mp-colour-"]')].map((r) => r.getAttribute('data-testid') + '|' + r.innerText.replace(/\\s+/g, ' '))`)
  s.check(rowsText.length === 2, `the two-colour dragon shows ${rowsText.length} colour rows`)
  const redN = Number((rowsText.find((t) => /red/i.test(t)) ?? '').split('|')[0].replace('mp-colour-', ''))
  const greenN = Number((rowsText.find((t) => /green/i.test(t)) ?? '').split('|')[0].replace('mp-colour-', ''))
  s.check(redN > 0 && greenN > 0, `the dragon's rows are not its green and red: ${rowsText}`)
  // Each colour on a head of its own colour: no warning (green on the U1's neon green counts as green).
  await selectHead(greenN, 'green')
  await selectHead(redN, 'orange')
  await sleep(500)
  s.check((await s.count({ testid: `mp-mismatch-${greenN}` })) === 0, 'green on the green head was warned')
  s.check((await s.count({ testid: `mp-mismatch-${redN}` })) === 0, 'red on the orange head (the same family, by the hub\'s rule) was warned')
  // Red onto the GREEN head: a clear mismatch (CIEDE2000 65), warned on the row, and the confirm says so.
  await selectHead(redN, 'green')
  await s.waitFor({ testid: `mp-mismatch-${redN}` })
  const warn = await s.text({ testid: `mp-mismatch-${redN}` })
  s.check(/different colour/.test(warn), `the mismatch warning does not say so: "${warn}"`)
  s.check((await s.text({ testid: 'mp-confirm' })) === 'Use these colours anyway', 'the confirm does not ask for an explicit yes on a mismatch')
  s.check((await s.count({ testid: 'mp-button' })) === 0, 'Slice is offered before the mismatch is confirmed')
  await s.shot('colours-mismatch')
  await s.click({ testid: 'mp-confirm' })
  await s.waitFor({ testid: 'mp-confirmed' })
  s.covers('user.prep.colours-match-heads')

  // =========================================================== mac.printsheet.choose + mac.printsheet.start
  // The idle Bambu A1 (its AMS reports what is loaded): the dragon, sliced for it once in the Mac's slice turn, printed
  // from the print sheet. (The single-head SV08 Max reports no loaded filament, so it has no colours to match.)
  const A1 = 'bambu-a1'
  if ((await s.count({ testid: 'mp-printer-change' })) > 0) await s.click({ testid: 'mp-printer-change' })
  else if ((await s.count({ testid: 'mp-unconfirm' })) > 0) { await s.click({ testid: 'mp-unconfirm' }); await s.click({ testid: 'mp-printer-change' }) }
  await s.click({ testid: `mp-printer-${A1}` })
  await s.waitFor({ testid: `mp-printer-${A1}` }, { gone: true })
  await s.settle()
  await s.until(async () => (await s.count({ css: '[data-testid^="mp-head-"]' })) === 2, 'the A1 colour rows never showed', 30000)
  for (const n of [1, 2]) {
    const has = await s.eval(`document.querySelector('[data-testid="mp-head-${n}"]').value`)
    if (!has) await s.eval(`(() => { const el = document.querySelector('[data-testid="mp-head-${n}"]'); const o = [...el.options].find((x) => x.value !== '');
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, o.value); el.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  }
  const confirmOpen = () => s.eval(`(() => { const b = document.querySelector('[data-testid="mp-confirm"]'); return !!b && !b.disabled })()`)
  await s.until(confirmOpen, 'Confirm never opened for the A1', 30000)
  await s.click({ testid: 'mp-confirm' })
  await s.waitFor({ testid: 'mp-confirmed' })
  s.check(/^Slice for Bambu A1$/.test(await s.text({ testid: 'mp-button' })), `after Confirm the button reads "${await s.text({ testid: 'mp-button' })}"`)
  await s.sliceTurn(async () => {
    await s.click({ testid: 'mp-button' })
    await s.until(async () => (await s.count({ testid: 'mp-slice-failed' })) || (await s.count({ testid: 'mp-preview' })), 'the slice never ended', 300000)
  })
  s.check((await s.count({ testid: 'mp-preview' })) === 1, `the dragon slice for the A1 failed: ${await s.text({ css: '[data-testid="model-page"]' })}`)
  const slicedBed = Number((await s.text({ testid: 'mp-figures' })).match(/(\d+)°\s*bed/)?.[1])
  s.check(slicedBed >= 50, `the slice's bed is ${slicedBed}°, under the 50° floor`)
  await s.until(async () => (await s.text({ testid: 'mp-button' })) === 'Print', 'after slicing the button does not read Print')
  // The sheet: "Print <name>" with copies, time and finish. The A1 cannot be sent a file from the Mac yet, so Print now is
  // disabled with that reason and the queue is chosen (its plate check hidden); Add to the queue adds once, sends nothing.
  // Print now itself is proved below on the SV08 Max, a printer the Mac can send to.
  mark = s.commands().length
  const qBefore = (await invoke(s, 'queue_view')).entries.length
  await s.click({ testid: 'mp-button' })
  await s.waitFor({ testid: 'print-sheet' })
  const sheet = await s.text({ testid: 'print-sheet' })
  s.check(/Print Borealis dragon/.test(sheet) && /1 copy/.test(sheet) && /\d+ h \d+ m/.test(sheet) && /finishes about \d{2}:\d{2}/.test(sheet), `the sheet does not say "Print <name>" with copies, time and finish: "${sheet}"`)
  const radio = (id) => s.eval(`(() => { const i = document.querySelector('[data-testid="${id}"] input'); return i ? { checked: i.checked, disabled: i.disabled } : null })()`)
  s.check((await radio('print-now'))?.disabled === true, 'Print now is offered for a printer the Mac cannot send to')
  s.check(/cannot be sent a file from here yet/.test(await s.text({ testid: 'print-now' })), 'Print now does not give the reason it is disabled')
  // the sheet moves the choice to the queue in an effect, one render after Print now is disabled: wait for it
  await s.until(async () => (await radio('print-queue'))?.checked === true, 'the queue is not chosen when Print now cannot be', 5000)
  s.check((await s.count({ testid: 'print-tick' })) === 0, 'the plate check shows with the queue chosen')
  await s.waitFor({ testid: 'print-other' })
  await s.shot('print-sheet')
  await s.click({ testid: 'print-start' })
  await s.until(async () => (await invoke(s, 'queue_view')).entries.length === qBefore + 1, 'Add to the queue did not add the job once')
  await sleep(1500)
  s.check((await invoke(s, 'queue_view')).entries.length === qBefore + 1, 'Add to the queue added more than one job')
  s.check(acted(s, mark, A1).filter((c) => (c.kind === 'ftps' && /STOR/i.test(c.path ?? '')) || /project_file/.test(JSON.stringify(c))).length === 0, 'Add to the queue sent something to the A1')
  await s.shot('print-sheet-queued')

  await s.click({ testid: 'print-sheet-close' }).catch(() => {})
  await s.waitFor({ testid: 'print-sheet' }, { gone: true })

  // ----- Print now on the SV08 Max: stop its print from this screen's live panel (a fake), slice the Corkscrew tree for it
  // once in the slice turn, then the sheet: Print now chosen, the plate camera, the tick gating Start, Start once.
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ css: `[data-testid="jobs-now-${MAX}"], [data-testid="jobs-back"]` })
  if ((await s.count({ testid: 'jobs-back' })) > 0) await s.click({ testid: 'jobs-back' })
  await s.click({ testid: `jobs-now-${MAX}` })
  await s.waitFor({ text: 'Cancel print', within: '[data-testid="jobs-detail"]' }, { timeout: 30000 })
  await s.click({ text: 'Cancel print', within: '[data-testid="jobs-detail"]' })
  await s.click({ text: 'Cancel the print' })
  await s.until(async () => ['cancelled', 'standby', 'complete'].includes((await s.printerState(MAX)).print_stats?.state), 'the SV08 Max never stopped', 30000)
  await s.click({ testid: 'nav-make' })
  for (let i = 0; i < 6 && (await s.count({ testid: 'make-home' })) === 0; i++) {
    if ((await s.count({ testid: 'mp-back' })) > 0) await s.click({ testid: 'mp-back' })
    else if ((await s.count({ testid: 'make-back' })) > 0) await s.click({ testid: 'make-back' })
    await sleep(300)
  }
  await s.waitFor({ text: 'Corkscrew tree' }, { timeout: 20000 })
  await s.click({ css: '[data-testid^="make-mine-"]', index: await s.eval(`[...document.querySelectorAll('[data-testid^="make-mine-"]')].findIndex((e) => e.innerText.includes('Corkscrew tree'))`) })
  await s.waitFor({ testid: 'model-page' })
  await s.waitFor({ css: '[data-testid="mp-button"], [data-testid="mp-printer"]' }, { timeout: 30000 })
  if ((await s.count({ testid: `mp-printer-${MAX}` })) === 0 && (await s.count({ testid: 'mp-printer-change' })) === 0) await s.click({ testid: 'mp-button' })
  if ((await s.count({ testid: `mp-printer-${MAX}` })) === 0) await s.click({ testid: 'mp-printer-change' })
  await s.click({ testid: `mp-printer-${MAX}` })
  await s.waitFor({ testid: `mp-printer-${MAX}` }, { gone: true })
  await s.settle()
  // The SV08 Max never says what filament it holds, so a one-colour model has nothing to match: no question, straight to
  // Slice: slicing must not need the filament colour.
  await s.waitFor({ testid: 'mp-nothing-to-confirm' }, { timeout: 30000 })
  s.check((await s.count({ testid: 'mp-confirm' })) === 0, 'the SV08 Max asks to confirm colours it cannot report')
  s.check(/doesn.t say what filament is loaded/.test(await s.text({ testid: 'mp-nothing-to-confirm' })), 'the page does not say why there is nothing to match')
  await s.until(async () => (await s.count({ testid: 'mp-button' })) === 1 && (await s.text({ testid: 'mp-button' })) === 'Slice for SV08 Max', 'Slice was not offered for the SV08 Max without a colour question')
  await s.sliceTurn(async () => {
    await s.click({ testid: 'mp-button' })
    await s.until(async () => (await s.count({ testid: 'mp-slice-failed' })) || (await s.count({ testid: 'mp-preview' })), 'the slice never ended', 300000)
  })
  s.check((await s.count({ testid: 'mp-preview' })) === 1, `the Corkscrew tree slice for the SV08 Max failed: ${await s.text({ css: '[data-testid="model-page"]' })}`)
  await s.until(async () => (await s.text({ testid: 'mp-button' })) === 'Print', 'after slicing the button does not read Print')
  mark = s.commands().length
  await s.click({ testid: 'mp-button' })
  await s.waitFor({ testid: 'print-sheet' })
  const sheetMax = await s.text({ testid: 'print-sheet' })
  s.check(/Print Corkscrew tree/.test(sheetMax) && /cop(y|ies)/.test(sheetMax) && /finishes about \d{2}:\d{2}/.test(sheetMax), `the SV08 Max sheet does not say name, copies and finish: "${sheetMax}"`)
  s.check((await radio('print-now'))?.checked === true && (await radio('print-now'))?.disabled === false, 'Print now is not chosen for the free SV08 Max')
  await s.until(async () => (await s.count({ css: '[data-testid="print-camera"] img' })) > 0 || /has no camera/.test(await s.text({ testid: 'print-sheet' })), 'the sheet shows neither the plate camera nor that there is none', 20000)
  const startOff = () => s.eval(`document.querySelector('[data-testid="print-start"]').disabled`)
  s.check(await startOff(), 'Start printing is enabled before the plate is ticked')
  await s.click({ css: '[data-testid="print-tick"] input' })
  await s.until(async () => !(await startOff()), 'ticking the plate did not enable Start printing')
  await s.click({ css: '[data-testid="print-tick"] input' })
  await s.until(startOff, 'unticking the plate did not grey Start printing')
  await s.click({ css: '[data-testid="print-queue"] input' })
  await s.waitFor({ testid: 'print-tick' }, { gone: true })
  await s.click({ css: '[data-testid="print-now"] input' })
  await s.waitFor({ testid: 'print-tick' })
  await s.shot('print-sheet-sv08-max')
  if (await startOff()) await s.click({ css: '[data-testid="print-tick"] input' })
  await s.until(async () => !(await startOff()), 'Start printing never enabled')
  await s.click({ testid: 'print-start' })
  await s.until(async () => (await s.printerState(MAX)).print_stats?.state === 'printing', 'Start printing did not start the SV08 Max', 120000)
  await sleep(2000)
  const sentMax = acted(s, mark, MAX)
  const upMax = sentMax.filter((c) => /upload/i.test(c.path ?? ''))
  const goMax = sentMax.filter((c) => /print\/start|SDCARD_PRINT_FILE/i.test(JSON.stringify(c)))
  s.check(upMax.length === 1, `the file was uploaded ${upMax.length} times, not once`)
  s.check(goMax.length === 1, `the print was started ${goMax.length} times, not once`)
  const bedMax = (await s.printerState(MAX)).heater_bed?.target
  s.check(bedMax >= 50, `the SV08 Max bed target is ${bedMax}°, under the 50° floor`)
  await s.waitForText(/Sent to the SV08 Max/, { timeout: 20000 })
  await s.shot('print-started-sv08-max')
  // Second pass: now busy, Print now is disabled with the reason; Add to the queue adds and starts nothing; Close closes.
  mark = s.commands().length
  const qb2 = (await invoke(s, 'queue_view')).entries.length
  await s.click({ testid: 'mp-button' })
  await s.waitFor({ testid: 'print-sheet' })
  await s.until(async () => (await radio('print-now'))?.disabled === true, 'Print now is offered on the printing SV08 Max')
  await s.until(async () => (await radio('print-queue'))?.checked === true, 'the queue is not chosen for the busy SV08 Max', 5000)
  await s.click({ testid: 'print-start' })
  await s.until(async () => (await invoke(s, 'queue_view')).entries.length === qb2 + 1, 'Add to the queue did not add the job')
  await sleep(1500)
  s.check(acted(s, mark, MAX).filter((c) => /upload|print\/start|SDCARD_PRINT_FILE/i.test(JSON.stringify(c))).length === 0, 'Add to the queue sent something to the SV08 Max')
  if ((await s.count({ testid: 'print-sheet' })) === 0) await s.click({ testid: 'mp-button' })
  await s.waitFor({ testid: 'print-sheet' })
  await s.click({ testid: 'print-sheet-close' })
  await s.waitFor({ testid: 'print-sheet' }, { gone: true })
  s.covers('mac.printsheet.choose', 'mac.printsheet.start')

  // =========================================================== REAL-MAKER CHECK (a fresh workshop)
  await s.reset()
  await s.reload()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await s.click({ testid: 'nav-jobs' })
  await s.waitForText('Any printer', { timeout: 30000 })
  // ---- the "Any printer" job made for the SV08 Max says why it waits while the Voron and the A1 are free.
  await s.waitForText(/SV08 Max is printing\. This file was made for SV08 Max, so the other printers in this queue can't print it\./, { timeout: 30000 })
  await s.shot('maker-any-printer-why')
  s.covers('mac.maker.queue-why')
  // ---- the paused garage print is "Paused now" in history, with its real length (it read "Printing now · <1m").
  await s.click({ testid: 'jobs-show-all' })
  await s.waitFor({ css: '[role="listbox"][aria-label="Prints"]' })
  const garageRow = async () => (await s.eval(`[...document.querySelectorAll('[aria-label="Prints"] .job-row')].map((r) => r.innerText.replace(/\\s+/g, ' ')).find((t) => /Corkscrew tree/.test(t)) ?? ''`))
  await s.until(async () => /Paused now/.test(await garageRow()), 'the paused garage print is not "Paused now" in history (it re-reads every 30 s)', 75000)
  const gr = await garageRow()
  s.check(!/Printing now/.test(gr) && !/<\s?1m/.test(gr), `the paused garage row reads "${gr}"`)
  await s.shot('maker-history-paused')
  s.covers('mac.maker.history-paused')
  // ---- last week's newt can be printed again: its page offers it (the SV08 Max is busy, so through its queue).
  const oldNewt = await s.eval(`[...document.querySelectorAll('[aria-label="Prints"] .job-row')].findIndex((r) => /newt/i.test(r.innerText) && /SV08 Max/.test(r.innerText))`)
  s.check(oldNewt >= 0, 'last week\'s newt is not in the history')
  await s.click({ css: '[aria-label="Prints"] .job-row', index: oldNewt })
  await s.waitFor({ css: '[data-testid="job-print-again"], [data-testid="job-print-again-file"]' }, { timeout: 45000 })
  await s.shot('maker-print-again')
  const again = await s.eval(`(() => { const b = document.querySelector('[data-testid="job-print-again"], button[data-testid="job-print-again-file"], [data-testid="job-print-again-file"] button'); return b ? { text: b.innerText, disabled: b.disabled } : null })()`)
  s.check(!!again && !again.disabled && /Print again|queue/i.test(again.text), `Print again is not offered: ${JSON.stringify(again)}`)
  s.covers('mac.maker.print-again')

  const errors = await s.pageErrors()
  if (errors.length) console.log(`  page errors (not failing the run): ${errors.join(' | ')}`)
  console.log(`  jobs sweep body: ${((Date.now() - t0) / 1000).toFixed(0)} s`)
})
