import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

const api = { signup: vi.fn(), session: { hostTenant: null } }
vi.mock('../src/auth/session.js', () => api)

const { default: SignupView } = await import('../src/views/SignupView.vue')

async function mountAt(path) {
  const stub = { template: '<p>elsewhere</p>' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/signup', name: 'signup', component: SignupView },
      { path: '/login', name: 'login', component: stub },
      { path: '/join', name: 'join', component: stub },
      { path: '/projects', name: 'projects', component: stub },
    ],
  })
  router.push(path)
  await router.isReady()
  return { wrapper: mount(SignupView, { global: { plugins: [router] } }), router }
}

async function fill(wrapper) {
  await wrapper.find('input[name=username]').setValue('nina')
  await wrapper.find('input[name=email]').setValue('nina@example.com')
  await wrapper.find('input[name=password]').setValue('a-long-password')
}

beforeEach(() => vi.clearAllMocks())

describe('SignupView', () => {
  it('from an invite link, skips the new tenant and goes back to the link', async () => {
    const { wrapper, router } = await mountAt(
      '/signup?next=' + encodeURIComponent('/join?token=tok'),
    )
    expect(wrapper.find('input[name=tenant_name]').exists()).toBe(false)
    expect(wrapper.find('[data-testid=signup-from-link]').exists()).toBe(true)
    await fill(wrapper)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.signup).toHaveBeenCalledWith({
      username: 'nina',
      email: 'nina@example.com',
      password: 'a-long-password',
      inviteToken: 'tok',
    })
    expect(router.currentRoute.value.fullPath).toBe('/join?token=tok')
  })

  it('otherwise makes a tenant, and ignores a next that leaves the app', async () => {
    const { wrapper, router } = await mountAt('/signup?next=//evil.example/join?token=tok')
    await fill(wrapper)
    await wrapper.find('input[name=tenant_name]').setValue('Nina Co')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.signup).toHaveBeenCalledWith(
      expect.objectContaining({ tenantSlug: 'nina-co', tenantName: 'Nina Co' }),
    )
    expect(router.currentRoute.value.name).toBe('projects')
  })

  it('suggests a slug without breaking accented words apart', async () => {
    const { wrapper } = await mountAt('/signup')
    await fill(wrapper)
    await wrapper.find('input[name=tenant_name]').setValue('Café Crème')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.signup).toHaveBeenCalledWith(expect.objectContaining({ tenantSlug: 'cafe-creme' }))
  })

  it('never suggests a slug that ends in a hyphen where it was cut', async () => {
    const { wrapper } = await mountAt('/signup')
    await fill(wrapper)
    await wrapper.find('input[name=tenant_name]').setValue(`${'a'.repeat(49)} Holdings`)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.signup).toHaveBeenCalledWith(expect.objectContaining({ tenantSlug: 'a'.repeat(49) }))
  })
})
