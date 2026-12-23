import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { PASSWORD, mailTo, signIn, switchTenant } from './helpers.js'
import { freshTotp } from './totp.js'

// One new person, from sign-up to a forgotten password. Serial: each step
// builds on the one before.
test.describe.configure({ mode: 'serial' })

const EMAIL = 'erin@example.com'
const FIRST_PASSWORD = 'first-passphrase-41'
const NEW_PASSWORD = 'second-passphrase-42'
const THIRD_PASSWORD = 'third-passphrase-43'
const NEW_EMAIL = 'erin@new.example.com'

test('signs up, confirms the address, resets a forgotten password, and manages the account', async ({
  page,
}) => {
  await test.step('sign up and land in the new tenant', async () => {
    await page.goto('/signup')
    await page.fill('input[name=username]', 'erin')
    await page.fill('input[name=email]', EMAIL)
    await page.fill('input[name=password]', FIRST_PASSWORD)
    await page.fill('input[name=tenant_name]', 'Erin Studio')
    await page.getByRole('button', { name: /create/i }).click()
    await expect(page).toHaveURL(/\/projects$/)
    await expect(page.locator('.brand__name')).toHaveText('Erin Studio')
    await expect(page.getByTestId('verify-banner')).toBeVisible()
  })

  await test.step('confirm the address from the email', async () => {
    const mail = await mailTo(EMAIL)
    expect(mail.subject).toBe('Confirm your email address for tenantkit')
    await page.goto(mail.link)
    await expect(page.getByTestId('verified')).toBeVisible()
    await page.goto('/tenants')
    await expect(page.getByTestId('verify-banner')).toHaveCount(0)
  })

  await test.step('sign out, then ask for a reset link', async () => {
    await page.getByRole('button', { name: 'Log out' }).click()
    await expect(page).toHaveURL(/\/login$/)
    await page.getByRole('link', { name: 'Forgot your password?' }).click()
    await page.fill('input[name=user]', EMAIL)
    await page.getByRole('button', { name: 'Send link' }).click()
    await expect(page.getByTestId('reset-sent')).toBeVisible()
  })

  await test.step('choose a new password from the email and sign in with it', async () => {
    const mail = await mailTo(EMAIL)
    expect(mail.subject).toBe('Reset your tenantkit password')
    await page.goto(mail.link)
    await page.fill('input[name=password]', NEW_PASSWORD)
    await page.fill('input[name=confirm]', NEW_PASSWORD)
    await page.getByRole('button', { name: 'Set password' }).click()
    await expect(page.getByTestId('reset-done')).toBeVisible()

    await page.getByRole('link', { name: 'Sign in' }).click()
    await page.fill('input[name=username]', 'erin')
    await page.fill('input[name=password]', FIRST_PASSWORD)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toBeVisible() // the old password is gone
    await page.fill('input[name=password]', NEW_PASSWORD)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page).toHaveURL(/\/projects$/)
  })

  await test.step('move the account to a new address, confirmed from its inbox', async () => {
    await page.getByRole('link', { name: 'Account' }).click()
    await expect(page.getByTestId('account-email')).toContainText(EMAIL)
    await page.fill('input[name=new_email]', NEW_EMAIL)
    await page.fill('input[name=email_password]', NEW_PASSWORD)
    await page.getByRole('button', { name: 'Send link' }).click()
    await expect(page.getByTestId('email-change-sent')).toContainText(NEW_EMAIL)
    const notice = await mailTo(EMAIL)
    expect(notice.subject).toBe('Your tenantkit email address is being changed')

    const mail = await mailTo(NEW_EMAIL)
    await page.goto(mail.link)
    await expect(page.getByTestId('email-changed')).toBeVisible()
    await page.getByRole('link', { name: 'Back to your account' }).click()
    await expect(page.getByTestId('account-email')).toContainText(NEW_EMAIL)
    await expect(page.getByTestId('account-email')).toContainText('confirmed')
  })

  await test.step('change the password while signed in, and stay signed in', async () => {
    await page.fill('input[name=current_password]', NEW_PASSWORD)
    await page.fill('input[name=new_password]', THIRD_PASSWORD)
    await page.fill('input[name=confirm_password]', THIRD_PASSWORD)
    await page.getByRole('button', { name: 'Change password' }).click()
    await expect(page.getByTestId('password-changed')).toBeVisible()
    await page.reload()
    await expect(page).toHaveURL(/\/account$/)
  })
})

