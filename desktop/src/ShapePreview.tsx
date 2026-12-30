// THE LIVE 3D VIEW of one shape, drawn with the app's own WebGL stage (`Viewer.tsx`'s `useStage` over `scene3d.ts`). It draws and
// decides nothing: Rust has measured the mesh, placed it, framed the camera and written every sentence under it.
//
// THE LAST GOOD MODEL STAYS. A refused setting ("a 20 mm hole leaves no wall") dims the model and puts the hub's sentence on top of
// it; the next good setting replaces it. A view that went empty every time a combination was impossible would flicker while you
// dragged through one.

import { useEffect, useRef, useState } from 'react'
import type { ShapeModel } from './api'
import { Canvas, useStage } from './Viewer'

export type PreviewState = 'working' | 'ready' | 'refused' | 'failed'

export function ShapePreview({
  model,
  reframe,
  state,
  message,
  words,
}: {
  model: ShapeModel | null
  /** Rust says the camera should be set again for this model. */
  reframe: boolean
  state: PreviewState
  /** The hub's sentence, for a refusal or a failure. */
  message: string | null
  words: { noWebgl: string; buildingPreview: string; resetView: string; views: string; showSizeBox: string; showWireframe: string }
}) {
  const host = useRef<HTMLDivElement | null>(null)
  const { stage, failed } = useStage(host)
  // The phone's three view controls (`ShapeViewerCard`): which of the four views, the size box, the wireframe. Rust wrote the cameras,
  // the box and the colour; this only remembers which are switched on.
  const [preset, setPreset] = useState('isometric')
  const [menu, setMenu] = useState(false)
  const [showBounds, setShowBounds] = useState(false)
  const [wireframe, setWireframe] = useState(false)

  useEffect(() => {
    if (!stage || !model) return
    if (reframe) {
      stage.setPlate(null, model.frame.camera.sceneRadius)
      stage.setCamera(model.frame.camera)
    }
    stage.setModel([model.part], model.frame.placement.holder, model.frame.placement.turn)
  }, [stage, model, reframe])

  // The box follows the model and the switch; the wireframe follows the switch and is kept for the next model.
  useEffect(() => {
    if (!stage) return
    stage.setSizeBox(showBounds && model ? model.sizeBox : null)
  }, [stage, model, showBounds])
  useEffect(() => {
    if (!stage) return
    stage.setWireframe(wireframe && model ? model.wireHex : null)
  }, [stage, model, wireframe])

  const refused = state === 'refused'
  return (
    <div className="shape-preview" data-testid="shape-preview" style={{ opacity: refused ? 0.85 : 1 }}>
      <Canvas
        hostRef={host}
        failed={failed}
        noWebgl={words.noWebgl}
        busy={!model && state === 'working' ? words.buildingPreview : null}
        overlay={
          <>
            {state === 'working' && model && <span className="spinner shape-preview-working" data-testid="shape-preview-working" />}
            {model && !failed && (
              <div className="shape-controls" data-testid="shape-controls">
                <button
                  className="secondary shape-round"
                  aria-label={words.views}
                  title={words.views}
                  aria-expanded={menu}
                  onClick={() => setMenu((m) => !m)}
                  data-testid="shape-views"
                >
                  ▣
                </button>
                {menu && (
                  <div className="shape-views-menu" role="menu" data-testid="shape-views-menu">
                    {model.views.map((v) => (
                      <button
                        key={v.id}
                        role="menuitemradio"
                        aria-checked={preset === v.id}
                        className="secondary"
                        onClick={() => {
                          stage?.setView(v.camera)
                          setPreset(v.id)
                          setMenu(false)
                        }}
                        data-testid={`shape-view-${v.id}`}
                      >
                        {preset === v.id ? '✓ ' : ''}
                        {v.title}
                      </button>
                    ))}
                  </div>
                )}
                <button
                  className="secondary shape-round"
                  aria-label={words.resetView}
                  title={words.resetView}
                  onClick={() => {
                    if (!stage) return
                    stage.setPlate(null, model.frame.camera.sceneRadius)
                    stage.setCamera(model.frame.camera)
                    setPreset('isometric')
                  }}
                  data-testid="shape-view-reset"
                >
                  ↺
                </button>
                <button
                  className="secondary shape-round"
                  aria-label={words.showSizeBox}
                  title={words.showSizeBox}
                  aria-pressed={showBounds}
                  onClick={() => setShowBounds((b) => !b)}
                  data-testid="shape-size-box"
                >
                  ⌗
                </button>
                <button
                  className="secondary shape-round"
                  aria-label={words.showWireframe}
                  title={words.showWireframe}
                  aria-pressed={wireframe}
                  onClick={() => setWireframe((w) => !w)}
                  data-testid="shape-wireframe"
                >
                  ▦
                </button>
              </div>
            )}
            {model && (
              <div className="shape-chips" data-testid="shape-size" aria-label={`Size ${model.sizeText}`}>
                {model.dims.map((d) => (
                  <span key={d.axis} className="shape-chip">
                    <span className="muted">{d.axis}</span> {d.text}
                  </span>
                ))}
                <span className="shape-chip muted">{model.volumeText}</span>
              </div>
            )}
            {refused && message && (
              <div className="shape-banner bad selectable" role="alert" data-testid="preview-refused">
                {message}
              </div>
            )}
            {state === 'failed' && message && (
              <div className="shape-banner selectable" role="alert" data-testid="preview-failed">
                {message}
              </div>
            )}
          </>
        }
      />
    </div>
  )
}
