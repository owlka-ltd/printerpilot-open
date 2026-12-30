// The scanner behind ios-parity.test.ts: what the iPhone app has (screens, hub routes, printer actions) and what the
// desktop's Rust can already reach. Test-only; it reads the source tree from disk with node's fs and never runs in the app.
//
// THREAT MODEL: accidents. A new phone screen, route or action landing with nobody deciding what the desktop does
// about it. Not evasion: a determined author can always write a misleading row.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, sep } from 'node:path'

/** desktop/ -> the repo root. */
export const DESKTOP = join(__dirname, '..', '..')
export const REPO = join(DESKTOP, '..')

function walk(dir: string, ext: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, ext, out)
    else if (p.endsWith(ext)) out.push(p)
  }
  return out
}

/** Forward slashes whatever the OS, so the manifest's keys are the same on Windows. */
const posix = (p: string) => p.split(sep).join('/')

/** A Swift file is a screen when it declares a SwiftUI view: `struct X: View {` (or `View,` with more conformances). */
export function isSwiftScreen(text: string): boolean {
  return /\bstruct\s+\w+(?:<[^>]*>)?\s*:\s*(?:[\w.]+\s*,\s*)*View\s*[,{]/.test(text)
}

export function iosScreens(): string[] {
  const root = join(REPO, 'PrinterPilot', 'Features')
  return walk(root, '.swift')
    .filter((f) => isSwiftScreen(readText(f)))
    .map((f) => posix(relative(root, f)))
    .sort()
}

/** Replace each Swift interpolation `\( ... )` (parentheses balanced) with `{}`. */
function swiftInterpolationsToBraces(s: string): string {
  let out = ''
  for (let i = 0; i < s.length; i++) {
    if (s[i] === '\\' && s[i + 1] === '(') {
      let depth = 0
      let j = i + 1
      for (; j < s.length; j++) {
        if (s[j] === '(') depth++
        else if (s[j] === ')' && --depth === 0) break
      }
      out += '{}'
      i = j
    } else out += s[i]
  }
  return out
}

/** One spelling for a route, whichever language built it: placeholders become `{}`, no query, no trailing slash. */
export function normaliseRoute(s: string): string {
  return swiftInterpolationsToBraces(s).replace(/\{[^}]*\}/g, '{}').split('?')[0].replace(/\/+$/, '')
}

/** Swift string literals that start with /v1/, read with the interpolations intact. */
export function swiftRoutesIn(text: string): string[] {
  const out: string[] = []
  const re = /"\/v1\//g
  let m: RegExpExecArray | null
  while ((m = re.exec(text))) {
    let i = m.index + 1
    let lit = ''
    let depth = 0
    for (; i < text.length; i++) {
      const c = text[i]
      if (depth === 0 && c === '"') break
      if (c === '\\' && text[i + 1] === '(') {
        depth++
        lit += '\\('
        i++
        continue
      }
      if (depth > 0 && c === '(') depth++
      if (depth > 0 && c === ')') depth--
      lit += c
    }
    out.push(normaliseRoute(lit))
  }
  return out
}

export function iosRoutes(): string[] {
  const routes = new Set<string>()
  for (const f of walk(join(REPO, 'PrinterPilot', 'Hub'), '.swift')) for (const r of swiftRoutesIn(readText(f))) if (r !== '/v1') routes.add(r)
  return [...routes].sort()
}

/** Only the code that ships. A file declared `#[cfg(test)] mod x;` is a test file wherever it lives (tests.rs,
 * wire_contract.rs), so is a file `include!`d from inside a test block (end_to_end.rs), fakes are dropped by name, and inline `#[cfg(test)] mod x { ... }` blocks are cut,
 * so a route that only a test spells cannot count as the desktop reaching it. */
