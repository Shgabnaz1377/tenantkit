<script setup>
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { resetPassword } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const route = useRoute()
const uid = computed(() => String(route.query.uid ?? ''))
const token = computed(() => String(route.query.token ?? ''))

const password = ref('')
const confirm = ref('')
const busy = ref(false)
const done = ref(false)
const error = ref('')

async function submit() {
  error.value = ''
  if (password.value !== confirm.value) {
    error.value = 'The two passwords are different.'
    return
  }
  busy.value = true
  try {
    await resetPassword({ uid: uid.value, token: token.value, password: password.value })
    done.value = true
  } catch (e) {
    const errors = fieldErrors(e)
    error.value = errors.password ?? errors.token ?? e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Choose a new password</h1>
    <template v-if="done">
      <p class="notice" role="status" data-testid="reset-done">
        Your password is changed, and you are signed out on every device.
      </p>
      <RouterLink class="button" :to="{ name: 'login' }">Sign in</RouterLink>
    </template>
    <p v-else-if="!uid || !token" class="alert" role="alert">
      This link is incomplete. Open the link from the email again, or
      <RouterLink :to="{ name: 'forgot-password' }">ask for a new one</RouterLink>.
    </p>
    <form v-else class="form" @submit.prevent="submit">
      <label>
        New password
        <input
          v-model="password"
          name="password"
          type="password"
          autocomplete="new-password"
          required
        />
      </label>
      <label>
        Repeat it
        <input
          v-model="confirm"
          name="confirm"
          type="password"
          autocomplete="new-password"
          required
        />
      </label>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="submit" :disabled="busy">
        {{ busy ? 'Saving…' : 'Set password' }}
      </button>
    </form>
  </section>
</template>
