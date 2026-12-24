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

/** Quoted-printable (RFC 2045) to text: soft line breaks joined, =XX bytes as UTF-8. */
export function decodeQuotedPrintable(text) {
  const joined = text.replace(/=\r?\n/g, '')
  const bytes = []
  for (let i = 0; i < joined.length; i++) {
    const hex = joined[i] === '=' && joined.slice(i + 1, i + 3)
    if (hex && /^[0-9A-F]{2}$/i.test(hex)) {
      bytes.push(parseInt(hex, 16))
      i += 2
    } else {
      bytes.push(...Buffer.from(joined[i], 'utf8'))
    }
  }
  return Buffer.from(bytes).toString('utf8')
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
      const encoded = raw
        .split(/\r?\n\r?\n/)
        .slice(1)
        .join('\n\n')
      // Django 6 sends text as quoted-printable (long lines folded with "=",
      // "=" itself as "=3D"); read it as a mail client would.
      const body = /^Content-Transfer-Encoding: quoted-printable$/im.test(raw)
        ? decodeQuotedPrintable(encoded)
        : encoded
      const link = body.match(/https?:\/\/\S+/)?.[0] ?? null
      return { subject, body, link, raw }
    }
  }
  return null
}
