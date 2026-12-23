import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = {
  listApiKeys: vi.fn(),
  createApiKey: vi.fn(),
  revokeApiKey: vi.fn(),
  canManageTenant: () => false,
  currentMembership: () => ({ name: 'Acme', slug: 'acme' }),
}
vi.mock('../src/auth/session.js', () => api)

const { default: ApiKeysView } = await import('../src/views/ApiKeysView.vue')

const row = {
  id: 7,
  name: 'CI',
  prefix: 'abc123abc123',
  read_only: true,
  owner: 'alice',
  is_yours: true,
  last_used_at: null,
  expires_at: null,
}

beforeEach(() => vi.clearAllMocks())

describe('ApiKeysView', () => {
  it('creates a key and shows it once', async () => {
    api.listApiKeys.mockResolvedValueOnce([]).mockResolvedValueOnce([row])
    api.createApiKey.mockResolvedValueOnce({ ...row, key: 'tk_abc123abc123_secret' })
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    expect(wrapper.find('[data-testid=no-keys]').exists()).toBe(true)
    await wrapper.find('input[name=key_name]').setValue(' CI ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.createApiKey).toHaveBeenCalledWith({ name: 'CI', readOnly: true, expiresInDays: 90 })
    expect(wrapper.find('[data-testid=new-key-value]').text()).toBe('tk_abc123abc123_secret')
    expect(wrapper.find('[data-testid=keys]').text()).toContain('tk_abc123abc123…')
    const done = wrapper.findAll('button').find((b) => b.text() === 'Done')
    await done.trigger('click')
    expect(wrapper.find('[data-testid=new-key]').exists()).toBe(false)
  })

  it('revokes a key', async () => {
    api.listApiKeys.mockResolvedValueOnce([row]).mockResolvedValueOnce([])
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    const revoke = wrapper.findAll('button').find((b) => b.text() === 'Revoke')
    await revoke.trigger('click')
    await flushPromises()
    expect(api.revokeApiKey).toHaveBeenCalledWith(7)
    expect(wrapper.find('[data-testid=no-keys]').exists()).toBe(true)
  })
})
