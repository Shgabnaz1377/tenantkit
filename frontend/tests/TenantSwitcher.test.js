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
})
