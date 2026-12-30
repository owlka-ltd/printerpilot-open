// The PrinterPilot folder: rename a file, and move it to the Trash (the phone's long-press menu). Every word and body is Rust's
// (`folderedit.rs`, pinned there); this pins what the screen does with it: nothing is sent before the press, the question is asked
// first, and the hub's own sentence is what is shown.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: any }
let calls: Call[] = []
let rows: any[] = []
let renameAnswer: any
let trashAnswer: any

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any = {}) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'files':
        return { countText: `${rows.length} files in your PrinterPilot folder`, folderPath: '/p', truncated: false, rows }
      case 'printers':
        return []
      case 'folder_rename_sheet':
        return {
          start: args.name.replace(/\.[^.]+$/, ''),
          note: 'This renames the file in your PrinterPilot folder. The .3mf ending is kept for you.',
          maxLength: 200,
          tooLong: "That's longer than your Mac will take. Keep it under 200 characters.",
          saveButton: 'Save',
        }
      case 'folder_can_rename': {
        const t = String(args.typed).trim()
        return t.length > 0 && t !== String(args.current).replace(/\.[^.]+$/, '') && t.length <= 200
      }
      case 'folder_trash_question':
        return {
          title: `Delete ${args.name}?`,
          body: "It goes to your Mac's Trash, so you can put it back from there if you change your mind.",
          yes: 'Move to Trash',
          no: 'Keep it',
        }
      case 'folder_rename_file':
        return renameAnswer
      case 'folder_trash_file':
        return trashAnswer
      case 'print_plan':
        return { suggested: [] }
      default:
        return null
    }
  },
}))

import Files from '../Files'

const row = (name: string, over: any = {}) => ({ path: `/p/${name}`, name, detail: '1 MB', kind: null, kindWord: null, hasThumbnail: false, readyToPrint: false, canSlice: false, ...over })
const writes = () => calls.filter((c) => c.cmd === 'folder_rename_file' || c.cmd === 'folder_trash_file')

beforeEach(() => {
  calls = []
  rows = [row('Robin.3mf')]
  renameAnswer = { name: 'Robin big.3mf', path: '/p/Robin big.3mf', kind: 'done', words: 'Renamed to Robin big.3mf.' }
  trashAnswer = { name: 'Robin.3mf', path: '/p/Robin.3mf', kind: 'done', words: "Robin.3mf is in your Mac's Trash. Empty the Trash to remove it for good, or drag it back if you did not mean to." }
})
afterEach(cleanup)

const open = async (name = 'Robin.3mf') => {
  fireEvent.click(await screen.findByText(name))
  await screen.findByTestId('file-rename')
}

