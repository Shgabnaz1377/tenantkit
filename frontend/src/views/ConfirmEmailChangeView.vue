<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { confirmEmailChange, isAuthenticated } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const route = useRoute()
const state = ref('working') // working | done | failed
const error = ref('')

onMounted(async () => {
  try {
    await confirmEmailChange(String(route.query.token ?? ''))
    state.value = 'done'
  } catch (e) {
    error.value = fieldErrors(e).token ?? e.message
    state.value = 'failed'
  }
})
</script>

<template>
  <section class="card card--narrow">
    <h1>New email address</h1>
    <p v-if="state === 'working'" class="muted">Confirming…</p>
    <p v-else-if="state === 'done'" class="notice" role="status" data-testid="email-changed">
      Done: your account now uses this address.
    </p>
    <p v-else class="alert" role="alert">{{ error }}</p>
    <RouterLink v-if="state !== 'working'" :to="{ name: isAuthenticated() ? 'account' : 'login' }">
      {{ isAuthenticated() ? 'Back to your account' : 'Sign in' }}
    </RouterLink>
  </section>
</template>
