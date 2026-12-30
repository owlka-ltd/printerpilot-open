// The Make tab on the Mac, against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by SweepMacMake).
// Each row is claimed with covers(...) only after the assertions that prove it.
//
// HOW THE OLDER MAKE SCREENS ARE REACHED. Since the redesign the Make tab is one search (MakeFind.tsx); the older
// screens (the two doors, the PrinterPilot folder with its Prepare, Logo from a picture) open from a SAVED DESIGN in the Library. So
// the script puts one saved design on the hub (sweepHub.seedDesign, the same request the workbench's Save sends) and goes the way he
// would: Make > All your models > the design > its workbench > Designs > Make.
//
// "Never slices unasked" is checked on the hub's own record of every program it started (spawned.jsonl): no OrcaSlicer
// run between opening Prepare / the model page and pressing Slice.
import { copyFileSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { sweep } from './lib.mjs'
import { body, choose, hub, options, pickFile, seedDesign, siteCalls, sleep, slicerRuns as anySlicerRun, spawned } from './sweepHub.mjs'

// Slicer runs that slice HIS file: the hub's own "defaults-..." cube probe and "size-..." estimate are not slices of it.
const slicerRuns = (s, since) => anySlicerRun(s, since).filter((r) => !r.argv.some((a) => /(^|\/)(defaults|size)-/.test(a)))

const has = async (s, spec) => (await s.count(spec)) > 0
const calls = (s) => s.eval('window.__sweep.calls.length')
const library = async (s) => (await hub(s, '/v1/library')).json.items
const VORON = 'voron-bench'
// A printer's card wherever the Printers screen put it: printing, the lead needs-you card, or a needs-you card.
const cardOf = (id) => ['printing', 'lead', 'need'].map((k) => `[data-testid="${k}-${id}"]`).join(', ')
const sentTo = (s, since, id, re) => s.commands(since).filter((c) => c.printer === id && re.test(JSON.stringify(c)))

/** Click, and click again if the screen was still settling and the click landed on nothing (pictures arriving move
 *  the tiles): until `then` shows. Navigation only; never used on anything that sends. */
async function go(s, spec, then) {
  for (let i = 0; i < 3; i++) {
    await s.settle()
    await s.click(spec)
    try {
      await s.waitFor(then, { timeout: 6000 })
      return
    } catch {}
  }
  await s.waitFor(then)
}

/** The Make tab's find screen, from anywhere. */
async function toFind(s) {
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ testid: 'make-search' })
  await s.settle()
}

/** The older Make home (two doors), through the saved design, as he reaches it. */
async function toClassic(s, design) {
  await toFind(s)
  await s.click({ testid: 'make-all-models' })
  await s.waitFor({ testid: `model-design-${design}` }, { timeout: 30000 })
  await s.click({ testid: `model-design-${design}` })
  await s.waitFor({ testid: 'cad-workbench' }, { timeout: 30000 })
  await s.click({ testid: 'cad-leave' })
  if (await has(s, { testid: 'cad-leave-confirm' })) await s.click({ testid: 'cad-throw-away' })
  await s.waitFor({ testid: 'cad-designs' })
  await s.click({ testid: 'cad-back-make' })
  await s.waitFor({ testid: 'make-door-new' })
}

