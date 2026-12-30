// The Plate section of the slice screen: which plate of a project, arrange, auto-orient, turn, tip, size and copies.
//
// It mirrors the phone's `SlicePlateSection`. NOTHING HERE SLICES: a control changes what the Slice button will ask for and
// nothing else, and left alone the slice is exactly what it always was. Every word, every range, and WHEN THE PLATE PICKER IS
// SHOWN is decided in Rust (`slice_plate.rs`); this file draws the view it is given and hands each change back.
//
// No brim control lives here: brim is one more setting, in "All settings", and the customer's.

import { useState } from 'react'
import type { PlateView } from './api'

export default function SlicePlate({
  view,
  onSet,
  onReset,
}: {
  view: PlateView
  /** `field` is an id the view names (a toggle's or a stepper's, or `plate`). */
  onSet: (field: string, value: number) => void
  onReset: () => void
}) {
  // Starts folded: the section is one line until the customer wants it.
  const [open, setOpen] = useState(false)
  return (
    <div className="slice-plate" data-testid="slice-plate">
      <h3 className="group-heading">{view.title}</h3>
      <div className="card slice-plate-card">
        <button
          type="button"
          className="slice-plate-head"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          data-testid="slice-plate-open"
        >
          <span>
            <span className="pp-body-medium" data-testid="slice-plate-summary">
              {view.summary}
            </span>
            <br />
            <span className="pp-caption muted">{open ? view.hintOpen : view.hintClosed}</span>
          </span>
          <span aria-hidden="true">{open ? '▴' : '▾'}</span>
        </button>

        {open && (
          <div className="slice-plate-controls" data-testid="slice-plate-controls">
            {view.picker && (
              <div className="slice-plate-row">
                <label className="row-between">
                  <span className="pp-body">{view.picker.title}</span>
                  <select
                    value={view.picker.value}
                    aria-label={view.picker.title}
                    data-testid="slice-plate-picker"
                    onChange={(e) => onSet('plate', Number(e.target.value))}
                  >
                    {view.picker.options.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="pp-caption muted selectable" data-testid="slice-plate-picker-note">
                  {view.picker.note}
                </div>
              </div>
            )}
            {view.toggles.map((t) => (
              <div key={t.id} className="slice-plate-row">
                <label className="slice-plate-toggle">
                  <input
                    type="checkbox"
                    checked={t.on}
                    disabled={t.disabled}
                    data-testid={`slice-plate-${t.id}`}
                    onChange={(e) => onSet(t.id, e.target.checked ? 1 : 0)}
                  />
                  <span className="pp-body">{t.title}</span>
                </label>
                <div className="pp-caption muted">{t.note}</div>
              </div>
            ))}
            {view.steppers.map((s) => (
              <div key={s.id} className="row-between slice-plate-row" data-testid={`slice-plate-${s.id}`}>
                <span className="pp-body">{s.title}</span>
                <span className="slice-plate-stepper">
                  <button
                    type="button"
                    className="secondary"
                    aria-label={`Less ${s.title}`}
                    disabled={s.value <= s.min}
                    onClick={() => onSet(s.id, s.value - s.step)}
                    data-testid={`slice-plate-${s.id}-less`}
                  >
                    {'−'}
                  </button>
                  <span className="pp-body-medium slice-plate-value" data-testid={`slice-plate-${s.id}-value`}>
                    {s.text}
                  </span>
                  <button
                    type="button"
                    className="secondary"
                    aria-label={`More ${s.title}`}
                    disabled={s.value >= s.max}
                    onClick={() => onSet(s.id, s.value + s.step)}
                    data-testid={`slice-plate-${s.id}-more`}
                  >
                    +
                  </button>
                </span>
              </div>
            ))}
            {view.copiesNote && (
              <div className="pp-caption muted selectable" data-testid="slice-plate-copies-note">
                {view.copiesNote}
              </div>
            )}
            {view.reset && (
              <button type="button" className="secondary" onClick={onReset} data-testid="slice-plate-reset">
                {view.reset}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
