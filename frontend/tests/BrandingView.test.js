import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('../src/auth/session.js', () => ({
  api: { patch: vi.fn() },
  canManageTenant: () => true,
  loadTheme: vi.fn(async () => {}),
  setTheme: vi.fn(),
  setEditingTheme: vi.fn(),
  isDarkNow: vi.fn(() => false),
  session: {
    tenant: 'acme',
    theme: {
      primary_color: '#4F46E5',
      secondary_color: '#0EA5E9',
      background_color: '#FFFFFF',
      text_color: '#111827',
      logo_url: '',
      font_family: 'Inter, sans-serif',
    },
  },
}))

const session = await import('../src/auth/session.js')
const { default: BrandingView } = await import('../src/views/BrandingView.vue')

const checks = (wrapper) =>
  wrapper.findAll('[data-testid=contrast-check]').map((li) => li.classes('contrast--ok'))

describe('BrandingView contrast check', () => {
  it('passes the default theme', () => {
    expect(checks(mount(BrandingView))).toEqual([true, true, true])
  })

  it('flags light grey text on white as it is typed', async () => {
    const wrapper = mount(BrandingView)
    await flushPromises() // Let the page load the saved theme first.
    await wrapper.find('input[name=text_color]').setValue('#BBBBBB')
    const first = wrapper.findAll('[data-testid=contrast-check]')[0]
    expect(first.classes()).toContain('contrast--low')
    expect(first.text()).toContain('needs 4.5:1')
  })

  it('edits the theme as saved, not darkened, and says so in dark mode', async () => {
    session.isDarkNow.mockReturnValue(true)
    const wrapper = mount(BrandingView)
    await flushPromises()
    expect(session.setEditingTheme).toHaveBeenLastCalledWith(true)
    expect(wrapper.find('[data-testid=branding-light-note]').exists()).toBe(true)
    wrapper.unmount()
    expect(session.setEditingTheme).toHaveBeenLastCalledWith(false)
    session.isDarkNow.mockReturnValue(false)
  })
})

describe('BrandingView saving', () => {
  it('says Saved even when the server writes the colour differently', async () => {
    const wrapper = mount(BrandingView)
    await flushPromises()
    // The colour picker gives lower case; the server answers in capitals.
    await wrapper.find('input[type=color]').setValue('#aa3355')
    session.loadTheme.mockImplementationOnce(async () => {
      session.session.theme = { ...session.session.theme, primary_color: '#AA3355' }
    })
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('Saved.')
  })
})
