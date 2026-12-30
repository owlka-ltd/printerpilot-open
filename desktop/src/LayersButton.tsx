// "LAYERS" ON A PRINT (review gap 4; the phone's job detail `SeeLayersButton`): the layer view of the G-code the hub keeps of
// this print, opened in the filament colour, following the printer while the print is running. Nothing while the hub keeps
// none (a button that can only say "not available" is a dead end); a line saying so while it is still getting it.
import { useState } from 'react'
import { createPortal } from 'react-dom'
import { layersSource, useKeptLayers } from './liveLayers'
import { ViewerSheet } from './Viewer'

export function PrintLayersButton({ printerId, file, startedAt, running }: { printerId: string; file: string; startedAt: string | null; running: boolean }) {
  const kept = useKeptLayers(printerId, file, startedAt, !!file)
  const [open, setOpen] = useState(false)
  if (!kept || kept.state === 'none') return null
  if (kept.state === 'coming') {
    return (
      <div className="pp-caption muted" data-testid="print-layers-coming">
        <span className="spinner" /> {kept.sentence ?? 'Getting the layers from the printer…'}
      </div>
    )
  }
  return (
    <>
      <button className="secondary" onClick={() => setOpen(true)} data-testid="print-layers">
        Layers
      </button>
      {open &&
        createPortal(
          <ViewerSheet
            source={layersSource(kept)}
            printerId={printerId}
            live={running ? { printerId, file } : null}
            firstScheme="filament"
            onClose={() => setOpen(false)}
          />,
          document.body,
        )}
    </>
  )
}
