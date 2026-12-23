// Enough to tell your own devices apart ("Firefox on macOS"), not a full parser.
const BROWSERS = [
  ['Edge', /Edg(e|A|iOS)?\//],
  ['Opera', /OPR\//],
  ['Firefox', /Firefox\/|FxiOS\//],
  ['Chrome', /Chrome\/|CriOS\//],
  ['Safari', /Safari\//],
]
const SYSTEMS = [
  ['iOS', /iPhone|iPad|iPod/],
  ['Android', /Android/],
  ['Windows', /Windows/],
  ['macOS', /Macintosh|Mac OS X/],
  ['ChromeOS', /CrOS/],
  ['Linux', /Linux/],
]

function first(table, agent) {
  return table.find(([, pattern]) => pattern.test(agent))?.[0]
}

export function describeAgent(agent) {
  if (!agent) return 'Unknown device'
  const browser = first(BROWSERS, agent)
  const system = first(SYSTEMS, agent)
  if (browser && system) return `${browser} on ${system}`
  if (browser || system) return browser ?? system
  return agent.length > 40 ? `${agent.slice(0, 40)}…` : agent
}
