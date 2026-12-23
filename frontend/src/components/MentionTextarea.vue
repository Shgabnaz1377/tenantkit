<script setup>
// A textarea that offers the tenant's members while an @name is typed.
// Arrow keys move, Enter or Tab picks, Escape closes; a click picks too.
import { computed, nextTick, ref, useId } from 'vue'
import { api, session } from '../auth/session.js'
import { insertMention, mentionAt, suggest } from '../util/mentions.js'

const model = defineModel({ type: String, default: '' })
defineOptions({ inheritAttrs: false })

const field = ref(null)
const open = ref(null) // { start, query } while an @name is being typed
const active = ref(0)
const listId = `mentions-${useId()}`

// Members of the tenant, asked for on the first @ (and again after a switch).
const names = ref([])
let loadedFor = null
async function loadNames() {
  const tenant = session.tenant
  if (loadedFor === tenant) return
  loadedFor = tenant
  try {
    const members = await api.get('/members/')
    if (session.tenant === tenant) {
      names.value = members.filter((m) => !m.is_you).map((m) => m.username)
    }
  } catch {
    loadedFor = null // Try again next time; typing works without suggestions.
  }
}

const options = computed(() => (open.value ? suggest(names.value, open.value.query) : []))
const showing = computed(() => options.value.length > 0)

function look() {
  const el = field.value
  if (!el || el.selectionStart !== el.selectionEnd) {
    open.value = null
    return
  }
  // The element's own value: the model catches up only after the parent renders.
  const found = mentionAt(el.value, el.selectionStart)
  if (found && !open.value) loadNames()
  if (found?.query !== open.value?.query) active.value = 0
  open.value = found
}

async function pick(name) {
  const el = field.value
  const done = insertMention(el.value, open.value, el.selectionStart, name)
  model.value = done.text
  open.value = null
  await nextTick()
  el.focus()
  el.setSelectionRange(done.caret, done.caret)
}

function onKeydown(event) {
  if (!showing.value) return
  const count = options.value.length
  if (event.key === 'ArrowDown') active.value = (active.value + 1) % count
  else if (event.key === 'ArrowUp') active.value = (active.value - 1 + count) % count
  else if (event.key === 'Enter' || event.key === 'Tab') pick(options.value[active.value])
  else if (event.key === 'Escape') open.value = null
  else return
  event.preventDefault()
}
</script>

<template>
  <div class="mention-box">
    <textarea
      ref="field"
      v-bind="$attrs"
      v-model="model"
      role="combobox"
      aria-autocomplete="list"
      :aria-expanded="showing ? 'true' : 'false'"
      :aria-controls="listId"
      :aria-activedescendant="showing ? `${listId}-${active}` : undefined"
      @input="look"
      @click="look"
      @keyup="(e) => ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key) && look()"
      @keydown="onKeydown"
      @blur="open = null"
    />
    <ul
      v-show="showing"
      :id="listId"
      class="mention-box__list"
      role="listbox"
      aria-label="People to mention"
      data-testid="mention-suggestions"
    >
      <li
        v-for="(name, i) in options"
        :id="`${listId}-${i}`"
        :key="name"
        role="option"
        :aria-selected="i === active ? 'true' : 'false'"
        :class="['mention-box__option', { 'mention-box__option--active': i === active }]"
        @mousedown.prevent="pick(name)"
      >
        @{{ name }}
      </li>
    </ul>
  </div>
</template>
