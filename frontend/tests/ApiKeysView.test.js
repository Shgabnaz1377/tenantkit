import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const api = {
  listApiKeys: vi.fn(),
  createApiKey: vi.fn(),
  revokeApiKey: vi.fn(),
  renameApiKey: vi.fn(),
  showKeepsake: vi.fn(),
  canManageTenant: () => false,
  currentMembership: () => ({ name: 'Acme', slug: 'acme' }),
  loadTenants: vi.fn(),
  switchTenant: vi.fn(),
  session: reactive({ tenant: 'acme', sessionId: 0, tenants: [{ slug: 'acme' }] }),
}
vi.mock('../src/auth/session.js', () => api)
const route = { query: {} }
const replace = vi.fn()
vi.mock('vue-router', () => ({ useRoute: () => route, useRouter: () => ({ replace }) }))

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

enableAutoUnmount(afterEach)

beforeEach(() => {
  vi.clearAllMocks()
  api.session.tenant = 'acme'
  api.session.tenants = [{ slug: 'acme' }]
  route.query = {}
  vi.spyOn(window, 'confirm').mockReturnValue(true)
})

describe('ApiKeysView', () => {
  it('an older load’s answer for the same tenant doesn’t replace a newer one', async () => {
    let first
    api.listApiKeys
      .mockImplementationOnce(() => new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([])
    const wrapper = mount(ApiKeysView)
    api.session.tenant = 'globex'
    await flushPromises()
    api.session.tenant = 'acme'
    await flushPromises()
    first([row]) // The first acme answer, from before the two switches.
    await flushPromises()
    expect(wrapper.find('[data-testid=no-keys]').exists()).toBe(true)
  })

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

  it('renames your own key, and only yours', async () => {
    const theirs = { ...row, id: 8, name: 'Theirs', is_yours: false, owner: 'bob' }
    api.listApiKeys
      .mockResolvedValueOnce([row, theirs])
      .mockResolvedValueOnce([{ ...row, name: 'Nightly' }, theirs])
    api.renameApiKey.mockResolvedValueOnce({ ...row, name: 'Nightly' })
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    const renames = wrapper.findAll('button').filter((b) => b.text() === 'Rename')
    expect(renames).toHaveLength(1)
    await renames[0].trigger('click')
    await wrapper.find('input[name=rename_key]').setValue(' Nightly ')
    await wrapper.find('[data-testid=rename-key]').trigger('submit')
    await flushPromises()
    expect(api.renameApiKey).toHaveBeenCalledWith(7, 'Nightly')
    expect(wrapper.find('[data-testid=rename-key]').exists()).toBe(false)
    expect(wrapper.find('[data-testid=keys]').text()).toContain('Nightly')
  })

  it('a rename that saves doesn’t close another key’s rename opened meanwhile', async () => {
    const other = { ...row, id: 9, name: 'Deploy' }
    api.listApiKeys.mockResolvedValue([row, other])
    let renamed
    api.renameApiKey.mockImplementationOnce(() => new Promise((resolve) => (renamed = resolve)))
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    const renames = () => wrapper.findAll('button').filter((b) => b.text() === 'Rename')
    await renames()[0].trigger('click')
    await wrapper.find('input[name=rename_key]').setValue('Nightly')
    await wrapper.find('[data-testid=rename-key]').trigger('submit')
    await renames()[0].trigger('click') // The other key's.
    await wrapper.find('input[name=rename_key]').setValue('Half typed')
    renamed({ ...row, name: 'Nightly' })
    await flushPromises()
    expect(wrapper.find('input[name=rename_key]').element.value).toBe('Half typed')
    api.listApiKeys.mockReset()
  })

  it('a refused rename says so on the page, not under another key’s form', async () => {
    const other = { ...row, id: 9, name: 'Deploy' }
    api.listApiKeys.mockResolvedValue([row, other])
    let refused
    api.renameApiKey.mockImplementationOnce(
      () => new Promise((resolve, reject) => (refused = reject)),
    )
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    const renames = () => wrapper.findAll('button').filter((b) => b.text() === 'Rename')
    await renames()[0].trigger('click')
    await wrapper.find('input[name=rename_key]').setValue('Taken')
    await wrapper.find('[data-testid=rename-key]').trigger('submit')
    await renames()[0].trigger('click') // The other key's.
    refused(Object.assign(new Error('That name is taken.'), { data: {} }))
    await flushPromises()
    expect(wrapper.find('[data-testid=rename-key]').text()).not.toContain('taken')
    expect(wrapper.text()).toContain('Couldn’t rename “CI”: That name is taken.')
    api.listApiKeys.mockReset()
  })

  it('shows why a rename failed', async () => {
    api.listApiKeys.mockResolvedValueOnce([row])
    const error = new Error('Bad request')
    error.status = 400
    error.data = { name: ['Ensure this field has no more than 100 characters.'] }
    api.renameApiKey.mockRejectedValueOnce(error)
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Rename')
      .trigger('click')
    await wrapper.find('[data-testid=rename-key]').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid=rename-key] [role=alert]').text()).toBe(
      'Ensure this field has no more than 100 characters.',
    )
  })

  it('marks keys that expired or expire within a week', async () => {
    const day = 86_400_000
    const at = (ms) => new Date(Date.now() + ms).toISOString()
    api.listApiKeys.mockResolvedValueOnce([
      { ...row, id: 1, expires_at: at(-day) },
      { ...row, id: 2, expires_at: at(3 * day) },
      { ...row, id: 3, expires_at: at(30 * day) },
      { ...row, id: 4, expires_at: null },
    ])
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    const tags = wrapper.findAll('[data-testid=key-expiry]').map((t) => t.text())
    expect(tags).toEqual(['expired', 'expires soon'])
  })

  it('asks before revoking', async () => {
    api.listApiKeys.mockResolvedValue([row])
    window.confirm.mockReturnValueOnce(false)
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Revoke')
      .trigger('click')
    await flushPromises()
    expect(api.revokeApiKey).not.toHaveBeenCalled()
  })

  it("shows the other tenant's keys after a switch, and forgets the new one", async () => {
    api.listApiKeys.mockResolvedValueOnce([]).mockResolvedValueOnce([row]).mockResolvedValueOnce([])
    api.createApiKey.mockResolvedValueOnce({ ...row, key: 'tk_abc123abc123_secret' })
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    await wrapper.find('input[name=key_name]').setValue('CI')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid=new-key]').exists()).toBe(true)
    api.session.tenant = 'globex'
    await flushPromises()
    expect(api.listApiKeys).toHaveBeenCalledTimes(3)
    expect(wrapper.find('[data-testid=new-key]').exists()).toBe(false)
    expect(wrapper.find('[data-testid=no-keys]').exists()).toBe(true)
  })

  it('says when the keys could not be loaded, rather than "No keys yet"', async () => {
    api.listApiKeys.mockRejectedValueOnce(new Error('Server error'))
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    expect(wrapper.text()).toContain('Server error')
    expect(wrapper.find('[data-testid=no-keys]').exists()).toBe(false)
  })

  it('drops a slow answer for the tenant it has left', async () => {
    let answerOld
    api.listApiKeys
      .mockImplementationOnce(() => new Promise((resolve) => (answerOld = resolve)))
      .mockResolvedValueOnce([])
    const wrapper = mount(ApiKeysView)
    api.session.tenant = 'globex'
    await flushPromises()
    answerOld([row]) // acme's keys arrive after globex's.
    await flushPromises()
    expect(wrapper.find('[data-testid=no-keys]').exists()).toBe(true)
  })

  it('after a switch, a failed load shows no keys of the old tenant', async () => {
    api.listApiKeys.mockResolvedValueOnce([row]).mockRejectedValueOnce(new Error('Offline.'))
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    api.session.tenant = 'globex'
    await flushPromises()
    expect(wrapper.text()).toContain('Offline.')
    expect(wrapper.text()).not.toContain('abc123abc123')
  })

  it('a key made just before a switch is still shown once, saying whose it is', async () => {
    let made
    api.listApiKeys.mockResolvedValue([])
    api.createApiKey.mockReturnValueOnce(new Promise((resolve) => (made = resolve)))
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    await wrapper.find('input[name=key_name]').setValue('CI')
    await wrapper.find('form').trigger('submit')
    api.session.tenant = 'globex'
    await flushPromises()
    made({ ...row, key: 'tk_abc123abc123_secret' })
    await flushPromises()
    // App-wide, since this page may be gone by then; not on this tenant's page.
    expect(api.showKeepsake).toHaveBeenCalledWith('API key', 'tk_abc123abc123_secret', 'Acme', 0)
    expect(wrapper.find('[data-testid=new-key]').exists()).toBe(false)
  })

  it('a create that fails after a switch shows nothing on the new tenant’s form', async () => {
    let failed
    api.listApiKeys.mockResolvedValue([])
    api.createApiKey.mockReturnValueOnce(new Promise((_, reject) => (failed = reject)))
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    await wrapper.find('input[name=key_name]').setValue('CI')
    await wrapper.find('form').trigger('submit')
    api.session.tenant = 'globex'
    await flushPromises()
    failed(new Error('You have 10 keys here.'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('You have 10 keys here.')
  })

  it('a link from the expiry mail opens the key’s tenant', async () => {
    api.session.tenants = [{ slug: 'acme' }, { slug: 'globex' }]
    route.query = { tenant: 'globex' }
    api.switchTenant.mockImplementation(async (slug) => (api.session.tenant = slug))
    api.listApiKeys.mockResolvedValue([row])
    mount(ApiKeysView)
    await flushPromises()
    expect(api.switchTenant).toHaveBeenCalledWith('globex')
    expect(replace).toHaveBeenCalledWith({ query: {} })
    expect(api.listApiKeys).toHaveBeenCalledTimes(1) // By the tenant watcher, once.
  })

  it('a link to a tenant you are not in says so', async () => {
    route.query = { tenant: 'initech' }
    api.loadTenants.mockResolvedValue([{ slug: 'acme' }])
    api.listApiKeys.mockResolvedValue([])
    const wrapper = mount(ApiKeysView)
    await flushPromises()
    expect(api.switchTenant).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('That link is for a tenant you are not in.')
  })
})
