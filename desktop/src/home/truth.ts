// SHOW THE TRUTH OF A PRINT'S STATE (robustness, workstream E). The pure rules behind the strip beside the print, the buttons
// that work on this printer, the finish figures, the next-pause line and the one skip rule. The iPhone's `HomeLogic.swift`
// (`HomeCardChoice`, `CardAction.drawable`, `PrintFigures`, `NextPauseWords`) said the same. Every input is optional: a hub
// that predates the contract sends none of it, and each rule then does what the screen did before.
import type { PrinterCard } from '../api'
import { finishWhen, isLaterDay } from '../finishWords'
import { clock } from './freshness'
import type { CardButton, HubCard } from './homeApi'

/** A problem sits BESIDE the print, never in place of it: while the printer is printing or paused, every card about it is a
 *  strip under the print, whatever `placement` says (an older hub sends none). */
export function isStrip(card: Pick<HubCard, 'placement'>, printer: Pick<PrinterCard, 'running'> | null | undefined): boolean {
  return !!printer?.running || card.placement === 'beside'
}

/** Which capability a card button needs, when it needs one. */
const NEEDS: Record<string, string> = { pause: 'pause', resume: 'resume', stop: 'stop', skip_object: 'skip_objects' }

/**
 * The card buttons that WORK on this printer (principle 3), in the hub's order. A printer that reports its capabilities and lacks the
 * one a button needs does not get that button; the card's words carry the real way out. A printer that reports NO capabilities
 * (not loaded yet, or an older hub) filters nothing. A print paused with BOTH heaters off is not simply resumable: "Check before
 * resuming" leads and Resume steps back. Nothing here adds a command: plan_resume only opens the Claude-in-chat words.
 */
export function shapeButtons(card: Pick<HubCard, 'buttons'>, printer: Pick<PrinterCard, 'capabilities' | 'state_key' | 'paused_cold'> | null | undefined): CardButton[] {
  let out = card.buttons.slice()
  if (!printer) return out
  const caps = printer.capabilities ?? []
  if (caps.length > 0) out = out.filter((b) => !NEEDS[b.action] || caps.includes(NEEDS[b.action]))
  if (printer.state_key === 'paused' && printer.paused_cold && out.some((b) => b.action === 'resume')) {
    const i = out.findIndex((b) => b.action === 'plan_resume')
    const check: CardButton = i >= 0 ? { ...out[i], style: 'primary' } : { action: 'plan_resume', label: 'Check before resuming', style: 'primary', confirm: null, args: null }
    out = [check, ...out.filter((_, j) => j !== i)].map((b) => (b.action === 'resume' && b.style === 'primary' ? { ...b, style: 'normal' } : b))
  }
  return out
}

/** The figures under a running print. `unknown`: the hub cannot trust the finish time yet, so none is drawn ("Working it out"). */
export function finishFigures(c: Pick<PrinterCard, 'finish_unknown' | 'eta_at'> | null | undefined): { unknown: boolean; etaAt: string | null } {
  if (c?.finish_unknown) return { unknown: true, etaAt: null }
  return { unknown: false, etaAt: c?.eta_at ?? null }
}

export const WORKING_IT_OUT = 'Working it out'

/** The big number: the stage ("Heating the bed") while the print has not really started, else the percent. */
export function progressFigure(c: Pick<PrinterCard, 'stage' | 'percent'>): { big: string; stage: boolean } {
  // A stage that only says "Paused: ..." repeats the pill, the pause line and the strip (the iPhone drops it too).
  if (c.stage && c.stage.trim() && !/^paused/i.test(c.stage.trim())) return { big: c.stage.trim(), stage: true }
  return { big: `${c.percent ?? 0}%`, stage: false }
}

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString()

/** THE REASON, SAID ONCE (polish; the iPhone's `PauseWords.reasonNotRepeated`). The pause reason under the "Paused 3 h" line, or null
 *  when a hub card for the same printer (the strip under the print) already says it: a card's title or body is the reason's words, or
 *  the reason's words are inside it, ignoring case and end punctuation. A card that only says "Paused, waiting for you." does not
 *  carry the reason, so the line stays. */
export function reasonNotRepeated(reason: string | null | undefined, cardTexts: Array<string | null | undefined>): string | null {
  const norm = (t: string) => t.toLowerCase().replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, '')
  const r = norm(reason ?? '')
  if (!r) return null
  for (const t of cardTexts.filter((x): x is string => !!x).map(norm)) {
    if (t.length >= 12 && (t.includes(r) || r.includes(t))) return null
  }
  return reason ?? null
}

/** The next planned pause as one sentence: the hub's own words win; else "Colour change at about 22:30". null when none. */
export function nextPauseLine(np: PrinterCard['next_pause'], nowMs: number): string | null {
  if (!np) return null
  const at = np.at ? Date.parse(np.at) : NaN
  if (!Number.isNaN(at) && at < nowMs - 120_000) return null
  if (np.text && np.text.trim()) return np.text.trim()
  if (Number.isNaN(at)) return null
  const d = new Date(at)
  const day = sameDay(d, new Date(nowMs)) ? '' : `${d.toLocaleDateString('en-GB', { weekday: 'short' })} `
  return `${np.label && np.label.trim() ? np.label.trim() : 'Pause'} at about ${day}${clock(at)}`
}

/** What to do about "Skip an object" on a running print. `job.skip` is THE answer when the hub sends it: available shows the row,
 *  unavailable hides it and says the hub's true reason (never Klipper wording on a Bambu). No `job.skip` (an older hub): the old rule,
 *  the printer can skip AND the file names objects. */
export function skipView(
  skip: PrinterCard['skip'],
  oldRule: { canSkipObjects: boolean; offered: boolean },
): { show: boolean; note: string | null } {
  if (skip) return { show: skip.available, note: skip.available ? null : skip.reason?.trim() || null }
  return { show: oldRule.canSkipObjects && oldRule.offered, note: null }
}

/** The line under a print's name: its name, then the material words ("3 colours"). */
export function captionOf(c: Pick<PrinterCard, 'print_name' | 'line' | 'material_line'>): string {
  const base = c.print_name ?? c.line ?? ''
  return c.material_line && base ? `${base} · ${c.material_line}` : base || (c.material_line ?? '')
}

export const DONE_INSTRUCTION = 'Take the part off, then tap Plate cleared.'

export const PLATE_OLD_HUB = 'Your Mac needs updating before it can do this. Nothing changed.'
export const PLATE_FAILED = 'Could not tell your Mac. Nothing changed. Try again.'

/** The finish as a screen draws it: the words, and, two or more days off, the line of its own that replaces the figure in the
 *  row (with "if still going" when the printer's news is stale). A day already gone keeps the bare clock time. */
export function finishShown(etaAt: string, nowMs: number, stale: boolean): { words: string; line: string | null } {
  const at = Date.parse(etaAt)
  const words = finishWhen(at, nowMs) ?? clock(at)
  return { words, line: isLaterDay(at, nowMs) ? `Finishes ${words}${stale ? ', if still going' : ''}` : null }
}
