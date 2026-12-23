<script setup>
import { reactive } from 'vue'
import { useRouter } from 'vue-router'
import { closeTenant, session } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const props = defineProps({
  tenant: { type: Object, required: true }, // {slug, name}
})

const router = useRouter()
const form = reactive({ slug: '', password: '' })
const state = reactive({ open: false, busy: false, errors: {}, error: '' })

async function submit() {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  try {
    await closeTenant(form.slug.trim(), form.password)
    if (session.access) {
      // The router sends a session with no tenant left to the Tenants page.
      router.push({ name: 'projects' })
    } else {
      // Closed from the tenant's own subdomain: that address is gone.
      router.push({ name: 'login', query: { closed: props.tenant.slug } })
    }
  } catch (e) {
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
    <button
      v-if="!state.open"
      type="button"
      class="button button--danger"
      @click="state.open = true"
    >
      Close this tenant…
    </button>
    <form v-else class="form" @submit.prevent="submit">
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
