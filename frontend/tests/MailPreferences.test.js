import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const prefs = vi.hoisted(() => ({ get: vi.fn(), set: vi.fn() }))
vi.mock('../src/auth/session.js', () => ({
  getMailPreferences: prefs.get,
  setMailPreferences: prefs.set,
}))

const { default: MailPreferences } = await import('../src/components/MailPreferences.vue')

describe('MailPreferences', () => {
  it('shows the setting and saves a change', async () => {
    prefs.get.mockResolvedValueOnce({ mentions: true })
    prefs.set.mockResolvedValueOnce({ mentions: false })
    const wrapper = mount(MailPreferences)
    await flushPromises()
    const box = wrapper.get('input[name=mail_mentions]')
    expect(box.element.checked).toBe(true)
    await box.setValue(false)
    await flushPromises()
    expect(prefs.set).toHaveBeenCalledWith({ mentions: false })
    expect(wrapper.text()).toContain('Saved.')
  })

  it('due reminders have their own switch', async () => {
    prefs.get.mockResolvedValueOnce({ mentions: true, due_reminders: true })
    prefs.set.mockResolvedValueOnce({ mentions: true, due_reminders: false })
    const wrapper = mount(MailPreferences)
    await flushPromises()
    await wrapper.get('input[name=mail_due_reminders]').setValue(false)
    await flushPromises()
    expect(prefs.set).toHaveBeenCalledWith({ due_reminders: false })
    expect(wrapper.get('input[name=mail_mentions]').element.checked).toBe(true)
  })

  it('two boxes saving at once keep each their own change', async () => {
    prefs.get.mockResolvedValueOnce({ mentions: true, due_reminders: true })
    let first
    prefs.set.mockReturnValueOnce(new Promise((resolve) => (first = resolve)))
    prefs.set.mockResolvedValueOnce({ mentions: false, due_reminders: false })
    const wrapper = mount(MailPreferences)
    await flushPromises()
    await wrapper.get('input[name=mail_mentions]').setValue(false)
    await wrapper.get('input[name=mail_due_reminders]').setValue(false)
    await flushPromises()
    first({ mentions: false, due_reminders: true }) // Answered before the second change.
    await flushPromises()
    expect(wrapper.get('input[name=mail_due_reminders]').element.checked).toBe(false)
    expect(wrapper.get('input[name=mail_mentions]').element.checked).toBe(false)
  })

  it('puts the box back when saving fails', async () => {
    prefs.get.mockResolvedValueOnce({ mentions: true })
    prefs.set.mockRejectedValueOnce(new ApiError(503, { detail: 'Try again.' }))
    const wrapper = mount(MailPreferences)
    await flushPromises()
    await wrapper.get('input[name=mail_mentions]').setValue(false)
    await flushPromises()
    expect(wrapper.get('input[name=mail_mentions]').element.checked).toBe(true)
    expect(wrapper.get('[role=alert]').text()).toBe('Try again.')
  })
})
