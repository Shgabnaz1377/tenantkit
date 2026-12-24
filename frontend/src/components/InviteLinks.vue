<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import {
  createInviteLink,
  currentMembership,
  listInviteLinks,
  revokeInviteLink,
  session,
} from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

// Owners and admins: links anyone can use to join, within limits.
const props = defineProps({ isOwner: { type: Boolean, default: false } })

const links = ref([])
const form = reactive({ role: 'member', expiresInDays: 7, maxUses: '', allowedDomain: '' })
const state = reactive({ busy: false, errors: {}, error: '' })
const created = ref(null) // `{ id, url }` of the link just made, shown once.
const copied = ref(false)

const day = (value) => new Date(value).toLocaleDateString()

async function load() {
  const tenant = session.tenant
  try {
    const found = await listInviteLinks()
    // An answer for a tenant the session has since left: drop it (a newer load runs).
    if (tenant === session.tenant) links.value = found
  } catch (e) {
    if (tenant === session.tenant) state.error = e.message
  }
}

onMounted(load)
// The Members page stays mounted across a tenant switch: forget the old tenant's links.
watch(
  () => session.tenant,
  () => {
    created.value = null
    links.value = []
    Object.assign(state, { errors: {}, error: '' })
    load()
  },
)

async function create() {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  copied.value = false
  const tenant = session.tenant
  const tenantName = currentMembership()?.name ?? tenant
  try {
    const link = await createInviteLink({
      role: form.role,
      expiresInDays: Number(form.expiresInDays) || 7,
      maxUses: Number(form.maxUses) || null,
      allowedDomain: form.allowedDomain.trim(),
    })
    if (tenant !== session.tenant) {
      // Switched meanwhile: the link is shown only now, so show it, saying whose it is.
      created.value = { id: link.id, url: link.url, elsewhere: tenantName }
      return
    }
    created.value = { id: link.id, url: link.url }
    Object.assign(form, { maxUses: '', allowedDomain: '' })
    await load()
  } catch (e) {
    if (tenant !== session.tenant) return
    state.errors = fieldErrors(e)
    state.error = Object.keys(state.errors).length ? '' : e.message
  } finally {
    state.busy = false
  }
}

async function copy() {
  await navigator.clipboard.writeText(created.value.url)
  copied.value = true
}

async function revoke(link) {
  state.error = ''
  const tenant = session.tenant
  try {
    await revokeInviteLink(link.id)
    if (created.value?.id === link.id) created.value = null
    await load()
  } catch (e) {
    if (tenant === session.tenant) state.error = e.message
  }
}

function limits(link) {
  const parts = [link.max_uses ? `${link.uses} of ${link.max_uses} uses` : `${link.uses} uses`]
  if (link.allowed_domain) parts.push(`@${link.allowed_domain} only`)
  parts.push(link.usable ? `expires ${day(link.expires_at)}` : 'no longer works')
  return parts.join(' · ')
}
</script>

<template>
  <section class="invite-links">
    <h2>Invite links</h2>
    <p class="muted small">
      Anyone with a link can join, until it expires or runs out of uses. Each person takes a seat on
      the plan. Share links only with people you'd invite.
    </p>

    <div v-if="created" class="notice" data-testid="new-invite-link">
      <p><strong>Copy this link now.</strong> It won't be shown again.</p>
      <p v-if="created.elsewhere" data-testid="new-invite-link-elsewhere">
        It joins people to {{ created.elsewhere }}, not the tenant you are in now.
      </p>
      <p>
        <code class="secret" data-testid="new-invite-link-url">{{ created.url }}</code>
      </p>
      <div class="form__actions">
        <button class="button" type="button" @click="copy">{{ copied ? 'Copied' : 'Copy' }}</button>
        <button class="button button--ghost" type="button" @click="created = null">Done</button>
      </div>
    </div>

    <form class="filters" aria-label="New invite link" @submit.prevent="create">
      <label>
        Joins as
        <select v-model="form.role" name="link_role">
          <option value="member">member</option>
          <option v-if="props.isOwner" value="admin">admin</option>
        </select>
      </label>
      <label>
        Expires after (days)
        <input v-model="form.expiresInDays" name="link_days" type="number" min="1" max="90" />
      </label>
      <label>
        Uses (empty for any)
        <input v-model="form.maxUses" name="link_uses" type="number" min="1" max="1000" />
      </label>
      <label>
        Email domain (optional)
        <input v-model="form.allowedDomain" name="link_domain" placeholder="example.com" />
      </label>
      <button class="button" type="submit" :disabled="state.busy">Make link</button>
    </form>
    <p v-for="(message, field) in state.errors" :key="field" class="field-error">
      {{ message }}
    </p>
    <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>

    <ul v-if="links.length" class="list" data-testid="invite-links">
      <li v-for="link in links" :key="link.id" class="list__item">
        <div class="list__main">
          <span class="badge">{{ link.role }}</span>
          <span class="small">{{ limits(link) }}</span>
          <span class="muted small">made by {{ link.created_by ?? 'someone' }}</span>
        </div>
        <div v-if="link.role !== 'admin' || props.isOwner" class="list__actions">
          <button class="button button--ghost" type="button" @click="revoke(link)">Revoke</button>
        </div>
      </li>
    </ul>
  </section>
</template>
