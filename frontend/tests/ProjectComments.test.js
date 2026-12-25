import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() }))
vi.mock('../src/auth/session.js', () => ({ api, session: { tenant: 'acme' } }))

const { default: ProjectComments } = await import('../src/components/ProjectComments.vue')

const mine = {
  id: 1,
  author: 'alice',
  body: 'First',
  created_at: '2026-12-20T10:00:00Z',
  edited_at: null,
  is_yours: true,
  can_delete: true,
}
const theirs = {
  ...mine,
  id: 2,
  author: 'dave',
  body: 'Second',
  is_yours: false,
  can_delete: false,
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
})
enableAutoUnmount(afterEach)

async function open(page = { results: [mine, theirs], next: null }) {
  api.get.mockResolvedValueOnce(page)
  const wrapper = mount(ProjectComments, { props: { projectId: 7, projectName: 'Apollo' } })
  await flushPromises()
  return wrapper
}

const buttons = (wrapper, text) => wrapper.findAll('button').filter((b) => b.text() === text)

describe('ProjectComments', () => {
  it('lists them and offers edit and delete only where allowed', async () => {
    const wrapper = await open()
    expect(api.get).toHaveBeenCalledWith('/projects/7/comments/')
    expect(wrapper.findAll('.comments__body').map((p) => p.text())).toEqual(['First', 'Second'])
    expect(buttons(wrapper, 'Edit')).toHaveLength(1)
    expect(buttons(wrapper, 'Delete')).toHaveLength(1)
  })

  it('says when there are none', async () => {
    const wrapper = await open({ results: [], next: null })
    expect(wrapper.text()).toContain('No comments yet.')
  })

  it('posts one and adds it at the bottom', async () => {
    const wrapper = await open()
    api.post.mockResolvedValueOnce({ ...mine, id: 3, body: 'Third' })
    await wrapper.get('textarea[name=comment]').setValue('Third')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/projects/7/comments/', { body: 'Third' })
    expect(wrapper.findAll('.comments__body').at(-1).text()).toBe('Third')
    expect(wrapper.get('textarea[name=comment]').element.value).toBe('')
  })

  it('shows why a post was refused', async () => {
    const wrapper = await open()
    api.post.mockRejectedValueOnce(
      new ApiError(400, { body: ['Ensure this field has no more than 5000 characters.'] }),
    )
    await wrapper.get('textarea[name=comment]').setValue('x')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain('5000 characters')
  })

  it('edits your own', async () => {
    const wrapper = await open()
    api.patch.mockResolvedValueOnce({
      ...mine,
      body: 'First, fixed',
      edited_at: '2026-12-20T11:00:00Z',
    })
    await buttons(wrapper, 'Edit')[0].trigger('click')
    await wrapper.get('textarea[aria-label="Edit comment"]').setValue('First, fixed')
    await wrapper.findAll('form')[0].trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/projects/7/comments/1/', { body: 'First, fixed' })
    expect(wrapper.findAll('.comments__body')[0].text()).toBe('First, fixed')
    expect(wrapper.text()).toContain('edited')
  })

  it('a save doesn’t close another edit opened while it was saving', async () => {
    const wrapper = await open({ results: [mine, { ...mine, id: 3, body: 'Third' }], next: null })
    let saved
    api.patch.mockImplementationOnce(() => new Promise((resolve) => (saved = resolve)))
    await buttons(wrapper, 'Edit')[0].trigger('click')
    await wrapper.get('textarea[aria-label="Edit comment"]').setValue('First, fixed')
    await wrapper.findAll('form')[0].trigger('submit')
    await buttons(wrapper, 'Edit')[0].trigger('click') // The other comment's.
    await wrapper.get('textarea[aria-label="Edit comment"]').setValue('Third, half typed')
    saved({ ...mine, body: 'First, fixed', edited_at: '2026-12-20T11:00:00Z' })
    await flushPromises()
    expect(wrapper.get('textarea[aria-label="Edit comment"]').element.value).toBe(
      'Third, half typed',
    )
  })

  it('a second click on Save while it saves sends nothing more', async () => {
    const wrapper = await open()
    let saved
    api.patch.mockImplementationOnce(() => new Promise((resolve) => (saved = resolve)))
    await buttons(wrapper, 'Edit')[0].trigger('click')
    await wrapper.get('textarea[aria-label="Edit comment"]').setValue('First, fixed')
    await wrapper.findAll('form')[0].trigger('submit')
    await wrapper.findAll('form')[0].trigger('submit')
    expect(api.patch).toHaveBeenCalledTimes(1)
    saved({ ...mine, body: 'First, fixed' })
    await flushPromises()
  })

  it('deletes after asking', async () => {
    const wrapper = await open()
    api.delete.mockResolvedValueOnce(null)
    await buttons(wrapper, 'Delete')[0].trigger('click')
    await flushPromises()
    expect(window.confirm).toHaveBeenCalledWith('Delete your comment?')
    expect(api.delete).toHaveBeenCalledWith('/projects/7/comments/1/')
    expect(wrapper.findAll('.comments__body').map((p) => p.text())).toEqual(['Second'])
  })

  it('an admin deleting someone else’s is warned it is logged', async () => {
    const wrapper = await open({ results: [{ ...theirs, can_delete: true }], next: null })
    window.confirm.mockReturnValueOnce(false)
    await buttons(wrapper, 'Delete')[0].trigger('click')
    expect(window.confirm).toHaveBeenCalledWith(
      "Delete dave's comment? This goes in the activity log.",
    )
    expect(api.delete).not.toHaveBeenCalled()
  })

  it('loads older pages by cursor', async () => {
    const wrapper = await open({
      results: [mine],
      next: 'http://x/api/projects/7/comments/?cursor=a%2Bb',
    })
    api.get.mockResolvedValueOnce({ results: [theirs], next: null })
    await buttons(wrapper, 'Show more')[0].trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/projects/7/comments/?cursor=a%2Bb')
    expect(wrapper.findAll('.comments__body')).toHaveLength(2)
    expect(buttons(wrapper, 'Show more')).toHaveLength(0)
  })

  it('shows @mentions apart, as text', async () => {
    const body = 'Ping @dave and <b>@erin</b>, not me@example.com.'
    const wrapper = await open({ results: [{ ...mine, body }], next: null })
    expect(wrapper.findAll('.mention').map((m) => m.text())).toEqual(['@dave', '@erin'])
    expect(wrapper.get('.comments__body').text()).toBe(body)
    expect(wrapper.find('.comments__body b').exists()).toBe(false)
  })
})

