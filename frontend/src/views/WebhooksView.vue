<script setup>
import { cursorOf } from '../util/cursor.js'
import { onMounted, reactive, ref, watch } from 'vue'
import {
  createWebhook,
  currentMembership,
  showKeepsake,
  deleteWebhook,
  listWebhookDeliveries,
  listWebhookEvents,
  listWebhooks,
  pingWebhook,
  redeliverWebhook,
  rotateWebhookSecret,
  session,
  updateWebhook,
} from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const hooks = ref([])
const eventTypes = ref([])
const form = reactive({ url: '', description: '', all: true, events: [] })
const state = reactive({ busy: false, errors: {}, error: '' })
// The secret of a webhook just made or rotated: `{ id, url, secret }`, shown once.
const secret = ref(null)
const copied = ref(false)
// Deliveries of the webhook that is open: `{ id, cursor, data }`.
const open = ref(null)

const when = (value) => (value ? new Date(value).toLocaleString() : '—')
const labelOf = (value) => eventTypes.value.find((e) => e.value === value)?.label ?? value

let latest = 0 // Only the newest load's answer is shown.

async function load() {
  const tenant = session.tenant
  const ticket = ++latest
  const found = await listWebhooks()
  // An answer for a tenant the session has since left, or overtaken: drop it.
  if (ticket === latest && tenant === session.tenant) hooks.value = found
}

onMounted(async () => {
  try {
    ;[eventTypes.value] = await Promise.all([listWebhookEvents(), load()])
  } catch (e) {
    state.error = e.message
  }
})

// Another tenant, other webhooks: drop the old one's secret and deliveries.
watch(
  () => session.tenant,
  () => {
    secret.value = null
    open.value = null
    state.error = ''
    state.errors = {}
    hooks.value = [] // Not the old tenant's webhooks, if this load fails.
    run(load)
  },
)

async function run(action) {
  state.error = ''
  const tenant = session.tenant
  try {
    await action()
  } catch (e) {
    if (tenant === session.tenant) state.error = e.message // Not the old tenant's.
  }
}

async function create() {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  const tenant = session.tenant
  const tenantName = currentMembership()?.name ?? tenant
  const sessionId = session.sessionId
  try {
    const made = await createWebhook({
      url: form.url.trim(),
      description: form.description.trim(),
      events: form.all ? [] : form.events,
    })
    // Switched tenant meanwhile: the secret is shown only now, so show it, saying
    // which tenant's webhook it is for.
    if (tenant !== session.tenant) {
      showKeepsake(`Signing secret for ${made.url}`, made.secret, tenantName, sessionId)
      return
    }
    showSecret(made, made.secret)
    Object.assign(form, { url: '', description: '', all: true, events: [] })
    await load()
  } catch (e) {
    if (tenant !== session.tenant) return // The old tenant's form errors, not this one's.
    state.errors = fieldErrors(e)
    state.error = Object.keys(state.errors).length ? '' : e.message
  } finally {
    state.busy = false
  }
}

function showSecret(hook, value) {
  secret.value = { id: hook.id, url: hook.url, secret: value }
  copied.value = false
}

async function copy() {
  await navigator.clipboard.writeText(secret.value.secret)
  copied.value = true
}

const rotate = (hook) =>
  window.confirm(`Make a new secret for ${hook.url}? The old one stops working at once.`) &&
  run(async () => {
    const tenant = session.tenant
    const tenantName = currentMembership()?.name ?? tenant
    const sessionId = session.sessionId
    const { secret: value } = await rotateWebhookSecret(hook.id)
    // The old secret has stopped working: show the new one even after a switch.
    if (tenant === session.tenant) showSecret(hook, value)
    else showKeepsake(`Signing secret for ${hook.url}`, value, tenantName, sessionId)
  })

const toggle = (hook) =>
  run(async () => {
    await updateWebhook(hook.id, { is_active: !hook.is_active })
    await load()
  })

const remove = (hook) =>
  window.confirm(`Remove the webhook to ${hook.url}? Nothing more will be sent to it.`) &&
  run(async () => {
    await deleteWebhook(hook.id)
    if (secret.value?.id === hook.id) secret.value = null
    if (open.value?.id === hook.id) open.value = null
    await load()
  })

async function showDeliveries(hook, cursor = null) {
  const tenant = session.tenant
  const data = await listWebhookDeliveries(hook.id, cursor)
  if (tenant !== session.tenant) return // Another tenant's webhook by now.
  open.value = { id: hook.id, cursor, data }
}

const toggleDeliveries = (hook) =>
  run(async () => {
    if (open.value?.id === hook.id) open.value = null
    else await showDeliveries(hook)
  })

const ping = (hook) =>
  run(async () => {
    const tenant = session.tenant
    await pingWebhook(hook.id)
    if (tenant !== session.tenant) return // That webhook is the old tenant's.
    await Promise.all([showDeliveries(hook), load()])
  })

const redeliver = (hook, delivery) =>
  run(async () => {
    const cursor = open.value?.cursor ?? null
    await redeliverWebhook(hook.id, delivery.id)
    // Hidden meanwhile (or another tenant): just the list.
    const shown = open.value?.id === hook.id
    await Promise.all([shown ? showDeliveries(hook, cursor) : null, load()])
  })

function result(delivery) {
  if (delivery.status === 'pending') {
    return delivery.attempts ? `retrying at ${when(delivery.next_attempt_at)}` : 'sending'
  }
  return delivery.response_status ? `HTTP ${delivery.response_status}` : delivery.error
}
</script>

