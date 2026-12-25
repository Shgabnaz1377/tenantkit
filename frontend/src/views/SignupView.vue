<script setup>
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { safeNext } from '../util/next.js'
import { session, signup } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const router = useRouter()
const route = useRoute()

const form = reactive({ username: '', email: '', password: '', tenantName: '', tenantSlug: '' })
const busy = ref(false)
const error = ref('')
const errors = ref({})
const slugEdited = ref(false)

// Suggest a slug from the tenant name until the user types one themselves.
const suggestedSlug = computed(
  () =>
    form.tenantName
      .toLowerCase()
      .normalize('NFKD')
      .replace(/\p{M}/gu, '') // "é" is "e" and an accent after NFKD: keep just the "e".
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 50)
      .replace(/-+$/, ''), // The cut may land just after a hyphen.
)

// Arrived from an invite link: the account joins that tenant, so it needs none of its own.
const inviteToken = computed(() => {
  const next = safeNext(route.query.next)
  if (!next) return ''
  const url = new URL(next, 'http://app.invalid')
  return url.pathname === '/join' ? (url.searchParams.get('token') ?? '') : ''
})

function onNameInput() {
  if (!slugEdited.value) form.tenantSlug = suggestedSlug.value
}

async function submit() {
  busy.value = true
  error.value = ''
  errors.value = {}
  try {
    await signup({
      username: form.username.trim(),
      email: form.email.trim(),
      password: form.password,
      ...(inviteToken.value
        ? { inviteToken: inviteToken.value }
        : { tenantSlug: form.tenantSlug.trim(), tenantName: form.tenantName.trim() }),
    })
    // Back to where they came from (an invite link, say), else their new tenant.
    router.push(safeNext(route.query.next) ?? { name: 'projects' })
  } catch (e) {
    errors.value = fieldErrors(e)
    error.value = Object.keys(errors.value).length ? '' : e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Create your account</h1>
    <p v-if="session.hostTenant" class="notice" data-testid="signup-on-subdomain">
      This address belongs to {{ session.themeTenantName ?? session.hostTenant }}. Create new
      accounts on the main site, then ask an admin here to invite you.
    </p>
    <p v-else-if="inviteToken" class="muted" data-testid="signup-from-link">
      After this you'll be back on your invite link to join.
    </p>
    <p v-else class="muted">You become the owner of a new tenant. You can invite others later.</p>
    <form v-if="!session.hostTenant" class="form" novalidate @submit.prevent="submit">
      <label>
        Username
        <input v-model="form.username" name="username" autocomplete="username" required />
        <span v-if="errors.username" class="field-error">{{ errors.username }}</span>
      </label>
      <label>
        Email
        <input v-model="form.email" name="email" type="email" autocomplete="email" required />
        <span v-if="errors.email" class="field-error">{{ errors.email }}</span>
      </label>
      <label>
        Password
        <input
          v-model="form.password"
          name="password"
          type="password"
          autocomplete="new-password"
          required
        />
        <span v-if="errors.password" class="field-error">{{ errors.password }}</span>
      </label>
      <template v-if="!inviteToken">
        <label>
          Organisation name
          <input v-model="form.tenantName" name="tenant_name" required @input="onNameInput" />
          <span v-if="errors.tenant_name" class="field-error">{{ errors.tenant_name }}</span>
        </label>
        <label>
          Tenant slug
          <span class="muted"
            >(your address: <code>{{ form.tenantSlug || 'slug' }}.example.com</code>)</span
          >
          <input
            v-model="form.tenantSlug"
            name="tenant_slug"
            maxlength="50"
            required
            @input="slugEdited = true"
          />
          <span v-if="errors.tenant_slug" class="field-error">{{ errors.tenant_slug }}</span>
        </label>
      </template>
      <span v-if="errors.invite_token" class="field-error">{{ errors.invite_token }}</span>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="submit" :disabled="busy">
        {{ busy ? 'Creating…' : 'Create account' }}
      </button>
    </form>
    <p class="small">
      Already have an account?
      <RouterLink :to="{ name: 'login', query: route.query.next ? { next: route.query.next } : {} }"
        >Sign in</RouterLink
      >
    </p>
  </section>
</template>
