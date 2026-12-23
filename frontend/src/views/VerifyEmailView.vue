<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { isAuthenticated, verifyEmail } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const route = useRoute()
const state = ref('working') // working | done | failed
const error = ref('')

onMounted(async () => {
  try {
    await verifyEmail(String(route.query.token ?? ''))
    state.value = 'done'
  } catch (e) {
    error.value = fieldErrors(e).token ?? e.message
    state.value = 'failed'
  }
})
</script>

<template>
  <section class="card card--narrow">
    <h1>Email address</h1>
    <p v-if="state === 'working'" class="muted">Confirming…</p>
    <p v-else-if="state === 'done'" class="notice" role="status" data-testid="verified">
      Thanks, your email address is confirmed. Invitations sent to it now reach your account.
    </p>
    <p v-else class="alert" role="alert">{{ error }}</p>
    <RouterLink v-if="state !== 'working'" :to="{ name: isAuthenticated() ? 'tenants' : 'login' }">
      {{ isAuthenticated() ? 'Go to your tenants' : 'Sign in' }}
    </RouterLink>
  </section>
</template>
