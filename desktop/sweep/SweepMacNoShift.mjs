// NOTHING MOVES UNDER HIS POINTER. Once a row he can click is on screen, it stays where it is while the rest of the screen fills in.
// Before this, the printer page's Control section grew 66 -> 312 -> 403 px as its reads arrived and pushed "Files on this printer"
// and every More row down (87 px on the U1, up to 845 px on an idle printer), so a click aimed at Files hit the page; and the slice
// setup that the Design workbench's "Slice it" opens above Versions filled in over ~150 ms and moved "Go back" 164 px. The Mac sweep
// saw both first (SweepMacViewer, SweepMacDesign); the user would have clicked the wrong thing.
//
// How it is measured: a watcher runs EVERY ANIMATION FRAME from before the screen opens, records where each watched element is
// first drawn (visible: `checkVisibility`, so a row held invisible while the screen fills in is not yet "drawn"), in page
// coordinates (scrolling does not count), and the largest move after that. A row that is hidden and shown again counts afresh.
//   1. every printer in the made-up workshop: every More row and the Filament card, for 7 s (longer than the 5 s polls);
//   2. the Design workbench: an earlier version's Go back, from the click on "Slice it" until the slice setup has filled in.
import { sweep } from './lib.mjs'
import { seedDesign, sleep } from './sweepHub.mjs'

const MAX_PX = 4
const WATCH_MS = 7000

/** Starts the per-frame watcher for every element matching `selector` (keyed by test id). */
const watch = (selector) => `(() => {
  const seen = (window.__ns = {});
  const at = (e) => { const r = e.getBoundingClientRect(); let y = r.top, x = r.left; for (let p = e.parentElement; p; p = p.parentElement) { y += p.scrollTop; x += p.scrollLeft } return { x, y, h: r.height } };
  const t0 = performance.now();
  const tick = () => {
    const ms = Math.round(performance.now() - t0);
    for (const e of document.querySelectorAll(${JSON.stringify(selector)})) {
      const id = e.dataset.testid; const p = at(e);
      const drawn = p.h > 0 && e.checkVisibility({ visibilityProperty: true, opacityProperty: true });
      const s = seen[id];
      if (!drawn) { if (s) s.hidden = true; continue }
      if (!s || s.hidden) seen[id] = { x: p.x, y: p.y, firstMs: ms, maxMove: s?.maxMove ?? 0, at: s?.at ?? null, shownAgain: !!s };
      else { const d = Math.max(Math.abs(p.y - s.y), Math.abs(p.x - s.x)); if (d > s.maxMove) { s.maxMove = d; s.at = ms } }
    }
    if (window.__ns === seen) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})()`
const stop = async (s) =>
  Object.entries((await s.eval(`(() => { const r = window.__ns; window.__ns = null; return r })()`)) ?? {}).map(([row, v]) => ({ row, ...v, maxMove: Math.round(v.maxMove) }))

const ROWS = '[data-testid^="more-"]:not([data-testid="more-panel"]):not([data-testid="more-section"]), [data-testid="filament-card"]'

async function openDesign(s, design) {
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ testid: 'make-home' })
  await s.settle()
  await s.click({ testid: 'make-all-models' })
  await s.waitFor({ testid: `model-design-${design}` }, { timeout: 20000 })
  await s.click({ testid: `model-design-${design}` })
  await s.waitFor({ testid: 'cad-workbench' }, { timeout: 30000 })
}

