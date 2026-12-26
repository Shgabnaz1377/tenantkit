<script setup>
import { onMounted, ref, watch } from 'vue'
import { fieldErrors } from '../api/client.js'
import { api, session } from '../auth/session.js'

const props = defineProps({
  isOwner: { type: Boolean, default: false },
})
const emit = defineEmits(['changed'])

const policy = ref(null)
const code = ref('')
const busy = ref(false)
const error = ref('')

let latest = 0 // Only the newest load's answer is shown.

async function load() {
  error.value = ''
  const tenant = session.tenant
  const ticket = ++latest
  try {
    const found = await api.get('/tenant/security/')
    // An answer for a tenant the session has since left, or overtaken: drop it.
    if (ticket === latest && tenant === session.tenant) policy.value = found
  } catch (e) {
    if (ticket === latest && tenant === session.tenant) error.value = e.message
  }
}

async function toggle() {
  busy.value = true
  error.value = ''
  const tenant = session.tenant
  try {
    const saved = await api.patch('/tenant/security/', {
      require_two_factor: !policy.value.require_two_factor,
      code: code.value.trim(),
    })
    // Switched tenant meanwhile: this is the old tenant's policy, not this page's.
    if (tenant !== session.tenant) return
    policy.value = saved
    code.value = ''
    emit('changed')
  } catch (e) {
    if (tenant !== session.tenant) return
    // fieldErrors skips a string `code` (an error's name, not a field's message).
    const fields = fieldErrors(e)
    error.value = fields.code || fields.require_two_factor || e.message
  } finally {
    busy.value = false
  }
}

onMounted(load)
// Another tenant: hide the old one's policy (and its button) until this one's is in,
// or a click would send the opposite of the old tenant's setting to the new one.
watch(
  () => session.tenant,
  () => {
    policy.value = null
    code.value = ''
    load()
  },
)
</script>

<template>
  <section v-if="policy" class="two-factor-policy" data-testid="two-factor-policy">
    <h2>Two-factor sign-in</h2>
    <p v-if="policy.require_two_factor" data-testid="policy-state">
      <strong>Required.</strong> Members without it can't open this tenant until they turn it on.
    </p>
    <p v-else data-testid="policy-state">
      <strong>Optional.</strong> Members choose for themselves on their Account page.
    </p>
    <p v-if="policy.members_without_two_factor" class="muted small" data-testid="policy-count">
      {{ policy.members_without_two_factor }}
      {{ policy.members_without_two_factor === 1 ? 'member doesn’t' : 'members don’t' }} have it
      on{{ policy.require_two_factor ? ' and are locked out' : '' }}.
    </p>
    <template v-if="props.isOwner">
      <p v-if="!session.user?.two_factor" class="muted small">
        Turn on two-factor sign-in for your own account first.
      </p>
      <form v-else class="form form--row" @submit.prevent="toggle">
        <input
          v-model="code"
          name="policy_code"
          inputmode="numeric"
          autocomplete="one-time-code"
          placeholder="Code from your app"
          aria-label="Code from your authenticator app"
          required
        />
        <button
          class="button"
          :class="{ 'button--danger': policy.require_two_factor }"
          :disabled="busy"
        >
          {{ policy.require_two_factor ? 'Make it optional' : 'Require it for everyone' }}
        </button>
      </form>
    </template>
  </section>
  <!-- Outside the section: after a switch there is no policy to show, but the error is. -->
  <p v-if="error" class="alert" role="alert">{{ error }}</p>
</template>