describe('ProjectComments mention suggestions', () => {
  const members = [
    { username: 'alice', is_you: true },
    { username: 'dave', is_you: false },
    { username: 'daria', is_you: false },
    { username: 'dan', is_you: false, is_active: false },
    { username: 'dan@globex', is_you: false },
  ]

  async function typeAt(wrapper, text) {
    const box = wrapper.get('textarea[name="comment"]')
    box.element.value = text
    box.element.setSelectionRange(text.length, text.length)
    await box.trigger('input')
    await flushPromises()
    return box
  }

  it('offers members (not you) after an @ and fills in the one picked', async () => {
    const wrapper = await open()
    api.get.mockResolvedValueOnce(members)
    const box = await typeAt(wrapper, 'ping @da')
    expect(api.get).toHaveBeenLastCalledWith('/members/')
    const options = wrapper.findAll('[role="option"]')
    // Not you, not a deactivated account, not a name that can't be mentioned.
    expect(options.map((o) => o.text())).toEqual(['@daria', '@dave'])
    expect(box.attributes('aria-expanded')).toBe('true')

    await box.trigger('keydown', { key: 'ArrowDown' })
    await box.trigger('keydown', { key: 'Enter' })
    expect(box.element.value).toBe('ping @dave ')
    expect(box.attributes('aria-expanded')).toBe('false')
    expect(api.post).not.toHaveBeenCalled() // Enter picked; it didn't post.
  })

  it('a click picks; Escape closes; members are asked for once', async () => {
    const wrapper = await open()
    api.get.mockResolvedValueOnce(members)
    let box = await typeAt(wrapper, '@')
    await wrapper.findAll('[role="option"]')[1].trigger('mousedown')
    expect(box.element.value).toBe('@dave ')

    box = await typeAt(wrapper, '@dave @d')
    expect(wrapper.findAll('[role="option"]')).toHaveLength(2)
    await box.trigger('keydown', { key: 'Escape' })
    // Hidden by v-show. (jsdom computes no style for a detached element, so isVisible can't tell.)
    expect(wrapper.get('[data-testid="mention-suggestions"]').element.style.display).toBe('none')
    expect(api.get).toHaveBeenCalledTimes(2) // The comments, then the members.
  })

  it('Enter that confirms an input method, or with a modifier, is not a pick', async () => {
    const wrapper = await open()
    api.get.mockResolvedValueOnce(members)
    const box = await typeAt(wrapper, '@da')
    await box.trigger('keydown', { key: 'Enter', isComposing: true })
    await box.trigger('keydown', { key: 'Enter', shiftKey: true })
    expect(box.element.value).toBe('@da')
    expect(box.attributes('aria-expanded')).toBe('true')
  })

  it('typing still works if members cannot be loaded', async () => {
    const wrapper = await open()
    api.get.mockRejectedValueOnce(new Error('offline'))
    await typeAt(wrapper, '@d')
    expect(wrapper.findAll('[role="option"]')).toHaveLength(0)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })
})
