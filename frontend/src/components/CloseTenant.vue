<script setup>
import { reactive } from 'vue'
import { useRouter } from 'vue-router'
import { api, closeTenant, session } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const props = defineProps({
  tenant: { type: Object, required: true }, // {slug, name}
})

const router = useRouter()
const form = reactive({ slug: '', password: '', code: '' })
const state = reactive({ open: false, busy: false, errors: {}, error: '', others: null })

/** Open the form, saying first how many other people lose access. */
async function open() {
  state.open = true
  try {
    const members = await api.get('/members/')
    state.others = members.filter((m) => !m.is_you).length
  } catch {
    state.others = null // The form still works; it just can't say how many.
  }
}

async function submit() {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  const tenant = session.tenant
  const switches = session.switches
  const sessionId = session.sessionId
  try {
    await closeTenant(form.slug.trim(), form.password, form.code.trim())
    // The user switched meanwhile and is busy elsewhere, or this is another
    // person's page by now: leave it be.
    // (Closing signs out on the tenant's own subdomain: that still goes on.)
    if (session.switches !== switches || (session.sessionId !== sessionId && session.refresh)) {
      return
    }
    if (session.access) {
      // The router sends a session with no tenant left to the Tenants page.
      router.push({ name: 'projects' })
    } else {
      // Closed from the tenant's own subdomain: that address is gone.
      router.push({ name: 'login', query: { closed: props.tenant.slug } })
    }
  } catch (e) {
    if (tenant !== session.tenant) return // Not this tenant's form any more.
    state.errors = fieldErrors(e)
    state.error = Object.keys(state.errors).length ? '' : e.message
  } finally {
    state.busy = false
  }
}
</script>

<template>
  <div class="danger" data-testid="close-tenant">
    <h2>Close {{ props.tenant.name }}</h2>
    <p class="muted small">
      Everyone loses access at once. The data is kept for a grace period (30 days by default) in
      case you change your mind, then deleted for good.
    </p>
    <button v-if="!state.open" type="button" class="button button--danger" @click="open">
      Close this tenant…
    </button>
    <form v-else class="form" @submit.prevent="submit">
      <p v-if="state.others" class="alert" role="alert" data-testid="close-others">
        {{ state.others }} other {{ state.others === 1 ? 'person loses' : 'people lose' }} access to
        {{ props.tenant.name }} at once, and nobody will own it while it waits to be deleted.
      </p>
      <label>
        Type <code>{{ props.tenant.slug }}</code> to confirm
        <input v-model="form.slug" name="confirm_slug" autocomplete="off" required />
      </label>
      <p v-if="state.errors.slug" class="field-error">{{ state.errors.slug }}</p>
      <label>
        Your password
        <input
          v-model="form.password"
          name="close_password"
          type="password"
          autocomplete="current-password"
          required
        />
      </label>
      <p v-if="state.errors.password" class="field-error">{{ state.errors.password }}</p>
      <template v-if="session.user?.two_factor">
        <label>
          Code from your authenticator app
          <input v-model="form.code" name="close_code" autocomplete="one-time-code" required />
        </label>
        <p v-if="state.errors.code" class="field-error">{{ state.errors.code }}</p>
      </template>
      <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
      <div class="form__actions">
        <button
          class="button button--danger"
          type="submit"
          :disabled="state.busy || form.slug.trim() !== props.tenant.slug"
        >
          Close tenant
        </button>
        <button class="button button--ghost" type="button" @click="state.open = false">
          Cancel
        </button>
      </div>
    </form>
  </div>
</template>
