<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TenantSwitcher from './components/TenantSwitcher.vue'
import VerifyEmailBanner from './components/VerifyEmailBanner.vue'
import TwoFactorRequiredBanner from './components/TwoFactorRequiredBanner.vue'
import {
  canManageTenant,
  dismissFlash,
  dismissKeepsake,
  hasTenant,
  isAuthenticated,
  logout,
  refreshUnread,
  session,
  switchTenant,
} from './auth/session.js'

const router = useRouter()
const route = useRoute()

// A failed token refresh logs the user out; send them back to the login page.
watch(
  () => session.refresh,
  (refresh) => {
    // Pages opened from an email link (meta.open) stay put: resetting a password
    // ends the session, and the page still has to say it worked.
    if (!refresh && !route.meta.public && !route.meta.open) router.push({ name: 'login' })
  },
)
// Moved out of a tenant (it now asks for two-factor, say) while on one of its pages.
watch(
  () => session.tenant,
  (tenant) => {
    if (!tenant && session.refresh && route.meta.tenant) router.push({ name: 'tenants' })
  },
)
// The unread count: on sign-in, on every page change, and once a minute.
const UNREAD_EVERY_MS = 60_000
let unreadTimer = null
onMounted(() => {
  unreadTimer = setInterval(() => isAuthenticated() && refreshUnread(), UNREAD_EVERY_MS)
})
onBeforeUnmount(() => clearInterval(unreadTimer))
watch(
  () => [route.fullPath, session.refresh],
  () => isAuthenticated() && refreshUnread(),
  { immediate: true },
)

const switching = ref(false)
const error = ref('')

async function onSwitch(slug) {
  switching.value = true
  error.value = ''
  try {
    await switchTenant(slug)
  } catch (e) {
    error.value = e.message
  } finally {
    switching.value = false
  }
}

async function onLogout() {
  // Go now: the session is cleared at once, and the server is told in the
  // background. Waiting for it first would yank the person back to the login page
  // if they had moved on meanwhile (to "Forgot your password?", say).
  const told = logout()
  router.push({ name: 'login' })
  await told
}
</script>

<template>
  <header class="topbar">
    <div class="brand">
      <img v-if="session.theme.logo_url" :src="session.theme.logo_url" alt="" class="brand__logo" />
      <span class="brand__name">{{ session.themeTenantName ?? 'tenantkit' }}</span>
    </div>
    <nav v-if="isAuthenticated()" class="nav">
      <template v-if="hasTenant()">
        <RouterLink :to="{ name: 'projects' }">Projects</RouterLink>
        <RouterLink :to="{ name: 'members' }">Members</RouterLink>
      </template>
      <RouterLink :to="{ name: 'tenants' }">Tenants</RouterLink>
      <RouterLink :to="{ name: 'account' }">Account</RouterLink>
      <RouterLink :to="{ name: 'notifications' }" data-testid="notifications-link">
        Notifications<span
          v-if="session.unread"
          class="badge badge--count"
          :aria-label="`${session.unread} unread`"
          >{{ session.unread > 99 ? '99+' : session.unread }}</span
        >
      </RouterLink>
      <RouterLink v-if="hasTenant()" :to="{ name: 'branding' }">Branding</RouterLink>
      <RouterLink v-if="canManageTenant()" :to="{ name: 'activity' }">Activity</RouterLink>
      <RouterLink v-if="hasTenant()" :to="{ name: 'api-keys' }">API keys</RouterLink>
      <RouterLink v-if="canManageTenant()" :to="{ name: 'webhooks' }">Webhooks</RouterLink>
      <RouterLink v-if="hasTenant()" :to="{ name: 'plan' }">Plan</RouterLink>
    </nav>
    <div v-if="isAuthenticated()" class="topbar__right">
      <TenantSwitcher
        v-if="session.tenants.length"
        :tenants="session.tenants"
        :current="session.tenant"
        :disabled="switching || Boolean(session.hostTenant)"
        :two-factor="Boolean(session.user?.two_factor)"
        @switch="onSwitch"
      />
      <button type="button" class="button button--ghost" @click="onLogout">Log out</button>
    </div>
  </header>
  <VerifyEmailBanner
    v-if="isAuthenticated() && session.user && session.user.email_verified === false"
  />
  <TwoFactorRequiredBanner v-if="isAuthenticated()" />
  <p v-if="error" class="alert" role="alert">{{ error }}</p>
  <div
    v-for="kept in session.keepsakes"
    :key="kept.id"
    class="notice"
    role="status"
    data-testid="keepsake"
  >
    <p>
      <strong>{{ kept.what }} for {{ kept.tenantName }}.</strong>
      It came back after this page moved away from that tenant. Copy it now: it won't be shown
      again.
    </p>
    <p>
      <code class="secret" data-testid="keepsake-value">{{ kept.value }}</code>
    </p>
    <button class="button button--ghost" type="button" @click="dismissKeepsake(kept.id)">
      Done
    </button>
  </div>
  <p v-if="session.flash" class="alert" role="alert" data-testid="flash">
    {{ session.flash }}
    <button class="button button--ghost" type="button" @click="dismissFlash">Dismiss</button>
  </p>
  <main class="page">
    <!-- Another person's session taken up: every page starts afresh, holding nothing
         typed or shown for the one before. Not the pages opened from an email link,
         which spend their one-time token when they open. -->
    <RouterView v-slot="{ Component, route: shown }">
      <component
        :is="Component"
        :key="shown.meta.open || shown.meta.public ? 'link' : session.personKey"
      />
    </RouterView>
  </main>
</template>
