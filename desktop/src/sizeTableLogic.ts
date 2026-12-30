// SIZE VS HOW MANY FIT: the decisions that need no screen. The Mac mirror of PrinterPilot/Features/Fits/SizeTableLogic.swift.
//
// The hub counts (`/v1/adapt/size-table`) and estimates (`/v1/adapt/size-estimate`). This file joins the two into rows, finds the
// sizes where the count jumps, and says every figure in the words the screen shows. Every time and weight is "about".
import type { SizeCount, SizeEstimateRow } from './api'

const key = (s: number) => Math.round(s * 10000)

/** 50% to 130% in 5% steps, plus the current size when it is not on the grid. */
export function sizeSteps(current: number): number[] {
  const out: number[] = []
  for (let i = 0; i <= 16; i++) out.push(Math.round((0.5 + 0.05 * i) * 10000) / 10000)
  const c = Math.round(current * 10000) / 10000
  if (!out.some((s) => Math.abs(s - c) < 1e-6)) out.push(c)
  return out.sort((a, b) => a - b)
}

/** The order the sizes are asked in so the table fills from the middle out: the current size first, then its neighbours. */
export function askOrder(scales: number[], current: number, chunk = 3): number[][] {
  const byDistance = [...scales].sort((a, b) => Math.abs(a - current) - Math.abs(b - current))
  const out: number[][] = []
  for (let i = 0; i < byDistance.length; i += chunk) out.push(byDistance.slice(i, i + chunk))
  return out
}

export interface SizeRow {
  scale: number
  fits: number
  largestMm: number | null
  isCurrent: boolean
  /** The count against the count at the current size, null for the current row itself. */
  delta: number | null
  /** The BIGGEST size that fits this many, and more than now: shrinking to here is the cheapest way to get the extra. */
  isSweetSpot: boolean
  perPieceSeconds: number | null
  perPieceGrams: number | null
  plateSeconds: number | null
  plateGrams: number | null
  basis: string | null
  calibrated: boolean
}

/** Joins the counts with the estimate (either may be partial: rows appear as soon as their count is known). */
export function buildRows(counts: SizeCount[], estimate: SizeEstimateRow[], current: number): SizeRow[] {
  const sorted = [...counts].sort((a, b) => a.scale - b.scale)
  const est = new Map(estimate.map((e) => [key(e.scale), e]))
  const now = sorted.find((r) => Math.abs(r.scale - current) < 1e-6)?.fits ?? null
  return sorted.map((r, i) => {
    const next = i + 1 < sorted.length ? sorted[i + 1].fits : null
    const e = est.get(key(r.scale))
    const isCurrent = Math.abs(r.scale - current) < 1e-6
    const jump = now !== null && r.fits > now && r.scale < current + 1e-6
    // Sweet spot: more than now, and the next size up fits FEWER (so this is the largest size that still gets this many).
    const sweet = jump && (next === null || r.fits > next)
    return {
      scale: r.scale,
      fits: r.fits,
      largestMm: r.largestMm,
      isCurrent,
      delta: now !== null && !isCurrent ? r.fits - now : null,
      isSweetSpot: sweet,
      perPieceSeconds: e?.seconds ?? null,
      perPieceGrams: e?.grams ?? null,
      plateSeconds: e?.seconds != null ? e.seconds * r.fits : null,
      plateGrams: e?.grams != null ? e.grams * r.fits : null,
      basis: e?.basis ?? null,
      calibrated: e?.calibrated ?? false,
    }
  })
}

// ---------------------------------------------------------------------------------------------------- words

export const DASH = '–'
export const percent = (scale: number) => `${Math.round(scale * 100)}%`
export const mm = (v: number | null) => (v == null ? DASH : `${Math.round(v)} mm`)

/** "5 h", "1 d 4 h", "42 min". Rounded: an estimate does not need the minutes of a day-long print. */
export function duration(seconds: number | null): string {
  if (seconds == null || seconds <= 0) return DASH
  const h = seconds / 3600
  if (h < 1) return `${Math.max(1, Math.round(seconds / 60))} min`
  if (h < 10) {
    const t = Math.round(h * 2) / 2
    return Number.isInteger(t) ? `${t} h` : `${t.toFixed(1)} h`
  }
  if (h < 48) return `${Math.round(h)} h`
  const d = Math.floor(h / 24)
  const rem = Math.round(h) - d * 24
  return rem === 0 ? `${d} d` : `${d} d ${rem} h`
}

export function grams(g: number | null): string {
  if (g == null || g <= 0) return DASH
  return g >= 1000 ? `${(g / 1000).toFixed(1)} kg` : `${Math.round(g)} g`
}

/** "+4", "−2" (a real minus sign), "" for the current row. */
export function deltaLabel(d: number | null): string {
  if (d == null || d === 0) return ''
  return d > 0 ? `+${d}` : `−${-d}`
}

/** "90%: 9 fit (+4)" for a sweet-spot row. */
export function sweetSpotLabel(r: SizeRow): string {
  const d = deltaLabel(r.delta)
  return `${percent(r.scale)}: ${r.fits} fit${d ? ` (${d})` : ''}`
}

/** Where a row's figure comes from, for the footnote. null when the table has no estimate at all yet. */
export function basisNote(rows: SizeRow[]): string | null {
  const withNumbers = rows.filter((r) => r.perPieceSeconds != null || r.perPieceGrams != null)
  if (withNumbers.length === 0) return null
  const parts = ["Times and weights are about: the slicer's own estimate for one piece, times the number on the plate."]
  if (withNumbers.some((r) => r.basis === 'rough')) {
    parts.push('The slicer was not available, so these are scaled from one of your past prints and could be well out.')
  }
  const calibrated = withNumbers.filter((r) => r.calibrated).map((r) => percent(r.scale))
  if (calibrated.length > 0) parts.push(`Matched to your past prints: ${calibrated.join(', ')}.`)
  return parts.join(' ')
}

/** The one-line headline, same words as the hub's (`sizes.insight`). Used when the hub sent none. */
export function insightFor(rows: SizeCount[], current: number): string {
  const ordered = [...rows].sort((a, b) => a.scale - b.scale)
  const here = ordered.find((r) => Math.abs(r.scale - current) < 1e-6)
  if (!here) return ''
  const cur = here.fits
  if (cur === 0) {
    const fit = ordered.filter((r) => r.fits >= 1 && r.scale < current)
    if (fit.length > 0) {
      const top = fit[fit.length - 1]
      return `Too big at ${percent(current)}: ${percent(top.scale)} is the largest size here that fits (${top.fits}).`
    }
    return 'It does not fit at any size in this table.'
  }
  const parts: string[] = []
  const jump = [...ordered].reverse().find((r) => r.scale < current && r.fits > cur)
  if (jump) parts.push(`Shrinking to ${percent(jump.scale)} fits ${jump.fits} instead of ${cur}.`)
  let top: SizeCount | null = null
  for (const r of ordered) {
    if (r.scale > current) {
      if (r.fits !== cur) break
      top = r
    }
  }
  if (top) parts.push(`Growing to ${percent(top.scale)} still fits ${cur}.`)
  if (parts.length === 0) parts.push(`${cur} fit at ${percent(current)}; no smaller size in this table fits more.`)
  return parts.join(' ')
}
