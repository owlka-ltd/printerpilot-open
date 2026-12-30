// MakerWorld and Printables, native: the pure parts. Types for every endpoint in the contract ("Model sites, native" in
// docs/HUB-API-CONTRACT.md), the filter state, and the one function that turns filters into a query string.
// Nothing here talks to the hub; `Sites.tsx` renders and `api.sites*` carries.

/** Every site the app browses, in the order the picker shows them. A fourth keyed site is one more entry here, one row in
 *  `STATIC_BROWSE` (sitesFeed.ts) and one in `FALLBACK_SITES` (Sites.tsx). */
export const SITE_IDS = ['makerworld', 'printables', 'thingiverse', 'myminifactory'] as const
export type SiteId = (typeof SITE_IDS)[number]
/** Sites asked about when Make opens, before anyone picks one: only those with a published API. MakerWorld and Printables are
 *  asked only by something the person does. */
export const PREFETCHED: readonly SiteId[] = ['thingiverse', 'myminifactory']
export const isSiteId = (v: unknown): v is SiteId => typeof v === 'string' && (SITE_IDS as readonly string[]).includes(v)

/** Sites with no "your lists" (likes, collections, downloads): the hub answers 404 for `mine/*` there, so the entry points are
 *  not shown. Only MakerWorld has them. */
export const hasMineLists = (site: string): boolean => site === 'makerworld'

/** "Browse online models" opens on the site he used last, MakerWorld the first time (mirrors iPhone). */
export const LAST_SITE_KEY = 'onlineModels.lastSite'
export function lastSite(store: Pick<Storage, 'getItem'> | undefined = globalThis.localStorage): SiteId {
  try {
    const v = store?.getItem(LAST_SITE_KEY)
    return isSiteId(v) ? v : 'makerworld'
  } catch {
    return 'makerworld'
  }
}
export function rememberSite(site: SiteId, store: Pick<Storage, 'setItem'> | undefined = globalThis.localStorage): void {
  try {
    store?.setItem(LAST_SITE_KEY, site)
  } catch {
    /* a browser that will not remember is still a working browser */
  }
}

export interface SiteInfo {
  site: SiteId
  title: string
  native: boolean
  why_not: string | null
  signed_in: boolean | null
  web_url: string
}
export interface MyPrinter {
  id: string
  name: string
  nozzle_mm: number | null
  makerworld: string | null
  printables: string | null
  /** Thingiverse has no printer ids (its models are bare files), so the hub sends none. */
  thingiverse?: string | null
}
export interface MyFilament {
  material: string
  colour: string
  printer_id: string
}
export interface SitesHome {
  sites: SiteInfo[]
  my_printers: MyPrinter[]
  my_filaments: MyFilament[]
}

export interface Chip {
  id: string
  title: string
  kind: 'feed' | 'category'
}
export interface SortOption {
  id: string
  title: string
}
export interface FilterOption {
  id: string
  title: string
}
export type FilterKind = 'chips' | 'single' | 'range' | 'printers' | 'filament' | 'toggle'
export interface FilterDef {
  id: string
  title: string
  kind: FilterKind
  options?: FilterOption[]
  min?: number
  max?: number
  unit?: string
}
export interface Browse {
  chips: Chip[]
  sorts: SortOption[]
  filters: FilterDef[]
  /** The orders offered while searching, when the site's search sorts differently from its browsing. */
  search_sorts?: SortOption[]
}

export interface Designer {
  /** MakerWorld / Printables: a number as text. Thingiverse: the USERNAME. Null when the site named no account. */
  id: string
  name: string
  avatar: string | null
  url?: string
  followers?: number
  models_count?: number
}
/** A designer page can be opened when the hub gave an id (a number, or a username on Thingiverse). */
export const hasDesignerPage = (d: { id?: unknown } | null | undefined): boolean => d?.id !== null && d?.id !== undefined && String(d.id).length > 0

