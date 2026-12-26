<script setup>
// What happened to one project, newest first, worded like the activity log.
import { onMounted, ref, watch } from 'vue'
import { api } from '../auth/session.js'
import { describeEvent } from '../audit/describe.js'
import { cursorOf } from '../util/cursor.js'

const props = defineProps({
  projectId: { type: Number, required: true },
  projectName: { type: String, default: '' },
  // The project's version: when it moves (an edit in the row), read the history again.
  version: { type: Number, default: 0 },
})

const events = ref([])
const next = ref(null)
const loading = ref(false)
const error = ref('')

// Only the newest read counts: a reload (the project changed) overtakes a
// "Show more" still on its way, whose page would be glued onto the new list.
let latest = 0

async function load(more = false) {
  loading.value = true
  error.value = ''
  const ticket = ++latest
  const base = `/projects/${props.projectId}/history/`
  try {
    const page = await api.get(
      more && next.value ? `${base}?cursor=${encodeURIComponent(next.value)}` : base,
    )
    if (ticket !== latest) return
    events.value = more ? [...events.value, ...page.results] : page.results
    next.value = cursorOf(page.next)
  } catch (e) {
    if (ticket === latest) error.value = e.message
  } finally {
    if (ticket === latest) loading.value = false
  }
}

const when = (iso) => new Date(iso).toLocaleString()

onMounted(() => load())
watch(
  () => props.version,
  () => load(),
)
</script>

<template>
  <section class="history" :aria-label="`History of ${projectName}`" data-testid="history">
    <p v-if="loading && !events.length" class="muted small">Loading history…</p>
    <p v-else-if="!events.length && !error" class="muted small">Nothing recorded yet.</p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <ol class="history__list small">
      <li v-for="event in events" :key="event.id">
        {{ describeEvent(event) }}
        <span class="muted"> · {{ when(event.created_at) }}</span>
      </li>
    </ol>
    <button
      v-if="next"
      class="button button--ghost button--small"
      type="button"
      :disabled="loading"
      @click="load(true)"
    >
      Show more
    </button>
  </section>
</template>
