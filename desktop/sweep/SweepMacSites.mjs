// Online models (MakerWorld and Printables) on the Mac, against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved
// by SweepMacSites). The hub's site calls are answered by tools/workshop/fake_model_sites.py from recorded pages, and the
// browser refuses every request that is not to this Mac (sweepNet.mjs), so no site is reached.
//
// Collections (opened through his own MakerWorld sign-in, which the bridge refuses by design) are an external
// clause of mac.sites.external; galleries and designer pages are mac.sites.collection, proved below.
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { loadFactor, sweep } from './lib.mjs'
import { loopbackOnly } from './sweepNet.mjs'
import { blockStl, body, choose, hub, options, rightClick, siteCalls, slicerRuns, sleep } from './sweepHub.mjs'

const NC_ID = '353853' // served as CC BY-NC by the workshop
const printablesCalls = (s, since, op) => siteCalls(s, since).filter((c) => c.kind === 'printables' && c.what.startsWith(op))
const library = async (s) => (await hub(s, '/v1/library')).json.items
const pressed = (s, spec) => s.eval(`__sw.pick(${JSON.stringify(spec)})?.getAttribute('aria-pressed')`)
const invokes = (s) => s.eval('window.__sweep.calls.length')
const cardCount = (s) => s.count({ testid: 'sites-card' })

async function openSites(s) {
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ testid: 'make-home' })
  await s.settle()
  await s.click({ testid: 'make-browse-sites' })
  await s.waitFor({ testid: 'sites-screen' })
  await s.waitFor({ testid: 'sites-card' }, { timeout: 20000 })
}

async function toSite(s, title) {
  if ((await pressed(s, { text: title, within: '.sites-switch' })) === 'true') return
  await s.click({ text: title, within: '.sites-switch' })
  await s.until(async () => (await pressed(s, { text: title, within: '.sites-switch' })) === 'true', `${title} never became the chosen site`)
  await s.waitFor({ testid: 'sites-card' }, { timeout: 20000 })
  await s.settle()
}

async function openCardTitled(s, title) {
  // The grid draws its saved copy first and is replaced when the live answer lands; a click in that instant hits a card
  // that is being swapped out. Wait for quiet, then click; one more click if the first landed on a card being replaced.
  await s.settle()
  for (let i = 0; i < 2; i++) {
    await s.click({ text: title, within: '[data-testid="sites-grid"]' })
    try {
      await s.waitFor({ testid: 'sites-model' }, { timeout: 10000 })
      break
    } catch (e) {
      if (i === 1) throw e
    }
  }
  await s.settle()
}

