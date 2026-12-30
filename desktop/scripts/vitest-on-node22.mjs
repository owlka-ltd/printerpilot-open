// Runs the desktop screen tests on Node 22, whatever `node` is on this machine.
//
// WHY: the Windows CI job runs Node 22, and a test that leaked a saved page between tests through jsdom's localStorage
// failed there for days while passing on the Mac, because the Mac's newer Node gives localStorage no setItem and so never
// exercised that path (sites.test.tsx, fixed in #270). Same Node, same tests, same answer.
//
// Which Node 22: $PP_NODE22 if set, else this Node if it is already 22, else Homebrew's keg-only node@22 (Mac), else a
// plain refusal that says what to install. Arguments are passed through to `vitest run`.
import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const desktop = join(dirname(fileURLToPath(import.meta.url)), '..')
const major = (v) => Number(String(v).replace(/^v/, '').split('.')[0])
const candidates = [
  process.env.PP_NODE22,
  major(process.versions.node) === 22 ? process.execPath : null,
  '/opt/homebrew/opt/node@22/bin/node',
  '/usr/local/opt/node@22/bin/node',
].filter(Boolean)
const node22 = candidates.find((p) => existsSync(p) && major(spawnSync(p, ['--version']).stdout?.toString() ?? '') === 22)
if (!node22) {
  console.error('The desktop tests run on Node 22, as CI does. Install it (Mac: brew install node@22) or set PP_NODE22 to a Node 22 binary.')
  process.exit(2)
}
const vitest = join(desktop, 'node_modules', 'vitest', 'vitest.mjs')
const r = spawnSync(node22, [vitest, 'run', ...process.argv.slice(2)], { cwd: desktop, stdio: 'inherit' })
process.exit(r.status ?? 1)
