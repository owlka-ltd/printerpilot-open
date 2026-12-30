// FILAMENT (mac-04 left column; phone-04). Each printer gets the reel card (levels, weigh a reel, add a reel) and spools.
// In a run-out pause a printer with one nozzle and a LOAD_FILAMENT macro also gets the load itself (RunoutLoad.tsx),
// above the reels.
import { useEffect, useState } from 'react'
import { api, type AmsView, type CatalogCommand, type CommandCatalog, type FilamentView, type MaterialSwatch, type PaletteColour, type PrinterCard } from '../api'
import Filament from '../Filament'
import RunoutLoad, { runoutLoadLine } from './RunoutLoad'

export default function FilamentSection({
  printerId,
  card,
  stateKey,
  materials,
  palette = [],
  ams,
  expectState = '',
  runoutPause,
}: {
  printerId: string
  card: PrinterCard | null
  stateKey: string
  materials: MaterialSwatch[]
  /** Wave 3: the colour popover's 24 colours, the AMS humidity lines, and the state the screen shows (sent with a colour change). */
  palette?: PaletteColour[]
  ams?: AmsView
  expectState?: string
  /** Paused because the filament ran out (the hub's paused_runout card). */
  runoutPause: boolean
}) {
  const [catalog, setCatalog] = useState<string[] | null>(null)
  const [reels, setReels] = useState<FilamentView | null>(null)
  useEffect(() => {
    let live = true
    api
      .panelGet<CommandCatalog>(printerId, 'catalog')
      .then((r) => live && setCatalog(r.ok && r.body ? r.body.commands.map((c: CatalogCommand) => c.name.toUpperCase()) : null))
      .catch(() => {})
    api
      .printerFilament(printerId)
      .then((v) => live && setReels(v))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [printerId, stateKey])

  const loadLine = runoutLoadLine(catalog, materials.length, runoutPause)
  return (
    <div data-testid="filament-section">
      {loadLine && <RunoutLoad printerId={printerId} stateKey={stateKey} line={loadLine} />}
      <Filament printerId={printerId} printerName={card?.name ?? ''} stateKey={card?.state_label ?? stateKey} materials={materials} palette={palette} ams={ams} expectState={expectState || stateKey} />
      {materials.length === 0 && !reels && <div className="rd-card rd-cap">This printer does not report what is loaded.</div>}
    </div>
  )
}
