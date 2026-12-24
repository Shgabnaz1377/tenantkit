<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  api,
  canManageTenant,
  isDarkNow,
  loadTheme,
  session,
  setEditingTheme,
  setTheme,
} from '../auth/session.js'
import {
  MIN_TEXT_CONTRAST,
  contrastRatio,
  contrastTextColor,
  resolveTheme,
} from '../theme/applyTheme.js'

const COLOR_FIELDS = [
  ['primary_color', 'Primary'],
  ['secondary_color', 'Secondary'],
  ['background_color', 'Background'],
  ['text_color', 'Text'],
]

const form = reactive({ ...session.theme })
const saving = ref(false)
const error = ref('')
const saved = ref(false)
const editable = computed(() => canManageTenant())

// WCAG contrast of the pairs the tenant picks directly. (Muted text and links
// are derived from these and adjusted automatically to stay readable.)
const contrastChecks = computed(() => {
  const t = resolveTheme(form)
  return [
    ['Text on the background', t.text_color, t.background_color],
    ['Primary button label', contrastTextColor(t.primary_color), t.primary_color],
    ['Secondary button label', contrastTextColor(t.secondary_color), t.secondary_color],
  ].map(([label, fg, bg]) => {
    const ratio = contrastRatio(fg, bg)
    return { label, ratio: ratio.toFixed(1), ok: ratio >= MIN_TEXT_CONTRAST }
  })
})

function resetForm() {
  Object.assign(form, session.theme)
}

// Live preview: every edit is applied to the page immediately.
watch(form, () => {
  saved.value = false
  setTheme(form)
})

// After a tenant switch, show that tenant's theme.
watch(
  () => session.tenant,
  async () => {
    await loadTheme()
    resetForm()
  },
)

async function save() {
  saving.value = true
  error.value = ''
  const tenant = session.tenant
  try {
    await api.patch('/tenant/theme/', { ...form })
    // Switched meanwhile: saved for the tenant left (the app says so), not this one.
    if (tenant !== session.tenant) return
    await loadTheme()
    resetForm()
    // After the watcher has seen resetForm's changes (the server writes colours
    // in capitals, say), or it would take "Saved." straight away again.
    await nextTick()
    saved.value = true
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  } finally {
    saving.value = false
  }
}

async function discard() {
  await loadTheme()
  resetForm()
}

onMounted(() => {
  setEditingTheme(true)
  return discard()
})

// Leaving the page without saving must not leave a half-edited preview behind.
onBeforeUnmount(() => {
  setEditingTheme(false)
  loadTheme()
})
</script>

<template>
  <section class="card">
    <h1>Branding</h1>
    <p v-if="isDarkNow()" class="muted small" data-testid="branding-light-note">
      This page shows the theme as you save it. People who use dark mode see a dark version with the
      same brand colours.
    </p>
    <p v-if="!editable" class="notice">
      You can preview changes, but only tenant owners and admins can save them.
    </p>
    <form class="form" @submit.prevent="save">
      <div class="grid">
        <label v-for="[key, label] in COLOR_FIELDS" :key="key">
          {{ label }}
          <span class="color-input">
            <input v-model="form[key]" type="color" :name="`${key}-picker`" />
            <input v-model="form[key]" :name="key" pattern="#[0-9A-Fa-f]{6}" maxlength="7" />
          </span>
        </label>
      </div>
      <label>
        Logo URL
        <input v-model="form.logo_url" name="logo_url" type="url" placeholder="https://…" />
      </label>
      <label>
        Font family
        <input v-model="form.font_family" name="font_family" maxlength="120" />
      </label>

      <div class="preview" aria-label="Preview">
        <button type="button" class="button">Primary button</button>
        <button type="button" class="button button--secondary">Secondary</button>
        <span class="badge badge--active">badge</span>
        <span class="muted">Muted text</span>
      </div>
      <ul class="contrast" aria-label="Contrast check (WCAG AA needs 4.5:1)">
        <li
          v-for="check in contrastChecks"
          :key="check.label"
          :class="check.ok ? 'contrast--ok' : 'contrast--low'"
          data-testid="contrast-check"
        >
          {{ check.label }}: {{ check.ratio }}:1
          {{ check.ok ? 'readable' : 'too low for small text (needs 4.5:1)' }}
        </li>
      </ul>

      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <p v-if="saved" class="notice">Saved. Everyone in this tenant now sees the new theme.</p>
      <div class="form__actions">
        <button class="button" type="submit" :disabled="!editable || saving">
          {{ saving ? 'Saving…' : 'Save theme' }}
        </button>
        <button class="button button--ghost" type="button" @click="discard">Discard</button>
      </div>
    </form>
  </section>
</template>
