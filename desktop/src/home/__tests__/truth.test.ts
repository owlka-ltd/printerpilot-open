// The rules behind "show the truth" on the Mac (robustness, workstream E). Each test names the change that turns it red.
import { describe, expect, it } from 'vitest'
import type { HubCard } from '../homeApi'
import { captionOf, finishFigures, isStrip, nextPauseLine, progressFigure, reasonNotRepeated, shapeButtons, skipView } from '../truth'
import { actionable } from '../cardIntents'

const b = (action: string, style = 'normal', label = action) => ({ action, label, style, confirm: null, args: null }) as any
const card = (buttons: any[], extra: Partial<HubCard> = {}): HubCard =>
  ({ id: 'c1', printerId: 'p', printerName: 'P', kind: 'k', severity: 'paused', title: 't', body: null, at: null, alertId: null, short: '', buttons, ...extra }) as HubCard

describe('a problem is a strip beside the print', () => {
  it('while printing or paused every card is a strip, even one that says replace (or says nothing)', () => {
    expect(isStrip(card([], { placement: 'replace' }), { running: true })).toBe(true)
    expect(isStrip(card([]), { running: true })).toBe(true) // an older hub sends no placement
  })
  it('an idle printer keeps its card in place, unless the hub says beside', () => {
    expect(isStrip(card([]), { running: false })).toBe(false)
    expect(isStrip(card([], { placement: 'beside' }), { running: false })).toBe(true)
  })
})

describe('buttons that work on this printer', () => {
  const caps = (c: string[], extra: any = {}) => ({ capabilities: c, state_key: 'printing', paused_cold: false, ...extra })
  it('drops a button the printer cannot do, keeps the rest in the hub order', () => {
    const out = shapeButtons(card([b('pause'), b('stop'), b('skip_object'), b('open_camera')]), caps(['pause', 'status']))
    expect(out.map((x) => x.action)).toEqual(['pause', 'open_camera'])
  })
  it('filters nothing when the printer reports no capabilities (not loaded yet / an older hub)', () => {
    expect(shapeButtons(card([b('pause'), b('stop')]), caps([])).map((x) => x.action)).toEqual(['pause', 'stop'])
    expect(shapeButtons(card([b('pause'), b('stop')]), null).map((x) => x.action)).toEqual(['pause', 'stop'])
  })
  it('a paused-cold print puts Check before resuming first and steps Resume back', () => {
    const out = shapeButtons(card([b('resume', 'primary'), b('stop', 'danger')]), caps(['resume', 'stop'], { state_key: 'paused', paused_cold: true }))
    expect(out.map((x) => [x.action, x.style])).toEqual([['plan_resume', 'primary'], ['resume', 'normal'], ['stop', 'danger']])
  })
  it('a paused print that is not cold keeps Resume primary and gains nothing', () => {
    const out = shapeButtons(card([b('resume', 'primary')]), caps(['resume'], { state_key: 'paused', paused_cold: false }))
    expect(out.map((x) => [x.action, x.style])).toEqual([['resume', 'primary']])
  })
  it('a hub-sent plan_resume is moved to the front rather than doubled', () => {
    const out = shapeButtons(card([b('resume', 'primary'), b('plan_resume')]), caps([], { state_key: 'paused', paused_cold: true }))
    expect(out.filter((x) => x.action === 'plan_resume')).toHaveLength(1)
    expect(out[0].action).toBe('plan_resume')
  })
  it('actionable() applies it, and without a printer draws the hub buttons as sent', () => {
    const c = card([b('pause'), b('stop')])
    expect(actionable(c, caps(['pause'])).map((x) => x.button.action)).toEqual(['pause'])
    expect(actionable(c).map((x) => x.button.action)).toEqual(['pause', 'stop'])
  })
})