export interface Card {
  site: SiteId
  id: string
  title: string
  url: string
  image: string | null
  designer: Designer
  likes: number | null
  downloads: number | null
  prints: number | null
  rating: number | null
  multicolour: boolean | null
  paid: boolean
  /** Ids of his printers this model fits, or null when the hub has not worked it out. */
  fits?: string[] | null
  badges: string[]
}
/** One of the person's MakerWorld collection folders (the hub's `collections` on a card page). */
export interface Collection {
  id: string
  title: string
  count?: number | null
  image?: string | null
  private?: boolean | null
}
/** "7 models", "1 model", or nothing when the site gave no count. */
export function collectionCountLine(c: Pick<Collection, 'count'>): string | null {
  if (c.count === null || c.count === undefined) return null
  return c.count === 1 ? '1 model' : `${c.count} models`
}
/** The three "Mine" lists, as the hub names them. */
export const MINE_KINDS = [
  { id: 'likes', title: 'Likes' },
  { id: 'collections', title: 'Collections' },
  { id: 'downloads', title: 'Downloads' },
] as const
export type MineKind = (typeof MINE_KINDS)[number]['id']
/** `GET /v1/sites/makerworld/mine/{kind}`; one folder's models when `collection` is a numeric id (anything else is not sent). */
export function minePath(site: string, kind: MineKind, cursor: string | null, collection: string | null): string {
  const q: string[] = []
  if (collection && /^[0-9]+$/.test(collection)) q.push(`collection=${collection}`)
  if (cursor) q.push(`cursor=${encodeURIComponent(cursor)}`)
  return `/v1/sites/${site}/mine/${kind}${q.length ? `?${q.join('&')}` : ''}`
}

/** Every file on this model can only be downloaded on the site itself (MyMiniFactory: a key cannot download). The app then
 *  opens the model's page instead of adding anything, and says what to do next. */
export function siteOnlyDownload(page: Pick<ModelPage, 'profiles' | 'files'>): boolean {
  return page.profiles.length === 0 && page.files.length > 0 && page.files.every((f) => f.download === 'site')
}
export const SITE_ONLY_NOTE =
  'Sign in there and download the file, then drop it into PrinterPilot (an STL, 3MF or STEP; unzip a zip first). Nothing has been added yet.'

/** What a site answered in the customer's own session (the Rust side's `SessionAnswer`). */
export interface SessionAnswer {
  status: number
  type: string
  text: string
  error?: string | null
}
const isJson = (text: string) => {
  try {
    JSON.parse(text)
    return true
  } catch {
    return false
  }
}
/** The site answered with data: a 2xx whose body is JSON. */
export function answerIsJson(a: SessionAnswer): boolean {
  return a.status >= 200 && a.status < 300 && isJson(a.text)
}
/** The site wants a PERSON (a sign-in, or its own bot check): 401, 403, or a 2xx that is a page and not data. */
export function answerNeedsPerson(a: SessionAnswer): boolean {
  return a.status === 401 || a.status === 403 || (a.status >= 200 && a.status < 300 && !isJson(a.text))
}

export interface CardPage {
  items: Card[]
  cursor: string | null
  total?: number | null
  stale?: boolean
  notes?: string[]
  /** MakerWorld "Collections": his folders. Their models come from opening one. */
  collections?: Collection[]
}

export interface TextBlock {
  type: 'p' | 'h' | 'li' | 'img'
  text?: string
  url?: string
}
export interface Licence {
  code: string
  name: string
  commercial_ok: boolean
  remix_ok: boolean
  note: string | null
}
export interface Profile {
  id: string
  title: string
  printer: string | null
  nozzle_mm: number | null
  seconds: number | null
  grams: number | null
  plates: number | null
  colours: { material: string; colour: string }[]
  needs_ams: boolean
  matches: { printer_id: string | null; filament: boolean | null; fits?: string[] }
  photo?: string
}
export interface SiteFile {
  id: string
  name: string
  kind: 'stl' | '3mf' | 'gcode' | 'step' | 'other'
  size: number | null
  /** `site` = the file can only be downloaded by a signed-in person on the site's own page (MyMiniFactory). */
  download?: 'site' | string
  printer?: string
  seconds?: number
  grams?: number
}
export interface Comment {
  id: string
  author: { name: string; avatar: string | null }
  text: string
  rating: number | null
  is_make: boolean
  images: string[]
  created: string
}
export interface ModelPage {
  site: SiteId
  id: string
  title: string
  url: string
  images: { url: string; thumb: string }[]
  designer: Designer
  description: TextBlock[]
  licence: Licence
  stats: Record<string, number | null>
  profiles: Profile[]
  files: SiteFile[]
  comments_preview: Comment[]
  tags: string[]
  paid: boolean
  stale: boolean
  source: { site: SiteId; url: string; id: string }
}

