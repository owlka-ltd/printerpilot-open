// Designing on the Mac: the Models library and its CAD tools, the design workbench, Shapes and the sketch pad, against the
// made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by SweepMacDesign). The CAD engine is the hub's real one.
//
// HOW THESE SCREENS ARE REACHED. Shapes, Sketch and Describe it are doors on the Make tab again (proved by SweepMacAsk); this script still reaches the older Make screens the long way, as it always
// has: the older Make screens (designs, shapes, logo, folder) open from a SAVED DESIGN in the Library. So the script first puts one saved design on the hub (sweepHub.seedDesign, the same request the
// workbench's Save sends) and then goes the way he would: Make > All your models > the design > its workbench > Designs > Make > Build something new.
import { sweep } from './lib.mjs'
import { loopbackOnly } from './sweepNet.mjs'
import { body, choose, drag, hub, seedDesign, sleep, slicerRuns, wheel } from './sweepHub.mjs'

const library = async (s) => (await hub(s, '/v1/library')).json.items
const designs = async (s) => (await hub(s, '/v1/cad/designs')).json
const stepCount = (s) => s.count({ css: '[data-testid^="cad-step-"][data-testid$=""]:not([data-testid^="cad-step-count"]):not([data-testid^="cad-step-form"]):not([data-testid^="cad-step-what"]):not([data-testid^="cad-step-done"])' })
const steps = (s) => s.eval(`[...document.querySelectorAll('[data-testid^="cad-up-"]')].map((e) => e.dataset.testid.slice(7))`)

/** A number on a shape or step form: its value chip opens a box; Enter keeps the typed number. */
async function setNumber(s, name, value, within = '') {
  await s.click({ css: `${within} [data-testid="value-${name}"]`.trim() })
  await s.waitFor({ css: `${within} [data-testid="field-${name}"]`.trim() })
  await s.type({ css: `${within} [data-testid="field-${name}"]`.trim() }, String(value))
  await s.key('Enter')
  await s.waitFor({ css: `${within} [data-testid="value-${name}"]`.trim() })
}

async function toLibrary(s) {
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ testid: 'make-home' })
  await s.settle()
  await s.click({ testid: 'make-all-models' })
  await s.waitFor({ testid: 'model-list' })
}

