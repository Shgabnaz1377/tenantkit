import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const s = vi.hoisted(() => ({
  listNotifications: vi.fn(),
  markNotificationsRead: vi.fn(),
  switchTenant: vi.fn(),
  loadTenants: vi.fn(),
}))
const session = reactive({ tenant: 'globex', unread: 2, tenants: [] })
const push = vi.fn()
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('../src/auth/session.js', () => ({ ...s, session }))

const { default: NotificationsView } = await import('../src/views/NotificationsView.vue')

const acme = { slug: 'acme', name: 'Acme' }
const mention = {
  id: 1,
  kind: 'mention',
  actor: 'alice',
  tenant: acme,
  data: { project: 7, project_name: 'Apollo', excerpt: '@dave look' },
  created_at: '2026-12-20T10:00:00Z',
  read: false,
}
const invitation = { ...mention, id: 2, kind: 'invitation', data: { role: 'member' }, read: true }

beforeEach(() => {
  vi.clearAllMocks()
  session.tenant = 'globex'
  session.unread = 2
  session.tenants = [{ slug: 'acme' }, { slug: 'globex' }]
  s.markNotificationsRead.mockResolvedValue(0)
})
enableAutoUnmount(afterEach)

async function mountWith(results, next = null) {
  s.listNotifications.mockResolvedValueOnce({ results, next })
  const wrapper = mount(NotificationsView)
  await flushPromises()
  return wrapper
}

describe('NotificationsView', () => {
  it('drops a late answer for the filter as it was', async () => {
    let first
    s.listNotifications.mockResolvedValueOnce({ results: [mention, invitation], next: null })
    const wrapper = mount(NotificationsView)
    await flushPromises()
    s.listNotifications
      .mockReturnValueOnce(new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce({ results: [mention, invitation], next: null })
    const box = wrapper.get('input[type=checkbox]')
    await box.setValue(true) // Only unread...
    await box.setValue(false) // ...and back, before the first answer came.
    await flushPromises()
    first({ results: [mention], next: null })
    await flushPromises()
    expect(wrapper.findAll('[data-testid=notifications] li')).toHaveLength(2)
  })

  it('lists them, unread first in bold, with the excerpt', async () => {
    const wrapper = await mountWith([mention, invitation])
    const rows = wrapper.findAll('[data-testid=notifications] li')
    expect(rows[0].text()).toContain('alice mentioned you on Apollo in Acme')
    expect(rows[0].text()).toContain('“@dave look”')
    expect(rows[0].classes()).toContain('notification--unread')
    expect(rows[1].classes()).not.toContain('notification--unread')
  })

  it('opening one marks it read, enters its tenant, and goes there', async () => {
    const wrapper = await mountWith([mention])
    await wrapper.get('.notification__text').trigger('click')
    await flushPromises()
    expect(s.markNotificationsRead).toHaveBeenCalledWith([1])
    expect(s.switchTenant).toHaveBeenCalledWith('acme')
    expect(push).toHaveBeenCalledWith({ name: 'projects', query: { comments: '7' } })
  })

  it('an invitation goes to Tenants without switching', async () => {
    const wrapper = await mountWith([invitation])
    await wrapper.get('.notification__text').trigger('click')
    await flushPromises()
    expect(s.markNotificationsRead).not.toHaveBeenCalled() // Already read.
    expect(s.switchTenant).not.toHaveBeenCalled()
    expect(push).toHaveBeenCalledWith({ name: 'tenants' })
  })

  it('a tenant joined since the list loaded: asks again, then goes in', async () => {
    session.tenants = [{ slug: 'globex' }]
    s.loadTenants.mockImplementationOnce(async () => {
      session.tenants = [{ slug: 'globex' }, { slug: 'acme' }]
    })
    const wrapper = await mountWith([mention])
    await wrapper.get('.notification__text').trigger('click')
    await flushPromises()
    expect(s.switchTenant).toHaveBeenCalledWith('acme')
    expect(push).toHaveBeenCalled()
  })

  it('says so for a tenant they left', async () => {
    session.tenants = [{ slug: 'globex' }]
    const wrapper = await mountWith([mention])
    await wrapper.get('.notification__text').trigger('click')
    await flushPromises()
    expect(push).not.toHaveBeenCalled()
    expect(wrapper.get('[role=alert]').text()).toBe('You are no longer in Acme.')
  })

  it('marks all read', async () => {
    const wrapper = await mountWith([mention])
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Mark all read')
      .trigger('click')
    await flushPromises()
    expect(s.markNotificationsRead).toHaveBeenCalledWith()
    expect(wrapper.find('.notification--unread').exists()).toBe(false)
  })

  it('pages to older ones and says when there are none', async () => {
    const empty = await mountWith([])
    expect(empty.text()).toContain('Nothing yet.')
    const wrapper = await mountWith([mention], 'http://x/api/me/notifications/?cursor=abc')
    s.listNotifications.mockResolvedValueOnce({ results: [invitation], next: null })
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Show older')
      .trigger('click')
    await flushPromises()
    expect(s.listNotifications).toHaveBeenLastCalledWith('abc', { unread: false })
    expect(wrapper.findAll('[data-testid=notifications] li')).toHaveLength(2)
  })

  it('"Only unread" asks for the unread ones, and says when there are none', async () => {
    const wrapper = await mountWith([mention, invitation])
    s.listNotifications.mockResolvedValueOnce({ results: [], next: null })
    await wrapper.get('input[name=only-unread]').setValue(true)
    await flushPromises()
    expect(s.listNotifications).toHaveBeenLastCalledWith(null, { unread: true })
    expect(wrapper.text()).toContain("You're all caught up.")
  })
})
