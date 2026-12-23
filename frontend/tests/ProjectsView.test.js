import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

function project(id, name, owner, status = 'active') {
  return { id, name, owner, status, description: '', created_at: '', updated_at: '' }
}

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
      if (url.startsWith('/api/projects/?')) {
        const page = Number(new URL(url, 'http://x').searchParams.get('page'))
        return jsonResponse(200, {
          count: pages * 50,
          next: page < pages ? 'more' : null,
          results: [project(1, 'Mine', 'alice'), project(2, 'Theirs', 'bob')],
        })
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
})
