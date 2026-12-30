// Make's one search (mockup mac-06): his models and every model site in one list. Pure, so the tests pin the words.
import type { ModelChoice } from './api'
import type { Card } from './sitesLogic'

/** The sites Make searches. Thingiverse and MyMiniFactory need a key on the hub; one the hub has no key for is left out. */
export type FindSite = 'makerworld' | 'printables' | 'thingiverse' | 'myminifactory'
export const FIND_SITES: { id: FindSite; label: string }[] = [
  { id: 'makerworld', label: 'MakerWorld' },
  { id: 'printables', label: 'Printables' },
  { id: 'thingiverse', label: 'Thingiverse' },
  { id: 'myminifactory', label: 'MyMiniFactory' },
]
export const siteTitle = (id: string): string => FIND_SITES.find((s) => s.id === id)?.label ?? id

/** The sites this hub can search, from its `/v1/sites`: one it does not list is switched off there. Not told (no answer): all
 *  four. */
export function usableSites(overview: { site: string; needs_key?: boolean | null }[] | null | undefined): FindSite[] {
  if (!overview?.length) return FIND_SITES.map((s) => s.id)
  const usable = new Set(overview.filter((s) => s.needs_key !== true).map((s) => s.site))
  return FIND_SITES.filter((s) => usable.has(s.id)).map((s) => s.id)
}

export type Chip = 'all' | 'mine' | 'fits' | FindSite
export const CHIPS: { id: Chip; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'mine', label: 'Mine' },
  ...FIND_SITES.map(({ id, label }) => ({ id, label })),
  { id: 'fits', label: 'Fits my printers' },
]

/** The search words survive closing the app; the results are fetched again. */
export const SEARCH_KEY = 'pp.make.search'

export function savedSearch(store: Pick<Storage, 'getItem'> | undefined = globalThis.localStorage): string {
  try {
    return store?.getItem(SEARCH_KEY) ?? ''
  } catch {
    return ''
  }
}

export function saveSearch(text: string, store: Pick<Storage, 'setItem'> | undefined = globalThis.localStorage) {
  try {
    store?.setItem?.(SEARCH_KEY, text)
  } catch {
    /* a webview with no storage keeps the words for this session only */
  }
}

const norm = (s: string) => s.toLowerCase().replace(/\.(3mf|stl|step|stp|obj)$/i, '').replace(/[_-]+/g, ' ').trim()

/** His models that match any word typed, the ones matching most words first. Nothing typed: all of them. */
export function mine(models: ModelChoice[], text: string): ModelChoice[] {
  const words = norm(text).split(/\s+/).filter((w) => w.length > 1)
  if (!words.length) return models
  return models
    .map((m, i) => ({ m, i, n: words.filter((w) => norm(m.name).includes(w)).length }))
    .filter((x) => x.n > 0)
    .sort((a, b) => b.n - a.n || a.i - b.i)
    .map((x) => x.m)
}

/** "Fits all 3 printers", "SV08 Max only", "Fits SV08 Max and U1", "Fits none of your printers"; null when the hub has not
 *  worked it out (never a guess). */
export function fitsLine(fits: string[] | null | undefined, printers: { id: string; name: string }[]): string | null {
  if (!fits || !printers.length) return null
  const yes = printers.filter((p) => fits.includes(p.id))
  if (yes.length === 0) return 'Fits none of your printers'
  if (yes.length === printers.length) return printers.length === 1 ? `Fits your ${yes[0].name}` : printers.length === 2 ? 'Fits both printers' : `Fits all ${printers.length} printers`
  if (yes.length === 1) return `${yes[0].name} only`
  return `Fits ${yes.map((p) => p.name).join(' and ')}`
}

/** The sites' results in one list, taking turns, so none buries the others. */
export function interleave(...lists: Card[][]): Card[] {
  const out: Card[] = []
  for (let i = 0; i < Math.max(0, ...lists.map((l) => l.length)); i++) for (const l of lists) if (i < l.length) out.push(l[i])
  return out
}

export function shownSites(chip: Chip, usable: FindSite[] = FIND_SITES.map((s) => s.id)): FindSite[] {
  if (chip === 'mine') return []
  if (chip === 'all' || chip === 'fits') return usable
  return usable.filter((s) => s === chip)
}

export function siteResults(cards: Card[], chip: Chip): Card[] {
  if (chip === 'fits') return cards.filter((c) => Array.isArray(c.fits) && c.fits.length > 0)
  return cards
}

/** "MakerWorld · ★ 4.8 · 12k prints". */
export function cardLine(c: Card): string {
  const site = siteTitle(c.site)
  const bits = [site]
  if (typeof c.rating === 'number' && c.rating > 0) bits.push(`★ ${c.rating.toFixed(1)}`)
  if (typeof c.prints === 'number' && c.prints >= 1000) bits.push(`${Math.round(c.prints / 1000)}k prints`)
  return bits.join(' · ')
}