export interface Fit {
  printer_id: string
  name: string
  verdict: 'fits' | 'too_big' | 'unknown'
  copies: number | null
  basis: string
}
/** `GET /v1/sites/{site}/models/{id}/fits`. */
export interface Fits {
  printers: Fit[]
  headline: string
}

/** What the hub says when it cannot do the fetch itself (a 409) or a site is backed off (a 503). */
export interface FetchViaClient {
  site: string
  origin: string
  method: string
  path: string
  /** The request body as JSON text, when there is one. */
  body?: string
}
export type SiteResult<T> =
  | { kind: 'ok'; data: T }
  /** The site needs the customer's own signed-in session. `normalise` + `context` are what the hub wants posted back with the
   *  site's raw answer (the MakerWorld lists are fetched in the Mac's own MakerWorld session: see `siteSession.ts`). */
  | { kind: 'viaClient'; fetch: FetchViaClient | null; normalise?: string; context?: unknown }
  /** The site is backed off, or the hub could not reach it. `fallbackUrl` is the site's own page, when the hub gave one. */
  | { kind: 'unavailable'; sentence: string; fallbackUrl: string | null }
  | { kind: 'error'; sentence: string }

export const VIA_CLIENT_SENTENCE =
  'MakerWorld only gives this to a signed-in account. Open it on MakerWorld.'

/** Sort out one hub answer. Pure, so the three screens that call the hub read an answer exactly one way. */
export function interpret<T>(status: number, body: unknown, site: string): SiteResult<T> {
  const b = (body && typeof body === 'object' ? body : {}) as Record<string, unknown>
  if (status >= 200 && status < 300) return { kind: 'ok', data: body as T }
  if (status === 409 && b.fetch_via_client) {
    return {
      kind: 'viaClient',
      fetch: b.fetch_via_client as FetchViaClient,
      normalise: typeof b.kind === 'string' ? b.kind : undefined,
      context: b.context,
    }
  }
  const said = [b.error, b.fix].filter((x): x is string => typeof x === 'string' && x.length > 0).join(' ')
  const fallback = typeof b.fallback_url === 'string' ? b.fallback_url : null
  if (status === 503 || fallback) {
    return { kind: 'unavailable', sentence: said || `${site} is not answering right now.`, fallbackUrl: fallback }
  }
  return { kind: 'error', sentence: said || `The hub could not do that (it answered ${status}).` }
}

// ------------------------------------------------------------------------------------------------- filters

export interface RangeValue {
  lo: number | null
  hi: number | null
}
/** Everything the customer has chosen. Empty / null means "not chosen": the filter is not sent. */
export interface FilterState {
  /** Multi-choice filters (`chips` and `printers` kinds), by filter id. */
  lists: Record<string, string[]>
  /** `single` kinds (colour: single | multi), by filter id. */
  singles: Record<string, string | null>
  /** `range` kinds, by filter id. A null end is open. */
  ranges: Record<string, RangeValue>
  /** The `filament` kind: material | colour | both, or off. */
  filament: string | null
}
export const emptyFilters = (): FilterState => ({ lists: {}, singles: {}, ranges: {}, filament: null })

export function activeCount(state: FilterState): number {
  let n = state.filament ? 1 : 0
  for (const v of Object.values(state.lists)) if (v.length) n++
  for (const v of Object.values(state.singles)) if (v) n++
  for (const v of Object.values(state.ranges)) if (v.lo !== null || v.hi !== null) n++
  return n
}

export interface ModelsQuery {
  q: string
  chip: string | null
  sort: string | null
  cursor: string | null
  filters: FilterState
}

