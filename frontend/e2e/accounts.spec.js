import { expect, test } from '@playwright/test'
import { mailTo } from './helpers.js'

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
