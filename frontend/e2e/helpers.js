import { expect } from '@playwright/test'

export const PASSWORD = 'tenantkit-demo'

export async function signIn(page, username) {
  await page.goto('/login')
  await page.fill('input[name=username]', username)
  await page.fill('input[name=password]', PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL((url) => url.pathname !== '/login')
}

/** The value of a CSS variable on <html>, as the theme code set it. */
export function cssVar(page, name) {
  return page.evaluate(
    (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim(),
    name,
  )
}

export async function expectProjects(page, names) {
  const list = page.locator('.list__item strong')
  for (const name of names) await expect(list.filter({ hasText: name })).toHaveCount(1)
}

/** Switch tenant with the header menu and wait until the app has re-themed. */
export async function switchTenant(page, slug, name) {
  await page.selectOption('[data-testid=tenant-switcher]', slug)
  await expect(page.locator('.brand__name')).toHaveText(name)
}
