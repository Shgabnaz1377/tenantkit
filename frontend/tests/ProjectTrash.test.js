import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = { get: vi.fn(), post: vi.fn() }
const session = vi.hoisted(() => ({ tenant: 'acme' }))
vi.mock('../src/auth/session.js', () => ({ api, session }))

const { default: ProjectTrash } = await import('../src/components/ProjectTrash.vue')
const { ApiError } = await import('../src/api/client.js')

const item = (id, name) => ({ id, name, deleted_by: 'alice', purge_at: '2026-12-31T00:00:00Z' })
const button = (wrapper, text) => wrapper.findAll('button').find((b) => b.text() === text)

async function opened() {
  const wrapper = mount(ProjectTrash, { props: { canDelete: () => true } })
  await button(wrapper, 'Show trash').trigger('click')
  await flushPromises()
  return wrapper
}

beforeEach(() => vi.clearAllMocks())

describe('ProjectTrash', () => {
  it('drops an older answer that arrives after a newer one', async () => {
    let first
    api.get
      .mockReturnValueOnce(new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce({ results: [item(2, 'Theirs')], next: null })
    const wrapper = mount(ProjectTrash, { props: { canDelete: () => true } })
    await button(wrapper, 'Show trash').trigger('click')
    await wrapper.setProps({ version: 1 }) // A tenant switch, say: loads again.
    await flushPromises()
    first({ results: [item(1, 'Old tenant')], next: null })
    await flushPromises()
    const text = wrapper.find('[data-testid=trash]').text()
    expect(text).toContain('Theirs')
    expect(text).not.toContain('Old tenant')
  })

  it('pages through a long trash', async () => {
    api.get
      .mockResolvedValueOnce({
        results: [item(1, 'One')],
        next: 'http://testserver/api/projects/trash/?cursor=abc%3D',
      })
      .mockResolvedValueOnce({ results: [item(2, 'Two')], next: null })
    const wrapper = await opened()
    expect(wrapper.find('[data-testid=trash]').text()).toContain('One')
    await button(wrapper, 'Show more').trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/projects/trash/?cursor=abc%3D')
    expect(wrapper.findAll('[data-testid=trash] li')).toHaveLength(2)
    expect(button(wrapper, 'Show more')).toBeUndefined()
  })

  it('a refused restore answered after a switch offers no rename in the new tenant', async () => {
    api.get.mockResolvedValue({ results: [item(1, 'Apollo')], next: null })
    let refuse
    api.post.mockReturnValueOnce(new Promise((resolve, reject) => (refuse = reject)))
    const wrapper = await opened()
    await button(wrapper, 'Restore').trigger('click')
    session.tenant = 'globex'
    refuse(new ApiError(409, { detail: 'There is already…', code: 'name_taken', name: 'Apollo' }))
    await flushPromises()
    session.tenant = 'acme'
    expect(button(wrapper, 'Restore as')).toBeUndefined()
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
  })

  it('offers a new name when a live project has the old one', async () => {
    api.get.mockResolvedValue({ results: [item(1, 'Apollo')], next: null })
    api.post
      .mockRejectedValueOnce(
        new ApiError(409, { detail: 'There is already…', code: 'name_taken', name: 'Apollo' }),
      )
      .mockResolvedValueOnce({})
    const wrapper = await opened()
    await button(wrapper, 'Restore').trigger('click')
    await flushPromises()
    const input = wrapper.find('input[aria-label="New name for Apollo"]')
    expect(input.element.value).toBe('Apollo (restored)')
    await input.setValue(' Apollo 2 ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith('/projects/1/restore/', { name: 'Apollo 2' })
    expect(wrapper.emitted('restored')).toHaveLength(1)
    expect(wrapper.find('input[aria-label="New name for Apollo"]').exists()).toBe(false)
  })

  it('says when the trash is empty', async () => {
    api.get.mockResolvedValue({ results: [], next: null })
    const wrapper = await opened()
    expect(wrapper.text()).toContain('The trash is empty.')
  })
})
