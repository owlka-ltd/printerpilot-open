// ONE APP FOR MAC AND WINDOWS, SO ITS OWN WORDS MUST BE TRUE ON BOTH. The hub always runs on a Mac, so the hub is "your
// Mac" on every computer this app runs on. The computer the app is running on is "this computer": on a Windows PC, or on
// a second Mac reached through the relay, "this Mac" is false. Sentences the hub sends are the hub's own words (the same
// ones the phone shows) and are not in this source, so they are not checked here.
import { readdirSync, statSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import { describe, expect, it } from 'vitest'
import { DESKTOP, productionRust, readText } from './iosParityScan'

/** Phrases that describe the computer running the app as a Mac. */
const MAC_ONLY = /\bthis Mac\b|\bThe Mac app\b|\bthe Mac app\b/

/** A copy of a hub sentence kept word for word (the comment above it says so); the hub, not the app, owns the wording. */
const HUB_WORDS = new Set(['chat.rs:ATTACHMENT_PROMISE'])

function tsSources(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) {
      if (name !== '__tests__') tsSources(p, out)
    } else if (/\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name)) out.push(p)
  }
  return out
}

/** Lines that are code or text, not comments. */
const notComment = (line: string) => !/^\s*(\/\/|\/\*|\*|#)/.test(line)

export function offenders(files: { file: string; text: string }[]): string[] {
  const out: string[] = []
  for (const { file, text } of files)
    text.split('\n').forEach((line, i) => {
      if (!notComment(line) || !MAC_ONLY.test(line)) return
      const konst = line.match(/const\s+([A-Z_]+)/)?.[1]
      if (konst && HUB_WORDS.has(`${file}:${konst}`)) return
      out.push(`${file}:${i + 1}: ${line.trim().slice(0, 120)}`)
    })
  return out
}

describe("the app's own words are true on a Windows PC", () => {
  it('the guard catches the phrase, and skips comments', () => {
    expect(offenders([{ file: 'a.rs', text: 'pub const X: &str = "Stays on this Mac.";' }])).toHaveLength(1)
    expect(offenders([{ file: 'a.tsx', text: '<p>The Mac app has no browser</p>' }])).toHaveLength(1)
    expect(offenders([{ file: 'a.rs', text: '// written on this Mac' }])).toEqual([])
    expect(offenders([{ file: 'a.rs', text: 'pub const Y: &str = "Kept on your Mac.";' }])).toEqual([])
  })
  it('no screen or Rust sentence calls the computer the app runs on "this Mac"', () => {
    const ts = tsSources(join(DESKTOP, 'src')).map((f) => ({ file: relative(DESKTOP, f).split(sep).join('/'), text: readText(f) }))
    expect(offenders([...ts, ...productionRust()])).toEqual([])
  })
})
