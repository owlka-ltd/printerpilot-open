// Drag a printer's tile onto another to put it higher or lower. One shared order, kept on the hub (printerOrder.ts).
import { useRef, useState, type ReactNode } from 'react'
import { idFromPayload, movePrinter, payloadOf, usePrinterOrder } from './printerOrder'

/** The printer being dragged right now (a drag's data cannot be read while it is over a target, so it is kept here). */
let dragging: string | null = null

/** Wraps one printer's tile. ONLY the grip at its top right starts a reorder; the tile is a place to drop another printer. So
 *  the timeline scrub, the camera, Pause / Stop / Light and every click inside the tile are never taken for a drag. `shown` is
 *  the order on screen right now, so the drop is worked out against what he sees. */
export function ReorderTile({ id, shown, children, testId }: { id: string; shown: string[]; children: ReactNode; testId?: string }) {
  const [over, setOver] = useState(false)
  const [lifted, setLifted] = useState(false)
  const tile = useRef<HTMLDivElement>(null)
  return (
    <div
      ref={tile}
      className={`reorder-tile${over ? ' drop-target' : ''}${lifted ? ' lifted' : ''}`}
      data-testid={testId ?? 'reorder-tile'}
      data-printer-id={id}
      onDragOver={(e) => {
        if (dragging && dragging !== id) {
          e.preventDefault()
          e.dataTransfer.dropEffect = 'move'
          setOver(true)
        }
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        setOver(false)
        const dragged = idFromPayload(e.dataTransfer.getData('text/plain'))
        if (!dragged) return
        e.preventDefault()
        movePrinter(shown, dragged, id)
      }}
    >
      <span
        className="reorder-grip"
        role="img"
        aria-label="Drag to move this printer"
        title="Drag to move this printer"
        draggable
        data-testid={`reorder-grip:${id}`}
        onDragStart={(e) => {
          dragging = id
          e.dataTransfer.effectAllowed = 'move'
          e.dataTransfer.setData('text/plain', payloadOf(id))
          if (tile.current && e.dataTransfer.setDragImage) e.dataTransfer.setDragImage(tile.current, 24, 24)
          setLifted(true)
        }}
        onDragEnd={() => {
          dragging = null
          setLifted(false)
          setOver(false)
        }}
      >
        ⠿
      </span>
      {children}
    </div>
  )
}

/** Said when the new order could not be saved to the hub. Draws nothing otherwise. */
export function PrinterOrderNotice() {
  const { problem, retry } = usePrinterOrder()
  if (!problem) return null
  return (
    <div className="notice bad pp-body" role="alert" data-testid="printer-order-problem" style={{ marginBottom: 12 }}>
      {problem}{' '}
      <button className="secondary" onClick={retry} data-testid="printer-order-retry">
        Try again
      </button>
    </div>
  )
}
