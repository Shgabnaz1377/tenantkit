<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { api, session } from '../auth/session.js'

const STATUSES = ['active', 'done', 'archived']

const projects = ref([])
const loading = ref(false)
const error = ref('')
const filter = ref('')
const draft = reactive({ name: '', description: '' })
const editing = ref(null)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const query = filter.value ? `?status=${filter.value}` : ''
    const page = await api.get(`/projects/${query}`)
    projects.value = page.results
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function create() {
  error.value = ''
  try {
    await api.post('/projects/', { name: draft.name, description: draft.description })
    draft.name = ''
    draft.description = ''
    await load()
  } catch (e) {
    error.value = e.message
  }
}

function startEdit(project) {
  editing.value = { id: project.id, name: project.name, description: project.description }
}

async function saveEdit() {
  const { id, name, description } = editing.value
  error.value = ''
  try {
    await api.patch(`/projects/${id}/`, { name, description })
    editing.value = null
    await load()
  } catch (e) {
    error.value = e.message
  }
}

async function setStatus(project, status) {
  error.value = ''
  try {
    await api.patch(`/projects/${project.id}/`, { status })
    await load()
  } catch (e) {
    error.value = e.message
  }
}

async function remove(project) {
  if (!window.confirm(`Delete “${project.name}”?`)) return
  error.value = ''
  try {
    await api.delete(`/projects/${project.id}/`)
    await load()
  } catch (e) {
    error.value = e.message
  }
}

onMounted(load)
// Reload whenever the tenant switcher changes tenant or the filter changes.
watch(() => session.tenant, load)
watch(filter, load)
</script>

<template>
  <section class="card">
    <div class="card__header">
      <h1>Projects</h1>
      <label class="inline">
        Status
        <select v-model="filter" name="status-filter">
          <option value="">All</option>
          <option v-for="s in STATUSES" :key="s" :value="s">{{ s }}</option>
        </select>
      </label>
    </div>

    <form class="form form--row" @submit.prevent="create">
      <input v-model="draft.name" name="name" placeholder="New project name" required />
      <input v-model="draft.description" name="description" placeholder="Description" />
      <button class="button" type="submit">Add</button>
    </form>

    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <p v-if="loading" class="muted">Loading…</p>
    <p v-else-if="!projects.length" class="muted">No projects here yet.</p>

    <ul class="list">
      <li v-for="project in projects" :key="project.id" class="list__item">
        <template v-if="editing && editing.id === project.id">
          <form class="form form--row" @submit.prevent="saveEdit">
            <input v-model="editing.name" required />
            <input v-model="editing.description" />
            <button class="button" type="submit">Save</button>
            <button class="button button--ghost" type="button" @click="editing = null">
              Cancel
            </button>
          </form>
        </template>
        <template v-else>
          <div class="list__main">
            <strong>{{ project.name }}</strong>
            <span :class="['badge', `badge--${project.status}`]">{{ project.status }}</span>
            <p v-if="project.description" class="muted">{{ project.description }}</p>
            <p class="muted small">Owner: {{ project.owner ?? '—' }}</p>
          </div>
          <div class="list__actions">
            <select
              :value="project.status"
              :aria-label="`Status of ${project.name}`"
              @change="setStatus(project, $event.target.value)"
            >
              <option v-for="s in STATUSES" :key="s" :value="s">{{ s }}</option>
            </select>
            <button class="button button--ghost" type="button" @click="startEdit(project)">
              Edit
            </button>
            <button class="button button--danger" type="button" @click="remove(project)">
              Delete
            </button>
          </div>
        </template>
      </li>
    </ul>
  </section>
</template>
