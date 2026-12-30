// THE TRAY PICKER'S RULES, pure (the Mac mirror of the iPhone's tray-mode colour picker). Rust decodes the hub's
// answers (`trays.rs`); these functions decide, per click, which tray may be chosen for which colour, whether a choice
// needs the "use this colour anyway" question, and what the start and the slice send. The hub checks every pairing again
// before anything reaches the printer (`drivers/bambu_mapping.py` `check_and_map`), so these are for the customer, not
// for safety.

import type { TrayChoice, TrayPlan, TrayPlanRow, TrayStart } from './api'

/** The hub's own "close enough" bands (`bambu_mapping.COLOUR_OK`). Anything else, and null ("can't compare"), asks. */
export const COLOUR_OK = ['identical', 'same', 'same_shade', 'near'] as const

export const printTool = (tool: number | null | undefined): string | null => (tool === null || tool === undefined ? null : `PrintTool ${tool + 1}`)

export function colourMismatch(band: string | null | undefined): boolean {
  return !(COLOUR_OK as readonly string[]).includes(band ?? '')
}

export interface OptionState {
  selectable: boolean
  /** Why it cannot be chosen, in words; null when it can. */
  reason: string | null
}

/** Can `tray` print `row`'s colour? Material and PrintTool are never overridable (the hub refuses both); colour is. */
export function optionState(row: TrayPlanRow, tray: TrayChoice): OptionState {
  const o = row.options.find((x) => x.slot === tray.slot)
  if (!tray.addressable) {
    return { selectable: false, reason: "The printer didn't say what kind of AMS this tray is in, so it can't be used from here." }
  }
  if (o?.typeOk === false) {
    return { selectable: false, reason: `Material doesn't match: ${row.needsType ?? 'another material'} needed, ${tray.type ?? 'an unknown material'} loaded` }
  }
  if (o?.toolOk === false) {
    const feeds = printTool(tray.tool)
    const sliced = printTool(row.slicedForTool)
    return {
      selectable: false,
      reason: feeds && sliced ? `Feeds ${feeds}; this colour was sliced for ${sliced}` : 'Feeds a different PrintTool from the one this colour was sliced for',
    }
  }
  return { selectable: true, reason: null }
}

/** The hub's comparison of a tray with a row, null when it gave none ("can't compare"). */
export function bandOf(row: TrayPlanRow, slot: number): string | null {
  return row.options.find((x) => x.slot === slot)?.colourBand ?? null
}

/** The first choice: the hub's suggestion (the tray chosen when slicing) where it can still be chosen, else a gap. */
export function initialChoice(plan: TrayPlan): (number | null)[] {
  return plan.rows.map((r) => {
    const t = plan.trays.find((x) => x.slot === r.suggestedSlot)
    return t && optionState(r, t).selectable ? t.slot : null
  })
}

/** Start is offered only when every colour has a tray that may be chosen. */
export function everyRowChosen(plan: TrayPlan, chosen: (number | null)[]): boolean {
  if (plan.rows.length === 0 || chosen.length !== plan.rows.length) return false
  return plan.rows.every((r, i) => {
    const t = plan.trays.find((x) => x.slot === chosen[i])
    return !!t && optionState(r, t).selectable
  })
}

export interface Mismatch {
  label: string
  needsHex: string | null
  trayLabel: string
  trayHex: string | null
}

/** The chosen trays whose colour is not close enough, in row order. */
export function mismatches(plan: TrayPlan, chosen: (number | null)[]): Mismatch[] {
  const out: Mismatch[] = []
  plan.rows.forEach((r, i) => {
    const slot = chosen[i]
    if (slot === null || slot === undefined) return
    const t = plan.trays.find((x) => x.slot === slot)
    if (!t || !colourMismatch(bandOf(r, slot))) return
    out.push({ label: r.label, needsHex: r.needsHex, trayLabel: t.label, trayHex: t.colourHex })
  })
  return out
}

/** The question asked before "use anyway" is sent, naming the colours. */
export function mismatchQuestion(ms: Mismatch[]): string {
  const parts = ms.map((m) => `${m.label} needs ${m.needsHex ?? 'a colour the file did not state'}, but ${m.trayLabel} holds ${m.trayHex ?? 'a colour the printer did not report'}`)
  return `${parts.join('. ')}. Print with ${ms.length === 1 ? 'that tray' : 'those trays'} anyway?`
}

/** `trays` for the start: filament number -> tray slot. Null while any row has no tray. */
export function traysMap(plan: TrayPlan, chosen: (number | null)[]): Record<string, number> | null {
  if (!everyRowChosen(plan, chosen)) return null
  const out: Record<string, number> = {}
  plan.rows.forEach((r, i) => {
    out[String(r.filament)] = chosen[i] as number
  })
  return out
}

export function trayStart(plan: TrayPlan, chosen: (number | null)[], allowColourMismatch: boolean): TrayStart | null {
  const t = traysMap(plan, chosen)
  return t ? { trays: t, allowColourMismatch } : null
}

// ------------------------------------------------------------------------------------- slicing

/** The Slice screen's first choice: colour i gets the i-th tray that can be addressed, or a gap. */
export function sliceDefaults(count: number, trays: TrayChoice[]): (number | null)[] {
  const usable = trays.filter((t) => t.addressable)
  return Array.from({ length: Math.max(1, count) }, (_, i) => usable[i]?.slot ?? null)
}

/** `trays` for a slice: one slot per colour in colour order, or null while any colour has none (Slice stays off). */
export function sliceTrays(chosen: (number | null)[], trays: TrayChoice[]): number[] | null {
  if (chosen.length === 0) return null
  const ok = chosen.every((s) => s !== null && trays.some((t) => t.slot === s && t.addressable))
  return ok ? (chosen as number[]) : null
}

/** One line under a tray: "PLA Basic · PrintTool 3 · AMS 1, slot 3 · 80%". */
export function trayLine(t: TrayChoice): string {
  return [t.material ?? t.type, printTool(t.tool), t.label, t.remainingPct === null ? null : `${t.remainingPct}%`].filter(Boolean).join(' · ')
}
