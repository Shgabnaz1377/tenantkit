<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../auth/session.js'
import { cursorOf } from '../util/cursor.js'
import MentionTextarea from './MentionTextarea.vue'

const props = defineProps({
  projectId: { type: Number, required: true },
  projectName: { type: String, default: '' },
})

const MAX = 5000

const comments = ref([])
const next = ref(null)
const loading = ref(false)
const error = ref('')
const draft = ref('')
const posting = ref(false)
const editing = ref(null) // { id, body }

const base = () => `/projects/${props.projectId}/comments/`

async function load(more = false) {
  loading.value = true
  error.value = ''
  try {
    const page = await api.get(
      more && next.value ? `${base()}?cursor=${encodeURIComponent(next.value)}` : base(),
    )
    comments.value = more ? [...comments.value, ...page.results] : page.results
    next.value = cursorOf(page.next)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function post() {
  posting.value = true
  error.value = ''
  try {
    const comment = await api.post(base(), { body: draft.value })
    // Newest at the bottom; if older pages are still to load, it shows once they are.
    if (!next.value) comments.value = [...comments.value, comment]
    draft.value = ''
  } catch (e) {
    error.value = e.data?.body?.[0] ?? e.message
  } finally {
    posting.value = false
  }
}

// The comment whose edit is being saved: a second click on Save while it goes
// would send it twice.
const saving = ref(null)

async function saveEdit() {
  const { id, body } = editing.value
  if (saving.value === id) return
  saving.value = id
  error.value = ''
  try {
    const updated = await api.patch(`${base()}${id}/`, { body })
    comments.value = comments.value.map((c) => (c.id === updated.id ? updated : c))
    // Only this edit: another one opened while it saved keeps what's typed in it.
    if (editing.value?.id === id) editing.value = null
  } catch (e) {
    error.value = e.data?.body?.[0] ?? e.message
  } finally {
    if (saving.value === id) saving.value = null
  }
}

async function remove(comment) {
  const question = comment.is_yours
    ? 'Delete your comment?'
    : `Delete ${comment.author}'s comment? This goes in the activity log.`
  if (!window.confirm(question)) return
  error.value = ''
  try {
    await api.delete(`${base()}${comment.id}/`)
    comments.value = comments.value.filter((c) => c.id !== comment.id)
  } catch (e) {
    error.value = e.message
  }
}

// Split a body into text and @mentions, to show the mentions apart (as text: no HTML).
const MENTION = /(?<![\p{L}\p{N}_.+@-])@[\p{L}\p{N}_.+-]*[\p{L}\p{N}_+]/gu
function parts(body) {
  const out = []
  let last = 0
  for (const match of body.matchAll(MENTION)) {
    if (match.index > last) out.push({ text: body.slice(last, match.index) })
    out.push({ text: match[0], mention: true })
    last = match.index + match[0].length
  }
  if (last < body.length) out.push({ text: body.slice(last) })
  return out
}

function when(iso) {
  return new Date(iso).toLocaleString()
}

onMounted(() => load())
</script>

<template>
  <section class="comments" :aria-label="`Comments on ${projectName}`" data-testid="comments">
    <p v-if="loading && !comments.length" class="muted small">Loading comments…</p>
    <p v-else-if="!comments.length" class="muted small">No comments yet.</p>
    <ol class="comments__list">
      <li v-for="comment in comments" :key="comment.id" class="comments__item">
        <p class="small">
          <strong>{{ comment.author }}</strong>
          <span class="muted"> · {{ when(comment.created_at) }}</span>
          <span v-if="comment.edited_at" class="muted"> · edited</span>
        </p>
        <form v-if="editing && editing.id === comment.id" class="form" @submit.prevent="saveEdit">
          <MentionTextarea
            v-model="editing.body"
            :maxlength="MAX"
            rows="3"
            aria-label="Edit comment"
            required
          />
          <div class="form--row">
            <button class="button" type="submit" :disabled="saving === comment.id">Save</button>
            <button class="button button--ghost" type="button" @click="editing = null">
              Cancel
            </button>
          </div>
        </form>
        <p v-else class="comments__body">
          <template v-for="(part, i) in parts(comment.body)" :key="i"
            ><span v-if="part.mention" class="mention">{{ part.text }}</span
            ><template v-else>{{ part.text }}</template></template
          >
        </p>
        <div v-if="!editing || editing.id !== comment.id" class="comments__actions small">
          <button
            v-if="comment.is_yours"
            class="link-button"
            type="button"
            @click="editing = { id: comment.id, body: comment.body }"
          >
            Edit
          </button>
          <button
            v-if="comment.can_delete"
            class="link-button"
            type="button"
            @click="remove(comment)"
          >
            Delete
          </button>
        </div>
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
    <form class="form" @submit.prevent="post">
      <MentionTextarea
        v-model="draft"
        name="comment"
        :maxlength="MAX"
        rows="2"
        placeholder="Add a comment (@name tells someone)"
        aria-label="Add a comment"
        required
      />
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button button--small" type="submit" :disabled="posting || !draft.trim()">
        {{ posting ? 'Posting…' : 'Comment' }}
      </button>
    </form>
  </section>
</template>
