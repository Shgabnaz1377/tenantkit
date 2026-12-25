<script setup>
import { ref, watch } from 'vue'
import { api, session } from '../auth/session.js'
import { cursorOf } from '../util/cursor.js'

// Projects in the trash: restore them, or delete them for good.
const props = defineProps({
  canDelete: { type: Function, required: true },
  // Bumped by the parent whenever something is moved to the trash.
  version: { type: Number, default: 0 },
})
const emit = defineEmits(['restored'])

const open = ref(false)
const items = ref([])
// Where the next page starts: a cursor, so projects trashed meanwhile don't
// repeat (or purged ones skip) items across pages.
const next = ref(null)
const error = ref('')
const loaded = ref(false)
// When a restore clashes with a live project's name: `{ id, name }` to restore as.
const renaming = ref(null)

const day = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })

// Only the newest load may fill the list: an older answer (from before a tenant
// switch, say) that arrives late is dropped.
let latest = 0

async function load({ more = false } = {}) {
  error.value = ''
  const ticket = ++latest
  try {
    const url =
      more && next.value
        ? `/projects/trash/?cursor=${encodeURIComponent(next.value)}`
        : '/projects/trash/'
    const data = await api.get(url)
    if (ticket !== latest) return
    items.value = more ? [...items.value, ...data.results] : data.results
    next.value = cursorOf(data.next)
    loaded.value = true
  } catch (e) {
    if (ticket === latest) error.value = e.message
  }
}

async function toggle() {
  open.value = !open.value
  if (open.value) await load()
}

async function restore(project, name = undefined) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this panel's.
  error.value = ''
  try {
    await api.post(`/projects/${project.id}/restore/`, name ? { name } : {})
    if (tenant !== session.tenant) return
    renaming.value = null
    await load()
    emit('restored', project)
  } catch (e) {
    if (tenant !== session.tenant) return
    if (e.status === 409 && e.data?.code === 'name_taken') {
      renaming.value = { id: project.id, name: `${e.data.name} (restored)` }
    }
    error.value = e.message
  }
}

async function purge(project) {
  if (!window.confirm(`Delete “${project.name}” for good? This can't be undone.`)) return
  const tenant = session.tenant
  error.value = ''
  try {
    await api.post(`/projects/${project.id}/purge/`)
    if (tenant === session.tenant) await load()
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

watch(
  () => props.version,
  () => open.value && load(),
)
defineExpose({ load })
</script>

<template>
  <section class="trash">
    <button
      class="button button--ghost"
      type="button"
      :aria-expanded="open"
      aria-controls="project-trash"
      @click="toggle"
    >
      {{ open ? 'Hide trash' : 'Show trash' }}
    </button>
    <div v-if="open" id="project-trash" data-testid="trash">
      <h2>Trash</h2>
      <p class="muted small">Deleted projects stay here for a while, then go for good.</p>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <p v-if="loaded && !items.length" class="muted">The trash is empty.</p>
      <ul class="list">
        <li v-for="project in items" :key="project.id" class="list__item">
          <div class="list__main">
            <strong>{{ project.name }}</strong>
            <p class="muted small">
              Deleted by {{ project.deleted_by ?? 'someone' }} · gone for good on
              {{ day.format(new Date(project.purge_at)) }}
            </p>
          </div>
          <form
            v-if="renaming?.id === project.id"
            class="form form--row"
            @submit.prevent="restore(project, renaming.name.trim())"
          >
            <input
              v-model="renaming.name"
              :aria-label="`New name for ${project.name}`"
              maxlength="200"
              required
            />
            <button class="button" type="submit">Restore as</button>
            <button class="button button--ghost" type="button" @click="renaming = null">
              Cancel
            </button>
          </form>
          <div v-else-if="canDelete(project)" class="list__actions">
            <button class="button button--ghost" type="button" @click="restore(project)">
              Restore
            </button>
            <button class="button button--danger" type="button" @click="purge(project)">
              Delete for good
            </button>
          </div>
        </li>
      </ul>
      <button v-if="next" class="button button--ghost" type="button" @click="load({ more: true })">
        Show more
      </button>
    </div>
  </section>
</template>