describe('finish figures and stage', () => {
  it('an unknown finish draws no finish time (the hub said it cannot be trusted)', () => {
    expect(finishFigures({ finish_unknown: true, eta_at: '2025-11-23T22:00:00Z' })).toEqual({ unknown: true, etaAt: null })
    expect(finishFigures({ finish_unknown: false, eta_at: '2025-11-23T22:00:00Z' })).toEqual({ unknown: false, etaAt: '2025-11-23T22:00:00Z' })
    expect(finishFigures(undefined)).toEqual({ unknown: false, etaAt: null })
  })
  it('the stage is said instead of "0%", and an older hub still gets the percent', () => {
    expect(progressFigure({ stage: 'Heating the bed', percent: 0 })).toEqual({ big: 'Heating the bed', stage: true })
    expect(progressFigure({ stage: null, percent: 0 })).toEqual({ big: '0%', stage: false })
    expect(progressFigure({ percent: 41 })).toEqual({ big: '41%', stage: false })
  })
})

describe('the next planned pause', () => {
  const now = Date.parse('2025-11-23T21:00:00Z')
  it("the hub's own sentence wins", () => {
    expect(nextPauseLine({ text: 'The colour change should come about 22:30.', at: '2025-11-23T22:30:00Z' }, now)).toBe('The colour change should come about 22:30.')
  })
  it('built from the label and time when the hub gave no sentence', () => {
    const line = nextPauseLine({ label: 'Colour change', at: '2025-11-23T22:30:00Z' }, now)
    expect(line).toMatch(/^Colour change at about /)
  })
  it('gone when its time has passed, and when there is nothing to say', () => {
    expect(nextPauseLine({ text: 'x', at: '2025-11-23T20:00:00Z' }, now)).toBeNull()
    expect(nextPauseLine(null, now)).toBeNull()
    expect(nextPauseLine({ label: 'Pause' }, now)).toBeNull()
  })
})

describe('one skip rule', () => {
  it("job.skip decides when the hub sends it: available shows, unavailable hides and says the hub's reason", () => {
    const old = { canSkipObjects: true, offered: true }
    expect(skipView({ available: true }, { canSkipObjects: false, offered: false })).toEqual({ show: true, note: null })
    expect(skipView({ available: false, reason: "This print was started from the printer's own screen." }, old)).toEqual({
      show: false,
      note: "This print was started from the printer's own screen.",
    })
  })
  it('without job.skip (an older hub) the old rule stands', () => {
    expect(skipView(undefined, { canSkipObjects: true, offered: true }).show).toBe(true)
    expect(skipView(null, { canSkipObjects: true, offered: false }).show).toBe(false)
    expect(skipView(null, { canSkipObjects: false, offered: true }).show).toBe(false)
  })
})

describe('the words under a print name', () => {
  it('adds the material words once', () => {
    expect(captionOf({ print_name: 'Egg top', line: 'x', material_line: '3 colours' })).toBe('Egg top · 3 colours')
    expect(captionOf({ print_name: 'Egg top', line: 'x', material_line: null })).toBe('Egg top')
  })
})

describe('the pause reason is said once (polish 2025-11-24)', () => {
  it('is dropped when a card already carries it, kept when no card does', () => {
    // MUTANT: always return the reason. A paused printer says "Paused for a colour change" under the line AND in the strip.
    const r = 'Paused for a colour change. Swap the filament, then resume.'
    expect(reasonNotRepeated(r, ['U1 paused for a colour change', 'Paused for a colour change. Swap the filament, then resume.'])).toBeNull()
    expect(reasonNotRepeated(r, ['Paused, waiting for you.'])).toBe(r)
    expect(reasonNotRepeated(r, [])).toBe(r)
    expect(reasonNotRepeated(null, ['anything at all here'])).toBeNull()
  })
})

describe('a stage that only says Paused is not the big number', () => {
  it('shows the percent instead, and keeps a real stage', () => {
    // MUTANT: drop the /^paused/ test. The H3C's big figure reads "Paused: filament ran out" under a pill, a line and a strip that say it too.
    expect(progressFigure({ stage: 'Paused: filament ran out', percent: 64 })).toEqual({ big: '64%', stage: false })
    expect(progressFigure({ stage: 'Heating the bed', percent: 0 })).toEqual({ big: 'Heating the bed', stage: true })
  })
})
