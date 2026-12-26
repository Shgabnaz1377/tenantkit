import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const api = {
  listWebhooks: vi.fn(),
  listWebhookEvents: vi.fn(),
  createWebhook: vi.fn(),
  updateWebhook: vi.fn(),
  deleteWebhook: vi.fn(),
  rotateWebhookSecret: vi.fn(),
  pingWebhook: vi.fn(),
  listWebhookDeliveries: vi.fn(),
  redeliverWebhook: vi.fn(),
  showKeepsake: vi.fn(),
  currentMembership: () => ({ name: 'Acme', slug: 'acme' }),
  session: reactive({ tenant: 'acme', sessionId: 0 }),
}
vi.mock('../src/auth/session.js', () => api)

const { default: WebhooksView } = await import('../src/views/WebhooksView.vue')

const events = [
  { value: 'project.created', label: 'Project created' },
  { value: 'member.joined', label: 'Member joined' },
]
const hook = {
  id: 3,
  url: 'https://example.com/in',
  description: '',
  events: ['project.created'],
  is_active: true,
  failure_streak: 0,
  disabled_at: null,
  created_at: '2026-01-01T00:00:00Z',
}
const delivery = {
  id: 9,
  event_type: 'ping',
  status: 'failed',
  attempts: 6,
  response_status: 500,
  error: 'HTTP 500',
  created_at: '2026-01-01T00:00:00Z',
  next_attempt_at: null,
}
const page = (results, extra = {}) => ({
  next: null,
  previous: null,
  results,
  ...extra,
})
const button = (wrapper, text) => wrapper.findAll('button').find((b) => b.text() === text)

enableAutoUnmount(afterEach)

beforeEach(() => {
  vi.clearAllMocks()
  api.session.tenant = 'acme'
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.listWebhookEvents.mockResolvedValue(events)
})

