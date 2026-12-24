import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

const api = {
  previewInviteLink: vi.fn(),
  joinWithLink: vi.fn(),
  isAuthenticated: vi.fn(() => true),
  session: { tenants: [] },
}
vi.mock('../src/auth/session.js', () => api)

const { default: JoinView } = await import('../src/views/JoinView.vue')

async function mountAt(path) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/join', name: 'join', component: JoinView },
      { path: '/login', name: 'login', component: { template: '<p>login</p>' } },
      { path: '/signup', name: 'signup', component: { template: '<p>signup</p>' } },
      { path: '/projects', name: 'projects', component: { template: '<p>projects</p>' } },
    ],
  })
  router.push(path)
  await router.isReady()
  const wrapper = mount(JoinView, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

const preview = { tenant: 'acme', tenant_name: 'Acme', role: 'member', allowed_domain: '' }

beforeEach(() => {
  vi.clearAllMocks()
  api.isAuthenticated.mockReturnValue(true)
  api.session.tenants = []
})

describe('JoinView', () => {
  it('says so when joined but the tenant asks for two-factor first', async () => {
    api.previewInviteLink.mockResolvedValueOnce(preview)
    api.joinWithLink.mockResolvedValueOnce({ slug: 'acme', entered: false, reason: 'two_factor' })
    const { wrapper, router } = await mountAt('/join?token=tok')
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('join')
    expect(wrapper.get('[data-testid=joined]').text()).toContain('You joined Acme')
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('joins and goes to projects', async () => {
    api.previewInviteLink.mockResolvedValueOnce(preview)
    const { wrapper, router } = await mountAt('/join?token=tok')
    expect(wrapper.text()).toContain('join Acme as a member')
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(api.joinWithLink).toHaveBeenCalledWith('tok')
    expect(router.currentRoute.value.name).toBe('projects')
  })

  it('asks people who are signed out to sign in first, and comes back', async () => {
    api.isAuthenticated.mockReturnValue(false)
    api.previewInviteLink.mockResolvedValueOnce({ ...preview, allowed_domain: 'acme.com' })
    const { wrapper } = await mountAt('/join?token=tok')
    expect(wrapper.text()).toContain('confirmed @acme.com')
    const href = wrapper.find('a.button').attributes('href')
    expect(href).toBe('/login?next=/join?token=tok')
  })

  it('says when the link no longer works, or is cut short', async () => {
    api.previewInviteLink.mockRejectedValueOnce(new Error('This invite link has expired.'))
    const { wrapper } = await mountAt('/join?token=tok')
    expect(wrapper.find('[role=alert]').text()).toContain('expired')
    const { wrapper: bare } = await mountAt('/join')
    expect(bare.find('[role=alert]').text()).toContain('incomplete')
  })

  it('offers to go to a tenant you are already in', async () => {
    api.session.tenants = [{ slug: 'acme' }]
    api.previewInviteLink.mockResolvedValueOnce(preview)
    const { wrapper } = await mountAt('/join?token=tok')
    expect(wrapper.find('button').text()).toBe('Go to Acme')
  })
})
