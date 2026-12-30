// The slicer on the Mac (the full Slice screen and the All settings editor), against the made-up workshop (docs/ACTIONS.md, ##
// Mac, rows proved by SweepMacSlice, and the user's rows naming it). Each row is claimed with covers(...) only after the
// assertions that prove it.
//
// The Slice screen is reached as he reaches it: Make > Borealis dragon (a two-colour 3MF) > View in 3D > Slicer settings.
// ONE slice runs (the dragon for the Snapmaker U1, two colours), inside s.sliceTurn, and its G-code is read from the hub's
// disk to prove the brim and the second tool.
//
// Colour mixing (mac.slice.mix) is proved on the U1's four PLA heads WITHOUT a second slice: everything on the mixing
// screen is arithmetic on the hub (the predicted colour, the extra tool changes) and sends nothing until Slice. Then the
// hub is set back to OrcaSlicer 2.4.2 with its own way-back flag (`orca_use_2_4_2` in the workshop hub's settings folder:
// read on every ask, no restart), the row is replaced by the hub's reason and fix, and the flag is removed again.
// mac.slice.orca: on the workshop's hub the installed OrcaSlicer matches its settings list and the 2.5 preview is retired
// (off), so the screen must say nothing about the version, keep Slice on and show no preview row. Its other
// half is in docs/ACTIONS.md, "cannot prove yet".
// mac.slice.compare: the workshop hub has the real OrcaSlicer 2.5.1 and 2.4.2 of this Mac. "Compare with OrcaSlicer 2.4.2"
// is clicked ONCE and the hub slices the file on both, one after the other (the only real slices of this script besides
// mac.slice.run); the card must name both versions and show figures and sentences, and no command may reach a printer. With
// the hub set back to 2.4.2 the row names 2.5.1 (not clicked there).
import { existsSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { sweep } from './lib.mjs'
import { body, choose, drag, hub, options, sleep } from './sweepHub.mjs'

const PANEL = '.viewer-tools-panel'
const panelText = (s) => s.eval(`document.querySelector('${PANEL}')?.innerText ?? ''`)
const checked = (s, testid) => s.eval(`!!document.querySelector('[data-testid="${testid}"]')?.checked`)
const disabled = (s, testid) => s.eval(`!!document.querySelector('[data-testid="${testid}"]')?.disabled`)
const pressed = (s, testid) => s.eval(`document.querySelector('[data-testid="${testid}"]')?.getAttribute('aria-pressed')`)
const selected = (s, testid) => s.eval(`(() => { const e = document.querySelector('[data-testid="${testid}"]'); return e ? e.options[e.selectedIndex]?.text ?? '' : '' })()`)

/** The newest finished G-code of a slice of HIS file on the workshop hub (the cube probes are "defaults-...", size estimates "size-..."). */
function newestSlice(s, since) {
  const root = join(s.workshopOut, 'hub', 'data', 'slicer', 'jobs')
  const found = []
  for (const d of readdirSync(root)) {
    if (/^(defaults|size)-/.test(d)) continue
    const out = join(root, d, 'out')
    let names = []
    try { names = readdirSync(out) } catch { continue }
    for (const n of names.filter((x) => x.endsWith('.gcode'))) {
      const p = join(out, n)
      const t = statSync(p).mtimeMs
      if (t >= since) found.push({ p, t })
    }
  }
  found.sort((a, b) => b.t - a.t)
  return found[0] ? readFileSync(found[0].p, 'utf8') : null
}
const header = (g, key) => g.match(new RegExp(`^; ${key} = (.*)$`, 'm'))?.[1] ?? null

/** Open a settings row (its header toggles, so only when it is closed). */
async function openRow(s, key) {
  await s.waitFor({ testid: `ss-open-${key}` })
  if ((await s.eval(`document.querySelector('[data-testid="ss-open-${key}"]').getAttribute('aria-expanded')`)) !== 'true')
    await s.click({ testid: `ss-open-${key}` })
}

/** Empty a text box as he would: select everything in it and press Backspace. */
async function clearBox(s, spec) {
  await s.type(spec, 'x')
  await s.eval(`document.activeElement.select()`)
  await s.key('Backspace')
}

async function openSlicer(s) {
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ text: 'Borealis dragon' }, { timeout: 20000 })
  await s.click({ text: 'Borealis dragon' })
  await s.waitFor({ testid: 'model-page' })
  await s.settle()
  await s.click({ testid: 'mp-view-3d' })
  await s.waitFor({ testid: 'viewer-canvas' })
  await s.click({ testid: 'viewer-tools-slicer' })
  await s.waitFor({ testid: 'slice-setup' })
  await s.settle()
}