const enc = encodeURIComponent

/**
 * The query string for `GET /v1/sites/{site}/models`. Built from the hub's FilterSchema, not around it: a choice for a
 * filter the schema does not list is dropped, because the site cannot apply it and the hub's contract says an absent
 * filter is absent, never faked.
 *
 * Names are the contract's: `printers`, `nozzle`, `colour`, `licence`, `tag` (a list or single is `id=a,b`), a range is
 * `<id>_min` / `<id>_max` (minutes for time, grams for weight; an open end is OMITTED), the filament mode is
 * `my_filament`. A list keeps literal commas; each value is percent-encoded on its own.
 */
export function modelsQuery(q: ModelsQuery, schema: FilterDef[]): string {
  const parts: string[] = []
  const add = (k: string, v: string) => parts.push(`${k}=${v}`)
  if (q.q.trim()) add('q', enc(q.q.trim()))
  if (q.chip) add('chip', enc(q.chip))
  if (q.sort) add('sort', enc(q.sort))
  if (q.cursor) add('cursor', enc(q.cursor))
  for (const f of schema) {
    if (f.kind === 'chips' || f.kind === 'printers') {
      const picked = q.filters.lists[f.id] ?? []
      if (picked.length) add(f.kind === 'printers' ? 'printers' : f.id, picked.map(enc).join(','))
    } else if (f.kind === 'single') {
      const v = q.filters.singles[f.id]
      if (v) add(f.id, enc(v))
    } else if (f.kind === 'range') {
      const r = q.filters.ranges[f.id]
      if (r?.lo !== null && r?.lo !== undefined) add(`${f.id}_min`, String(r.lo))
      if (r?.hi !== null && r?.hi !== undefined) add(`${f.id}_max`, String(r.hi))
    } else if (f.kind === 'toggle') {
      // An on/off filter (Printables ready_file): sent as `id=1` when on, left out when off.
      if ((q.filters.lists[f.id] ?? []).length) add(f.id, '1')
    } else if (f.kind === 'filament') {
      if (q.filters.filament) add('my_filament', enc(q.filters.filament))
    }
  }
  return parts.join('&')
}

/** Never offer Laser & Cut: dropped from the chips whatever the hub sends. */
export function visibleChips(chips: Chip[]): Chip[] {
  return chips.filter((c) => !/^laser\b/i.test(c.title.trim()) && !/laser[-_ ]?(&|and)?[-_ ]?cut/i.test(c.id))
}

/** A picture address that may be put in an <img>: https only. Anything else (a data:, javascript: or relative path) is no picture. */
export function safeImage(url: string | null | undefined): string | null {
  return typeof url === 'string' && /^https:\/\/[^\s]+$/i.test(url) ? url : null
}

/** "1 h 20 min", "45 min". */
export function duration(seconds: number | null | undefined): string {
  if (!seconds || seconds <= 0) return ''
  const m = Math.round(seconds / 60)
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60 ? `${m % 60} min` : ''}`.trim() : `${m} min`
}

/** The profile or file "Print this" uses: a profile that fits his printer AND his filament, then one that fits his
 *  printer, then the first. On a site with files (Printables) the first 3MF, then STL, then the first file. */
export function bestChoice(page: ModelPage): { profile_id?: string; file_id?: string } | null {
  if (page.profiles.length) {
    const score = (p: Profile) => (p.matches?.printer_id ? 2 : 0) + (p.matches?.filament ? 1 : 0)
    const best = page.profiles.reduce((a, b) => (score(b) > score(a) ? b : a))
    return { profile_id: best.id }
  }
  if (page.files.length) {
    const pick = page.files.find((f) => f.kind === '3mf') ?? page.files.find((f) => f.kind === 'stl') ?? page.files[0]
    return { file_id: pick.id }
  }
  return null
}


/** The "Browse online models" subtitle on the Make screen: every site the browser opens, the phone's `OnlineModelsCopy.blurb`
 *  word for word. */
export const ONLINE_MODELS_BLURB = 'MakerWorld, Printables, Thingiverse and MyMiniFactory. Print opens it in Make.'
