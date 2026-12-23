<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api, canManageTenant, session } from '../auth/session.js'
import { describeEvent as describe } from '../audit/describe.js'

const ACTIONS = [
  ['', 'All activity'],
  ['member.invited', 'Member invited'],
  ['invitation.revoked', 'Invitation withdrawn'],
  ['member.joined', 'Member joined'],
  ['member.role_changed', 'Role changed'],
  ['member.removed', 'Member removed'],
  ['member.left', 'Member left'],
  ['theme.updated', 'Theme updated'],
  ['project.created', 'Project created'],
  ['project.deleted', 'Project deleted'],
]

const events = ref([])
const nextPage = ref(null)
const loading = ref(false)
const error = ref('')
const action = ref('')
const allowed = computed(() => canManageTenant())

const when = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

async function load({ more = false } = {}) {
  if (!allowed.value) return
  loading.value = true
  error.value = ''
  try {
    const page = more ? nextPage.value : 1
    const params = new URLSearchParams({ page: String(page) })
    if (action.value) params.set('action', action.value)
    const data = await api.get(`/audit/?${params}`)
    events.value = more ? [...events.value, ...data.results] : data.results
    nextPage.value = data.next ? page + 1 : null
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([() => session.tenant, action], () => load())
</script>

<template>
  <section class="card">
    <div class="card__header">
      <h1>Activity</h1>
      <label v-if="allowed" class="inline">
        Show
        <select v-model="action" name="action">
          <option v-for="[value, label] in ACTIONS" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
    </div>

    <p v-if="!allowed" class="notice">Only tenant owners and admins can see the activity log.</p>
    <template v-else>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <p v-if="!loading && !events.length && !error" class="muted">Nothing recorded yet.</p>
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
        v-if="nextPage"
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
