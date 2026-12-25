import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ExportData from '../src/components/ExportData.vue'

afterEach(() => vi.restoreAllMocks())

function mountWith(load) {
  return mount(ExportData, {
    props: { load, filename: 'acme-export', label: 'Download tenant data' },
    attachTo: document.body,
  })
}

describe('ExportData', () => {
  it('saves the document as a dated JSON file', async () => {
    const createObjectURL = vi.fn(() => 'blob:x')
    URL.createObjectURL = createObjectURL
    URL.revokeObjectURL = vi.fn()
    let saved = null
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      saved = { name: this.download, href: this.href }
    })
    const wrapper = mountWith(async () => ({ format: 'tenantkit.tenant-export' }))
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(saved.name).toMatch(/^acme-export-\d{4}-\d{2}-\d{2}\.json$/)
    expect(saved.href).toBe('blob:x')
    const blob = createObjectURL.mock.calls[0][0]
    const text = await new Promise((resolve) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result)
      reader.readAsText(blob)
    })
    expect(JSON.parse(text)).toEqual({ format: 'tenantkit.tenant-export' })
    expect(wrapper.find('[data-testid=export-done]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('shows why the export failed', async () => {
    const wrapper = mountWith(async () => {
      throw new Error('Request was throttled.')
    })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role=alert]').text()).toBe('Request was throttled.')
    wrapper.unmount()
  })

  it('names the file for the tenant it was asked in, even after a switch', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    let saved = null
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      saved = this.download
    })
    let answer
    const wrapper = mountWith(() => new Promise((resolve) => (answer = resolve)))
    await wrapper.find('button').trigger('click')
    await wrapper.setProps({ filename: 'globex-export' })
    answer({ format: 'tenantkit.tenant-export' })
    await flushPromises()
    expect(saved).toMatch(/^acme-export-/)
  })
})