describe('rename a file in the folder', () => {
  // MUTATION: start the field with the ending in it, or send on opening the form -> red.
  it('starts the field without the ending, says the file really is renamed, and sends nothing until Save', async () => {
    render(<Files />)
    await open()
    fireEvent.click(screen.getByTestId('file-rename'))
    const input = (await screen.findByTestId('file-rename-input')) as HTMLInputElement
    expect(input.value).toBe('Robin')
    expect(screen.getByText(/renames the file in your PrinterPilot folder/)).toBeTruthy()
    expect(writes()).toEqual([])
    // The name it already has is not worth saving.
    await waitFor(() => expect((screen.getByTestId('file-rename-save') as HTMLButtonElement).disabled).toBe(true))
  })

  // MUTATION: send the typed name untrimmed / the wrong path / do not re-point the open sheet at the new path -> red.
  it('Save sends the one path and the typed name, then the sheet and the list carry the new name', async () => {
    render(<Files />)
    await open()
    fireEvent.click(screen.getByTestId('file-rename'))
    const input = await screen.findByTestId('file-rename-input')
    fireEvent.change(input, { target: { value: 'Robin big' } })
    await waitFor(() => expect((screen.getByTestId('file-rename-save') as HTMLButtonElement).disabled).toBe(false))
    rows = [row('Robin big.3mf')]
    fireEvent.click(screen.getByTestId('file-rename-save'))
    expect((await screen.findByTestId('files-notice')).textContent).toBe('Renamed to Robin big.3mf.')
    expect(writes()).toEqual([{ cmd: 'folder_rename_file', args: { path: '/p/Robin.3mf', name: 'Robin big' } }])
    // The open sheet now holds the new name (and the new path: the viewer and print flow are handed it).
    expect(screen.getByRole('dialog', { name: 'Print Robin big.3mf' })).toBeTruthy()
    expect(screen.queryByTestId('file-rename-input')).toBeNull()
  })

  // MUTATION: show a generic message instead of the hub's, or close the form on a refusal -> red.
  it('a refused rename shows the hub\'s words and keeps the form open with the name as typed', async () => {
    renameAnswer = { name: 'Robin.3mf', path: '/p/Robin.3mf', kind: 'problem', words: 'A file called Robin big.3mf is already in your PrinterPilot folder. Pick another name. Robin.3mf was not changed.' }
    render(<Files />)
    await open()
    fireEvent.click(screen.getByTestId('file-rename'))
    fireEvent.change(await screen.findByTestId('file-rename-input'), { target: { value: 'Robin big' } })
    await waitFor(() => expect((screen.getByTestId('file-rename-save') as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByTestId('file-rename-save'))
    expect((await screen.findByTestId('file-edit-problem')).textContent).toContain('Pick another name. Robin.3mf was not changed.')
    expect((screen.getByTestId('file-rename-input') as HTMLInputElement).value).toBe('Robin big')
    expect(screen.queryByTestId('files-notice')).toBeNull()
  })
})

describe('move a file in the folder to the Trash', () => {
  // MUTATION: send the trash on the first press, or on "Keep it" -> red.
  it('asks first, in the phone\'s words, and "Keep it" sends nothing', async () => {
    render(<Files />)
    await open()
    fireEvent.click(screen.getByTestId('file-trash'))
    const q = await screen.findByTestId('file-trash-question')
    expect(q.textContent).toContain('Delete Robin.3mf?')
    expect(q.textContent).toContain("It goes to your Mac's Trash, so you can put it back from there if you change your mind.")
    expect(writes()).toEqual([])
    fireEvent.click(screen.getByTestId('file-trash-no'))
    expect(screen.queryByTestId('file-trash-question')).toBeNull()
    expect(writes()).toEqual([])
    expect(screen.getByRole('dialog', { name: 'Print Robin.3mf' })).toBeTruthy()
  })

  // MUTATION: say "deleted" instead of the hub's note, send another path, or leave the sheet open on the file -> red.
  it('Move to Trash sends the one path once, closes the sheet, and shows where the file went in the hub\'s words', async () => {
    render(<Files />)
    await open()
    fireEvent.click(screen.getByTestId('file-trash'))
    fireEvent.click(await screen.findByTestId('file-trash-yes'))
    expect((await screen.findByTestId('files-notice')).textContent).toContain("Robin.3mf is in your Mac's Trash.")
    expect(writes()).toEqual([{ cmd: 'folder_trash_file', args: { path: '/p/Robin.3mf' } }])
    expect(screen.queryByRole('dialog', { name: 'Print Robin.3mf' })).toBeNull()
  })

  it('a refused Trash keeps the sheet and says what did not happen', async () => {
    trashAnswer = { name: 'Robin.3mf', path: '/p/Robin.3mf', kind: 'problem', words: "Couldn't reach your hub, so Robin.3mf was not deleted." }
    render(<Files />)
    await open()
    fireEvent.click(screen.getByTestId('file-trash'))
    fireEvent.click(await screen.findByTestId('file-trash-yes'))
    expect((await screen.findByTestId('file-edit-problem')).textContent).toBe("Couldn't reach your hub, so Robin.3mf was not deleted.")
    expect(screen.getByRole('dialog', { name: 'Print Robin.3mf' })).toBeTruthy()
    expect(screen.queryByTestId('files-notice')).toBeNull()
  })
})
