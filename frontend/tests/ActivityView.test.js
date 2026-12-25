import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const downloads = vi.hoisted(() => ({ downloadBlob: vi.fn(), today: () => '2026-12-23' }))
vi.mock('../src/util/download.js', () => downloads)

vi.mock('../src/auth/session.js', async () => {
  const { reactive } = await import('vue')
  const session = reactive({ tenant: 'acme', manager: true })
  return { api: { get: vi.fn() }, session, canManageTenant: () => session.manager }
})

const { api, session } = await import('../src/auth/session.js')
const { default: ActivityView } = await import('../src/views/ActivityView.vue')

const event = {
  id: 1,
  created_at: '2026-12-01T10:00:00Z',
  actor: 'alice',
  action: 'project.created',
  action_label: 'Project created',
  target_repr: 'Apollo',
  data: {},
}

function respond({ events = [event], next = null } = {}) {
  api.get.mockImplementation(async (path) => {
    if (path === '/audit/actions/') return [{ value: 'project.created', label: 'Project created' }]
    if (path.startsWith('/audit/export/')) return new Blob(['csv'])
    return { results: events, next }
  })
}

const lastListQuery = () => {
  const path = api.get.mock.calls
    .map(([p]) => p)
    .filter((p) => p.startsWith('/audit/?'))
    .at(-1)
  return new URLSearchParams(path.split('?')[1])
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.assign(session, { tenant: 'acme', manager: true })
})

describe('ActivityView', () => {
  it('lists events with the action menu from the API', async () => {
    respond()
    const wrapper = mount(ActivityView)
    await flushPromises()
    expect(wrapper.find('[data-testid=activity]').text()).toContain(
      'alice created project “Apollo”',
    )
    expect(wrapper.findAll('select[name=action] option').map((o) => o.text())).toEqual([
      'All activity',
      'Project created',
    ])
  })

  it('filters by action, person and local dates', async () => {
    respond()
    const wrapper = mount(ActivityView)
    await flushPromises()
    await wrapper.find('select[name=action]').setValue('project.created')
    await wrapper.find('input[name=actor]').setValue(' alice ')
    await wrapper.find('input[name=actor]').trigger('change')
    await wrapper.find('input[name=from]').setValue('2026-12-01')
    await wrapper.find('input[name=to]').setValue('2026-12-02')
    await flushPromises()
    const params = lastListQuery()
    expect(params.get('action')).toBe('project.created')
    expect(params.get('actor')).toBe('alice')
    expect(params.get('since')).toBe(new Date('2026-12-01T00:00').toISOString())
    expect(params.get('before')).toBe(new Date('2026-12-03T00:00').toISOString())

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Clear')
      .trigger('click')
    await flushPromises()
    expect([...lastListQuery().keys()]).toEqual([])
  })

  it('says when nothing matches', async () => {
    respond({ events: [] })
    const wrapper = mount(ActivityView)
    await flushPromises()
    expect(wrapper.text()).toContain('Nothing recorded yet.')
    await wrapper.find('select[name=action]').setValue('project.created')
    await flushPromises()
    expect(wrapper.text()).toContain('Nothing matches these filters.')
  })

  it('downloads the filtered log as CSV', async () => {
    respond()
    const wrapper = mount(ActivityView)
    await flushPromises()
    await wrapper.find('select[name=action]').setValue('project.created')
    await flushPromises()
    const button = wrapper.findAll('button').find((b) => b.text() === 'Download these as CSV')
    await button.trigger('click')
    await flushPromises()
    const [path, options] = api.get.mock.calls.find(([p]) => p.startsWith('/audit/export/'))
    expect(new URLSearchParams(path.split('?')[1]).get('action')).toBe('project.created')
    expect(options).toEqual({ blob: true })
    expect(downloads.downloadBlob).toHaveBeenCalledWith(
      expect.any(Blob),
      'acme-activity-2026-12-23.csv',
    )
  })

  it('follows the cursor for older events, keeping the filters', async () => {
    respond({ next: 'http://localhost/api/audit/?action=project.created&cursor=abc%3D' })
    const wrapper = mount(ActivityView)
    await flushPromises()
    await wrapper.find('select[name=action]').setValue('project.created')
    await flushPromises()
    respond({ events: [{ ...event, id: 2, target_repr: 'Zeus' }], next: null })
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Show older')
      .trigger('click')
    await flushPromises()
    const params = lastListQuery()
    expect(params.get('cursor')).toBe('abc=')
    expect(params.get('action')).toBe('project.created')
    expect(wrapper.find('[data-testid=activity]').text()).toContain('“Zeus”')
    expect(wrapper.findAll('button').some((b) => b.text() === 'Show older')).toBe(false)
  })

  it('pages, and shows errors', async () => {
    respond({ next: 'http://localhost/api/audit/?cursor=abc' })
    const wrapper = mount(ActivityView)
    await flushPromises()
    api.get.mockRejectedValueOnce(new Error('Too many requests.'))
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Show older')
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('[role=alert]').text()).toBe('Too many requests.')
  })

  it('loads the menu once a switch makes the log visible', async () => {
    respond()
    session.manager = false
    const wrapper = mount(ActivityView)
    await flushPromises()
    expect(api.get).not.toHaveBeenCalled()
    Object.assign(session, { tenant: 'globex', manager: true })
    await flushPromises()
    expect(api.get.mock.calls.filter(([p]) => p === '/audit/actions/')).toHaveLength(1)
    expect(wrapper.findAll('select[name=action] option')).toHaveLength(2)
    session.tenant = 'acme' // Already loaded: not fetched again.
    await flushPromises()
    expect(api.get.mock.calls.filter(([p]) => p === '/audit/actions/')).toHaveLength(1)
  })

  it('is only for owners and admins', async () => {
    session.manager = false
    const wrapper = mount(ActivityView)
    await flushPromises()
    expect(wrapper.text()).toContain('Only tenant owners and admins')
    expect(api.get).not.toHaveBeenCalled()
  })

  it('a tenant switch clears the old tenant’s events and its “Show older” cursor', async () => {
    respond({ next: 'https://x/api/audit/?cursor=acme-cursor' })
    const wrapper = mount(ActivityView)
    await flushPromises()
    api.get.mockImplementation(() => new Promise(() => {})) // The new tenant's log is slow.
    session.tenant = 'globex'
    await flushPromises()
    expect(wrapper.find('[data-testid=activity]').text()).not.toContain('Apollo')
    expect(wrapper.findAll('button').some((b) => /Show older|Loading/.test(b.text()))).toBe(false)
  })
})
