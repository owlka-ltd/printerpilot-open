// The Undo for a queued job removed in one tap (queueUndo.ts): one line per job still inside its Undo window.
import { undoRemove, usePendingRemovals } from './queueUndo'

export function QueueUndoBar() {
  const removing = usePendingRemovals()
  if (removing.length === 0) return null
  return (
    <div className="stack" style={{ marginBottom: 12 }} data-testid="queue-undo-bar">
      {removing.map((r) => (
        <div key={r.id} className="notice pp-body row" role="status" style={{ justifyContent: 'space-between', alignItems: 'center' }} data-testid={`queue-removed-${r.id}`}>
          <span className="selectable">Removed {r.name} from the queue.</span>
          <button className="secondary" onClick={() => undoRemove(r.id)} data-testid={`queue-undo-${r.id}`}>
            Undo
          </button>
        </div>
      ))}
    </div>
  )
}
