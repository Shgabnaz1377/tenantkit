import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

function project(id, name, owner, status = 'active') {
  return { id, name, owner, status, description: '', created_at: '', updated_at: '', version: 3 }
}

const downloads = vi.hoisted(() => ({ downloadBlob: vi.fn(), today: () => '2026-12-24' }))
vi.mock('../src/util/download.js', () => downloads)

const route = { query: {} }
const replace = vi.fn()
vi.mock('vue-router', () => ({ useRoute: () => route, useRouter: () => ({ replace }) }))

// PATCHes the test sees, and how it answers them (default: accept).
let patches = []
let answerPatch = () => jsonResponse(200, {})
let bulkCalls = []
let answerBulk = () => jsonResponse(200, { results: [] })
let posts = []
let handed = []
let answerHand = () => jsonResponse(200, {})
// The list itself fails to load (after a change, say).
let listFails = false
// Extra fields on "Mine" in the list (a due date, say).
let mine = {}
// Runs while a duplicate is on its way (a tenant switch, say).
let whileDuplicating = async () => {}
let whileCreating = async () => {}

async function mountAs(role, { pages = 1 } = {}) {
  vi.resetModules()
  localStorage.clear()
  const requests = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url, init) => {
      requests.push(`${init.method} ${url}`)
      if (url === '/api/auth/login/') {
        const tenant = { slug: 'acme', name: 'Acme', role, onboarded: true }
        return jsonResponse(200, {
          access: 'a',
          refresh: 'r',
          user: { id: 1, username: 'alice' },
          tenant,
          tenants: [tenant],
        })
      }
      if (url === '/api/tenant/theme/') return jsonResponse(200, { tenant: 'acme' })
      if (url === '/api/projects/bulk/') {
        const body = JSON.parse(init.body)
        bulkCalls.push(body)
        return answerBulk(body)
      }
      if (url === '/api/members/') {
        return jsonResponse(200, [
          { username: 'alice', is_active: true },
          { username: 'dave', is_active: true },
          { username: 'carl', is_active: true },
          { username: 'gone', is_active: false },
        ])
      }
      if (init.method === 'POST' && url.match(/^\/api\/projects\/\d+\/owner\/$/)) {
        handed.push({ url, ifMatch: init.headers['If-Match'], body: JSON.parse(init.body) })
        return answerHand()
      }
      if (init.method === 'POST' && url === '/api/projects/1/duplicate/') {
        await whileDuplicating()
        return jsonResponse(201, project(6, 'Mine (copy)', 'alice'))
      }
      if (init.method === 'POST' && url === '/api/projects/') {
        posts.push(JSON.parse(init.body))
        await whileCreating()
        return jsonResponse(201, project(5, 'New', 'alice'))
      }
      if (init.method === 'PATCH') {
        patches.push({ url, ifMatch: init.headers['If-Match'], body: JSON.parse(init.body) })
        return answerPatch(patches.length)
      }
      if (init.method === 'DELETE' && url.startsWith('/api/projects/')) {
        return { ok: true, status: 204, json: async () => null }
      }
      if (url.match(/^\/api\/projects\/\d+\/(restore|purge)\/$/)) {
        return jsonResponse(200, project(1, 'Mine', 'alice'))
      }
      if (url.startsWith('/api/projects/export/?')) {
        return { ok: true, status: 200, blob: async () => new Blob(['name\n']) }
      }
      if (url.startsWith('/api/projects/trash/')) {
        return jsonResponse(200, {
          count: 1,
          next: null,
          results: [
            {
              ...project(3, 'Old', 'alice'),
              deleted_by: 'alice',
              deleted_at: '2026-12-01T00:00:00Z',
              purge_at: '2026-12-31T00:00:00Z',
            },
            { ...project(4, 'Bobs', 'bob'), deleted_by: 'bob', purge_at: '2026-12-31T00:00:00Z' },
          ],
        })
      }
      if (init.method === 'GET' && url === '/api/projects/1/') {
        return jsonResponse(200, project(1, 'Mine', 'alice'))
      }
      if (init.method === 'GET' && url === '/api/projects/99/') {
        return jsonResponse(404, { detail: 'Not found.' })
      }
      if (init.method === 'GET' && url === '/api/projects/1/comments/') {
        return jsonResponse(200, { results: [], next: null })
      }
      if (url.startsWith('/api/projects/?')) {
        if (listFails) return jsonResponse(503, { detail: 'The list is unavailable.' })
        const page = Number(new URL(url, 'http://x').searchParams.get('page'))
        return jsonResponse(200, {
          count: pages * 50,
          next: page < pages ? 'more' : null,
          results: [{ ...project(1, 'Mine', 'alice'), ...mine }, project(2, 'Theirs', 'bob')],
        })
      }
      // The server's list: globex was joined in another tab.
      const acme = { slug: 'acme', name: 'Acme', role, onboarded: true }
      const globex = { slug: 'globex', name: 'Globex', role: 'member', onboarded: true }
      if (init.method === 'GET' && url === '/api/tenants/') return jsonResponse(200, [acme, globex])
      if (init.method === 'POST' && url === '/api/auth/refresh/') {
        return jsonResponse(200, { access: 'a2', tenant: globex, tenants: [acme, globex] })
      }
      throw new Error(`Unexpected request: ${init.method} ${url}`)
    }),
  )
  const session = await import('../src/auth/session.js')
  await session.login('alice', 'pw')
  const { default: ProjectsView } = await import('../src/views/ProjectsView.vue')
  const wrapper = mount(ProjectsView)
  await flushPromises()
  return { wrapper, requests }
}

