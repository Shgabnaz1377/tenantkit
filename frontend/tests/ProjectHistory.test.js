import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../src/auth/session.js', () => ({ api }))

const { default: ProjectHistory } = await import('../src/components/ProjectHistory.vue')

const event = (id, action, data = {}) => ({
  id,
  action,
  actor: 'alice',
  target_repr: 'Apollo',
  created_at: '2026-12-20T10:00:00Z',
  data,
})

describe('ProjectHistory', () => {
  it('words each event and pages on', async () => {
    api.get.mockResolvedValueOnce({
      results: [event(2, 'project.updated', { changes: { status: ['active', 'done'] } })],
      next: 'http://x/api/projects/7/history/?cursor=abc',
    })
    const wrapper = mount(ProjectHistory, { props: { projectId: 7, projectName: 'Apollo' } })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/projects/7/history/')
    expect(wrapper.text()).toContain('alice changed project “Apollo”: set the status to done')
    api.get.mockResolvedValueOnce({ results: [event(1, 'project.created')], next: null })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/projects/7/history/?cursor=abc')
    expect(wrapper.findAll('li')).toHaveLength(2)
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('reads it again when the project changes', async () => {
    api.get.mockReset()
    api.get.mockResolvedValue({ results: [], next: null })
    const wrapper = mount(ProjectHistory, { props: { projectId: 7, version: 3 } })
    await flushPromises()
    await wrapper.setProps({ version: 4 })
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    api.get.mockReset()
  })

  it('says when there is nothing, or what went wrong', async () => {
    api.get.mockResolvedValueOnce({ results: [], next: null })
    let wrapper = mount(ProjectHistory, { props: { projectId: 7 } })
    await flushPromises()
    expect(wrapper.text()).toContain('Nothing recorded yet.')
    api.get.mockRejectedValueOnce(new Error('offline'))
    wrapper = mount(ProjectHistory, { props: { projectId: 7 } })
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toBe('offline')
  })
})
