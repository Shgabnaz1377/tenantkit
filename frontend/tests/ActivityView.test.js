import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const downloads = vi.hoisted(() => ({ downloadBlob: vi.fn(), today: () => '2026-12-23' }))
vi.mock('../src/util/download.js', () => downloads)

const api = { get: vi.fn() }
const session = { tenant: 'acme' }
let manager = true
vi.mock('../src/auth/session.js', () => ({ api, session, canManageTenant: () => manager }))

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
  manager = true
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
    expect([...lastListQuery().keys()]).toEqual(['page'])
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

  it('pages, and shows errors', async () => {
    respond({ next: 'x' })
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

  it('is only for owners and admins', async () => {
    manager = false
    const wrapper = mount(ActivityView)
    await flushPromises()
    expect(wrapper.text()).toContain('Only tenant owners and admins')
    expect(api.get).not.toHaveBeenCalled()
  })
})
