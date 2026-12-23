import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const resendVerification = vi.fn()
vi.mock('../src/auth/session.js', () => ({ resendVerification }))

const { default: VerifyEmailBanner } = await import('../src/components/VerifyEmailBanner.vue')

describe('VerifyEmailBanner', () => {
  it('sends the link again and says so', async () => {
    resendVerification.mockResolvedValueOnce(undefined)
    const wrapper = mount(VerifyEmailBanner)
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Check your inbox')
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it('explains the once-a-minute limit', async () => {
    resendVerification.mockRejectedValueOnce(Object.assign(new Error('Throttled'), { status: 429 }))
    const wrapper = mount(VerifyEmailBanner)
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Try again in a minute')
    expect(wrapper.find('button').exists()).toBe(true)
  })
})
