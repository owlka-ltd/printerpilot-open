import { describe, expect, it } from 'vitest'
import { commandsIn } from '../sweep/commandLog.mjs'

const row = (effect: string, extra: object = {}) => JSON.stringify({ printer: 'bambu-h3c', kind: 'mqtt', effect, ...extra })

describe('the sweep’s "nothing was sent to a printer" checks', () => {
  it('do not count the hub asking a Bambu printer for its status', () => {
    expect(commandsIn(`${row('pushall')}\n${row('pushall')}\n`)).toEqual([])
  })

  it('still catch a real command, and everything else that is not that one read', () => {
    const log = [row('pushall'), row('bed target 65'), row('refused pause: not signed'), row('get_version'), row('recorded'),
      JSON.stringify({ printer: 'sv08-max', kind: 'gcode', line: 'PAUSE', effect: 'paused' })].join('\n')
    expect(commandsIn(log).map((c) => c.effect)).toEqual(['bed target 65', 'refused pause: not signed', 'get_version', 'recorded', 'paused'])
  })
})
