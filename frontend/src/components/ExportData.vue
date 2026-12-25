<script setup>
import { reactive } from 'vue'
import { downloadJson, today } from '../util/download.js'

const props = defineProps({
  // Returns a promise of the export document.
  load: { type: Function, required: true },
  filename: { type: String, required: true }, // Without the date and extension.
  label: { type: String, required: true },
})

const state = reactive({ busy: false, error: '', done: false })

async function run() {
  Object.assign(state, { busy: true, error: '', done: false })
  // Named as it was when asked for: a tenant switch meanwhile renames the prop.
  const filename = props.filename
  try {
    downloadJson(await props.load(), `${filename}-${today()}.json`)
    state.done = true
  } catch (e) {
    state.error = e.message
  } finally {
    state.busy = false
  }
}
</script>

<template>
  <div class="export">
    <button type="button" class="button button--ghost" :disabled="state.busy" @click="run">
      {{ state.busy ? 'Preparing…' : props.label }}
    </button>
    <span v-if="state.done" class="muted small" role="status" data-testid="export-done">
      Downloaded.
    </span>
    <p v-if="state.error" class="alert" role="alert">{{ state.error }}</p>
  </div>
</template>