await sweep(import.meta.url, async (s) => {
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await openSlicer(s)

  // ======================================================= setup: printer, presets, a printer with no profiles says why
  s.check(/Sliced on your Mac with OrcaSlicer/.test(await panelText(s)), 'the slice screen does not say what slices')
  await s.click({ testid: 'slice-printer-voron-bench' })
  await s.settle()
  await s.until(async () => (await s.count({ testid: 'slice-no-profiles' })) + (await s.count({ testid: 'slice-presets-problem' })) > 0,
    'a printer with no slicing profiles does not say so')
  const noProf = await s.text({ css: '[data-testid="slice-no-profiles"], [data-testid="slice-presets-problem"]' })
  console.log(`  no profiles: ${noProf}`)
  s.check(/Voron|profile/i.test(noProf), `the no-profiles notice does not say why: "${noProf}"`)
  s.check(await disabled(s, 'slice-button'), 'Slice is enabled for a printer with no profiles')
  await s.shot('slice-no-profiles')
  await s.click({ testid: 'slice-printer-snapmaker-u1' })
  await s.settle()
  await s.until(async () => (await pressed(s, 'slice-printer-snapmaker-u1')) === 'true', 'the U1 is not shown as chosen')
  s.check((await pressed(s, 'slice-printer-voron-bench')) !== 'true', 'two printers are chosen at once')
  await s.until(async () => /Snapmaker U1 \(0\.4 nozzle\)/.test(await selected(s, 'slice-preset-machine')), 'the U1 machine preset is not the 0.4 nozzle')
  const proc = (await options(s, { testid: 'slice-preset-process' })).find((o) => /0\.16 Optimal/.test(o.text))
  s.check(proc, 'no 0.16 Optimal process for the U1')
  await choose(s, { testid: 'slice-preset-process' }, proc.value)
  await s.until(async () => /0\.16 Optimal/.test(await selected(s, 'slice-preset-process')), 'the chosen process preset does not show on its row')
  await s.shot('slice-setup-u1')

  // Find a filament profile: searches every profile Orca ships, offline; one can be brought in.
  await s.click({ testid: 'slice-find-profile' })
  await s.waitFor({ testid: 'profile-finder' })
  s.check(/Nothing is fetched from the internet/.test(await s.text({ testid: 'profile-finder' })), 'the profile finder does not say it is offline')
  await s.type({ testid: 'profile-finder-query' }, 'PETG')
  await s.click({ testid: 'profile-finder-search' })
  await s.waitFor({ testid: 'profile-finder-found' }, { timeout: 30000 })
  const hits = await s.eval(`[...document.querySelectorAll('[data-testid^="profile-import-"]')].map((e) => e.dataset.testid)`)
  s.check(hits.length >= 1, 'searching PETG found no profile to bring in')
  s.check(/\d+ found among \d+ filaments/.test(await s.text({ testid: 'profile-finder-found' })), 'the finder does not say how many it found')
  s.check(/PETG/.test(await s.text({ testid: 'profile-finder' })), 'the finds are not PETG profiles')
  await s.click({ testid: hits[0] })
  await s.waitFor({ testid: hits[0].replace('profile-import-', 'profile-imported-') }, { timeout: 30000 })
  await s.shot('profile-finder')
  await s.click({ text: '‹ Slice' })
  await s.waitFor({ testid: 'slice-setup' })

  // Calibration opens its own panel and returns.
  await s.click({ testid: 'calibration-entry' })
  await s.until(async () => (await s.count({ testid: 'slice-setup' })) === 0, 'Calibrate did not open its panel')
  await s.until(async () => /Temperature tower/.test(await panelText(s)), 'Calibrate does not list its tests')
  await s.shot('calibration')
  await s.click({ text: 'Close', within: PANEL })
  await s.waitFor({ testid: 'slice-setup' })

  // ======================================================= All settings: every Orca setting, grouped, filtered, edited, saved
  await s.click({ testid: 'slice-all-settings' })
  await s.waitFor({ testid: 'ss' })
  const summary = await s.text({ testid: 'ss-summary' })
  const total = Number(summary.match(/(\d+) settings from OrcaSlicer/)?.[1])
  s.check(total >= 850, `the editor does not list every Orca setting: "${summary.slice(0, 120)}"`)
  s.check(/cannot change them\. Open one and it says which/.test(summary), 'the summary does not say read-only rows explain themselves')
  const sections = await s.eval(`[...document.querySelectorAll('[data-testid^="ss-section-"]')].map((e) => e.dataset.testid.replace('ss-section-', ''))`)
  for (const g of ['process.quality', 'process.strength', 'process.speed', 'process.support', 'filament.cooling', 'machine.extruder'])
    s.check(sections.includes(g), `Orca's group ${g} is missing: ${sections.join(', ')}`)
  await s.shot('all-settings')
  const rowCount = () => s.eval(`document.querySelectorAll('[data-testid^="ss-row-"]').length`)
  // Search.
  await s.type({ testid: 'ss-search' }, 'brim')
  await s.until(async () => (await s.count({ testid: 'ss-row-brim_type' })) === 1, 'searching "brim" does not find Brim type')
  s.check((await rowCount()) < 20, 'searching "brim" did not narrow the list')
  await s.type({ testid: 'ss-search' }, 'zzzz no such setting')
  await s.waitFor({ testid: 'ss-empty' })
  await s.click({ css: '[data-testid="ss-empty"] button' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="ss-search"]').value`)) === '', 'Clear search and filters did not clear the search')
  // A read-only row says why in one sentence.
  await s.type({ testid: 'ss-search' }, 'printer model')
  await s.waitFor({ testid: 'ss-open-printer_model' })
  await openRow(s, 'printer_model')
  await s.waitFor({ testid: 'ss-why-printer_model' })
  const why = await s.text({ testid: 'ss-why-printer_model' })
  s.check(why.length > 20 && why.split(/\.\s/).length <= 2, `the read-only row does not say why in one sentence: "${why}"`)
  await s.shot('read-only-why')
  // Level and the two filters.
  await clearBox(s, { testid: 'ss-search' })
  // Sections open one at a time, as Orca's tabs: open Quality, then compare its rows at Simple and at All levels.
  await s.waitFor({ testid: 'ss-page-process.quality' })
  if ((await s.eval(`document.querySelector('[data-testid="ss-page-process.quality"]').getAttribute('aria-expanded')`)) !== 'true')
    await s.click({ testid: 'ss-page-process.quality' })
  await s.until(async () => (await rowCount()) > 0, 'opening Quality listed no settings')
  await choose(s, { testid: 'ss-level' }, 'simple')
  await sleep(300)
  const simple = await rowCount()
  await choose(s, { testid: 'ss-level' }, 'all')
  await s.until(async () => (await rowCount()) > simple, 'All levels does not list more than Simple')
  await s.click({ testid: 'ss-editable-only' })
  await s.until(async () => (await rowCount()) > 0 && (await checked(s, 'ss-editable-only')), 'Only what I can change did nothing')
  await s.click({ testid: 'ss-editable-only' })
  // A chip opens its setting; edit it; it shows as changed; Only what I changed lists it; per-row reset.
  await s.click({ testid: 'ss-chip-wall_loops' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="ss-search"]').value`)) !== '' && (await s.count({ testid: 'ss-row-wall_loops' })) === 1,
    'the Walls chip did not find the walls setting')
  await openRow(s, 'wall_loops')
  await s.waitFor({ testid: 'ss-control-wall_loops-0' })
  await s.type({ testid: 'ss-control-wall_loops-0' }, '4')
  await s.until(async () => /4/.test(await s.text({ testid: 'ss-value-wall_loops' })), 'editing walls to 4 does not show 4')
  await s.click({ testid: 'ss-changed-only' })
  await s.until(async () => (await rowCount()) === 1 && (await s.count({ testid: 'ss-row-wall_loops' })) === 1, 'Only what I changed does not list just the walls')
  await s.waitFor({ testid: 'ss-changed-text' })
  await s.shot('changed-only')
  await s.click({ testid: 'ss-reset-wall_loops' })
  await s.until(async () => (await rowCount()) === 0, 'the per-row reset did not put the walls back')
  await s.click({ testid: 'ss-changed-only' })
  // A switch row.
  await s.type({ testid: 'ss-search' }, 'spiral')
  await s.waitFor({ testid: 'ss-switch-spiral_mode' })
  const sw0 = await checked(s, 'ss-switch-spiral_mode')
  await s.click({ testid: 'ss-switch-spiral_mode' })
  await s.until(async () => (await checked(s, 'ss-switch-spiral_mode')) !== sw0, 'the spiral switch did not flip')
  await s.click({ testid: 'ss-switch-spiral_mode' })
  await s.until(async () => (await checked(s, 'ss-switch-spiral_mode')) === sw0, 'the spiral switch did not flip back')
  // Reset all asks first.
  await s.type({ testid: 'ss-search' }, 'wall loops')
  await openRow(s, 'wall_loops')
  await s.type({ testid: 'ss-control-wall_loops-0' }, '3')
  await s.waitFor({ testid: 'ss-reset-all' })
  await s.click({ testid: 'ss-reset-all' })
  await s.waitFor({ testid: 'ss-reset-all-ask' })
  s.check(/back to the preset\? Your changes here are lost/.test(await s.text({ testid: 'ss-reset-all-ask' })), 'Reset all does not say what is lost')
  s.check(/3/.test(await s.text({ testid: 'ss-value-wall_loops' })), 'Reset all reset before asking')
  await s.shot('reset-all-asks')
  await s.click({ testid: 'ss-reset-all-no' })
  await s.waitFor({ testid: 'ss-reset-all-ask' }, { gone: true })
  s.check(/3/.test(await s.text({ testid: 'ss-value-wall_loops' })), 'Keep them still reset the walls')
  // Save as a new preset, rename it, delete it (asks first).
  await s.type({ testid: 'ss-save-name' }, 'Sweep three walls')
  await s.click({ testid: 'ss-save-new' })
  const savedId = (name) => s.eval(`(() => { const e = [...document.querySelectorAll('[data-testid^="ss-saved-rename-"]')]
    .find((b) => b.closest('[data-testid^="ss-saved-"]:not([data-testid^="ss-saved-rename-"])')?.innerText.includes(${JSON.stringify(name)}));
    return e ? e.dataset.testid.replace('ss-saved-rename-', '') : null })()`)
  const pid = await s.until(() => savedId('Sweep three walls'), 'the saved preset is not listed', 20000)
  await s.click({ testid: `ss-saved-rename-${pid}` })
  await s.type({ testid: 'ss-rename-name' }, 'Sweep strong')
  await s.click({ testid: 'ss-rename-yes' })
  await s.until(async () => /Sweep strong/.test(await s.text({ testid: 'ss-saved' })), 'Rename did not rename the preset')
  await s.shot('preset-saved-renamed')
  await s.click({ testid: 'ss-done' })
  await s.waitFor({ testid: 'ss' }, { gone: true })
  // Saved: the slice screen offers it and choosing it applies it.
  await s.waitFor({ testid: 'slice-saved' })
  await choose(s, { testid: 'slice-saved' }, pid)
  await s.until(async () => /changed/.test(await s.text({ testid: 'slice-all-settings' })), 'choosing the saved preset changed no setting')
  await s.click({ testid: 'slice-all-settings' })
  await s.waitFor({ testid: `ss-saved-delete-${pid}` })
  await s.click({ testid: `ss-saved-delete-${pid}` })
  await s.waitFor({ testid: 'ss-delete-ask' })
  s.check((await s.count({ testid: `ss-saved-delete-${pid}` })) === 1, 'Delete deleted before asking')
  await s.click({ testid: 'ss-delete-yes' })
  await s.waitFor({ testid: `ss-saved-delete-${pid}` }, { gone: true })
  await s.click({ testid: 'ss-reset-all' })
  await s.click({ testid: 'ss-reset-all-yes' })
  await s.waitFor({ testid: 'ss-reset-all' }, { gone: true })
  s.check(/Nothing changed from the preset/.test(await s.text({ testid: 'ss-changed-text' })), 'Reset all (yes) left changes')
  await s.click({ testid: 'ss-done' })
  await s.waitFor({ testid: 'slice-setup' })
  s.covers('mac.slicersettings.browse', 'mac.slicersettings.edit', 'user.prep.every-orca-setting')

  // ======================================================= the plate: open, plate choice, toggles, steppers, Reset
  await s.click({ testid: 'slice-plate-open' })
  await s.waitFor({ testid: 'slice-plate-controls' })
  const plateOpts = await options(s, { testid: 'slice-plate-picker' })
  s.check(plateOpts.length >= 1, 'the plate picker offers nothing')
  await choose(s, { testid: 'slice-plate-picker' }, plateOpts[plateOpts.length - 1].value)
  for (const t of ['slice-plate-arrange', 'slice-plate-orient']) {
    const was = await checked(s, t)
    await s.click({ testid: t })
    await s.until(async () => (await checked(s, t)) !== was, `${t} did not toggle`)
  }
  const rz = () => s.text({ testid: 'slice-plate-rotateZ-value' })
  const rz0 = await rz()
  await s.click({ testid: 'slice-plate-rotateZ-more' })
  await s.until(async () => (await rz()) !== rz0, 'the rotate stepper did not step')
  await s.click({ testid: 'slice-plate-scalePercent-less' })
  await s.waitFor({ testid: 'slice-plate-reset' })
  await s.shot('plate')
  await s.click({ testid: 'slice-plate-reset' })
  await s.until(async () => (await rz()) === rz0, 'Reset did not put the rotation back')
  s.covers('mac.slice.plate')

  // ======================================================= objects: own setting, height range, remove, reset
  await s.click({ testid: 'slice-objects-row' })
  await s.waitFor({ testid: 'so-object-1' })
  await s.click({ testid: 'so-object-1' })
  await s.waitFor({ testid: 'so-object' })
  await s.click({ testid: 'so-add-setting' })
  await s.waitFor({ testid: 'so-picker' })
  await s.type({ testid: 'so-search' }, 'sparse infill density')
  await s.waitFor({ testid: 'so-match' })
  await s.settle()
  await openRow(s, 'sparse_infill_density')
  await s.waitFor({ testid: 'ss-control-sparse_infill_density-0' })
  await s.settle()
  await s.type({ testid: 'ss-control-sparse_infill_density-0' }, '40%')
  s.check((await s.eval(`document.querySelector('[data-testid="so-search"]').value`)) === 'sparse infill density', 'the typing went into the search box')
  await s.until(async () => /40%/.test(await s.text({ testid: 'ss-row-sparse_infill_density' })), 'the object setting did not take 40%')
  s.check((await s.count({ testid: 'ss-problem-sparse_infill_density' })) === 0, `the object setting was refused: ${await body(s)}`)
  await s.click({ testid: 'so-back' })
  await s.waitFor({ testid: 'so-own-sparse_infill_density' }, { timeout: 15000 })
  s.check(/40%/.test(await s.text({ testid: 'so-own-sparse_infill_density' })), 'the object page does not list its own 40% infill')
  await s.click({ testid: 'so-add-range' })
  await s.type({ testid: 'so-range-from' }, '0')
  await s.type({ testid: 'so-range-to' }, '10')
  await s.click({ testid: 'so-range-add' })
  await s.waitFor({ css: '[data-testid^="so-range-"][data-testid$="0"]:not([data-testid*="remove"])' })
  await s.shot('object-own-settings')
  await s.click({ css: '[data-testid^="so-range-remove-"]' })
  await s.waitFor({ testid: 'so-ranges-none' })
  await s.click({ testid: 'so-own-clear-sparse_infill_density' })
  await s.waitFor({ testid: 'so-own-sparse_infill_density' }, { gone: true })
  await s.click({ testid: 'so-reset' }).catch(() => {})
  await s.click({ testid: 'so-back' })
  await s.waitFor({ testid: 'so-object-1' })

  // ======================================================= paint: kind, mode, filament, size, draw, undo, clear, turn, Done
  await s.click({ testid: 'so-paint' })
  await s.waitFor({ testid: 'slice-paint' })
  await s.waitFor({ testid: 'sp-controls' }, { timeout: 60000 })
  const kinds = await s.eval(`[...document.querySelectorAll('[data-testid^="sp-kind-"]')].map((e) => e.dataset.testid)`)
  s.check(kinds.length >= 2, `fewer than two paint kinds: ${kinds}`)
  const colourKind = kinds.find((k) => /colou?r|filament|mmu/i.test(k)) ?? kinds[0]
  await s.click({ testid: colourKind })
  await s.until(async () => (await pressed(s, colourKind)) === 'true', 'choosing the paint kind did not show it chosen')
  if (await s.count({ testid: 'sp-filament-2' })) await s.click({ testid: 'sp-filament-2' })
  const modes = await s.eval(`[...document.querySelectorAll('[data-testid^="sp-mode-"]')].map((e) => e.dataset.testid)`)
  if (modes.length) await s.click({ testid: modes[0] })
  const size0 = await s.text({ testid: 'sp-brush-text' })
  await s.eval(`(() => { const e = document.querySelector('[data-testid="sp-brush-size"]'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(e, String(Number(e.max))); e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await s.until(async () => (await s.text({ testid: 'sp-brush-text' })) !== size0, 'the brush size did not change')
  const strokes = async () => Number((await s.text({ testid: 'sp-count' })).match(/\d+/)?.[0] ?? 0)
  const c0 = await strokes()
  const cv = await s.center({ css: '[data-testid="slice-paint"] canvas' })
  await drag(s, { x: cv.x - 40, y: cv.y }, { x: cv.x + 40, y: cv.y + 10 })
  await s.until(async () => (await strokes()) > c0, 'drawing on the model painted nothing')
  await s.shot('painted')
  await s.click({ testid: 'sp-undo' })
  await s.until(async () => (await strokes()) === c0, 'Undo did not take the stroke away')
  // Clicking Undo scrolled the panel, so the model is measured again before the second stroke.
  const cv2 = await s.center({ css: '[data-testid="slice-paint"] canvas' })
  await drag(s, { x: cv2.x - 40, y: cv2.y }, { x: cv2.x + 40, y: cv2.y + 10 })
  await s.until(async () => (await strokes()) > c0, 'drawing again painted nothing')
  const turn0 = await checked(s, 'sp-turn')
  await s.click({ testid: 'sp-turn' })
  await s.until(async () => (await checked(s, 'sp-turn')) !== turn0, 'Turn the model did not toggle')
  await s.click({ testid: 'sp-turn' })
  await s.click({ testid: 'sp-done' })
  await s.waitFor({ testid: 'slice-objects' })
  // Done is pressed once the list has loaded, as a person would: the list's arrival moves the panel under the pointer.
  await s.waitFor({ testid: 'so-paint' })
  await s.click({ testid: 'so-back' })
  await s.waitFor({ testid: 'slice-paint-pill' })
  await s.shot('paint-kept')
  // Clear works too (the slice below is of the model as authored).
  await s.click({ testid: 'slice-objects-row' })
  await s.click({ testid: 'so-paint' })
  await s.waitFor({ testid: 'sp-controls' }, { timeout: 60000 })
  await s.click({ testid: 'sp-clear' })
  await s.until(async () => (await strokes()) === 0, 'Clear left strokes on the model')
  await s.click({ testid: 'sp-done' })
  await s.waitFor({ testid: 'so-paint' })
  await s.click({ testid: 'so-back' })
  // Back on the slice screen (the pill is also absent on the Objects screen, so "gone" alone would prove nothing).
  await s.waitFor({ testid: 'slice-objects-row' })
  await s.waitFor({ testid: 'slice-paint-pill' }, { gone: true })
  s.covers('mac.slice.paint')

  // ======================================================= ask the AI to change settings; Undo reverts
  await s.click({ testid: 'slice-ask-row' })
  await s.waitFor({ testid: 'slice-ask-text' })
  s.check(await disabled(s, 'slice-ask-submit'), 'Submit is enabled with nothing asked')
  await s.type({ testid: 'slice-ask-text' }, 'make it stronger')
  // Submit slices again with the change (a real slice on the hub), so it takes the slice turn.
  await s.sliceTurn(async () => {
    await s.click({ testid: 'slice-ask-submit' })
    await s.waitFor({ testid: 'slice-asked' }, { timeout: 300000 })
    await s.settle(60000)
  })
  const changes = await s.eval(`[...document.querySelectorAll('[data-testid^="asked-change-"]')].map((e) => e.dataset.testid)`)
  const asked = await s.text({ testid: 'slice-asked' })
  await s.shot('asked')
  s.check(changes.length >= 1, `"make it stronger" proposed no change: ${asked}`)
  s.check(/You asked: .make it stronger./.test(asked) && /Wall count: 2 to 4/.test(asked), `the result does not say what the assistant changed and why: ${asked}`)
  for (const h of await s.eval(`[...document.querySelectorAll('[data-testid^="slice-held-apply-"]')].map((e) => e.dataset.testid)`)) await s.click({ testid: h })
  // Undo takes the asked change out again (back to the settings as they were).
  await s.sliceTurn(async () => {
    await s.click({ testid: 'asked-undo' })
    await s.waitFor({ testid: 'slice-asked' }, { gone: true, timeout: 300000 })
    await s.settle(60000)
  })
  await s.waitForText(/Put back\. The slice on screen still has the assistant's changes; slice again to see it as it was\./)
  await s.shot('ask-undone')
  // Back on the setup, the asked change is gone from the settings (nothing counted as changed).
  await s.click({ testid: 'slice-again' })
  await s.waitFor({ testid: 'slice-button' })
  await s.until(async () => !/\d+ changed/.test(await s.text({ testid: 'slice-all-settings' })), 'Undo did not take the asked change out of the settings')
  s.covers('mac.slice.ask')

  // ======================================================= Slice (one run): running, result, see layers, add to queue, again
  const t0 = Date.now()
  await s.sliceTurn(async () => {
    await s.click({ testid: 'slice-button' })
    await s.waitFor({ testid: 'slice-running' }, { timeout: 15000 })
    // The bar shows while Orca works; a small model can finish between two looks, so the result arriving counts too
    // (the running state itself was seen just above).
    await s.until(async () => (await s.count({ testid: 'slice-bar' })) > 0 || (await s.count({ css: '[data-testid^="slice-metric-"]' })) > 0 ||
      (await s.count({ testid: 'slice-failed' })) > 0, 'neither the progress bar nor a result showed', 120000)
    // 120 s, not the 15 s default it had by accident: the bar needs Orca's FIRST percentage, and a busy runner took over
    // 15 s to print one while the slice was healthy (Seen: hub.log shows the job alive with heartbeats and no
    // percentage yet; in a passing run the first one came after ~3 s). The whole slice is allowed 300 s just below.
    await s.shot('slicing')
    await s.until(async () => (await s.count({ css: '[data-testid^="slice-metric-"]' })) > 0 || (await s.count({ testid: 'slice-failed' })) > 0, 'the slice never finished', 300000)
  })
  s.check((await s.count({ testid: 'slice-failed' })) === 0, `the slice failed: ${await panelText(s)}`)
  const metrics = await s.eval(`[...document.querySelectorAll('[data-testid^="slice-metric-"]')].map((e) => e.innerText.replace(/\\n/g, ' '))`)
  s.check(metrics.length >= 2, `the result shows fewer than two figures: ${metrics}`)
  const g = newestSlice(s, t0)
  s.check(g, 'no G-code of the slice on the hub')
  // Two colours really sliced: both tools print.
  s.check(/^T1\b/m.test(g) && /^T0\b/m.test(g), 'the sliced G-code does not use two tools')
  // No brim by default, and the brim the preset wanted is stated as turned off.
  s.check(header(g, 'brim_type') === 'no_brim', `a default slice has brim_type = ${header(g, 'brim_type')}`)
  const warn = await s.text({ testid: 'slice-warnings' })
  // Said as what PrinterPilot did (real-maker check: "the preset's automatic brim is off" read as a contradiction).
  s.check(/No brim: PrinterPilot turned off the preset's automatic brim/.test(warn), `the result does not say why there is no brim: "${warn}"`)
  // Bed at 50 or more.
  const bed = Number(header(g, 'first_layer_bed_temperature')?.split(',')[0])
  s.check(bed >= 50, `the slice heats the bed to ${bed}°C`)
  await s.shot('sliced')
  s.covers('user.mac.multicolour-slice', 'user.prep.no-brim-default')

  await s.click({ testid: 'slice-see-layers' })
  await s.waitFor({ testid: 'viewer-layer-slider' }, { timeout: 60000 })
  await s.shot('slice-layers')
  await s.click({ css: '[role=dialog]:last-of-type [data-testid="viewer-close"]' })
  await s.waitFor({ testid: 'slice-see-layers' })
  const queued0 = JSON.stringify((await hub(s, '/v1/queue')).json).match(/"id"/g)?.length ?? 0
  await s.click({ testid: 'slice-add-to-queue' })
  await s.until(async () => (await s.count({ testid: 'slice-queued' })) > 0 || (await s.count({ testid: 'slice-queue-problem' })) > 0, 'Add to queue said nothing', 30000)
  s.check((await s.count({ testid: 'slice-queue-problem' })) === 0, `Add to queue failed: ${await panelText(s)}`)
  s.check((JSON.stringify((await hub(s, '/v1/queue')).json).match(/"id"/g)?.length ?? 0) > queued0, 'Add to queue added nothing to the hub queue')
  await s.shot('added-to-queue')
  await s.click({ testid: 'slice-again' })
  await s.waitFor({ testid: 'slice-setup' })
  s.check((await pressed(s, 'slice-printer-snapmaker-u1')) === 'true', 'Again lost the printer')
  // mac.slice.setup is NOT claimed: its tray picker appears only for a printer that picks trays per colour (an H3C-style
  // Bambu), which the workshop does not have (docs/ACTIONS.md, "cannot prove yet").
  s.covers('mac.slice.run')

  // ======================================================= which OrcaSlicer: a match says nothing; no retired preview
  const version = (await hub(s, '/v1/slicer/version')).json
  s.check(version?.orca_version_check?.matches === true, `the workshop hub's OrcaSlicer does not match its list: ${JSON.stringify(version?.orca_version_check)}`)
  s.check(version?.orca_preview?.on !== true, 'the retired 2.5 preview is on on the workshop hub')
  s.check((await s.count({ testid: 'slice-orca-version' })) === 0, 'a matching OrcaSlicer still shows a version note')
  s.check(!(await disabled(s, 'slice-button')), 'Slice is off although OrcaSlicer matches')
  s.check((await s.count({ testid: 'orca-compare-button' })) + (await s.count({ text: 'OrcaSlicer 2.5 preview' })) === 0,
    'the retired 2.5 preview row shows on a hub with the preview off')

  // ======================================================= Compare settings: two real slices on the hub, nothing to a printer
  s.check(version?.can_compare === true, `the workshop hub does not report can_compare: ${JSON.stringify(version)}`)
  s.check(version?.compare_name === 'OrcaSlicer 2.4.2', `the hub does not compare with OrcaSlicer 2.4.2: ${version?.compare_name}`)
  await s.waitFor({ testid: 'slice-compare-row' }, { timeout: 30000 })
  const cmpLabel = await s.text({ testid: 'slice-compare-row' })
  s.check(/Compare with OrcaSlicer 2\.4\.2/.test(cmpLabel), `the compare row does not say what it compares with: "${cmpLabel}"`)
  s.check(!(await disabled(s, 'slice-compare-row')), 'the compare row is off on a hub that can compare')
  s.check((await s.count({ testid: 'slice-compare-reason' })) === 0, 'an enabled compare row shows a reason')
  // The U1 has no presets in OrcaSlicer 2.4.2, so the hub lends it 2.5.1's and says so BEFORE the click.
  const forU1 = (await hub(s, '/v1/slicer/version?printer=snapmaker-u1')).json
  console.log(`  hub compare answer for the U1: ${JSON.stringify({ can: forU1?.can_compare, note: forU1?.compare_note, with: forU1?.compare_with })}`)
  const cmpNote = await s.until(async () => ((await s.count({ testid: 'slice-compare-note' })) > 0 ? s.text({ testid: 'slice-compare-note' }) : null),
    'the compare row does not say that 2.4.2 borrows the U1 presets', 30000)
  s.check(/has no presets for this printer/.test(cmpNote) && /2\.5\.1 presets/.test(cmpNote), `the compare note is not the hub's: "${cmpNote}"`)
  s.check((await s.count({ testid: 'orca-compare' })) === 0, 'a comparison is on screen before the click')
  const cmdMark = s.commands().length
  await s.shot('compare-row')
  await s.click({ testid: 'slice-compare-row' })
  await s.until(async () => (await s.count({ testid: 'orca-compare' })) + (await s.count({ testid: 'orca-compare-problem' })) > 0, 'Compare showed neither a card nor a problem after the click', 60000)
  if ((await s.count({ testid: 'orca-compare-problem' })) > 0) {
    await s.shot('compare-problem')
    throw new Error(`Compare was refused: ${await s.text({ testid: 'orca-compare-problem' })}`)
  }
  s.check(await disabled(s, 'slice-compare-row'), 'the compare row is still on while the comparison runs')
  await s.until(
    async () => (await s.count({ testid: 'orca-compare-problem' })) > 0 || /side by side|did not finish/.test(await s.text({ testid: 'orca-compare' })),
    'the comparison neither finished nor failed', 900000)
  s.check((await s.count({ testid: 'orca-compare-problem' })) === 0, 'the comparison hit a problem (see the screenshot)')
  const cmpCard = await s.eval(`document.querySelector('[data-testid="orca-compare"]').innerText`)
  console.log(`  compare card: ${cmpCard.replace(/\n+/g, ' | ')}`)
  s.check(/2\.5\.1 presets/.test(cmpCard), `the finished card does not say both slices used the 2.5.1 presets: ${cmpCard}`)
  s.check(!/did not finish/.test(cmpCard), `the comparison failed: ${cmpCard}`)
  s.check(/OrcaSlicer 2\.5\.1 and 2\.4\.2, side by side/.test(cmpCard), `the finished card is not titled with both versions: ${cmpCard}`)
  const cmpHeads = await s.eval(`[...document.querySelectorAll('[data-testid="orca-compare"] th')].map((t) => t.innerText)`)
  s.check(cmpHeads.includes("OrcaSlicer 2.5.1") && cmpHeads.includes("OrcaSlicer 2.4.2"), `the columns do not name both versions: ${JSON.stringify(cmpHeads)}`)
  s.check((await s.count({ css: '[data-testid^="orca-compare-"][data-testid$="print_time_s"]' })) === 1, 'the compare card has no print time row')
  s.check((await s.count({ css: '[data-testid="orca-compare"] tbody tr' })) >= 2, 'the compare card shows fewer than two figure rows')
  s.check((await s.count({ css: '[data-testid="orca-compare-sentences"] .pp-body' })) >= 1, 'the compare card has no sentences')
  s.check((await s.count({ testid: 'orca-compare-settings' })) + (await s.count({ text: 'setting' })) > 0, 'the compare card says nothing about settings')
  s.check(s.commands(cmdMark).length === 0, `Compare sent something to a printer: ${JSON.stringify(s.commands(cmdMark))}`)
  s.check(!(await disabled(s, 'slice-compare-row')), 'the compare row stays off after the comparison finished')
  await s.shot('compare-done')
  s.covers('mac.slice.compare')

  // ======================================================= colour mixing on the U1 (four PLA heads), no slice
  s.check(version?.can_mix === true, `the workshop hub does not report can_mix: ${JSON.stringify(version)}`)
  await s.waitFor({ testid: 'slice-mix-row' }, { timeout: 30000 })
  s.check((await s.count({ testid: 'slice-mix-unavailable' })) === 0, 'a hub that can mix shows the "mixing is off" card')
  await s.click({ testid: 'slice-mix-row' })
  await s.waitFor({ testid: 'slice-mix' })
  await s.shot('mix-open')
  await s.click({ testid: 'slice-mix-toggle' })
  await s.waitFor({ testid: 'slice-mix-filament-1' })
  s.check(/Stop mixing/.test(await s.text({ testid: 'slice-mix-toggle' })), 'Mix colours did not turn mixing on')
  const heads = await s.eval(`[...document.querySelectorAll('[data-testid^="slice-mix-filament-"]')].length`)
  s.check(heads >= 4, `the U1's four heads are not offered to mix (${heads})`)
  // Heads 1 and 2: pressed in, whatever was chosen first.
  for (const n of [1, 2]) {
    if ((await pressed(s, `slice-mix-filament-${n}`)) !== 'true') {
      await s.click({ testid: `slice-mix-filament-${n}` })
      await s.until(async () => (await pressed(s, `slice-mix-filament-${n}`)) === 'true', `head ${n} did not join the mix`)
    }
  }
  for (const n of [3, 4]) {
    if ((await pressed(s, `slice-mix-filament-${n}`)) === 'true') {
      await s.click({ testid: `slice-mix-filament-${n}` })
      await s.until(async () => (await pressed(s, `slice-mix-filament-${n}`)) !== 'true', `head ${n} did not leave the mix`)
    }
  }
  await s.waitFor({ css: '[data-testid^="slice-mix-share-"]' })
  const shares = async () => s.eval(`[...document.querySelectorAll('[data-testid^="slice-mix-share-"] input[type=range]')].map((e) => Number(e.value))`)
  s.check((await shares()).length >= 1, 'two heads chosen but no ratio slider')
  // The ratio: one step with the keyboard moves it (the predicted colour follows), then back to 50/50.
  const swatch = async () => s.eval(`document.querySelector('[data-testid="slice-mix-swatch"]')?.getAttribute('aria-label') ?? ''`)
  await s.until(async () => /Predicted colour #/.test(await swatch()), 'no predicted colour for heads 1 and 2')
  const mixSw0 = await swatch()
  const target = async (v) => {
    // One key at a time, and the next only once the slider has moved (or 3 s have passed): on a busy Mac the screen answers a key
    // late, and a fixed 80 ms between keys then pressed again on a slider that had not moved yet.
    for (let i = 0; i < 60 && (await shares())[0] !== v; i++) {
      const before = (await shares())[0]
      await s.eval(`document.querySelector('[data-testid^="slice-mix-share-"] input[type=range]').focus()`)
      await s.key(before < v ? 'ArrowRight' : 'ArrowLeft')
      for (let w = 0; w < 30 && (await shares())[0] === before; w++) await sleep(100)
    }
    await s.until(async () => (await shares())[0] === v, `the ratio did not reach ${v}`)
  }
  await target(70)
  await s.until(async () => (await swatch()) !== mixSw0, 'moving the ratio did not change the predicted colour')
  await target(50)
  await s.until(async () => /50\s*%/.test(await s.text({ css: '[data-testid^="slice-mix-share-"]' })), 'the ratio does not read 50 %')
  await s.waitFor({ testid: 'slice-mix-estimate' }, { timeout: 30000 })
  const estimate = await s.text({ testid: 'slice-mix-estimate' })
  console.log(`  mix 50/50: ${await swatch()}; ${estimate}`)
  s.check(/tool change|swap|change/i.test(estimate), `the estimate does not say what mixing adds: "${estimate}"`)
  await s.shot('mix-50-50')
  // Match a colour: Find mixes lists recipes; "Use this" sets the mix to one.
  await s.click({ testid: 'slice-mix-match' })
  await s.waitFor({ testid: 'slice-mix-suggestion-0' }, { timeout: 30000 })
  await s.click({ testid: 'slice-mix-suggestion-0' })
  await s.until(async () => /Predicted colour #/.test(await swatch()), 'Use this left no predicted colour')
  await s.shot('mix-suggestion-used')
  // Back to heads 1 + 2 at 50/50 (a suggestion may pick others), the mix this proof uses.
  for (const n of [1, 2]) if ((await pressed(s, `slice-mix-filament-${n}`)) !== 'true') {
    await s.click({ testid: `slice-mix-filament-${n}` })
    await s.until(async () => (await pressed(s, `slice-mix-filament-${n}`)) === 'true', `head ${n} did not rejoin`)
  }
  for (const n of [3, 4]) if ((await pressed(s, `slice-mix-filament-${n}`)) === 'true') {
    await s.click({ testid: `slice-mix-filament-${n}` })
    await s.until(async () => (await pressed(s, `slice-mix-filament-${n}`)) !== 'true', `head ${n} did not leave`)
  }
  if ((await shares()).length) await target(50)
  // Layers: the gradient (when offered) shows a bottom-to-top blend and goes off again; fine layers switches.
  if ((await s.count({ testid: 'slice-mix-gradient' })) > 0) {
    await s.click({ testid: 'slice-mix-gradient' })
    await s.waitFor({ testid: 'slice-mix-gradient-ends' })
    await s.waitFor({ testid: 'slice-mix-gradient-swatch' })
    await s.shot('mix-gradient')
    await s.click({ testid: 'slice-mix-gradient' })
    await s.waitFor({ testid: 'slice-mix-gradient-ends' }, { gone: true })
  }
  const fine0 = await checked(s, 'slice-mix-fine')
  await s.click({ testid: 'slice-mix-fine' })
  await s.until(async () => (await checked(s, 'slice-mix-fine')) !== fine0, 'Fine layers did not switch')
  await s.click({ testid: 'slice-mix-fine' })
  await s.until(async () => (await checked(s, 'slice-mix-fine')) === fine0, 'Fine layers did not switch back')
  // Where: chosen objects reads the model's objects; the whole model again.
  await s.click({ testid: 'slice-mix-chosen' })
  await s.until(async () => (await pressed(s, 'slice-mix-chosen')) === 'true', 'Chosen objects is not chosen')
  await s.until(async () => (await s.count({ testid: 'slice-mix-objects' })) > 0 || /object/i.test(await s.text({ testid: 'slice-mix' })), 'Chosen objects did not read the objects', 60000)
  await s.shot('mix-chosen-objects')
  await s.click({ testid: 'slice-mix-whole' })
  await s.until(async () => (await pressed(s, 'slice-mix-whole')) === 'true', 'The whole model is not chosen again')
  await s.waitFor({ testid: 'slice-mix-estimate' }, { timeout: 30000 })
  const mixed = await swatch()
  // Use it: back on the slice screen, the row says Mixing, with the predicted colour and what it adds.
  await s.click({ testid: 'slice-mix-done' })
  await s.waitFor({ testid: 'slice-setup' })
  await s.waitFor({ testid: 'slice-mix-row-estimate' }, { timeout: 30000 })
  const row = await s.text({ testid: 'slice-mix-row' })
  s.check(/Mixing/.test(row), `the slice screen's mixing row does not say Mixing: "${row}"`)
  s.check((await s.count({ css: `[data-testid="slice-mix-row"] [aria-label="${mixed}"]` })) === 1, `the row does not show the predicted colour ${mixed}: "${row}"`)
  await s.shot('mix-row-mixing')
  // Nothing went to the hub or a printer while mixing was set: it goes only with Slice.
  // Stop mixing, so the screen is left as it was.
  await s.click({ testid: 'slice-mix-row' })
  await s.waitFor({ testid: 'slice-mix-toggle' })
  await s.click({ testid: 'slice-mix-toggle' })
  await s.until(async () => /Mix colours/.test(await s.text({ testid: 'slice-mix-toggle' })), 'Stop mixing did not turn it off')
  await s.click({ testid: 'slice-mix-done' })
  await s.waitFor({ testid: 'slice-setup' })

  // ======================================================= a hub set back to OrcaSlicer 2.4.2 says why, never hides it
  const flag = join(s.workshopOut, 'hub', 'config', 'orca_use_2_4_2')
  writeFileSync(flag, '')
  try {
    const back = (await hub(s, '/v1/slicer/version')).json
    s.check(back?.can_mix === false, `the hub still reports can_mix with the 2.4.2 flag: ${JSON.stringify(back)}`)
    // Reopen Slice as he would: Close the 3D sheet, then Make > the dragon > Slicer settings again.
    await s.click({ css: '[role=dialog]:last-of-type [data-testid="viewer-close"]' })
    await s.waitFor({ testid: 'slice-setup' }, { gone: true })
    await openSlicer(s)
    await s.click({ testid: 'slice-printer-snapmaker-u1' })
    await s.waitFor({ testid: 'slice-mix-unavailable' }, { timeout: 30000 })
    s.check((await s.count({ testid: 'slice-mix-row' })) === 0, 'the mixing row is still offered on a 2.4.2 hub')
    const mixWhy = await s.text({ testid: 'slice-mix-unavailable-reason' })
    const fix = await s.text({ testid: 'slice-mix-unavailable-fix' })
    console.log(`  2.4.2: ${mixWhy} / ${fix}`)
    s.check(/set back to OrcaSlicer 2\.4\.2/.test(mixWhy), `the reason does not say the hub is set back to 2.4.2: "${mixWhy}"`)
    s.check(fix.length > 10, `no fix is offered: "${fix}"`)
    await s.shot('mix-unavailable-242')
    // Compare names the OTHER OrcaSlicer now: 2.5.1. Not clicked here.
    await s.until(async () => /Compare with OrcaSlicer 2\.5\.1/.test(await s.text({ testid: 'slice-compare-row' })), 'the compare row does not name OrcaSlicer 2.5.1 on a hub set back to 2.4.2', 30000)
    s.check(!(await disabled(s, 'slice-compare-row')), 'the compare row is off on a hub set back to 2.4.2')
  } finally {
    rmSync(flag, { force: true })
  }
  s.check(!existsSync(flag), 'the 2.4.2 flag was not removed')
  s.check((await hub(s, '/v1/slicer/version')).json?.can_mix === true, 'the hub does not report can_mix again after the flag is removed')
  s.covers('mac.slice.mix')
})