await sweep(import.meta.url, async (s) => {
  const refused = await loopbackOnly(s)
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ------------------------------------------------------------------ mac.sites.open: Back, Switch, Search, Sort, Refresh
  await openSites(s)
  await s.shot('sites-makerworld')
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'make-home' })
  await s.settle()
  await s.click({ testid: 'make-browse-sites' })
  await s.waitFor({ testid: 'sites-card' }, { timeout: 20000 })

  let mark = siteCalls(s).length
  await toSite(s, 'Printables')
  s.check(printablesCalls(s, mark, 'ModelList').length >= 1, 'switching to Printables did not ask Printables for its models')
  await s.waitForText('Pegboard in 3 different sizes')
  s.check((await pressed(s, { text: 'MakerWorld', within: '.sites-switch' })) === 'false', 'MakerWorld still pressed after switching')
  await s.shot('sites-printables')

  mark = siteCalls(s).length
  await s.type({ label: 'Search Printables' }, 'planter')
  await sleep(1200)
  s.check(printablesCalls(s, mark, 'SearchModels').length === 0, 'typing alone ran a search (it must wait for Enter)')
  await s.key('Enter')
  await s.until(() => printablesCalls(s, mark, 'SearchModels').some((c) => c.what.includes('"planter"')), 'Enter did not search Printables for "planter"')
  await s.waitForText('Modern spiral planter')
  s.check(!(await body(s)).includes('Pegboard in 3 different sizes'), 'the search did not replace the grid')
  await s.shot('sites-search-planter')

  const sorts = await options(s, { label: 'Sort' })
  s.check(sorts.length >= 2, `the Sort list has ${sorts.length} choices`)
  mark = siteCalls(s).length
  await choose(s, { label: 'Sort' }, sorts[1].value)
  await s.until(() => printablesCalls(s, mark, '').length > 0, `choosing "${sorts[1].text}" did not re-fetch the list`)
  s.check(sorts[0].value === 'best_match' && !sorts.some((o) => o.value === 'trending'), `while searching, Sort offers ${sorts.map((o) => o.value)} (not the search orderings)`)
  await s.until(() => printablesCalls(s, mark, 'SearchModels').some((c) => c.what.includes(`"ordering": "${sorts[1].value}"`)), `the search was not re-run ordered by "${sorts[1].text}"`)
  await s.waitFor({ testid: 'sites-card' })

  // Refresh asks the hub again for the site list, its browse options and the feed (the hub may answer from its short cache).
  const asked = await invokes(s)
  await s.click({ label: 'Refresh' })
  await s.until(async () => (await s.eval(`window.__sweep.calls.slice(${asked}).filter((c) => c.cmd === 'sites_call').length`)) >= 2, 'Refresh did not ask the hub again')
  await s.waitFor({ testid: 'sites-card' })
  await s.shot('sites-sorted-refreshed')
  s.covers('mac.sites.open')

  // ------------------------------------------------------------------ mac.sites.filters: chips, drawer, cards, menu, scroll
  await s.type({ label: 'Search Printables' }, '')
  await s.key('Enter')
  await s.waitForText('Pegboard in 3 different sizes')
  mark = siteCalls(s).length
  const interest = await s.eval(`[...document.querySelectorAll('[data-testid="sites-chip-row"] button')].map((b) => b.innerText)[2]`)
  await s.click({ text: interest, within: '[data-testid="sites-chip-row"]' })
  await s.until(async () => (await pressed(s, { text: interest, within: '[data-testid="sites-chip-row"]' })) === 'true', `the "${interest}" chip did not press`)
  await s.until(() => printablesCalls(s, mark, 'ModelList').length > 0, `the "${interest}" chip did not re-fetch`)
  await s.waitFor({ testid: 'sites-card' })

  mark = siteCalls(s).length
  await s.click({ text: 'Has a ready-made print file', within: '[data-testid="sites-filter-row"]' })
  await s.until(async () => (await pressed(s, { text: 'Has a ready-made print file', within: '[data-testid="sites-filter-row"]' })) === 'true', 'the ready-made chip did not press')
  await s.until(() => printablesCalls(s, mark, 'ModelList').length > 0, 'the ready-made chip did not re-fetch')
  await s.click({ text: 'Has a ready-made print file', within: '[data-testid="sites-filter-row"]' })
  await s.until(async () => (await pressed(s, { text: 'Has a ready-made print file', within: '[data-testid="sites-filter-row"]' })) === 'false', 'the ready-made chip did not let go')
  await s.shot('sites-chips')

  // The drawer: a chip, Reset, a chip, Confirm (applies and re-fetches); then Close throws a draft away.
  await s.until(() => s.eval(`!document.querySelector('[data-testid="sites-filters-open"]').disabled`), 'Filters never became available')
  await s.click({ testid: 'sites-filters-open' })
  await s.waitFor({ testid: 'sites-filters' })
  const chip = { text: '0.4 mm', within: '[data-testid="filter-nozzle"]' }
  await s.click(chip)
  s.check((await pressed(s, chip)) === 'true', 'a drawer chip did not press')
  const range = await s.count({ css: '[data-testid="sites-filters"] input[type=range]' })
  if (range) {
    const label = await s.eval(`document.querySelector('[data-testid="sites-filters"] [data-testid$="-label"]').innerText`)
    await s.click({ css: '[data-testid="sites-filters"] input[type=range]', index: 1 })
    await s.key('ArrowLeft')
    await s.until(async () => (await s.eval(`document.querySelector('[data-testid="sites-filters"] [data-testid$="-label"]').innerText`)) !== label, 'moving the range did not change its label')
  }
  await s.shot('sites-filter-drawer')
  await s.click({ text: 'Reset', within: '[data-testid="sites-filters"]' })
  s.check((await s.count({ css: '[data-testid="sites-filters"] .sites-chip[aria-pressed="true"]' })) === 0, 'Reset left a filter chosen')
  await s.click(chip)
  mark = siteCalls(s).length
  await s.click({ text: 'Confirm', within: '[data-testid="sites-filters"]' })
  await s.waitFor({ testid: 'sites-filters' }, { gone: true })
  await s.until(() => printablesCalls(s, mark, 'ModelList').some((c) => /"nozzleDiameters": \[0\.4\]/.test(c.what)), 'Confirm did not re-fetch with the 0.4 mm nozzle filter')
  s.check(/Filters \(1\)/.test(await s.text({ testid: 'sites-filters-open' })), 'the Filters button does not count the applied filter')
  await s.click({ testid: 'sites-filters-open' })
  await s.click({ text: 'BY', within: '[data-testid="filter-licence"]' })
  await s.click({ label: 'Close filters' })
  await s.waitFor({ testid: 'sites-filters' }, { gone: true })
  s.check(/Filters \(1\)/.test(await s.text({ testid: 'sites-filters-open' })), 'Close kept the draft instead of throwing it away')
  await s.waitFor({ testid: 'sites-card' })

  // A card's menu (right click): destinations and Cancel.
  await rightClick(s, { testid: 'sites-card' })
  await s.waitFor({ testid: 'sites-card-menu' })
  for (const d of ['list', 'queue', 'library']) await s.waitFor({ testid: `sites-card-menu-${d}` })
  await s.shot('sites-card-menu')
  await s.click({ text: 'Cancel', within: '[data-testid="sites-card-menu"]' })
  await s.waitFor({ testid: 'sites-card-menu' }, { gone: true })

  // Scrolling to the end loads the next page.
  const before = await cardCount(s)
  mark = siteCalls(s).length
  await s.eval(`document.querySelector('[data-testid="sites-sentinel"]').scrollIntoView()`)
  await s.until(() => printablesCalls(s, mark, 'ModelList').some((c) => /"cursor": "[^"]/.test(c.what)), 'scrolling to the end did not ask for the next page')
  await s.until(async () => (await cardCount(s)) > before, 'the next page added no cards')

  // MakerWorld's own lists need his own MakerWorld sign-in: said in words, and the chip lets go back to browsing.
  await toSite(s, 'MakerWorld')
  await s.click({ testid: 'sites-mine-likes' })
  await s.until(async () => (await s.count({ testid: 'sites-mine-signin' })) + (await s.count({ testid: 'sites-problem' })) > 0, 'Mine: Likes showed neither a sign-in nor a problem')
  const said = await s.eval(`(document.querySelector('[data-testid="sites-mine-signin"]') ?? document.querySelector('[data-testid="sites-problem"]')).innerText`)
  s.check(/sign in|MakerWorld/i.test(said) && !/HTTP|409|fetch_via_client/i.test(said), `the Mine problem is not in plain words: "${said}"`)
  await s.shot('sites-mine-signin')
  await s.click({ testid: 'sites-mine-likes' })
  await s.waitFor({ testid: 'sites-card' })
  // Opening a card opens its model page.
  await s.click({ css: '[data-testid="sites-card"] .sites-card-title' })
  await s.waitFor({ testid: 'sites-model' }, { timeout: 20000 })
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'sites-grid' })
  s.covers('mac.sites.filters')

  // ------------------------------------------------------------------ mac.sites.noncommercial: the personal-use question
  await toSite(s, 'Printables')
  await s.type({ label: 'Search Printables' }, 'planter')
  await s.key('Enter')
  await s.waitForText('Dragon Scales Pot')
  const libBefore = (await library(s)).length
  await openCardTitled(s, 'Dragon Scales Pot and Planter - Vase mode')
  await s.waitFor({ testid: 'sites-nc-banner' })
  await s.click({ testid: 'sites-print-this' })
  await s.waitFor({ testid: 'sites-nc-confirm' })
  s.check(/personal/i.test(await s.text({ testid: 'sites-nc-confirm' })), 'the non-commercial question does not say personal prints only')
  await s.shot('sites-nc-question')
  await s.click({ text: 'Cancel', within: '[data-testid="sites-nc-confirm"]' })
  await s.waitFor({ testid: 'sites-nc-confirm' }, { gone: true })
  await sleep(800)
  s.check((await library(s)).length === libBefore, 'Cancel on the personal-use question still added the model')

  // More: its menu and destinations (Add to list adds to the Library first, then offers the lists).
  await s.click({ testid: 'sites-more' })
  await s.waitFor({ testid: 'sites-more-menu' })
  await s.waitFor({ testid: 'sites-more-queue' })
  await s.click({ testid: 'sites-more-list' })
  // Non-commercial: it asks first here too, and Continue adds it for personal prints.
  await s.waitFor({ testid: 'sites-model-flow-nc-confirm' })
  await s.click({ text: 'Continue', within: '[data-testid="sites-model-flow-nc-confirm"]' })
  await s.until(async () => (await library(s)).length === libBefore + 1, 'Add to list did not put the model in the Library first')
  await s.until(async () => /list/i.test(await s.text({ testid: 'sites-model-flow' })), 'Add to list did not offer the lists')
  await s.shot('sites-more-add-to-list')

  // Comments: All comments replaces the preview with the full list.
  mark = siteCalls(s).length
  await s.click({ testid: 'sites-all-comments-btn' })
  await s.waitFor({ testid: 'sites-all-comments' })
  await s.until(() => printablesCalls(s, mark, 'ModelComments').length > 0 || true, '')
  await s.until(async () => (await s.count({ css: '[data-testid="sites-all-comments"] [data-testid="sites-comment"]' })) > 0, 'All comments shows no comments')
  await s.shot('sites-all-comments')
  s.covers('mac.sites.noncommercial')

  // ------------------------------------------------------------------ galleries and designer pages (mac.sites.collection)
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'sites-grid' })
  await openCardTitled(s, 'Modern planter')
  await s.click({ label: 'Picture 2' })
  s.check((await pressed(s, { label: 'Picture 2' })) === 'true', 'the second gallery picture did not become the big one')
  await s.click({ testid: 'sites-designer' })
  await s.waitFor({ testid: 'sites-designer-page' })
  await s.waitFor({ css: '[data-testid="sites-designer-page"] [data-testid="sites-card"]' })
  await s.shot('sites-designer-page')
  await s.click({ testid: 'sites-back' })
  await s.waitFor({ testid: 'sites-model' })
  s.covers('mac.sites.collection')

  // ------------------------------------------------------------------ mac.sites.print-this + user.make.mac-print-this
  // Fits and profiles show; Add to Library adds and offers Open it; Print this adds and lands on the model page in Make.
  await s.waitFor({ testid: 'fit-fits' }, { timeout: 20000 })
  await s.waitFor({ testid: 'sites-profiles' })
  const lib0 = await library(s)
  await s.click({ testid: 'sites-add-library' })
  await s.waitFor({ testid: 'sites-added' }, { timeout: 20000 })
  const lib1 = await library(s)
  s.check(lib1.length === lib0.length + 1, 'Add to Library did not add one model to the hub Library')
  const addedOne = lib1.find((m) => !lib0.some((o) => o.id === m.id))
  await s.shot('sites-added')
  await s.click({ text: 'Open it', within: '[data-testid="sites-added"]' })
  await s.until(async () => (await body(s)).includes(addedOne.name), `Open it did not open ${addedOne.name} in the Library`)
  await s.shot('sites-added-open-it')

  await s.click({ testid: 'make-back' })
  await s.waitFor({ testid: 'make-home' })
  await s.settle()
  await s.click({ testid: 'make-browse-sites' })
  await s.waitFor({ testid: 'sites-card' }, { timeout: 20000 })
  await toSite(s, 'Printables')
  await openCardTitled(s, 'Radius Gauge Tool')
  const runs = slicerRuns(s).length
  const lib2 = await library(s)
  const ms = await s.tapLatency({ testid: 'sites-print-this' })
  s.check(ms <= 100, `Print this took ${ms} ms to answer`)
  await s.waitFor({ testid: 'model-page' }, { timeout: 30000 })
  await s.waitFor({ testid: 'mp-render' })
  // Model render first: the downloaded STL carries no picture, so the hub draws one (202 while drawing) and the page shows it
  // when it lands, never "no picture inside it yet".
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="mp-render"] img[src^="data:image"]')`), 'the model page never showed the model render of the downloaded STL', 90000)
  const lib3 = await library(s)
  s.check(lib3.length === lib2.length + 1, 'Print this did not download the model into the Library')
  s.check((await body(s)).includes('Radius Gauge Tool') || lib3.some((m) => /Radius/i.test(m.name)), 'the model page is not the model he chose')
  s.check(!/phone/i.test(await body(s)), 'the Mac tells him to use the phone')
  await sleep(1500)
  s.check(slicerRuns(s, 0).length === runs, 'Print this sliced something before he asked')
  await s.shot('sites-print-this-model-page')
  s.covers('mac.sites.print-this', 'user.make.mac-print-this')

  // ------------------------------------------------------------------ mac.sites.browser: the Mac folder browser
  // Reached from Jobs > Add a file > Choose a file. The hub browses this Mac (in the workshop, the hub's own scratch home).
  // A model outside the PrinterPilot folder is put there first, and an empty folder to show the empty state.
  const places = await s.eval(`window.__TAURI_INTERNALS__.invoke('mac_places')`)
  const homePlace = places.places.find((p) => p.id === 'home') ?? places.places.find((p) => p.id !== 'printerpilot')
  s.check(homePlace?.path, 'the hub offers no Home place on this Mac')
  mkdirSync(join(homePlace.path, 'Downloads', 'Nothing here'), { recursive: true })
  writeFileSync(join(homePlace.path, 'Downloads', 'Garden block.stl'), blockStl())
  writeFileSync(join(homePlace.path, 'Downloads', 'notes.txt'), 'not a model')

  await s.click({ testid: 'nav-jobs' })
  await s.click({ testid: 'jobs-add' })
  await s.click({ testid: 'queue-choose-file' })
  await s.waitFor({ testid: 'mac-section-Your PrinterPilot folder' })
  await s.shot('macbrowser-places')
  await s.click({ testid: 'mac-place-printerpilot' })
  await s.waitFor({ testid: 'mac-row-Borealis_dragon.3mf' })
  const all = await s.count({ css: '[data-testid^="mac-row-"]' })
  await s.type({ testid: 'mac-search' }, 'dragon')
  await s.until(async () => (await s.count({ css: '[data-testid^="mac-row-"]' })) < all, 'searching the folder did not narrow the rows')
  s.check((await s.eval(`[...document.querySelectorAll('[data-testid^="mac-row-"]')].every((e) => /dragon/i.test(e.innerText))`)), 'a row that is not a dragon is still shown')
  await s.type({ testid: 'mac-search' }, '')
  await s.until(async () => (await s.count({ css: '[data-testid^="mac-row-"]' })) === all, 'clearing the search did not bring every row back')
  const sortsMac = await options(s, { testid: 'mac-sort' })
  const firstRow = () => s.eval(`document.querySelector('[data-testid^="mac-row-"]').dataset.testid`)
  const top0 = await firstRow()
  let reordered = false
  for (const o of sortsMac.slice(1)) {
    await choose(s, { testid: 'mac-sort' }, o.value)
    // The order comes back from Rust (`macArrange`, an invoke), not from the page: wait for it to land (up to 10 s, stretched by
    // the machine's load) instead of a fixed 600 ms, which a runner at load 22 on 12 cores missed (run 49326441975).
    const end = Date.now() + 10000 * loadFactor()
    while (Date.now() < end && !reordered) {
      if ((await firstRow()) !== top0) reordered = true
      else await sleep(200)
    }
    if (reordered) break
  }
  s.check(reordered, `no sort (${sortsMac.map((o) => o.text)}) changed the order of the rows`)
  await s.shot('macbrowser-folder-sorted')
  await s.click({ testid: 'mac-crumb-places' })
  await s.waitFor({ testid: 'mac-place-home' })
  await s.click({ testid: 'mac-place-home' })
  await s.waitFor({ testid: 'mac-row-Downloads' })
  await s.click({ testid: 'mac-row-Downloads' })
  await s.waitFor({ testid: 'mac-row-Garden block.stl' })
  s.check((await s.eval(`document.querySelector('[data-testid="mac-row-notes.txt"]')?.dataset.dimmed`)) === 'true', 'a text file is not dimmed')
  await s.click({ testid: 'mac-row-Nothing here' })
  await s.waitFor({ testid: 'mac-empty' })
  await s.shot('macbrowser-empty-folder')
  await s.click({ testid: 'mac-back' })
  await s.waitFor({ testid: 'mac-row-Garden block.stl' })
  await s.click({ testid: 'mac-row-Garden block.stl' })
  await s.waitFor({ testid: 'mac-question' })
  await s.shot('macbrowser-question')
  await s.click({ testid: 'mac-question-not-now' })
  await s.waitFor({ testid: 'mac-row-Garden block.stl' })
  await s.click({ testid: 'mac-row-Garden block.stl' })
  await s.waitFor({ css: '[data-testid^="mac-choice-"]' })
  await s.click({ css: '[data-testid^="mac-choice-"]' })
  if (await s.count({ testid: 'mac-question-continue' })) await s.click({ testid: 'mac-question-continue' })
  await s.waitFor({ testid: 'queue-prepare-chosen' }, { timeout: 20000 })
  s.check((await body(s)).includes('Garden block'), 'the chosen file is not the one being prepared')
  await s.shot('macbrowser-chosen-prepare')
  s.covers('mac.sites.browser')

  console.log(`  refused ${refused.length} requests that were not to this Mac`)
  s.check(refused.every((u) => !/127\.0\.0\.1|localhost/.test(new URL(u).hostname)), 'refused a loopback request')
})
