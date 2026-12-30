// @vitest-environment node
import { EventEmitter } from 'node:events'
import { expect, test, vi } from 'vitest'
// @ts-expect-error -- the sweep's harness is plain JavaScript with no types
import { dropChrome } from '../../sweep/lib.mjs'

const fakeChrome = () => {
  const c = Object.assign(new EventEmitter(), { exitCode: null, signalCode: null, kill: vi.fn() })
  c.kill.mockImplementation(() => setTimeout(() => c.emit('exit'), 20))
  return c
}

test('a profile that cannot be removed does not crash the sweep, and is said', async () => {
  const log = vi.spyOn(console, 'log').mockImplementation(() => {})
  const busy = () => {
    throw Object.assign(new Error('directory not empty'), { code: 'ENOTEMPTY' })
  }
  await expect(dropChrome(fakeChrome(), '/tmp/x', busy)).resolves.toBeUndefined()
  expect(log).toHaveBeenCalledWith(expect.stringContaining('ENOTEMPTY'))
})

test('the profile is removed only after Chrome has gone', async () => {
  const chrome = fakeChrome()
  let exited = false
  chrome.once('exit', () => (exited = true))
  let goneFirst = false
  await dropChrome(chrome, '/tmp/x', () => (goneFirst = exited))
  expect(goneFirst).toBe(true)
})
