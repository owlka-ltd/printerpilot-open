// Copy the phone's Montserrat fonts into public/fonts for the desktop build. Plain node, not `mkdir -p && cp`, so the
// same `npm run app:build` works on a Windows build host as on a Mac (cmd.exe has neither command).
import { copyFileSync, mkdirSync, readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const desktop = join(dirname(fileURLToPath(import.meta.url)), '..')
const from = join(desktop, '..', 'PrinterPilot', 'Resources', 'Fonts')
const to = join(desktop, 'public', 'fonts')
const fonts = readdirSync(from).filter((f) => /^Montserrat-.*\.ttf$/.test(f))
if (fonts.length === 0) {
  console.error(`No Montserrat fonts in ${from}; the app would fall back to the system font.`)
  process.exit(1)
}
mkdirSync(to, { recursive: true })
for (const f of fonts) copyFileSync(join(from, f), join(to, f))
console.log(`copied ${fonts.length} fonts to ${to}`)
