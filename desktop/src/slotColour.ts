// WAVE 3 (a): the loop of a colour tap, as plain rules (Filament.tsx draws them). The dot changes AT ONCE ("Saving..."); the printer's
// own next report is the only proof; no report within ten seconds puts the old colour back and says so, with Try again.
// A saved colour is still a typed-in one, so the dot stays hatched: that is correct, not a failure.

/** Bambu answers in one to three seconds. Past this the tap is called not taken. */
export const CONFIRM_TIMEOUT_MS = 10_000

export interface PendingColour {
  slot: string
  /** The colour tapped, as #RRGGBB. */
  hex: string
  /** The colour the dot had before, to put back. */
  was: string
  startedAt: number
}

export const norm = (hex: string | null | undefined) => (hex ?? '').trim().replace(/^#/, '').toUpperCase()

/** `saving` until the printer reports the new colour; `done` once it does; `failed` after the timeout. */
export function stageOf(p: PendingColour, reported: string | undefined, now: number): 'saving' | 'done' | 'failed' {
  if (norm(reported) === norm(p.hex)) return 'done'
  return now - p.startedAt >= CONFIRM_TIMEOUT_MS ? 'failed' : 'saving'
}

export const DIDNT_TAKE = "The printer didn't take the new colour. Try again, or set it on the printer's screen."

/** The colour to draw on the dot: the tapped one while saving, the old one after a failure. */
export function shownColour(reportedColour: string, p: PendingColour | undefined, stage: 'saving' | 'done' | 'failed' | null): string {
  if (!p || stage === 'failed') return reportedColour
  return stage === 'saving' ? p.hex : reportedColour
}