<template>
  <section class="card">
    <h1>Webhooks</h1>
    <p class="muted">
      A webhook sends each event in {{ currentMembership()?.name }}'s activity log to a URL of
      yours, as a signed JSON <code>POST</code>, so other systems can react to it. Failed requests
      are retried for about ten hours. A webhook that keeps failing turns itself off.
    </p>

    <div v-if="secret" class="notice" data-testid="webhook-secret">
      <p>
        <strong>Copy this signing secret now.</strong> It won't be shown again. Use it to check the
        <code>Tenantkit-Signature</code> header of requests to {{ secret.url }}.
      </p>
      <p>
        <code class="secret" data-testid="webhook-secret-value">{{ secret.secret }}</code>
      </p>
      <div class="form__actions">
        <button class="button" type="button" @click="copy">
          {{ copied ? 'Copied' : 'Copy' }}
        </button>
        <button class="button button--ghost" type="button" @click="secret = null">Done</button>
      </div>
    </div>

    <form class="form" @submit.prevent="create">
      <h2>New webhook</h2>
      <label>
        URL
        <input
          v-model="form.url"
          name="webhook_url"
          type="url"
          placeholder="https://example.com/hooks/tenantkit"
          required
        />
      </label>
      <p v-if="state.errors.url" class="field-error">{{ state.errors.url }}</p>
      <label>
        Description (optional)
        <input v-model="form.description" name="webhook_description" maxlength="200" />
      </label>
      <fieldset class="events">
        <legend>Events</legend>
        <label class="checkbox">
          <input v-model="form.all" type="radio" name="events_all" :value="true" />
          All events, including ones added later
        </label>
        <label class="checkbox">
          <input v-model="form.all" type="radio" name="events_all" :value="false" />
          Only these:
        </label>
        <div v-if="!form.all" class="events__list" data-testid="event-choices">
          <label v-for="type in eventTypes" :key="type.value" class="checkbox">
            <input v-model="form.events" type="checkbox" :value="type.value" />
            {{ type.label }}
          </label>
        </div>
      </fieldset>
      <p v-if="state.errors.events" class="field-error">{{ state.errors.events }}</p>
      <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
      <button
        class="button"
        type="submit"
        :disabled="state.busy || (!form.all && !form.events.length)"
      >
        Add webhook
      </button>
    </form>

    <h2>Webhooks in this tenant</h2>
    <p v-if="!hooks.length" class="muted" data-testid="no-webhooks">No webhooks yet.</p>
    <ul v-else class="list" data-testid="webhooks">
      <li v-for="hook in hooks" :key="hook.id" class="list__item">
        <div class="list__main">
          <strong class="url">{{ hook.url }}</strong>
          <span :class="['badge', hook.is_active ? 'badge--active' : 'badge--archived']">
            {{ hook.is_active ? 'on' : 'off' }}
          </span>
          <span v-if="hook.description" class="muted">{{ hook.description }}</span>
          <p class="muted small">
            {{ hook.events.length ? hook.events.map(labelOf).join(', ') : 'All events' }}
            <template v-if="hook.disabled_at">
              · turned off {{ when(hook.disabled_at) }} after repeated failures
            </template>
            <template v-else-if="hook.failure_streak">
              · {{ hook.failure_streak }} failed attempts in a row
            </template>
          </p>
        </div>
        <div class="list__actions list__actions--wrap">
          <button class="button button--ghost" type="button" @click="toggleDeliveries(hook)">
            {{ open?.id === hook.id ? 'Hide deliveries' : 'Deliveries' }}
          </button>
          <button
            class="button button--ghost"
            type="button"
            :disabled="!hook.is_active"
            @click="ping(hook)"
          >
            Send test
          </button>
          <button class="button button--ghost" type="button" @click="rotate(hook)">
            New secret
          </button>
          <button class="button button--ghost" type="button" @click="toggle(hook)">
            {{ hook.is_active ? 'Turn off' : 'Turn on' }}
          </button>
          <button class="button button--danger" type="button" @click="remove(hook)">Remove</button>
        </div>

        <div v-if="open?.id === hook.id" class="deliveries" data-testid="deliveries">
          <p v-if="!open.data.results.length" class="muted">Nothing sent yet.</p>
          <table v-else>
            <caption class="visually-hidden">
              Deliveries to
              {{
                hook.url
              }}, newest first
            </caption>
            <thead>
              <tr>
                <th scope="col">Event</th>
                <th scope="col">Created</th>
                <th scope="col">Status</th>
                <th scope="col">Result</th>
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="delivery in open.data.results" :key="delivery.id">
                <td>
                  <code>{{ delivery.event_type }}</code>
                </td>
                <td>{{ when(delivery.created_at) }}</td>
                <td>
                  <span :class="['badge', `badge--${delivery.status}`]">{{ delivery.status }}</span>
                  <span v-if="delivery.attempts > 1" class="muted small">
                    {{ delivery.attempts }} attempts
                  </span>
                </td>
                <td class="small">{{ result(delivery) }}</td>
                <td>
                  <button
                    v-if="delivery.status !== 'pending' && hook.is_active"
                    class="button button--ghost"
                    type="button"
                    @click="redeliver(hook, delivery)"
                  >
                    Send again
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="open.data.previous || open.data.next" class="form__actions">
            <button
              class="button button--ghost"
              type="button"
              :disabled="!open.data.previous"
              @click="run(() => showDeliveries(hook, cursorOf(open.data.previous)))"
            >
              Newer
            </button>
            <button
              class="button button--ghost"
              type="button"
              :disabled="!open.data.next"
              @click="run(() => showDeliveries(hook, cursorOf(open.data.next)))"
            >
              Older
            </button>
          </div>
        </div>
      </li>
    </ul>
  </section>
</template>
