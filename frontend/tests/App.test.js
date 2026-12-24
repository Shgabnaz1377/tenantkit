import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

const s = vi.hoisted(() => ({ finishLogout: null }))
vi.mock('../src/auth/session.js', async () => {
  const { reactive } = await import('vue')
  const session = reactive({
    refresh: 'r',
    tenant: 'acme',
    theme: {},
    unread: 0,
    tenants: [],
    sessionId: 0,
    personKey: 0,
  })
  return {
    session,
    isAuthenticated: () => Boolean(session.refresh),
    hasTenant: () => Boolean(session.tenant),
    canManageTenant: () => false,
    refreshUnread: vi.fn(),
    switchTenant: vi.fn(),
    dismissFlash: vi.fn(),
    dismissKeepsake: vi.fn(
      (id) => (session.keepsakes = session.keepsakes.filter((k) => k.id !== id)),
    ),
    // Clears at once, like the real one; the server's answer is slow.
    logout: vi.fn(() => {
      session.refresh = null
      session.tenant = null
      return new Promise((resolve) => (s.finishLogout = resolve))
    }),
  }
})
vi.mock('../src/components/TenantSwitcher.vue', () => ({ default: { template: '<span />' } }))
vi.mock('../src/components/VerifyEmailBanner.vue', () => ({ default: { template: '<span />' } }))
vi.mock('../src/components/TwoFactorRequiredBanner.vue', () => ({
  default: { template: '<span />' },
}))

const { default: App } = await import('../src/App.vue')

function routerWith() {
  const page = (name) => ({ name, template: `<p>${name}</p>` })
  const names = ['projects', 'members', 'tenants', 'account', 'notifications', 'branding']
  const routes = [
    { path: '/login', name: 'login', component: page('login'), meta: { public: true } },
    {
      path: '/forgot-password',
      name: 'forgot-password',
      component: page('forgot'),
      meta: { public: true },
    },
    ...names.map((name) => ({ path: `/${name}`, name, component: page(name) })),
    {
      path: '/reset-password',
      name: 'reset-password',
      component: page('reset'),
      meta: { open: true },
    },
    ...['activity', 'api-keys', 'webhooks', 'plan'].map((name) => ({
      path: `/${name}`,
      name,
      component: page(name),
    })),
  ]
  return createRouter({ history: createMemoryHistory(), routes })
}

describe('App', () => {
  it('keeps a page opened from an email link, and a page across a sign-out', async () => {
    const { session } = await import('../src/auth/session.js')
    const router = routerWith()
    router.push('/reset-password')
    await router.isReady()
    const wrapper = mount(App, { global: { plugins: [router] } })
    await flushPromises()
    const before = wrapper.find('main p').element
    session.personKey += 1 // Its one-time token is spent: it must not open again.
    session.sessionId += 1
    await flushPromises()
    expect(wrapper.find('main p').element).toBe(before)
  })

  it('starts the page afresh when another session takes over the tab', async () => {
    const { session } = await import('../src/auth/session.js')
    const router = routerWith()
    router.push('/account')
    await router.isReady()
    const wrapper = mount(App, { global: { plugins: [router] } })
    await flushPromises()
    const before = wrapper.find('main p').element
    session.personKey += 1 // Another person's session was taken up.
    await flushPromises()
    expect(wrapper.find('main p').element).not.toBe(before)
  })

  it('shows a secret that came back after a switch until it is dismissed', async () => {
    const { session } = await import('../src/auth/session.js')
    const router = routerWith()
    router.push('/projects')
    await router.isReady()
    session.keepsakes = [
      { id: 1, what: 'API key', value: 'tk_secret', tenantName: 'Acme' },
      { id: 2, what: 'Invite link', value: 'https://x/join', tenantName: 'Acme' },
    ]
    const wrapper = mount(App, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('[data-testid=keepsake]').text()).toContain('API key for Acme.')
    expect(wrapper.get('[data-testid=keepsake-value]').text()).toBe('tk_secret')
    // Both stay until each is dismissed: neither can be shown again.
    expect(wrapper.findAll('[data-testid=keepsake]')).toHaveLength(2)
    await wrapper.get('[data-testid=keepsake] button').trigger('click')
    expect(wrapper.findAll('[data-testid=keepsake-value]').map((k) => k.text())).toEqual([
      'https://x/join',
    ])
  })

  it('logging out goes to the login page at once, and stays put after', async () => {
    const router = routerWith()
    router.push('/projects')
    await router.isReady()
    const wrapper = mount(App, { global: { plugins: [router] } })
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Log out')
      .trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('login')
    // They move on before the server has answered the logout...
    await router.push('/forgot-password')
    s.finishLogout()
    await flushPromises()
    // ...and are not sent back.
    expect(router.currentRoute.value.name).toBe('forgot-password')
  })

  it('a page opened from an email link stays put when the session ends', async () => {
    const { session } = await import('../src/auth/session.js')
    session.refresh = 'r'
    const router = routerWith()
    router.push('/reset-password')
    await router.isReady()
    mount(App, { global: { plugins: [router] } })
    await flushPromises()
    session.refresh = null // Resetting the password signed this browser out.
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('reset-password')
  })
})
