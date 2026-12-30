// BAMBU HANDY'S "CUSTOMIZE COLORS", the screen's half: what the customer changed, and the memory of it.
// The default (what each colour of the file starts as) is Rust's: `viewer.rs` `colours`. This file is the
// phone's `ColourEdit` and `ViewerColourMemory`. It only changes what is DRAWN; the file and the print are never touched.

/** Per part index -> "#RRGGBB" the customer chose. Empty = he changed nothing. */
export type ColourEdit = Record<number, string>

export const STORE_KEY = 'viewer.colours.v1'
/** The memory is bounded so it cannot grow forever; the oldest choices go first. */
export const KEEP = 200
/** A part with no colour of its own has no colour to key on. */
export const PLAIN_KEY = 'plain'

export function normalise(raw: string | null | undefined): string | null {
  const s = (raw ?? '').trim().replace(/^#/, '')
  return /^[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(s) ? '#' + s.slice(0, 6).toUpperCase() : null
}

export const isChanged = (e: ColourEdit) => Object.keys(e).length > 0

export function setChoice(e: ColourEdit, part: number, hex: string): ColourEdit {
  const h = normalise(hex)
  return part < 0 || !h ? e : { ...e, [part]: h }
}

/** Reset: back to the default (`colours::make_default`). */
export const reset = (): ColourEdit => ({})

/** The colour to draw for each part: his choice, else the default, else the file's own, else null (plain). */
export function resolved(fileColours: (string | null)[], edit: ColourEdit, defaults?: (string | null)[]): (string | null)[] {
  return fileColours.map((c, i) => edit[i] ?? defaults?.[i] ?? normalise(c))
}

type Entry = { chosen: Record<string, string>; at: number }
export type Store = Pick<Storage, 'getItem' | 'setItem'>

const key = (file: string, printer: string) => `${printer}|${file}`

function all(store: Store): Record<string, Entry> {
  try {
    const v = JSON.parse(store.getItem(STORE_KEY) ?? '{}')
    return v && typeof v === 'object' ? v : {}
  } catch {
    return {}
  }
}

/** What is remembered for this file on this printer, as per-part choices. Keyed by the file's own colour, so parts that come
 *  back in another order keep their choices. Empty when nothing was chosen. */
export function load(store: Store, file: string, printer: string, fileColours: (string | null)[]): ColourEdit {
  const e = all(store)[key(file, printer)]
  const out: ColourEdit = {}
  if (!e) return out
  fileColours.forEach((c, i) => {
    const hex = e.chosen?.[normalise(c) ?? PLAIN_KEY]
    if (hex) out[i] = hex
  })
  return out
}

/** Remembers `edit`. An empty edit (Reset, then Confirm) FORGETS, so Reset really goes back to the default. */
export function save(store: Store, edit: ColourEdit, file: string, printer: string, fileColours: (string | null)[], now = Date.now()) {
  const m = all(store)
  const chosen: Record<string, string> = {}
  for (const [i, hex] of Object.entries(edit)) {
    const c = fileColours[Number(i)]
    if (Number(i) < fileColours.length) chosen[normalise(c) ?? PLAIN_KEY] = hex
  }
  const k = key(file, printer)
  if (Object.keys(chosen).length === 0) delete m[k]
  else m[k] = { chosen, at: now }
  const extra = Object.keys(m).length - KEEP
  if (extra > 0) {
    for (const old of Object.entries(m).sort((a, b) => a[1].at - b[1].at).slice(0, extra)) delete m[old[0]]
  }
  try {
    store.setItem(STORE_KEY, JSON.stringify(m))
  } catch {
    /* not remembered: still used now */
  }
}
