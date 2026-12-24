<script setup>
import { reactive } from 'vue'
import { useRouter } from 'vue-router'
import {
  changePassword,
  deleteAccount,
  exportAccount,
  requestEmailChange,
  session,
  setAppearance,
} from '../auth/session.js'
import ExportData from '../components/ExportData.vue'
import MailPreferences from '../components/MailPreferences.vue'
import SessionList from '../components/SessionList.vue'
import TwoFactorSettings from '../components/TwoFactorSettings.vue'
import { fieldErrors } from '../api/client.js'

const router = useRouter()

const APPEARANCE_LABELS = [
  ['system', 'Same as this device'],
  ['light', 'Light'],
  ['dark', 'Dark'],
]

const pw = reactive({ current: '', next: '', confirm: '', code: '' })
const pwState = reactive({ busy: false, done: false, errors: {}, error: '' })

const mail = reactive({ email: '', password: '', code: '' })
const mailState = reactive({ busy: false, sentTo: '', errors: {}, error: '' })

function failed(target, e) {
  target.errors = fieldErrors(e)
  target.error = Object.keys(target.errors).length ? '' : e.message
}

async function submitPassword() {
  Object.assign(pwState, { done: false, errors: {}, error: '' })
  if (pw.next !== pw.confirm) {
    pwState.errors = { new_password: 'The two new passwords are different.' }
    return
  }
  pwState.busy = true
  try {
    await changePassword(pw.current, pw.next, pw.code.trim())
    Object.assign(pw, { current: '', next: '', confirm: '', code: '' })
    pwState.done = true
  } catch (e) {
    failed(pwState, e)
  } finally {
    pwState.busy = false
  }
}

const del = reactive({ open: false, password: '', code: '', sure: false })
const delState = reactive({ busy: false, errors: {}, error: '' })

async function submitDelete() {
  Object.assign(delState, { busy: true, errors: {}, error: '' })
  try {
    const closed = await deleteAccount(del.password, del.code.trim())
    if (!closed) {
      // Someone else is signed in here now: leave their page be, without the
      // password typed for the account just deleted.
      Object.assign(del, { open: false, password: '', code: '', sure: false })
      return
    }
    router.push({ name: 'login', query: { deleted: closed.length ? closed.join(',') : '1' } })
  } catch (e) {
    failed(delState, e)
  } finally {
    delState.busy = false
  }
}

async function submitEmail() {
  Object.assign(mailState, { sentTo: '', errors: {}, error: '' })
  mailState.busy = true
  try {
    const email = mail.email.trim()
    await requestEmailChange(email, mail.password, mail.code.trim())
    Object.assign(mail, { email: '', password: '', code: '' })
    mailState.sentTo = email
  } catch (e) {
    failed(mailState, e)
  } finally {
    mailState.busy = false
  }
}
</script>