test('closes a tenant, then deletes the account', async ({ page }) => {
  const password = 'leaving-passphrase-44'
  await page.goto('/signup')
  await page.fill('input[name=username]', 'finn')
  await page.fill('input[name=email]', 'finn@example.com')
  await page.fill('input[name=password]', password)
  await page.fill('input[name=tenant_name]', 'Finn Labs')
  await page.getByRole('button', { name: /create/i }).click()
  await expect(page).toHaveURL(/\/projects$/)

  await test.step('download the tenant and account data', async () => {
    await page.goto('/tenants')
    const tenantFile = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Download tenant data' }).click()
    const tenantDoc = JSON.parse(readFileSync(await (await tenantFile).path(), 'utf8'))
    expect(tenantDoc.format).toBe('tenantkit.tenant-export')
    expect(tenantDoc.members.map((m) => m.username)).toEqual(['finn'])

    await page.getByRole('link', { name: 'Account' }).click()
    const accountFile = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Download my data' }).click()
    const download = await accountFile
    expect(download.suggestedFilename()).toMatch(/^finn-data-.*\.json$/)
    const accountDoc = JSON.parse(readFileSync(await download.path(), 'utf8'))
    expect(accountDoc.user.username).toBe('finn')
    expect(accountDoc.memberships).toHaveLength(1)
  })

  await test.step('close the only tenant', async () => {
    await page.goto('/tenants')
    const zone = page.getByTestId('close-tenant')
    await zone.getByRole('button', { name: 'Close this tenant…' }).click()
    const slug = await zone.locator('code').innerText()
    const submit = zone.getByRole('button', { name: 'Close tenant' })
    await expect(submit).toBeDisabled()
    await zone.locator('input[name=confirm_slug]').fill(slug)
    await zone.locator('input[name=close_password]').fill(password)
    await submit.click()
    await expect(page).toHaveURL(/\/tenants$/)
    await expect(page.getByTestId('no-tenants')).toBeVisible()
  })

  await test.step('delete the account', async () => {
    await page.getByRole('link', { name: 'Account' }).click()
    const zone = page.getByTestId('delete-account')
    await zone.getByRole('button', { name: 'Delete my account…' }).click()
    await zone.locator('input[name=delete_password]').fill(password)
    await zone.locator('input[name=delete_sure]').check()
    await zone.getByRole('button', { name: 'Delete account' }).click()
    await expect(page).toHaveURL(/\/login/)
    await expect(page.getByTestId('account-deleted')).toBeVisible()

    await page.fill('input[name=username]', 'finn')
    await page.fill('input[name=password]', password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toBeVisible()
  })
})

test('turns on two-factor sign-in and signs in with a code, then a recovery code', async ({
  page,
}) => {
  const password = 'two-factor-passphrase-45'
  await page.goto('/signup')
  await page.fill('input[name=username]', 'gail')
  await page.fill('input[name=email]', 'gail@example.com')
  await page.fill('input[name=password]', password)
  await page.fill('input[name=tenant_name]', 'Gail Works')
  await page.getByRole('button', { name: /create/i }).click()
  await expect(page).toHaveURL(/\/projects$/)

  let secret
  let recovery
  await test.step('set up the authenticator app', async () => {
    await page.getByRole('link', { name: 'Account' }).click()
    const box = page.getByTestId('two-factor')
    await box.getByRole('button', { name: 'Turn on two-factor sign-in' }).click()
    await box.locator('input[name=two_factor_password]').fill(password)
    await box.getByRole('button', { name: 'Continue' }).click()
    secret = (await box.getByTestId('two-factor-secret').innerText()).replace(/\s/g, '')
    // The previous step's code: the login below then uses a fresh one.
    await box.locator('input[name=two_factor_code]').fill(await freshTotp(secret, -1))
    await box.getByRole('button', { name: 'Turn on' }).click()
    const codes = box.getByTestId('recovery-codes')
    await expect(codes).toBeVisible()
    recovery = (await codes.locator('code').allInnerTexts())[0]
    await box.getByRole('button', { name: "I've saved them" }).click()
    await expect(box.getByTestId('two-factor-status')).toContainText('On')
  })

  const signIn = async () => {
    await page.getByRole('button', { name: 'Log out' }).click()
    await page.fill('input[name=username]', 'gail')
    await page.fill('input[name=password]', password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByTestId('code-step')).toBeVisible()
  }

  await test.step('the password alone is not enough', async () => {
    await signIn()
    await page.fill('input[name=code]', await freshTotp(secret))
    await page.getByRole('button', { name: 'Verify' }).click()
    await expect(page).toHaveURL(/\/projects$/)
  })

  await test.step('a recovery code works when the phone is lost', async () => {
    await signIn()
    await page.fill('input[name=code]', recovery)
    await page.getByRole('button', { name: 'Verify' }).click()
    await expect(page.getByTestId('recovery-left')).toContainText('9 left')
    await page.getByRole('button', { name: 'Continue' }).click()
    await expect(page).toHaveURL(/\/projects$/)
  })

  await test.step('deleting the account needs a code too', async () => {
    await page.getByRole('link', { name: 'Account' }).click()
    const zone = page.getByTestId('delete-account')
    await zone.getByRole('button', { name: 'Delete my account…' }).click()
    await zone.locator('input[name=delete_password]').fill(password)
    await zone.locator('input[name=delete_code]').fill('000000')
    await zone.locator('input[name=delete_sure]').check()
    await zone.getByRole('button', { name: 'Delete account' }).click()
    await expect(zone.locator('.field-error')).toContainText("doesn't match")
  })
})

test('sees another device and signs it out', async ({ page, browser }) => {
  const other = await browser.newContext()
  const phone = await other.newPage()
  await signIn(phone, 'carol')
  await signIn(page, 'carol')

  await page.goto('/account')
  const list = page.getByTestId('sessions')
  await expect(list.getByTestId('session')).toHaveCount(2)
  await expect(list.getByTestId('session').filter({ hasText: 'this device' })).toHaveCount(1)
  await list.locator('input[name=sessions_password]').fill(PASSWORD)
  await list
    .getByTestId('session')
    .filter({ hasNotText: 'this device' })
    .getByRole('button', { name: 'Sign out' })
    .click()
  await expect(list.getByTestId('session')).toHaveCount(1)
  await other.close()
})

test('picks dark mode on the Account page, and it stays after a reload', async ({ page }) => {
  const background = () =>
    page.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue('--tk-color-bg').trim(),
    )
  await signIn(page, 'alice')
  await page.goto('/account')
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'light')
  // The default theme draws first; measure once the tenant's own has arrived.
  const light = '#FFF7ED' // Acme's background in the demo seed.
  await expect.poll(background).toBe(light)
  await page.getByLabel('Dark', { exact: true }).check()
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
  const dark = await background()
  expect(dark).not.toBe(light)
  await page.reload()
  // Dark at once (the default theme), then the tenant's own dark colours arrive.
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'dark')
  await expect.poll(background).toBe(dark)
  await page.getByLabel('Light', { exact: true }).check()
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'light')
  await expect.poll(background).toBe(light)
})

