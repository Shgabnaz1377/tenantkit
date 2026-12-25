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
  '--tk-color-primary-text',
  '--tk-color-secondary',
  '--tk-color-secondary-contrast',
  '--tk-color-bg',
  '--tk-color-surface',
  '--tk-color-text',
  '--tk-color-muted',
  '--tk-color-border',
  '--tk-color-danger',
  '--tk-color-danger-soft',
  '--tk-color-danger-text',
  '--tk-font-family',
])

/** What someone chose for this device: follow the system, or always light or dark. */
export const APPEARANCES = Object.freeze(['system', 'light', 'dark'])

// The dark page every light tenant theme turns into. The background takes a
// hint of the tenant's primary colour so the brand still shows.
const DARK_BACKGROUND = '#0F1115'
const DARK_TEXT = '#E6E7EA'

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

/** WCAG 2.1 AA for normal-size text. */
export const MIN_TEXT_CONTRAST = 4.5

/**
 * `color`, moved toward `toward` just far enough to reach `ratio` against
 * every one of `backgrounds`. Tenants pick brand colours for their look, not
 * their contrast; this keeps text drawn in them readable without changing
 * colours that already pass.
 */
export function readableOn(color, backgrounds, toward, ratio = MIN_TEXT_CONTRAST) {
  const passes = (c) => backgrounds.every((bg) => contrastRatio(c, bg) >= ratio)
  for (let step = 0; step <= 20; step += 1) {
    const candidate = mixColors(color, toward, step / 20)
    if (passes(candidate)) return candidate
  }
  // Even `toward` itself fails (a low-contrast text colour): use black or white.
  return contrastTextColor(backgrounds[0])
}

export function sanitizeFont(value) {
  return typeof value === 'string' && FONT_RE.test(value.trim())
    ? value.trim()
    : DEFAULT_THEME.font_family
}

/** Only http(s) and same-origin paths may be used as a logo source. */
export function sanitizeLogoUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return ''
  // Browsers drop tabs and line breaks inside a URL: "/\t/host" is "//host".
  const raw = value.replace(/[\t\n\r]/g, '').trim()
  if (!raw) return ''
  // "//host" and "/\host" are another host's address to a browser.
  if (raw.startsWith('/') && !/^\/[/\\]/.test(raw)) return raw
  if (raw.startsWith('/')) return ''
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

/** A background this dark reads as a dark theme (white text wins on it). */
export function isDarkColor(hex) {
  return contrastTextColor(hex) === '#FFFFFF'
}

/**
 * The theme for dark mode: a light theme's background and text swapped for dark
 * ones, keeping its brand colours. A tenant whose own theme is already dark keeps
 * it as it is. The brand colours stay readable through the same contrast checks
 * as in light mode (themeToCssVars).
 */
export function darkVariant(theme) {
  const t = resolveTheme(theme)
  if (isDarkColor(t.background_color)) return t
  return {
    ...t,
    background_color: mixColors(DARK_BACKGROUND, t.primary_color, 0.06),
    text_color: DARK_TEXT,
  }
}

export function themeToCssVars(theme, { dark = false } = {}) {
  const t = dark ? darkVariant(theme) : resolveTheme(theme)
  const onDark = isDarkColor(t.background_color)
  const surface = mixColors(t.background_color, t.text_color, 0.04)
  const primarySoft = mixColors(t.primary_color, t.background_color, 0.85)
  // Every background that muted or primary-coloured text is drawn on.
  const backgrounds = [t.background_color, surface, primarySoft]
  const dangerSoft = onDark
    ? mixColors(t.background_color, '#DC2626', 0.25)
    : mixColors(t.background_color, '#FEE2E2', 0.9)
  return {
    '--tk-color-primary': t.primary_color,
    '--tk-color-primary-contrast': contrastTextColor(t.primary_color),
    '--tk-color-primary-soft': primarySoft,
    // The brand colour as text (links, the current page in the menu).
    '--tk-color-primary-text': readableOn(t.primary_color, backgrounds, t.text_color),
    '--tk-color-secondary': t.secondary_color,
    '--tk-color-secondary-contrast': contrastTextColor(t.secondary_color),
    '--tk-color-bg': t.background_color,
    '--tk-color-surface': surface,
    '--tk-color-text': t.text_color,
    '--tk-color-muted': readableOn(
      mixColors(t.text_color, t.background_color, 0.4),
      backgrounds,
      t.text_color,
    ),
    '--tk-color-border': mixColors(t.background_color, t.text_color, 0.15),
    // Errors: a red that reads on this background, and a soft red box for alerts.
    '--tk-color-danger': readableOn(onDark ? '#F87171' : '#B91C1C', backgrounds, t.text_color),
    '--tk-color-danger-soft': dangerSoft,
    '--tk-color-danger-text': readableOn(
      onDark ? '#FECACA' : '#7F1D1D',
      [dangerSoft],
      onDark ? '#FFFFFF' : '#000000',
    ),
    '--tk-font-family': t.font_family,
  }
}

export function applyTheme(theme, root = document.documentElement, { dark = false } = {}) {
  const vars = themeToCssVars(theme, { dark })
  for (const [name, value] of Object.entries(vars)) {
    root.style.setProperty(name, value)
  }
  // Native controls (scrollbars, date pickers, checkboxes) follow the page.
  root.style.colorScheme = isDarkColor(vars['--tk-color-bg']) ? 'dark' : 'light'
  root.dataset.tenantTheme = 'applied'
  return vars
}

export function resetTheme(root = document.documentElement) {
  for (const name of CSS_VARS) root.style.removeProperty(name)
  root.style.removeProperty('color-scheme')
  delete root.dataset.tenantTheme
}