describe('WebhooksView', () => {
  it('an older load’s answer for the same tenant doesn’t replace a newer one', async () => {
    let first
    api.listWebhooks
      .mockImplementationOnce(() => new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([])
    const wrapper = mount(WebhooksView)
    api.session.tenant = 'globex'
    await flushPromises()
    api.session.tenant = 'acme'
    await flushPromises()
    first([hook]) // The first acme answer, from before the two switches.
    await flushPromises()
    expect(wrapper.text()).not.toContain('https://example.com/in')
  })

  it('adds a webhook for chosen events and shows the secret once', async () => {
    api.listWebhooks.mockResolvedValueOnce([]).mockResolvedValueOnce([hook])
    api.createWebhook.mockResolvedValueOnce({ ...hook, secret: 'whsec_abc' })
    const wrapper = mount(WebhooksView)
    await flushPromises()
    expect(wrapper.find('[data-testid=no-webhooks]').exists()).toBe(true)
    await wrapper.find('input[name=webhook_url]').setValue(' https://example.com/in ')
    await wrapper.findAll('input[name=events_all]')[1].setValue()
    const submit = wrapper.find('button[type=submit]')
    expect(submit.attributes('disabled')).toBeDefined() // No event chosen yet.
    await wrapper.find('[data-testid=event-choices] input[value="project.created"]').setValue(true)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.createWebhook).toHaveBeenCalledWith({
      url: 'https://example.com/in',
      description: '',
      events: ['project.created'],
    })
    expect(wrapper.find('[data-testid=webhook-secret-value]').text()).toBe('whsec_abc')
    expect(wrapper.find('[data-testid=webhooks]').text()).toContain('Project created')
    await button(wrapper, 'Done').trigger('click')
    expect(wrapper.find('[data-testid=webhook-secret]').exists()).toBe(false)
  })

  it('shows field errors', async () => {
    api.listWebhooks.mockResolvedValueOnce([])
    const error = Object.assign(new Error('Bad'), { data: { url: ['Use an https:// URL.'] } })
    api.createWebhook.mockRejectedValueOnce(error)
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await wrapper.find('input[name=webhook_url]').setValue('http://example.com')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('.field-error').text()).toContain('https://')
    expect(api.createWebhook).toHaveBeenCalledWith(expect.objectContaining({ events: [] }))
  })

  it('sends a test, lists deliveries and sends one again', async () => {
    api.listWebhooks.mockResolvedValue([hook])
    api.listWebhookDeliveries.mockResolvedValue(page([delivery]))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await button(wrapper, 'Send test').trigger('click')
    await flushPromises()
    expect(api.pingWebhook).toHaveBeenCalledWith(3)
    const table = wrapper.find('[data-testid=deliveries]')
    expect(table.text()).toContain('HTTP 500')
    expect(table.text()).toContain('6 attempts')
    await button(wrapper, 'Send again').trigger('click')
    await flushPromises()
    expect(api.redeliverWebhook).toHaveBeenCalledWith(3, 9)
    await button(wrapper, 'Hide deliveries').trigger('click')
    expect(wrapper.find('[data-testid=deliveries]').exists()).toBe(false)
  })

  it('pages through deliveries', async () => {
    api.listWebhooks.mockResolvedValue([hook])
    api.listWebhookDeliveries
      .mockResolvedValueOnce(page([delivery], { next: 'http://localhost/api/w/?cursor=old' }))
      .mockResolvedValueOnce(page([], { previous: 'http://localhost/api/w/?cursor=new' }))
      .mockResolvedValueOnce(page([delivery]))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await button(wrapper, 'Deliveries').trigger('click')
    await flushPromises()
    await button(wrapper, 'Older').trigger('click')
    await flushPromises()
    expect(api.listWebhookDeliveries).toHaveBeenLastCalledWith(3, 'old')
    expect(wrapper.find('[data-testid=deliveries]').text()).toContain('Nothing sent yet.')
    await button(wrapper, 'Newer').trigger('click')
    await flushPromises()
    expect(api.listWebhookDeliveries).toHaveBeenLastCalledWith(3, 'new')
  })

  it('rotates the secret, turns off and removes', async () => {
    api.listWebhooks
      .mockResolvedValueOnce([hook])
      .mockResolvedValueOnce([{ ...hook, is_active: false }])
      .mockResolvedValueOnce([])
    api.rotateWebhookSecret.mockResolvedValueOnce({ secret: 'whsec_new' })
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await button(wrapper, 'New secret').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid=webhook-secret-value]').text()).toBe('whsec_new')
    await button(wrapper, 'Turn off').trigger('click')
    await flushPromises()
    expect(api.updateWebhook).toHaveBeenCalledWith(3, { is_active: false })
    expect(button(wrapper, 'Send test').attributes('disabled')).toBeDefined()
    await button(wrapper, 'Remove').trigger('click')
    await flushPromises()
    expect(api.deleteWebhook).toHaveBeenCalledWith(3)
    expect(wrapper.find('[data-testid=webhook-secret]').exists()).toBe(false)
  })

  it('says when a webhook turned itself off', async () => {
    api.listWebhooks.mockResolvedValueOnce([
      { ...hook, events: [], is_active: false, disabled_at: '2026-01-02T00:00:00Z' },
    ])
    const wrapper = mount(WebhooksView)
    await flushPromises()
    const text = wrapper.find('[data-testid=webhooks]').text()
    expect(text).toContain('All events')
    expect(text).toContain('after repeated failures')
  })

  it('shows errors from actions', async () => {
    api.listWebhooks.mockResolvedValueOnce([hook])
    api.pingWebhook.mockRejectedValueOnce(new Error('Turn the webhook on first.'))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await button(wrapper, 'Send test').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role=alert]').text()).toBe('Turn the webhook on first.')
  })

  it('asks before a new secret or removing', async () => {
    api.listWebhooks.mockResolvedValue([hook])
    window.confirm.mockReturnValue(false)
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await button(wrapper, 'New secret').trigger('click')
    await button(wrapper, 'Remove').trigger('click')
    await flushPromises()
    expect(api.rotateWebhookSecret).not.toHaveBeenCalled()
    expect(api.deleteWebhook).not.toHaveBeenCalled()
  })

  it("shows the other tenant's webhooks after a switch", async () => {
    api.listWebhooks.mockResolvedValueOnce([hook]).mockResolvedValueOnce([])
    const wrapper = mount(WebhooksView)
    await flushPromises()
    api.session.tenant = 'globex'
    await flushPromises()
    expect(api.listWebhooks).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).not.toContain(hook.url)
  })

  it('after a switch, a failed load shows no webhooks of the old tenant', async () => {
    api.listWebhooks.mockResolvedValueOnce([hook]).mockRejectedValueOnce(new Error('Offline.'))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    api.session.tenant = 'globex'
    await flushPromises()
    expect(wrapper.text()).toContain('Offline.')
    expect(wrapper.text()).not.toContain(hook.url)
  })

  it('a secret made just before a switch is still shown once, saying whose it is', async () => {
    let made
    api.listWebhooks.mockResolvedValue([])
    api.createWebhook.mockReturnValueOnce(new Promise((resolve) => (made = resolve)))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await wrapper.find('input[name=webhook_url]').setValue('https://example.com/in')
    await wrapper.find('form').trigger('submit')
    api.session.tenant = 'globex'
    await flushPromises()
    made({ ...hook, secret: 'whsec_abc' })
    await flushPromises()
    expect(api.showKeepsake).toHaveBeenCalledWith(
      `Signing secret for ${hook.url}`,
      'whsec_abc',
      'Acme',
      0,
    )
    expect(wrapper.find('[data-testid=webhook-secret]').exists()).toBe(false)
  })

  it('hiding the deliveries while a redelivery runs is not an error', async () => {
    let done
    api.listWebhooks.mockResolvedValue([hook])
    api.listWebhookDeliveries.mockResolvedValue({
      results: [{ id: 3, event_type: 'project.created', status: 'failed', attempts: 1 }],
      next: null,
    })
    api.redeliverWebhook.mockReturnValueOnce(new Promise((resolve) => (done = resolve)))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    const button = (text) => wrapper.findAll('button').find((b) => b.text() === text)
    await button('Deliveries').trigger('click')
    await flushPromises()
    await button('Send again').trigger('click')
    await button('Hide deliveries').trigger('click')
    done({})
    await flushPromises()
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
  })

  it('a test sent just before a switch shows no error on the new tenant', async () => {
    let pinged
    api.listWebhooks.mockResolvedValue([hook])
    api.pingWebhook.mockReturnValueOnce(new Promise((resolve) => (pinged = resolve)))
    api.listWebhookDeliveries.mockRejectedValue(new Error('Not found.'))
    const wrapper = mount(WebhooksView)
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Send test')
      .trigger('click')
    api.session.tenant = 'globex'
    await flushPromises()
    pinged({})
    await flushPromises()
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
  })
})
