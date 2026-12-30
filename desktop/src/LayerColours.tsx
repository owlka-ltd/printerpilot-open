// THE LAYER PREVIEW'S "COLOUR BY" PICKER AND ITS LEGEND, the screen's half. Which schemes exist, each one's rows, its scale, its
// heading and its footer are all Rust's (`viewer/schemes.rs`); this lists them and reports the taps. A legend row shows that
// group alone, as on the phone.
import type { ViewerLegendRow, ViewerScheme } from './api'

export function schemeById(schemes: ViewerScheme[], id: string): ViewerScheme | undefined {
  return schemes.find((s) => s.id === id) ?? schemes[0]
}

/** The rows the legend lists: a number scheme only the steps that have something drawn (highest first, as Rust sent them). */
export function visibleRows(s: ViewerScheme, drawn: ReadonlySet<number>): ViewerLegendRow[] {
  return s.onlyDrawn ? s.rows.filter((r) => drawn.has(r.key)) : s.rows
}

/** Every key a mesh can carry under this scheme, with its colour: the scheme's rows, "not given", and travel and wipe. */
export function colourMap(s: ViewerScheme, travel: ViewerLegendRow, wipe: ViewerLegendRow): Map<number, string> {
  const rows = [...s.rows, ...(s.gradient ? [s.gradient.noValue] : []), travel, wipe]
  return new Map(rows.map((r) => [r.key, r.hex]))
}

export function SchemePicker({ schemes, value, onPick }: { schemes: ViewerScheme[]; value: string; onPick: (id: string) => void }) {
  if (schemes.length < 2) return null
  // A few schemes sit side by side; Orca's nine are a menu, as on the phone.
  if (schemes.length <= 3) {
    return (
      <div className="viewer-segmented" role="group" aria-label="Colour by" data-testid="viewer-scheme-picker">
        {schemes.map((s) => (
          <button key={s.id} className="secondary" aria-pressed={value === s.id} onClick={() => onPick(s.id)}>
            {s.title}
          </button>
        ))}
      </div>
    )
  }
  return (
    <label className="pp-caption viewer-colour-by">
      <span className="pp-micro muted">COLOUR BY</span>
      <select value={value} onChange={(e) => onPick(e.target.value)} aria-label="Colour by" data-testid="viewer-scheme-picker">
        {schemes.map((s) => (
          <option key={s.id} value={s.id}>
            {s.title}
          </option>
        ))}
      </select>
    </label>
  )
}

export function Legend({
  scheme,
  drawn,
  only,
  onOnly,
  extra,
}: {
  scheme: ViewerScheme
  drawn: ReadonlySet<number>
  only: number | null
  onOnly: (key: number | null) => void
  /** Travel and wipe, when they are shown. */
  extra: ViewerLegendRow[]
}) {
  const g = scheme.gradient
  const row = (r: ViewerLegendRow) => (
    <button
      key={r.key}
      className="viewer-legend-row as-button"
      aria-pressed={only === r.key}
      onClick={() => onOnly(only === r.key ? null : r.key)}
      title={only === r.key ? 'Show everything' : 'Show this alone'}
      data-testid={`viewer-legend-${r.key}`}
    >
      <span className="viewer-dot" style={{ background: r.hex }} />
      <span className="pp-caption">{r.title}</span>
      <span className="pp-micro muted">
        {r.lengthText}
        {r.shareText && ` · ${r.shareText}`}
      </span>
    </button>
  )
  return (
    <div className="viewer-legend" data-testid="viewer-legend">
      <div className="pp-micro muted" data-testid="viewer-legend-heading">
        {scheme.heading}
      </div>
      {g && (
        <div className="viewer-scale" role="img" aria-label={g.barLabel} data-testid="viewer-scale">
          <div className="viewer-scale-bar" style={{ background: `linear-gradient(to right, ${g.stops.join(', ')})` }} />
          <div className="viewer-scale-ends pp-caption">
            <span data-testid="viewer-scale-low">{g.low}</span>
            <span data-testid="viewer-scale-high">{g.high}</span>
          </div>
        </div>
      )}
      {visibleRows(scheme, drawn).map(row)}
      {g && drawn.has(g.noValue.key) && row(g.noValue)}
      {extra.map(row)}
      <div className="pp-caption muted" data-testid="viewer-legend-footer">
        {scheme.footer}
      </div>
    </div>
  )
}
