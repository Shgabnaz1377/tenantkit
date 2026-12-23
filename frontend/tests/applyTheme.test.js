import { afterEach, describe, expect, it } from 'vitest'
import {
  CSS_VARS,
  DEFAULT_THEME,
  applyTheme,
  contrastRatio,
  contrastTextColor,
  mixColors,
  normalizeHex,
  resetTheme,
  resolveTheme,
  sanitizeFont,
  sanitizeLogoUrl,
  themeToCssVars,
} from '../src/theme/applyTheme.js'

const ACME = {
  primary_color: '#E11D48',
  secondary_color: '#F59E0B',
  background_color: '#FFF7ED',
  text_color: '#1C1917',
  logo_url: 'https://cdn.example.com/acme.svg',
  font_family: "Georgia, 'Times New Roman', serif",
}

describe('normalizeHex', () => {
  it.each([
    ['#abc', '#AABBCC'],
    ['abc', '#AABBCC'],
    ['#4f46e5', '#4F46E5'],
    ['  #4F46E5 ', '#4F46E5'],
  ])('%s -> %s', (input, expected) => {
    expect(normalizeHex(input)).toBe(expected)
  })

  it.each(['red', '#12345', '#GGGGGG', '', null, undefined, 42, 'url(x)'])(
    'rejects %s',
    (input) => {
      expect(normalizeHex(input)).toBeNull()
    },
  )
})

describe('colour helpers', () => {
  it('black on white has the maximum contrast ratio', () => {
    expect(contrastRatio('#000000', '#FFFFFF')).toBeCloseTo(21, 5)
    expect(contrastRatio('#FFFFFF', '#FFFFFF')).toBeCloseTo(1, 5)
  })

  it('picks readable text for dark and light backgrounds', () => {
    expect(contrastTextColor('#111827')).toBe('#FFFFFF')
    expect(contrastTextColor('#FDE68A')).toBe('#000000')
    expect(contrastTextColor('#4F46E5')).toBe('#FFFFFF')
  })

  it('mixes colours linearly and clamps the weight', () => {
    expect(mixColors('#000000', '#FFFFFF', 0.5)).toBe('#808080')
    expect(mixColors('#000000', '#FFFFFF', 0)).toBe('#000000')
    expect(mixColors('#000000', '#FFFFFF', 2)).toBe('#FFFFFF')
  })
})

describe('sanitisers', () => {
  it('keeps valid font stacks and replaces CSS injection attempts', () => {
    expect(sanitizeFont(ACME.font_family)).toBe(ACME.font_family)
    expect(sanitizeFont('Arial; } body { display: none')).toBe(DEFAULT_THEME.font_family)
    expect(sanitizeFont('x'.repeat(121))).toBe(DEFAULT_THEME.font_family)
    expect(sanitizeFont(undefined)).toBe(DEFAULT_THEME.font_family)
  })

  it('only allows http(s) and same-origin logo URLs', () => {
    expect(sanitizeLogoUrl('https://cdn.example.com/a.svg')).toBe('https://cdn.example.com/a.svg')
    expect(sanitizeLogoUrl('/static/logo.png')).toBe('/static/logo.png')
    expect(sanitizeLogoUrl('javascript:alert(1)')).toBe('')
    expect(sanitizeLogoUrl('data:image/svg+xml,<svg/>')).toBe('')
    expect(sanitizeLogoUrl('//evil.example.com/x.png')).toBe('')
    expect(sanitizeLogoUrl('not a url')).toBe('')
    expect(sanitizeLogoUrl(null)).toBe('')
  })
})

describe('resolveTheme', () => {
  it('fills missing values with defaults', () => {
    expect(resolveTheme()).toEqual(DEFAULT_THEME)
    expect(resolveTheme({ primary_color: '#000' }).primary_color).toBe('#000000')
    expect(resolveTheme({ primary_color: '#000' }).text_color).toBe(DEFAULT_THEME.text_color)
  })

  it('drops invalid values instead of passing them through', () => {
    const theme = resolveTheme({ primary_color: 'expression(alert(1))', logo_url: 'javascript:x' })
    expect(theme.primary_color).toBe(DEFAULT_THEME.primary_color)
    expect(theme.logo_url).toBe('')
  })
})

