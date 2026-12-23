<script setup>
import { ref, watch } from 'vue'
import { api } from '../auth/session.js'

// Projects in the trash: restore them, or delete them for good.
const props = defineProps({
  canDelete: { type: Function, required: true },
  // Bumped by the parent whenever something is moved to the trash.
  version: { type: Number, default: 0 },
})
const emit = defineEmits(['restored'])

const open = ref(false)
const items = ref([])
const error = ref('')
const loaded = ref(false)

const day = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })

async function load() {
  error.value = ''
  try {
    items.value = (await api.get('/projects/trash/')).results
    loaded.value = true
  } catch (e) {
    error.value = e.message
  }
}

async function toggle() {
  open.value = !open.value
  if (open.value) await load()
}

async function restore(project) {
  error.value = ''
  try {
    await api.post(`/projects/${project.id}/restore/`)
    await load()
    emit('restored', project)
  } catch (e) {
    error.value = e.message
  }
}

async function purge(project) {
  if (!window.confirm(`Delete “${project.name}” for good? This can't be undone.`)) return
  error.value = ''
  try {
    await api.post(`/projects/${project.id}/purge/`)
    await load()
  } catch (e) {
    error.value = e.message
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
          <div v-if="canDelete(project)" class="list__actions">
            <button class="button button--ghost" type="button" @click="restore(project)">
              Restore
            </button>
            <button class="button button--danger" type="button" @click="purge(project)">
              Delete for good
            </button>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>
