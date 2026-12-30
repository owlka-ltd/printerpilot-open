// "All settings": every Orca setting for the chosen printer and presets, grouped the way Orca's own dialog groups them, with
// the customer's changes marked against the preset. Opened from the Slice screen; the phone's `SlicerSettingsView`.
//
// This file renders and nothing else. Pages, groups, names, units, the words for a choice, which values are changed, what a
// value may be, and every request body are decided in Rust (`slicer_settings.rs`). The customer's changes are held by the
// Slice screen (so they survive closing this and are the very ones the Slice button sends) and are handed to Rust with every
// call; Rust checks them and returns the cleaned set.
//
// WHAT SENDS WHAT. Opening reads the settings list and what the presets hold, once. Searching, filtering and editing send
// NOTHING to the hub: the two Rust calls they make check the values in memory. The only writes on this screen are the Save
// button's click and the Rename / Delete buttons of the saved presets (all three change the hub's own list of presets and
// nothing else; Delete asks first). Slicing is the Slice screen's button, not this one's. A setting is only
// ever sent because the customer changed it: nothing here adds a brim, turns anything on or slices on its own.

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type SavedPreset,
  type SavedPresetRow,
  type SavedPresets,
  type SettingControl,
  type SettingEdits,
  type SettingRow,
  type SettingsFor,
  type SettingsQuery,
  type SlicerSettingsView,
} from './api'

const START_QUERY: SettingsQuery = { text: '', level: 'all', changedOnly: false, editableOnly: false, open: null }

/** One setting's control. The values are kept as typed; Rust takes or refuses each change and says why. */
function Control({
  row,
  control,
  onChange,
  problem,
}: {
  row: SettingRow
  control: SettingControl
  onChange: (values: string[]) => void
  problem: string | null
}) {
  const [draft, setDraft] = useState<string[]>(control.values)
  const set = (i: number, v: string) => {
    const next = draft.map((d, j) => (j === i ? v : d))
    setDraft(next)
    onChange(next)
  }
  return (
    <div className="ss-edit" data-testid={`ss-edit-${row.key}`}>
      {control.noValueNote && <div className="pp-caption muted selectable">{control.noValueNote}</div>}
      {control.hint && <div className="pp-caption muted selectable">{control.hint}</div>}
      {control.multiNote && <div className="pp-caption muted">{control.multiNote}</div>}
      {draft.map((v, i) => {
        const id = `${row.key}-${i}`
        const label = draft.length > 1 ? `${row.title}, value ${i + 1}` : row.title
        if (control.kind === 'choice') {
          return (
            <select key={i} aria-label={label} value={v} data-testid={`ss-control-${id}`} onChange={(e) => set(i, e.target.value)}>
              {control.choices.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.name}
                </option>
              ))}
            </select>
          )
        }
        if (control.kind === 'switch') {
          return (
            <label key={i} className="ss-unit">
              <input type="checkbox" aria-label={label} checked={v === '1'} data-testid={`ss-control-${id}`} onChange={(e) => set(i, e.target.checked ? '1' : '0')} />
              <span className="pp-body">{v === '1' ? 'On' : 'Off'}</span>
            </label>
          )
        }
        if (control.multiline) {
          return <textarea key={i} aria-label={label} value={v} data-testid={`ss-control-${id}`} onChange={(e) => set(i, e.target.value)} />
        }
        return (
          <div key={i} className="ss-unit">
            <input type="text" aria-label={label} value={v} spellCheck={false} data-testid={`ss-control-${id}`} onChange={(e) => set(i, e.target.value)} />
            {control.unit && <span className="pp-caption muted">{control.unit}</span>}
          </div>
        )
      })}
      {control.rangeNote && <div className="pp-caption muted">{control.rangeNote}</div>}
      {control.nullableNote && <div className="pp-caption muted">{control.nullableNote}</div>}
      {problem && (
        <div className="pp-caption-semi queue-problem selectable" role="alert" data-testid={`ss-problem-${row.key}`}>
          {problem}
        </div>
      )}
    </div>
  )
}

