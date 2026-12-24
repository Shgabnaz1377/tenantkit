import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const s = vi.hoisted(() => ({
  members: [],
  user: null,
  push: null,
  live: { access: 'a', refresh: 'r', tenant: 'acme', sessionId: 0, switches: 0 },
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: (...args) => s.push?.(...args) }) }))
vi.mock('../src/auth/session.js', () => ({
  api: { get: vi.fn(async () => s.members) },
  closeTenant: vi.fn(),
  session: new Proxy(
    {},
    {
      get: (_, key) => (key === 'user' ? s.user : s.live[key]),
    },
  ),
}))

const { default: CloseTenant } = await import('../src/components/CloseTenant.vue')
const { closeTenant } = await import('../src/auth/session.js')

async function openFor(members) {
  s.members = members
  const wrapper = mount(CloseTenant, { props: { tenant: { slug: 'acme', name: 'Acme' } } })
  await wrapper.find('button').trigger('click')
  await flushPromises()
  return wrapper
}

describe('CloseTenant', () => {
  it('says how many other people lose access', async () => {
    const wrapper = await openFor([{ is_you: true }, { is_you: false }, { is_you: false }])
    expect(wrapper.get('[data-testid=close-others]').text()).toContain(
      '2 other people lose access to Acme at once',
    )
  })

  it('says nothing more when you are the only one', async () => {
    const wrapper = await openFor([{ is_you: true }])
    expect(wrapper.find('[data-testid=close-others]').exists()).toBe(false)
    expect(wrapper.find('input[name=confirm_slug]').exists()).toBe(true)
  })

  it('asks for a code when two-factor is on, and sends it', async () => {
    s.user = { two_factor: true }
    try {
      const wrapper = await openFor([{ is_you: true }])
      await wrapper.find('input[name=confirm_slug]').setValue('acme')
      await wrapper.find('input[name=close_password]').setValue('pw')
      await wrapper.find('input[name=close_code]').setValue(' 123456 ')
      await wrapper.find('form').trigger('submit')
      await flushPromises()
      expect(closeTenant).toHaveBeenCalledWith('acme', 'pw', '123456')
    } finally {
      s.user = null
    }
  })

  it('a close answered after another person signed in leaves their page be', async () => {
    s.push = vi.fn()
    const wrapper = await openFor([{ is_you: true }])
    closeTenant.mockImplementationOnce(async () => {
      Object.assign(s.live, { sessionId: s.live.sessionId + 1, refresh: 'bob' })
    })
    await wrapper.find('input[name=confirm_slug]').setValue('acme')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(s.push).not.toHaveBeenCalled()
  })

  it('closing from the tenant’s own subdomain still goes to the login page', async () => {
    s.push = vi.fn()
    const wrapper = await openFor([{ is_you: true }])
    closeTenant.mockImplementationOnce(async () => {
      // Signed out with the close.
      Object.assign(s.live, { sessionId: s.live.sessionId + 1, refresh: null, access: null })
    })
    await wrapper.find('input[name=confirm_slug]').setValue('acme')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(s.push).toHaveBeenCalledWith({ name: 'login', query: { closed: 'acme' } })
    Object.assign(s.live, { refresh: 'r', access: 'a' })
  })
})