await sweep(import.meta.url, async (s) => {
  const design = await seedDesign(s, 'Shelf tidy')
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await s.until(async () => (await s.count({ css: '[data-testid^="ready-"] .rd-cardlink, [data-testid^="printing-"] .rd-cardlink' })) >= 3, 'the printers never drew', 30000)
  const ids = await s.eval(`[...new Set([...document.querySelectorAll('[data-testid^="printing-"], [data-testid^="lead-"], [data-testid^="need-"], [data-testid^="ready-"]')]
    .filter((e) => e.querySelector('.rd-cardlink')).map((e) => e.dataset.testid.replace(/^(printing|lead|need|ready)-/, '')))]`)
  s.check(ids.length >= 5, `the workshop shows only ${ids.length} printers`)

  // ---- 1. the printer page, every printer
  const all = []
  for (const id of ids) {
    await s.click({ testid: 'nav-printers' })
    await s.waitFor({ testid: 'printers-home' })
    const link = ['printing', 'lead', 'need', 'ready'].map((k) => `[data-testid="${k}-${id}"] .rd-cardlink`).join(', ')
    await s.waitFor({ css: link }, { timeout: 20000 })
    await s.eval(watch(ROWS))
    await s.eval(`document.querySelector(${JSON.stringify(link)}).click()`)
    await s.waitFor({ testid: 'printer-page' })
    await sleep(WATCH_MS)
    const rows = await stop(s)
    await s.shot(`printer-${id}`)
    s.check(rows.some((r) => r.row === 'more-files' && !r.hidden), `${id}: "Files on this printer" was never shown`)
    all.push(...rows.map((r) => ({ printer: id, ...r })))
  }
  const files = all.filter((r) => r.row === 'more-files')
  console.log(`  printer page: largest move after first drawn ${Math.max(...all.map((r) => r.maxMove))} px over ${all.length} rows on ${ids.length} printers; ` +
    `"Files on this printer" first drawn at ${files.map((r) => `${r.printer} ${r.firstMs} ms`).join(', ')}`)
  const moved = all.filter((r) => r.maxMove > MAX_PX)
  s.check(moved.length === 0, `printer page rows moved after they were drawn: ${moved.map((m) => `${m.printer} ${m.row} ${m.maxMove} px at ${m.at} ms`).join('; ')}`)

  // ---- 2. the Design workbench: Go back on an earlier version while the slice setup fills in above it
  await openDesign(s, design)
  // A second version (renamed and saved, as he would), so the first offers Go back.
  await s.waitFor({ testid: 'shape-preview' })
  await s.type({ testid: 'cad-name' }, 'Shelf tidy wide')
  await s.key('Tab')
  await s.until(() => s.eval(`!document.querySelector('[data-testid="cad-save"]').disabled`), 'Save never became available after a change', 30000)
  await s.click({ testid: 'cad-save' })
  await s.waitFor({ testid: 'cad-saved-card' }, { timeout: 120000 })
  const goBack = '[data-testid^="cad-revert-"]:not([data-testid^="cad-revert-sure"]):not([data-testid="cad-revert-warning"])'
  await s.waitFor({ css: goBack }, { timeout: 20000 })
  await s.eval(watch(goBack))
  await s.click({ testid: 'cad-slice' })
  await s.until(async () => (await s.count({ css: '[data-testid="slice-setup"], [data-testid="cad-action-problem"]' })) > 0, 'Slice it opened nothing', 60000)
  s.check(!(await s.count({ testid: 'cad-action-problem' })), `Slice it refused: ${await s.eval(`document.querySelector('[data-testid="cad-action-problem"]')?.innerText`)}`)
  await sleep(WATCH_MS)
  const back = await stop(s)
  s.check(back.length > 0 && !back.some((r) => r.hidden), 'Go back was not on screen after the slice setup filled in')
  console.log(`  workbench: Go back's largest move after it was (re)drawn ${Math.max(...back.map((r) => r.maxMove))} px (${back.map((r) => `shown again after the hold: ${r.shownAgain}, at ${r.firstMs} ms`).join(', ')})`)
  const backMoved = back.filter((r) => r.maxMove > MAX_PX)
  s.check(backMoved.length === 0, `Go back moved after it was drawn while the slice setup filled in: ${backMoved.map((m) => `${m.maxMove} px at ${m.at} ms`).join('; ')}`)
  await s.shot('workbench-go-back-settled')
})