await sweep(import.meta.url, async (s) => {
  await loopbackOnly(s)
  const design = await seedDesign(s)
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ------------------------------------------------------------------ mac.models.library
  await toLibrary(s)
  await s.waitFor({ testid: 'models-designs' })
  s.check((await s.text({ testid: 'models-designs' })).includes('Desk tray'), 'the saved design is not in the Library')
  // The lists strip filters what is shown: a list tab opens that list.
  const tabs = await s.eval(`[...document.querySelectorAll('[data-testid^="list-tab-"]')].map((e) => [e.dataset.testid, e.innerText])`)
  const fair = tabs.find(([, t]) => /Christmas fair/.test(t))
  s.check(fair, 'the Christmas fair list is not in the lists strip')
  await s.click({ testid: fair[0] })
  await s.until(async () => !(await s.count({ testid: 'list-empty' })), 'the Christmas fair list shows as empty')
  await s.shot('models-library-list')
  // Choose a model: the hub looks inside it.
  await s.click({ text: 'Corkscrew tree', within: '[data-testid="model-list"]' })
  await s.waitFor({ testid: 'model-inspection' }, { timeout: 60000 })
  await s.waitFor({ testid: 'model-tile-watertight' })
  // Add to a list: offered, chosen, kept on the hub.
  const tree = (await library(s)).find((m) => m.name === 'Corkscrew tree')
  const listsBefore = (await hub(s, '/v1/lists')).json
  const toPrint = listsBefore.lists.find((l) => /To print/.test(l.name))
  await s.click({ testid: `model-addto-${tree.id}-list` })
  await s.waitFor({ text: 'To print' , within: `[data-testid="model-addto-${tree.id}"]` })
  await s.click({ text: 'To print', within: `[data-testid="model-addto-${tree.id}"]` })
  await s.until(async () => {
    const l = (await hub(s, '/v1/lists')).json.lists.find((x) => x.id === toPrint.id)
    return l.items.some((i) => i.library_id === tree.id)
  }, 'Add to list did not put the tree on the To print list')
  // 3D opens the viewer; Measure toggles; loose pieces are checked.
  await s.click({ testid: 'model-open-viewer' })
  await s.waitFor({ css: '[data-testid="viewer-canvas"], canvas' })
  await s.shot('models-viewer')
  await s.key('Escape')
  await s.waitFor({ testid: 'model-inspection' })
  await s.click({ testid: 'model-measure-open' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="model-measure-open"]').getAttribute('aria-pressed')`)) !== 'false' || (await s.count({ css: '[data-testid^="measure"]' })) > 0, 'Measure did not turn on')
  await s.click({ testid: 'model-measure-open' })
  await s.click({ testid: 'fuse-check-button' })
  await s.waitFor({ testid: 'fuse-found' }, { timeout: 60000 })
  await s.shot('models-fuse-checked')
  s.covers('mac.models.library')

  // ------------------------------------------------------------------ mac.models.edit: changes, Make it; mesh
  await s.waitFor({ testid: 'model-step-1' })
  await s.click('Add a change')
  await s.waitFor({ testid: 'model-step-2' })
  await s.click({ label: 'Remove change 2' })
  await s.waitFor({ testid: 'model-step-2' }, { gone: true })
  const ops = await s.eval(`[...document.querySelector('[data-testid="model-step-1-op"]').options].map((o) => o.value)`)
  await choose(s, { testid: 'model-step-1-op' }, ops[0])
  await s.type({ testid: 'model-step-1-amount' }, '150')
  await s.type({ label: 'Name for the new model' }, 'Tall tree')
  const before = (await library(s)).length
  await s.click({ testid: 'model-edit-button' })
  await s.waitFor({ testid: 'model-edit-done' }, { timeout: 150000 })
  s.check((await library(s)).length === before + 1, 'Make the change did not save a new model in the Library')
  s.check((await library(s)).some((m) => m.name === 'Corkscrew tree'), 'the original model was changed or removed')
  await s.shot('models-edit-done')
  await s.click({ testid: 'mesh-toggle' })
  await s.waitFor({ testid: 'mesh-form' })
  await s.waitFor({ testid: 'mesh-make' })
  // A cylinder cut through the tree: its width is his to say (the form refuses until it is given).
  await s.type({ testid: 'mesh-diameter' }, '8')
  await s.type({ testid: 'mesh-height' }, '200')
  s.check((await s.eval(`document.querySelector('[data-testid="mesh-name"]').getBoundingClientRect().height`)) < 80, 'the mesh name box is drawn far too tall')
  await s.until(() => s.eval(`!document.querySelector('[data-testid="mesh-make"]').disabled`), 'Make it never became available on the mesh form', 30000)
  const before2 = (await library(s)).length
  await s.click({ testid: 'mesh-make' })
  await s.until(async () => (await s.count({ testid: 'mesh-done' })) || (await s.count({ testid: 'mesh-error' })), 'the mesh Make it never answered', 150000)
  if (await s.count({ testid: 'mesh-error' })) {
    // The hub cannot cut meshes when no design kernel (manifold3d, trimesh: hub/requirements-cad.txt) is reachable. The
    // workshop passes the developer kernel (tools/madeup_workshop.py `_cad_python`), so this branch now runs only on a Mac
    // without one, or with PP_WORKSHOP_CAD_PYTHON="". The app must say so in words and add nothing; the row's "Make it ends
    // with a picture" is then NOT proved, so the row is not claimed.
    const said = await s.eval(`document.querySelector('[data-testid="mesh-error"]').innerText`)
    s.check(/not installed|not set up/i.test(said) && !/Error|Traceback|ModuleNotFound/.test(said), `the mesh refusal is not in plain words: "${said}"`)
    s.check((await library(s)).length === before2, 'a refused mesh still added a model')
    await s.shot('models-mesh-unavailable')
    console.log('  NOT CLAIMED mac.models.edit: the workshop hub has no design kernel (manifold3d/trimesh), so Make it cannot end with a picture')
  } else {
    await s.until(async () => (await library(s)).length === before2 + 1, 'the mesh Make it did not add a model')
    await s.until(() => s.eval(`!!document.querySelector('[data-testid="mesh-done"] img')`), 'the mesh result has no picture', 90000)
    await s.shot('models-mesh-done')
    s.covers('mac.models.edit')
  }

  // ------------------------------------------------------------------ mac.workbench.designs
  await s.click({ testid: `model-design-${design}` })
  await s.waitFor({ testid: 'cad-workbench' }, { timeout: 30000 })
  s.check((await s.eval(`document.querySelector('[data-testid="cad-name"]').value ?? ''`)) === 'Desk tray' || (await s.text({ testid: 'cad-title' })).includes('Desk tray'), 'the workbench is not on the Desk tray')
  await s.click({ testid: 'cad-leave' })
  await s.waitFor({ testid: 'cad-designs' })
  await s.waitFor({ testid: `cad-design-${design}` })
  await s.shot('workbench-designs')
  await s.click({ testid: 'cad-new' })
  await s.waitFor({ testid: 'cad-workbench' })
  await s.waitFor({ testid: 'cad-no-steps' })
  await s.click({ testid: 'cad-leave' })
  if (await s.count({ testid: 'cad-leave-confirm' })) await s.click({ testid: 'cad-throw-away' })
  await s.waitFor({ testid: 'cad-designs' })
  await s.click({ testid: `cad-design-${design}` })
  await s.waitFor({ testid: 'cad-workbench' })
  await s.waitFor({ testid: 'cad-step-base' })
  s.covers('mac.workbench.designs')

  // ------------------------------------------------------------------ mac.workbench.steps
  await s.click({ css: '[data-testid="cad-step-base"] .cad-step-main' })
  await s.waitFor({ testid: 'cad-step-form' })
  await s.shot('workbench-step-open')
  const n0 = (await steps(s)).length
  await s.click({ testid: 'cad-dup-base' })
  await s.until(async () => (await steps(s)).length === n0 + 1, 'Duplicate did not add a step')
  const [first, second] = await steps(s)
  await s.click({ testid: `cad-down-${first}` })
  await s.until(async () => (await steps(s))[1] === first, 'Down did not move the step')
  await s.click({ testid: `cad-up-${first}` })
  await s.until(async () => (await steps(s))[0] === first, 'Up did not move the step back')
  await s.click({ testid: `cad-del-${second}` })
  await s.until(async () => (await steps(s)).length === n0, 'Delete did not remove the step')
  await s.click({ testid: 'cad-add-step' })
  await s.waitFor({ testid: 'cad-add-list' })
  // A ready-made shape step asks which shape, from the same picker as Shapes.
  await s.click({ css: '[data-testid="cad-add-list"] button[data-testid="cad-add-shape"]' })
  await s.waitFor({ css: 'div[data-testid="cad-add-shape"] [data-testid="shape-tile-cylinder"]' })
  await s.click({ css: 'div[data-testid="cad-add-shape"] [data-testid="shape-tile-cylinder"]' })
  await s.until(async () => (await steps(s)).length === n0 + 1, 'Add a step did not add one')
  // A field of the open step: edited, and the step's facts follow.
  const added = (await steps(s)).at(-1)
  if (!(await s.count({ testid: 'cad-step-form' }))) await s.click({ css: `[data-testid="cad-step-${added}"] .cad-step-main` })
  await s.waitFor({ testid: 'cad-step-form' })
  const field = await s.eval(`document.querySelector('[data-testid="cad-step-form"] [data-testid^="value-"]')?.dataset.testid`)
  s.check(field, 'the open step has no number to edit')
  const facts0 = await s.text({ testid: `cad-step-${added}` })
  await setNumber(s, field.slice('value-'.length), 17, '[data-testid="cad-step-form"]')
  await s.until(async () => (await s.text({ testid: `cad-step-${added}` })) !== facts0, `editing ${field} did not change the step`)
  // Change shape: offers the picker and swaps the step's shape.
  await s.click({ testid: 'cad-change-shape' })
  await s.waitFor({ testid: 'cad-change-shape-picker' })
  await s.click({ css: '[data-testid="cad-change-shape-picker"] [data-testid="shape-tile-cone"]' })
  await s.until(async () => /cone/i.test(await s.text({ testid: `cad-step-${added}` })), 'Change shape did not make the step a cone')
  await s.click({ testid: 'cad-step-done' })
  await s.waitFor({ testid: 'cad-step-form' }, { gone: true })
  await s.shot('workbench-steps')
  s.covers('mac.workbench.steps')

  // ------------------------------------------------------------------ mac.workbench.variables: add, link, unlink, remove
  await s.type({ testid: 'cad-var-new-name' }, 'w')
  await s.type({ testid: 'cad-var-new-text' }, '90')
  await s.click({ testid: 'cad-var-add-button' })
  await s.waitFor({ testid: 'cad-var-w' })
  await s.click({ css: '[data-testid="cad-step-base"] .cad-step-main' })
  await s.waitFor({ testid: 'cad-step-form' })
  const chip = await s.eval(`document.querySelector('[data-testid="cad-step-form"] [data-testid^="link-chip-"]')?.dataset.testid`)
  s.check(chip, 'no number of the tray offers to follow a variable')
  const key = chip.slice('link-chip-'.length)
  await s.click({ testid: chip })
  await s.waitFor({ testid: `link-editor-${key}` })
  await choose(s, { testid: `link-pick-${key}` }, 'w')
  await s.until(async () => /= ?w/.test(await s.text({ testid: chip })), 'linking the number to w did not show "= w"')
  await s.until(async () => /used by|uses|1 /i.test(await s.text({ testid: 'cad-var-w' })), 'the variable does not say it is used')
  await s.type({ testid: 'cad-var-text-w' }, '100')
  await s.key('Tab')
  await s.until(async () => /100/.test(await s.text({ testid: 'cad-step-base' })), 'changing w did not change the linked size')
  await s.shot('workbench-variable-linked')
  if (!(await s.count({ testid: `link-unlink-${key}` }))) await s.click({ testid: chip })
  await s.click({ testid: `link-unlink-${key}` })
  await s.until(async () => !/=/.test(await s.text({ testid: chip })), 'Unlink left the number following w')
  await s.click({ testid: 'cad-var-remove-w' })
  await s.waitFor({ testid: 'cad-var-w' }, { gone: true })
  s.covers('mac.workbench.variables')

  // ------------------------------------------------------------------ mac.workbench.save: name, preview, Save, file, time, Slice, revert, leave
  await s.waitFor({ testid: 'shape-preview' })
  await s.type({ testid: 'cad-name' }, 'Desk tray tall')
  await s.key('Tab')
  const revs0 = (await designs(s)).find((d) => d.id === design).revisions
  await s.until(() => s.eval(`!document.querySelector('[data-testid="cad-save"]').disabled`), 'Save never became available after a change', 30000)
  await s.click({ testid: 'cad-save' })
  await s.until(async () => (await designs(s)).find((d) => d.id === design).revisions === revs0 + 1, 'Save did not keep a new version on the hub', 120000)
  await s.waitFor({ testid: 'cad-saved-card' })
  await s.shot('workbench-saved')
  await s.click({ testid: 'cad-save-stl' })
  await s.waitFor({ testid: 'cad-file-saved' }, { timeout: 60000 })
  const runs = slicerRuns(s).length
  await s.sliceTurn(async () => {
    await s.click({ testid: 'cad-print-time' })
    await s.until(async () => (await s.count({ testid: 'cad-print-time-result' })) + (await s.count({ testid: 'cad-print-time-problem' })) > 0, 'Print time never answered', 300000)
  })
  const timeSaid = await s.eval(`(document.querySelector('[data-testid="cad-print-time-result"]') ?? document.querySelector('[data-testid="cad-print-time-problem"]')).innerText`)
  // A design saved in the workbench or built from Shapes carries no printer, and the workbench offers no way to choose one,
  // so the hub refuses Print time ("Say which printer to measure for. Pass printer."). Which printer to time against is a
  // product decision, so mac.workbench.save is NOT claimed while that is the answer; the rest of the row is still checked.
  const printTimeWorks = /\d+\s*(h|min|m\b)/.test(timeSaid)
  if (!printTimeWorks) console.log(`  NOT CLAIMED mac.workbench.save: Print time answered "${timeSaid.replace(/\n/g, ' ')}"`)
  console.log(`  print time: ${timeSaid.replace(/\n/g, ' ')} (slicer runs ${slicerRuns(s).length - runs})`)
  await s.click({ testid: 'cad-slice' })
  await s.until(async () => (await s.count({ css: '[data-testid="slice-setup"], [data-testid="cad-action-problem"]' })) > 0, 'Slice it opened nothing', 60000)
  s.check(!(await s.count({ testid: 'cad-action-problem' })), `Slice it refused: ${await s.eval(`document.querySelector('[data-testid="cad-action-problem"]')?.innerText`)}`)
  await s.shot('workbench-slice-it')
  // Revert asks first; Go back to the first version makes it the newest again.
  await s.waitFor({ testid: 'cad-versions' })
  const firstVersion = await s.eval(`[...document.querySelectorAll('[data-testid^="cad-revert-"]')].map((e) => e.dataset.testid).find((x) => !x.startsWith('cad-revert-sure') && x !== 'cad-revert-warning')`)
  s.check(firstVersion, 'no earlier version offers Go back')
  // Going back asks first when it would throw away a change not saved yet (and only then: cad/tests.rs).
  await s.type({ testid: 'cad-name' }, 'Thrown away')
  await s.key('Tab')
  await s.until(() => s.eval(`!document.querySelector('[data-testid="cad-save"]').disabled`), 'the rename did not count as a change')
  // The slice setup that "Slice it" just opened sits ABOVE Versions and keeps filling in (presets, colour mixing, the compare row),
  // pushing Versions down. A press measured before that ends lands where the button was: run 49377760204 logged "the press was
  // not on it" for the confirm, so nothing was reverted. Wait for each button to stop moving, then press it.
  await s.waitStill({ testid: firstVersion })
  await s.clickStill({ testid: firstVersion })
  await s.waitFor({ testid: 'cad-revert-warning' })
  await s.waitStill({ css: '[data-testid^="cad-revert-sure-"]' })
  await s.clickStill({ css: '[data-testid^="cad-revert-sure-"]' })
  await s.until(async () => (await designs(s)).find((d) => d.id === design).revisions === revs0 + 2, 'Go back did not keep a reverted version', 120000)
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="cad-name"]').value`)) !== 'Thrown away', 'the change was kept after going back')
  // Leaving with a change not saved asks first.
  await s.type({ testid: 'cad-name' }, 'Not kept')
  await s.key('Tab')
  await s.until(() => s.eval(`!document.querySelector('[data-testid="cad-save"]').disabled`), 'the rename did not count as a change', 30000)
  await s.click({ testid: 'cad-leave' })
  await s.waitFor({ testid: 'cad-leave-confirm' })
  await s.shot('workbench-leave-asks')
  await s.click({ testid: 'cad-throw-away' })
  await s.waitFor({ testid: 'cad-designs' })
  s.check(!(await body(s)).includes('Not kept'), 'the unsaved name was kept')
  if (printTimeWorks) s.covers('mac.workbench.save')

  // ------------------------------------------------------------------ mac.shapes.browse: Make > Build something new > basic shape
  await s.click({ testid: 'cad-back-make' })
  await s.waitFor({ testid: 'make-door-new' })
  await s.click({ testid: 'make-door-new' })
  await s.click({ testid: 'make-option-cad' })
  await s.waitFor({ testid: 'shape-picker' })
  // Count the shapes only once the list has arrived: counted as the picker opened, before its read had answered, "all" was
  // 2 or fewer and the 2 gears could never be fewer (UX sweep on main afb91982: the failure picture shows the search
  // working, "All 90" and 2 shapes). SweepMacAsk waits the same way.
  await s.waitFor({ css: '[data-testid^="shape-tile-"]' }, { timeout: 30000 })
  await s.settle()
  const allTiles = await s.count({ css: '[data-testid^="shape-tile-"]' })
  s.check(allTiles > 2, `the shapes list showed only ${allTiles} shapes before searching`)
  await s.type({ testid: 'shape-search' }, 'gear')
  await s.until(async () => (await s.count({ css: '[data-testid^="shape-tile-"]' })) < allTiles, 'searching shapes did not narrow them')
  await s.waitFor({ testid: 'shape-tile-spur_gear' })
  await s.type({ testid: 'shape-search' }, 'zzzz')
  await s.waitFor({ testid: 'shapes-no-match' })
  await s.click({ testid: 'shape-search-clear' })
  await s.until(async () => (await s.count({ css: '[data-testid^="shape-tile-"]' })) === allTiles, 'clearing the search did not bring every shape back')
  await s.click({ testid: 'shape-category-containers' })
  await s.until(async () => !(await s.count({ testid: 'shape-tile-sphere' })) && (await s.count({ testid: 'shape-tile-tray' })), 'the Containers chip did not filter the shapes')
  await s.click({ testid: 'shape-category-all' })
  await s.shot('shapes-list')
  await s.click({ testid: 'shape-tile-box' })
  await s.waitFor({ testid: 'shape-editor' })
  await s.waitFor({ testid: 'shape-preview' })
  const slider = await s.eval(`document.querySelector('[data-testid^="slider-"]')?.dataset.testid`)
  const pname = slider.slice('slider-'.length)
  const v0 = await s.text({ testid: `value-${pname}` }).catch(() => '')
  await s.click({ testid: slider })
  for (let i = 0; i < 5; i++) await s.key('ArrowRight')
  await s.until(async () => (await s.text({ testid: `value-${pname}` }).catch(() => '')) !== v0, `the ${pname} slider did not change its value`)
  await setNumber(s, pname, 42)
  await s.until(async () => /42/.test(await s.text({ testid: `param-${pname}` })), `typing 42 into ${pname} did not take`)
  await s.click({ testid: `reset-${pname}` })
  await s.until(async () => !/\b42\b/.test(await s.text({ testid: `param-${pname}` })), `Reset did not put ${pname} back`)
  await setNumber(s, pname, 42)
  await s.until(async () => /42/.test(await s.text({ testid: `param-${pname}` })), `typing 42 into ${pname} again did not take`)
  await s.settle()
  await s.click({ testid: 'shape-reset-all' })
  await s.until(async () => !/\b42\b/.test(await s.text({ testid: `param-${pname}` })), 'Reset all did not put the shape back')
  await s.type({ testid: 'design-name' }, 'Sweep box')
  await s.shot('shapes-editor')
  s.covers('mac.shapes.browse')

  // ------------------------------------------------------------------ mac.shapes.build: preview tools, Build it, after
  await s.click({ testid: 'shape-views' })
  await s.waitFor({ testid: 'shape-views-menu' })
  await s.click({ css: '[data-testid^="shape-view-"]:not([data-testid="shape-view-reset"]):not([data-testid="shape-views-menu"])' })
  await s.click({ testid: 'shape-view-reset' })
  await s.click({ testid: 'shape-wireframe' })
  s.check((await s.eval(`document.querySelector('[data-testid="shape-wireframe"]').getAttribute('aria-pressed')`)) === 'true', 'Wireframe did not turn on')
  await s.click({ testid: 'shape-size-box' })
  const canvas = await s.center({ css: '[data-testid="shape-preview"] canvas' })
  await drag(s, canvas, { x: canvas.x + 120, y: canvas.y + 40 })
  await wheel(s, canvas, -300)
  const before3 = (await designs(s)).length
  await s.click({ testid: 'build-it' })
  await s.waitFor({ testid: 'shape-built' }, { timeout: 120000 })
  await s.until(async () => (await designs(s)).length === before3 + 1, 'Build it did not make a design on the hub')
  await s.waitFor({ testid: 'design-summary' })
  await s.shot('shapes-built')
  await s.click({ testid: 'built-another' })
  await s.waitFor({ testid: 'shape-picker' })
  s.covers('mac.shapes.build')

  // ------------------------------------------------------------------ mac.sketch.canvas: the sketch pad (Draw an outline)
  await s.click({ testid: 'shape-tile-draw_outline' })
  await s.waitFor({ testid: 'shape-editor' })
  await s.click({ testid: 'edit-drawing' })
  await s.waitFor({ testid: 'sketch-pad' })
  const pts0 = await s.count({ css: '[data-testid^="sketch-point-"]' })
  const pad = await s.eval(`(() => { const r = document.querySelector('[data-testid="sketch-canvas"]').getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height } })()`)
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: pad.x + pad.w * 0.5, y: pad.y + pad.h * 0.2 })
  for (const type of ['mousePressed', 'mouseReleased'])
    await s.cdp.send('Input.dispatchMouseEvent', { type, x: pad.x + pad.w * 0.5, y: pad.y + pad.h * 0.2, button: 'left', clickCount: 1 })
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-point-"]' })) === pts0 + 1, 'clicking the pad did not add a point')
  const p1 = await s.center({ testid: 'sketch-point-1' })
  await drag(s, p1, { x: p1.x + 30, y: p1.y + 20 })
  // Toolbar: Undo and Redo step the last change; Snap toggles; zooming enables Fit, which zooms back.
  const ptsNow = () => s.count({ css: '[data-testid^="sketch-point-"]' })
  // The pad's toolbar, in its order: Undo, Redo, Delete point, Snap, Start again, Clear all, Fit.
  const TOOLS = { '↶': 0, '↷': 1, '−': 2, snap: 3, '⟲': 4, '✕': 5, '⤢': 6 }
  const tool = (glyph) => ({ css: '[data-testid="sketch-pad"] .sketch-tool', index: TOOLS[glyph] })
  const n1 = await ptsNow()
  await s.click(tool('↶'))
  await s.click(tool('↷'))
  const snap0 = await s.eval(`[...document.querySelectorAll('[data-testid="sketch-pad"] .sketch-tool')].map((b) => b.innerText).join('')`)
  await s.click({ css: '[data-testid="sketch-pad"] .sketch-tool', index: 3 })
  await s.until(async () => (await s.eval(`[...document.querySelectorAll('[data-testid="sketch-pad"] .sketch-tool')].map((b) => b.innerText).join('')`)) !== snap0, 'Snap did not toggle')
  await wheel(s, { x: pad.x + pad.w / 2, y: pad.y + pad.h / 2 }, -400)
  await s.until(() => s.eval(`!document.querySelectorAll('[data-testid="sketch-pad"] .sketch-tool')[6].disabled`), 'zooming did not offer Fit')
  await s.click(tool('⤢'))
  // Numbers: a typed coordinate moves the point; a point is deleted; the next point is added.
  await s.click({ testid: 'sketch-mode-numbers' })
  await s.waitFor({ testid: 'sketch-numbers' })
  await s.type({ testid: 'sketch-across-1' }, '5')
  await s.key('Enter')
  await s.until(() => s.eval(`document.querySelector('[data-testid="sketch-across-1"]').value === '5'`), 'typing 5 for point 1 did not stay')
  const rows0 = await s.count({ css: '[data-testid^="sketch-delete-"]' })
  await s.click({ testid: `sketch-delete-${rows0}` })
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-delete-"]' })) === rows0 - 1, 'Delete point did not delete it')
  await s.click({ testid: 'sketch-add-next' })
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-delete-"]' })) === rows0, 'Add the next point did not add one')
  await s.shot('sketch-pad-numbers')
  // Undo puts the last change back.
  await s.click(tool('↶'))
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-delete-"]' })) === rows0 - 1, 'Undo did not take the added point away')
  await s.click(tool('↷'))
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-delete-"]' })) === rows0, 'Redo did not put it back')
  // Clear all empties it; Start again goes back to how it opened.
  await s.click(tool('✕'))
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-delete-"]' })) === 0, 'Clear all left points')
  await s.click(tool('⟲'))
  await s.until(async () => (await s.count({ css: '[data-testid^="sketch-delete-"]' })) === pts0, 'Start again did not bring the opening drawing back')
  await s.type({ testid: 'sketch-across-1' }, '6')
  await s.key('Enter')
  await s.click({ testid: 'sketch-done' })
  await s.waitFor({ testid: 'sketch-pad' }, { gone: true })
  await s.waitFor({ testid: 'drawing-summary' })
  await s.click({ testid: 'edit-drawing' })
  await s.waitFor({ testid: 'sketch-pad' })
  await s.click({ testid: 'sketch-cancel' })
  await s.waitFor({ testid: 'sketch-pad' }, { gone: true })
  s.covers('mac.sketch.canvas')
})
