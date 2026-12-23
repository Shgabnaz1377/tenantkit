/** A `?next=` value that stays in this app: a path, never `//host` or a full URL. */
export function safeNext(value) {
  if (typeof value !== 'string') return null
  if (!value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) return null
  return value
}
