<script setup>
import { computed, defineAsyncComponent, h, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, canManageTenant, loadTenants, session, switchTenant } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'
import ProjectTrash from '../components/ProjectTrash.vue'
import ProjectImport from '../components/ProjectImport.vue'
// Opened one project at a time, so fetched the first time they are opened.
// (Comments bring the mention box with them.)
// A panel whose code didn't load (after a deploy, say) says so instead of staying blank.
const PanelFailed = {
  render: () =>
    h(
      'p',
      { class: 'alert', role: 'alert' },
      'This part did not load. Reload the page to try again.',
    ),
}
const panel = (loader) => defineAsyncComponent({ loader, errorComponent: PanelFailed })
const ProjectComments = panel(() => import('../components/ProjectComments.vue'))
const ProjectHistory = panel(() => import('../components/ProjectHistory.vue'))
import { dueWords } from '../util/dueDate.js'
import { downloadBlob, today } from '../util/download.js'

const STATUSES = ['active', 'done', 'archived']
const capitalize = (text) => text.charAt(0).toUpperCase() + text.slice(1)
const ORDERINGS = [
  ['-created_at', 'Newest first'],
  ['created_at', 'Oldest first'],
  ['name', 'Name A–Z'],
  ['-updated_at', 'Recently updated'],
  ['due_on', 'Due soonest'],
]
const DUES = [
  ['overdue', 'Overdue'],
  ['soon', 'Due in 7 days'],
]
// Must match the API's PAGE_SIZE; only used to show "page x of y".
const PAGE_SIZE = 50

const projects = ref([])
const count = ref(0)
const page = ref(1)
const hasNext = ref(false)
const loading = ref(false)
const error = ref('')
const filter = ref('')
// From a due reminder: /projects?due=soon. From the Members page: ?owner=dave.
const dueFromLink = useRoute().query.due
const owner = ref(String(useRoute().query.owner ?? ''))
const due = ref(DUES.some(([value]) => value === dueFromLink) ? dueFromLink : '')
const search = ref('')
const ordering = ref('-created_at')
const draft = reactive({ name: '', description: '', due: '' })
const editing = ref(null)
// The project whose comments are open (one at a time).
const commentsFor = ref(null)
// The project whose history is open (one at a time).
const historyFor = ref(null)
// What was just moved to the trash, for the "Undo" notice: `{ ids, label }`.
const trashed = ref(null)
// Ticked projects on this page, by id.
const selected = ref(new Set())
const bulkStatus = ref('done')
const selectedProjects = computed(() => projects.value.filter((p) => selected.value.has(p.id)))
const allSelected = computed(
  () => projects.value.length > 0 && selectedProjects.value.length === projects.value.length,
)
// Offer the bulk trash only when every ticked project could be deleted alone.
const canTrashSelection = computed(() => selectedProjects.value.every(canDelete))
const trashVersion = ref(0)

// Mirrors the API rule, so nobody is offered a button that can only fail.
function canDelete(project) {
  return canManageTenant() || project.owner === session.user?.username
}

const pageCount = computed(() => Math.max(1, Math.ceil(count.value / PAGE_SIZE)))

// Responses can arrive out of order (typing fast, switching tenant); only the
// latest request may update the list.
let latest = 0

/** The list's filters and order, as query parameters (no page). */
function filters() {
  const params = new URLSearchParams({ ordering: ordering.value })
  if (filter.value) params.set('status', filter.value)
  if (due.value) params.set('due', due.value)
  if (owner.value) params.set('owner', owner.value)
  if (search.value.trim()) params.set('search', search.value.trim())
  return params
}

const downloading = ref(false)

/** Every project the list shows (all pages), as CSV the importer takes back. */
async function downloadCsv() {
  downloading.value = true
  error.value = ''
  const tenant = session.tenant // The file is named for the tenant it came from.
  try {
    const file = await api.get(`/projects/export/?${filters()}`, { blob: true })
    downloadBlob(file, `${tenant}-projects-${today()}.csv`)
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  } finally {
    downloading.value = false
  }
}

