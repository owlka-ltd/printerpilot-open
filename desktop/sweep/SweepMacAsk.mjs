// The AI tools on the Mac, against the made-up workshop (docs/ACTIONS.md, ## Mac: mac.ask.why, mac.ask.search,
// mac.design.ask, mac.make.ai-doors). Each row is claimed with covers(...) only after the assertions that prove it.
//
// WHY THIS FILE EXISTS. The redesign drew Describe it, Shapes and Sketch as greyed "Later" tiles and left AI search reachable only from
// the older Make home, so these rows were listed as unproved. They are doors on the Make tab again, and this script uses them the way he
// would.
//
// THE WORLD IT NEEDS (all in tools/workshop, none of it in the hub's code):
//   * the stand-in AI (`fake_llm.py`): answers Ask why, AI search (plan / judge / overview), design from words (a real build123d
//     script the hub's own CAD kernel builds and checks; "nothing" in the request gets no script, so the refusal shows) and
//     "several to choose from" (three real scripts). Every call is logged to llm_calls.jsonl, which is how this script
//     proves the answers came from the stand-in and not a real model;
//   * the stand-in Meshy (`fake_meshy.py`): a made-up key on the hub, a job that runs and succeeds with a 20 mm cube, and
//     "fail" in the description answered FAILED; every call logged to meshy_calls.jsonl;
//   * the hub made unreachable and brought back (`/__hub/down`, `/__hub/up`) for the failure and "lost touch" states.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { sweep } from './lib.mjs'
import { loopbackOnly } from './sweepNet.mjs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const lines = (s, f) => {
  const p = join(s.workshopOut, f)
  return existsSync(p) ? readFileSync(p, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : []
}
const llm = (s) => lines(s, 'llm_calls.jsonl')
const meshy = (s) => lines(s, 'meshy_calls.jsonl')
const value = (s, testid) => s.eval(`document.querySelector('[data-testid="${testid}"]')?.value ?? null`)

async function toFind(s) {
  // Through another place first: Make keeps its own screen (a door, the Library) while it stays open.
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ testid: 'make-search' })
  await s.settle()
}

/** Back from a door's screen to the Make tab (the older screens' own "‹ Make" button). */
async function backToMake(s) {
  await s.click({ text: '‹ Make' })
  await s.waitFor({ testid: 'make-search' })
}