describe('themeToCssVars', () => {
  it('produces every documented variable', () => {
    expect(Object.keys(themeToCssVars(ACME)).sort()).toEqual([...CSS_VARS].sort())
  })

  it('maps the tenant colours and derives contrast colours', () => {
    const vars = themeToCssVars(ACME)
    expect(vars['--tk-color-primary']).toBe('#E11D48')
    expect(vars['--tk-color-primary-contrast']).toBe('#FFFFFF')
    expect(vars['--tk-color-secondary-contrast']).toBe('#000000')
    expect(vars['--tk-color-bg']).toBe('#FFF7ED')
    expect(vars['--tk-color-text']).toBe('#1C1917')
    expect(vars['--tk-font-family']).toBe(ACME.font_family)
  })

  it('derives soft/surface/border shades between background and text', () => {
    const vars = themeToCssVars({
      ...DEFAULT_THEME,
      background_color: '#FFFFFF',
      text_color: '#000000',
    })
    expect(vars['--tk-color-surface']).toBe('#F5F5F5')
    expect(vars['--tk-color-border']).toBe('#D9D9D9')
    expect(vars['--tk-color-muted']).toBe('#666666')
  })
})

describe('applyTheme / resetTheme', () => {
  const root = document.documentElement

  afterEach(() => resetTheme(root))

  it('sets CSS variables on the root element', () => {
    applyTheme(ACME, root)
    expect(root.style.getPropertyValue('--tk-color-primary')).toBe('#E11D48')
    expect(root.style.getPropertyValue('--tk-font-family')).toBe(ACME.font_family)
    expect(root.dataset.tenantTheme).toBe('applied')
  })

  it('switching tenant replaces every variable', () => {
    applyTheme(ACME, root)
    applyTheme({ primary_color: '#059669' }, root)
    expect(root.style.getPropertyValue('--tk-color-primary')).toBe('#059669')
    expect(root.style.getPropertyValue('--tk-color-bg')).toBe(DEFAULT_THEME.background_color)
    expect(root.style.getPropertyValue('--tk-font-family')).toBe(DEFAULT_THEME.font_family)
  })

  it('can target any element, not just :root', () => {
    const el = document.createElement('div')
    applyTheme(ACME, el)
    expect(el.style.getPropertyValue('--tk-color-text')).toBe('#1C1917')
    expect(root.style.getPropertyValue('--tk-color-text')).toBe('')
  })

  it('reset removes every variable', () => {
    applyTheme(ACME, root)
    resetTheme(root)
    for (const name of CSS_VARS) expect(root.style.getPropertyValue(name)).toBe('')
    expect(root.dataset.tenantTheme).toBeUndefined()
  })
})

describe('readable derived colours', () => {
  it('darkens a light brand colour used as link text until it passes AA', async () => {
    const { themeToCssVars, contrastRatio } = await import('../src/theme/applyTheme.js')
    const vars = themeToCssVars({
      primary_color: '#34D399', // light green: 1.9:1 on white
      background_color: '#FFFFFF',
      text_color: '#111827',
    })
    expect(contrastRatio('#34D399', '#FFFFFF')).toBeLessThan(4.5)
    for (const bg of ['--tk-color-bg', '--tk-color-surface', '--tk-color-primary-soft']) {
      expect(contrastRatio(vars['--tk-color-primary-text'], vars[bg])).toBeGreaterThanOrEqual(4.5)
      expect(contrastRatio(vars['--tk-color-muted'], vars[bg])).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('leaves a brand colour that already passes alone', async () => {
    const { themeToCssVars } = await import('../src/theme/applyTheme.js')
    expect(themeToCssVars({ primary_color: '#1D4ED8' })['--tk-color-primary-text']).toBe('#1D4ED8')
  })

  it('falls back to black or white when even the text colour is too faint', async () => {
    const { readableOn } = await import('../src/theme/applyTheme.js')
    expect(readableOn('#EEEEEE', ['#FFFFFF'], '#DDDDDD')).toBe('#000000')
  })
})
