import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const s = vi.hoisted(() => ({
  unsubscribe: vi.fn(),
  isAuthenticated: vi.fn(() => false),
}))
vi.mock('../src/auth/session.js', () => s)
const route = vi.hoisted(() => ({ query: {} }))
vi.mock('vue-router', () => ({ useRoute: () => route }))

const { default: UnsubscribeView } = await import('../src/views/UnsubscribeView.vue')

const stubs = { RouterLink: { template: '<a><slot /></a>' } }

beforeEach(() => {
  vi.clearAllMocks()
  route.query = { token: 'tok' }
})

describe('UnsubscribeView', () => {
  it('asks first, and only unsubscribes on the button', async () => {
    s.unsubscribe.mockResolvedValueOnce('mentions')
    const wrapper = mount(UnsubscribeView, { global: { stubs } })
    await flushPromises()
    expect(s.unsubscribe).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="unsubscribe"]').trigger('click')
    await flushPromises()
    expect(s.unsubscribe).toHaveBeenCalledWith('tok')
    expect(wrapper.get('[data-testid="unsubscribed"]').text()).toContain('no more mention emails')
    expect(wrapper.text()).toContain('Sign in')
  })

  it('names due reminders too', async () => {
    s.unsubscribe.mockResolvedValueOnce('due_reminders')
    const wrapper = mount(UnsubscribeView, { global: { stubs } })
    await wrapper.get('[data-testid="unsubscribe"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="unsubscribed"]').text()).toContain(
      'no more due-date reminder emails',
    )
  })

  it('shows what is wrong with a bad link', async () => {
    s.unsubscribe.mockRejectedValueOnce(
      new ApiError(400, { token: ['This unsubscribe link is not valid.'] }),
    )
    const wrapper = mount(UnsubscribeView, { global: { stubs } })
    await wrapper.get('[data-testid="unsubscribe"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('This unsubscribe link is not valid.')
  })

  it('a link without its token', async () => {
    route.query = {}
    const wrapper = mount(UnsubscribeView, { global: { stubs } })
    expect(wrapper.find('[data-testid="unsubscribe"]').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('not complete')
  })
})
