<script setup>
import { cursorOf } from '../util/cursor.js'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { api, canManageTenant, session } from '../auth/session.js'
import { describeEvent as describe } from '../audit/describe.js'
import { downloadBlob, today } from '../util/download.js'

const actions = ref([])
const events = ref([])
// Where the next page starts: the API pages by cursor, so new events never shift it.
const nextCursor = ref(null)
const loading = ref(false)
const downloading = ref(false)
const error = ref('')
// `from` and `to` are local dates (YYYY-MM-DD); both days are included.
const filters = reactive({ action: '', actor: '', from: '', to: '' })
const allowed = computed(() => canManageTenant())
const filtered = computed(() => Object.values(filters).some(Boolean))

const when = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

/** Local midnight of `date` (plus `days`), as an ISO time the API understands. */
function startOf(date, days = 0) {
  const day = new Date(`${date}T00:00`)
  day.setDate(day.getDate() + days)
  return day.toISOString()
}

function query(extra = {}) {
  const params = new URLSearchParams(extra)
  if (filters.action) params.set('action', filters.action)
  if (filters.actor.trim()) params.set('actor', filters.actor.trim())
  if (filters.from) params.set('since', startOf(filters.from))
  if (filters.to) params.set('before', startOf(filters.to, 1))
  return params
}

let latest = 0 // Answers to older requests (filters since changed) are dropped.

async function load({ more = false } = {}) {
  if (!allowed.value) return
  const mine = ++latest
  loading.value = true
  error.value = ''
  try {
    const data = await api.get(`/audit/?${query(more ? { cursor: nextCursor.value } : {})}`)
    if (mine !== latest) return
    events.value = more ? [...events.value, ...data.results] : data.results
    nextCursor.value = cursorOf(data.next)
  } catch (e) {
    if (mine === latest) error.value = e.message
  } finally {
    if (mine === latest) loading.value = false
  }
}

async function download() {
  downloading.value = true
  error.value = ''
  const tenant = session.tenant // The file is named for the tenant it came from.
  try {
    const file = await api.get(`/audit/export/?${query()}`, { blob: true })
    downloadBlob(file, `${tenant}-activity-${today()}.csv`)
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  } finally {
    downloading.value = false
  }
}

function clear() {
  Object.assign(filters, { action: '', actor: '', from: '', to: '' })
  load()
}

async function loadActions() {
  if (!allowed.value || actions.value.length) return
  try {
    actions.value = await api.get('/audit/actions/')
  } catch {
    // The menu just stays at "All activity"; the next tenant switch tries again.
  }
}

async function refresh() {
  await Promise.all([loadActions(), load()])
}

onMounted(refresh)
// Switching tenants (or the membership arriving) can make the log visible. The old
// tenant's events and its "Show older" cursor go first: they aren't this one's.
watch([() => session.tenant, allowed], () => {
  events.value = []
  nextCursor.value = null
  error.value = ''
  refresh()
})
watch([() => filters.action, () => filters.from, () => filters.to], () => load())
</script>

<template>
  <section class="card">
    <div class="card__header">
      <h1>Activity</h1>
      <button
        v-if="allowed"
        class="button button--ghost"
        type="button"
        :disabled="downloading"
        @click="download"
      >
        {{ downloading ? 'Preparing…' : filtered ? 'Download these as CSV' : 'Download CSV' }}
      </button>
    </div>

    <p v-if="!allowed" class="notice">Only tenant owners and admins can see the activity log.</p>
    <template v-else>
      <form class="filters" role="search" aria-label="Filter activity" @submit.prevent="load()">
        <label>
          Show
          <select v-model="filters.action" name="action">
            <option value="">All activity</option>
            <option v-for="a in actions" :key="a.value" :value="a.value">{{ a.label }}</option>
          </select>
        </label>
        <label>
          By (username)
          <input v-model="filters.actor" name="actor" autocomplete="off" @change="load()" />
        </label>
        <label>
          From
          <input v-model="filters.from" name="from" type="date" :max="filters.to || undefined" />
        </label>
        <label>
          To
          <input v-model="filters.to" name="to" type="date" :min="filters.from || undefined" />
        </label>
        <button v-if="filtered" class="button button--ghost" type="button" @click="clear">
          Clear
        </button>
      </form>

      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <p v-if="!loading && !events.length && !error" class="muted">
        {{ filtered ? 'Nothing matches these filters.' : 'Nothing recorded yet.' }}
      </p>
      <ul class="list" data-testid="activity">
        <li v-for="event in events" :key="event.id" class="list__item">
          <div class="list__main">
            <span>{{ describe(event) }}</span>
            <time class="muted small" :datetime="event.created_at">
              {{ when.format(new Date(event.created_at)) }}
            </time>
          </div>
        </li>
      </ul>
      <button
        v-if="nextCursor"
        class="button button--ghost"
        type="button"
        :disabled="loading"
        @click="load({ more: true })"
      >
        {{ loading ? 'Loading…' : 'Show older' }}
      </button>
    </template>
  </section>
</template>
