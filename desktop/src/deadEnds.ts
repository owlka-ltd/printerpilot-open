// Dead ends (review, section 5C): every message that tells him to do something has the button for it. The hub's sentences end
// with "Slice it again for a 50°C plate", "Prepare it again for one of them", "Re-slice the model for this printer". This
// says whether a sentence is one of those, so the screen can put "Prepare again" beside it.

/** True when the sentence tells him to slice or prepare the file again. */
export function saysPrepareAgain(text: string | null | undefined): boolean {
  if (!text) return false
  return /\bre-?slice\b/i.test(text) || /\b(slice|prepare)\b[^.]{0,40}\bagain\b/i.test(text) || /\bagain\b[^.]{0,20}\b(slice|prepare)\b/i.test(text)
}
