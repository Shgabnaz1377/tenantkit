import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { ApiError } from '../src/api/client.js'

const mocks = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn() }))
const session = reactive({ tenant: 'acme', user: { two_factor: true } })
vi.mock('../src/auth/session.js', () => ({ api: mocks, session }))

const { default: TwoFactorPolicy } = await import('../src/components/TwoFactorPolicy.vue')

beforeEach(() => {
  vi.clearAllMocks()
  session.user = { two_factor: true }
})
enableAutoUnmount(afterEach)

async function mountIt(isOwner = true) {
  const wrapper = mount(TwoFactorPolicy, { props: { isOwner } })
  await flushPromises()
  return wrapper
}

describe('TwoFactorPolicy', () => {
  it('an older load’s answer for the same tenant doesn’t replace a newer one', async () => {
    let first
    mocks.get
      .mockImplementationOnce(() => new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 0 })
      .mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 0 })
    const wrapper = mount(TwoFactorPolicy, { props: { isOwner: true } })
    session.tenant = 'globex'
    await flushPromises()
    session.tenant = 'acme'
    await flushPromises()
    first({ require_two_factor: true, members_without_two_factor: 3 })
    await flushPromises()
    expect(wrapper.text()).not.toContain('3')
  })

  it('shows the message, not one letter of an error name', async () => {
    mocks.get.mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 0 })
    mocks.patch.mockRejectedValueOnce(
      new ApiError(404, { detail: 'Tenant is suspended.', code: 'unknown_tenant' }),
    )
    const wrapper = await mountIt()
    await wrapper.get('input[name=policy_code]').setValue('123456')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toBe('Tenant is suspended.')
  })

  it('shows the setting and who lacks it', async () => {
    mocks.get.mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 2 })
    const wrapper = await mountIt()
    expect(mocks.get).toHaveBeenCalledWith('/tenant/security/')
    expect(wrapper.get('[data-testid=policy-state]').text()).toContain('Optional')
    expect(wrapper.get('[data-testid=policy-count]').text()).toMatch(
      /2 members don’t have it on\.$/,
    )
  })

  it('an owner requires it with a code, and the page reloads its members', async () => {
    mocks.get.mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 1 })
    mocks.patch.mockResolvedValueOnce({ require_two_factor: true, members_without_two_factor: 1 })
    const wrapper = await mountIt()
    await wrapper.get('input[name=policy_code]').setValue(' 123456 ')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.patch).toHaveBeenCalledWith('/tenant/security/', {
      require_two_factor: true,
      code: '123456',
    })
    expect(wrapper.get('[data-testid=policy-state]').text()).toContain('Required')
    expect(wrapper.get('[data-testid=policy-count]').text()).toContain('locked out')
    expect(wrapper.get('button').text()).toBe('Make it optional')
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('shows a wrong code', async () => {
    mocks.get.mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 0 })
    mocks.patch.mockRejectedValueOnce(new ApiError(400, { code: ["That code doesn't match."] }))
    const wrapper = await mountIt()
    await wrapper.get('input[name=policy_code]').setValue('000000')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toBe("That code doesn't match.")
    expect(wrapper.emitted('changed')).toBeUndefined()
  })

  it('an owner without two-factor is told to turn it on first', async () => {
    session.user = { two_factor: false }
    mocks.get.mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 1 })
    const wrapper = await mountIt()
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).toContain('your own account first')
  })

  it('admins only read it', async () => {
    mocks.get.mockResolvedValueOnce({ require_two_factor: true, members_without_two_factor: 0 })
    const wrapper = await mountIt(false)
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.find('[data-testid=policy-count]').exists()).toBe(false)
  })

  it('hides the old tenant’s setting until the new tenant’s is in', async () => {
    mocks.get
      .mockResolvedValueOnce({ require_two_factor: true, members_without_two_factor: 0 })
      .mockReturnValueOnce(new Promise(() => {})) // The new tenant's: still on its way.
    const wrapper = await mountIt()
    expect(wrapper.find('[data-testid=two-factor-policy]').exists()).toBe(true)
    session.tenant = 'globex'
    await flushPromises()
    expect(wrapper.find('[data-testid=two-factor-policy]').exists()).toBe(false)
    session.tenant = 'acme'
  })

  it('a change that comes back after a switch does not show on the new tenant', async () => {
    let saved
    mocks.get
      .mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 0 })
      .mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 3 })
    mocks.patch.mockReturnValueOnce(new Promise((resolve) => (saved = resolve)))
    const wrapper = await mountIt()
    await wrapper.get('input[name=policy_code]').setValue('123456')
    await wrapper.get('form').trigger('submit')
    session.tenant = 'globex'
    await flushPromises()
    saved({ require_two_factor: true, members_without_two_factor: 0 })
    await flushPromises()
    expect(wrapper.get('[data-testid=policy-state]').text()).toContain('Optional')
    expect(wrapper.emitted('changed')).toBeUndefined()
    session.tenant = 'acme'
  })

  it('says when the new tenant’s setting can’t be loaded', async () => {
    mocks.get
      .mockResolvedValueOnce({ require_two_factor: false, members_without_two_factor: 0 })
      .mockRejectedValueOnce(new Error('Server error.'))
    const wrapper = await mountIt()
    session.tenant = 'globex'
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toBe('Server error.')
    session.tenant = 'acme'
  })
})
