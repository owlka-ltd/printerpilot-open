import { useState } from 'react'
import type { Arrived, MakeFlow } from './api'
import { Prepare, type MakeGo } from './Make'

/**
 * A model dropped on the window, already added to the Library by Rust (`outside.rs` / `desktop_shell.rs` ->
 * `make::import_in`, the same door as Make's "add a file from this computer"). This is Make's own Prepare flow opened on
 * what arrived: nothing is sliced until a button here is pressed, exactly as after the Make tab's own add.
 */
export default function Dropped({ arrived, onDone, onGo }: { arrived: Arrived; onDone: () => void; onGo: (to: MakeGo) => void }) {
  const [flow, setFlow] = useState<{ path: string; name: string; start: MakeFlow; askFits: boolean } | null>(
    arrived.flow && arrived.path ? { path: arrived.path, name: arrived.flow.name, start: arrived.flow, askFits: true } : null,
  )
  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Make
        </h1>
      </div>
      <div className="stack" data-testid="make-dropped">
        <div className="notice good pp-body">{arrived.addedLine}</div>
        {flow ? (
          <Prepare
            key={flow.start.session}
            path={flow.path}
            title={flow.name}
            start={flow.start}
            askFits={flow.askFits}
            onClose={onDone}
            onGo={onGo}
            onFlow={(f) => setFlow({ path: f.path, name: f.name, start: f, askFits: false })}
          />
        ) : (
          <button className="secondary" onClick={onDone}>
            Done
          </button>
        )}
      </div>
    </>
  )
}
