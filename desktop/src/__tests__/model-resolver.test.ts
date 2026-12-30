// Which model a picture is a picture of: the ONE rule (modelResolver.ts), driven with no hub and no Tauri.
import { describe, expect, it, vi } from 'vitest'
import type { ModelChoice, ModelMatch } from '../api'
import { hintFromAddress, isModelPath, resolveModel, type ResolverDeps } from '../modelResolver'

const lib: ModelChoice = { id: 'm1', name: 'Dragon', format: '3MF', detail: '', problem: null, path: '/lib/Dragon.3mf' }
const deps = (files: unknown, match: ModelMatch = { kind: 'unsure', sentence: 'x' }): ResolverDeps & { files: ReturnType<typeof vi.fn>; match: ReturnType<typeof vi.fn> } => {
  const f = vi.fn(async () => files)
  const m = vi.fn(async () => match)
  return { printFiles: f, modelForPrint: m, files: f, match: m }
}
const print = { kind: 'print' as const, printerId: 'u1', file: 'Dragon.gcode', startedAt: '2026-10-22T10:00:00Z' }

describe('a model file on this computer', () => {
  // MUTATION: make isModelPath accept .gcode, or reject .stl -> red.
  it('opens a 3mf or stl directly, and never a sliced .gcode.3mf or a gcode', async () => {
    const d = deps(null)
    for (const p of ['/a/b.3mf', '/a/b.STL']) {
      expect(await resolveModel({ kind: 'file', path: p }, d)).toMatchObject({ kind: 'viewer', source: { kind: 'path', path: p }, printerId: null })
    }
    expect(await resolveModel({ kind: 'file', path: '/a/b.gcode.3mf' }, d)).toEqual({ kind: 'picture' })
    expect(await resolveModel({ kind: 'file', path: '/a/b.gcode' }, d)).toEqual({ kind: 'picture' })
    expect(isModelPath('x.3mf')).toBe(true)
    expect(d.files).not.toHaveBeenCalled()
  })
})

describe('a print on a printer', () => {
  // MUTATION: swap the two lookups (Library first) -> red.
  it('uses the model the hub linked, and asks about that print with its start time', async () => {
    const d = deps({ source: { path: '/m/linked.3mf', name: 'linked' } }, { kind: 'one', model: lib })
    const r = await resolveModel(print, d)
    expect(r).toEqual({
      kind: 'viewer',
      printerId: 'u1',
      source: { kind: 'path', path: '/m/linked.3mf', name: 'linked', plate: { printerId: 'u1', file: 'Dragon.gcode', startedAt: '2026-10-22T10:00:00Z' } },
    })
    expect(d.files).toHaveBeenCalledWith('u1', 'Dragon.gcode', '2026-10-22T10:00:00Z')
    expect(d.match).not.toHaveBeenCalled()
  })
  // MUTATION: delete the modelForPrint fallback -> red.
  it('else the Library model of the same name, still carrying the plate to ask about', async () => {
    const r = await resolveModel(print, deps({ source: null }, { kind: 'one', model: lib }))
    expect(r).toMatchObject({ kind: 'viewer', source: { kind: 'path', path: '/lib/Dragon.3mf', plate: { printerId: 'u1' } } })
  })
  it('a hub that cannot say (error) falls to the Library, and to the picture when that finds nothing', async () => {
    const broken: ResolverDeps = { printFiles: async () => { throw new Error('404') }, modelForPrint: async () => ({ kind: 'unsure', sentence: 'no' }) }
    expect(await resolveModel(print, broken)).toEqual({ kind: 'picture' })
  })
  it('a Library model with a problem or no path is not opened', async () => {
    expect(await resolveModel(print, deps(null, { kind: 'one', model: { ...lib, problem: 'unreadable' } }))).toEqual({ kind: 'picture' })
    expect(await resolveModel(print, deps(null, { kind: 'one', model: { ...lib, path: '' } }))).toEqual({ kind: 'picture' })
  })
  it('a linked path that is not a model (gcode) is ignored', async () => {
    expect(await resolveModel(print, deps({ source: { path: '/m/x.gcode' } }))).toEqual({ kind: 'picture' })
  })
  it('says so while the hub is still getting the print file', async () => {
    expect(await resolveModel(print, deps(null, { kind: 'fetching', sentence: 'Getting it.' }))).toEqual({ kind: 'fetching', sentence: 'Getting it.' })
  })
})

describe('a prepared job and no hint', () => {
  it('opens the model behind the job', async () => {
    expect(await resolveModel({ kind: 'adaptJob', job: 'j1', name: 'n' }, deps(null))).toMatchObject({ kind: 'viewer', source: { kind: 'adaptJob', job: 'j1' } })
  })
  it('no hint is the picture', async () => {
    expect(await resolveModel(null, deps(null))).toEqual({ kind: 'picture' })
  })
})

describe('the hint a Picture address carries by itself', () => {
  // MUTATION: map `queued`/`address` to something -> red; drop the printerFile branch -> red.
  it('path is a file, printerFile is a print, the rest carry none', () => {
    expect(hintFromAddress({ path: '/a.3mf' })).toEqual({ kind: 'file', path: '/a.3mf' })
    expect(hintFromAddress({ printerFile: { printerId: 'u1', path: 'a.gcode' } })).toEqual({ kind: 'print', printerId: 'u1', file: 'a.gcode' })
    expect(hintFromAddress({})).toBeNull()
  })
})
