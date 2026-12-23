import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const login = vi.fn()
const loginWithCode = vi.fn()
const loginWithLink = vi.fn()
const requestSignInLink = vi.fn()
const push = vi.fn()
const replace = vi.fn()
const route = { query: {} }
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push, replace }),
  RouterLink: { template: '<a><slot /></a>' },
}))
vi.mock('../src/auth/session.js', () => ({
  login,
  loginWithCode,
  loginWithLink,
  requestSignInLink,
  session: { hostTenant: null, themeTenantName: '' },
}))

const { default: LoginView } = await import('../src/views/LoginView.vue')

const options = { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } }

async function signIn(wrapper) {
  await wrapper.find('input[name=username]').setValue('alice')
  await wrapper.find('input[name=password]').setValue('pw')
  await wrapper.find('form').trigger('submit')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  route.query = {}
})

describe('LoginView', () => {
  it('signs in straight away without two-factor', async () => {
    login.mockResolvedValueOnce({ access: 'a' })
    const wrapper = mount(LoginView, options)
    await signIn(wrapper)
    expect(push).toHaveBeenCalledWith({ name: 'projects' })
  })

  it('asks for a code when two-factor is on', async () => {
    login.mockResolvedValueOnce({ two_factor_required: true, challenge: 'ch' })
    loginWithCode.mockResolvedValueOnce({ access: 'a' })
    const wrapper = mount(LoginView, options)
    await signIn(wrapper)
    expect(push).not.toHaveBeenCalled()
    const step = wrapper.find('[data-testid=code-step]')
    await step.find('input[name=code]').setValue(' 123456 ')
    await step.trigger('submit')
    await flushPromises()
    expect(loginWithCode).toHaveBeenCalledWith('ch', '123456')
    expect(push).toHaveBeenCalledWith({ name: 'projects' })
  })

  it('says how many recovery codes are left before moving on', async () => {
    login.mockResolvedValueOnce({ two_factor_required: true, challenge: 'ch' })
    loginWithCode.mockResolvedValueOnce({ access: 'a', recovery_codes_left: 2 })
    const wrapper = mount(LoginView, options)
    await signIn(wrapper)
    await wrapper.find('input[name=code]').setValue('aaaaa-11111')
    await wrapper.find('[data-testid=code-step]').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid=recovery-left]').text()).toContain('2 left')
    expect(push).not.toHaveBeenCalled()
    await wrapper.find('[data-testid=recovery-left] button').trigger('click')
    expect(push).toHaveBeenCalled()
  })

  it('goes back to the password when the challenge expired', async () => {
    login.mockResolvedValueOnce({ two_factor_required: true, challenge: 'ch' })
    loginWithCode.mockRejectedValueOnce(new ApiError(401, { detail: 'This sign-in has expired.' }))
    const wrapper = mount(LoginView, options)
    await signIn(wrapper)
    await wrapper.find('input[name=code]').setValue('123456')
    await wrapper.find('[data-testid=code-step]').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid=code-step]').exists()).toBe(false)
    expect(wrapper.find('input[name=password]').exists()).toBe(true)
    expect(wrapper.text()).toContain('This sign-in has expired.')
  })

  describe('with an emailed link', () => {
    it('asks for one by username or email', async () => {
      requestSignInLink.mockResolvedValueOnce()
      const wrapper = mount(LoginView, options)
      await wrapper.find('[data-testid=ask-link]').trigger('click')
      expect(wrapper.find('input[name=password]').exists()).toBe(false)
      await wrapper.find('input[name=user]').setValue(' alice@example.com ')
      await wrapper.find('[data-testid=link-step]').trigger('submit')
      await flushPromises()
      expect(requestSignInLink).toHaveBeenCalledWith('alice@example.com')
      expect(wrapper.find('[data-testid=link-sent]').exists()).toBe(true)
      await wrapper.find('button.button--ghost').trigger('click')
      expect(wrapper.find('input[name=password]').exists()).toBe(true)
    })

    it('shows the error when asking fails', async () => {
      requestSignInLink.mockRejectedValueOnce(new ApiError(429, { detail: 'Slow down.' }))
      const wrapper = mount(LoginView, options)
      await wrapper.find('[data-testid=ask-link]').trigger('click')
      await wrapper.find('input[name=user]').setValue('alice')
      await wrapper.find('[data-testid=link-step]').trigger('submit')
      await flushPromises()
      expect(wrapper.find('[data-testid=link-sent]').exists()).toBe(false)
      expect(wrapper.text()).toContain('Slow down.')
    })

    it('opened from the email: takes the token out of the address, signs in on a click', async () => {
      route.query = { link: 'tok', next: '/members' }
      loginWithLink.mockResolvedValueOnce({ access: 'a' })
      const wrapper = mount(LoginView, options)
      expect(replace).toHaveBeenCalledWith({ query: { next: '/members' } })
      expect(loginWithLink).not.toHaveBeenCalled() // A mail scanner opening it spends nothing.
      await wrapper.find('[data-testid=use-link]').trigger('click')
      await flushPromises()
      expect(loginWithLink).toHaveBeenCalledWith('tok')
      expect(push).toHaveBeenCalledWith('/members')
    })

    it('still asks for a code when two-factor is on', async () => {
      route.query = { link: 'tok' }
      loginWithLink.mockResolvedValueOnce({ two_factor_required: true, challenge: 'ch' })
      loginWithCode.mockResolvedValueOnce({ access: 'a' })
      const wrapper = mount(LoginView, options)
      await wrapper.find('[data-testid=use-link]').trigger('click')
      await flushPromises()
      expect(push).not.toHaveBeenCalled()
      await wrapper.find('input[name=code]').setValue('123456')
      await wrapper.find('[data-testid=code-step]').trigger('submit')
      await flushPromises()
      expect(loginWithCode).toHaveBeenCalledWith('ch', '123456')
      expect(push).toHaveBeenCalledWith({ name: 'projects' })
    })

    it('a used link falls back to the password form with the reason', async () => {
      route.query = { link: 'tok' }
      loginWithLink.mockRejectedValueOnce(
        new ApiError(401, { detail: 'This sign-in link is invalid, used or expired.' }),
      )
      const wrapper = mount(LoginView, options)
      await wrapper.find('[data-testid=use-link]').trigger('click')
      await flushPromises()
      expect(wrapper.find('input[name=password]').exists()).toBe(true)
      expect(wrapper.text()).toContain('used or expired')
    })

    it('another failure stays on the link, to try again', async () => {
      route.query = { link: 'tok' }
      loginWithLink.mockRejectedValueOnce(new ApiError(503, { detail: 'Try again.' }))
      const wrapper = mount(LoginView, options)
      await wrapper.find('[data-testid=use-link]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid=use-link]').exists()).toBe(true)
      expect(wrapper.text()).toContain('Try again.')
    })
  })
})
