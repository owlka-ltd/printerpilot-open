// WHICH MODEL A PICTURE IS A PICTURE OF (build 38): "a model render ALWAYS opens the interactive 3D viewer when the model can
// be found; a flat full-size picture is only for photos, camera frames, website pictures or when no model exists." The Mac half
// of the phone's ModelResolver, and the ONE place the rule lives: no screen decides this for itself.
//
// Order, as on the phone:
//   * a model file on this computer (3mf/stl path)      -> open it directly
//   * a print on a printer: the hub's linked model (`GET /v1/print-files` `source.path`), else the Library model of the
//     same file name when exactly one matches (`model_for_print`), else the picture
//   * a prepared job (adapt job)                        -> the model behind it
//   * no hint                                            -> the picture
// Pure: the two reads are injected, so a test drives every branch with no hub and no Tauri.
import type { ModelMatch, ViewerSource } from './api'

/** What a picture is a picture of. Absent (null) means nothing is known, which means the picture. */
export type ModelHint =
  | { kind: 'file'; path: string; name?: string }
  | { kind: 'print'; printerId: string; file: string; startedAt?: string | null }
  | { kind: 'adaptJob'; job: string; name: string }

export type Resolution =
  /** Open the 3D viewer on this. */
  | { kind: 'viewer'; source: ViewerSource; printerId: string | null }
  /** The hub is still getting the print's file from the printer; say so and ask again. */
  | { kind: 'fetching'; sentence: string }
  /** No model can be found: the flat picture. */
  | { kind: 'picture' }

export interface ResolverDeps {
  /** `GET /v1/print-files`, raw; null when the hub cannot say. */
  printFiles: (printerId: string, file: string, startedAt: string | null) => Promise<unknown>
  /** The Library match for a print's file name (and the hub's `library_id` link). */
  modelForPrint: (printerId: string, file: string) => Promise<ModelMatch>
}

/** Mirrors the Rust `viewer::is_model`: a model file, not a sliced `.gcode.3mf`. */
export function isModelPath(path: string): boolean {
  const p = path.toLowerCase()
  return (p.endsWith('.3mf') && !p.endsWith('.gcode.3mf')) || p.endsWith('.stl')
}

const fileName = (path: string) => path.split(/[\\/]/).pop() || path

/**
 * The hint a Picture address carries by itself, the way the phone's tile does: a `path` is a file, a `printerFile` is a
 * print on that printer. `print`, `printerJob`, `queued` and `address` name no file, so they carry none and the screen
 * that knows (printer, file name) passes one.
 */
export function hintFromAddress(a: {
  path?: string
  printerFile?: { printerId: string; path: string }
}): ModelHint | null {
  if (a.printerFile) return { kind: 'print', printerId: a.printerFile.printerId, file: a.printerFile.path }
  if (typeof a.path === 'string') return { kind: 'file', path: a.path }
  return null
}

const text = (v: unknown): string | null => (typeof v === 'string' && v.length > 0 ? v : null)

/** `source.path` and `source.name` out of the hub's print-files answer, or null. */
export function linkedSource(raw: unknown): { path: string; name: string | null } | null {
  const src = raw && typeof raw === 'object' ? (raw as { source?: unknown }).source : null
  if (!src || typeof src !== 'object') return null
  const path = text((src as { path?: unknown }).path)
  return path ? { path, name: text((src as { name?: unknown }).name) } : null
}

export async function resolveModel(hint: ModelHint | null, deps: ResolverDeps): Promise<Resolution> {
  if (!hint) return { kind: 'picture' }
  switch (hint.kind) {
    case 'file':
      return isModelPath(hint.path)
        ? { kind: 'viewer', source: { kind: 'path', path: hint.path, name: hint.name ?? fileName(hint.path) }, printerId: null }
        : { kind: 'picture' }
    case 'adaptJob':
      return { kind: 'viewer', source: { kind: 'adaptJob', job: hint.job, name: hint.name }, printerId: null }
    case 'print': {
      const plate = { printerId: hint.printerId, file: hint.file, ...(hint.startedAt ? { startedAt: hint.startedAt } : {}) }
      const via = (path: string, name: string): Resolution => ({
        kind: 'viewer',
        source: { kind: 'path', path, name, plate },
        printerId: hint.printerId,
      })
      const linked = linkedSource(await deps.printFiles(hint.printerId, hint.file, hint.startedAt ?? null).catch(() => null))
      if (linked && isModelPath(linked.path)) return via(linked.path, linked.name ?? fileName(linked.path))
      const m = await deps.modelForPrint(hint.printerId, hint.file).catch(() => null)
      if (m?.kind === 'one' && m.model.path && !m.model.problem) return via(m.model.path, m.model.name)
      if (m?.kind === 'fetching') return { kind: 'fetching', sentence: m.sentence }
      return { kind: 'picture' }
    }
  }
}