const rowOf = (wrapper, name) => wrapper.findAll('li').find((li) => li.text().includes(name))

describe('ProjectsView', () => {
  it('opens the comments a mention mail links to, then tidies the address', async () => {
    route.query = { comments: '1', status: 'x' }
    const { wrapper, requests } = await mountAs('member')
    route.query = {}
    expect(replace).toHaveBeenCalledWith({ query: { status: 'x' } })
    expect(wrapper.get('[data-testid=linked-comments]').text()).toContain('Comments on Mine')
    // The comments panel is fetched on first use, so its request comes a moment later.
    await vi.waitFor(() => expect(requests).toContain('GET /api/projects/1/comments/'))
    expect(requests.filter((r) => r.startsWith('GET /api/projects/?'))).toHaveLength(1)
    await wrapper.get('[data-testid=linked-comments] button').trigger('click')
    expect(wrapper.find('[data-testid=linked-comments]').exists()).toBe(false)
  })

  it('a due reminder mail: drops the tenant from the address and filters', async () => {
    replace.mockClear()
    route.query = { tenant: 'acme', due: 'soon' }
    const { wrapper, requests } = await mountAs('member')
    route.query = {}
    expect(replace).toHaveBeenCalledWith({ query: { due: 'soon' } })
    expect(wrapper.find('[data-testid=linked-comments]').exists()).toBe(false)
    const lists = requests.filter((r) => r.startsWith('GET /api/projects/?'))
    expect(lists).toHaveLength(1)
    expect(lists[0]).toContain('due=soon')
  })

  it('a link for a tenant they are not in says so', async () => {
    route.query = { tenant: 'elsewhere', due: 'soon' }
    const { wrapper, requests } = await mountAs('member')
    route.query = {}
    expect(requests).toContain('GET /api/tenants/') // Asked again before refusing.
    expect(wrapper.get('[role=alert]').text()).toBe('That link is for a tenant you are not in.')
  })

  it('a link for a tenant joined in another tab moves into it', async () => {
    route.query = { tenant: 'globex', due: 'soon' }
    const { wrapper } = await mountAs('member')
    route.query = {}
    const { session } = await import('../src/auth/session.js')
    expect(session.tenant).toBe('globex')
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
  })

  it('from the Members page: one member’s projects, until asked for everyone’s', async () => {
    route.query = { owner: 'dave' }
    const { wrapper, requests } = await mountAs('member')
    route.query = {}
    const lists = () => requests.filter((r) => r.startsWith('GET /api/projects/?'))
    expect(lists().at(-1)).toContain('owner=dave')
    expect(wrapper.get('[data-testid=owner-filter]').text()).toContain('owned by dave')
    await wrapper.get('[data-testid=owner-filter] button').trigger('click')
    await flushPromises()
    expect(lists().at(-1)).not.toContain('owner=')
    expect(wrapper.find('[data-testid=owner-filter]').exists()).toBe(false)
  })

  it('"Only mine" lists the projects the viewer owns', async () => {
    const { wrapper, requests } = await mountAs('member')
    const lists = () => requests.filter((r) => r.startsWith('GET /api/projects/?'))
    await wrapper.get('input[name=only-mine]').setValue(true)
    await flushPromises()
    expect(lists().at(-1)).toContain('owner=alice')
    expect(wrapper.find('[data-testid=owner-filter]').exists()).toBe(false)
    await wrapper.get('input[name=only-mine]').setValue(false)
    await flushPromises()
    expect(lists().at(-1)).not.toContain('owner=')
  })

  it('downloads every project the list shows, with its filters, as CSV', async () => {
    const { wrapper, requests } = await mountAs('member')
    await wrapper.get('select[name=status-filter]').setValue('done')
    await flushPromises()
    const button = wrapper.findAll('button').find((b) => b.text() === 'Download CSV')
    await button.trigger('click')
    await flushPromises()
    const asked = requests.find((r) => r.startsWith('GET /api/projects/export/?'))
    const params = new URLSearchParams(asked.split('?')[1])
    expect(params.get('status')).toBe('done')
    expect(params.get('ordering')).toBe('-created_at')
    expect(params.has('page')).toBe(false)
    expect(downloads.downloadBlob).toHaveBeenCalledWith(
      expect.any(Blob),
      'acme-projects-2026-12-24.csv',
    )
  })

  it('duplicates a project and says what it made', async () => {
    const { wrapper, requests } = await mountAs('member')
    const before = requests.filter((r) => r.startsWith('GET /api/projects/?')).length
    await wrapper.get('button[aria-label="Duplicate Mine"]').trigger('click')
    await flushPromises()
    expect(requests).toContain('POST /api/projects/1/duplicate/')
    expect(requests.filter((r) => r.startsWith('GET /api/projects/?')).length).toBe(before + 1)
    expect(wrapper.get('[data-testid=copied]').text()).toContain(
      'Made “Mine (copy)”, owned by you.',
    )
  })

  it('says so when the linked project is gone', async () => {
    route.query = { comments: '99' }
    const { wrapper } = await mountAs('member')
    route.query = {}
    expect(wrapper.text()).toContain('That project is gone, or in the trash.')
  })

  it('toggles a project’s comments in its row', async () => {
    const { wrapper } = await mountAs('member')
    const button = rowOf(wrapper, 'Mine')
      .findAll('button')
      .find((b) => b.text() === 'Comments')
    await button.trigger('click')
    await flushPromises()
    expect(rowOf(wrapper, 'Mine').find('[data-testid=comments]').exists()).toBe(true)
    await button.trigger('click')
    expect(rowOf(wrapper, 'Mine').find('[data-testid=comments]').exists()).toBe(false)
  })

  it('offers Delete only where the API allows it', async () => {
    const { wrapper } = await mountAs('member')
    expect(rowOf(wrapper, 'Mine').text()).toContain('Delete')
    expect(rowOf(wrapper, 'Theirs').text()).not.toContain('Delete')
  })

  it('lets admins delete any project', async () => {
    const { wrapper } = await mountAs('admin')
    expect(rowOf(wrapper, 'Theirs').text()).toContain('Delete')
  })

  it('pages through results and asks the API for the right page', async () => {
    const { wrapper, requests } = await mountAs('member', { pages: 2 })
    expect(wrapper.text()).toContain('Page 1 of 2')
    const next = wrapper.findAll('.pager button').find((b) => b.text() === 'Next')
    await next.trigger('click')
    await flushPromises()
    expect(requests.at(-1)).toContain('page=2')
    expect(wrapper.text()).toContain('Page 2 of 2')
  })

  it('debounces search and sends it with the ordering', async () => {
    vi.useFakeTimers()
    const { wrapper, requests } = await mountAs('member')
    const before = requests.length
    const input = wrapper.find('input[type="search"]')
    for (const text of ['r', 'ro', 'rocket']) await input.setValue(text)
    await vi.advanceTimersByTimeAsync(300)
    vi.useRealTimers()
    await flushPromises()
    const searches = requests.slice(before).filter((r) => r.includes('search='))
    expect(searches).toHaveLength(1)
    expect(searches[0]).toContain('search=rocket')
    expect(searches[0]).toContain('ordering=-created_at')
  })

  describe('handing a project on', () => {
    it('offers it where allowed, lists other active members, sends the version', async () => {
      handed = []
      const { wrapper } = await mountAs('member')
      expect(rowOf(wrapper, 'Theirs').text()).not.toContain('Hand on')
      await rowOf(wrapper, 'Mine')
        .findAll('button')
        .find((b) => b.text() === 'Hand on')
        .trigger('click')
      await flushPromises()
      const picker = wrapper.get('[data-testid=hand-on]')
      const options = picker.findAll('option').map((o) => o.text())
      expect(options).toEqual(['carl', 'dave']) // Not the owner, not a deactivated account.
      await picker.get('select').setValue('dave')
      await picker.trigger('submit')
      await flushPromises()
      expect(handed).toEqual([
        { url: '/api/projects/1/owner/', ifMatch: '"3"', body: { user: 'dave' } },
      ])
      expect(wrapper.find('[data-testid=hand-on]').exists()).toBe(false)
    })

    it('a hand-on that saves doesn’t close another project’s picker', async () => {
      let given
      answerHand = () => new Promise((resolve) => (given = resolve))
      const { wrapper } = await mountAs('admin')
      const handOn = (name) =>
        rowOf(wrapper, name)
          .findAll('button')
          .find((b) => b.text() === 'Hand on')
          .trigger('click')
      await handOn('Mine')
      await flushPromises()
      await wrapper.get('[data-testid=hand-on]').trigger('submit')
      await handOn('Theirs')
      await flushPromises()
      given(jsonResponse(200, {}))
      await flushPromises()
      expect(rowOf(wrapper, 'Theirs').find('[data-testid=hand-on]').exists()).toBe(true)
      answerHand = () => jsonResponse(200, {})
    })

    it('a hand-on that saves keeps the reload’s own error on show', async () => {
      const { wrapper } = await mountAs('admin')
      await rowOf(wrapper, 'Theirs')
        .findAll('button')
        .find((b) => b.text() === 'Hand on')
        .trigger('click')
      await flushPromises()
      listFails = true
      try {
        await wrapper.get('[data-testid=hand-on]').trigger('submit')
        await flushPromises()
        expect(wrapper.text()).toContain('The list is unavailable.')
      } finally {
        listFails = false
      }
    })

    it('says why it was refused', async () => {
      answerHand = () => jsonResponse(400, { user: ['Choose an active member of this tenant.'] })
      const { wrapper } = await mountAs('admin')
      await rowOf(wrapper, 'Theirs')
        .findAll('button')
        .find((b) => b.text() === 'Hand on')
        .trigger('click')
      await flushPromises()
      await wrapper.get('[data-testid=hand-on]').trigger('submit')
      await flushPromises()
      expect(wrapper.get('[role=alert]').text()).toBe('Choose an active member of this tenant.')
      answerHand = () => jsonResponse(200, {})
    })

    it('says why, when the reason comes as a plain string', async () => {
      // The view raises it outside a serializer, so DRF sends a string, not a list.
      answerHand = () => jsonResponse(400, { user: 'Choose an active member of this tenant.' })
      const { wrapper } = await mountAs('admin')
      await rowOf(wrapper, 'Theirs')
        .findAll('button')
        .find((b) => b.text() === 'Hand on')
        .trigger('click')
      await flushPromises()
      await wrapper.get('[data-testid=hand-on]').trigger('submit')
      await flushPromises()
      expect(wrapper.get('[role=alert]').text()).toBe('Choose an active member of this tenant.')
      answerHand = () => jsonResponse(200, {})
    })
  })

  describe('due dates', () => {
    const today = new Date()
    const iso = (d) =>
      `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

    it('shows when a project is due, and flags it overdue', async () => {
      mine = { due_on: iso(today), is_overdue: false }
      let { wrapper } = await mountAs('member')
      expect(rowOf(wrapper, 'Mine').get('[data-testid=due]').text()).toBe('Due today')
      expect(rowOf(wrapper, 'Mine').find('.badge--overdue').exists()).toBe(false)
      expect(rowOf(wrapper, 'Theirs').find('[data-testid=due]').exists()).toBe(false)

      mine = { due_on: '2020-01-02', is_overdue: true }
      ;({ wrapper } = await mountAs('member'))
      expect(rowOf(wrapper, 'Mine').get('[data-testid=due]').text()).toMatch(/^Was due /)
      expect(rowOf(wrapper, 'Mine').get('.badge--overdue').text()).toBe('overdue')
      mine = {}
    })

    it('a new project can have one; an empty field sends none', async () => {
      posts = []
      const { wrapper } = await mountAs('member')
      await wrapper.find('input[name=name]').setValue('Apollo')
      await wrapper.find('input[name=due]').setValue('2027-03-31')
      await wrapper.find('input[name=name]').element.form.dispatchEvent(new Event('submit'))
      await flushPromises()
      await wrapper.find('input[name=name]').setValue('Gemini')
      await wrapper.find('input[name=name]').element.form.dispatchEvent(new Event('submit'))
      await flushPromises()
      expect(posts.map((p) => p.due_on)).toEqual(['2027-03-31', null])
    })

    it('editing changes or clears it', async () => {
      patches = []
      answerPatch = () => jsonResponse(200, {})
      mine = { due_on: '2027-03-31' }
      const { wrapper } = await mountAs('member')
      await rowOf(wrapper, 'Mine')
        .findAll('button')
        .find((b) => b.text() === 'Edit')
        .trigger('click')
      const field = wrapper.find('input[aria-label="Project due date"]')
      expect(field.element.value).toBe('2027-03-31')
      await field.setValue('')
      await wrapper.find('li form').trigger('submit')
      await flushPromises()
      expect(patches[0].body).toMatchObject({ due_on: null })
      mine = {}
    })

    it('filters by due, and a reminder link starts on "due in 7 days"', async () => {
      route.query = { due: 'soon' }
      const { wrapper, requests } = await mountAs('member')
      expect(requests.filter((r) => r.includes('/api/projects/?')).at(-1)).toContain('due=soon')
      route.query = {}
      await wrapper.find('select[name=due-filter]').setValue('overdue')
      await flushPromises()
      expect(requests.at(-1)).toContain('due=overdue')
      await wrapper.find('select[name=due-filter]').setValue('')
      await flushPromises()
      expect(requests.at(-1)).not.toContain('due=')
    })
  })

  it('moves to the trash without asking, and Undo restores', async () => {
    const confirm = vi.spyOn(window, 'confirm')
    const { wrapper, requests } = await mountAs('member')
    await rowOf(wrapper, 'Mine')
      .findAll('button')
      .find((b) => b.text() === 'Delete')
      .trigger('click')
    await flushPromises()
    expect(confirm).not.toHaveBeenCalled()
    expect(requests).toContain('DELETE /api/projects/1/')
    expect(wrapper.find('[data-testid=trashed]').text()).toContain('Moved “Mine” to the trash.')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Undo')
      .trigger('click')
    await flushPromises()
    expect(requests).toContain('POST /api/projects/1/restore/')
    expect(wrapper.find('[data-testid=trashed]').exists()).toBe(false)
  })

  it('shows the trash, restores and deletes for good where allowed', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const { wrapper, requests } = await mountAs('member')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Show trash')
      .trigger('click')
    await flushPromises()
    const trash = wrapper.find('[data-testid=trash]')
    expect(trash.text()).toContain('Deleted by alice')
    const rows = trash.findAll('li')
    expect(rows[1].text()).not.toContain('Restore') // bob's, and alice is a plain member.
    await rows[0]
      .findAll('button')
      .find((b) => b.text() === 'Restore')
      .trigger('click')
    await flushPromises()
    expect(requests).toContain('POST /api/projects/3/restore/')
    const again = wrapper.find('[data-testid=trash]').findAll('li')[0]
    await again
      .findAll('button')
      .find((b) => b.text() === 'Delete for good')
      .trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalled()
    expect(requests).toContain('POST /api/projects/3/purge/')
  })

  describe('edits that cross someone else’s', () => {
    const theirs = { ...project(1, 'Renamed', 'alice'), description: 'By bob', version: 4 }
    const stale = () =>
      jsonResponse(412, { detail: 'Someone changed this project.', code: 'stale', current: theirs })

    async function editMine() {
      patches = []
      answerPatch = (n) => (n === 1 ? stale() : jsonResponse(200, theirs))
      const { wrapper } = await mountAs('member')
      const edit = rowOf(wrapper, 'Mine')
        .findAll('button')
        .find((b) => b.text() === 'Edit')
      await edit.trigger('click')
      await wrapper.find('input[aria-label="Project name"]').setValue('My name')
      await wrapper.find('li form').trigger('submit')
      await flushPromises()
      return wrapper
    }

    it('sends the version it saw, and shows theirs when it changed', async () => {
      const wrapper = await editMine()
      expect(patches[0]).toMatchObject({ url: '/api/projects/1/', ifMatch: '"3"' })
      const notice = wrapper.find('[data-testid=edit-conflict]')
      expect(notice.text()).toContain('“Renamed”')
      expect(notice.text()).toContain('“By bob”')
    })

    it('saves mine over theirs once seen', async () => {
      const wrapper = await editMine()
      await wrapper
        .findAll('button')
        .find((b) => b.text() === 'Save mine over it')
        .trigger('click')
      await flushPromises()
      expect(patches[1]).toMatchObject({ ifMatch: '"4"', body: { name: 'My name' } })
      expect(wrapper.find('[data-testid=edit-conflict]').exists()).toBe(false)
      expect(wrapper.find('input[aria-label="Project name"]').exists()).toBe(false)
    })

    it('or starts again from theirs', async () => {
      const wrapper = await editMine()
      await wrapper
        .findAll('button')
        .find((b) => b.text() === 'Start from theirs')
        .trigger('click')
      expect(wrapper.find('input[aria-label="Project name"]').element.value).toBe('Renamed')
      expect(patches).toHaveLength(1)
    })

    it('a save doesn’t close another project’s edit opened while it saved', async () => {
      patches = []
      let saved
      answerPatch = () => new Promise((resolve) => (saved = resolve))
      const { wrapper } = await mountAs('admin')
      const editOf = (name) =>
        rowOf(wrapper, name)
          .findAll('button')
          .find((b) => b.text() === 'Edit')
      await editOf('Mine').trigger('click')
      await wrapper.find('li form').trigger('submit')
      await editOf('Theirs').trigger('click')
      await wrapper.find('input[aria-label="Project name"]').setValue('Half typed')
      saved(jsonResponse(200, {}))
      await flushPromises()
      expect(wrapper.find('input[aria-label="Project name"]').element.value).toBe('Half typed')
      answerPatch = () => jsonResponse(200, {})
    })

    it('a stale status change says so and reloads', async () => {
      patches = []
      answerPatch = stale
      const { wrapper, requests } = await mountAs('member')
      const before = requests.filter((r) => r.startsWith('GET /api/projects/?')).length
      await rowOf(wrapper, 'Mine').find('select').setValue('done')
      await flushPromises()
      expect(patches[0]).toMatchObject({ ifMatch: '"3"', body: { status: 'done' } })
      expect(wrapper.find('[role=alert]').text()).toContain('now shows it as it is')
      expect(requests.filter((r) => r.startsWith('GET /api/projects/?')).length).toBe(before + 1)
    })
  })

  describe('changing several at once', () => {
    const tick = (wrapper, name) => wrapper.find(`input[aria-label="Select ${name}"]`)
    const clickText = (wrapper, text) =>
      wrapper
        .findAll('button')
        .find((b) => b.text() === text)
        .trigger('click')

    it('sets the status of the ticked projects in one request', async () => {
      bulkCalls = []
      answerBulk = () => jsonResponse(200, { results: [] })
      const { wrapper } = await mountAs('member')
      await tick(wrapper, 'Mine').setValue(true)
      await tick(wrapper, 'Theirs').setValue(true)
      expect(wrapper.find('[data-testid=bulk-bar]').text()).toContain('2 selected')
      await wrapper.find('select[name=bulk-status]').setValue('archived')
      await clickText(wrapper, 'Apply')
      await flushPromises()
      expect(bulkCalls).toEqual([{ ids: [1, 2], action: 'set_status', status: 'archived' }])
      expect(wrapper.find('[data-testid=bulk-bar]').text()).toContain('Select all')
    })

    it('gives the ticked projects to someone in one request', async () => {
      bulkCalls = []
      answerBulk = () => jsonResponse(200, { results: [] })
      const { wrapper } = await mountAs('admin')
      await tick(wrapper, 'Mine').setValue(true)
      await tick(wrapper, 'Theirs').setValue(true)
      const picker = wrapper.get('select[name=bulk-owner]')
      await picker.trigger('focus')
      await flushPromises()
      expect(picker.findAll('option').map((o) => o.text())).toEqual([
        'someone…',
        'alice',
        'carl',
        'dave',
      ]) // Not a deactivated account.
      await picker.setValue('dave')
      await clickText(wrapper, 'Give')
      await flushPromises()
      expect(bulkCalls).toEqual([{ ids: [1, 2], action: 'set_owner', user: 'dave' }])
    })

    it('a member can only give away a selection that is all theirs', async () => {
      const { wrapper } = await mountAs('member')
      await tick(wrapper, 'Theirs').setValue(true)
      expect(wrapper.find('select[name=bulk-owner]').exists()).toBe(false)
    })

    it('offers the trash only when every ticked project could be deleted', async () => {
      const { wrapper } = await mountAs('member')
      await tick(wrapper, 'Mine').setValue(true)
      expect(wrapper.find('[data-testid=bulk-bar]').text()).toContain('Move to trash')
      await tick(wrapper, 'Theirs').setValue(true)
      expect(wrapper.find('[data-testid=bulk-bar]').text()).not.toContain('Move to trash')
    })

    it('trashes the page and undoes it in one go', async () => {
      bulkCalls = []
      answerBulk = () => jsonResponse(200, { results: [] })
      const { wrapper } = await mountAs('admin')
      await wrapper.find('input[aria-label="Select every project on this page"]').setValue(true)
      await clickText(wrapper, 'Move to trash')
      await flushPromises()
      expect(wrapper.find('[data-testid=trashed]').text()).toContain('Moved 2 projects')
      await clickText(wrapper, 'Undo')
      await flushPromises()
      expect(bulkCalls).toEqual([
        { ids: [1, 2], action: 'trash' },
        { ids: [1, 2], action: 'restore' },
      ])
      expect(wrapper.find('[data-testid=trashed]').exists()).toBe(false)
    })

    it('when one can’t come back, Undo brings back the rest and names it', async () => {
      bulkCalls = []
      answerBulk = (body) =>
        body.action === 'restore' && body.ids.length === 2
          ? jsonResponse(409, { detail: 'Name taken.', code: 'name_taken', ids: [2] })
          : jsonResponse(200, { results: [] })
      const { wrapper, requests } = await mountAs('admin')
      await wrapper.find('input[aria-label="Select every project on this page"]').setValue(true)
      await clickText(wrapper, 'Move to trash')
      await flushPromises()
      await clickText(wrapper, 'Undo')
      await flushPromises()
      expect(bulkCalls.map((b) => b.action)).toEqual(['trash', 'restore'])
      expect(requests).toContain('POST /api/projects/1/restore/')
      expect(wrapper.find('[role=alert]').text()).toBe('Restored 1, but not Theirs: Name taken.')
    })

    it('names the projects that stood in the way', async () => {
      answerBulk = () =>
        jsonResponse(403, { detail: 'Not allowed.', code: 'permission_denied', ids: [2] })
      const { wrapper } = await mountAs('admin')
      await tick(wrapper, 'Mine').setValue(true)
      await tick(wrapper, 'Theirs').setValue(true)
      await clickText(wrapper, 'Move to trash')
      await flushPromises()
      expect(wrapper.find('[role=alert]').text()).toBe('Not allowed. (Theirs)')
      expect(wrapper.find('[data-testid=bulk-bar]').text()).toContain('2 selected')
    })
  })

  it('projects trashed just before a tenant switch get no Undo bar in the new tenant', async () => {
    const { wrapper } = await mountAs('admin')
    const session = await import('../src/auth/session.js')
    const before = answerBulk
    answerBulk = async () => {
      await session.switchTenant('globex') // While the trash is on its way.
      return jsonResponse(200, { results: [] })
    }
    try {
      await wrapper.find('input[aria-label="Select every project on this page"]').setValue(true)
      await wrapper
        .findAll('button')
        .find((b) => b.text() === 'Move to trash')
        .trigger('click')
      await flushPromises()
      expect(session.session.tenant).toBe('globex')
      expect(wrapper.text()).not.toContain('Undo')
    } finally {
      answerBulk = before
    }
  })

  it('an Undo half refused after a switch sends nothing to the new tenant', async () => {
    const { wrapper, requests } = await mountAs('admin')
    const session = await import('../src/auth/session.js')
    const before = answerBulk
    bulkCalls = []
    answerBulk = async (body) => {
      if (body.action !== 'restore') return jsonResponse(200, { results: [] })
      await session.switchTenant('globex') // While the restore is on its way.
      return jsonResponse(409, { detail: 'Name taken.', code: 'name_taken', ids: [2] })
    }
    try {
      await wrapper.find('input[aria-label="Select every project on this page"]').setValue(true)
      await wrapper
        .findAll('button')
        .find((b) => b.text() === 'Move to trash')
        .trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text() === 'Undo')
        .trigger('click')
      await flushPromises()
      expect(session.session.tenant).toBe('globex')
      expect(bulkCalls.map((b) => b.action)).toEqual(['trash', 'restore'])
      expect(requests).not.toContain('POST /api/projects/1/restore/')
    } finally {
      answerBulk = before
    }
  })

  it('a create that finishes after a switch keeps what was typed for the new tenant', async () => {
    const { wrapper } = await mountAs('owner')
    const session = await import('../src/auth/session.js')
    whileCreating = async () => {
      await session.switchTenant('globex')
      await wrapper.find('input[name=name]').setValue('For Globex') // Typed meanwhile.
    }
    try {
      await wrapper.find('input[name=name]').setValue('For Acme')
      await wrapper.find('input[name=name]').element.form.dispatchEvent(new Event('submit'))
      await flushPromises()
      expect(session.session.tenant).toBe('globex')
      expect(wrapper.find('input[name=name]').element.value).toBe('For Globex')
    } finally {
      whileCreating = async () => {}
    }
  })

  it('a switch drops the old tenant’s “copy made” notice', async () => {
    route.query = {}
    const { wrapper } = await mountAs('owner')
    const session = await import('../src/auth/session.js')
    await rowOf(wrapper, 'Mine')
      .findAll('button')
      .find((b) => b.text() === 'Duplicate')
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid=copied]').exists()).toBe(true)
    await session.switchTenant('globex')
    await flushPromises()
    expect(wrapper.find('[data-testid=copied]').exists()).toBe(false)
  })

  it('a switch closes the old tenant’s edit form', async () => {
    const { wrapper } = await mountAs('owner')
    const session = await import('../src/auth/session.js')
    await rowOf(wrapper, 'Mine')
      .findAll('button')
      .find((b) => b.text() === 'Edit')
      .trigger('click')
    expect(wrapper.find('input[aria-label="Project name"]').exists()).toBe(true)
    await session.switchTenant('globex')
    await flushPromises()
    expect(wrapper.find('input[aria-label="Project name"]').exists()).toBe(false)
  })

  it('a copy that finishes after a tenant switch is not announced on the new list', async () => {
    route.query = {}
    const { wrapper } = await mountAs('owner')
    const session = await import('../src/auth/session.js')
    whileDuplicating = () => session.switchTenant('globex')
    try {
      await rowOf(wrapper, 'Mine')
        .findAll('button')
        .find((b) => b.text() === 'Duplicate')
        .trigger('click')
      await flushPromises()
      expect(session.session.tenant).toBe('globex')
      expect(wrapper.find('[data-testid=copied]').exists()).toBe(false)
      expect(session.session.flash).toBe('Done in Acme, after this page moved away from it.')
    } finally {
      whileDuplicating = async () => {}
    }
  })
})
