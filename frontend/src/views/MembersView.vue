<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  afterLeavingTenant,
  api,
  currentMembership,
  loadTenants,
  session,
} from '../auth/session.js'
import InviteLinks from '../components/InviteLinks.vue'
import TwoFactorPolicy from '../components/TwoFactorPolicy.vue'
import { downloadBlob, today } from '../util/download.js'

const ROLES = ['member', 'admin', 'owner']

const router = useRouter()
const members = ref([])
const invitations = ref([])
const loading = ref(false)
const error = ref('')
const notice = ref('')
const invite = reactive({ user: '', role: 'member' })

const me = computed(() => currentMembership())
const isOwner = computed(() => me.value?.role === 'owner')
const canManage = computed(() => ['owner', 'admin'].includes(me.value?.role))
const downloading = ref(false)

/** The member list as CSV (owners and admins; the server logs each download). */
async function downloadCsv() {
  downloading.value = true
  error.value = ''
  const tenant = session.tenant // The file is named for the tenant it came from.
  try {
    const file = await api.get('/members/export/', { blob: true })
    downloadBlob(file, `${tenant}-members-${today()}.csv`)
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  } finally {
    downloading.value = false
  }
}
// Admins can hand out member/admin; only owners can create owners.
const grantableRoles = computed(() => (isOwner.value ? ROLES : ROLES.filter((r) => r !== 'owner')))

// A role the menu no longer offers (another tenant, or demoted): back to member.
watch(grantableRoles, (roles) => {
  if (!roles.includes(invite.role)) invite.role = 'member'
})

// The API refuses to leave a tenant without an owner; say so before the click.
const ownerCount = computed(() => members.value.filter((m) => m.role === 'owner').length)
const LAST_OWNER_HINT = 'A tenant needs an owner. Make someone else owner first.'

function isLastOwner(member) {
  return member.role === 'owner' && ownerCount.value === 1
}

function canEdit(member) {
  if (!canManage.value) return false
  return isOwner.value || member.role !== 'owner'
}

let latest = 0 // Only the newest load's answer is shown.

async function load() {
  loading.value = true
  error.value = ''
  const tenant = session.tenant
  const ticket = ++latest
  const current = () => ticket === latest && tenant === session.tenant
  try {
    const found = await api.get('/members/')
    const pending = canManage.value ? await api.get('/invitations/') : []
    // An answer for a tenant the session has since left, or overtaken: drop it.
    if (!current()) return
    members.value = found
    invitations.value = pending
  } catch (e) {
    if (current()) error.value = e.message
  } finally {
    if (ticket === latest) loading.value = false
  }
}

