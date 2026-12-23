import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { signIn } from './helpers.js'

// Every page, checked with axe-core against WCAG 2.1 A and AA.
const PUBLIC_PAGES = ['/login', '/signup', '/forgot-password', '/unsubscribe?token=x']
const SIGNED_IN_PAGES = [
  '/projects',
  '/members',
  '/tenants',
  '/branding',
  '/activity',
  '/account',
  '/notifications',
  '/api-keys',
  '/webhooks',
  '/plan',
]

async function violations(page) {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  return results.violations.map((v) => ({
    rule: v.id,
    impact: v.impact,
    help: v.help,
    targets: v.nodes.map((n) => n.target.join(' ')).slice(0, 5),
  }))
}

for (const path of PUBLIC_PAGES) {
  test(`${path} has no accessibility violations`, async ({ page }) => {
    await page.goto(path)
    await page.waitForLoadState('networkidle')
    expect(await violations(page)).toEqual([])
  })
}

for (const tenant of ['acme', 'globex']) {
  for (const path of SIGNED_IN_PAGES) {
    test(`${path} in ${tenant}'s theme has no accessibility violations`, async ({ page }) => {
      await signIn(page, 'alice')
      if (tenant !== 'acme') {
        await page.selectOption('[data-testid=tenant-switcher]', tenant)
        await expect(page.locator('.brand__name')).toContainText('Globex')
      }
      await page.goto(path)
      await page.waitForLoadState('networkidle')
      await expect(page.locator('#app main')).toBeVisible() // The app, not a server page.
      expect(await violations(page)).toEqual([])
    })
  }
}

// The same pages with the system in dark mode, which the app follows by default.
test.describe('in dark mode', () => {
  test.use({ colorScheme: 'dark' })

  for (const path of PUBLIC_PAGES) {
    test(`${path} has no accessibility violations`, async ({ page }) => {
      await page.goto(path)
      await page.waitForLoadState('networkidle')
      await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
      expect(await violations(page)).toEqual([])
    })
  }

  for (const path of SIGNED_IN_PAGES) {
    test(`${path} in acme's theme has no accessibility violations`, async ({ page }) => {
      await signIn(page, 'alice')
      await page.goto(path)
      await page.waitForLoadState('networkidle')
      await expect(page.locator('#app main')).toBeVisible()
      // The Branding editor shows the theme as saved, so it stays light.
      const scheme = path === '/branding' ? 'light' : 'dark'
      await expect(page.locator('html')).toHaveCSS('color-scheme', scheme)
      expect(await violations(page)).toEqual([])
    })
  }
})
