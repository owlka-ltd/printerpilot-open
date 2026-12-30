// OPENING "Online models" MUST NOT WAIT ON THE NETWORK.
//
// Three things make the screen draw at once, and none of them changes what is asked of the sites:
//   1. the chips and sorts are KNOWN (the sites' own categories), so they are drawn from this file the instant the screen opens
//      and replaced by the hub's answer when it arrives (`STATIC_BROWSE`, then the last hub answer in `readBrowse`);
//   2. the last results for the default feed are kept and drawn at once while the hub is asked again (`readPage`);
//   3. when the Make screen opens, the hub is asked for the sites with a published API: options and first page BEFORE he taps Browse
//      (`prefetchSites`; never MakerWorld or Printables, which are asked only when the person opens them), at most once every five minutes. The hub paces, caches and obeys robots.txt exactly as for any other
//      request; this only moves the request earlier.
//
// Nothing here sends anything to a printer, and nothing here talks to a site: only to the paired hub.

import { api } from './api'
import { emptyFilters, modelsQuery, PREFETCHED, visibleChips, type Browse, type SiteId } from './sitesLogic'

type Store = Pick<Storage, 'getItem' | 'setItem'>
const store = (): Store | undefined => {
  try {
    return globalThis.localStorage
  } catch {
    return undefined
  }
}

/** The sites' own categories and sorts as the hub listed them. Only the first paint: the hub's answer replaces it. */
export const STATIC_BROWSE: Record<SiteId, Browse> = {
  makerworld: {
    chips: [
      ['trending', 'Trending', 'feed'],
      ['category:400', 'Household', 'category'],
      ['category:800', 'Toys & Games', 'category'],
      ['category:700', 'Tools', 'category'],
      ['category:300', 'Hobby & DIY', 'category'],
      ['category:900', '3D Printer', 'category'],
      ['category:100', 'Art', 'category'],
      ['category:600', 'Miniatures', 'category'],
      ['category:1000', 'Props & Cosplays', 'category'],
      ['category:200', 'Fashion', 'category'],
      ['category:2000', 'Generative 3D Model', 'category'],
      ['category:500', 'Education', 'category'],
    ].map(([id, title, kind]) => ({ id, title, kind: kind as 'feed' | 'category' })),
    sorts: [
      ['hotScore', 'Trending'],
      ['boosts', 'Boosts'],
      ['newUploads', 'Newest'],
      ['downloadCount', 'Downloads'],
      ['likeCount', 'Likes'],
      ['random', 'Random'],
    ].map(([id, title]) => ({ id, title })),
    filters: [],
  },
  printables: {
    chips: [
      ['trending', 'Trending', 'feed'],
      ['newest', 'Newest', 'feed'],
      ['featured', 'Featured', 'feed'],
      ['category:1', '3D Printers', 'category'],
      ['category:13', 'Art & Design', 'category'],
      ['category:76', 'Costumes & Accessories', 'category'],
      ['category:17', 'Fashion', 'category'],
      ['category:21', 'Gadgets', 'category'],
      ['category:87', 'Healthcare', 'category'],
      ['category:48', 'Hobby & Makers', 'category'],
      ['category:3', 'Household', 'category'],
      ['category:90', 'Learning', 'category'],
      ['category:65', 'Seasonal designs', 'category'],
      ['category:9', 'Sports & Outdoor', 'category'],
      ['category:101', 'Tabletop Miniatures', 'category'],
      ['category:30', 'Toys & Games', 'category'],
      ['category:58', 'World & Scans', 'category'],
    ].map(([id, title, kind]) => ({ id, title, kind: kind as 'feed' | 'category' })),
    sorts: [
      ['trending', 'Trending'],
      ['newest', 'Newest'],
      ['liked', 'Likes'],
      ['downloads', 'Downloads'],
      ['makes', 'Makes'],
      ['rating', 'Top rated'],
      ['random', 'Random'],
    ].map(([id, title]) => ({ id, title })),
    filters: [],
  },
  // Thingiverse: three feeds (its categories come from the hub). Filters: only a "Model tag: Featured" chip, from the hub.
  thingiverse: {
    chips: [
      ['popular', 'Popular', 'feed'],
      ['newest', 'Newest', 'feed'],
      ['featured', 'Featured', 'feed'],
    ].map(([id, title, kind]) => ({ id, title, kind: kind as 'feed' | 'category' })),
    sorts: [
      ['popular', 'Popular'],
      ['newest', 'Newest'],
      ['makes', 'Makes'],
    ].map(([id, title]) => ({ id, title })),
    filters: [],
  },
  // MyMiniFactory: three feeds (its categories come from the hub).
  myminifactory: {
    chips: [
      ['popular', 'Popular', 'feed'],
      ['newest', 'Newest', 'feed'],
      ['featured', 'Featured', 'feed'],
    ].map(([id, title, kind]) => ({ id, title, kind: kind as 'feed' | 'category' })),
    sorts: [
      ['popularity', 'Popular'],
      ['date', 'Newest'],
      ['visits', 'Most viewed'],
    ].map(([id, title]) => ({ id, title })),
    filters: [],
  },
}

