<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  canManageTenant,
  createApiKey,
  currentMembership,
  showKeepsake,
  listApiKeys,
  loadTenants,
  renameApiKey,
  revokeApiKey,
  session,
  switchTenant,
} from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const rows = ref([])
const form = reactive({ name: '', readOnly: true, expiresInDays: 90 })
const state = reactive({ busy: false, errors: {}, error: '' })
const created = ref(null) // The new key, shown once.
const copied = ref(false)

const when = (value) => (value ? new Date(value).toLocaleString() : '—')
const renaming = reactive({ id: null, name: '', error: '' })

const WEEK = 7 * 86_400_000
/** "expired", "expires soon" (within a week, when its owner is warned), or null. */
function expiry(row, now = Date.now()) {
  if (!row.expires_at) return null
  const left = new Date(row.expires_at) - now
  if (left <= 0) return 'expired'
  return left <= WEEK ? 'expires soon' : null
}

function startRename(row) {
  Object.assign(renaming, { id: row.id, name: row.name, error: '' })
}

async function saveRename(row) {
  renaming.error = ''
  const tenant = session.tenant
  try {
    await renameApiKey(row.id, renaming.name.trim())
    if (tenant !== session.tenant) return // A rename begun in the new tenant stays open.
    if (renaming.id === row.id) renaming.id = null // Not another key's, opened meanwhile.
    await load()
  } catch (e) {
    if (tenant !== session.tenant) return
    const problem = fieldErrors(e).name || e.message
    // Under its own form; another key's, opened meanwhile, isn't the one refused.
    if (renaming.id === row.id) renaming.error = problem
    else state.error = `Couldn’t rename “${row.name}”: ${problem}`
  }
}

let latest = 0 // Only the newest load's answer is shown.

async function load() {
  const tenant = session.tenant
  const ticket = ++latest
  try {
    const found = await listApiKeys()
    // An answer for a tenant the session has since left, or overtaken: drop it.
    if (ticket === latest && tenant === session.tenant) rows.value = found
  } catch (e) {
    if (ticket === latest && tenant === session.tenant) state.error = e.message
  }
}

const route = useRoute()
const router = useRouter()

/** The "key expires soon" mail links here with ?tenant=: the key's tenant, which
 * may not be the one this tab is in. True if it switched (the watcher loads). */
async function openLinked() {
  const { tenant, ...rest } = route.query
  if (!tenant) return false
  router.replace({ query: rest })
  let known = session.tenants.some((t) => t.slug === tenant)
  if (!known) {
    try {
      known = (await loadTenants()).some((t) => t.slug === tenant) // Joined in another tab?
    } catch {
      // Offline: refuse as below.
    }
  }
  if (!known) {
    state.error = 'That link is for a tenant you are not in.'
    return false
  }
  if (tenant === session.tenant) return false
  try {
    await switchTenant(tenant)
    return true
  } catch (e) {
    state.error = e.message
    return false
  }
}

onMounted(() => {
  // At once when there's no link to follow: the load is for the tenant open now.
  if (!route.query.tenant) return load()
  openLinked().then((switched) => switched || load())
})
// Another tenant, other keys (and the one just shown belongs to the old one).
watch(
  () => session.tenant,
  () => {
    created.value = null
    renaming.id = null
    state.error = ''
    state.errors = {}
    rows.value = [] // Not the old tenant's keys under the new heading, if this load fails.
    load()
  },
)

async function create() {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  copied.value = false
  const tenant = session.tenant
  const tenantName = currentMembership()?.name ?? tenant
  const sessionId = session.sessionId
  try {
    const made = await createApiKey({
      name: form.name.trim(),
      readOnly: form.readOnly,
      expiresInDays: Number(form.expiresInDays) || null,
    })
    // Switched tenant meanwhile: the key still exists and is shown only now, so
    // show it, saying which tenant it is for.
    if (tenant !== session.tenant) {
      showKeepsake('API key', made.key, tenantName, sessionId) // App-wide: this page may be gone.
      return
    }
    created.value = made
    form.name = ''
    await load()
  } catch (e) {
    if (tenant !== session.tenant) return // The old tenant's form errors, not this one's.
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
  if (!window.confirm(`Revoke “${row.name}”? Anything using it stops working at once.`)) return
  state.error = ''
  const tenant = session.tenant
  try {
    await revokeApiKey(row.id)
    if (created.value?.id === row.id) created.value = null
    await load()
  } catch (e) {
    if (tenant === session.tenant) state.error = e.message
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
    <p v-if="!rows.length && !state.error" class="muted" data-testid="no-keys">No keys yet.</p>
    <ul v-else class="list" data-testid="keys">
      <li v-for="row in rows" :key="row.id" class="list__item">
        <form
          v-if="renaming.id === row.id"
          class="list__main"
          data-testid="rename-key"
          @submit.prevent="saveRename(row)"
        >
          <label>
            New name
            <input v-model="renaming.name" name="rename_key" maxlength="100" required />
          </label>
          <p v-if="renaming.error" class="field-error" role="alert">{{ renaming.error }}</p>
          <div class="form__actions">
            <button class="button" type="submit">Save</button>
            <button class="button button--ghost" type="button" @click="renaming.id = null">
              Cancel
            </button>
          </div>
        </form>
        <div v-else class="list__main">
          <strong>{{ row.name }}</strong>
          <code>tk_{{ row.prefix }}…</code>
          <span class="badge">{{ row.read_only ? 'read only' : 'read and write' }}</span>
          <span v-if="expiry(row)" class="badge badge--overdue" data-testid="key-expiry">
            {{ expiry(row) }}
          </span>
          <span v-if="!row.is_yours" class="muted small">{{ row.owner }}'s</span>
          <span class="muted small">
            last used {{ when(row.last_used_at) }} · expires {{ when(row.expires_at) }}
          </span>
        </div>
        <div class="list__actions">
          <button
            v-if="row.is_yours && renaming.id !== row.id"
            class="button button--ghost"
            type="button"
            @click="startRename(row)"
          >
            Rename
          </button>
          <button class="button button--ghost" type="button" @click="revoke(row)">Revoke</button>
        </div>
      </li>
    </ul>
  </section>
</template>
