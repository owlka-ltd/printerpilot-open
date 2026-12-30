// Shared set-up for the screen tests (vite.config.ts `setupFiles`).
//
// Testing Library waits 1 s by default for `findBy*` and `waitFor`. On the hosted Windows runner (run 40000788868) a
// Make-screen test took 1,024 ms to show its sentence and failed on that clock alone. Five seconds changes how long a
// test waits, never what it accepts: a screen that is wrong is still wrong, it just says so later.
import { configure } from '@testing-library/react'

configure({ asyncUtilTimeout: 5000 })

// THE SCREEN TESTS RUN ON NODE 22, as the Windows CI job does. A newer Node gives jsdom's localStorage no setItem, so a
// test can pass here and fail there for a reason the Mac never exercises (sites.test.tsx until #270). `npm test` finds
// Node 22 itself (scripts/vitest-on-node22.mjs); a bare `npx vitest` on another Node stops here and says so.
const nodeMajor = Number(process.versions.node.split('.')[0])
if (nodeMajor !== 22) {
  throw new Error(`The desktop screen tests run on Node 22 (this is ${process.versions.node}). Run \`npm test\`, which finds it.`)
}
