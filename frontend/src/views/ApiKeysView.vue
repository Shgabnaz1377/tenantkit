<script setup>
import { onMounted, reactive, ref } from 'vue'
import {
  canManageTenant,
  createApiKey,
  currentMembership,
  listApiKeys,
  revokeApiKey,
} from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const rows = ref([])
const form = reactive({ name: '', readOnly: true, expiresInDays: 90 })
const state = reactive({ busy: false, errors: {}, error: '' })
const created = ref(null) // The new key, shown once.
const copied = ref(false)

const when = (value) => (value ? new Date(value).toLocaleString() : '—')

async function load() {
  rows.value = await listApiKeys()
}

onMounted(load)

async function create() {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  copied.value = false
  try {
    created.value = await createApiKey({
      name: form.name.trim(),
      readOnly: form.readOnly,
      expiresInDays: Number(form.expiresInDays) || null,
    })
    form.name = ''
    await load()
  } catch (e) {
    state.errors = fieldErrors(e)
    state.error = Object.keys(state.errors).length ? '' : e.message
  } finally {
    state.busy = false
  }
}

async function copy() {
  await navigator.clipboard.writeText(created.value.key)
  copied.value = true
}

async function revoke(row) {
  state.error = ''
  try {
    await revokeApiKey(row.id)
    if (created.value?.id === row.id) created.value = null
    await load()
  } catch (e) {
    state.error = e.message
  }
}
</script>

<template>
  <section class="card">
    <h1>API keys</h1>
    <p class="muted">
      A key lets a script or integration read and change {{ currentMembership()?.name }}'s projects
      (and, for admins, read the activity log) as you, without signing in: send
      <code>Authorization: Api-Key &lt;key&gt;</code>. It works only in this tenant and can't manage
      your account, members or keys. Changing your password revokes all your keys.
    </p>

    <div v-if="created" class="notice" data-testid="new-key">
      <p><strong>Copy this key now.</strong> It won't be shown again.</p>
      <p>
        <code class="secret" data-testid="new-key-value">{{ created.key }}</code>
      </p>
      <div class="form__actions">
        <button class="button" type="button" @click="copy">
          {{ copied ? 'Copied' : 'Copy' }}
        </button>
        <button class="button button--ghost" type="button" @click="created = null">Done</button>
      </div>
    </div>

    <form class="form" @submit.prevent="create">
      <h2>New key</h2>
      <label>
        Name
        <input v-model="form.name" name="key_name" placeholder="e.g. Nightly backup" required />
      </label>
      <p v-if="state.errors.name" class="field-error">{{ state.errors.name }}</p>
      <label class="checkbox">
        <input v-model="form.readOnly" type="checkbox" name="read_only" />
        Read only (it can look, but not change anything)
      </label>
      <label>
        Expires after (days; empty for never)
        <input
          v-model="form.expiresInDays"
          name="expires_in_days"
          type="number"
          min="1"
          max="365"
        />
      </label>
      <p v-if="state.errors.expires_in_days" class="field-error">
        {{ state.errors.expires_in_days }}
      </p>
      <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
      <button class="button" type="submit" :disabled="state.busy">Create key</button>
    </form>

    <h2>{{ canManageTenant() ? 'Keys in this tenant' : 'Your keys' }}</h2>
    <p v-if="!rows.length" class="muted" data-testid="no-keys">No keys yet.</p>
    <ul v-else class="list" data-testid="keys">
      <li v-for="row in rows" :key="row.id" class="list__item">
        <div class="list__main">
          <strong>{{ row.name }}</strong>
          <code>tk_{{ row.prefix }}…</code>
          <span class="badge">{{ row.read_only ? 'read only' : 'read and write' }}</span>
          <span v-if="!row.is_yours" class="muted small">{{ row.owner }}'s</span>
          <span class="muted small">
            last used {{ when(row.last_used_at) }} · expires {{ when(row.expires_at) }}
          </span>
        </div>
        <div class="list__actions">
          <button class="button button--ghost" type="button" @click="revoke(row)">Revoke</button>
        </div>
      </li>
    </ul>
  </section>
</template>
