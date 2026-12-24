import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const changePassword = vi.fn()
const requestEmailChange = vi.fn()
const deleteAccount = vi.fn()
const exportAccount = vi.fn()
const push = vi.fn()
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('../src/auth/session.js', () => ({
  changePassword,
  deleteAccount,
  exportAccount,
  twoFactorStatus: async () => ({ enabled: false, recovery_codes_left: 0 }),
  listSessions: async () => [],
  getMailPreferences: async () => ({ mentions: true }),
  setMailPreferences: async (changes) => ({ mentions: true, ...changes }),
  requestEmailChange,
  session: { user: { username: 'alice', email: 'alice@example.com', email_verified: true } },
}))

const { default: AccountView } = await import('../src/views/AccountView.vue')
const { session } = await import('../src/auth/session.js')

async function fillPassword(wrapper, { current = 'old', next = 'new-pass', confirm = next } = {}) {
  await wrapper.find('input[name=current_password]').setValue(current)
  await wrapper.find('input[name=new_password]').setValue(next)
  await wrapper.find('input[name=confirm_password]').setValue(confirm)
  await wrapper.findAll('form')[0].trigger('submit')
  await flushPromises()
}

beforeEach(() => vi.clearAllMocks())

describe('AccountView', () => {
  it('shows the address and whether it is confirmed', () => {
    const text = mount(AccountView).find('[data-testid=account-email]').text()
    expect(text).toContain('alice@example.com')
    expect(text).toContain('confirmed')
  })

  it('changes the password', async () => {
    changePassword.mockResolvedValueOnce(undefined)
    const wrapper = mount(AccountView)
    await fillPassword(wrapper)
    expect(changePassword).toHaveBeenCalledWith('old', 'new-pass', '')
    expect(wrapper.find('[data-testid=password-changed]').exists()).toBe(true)
  })

  it('asks for a code to change the password when two-factor is on', async () => {
    session.user.two_factor = true
    try {
      changePassword.mockResolvedValueOnce(undefined)
      const wrapper = mount(AccountView)
      await wrapper.find('input[name=password_code]').setValue(' 123456 ')
      await fillPassword(wrapper)
      expect(changePassword).toHaveBeenCalledWith('old', 'new-pass', '123456')
    } finally {
      session.user.two_factor = false
    }
  })

  it('catches a mistyped repeat before asking the server', async () => {
    const wrapper = mount(AccountView)
    await fillPassword(wrapper, { confirm: 'typo' })
    expect(changePassword).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('The two new passwords are different.')
  })

  it('shows the server field errors next to the fields', async () => {
    changePassword.mockRejectedValueOnce(
      new ApiError(400, { current_password: ['That is not your current password.'] }),
    )
    const wrapper = mount(AccountView)
    await fillPassword(wrapper)
    expect(wrapper.find('.field-error').text()).toBe('That is not your current password.')
  })

  it('asks for the email change and says where the link went', async () => {
    requestEmailChange.mockResolvedValueOnce(undefined)
    const wrapper = mount(AccountView)
    await wrapper.find('input[name=new_email]').setValue(' new@example.com ')
    await wrapper.find('input[name=email_password]').setValue('pw')
    await wrapper.findAll('form')[1].trigger('submit')
    await flushPromises()
    expect(requestEmailChange).toHaveBeenCalledWith('new@example.com', 'pw', '')
    expect(wrapper.find('[data-testid=email-change-sent]').text()).toContain('new@example.com')
  })

  it('deletes the account only after the box is ticked', async () => {
    deleteAccount.mockResolvedValueOnce(['solo'])
    const wrapper = mount(AccountView)
    const zone = wrapper.find('[data-testid=delete-account]')
    await zone.find('button').trigger('click')
    await zone.find('input[name=delete_password]').setValue('pw')
    const submit = zone.find('button[type=submit]')
    expect(submit.attributes('disabled')).toBeDefined()
    await zone.find('input[name=delete_sure]').setValue(true)
    expect(submit.attributes('disabled')).toBeUndefined()
    await zone.find('form').trigger('submit')
    await flushPromises()
    expect(deleteAccount).toHaveBeenCalledWith('pw', '')
    expect(push).toHaveBeenCalledWith({ name: 'login', query: { deleted: 'solo' } })
  })

  it('explains when the account cannot be deleted yet', async () => {
    deleteAccount.mockRejectedValueOnce(
      new ApiError(400, {
        detail: 'Make someone else an owner of Acme first.',
        code: 'sole_owner',
      }),
    )
    const wrapper = mount(AccountView)
    const zone = wrapper.find('[data-testid=delete-account]')
    await zone.find('button').trigger('click')
    await zone.find('input[name=delete_password]').setValue('pw')
    await zone.find('input[name=delete_sure]').setValue(true)
    await zone.find('form').trigger('submit')
    await flushPromises()
    expect(zone.find('[role=alert]').text()).toContain('Acme')
    expect(push).not.toHaveBeenCalled()
  })

  it('asks for a code too when two-factor is on', async () => {
    session.user.two_factor = true
    try {
      deleteAccount.mockResolvedValueOnce([])
      const wrapper = mount(AccountView)
      expect(wrapper.find('input[name=email_code]').exists()).toBe(true)
      const zone = wrapper.find('[data-testid=delete-account]')
      await zone.find('button').trigger('click')
      await zone.find('input[name=delete_password]').setValue('pw')
      await zone.find('input[name=delete_code]').setValue(' 123456 ')
      await zone.find('input[name=delete_sure]').setValue(true)
      await zone.find('form').trigger('submit')
      await flushPromises()
      expect(deleteAccount).toHaveBeenCalledWith('pw', '123456')
    } finally {
      session.user.two_factor = false
    }
  })
})
