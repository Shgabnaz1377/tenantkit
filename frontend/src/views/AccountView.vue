<script setup>
import { reactive } from 'vue'
import { changePassword, requestEmailChange, session } from '../auth/session.js'
import { fieldErrors } from '../api/client.js'

const pw = reactive({ current: '', next: '', confirm: '' })
const pwState = reactive({ busy: false, done: false, errors: {}, error: '' })

const mail = reactive({ email: '', password: '' })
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
    await changePassword(pw.current, pw.next)
    Object.assign(pw, { current: '', next: '', confirm: '' })
    pwState.done = true
  } catch (e) {
    failed(pwState, e)
  } finally {
    pwState.busy = false
  }
}

async function submitEmail() {
  Object.assign(mailState, { sentTo: '', errors: {}, error: '' })
  mailState.busy = true
  try {
    const email = mail.email.trim()
    await requestEmailChange(email, mail.password)
    Object.assign(mail, { email: '', password: '' })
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
      <p v-if="mailState.error" class="alert" role="alert">{{ mailState.error }}</p>
      <p v-if="mailState.sentTo" class="notice" role="status" data-testid="email-change-sent">
        Check {{ mailState.sentTo }} for the confirmation link.
      </p>
      <button class="button" type="submit" :disabled="mailState.busy">Send link</button>
    </form>
  </section>
</template>
