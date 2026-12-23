/** The cursor in a `next` or `previous` link from a cursor-paged API list, or null. */
export function cursorOf(link) {
  return link ? new URL(link, location.href).searchParams.get('cursor') : null
}
