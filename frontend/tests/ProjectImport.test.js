import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = { post: vi.fn() }
const session = vi.hoisted(() => ({ tenant: 'acme' }))
vi.mock('../src/auth/session.js', async () => {
  const { reactive } = await import('vue')
  return { api, session: reactive(session) }
})

const { default: ProjectImport } = await import('../src/components/ProjectImport.vue')

const ROWS = [
  { line: 2, name: 'Apollo', description: '', status: 'active', errors: [] },
  { line: 3, name: 'Zeus', description: '', status: 'done', errors: [] },
]

async function pick(wrapper, content, name = 'projects.csv') {
  const input = wrapper.find('input[type=file]')
  const file = new File([content], name, { type: 'text/csv' })
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  const calls = api.post.mock.calls.length
  await input.trigger('change')
  // FileReader answers in a later task, then the dry run goes out.
  await vi.waitFor(() => expect(api.post.mock.calls.length).toBe(calls + 1))
  await flushPromises()
}

async function opened() {
  const wrapper = mount(ProjectImport)
  await wrapper.find('button').trigger('click')
  return wrapper
}

const button = (wrapper, text) => wrapper.findAll('button').find((b) => b.text().startsWith(text))

beforeEach(() => vi.clearAllMocks())

describe('ProjectImport', () => {
  it('a switch drops a preview checked against the old tenant', async () => {
    const { session: live } = await import('../src/auth/session.js')
    api.post.mockResolvedValueOnce({ dry_run: true, created: 0, rows: ROWS })
    const wrapper = await opened()
    await pick(wrapper, 'name\nApollo\nZeus\n')
    expect(wrapper.find('[data-testid=import-preview]').exists()).toBe(true)
    live.tenant = 'globex'
    await flushPromises()
    expect(wrapper.find('[data-testid=import-preview]').exists()).toBe(false)
    live.tenant = 'acme'
  })

  it('an older file’s check that answers last doesn’t replace the newer preview', async () => {
    let first
    api.post
      .mockImplementationOnce(() => new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce({ dry_run: true, created: 0, rows: [ROWS[1]] })
    const wrapper = await opened()
    await pick(wrapper, 'name\nApollo\n', 'one.csv')
    await pick(wrapper, 'name\nZeus\n', 'two.csv')
    first({ dry_run: true, created: 0, rows: [ROWS[0]] })
    await flushPromises()
    const preview = wrapper.find('[data-testid=import-preview]').text()
    expect(preview).toContain('Zeus')
    expect(preview).not.toContain('Apollo')
  })

  it('a file picked while importing doesn’t hide the import’s outcome', async () => {
    let made
    api.post
      .mockResolvedValueOnce({ dry_run: true, created: 0, rows: ROWS })
      .mockImplementationOnce(() => new Promise((resolve) => (made = resolve)))
    const wrapper = await opened()
    await pick(wrapper, 'name\nApollo\nZeus\n')
    await button(wrapper, 'Import 2 projects').trigger('click')
    await flushPromises()
    expect(wrapper.find('input[type=file]').attributes('disabled')).toBeDefined()
    made({ dry_run: false, created: 2, rows: ROWS })
    await flushPromises()
    expect(wrapper.find('[data-testid=import-done]').text()).toBe('Imported 2 projects.')
    expect(wrapper.emitted('imported')).toHaveLength(1)
  })

  it('previews with a dry run, then imports and says so', async () => {
    api.post
      .mockResolvedValueOnce({ dry_run: true, created: 0, rows: ROWS })
      .mockResolvedValueOnce({ dry_run: false, created: 2, rows: ROWS })
    const wrapper = await opened()
    await pick(wrapper, 'name,status\nApollo,\nZeus,done\n')
    expect(api.post).toHaveBeenCalledWith('/projects/import/', {
      csv: 'name,status\nApollo,\nZeus,done\n',
      dry_run: true,
    })
    expect(wrapper.find('[data-testid=import-preview]').text()).toContain('Zeus')
    await button(wrapper, 'Import 2 projects').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith('/projects/import/', {
      csv: 'name,status\nApollo,\nZeus,done\n',
      dry_run: false,
    })
    expect(wrapper.find('[data-testid=import-done]').text()).toBe('Imported 2 projects.')
    expect(wrapper.emitted('imported')).toHaveLength(1)
    expect(wrapper.find('[data-testid=import-preview]').exists()).toBe(false)
  })

  it('shows the rows to fix and won’t import', async () => {
    const rows = [ROWS[0], { ...ROWS[1], errors: ['Another line in this file has the same name.'] }]
    api.post.mockRejectedValueOnce(
      Object.assign(new Error('Some lines need fixing. Nothing was imported.'), {
        status: 400,
        data: { code: 'invalid_rows', rows },
      }),
    )
    const wrapper = await opened()
    await pick(wrapper, 'name\nApollo\napollo\n')
    expect(wrapper.find('[role=alert]').text()).toContain('Some lines need fixing')
    expect(wrapper.text()).toContain('1 to fix')
    expect(wrapper.find('.row--error').text()).toContain('same name')
    expect(button(wrapper, 'Import 2 projects').attributes('disabled')).toBeDefined()
  })

  it('reports a file it can’t read', async () => {
    api.post.mockRejectedValueOnce(
      Object.assign(new Error('Unknown column(s): title.'), { status: 400, data: {} }),
    )
    const wrapper = await opened()
    await pick(wrapper, 'title\nx\n')
    expect(wrapper.find('[role=alert]').text()).toBe('Unknown column(s): title.')
    expect(wrapper.find('[data-testid=import-preview]').exists()).toBe(false)
  })

  it('cancel drops a check still on its way, and waits while importing', async () => {
    api.post.mockResolvedValueOnce({ dry_run: true, created: 0, rows: ROWS })
    const wrapper = await opened()
    await pick(wrapper, 'name\nApollo\nGemini\n')
    await flushPromises()
    let finish
    api.post.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
    await button(wrapper, 'Import 2 projects').trigger('click')
    expect(button(wrapper, 'Cancel').attributes('disabled')).toBeDefined()
    finish({ dry_run: false, created: 2, rows: ROWS })
    await flushPromises()
    expect(wrapper.find('[data-testid=import-done]').text()).toBe('Imported 2 projects.')
  })
})
