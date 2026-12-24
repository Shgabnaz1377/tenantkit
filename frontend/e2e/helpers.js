import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { expect } from '@playwright/test'
import { mailDir } from './env.js'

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

/**
 * The newest email sent to `address` (the backend writes mail to files in
 * e2e), waiting for it to arrive. Returns {subject, body, link}.
 */
export async function mailTo(address, { after = 0 } = {}) {
  let found = null
  await expect
    .poll(
      () => {
        found = newestMail(address, after)
        return Boolean(found)
      },
      { message: `an email to ${address}`, timeout: 10_000 },
    )
    .toBe(true)
  return found
}

function newestMail(address, after) {
  if (!existsSync(mailDir)) return null
  const files = readdirSync(mailDir)
    .map((name) => join(mailDir, name))
    .filter((path) => statSync(path).mtimeMs > after)
    .sort((a, b) => statSync(b).mtimeMs - statSync(a).mtimeMs)
  for (const path of files) {
    // One file can hold several messages, each ending with a line of dashes.
    const messages = readFileSync(path, 'utf8')
      .split(/^-{79}$/m)
      .reverse()
    for (const raw of messages) {
      if (!new RegExp(`^To: ${address}$`, 'm').test(raw)) continue
      const subject = raw.match(/^Subject: (.*)$/m)?.[1] ?? ''
      const body = raw
        .split(/\r?\n\r?\n/)
        .slice(1)
        .join('\n\n')
      const link = body.match(/https?:\/\/\S+/)?.[0] ?? null
      return { subject, body, link, raw }
    }
  }
  return null
}
