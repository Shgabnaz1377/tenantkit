import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const downloads = vi.hoisted(() => ({ downloadBlob: vi.fn(), today: () => '2026-12-24' }))
vi.mock('../src/util/download.js', () => downloads)

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

const MEMBERS = [
  { id: 1, user_id: 10, username: 'alice', email: 'a@x.io', role: 'owner', is_you: false },
  { id: 2, user_id: 11, username: 'carol', email: 'c@x.io', role: 'admin', is_you: false },
  {
    id: 3,
    user_id: 12,
    username: 'dave',
    email: '',
    role: 'member',
    is_you: false,
    projects_owned: 2,
  },
  {
    id: 4,
    user_id: 13,
    username: 'gone',
    email: '',
    role: 'member',
    is_you: false,
    is_active: false,
  },
]

const INVITATIONS = [
  {
    id: 7,
    identifier: 'erin@example.com',
    role: 'admin',
    invited_by: 'alice',
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2026-12-15T10:00:00Z',
  },
]

async function mountAs(role, you) {
  vi.resetModules()
  localStorage.clear()
  const members = MEMBERS.map((m) => ({ ...m, is_you: m.username === you }))
  let demoted = false
  const fetchMock = vi.fn(async (url, init) => {
    const key = `${init.method} ${url}`
    if (key === 'POST /api/auth/login/') {
      const tenant = { slug: 'acme', name: 'Acme', role, onboarded: true }
      return jsonResponse(200, { access: 'a', refresh: 'r', tenant, tenants: [tenant] })
    }
    if (key === 'GET /api/tenant/theme/') return jsonResponse(200, { tenant: 'acme' })
    if (key === 'GET /api/members/') return jsonResponse(200, members)
    if (key === 'GET /api/invitations/') {
      if (role === 'member') throw new Error('members must not ask for invitations')
      return jsonResponse(200, INVITATIONS)
    }
    if (key === 'POST /api/invitations/') return jsonResponse(201, INVITATIONS[0])
    if (key === 'GET /api/invite-links/') return jsonResponse(200, [])
    if (key === 'GET /api/members/export/') {
      return { ok: true, status: 200, blob: async () => new Blob(['username\n']) }
    }
    if (key === 'PATCH /api/members/3/') return jsonResponse(200, { ...members[2], role: 'admin' })
    if (key === 'PATCH /api/members/2/') {
      // carol may change her own role; anyone else changing hers is refused here.
      if (you !== 'carol') return jsonResponse(400, { detail: 'Not now.' })
      demoted = true
      return jsonResponse(200, { ...members[1], role: 'member' })
    }
    if (key === 'GET /api/tenants/') {
      return jsonResponse(200, [{ slug: 'acme', name: 'Acme', role: demoted ? 'member' : role }])
    }
    throw new Error(`Unexpected request: ${key}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const session = await import('../src/auth/session.js')
  await session.login(you, 'pw')
  const { default: MembersView } = await import('../src/views/MembersView.vue')
  const wrapper = mount(MembersView, {
    global: {
      mocks: { $router: {} },
      stubs: {
        RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' },
      },
    },
  })
  await flushPromises()
  return { wrapper, fetchMock, session }
}

const rowOf = (wrapper, username) =>
  wrapper.findAll('li').find((li) => li.text().includes(username))

describe('MembersView', () => {
  it('lets an owner change any role, including granting owner', async () => {
    const { wrapper } = await mountAs('owner', 'alice')
    expect(wrapper.findAll('li select')).toHaveLength(4)
    const options = rowOf(wrapper, 'dave')
      .findAll('option')
      .map((o) => o.text())
    expect(options).toEqual(['member', 'admin', 'owner'])
    expect(rowOf(wrapper, 'alice').text()).toContain('you')
    expect(rowOf(wrapper, 'alice').text()).toContain('Leave')
  })

  it('links to the projects a member owns, and marks a deactivated account', async () => {
    const { wrapper } = await mountAs('member', 'dave')
    const link = rowOf(wrapper, 'dave').get('[data-testid=member-projects]')
    expect(link.text()).toBe('Owns 2 projects')
    expect(JSON.parse(link.attributes('data-to'))).toEqual({
      name: 'projects',
      query: { owner: 'dave' },
    })
    expect(rowOf(wrapper, 'alice').find('[data-testid=member-projects]').exists()).toBe(false)
    expect(rowOf(wrapper, 'gone').text()).toContain('deactivated')
  })

  it('lets managers download the member list; members get no button', async () => {
    const { wrapper, fetchMock } = await mountAs('admin', 'carol')
    const button = wrapper.findAll('button').find((b) => b.text().startsWith('Download the member'))
    await button.trigger('click')
    await flushPromises()
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/members/export/')).toBe(true)
    expect(downloads.downloadBlob).toHaveBeenCalledWith(
      expect.any(Blob),
      'acme-members-2026-12-24.csv',
    )
    const member = await mountAs('member', 'dave')
    expect(member.wrapper.text()).not.toContain('Download the member list')
  })

  it('does not let an admin edit an owner or grant owner', async () => {
    const { wrapper } = await mountAs('admin', 'carol')
    expect(rowOf(wrapper, 'alice').find('select').exists()).toBe(false)
    expect(rowOf(wrapper, 'alice').text()).not.toContain('Remove')
    const options = rowOf(wrapper, 'dave')
      .findAll('option')
      .map((o) => o.text())
    expect(options).toEqual(['member', 'admin'])
  })

  it('shows a plain member read-only roles and only a Leave button', async () => {
    const { wrapper } = await mountAs('member', 'dave')
    expect(wrapper.findAll('li select')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('Invite someone')
    expect(wrapper.find('[data-testid="invitations"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Remove')
    expect(rowOf(wrapper, 'dave').text()).toContain('Leave')
  })

  it('shows pending invitations to managers and sends new ones', async () => {
    const { wrapper, fetchMock } = await mountAs('admin', 'carol')
    expect(wrapper.find('[data-testid="invitations"]').text()).toContain('erin@example.com')
    await wrapper.find('input[name="user"]').setValue('  frank ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/invitations/' && init.method === 'POST',
    )
    expect(JSON.parse(post[1].body)).toEqual({ user: 'frank', role: 'member' })
    expect(wrapper.text()).toContain('Invited frank.')
  })

  it('sends a pending invitation again, as the same role', async () => {
    const { wrapper, fetchMock } = await mountAs('admin', 'carol')
    await wrapper.get('button[aria-label="Send again to erin@example.com"]').trigger('click')
    await flushPromises()
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/invitations/' && init.method === 'POST',
    )
    expect(JSON.parse(post[1].body)).toEqual({
      user: 'erin@example.com',
      role: 'admin',
      resend: true,
    })
    expect(wrapper.text()).toContain('Sent the invitation for erin@example.com again')
  })

  it('sends a role change and reloads', async () => {
    const { wrapper, fetchMock } = await mountAs('owner', 'alice')
    await rowOf(wrapper, 'dave').find('select').setValue('admin')
    await flushPromises()
    const patch = fetchMock.mock.calls.find(([, init]) => init.method === 'PATCH')
    expect(patch[0]).toBe('/api/members/3/')
    expect(JSON.parse(patch[1].body)).toEqual({ role: 'admin' })
    expect(wrapper.text()).toContain('dave is now admin.')
  })
})

describe('MembersView last owner', () => {
  it('disables leaving and re-roling the only owner', async () => {
    const { wrapper } = await mountAs('owner', 'alice')
    const row = rowOf(wrapper, 'alice')
    expect(row.find('select').attributes('disabled')).toBeDefined()
    expect(row.find('button').attributes('disabled')).toBeDefined()
    expect(row.find('button').attributes('title')).toMatch(/needs an owner/)
    expect(rowOf(wrapper, 'dave').find('select').attributes('disabled')).toBeUndefined()
  })

  it('puts the menu back when a role change fails', async () => {
    const { wrapper } = await mountAs('owner', 'alice')
    const select = rowOf(wrapper, 'carol').find('select')
    await select.setValue('member')
    await flushPromises()
    expect(wrapper.text()).toContain('Not now.')
    expect(select.element.value).toBe('admin')
  })

  it('changing your own role updates what you may do', async () => {
    const { wrapper, session } = await mountAs('admin', 'carol')
    expect(session.canManageTenant()).toBe(true)
    await rowOf(wrapper, 'carol').find('select').setValue('member')
    await flushPromises()
    expect(session.canManageTenant()).toBe(false)
  })
})