const BROWSE_KEY = 'onlineModels.browse.v1'
const PAGES_KEY = 'onlineModels.pages.v1'
const PAGES_KEPT = 8
const PREFETCH_EVERY_MS = 5 * 60 * 1000

function readJSON<T>(key: string, s: Store | undefined = store()): T | null {
  try {
    const raw = s?.getItem(key)
    return raw ? (JSON.parse(raw) as T) : null
  } catch {
    return null
  }
}
function writeJSON(key: string, value: unknown, s: Store | undefined = store()): void {
  try {
    s?.setItem(key, JSON.stringify(value))
  } catch {
    /* a full or private store costs only the head start */
  }
}

/** The last options the hub gave for this site, kept so the next opening draws them before the hub answers. */
export function readBrowse(site: SiteId, s?: Store): Browse | null {
  const all = readJSON<Partial<Record<SiteId, Browse>>>(BROWSE_KEY, s)
  const b = all?.[site]
  return b && Array.isArray(b.chips) && b.chips.length > 0 && Array.isArray(b.sorts) ? { ...b, filters: Array.isArray(b.filters) ? b.filters : [] } : null
}
export function writeBrowse(site: SiteId, b: Browse, s?: Store): void {
  writeJSON(BROWSE_KEY, { ...(readJSON<object>(BROWSE_KEY, s) ?? {}), [site]: b }, s)
}
/** What to draw first: the last answer from the hub, else the sites' own list. */
export function startingBrowse(site: SiteId, s?: Store): Browse {
  return readBrowse(site, s) ?? STATIC_BROWSE[site]
}

export interface FeedPage {
  items: unknown[]
  cursor: string | null
  notes?: string[]
  stale?: boolean
  total?: number | null
}
interface PageEntry {
  path: string
  page: FeedPage
}
/** The last first page for this exact request, so it is drawn at once. */
export function readPage(path: string, s?: Store): FeedPage | null {
  const hit = (readJSON<PageEntry[]>(PAGES_KEY, s) ?? []).find((e) => e.path === path)
  return hit && Array.isArray(hit.page?.items) && hit.page.items.length > 0 ? hit.page : null
}
export function writePage(path: string, page: FeedPage, s?: Store): void {
  if (!Array.isArray(page.items) || page.items.length === 0) return
  const rest = (readJSON<PageEntry[]>(PAGES_KEY, s) ?? []).filter((e) => e.path !== path)
  writeJSON(PAGES_KEY, [{ path, page: { ...page, stale: false } }, ...rest].slice(0, PAGES_KEPT), s)
}

/** The request the screen makes first for a site: its first chip, its first sort, no search, no filters. */
export function defaultFeedPath(site: SiteId, b: Browse): string {
  return `/v1/sites/${site}/models?${modelsQuery({ q: '', chip: visibleChips(b.chips)[0]?.id ?? null, sort: b.sorts[0]?.id ?? null, cursor: null, filters: emptyFilters() }, b.filters)}`
}

const lastPrefetch: Partial<Record<SiteId, number>> = {}
/** Forget when each site was last prefetched. For tests. */
export function resetPrefetch(): void {
  for (const k of Object.keys(lastPrefetch)) delete lastPrefetch[k as SiteId]
}

/** Called when the Make screen opens. Asks the hub for the API sites' options and first page, keeps the answers, and says nothing
 *  if anything goes wrong: the screen asks again, and reports, when it is opened. At most once per site every five minutes. */
export async function prefetchSites(now: () => number = Date.now): Promise<void> {
  await Promise.all(
    PREFETCHED.map(async (site) => {
      const t = now()
      if (t - (lastPrefetch[site] ?? -Infinity) < PREFETCH_EVERY_MS) return
      lastPrefetch[site] = t
      try {
        const b = await api.sitesCall('GET', `/v1/sites/${site}/browse`, null)
        if (b.status !== 200) return
        const browse = b.body as Browse
        if (!browse || !Array.isArray(browse.chips)) return
        writeBrowse(site, browse)
        const path = defaultFeedPath(site, browse)
        const p = await api.sitesCall('GET', path, null)
        if (p.status === 200) writePage(path, p.body as FeedPage)
      } catch {
        /* nothing was lost: opening the screen asks again */
      }
    }),
  )
}