<template>
  <section class="card">
    <h1>Your account</h1>
    <dl class="facts">
      <dt>Username</dt>
      <dd>{{ session.user?.username }}</dd>
      <dt>Email</dt>
      <dd data-testid="account-email">
        {{ session.user?.email || 'none' }}
        <span v-if="session.user?.email_verified" class="badge badge--active">confirmed</span>
        <span v-else-if="session.user?.email" class="badge badge--archived">not confirmed</span>
      </dd>
    </dl>

    <h2>Appearance</h2>
    <fieldset class="choices" data-testid="appearance">
      <legend class="muted small">On this device. Your tenant's colours stay.</legend>
      <label v-for="[value, label] in APPEARANCE_LABELS" :key="value" class="inline">
        <input
          type="radio"
          name="appearance"
          :value="value"
          :checked="session.appearance === value"
          @change="setAppearance(value)"
        />
        {{ label }}
      </label>
    </fieldset>

    <h2>Email</h2>
    <MailPreferences />

    <h2>Change your password</h2>
    <p class="muted small">This signs you out on every other device.</p>
    <form class="form" @submit.prevent="submitPassword">
      <label>
        Current password
        <input
          v-model="pw.current"
          name="current_password"
          type="password"
          autocomplete="current-password"
          required
        />
      </label>
      <p v-if="pwState.errors.current_password" class="field-error">
        {{ pwState.errors.current_password }}
      </p>
      <label>
        New password
        <input
          v-model="pw.next"
          name="new_password"
          type="password"
          autocomplete="new-password"
          required
        />
      </label>
      <label>
        Repeat the new password
        <input
          v-model="pw.confirm"
          name="confirm_password"
          type="password"
          autocomplete="new-password"
          required
        />
      </label>
      <p v-if="pwState.errors.new_password" class="field-error">
        {{ pwState.errors.new_password }}
      </p>
      <template v-if="session.user?.two_factor">
        <label>
          Code from your authenticator app
          <input v-model="pw.code" name="password_code" autocomplete="one-time-code" required />
        </label>
        <p v-if="pwState.errors.code" class="field-error">{{ pwState.errors.code }}</p>
      </template>
      <p v-if="pwState.error" class="alert" role="alert">{{ pwState.error }}</p>
      <p v-if="pwState.done" class="notice" role="status" data-testid="password-changed">
        Password changed. Other devices are signed out.
      </p>
      <button class="button" type="submit" :disabled="pwState.busy">Change password</button>
    </form>

    <h2>Change your email address</h2>
    <p class="muted small">
      We send a link to the new address; it becomes yours when you open it. Your current address
      gets a note about the change.
    </p>
    <form class="form" @submit.prevent="submitEmail">
      <label>
        New email address
        <input v-model="mail.email" name="new_email" type="email" autocomplete="email" required />
      </label>
      <p v-if="mailState.errors.email" class="field-error">{{ mailState.errors.email }}</p>
      <label>
        Your password
        <input
          v-model="mail.password"
          name="email_password"
          type="password"
          autocomplete="current-password"
          required
        />
      </label>
      <p v-if="mailState.errors.password" class="field-error">{{ mailState.errors.password }}</p>
      <template v-if="session.user?.two_factor">
        <label>
          Code from your authenticator app
          <input v-model="mail.code" name="email_code" autocomplete="one-time-code" required />
        </label>
        <p v-if="mailState.errors.code" class="field-error">{{ mailState.errors.code }}</p>
      </template>
      <p v-if="mailState.error" class="alert" role="alert">{{ mailState.error }}</p>
      <p v-if="mailState.sentTo" class="notice" role="status" data-testid="email-change-sent">
        Check {{ mailState.sentTo }} for the confirmation link.
      </p>
      <button class="button" type="submit" :disabled="mailState.busy">Send link</button>
    </form>

    <TwoFactorSettings />

    <SessionList />

    <h2>Your data</h2>
    <p class="muted small">
      Download your profile, memberships, the projects you own and what you did, in every tenant, as
      JSON.
    </p>
    <ExportData
      :load="exportAccount"
      :filename="`${session.user?.username ?? 'account'}-data`"
      label="Download my data"
      data-testid="export-account"
    />

    <div class="danger" data-testid="delete-account">
      <h2>Delete your account</h2>
      <p class="muted small">
        This can't be undone. Tenants where you are the only member are closed with it. If you are
        the only owner of a tenant that has other members, make one of them an owner first.
      </p>
      <button v-if="!del.open" type="button" class="button button--danger" @click="del.open = true">
        Delete my account…
      </button>
      <form v-else class="form" @submit.prevent="submitDelete">
        <label>
          Your password
          <input
            v-model="del.password"
            name="delete_password"
            type="password"
            autocomplete="current-password"
            required
          />
        </label>
        <p v-if="delState.errors.password" class="field-error">{{ delState.errors.password }}</p>
        <template v-if="session.user?.two_factor">
          <label>
            Code from your authenticator app
            <input v-model="del.code" name="delete_code" autocomplete="one-time-code" required />
          </label>
          <p v-if="delState.errors.code" class="field-error">{{ delState.errors.code }}</p>
        </template>
        <label class="checkbox">
          <input v-model="del.sure" type="checkbox" name="delete_sure" />
          I understand this deletes my account for good.
        </label>
        <p v-if="delState.error" class="alert" role="alert">{{ delState.error }}</p>
        <div class="form__actions">
          <button
            class="button button--danger"
            type="submit"
            :disabled="delState.busy || !del.sure"
          >
            Delete account
          </button>
          <button class="button button--ghost" type="button" @click="del.open = false">
            Cancel
          </button>
        </div>
      </form>
    </div>
  </section>
</template>