export function productionRust(): { file: string; text: string }[] {
  const root = join(DESKTOP, 'src-tauri', 'src')
  const all = walk(root, '.rs').map((f) => ({ file: posix(relative(root, f)), raw: readText(f) }))
  const testFiles = new Set<string>()
  for (const { file, raw } of all) {
    const stem = file.replace(/\.rs$/, '')
    const dir = /(^|\/)(lib|main|mod)$/.test(stem) ? stem.replace(/(^|\/)(lib|main|mod)$/, '') : stem
    for (const m of raw.matchAll(/#\[cfg\(test\)\]\s*(?:pub\s+)?mod\s+(\w+)\s*;/g)) {
      const base = dir ? `${dir}/${m[1]}` : m[1]
      testFiles.add(`${base}.rs`)
      testFiles.add(`${base}/mod.rs`)
    }
    // `include!("x/end_to_end.rs")` inside a test block pulls that file into the tests: it is a test file too.
    const here = file.includes('/') ? file.slice(0, file.lastIndexOf('/') + 1) : ''
    for (const block of raw.match(TEST_BLOCK) ?? [])
      for (const m of block.matchAll(/include!\(\s*"([^"]+\.rs)"\s*\)/g)) testFiles.add(`${here}${m[1]}`)
  }
  return all
    .filter(({ file }) => !testFiles.has(file) && !/(^|\/)fake\.rs$/.test(file))
    .map(({ file, raw }) => ({ file, text: withoutTestModules(raw) }))
}

/** Drop each inline `#[cfg(test)] mod name { ... }`. rustfmt closes a top-level module with a `}` alone at column 0, so
 * the block runs to the first such line; a `mod name;` (its own file) is left alone because the file filter has it. */
const TEST_BLOCK = /#\[cfg\(test\)\]\s*(?:pub\s+)?mod\s+\w+\s*\{[\s\S]*?\n\}[ \t]*(?=\n|$)/g
/** A Windows checkout may carry CRLF line endings; every reader sees LF so the patterns above mean the same thing. */
export const readText = (f: string) => readFileSync(f, 'utf8').replace(/\r\n/g, '\n')
export function withoutTestModules(text: string): string {
  return text.replace(TEST_BLOCK, '')
}

/** Every /v1/ route a production Rust string literal spells, normalised. */
export function desktopRoutes(rust: { text: string }[]): Set<string> {
  const out = new Set<string>()
  for (const { text } of rust)
    for (const m of text.matchAll(/"((?:[^"\\]|\\.)*)"/g))
      for (const piece of m[1].split(/\s+/)) {
        const at = piece.indexOf('/v1/')
        if (at >= 0) out.add(normaliseRoute(piece.slice(at)))
      }
  return out
}

/** The hub's command vocabulary, read from the hub itself (`executor.py` `ACTIONS = (...)`). */
export function hubActions(): string[] {
  const text = readText(join(REPO, 'hub', 'printerpilot_hub', 'executor.py'))
  const m = text.match(/^ACTIONS\s*=\s*\(([\s\S]*?)\)/m)
  if (!m) throw new Error('executor.py has no ACTIONS tuple; the parity scan cannot read the hub vocabulary')
  return [...m[1].matchAll(/"([a-z_]+)"/g)].map((x) => x[1])
}

/** The actions the desktop can SEND: an arm of `ControlRequest::wire()` (`("pause", json!(...))` in controls.rs), a panels ACTIONS entry,
 * or a literal first argument to `request_body`. A bare word elsewhere ("home" in a settings label) does not count. */
export function desktopActions(rust: { file: string; text: string }[]): Set<string> {
  const out = new Set<string>()
  for (const { file, text } of rust) {
    if (file === 'controls.rs') for (const m of text.matchAll(/\(\s*"([a-z_]+)"\s*,\s*json!/g)) out.add(m[1])
    for (const m of text.matchAll(/request_body\(\s*"([a-z_]+)"/g)) out.add(m[1])
    const consts = text.match(/pub const ACTIONS:\s*\[&str;\s*\d+\]\s*=\s*\[([^\]]*)\]/)
    if (consts && file === 'panels.rs') for (const m of consts[1].matchAll(/"([a-z_]+)"/g)) out.add(m[1])
  }
  return out
}
