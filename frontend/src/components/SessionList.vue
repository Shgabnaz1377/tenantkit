<script setup>
import { onMounted, ref } from 'vue'
import { endOtherSessions, endSession, listSessions } from '../auth/session.js'
import { describeAgent } from '../util/userAgent.js'

const rows = ref(null)
const error = ref('')
const notice = ref('')

const when = (value) => (value ? new Date(value).toLocaleString() : 'never')

async function load() {
  rows.value = await listSessions()
}

async function act(action) {
  error.value = ''
  notice.value = ''
  try {
    await action()
    await load()
  } catch (e) {
    error.value = e.message
  }
}

const end = (row) => act(() => endSession(row.id))
const endOthers = () =>
  act(async () => {
    const ended = await endOtherSessions()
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
          <button class="button button--ghost" type="button" @click="end(row)">Sign out</button>
        </div>
      </li>
    </ul>
    <button
      v-if="rows && rows.some((r) => !r.current)"
      class="button button--ghost"
      type="button"
      @click="endOthers"
    >
      Sign out all other devices
    </button>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
  </section>
</template>
