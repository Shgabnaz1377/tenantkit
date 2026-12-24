<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import {
  beginTwoFactor,
  confirmTwoFactor,
  disableTwoFactor,
  newRecoveryCodes,
  twoFactorStatus,
} from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const status = ref(null) // {enabled, recovery_codes_left}
// idle | password (asking to start) | scan (key shown, waiting for a code) |
// codes (recovery codes on screen) | manage (password + code for disable or new codes)
const step = ref('idle')
const manageAction = ref('') // 'disable' | 'codes'
const form = reactive({ password: '', code: '' })
const state = reactive({ busy: false, errors: {}, error: '' })
const setup = ref(null) // {secret, otpauth_uri}
const codes = ref([])

// The key in groups of four, as authenticator apps show it.
const groupedSecret = computed(() => setup.value?.secret.match(/.{1,4}/g).join(' ') ?? '')

async function load() {
  try {
    status.value = await twoFactorStatus()
  } catch (e) {
    state.error = e.message
  }
}

onMounted(load)

function reset(next = 'idle') {
  Object.assign(form, { password: '', code: '' })
  Object.assign(state, { errors: {}, error: '' })
  step.value = next
}

async function run(action) {
  Object.assign(state, { busy: true, errors: {}, error: '' })
  try {
    await action()
  } catch (e) {
    state.errors = fieldErrors(e)
    state.error = Object.keys(state.errors).length ? '' : e.message
  } finally {
    state.busy = false
  }
}

const start = () =>
  run(async () => {
    setup.value = await beginTwoFactor(form.password)
    reset('scan')
  })

const confirm = () =>
  run(async () => {
    codes.value = await confirmTwoFactor(form.code.trim())
    setup.value = null
    reset('codes')
    await load()
  })

const manage = () =>
  run(async () => {
    if (manageAction.value === 'disable') {
      await disableTwoFactor(form.password, form.code.trim())
      reset()
    } else {
      codes.value = await newRecoveryCodes(form.password, form.code.trim())
      reset('codes')
    }
    await load()
  })

function openManage(action) {
  manageAction.value = action
  reset('manage')
}
</script>

<template>
  <section class="two-factor" data-testid="two-factor">
    <h2>Two-factor sign-in</h2>
    <template v-if="status">
      <p data-testid="two-factor-status">
        <template v-if="status.enabled">
          <span class="badge badge--active">On</span>
          Signing in needs a code from your authenticator app.
          <span class="muted small">{{ status.recovery_codes_left }} recovery codes left.</span>
        </template>
        <template v-else>
          <span class="badge">Off</span>
          Add a code from an authenticator app to your password, so a stolen password alone isn't
          enough.
        </template>
      </p>

      <div v-if="step === 'codes'" class="notice" data-testid="recovery-codes">
        <p>
          <strong>Save these recovery codes now.</strong> Each one signs you in once without your
          phone. They won't be shown again.
        </p>
        <ul class="codes">
          <li v-for="c in codes" :key="c">
            <code>{{ c }}</code>
          </li>
        </ul>
        <button class="button" type="button" @click="reset()">I've saved them</button>
      </div>

      <template v-else-if="step === 'idle'">
        <button v-if="!status.enabled" class="button" type="button" @click="reset('password')">
          Turn on two-factor sign-in
        </button>
        <div v-else class="form__actions">
          <button class="button button--ghost" type="button" @click="openManage('codes')">
            New recovery codes…
          </button>
          <button class="button button--ghost" type="button" @click="openManage('disable')">
            Turn off…
          </button>
        </div>
      </template>

      <form v-else-if="step === 'password'" class="form" @submit.prevent="start">
        <label>
          Your password
          <input
            v-model="form.password"
            name="two_factor_password"
            type="password"
            autocomplete="current-password"
            required
          />
        </label>
        <p v-if="state.errors.password" class="field-error">{{ state.errors.password }}</p>
        <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
        <div class="form__actions">
          <button class="button" type="submit" :disabled="state.busy">Continue</button>
          <button class="button button--ghost" type="button" @click="reset()">Cancel</button>
        </div>
      </form>

      <form v-else-if="step === 'scan'" class="form" @submit.prevent="confirm">
        <p>
          In your authenticator app, add an account and type this key (or, on your phone,
          <a :href="setup.otpauth_uri">open it in the app</a>):
        </p>
        <p>
          <code class="secret" data-testid="two-factor-secret">{{ groupedSecret }}</code>
        </p>
        <label>
          Then enter the 6-digit code it shows
          <input
            v-model="form.code"
            name="two_factor_code"
            inputmode="numeric"
            autocomplete="one-time-code"
            required
          />
        </label>
        <p v-if="state.errors.code" class="field-error">{{ state.errors.code }}</p>
        <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
        <div class="form__actions">
          <button class="button" type="submit" :disabled="state.busy">Turn on</button>
          <button class="button button--ghost" type="button" @click="reset()">Cancel</button>
        </div>
      </form>

      <form v-else-if="step === 'manage'" class="form" @submit.prevent="manage">
        <p class="muted small">
          {{
            manageAction === 'disable'
              ? 'Turning it off makes your password enough to sign in again.'
              : 'Your current recovery codes stop working.'
          }}
        </p>
        <label>
          Your password
          <input
            v-model="form.password"
            name="manage_password"
            type="password"
            autocomplete="current-password"
            required
          />
        </label>
        <p v-if="state.errors.password" class="field-error">{{ state.errors.password }}</p>
        <label>
          Code from your app (or a recovery code)
          <input v-model="form.code" name="manage_code" autocomplete="one-time-code" required />
        </label>
        <p v-if="state.errors.code" class="field-error">{{ state.errors.code }}</p>
        <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
        <div class="form__actions">
          <button class="button" type="submit" :disabled="state.busy">
            {{ manageAction === 'disable' ? 'Turn off' : 'Make new codes' }}
          </button>
          <button class="button button--ghost" type="button" @click="reset()">Cancel</button>
        </div>
      </form>
    </template>
    <p v-else-if="state.error" class="alert" role="alert">{{ state.error }}</p>
  </section>
</template>
