<script setup>
defineProps({
  tenants: { type: Array, required: true },
  current: { type: String, default: null },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['switch'])

function onChange(event) {
  emit('switch', event.target.value)
}
</script>

<template>
  <label class="switcher">
    <span class="switcher__label">Tenant</span>
    <select
      class="switcher__select"
      :value="current"
      :disabled="disabled || tenants.length < 2"
      data-testid="tenant-switcher"
      @change="onChange"
    >
      <option v-for="tenant in tenants" :key="tenant.slug" :value="tenant.slug">
        {{ tenant.name }} ({{ tenant.role }})
      </option>
    </select>
  </label>
</template>