await sweep(import.meta.url, async (s) => {
  await s.cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true })
  await loopbackOnly(s) // site pictures are on the internet; Chrome is held to this Mac
  await s.reload()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // =========================================================== mac.make.ai-doors: every door is live, none says Later
  await toFind(s)
  for (const d of ['shapes', 'sketch', 'describe']) {
    s.check((await s.eval(`document.querySelector('[data-testid="make-door-${d}"]')?.tagName`)) === 'BUTTON', `the ${d} door is not a button`)
  }
  s.check((await s.count({ text: 'Later' })) === 0, 'a door still says Later')
  await s.waitFor({ testid: 'make-door-meshy' }, { timeout: 20000 }) // the hub holds the stand-in Meshy key
  await s.shot('make-doors-live')
  // Shapes opens the shapes, Sketch only the ones you draw; Back returns to Make each time.
  await s.click({ testid: 'make-door-shapes' })
  await s.waitFor({ testid: 'shape-picker' }, { timeout: 30000 })
  await s.waitFor({ css: '[data-testid^="shape-tile-"]' }, { timeout: 30000 })
  const allShapes = await s.count({ css: '[data-testid^="shape-tile-"]' })
  await s.click({ testid: 'shapes-back' })
  await s.waitFor({ testid: 'make-search' })
  // Back on Make, the home is drawn again and "Your models" is read again; when it lands it pushes the doors down. Pressing
  // Sketch before then hit the place the door had just left, and the door was never pressed ("the press was not on it", then
  // "never saw shape-sketch-only": UX sweep 4, 5 and, the failure picture fully loaded and Sketch untouched). Wait for the
  // reads to finish, as `toFind` does, and for the models row that moves the doors.
  await s.settle()
  await s.waitFor({ css: '[data-testid^="make-mine-"]' }, { timeout: 30000 })
  await s.click({ testid: 'make-door-sketch' })
  await s.waitFor({ testid: 'shape-sketch-only' }, { timeout: 30000 })
  await s.waitFor({ css: '[data-testid^="shape-tile-"]' }, { timeout: 30000 })
  const drawn = await s.count({ css: '[data-testid^="shape-tile-"]' })
  const unpencilled = await s.eval(`[...document.querySelectorAll('[data-testid^="shape-tile-"]')].filter((t) => !t.querySelector('.shape-tile-pencil')).length`)
  s.check(drawn > 0 && drawn < allShapes, `Sketch showed ${drawn} of ${allShapes} shapes`)
  s.check(unpencilled === 0, `Sketch showed ${unpencilled} shapes that do not start from a drawing`)
  await s.shot('sketch-door')
  await s.click({ testid: 'shapes-back' })
  await s.waitFor({ testid: 'make-search' })
  s.covers('mac.make.ai-doors')

  // =========================================================== mac.ask.why (1): Ask why on a print answers from the hub's facts
  await s.click({ testid: 'nav-jobs' })
  await s.click({ testid: 'jobs-show-all' })
  await s.waitFor({ css: '[aria-label="Prints"] .job-row' }, { timeout: 30000 })
  const dragon = await s.eval(`[...document.querySelectorAll('[aria-label="Prints"] .job-row')].findIndex((r) => /Paused once/.test(r.innerText))`)
  s.check(dragon >= 0, 'the cancelled dragon is not in the history')
  await s.click({ css: '[aria-label="Prints"] .job-row', index: dragon })
  await s.waitFor({ testid: 'ask-why-card' }, { timeout: 30000 })
  let mark = llm(s).length
  await s.type({ testid: 'ask-why-field' }, 'Why did it stop?')
  await s.click({ testid: 'ask-why-submit' })
  await s.waitFor({ testid: 'ask-why-answer' }, { timeout: 60000 })
  s.check((await s.text({ testid: 'ask-why-answer' })).length > 10, 'Ask why showed an empty answer')
  s.check(llm(s).length > mark, 'Ask why was not answered by the stand-in AI')
  await s.shot('ask-why-answer')

  // =========================================================== mac.ask.why (2): Describe it, example, Make it, refusal, Undo
  await toFind(s)
  await s.click({ testid: 'make-door-describe' })
  await s.waitFor({ testid: 'describe-it' })
  await s.click({ text: 'A star keyring' })
  s.check((await value(s, 'describe-field')) === 'A star keyring', 'an example did not fill the box')
  mark = llm(s).length
  await s.click({ testid: 'describe-submit' })
  await s.waitFor({ testid: 'ask-made' }, { timeout: 180000 })
  s.check(llm(s).slice(mark).some((c) => c.schema.includes('script')), 'Describe it was not designed by the stand-in AI')
  await s.shot('describe-made')
  await s.click({ testid: 'ask-undo' })
  await s.waitFor({ testid: 'describe-discarded' }, { timeout: 30000 })
  await s.type({ testid: 'describe-field' }, 'nothing at all')
  await s.click({ testid: 'describe-submit' })
  await s.waitFor({ css: '[data-testid="describe-refused"], [data-testid="describe-failed"]' }, { timeout: 180000 })
  s.check((await s.count({ testid: 'describe-refused' })) === 1, `a design the AI could not write was not told as a refusal: ${await s.text({ css: '.ask-panel' })}`)
  await s.shot('describe-refused')
  s.covers('mac.ask.why')

  // =========================================================== mac.design.ask (1): several to choose from
  await s.type({ testid: 'describe-field' }, 'a desk tidy')
  await s.waitFor({ testid: 'describe-several' })
  await s.click({ testid: 'describe-several' })
  await s.waitFor({ testid: 'design-options' })
  s.check((await value(s, 'options-field')) === 'a desk tidy', 'the request did not come over to several to choose from')
  await s.click({ testid: 'options-ask' })
  await s.waitFor({ testid: 'options-offered' }, { timeout: 240000 })
  const offered = await s.count({ css: '[data-testid^="option-choose-"]' })
  s.check(offered >= 2, `only ${offered} options were offered`)
  await s.shot('options-offered')
  await s.click({ css: '[data-testid^="option-choose-"]' })
  await s.waitFor({ testid: 'options-chosen' }, { timeout: 60000 })
  // Choosing one opens it, built, in the design workbench, saved in his designs.
  await s.waitFor({ testid: 'cad-workbench' }, { timeout: 60000 })
  s.check(/Started from option/.test(await s.text({ testid: 'options-chosen' })), 'the chosen option is not named')
  await s.shot('option-chosen')
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })

  // =========================================================== mac.design.ask (2): make it from words with Meshy
  await toFind(s)
  await s.click({ testid: 'make-door-meshy' })
  await s.waitFor({ testid: 'meshy-form' }, { timeout: 20000 })
  await s.click({ css: '[data-testid="meshy-form"] .ask-examples button' })
  s.check(((await value(s, 'meshy-prompt')) ?? '').length > 0, 'a Meshy example did not fill the box')
  s.check((await s.count({ testid: 'meshy-printer' })) === 1, 'the Meshy form has no printer to check against')
  await s.type({ testid: 'meshy-prompt' }, 'a small cube for the desk')
  let m0 = meshy(s).length
  await s.click({ testid: 'meshy-submit' })
  await s.waitFor({ testid: 'meshy-running' }, { timeout: 20000 })
  await s.waitFor({ testid: 'meshy-done' }, { timeout: 90000 })
  s.check(meshy(s).slice(m0).some((c) => c.kind === 'download'), 'the model did not come from the stand-in Meshy')
  await s.shot('meshy-done')
  await s.click({ testid: 'meshy-view' })
  await s.waitFor({ label: '3D view' }, { timeout: 30000 })
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ label: '3D view' }, { gone: true })
  await s.click({ testid: 'meshy-open-library' })
  await s.waitForText('a small cube for the desk', { timeout: 30000 })
  // Failed, and Again.
  await toFind(s)
  await s.click({ testid: 'make-door-meshy' })
  await s.waitFor({ testid: 'meshy-form' }, { timeout: 20000 })
  await s.type({ testid: 'meshy-prompt' }, 'please fail this one')
  await s.click({ testid: 'meshy-submit' })
  await s.waitFor({ testid: 'meshy-failed' }, { timeout: 90000 })
  await s.shot('meshy-failed')
  await s.click({ testid: 'meshy-again' })
  await s.waitFor({ testid: 'meshy-form' })
  // Lost touch: the hub stops answering while a job runs.
  await s.type({ testid: 'meshy-prompt' }, 'a cube while the hub is away')
  await s.click({ testid: 'meshy-submit' })
  await s.waitFor({ testid: 'meshy-running' }, { timeout: 20000 })
  await s.workshopControl('/__hub/down')
  try {
    await s.waitFor({ testid: 'meshy-lost' }, { timeout: 90000 })
    await s.shot('meshy-lost')
  } finally {
    await s.workshopControl('/__hub/up')
  }
  await backToMake(s).catch(() => toFind(s))
  s.covers('mac.design.ask')

  // =========================================================== mac.ask.search: Search with AI from the Make tab
  await toFind(s)
  await s.type({ testid: 'make-search' }, 'dragon')
  await s.click({ testid: 'make-ai-search' })
  await s.waitFor({ testid: 'ai-search' })
  s.check((await value(s, 'search-field')) === 'dragon', 'Search with AI did not carry the typed words')
  mark = llm(s).length
  await s.click({ testid: 'search-go' })
  await s.waitFor({ css: '[data-testid="search-spread"], [data-testid="search-keyword"]' }, { timeout: 120000 })
  s.check((await s.count({ testid: 'search-spread' })) === 1, 'AI search fell back to keywords with the stand-in AI on')
  s.check(llm(s).length > mark, 'AI search was not curated by the stand-in AI')
  s.check((await s.count({ testid: 'search-result' })) > 0, 'AI search found nothing')
  s.check((await s.count({ testid: 'search-addto' })) > 0, 'a find has no Add to')
  await s.shot('ai-search-finds')
  await s.click({ testid: 'search-more' })
  await s.waitFor({ css: '[data-testid="search-close"], [data-testid="search-close-problem"]' }, { timeout: 120000 })
  if (await s.count({ testid: 'search-close' })) {
    await s.click({ text: 'Back to the first list' })
    await s.waitFor({ testid: 'search-spread' })
  }
  await s.click({ text: 'Search again', within: '[data-testid="ai-search"]' })
  await s.waitFor({ testid: 'search-field' })
  // Cancel stops a search: the hub is held (stopped) so the search is still working when Cancel is pressed.
  const hubPid = Number(readFileSync(join(s.workshopOut, 'hub.pid'), 'utf8').trim())
  await s.type({ testid: 'search-field' }, 'a newt')
  process.kill(hubPid, 'SIGSTOP')
  try {
    await s.click({ testid: 'search-go' })
    await s.waitFor({ testid: 'search-working' })
    await s.click({ text: 'Cancel', within: '[data-testid="search-working"]' })
    await s.waitFor({ testid: 'search-field' })
    s.check((await s.count({ testid: 'search-working' })) === 0, 'Cancel did not stop the search')
  } finally {
    process.kill(hubPid, 'SIGCONT')
  }
  // A failure is told in words.
  await s.workshopControl('/__hub/down')
  try {
    await s.click({ testid: 'search-go' })
    await s.waitFor({ testid: 'search-failed' }, { timeout: 60000 })
    s.check((await s.text({ testid: 'search-failed' })).length > 10, 'the failure says nothing')
    await s.shot('ai-search-failed')
  } finally {
    await s.workshopControl('/__hub/up')
  }
  s.covers('mac.ask.search')
})
