<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api, canManageTenant, loadTheme, session, setTheme } from '../auth/session.js'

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
  try {
    await api.patch('/tenant/theme/', { ...form })
    await loadTheme()
    resetForm()
    saved.value = true
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}

async function discard() {
  await loadTheme()
  resetForm()
}

onMounted(discard)

// Leaving the page without saving must not leave a half-edited preview behind.
onBeforeUnmount(() => {
  loadTheme()
})
</script>

<template>
  <section class="card">
    <h1>Branding</h1>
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
