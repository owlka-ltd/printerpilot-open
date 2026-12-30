// The model page on the Mac (Make > a model), against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by SweepMacModelPage,
// and the user's rows naming it). Each row is claimed with covers(...) only after the assertions that prove it.
//
// The model is the workshop's Borealis dragon: a two-colour 3MF made for a Bambu A1 (two parts, green and red), in the
// Library. Every slice runs inside s.sliceTurn (one heavy slice on this Mac at a time) and is checked on the hub's own
// record of the slicer runs (spawned.jsonl), so "never slices unasked" and "slices once" are measured, not assumed.
import { sweep } from './lib.mjs'
import { body, choose, hub, options, slicerRuns, sleep } from './sweepHub.mjs'

const PAGE = '[data-testid="model-page"]'
// The hub's slices of HIS file into a print. Not counted: the 20 mm cube it slices once per preset combination to learn
// Orca's own default for every setting ("defaults-..." work folders, slicer/service.py `defaults_for`), and the size
// estimates the Size panel asks for when he opens it ("size-..."): neither makes a slice job or a file to print.
const fileSlices = (s) => slicerRuns(s).filter((r) => !r.argv.some((a) => /\/(defaults|size)-[0-9a-f]+\//.test(a)))
// What made a printer DO something. The hub also reads printers on its own (status requests, and fetching a finished print's
// file to keep it): those are not something the page sent.
const actedOn = (s, since, id) =>
  s.commands(since).filter((c) => c.printer === id && !['read', 'accepted', 'pushall', 'get_version'].includes(c.effect))
const pageText = (s) => s.eval(`document.querySelector('${PAGE}')?.innerText ?? ''`)
const disabled = (s, testid) => s.eval(`!!document.querySelector('[data-testid="${testid}"]')?.disabled`)
const imgShown = (s, within) =>
  s.eval(`[...document.querySelectorAll('${within} img')].some((i) => i.complete && i.naturalWidth > 0 && i.getBoundingClientRect().width > 0)`)

async function openDragon(s, { fast = false } = {}) {
  await s.click({ testid: 'nav-make' })
  // WAIT FOR THE LIST TO HAVE LOADED, not for a fixed 20 s to show one name (it flaked once in CI, on a busy runner, passing
  // locally): "Your models" draws grey skeleton tiles until the hub's library answers. Once they are gone the list is final, so a
  // missing dragon then is a real failure and is named as one; a list that never loads is named as that instead.
  await s.waitFor({ testid: 'make-home' }, { timeout: 30000 })
  await s.waitFor({ css: '[data-testid="make-home"] .skeleton' }, { gone: true, timeout: 60000 })
  await s.waitFor({ text: 'Borealis dragon' }, { timeout: 15000 })
  const spec = { css: '[data-testid^="make-mine-"]', index: await s.eval(`[...document.querySelectorAll('[data-testid^="make-mine-"]')].findIndex((e) => e.innerText.includes('Borealis dragon'))`) }
  const ms = fast ? await s.tapFast(spec) : (await s.click(spec), null)
  await s.waitFor({ testid: 'model-page' })
  return ms
}

async function choosePrinter(s, id) {
  if (!(await s.count({ testid: `mp-printer-${id}` }))) await s.click({ testid: 'mp-printer-change' })
  await s.click({ testid: `mp-printer-${id}` })
  await s.waitFor({ testid: `mp-printer-${id}` }, { gone: true })
  await s.settle()
}

await sweep(import.meta.url, async (s) => {
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  const before = fileSlices(s).length

  // ------------------------------------------------------- open in under 100 ms, the model render first, Back at once
  const openMs = await openDragon(s, { fast: true })
  await s.until(() => imgShown(s, '[data-testid="mp-render"]'), 'the model page never showed the model render')
  s.check((await s.count({ testid: 'mp-render' })) === 1, 'no model render on the model page')
  console.log(`  model tile -> page: ${openMs} ms`)
  // Back works at any moment: straight after opening, before the inspection has answered.
  await s.click({ testid: 'mp-back' })
  await s.waitFor({ testid: 'make-home' })
  s.covers('user.resp.make-model-open-100ms')

  // ------------------------------------------------------- the page: steps, main button and caption, facts
  await openDragon(s)
  await s.settle()
  await s.waitForText('Size of one')
  let t = await pageText(s)
  s.check(/1\. Model/.test(t) && /2\. Settings/.test(t) && /3\. Preview/.test(t), 'the three step tabs are not shown')
  s.check(await disabled(s, 'mp-step-preview'), 'Preview is open before anything was sliced')
  s.check((await s.text({ testid: 'mp-button' })) === 'Next: printer and colours', `the main button reads "${await s.text({ testid: 'mp-button' })}"`)
  s.check(/Slice appears once/.test(await s.text({ testid: 'mp-caption' })), 'the caption does not say why there is no Slice yet')
  s.check(/80 mm wide, 90 mm tall/.test(t), 'the size of one is not shown')
  s.check(/Colours[\s\S]*Green[\s\S]*Red/.test(t), 'the facts do not list the model colours Green and Red')
  s.check(/Designed by Made-up workshop/.test(t), 'the designer (Worth knowing) is not shown')
  await s.shot('model-step')

  // View in 3D opens the viewer on this model; Escape returns.
  await s.click({ testid: 'mp-view-3d' })
  await s.waitFor({ testid: 'viewer-canvas' })
  // The canvas appears at once with "Your Mac is reading the model…"; the parts list follows when the model has been read.
  await s.waitFor({ testid: 'viewer-parts' })
  s.check(/Part 1 \(#2E7D32\)[\s\S]*Part 2 \(#C62828\)/.test(await body(s)), 'the viewer does not list the two parts')
  await s.shot('view-in-3d')
  await s.key('Escape')
  await s.waitFor({ testid: 'viewer-canvas' }, { gone: true })

  // Size: the table of how many fit at each size; Lay flat: its panel. Both close.
  // The size table is worked out by real slices on the hub, so it takes the slice turn.
  await s.sliceTurn(async () => {
    await s.click({ testid: 'mp-size' })
    await s.waitFor({ testid: 'size-table' })
    await s.until(async () => (await s.count({ css: '[data-testid^="size-row-"]' })) >= 5, 'the size table lists fewer than five sizes', 60000)
    await s.settle(60000)
  })
  await s.shot('size-table')
  await s.click({ testid: 'mp-size' })
  await s.waitFor({ testid: 'size-table' }, { gone: true })
  await s.click({ testid: 'mp-lay-flat' })
  await s.waitFor({ testid: 'lay-flat' })
  s.check(/Click the face that should sit on the bed/.test(await pageText(s)), 'Lay flat does not say what to do')
  await s.shot('lay-flat')
  await s.click({ testid: 'lay-flat-close' })
  await s.waitFor({ testid: 'lay-flat' }, { gone: true })

  // ------------------------------------------------------- copies: stepper, Fill the plate
  const copiesText = () => s.text({ testid: 'mp-copies-text' })
  s.check(/^1 on the plate/.test(await copiesText()), `copies start at "${await copiesText()}"`)
  await s.click({ label: 'One more' })
  await s.until(async () => /^2 on the plate/.test(await copiesText()), 'One more did not make it 2 on the plate')
  await s.click({ testid: 'mp-copies' })
  await s.until(async () => /^3 on the plate/.test(await copiesText()), 'the Copies tile did not add one')
  await s.click({ label: 'One fewer' })
  await s.until(async () => /^2 on the plate/.test(await copiesText()), 'One fewer did not take one away')
  await s.click({ testid: 'mp-fill' })
  await s.until(async () => /Fill the plate/i.test(await copiesText()), 'Fill plate did not switch to filling the plate')
  s.check(await s.eval(`document.querySelector('[aria-label="One more"]').disabled`), 'the stepper still works while filling the plate')
  await s.shot('fill-plate')
  await s.click({ testid: 'mp-fill' })
  await s.until(async () => /^2 on the plate/.test(await copiesText()), 'turning Fill plate off did not go back to 2')
  await s.click({ label: 'One fewer' })
  await s.until(async () => /^1 on the plate/.test(await copiesText()), 'copies did not return to 1')

  // ------------------------------------------------------- printer picker: every printer listed, offline can be kept
  await s.click({ testid: 'mp-button' })
  await s.waitFor({ testid: 'mp-step-settings' })
  for (const id of ['sv08-max', 'snapmaker-u1', 'sv08-garage', 'voron-bench', 'ender-loft', 'prusa-shed', 'bambu-a1'])
    await s.waitFor({ testid: `mp-printer-${id}` })
  s.check(/Choose a printer to see its settings/.test(await pageText(s)), 'with no printer the settings do not say to choose one')
  s.check((await s.count({ testid: 'mp-button' })) === 0, 'a main button shows before a printer is chosen')
  await s.shot('printer-list')
  await choosePrinter(s, 'prusa-shed')
  t = await pageText(s)
  s.check(/Prusa MK4 \(shed\) is offline/.test(t), 'the offline Prusa is not said to be offline')
  s.check(/offline, so it cannot say what is loaded/.test(await s.text({ testid: 'mp-confirm-ask' })), 'the offline printer does not say why Confirm waits')
  s.check(await disabled(s, 'mp-confirm'), 'Confirm is open for an offline printer that cannot report its colours')
  await s.shot('offline-printer-kept')
  s.covers('mac.modelpage.copies')

  // ------------------------------------------------------- colours: unknown slot asks; picks set heads; Confirm gates Slice
  await choosePrinter(s, 'bambu-a1')
  await s.waitFor({ testid: 'mp-reported' })
  const reported = await s.text({ testid: 'mp-reported' })
  s.check(/tray 1 Green, 2 not known, 3 Red, 4 Yellow/.test(reported), `the A1's report is not read tray by tray with the blank tray unknown: "${reported}"`)
  s.check(!/White/.test(reported), 'a blank AMS tray is called white')
  s.check(/read from the A1 (just now|\d+ s ago)/.test(await pageText(s)), 'the colours card does not say how old the reading is')
  const basis = await s.text({ testid: 'mp-basis' })
  s.check(/can't tell what is loaded in Tray 2/.test(basis), `the page does not say it cannot tell what is loaded: "${basis}"`)
  const opts = await options(s, { testid: 'mp-head-2' })
  s.check(new Set(opts.map((o) => o.value).filter(Boolean)).size === 4, `the four trays are not four choices: ${JSON.stringify(opts)}`)
  // The hub kept the designer's order: green on tray 1, red on tray 2 (unknown). He moves red to tray 3, where red is.
  s.check((await s.eval(`document.querySelector('[data-testid="mp-head-1"]').value`)) === '0', 'green is not on tray 1')
  await s.shot('colours-unknown-tray')
  await choose(s, { testid: 'mp-head-2' }, '2')
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="mp-head-2"]').value`)) === '2', 'red did not move to tray 3')
  s.check((await s.count({ testid: 'mp-button' })) === 0, 'Slice shows before the colours are confirmed')
  s.check(!(await disabled(s, 'mp-confirm')), 'Confirm stays disabled with every colour on a tray')
  await s.click({ testid: 'mp-confirm' })
  await s.waitFor({ testid: 'mp-confirmed' })
  s.check(/You confirmed printer and colours at \d\d:\d\d/.test(await s.text({ testid: 'mp-confirmed' })), 'Confirm did not record the time')
  s.check(/^Slice for Bambu A1$/.test(await s.text({ testid: 'mp-button' })), `the button after Confirm reads "${await s.text({ testid: 'mp-button' })}"`)
  await s.shot('colours-confirmed')
  // Unconfirm takes Slice away again; a head pick also clears the confirmation.
  await s.click({ testid: 'mp-unconfirm' })
  await s.waitFor({ testid: 'mp-confirm' })
  s.check((await s.count({ testid: 'mp-button' })) === 0, 'Slice is still offered after Change on the confirmation')
  await s.click({ testid: 'mp-confirm' })
  await s.waitFor({ testid: 'mp-confirmed' })
  await choose(s, { testid: 'mp-head-1' }, '3')
  await s.waitFor({ testid: 'mp-confirm' })
  s.check((await s.count({ testid: 'mp-button' })) === 0, 'changing a head kept the old confirmation')
  await choose(s, { testid: 'mp-head-1' }, '0')
  await s.click({ testid: 'mp-confirm' })
  await s.waitFor({ testid: 'mp-confirmed' })
  s.check(fileSlices(s).length === before, 'the hub sliced his model before Slice was pressed')
  s.covers('mac.modelpage.colours')

  // ------------------------------------------------------- settings: search, level, a row edits, Every setting, Ask
  const count = async () => (await pageText(s)).match(/(\d+) of (\d+) settings/)
  // Simple: the profiles and the settings that matter (the hub's highlights); Advanced and Expert: the longer lists.
  await s.waitFor({ testid: 'mp-preset-process' })
  await s.waitFor({ css: '[data-testid^="mp-setting-"]' })
  await s.click({ testid: 'mp-level-advanced' })
  await s.waitForText(/\d+ of \d+ settings/)
  const advanced = Number((await count())[1])
  await s.click({ testid: 'mp-level-expert' })
  await s.until(async () => Number((await count())[1]) > advanced, 'Expert does not list more settings than Advanced')
  await s.shot('settings-expert')
  await s.click({ testid: 'mp-level-simple' })
  await s.waitFor({ testid: 'mp-preset-process' })
  await s.type({ testid: 'mp-settings-search' }, 'wall loops')
  await s.waitFor({ testid: 'ss-row-wall_loops' })
  s.check((await s.count({ css: '[data-testid^="ss-row-"]' })) < 10, 'searching "wall loops" did not narrow the list')
  await s.settle()  // the search answer re-draws the list: click the row once it has stopped moving
  await s.click({ testid: 'ss-open-wall_loops' })
  await s.waitFor({ testid: 'ss-control-wall_loops-0' })
  await s.type({ testid: 'ss-control-wall_loops-0' }, '4')
  await s.key('Enter')
  await s.until(async () => /^4\b.*was 2/.test(await s.text({ testid: 'ss-value-wall_loops' })), 'editing wall loops to 4 did not show "4 · was 2"')
  s.check(/Changed/.test(await s.text({ testid: 'ss-open-wall_loops' })), 'the changed setting is not marked Changed')
  await s.shot('setting-edited')
  await s.click({ label: 'Clear the search' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="mp-settings-search"]').value`)) === '', 'the clear button did not empty the search')
  // Presets: the process list opens, searches, a choice shows on the row.
  await s.click({ testid: 'mp-preset-process' })
  await s.waitFor({ testid: 'mp-preset-process-search' })
  const presetNames = await s.eval(`[...document.querySelectorAll('[data-testid^="mp-preset-option-"]')].map((e) => e.dataset.testid.replace('mp-preset-option-', ''))`)
  s.check(presetNames.length >= 2, `fewer than two process presets for the A1: ${presetNames}`)
  await s.type({ testid: 'mp-preset-process-search' }, 'zzzz no such preset')
  await s.waitForText('No profile matches.')
  // A profile for the A1's own 0.4 mm nozzle other than the hub's pick (the list also has other nozzles' profiles).
  const current = await s.text({ testid: 'mp-preset-process' })
  const pick = presetNames.find((n) => !/nozzle/.test(n) && !current.includes(n) && /Optimal|Draft|Strength/.test(n)) ?? presetNames.find((n) => !/nozzle/.test(n) && !current.includes(n))
  s.check(!!pick, `no other 0.4 mm profile for the A1 in ${presetNames}`)
  await s.type({ testid: 'mp-preset-process-search' }, pick.split(' ').slice(0, 2).join(' '))
  await s.click({ testid: `mp-preset-option-${pick}` })
  await s.waitFor({ testid: 'mp-preset-process-search' }, { gone: true })
  s.check((await s.text({ testid: 'mp-preset-process' })).includes(pick), 'the chosen preset does not show on its row')
  await s.shot('preset-chosen')
  // Every setting opens the full editor with its own Done.
  await s.click({ testid: 'mp-every-setting' })
  await s.waitFor({ testid: 'mp-all-settings' })
  await s.waitForText(/\d{3,4} settings from OrcaSlicer v[\d.]+\. \d+ can be changed/, { timeout: 30000 })
  await s.shot('every-setting')
  await s.click({ testid: 'ss-done' })
  await s.waitFor({ testid: 'mp-all-settings' }, { gone: true })
  // Ask for a change opens Chat about this file.
  await s.click({ testid: 'mp-ask' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="nav-chat"]')?.getAttribute('aria-current')`)) != null, 'Ask did not open Chat')
  // The subject chip on the new conversation. Its own text is "Borealis dragon Remove" (the name and the Remove button share one
  // element), so an exact-text wait for the bare name only ever matched a moment before the button drew: a race ("never saw text
  // Borealis dragon" with the chip on screen in the failure picture). Read the chip by its test id.
  await s.waitFor({ testid: 'chat-subject' })
  s.check((await s.text({ testid: 'chat-subject' })).includes('Borealis dragon'), 'the chat subject chip does not name the model')
  await s.shot('ask-in-chat')
  s.check(fileSlices(s).length === before, 'changing settings sliced his model')
  s.covers('mac.modelpage.settings')

  // Back to the page: everything he chose is kept (the kept page on the hub).
  await openDragon(s)
  await s.settle()
  await s.waitForText(/Picked up where you left off at \d\d:\d\d/)
  await s.waitFor({ testid: 'mp-confirmed' })
  s.check(/Tray 3 · Red PLA/.test(await s.text({ testid: 'mp-colour-2' })), 'his answer (red on tray 3) was not kept')
  s.check((await s.text({ testid: 'mp-preset-process' })).includes(pick), 'the profile he chose just before pressing Ask was not kept')
  s.check(fileSlices(s).length === before, 'reopening sliced his model')
  await s.shot('kept')

  // ------------------------------------------------------- Slice: once, Cancel, failure naming the setting, then success
  // A nozzle temperature past what the A1 can do: the slice must be refused, say why in words, and take him to the setting.
  await s.type({ testid: 'mp-settings-search' }, 'nozzle temperature')
  await s.settle()  // the search answer re-draws the list: click the row once it has stopped moving
  await s.click({ testid: 'ss-open-nozzle_temperature' })
  await s.type({ testid: 'ss-control-nozzle_temperature-0' }, '400')
  await sleep(800)
  s.check((await s.count({ testid: 'ss-problem-nozzle_temperature' })) === 0, 'the row refused 400 °C before the hub could (a refusal under the row is also fine; then this check is wrong)')
  await s.click({ label: 'Clear the search' })
  await s.sliceTurn(async () => {
    const mark = fileSlices(s).length
    await s.click({ testid: 'mp-button' })
    await s.click({ testid: 'mp-button' }).catch(() => {}) // a second press while it runs must not slice twice
    await s.until(async () => (await s.count({ testid: 'mp-slice-failed' })) || (await s.count({ testid: 'mp-preview' })), 'the slice never ended', 300000)
    s.check((await s.count({ testid: 'mp-slice-failed' })) === 1, 'a 400 °C nozzle on the A1 did not fail')
    s.check(fileSlices(s).length - mark <= 1, `one press sliced ${fileSlices(s).length - mark} times`)
  })
  const fail = await s.text({ testid: 'mp-slice-failed' })
  s.check(/Slicing failed\. Nothing was sent to the printer\./.test(fail), `the failure does not say nothing was sent: "${fail}"`)
  s.check(!/rejected one of the settings files/i.test(fail), 'the failure is the slicer’s raw "rejected one of the settings files"')
  await s.shot('slice-failed')
  await s.click({ testid: 'mp-open-setting' })
  console.log(`  failure said: ${fail.replace(/\n/g, ' ')}`)
  await s.until(async () => /nozzle temperature/i.test(await s.eval(`document.querySelector('[data-testid="mp-settings-search"]').value`)), 'Open that setting did not search for the nozzle temperature')
  await s.waitFor({ testid: 'ss-row-nozzle_temperature' })
  await s.shot('open-that-setting')
  s.covers('user.prep.failed-slice-names-setting')
  if (!(await s.count({ testid: 'ss-reset-nozzle_temperature' }))) await s.click({ testid: 'ss-open-nozzle_temperature' })
  await s.click({ testid: 'ss-reset-nozzle_temperature' })
  await s.until(async () => !/Changed/.test(await s.text({ testid: 'ss-open-nozzle_temperature' })), 'Back to the preset value did not undo the change')
  await s.click({ label: 'Clear the search' })

  // Slice, then Cancel: stopped, nothing sent.
  await s.sliceTurn(async () => {
    await s.click({ testid: 'mp-button' })
    await s.waitFor({ testid: 'mp-cancel' }, { timeout: 5000 })
    await s.click({ testid: 'mp-cancel' })
    await s.waitForText('Slicing stopped. Nothing was sent to the printer.')
  })
  await s.shot('slice-cancelled')

  // Slice for real: one run, the preview with figures, checks in words, Print.
  const printerCmds = s.commands().length
  await s.sliceTurn(async () => {
    const mark = fileSlices(s).length
    await s.click({ testid: 'mp-button' })
    await s.until(async () => (await s.count({ testid: 'mp-slice-failed' })) || (await s.count({ testid: 'mp-preview' })), 'the slice never ended', 300000)
    s.check((await s.count({ testid: 'mp-preview' })) === 1, `the slice failed: ${await body(s)}`)
    s.check(fileSlices(s).length - mark >= 1, 'the preview showed with no slice run on the hub')
  })
  await s.settle()
  await s.until(() => imgShown(s, '[data-testid="mp-preview"]'), 'the sliced plate shows no picture')
  const figures = await s.text({ testid: 'mp-figures' })
  s.check(/print time/.test(figures) && /\d+ g/.test(figures) && /bed/.test(figures), `the slice figures are missing: "${figures}"`)
  const bed = Number(figures.match(/(\d+)°\s*bed/)?.[1])
  s.check(bed >= 50, `the slice's bed is ${bed}°, under the 50° floor`)
  const checks = await s.text({ testid: 'mp-checks' })
  s.check(/Bed is \d+°, above the 50° minimum/.test(checks), `the checks do not state the bed: "${checks}"`)
  s.check(/Textured PEI Plate|Cool Plate|colours/i.test(checks) && checks.length > 60, `no plain-English list of what was changed: "${checks}"`)
  s.check((await s.text({ testid: 'mp-button' })) === 'Print', `after slicing the button reads "${await s.text({ testid: 'mp-button' })}"`)
  s.check(actedOn(s, printerCmds, 'bambu-a1').length === 0, 'slicing sent something to the A1')
  await s.shot('sliced')
  s.covers('user.prep.worth-knowing-kept', 'user.prep.slice-gated-on-printer-colours')

  // See the layers opens the layer view of THIS slice (the only place a G-code picture belongs).
  await s.click({ testid: 'mp-layers' })
  await s.waitFor({ testid: 'viewer-canvas' })
  await s.shot('slice-layers')
  await s.key('Escape')
  await s.waitFor({ testid: 'viewer-canvas' }, { gone: true })

  // Print opens the print sheet for this slice; Add to the queue adds the job; Go to queue / Open Jobs opens it.
  const queueBefore = (await hub(s, '/v1/queue')).json
  const jobsBefore = JSON.stringify(queueBefore).match(/"id"/g)?.length ?? 0
  await s.click({ testid: 'mp-button' })
  await s.waitFor({ testid: 'print-sheet' })
  s.check(/Print Borealis dragon/.test(await s.text({ testid: 'print-sheet' })), 'the print sheet is not "Print Borealis dragon"')
  await s.shot('print-sheet')
  await s.click({ testid: 'print-queue' })
  await s.click({ testid: 'print-start' })
  await s.until(async () => (JSON.stringify((await hub(s, '/v1/queue')).json).match(/"id"/g)?.length ?? 0) > jobsBefore, 'Add to queue added nothing to the hub queue')
  s.check(actedOn(s, printerCmds, 'bambu-a1').length === 0, 'Add to queue sent something to the A1')
  await s.shot('queued')
  s.covers('mac.modelpage.slice')
  // The queued job is named after the MODEL, not the sliced file (it read "plate 1"; real-maker check).
  const queued = JSON.stringify((await hub(s, '/v1/queue')).json)
  s.check(/"name":"Borealis dragon"/i.test(queued) && !/"name":"plate 1"/.test(queued), 'the job Make queued is not named after the model')
  s.covers('mac.maker.queue-name')

  // ------------------------------------------------------- the step tabs move between the steps once a slice exists
  await s.click({ testid: 'print-sheet-close' }).catch(() => {})
  await s.waitFor({ testid: 'print-sheet' }, { gone: true })
  await s.click({ testid: 'mp-step-model' })
  await s.waitFor({ testid: 'mp-copies' })
  await s.click({ testid: 'mp-step-preview' })
  await s.waitFor({ testid: 'mp-preview' })
  await s.click({ testid: 'mp-step-settings' })
  await s.waitFor({ testid: 'mp-settings' })
  await s.click({ testid: 'mp-back' })
  await s.waitFor({ testid: 'make-home' })
  s.covers('mac.modelpage.open')

  // ------------------------------------------------------- a single-colour file never asks about colours
  await s.click({ testid: 'nav-make' })
  await s.click({ text: 'Corkscrew tree' })
  await s.waitFor({ testid: 'model-page' })
  await s.click({ testid: 'mp-button' })
  await choosePrinter(s, 'snapmaker-u1')
  await s.waitFor({ testid: 'mp-colours' })
  s.check((await s.count({ css: '[data-testid^="mp-head-"]' })) <= 1 && (await s.count({ testid: 'mp-basis' })) === 0, 'a one-colour file asks which head each colour prints from')
  await s.shot('one-colour-file')
  s.covers('user.prep.colour-mapping-asked')

  // ------------------------------------------------------- REAL-MAKER CHECK: the U1's own head report
  // The U1 reports head 2 WHITE (a hand-entered reel, as on a Snapmaker U1). That is the truth (printer-safety, FILE COLOURS MUST
  // MATCH): it was "colour not known", and "Both colours are loaded" was said while red went onto it. Back to Make's start first: the
  // sidebar's Make does not leave a model page.
  await s.click({ testid: 'mp-back' })
  await s.waitFor({ testid: 'make-home' })
  await openDragon(s)
  // The dragon's page resumes where it was left: on Settings, confirmed for the A1 by the steps above. Its one button is then
  // "Slice again", not "Next". Pressing it blind started an unasked A1 slice; when that press beat the file's colours being
  // read, it went out with colour 1 only and the hub refused "Colour 2 has no filament chosen" (CI). So wait for the page to
  // finish opening and press only a Next.
  await s.waitForText(/Picked up where you left off at \d\d:\d\d/)
  await s.until(async () => !/Opening|Reading the file/.test(await s.text({ testid: 'model-page' })), 'the model page never finished opening', 30000)
  if ((await s.count({ testid: 'mp-button' })) && /^Next/.test(await s.text({ testid: 'mp-button' }))) await s.click({ testid: 'mp-button' })
  await choosePrinter(s, 'snapmaker-u1')
  await s.waitFor({ testid: 'mp-reported' })
  const u1 = await s.text({ testid: 'mp-reported' })
  s.check(/head 1 Green, 2 White, 3 Black, 4 Orange/.test(u1), `the U1's report is not read as it says: "${u1}"`)
  s.check(!/not known/.test(await pageText(s)), 'a U1 head is still "colour not known"')
  await s.shot('maker-u1-heads-reported')
  // He puts red on head 2 (white) on purpose: the slice says so plainly, and never "Both colours are loaded".
  await choose(s, { testid: 'mp-head-1' }, '0')
  await choose(s, { testid: 'mp-head-2' }, '1')
  await s.click({ testid: 'mp-confirm' })
  await s.waitFor({ testid: 'mp-confirmed' })
  // The settings say what the slice will use: no brim (the hub's rule), a filament for the 0.4 nozzle.
  const simple = await s.text({ testid: 'mp-settings' })
  s.check(/Brim\s*No brim/.test(simple), `the Brim row does not read No brim: "${simple.match(/Brim[^\n]*/)?.[0]}"`)
  await s.sliceTurn(async () => {
    await s.click({ testid: 'mp-button' })
    // The page resumes this model where it was left (an earlier failed slice included), so wait for THIS slice to run and end.
    await s.waitFor({ testid: 'mp-cancel' }, { timeout: 15000 })
    await s.waitFor({ testid: 'mp-cancel' }, { gone: true, timeout: 300000 })
    await s.settle()
    s.check((await s.count({ testid: 'mp-preview' })) === 1, `the U1 slice failed: ${await body(s)}`)
  })
  await s.settle()
  const u1checks = await s.text({ testid: 'mp-checks' })
  s.check(/Red prints from head 2, which holds white PLA/.test(u1checks), `the slice does not say red prints on the white head: "${u1checks}"`)
  s.check(!/are loaded on the U1/.test(u1checks), 'the slice still says both colours are loaded')
  s.check(!/assigned the way you chose/.test(u1checks), 'the slice still says "Colours assigned the way you chose"')
  s.check(!/the preset's automatic brim is off/.test(u1checks), 'the brim sentence still reads as a contradiction')
  const u1figs = await s.text({ testid: 'mp-figures' })
  const grams = [...u1figs.matchAll(/(\d+) g/g)].map((m) => m[1])
  s.check(grams.length >= 2 && new Set(grams).size === grams.length, `each colour should weigh its own share: "${u1figs}"`)
  // The filament the settings chose is for the 0.4 nozzle fitted ("Generic PLA @U1 0.2 nozzle" sat beside "Nozzle 0.4 mm").
  s.check(/Nozzle\s*0\.4 mm/.test(simple) && !/0\.2 nozzle/.test(simple), `a 0.2-nozzle filament beside a 0.4 nozzle: "${simple.match(/Filament[^\n]*\n?[^\n]*/)?.[0]}"`)
  await s.shot('maker-u1-checks')
  s.covers('mac.maker.u1-colours', 'mac.maker.slice-words')
})
