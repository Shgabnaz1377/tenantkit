<script setup>
import { ref } from 'vue'
import { requestPasswordReset } from '../auth/session.js'

const user = ref('')
const busy = ref(false)
const sent = ref(false)
const error = ref('')

async function submit() {
  busy.value = true
  error.value = ''
  try {
    await requestPasswordReset(user.value.trim())
    sent.value = true
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Forgot your password?</h1>
    <p v-if="sent" class="notice" role="status" data-testid="reset-sent">
      If an account matches, a link to choose a new password is on its way. It works for one hour.
    </p>
    <template v-else>
      <p class="muted">Enter your username or email address and we'll send you a link.</p>
      <form class="form" @submit.prevent="submit">
        <label>
          Username or email
          <input v-model="user" name="user" autocomplete="username" required />
        </label>
        <p v-if="error" class="alert" role="alert">{{ error }}</p>
        <button class="button" type="submit" :disabled="busy">
          {{ busy ? 'Sending…' : 'Send link' }}
        </button>
      </form>
    </template>
    <p class="small"><RouterLink :to="{ name: 'login' }">Back to sign in</RouterLink></p>
  </section>
</template>
