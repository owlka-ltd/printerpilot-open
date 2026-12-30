// FILES ON A PRINTER: SEARCH AND SORT (review gap 13; the phone's `FilesModel.visible`). Pins the four sorts, the
// case-blind name search, that a search shows every match (not the first few), and the no-match line with its Clear.
// MUTATIONS at the bottom.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PrinterFileRow } from '../api'

const row = (name: string, sizeBytes: number, modifiedAt: number): PrinterFileRow => ({ path: `gcodes/${name}`, name, detail: '', modifiedText: '', sizeBytes, modifiedAt, layers: null })
const rows = [
  row('Corkscrew tree x6.gcode', 3_000_000, 300),
  row('benchy.gcode', 9_000_000, 100),
  row('Air vent clip.gcode', 1_000_000, 200),
  ...Array.from({ length: 12 }, (_, i) => row(`spare part ${i + 2}.gcode`, 10 + i, 1 + i)),
]

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd === 'printer_files') return { canStart: false, canQueue: false, canDelete: false, note: null, rows }
    if (cmd === 'printer_recent_jobs') return { heading: '', rows: [], canReprint: false, reprintButton: '' }
    if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
    return null
  },
}))

import { visibleFiles } from '../printerFilesView'
import { PrinterFiles } from '../StartScreen'

afterEach(cleanup)

const names = (r: PrinterFileRow[]) => r.map((x) => x.name)

describe('the phone’s four sorts and its search', () => {
  it('Newest first, Oldest first, Name and Largest first', () => {
    const three = rows.slice(0, 3)
    expect(names(visibleFiles(three, '', 'newest'))).toEqual(['Corkscrew tree x6.gcode', 'Air vent clip.gcode', 'benchy.gcode'])
    expect(names(visibleFiles(three, '', 'oldest'))).toEqual(['benchy.gcode', 'Air vent clip.gcode', 'Corkscrew tree x6.gcode'])
    expect(names(visibleFiles(three, '', 'name'))).toEqual(['Air vent clip.gcode', 'benchy.gcode', 'Corkscrew tree x6.gcode'])
    expect(names(visibleFiles(three, '', 'size'))).toEqual(['benchy.gcode', 'Corkscrew tree x6.gcode', 'Air vent clip.gcode'])
  })
  it('a name search ignores case and keeps the sort', () => {
    expect(names(visibleFiles(rows, 'TREE', 'newest'))).toEqual(['Corkscrew tree x6.gcode'])
    expect(visibleFiles(rows, 'spare', 'size')[0].name).toBe('spare part 13.gcode')
  })
})

describe('the files panel', () => {
  it('searching shows every match and sorting reorders the list', async () => {
    render(<PrinterFiles printerId="sv08" onStart={() => {}} />)
    const search = await screen.findByTestId('printer-files-search')
    fireEvent.change(search, { target: { value: 'spare' } })
    await waitFor(() => expect(screen.getAllByTestId(/^printer-file-open-/)).toHaveLength(12))
    fireEvent.change(search, { target: { value: '' } })
    fireEvent.change(screen.getByTestId('printer-files-sort'), { target: { value: 'size' } })
    expect(screen.getAllByTestId(/^printer-file-open-/)[0].textContent).toBe('benchy.gcode')
  })
  it('a search with no match says so and offers to clear it', async () => {
    render(<PrinterFiles printerId="sv08" onStart={() => {}} />)
    fireEvent.change(await screen.findByTestId('printer-files-search'), { target: { value: 'dragon' } })
    expect(screen.getByTestId('printer-files-nomatch').textContent).toContain('No file on this printer has “dragon” in its name.')
    fireEvent.click(screen.getByText('Clear the search'))
    expect(screen.getAllByTestId(/^printer-file-open-/).length).toBeGreaterThan(0)
  })
})

// MUTATIONS (each run red, then restored): the `name` sort compared case-sensitively ('benchy' after 'Corkscrew'); the
// search left case-sensitive; `rows` sliced to FILES_PREVIEW while searching (12 matches cut to the preview).
