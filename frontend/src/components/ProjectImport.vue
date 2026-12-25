<script setup>
import { computed, ref, watch } from 'vue'
import { api, session } from '../auth/session.js'
import { readText } from '../util/readText.js'

// Import projects from a CSV file: a dry run first shows every row and its
// errors, then one click makes them all (the API makes all or none).
const emit = defineEmits(['imported'])

const open = ref(false)
const text = ref('')
const fileName = ref('')
const rows = ref([])
const error = ref('')
const busy = ref(false)
// The real import: it can't be superseded by picking another file meanwhile, or
// its outcome would go unsaid though the projects were made.
const importing = ref(false)
const done = ref('')
const ready = computed(() => rows.value.length > 0 && rows.value.every((r) => !r.errors.length))
const wrong = computed(() => rows.value.filter((r) => r.errors.length).length)

// Only the newest file and the newest answer count: an older file read or checked
// after a newer one was picked must not replace its preview.
let picked = 0
let latest = 0

function reset() {
  text.value = ''
  fileName.value = ''
  rows.value = []
  error.value = ''
}

// Cancel: a file still being read or checked must not bring its preview back.
function cancel() {
  picked++
  latest++
  busy.value = false
  reset()
}

async function send(dryRun) {
  // Answers for a tenant since left, or another session, are not this panel's.
  const tenant = session.tenant
  const sessionId = session.sessionId
  const mine = ++latest
  const stale = () =>
    mine !== latest || tenant !== session.tenant || sessionId !== session.sessionId
  busy.value = true
  error.value = ''
  try {
    const result = await api.post('/projects/import/', { csv: text.value, dry_run: dryRun })
    if (stale()) return null
    rows.value = result.rows
    return result
  } catch (e) {
    if (stale()) return null
    rows.value = e.data?.rows ?? []
    error.value = e.message
    return null
  } finally {
    if (mine === latest) busy.value = false
  }
}

// Another tenant: a preview checked against the old one's names must not be
// imported into it.
watch(
  () => [session.tenant, session.sessionId],
  () => {
    reset()
    done.value = ''
  },
)

async function onFile(event) {
  const [file] = event.target.files ?? []
  event.target.value = '' // Picking the same file again still fires change.
  if (!file || importing.value) return
  const pick = ++picked
  latest++ // An older file's check still out is not this file's.
  busy.value = false
  reset()
  done.value = ''
  fileName.value = file.name
  const content = await readText(file)
  if (pick !== picked) return
  text.value = content
  await send(true)
}

async function importAll() {
  importing.value = true
  let result
  try {
    result = await send(false)
  } finally {
    importing.value = false
  }
  if (!result) return
  done.value = `Imported ${result.created} project${result.created === 1 ? '' : 's'}.`
  reset()
  emit('imported')
}
</script>

<template>
  <div class="project-import">
    <button class="button button--ghost" type="button" :aria-expanded="open" @click="open = !open">
      Import CSV
    </button>
    <!-- Room beside the button, e.g. for a download. -->
    <slot />
    <p v-if="done" class="notice" role="status" data-testid="import-done">{{ done }}</p>
    <section v-if="open" class="panel" aria-label="Import projects">
      <p class="muted small">
        A CSV file whose first line names the columns: <code>name</code>, and optionally
        <code>description</code>, <code>status</code> (active, done or archived),
        <code>due_on</code> (a date like 2027-03-31) and <code>owner</code> (a member's user name;
        you, if left out). A file from <strong>Download CSV</strong> fits as it is. Nothing is made
        until you confirm, and then every line or none.
      </p>
      <label>
        CSV file
        <input
          type="file"
          name="import_file"
          accept=".csv,text/csv"
          :disabled="importing"
          @change="onFile"
        />
      </label>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <template v-if="rows.length">
        <p class="small">
          {{ fileName }}: {{ rows.length }} line{{ rows.length === 1 ? '' : 's'
          }}<template v-if="wrong">, {{ wrong }} to fix</template>.
        </p>
        <table class="table" data-testid="import-preview">
          <thead>
            <tr>
              <th scope="col">Line</th>
              <th scope="col">Name</th>
              <th scope="col">Status</th>
              <th scope="col">Due</th>
              <th scope="col">Owner</th>
              <th scope="col">Problems</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.line" :class="{ 'row--error': row.errors.length }">
              <td>{{ row.line }}</td>
              <td>{{ row.name }}</td>
              <td>{{ row.status }}</td>
              <td>{{ row.due_on || '—' }}</td>
              <td>{{ row.owner || 'you' }}</td>
              <td>{{ row.errors.join(' ') || 'OK' }}</td>
            </tr>
          </tbody>
        </table>
        <div class="form__actions">
          <button class="button" type="button" :disabled="!ready || busy" @click="importAll">
            Import {{ rows.length }} project{{ rows.length === 1 ? '' : 's' }}
          </button>
          <!-- Not while importing: the import goes ahead, and its outcome must show. -->
          <button class="button button--ghost" type="button" :disabled="importing" @click="cancel">
            Cancel
          </button>
        </div>
      </template>
    </section>
  </div>
</template>