async function load() {
  const ticket = ++latest
  loading.value = true
  error.value = ''
  try {
    const params = filters()
    params.set('page', String(page.value))
    const data = await api.get(`/projects/?${params}`)
    if (ticket !== latest) return
    projects.value = data.results
    // Keep ticks only on projects still shown.
    const shown = new Set(data.results.map((p) => p.id))
    selected.value = new Set([...selected.value].filter((id) => shown.has(id)))
    count.value = data.count
    hasNext.value = Boolean(data.next)
  } catch (e) {
    if (ticket !== latest) return
    // Deleting the last item on the last page leaves us past the end.
    if (e.status === 404 && page.value > 1) {
      page.value -= 1
      return load()
    }
    error.value = e.message
  } finally {
    if (ticket === latest) loading.value = false
  }
}

function goTo(n) {
  page.value = n
  load()
}

function restart() {
  page.value = 1
  load()
}

let searchTimer
function onSearchInput() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(restart, 250)
}

async function create() {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  error.value = ''
  try {
    await api.post('/projects/', {
      name: draft.name,
      description: draft.description,
      due_on: draft.due || null,
    })
    // Switched meanwhile: the form holds what was typed for the new tenant now.
    if (tenant !== session.tenant) return
    draft.name = ''
    draft.description = ''
    draft.due = ''
    await load()
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

// The copy just made, for its notice: its name.
const copied = ref('')

async function duplicate(project) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  error.value = ''
  copied.value = ''
  try {
    const copy = await api.post(`/projects/${project.id}/duplicate/`, {})
    if (tenant === session.tenant) copied.value = copy.name
    // Newest first shows it at the top; other orders show it where it falls.
    await load()
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

// Writes say which version they change, so nobody overwrites an edit they never saw.
const ifMatch = (version) => ({ headers: { 'If-Match': `"${version}"` } })

function startEdit(project) {
  editing.value = {
    id: project.id,
    name: project.name,
    description: project.description,
    due: project.due_on ?? '',
    version: project.version,
    // The project as someone else saved it meanwhile, when saving found that.
    theirs: null,
  }
}

async function saveEdit() {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  const { id, name, description, due, version } = editing.value
  error.value = ''
  try {
    const body = { name, description, due_on: due || null }
    await api.patch(`/projects/${id}/`, body, ifMatch(version))
    if (tenant !== session.tenant) return
    // Only this form: another one opened while it saved keeps what's typed in it.
    if (editing.value?.id === id) editing.value = null
    await load()
  } catch (e) {
    if (tenant !== session.tenant) return
    // The form may be gone (cancelled, or closed by a switch away and back).
    if (e.status === 412 && e.data?.current) {
      if (editing.value?.id === id) editing.value.theirs = e.data.current
      else error.value = e.message
    } else error.value = e.message
  }
}

function keepMine() {
  // Save again over their version, now that it has been seen.
  editing.value.version = editing.value.theirs.version
  editing.value.theirs = null
  return saveEdit()
}

function useTheirs() {
  const { name, description, due_on, version } = editing.value.theirs
  Object.assign(editing.value, { name, description, due: due_on ?? '', version, theirs: null })
}

// Handing a project to another member: `{ id, user }` while the picker is open.
const handing = ref(null)
const members = ref([])

async function startHanding(project) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  error.value = ''
  try {
    const all = await api.get('/members/')
    if (tenant !== session.tenant) return // The old tenant's members.
    members.value = all
      .filter((m) => m.is_active !== false && m.username !== project.owner)
      .map((m) => m.username)
      .sort((a, b) => a.localeCompare(b))
    handing.value = { id: project.id, user: members.value[0] ?? '' }
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

async function handOn(project) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  error.value = ''
  let problem = ''
  try {
    await api.post(
      `/projects/${project.id}/owner/`,
      { user: handing.value.user },
      ifMatch(project.version),
    )
    // Only this picker: another one opened while it saved keeps its choice.
    if (tenant === session.tenant && handing.value?.id === project.id) handing.value = null
  } catch (e) {
    problem =
      e.status === 412
        ? `${e.message} The list now shows it as it is.`
        : fieldErrors(e).user || e.message // `user` may be a list or a plain string.
  }
  await load()
  // Only a failure is reported: a success keeps whatever the reload itself found.
  if (problem && tenant === session.tenant) error.value = problem
}

async function setStatus(project, status) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  error.value = ''
  let problem = ''
  try {
    await api.patch(`/projects/${project.id}/`, { status }, ifMatch(project.version))
  } catch (e) {
    problem = e.status === 412 ? `${e.message} The list now shows it as it is.` : e.message
  }
  // Reload either way, so the menu shows what was really saved; load() clears errors.
  await load()
  if (problem && tenant === session.tenant) error.value = problem
}

// No confirmation: deleting only moves the project to the trash, and Undo is right there.
async function remove(project) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  error.value = ''
  try {
    await api.delete(`/projects/${project.id}/`)
    if (tenant === session.tenant) trashed.value = { ids: [project.id], label: `“${project.name}”` }
    trashVersion.value += 1
    await load()
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

function toggle(project) {
  const next = new Set(selected.value)
  if (next.has(project.id)) next.delete(project.id)
  else next.add(project.id)
  selected.value = next
}

function toggleAll() {
  selected.value = allSelected.value ? new Set() : new Set(projects.value.map((p) => p.id))
}

// One request for the whole selection: the API changes all of them or none.
async function runBulk(action, extra = {}) {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  const ids = selectedProjects.value.map((p) => p.id)
  error.value = ''
  try {
    await api.post('/projects/bulk/', { ids, action, ...extra })
  } catch (e) {
    if (tenant === session.tenant)
      error.value = e.data?.ids ? `${e.message} (${namesOf(e.data.ids)})` : e.message
    return false
  }
  if (tenant === session.tenant) selected.value = new Set()
  return ids
}

function namesOf(ids) {
  return selectedNames(ids)
    .map(([, name]) => name)
    .join(', ')
}

// "Give to" in the bulk bar: the members to offer, loaded when first needed.
const bulkOwner = ref('')
const bulkOwners = ref(null)

async function loadBulkOwners() {
  if (bulkOwners.value) return
  const tenant = session.tenant
  try {
    const all = await api.get('/members/')
    if (tenant !== session.tenant) return // The old tenant's members.
    bulkOwners.value = all
      .filter((m) => m.is_active !== false)
      .map((m) => m.username)
      .sort((a, b) => a.localeCompare(b))
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

async function giveSelection() {
  if (!bulkOwner.value) return
  if (await runBulk('set_owner', { user: bulkOwner.value })) await load()
}

async function setSelectionStatus() {
  if (await runBulk('set_status', { status: bulkStatus.value })) await load()
}

function selectedNames(ids) {
  const byId = new Map(projects.value.map((p) => [p.id, p.name]))
  return ids.map((id) => [id, byId.get(id) ?? `#${id}`])
}

async function trashSelection() {
  const tenant = session.tenant
  const ids = await runBulk('trash')
  if (!ids || tenant !== session.tenant) return // No Undo bar for a tenant since left.
  const names = Object.fromEntries(selectedNames(ids))
  trashed.value = {
    ids,
    names,
    label: ids.length === 1 ? `“${names[ids[0]]}”` : `${ids.length} projects`,
  }
  trashVersion.value += 1
  await load()
}

async function undo() {
  const tenant = session.tenant // Outcomes for a tenant since left are not this page's.
  const { ids, names } = trashed.value
  error.value = ''
  const restore = (some) =>
    some.length === 1
      ? api.post(`/projects/${some[0]}/restore/`)
      : api.post('/projects/bulk/', { ids: some, action: 'restore' })
  try {
    await restore(ids)
  } catch (e) {
    // All or nothing: when some can't come back (restored meanwhile, purged, or
    // their name is taken again), bring back the rest and name the ones left.
    const blocked = ids.length > 1 && [404, 409].includes(e.status) ? (e.data?.ids ?? []) : []
    const rest = ids.filter((id) => !blocked.includes(id))
    if (!blocked.length || !rest.length) {
      if (tenant === session.tenant) error.value = e.message
      return
    }
    // Switched meanwhile: it would go to the new tenant, with the old one's ids.
    if (tenant !== session.tenant) return
    try {
      await restore(rest)
    } catch (again) {
      if (tenant === session.tenant) error.value = again.message
      return
    }
    const left = blocked.map((id) => names?.[id] ?? `#${id}`).join(', ')
    if (tenant === session.tenant) trashed.value = null
    trashVersion.value += 1
    await load()
    if (tenant === session.tenant)
      error.value = `Restored ${rest.length}, but not ${left}: ${e.message}`
    return
  }
  if (tenant === session.tenant) trashed.value = null
  trashVersion.value += 1
  await load()
}

function onRestored(project) {
  if (trashed.value?.ids.includes(project.id)) {
    const ids = trashed.value.ids.filter((id) => id !== project.id)
    trashed.value = ids.length ? { ...trashed.value, ids, label: `${ids.length} projects` } : null
  }
  load()
}

// A link from a mention mail: /projects?tenant=acme&comments=7 opens that project's
// comments (in that tenant) above the list, wherever the project is in it. A due
// reminder's, /projects?tenant=acme&due=soon, moves into the tenant and filters.
const route = useRoute()
const router = useRouter()
const linked = ref(null) // { id, name }
const linkError = ref('')

async function openLinked() {
  const { tenant, comments, ...rest } = route.query
  if (!comments && !tenant) return false
  router.replace({ query: rest })
  let known = session.tenants.some((t) => t.slug === tenant)
  if (tenant && !known) {
    // Joined in another tab, maybe: this tab's list can be older.
    try {
      known = (await loadTenants()).some((t) => t.slug === tenant)
    } catch {
      // Offline: refuse as below.
    }
  }
  if (tenant && !known) {
    // Left it, or signed in as someone else: don't pass this tenant's list off as it.
    linkError.value = 'That link is for a tenant you are not in.'
    return false
  }
  const elsewhere = tenant && tenant !== session.tenant
  try {
    if (elsewhere) await switchTenant(tenant) // The tenant watcher below loads the list.
    if (comments) {
      const project = await api.get(`/projects/${Number(comments)}/`)
      linked.value = { id: project.id, name: project.name }
    }
  } catch (e) {
    linkError.value = e.status === 404 ? 'That project is gone, or in the trash.' : e.message
  }
  return Boolean(elsewhere) && session.tenant === tenant
}

onMounted(async () => {
  const switched = await openLinked()
  if (!switched) load()
})
// Start from page 1 whenever the tenant, the filter or the order changes.
watch(
  () => session.tenant,
  () => {
    trashVersion.value += 1
    trashed.value = null
    linked.value = null
    // The old tenant's project, open for editing or with its comments or history,
    // and its notices.
    copied.value = ''
    linkError.value = ''
    editing.value = null
    commentsFor.value = null
    historyFor.value = null
    handing.value = null
    bulkOwners.value = null
    bulkOwner.value = ''
    owner.value = ''
    selected.value = new Set()
    restart()
  },
)
watch([filter, due, owner, ordering], restart)
</script>

<template>
  <p v-if="linkError" class="alert" role="alert">{{ linkError }}</p>
  <section v-if="linked" class="card" data-testid="linked-comments">
    <div class="card__header">
      <h2>Comments on {{ linked.name }}</h2>
      <button class="button button--ghost button--small" type="button" @click="linked = null">
        Close
      </button>
    </div>
    <ProjectComments :project-id="linked.id" :project-name="linked.name" />
  </section>
  <section class="card">
    <div class="card__header">
      <h1>Projects</h1>
      <div class="toolbar">
        <input
          v-model="search"
          type="search"
          name="search"
          placeholder="Search"
          aria-label="Search projects"
          @input="onSearchInput"
        />
        <label class="inline">
          Status
          <select v-model="filter" name="status-filter">
            <option value="">All</option>
            <option v-for="s in STATUSES" :key="s" :value="s">{{ s }}</option>
          </select>
        </label>
        <label class="inline">
          Due
          <select v-model="due" name="due-filter">
            <option value="">Any</option>
            <option v-for="[value, label] in DUES" :key="value" :value="value">
              {{ label }}
            </option>
          </select>
        </label>
        <label class="inline">
          <input
            type="checkbox"
            name="only-mine"
            :checked="owner !== '' && owner === session.user?.username"
            @change="owner = $event.target.checked ? (session.user?.username ?? '') : ''"
          />
          Only mine
        </label>
        <label class="inline">
          Sort
          <select v-model="ordering" name="ordering">
            <option v-for="[value, label] in ORDERINGS" :key="value" :value="value">
              {{ label }}
            </option>
          </select>
        </label>
      </div>
    </div>

    <form class="form form--row" @submit.prevent="create">
      <input
        v-model="draft.name"
        name="name"
        placeholder="New project name"
        aria-label="New project name"
        maxlength="200"
        required
      />
      <input
        v-model="draft.description"
        name="description"
        placeholder="Description"
        aria-label="New project description"
      />
      <label class="inline small">
        Due
        <input v-model="draft.due" type="date" name="due" aria-label="New project due date" />
      </label>
      <button class="button" type="submit">Add</button>
    </form>
    <ProjectImport @imported="restart">
      <button
        class="button button--ghost"
        type="button"
        :disabled="downloading || !count"
        @click="downloadCsv"
      >
        {{ downloading ? 'Preparing…' : 'Download CSV' }}
      </button>
    </ProjectImport>

    <p
      v-if="owner && owner !== session.user?.username"
      class="notice inline"
      data-testid="owner-filter"
    >
      <span>Projects owned by {{ owner }}.</span>
      <button class="button button--ghost button--small" type="button" @click="owner = ''">
        Show everyone's
      </button>
    </p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <div v-if="copied" class="notice inline" role="status" data-testid="copied">
      <span>Made “{{ copied }}”, owned by you.</span>
      <button class="button button--ghost" type="button" @click="copied = ''">Dismiss</button>
    </div>
    <div v-if="trashed" class="notice inline" role="status" data-testid="trashed">
      <span>Moved {{ trashed.label }} to the trash.</span>
      <button class="button button--ghost" type="button" @click="undo">Undo</button>
      <button class="button button--ghost" type="button" @click="trashed = null">Dismiss</button>
    </div>
    <p v-if="loading" class="muted">Loading…</p>
    <p v-else-if="!projects.length" class="muted">
      {{ search || filter || due || owner ? 'No projects match.' : 'No projects here yet.' }}
    </p>

    <div v-if="projects.length" class="bulk-bar" data-testid="bulk-bar">
      <label class="inline">
        <input
          type="checkbox"
          :checked="allSelected"
          :indeterminate="selected.size > 0 && !allSelected"
          aria-label="Select every project on this page"
          @change="toggleAll"
        />
        {{ selected.size ? `${selected.size} selected` : 'Select all' }}
      </label>
      <template v-if="selected.size">
        <label class="inline">
          Set status
          <select v-model="bulkStatus" name="bulk-status">
            <option v-for="s in STATUSES" :key="s" :value="s">{{ s }}</option>
          </select>
        </label>
        <button class="button button--ghost" type="button" @click="setSelectionStatus">
          Apply
        </button>
        <label v-if="canTrashSelection" class="inline">
          Give to
          <select
            v-model="bulkOwner"
            name="bulk-owner"
            @focus="loadBulkOwners"
            @pointerdown="loadBulkOwners"
          >
            <option value="" disabled>someone…</option>
            <option v-for="name in bulkOwners ?? []" :key="name" :value="name">{{ name }}</option>
          </select>
        </label>
        <button
          v-if="canTrashSelection"
          class="button button--ghost"
          type="button"
          :disabled="!bulkOwner"
          @click="giveSelection"
        >
          Give
        </button>
        <button
          v-if="canTrashSelection"
          class="button button--danger"
          type="button"
          @click="trashSelection"
        >
          Move to trash
        </button>
        <button class="button button--ghost" type="button" @click="selected = new Set()">
          Clear
        </button>
      </template>
    </div>

    <ul class="list">
      <li v-for="project in projects" :key="project.id" class="list__item">
        <template v-if="editing && editing.id === project.id">
          <form class="form form--row" @submit.prevent="saveEdit">
            <input v-model="editing.name" aria-label="Project name" maxlength="200" required />
            <input v-model="editing.description" aria-label="Project description" />
            <input v-model="editing.due" type="date" aria-label="Project due date" />
            <button class="button" type="submit">Save</button>
            <button class="button button--ghost" type="button" @click="editing = null">
              Cancel
            </button>
          </form>
          <div v-if="editing.theirs" class="notice" role="alert" data-testid="edit-conflict">
            <p>
              <strong>Someone changed this project while you were editing it.</strong> It is now
              called “{{ editing.theirs.name }}”<template v-if="editing.theirs.description">
                with the description “{{ editing.theirs.description }}”</template
              >.
            </p>
            <div class="form__actions">
              <button class="button" type="button" @click="keepMine">Save mine over it</button>
              <button class="button button--ghost" type="button" @click="useTheirs">
                Start from theirs
              </button>
            </div>
          </div>
        </template>
        <template v-else>
          <input
            type="checkbox"
            class="list__check"
            :checked="selected.has(project.id)"
            :aria-label="`Select ${project.name}`"
            @change="toggle(project)"
          />
          <div class="list__main">
            <strong>{{ project.name }}</strong>
            <span :class="['badge', `badge--${project.status}`]">{{ project.status }}</span>
            <span v-if="project.is_overdue" class="badge badge--overdue">overdue</span>
            <p v-if="project.description" class="muted">{{ project.description }}</p>
            <form
              v-if="handing && handing.id === project.id"
              class="form form--row small"
              data-testid="hand-on"
              @submit.prevent="handOn(project)"
            >
              <label class="inline">
                Give to
                <select v-model="handing.user" name="new-owner" required>
                  <option v-for="name in members" :key="name" :value="name">{{ name }}</option>
                </select>
              </label>
              <button class="button button--small" type="submit" :disabled="!handing.user">
                Give
              </button>
              <button
                class="button button--ghost button--small"
                type="button"
                @click="handing = null"
              >
                Cancel
              </button>
              <span v-if="!members.length" class="muted">Nobody else to give it to.</span>
            </form>
            <p class="muted small">
              Owner: {{ project.owner ?? '—' }}
              <button
                v-if="canDelete(project) && !(handing && handing.id === project.id)"
                class="link-button"
                type="button"
                :aria-label="`Hand on ${project.name}`"
                @click="startHanding(project)"
              >
                Hand on
              </button>
              <template v-if="project.due_on">
                · <span data-testid="due">{{ capitalize(dueWords(project.due_on)) }}</span>
              </template>
            </p>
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
            <button
              class="button button--ghost"
              type="button"
              :aria-expanded="commentsFor === project.id"
              :aria-label="`Comments on ${project.name}`"
              @click="commentsFor = commentsFor === project.id ? null : project.id"
            >
              Comments
            </button>
            <button
              class="button button--ghost"
              type="button"
              :aria-expanded="historyFor === project.id"
              :aria-label="`History of ${project.name}`"
              @click="historyFor = historyFor === project.id ? null : project.id"
            >
              History
            </button>
            <button
              class="button button--ghost"
              type="button"
              :aria-label="`Duplicate ${project.name}`"
              @click="duplicate(project)"
            >
              Duplicate
            </button>
            <button
              v-if="canDelete(project)"
              class="button button--danger"
              type="button"
              @click="remove(project)"
            >
              Delete
            </button>
          </div>
          <ProjectComments
            v-if="commentsFor === project.id"
            :project-id="project.id"
            :project-name="project.name"
          />
          <ProjectHistory
            v-if="historyFor === project.id"
            :project-id="project.id"
            :project-name="project.name"
            :version="project.version"
          />
        </template>
      </li>
    </ul>

    <nav v-if="pageCount > 1" class="pager" aria-label="Pages">
      <button
        class="button button--ghost"
        type="button"
        :disabled="page <= 1"
        @click="goTo(page - 1)"
      >
        Previous
      </button>
      <span class="muted small">Page {{ page }} of {{ pageCount }} · {{ count }} projects</span>
      <button
        class="button button--ghost"
        type="button"
        :disabled="!hasNext"
        @click="goTo(page + 1)"
      >
        Next
      </button>
    </nav>

    <ProjectTrash :can-delete="canDelete" :version="trashVersion" @restored="onRestored" />
  </section>
</template>
