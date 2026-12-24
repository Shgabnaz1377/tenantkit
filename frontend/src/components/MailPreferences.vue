<script setup>
import { onMounted, ref } from 'vue'
import { getMailPreferences, setMailPreferences } from '../auth/session.js'

const prefs = ref(null)
const error = ref('')
const saved = ref(false)

onMounted(async () => {
  try {
    prefs.value = await getMailPreferences()
  } catch (e) {
    error.value = e.message
  }
})

async function change(field, value) {
  error.value = ''
  saved.value = false
  const before = prefs.value[field]
  prefs.value = { ...prefs.value, [field]: value }
  // Only this box's answer is applied: another box may be saving at the same time.
  try {
    const answer = await setMailPreferences({ [field]: value })
    prefs.value = { ...prefs.value, [field]: answer[field] }
    saved.value = true
  } catch (e) {
    prefs.value = { ...prefs.value, [field]: before }
    error.value = e.message
  }
}
</script>

<template>
  <fieldset class="choices" data-testid="mail-preferences">
    <legend class="muted small">Which optional mails you get.</legend>
    <template v-if="prefs">
      <label>
        <input
          type="checkbox"
          name="mail_mentions"
          :checked="prefs.mentions"
          @change="change('mentions', $event.target.checked)"
        />
        Email me when someone mentions me (@name) in a comment
      </label>
      <label>
        <input
          type="checkbox"
          name="mail_due_reminders"
          :checked="prefs.due_reminders"
          @change="change('due_reminders', $event.target.checked)"
        />
        Email me in the morning when a project I own is due today or tomorrow
      </label>
      <p class="muted small">
        Security notices and links you ask for (password reset, confirmation) always come.
      </p>
    </template>
    <p v-if="saved" class="muted small" role="status">Saved.</p>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
  </fieldset>
</template>
