import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import TenantSwitcher from '../src/components/TenantSwitcher.vue'

const tenants = [
  { slug: 'acme', name: 'Acme', role: 'owner' },
  { slug: 'globex', name: 'Globex', role: 'member' },
]

describe('TenantSwitcher', () => {
  it('lists tenants and marks the current one', () => {
    const wrapper = mount(TenantSwitcher, { props: { tenants, current: 'globex' } })
    const options = wrapper.findAll('option')
    expect(options.map((o) => o.text())).toEqual(['Acme (owner)', 'Globex (member)'])
    expect(wrapper.find('select').element.value).toBe('globex')
  })

  it('emits switch with the chosen slug', async () => {
    const wrapper = mount(TenantSwitcher, { props: { tenants, current: 'acme' } })
    await wrapper.find('select').setValue('globex')
    expect(wrapper.emitted('switch')).toEqual([['globex']])
  })

  it('is disabled with a single tenant or when asked', () => {
    const single = mount(TenantSwitcher, {
      props: { tenants: tenants.slice(0, 1), current: 'acme' },
    })
    expect(single.find('select').attributes('disabled')).toBeDefined()
    const busy = mount(TenantSwitcher, { props: { tenants, current: 'acme', disabled: true } })
    expect(busy.find('select').attributes('disabled')).toBeDefined()
  })

  it('without a tenant, asks for one even with a single tenant to pick', async () => {
    const wrapper = mount(TenantSwitcher, {
      props: { tenants: tenants.slice(0, 1), current: null },
    })
    expect(wrapper.find('select').attributes('disabled')).toBeUndefined()
    expect(wrapper.findAll('option').map((o) => o.text())).toEqual([
      'Choose a tenant',
      'Acme (owner)',
    ])
    await wrapper.find('select').setValue('acme')
    expect(wrapper.emitted('switch')).toEqual([['acme']])
  })

  it('marks tenants that need two-factor, for someone without it', () => {
    const asking = [{ ...tenants[0], requires_two_factor: true }, tenants[1]]
    const without = mount(TenantSwitcher, {
      props: { tenants: asking, current: 'globex', twoFactor: false },
    })
    expect(without.findAll('option').map((o) => o.text())).toEqual([
      'Acme (owner, needs two-factor)',
      'Globex (member)',
    ])
    const withIt = mount(TenantSwitcher, { props: { tenants: asking, current: 'globex' } })
    expect(withIt.findAll('option')[0].text()).toBe('Acme (owner)')
  })

  it('keeps showing the current tenant until the switch succeeds', async () => {
    const wrapper = mount(TenantSwitcher, { props: { tenants, current: 'acme' } })
    await wrapper.find('select').setValue('globex')
    expect(wrapper.find('select').element.value).toBe('acme') // Refused: stays.
    await wrapper.setProps({ current: 'globex' })
    expect(wrapper.find('select').element.value).toBe('globex')
  })
})
