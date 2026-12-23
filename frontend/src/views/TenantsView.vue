<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { createTenant, loadTenants, logout, session } from '../auth/session.js'

const router = useRouter()

const form = reactive({ slug: '', name: '' })
const error = ref('')
const notice = ref('')

async function submit() {
  error.value = ''
  notice.value = ''
  try {
    const tenant = await createTenant(form.slug.trim().toLowerCase(), form.name.trim())
    notice.value = `Created “${tenant.name}”. Onboarding runs in the background; switch to it from the menu.`
    form.slug = ''
    form.name = ''
  } catch (e) {
    error.value = e.message
  }
}

async function signOutEverywhere() {
  if (!window.confirm('Sign out on every device, including this one?')) return
  await logout({ everywhere: true })
  router.push({ name: 'login' })
}

onMounted(() => loadTenants().catch((e) => (error.value = e.message)))
</script>

<template>
  <section class="card">
    <h1>Your tenants</h1>
    <ul class="list">
      <li v-for="tenant in session.tenants" :key="tenant.slug" class="list__item">
        <div class="list__main">
          <strong>{{ tenant.name }}</strong>
          <code>{{ tenant.slug }}</code>
          <span class="badge">{{ tenant.role }}</span>
          <span v-if="tenant.slug === session.tenant" class="badge badge--active">current</span>
          <span v-if="!tenant.onboarded" class="muted small">onboarding…</span>
        </div>
      </li>
    </ul>

    <h2>Create a tenant</h2>
    <form class="form form--row" @submit.prevent="submit">
      <input v-model="form.slug" name="slug" placeholder="slug (e.g. initech)" required />
      <input v-model="form.name" name="name" placeholder="Display name" required />
      <button class="button" type="submit">Create</button>
    </form>
    <p v-if="notice" class="notice">{{ notice }}</p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>

    <h2>Security</h2>
    <p class="muted small">
      Lost a device? This revokes every sign-in you have. Access tokens already issued stop working
      within minutes.
    </p>
    <button class="button button--danger" type="button" @click="signOutEverywhere">
      Sign out everywhere
    </button>
  </section>
</template>
