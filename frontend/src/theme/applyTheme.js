// Turns a tenant theme from the API into CSS custom properties on :root.
//
// Everything the UI styles with is a `--tk-*` variable (see styles.css), so
// re-branding at runtime is just setting those variables. Values are validated
// again here: the API validates too, but the browser should never trust a
// string it is about to inject into CSS.

export const DEFAULT_THEME = Object.freeze({
  primary_color: '#4F46E5',
  secondary_color: '#0EA5E9',
  background_color: '#FFFFFF',
  text_color: '#111827',
  logo_url: '',
  font_family: 'Inter, system-ui, sans-serif',
})

export const CSS_VARS = Object.freeze([
  '--tk-color-primary',
  '--tk-color-primary-contrast',
  '--tk-color-primary-soft',
  '--tk-color-secondary',
  '--tk-color-secondary-contrast',
  '--tk-color-bg',
  '--tk-color-surface',
  '--tk-color-text',
  '--tk-color-muted',
  '--tk-color-border',
  '--tk-font-family',
])

const HEX_RE = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i
const FONT_RE = /^[A-Za-z0-9 ,'"-]{1,120}$/

/** '#abc' | 'abc' | '#AABBCC' -> '#AABBCC'; anything else -> null. */
export function normalizeHex(value) {
  if (typeof value !== 'string') return null
  const match = HEX_RE.exec(value.trim())
  if (!match) return null
  let hex = match[1]
  if (hex.length === 3) hex = [...hex].map((c) => c + c).join('')
  return `#${hex.toUpperCase()}`
}

export function hexToRgb(hex) {
  const normalized = normalizeHex(hex)
  if (!normalized) throw new Error(`Not a hex colour: ${hex}`)
  const n = Number.parseInt(normalized.slice(1), 16)
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 }
}

function rgbToHex({ r, g, b }) {
  return `#${[r, g, b]
    .map((v) => Math.round(v).toString(16).padStart(2, '0'))
    .join('')
    .toUpperCase()}`
}

/** WCAG 2.x relative luminance, 0 (black) .. 1 (white). */
export function relativeLuminance(hex) {
  const channel = (v) => {
    const s = v / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  const { r, g, b } = hexToRgb(hex)
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

export function contrastRatio(a, b) {
  const [hi, lo] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

/** Black or white, whichever reads better on `background`. */
export function contrastTextColor(background) {
  return contrastRatio(background, '#000000') >= contrastRatio(background, '#FFFFFF')
    ? '#000000'
    : '#FFFFFF'
}

/** Linear mix: weight 0 -> a, weight 1 -> b. */
export function mixColors(a, b, weight) {
  const w = Math.min(1, Math.max(0, weight))
  const ca = hexToRgb(a)
  const cb = hexToRgb(b)
  return rgbToHex({
    r: ca.r + (cb.r - ca.r) * w,
    g: ca.g + (cb.g - ca.g) * w,
    b: ca.b + (cb.b - ca.b) * w,
  })
}

export function sanitizeFont(value) {
  return typeof value === 'string' && FONT_RE.test(value.trim())
    ? value.trim()
    : DEFAULT_THEME.font_family
}

/** Only http(s) and same-origin paths may be used as a logo source. */
export function sanitizeLogoUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return ''
  const raw = value.trim()
  if (raw.startsWith('/') && !raw.startsWith('//')) return raw
  try {
    const url = new URL(raw)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : ''
  } catch {
    return ''
  }
}

/** Fill gaps and drop invalid values so the result is always safe to apply. */
export function resolveTheme(theme = {}) {
  const color = (key) => normalizeHex(theme?.[key]) ?? DEFAULT_THEME[key]
  return {
    primary_color: color('primary_color'),
    secondary_color: color('secondary_color'),
    background_color: color('background_color'),
    text_color: color('text_color'),
    logo_url: sanitizeLogoUrl(theme?.logo_url),
    font_family: sanitizeFont(theme?.font_family),
  }
}

export function themeToCssVars(theme) {
  const t = resolveTheme(theme)
  return {
    '--tk-color-primary': t.primary_color,
    '--tk-color-primary-contrast': contrastTextColor(t.primary_color),
    '--tk-color-primary-soft': mixColors(t.primary_color, t.background_color, 0.85),
    '--tk-color-secondary': t.secondary_color,
    '--tk-color-secondary-contrast': contrastTextColor(t.secondary_color),
    '--tk-color-bg': t.background_color,
    '--tk-color-surface': mixColors(t.background_color, t.text_color, 0.04),
    '--tk-color-text': t.text_color,
    '--tk-color-muted': mixColors(t.text_color, t.background_color, 0.4),
    '--tk-color-border': mixColors(t.background_color, t.text_color, 0.15),
    '--tk-font-family': t.font_family,
  }
}

export function applyTheme(theme, root = document.documentElement) {
  const vars = themeToCssVars(theme)
  for (const [name, value] of Object.entries(vars)) {
    root.style.setProperty(name, value)
  }
  root.dataset.tenantTheme = 'applied'
  return vars
}

export function resetTheme(root = document.documentElement) {
  for (const name of CSS_VARS) root.style.removeProperty(name)
  delete root.dataset.tenantTheme
}
