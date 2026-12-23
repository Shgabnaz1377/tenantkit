import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const login = vi.fn()
const loginWithCode = vi.fn()
const push = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push }),
  RouterLink: { template: '<a><slot /></a>' },
}))
vi.mock('../src/auth/session.js', () => ({
  login,
  loginWithCode,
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

beforeEach(() => vi.clearAllMocks())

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
})
