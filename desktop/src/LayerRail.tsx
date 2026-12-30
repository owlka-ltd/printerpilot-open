// THE LAYER PREVIEW'S TWO-HANDLED RAIL, the screen's half. The phone's rail has two handles, so a RANGE of layers can be looked
// at (or one layer alone), not only "everything up to here". Where the handles may go, the words and the cut are Rust's
// (`viewer.rs` `rail`, command `viewer_rail`); this draws two vertical sliders on top of each other and says what it is told.
//
// The top handle is the upper slider, drawn last so it is the one a click lands on when both sit at the same layer; drag it up to
// uncover the lower one. With "This layer only" on, the lower handle is the top one and is switched off.

export interface RailProps {
  count: number
  low: number
  layer: number
  single: boolean
  /** The two-line readout of the top layer: its number over its Z. */
  top: string
  bottom: string
  lowLabel: string
  highLabel: string
  /** Both handles' wanted places; Rust corrects them (the bottom handle cannot pass the top one). */
  onChange: (low: number, layer: number) => void
}

export function LayerRail({ count, low, layer, single, top, bottom, lowLabel, highLabel, onChange }: RailProps) {
  const max = Math.max(1, count)
  return (
    <div className="viewer-rail" data-testid="viewer-rail">
      <div className="viewer-readout">
        <div className="pp-body-medium" data-testid="viewer-rail-top">
          {top}
        </div>
        <div className="pp-micro muted">{bottom}</div>
      </div>
      <div className="viewer-rail-pair">
        <input
          type="range"
          className="viewer-slider viewer-slider-low"
          min={1}
          max={max}
          value={Math.min(low, max)}
          disabled={single}
          onChange={(e) => onChange(Number(e.target.value), layer)}
          aria-label={lowLabel}
          data-testid="viewer-layer-low"
        />
        <input
          type="range"
          className="viewer-slider viewer-slider-high"
          min={1}
          max={max}
          value={Math.min(layer, max)}
          onChange={(e) => onChange(low, Number(e.target.value))}
          aria-label={highLabel}
          data-testid="viewer-layer-slider"
        />
      </div>
    </div>
  )
}
