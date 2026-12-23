import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = {
  getPlan: vi.fn(),
  currentMembership: () => ({ name: 'Acme', slug: 'acme' }),
}
vi.mock('../src/auth/session.js', () => api)

const { default: PlanView } = await import('../src/views/PlanView.vue')

beforeEach(() => vi.clearAllMocks())

describe('PlanView', () => {
  it('shows usage against the limits', async () => {
    api.getPlan.mockResolvedValueOnce({
      plan: 'free',
      label: 'Free',
      usage: {
        members: { used: 5, limit: 5 },
        projects: { used: 60, limit: 50 },
        webhooks: { used: 2, limit: null },
      },
    })
    const wrapper = mount(PlanView)
    await flushPromises()
    expect(wrapper.text()).toContain('Acme is on the Free plan')
    const items = wrapper.findAll('.usage__item')
    expect(items[0].text()).toContain('5 of 5')
    expect(items[0].text()).toContain('Limit reached')
    expect(items[1].text()).toContain('Over the limit')
    expect(items[1].find('progress').attributes('value')).toBe('50')
    expect(items[2].text()).toContain('2 (no limit)')
    expect(items[2].find('progress').exists()).toBe(false)
  })

  it('shows errors', async () => {
    api.getPlan.mockRejectedValueOnce(new Error('Nope'))
    const wrapper = mount(PlanView)
    await flushPromises()
    expect(wrapper.find('[role=alert]').text()).toBe('Nope')
  })
})
