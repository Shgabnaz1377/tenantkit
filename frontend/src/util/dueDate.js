// Due dates come as YYYY-MM-DD (a calendar day, no time zone). They are read
// as local days, so "today" is the viewer's today.

function parse(iso) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d)
}

function startOfToday(now = new Date()) {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate())
}

/** Whole days from today to `iso`: 0 today, 1 tomorrow, -1 yesterday. */
export function daysUntil(iso, now = new Date()) {
  return Math.round((parse(iso) - startOfToday(now)) / 86_400_000)
}

/** "Mar 31", with the year when it isn't this year's. */
export function formatDay(iso, now = new Date()) {
  const date = parse(iso)
  const options = { month: 'short', day: 'numeric' }
  if (date.getFullYear() !== now.getFullYear()) options.year = 'numeric'
  return date.toLocaleDateString(undefined, options)
}

/** "due today", "due tomorrow", "due Mar 31", "was due Mar 30". */
export function dueWords(iso, now = new Date()) {
  const days = daysUntil(iso, now)
  if (days === 0) return 'due today'
  if (days === 1) return 'due tomorrow'
  return `${days < 0 ? 'was due' : 'due'} ${formatDay(iso, now)}`
}