async function signUp(page, username, tenantName, password) {
  await page.goto('/signup')
  await page.fill('input[name=username]', username)
  await page.fill('input[name=email]', `${username}@example.com`)
  await page.fill('input[name=password]', password)
  await page.fill('input[name=tenant_name]', tenantName)
  await page.getByRole('button', { name: /create/i }).click()
  await expect(page).toHaveURL(/\/projects$/)
}

async function signOutAndIn(page, username, password) {
  await page.getByRole('button', { name: 'Log out' }).click()
  await page.fill('input[name=username]', username)
  await page.fill('input[name=password]', password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL((url) => url.pathname !== '/login')
}

test('an owner requires two-factor; a member without it is kept out until they turn it on', async ({
  page,
}) => {
  const password = 'policy-passphrase-46'
  let secret
  await test.step('the member signs up; the owner signs up and turns on two-factor', async () => {
    await signUp(page, 'ivan', 'Ivan Shop', password)
    await page.getByRole('button', { name: 'Log out' }).click()
    await signUp(page, 'hana', 'Hana Lab', password)
    await page.getByRole('link', { name: 'Account' }).click()
    const box = page.getByTestId('two-factor')
    await box.getByRole('button', { name: 'Turn on two-factor sign-in' }).click()
    await box.locator('input[name=two_factor_password]').fill(password)
    await box.getByRole('button', { name: 'Continue' }).click()
    secret = (await box.getByTestId('two-factor-secret').innerText()).replace(/\s/g, '')
    await box.locator('input[name=two_factor_code]').fill(await freshTotp(secret, -1))
    await box.getByRole('button', { name: 'Turn on' }).click()
    await box.getByRole('button', { name: "I've saved them" }).click()
  })

  await test.step('the owner invites ivan and requires two-factor', async () => {
    await page.getByRole('link', { name: 'Members' }).click()
    await page.fill('input[name=user]', 'ivan')
    await page.getByRole('button', { name: 'Invite' }).click()
    const policy = page.getByTestId('two-factor-policy')
    await expect(policy.getByTestId('policy-state')).toContainText('Optional')
    await policy.locator('input[name=policy_code]').fill(await freshTotp(secret))
    await policy.getByRole('button', { name: 'Require it for everyone' }).click()
    await expect(policy.getByTestId('policy-state')).toContainText('Required')
    await expect(page.getByTestId('member-two-factor')).toHaveText('two-factor on')
  })

  await test.step('ivan accepts, but cannot open the tenant without two-factor', async () => {
    await signOutAndIn(page, 'ivan', password)
    await page.goto('/tenants')
    const offer = page.locator('.list__item', { hasText: 'Hana Lab' }).filter({
      has: page.getByRole('button', { name: 'Accept' }),
    })
    await offer.getByRole('button', { name: 'Accept' }).click()
    await expect(page.getByTestId('two-factor-required')).toContainText(
      'Hana Lab asks every member to use two-factor sign-in',
    )
    await page.selectOption('[data-testid=tenant-switcher]', 'hana-lab')
    await expect(page.getByRole('alert')).toContainText('Hana Lab asks every member')
    await expect(page.locator('.brand__name')).toHaveText('Ivan Shop')
  })

  await test.step('after turning it on, ivan gets in', async () => {
    await page.getByTestId('two-factor-required').getByRole('link', { name: 'Turn it on' }).click()
    const box = page.getByTestId('two-factor')
    await box.getByRole('button', { name: 'Turn on two-factor sign-in' }).click()
    await box.locator('input[name=two_factor_password]').fill(password)
    await box.getByRole('button', { name: 'Continue' }).click()
    const mine = (await box.getByTestId('two-factor-secret').innerText()).replace(/\s/g, '')
    await box.locator('input[name=two_factor_code]').fill(await freshTotp(mine, -1))
    await box.getByRole('button', { name: 'Turn on' }).click()
    await box.getByRole('button', { name: "I've saved them" }).click()
    await expect(page.getByTestId('two-factor-required')).toHaveCount(0)
    await switchTenant(page, 'hana-lab', 'Hana Lab')
  })
})

test('signs in with an emailed link, once', async ({ page }) => {
  const started = Date.now()
  await page.goto('/login?next=/members')
  await page.getByTestId('ask-link').click()
  await page.fill('input[name=user]', 'bob@example.com')
  await page.getByRole('button', { name: 'Email me a link' }).click()
  await expect(page.getByTestId('link-sent')).toBeVisible()

  const mail = await mailTo('bob@example.com', { after: started })
  expect(mail.subject).toBe('Your tenantkit sign-in link')
  await page.goto(mail.link)
  await expect(page).not.toHaveURL(/link=/) // The token leaves the address bar.
  await page.getByTestId('use-link').click()
  await expect(page.locator('.brand__name')).toHaveText(/globex/i)

  // The same link again: spent.
  await page.getByRole('button', { name: 'Log out' }).click()
  await page.goto(mail.link)
  await page.getByTestId('use-link').click()
  await expect(page.getByRole('alert')).toContainText('used or expired')
  await expect(page.locator('input[name=password]')).toBeVisible()
})
