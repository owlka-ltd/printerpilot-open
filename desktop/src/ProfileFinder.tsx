// "Find a filament profile": search every filament profile OrcaSlicer ships (every brand, not only the printer's own) and add one
// to My presets. The Mac twin of the phone's finder in My presets.
//
// This file renders and nothing else: every sentence and figure is Rust's (`profile_finder.rs`) from the hub's answer. Searching
// is a read and runs from the Search button or Enter, never per keystroke. Import is ONE write, to the hub's own presets file,
// from the row's own button; a row the hub says cannot be imported has no button, and its notes say why.
import { useState } from 'react'
import { api, message, type ProfileFinderView, type ProfileImported } from './api'

export default function ProfileFinder({
  printerId,
  printerName,
  onImported,
  onClose,
}: {
  printerId: string
  printerName: string
  /** A preset was made: the slice screen reads My presets again. */
  onImported: () => void
  onClose: () => void
}) {
  const [query, setQuery] = useState('')
  const [view, setView] = useState<ProfileFinderView | null>(null)
  const [searching, setSearching] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [importing, setImporting] = useState<string | null>(null)
  const [done, setDone] = useState<{ profile: string; result: ProfileImported } | null>(null)
  const [importProblem, setImportProblem] = useState<{ profile: string; text: string } | null>(null)

  const search = () => {
    if (!query.trim() || searching) return
    setSearching(true)
    setProblem(null)
    api
      .filamentProfilesSearch(query, printerId)
      .then(setView)
      .catch((e) => setProblem(message(e)))
      .finally(() => setSearching(false))
  }
  const take = (profile: string, vendor: string | null) => {
    if (importing) return
    setImporting(profile)
    setImportProblem(null)
    api
      .filamentProfileImport(printerId, printerName, profile, vendor)
      .then((result) => {
        setDone({ profile, result })
        onImported()
      })
      .catch((e) => setImportProblem({ profile, text: message(e) }))
      .finally(() => setImporting(null))
  }

  return (
    <div className="slice-setup" data-testid="profile-finder">
      <button className="secondary" onClick={onClose} style={{ alignSelf: 'start' }}>
        ‹ Slice
      </button>
      <h2 className="pp-title" style={{ margin: '8px 0 0' }}>
        Find a filament profile
      </h2>
      <div className="pp-caption muted">
        Every filament profile OrcaSlicer ships, from every brand, read on your Mac. Nothing is fetched from the internet.
      </div>
      <form
        style={{ display: 'flex', gap: 8 }}
        onSubmit={(e) => {
          e.preventDefault()
          search()
        }}
      >
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="A brand, a material or a name, like polymaker pla pro"
          aria-label="Search filament profiles"
          style={{ flex: 1 }}
          data-testid="profile-finder-query"
        />
        <button className="primary" type="submit" disabled={!query.trim() || searching} data-testid="profile-finder-search">
          {searching ? 'Searching…' : 'Search'}
        </button>
      </form>
      {problem && (
        <div className="notice bad pp-caption selectable" role="alert">
          {problem}
        </div>
      )}
      {view && <div className="pp-caption muted" data-testid="profile-finder-found">{view.found}</div>}
      {view?.note && <div className="pp-caption muted selectable">{view.note}</div>}
      {view?.empty && <div className="pp-caption muted">{view.empty}</div>}
      <div className="stack">
        {view?.results.map((h) => (
          <div key={`${h.vendor}/${h.profile}`} className="card detail-card" data-testid={`profile-hit-${h.profile}`}>
            <div className="row-between">
              <span>
                <span className="pp-body-medium selectable">{h.name}</span>
                <br />
                <span className="pp-caption muted">{h.subtitle}</span>
              </span>
              {h.canImport && (
                <button className="secondary" disabled={importing !== null} onClick={() => take(h.profile, h.vendor)} data-testid={`profile-import-${h.profile}`}>
                  {importing === h.profile ? 'Importing…' : done?.profile === h.profile ? 'Import again' : 'Import'}
                </button>
              )}
            </div>
            {h.nozzle && <div className="pp-caption">{h.nozzle}</div>}
            {h.bed.map((b, i) => (
              <div key={i} className="pp-caption">
                {b}
              </div>
            ))}
            {h.materialFacts && <div className="pp-caption muted">{h.materialFacts}</div>}
            {h.fit && <div className={h.fits ? 'pp-caption' : 'pp-caption tone-warning'}>{h.fit}</div>}
            {h.notes.map((n, i) => (
              <div key={i} className="pp-caption muted selectable">
                {n}
              </div>
            ))}
            {h.also && <div className="pp-micro muted">{h.also}</div>}
            {importProblem?.profile === h.profile && (
              <div className="notice bad pp-caption selectable" role="alert">
                {importProblem.text}
              </div>
            )}
            {done?.profile === h.profile && (
              <div className="notice good" data-testid={`profile-imported-${h.profile}`}>
                <div className="pp-caption-semi">
                  {done.result.title}: {done.result.name}
                </div>
                {done.result.basedOn && <div className="pp-caption muted">{done.result.basedOn}</div>}
                {done.result.copied.length > 0 && <div className="pp-caption-semi">Copied</div>}
                {done.result.copied.map((l, i) => (
                  <div key={`c${i}`} className="pp-caption selectable">{l}</div>
                ))}
                {done.result.adapted.length > 0 && <div className="pp-caption-semi">Changed for this printer</div>}
                {done.result.adapted.map((l, i) => (
                  <div key={`a${i}`} className="pp-caption selectable">{l}</div>
                ))}
                {done.result.kept.length > 0 && <div className="pp-caption-semi">Kept from this printer’s own profile</div>}
                {done.result.kept.map((l, i) => (
                  <div key={`k${i}`} className="pp-caption selectable">{l}</div>
                ))}
                {done.result.notes.map((n, i) => (
                  <div key={`n${i}`} className="pp-caption selectable">{n}</div>
                ))}
                <div className="pp-caption muted">{done.result.whereText}</div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
