// LIVE LAYERS and LAYERS OF A PRINT (review gap 4): the layer view of the G-code the hub keeps of a print, following the
// printer while it prints. The phone's `LiveLayersCard` (`Detail/PrinterPanels.swift`) and `LayerRequest`
// (`Viewer/LayerPreviewLogic.swift`), in behaviour:
//  * the hub is asked what it keeps of the print (`GET /v1/print-files`, a read that makes it keep a copy if it has none);
//  * while it is still getting the G-code the row stays and says so, asking again every 5 s;
//  * a print the hub keeps no layers of gets no row at all (a row that can only say "not available" is a dead end).
import { useEffect, useState } from 'react'
import { api, type ViewerSource } from './api'

export type KeptLayers = { state: 'kept'; path: string; name: string } | { state: 'coming'; sentence: string | null } | { state: 'none' }

const COMING = new Set(['queued', 'fetching', 'waiting'])
export const LAYERS_ASK_AGAIN_MS = 5000

/** The kept G-code in the hub's print-files answer: `gcode.state == "kept"` with its `path`. */
export function keptLayers(raw: unknown): KeptLayers {
  const g = raw && typeof raw === 'object' ? (raw as { gcode?: unknown }).gcode : null
  if (!g || typeof g !== 'object') return { state: 'none' }
  const { state, path, name, sentence } = g as { state?: unknown; path?: unknown; name?: unknown; sentence?: unknown }
  if (state === 'kept' && typeof path === 'string' && path) {
    return { state: 'kept', path, name: typeof name === 'string' && name ? name : path.split(/[\\/]/).pop() || path }
  }
  if (typeof state === 'string' && COMING.has(state)) return { state: 'coming', sentence: typeof sentence === 'string' ? sentence : null }
  return { state: 'none' }
}

/** What the viewer opens for kept layers: the G-code itself, so it lands on Layers, not the model. */
export const layersSource = (k: { path: string; name: string }): ViewerSource => ({ kind: 'path', path: k.path, name: k.name })

/** The "Live layers" row's second line (the phone's words). */
export function liveLayersLine(k: KeptLayers | null, layerText: string | null): string {
  if (!k || k.state === 'coming') return 'Getting the layers from the printer…'
  if (k.state === 'none') return 'This print’s layers are not available.'
  return layerText ? `${layerText} · the nozzle is where it is now` : 'See it build, layer by layer.'
}

/** Asks the hub what it keeps of a print, and again every 5 s while it is still getting the G-code. null until answered. */
export function useKeptLayers(printerId: string, file: string | null, startedAt: string | null, active: boolean): KeptLayers | null {
  const [k, setK] = useState<KeptLayers | null>(null)
  useEffect(() => {
    setK(null)
    if (!active || !file) return
    let alive = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const ask = async () => {
      const raw = await api.printFilesRead(printerId, file, startedAt).catch(() => null)
      if (!alive) return
      const got = keptLayers(raw)
      setK(got)
      if (got.state === 'coming') timer = setTimeout(ask, LAYERS_ASK_AGAIN_MS)
    }
    void ask()
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
    }
  }, [printerId, file, startedAt, active])
  return k
}
