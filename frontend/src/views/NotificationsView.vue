<script setup>
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  listNotifications,
  loadTenants,
  markNotificationsRead,
  session,
  switchTenant,
} from '../auth/session.js'
import { cursorOf } from '../util/cursor.js'
import { describeNotification, needsTenant, targetOf } from '../util/describeNotification.js'

const router = useRouter()
const items = ref([])
const next = ref(null)
const loading = ref(false)
const error = ref('')
const onlyUnread = ref(false)

// Only the newest load may fill the list: an answer for the filter as it was
// (ticked, then unticked) that comes back last is dropped.
let latest = 0

async function load(more = false) {
  const ticket = ++latest
  loading.value = true
  error.value = ''
  try {
    const page = await listNotifications(more ? next.value : null, { unread: onlyUnread.value })
    if (ticket !== latest) return
    items.value = more ? [...items.value, ...page.results] : page.results
    next.value = cursorOf(page.next)
  } catch (e) {
    if (ticket === latest) error.value = e.message
  } finally {
    if (ticket === latest) loading.value = false
  }
}

async function markAll() {
  error.value = ''
  try {
    await markNotificationsRead()
    items.value = items.value.map((i) => ({ ...i, read: true }))
  } catch (e) {
    error.value = e.message
  }
}

async function open(item) {
  error.value = ''
  try {
    if (!item.read) {
      await markNotificationsRead([item.id])
      item.read = true
    }
    const target = targetOf(item)
    if (!target) return
    if (needsTenant(item) && item.tenant.slug !== session.tenant) {
      const known = () => session.tenants.some((t) => t.slug === item.tenant.slug)
      // Joined in another tab since this one loaded its list? Ask again first.
      if (!known()) await loadTenants()
      if (!known()) {
        error.value = `You are no longer in ${item.tenant.name}.`
        return
      }
      await switchTenant(item.tenant.slug)
    }
    router.push(target)
  } catch (e) {
    error.value = e.message
  }
}

function when(iso) {
  return new Date(iso).toLocaleString()
}

onMounted(() => load())
watch(onlyUnread, () => load())
</script>

<template>
  <section class="card">
    <div class="card__header">
      <h1>Notifications</h1>
      <button
        v-if="session.unread"
        class="button button--ghost button--small"
        type="button"
        @click="markAll"
      >
        Mark all read
      </button>
    </div>
    <label class="inline small">
      <input v-model="onlyUnread" type="checkbox" name="only-unread" />
      Only unread
    </label>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <p v-if="loading && !items.length" class="muted">Loading…</p>
    <p v-else-if="!items.length && onlyUnread" class="muted">You're all caught up.</p>
    <p v-else-if="!items.length" class="muted">
      Nothing yet. Mentions, invitations and role changes show up here.
    </p>
    <ul class="list" data-testid="notifications">
      <li
        v-for="item in items"
        :key="item.id"
        class="list__item"
        :class="{ 'notification--unread': !item.read }"
      >
        <div class="list__main">
          <button class="link-button notification__text" type="button" @click="open(item)">
            {{ describeNotification(item) }}
          </button>
          <span v-if="!item.read" class="badge badge--active">new</span>
          <p v-if="item.data.excerpt" class="muted small">“{{ item.data.excerpt }}”</p>
          <p class="muted small">{{ when(item.created_at) }}</p>
        </div>
      </li>
    </ul>
    <button
      v-if="next"
      class="button button--ghost button--small"
      type="button"
      :disabled="loading"
      @click="load(true)"
    >
      Show older
    </button>
  </section>
</template>