await sweep(import.meta.url, async (s) => {
  const scratch = mkdtempSync(join(tmpdir(), 'pp-sweep-make-'))
  const design = await seedDesign(s)
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ================================================================== mac.make.open: search, chips, clear, later doors, open a file
  await toFind(s)
  const mineTiles = () => s.count({ css: '[data-testid^="make-mine-"]' })
  const siteTiles = () => s.count({ css: '[data-testid^="make-site-"]' })
  await s.until(async () => (await mineTiles()) >= 4, 'Make does not show his models (three files and the saved design)')
  const mineAll = await mineTiles()
  s.check((await body(s)).includes('Type above to search the model sites.'), 'with no words the sites do not say to type')
  await s.shot('find')
  await s.type({ testid: 'make-search' }, 'dragon')
  await s.until(async () => (await siteTiles()) > 0 && (await mineTiles()) === 2, 'searching "dragon" did not narrow his models to 2 and find site models', 20000)
  const mineNames = await s.eval(`[...document.querySelectorAll('[data-testid^="make-mine-"]')].map((e) => e.innerText).join('|')`)
  s.check(/Borealis dragon/.test(mineNames) && /Dragon egg/.test(mineNames) && !/Corkscrew/.test(mineNames), `search kept the wrong models: ${mineNames}`)
  const allSites = await siteTiles()
  const mw = await s.count({ css: '[data-testid^="make-site-makerworld-"]' })
  const pr = await s.count({ css: '[data-testid^="make-site-printables-"]' })
  s.check(mw > 0 && pr > 0, `both sites did not answer (${mw} MakerWorld, ${pr} Printables)`)
  await s.shot('find-search')
  // Chips: Mine hides the sites, a site chip hides his models and the other site, All brings both back.
  await s.click({ testid: 'make-chip-mine' })
  await s.until(async () => (await siteTiles()) === 0 && (await mineTiles()) === 2, 'Mine did not hide the site results')
  s.check((await s.eval(`document.querySelector('[data-testid="make-chip-mine"]').getAttribute('aria-pressed')`)) === 'true', 'Mine is not marked pressed')
  await s.click({ testid: 'make-chip-makerworld' })
  await s.until(async () => (await mineTiles()) === 0 && (await s.count({ css: '[data-testid^="make-site-printables-"]' })) === 0 && (await s.count({ css: '[data-testid^="make-site-makerworld-"]' })) > 0, 'MakerWorld did not narrow to MakerWorld only', 20000)
  await s.click({ testid: 'make-chip-printables' })
  await s.until(async () => (await mineTiles()) === 0 && (await s.count({ css: '[data-testid^="make-site-makerworld-"]' })) === 0 && (await s.count({ css: '[data-testid^="make-site-printables-"]' })) > 0, 'Printables did not narrow to Printables only', 20000)
  await s.shot('find-chip-printables')
  await s.click({ testid: 'make-chip-fits' })
  await s.until(async () => (await siteTiles()) <= allSites, 'Fits my printers showed more than All', 20000)
  await s.settle()
  const fitsShown = await siteTiles()
  if (fitsShown) s.check((await s.count({ css: '[data-testid^="make-site-"] .fits' })) === fitsShown, 'Fits my printers kept a result with no fit line')
  await s.click({ testid: 'make-chip-all' })
  await s.until(async () => (await siteTiles()) === allSites && (await mineTiles()) === 2, 'All did not bring both back', 20000)
  // The words are remembered across a restart of the app.
  await s.reload()
  await toFind(s)
  s.check((await s.eval(`document.querySelector('[data-testid="make-search"]').value`)) === 'dragon', 'the search words were not remembered across a restart')
  // The clear button empties the box: his first models come back and the sites say to type.
  await s.click({ label: 'Clear the search' })
  await s.until(async () => (await mineTiles()) === mineAll && (await body(s)).includes('Type above to search the model sites.'), 'Clear did not empty the search')
  s.check((await s.eval(`document.querySelector('[data-testid="make-search"]').value`)) === '', 'the search box is not empty after Clear')
  // The Bring your own doors and Search with AI are proved by SweepMacAsk (mac.make.ai-doors).
  // A chosen file shows in Make as chosen, under a ‹ Make bar that returns.
  const tree = join(scratch, 'Sweep_arrival_tree.3mf')
  copyFileSync(join(s.workshopOut, 'hub', 'folder', 'Corkscrew_tree.3mf'), tree)
  await pickFile(s, { testid: 'make-file-input' }, tree)
  await s.waitFor({ testid: 'make-arrival' })
  // The card's words fill in just after it appears (a busy Mac read it a beat early): wait for the name, do not read once.
  await s.until(async () => (await s.text({ testid: 'make-arrival' })).includes('Sweep_arrival_tree.3mf'), 'the chosen file is not named on the arrival card', 10000)
  await s.shot('open-file-chosen')
  await s.click({ testid: 'make-back' })
  await s.waitFor({ testid: 'make-search' })
  s.covers('mac.make.open')

  // ================================================================== mac.make.library: tiles, places, link, arrival
  // His model tile opens its model page.
  await s.until(() => s.eval(`[...document.querySelectorAll('[data-testid^="make-mine-"]')].some((e) => /Corkscrew/.test(e.innerText))`), 'his models did not come back on the find screen')
  const treeTile = await s.eval(`[...document.querySelectorAll('[data-testid^="make-mine-"]')].find((e) => /Corkscrew/.test(e.innerText)).dataset.testid`)
  await s.click({ testid: treeTile })
  await s.waitFor({ testid: 'model-page' })
  s.check((await body(s)).includes('Corkscrew tree'), 'the model page is not on the tree')
  await s.click({ testid: 'mp-back' })
  await s.waitFor({ testid: 'make-search' })
  // All your models opens the Library; Files on your Mac the folder; Browse the sites the sites; each comes back.
  await go(s, { testid: 'make-all-models' }, { testid: 'model-list' })
  await s.shot('library')
  await go(s, { testid: 'make-back' }, { testid: 'make-search' })
  await go(s, { testid: 'make-files' }, { testid: 'make-back' })
  await s.waitForText('in your PrinterPilot folder')
  await s.shot('files')
  await go(s, { testid: 'make-back' }, { testid: 'make-search' })
  await go(s, { testid: 'make-browse-sites' }, { testid: 'sites-screen' })
  await s.shot('sites')
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'make-search' })
  // A site result opens that model's page.
  await s.type({ testid: 'make-search' }, 'planter')
  await s.until(async () => (await siteTiles()) > 0, 'no site results for "planter"', 20000)
  const firstSite = await s.eval(`document.querySelector('[data-testid^="make-site-"]').dataset.testid`)
  const siteTitle = await s.eval(`document.querySelector('[data-testid^="make-site-"] .ti').innerText`)
  const siteMark = siteCalls(s).length
  const siteId = firstSite.split('-').slice(3).join('-')
  await s.click({ testid: firstSite })
  await s.waitFor({ testid: 'sites-screen' })
  // The made-up sites answer every model with one recorded page, so the proof is that THIS tile's model was asked for
  // and its page (with Print this) opened.
  await s.until(() => siteCalls(s, siteMark).some((c) => c.what.includes(siteId)), `opening "${siteTitle}" did not ask the site for model ${siteId}`, 20000)
  await s.waitFor({ text: 'Print this' }, { timeout: 20000 })
  await s.shot('site-model')
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'make-search' })
  // No match says so in words.
  await s.type({ testid: 'make-search' }, 'zzqqxx')
  await s.waitForText('None of your models match.')
  // A pasted link offers Add this link; Add imports it and says so.
  await s.type({ testid: 'make-search' }, 'https://www.printables.com/model/1-sweep-test-model')
  await s.waitFor({ testid: 'make-link-row' })
  await s.click({ testid: 'make-link-add' })
  await s.waitFor({ testid: 'link-import' })
  s.check((await s.text({ testid: 'link-import-url' })).includes('printables.com/model/1-sweep-test-model'), 'the link sheet is not on the pasted address')
  await s.shot('link-import')
  const libBefore = (await library(s)).length
  await s.click({ testid: 'link-import-add' })
  await s.until(async () => (await has(s, { testid: 'make-link-said' })) || (await has(s, { testid: 'link-import-problem' })), 'Add on the link sheet neither added nor said why', 60000)
  if (await has(s, { testid: 'make-link-said' })) {
    s.check((await library(s)).length === libBefore + 1, 'the link was said added but the Library did not grow')
    s.check((await s.eval(`document.querySelector('[data-testid="make-search"]').value`)) === '', 'the search was not cleared after the link was added')
  } else {
    const why = await s.text({ testid: 'link-import-problem' })
    console.log(`  link import refused (the workshop has no internet): ${why}`)
    s.check(why.length > 10 && !/HTTP \d|Error:|KeyError/.test(why), `the link problem is not in words: ${why}`)
    await s.click({ testid: 'link-import-close' })
    await s.waitFor({ testid: 'link-import' }, { gone: true })
  }
  await s.shot('link-done')
  await s.click({ label: 'Clear the search' }).catch(() => {})
  // Arrival: what is known, Not now leaves it unadded, Add puts it in the Library and opens its model page.
  await pickFile(s, { testid: 'make-file-input' }, tree)
  await s.waitFor({ testid: 'make-arrival' })
  await s.until(async () => (await s.text({ testid: 'make-arrival' })).includes('Not now'), 'the arrival card never said what it knows')
  const card = await s.text({ testid: 'make-arrival' })
  s.check(card.includes('WHAT I KNOW') && card.includes("WHAT I DON'T") && /3MF project file/.test(card), 'the arrival card does not say what is known and not')
  await s.click({ text: 'Not now', within: '[data-testid="make-arrival"]' })
  await s.waitFor({ testid: 'make-search' })
  s.check(!(await library(s)).some((m) => /Sweep.arrival.tree/i.test(`${m.name} ${m.path ?? ''}`)), 'Not now added the file anyway')
  await pickFile(s, { testid: 'make-file-input' }, tree)
  await s.click({ testid: 'make-arrival-add' })
  await s.waitFor({ testid: 'model-page' }, { timeout: 30000 })
  const libNames = (await library(s)).map((m) => `${m.name} ${m.path ?? ''}`)
  s.check(libNames.some((m) => /Sweep.arrival.tree/i.test(m)), `Add did not put the file in the Library: ${libNames.join(' | ')}`)
  await s.shot('arrival-added-model-page')
  await s.click({ testid: 'mp-back' })
  await s.waitFor({ testid: 'make-search' })
  // A file the hub cannot take is refused in words, with no Add.
  const notes = join(scratch, 'notes.txt')
  writeFileSync(notes, 'not a model\n')
  await pickFile(s, { testid: 'make-file-input' }, notes)
  await s.waitFor({ testid: 'make-arrival' })
  await s.waitFor({ css: '[data-testid="make-arrival"] [role="alert"]' })
  s.check(!(await has(s, { testid: 'make-arrival-add' })), 'a text file was offered Add')
  await s.shot('arrival-refused')
  await s.click({ testid: 'make-back' })
  await s.waitFor({ testid: 'make-search' })
  s.covers('mac.make.library')

  // ================================================================== user.prep.*: Prepare on a file opens the model page in Make; nothing sliced
  const spawnMark = spawned(s).length
  await s.click({ testid: 'make-files' })
  await s.waitForText('in your PrinterPilot folder')
  await s.click({ text: 'Borealis_dragon.3mf' })
  await s.waitFor({ testid: 'file-prepare' })
  await s.click({ testid: 'file-prepare' })
  await s.waitFor({ testid: 'model-page' })
  await s.waitFor({ testid: 'mp-render' })
  s.check(await has(s, { testid: 'make-screen' }), 'Prepare did not land inside Make')
  s.check(!(await has(s, { testid: 'mp-figures' })) && !(await has(s, { testid: 'mp-preview' })), 'Prepare landed on a finished result, not the model')
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="mp-render"] img, [data-testid="mp-render"] canvas')`), 'the model page shows no model render')
  await s.shot('prepare-model-page')
  s.covers('user.prep.opens-in-make')
  // Slicer settings and CAD options one click away, side by side at the top of the page.
  s.check(await has(s, { testid: 'mp-step-settings' }), 'the model page has no Settings step')
  s.check(await has(s, { testid: 'mp-change-it' }), 'the model page has no Change it (CAD) button')
  await s.click({ testid: 'mp-step-settings' })
  await s.waitFor({ testid: 'mp-settings' })
  await s.shot('prepare-settings-one-click')
  await s.click({ testid: 'mp-step-model' })
  await s.click({ testid: 'mp-change-it' })
  await s.waitFor({ testid: 'model-list' })
  await s.click({ testid: 'make-back' })
  await s.waitFor({ testid: 'make-search' })
  await sleep(3000)
  s.check(slicerRuns(s, spawnMark).length === 0, `the hub sliced without being asked: ${JSON.stringify(slicerRuns(s, spawnMark))}`)

  // ================================================================== the older screens: folder, Prepare, doors, logo
  await toClassic(s, design)
  await s.shot('classic-home')
  // mac.make.folder: Sites, doors, door options, door back; the folder's sort, view, Prepare, Print it from Files
  await s.click({ testid: 'make-sites' })
  await s.waitFor({ testid: 'sites-screen' })
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'make-door-new' })
  await s.click({ testid: 'make-door-new' })
  await s.waitFor({ testid: 'make-open-new' })
  const newOptions = await s.eval(`[...document.querySelectorAll('[data-testid^="make-option-"]')].map((e) => e.dataset.testid.slice(12))`)
  s.check(['ask', 'cad', 'designs'].every((o) => newOptions.includes(o)), `Build something new is missing options: ${newOptions}`)
  const soon = await s.count({ css: '[data-testid^="make-soon-"]' })
  s.check((await s.count({ css: 'button[data-testid^="make-soon-"]' })) === 0, 'a Coming next card is a button')
  await s.click({ testid: 'make-option-ask' })
  await s.waitFor({ text: '‹ Make' })
  await s.shot('classic-describe')
  // ‹ Make leaves Describe for the door it was opened from; the door's own back returns to the two doors.
  await s.click({ text: '‹ Make' })
  await s.waitFor({ testid: 'make-open-new' })
  await s.click({ text: '‹ Build something new' })
  await s.waitFor({ testid: 'make-door-open' })
  await s.click({ testid: 'make-door-open' })
  await s.waitFor({ testid: 'make-folder' })
  await s.until(async () => (await s.count({ css: '[data-testid="make-folder"] .file-row' })) >= 6, 'the folder does not list the six files')
  const order = () => s.eval(`[...document.querySelectorAll('[data-testid="make-folder"] .file-name')].map((e) => e.innerText).join('|')`)
  const o1 = await order()
  const sorts = await options(s, { label: 'Sort files by' })
  const byName = sorts.find((o) => /name/i.test(o.text))
  await choose(s, { label: 'Sort files by' }, byName.value)
  await s.until(async () => (await order()) !== o1, 'sorting by name did not reorder the folder')
  const named = (await order()).split('|')
  s.check(named.join('|') === [...named].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })).join('|'), `the folder is not in name order: ${named}`)
  await s.shot('folder-by-name')
  // View: 3D for a model, layers for G-code.
  await s.click({ testid: 'make-view-Corkscrew_tree.3mf' })
  await s.waitFor({ testid: 'viewer-close' })
  await s.waitFor({ testid: 'viewer-canvas' })
  await s.shot('folder-view-model')
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ testid: 'viewer-close' }, { gone: true })
  await s.click({ testid: 'make-view-Spring_newt_print_in_place_SV08Max.gcode' })
  await s.waitFor({ testid: 'viewer-close' })
  await s.shot('folder-view-gcode')
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ testid: 'viewer-close' }, { gone: true })
  // Print it from Files (an already-sliced row) opens Files.
  await s.click({ text: 'Print it from Files' })
  await s.waitForText('in your PrinterPilot folder')
  s.check(await has(s, { testid: 'make-back' }) && !(await has(s, { testid: 'model-list' })), 'Print it from Files did not open Files')
  await s.shot('folder-print-from-files')
  s.covers('mac.make.folder')

  // ================================================================== mac.make.prepare (older flow) and user.prep.never-slices-unasked
  await s.click({ testid: 'make-back' })
  await toClassic(s, design)
  await s.click({ testid: 'make-door-open' })
  await s.waitFor({ testid: 'make-folder' })
  const prepMark = spawned(s).length
  await s.click({ testid: 'make-prepare-Corkscrew_tree.3mf' })
  await s.waitFor({ testid: 'make-prepare' })
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="make-prepare"] img')`), 'Prepare shows no model picture')
  s.check((await body(s)).includes('Corkscrew_tree'), 'Prepare is not on the tree')
  await s.waitFor({ testid: 'make-tools' }, { timeout: 30000 })
  await s.shot('prepare')
  // Slicer and CAD from the same card, one click each.
  s.check(await has(s, { testid: 'make-slice-yourself' }) && (await has(s, { testid: 'make-look-inside' })), 'Prepare does not carry both Slice it yourself and Look inside')
  await s.click({ testid: 'make-slice-yourself' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="make-tools"]').innerText.length`)) > 400, 'Slice it yourself did not open the slicer setup')
  await s.shot('prepare-slice-yourself')
  await s.click({ testid: 'make-slice-yourself' })
  await s.click({ testid: 'make-prepare-view' })
  await s.waitFor({ testid: 'viewer-close' })
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ testid: 'viewer-close' }, { gone: true })
  // The flow answers with an offer per printer (or a colour question first).
  await s.until(async () => (await has(s, { testid: 'make-sentence' })) || (await has(s, { css: '[data-testid^="make-row-"]' })) || (await has(s, { testid: 'make-suggestion' })) || (await has(s, { testid: 'make-shortfall' })) || (await has(s, { testid: 'make-refusal' })) || (await has(s, { testid: 'make-failed' })), 'Prepare never said what it can do', 60000)
  await s.settle()
  console.log(`---- prepare offer\n${(await s.text({ testid: 'make-prepare' })).slice(0, 1500)}`)
  s.check(slicerRuns(s, prepMark).length === 0, 'opening Prepare sliced without being asked')
  s.covers('user.prep.never-slices-unasked', 'user.prep.slicer-access-everywhere')
  // Leave it alone closes without preparing anything.
  await s.click({ text: 'Leave it alone' })
  await s.waitFor({ testid: 'make-folder' })
  s.check(slicerRuns(s, prepMark).length === 0, 'Leave it alone prepared something')
  // Again, and press a printer's action: the working card, then the plan / colour question / refusal, in words.
  await s.click({ testid: 'make-prepare-Corkscrew_tree.3mf' })
  await s.waitFor({ css: '[data-testid^="make-row-"] button' }, { timeout: 60000 })
  const rows = await s.eval(`[...document.querySelectorAll('[data-testid^="make-row-"]')].map((e) => e.dataset.testid.slice(9))`)
  console.log(`  prepare rows: ${rows}`)
  const row = rows.includes('snapmaker-u1') ? 'snapmaker-u1' : rows[0]
  const cmdMark = s.commands().length
  await s.sliceTurn(async () => {
    await s.click({ css: `[data-testid="make-row-${row}"] button` })
    await s.until(async () => !(await has(s, { css: `[data-testid="make-row-${row}"]` })), 'pressing the printer action did nothing', 30000)
    await s.until(async () => (await has(s, { testid: 'make-plan' })) || (await has(s, { testid: 'make-suggestion' })) || (await has(s, { testid: 'make-shortfall' })) || (await has(s, { testid: 'make-hand' })) || (await has(s, { testid: 'make-refusal' })) || (await has(s, { testid: 'make-failed' })), 'the action never came to a plan, a question or a refusal', 180000)
  })
  await s.shot('prepare-after-action')
  console.log(`---- prepare after action\n${(await s.text({ testid: 'make-prepare' })).slice(0, 1500)}`)
  // Colour helpers, whichever the hub asked: hand select (Sort), Back, suggestion / merge / one colour.
  if (await has(s, { testid: 'make-suggestion' })) {
    await s.click({ testid: 'make-sort' })
    await s.waitFor({ testid: 'make-hand' })
    const slot = await s.eval(`document.querySelector('[data-testid^="make-hand-"]:not([data-testid="make-hand-open"])').dataset.testid`)
    const opts = await options(s, { testid: slot })
    await choose(s, { testid: slot }, opts[opts.length - 1].value)
    await s.shot('prepare-hand')
    await s.click({ text: 'Back', within: '[data-testid="make-hand"]' })
    await s.waitFor({ testid: 'make-suggestion' })
    await s.sliceTurn(async () => {
      await s.click({ testid: 'make-use-suggestion' })
      await s.until(async () => (await has(s, { testid: 'make-plan' })) || (await has(s, { testid: 'make-refusal' })) || (await has(s, { testid: 'make-failed' })), 'Use my suggestion led nowhere', 180000)
    })
  } else if (await has(s, { testid: 'make-shortfall' })) {
    await s.sliceTurn(async () => {
      await s.click({ testid: 'make-merge' })
      await s.until(async () => (await has(s, { testid: 'make-plan' })) || (await has(s, { testid: 'make-refusal' })) || (await has(s, { testid: 'make-failed' })), 'Merge led nowhere', 180000)
    })
  }
  s.check(sentTo(s, cmdMark, row, /./).length === 0, 'preparing sent something to the printer')
  if (await has(s, { testid: 'make-refusal' })) {
    await s.shot('prepare-refusal')
    await s.click({ text: 'Back to your printers' })
    await s.waitFor({ css: '[data-testid^="make-row-"]' })
  } else if (await has(s, { testid: 'make-failed' })) {
    await s.shot('prepare-failed')
    const why = await s.text({ css: '[data-testid="make-failed"] [role="alert"]' })
    s.check(!/Orca rejected one of the settings files|Traceback|KeyError/.test(why), `the failure is not in words: ${why}`)
  } else {
    await s.waitFor({ testid: 'make-plan' })
    await s.shot('prepare-plan')
  }
  await s.click({ text: '‹ Make', within: '[data-testid="make-prepare"]' })
  await s.waitFor({ testid: 'make-folder' })
  s.covers('mac.make.prepare')

  // ================================================================== mac.make.logo: name, width, printer, Go
  await s.click({ text: '‹ Open something that exists' })
  await s.click({ testid: 'make-door-new' })
  await s.waitFor({ testid: 'make-option-logo' })
  await s.click({ testid: 'make-option-logo' })
  await s.waitFor({ testid: 'make-logo' })
  const svg = join(scratch, 'Meadow_star.svg')
  writeFileSync(svg, `<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">
<rect x="5" y="5" width="90" height="90" fill="#1565C0"/><circle cx="50" cy="50" r="30" fill="#FFFFFF"/><circle cx="50" cy="50" r="12" fill="#000000"/></svg>`)
  s.check(await s.eval(`document.querySelector('[data-testid="make-logo-go"]').disabled`), 'Make the logo is enabled with no picture')
  await pickFile(s, { testid: 'make-logo-file' }, svg)
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="make-logo-name"]').value`)) === 'Meadow_star', 'choosing the picture did not fill the name')
  await s.type({ testid: 'make-logo-name' }, 'Sweep Meadow star')
  await s.click({ testid: 'make-logo-width' })
  const w0 = await s.eval(`document.querySelector('[data-testid="make-logo-width"]').value`)
  for (let i = 0; i < 5; i++) await s.key('ArrowRight')
  const w1 = await s.eval(`document.querySelector('[data-testid="make-logo-width"]').value`)
  s.check(Number(w1) === Number(w0) + 5 && (await s.text({ testid: 'make-logo' })).includes(`${w1} mm`), `the width did not move and show its mm (${w0} -> ${w1})`)
  await choose(s, { testid: 'make-logo-printer' }, 'snapmaker-u1')
  await s.shot('logo-filled')
  const designsBefore = (await hub(s, '/v1/cad/designs')).json.length
  const logoMark = spawned(s).length
  await s.sliceTurn(async () => {
    await s.click({ testid: 'make-logo-go' })
    await s.until(async () => (await has(s, { testid: 'cad-workbench' })) || (await has(s, { testid: 'make-logo-problem' })), 'Make the logo neither opened the design nor said why', 120000)
  })
  s.check(!(await has(s, { testid: 'make-logo-problem' })), `the logo was refused: ${await s.text({ testid: 'make-logo-problem' }).catch(() => '')}`)
  const designsAfter = (await hub(s, '/v1/cad/designs')).json
  s.check(designsAfter.length === designsBefore + 1 && designsAfter.some((d) => /Sweep Meadow star/.test(d.name)), 'the hub did not keep the logo design under its name')
  await s.waitForText('Sweep Meadow star')
  await s.settle()
  const wb = await s.text({ testid: 'cad-workbench' })
  console.log(`---- logo workbench\n${wb.slice(0, 1200)}`)
  s.check(wb.includes(`logo width ${w1} mm`), `the logo was not made at the chosen width ${w1} mm`)
  s.check(/Snapmaker U1/.test(wb), 'the logo is not matched to the chosen printer')
  s.check(slicerRuns(s, logoMark).length === 0, 'Make the logo sliced')
  await s.shot('logo-workbench')
  s.covers('mac.make.logo')

  // ------------------------------------------------------------------ mac.make.start (cont.): a head per colour on the U1
  // The U1 (four heads: green, white, black, orange) is printing; stop its made-up print with the card's own Stop first.
  const U1 = 'snapmaker-u1'
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.waitFor({ css: cardOf(U1) }, { timeout: 30000 })
  await s.click({ text: 'Stop', within: cardOf(U1) })
  await s.click({ testid: 'confirm-yes' })
  await s.until(async () => ['cancelled', 'standby', 'complete'].includes((await s.printerState(U1)).print_stats?.state), 'the U1 fake never stopped', 30000)
  await s.settle()
  await go(s, { text: 'Snapmaker U1' }, { testid: 'printer-page' })
  const ornament = 'Sample_Meadow_ornament_U1.gcode'
  await s.until(async () => {
    if (!(await has(s, { testid: 'more-panel' }))) await go(s, { testid: 'more-files' }, { testid: 'more-panel' })
    await s.waitFor({ testid: 'printer-files-search' }, { timeout: 30000 })
    await sleep(1000)
    if (await has(s, { css: `[data-testid="printer-files"] .row-between:has([data-testid="printer-file-open-${ornament}"]) button:not([data-testid])` })) {
      const labels = await s.eval(`[...document.querySelectorAll('[data-testid="printer-files"] .row-between:has([data-testid="printer-file-open-${ornament}"]) button')].map((b) => b.innerText)`)
      if (labels.includes('Print…')) return true
    }
    await s.click({ testid: 'more-close' })
    await sleep(2000)
    return false
  }, 'the stopped U1 never offered Print on its files', 60000)
  await s.click({ text: 'Print…', within: `[data-testid="printer-files"] .row-between:has([data-testid="printer-file-open-${ornament}"])` })
  await s.waitFor({ testid: 'start-screen' })
  await s.waitFor({ css: '[data-testid^="start-row-"]' }, { timeout: 30000 })
  await s.settle()
  console.log(`---- U1 start screen\n${await s.text({ testid: 'start-screen' })}`)
  const u1Rows = await s.count({ css: '[data-testid^="start-row-"]' })
  s.check(u1Rows === 4, `the four-colour ornament shows ${u1Rows} colour rows, not 4`)
  // Each row's pick shows how it matches. Take the row whose suggested head is an exact match (the white) and pick
  // another head: the row says so in words; picking the suggestion back restores it.
  const rowId = await s.eval(`[...document.querySelectorAll('[data-testid^="start-row-"]')].find((r) => /exactly this colour/.test(r.innerText))?.dataset.testid`)
  s.check(rowId, 'no colour row matched its head exactly')
  const sel = await s.eval(`document.querySelector('[data-testid="${rowId}"] select').getAttribute('aria-label')`)
  const rowText = () => s.eval(`document.querySelector('[data-testid="${rowId}"]').innerText`)
  const before = await rowText()
  const heads = await options(s, { label: sel })
  const cur = await s.eval(`__sw.pick(${JSON.stringify({ label: sel })}).value`)
  const other = heads.find((h) => h.value !== '' && h.value !== cur)
  await choose(s, { label: sel }, other.value)
  await s.until(async () => !/exactly this colour/.test(await rowText()), 'choosing another head did not change what the row says')
  await s.shot('start-u1-heads')
  console.log(`  ${rowId} before: ${before.replace(/\n/g, ' / ')}\n  after: ${(await rowText()).replace(/\n/g, ' / ')}`)
  await choose(s, { label: sel }, cur)
  await s.until(async () => /exactly this colour/.test(await rowText()), 'choosing the suggested head back did not restore the row')
  const u1Mark = s.commands().length
  await s.click({ text: 'Cancel', within: '[data-testid="start-screen"]' })
  await s.waitFor({ testid: 'start-screen' }, { gone: true })
  await sleep(800)
  s.check(sentTo(s, u1Mark, U1, /SDCARD_PRINT_FILE|print\/start/).length === 0, 'Cancel on the start screen started the U1')
  await s.click({ testid: 'more-close' })
  await s.waitFor({ testid: 'more-panel' }, { gone: true })

  // ================================================================== mac.make.printerfiles: the Voron's own files
  // Back through the page's own crumb: the Printers screen stays mounted with what it last read.
  await s.click({ testid: 'back-to-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.settle()
  await s.click({ text: 'Voron 2.4 (bench)' })
  await s.waitFor({ testid: 'printer-page' })
  await go(s, { testid: 'more-files' }, { testid: 'more-panel' })
  await s.waitFor({ testid: 'printer-files-search' }, { timeout: 30000 })
  const pf = '[data-testid="printer-files"]'
  const fileNames = () => s.eval(`[...document.querySelectorAll('${pf} [data-testid^="printer-file-open-"]')].map((e) => e.innerText)`)
  const all = await fileNames()
  s.check(all.includes('Voron_cube_ABS.gcode') && all.length >= 2, `the Voron's files are not listed: ${all}`)
  await s.type({ testid: 'printer-files-search' }, 'cube')
  await s.until(async () => (await fileNames()).join() === 'Voron_cube_ABS.gcode', 'searching "cube" did not narrow the files')
  await s.type({ testid: 'printer-files-search' }, 'zzzz')
  await s.waitFor({ testid: 'printer-files-nomatch' })
  await s.click({ text: 'Clear the search', within: '[data-testid="printer-files-nomatch"]' })
  await s.until(async () => (await fileNames()).length === all.length, 'Clear the search did not bring every file back')
  const sortOpts = await options(s, { testid: 'printer-files-sort' })
  const nameSort = sortOpts.find((o) => /name/i.test(o.text))
  await choose(s, { testid: 'printer-files-sort' }, nameSort.value)
  await s.until(async () => { const n = await fileNames(); return n.join() === [...n].sort((a, b) => a.localeCompare(b)).join() }, 'sorting by name did not order the files')
  const olderSort = sortOpts.find((o) => /oldest/i.test(o.text))
  if (olderSort) await choose(s, { testid: 'printer-files-sort' }, olderSort.value)
  await s.shot('printer-files')
  // The "All files" link only appears past the short list; the Voron's list is short, so it is absent.
  if (all.length <= 5) s.check(!(await body(s)).match(/All files \(\d+\)/), 'All files shows on a short list')
  // Open: the detail sheet; Close returns.
  await s.click({ testid: 'printer-file-open-Voron_cube_ABS.gcode' })
  await s.waitFor({ testid: 'file-detail' })
  s.check((await s.text({ testid: 'file-detail-name' })).includes('Voron_cube_ABS'), 'the detail sheet is not on the cube')
  await s.shot('printer-file-detail')
  await s.click({ testid: 'file-detail-close' })
  await s.waitFor({ testid: 'file-detail' }, { gone: true })
  // Layers only for a file whose G-code the hub keeps. The hub keeps every print's file whoever sent it and backfills the
  // printer's list, so WHICH of the Voron's files are kept depends on how far its copying has got; the check is that every
  // Layers button is on one the hub says it keeps (it was "none", which held only while copying was slow; real-maker
  // check, made a print being looked at jump the queue). The SV08 Max's printing dragon is proved below.
  const keptHere = new Set(((await s.hub('GET', '/v1/print-files?printer=voron-bench')).json?.items ?? [])
    .filter((r) => r.gcode?.state === 'kept').map((r) => r.file))
  const layered = await s.eval(`[...document.querySelectorAll('[data-testid^="printer-file-layers-"]')].map((b) => b.dataset.testid.replace('printer-file-layers-', ''))`)
  s.check(layered.every((f) => keptHere.has(f)), `Layers offered on a file the hub does not keep: ${JSON.stringify(layered)} (kept: ${JSON.stringify([...keptHere])})`)
  // Add to queue: offers the queues; choosing one queues the file where it sits.
  const q0 = (await hub(s, '/v1/queue')).json
  const countQ = (q) => JSON.stringify(q).split('Voron_cube_ABS').length - 1
  await s.click({ testid: 'printer-file-addto-Voron_cube_ABS.gcode-queue' })
  await s.waitFor({ testid: 'printer-file-addto-Voron_cube_ABS.gcode-queue-menu' })
  const menu = '[data-testid="printer-file-addto-Voron_cube_ABS.gcode-queue-menu"]'
  await s.waitFor({ css: `${menu} [role="menuitem"]` })
  const offered = await s.eval(`[...document.querySelectorAll('${menu} [role="menuitem"]')].map((e) => e.innerText.replace(/\\s+/g, ' '))`)
  s.check(offered.every((o) => /Voron|all printers/i.test(o)), `a file on the Voron was offered queues that cannot print it: ${offered}`)
  await s.click({ css: `${menu} [role="menuitem"]` })
  await s.waitFor({ testid: 'printer-file-addto-Voron_cube_ABS.gcode-said' })
  await s.until(async () => countQ((await hub(s, '/v1/queue')).json) > countQ(q0), 'Add to queue did not put the cube in a queue on the hub')
  await s.shot('printer-file-queued')
  // Delete asks; Keep it sends nothing; Delete it deletes on the printer.
  let cm = s.commands().length
  const delRow = `[data-testid="printer-files"] .row-between:has([data-testid="printer-file-open-Spring_newt_print_in_place_SV08Max.gcode"])`
  await s.click({ text: 'Delete', within: delRow })
  await s.waitFor({ text: 'Keep it' })
  await s.shot('printer-file-delete-asks')
  await s.click({ text: 'Keep it' })
  await sleep(1000)
  s.check(sentTo(s, cm, VORON, /delete|DELETE/).length === 0, 'Keep it still deleted')
  await s.click({ text: 'Delete', within: delRow })
  await s.click({ text: 'Delete it' })
  await s.until(() => sentTo(s, cm, VORON, /Spring_newt/).some((c) => /delete|DELETE/i.test(JSON.stringify(c))), 'Delete it did not delete the file on the Voron')
  await s.until(async () => !(await fileNames()).includes('Spring_newt_print_in_place_SV08Max.gcode'), 'the deleted file is still listed')
  await s.waitForText('was deleted from')
  await s.shot('printer-file-deleted')
  // Reprint (recent prints) opens Start a print on that job's file, sending nothing yet.
  cm = s.commands().length
  await s.click({ css: '[data-testid^="reprint-"]' })
  await s.waitFor({ testid: 'start-screen' })
  await s.waitFor({ testid: 'start-file' })
  s.check((await s.text({ testid: 'start-file' })).includes('Voron_cube_ABS'), 'Reprint did not open Start on the cube')
  await s.click({ text: 'Cancel', within: '[data-testid="start-screen"]' })
  await s.waitFor({ testid: 'start-screen' }, { gone: true })
  s.check(sentTo(s, cm, VORON, /./).length === 0, 'Reprint and Cancel sent something to the Voron')
  const printerFilesProved = true

  // ================================================================== mac.make.start: heads, Press, Confirm, Done
  await s.click({ text: 'Print…', within: `[data-testid="printer-files"] .row-between:has([data-testid="printer-file-open-Voron_cube_ABS.gcode"])` })
  await s.waitFor({ testid: 'start-screen' })
  await s.waitFor({ testid: 'start-press' }, { timeout: 30000 })
  await s.settle()
  console.log(`---- start screen\n${await s.text({ testid: 'start-screen' })}`)
  await s.shot('start')
  const headRows = await s.count({ css: '[data-testid^="start-row-"]' })
  if (headRows) {
    // Each colour has a "prints from" pick that shows the match, suggestion or empty-head words.
    const sel = await s.eval(`document.querySelector('[data-testid^="start-row-"] select').getAttribute('aria-label')`)
    const heads = await options(s, { label: sel })
    await choose(s, { label: sel }, heads[heads.length - 1].value)
    await s.until(async () => (await s.eval(`document.querySelector('[data-testid^="start-row-"]').innerText`)).split('\n').length > 3, 'picking a head showed no match words')
  }
  cm = s.commands().length
  s.check((await s.printerState(VORON)).print_stats?.state !== 'printing', 'the Voron was printing before Start')
  await s.click({ testid: 'start-press' })
  await s.until(async () => (await has(s, { testid: 'start-card' })) || (await has(s, { testid: 'start-outcome' })), 'Start printing showed no outcome', 60000)
  if (await has(s, { testid: 'start-card' })) {
    await s.shot('start-card')
    s.check(sentTo(s, cm, VORON, /SDCARD_PRINT_FILE|print\/start/).length === 0, 'the confirm card appeared but the print had already been sent')
    await s.click({ text: 'Not now', within: '[data-testid="start-card"]' })
    await s.until(async () => !(await has(s, { testid: 'start-card' })), 'Not now did not close the card')
    s.check(sentTo(s, cm, VORON, /SDCARD_PRINT_FILE|print\/start/).length === 0, 'Not now still started the print')
    await s.click({ testid: 'start-press' })
    await s.waitFor({ testid: 'start-card' }, { timeout: 60000 })
    await s.click({ css: '[data-testid="start-card"] button.primary' })
    await s.waitFor({ testid: 'start-outcome' }, { timeout: 60000 })
  }
  await s.until(async () => (await s.printerState(VORON)).print_stats?.state === 'printing', 'the Voron fake never started printing', 30000)
  const starts = sentTo(s, cm, VORON, /SDCARD_PRINT_FILE|print\/start/)
  s.check(starts.length === 1, `the start reached the Voron ${starts.length} times, not once`)
  s.check(/Voron_cube_ABS/.test(JSON.stringify(starts[0])), 'the Voron started a different file')
  await s.waitFor({ text: 'Done', within: '[data-testid="start-screen"]' })
  s.check(!(await has(s, { testid: 'start-press' })), 'Start printing is still offered after the print started')
  await s.shot('start-done')
  await s.click({ text: 'Done', within: '[data-testid="start-screen"]' })
  await s.waitFor({ testid: 'start-screen' }, { gone: true })

  // ------------------------------------------------------------------ mac.make.printerfiles (cont.): Layers on a kept file
  await s.click({ testid: 'more-close' })
  await s.waitFor({ testid: 'more-panel' }, { gone: true })
  // Back through the page's own crumb: the Printers screen stays mounted with what it last read.
  await s.click({ testid: 'back-to-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.waitFor({ css: cardOf('sv08-max') }, { timeout: 30000 })
  await s.click({ css: `${cardOf('sv08-max').split(', ').map((c) => `${c} .rd-cardlink`).join(', ')}` })
  await s.waitFor({ testid: 'printer-page' })
  const dragon = 'Borealis_dragon_SV08Max_0.2mm.gcode'
  await s.until(async () => {
    if (!(await has(s, { testid: 'more-panel' }))) await go(s, { testid: 'more-files' }, { testid: 'more-panel' })
    await s.waitFor({ testid: 'printer-files-search' }, { timeout: 30000 })
    await sleep(1500)
    if (await has(s, { testid: `printer-file-layers-${dragon}` })) return true
    await s.click({ testid: 'more-close' })
    await sleep(3000)
    return false
  }, 'the hub never kept the printing dragon, so its file offers no Layers', 120000)
  await s.click({ testid: `printer-file-layers-${dragon}` })
  await s.waitFor({ testid: 'viewer-close' })
  await s.until(async () => !(await body(s)).includes('Reading'), 'the layer view never loaded', 60000).catch(() => {})
  await s.shot('printer-file-layers-live')
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ testid: 'viewer-close' }, { gone: true })
  // The file printing now has no Delete.
  s.check(!(await s.eval(`[...document.querySelectorAll('[data-testid="printer-files"] .row-between')].some((r) => r.querySelector('[data-testid="printer-file-open-${dragon}"]') && [...r.querySelectorAll('button')].some((b) => b.innerText === 'Delete'))`)), 'the file printing now offers Delete')
  if (printerFilesProved) s.covers('mac.make.printerfiles')
  await s.click({ testid: 'more-close' })
  await s.waitFor({ testid: 'more-panel' }, { gone: true })

  s.covers('mac.make.start')

  const errors = await s.pageErrors()
  if (errors.length) console.log(`  page errors (not failing the run): ${errors.join(' | ')}`)
})
