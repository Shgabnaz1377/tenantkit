<script setup>
import { onMounted, ref } from 'vue'
import { endOtherSessions, endSession, listSessions } from '../auth/session.js'
import { describeAgent } from '../util/userAgent.js'
import { fieldErrors } from '../api/client.js'

const rows = ref(null)
const error = ref('')
const notice = ref('')
const password = ref('')
const passwordError = ref('')
const others = () => rows.value?.some((r) => !r.current)

const when = (value) => (value ? new Date(value).toLocaleString() : 'never')

async function load() {
  rows.value = await listSessions()
}

async function act(action) {
  error.value = ''
  notice.value = ''
  passwordError.value = ''
  try {
    await action()
    await load()
  } catch (e) {
    const errors = fieldErrors(e)
    if (errors.password) passwordError.value = errors.password
    else error.value = e.message
  }
}

const end = (row) =>
  act(async () => {
    await endSession(row.id, password.value)
    password.value = ''
  })
const endOthers = () =>
  act(async () => {
    const ended = await endOtherSessions(password.value)
    password.value = ''
    notice.value = ended === 1 ? 'Signed out 1 other device.' : `Signed out ${ended} other devices.`
  })

onMounted(() => act(async () => {}))
</script>

<template>
  <section data-testid="sessions">
    <h2>Where you're signed in</h2>
    <p class="muted small">
      Sign out a device you don't recognise, then change your password. A device you sign out here
      can keep its current page open for up to 15 minutes.
    </p>
    <label v-if="others()" class="form">
      Your password, to sign a device out
      <input
        v-model="password"
        name="sessions_password"
        type="password"
        autocomplete="current-password"
      />
    </label>
    <p v-if="passwordError" class="field-error">{{ passwordError }}</p>
    <ul v-if="rows" class="list">
      <li v-for="row in rows" :key="row.id" class="list__item" data-testid="session">
        <div class="list__main">
          <strong>{{ describeAgent(row.user_agent) }}</strong>
          <span v-if="row.current" class="badge badge--active">this device</span>
          <span class="muted small">
            {{ row.ip_address ?? 'unknown address' }} · signed in {{ when(row.created_at) }} · last
            active {{ when(row.last_used_at) }}
          </span>
        </div>
        <div v-if="!row.current" class="list__actions">
          <button
            class="button button--ghost"
            type="button"
            :disabled="!password"
            @click="end(row)"
          >
            Sign out
          </button>
        </div>
      </li>
    </ul>
    <button
      v-if="others()"
      class="button button--ghost"
      type="button"
      :disabled="!password"
      @click="endOthers"
    >
      Sign out all other devices
    </button>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
  </section>
</template>
