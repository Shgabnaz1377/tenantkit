<script setup>
import { ref } from 'vue'
import { resendVerification } from '../auth/session.js'

const state = ref('idle') // idle | sending | sent | failed
const error = ref('')

async function resend() {
  state.value = 'sending'
  try {
    await resendVerification()
    state.value = 'sent'
  } catch (e) {
    error.value = e.status === 429 ? 'We just sent one. Try again in a minute.' : e.message
    state.value = 'failed'
  }
}
</script>

<template>
  <div class="banner" role="status" data-testid="verify-banner">
    <span v-if="state === 'sent'">Sent. Check your inbox for the confirmation link.</span>
    <span v-else-if="state === 'failed'">{{ error }}</span>
    <span v-else>
      Please confirm your email address, so invitations sent to it can reach you.
    </span>
    <button
      v-if="state === 'idle' || state === 'failed'"
      type="button"
      class="button button--ghost button--small"
      @click="resend"
    >
      Send the link again
    </button>
  </div>
</template>
