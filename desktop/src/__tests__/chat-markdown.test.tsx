// The assistant's **bold** and `code` showed their markup in the Mac chat. MUTATION: render item.text raw again in Chat.tsx, or
// make inlineMarkdown return [text].
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { inlineMarkdown } from '../Chat'

describe('inline markdown in an assistant line', () => {
  it('shows bold and code without their markup, words unchanged', () => {
    const { container } = render(<div>{inlineMarkdown('**Maths:** 1234 × 5678 = **7,006,652**. I ran `python3 -c "print(1)"`.')}</div>)
    expect(container.textContent).toBe('Maths: 1234 × 5678 = 7,006,652. I ran python3 -c "print(1)".')
    expect(container.querySelectorAll('strong').length).toBe(2)
    expect(container.querySelector('code')?.textContent).toBe('python3 -c "print(1)"')
  })
  it('leaves plain text, and a lone asterisk, alone', () => {
    const { container } = render(<div>{inlineMarkdown('2 * 3 is 6, and <b>is</b> not HTML.')}</div>)
    expect(container.textContent).toBe('2 * 3 is 6, and <b>is</b> not HTML.')
    expect(container.querySelector('b')).toBeNull()
  })
})
