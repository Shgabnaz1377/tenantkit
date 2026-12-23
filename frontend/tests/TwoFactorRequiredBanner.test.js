import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

const waiting = vi.hoisted(() => ({ list: [] }))
vi.mock('../src/auth/session.js', () => ({ tenantsNeedingTwoFactor: () => waiting.list }))

const { default: Banner } = await import('../src/components/TwoFactorRequiredBanner.vue')
const options = { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } }

describe('TwoFactorRequiredBanner', () => {
  it('is hidden when nothing waits', () => {
    waiting.list = []
    expect(mount(Banner, options).find('[data-testid=two-factor-required]').exists()).toBe(false)
  })

  it('names the tenant that asks', () => {
    waiting.list = [{ slug: 'acme', name: 'Acme' }]
    const text = mount(Banner, options).text()
    expect(text).toContain(
      'Acme asks every member to use two-factor sign-in. Turn it on to open it.',
    )
  })

  it('names several', () => {
    waiting.list = ['Acme', 'Globex', 'Initech'].map((name) => ({ slug: name, name }))
    expect(mount(Banner, options).text()).toContain('Acme, Globex and Initech ask every member')
  })
})
