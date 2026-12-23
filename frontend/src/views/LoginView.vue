<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { login, session } from '../auth/session.js'

const route = useRoute()
const router = useRouter()

const username = ref('')
const password = ref('')
const tenant = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  busy.value = true
  error.value = ''
  try {
    await login(username.value.trim(), password.value, tenant.value.trim() || undefined)
    const next = typeof route.query.next === 'string' && route.query.next.startsWith('/')
    router.push(next ? route.query.next : { name: 'projects' })
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Sign in{{ session.themeTenantName ? ` to ${session.themeTenantName}` : '' }}</h1>
    <p v-if="route.query.deleted" class="notice" role="status" data-testid="account-deleted">
      Your account is deleted.
    </p>
    <p v-else-if="route.query.closed" class="notice" role="status" data-testid="tenant-closed">
      {{ route.query.closed }} is closed, and this address no longer works. Your other tenants are
      on the main site.
    </p>
    <p class="muted">One sign-in covers every tenant you belong to.</p>
    <form class="form" @submit.prevent="submit">
      <label>
        Username
        <input v-model="username" name="username" autocomplete="username" required />
      </label>
      <label>
        Password
        <input
          v-model="password"
          name="password"
          type="password"
          autocomplete="current-password"
          required
        />
      </label>
      <label v-if="!session.hostTenant">
        Tenant <span class="muted">(optional, defaults to your first)</span>
        <input v-model="tenant" name="tenant" placeholder="e.g. acme" />
      </label>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="submit" :disabled="busy">
        {{ busy ? 'Signing in…' : 'Sign in' }}
      </button>
    </form>
    <p class="small">
      <RouterLink :to="{ name: 'forgot-password' }">Forgot your password?</RouterLink>
    </p>
    <p v-if="!session.hostTenant" class="small">
      New here? <RouterLink :to="{ name: 'signup' }">Create an account and a tenant</RouterLink>
    </p>
    <p class="muted small">
      Demo (after <code>make seed</code>): <code>alice</code>, <code>bob</code> or
      <code>carol</code>, password <code>tenantkit-demo</code>.
    </p>
  </section>
</template>