/** One setting's row and its editor. Also the Objects screen's (`SliceObjects.tsx`), which words the reset button for an object. */
export function Row({
  row,
  open,
  epoch,
  problem,
  onToggle,
  onChange,
  onReset,
  resetLabel = "Back to the preset's value",
}: {
  resetLabel?: string
  row: SettingRow
  open: boolean
  epoch: number
  problem: string | null
  onToggle: () => void
  onChange: (values: string[]) => void
  onReset: () => void
}) {
  const c = row.control
  const directSwitch = c?.kind === 'switch' && c.values.length === 1
  return (
    <div className={`ss-row${row.changed ? ' changed' : ''}`} data-testid={`ss-row-${row.key}`}>
      {directSwitch && c ? (
        <label className="ss-row-head">
          <span>
            <span className="pp-body-medium">{row.title}</span>
            {row.changed && <span className="pill" style={{ marginLeft: 6 }}>Changed</span>}
            <br />
            <span className="ss-key">{row.key}</span>
          </span>
          <input
            type="checkbox"
            aria-label={row.title}
            checked={c.values[0] === '1'}
            data-testid={`ss-switch-${row.key}`}
            onChange={(e) => onChange([e.target.checked ? '1' : '0'])}
          />
        </label>
      ) : (
        <button className="ss-row-head" aria-expanded={open} onClick={onToggle} data-testid={`ss-open-${row.key}`}>
          <span>
            <span className="pp-body-medium">{row.title}</span>
            {row.changed && <span className="pill" style={{ marginLeft: 6 }}>Changed</span>}
            {row.viewOnly && <span className="pill outcome" style={{ marginLeft: 6 }}>View only</span>}
            <br />
            <span className="ss-key">{row.key}</span>
          </span>
          <span className="pp-caption-semi ss-value" data-testid={`ss-value-${row.key}`}>
            {row.valueText}
            {row.changed && row.was && <span className="muted"> · was {row.was}</span>}
          </span>
        </button>
      )}
      {directSwitch && problem && (
        <div className="pp-caption-semi queue-problem selectable" role="alert" data-testid={`ss-problem-${row.key}`}>
          {problem}
        </div>
      )}
      {row.warning && <div className="pp-caption tone-warning selectable">{row.warning}</div>}
      {open && !directSwitch && (
        <>
          {c && <Control key={`${row.key}-${epoch}`} row={row} control={c} onChange={onChange} problem={problem} />}
          {row.viewOnly && (
            <div className="pp-caption muted selectable" data-testid={`ss-why-${row.key}`}>
              {row.viewOnly}
            </div>
          )}
          {row.presetText && <div className="pp-caption muted">{row.presetText}</div>}
          {row.changed && (
            <button className="secondary" onClick={onReset} data-testid={`ss-reset-${row.key}`}>
              {resetLabel}
            </button>
          )}
        </>
      )}
    </div>
  )
}

