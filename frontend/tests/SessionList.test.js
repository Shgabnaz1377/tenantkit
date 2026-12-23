import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const api = { listSessions: vi.fn(), endSession: vi.fn(), endOtherSessions: vi.fn() }
vi.mock('../src/auth/session.js', () => api)

const { default: SessionList } = await import('../src/components/SessionList.vue')

const here = {
  id: 1,
  current: true,
  user_agent: 'Firefox/140 (X11; Linux)',
  ip_address: '10.0.0.1',
}
const phone = { id: 2, current: false, user_agent: 'iPhone Safari/1', ip_address: null }

beforeEach(() => vi.clearAllMocks())

describe('SessionList', () => {
  it('lists devices and signs one out', async () => {
    api.listSessions.mockResolvedValueOnce([here, phone]).mockResolvedValueOnce([here])
    const wrapper = mount(SessionList)
    await flushPromises()
    const items = wrapper.findAll('[data-testid=session]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('this device')
    expect(items[0].find('button').exists()).toBe(false)
    expect(items[1].text()).toContain('unknown address')
    expect(items[1].find('button').attributes('disabled')).toBeDefined()
    await wrapper.find('input[name=sessions_password]').setValue('pw')
    await items[1].find('button').trigger('click')
    await flushPromises()
    expect(api.endSession).toHaveBeenCalledWith(2, 'pw')
    expect(wrapper.findAll('[data-testid=session]')).toHaveLength(1)
    // Nothing else to sign out.
    expect(wrapper.text()).not.toContain('Sign out all other devices')
  })

  it('signs out all other devices', async () => {
    api.listSessions.mockResolvedValueOnce([here, phone]).mockResolvedValueOnce([here])
    api.endOtherSessions.mockResolvedValueOnce(1)
    const wrapper = mount(SessionList)
    await flushPromises()
    await wrapper.find('input[name=sessions_password]').setValue('pw')
    const button = wrapper.findAll('button').find((b) => b.text().includes('all other'))
    await button.trigger('click')
    await flushPromises()
    expect(api.endOtherSessions).toHaveBeenCalledWith('pw')
    expect(wrapper.find('[role=status]').text()).toBe('Signed out 1 other device.')
  })

  it('shows a wrong password next to the field', async () => {
    api.listSessions.mockResolvedValue([here, phone])
    api.endSession.mockRejectedValueOnce(
      new ApiError(400, { password: ['That is not your current password.'] }),
    )
    const wrapper = mount(SessionList)
    await flushPromises()
    await wrapper.find('input[name=sessions_password]').setValue('nope')
    await wrapper.findAll('[data-testid=session]')[1].find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.field-error').text()).toBe('That is not your current password.')
  })
})
