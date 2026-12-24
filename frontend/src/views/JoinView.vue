<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { isAuthenticated, joinWithLink, previewInviteLink, session } from '../auth/session.js'

const route = useRoute()
const router = useRouter()
const token = computed(() => (typeof route.query.token === 'string' ? route.query.token : ''))
const link = ref(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const here = computed(() => route.fullPath)
const alreadyIn = computed(() => session.tenants.some((t) => t.slug === link.value?.tenant))

onMounted(async () => {
  if (!token.value) {
    error.value = 'This link is incomplete. Open the whole link you were sent.'
    return
  }
  try {
    link.value = await previewInviteLink(token.value)
  } catch (e) {
    error.value = e.message
  }
})

async function join() {
  busy.value = true
  error.value = ''
  try {
    const result = await joinWithLink(token.value)
    if (result?.entered === false) {
      const name = link.value?.tenant_name ?? 'the tenant'
      notice.value =
        result.reason === 'two_factor'
          ? `You joined ${name}. It asks for two-factor sign-in: turn it on from the Account page, then switch to it from the menu.`
          : `You joined ${name}. Open it from the main site: this address belongs to another tenant.`
      return
    }
    router.push({ name: 'projects' })
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Join a tenant</h1>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status" data-testid="joined">{{ notice }}</p>
    <template v-if="link && !notice">
      <p>
        You've been invited to join <strong>{{ link.tenant_name }}</strong> as
        {{ link.role === 'admin' ? 'an admin' : 'a member' }}.
      </p>
      <p v-if="link.allowed_domain" class="muted small">
        Only people with a confirmed @{{ link.allowed_domain }} email address can join.
      </p>
      <template v-if="isAuthenticated()">
        <button class="button" type="button" :disabled="busy" @click="join">
          {{ alreadyIn ? `Go to ${link.tenant_name}` : `Join ${link.tenant_name}` }}
        </button>
      </template>
      <p v-else>
        <RouterLink class="button" :to="{ name: 'login', query: { next: here } }">
          Sign in to join
        </RouterLink>
        or
        <RouterLink :to="{ name: 'signup', query: { next: here } }">create an account</RouterLink>
        first.
      </p>
    </template>
  </section>
</template>