export default function SlicerSettings({
  target,
  edits,
  onEdits,
  onClose,
  activePreset,
  onSaved,
}: {
  target: SettingsFor
  edits: SettingEdits
  onEdits: (e: SettingEdits) => void
  onClose: () => void
  /** The saved preset that was chosen, if one was: Save can then update it instead of making a new one. */
  activePreset: { id: string; name: string } | null
  onSaved: (p: SavedPreset) => void
}) {
  const [query, setQuery] = useState<SettingsQuery>(START_QUERY)
  const [view, setView] = useState<SlicerSettingsView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [openKey, setOpenKey] = useState<string | null>(null)
  const [problems, setProblems] = useState<Record<string, string>>({})
  const [epoch, setEpoch] = useState(0)
  const [name, setName] = useState(activePreset?.name ?? '')
  const [saving, setSaving] = useState(false)
  const [askingReset, setAskingReset] = useState(false)
  const [saveNote, setSaveNote] = useState<{ ok: boolean; text: string } | null>(null)
  // The customer's saved presets for this printer, with Rename and Delete. One request at a time: `working` is the ref that
  // stops a double click (state would not change until the next render), `busy` is what the buttons show.
  const [saved, setSaved] = useState<SavedPresets | null>(null)
  const [renaming, setRenaming] = useState<{ row: SavedPresetRow; text: string } | null>(null)
  const [deleting, setDeleting] = useState<SavedPresetRow | null>(null)
  const [busy, setBusy] = useState(false)
  const working = useRef(false)
  const [savedNote, setSavedNote] = useState<{ ok: boolean; text: string } | null>(null)
  // An answer to an older look must not overwrite a newer one.
  const asked = useRef(0)
  const refresh = useRef(false)

  const look = useCallback(() => {
    const n = ++asked.current
    const again = refresh.current
    refresh.current = false
    return api
      .slicerSettingsView(target, query, edits, again)
      .then((v) => {
        if (n !== asked.current) return
        setView(v)
        setError(null)
        // Rust dropped a change that no longer fits these presets: take its cleaned set, so what is shown is what is sent.
        if (JSON.stringify(v.edits) !== JSON.stringify(edits)) onEdits(v.edits)
      })
      .catch((e) => n === asked.current && setError(message(e)))
  }, [target, query, edits, onEdits])

  useEffect(() => {
    void look()
  }, [look])

  const printerId = target.printerId
  const loadSaved = useCallback(() => {
    api
      .slicerMyPresets(printerId)
      .then(setSaved)
      .catch(() => setSaved(null))
  }, [printerId])
  useEffect(() => {
    loadSaved()
  }, [loadSaved])

  /** Rename or delete, one at a time. Whatever the hub answers, its list (or its words) is what is shown after. */
  const manage = (call: () => Promise<{ note: string; saved: SavedPresets }>) => {
    if (working.current) return
    working.current = true
    setBusy(true)
    setSavedNote(null)
    call()
      .then((r) => {
        setSaved(r.saved)
        setSavedNote({ ok: true, text: r.note })
        setRenaming(null)
        setDeleting(null)
      })
      .catch((e) => {
        setSavedNote({ ok: false, text: message(e) })
        // A refused rename keeps its box open with what the customer typed, so they fix the name instead of retyping it.
        setDeleting(null)
        loadSaved() // a refusal such as "not there any more" means the list on screen is out of date
      })
      .finally(() => {
        working.current = false
        setBusy(false)
      })
  }

  const change = (key: string, values: string[]) => {
    api
      .slicerSettingsSet(target, key, values, edits)
      .then((r) => {
        setProblems((p) => {
          const next = { ...p }
          if (r.problem) next[key] = r.problem
          else delete next[key]
          return next
        })
        if (!r.problem) onEdits(r.edits)
      })
      .catch((e) => setProblems((p) => ({ ...p, [key]: message(e) })))
  }

  const reset = (key: string | null) => {
    api
      .slicerSettingsReset(key, edits)
      .then((e) => {
        setProblems({})
        setEpoch((n) => n + 1)
        onEdits(e)
      })
      .catch((e) => setError(message(e)))
  }

  const save = (replaceId: string | null) => {
    if (saving) return
    setSaving(true)
    setSaveNote(null)
    api
      .slicerMyPresetSave(target, edits, name, replaceId)
      .then((p) => {
        setSaveNote({ ok: true, text: p.text })
        onSaved(p)
        loadSaved()
      })
      .catch((e) => setSaveNote({ ok: false, text: message(e) }))
      .finally(() => setSaving(false))
  }

  if (error && !view) {
    return (
      <div className="ss" data-testid="ss">
        <div className="notice bad pp-body selectable" role="alert" data-testid="ss-error">
          {error}
        </div>
        <div className="toolbar">
          <button
            className="secondary"
            data-testid="ss-retry"
            onClick={() => {
              refresh.current = true
              void look()
            }}
          >
            Try again
          </button>
          <button className="secondary" onClick={onClose}>
            Back
          </button>
        </div>
      </div>
    )
  }
  if (!view) {
    return (
      <div className="muted pp-body" data-testid="ss-loading">
        <span className="spinner" /> Asking your Mac what each setting is…
      </div>
    )
  }

  const editable = (r: SettingRow) => (
    <Row
      key={r.key}
      row={r}
      open={openKey === r.key}
      epoch={epoch}
      problem={problems[r.key] ?? null}
      onToggle={() => setOpenKey(openKey === r.key ? null : r.key)}
      onChange={(v) => change(r.key, v)}
      onReset={() => reset(r.key)}
    />
  )

  return (
    <div className="ss" data-testid="ss">
      <div className="row-between">
        <h3 className="group-heading" style={{ margin: 0 }}>
          {view.title}
        </h3>
        <button className="secondary" onClick={onClose} data-testid="ss-done">
          Done
        </button>
      </div>
      <div className="pp-caption muted selectable" data-testid="ss-summary">
        {view.summary}
      </div>

      {view.banners.map((b, i) => (
        <div key={i} className={`notice${b.tone === 'bad' ? ' bad' : ''} pp-caption selectable`} data-testid="ss-banner">
          {b.text}
          {b.tone === 'bad' && (
            <div>
              <button
                className="secondary"
                style={{ marginTop: 6 }}
                data-testid="ss-retry"
                onClick={() => {
                  refresh.current = true
                  void look()
                }}
              >
                Try again
              </button>
            </div>
          )}
        </div>
      ))}
      {view.dropped && (
        <div className="notice pp-caption selectable" data-testid="ss-dropped">
          {view.dropped}
        </div>
      )}

      {!view.filtering && view.highlights.length > 0 && (
        <div>
          <div className="pp-caption-semi muted" style={{ marginBottom: 6 }}>
            The basics. Click one to change it.
          </div>
          <div className="ss-chips">
            {view.highlights.map((h) => (
              <button
                key={h.key}
                className={`ss-chip${h.changed ? ' changed' : ''}`}
                data-testid={`ss-chip-${h.key}`}
                onClick={() => {
                  setQuery({ ...START_QUERY, text: h.key })
                  setOpenKey(h.key)
                }}
              >
                <span className="pp-caption muted">
                  {h.label}
                  {h.changed && ' · CHANGED'}
                </span>
                <span className="pp-body-medium">{h.value}</span>
                {h.was && <span className="pp-caption muted">was {h.was}</span>}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="ss-bar">
        <input
          type="search"
          placeholder="Search every setting"
          aria-label="Search every setting"
          value={query.text}
          data-testid="ss-search"
          onChange={(e) => setQuery({ ...query, text: e.target.value })}
        />
        <select aria-label="Level" value={query.level} data-testid="ss-level" onChange={(e) => setQuery({ ...query, level: e.target.value as SettingsQuery['level'] })}>
          <option value="all">All levels</option>
          <option value="simple">Simple</option>
          <option value="advanced">Advanced</option>
          <option value="expert">Expert</option>
        </select>
        <label className="pp-caption">
          <input type="checkbox" checked={query.changedOnly} data-testid="ss-changed-only" onChange={(e) => setQuery({ ...query, changedOnly: e.target.checked })} />{' '}
          Only what I changed{view.changedCount > 0 ? ` (${view.changedCount})` : ''}
        </label>
        <label className="pp-caption">
          <input type="checkbox" checked={query.editableOnly} data-testid="ss-editable-only" onChange={(e) => setQuery({ ...query, editableOnly: e.target.checked })} />{' '}
          Only what I can change
        </label>
      </div>
      <div className="row-between">
        <span className="pp-caption muted" data-testid="ss-changed-text">
          {view.matchText ? `${view.matchText} · ` : ''}
          {view.changedText}
        </span>
        {view.changedCount > 0 && !askingReset && (
          <button className="secondary" onClick={() => setAskingReset(true)} data-testid="ss-reset-all">
            Reset all
          </button>
        )}
      </div>
      {/* RESET ALL ASKS FIRST (docs/ACTIONS.md mac.slicersettings.edit): it throws away every change he made here at once. */}
      {view.changedCount > 0 && askingReset && (
        <div className="notice pp-body" role="alertdialog" data-testid="ss-reset-all-ask">
          <div>
            Put all {view.changedCount} changed setting{view.changedCount === 1 ? '' : 's'} back to the preset? Your changes here are lost.
          </div>
          <div className="row" style={{ gap: 8, marginTop: 8 }}>
            <button
              className="primary"
              onClick={() => {
                setAskingReset(false)
                reset(null)
              }}
              data-testid="ss-reset-all-yes"
            >
              Reset all
            </button>
            <button className="secondary" onClick={() => setAskingReset(false)} data-testid="ss-reset-all-no">
              Keep them
            </button>
          </div>
        </div>
      )}

      {view.changedCount > 0 && (
        <div className="card detail-card ss-save" data-testid="ss-save">
          <div className="pp-headline">Save these changes</div>
          <div className="pp-caption muted">
            Keeps them as a named preset for this printer, so you can choose them next time. Nothing is sliced by saving.
          </div>
          <input
            type="text"
            aria-label="Preset name"
            placeholder="Name, like Alex PETG strong"
            value={name}
            maxLength={80}
            data-testid="ss-save-name"
            onChange={(e) => setName(e.target.value)}
          />
          <div className="toolbar">
            <button className="primary" disabled={saving} onClick={() => save(null)} data-testid="ss-save-new">
              {saving ? 'Saving…' : 'Save as a new preset'}
            </button>
            {activePreset && (
              <button className="secondary" disabled={saving} onClick={() => save(activePreset.id)} data-testid="ss-save-update">
                Update “{activePreset.name}”
              </button>
            )}
          </div>
          {saveNote && (
            <div className={`pp-caption${saveNote.ok ? '' : '-semi queue-problem'} selectable`} role={saveNote.ok ? 'status' : 'alert'} data-testid="ss-save-note">
              {saveNote.text}
            </div>
          )}
        </div>
      )}

      <div className="card detail-card ss-saved" data-testid="ss-saved">
        <div className="pp-headline">Saved presets</div>
        {saved?.problem && (
          <div className="pp-caption muted selectable" data-testid="ss-saved-problem">
            {saved.problem}
          </div>
        )}
        {saved && !saved.problem && saved.presets.length === 0 && (
          <div className="pp-caption muted" data-testid="ss-saved-none">
            {saved.noneText}
          </div>
        )}
        {saved?.presets.map((p) => (
          <div key={p.id} className="ss-saved-row" data-testid={`ss-saved-${p.id}`}>
            <div>
              <div className="pp-body-medium">{p.name}</div>
              <div className="pp-caption muted">{p.summary}</div>
            </div>
            <div className="toolbar">
              <button className="secondary" disabled={busy} data-testid={`ss-saved-rename-${p.id}`} onClick={() => setRenaming({ row: p, text: p.name })}>
                {saved.words.renameButton}
              </button>
              <button className="secondary" disabled={busy} data-testid={`ss-saved-delete-${p.id}`} onClick={() => setDeleting(p)}>
                {saved.words.deleteButton}
              </button>
            </div>
          </div>
        ))}
        {saved && renaming && (
          <div className="notice pp-body" role="dialog" aria-label={saved.words.renameTitle} data-testid="ss-rename">
            <div className="pp-headline">{saved.words.renameTitle}</div>
            <input
              type="text"
              aria-label={saved.words.nameLabel}
              placeholder={saved.words.nameLabel}
              value={renaming.text}
              data-testid="ss-rename-name"
              onChange={(e) => setRenaming({ ...renaming, text: e.target.value })}
            />
            <div className="toolbar">
              <button className="secondary" disabled={busy} data-testid="ss-rename-no" onClick={() => setRenaming(null)}>
                {saved.words.renameNo}
              </button>
              <button
                className="primary"
                disabled={busy}
                data-testid="ss-rename-yes"
                onClick={() => {
                  const r = renaming
                  manage(() => api.slicerMyPresetRename(printerId, r.row.id, r.text))
                }}
              >
                {saved.words.renameYes}
              </button>
            </div>
          </div>
        )}
        {deleting && (
          <div className="notice pp-body" role="alertdialog" aria-label={deleting.deleteConfirm.title} data-testid="ss-delete-ask">
            <div className="pp-headline">{deleting.deleteConfirm.title}</div>
            <div className="pp-caption">{deleting.deleteConfirm.body}</div>
            <div className="toolbar">
              <button className="secondary" disabled={busy} data-testid="ss-delete-no" onClick={() => setDeleting(null)}>
                {deleting.deleteConfirm.no}
              </button>
              <button
                className="secondary danger"
                disabled={busy}
                data-testid="ss-delete-yes"
                onClick={() => {
                  const d = deleting
                  manage(() => api.slicerMyPresetDelete(printerId, d.id, d.name, true))
                }}
              >
                {deleting.deleteConfirm.yes}
              </button>
            </div>
          </div>
        )}
        {savedNote && (
          <div className={`pp-caption${savedNote.ok ? '' : '-semi queue-problem'} selectable`} role={savedNote.ok ? 'status' : 'alert'} data-testid="ss-saved-note">
            {savedNote.text}
          </div>
        )}
      </div>

      {view.empty && (
        <div className="card detail-card" data-testid="ss-empty">
          <div className="pp-body">{view.empty}</div>
          <button className="secondary" style={{ marginTop: 8 }} onClick={() => setQuery(START_QUERY)}>
            Clear search and filters
          </button>
        </div>
      )}
      {view.truncated && (
        <div className="pp-caption muted" data-testid="ss-truncated">
          {view.truncated}
        </div>
      )}

      <div className="stack">
        {view.sections.map((s) => (
          <div key={s.id} className="card detail-card ss-section" data-testid={`ss-section-${s.id}`}>
            {view.filtering ? (
              <div className="ss-section-head">
                <span className="pp-headline">{s.title}</span>
                <span className="pp-caption muted">{s.count}</span>
              </div>
            ) : (
              <button
                className="ss-row-head"
                aria-expanded={s.open}
                data-testid={`ss-page-${s.id}`}
                onClick={() => setQuery({ ...query, open: s.open ? null : s.id })}
              >
                <span className="pp-headline">{s.title}</span>
                <span className="pp-caption muted">
                  {s.changed > 0 && <span className="pill" style={{ marginRight: 6 }}>{s.changed} changed</span>}
                  {s.count}
                </span>
              </button>
            )}
            {s.open &&
              s.groups.map((g) => (
                <div key={g.id || 'none'}>
                  {g.title && <div className="pp-caption-semi muted ss-group-title">{g.title}</div>}
                  {g.rows.map(editable)}
                </div>
              ))}
          </div>
        ))}
      </div>
    </div>
  )
}
