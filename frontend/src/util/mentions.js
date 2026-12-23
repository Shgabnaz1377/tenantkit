// Helpers for suggesting @names while typing. The pattern of a name follows
// the server's (projects/mentions.py): an @ not glued to a word or an email.

const OPEN = /(?:^|[^\w.+@-])@([\w.+-]*)$/

/** The @name being typed just before the caret: `{ start, query }` or null. */
export function mentionAt(text, caret) {
  const match = OPEN.exec(text.slice(0, caret))
  if (!match) return null
  // Already followed by more of a name (caret inside a word)? Leave it be.
  if (/^[\w.+-]/.test(text.slice(caret))) return null
  return { start: caret - match[1].length - 1, query: match[1] }
}

/** Names that fit the query: those that start with it first, then the rest. */
export function suggest(names, query, limit = 6) {
  const q = query.toLowerCase()
  const starts = []
  const contains = []
  for (const name of names) {
    const n = name.toLowerCase()
    if (n === q) continue // Already complete.
    if (n.startsWith(q)) starts.push(name)
    else if (q && n.includes(q)) contains.push(name)
  }
  const byName = (a, b) => a.localeCompare(b)
  return [...starts.sort(byName), ...contains.sort(byName)].slice(0, limit)
}

/** Put `@name ` in place of the partial one; returns the new text and caret. */
export function insertMention(text, { start }, caret, name) {
  const before = text.slice(0, start) + `@${name}`
  const after = text.slice(caret)
  const glue = after.startsWith(' ') ? '' : ' '
  return { text: before + glue + after, caret: before.length + 1 }
}
