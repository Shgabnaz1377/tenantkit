<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { safeNext } from '../util/next.js'
import { login, loginWithCode, loginWithLink, requestSignInLink, session } from '../auth/session.js'

const route = useRoute()
const router = useRouter()

const username = ref('')
const password = ref('')
const tenant = ref('')
const busy = ref(false)
const error = ref('')
const challenge = ref('') // Set once the password was right and a code is needed.
const code = ref('')
const recoveryLeft = ref(null)
// Signing in with an emailed link: 'password' (the usual form), 'ask' (send me a link),
// 'sent', or 'use' (opened from the email; one click spends it).
const opened = typeof route.query.link === 'string' ? route.query.link : ''
const mode = ref(opened ? 'use' : 'password')
const linkUser = ref('')
const linkToken = ref(opened)

onMounted(() => {
  if (!opened) return
  // Keep the token out of the address bar and the history.
  const query = { ...route.query }
  delete query.link
  router.replace({ query })
})

function done(data) {
  if (data.recovery_codes_left !== undefined) {
    // Signed in with a recovery code: say how many remain before moving on.
    recoveryLeft.value = data.recovery_codes_left
    return
  }
  goOn()
}

function goOn() {
  const next = safeNext(route.query.next)
  router.push(next ?? { name: 'projects' })
}

async function run(step) {
  busy.value = true
  error.value = ''
  try {
    await step()
  } catch (e) {
    if (e.status === 401 && challenge.value) {
      challenge.value = '' // Expired: back to the password.
      password.value = ''
    }
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function submit() {
  return run(async () => {
    const data = await login(
      username.value.trim(),
      password.value,
      tenant.value.trim() || undefined,
    )
    if (data.two_factor_required) {
      challenge.value = data.challenge
      return
    }
    done(data)
  })
}

function askForLink() {
  return run(async () => {
    await requestSignInLink(linkUser.value.trim())
    mode.value = 'sent'
  })
}

function useLink() {
  return run(async () => {
    let data
    try {
      data = await loginWithLink(linkToken.value)
    } catch (e) {
      if (e.status === 401) mode.value = 'password' // Used or expired: offer the usual ways.
      throw e
    }
    linkToken.value = ''
    mode.value = 'password'
    if (data.two_factor_required) {
      challenge.value = data.challenge
      return
    }
    done(data)
  })
}

function submitCode() {
  return run(async () => done(await loginWithCode(challenge.value, code.value.trim())))
}
</script>

<template>
  <section class="card card--narrow">
    <h1>Sign in{{ session.themeTenantName ? ` to ${session.themeTenantName}` : '' }}</h1>
    <p v-if="route.query.deleted" class="notice" role="status" data-testid="account-deleted">
      Your account is deleted.
    </p>
    <p v-else-if="route.query.closed" class="notice" role="status" data-testid="tenant-closed">
      {{ route.query.closed }} is closed, and this address no longer works. Your other tenants are
      on the main site.
    </p>
    <p v-else-if="route.query.left" class="notice" role="status" data-testid="tenant-left">
      You left {{ route.query.left }}, so this address no longer signs you in. Your other tenants
      are on the main site.
    </p>
    <div v-if="recoveryLeft !== null" class="notice" role="status" data-testid="recovery-left">
      <p>
        You signed in with a recovery code. You have {{ recoveryLeft }} left. If you lost your
        phone, turn two-factor off and on again on the Account page to get new ones.
      </p>
      <button class="button" type="button" @click="goOn">Continue</button>
    </div>
    <form v-else-if="challenge" class="form" data-testid="code-step" @submit.prevent="submitCode">
      <label>
        Code from your authenticator app
        <input
          v-model="code"
          name="code"
          inputmode="numeric"
          autocomplete="one-time-code"
          autofocus
          required
        />
      </label>
      <p class="muted small">No phone? Enter one of your recovery codes instead.</p>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="submit" :disabled="busy">
        {{ busy ? 'Checking…' : 'Verify' }}
      </button>
    </form>
    <template v-else-if="mode === 'use'">
      <p>Sign in with the link from your email. It works once.</p>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="button" :disabled="busy" data-testid="use-link" @click="useLink">
        {{ busy ? 'Signing in…' : 'Sign in' }}
      </button>
    </template>
    <template v-else-if="mode === 'sent'">
      <p class="notice" role="status" data-testid="link-sent">
        If an account with a confirmed address matches, a sign-in link is on its way. It works once,
        for 15 minutes.
      </p>
      <button class="button button--ghost" type="button" @click="mode = 'password'">
        Sign in with a password instead
      </button>
    </template>
    <form
      v-else-if="mode === 'ask'"
      class="form"
      data-testid="link-step"
      @submit.prevent="askForLink"
    >
      <p class="muted">We'll email you a link that signs you in, no password needed.</p>
      <label>
        Username or email
        <input v-model="linkUser" name="user" autocomplete="username" autofocus required />
      </label>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="submit" :disabled="busy">
        {{ busy ? 'Sending…' : 'Email me a link' }}
      </button>
      <button class="button button--ghost" type="button" @click="mode = 'password'">
        Use my password instead
      </button>
    </form>
    <p v-if="!challenge && recoveryLeft === null && mode === 'password'" class="muted">
      One sign-in covers every tenant you belong to.
    </p>
    <form
      v-if="!challenge && recoveryLeft === null && mode === 'password'"
      class="form"
      @submit.prevent="submit"
    >
      <label>
        Username
        <input v-model="username" name="username" autocomplete="username" required />
      </label>
      <label>
        Password
        <input
          v-model="password"
          name="password"
          type="password"
          autocomplete="current-password"
          required
        />
      </label>
      <label v-if="!session.hostTenant">
        Tenant <span class="muted">(optional, defaults to your first)</span>
        <input v-model="tenant" name="tenant" placeholder="e.g. acme" />
      </label>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <button class="button" type="submit" :disabled="busy">
        {{ busy ? 'Signing in…' : 'Sign in' }}
      </button>
    </form>
    <p v-if="!challenge && recoveryLeft === null && mode === 'password'" class="small">
      <button class="link-button" type="button" data-testid="ask-link" @click="mode = 'ask'">
        Email me a sign-in link instead
      </button>
    </p>
    <p class="small">
      <RouterLink :to="{ name: 'forgot-password' }">Forgot your password?</RouterLink>
    </p>
    <p v-if="!session.hostTenant" class="small">
      New here? <RouterLink :to="{ name: 'signup' }">Create an account and a tenant</RouterLink>
    </p>
    <p class="muted small">
      Demo (after <code>make seed</code>): <code>alice</code>, <code>bob</code> or
      <code>carol</code>, password <code>tenantkit-demo</code>.
    </p>
  </section>
</template>
