<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  acceptInvitation,
  api,
  createTenant,
  currentMembership,
  exportTenant,
  loadTenants,
  logout,
  session,
} from '../auth/session.js'
import CloseTenant from '../components/CloseTenant.vue'
import ExportData from '../components/ExportData.vue'

const router = useRouter()
const form = reactive({ slug: '', name: '' })
const error = ref('')
const notice = ref('')
const offers = ref([])
const ownsCurrent = computed(() => currentMembership()?.role === 'owner')

async function loadOffers() {
  offers.value = await api.get('/me/invitations/', { tenant: false }) // The account's own.
}

async function respond(offer, answer) {
  error.value = ''
  notice.value = ''
  try {
    if (answer === 'accept') {
      const entered = await acceptInvitation(offer)
      notice.value = entered
        ? `You joined ${offer.tenant_name}.`
        : `You joined ${offer.tenant_name}. Switch to it from the menu.`
    } else {
      await api.post(`/me/invitations/${offer.id}/decline/`, undefined, { tenant: false })
    }
    await loadOffers()
  } catch (e) {
    error.value = e.message
  }
}

async function submit() {
  error.value = ''
  notice.value = ''
  try {
    const wasTenantless = !session.tenant
    const tenant = await createTenant(form.slug.trim().toLowerCase(), form.name.trim())
    notice.value = wasTenantless
      ? `Created “${tenant.name}”. Onboarding runs in the background.`
      : `Created “${tenant.name}”. Onboarding runs in the background; switch to it from the menu.`
    form.slug = ''
    form.name = ''
  } catch (e) {
    error.value = e.message
  }
}

async function signOutEverywhere() {
  if (!window.confirm('Sign out on every device, including this one?')) return
  await logout({ everywhere: true })
  router.push({ name: 'login' })
}

onMounted(() => Promise.all([loadTenants(), loadOffers()]).catch((e) => (error.value = e.message)))
</script>

<template>
  <section class="card">
    <h1>Your tenants</h1>
    <p v-if="!session.tenants.length" class="muted" data-testid="no-tenants">
      You are not in a tenant yet. Accept an invitation below, or create a tenant of your own.
    </p>
    <ul class="list">
      <li v-for="tenant in session.tenants" :key="tenant.slug" class="list__item">
        <div class="list__main">
          <strong>{{ tenant.name }}</strong>
          <code>{{ tenant.slug }}</code>
          <span class="badge">{{ tenant.role }}</span>
          <span v-if="tenant.slug === session.tenant" class="badge badge--active">current</span>
          <span v-if="!tenant.onboarded" class="muted small">onboarding…</span>
        </div>
      </li>
    </ul>

    <template v-if="offers.length">
      <h2>Invitations for you</h2>
      <ul class="list" data-testid="offers">
        <li v-for="offer in offers" :key="offer.id" class="list__item">
          <div class="list__main">
            <strong>{{ offer.tenant_name }}</strong>
            <span class="badge">{{ offer.role }}</span>
            <span v-if="offer.invited_by" class="muted small">from {{ offer.invited_by }}</span>
          </div>
          <div class="list__actions">
            <button class="button" type="button" @click="respond(offer, 'accept')">Accept</button>
            <button class="button button--ghost" type="button" @click="respond(offer, 'decline')">
              Decline
            </button>
          </div>
        </li>
      </ul>
    </template>

    <h2>Create a tenant</h2>
    <form class="form form--row" @submit.prevent="submit">
      <input
        v-model="form.slug"
        name="slug"
        placeholder="slug (e.g. initech)"
        aria-label="Tenant slug"
        maxlength="50"
        required
      />
      <input
        v-model="form.name"
        name="name"
        placeholder="Display name"
        aria-label="Tenant display name"
        maxlength="120"
        required
      />
      <button class="button" type="submit">Create</button>
    </form>
    <p v-if="notice" class="notice">{{ notice }}</p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>

    <h2>Security</h2>
    <p class="muted small">
      Lost a device? This revokes every sign-in you have. Access tokens already issued stop working
      within minutes.
    </p>
    <button class="button button--danger" type="button" @click="signOutEverywhere">
      Sign out everywhere
    </button>
    <template v-if="ownsCurrent">
      <h2>Export {{ currentMembership().name }}</h2>
      <p class="muted small">
        Download the tenant's members, invitations, projects, theme and activity log as JSON.
      </p>
      <ExportData
        :load="exportTenant"
        :filename="`${currentMembership().slug}-export`"
        label="Download tenant data"
        data-testid="export-tenant"
      />
      <!-- Keyed: another tenant starts a fresh form, with its own count of members. -->
      <CloseTenant :key="currentMembership().slug" :tenant="currentMembership()" />
    </template>
  </section>
</template>