async function run(action, success) {
  error.value = ''
  notice.value = ''
  const tenant = session.tenant
  try {
    await action()
    // Switched tenant meanwhile: "Invited bob" would read as this tenant's.
    if (tenant !== session.tenant) return
    notice.value = success
    await load()
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

function sendInvite() {
  const { user, role } = invite
  return run(async () => {
    await api.post('/invitations/', { user: user.trim(), role })
    invite.user = ''
    invite.role = 'member'
  }, `Invited ${user.trim()}. If they have an account, they'll see the invitation on their Tenants page.`)
}

// Inviting the same person again replaces the invitation: a fresh expiry, and
// (if they have an account) a fresh notice. Admins can't renew an owner invitation.
function canResend(invitation) {
  return invitation.role !== 'owner' || isOwner.value
}

function resend(invitation) {
  return run(
    () =>
      api.post('/invitations/', {
        user: invitation.identifier,
        role: invitation.role,
        resend: true, // Keeps the account it was matched to.
      }),
    `Sent the invitation for ${invitation.identifier} again, with a new expiry date.`,
  )
}

function revoke(invitation) {
  return run(
    () => api.delete(`/invitations/${invitation.id}/`),
    `Withdrew the invitation for ${invitation.identifier}.`,
  )
}

async function setRole(member, role, select) {
  await run(async () => {
    await api.patch(`/members/${member.id}/`, { role })
    // Your own role: the menus, links and this page's controls follow it.
    if (member.is_you) await loadTenants()
  }, `${member.username} is now ${role}.`)
  // Failed: the menu goes back to the role they still have.
  if (select) select.value = members.value.find((m) => m.id === member.id)?.role ?? member.role
}

async function remove(member) {
  const leaving = member.is_you
  const question = leaving
    ? `Leave ${me.value?.name ?? 'this tenant'}? You will lose access to its data.`
    : `Remove ${member.username} from this tenant?`
  if (!window.confirm(question)) return
  if (!leaving)
    return run(() => api.delete(`/members/${member.id}/`), `Removed ${member.username}.`)

  error.value = ''
  const slug = session.tenant
  const switches = session.switches
  const sessionId = session.sessionId
  try {
    await api.delete(`/members/${member.id}/`)
    // Signed out, or another person's session taken up here: nothing to move.
    if (sessionId !== session.sessionId) return
    if (slug !== session.tenant) {
      // Moved meanwhile: the session is elsewhere already; just drop the tenant left.
      await loadTenants()
      // Moved on its own (not a switch): this page is the left tenant's; go on.
      if (session.switches === switches) {
        router.push({ name: session.tenant ? 'projects' : 'tenants' })
      }
      return
    }
    const next = await afterLeavingTenant()
    // Another person's page by now (a sign-out here, from the tenant's own
    // subdomain, still goes on to the login page).
    if (sessionId !== session.sessionId && session.refresh) return
    if (session.switches !== switches) return // Switched meanwhile: they're busy there.
    if (!session.access) {
      // Left from the tenant's own subdomain: signed out here, see the main site.
      router.push({ name: 'login', query: { left: slug } })
      return
    }
    // The router sends a session with no tenant left to the Tenants page.
    router.push({ name: next ? 'projects' : 'tenants' })
  } catch (e) {
    if (slug === session.tenant) error.value = e.message
  }
}

onMounted(load)
// Another tenant: not the old one's members under its name while this loads.
watch(
  () => session.tenant,
  () => {
    members.value = []
    invitations.value = []
    notice.value = ''
    error.value = ''
    load()
  },
)
</script>

<template>
  <section class="card">
    <h1>Members</h1>
    <p class="muted">Everyone with access to {{ me?.name ?? 'this tenant' }}.</p>
    <p v-if="canManage">
      <button
        class="button button--ghost"
        type="button"
        :disabled="downloading"
        @click="downloadCsv"
      >
        {{ downloading ? 'Preparing…' : 'Download the member list (CSV)' }}
      </button>
    </p>

    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>
    <p v-if="loading && !members.length" class="muted">Loading…</p>

    <ul class="list" data-testid="members">
      <li v-for="member in members" :key="member.id" class="list__item">
        <div class="list__main">
          <strong>{{ member.username }}</strong>
          <span v-if="member.is_you" class="badge badge--active">you</span>
          <span v-if="member.email" class="muted small">{{ member.email }}</span>
          <span
            v-if="member.two_factor !== null && member.two_factor !== undefined"
            class="badge"
            :class="{ 'badge--active': member.two_factor }"
            data-testid="member-two-factor"
          >
            {{ member.two_factor ? 'two-factor on' : 'no two-factor' }}
          </span>
          <span v-if="member.is_active === false" class="badge">deactivated</span>
          <RouterLink
            v-if="member.projects_owned"
            class="small"
            data-testid="member-projects"
            :to="{ name: 'projects', query: { owner: member.username } }"
          >
            Owns {{ member.projects_owned }} project{{ member.projects_owned === 1 ? '' : 's' }}
          </RouterLink>
        </div>
        <div class="list__actions">
          <select
            v-if="canEdit(member)"
            :value="member.role"
            :aria-label="`Role of ${member.username}`"
            :disabled="isLastOwner(member)"
            :title="isLastOwner(member) ? LAST_OWNER_HINT : undefined"
            @change="setRole(member, $event.target.value, $event.target)"
          >
            <option v-for="role in grantableRoles" :key="role" :value="role">{{ role }}</option>
          </select>
          <span v-else class="badge">{{ member.role }}</span>
          <button
            v-if="member.is_you || canEdit(member)"
            class="button button--danger"
            type="button"
            :disabled="isLastOwner(member)"
            :title="isLastOwner(member) ? LAST_OWNER_HINT : undefined"
            @click="remove(member)"
          >
            {{ member.is_you ? 'Leave' : 'Remove' }}
          </button>
        </div>
      </li>
    </ul>

    <template v-if="canManage">
      <h2>Invite someone</h2>
      <p class="muted small">
        They join after accepting. They keep their one sign-in for every tenant.
      </p>
      <form class="form form--row" @submit.prevent="sendInvite">
        <input
          v-model="invite.user"
          name="user"
          placeholder="Username or email"
          aria-label="Username or email to invite"
          autocomplete="off"
          required
        />
        <select v-model="invite.role" name="role" aria-label="Role">
          <option v-for="role in grantableRoles" :key="role" :value="role">{{ role }}</option>
        </select>
        <button class="button" type="submit">Invite</button>
      </form>

      <template v-if="invitations.length">
        <h2>Pending invitations</h2>
        <ul class="list" data-testid="invitations">
          <li v-for="invitation in invitations" :key="invitation.id" class="list__item">
            <div class="list__main">
              <strong>{{ invitation.identifier }}</strong>
              <span class="badge">{{ invitation.role }}</span>
              <span class="muted small">
                expires {{ new Date(invitation.expires_at).toLocaleDateString() }}
              </span>
            </div>
            <div class="list__actions">
              <button
                v-if="canResend(invitation)"
                class="button button--ghost"
                type="button"
                :aria-label="`Send again to ${invitation.identifier}`"
                @click="resend(invitation)"
              >
                Send again
              </button>
              <button class="button button--ghost" type="button" @click="revoke(invitation)">
                Withdraw
              </button>
            </div>
          </li>
        </ul>
      </template>

      <InviteLinks :is-owner="isOwner" />
      <TwoFactorPolicy :is-owner="isOwner" @changed="load" />
    </template>
  </section>
</template>
