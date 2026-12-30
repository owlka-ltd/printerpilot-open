// FILES ON A PRINTER: search and sort (review gap 13), the phone's `FilesModel.visible` (`Files/FilesView.swift`): the name
// contains the words, case ignored; four sorts, Newest first by default.
import type { PrinterFileRow } from './api'

export type FileSort = 'newest' | 'oldest' | 'name' | 'size'
export const FILE_SORTS: { id: FileSort; label: string }[] = [
  { id: 'newest', label: 'Newest first' },
  { id: 'oldest', label: 'Oldest first' },
  { id: 'name', label: 'Name' },
  { id: 'size', label: 'Largest first' },
]

export function visibleFiles(rows: PrinterFileRow[], search: string, sort: FileSort): PrinterFileRow[] {
  const q = search.trim().toLocaleLowerCase()
  const out = q ? rows.filter((r) => r.name.toLocaleLowerCase().includes(q)) : [...rows]
  switch (sort) {
    case 'newest':
      return out.sort((a, b) => b.modifiedAt - a.modifiedAt)
    case 'oldest':
      return out.sort((a, b) => a.modifiedAt - b.modifiedAt)
    case 'name':
      return out.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base', numeric: true }))
    case 'size':
      return out.sort((a, b) => b.sizeBytes - a.sizeBytes)
  }
}
