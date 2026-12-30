// The fake printers' command log (commands.jsonl), as a sweep reads it.
//
// A Bambu "pushall" is the hub ASKING the printer for its status: a read, and the hub sends one whenever a printer has
// been quiet for a few seconds, so it can land between a mark and a "nothing was sent to a printer" check. It is left
// out here, and nothing else is.
export const commandsIn = (text) =>
  text.split('\n').filter(Boolean).map((l) => JSON.parse(l)).filter((c) => c.effect !== 'pushall')
