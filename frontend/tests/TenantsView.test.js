import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../src/auth/session.js', () => ({
  api,
  acceptInvitation: vi.fn(),
  createTenant: vi.fn(),
  currentMembership: () => ({ slug: 'acme', name: 'Acme', role: 'member' }),
  exportTenant: vi.fn(),
  loadTenants: vi.fn(async () => []),
  logout: vi.fn(),
  session: { tenant: 'acme', tenants: [] },
}))

const { default: TenantsView } = await import('../src/views/TenantsView.vue')

const offer = { id: 7, tenant: 'globex', tenant_name: 'Globex', role: 'member', invited_by: 'bob' }

describe('TenantsView', () => {
  it('lists and declines invitations as the account, not in the open tenant', async () => {
    api.get.mockResolvedValue([offer])
    api.post.mockResolvedValue(null)
    const wrapper = mount(TenantsView, { global: { stubs: ['CloseTenant', 'ExportData'] } })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/me/invitations/', { tenant: false })
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Decline')
      .trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/me/invitations/7/decline/', undefined, {
      tenant: false,
    })
  })
})
