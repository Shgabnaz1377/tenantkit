<script setup>
// Opened from the link at the foot of an optional mail. It asks first, so a
// mail scanner that follows links can't unsubscribe anyone by opening the page.
import { ref } from 'vue'
import { useRoute } from 'vue-router'
import { isAuthenticated, unsubscribe } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const KINDS = { mentions: 'mention', due_reminders: 'due-date reminder' }

const route = useRoute()
const token = String(route.query.token ?? '')
const state = ref(token ? 'ask' : 'failed') // ask | working | done | failed
const error = ref(token ? '' : 'This unsubscribe link is not complete.')
const kind = ref('')

async function confirm() {
  state.value = 'working'
  try {
    kind.value = await unsubscribe(token)
    state.value = 'done'
  } catch (e) {
    error.value = fieldErrors(e).token ?? e.message
    state.value = 'failed'
  }
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Email preferences</h1>
    <template v-if="state === 'ask' || state === 'working'">
      <p>Stop getting this kind of email? Other emails, such as security notices, still come.</p>
      <button
        class="button"
        type="button"
        :disabled="state === 'working'"
        data-testid="unsubscribe"
        @click="confirm"
      >
        {{ state === 'working' ? 'Unsubscribing…' : 'Unsubscribe' }}
      </button>
    </template>
    <p v-else-if="state === 'done'" class="notice" role="status" data-testid="unsubscribed">
      Done: no more {{ KINDS[kind] ?? kind }} emails. You still see them under Notifications, and
      you can turn the emails back on from your Account page.
    </p>
    <p v-else class="alert" role="alert">{{ error }}</p>
    <p v-if="state === 'done' || state === 'failed'">
      <RouterLink :to="{ name: isAuthenticated() ? 'account' : 'login' }">
        {{ isAuthenticated() ? 'Go to your account' : 'Sign in' }}
      </RouterLink>
    </p>
  </section>
</template>
