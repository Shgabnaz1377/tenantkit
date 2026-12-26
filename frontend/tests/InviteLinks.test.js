import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

import { nextTick, reactive } from 'vue'

const api = {
  listInviteLinks: vi.fn(),
  createInviteLink: vi.fn(),
  revokeInviteLink: vi.fn(),
  currentMembership: () => ({ name: 'Acme', slug: 'acme' }),
  showKeepsake: vi.fn(),
  session: reactive({ tenant: 'acme', sessionId: 0 }),
}
vi.mock('../src/auth/session.js', () => api)

const { default: InviteLinks } = await import('../src/components/InviteLinks.vue')

const link = {
  id: 4,
  role: 'member',
  max_uses: 5,
  uses: 2,
  allowed_domain: 'acme.com',
  created_by: 'alice',
  expires_at: '2026-12-30T00:00:00Z',
  usable: true,
}
const button = (wrapper, text) => wrapper.findAll('button').find((b) => b.text() === text)

beforeEach(() => {
  vi.clearAllMocks()
  api.listInviteLinks.mockResolvedValue([])
})
enableAutoUnmount(afterEach)

describe('InviteLinks', () => {
  it('makes a link and shows it once', async () => {
    api.listInviteLinks.mockResolvedValueOnce([]).mockResolvedValueOnce([link])
    api.createInviteLink.mockResolvedValueOnce({ ...link, url: 'https://app/join?token=t' })
    const wrapper = mount(InviteLinks, { props: { isOwner: false } })
    await flushPromises()
    expect(wrapper.findAll('select[name=link_role] option').map((o) => o.text())).toEqual([
      'member',
    ])
    await wrapper.find('input[name=link_uses]').setValue('5')
    await wrapper.find('input[name=link_domain]').setValue(' acme.com ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.createInviteLink).toHaveBeenCalledWith({
      role: 'member',
      expiresInDays: 7,
      maxUses: 5,
      allowedDomain: 'acme.com',
    })
    expect(wrapper.find('[data-testid=new-invite-link-url]').text()).toBe(
      'https://app/join?token=t',
    )
    expect(wrapper.find('[data-testid=invite-links]').text()).toContain('2 of 5 uses')
    expect(wrapper.find('[data-testid=invite-links]').text()).toContain('@acme.com only')
  })

  it('lets owners hand out admin, and revokes', async () => {
    api.listInviteLinks
      .mockResolvedValueOnce([{ ...link, role: 'admin', usable: false }])
      .mockResolvedValueOnce([])
    const wrapper = mount(InviteLinks, { props: { isOwner: true } })
    await flushPromises()
    expect(wrapper.find('select[name=link_role]').text()).toContain('admin')
    expect(wrapper.text()).toContain('no longer works')
    await button(wrapper, 'Revoke').trigger('click')
    await flushPromises()
    expect(api.revokeInviteLink).toHaveBeenCalledWith(4)
  })

  it('hides Revoke on admin links for admins', async () => {
    api.listInviteLinks.mockResolvedValueOnce([{ ...link, role: 'admin' }])
    const wrapper = mount(InviteLinks, { props: { isOwner: false } })
    await flushPromises()
    expect(button(wrapper, 'Revoke')).toBeUndefined()
  })

  it('an older load’s answer for the same tenant doesn’t replace a newer one', async () => {
    let first
    api.listInviteLinks
      .mockImplementationOnce(() => new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([])
    const wrapper = mount(InviteLinks, { props: { isOwner: true } })
    api.session.tenant = 'globex'
    await flushPromises()
    api.session.tenant = 'acme'
    await flushPromises()
    first([link]) // The first acme answer, from before the two switches.
    await flushPromises()
    expect(wrapper.text()).not.toContain('acme.com')
  })

  it('an admin pick goes back to member when admin is no longer offered', async () => {
    const wrapper = mount(InviteLinks, { props: { isOwner: true } })
    await flushPromises()
    await wrapper.get('select[name=link_role]').setValue('admin')
    await wrapper.setProps({ isOwner: false })
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.createInviteLink.mock.calls[0][0].role).toBe('member')
  })

  it('forgets the old tenant’s links, and the one just made, on a tenant switch', async () => {
    api.listInviteLinks.mockResolvedValueOnce([]).mockResolvedValueOnce([link])
    api.createInviteLink.mockResolvedValueOnce({ ...link, url: 'https://app/join?token=t' })
    const wrapper = mount(InviteLinks, { props: { isOwner: true } })
    await flushPromises()
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid=new-invite-link]').exists()).toBe(true)
    api.listInviteLinks.mockResolvedValueOnce([])
    api.session.tenant = 'globex'
    await nextTick()
    await flushPromises()
    expect(wrapper.find('[data-testid=new-invite-link]').exists()).toBe(false)
    expect(wrapper.find('[data-testid=invite-links]').exists()).toBe(false)
    expect(api.listInviteLinks).toHaveBeenCalledTimes(3)
    api.session.tenant = 'acme'
  })

  it('shows field errors', async () => {
    api.listInviteLinks.mockResolvedValue([])
    const error = Object.assign(new Error('Bad'), {
      data: { allowed_domain: ['Enter a domain such as example.com.'] },
    })
    api.createInviteLink.mockRejectedValueOnce(error)
    const wrapper = mount(InviteLinks)
    await flushPromises()
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('.field-error').text()).toContain('example.com')
  })

  it('a link made just before a switch is shown once, saying which tenant it joins', async () => {
    let made
    api.listInviteLinks.mockResolvedValue([])
    api.createInviteLink.mockReturnValueOnce(new Promise((resolve) => (made = resolve)))
    const wrapper = mount(InviteLinks, { props: { isOwner: false } })
    await flushPromises()
    await wrapper.find('form').trigger('submit')
    api.session.tenant = 'globex'
    await flushPromises()
    made({ id: 9, url: 'https://app.example.com/join?token=abc' })
    await flushPromises()
    expect(api.showKeepsake).toHaveBeenCalledWith(
      'Invite link',
      'https://app.example.com/join?token=abc',
      'Acme',
      0,
    )
    api.session.tenant = 'acme'
  })
})
