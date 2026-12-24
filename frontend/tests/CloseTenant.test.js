import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const s = vi.hoisted(() => ({ members: [] }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../src/auth/session.js', () => ({
  api: { get: vi.fn(async () => s.members) },
  closeTenant: vi.fn(),
  session: { access: 'a' },
}))

const { default: CloseTenant } = await import('../src/components/CloseTenant.vue')

async function openFor(members) {
  s.members = members
  const wrapper = mount(CloseTenant, { props: { tenant: { slug: 'acme', name: 'Acme' } } })
  await wrapper.find('button').trigger('click')
  await flushPromises()
  return wrapper
}

describe('CloseTenant', () => {
  it('says how many other people lose access', async () => {
    const wrapper = await openFor([{ is_you: true }, { is_you: false }, { is_you: false }])
    expect(wrapper.get('[data-testid=close-others]').text()).toContain(
      '2 other people lose access to Acme at once',
    )
  })

  it('says nothing more when you are the only one', async () => {
    const wrapper = await openFor([{ is_you: true }])
    expect(wrapper.find('[data-testid=close-others]').exists()).toBe(false)
    expect(wrapper.find('input[name=confirm_slug]').exists()).toBe(true)
  })
})
